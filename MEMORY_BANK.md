# Memory Bank

## Project Goal
Build a local-first desktop workflow that converts Swiss tax-related PDFs into structured JSON and helps track required filing documents.

## Current State
- OCR pipeline works for PDFs via `pdf2image` and falls back to `PyMuPDF`.
- Tesseract language selection prefers `deu`, then `eng`.
- Prompt is externalized and required: `prompts/invoice_prompt.txt` with `{text}` placeholder.
- Ollama response is sanitized (markdown fences removed) and JSON-validated.
- GUI provides:
  - run/upload/scan actions
  - logs
  - results list + JSON preview + validation status
  - prerequirements tab with clickable checklist persisted to markdown
  - auto-check after scan using OCR + LLM checklist matching

## Key Files
- `script.py`: processing + OCR + prompt handling + JSON validation
- `gui.py`: UX and workflow orchestration
- `prompts/invoice_prompt.txt`: extraction instructions
- `prerequirements_steuererklaerung_ch.md`: checklist source of truth
- `requirements.txt`: runtime dependencies

## Data Flow
1. Input PDF arrives in `inbox/` (upload or scan).
2. OCR text extracted.
3. Prompt template populated and sent to Ollama.
4. Response cleaned/validated and written to `output/<file>.json`.
5. Original PDF moved to `processed/`.
6. For scans, OCR text can trigger auto-check of checklist items.

## Known Constraints
- Requires local OCR toolchain (Tesseract; Poppler optional).
- Auto-check quality depends on OCR quality + model output format.
- GitHub repo creation depends on valid `gh` authentication.

## Next Improvements
- Add configurable confidence threshold for auto-check.
- Add per-item evidence preview for auto-checked checklist changes.
- Add export of checklist status as JSON/CSV.
- Add unit tests for fence stripping + checklist parsing.
