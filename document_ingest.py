"""Exhaustive document extraction into the Seed Reflections archive contract."""

from __future__ import annotations

import csv
import html
import io
import json
import mimetypes
import re
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree

from archive_store import find_source_import, import_json, import_json_path, import_text, preserve_source, preserve_source_path


class _HTMLText(HTMLParser):
    """Visible text only: the contents of scripts, styles and similar elements are not document text."""
    _SKIP = {"script", "style", "noscript", "template", "svg", "head"}

    def __init__(self):
        super().__init__()
        self.parts = []
        self._skipping = 0
        self._title = None

    def handle_starttag(self, tag, attrs):
        if tag in self._SKIP:
            self._skipping += 1

    def handle_endtag(self, tag):
        if tag in self._SKIP and self._skipping:
            self._skipping -= 1

    def handle_data(self, data):
        if not self._skipping and data.strip():
            self.parts.append(data.strip())


_PRINT_NOISE_PATTERNS = (
    re.compile(r"(?im)^\s*Take your curiosity further\s*$"),
    re.compile(r"(?im)^\s*Scan to get the ChatGPT app\s*$"),
    re.compile(r"(?im)^\s*\d+\s*/\s*\d+\s*$"),
)


def _clean_pdf_page_text(text, strip_print_chrome=False):
    cleaned = str(text or "").replace("\r\n", "\n")
    if strip_print_chrome:
        for pat in _PRINT_NOISE_PATTERNS:
            cleaned = pat.sub("", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def _extract_pdf_raw_pages(content, progress_cb=None):
    """Extract per-page text using fast C-native PDFium (pypdfium2) when available, falling back to pypdf."""
    raw_pages = []
    try:
        import pypdfium2 as pdfium
    except Exception:
        pdfium = None

    if pdfium is not None:
        doc = None
        try:
            doc = pdfium.PdfDocument(content)
            total = len(doc)
            report_every = max(1, min(25, total // 20)) if total else 1
            for index in range(1, total + 1):
                page = None
                textpage = None
                try:
                    page = doc[index - 1]
                    textpage = page.get_textpage()
                    text = textpage.get_text_range() or ""
                except Exception:
                    text = ""
                finally:
                    if textpage is not None:
                        try:
                            textpage.close()
                        except Exception:
                            pass
                    if page is not None:
                        try:
                            page.close()
                        except Exception:
                            pass
                raw_pages.append((index, text))
                if progress_cb and (index == total or index % report_every == 0):
                    try:
                        progress_cb(index, total)
                    except Exception:
                        pass
            return raw_pages, total
        except Exception:
            raw_pages = []
        finally:
            if doc is not None:
                try:
                    doc.close()
                except Exception:
                    pass

    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(content))
    total = len(reader.pages)
    report_every = max(1, min(15, total // 20)) if total else 1
    for index, page in enumerate(reader.pages, 1):
        try:
            text = page.extract_text() or ""
        except Exception:
            text = ""
        raw_pages.append((index, text))
        if progress_cb and (index == total or index % report_every == 0):
            try:
                progress_cb(index, total)
            except Exception:
                pass
    return raw_pages, total


def _pdf(content, progress_cb=None):
    raw_pages, total_pages = _extract_pdf_raw_pages(content, progress_cb=progress_cb)
    # Strip repeating ChatGPT print footer noise when detected across multiple pages
    banner_hits = sum(1 for _, t in raw_pages if "Take your curiosity further" in t or "Scan to get the ChatGPT app" in t)
    strip_chrome = banner_hits >= 2
    pages = []
    unreadable = []
    chrome_only_pages = []
    for index, raw_text in raw_pages:
        text = _clean_pdf_page_text(raw_text, strip_print_chrome=strip_chrome)
        if text:
            pages.append(f"[Page {index}]\n{text}")
        elif strip_chrome and raw_text.strip():
            # Page only contained repeating ChatGPT print cover/footer chrome (e.g. page 1 QR banner)
            chrome_only_pages.append(index)
        else:
            unreadable.append(index)
    detected_content_pages = total_pages - len(chrome_only_pages)
    coverage = {
        "unit": "pages",
        "detected": detected_content_pages,
        "processed": detected_content_pages - len(unreadable),
        "unreadable": unreadable,
        "status": "complete" if not unreadable else "partial",
    }
    if chrome_only_pages:
        coverage["skipped_print_chrome_pages"] = chrome_only_pages
    return "\n\n".join(pages), coverage


def _docx(content):
    paragraphs = []
    with zipfile.ZipFile(io.BytesIO(content)) as package:
        names = [name for name in package.namelist() if name.startswith("word/") and name.endswith(".xml")]
        ordered = [name for name in ("word/document.xml", "word/footnotes.xml", "word/endnotes.xml", "word/comments.xml") if name in names]
        ordered += sorted(name for name in names if name.startswith("word/header") or name.startswith("word/footer"))
        for name in ordered:
            root = ElementTree.fromstring(package.read(name))
            text = " ".join(node.text or "" for node in root.iter() if node.tag.endswith("}t"))
            if text.strip():
                paragraphs.append(f"[{Path(name).stem}]\n{text.strip()}")
    return "\n\n".join(paragraphs), {"unit": "document_parts", "detected": len(ordered), "processed": len(paragraphs),
                                             "unreadable": [], "status": "complete" if len(ordered) == len(paragraphs) else "partial"}


def _xlsx(content):
    from openpyxl import load_workbook
    workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=False)
    sections = []
    for sheet in workbook.worksheets:
        rows = []
        for row in sheet.iter_rows(values_only=True):
            values = ["" if value is None else str(value) for value in row]
            if any(values):
                rows.append("\t".join(values))
        sections.append(f"[Sheet: {sheet.title}]\n" + "\n".join(rows))
    return "\n\n".join(sections), {"unit": "sheets", "detected": len(workbook.sheetnames), "processed": len(sections),
                                           "unreadable": [], "status": "complete"}


def _html(content):
    parser = _HTMLText()
    parser.feed(content.decode("utf-8", errors="replace"))
    return "\n".join(parser.parts)


def _rtf(content):
    value = content.decode("utf-8", errors="replace")
    value = re.sub(r"\\'[0-9a-fA-F]{2}", " ", value)
    value = re.sub(r"\\[a-zA-Z]+-?\d* ?", " ", value)
    value = value.replace("{", "").replace("}", "")
    return html.unescape(re.sub(r"\s+", " ", value)).strip()


def _zip(content):
    sections, failures, detected = [], [], 0
    with zipfile.ZipFile(io.BytesIO(content)) as package:
        for info in package.infolist():
            if info.is_dir() or info.file_size > 250 * 1024 * 1024:
                continue
            detected += 1
            try:
                child = extract_document(package.read(info), info.filename, allow_zip=False)
                sections.append(f"[File: {info.filename}]\n{child['text']}")
                if child["coverage"]["status"] != "complete":
                    failures.append(info.filename)
            except Exception:
                failures.append(info.filename)
    return "\n\n".join(sections), {"unit": "files", "detected": detected, "processed": detected - len(failures),
                                           "unreadable": failures, "status": "complete" if not failures else "partial"}


def extract_document(content, filename, allow_zip=True, progress_cb=None):
    extension = Path(filename).suffix.lower()
    if extension == ".pdf":
        text, coverage = _pdf(content, progress_cb=progress_cb)
    elif extension == ".docx":
        text, coverage = _docx(content)
    elif extension in {".xlsx", ".xlsm"}:
        text, coverage = _xlsx(content)
    elif extension in {".html", ".htm"}:
        text = _html(content); coverage = {"unit":"file", "detected":1, "processed":1, "unreadable":[], "status":"complete"}
    elif extension == ".rtf":
        text = _rtf(content); coverage = {"unit":"file", "detected":1, "processed":1, "unreadable":[], "status":"complete"}
    elif extension == ".zip" and allow_zip:
        text, coverage = _zip(content)
    elif extension in {".txt", ".md", ".csv", ".tsv", ".log", ".xml"}:
        text = content.decode("utf-8-sig", errors="replace")
        coverage = {"unit":"file", "detected":1, "processed":1, "unreadable":[], "status":"complete"}
    else:
        raise ValueError(f"Unsupported document type: {extension or 'unknown'}")
    if not text.strip():
        coverage["status"] = "partial"
        coverage["reason"] = "No readable text was extracted. OCR may be required."
    return {"text": text, "coverage": coverage}


def ingest_uploaded_bytes(filename, content):
    """Extract readable text (or structured JSON conversations) from uploaded bytes without writing to legacy stores."""
    ext = Path(filename or "").suffix.lower()
    if ext == ".json":
        try:
            data = json.loads(content.decode("utf-8-sig", errors="replace"))
            if isinstance(data, dict) and isinstance(data.get("conversations"), list):
                return {"conversations": data["conversations"], "coverage": {"unit": "conversations", "detected": len(data["conversations"]), "processed": len(data["conversations"]), "unreadable": [], "status": "complete"}}
            if isinstance(data, list) and data and isinstance(data[0], dict) and ("messages" in data[0] or "mapping" in data[0]):
                return {"conversations": data, "coverage": {"unit": "conversations", "detected": len(data), "processed": len(data), "unreadable": [], "status": "complete"}}
            return {"text": json.dumps(data, indent=2, ensure_ascii=False), "coverage": {"unit": "file", "detected": 1, "processed": 1, "unreadable": [], "status": "complete"}}
        except Exception:
            return {"text": content.decode("utf-8-sig", errors="replace"), "coverage": {"unit": "file", "detected": 1, "processed": 1, "unreadable": [], "status": "complete"}}
    return extract_document(content, filename)


def archive_coverage(conversations):
    """Derive coverage from what was actually normalized, never from a constant.

    A conversation that normalized to zero messages is reported as unreadable
    instead of being counted as processed.
    """
    items = list(conversations or [])
    unreadable = [f"{item.get('title') or 'Untitled'} ({item.get('source_id') or item.get('id')})"
                  for item in items if not item.get("depth", item.get("message_count", 0))]
    shown = unreadable[:200]
    coverage = {"unit": "archive", "detected": len(items), "processed": len(items) - len(unreadable),
                "unreadable": shown, "status": "complete" if not unreadable else "partial"}
    if unreadable:
        coverage["unreadable_count"] = len(unreadable)
        coverage["reason"] = "Some conversations contained no readable messages and were not processed."
    return coverage


def import_document(content, filename, progress_cb=None):
    existing = find_source_import(content)
    if existing:
        return {**existing, "filename": Path(filename).name}
    extension = Path(filename).suffix.lower()
    if extension == ".json":
        result = import_json(content, filename)
        coverage = archive_coverage(result["conversations"])
    else:
        extracted = extract_document(content, filename, progress_cb=progress_cb)
        coverage = extracted["coverage"]
        result = import_text(extracted["text"], Path(filename).stem, filename)
    media_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    preserve_source(result["import_id"], filename, media_type, content, coverage)
    return {**result, "coverage": coverage, "filename": Path(filename).name}


def import_document_path(path, filename, progress_cb=None):
    source = Path(path)
    if source.suffix.lower() == ".json" or Path(filename).suffix.lower() == ".json":
        result = import_json_path(source, filename)
        coverage = archive_coverage(result["conversations"])
        preserve_source_path(result["import_id"], filename, "application/json", source, coverage)
        return {**result, "coverage":coverage, "filename":Path(filename).name}
    if source.suffix.lower() == ".zip" or Path(filename).suffix.lower() == ".zip":
        import work_package_store
        wp_result = work_package_store.import_export_zip("local", source, filename, progress_cb=progress_cb)
        if wp_result is not None:
            preserve_source_path(wp_result["import_id"], filename, "application/zip", source, wp_result["coverage"])
            return wp_result
    return import_document(source.read_bytes(), filename, progress_cb=progress_cb)
