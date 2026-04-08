import json
import os
import queue
import re
import shutil
import subprocess
import threading
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, scrolledtext, ttk

import requests
from PIL import Image, ImageSequence

from script import OLLAMA_MODEL, OLLAMA_URL, extract_text_for_pdf, process_pdfs

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
PREREQUIREMENTS_FILE = "prerequirements_steuererklaerung_ch.md"
CHECKLIST_PATTERN = re.compile(r"^(\s*)- \[([ xX])\] (.+)$")


class TaxOcrGui(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Paperless Ollama Tax OCR")
        self.geometry("1120x800")
        self.minsize(980, 700)

        self.log_queue = queue.Queue()
        self.worker_thread = None
        self.auto_thread = None

        self.inbox_var = tk.StringVar(value="inbox")
        self.processed_var = tk.StringVar(value="processed")
        self.output_var = tk.StringVar(value="output")
        self.ollama_url_var = tk.StringVar(value=OLLAMA_URL)
        self.ollama_model_var = tk.StringVar(value=OLLAMA_MODEL)
        self.status_var = tk.StringVar(value="Ready")

        self.prereq_path = Path(__file__).resolve().with_name(PREREQUIREMENTS_FILE)
        self.prereq_info_var = tk.StringVar(value="")
        self.prereq_checklist_info_var = tk.StringVar(value="")
        self.results_info_var = tk.StringVar(value="")

        self.result_paths = []
        self.prereq_lines = []
        self.prereq_items = []

        self._build_ui()
        self._load_prerequirements_text()
        self._load_results_list()

    def _build_ui(self):
        main = ttk.Frame(self, padding=16)
        main.pack(fill="both", expand=True)

        header = ttk.Label(
            main,
            text="OCR + Ollama Tax Extractor",
            font=("Segoe UI", 15, "bold"),
        )
        header.grid(row=0, column=0, columnspan=4, sticky="w", pady=(0, 12))

        self._add_path_row(main, 1, "Inbox", self.inbox_var)
        self._add_path_row(main, 2, "Processed", self.processed_var)
        self._add_path_row(main, 3, "Output", self.output_var)

        ttk.Label(main, text="Ollama URL").grid(row=4, column=0, sticky="w", pady=(12, 4))
        ttk.Entry(main, textvariable=self.ollama_url_var).grid(
            row=4, column=1, columnspan=3, sticky="ew", pady=(12, 4)
        )

        ttk.Label(main, text="Ollama Model").grid(row=5, column=0, sticky="w", pady=(4, 8))
        ttk.Entry(main, textvariable=self.ollama_model_var).grid(
            row=5, column=1, columnspan=3, sticky="ew", pady=(4, 8)
        )

        controls = ttk.Frame(main)
        controls.grid(row=6, column=0, columnspan=4, sticky="ew", pady=(6, 10))

        self.run_button = ttk.Button(controls, text="Run Processing", command=self._start_processing)
        self.run_button.pack(side="left")

        self.upload_button = ttk.Button(controls, text="Upload Documents", command=self._upload_documents)
        self.upload_button.pack(side="left", padx=(8, 0))

        self.scan_button = ttk.Button(controls, text="Scan Document", command=self._scan_document)
        self.scan_button.pack(side="left", padx=(8, 0))

        self.prereq_button = ttk.Button(
            controls,
            text="Open Prerequirements File",
            command=self._open_prerequirements,
        )
        self.prereq_button.pack(side="left", padx=(8, 0))

        ttk.Label(controls, textvariable=self.status_var).pack(side="left", padx=(12, 0))

        notebook = ttk.Notebook(main)
        notebook.grid(row=7, column=0, columnspan=4, sticky="nsew")

        logs_tab = ttk.Frame(notebook, padding=8)
        results_tab = ttk.Frame(notebook, padding=8)
        prereq_tab = ttk.Frame(notebook, padding=8)

        notebook.add(logs_tab, text="Run Logs")
        notebook.add(results_tab, text="Results")
        notebook.add(prereq_tab, text="Prerequirements")

        self.log_view = scrolledtext.ScrolledText(logs_tab, wrap="word", height=28, state="disabled")
        self.log_view.pack(fill="both", expand=True)

        results_controls = ttk.Frame(results_tab)
        results_controls.pack(fill="x", pady=(0, 8))

        ttk.Button(results_controls, text="Refresh", command=self._load_results_list).pack(side="left")
        ttk.Button(results_controls, text="Open Output Folder", command=self._open_output_folder).pack(
            side="left", padx=(8, 0)
        )
        ttk.Label(results_controls, textvariable=self.results_info_var).pack(side="left", padx=(12, 0))

        results_body = ttk.Frame(results_tab)
        results_body.pack(fill="both", expand=True)

        left = ttk.Frame(results_body)
        left.pack(side="left", fill="y")

        ttk.Label(left, text="Output JSON files").pack(anchor="w")

        self.results_listbox = tk.Listbox(left, width=42, exportselection=False)
        self.results_listbox.pack(fill="y", expand=True, padx=(0, 8), pady=(4, 0))
        self.results_listbox.bind("<<ListboxSelect>>", self._on_result_selected)

        right = ttk.Frame(results_body)
        right.pack(side="left", fill="both", expand=True)

        self.result_preview = scrolledtext.ScrolledText(right, wrap="word", height=28, state="disabled")
        self.result_preview.pack(fill="both", expand=True)

        prereq_controls = ttk.Frame(prereq_tab)
        prereq_controls.pack(fill="x", pady=(0, 8))

        ttk.Button(prereq_controls, text="Reload", command=self._load_prerequirements_text).pack(
            side="left"
        )
        ttk.Button(prereq_controls, text="Open File", command=self._open_prerequirements).pack(
            side="left", padx=(8, 0)
        )
        ttk.Label(prereq_controls, textvariable=self.prereq_info_var).pack(side="left", padx=(12, 0))

        ttk.Label(prereq_tab, text="Checklist (click to check/uncheck):").pack(anchor="w")

        checklist_container = ttk.Frame(prereq_tab)
        checklist_container.pack(fill="both", expand=True, pady=(4, 8))

        self.prereq_canvas = tk.Canvas(checklist_container, highlightthickness=0)
        self.prereq_scrollbar = ttk.Scrollbar(
            checklist_container, orient="vertical", command=self.prereq_canvas.yview
        )
        self.prereq_canvas.configure(yscrollcommand=self.prereq_scrollbar.set)

        self.prereq_canvas.pack(side="left", fill="both", expand=True)
        self.prereq_scrollbar.pack(side="right", fill="y")

        self.prereq_checklist_frame = ttk.Frame(self.prereq_canvas)
        self.prereq_window_id = self.prereq_canvas.create_window(
            (0, 0), window=self.prereq_checklist_frame, anchor="nw"
        )

        self.prereq_checklist_frame.bind("<Configure>", self._on_prereq_frame_configure)
        self.prereq_canvas.bind("<Configure>", self._on_prereq_canvas_configure)

        ttk.Label(prereq_tab, textvariable=self.prereq_checklist_info_var).pack(anchor="w", pady=(0, 6))

        ttk.Label(prereq_tab, text="Raw markdown preview:").pack(anchor="w")
        self.prereq_view = scrolledtext.ScrolledText(prereq_tab, wrap="word", height=10, state="disabled")
        self.prereq_view.pack(fill="x", expand=False)

        main.columnconfigure(1, weight=1)
        main.rowconfigure(7, weight=1)

    def _add_path_row(self, parent, row, label, variable):
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", pady=4)
        ttk.Entry(parent, textvariable=variable).grid(row=row, column=1, columnspan=2, sticky="ew", pady=4)
        ttk.Button(
            parent,
            text="Browse",
            command=lambda v=variable: self._browse_directory(v),
            width=10,
        ).grid(row=row, column=3, sticky="e", padx=(8, 0), pady=4)

    def _browse_directory(self, variable):
        start_dir = variable.get() or "."
        selected = filedialog.askdirectory(initialdir=start_dir)
        if selected:
            variable.set(selected)

    def _append_log(self, message):
        self.log_view.configure(state="normal")
        self.log_view.insert("end", f"{message}\n")
        self.log_view.see("end")
        self.log_view.configure(state="disabled")

    def _set_prereq_text(self, text):
        self.prereq_view.configure(state="normal")
        self.prereq_view.delete("1.0", "end")
        self.prereq_view.insert("1.0", text)
        self.prereq_view.configure(state="disabled")

    def _set_result_text(self, text):
        self.result_preview.configure(state="normal")
        self.result_preview.delete("1.0", "end")
        self.result_preview.insert("1.0", text)
        self.result_preview.configure(state="disabled")

    def _on_prereq_frame_configure(self, _event):
        self.prereq_canvas.configure(scrollregion=self.prereq_canvas.bbox("all"))

    def _on_prereq_canvas_configure(self, event):
        self.prereq_canvas.itemconfigure(self.prereq_window_id, width=event.width)

    def _parse_prereq_items(self, lines):
        items = []
        for line_index, line in enumerate(lines):
            match = CHECKLIST_PATTERN.match(line)
            if not match:
                continue
            indent, marker, text = match.groups()
            items.append(
                {
                    "id": len(items) + 1,
                    "line_index": line_index,
                    "indent": indent,
                    "text": text.strip(),
                    "checked": marker.lower() == "x",
                    "var": None,
                }
            )
        return items

    def _update_prereq_labels(self):
        total = len(self.prereq_items)
        checked = sum(1 for item in self.prereq_items if item["checked"])
        self.prereq_info_var.set(f"Loaded: {self.prereq_path.name}")
        self.prereq_checklist_info_var.set(f"Checked {checked}/{total}")

    def _render_prereq_checklist(self):
        for child in self.prereq_checklist_frame.winfo_children():
            child.destroy()

        if not self.prereq_items:
            ttk.Label(
                self.prereq_checklist_frame,
                text="No checklist entries found (expected lines like '- [ ] ...').",
            ).pack(anchor="w", padx=4, pady=4)
            self._update_prereq_labels()
            return

        for item in self.prereq_items:
            var = tk.BooleanVar(value=item["checked"])
            item["var"] = var
            checkbox = tk.Checkbutton(
                self.prereq_checklist_frame,
                text=f"{item['id']}. {item['text']}",
                variable=var,
                anchor="w",
                justify="left",
                wraplength=900,
                command=lambda target=item: self._on_prereq_toggle(target),
            )
            checkbox.pack(fill="x", anchor="w", padx=4, pady=2)

        self._update_prereq_labels()

    def _save_prereq_file(self):
        content = "\n".join(self.prereq_lines).rstrip() + "\n"
        self.prereq_path.write_text(content, encoding="utf-8")
        self._set_prereq_text(content)
        self._update_prereq_labels()

    def _set_item_checked(self, item, checked):
        item["checked"] = checked
        marker = "x" if checked else " "
        self.prereq_lines[item["line_index"]] = f"{item['indent']}- [{marker}] {item['text']}"
        if item.get("var") is not None:
            item["var"].set(checked)

    def _on_prereq_toggle(self, item):
        try:
            checked = bool(item["var"].get()) if item.get("var") is not None else item["checked"]
            self._set_item_checked(item, checked)
            self._save_prereq_file()
            status_text = "checked" if checked else "unchecked"
            self._append_log(f"INFO: Prerequirement {item['id']} {status_text}: {item['text']}")
        except Exception as error:
            self._append_log(f"ERROR: Could not update prerequirements: {error}")

    def _load_prerequirements_text(self):
        if not self.prereq_path.exists():
            self.prereq_lines = []
            self.prereq_items = []
            self._set_prereq_text("Prerequirements file not found.")
            self.prereq_info_var.set("File missing")
            self.prereq_checklist_info_var.set("Checked 0/0")
            self._render_prereq_checklist()
            self._append_log(f"WARNING: Missing prerequirements file: {self.prereq_path.name}")
            return

        try:
            text = self.prereq_path.read_text(encoding="utf-8")
            self.prereq_lines = text.splitlines()
            self.prereq_items = self._parse_prereq_items(self.prereq_lines)
            self._set_prereq_text(text)
            self._render_prereq_checklist()
        except Exception as error:
            self.prereq_lines = []
            self.prereq_items = []
            self._set_prereq_text(f"Could not load prerequirements:\n{error}")
            self.prereq_info_var.set("Load failed")
            self.prereq_checklist_info_var.set("Checked 0/0")
            self._append_log(f"ERROR: Could not load prerequirements file: {error}")

    def _resolve_path(self, path_text):
        path = Path(path_text.strip() or ".")
        if not path.is_absolute():
            path = Path.cwd() / path
        return path.resolve()

    def _ensure_directory(self, path_text):
        path = self._resolve_path(path_text)
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _next_free_path(self, target_path):
        if not target_path.exists():
            return target_path

        stem = target_path.stem
        suffix = target_path.suffix
        parent = target_path.parent

        counter = 1
        while True:
            candidate = parent / f"{stem}_{counter}{suffix}"
            if not candidate.exists():
                return candidate
            counter += 1

    def _strip_fences_for_preview(self, value):
        cleaned = value.strip()
        if not cleaned.startswith("```"):
            return value, False

        lines = cleaned.splitlines()
        if lines and lines[0].strip().startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]

        return "\n".join(lines).strip(), True

    def _build_preview_text(self, path):
        raw = path.read_text(encoding="utf-8")
        without_fences, had_fences = self._strip_fences_for_preview(raw)

        validity_line = "JSON status: INVALID"
        try:
            parsed = json.loads(without_fences)
            formatted = json.dumps(parsed, ensure_ascii=False, indent=2)
            validity_line = "JSON status: VALID"
            body = formatted
        except Exception as error:
            body = without_fences
            validity_line = f"JSON status: INVALID ({error})"

        fence_line = "Markdown fences: FOUND and removed for preview" if had_fences else "Markdown fences: none"

        header = f"File: {path.name}\n{validity_line}\n{fence_line}\n\n"
        return header + body

    def _load_results_list(self):
        output_dir = self._resolve_path(self.output_var.get())
        if not output_dir.exists():
            self.result_paths = []
            self.results_listbox.delete(0, "end")
            self.results_info_var.set("Output folder not found")
            self._set_result_text("No output folder found.")
            return

        files = sorted(output_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        self.result_paths = files

        self.results_listbox.delete(0, "end")
        for file_path in files:
            self.results_listbox.insert("end", file_path.name)

        self.results_info_var.set(f"{len(files)} result file(s)")

        if files:
            self.results_listbox.selection_set(0)
            self._show_result(0)
        else:
            self._set_result_text("No result files found in output folder.")

    def _show_result(self, index):
        if index < 0 or index >= len(self.result_paths):
            return

        target = self.result_paths[index]
        try:
            preview = self._build_preview_text(target)
            self._set_result_text(preview)
        except Exception as error:
            self._set_result_text(f"Could not read result file:\n{error}")

    def _on_result_selected(self, _event):
        selection = self.results_listbox.curselection()
        if not selection:
            return
        self._show_result(selection[0])

    def _open_output_folder(self):
        try:
            output_dir = self._ensure_directory(self.output_var.get())
            os.startfile(output_dir)  # type: ignore[attr-defined]
        except Exception as error:
            self._append_log(f"ERROR: Could not open output folder: {error}")

    def _convert_image_to_pdf(self, image_path, pdf_path):
        with Image.open(image_path) as image:
            frames = []
            for frame in ImageSequence.Iterator(image):
                frames.append(frame.convert("RGB"))

            if not frames:
                raise RuntimeError(f"No readable frames in {image_path}")

            first = frames[0]
            rest = frames[1:]
            first.save(pdf_path, format="PDF", save_all=True, append_images=rest)

    def _upload_documents(self):
        files = filedialog.askopenfilenames(
            title="Select documents to upload",
            filetypes=[
                ("Supported files", "*.pdf *.png *.jpg *.jpeg *.tif *.tiff *.bmp *.webp"),
                ("PDF", "*.pdf"),
                ("Images", "*.png *.jpg *.jpeg *.tif *.tiff *.bmp *.webp"),
                ("All files", "*.*"),
            ],
        )

        if not files:
            return

        inbox_dir = self._ensure_directory(self.inbox_var.get())
        imported = 0

        for file_path in files:
            source = Path(file_path)
            ext = source.suffix.lower()

            try:
                if ext == ".pdf":
                    destination = self._next_free_path(inbox_dir / source.name)
                    shutil.copy2(source, destination)
                    imported += 1
                    self._append_log(f"OK: Imported PDF -> {destination.name}")
                elif ext in IMAGE_EXTENSIONS:
                    destination = self._next_free_path(inbox_dir / f"{source.stem}.pdf")
                    self._convert_image_to_pdf(source, destination)
                    imported += 1
                    self._append_log(f"OK: Imported image as PDF -> {destination.name}")
                else:
                    self._append_log(f"WARNING: Unsupported file skipped -> {source.name}")
            except Exception as error:
                self._append_log(f"ERROR: Failed to import {source.name}: {error}")

        self.status_var.set(f"Imported {imported} document(s)")

    def _run_wia_scan(self, output_image_path):
        output_literal = str(output_image_path).replace("'", "''")
        powershell_script = (
            "$ErrorActionPreference='Stop';"
            "$dialog=New-Object -ComObject WIA.CommonDialog;"
            "$device=$dialog.ShowSelectDevice(1,$true,$false);"
            "if ($null -eq $device) { Write-Output 'SCAN_CANCELLED'; exit 2 };"
            "$item=$device.Items.Item(1);"
            "$image=$dialog.ShowTransfer($item);"
            f"$image.SaveFile('{output_literal}');"
            f"Write-Output '{output_literal}';"
        )

        result = subprocess.run(
            ["powershell", "-NoProfile", "-Command", powershell_script],
            capture_output=True,
            text=True,
            timeout=300,
        )

        if result.returncode == 2:
            return "cancelled", "Scan cancelled by user."
        if result.returncode != 0:
            error_text = (result.stderr or result.stdout or "Unknown scanner error").strip()
            return "error", error_text

        if not output_image_path.exists():
            return "error", "Scanner did not produce an output file."

        return "ok", str(output_image_path)

    def _build_auto_check_prompt(self, ocr_text, checklist_items):
        checklist_json = json.dumps(checklist_items, ensure_ascii=False, indent=2)
        ocr_excerpt = ocr_text[:12000]
        return (
            "Du bekommst OCR-Text eines gescannten Steuerdokuments und eine Checkliste. "
            "Waehle nur Punkte mit klarer, expliziter Evidenz im Text. "
            "Wenn unsicher, nicht abhaken.\n\n"
            "Antwort ausschliesslich als JSON mit diesem Schema:\n"
            "{\n"
            "  \"check_ids\": [1, 2],\n"
            "  \"reasons\": {\"1\": \"kurzer Grund\"}\n"
            "}\n\n"
            f"Checkliste:\n{checklist_json}\n\n"
            f"OCR-Text:\n{ocr_excerpt}"
        )

    def _parse_auto_check_response(self, raw_text, valid_ids):
        cleaned, _ = self._strip_fences_for_preview(raw_text)
        parsed = json.loads(cleaned)

        ids = []
        reasons = {}

        if isinstance(parsed, dict):
            candidate_ids = parsed.get("check_ids", [])
            if isinstance(candidate_ids, list):
                for value in candidate_ids:
                    try:
                        ids.append(int(value))
                    except Exception:
                        pass

            candidate_reasons = parsed.get("reasons", {})
            if isinstance(candidate_reasons, dict):
                for key, value in candidate_reasons.items():
                    try:
                        reason_id = int(key)
                    except Exception:
                        continue
                    reasons[reason_id] = str(value)

            matches = parsed.get("matches")
            if isinstance(matches, list):
                for match in matches:
                    if isinstance(match, dict) and "id" in match:
                        try:
                            ids.append(int(match["id"]))
                        except Exception:
                            pass
        elif isinstance(parsed, list):
            for value in parsed:
                try:
                    ids.append(int(value))
                except Exception:
                    pass

        deduped = sorted({item_id for item_id in ids if item_id in valid_ids})
        filtered_reasons = {item_id: reasons[item_id] for item_id in deduped if item_id in reasons}
        return deduped, filtered_reasons

    def _start_auto_prereq_check(self, pdf_path):
        if self.auto_thread and self.auto_thread.is_alive():
            self._append_log("WARNING: Auto-check is already running.")
            return

        checklist_snapshot = [
            {"id": item["id"], "text": item["text"]}
            for item in self.prereq_items
            if not item["checked"]
        ]

        if not checklist_snapshot:
            self._append_log("INFO: All prerequirement items are already checked.")
            return

        ollama_url = self.ollama_url_var.get().strip() or OLLAMA_URL
        ollama_model = self.ollama_model_var.get().strip() or OLLAMA_MODEL

        self.status_var.set("Analyzing scan...")
        self._append_log("INFO: Auto-check started for scanned document...")

        self.auto_thread = threading.Thread(
            target=self._auto_check_worker,
            args=(str(pdf_path), checklist_snapshot, ollama_url, ollama_model),
            daemon=True,
        )
        self.auto_thread.start()
        self.after(120, self._drain_queue)

    def _auto_check_worker(self, pdf_path, checklist_snapshot, ollama_url, ollama_model):
        def qlog(message):
            self.log_queue.put(("log", message))

        try:
            ocr_text = extract_text_for_pdf(pdf_path, log=qlog)
            prompt = self._build_auto_check_prompt(ocr_text, checklist_snapshot)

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
                qlog(
                    f"WARNING: Auto-check Ollama HTTP {response.status_code}: "
                    f"{response.text[:300]}"
                )
                self.log_queue.put(("auto_check_result", {"ids": [], "reasons": {}, "source": pdf_path}))
                return

            model_text = response.json().get("response", "")
            valid_ids = {item["id"] for item in checklist_snapshot}

            try:
                ids, reasons = self._parse_auto_check_response(model_text, valid_ids)
            except Exception as error:
                qlog(f"WARNING: Auto-check response was not valid JSON: {error}")
                ids, reasons = [], {}

            self.log_queue.put(
                (
                    "auto_check_result",
                    {
                        "ids": ids,
                        "reasons": reasons,
                        "source": Path(pdf_path).name,
                    },
                )
            )
        except Exception as error:
            self.log_queue.put(("auto_check_error", str(error)))

    def _apply_auto_check_result(self, payload):
        ids = payload.get("ids", [])
        reasons = payload.get("reasons", {})
        source = payload.get("source", "document")

        if not ids:
            self._append_log(f"INFO: Auto-check found no confident match for {source}.")
            self.status_var.set("Scan imported")
            return

        changed = 0
        for item_id in ids:
            if item_id < 1 or item_id > len(self.prereq_items):
                continue

            item = self.prereq_items[item_id - 1]
            if item["checked"]:
                continue

            self._set_item_checked(item, True)
            changed += 1

            reason = reasons.get(item_id)
            if reason:
                self._append_log(f"INFO: Auto-checked #{item_id} ({item['text']}) - {reason}")
            else:
                self._append_log(f"INFO: Auto-checked #{item_id} ({item['text']})")

        if changed > 0:
            try:
                self._save_prereq_file()
                self.status_var.set(f"Auto-checked {changed} item(s)")
            except Exception as error:
                self._append_log(f"ERROR: Could not save auto-check updates: {error}")
                self.status_var.set("Scan imported")
        else:
            self.status_var.set("Scan imported")

    def _scan_document(self):
        inbox_dir = self._ensure_directory(self.inbox_var.get())
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        image_output = self._next_free_path(inbox_dir / f"scan_{timestamp}.jpg")

        self.status_var.set("Scanning...")
        self._append_log("INFO: Starting scanner dialog (WIA)...")

        status, payload = self._run_wia_scan(image_output)

        if status == "cancelled":
            self.status_var.set("Scan cancelled")
            self._append_log("INFO: Scan cancelled.")
            return

        if status == "error":
            self.status_var.set("Scan failed")
            self._append_log(f"ERROR: Scan failed: {payload}")
            self._append_log("TIP: If no WIA scanner is available, use 'Upload Documents'.")
            return

        pdf_output = self._next_free_path(inbox_dir / f"{image_output.stem}.pdf")

        try:
            self._convert_image_to_pdf(image_output, pdf_output)
            image_output.unlink(missing_ok=True)
            self._append_log(f"OK: Scan saved as PDF -> {pdf_output.name}")
            self.status_var.set("Scan imported")
            self._start_auto_prereq_check(pdf_output)
        except Exception as error:
            self._append_log(f"ERROR: Scan conversion failed: {error}")
            self.status_var.set("Scan failed")

    def _open_prerequirements(self):
        if not self.prereq_path.exists():
            self._append_log(f"WARNING: Missing prerequirements file: {self.prereq_path.name}")
            return

        try:
            os.startfile(self.prereq_path)  # type: ignore[attr-defined]
            self._append_log(f"INFO: Opened {self.prereq_path.name}")
        except Exception as error:
            self._append_log(f"ERROR: Could not open prerequirements file: {error}")

    def _start_processing(self):
        if self.worker_thread and self.worker_thread.is_alive():
            return

        self.run_button.configure(state="disabled")
        self.status_var.set("Running...")
        self._append_log("INFO: Starting processing run...")

        args = {
            "inbox": self.inbox_var.get().strip() or "inbox",
            "processed": self.processed_var.get().strip() or "processed",
            "output": self.output_var.get().strip() or "output",
            "ollama_url": self.ollama_url_var.get().strip() or OLLAMA_URL,
            "ollama_model": self.ollama_model_var.get().strip() or OLLAMA_MODEL,
        }

        self.worker_thread = threading.Thread(target=self._worker, kwargs=args, daemon=True)
        self.worker_thread.start()
        self.after(120, self._drain_queue)

    def _worker(self, inbox, processed, output, ollama_url, ollama_model):
        def log_callback(message):
            self.log_queue.put(("log", message))

        try:
            stats = process_pdfs(
                inbox=inbox,
                processed=processed,
                output=output,
                ollama_url=ollama_url,
                ollama_model=ollama_model,
                log=log_callback,
            )
            self.log_queue.put(("done", stats))
        except Exception as error:
            self.log_queue.put(("error", str(error)))

    def _drain_queue(self):
        while True:
            try:
                event, payload = self.log_queue.get_nowait()
            except queue.Empty:
                break

            if event == "log":
                self._append_log(payload)
            elif event == "done":
                summary = (
                    f"Done. Total={payload['total']} Processed={payload['processed']} "
                    f"Failed={payload['failed']}"
                )
                if "json_valid" in payload:
                    summary += (
                        f" JSON valid={payload['json_valid']}"
                        f" JSON invalid={payload['json_invalid']}"
                        f" Fences removed={payload['fences_removed']}"
                    )
                self._append_log(summary)

                if payload.get("json_invalid", 0) > 0:
                    self.status_var.set("Done (JSON warnings)")
                else:
                    self.status_var.set("Done")

                self._load_results_list()
                self.run_button.configure(state="normal")
            elif event == "auto_check_result":
                self._apply_auto_check_result(payload)
            elif event == "auto_check_error":
                self._append_log(f"ERROR: Auto-check failed: {payload}")
                self.status_var.set("Scan imported")
            elif event == "error":
                self._append_log(f"ERROR: {payload}")
                self.status_var.set("Failed")
                self.run_button.configure(state="normal")

        processing_active = self.worker_thread and self.worker_thread.is_alive()
        auto_active = self.auto_thread and self.auto_thread.is_alive()

        if processing_active or auto_active:
            self.after(120, self._drain_queue)


def main():
    app = TaxOcrGui()
    app.mainloop()


if __name__ == "__main__":
    main()
