# Paperless Ollama Tax (CH)

Local OCR + LLM workflow for Swiss tax documents.

It can:
- import/scan documents into an `inbox`
- OCR PDFs (Tesseract + pdf2image, with PyMuPDF fallback)
- extract structured tax data via Ollama
- write JSON results to `output`
- move processed PDFs to `processed`
- validate JSON output and strip markdown code fences
- show logs, results, and a clickable prerequirements checklist in the GUI
- auto-check checklist items after scan (OCR + LLM match)

## Project Structure

- `script.py`: OCR + extraction pipeline
- `gui.py`: desktop GUI (Tkinter)
- `prompts/invoice_prompt.txt`: required extraction prompt template (`{text}` placeholder required)
- `prerequirements_steuererklaerung_ch.md`: checklist persisted by GUI toggles
- `inbox/`: incoming PDFs
- `processed/`: processed PDFs
- `output/`: extraction results (`*.json`)

## Requirements

- Python 3.11+
- Tesseract OCR installed
- Ollama running locally (or reachable URL)
- Optional: Poppler (if missing, PyMuPDF fallback is used)
- Optional for scan button: WIA-compatible scanner on Windows

## Installation

```powershell
python -m pip install -r requirements.txt
```

## Ollama

Set environment variables if needed:

```powershell
$env:OLLAMA_URL = "http://localhost:11434/api/generate"
$env:OLLAMA_MODEL = "llama3.2"
```

Make sure the model exists:

```powershell
ollama pull llama3.2
```

## Prompt File (Required)

`prompts/invoice_prompt.txt` is mandatory.
It must contain `{text}` where OCR text should be inserted.

## Run GUI

```powershell
python .\gui.py
```

GUI includes:
- `Run Processing`
- `Upload Documents`
- `Scan Document`
- `Results` tab with JSON preview/validation
- `Prerequirements` tab with clickable checklist

## Run CLI

```powershell
python .\script.py
```

## Typical Workflow

1. Upload or scan documents into `inbox`
2. Run processing
3. Review extracted JSON in `Results`
4. Track tax docs in `Prerequirements`

## Troubleshooting

- `model not found`: pull the model in Ollama and set `OLLAMA_MODEL`
- `connection refused`: Ollama is not running or URL is wrong
- OCR language warning: install `deu.traineddata` in Tesseract `tessdata`
- invalid JSON: check model response in `output` and prompt constraints

## Safety Note

This tool helps with preparation. It is not tax advice.
