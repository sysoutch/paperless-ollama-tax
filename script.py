import json
import os
import shutil
from pathlib import Path
from typing import Callable, Optional

import pytesseract
import requests
from PIL import Image
from pdf2image import convert_from_path

try:
    import fitz  # PyMuPDF
except ImportError:
    fitz = None

# === Tesseract setup ===
DEFAULT_TESSERACT_CMD = r"C:\Users\rainer\AppData\Local\Programs\Tesseract-OCR\tesseract.exe"
DEFAULT_TESSDATA_PREFIX = r"C:\Users\rainer\AppData\Local\Programs\Tesseract-OCR\tessdata"

if Path(DEFAULT_TESSERACT_CMD).exists():
    pytesseract.pytesseract.tesseract_cmd = DEFAULT_TESSERACT_CMD

if Path(DEFAULT_TESSDATA_PREFIX).exists() and "TESSDATA_PREFIX" not in os.environ:
    os.environ["TESSDATA_PREFIX"] = DEFAULT_TESSDATA_PREFIX

# === Poppler setup ===
POPPLER_PATH = r"C:\Users\poppler\poppler-25.12.0\Library\bin"

# === Ollama API defaults ===
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434/api/generate")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "llama3.2")
PROMPT_FILE = os.environ.get("PROMPT_FILE", str(Path("prompts") / "invoice_prompt.txt"))


def _resolve_poppler_path():
    """Return a valid poppler directory path or None."""
    poppler_env = os.environ.get("POPPLER_PATH")
    candidates = [poppler_env, POPPLER_PATH]
    for candidate in candidates:
        if candidate and Path(candidate).exists():
            return candidate
    return None


def _select_ocr_language():
    """Prefer German OCR, then English, then default engine behavior."""
    try:
        available_languages = set(pytesseract.get_languages(config=""))
    except Exception as error:
        raise RuntimeError(
            "Cannot query tesseract languages. "
            "Check tesseract_cmd and TESSDATA_PREFIX."
        ) from error

    if "deu" in available_languages:
        return "deu", available_languages
    if "eng" in available_languages:
        return "eng", available_languages
    if available_languages:
        return None, available_languages

    raise RuntimeError("No OCR languages detected in Tesseract.")


def _pdf_pages_with_pdf2image(pdf_path):
    """Render PDF pages via pdf2image, with or without explicit poppler path."""
    poppler_path = _resolve_poppler_path()
    if poppler_path:
        return convert_from_path(pdf_path, poppler_path=poppler_path)
    return convert_from_path(pdf_path)


def _pdf_pages_with_pymupdf(pdf_path, dpi=300):
    """Render PDF pages via PyMuPDF as fallback when poppler is unavailable."""
    if fitz is None:
        raise RuntimeError("PyMuPDF is not installed")

    images = []
    zoom = dpi / 72.0
    matrix = fitz.Matrix(zoom, zoom)

    with fitz.open(pdf_path) as doc:
        for page in doc:
            pix = page.get_pixmap(matrix=matrix, alpha=False)
            image = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
            images.append(image)

    return images


def _ocr_pages(pages, ocr_language):
    """Run OCR over pages using chosen language when available."""
    text_chunks = []
    for page in pages:
        if ocr_language:
            text_chunks.append(pytesseract.image_to_string(page, lang=ocr_language))
        else:
            text_chunks.append(pytesseract.image_to_string(page))
    return "".join(text_chunks)


def _extract_text_from_pdf(pdf_path, ocr_language):
    """Extract OCR text from a PDF by trying multiple render backends."""
    try:
        pages = _pdf_pages_with_pdf2image(pdf_path)
    except Exception as pdf2image_error:
        try:
            pages = _pdf_pages_with_pymupdf(pdf_path)
        except Exception as fallback_error:
            raise RuntimeError(
                "OCR preprocessing failed. "
                "Install poppler (in PATH or POPPLER_PATH) or install PyMuPDF. "
                f"pdf2image error: {pdf2image_error}; fallback error: {fallback_error}"
            ) from fallback_error

    return _ocr_pages(pages, ocr_language)


def _build_prompt(text):
    prompt_path = Path(PROMPT_FILE)
    if not prompt_path.exists():
        raise RuntimeError(f"Prompt file not found: {prompt_path}")

    template = prompt_path.read_text(encoding="utf-8").strip()
    if not template:
        raise RuntimeError(f"Prompt file is empty: {prompt_path}")

    if "{text}" not in template:
        raise RuntimeError(
            f"Prompt file must contain the placeholder '{{text}}': {prompt_path}"
        )

    return template.replace("{text}", text)


def _strip_markdown_code_fences(value: str):
    cleaned = value.strip()
    had_fences = False

    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].strip().startswith("```"):
            had_fences = True
            lines = lines[1:]

        if lines and lines[-1].strip().startswith("```"):
            had_fences = True
            lines = lines[:-1]

        cleaned = "\n".join(lines).strip()

    return cleaned, had_fences


def _prepare_json_response(value: str):
    cleaned, had_fences = _strip_markdown_code_fences(value)

    try:
        parsed = json.loads(cleaned)
        normalized = json.dumps(parsed, ensure_ascii=False, indent=2)
        return normalized, True, had_fences, None
    except json.JSONDecodeError as error:
        return cleaned, False, had_fences, str(error)


def extract_text_for_pdf(pdf_path: str, log: Callable[[str], None] = print):
    """Extract OCR text for a single PDF file."""
    if not Path(pdf_path).exists():
        raise RuntimeError(f"PDF file not found: {pdf_path}")

    ocr_language, available_languages = _select_ocr_language()
    if ocr_language != "deu":
        available = ", ".join(sorted(available_languages))
        if ocr_language:
            log(
                "WARNING: OCR language 'deu' not installed, "
                f"using '{ocr_language}' instead. Available: {available}"
            )
        else:
            log(
                "WARNING: OCR language 'deu' not installed and no fallback selected. "
                f"Available: {available}"
            )

    return _extract_text_from_pdf(pdf_path, ocr_language)


def process_pdfs(
    inbox: str = "inbox",
    processed: str = "processed",
    output: str = "output",
    ollama_url: Optional[str] = None,
    ollama_model: Optional[str] = None,
    log: Callable[[str], None] = print,
):
    ollama_url = ollama_url or OLLAMA_URL
    ollama_model = ollama_model or OLLAMA_MODEL
    stats = {
        "total": 0,
        "processed": 0,
        "failed": 0,
        "json_valid": 0,
        "json_invalid": 0,
        "fences_removed": 0,
    }

    for folder in [inbox, processed, output]:
        os.makedirs(folder, exist_ok=True)

    pdf_files = [f for f in os.listdir(inbox) if f.lower().endswith(".pdf")]
    stats["total"] = len(pdf_files)
    if not pdf_files:
        log("INFO: No PDF files found in inbox.")
        return stats

    try:
        ocr_language, available_languages = _select_ocr_language()
    except Exception as error:
        log(f"WARNING: OCR setup failed: {error}")
        stats["failed"] = stats["total"]
        return stats

    if ocr_language != "deu":
        available = ", ".join(sorted(available_languages))
        if ocr_language:
            log(
                "WARNING: OCR language 'deu' not installed, "
                f"using '{ocr_language}' instead. Available: {available}"
            )
        else:
            log(
                "WARNING: OCR language 'deu' not installed and no fallback selected. "
                f"Available: {available}"
            )

    for filename in pdf_files:
        pdf_path = os.path.join(inbox, filename)
        log(f"INFO: Processing {filename}...")

        try:
            with open(pdf_path, "rb") as test_file:
                test_file.read(10)
        except PermissionError:
            log(f"WARNING: Access denied, cannot read {filename}. Skipping.")
            stats["failed"] += 1
            continue

        try:
            text = _extract_text_from_pdf(pdf_path, ocr_language)
        except Exception as error:
            log(f"WARNING: OCR failed for {filename}: {error}")
            stats["failed"] += 1
            continue

        prompt = _build_prompt(text)

        try:
            response = requests.post(
                ollama_url,
                json={
                    "model": ollama_model,
                    "prompt": prompt,
                    "stream": False,
                },
                timeout=120,
            )
            if not response.ok:
                log(
                    f"WARNING: Ollama API HTTP {response.status_code}: "
                    f"{response.text[:300]}"
                )
                stats["failed"] += 1
                continue
            model_response = response.json().get("response", "")
        except Exception as error:
            log(f"WARNING: Ollama API error: {error}")
            stats["failed"] += 1
            continue

        response_text, is_valid_json, had_fences, json_error = _prepare_json_response(
            model_response
        )

        if had_fences:
            stats["fences_removed"] += 1
            log(f"INFO: Removed markdown code fences from {filename}.")

        if is_valid_json:
            stats["json_valid"] += 1
            log(f"OK: JSON valid for {filename}.")
        else:
            stats["json_invalid"] += 1
            log(f"WARNING: JSON invalid for {filename}: {json_error}")

        output_path = os.path.join(output, f"{filename}.json")
        try:
            with open(output_path, "w", encoding="utf-8") as outfile:
                outfile.write(response_text)
        except PermissionError:
            log(f"WARNING: Access denied, cannot write {output_path}. Skipping.")
            stats["failed"] += 1
            continue

        processed_path = os.path.join(processed, filename)
        try:
            shutil.move(pdf_path, processed_path)
        except PermissionError:
            log(f"WARNING: Access denied, cannot move {pdf_path}. Skipping.")
            stats["failed"] += 1
            continue

        stats["processed"] += 1
        log(f"OK: Processed {filename}")

    log(
        "INFO: Finished. "
        f"Total={stats['total']}, Processed={stats['processed']}, Failed={stats['failed']}, "
        f"JSON valid={stats['json_valid']}, JSON invalid={stats['json_invalid']}, "
        f"Fences removed={stats['fences_removed']}"
    )
    return stats


if __name__ == "__main__":
    process_pdfs(log=print)
    print("Done.")
