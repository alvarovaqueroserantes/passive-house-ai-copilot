"""
Shared file-processing utilities — preview generation, text extraction, PII
redaction and attachment preprocessing.

Used by the `/files/upload` endpoint (main.py) and by `preprocess_attachments`,
which is the single place where untrusted file text is prepared for model
context (PII-redacted, delimiter-wrapped and length-capped).  All extraction is
best-effort; missing optional dependencies are handled gracefully.
"""
from __future__ import annotations

import os
import struct
import zipfile
from pathlib import Path
from typing import Optional

# ── constants ────────────────────────────────────────────────────────────────────
MAX_FILE_SIZE = 10 * 1024 * 1024  # 10 MB
MAX_EXTRACT_CHARS = 10_000
_ALLOWED_EXTENSIONS = frozenset(
    {".pdf", ".xlsx", ".xls", ".xlsm", ".png", ".jpg", ".jpeg", ".csv", ".txt", ".docx"}
)

_MIME_MAP: dict[str, str] = {
    ".pdf": "application/pdf",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".xlsm": "application/vnd.ms-excel.sheet.macroEnabled.12",
    ".xls": "application/vnd.ms-excel",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".csv": "text/csv",
    ".txt": "text/plain",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


def get_mime_type(filename: str) -> str:
    """Return a MIME type for *filename* based on its extension, or
    ``application/octet-stream`` for unknown extensions."""
    ext = Path(filename).suffix.lower()
    return _MIME_MAP.get(ext, "application/octet-stream")


def allowed_extension(filename: str) -> bool:
    """Return True when *filename* has a supported extension."""
    ext = Path(filename).suffix.lower()
    return ext in _ALLOWED_EXTENSIONS


def detect_mime(file_path: str) -> str:
    """Detect the MIME type of *file_path* from its content (magic bytes).

    Falls back to ``application/octet-stream`` if no known signature is found.
    This is intentionally independent of file extension — we read the first
    few bytes and match known patterns for PDF, Office Open XML, OLE2 (.xls),
    PNG, JPEG, IFC-SPF, and plain text.
    """
    try:
        with open(file_path, "rb") as fh:
            head = fh.read(12)
    except OSError:
        return "application/octet-stream"

    if len(head) < 4:
        return "application/octet-stream"

    # PDF — starts with %PDF
    if head[:4] == b"%PDF":
        return "application/pdf"

    # PNG — 8-byte signature
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"

    # JPEG — starts with FF D8 FF
    if head[:3] == b"\xff\xd8\xff":
        return "image/jpeg"

    # Office Open XML (ZIP-based): XLSX, DOCX — starts with PK\x03\x04
    if head[:4] == b"PK\x03\x04":
        return _detect_ooxml_subtype(file_path)

    # OLE2 compound document (old .xls, .doc) — starts with D0 CF 11 E0
    if head[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        return "application/vnd.ms-excel"

    # IFC-SPF — text file, starts with "ISO-10303-21;"
    if head[:14] == b"ISO-10303-21;":
        return "application/octet-stream"  # IFC has no registered MIME

    # CSV / TXT heuristics — content is readable ASCII/UTF-8
    text_head = head.decode("utf-8", errors="replace")
    if _looks_like_csv(text_head):
        return "text/csv"

    if _is_plain_text(head):
        return "text/plain"

    return "application/octet-stream"


def _detect_ooxml_subtype(file_path: str) -> str:
    """Peek inside a ZIP-based Office file to tell XLSX from DOCX.

    Returns the appropriate MIME string or a generic fallback.
    """
    try:
        with zipfile.ZipFile(file_path, "r") as zf:
            names = zf.namelist()
    except (zipfile.BadZipFile, OSError):
        return "application/zip"

    # XLSX always contains xl/workbook.xml (or xl/workbook.bin)
    if any(n.startswith("xl/") for n in names):
        return "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

    # DOCX always contains word/document.xml
    if any(n.startswith("word/") for n in names):
        return "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

    return "application/zip"


def _looks_like_csv(head: str, min_commas: int = 2) -> bool:
    """Quick heuristic: the first 512 characters look like CSV if they contain
    at least *min_commas* commas and no binary garbage."""
    lines = head.splitlines()
    if not lines:
        return False
    # Check the first couple of lines for CSV structure
    sample = "\n".join(lines[:5])
    comma_count = sample.count(",")
    if comma_count < min_commas:
        return False
    # CSV should not have null bytes or excessive control chars
    if "\x00" in sample:
        return False
    # Count non-printable control characters (excluding \t, \r, \n)
    control_count = sum(1 for c in sample if ord(c) < 32 and c not in "\t\r\n")
    if control_count > len(sample) * 0.05:
        return False
    return True


def _is_plain_text(head: bytes) -> bool:
    """Return True when *head* looks like readable text (no null bytes,
    mostly printable)."""
    if b"\x00" in head:
        return False
    try:
        text = head.decode("utf-8")
        printable = sum(1 for c in text if c.isprintable() or c in "\t\r\n")
        return printable / max(len(text), 1) > 0.95
    except UnicodeDecodeError:
        return False


# ── preview generation ───────────────────────────────────────────────────────────

def generate_preview(file_path: str, filename: str) -> dict:
    """Return a **preview** dict for the uploaded file at *file_path*.

    The preview varies by file type:

    * PDF — first-page text (or page count)
    * XLSX / XLS — sheet names + first 5 rows of the first sheet
    * IFC — detected spaces / walls / windows counts
    * PNG / JPG — width, height, colour format
    * TXT / CSV — first 500 characters
    * DOCX — first-page paragraphs

    On any extraction error the preview carries a ``warning`` key.
    """
    ext = Path(filename).suffix.lower()

    if ext == ".pdf":
        return _preview_pdf(file_path)
    if ext in (".xlsx", ".xls", ".xlsm"):
        return _preview_xlsx(file_path)
    if ext in (".png", ".jpg", ".jpeg"):
        return _preview_image(file_path)
    if ext in (".csv", ".txt"):
        return _preview_text(file_path)
    if ext == ".docx":
        return _preview_docx(file_path)

    return {"type": "unknown", "warning": f"no preview available for {ext}"}


def extract_text(file_path: str, filename: str) -> str:
    """Extract plain-text content from *file_path*.

    Capped at ``MAX_EXTRACT_CHARS``.  Returns the empty string on any
    extraction failure.
    """
    ext = Path(filename).suffix.lower()
    try:
        text = _extract_text_inner(file_path, ext)
        if len(text) > MAX_EXTRACT_CHARS:
            text = text[:MAX_EXTRACT_CHARS] + "\n...[truncated]"
        return text
    except Exception:
        return ""


def _extract_text_inner(file_path: str, ext: str) -> str:
    """Uncapped text extraction — caller caps and catches exceptions."""
    if ext == ".pdf":
        return _preview_pdf_text(file_path)
    if ext in (".xlsx", ".xls", ".xlsm"):
        return _preview_xlsx_text(file_path)
    if ext in (".png", ".jpg", ".jpeg"):
        return _preview_image_text(file_path)
    if ext in (".csv", ".txt"):
        return _preview_text_text(file_path)
    if ext == ".docx":
        return _preview_docx_text(file_path)
    return ""


# ── per-type extractors (preview + raw text) ─────────────────────────────────────

#: WHY pypdfium2 AND NOT pymupdf, WHICH THIS USED TO IMPORT.
#:
#: PyMuPDF is AGPL-or-commercial and this is the DISTRIBUTED artefact; pypdfium2
#: is BSD-3-Clause/Apache-2.0 and wraps the same PDFium that Chrome renders PDFs
#: with. Measured 2026-09-11 over eleven real PDFs (project drawings, supplier
#: datasheets, course material) before the swap: identical page counts on 11 of
#: 11, 19,398 words against PyMuPDF's 19,589 (99.0%, per-document ratios
#: 0.92-1.04), the same metadata fields, and 0.91 s against 1.07 s.
#:
#: PyMuPDF is NOT gone from the repository and this comment must not be read as
#: saying so. `data/rag/ingest_criteria_tables.py` needs `find_tables()` and
#: `get_text("words")`, and the course ingests need `get_text("blocks")` --
#: pypdfium2 has no equivalent of any of the three. Those run offline, are not
#: distributed, and keep pymupdf through `data/rag/requirements-ingest.txt`.
#: What moved is the runtime requirement.
def _preview_pdf(file_path: str) -> dict:
    try:
        import pypdfium2 as pdfium
    except ImportError:
        return _pdf_page_count_fallback(file_path)
    try:
        doc = pdfium.PdfDocument(file_path)
        page_count = len(doc)
        text = ""
        if page_count > 0:
            text = doc[0].get_textpage().get_text_range()[:500]
        doc.close()
        return {"type": "pdf", "page_count": page_count, "text": text.strip() or None}
    except Exception as exc:
        return {"type": "pdf", "warning": f"pypdfium2 extraction failed: {exc}"}


def _pdf_page_count_fallback(file_path: str) -> dict:
    """Minimal page-count detection for PDF without a PDF library (counts ``/Type /Page``)."""
    try:
        with open(file_path, "rb") as fh:
            raw = fh.read(10_000_000)
        import re
        pages = len(re.findall(rb"/Type\s*/Page[^s]", raw))
        return {"type": "pdf", "page_count": pages or None,
                "warning": "pypdfium2 not available — page count from regex (approximate)"}
    except Exception:
        return {"type": "pdf", "warning": "could not read PDF"}


def _preview_pdf_text(file_path: str) -> str:
    try:
        import pypdfium2 as pdfium
        doc = pdfium.PdfDocument(file_path)
        parts = []
        try:
            for i in range(len(doc)):
                # Closed per page on purpose. PdfPage and PdfTextPage are
                # AutoCloseable children of the document, so `doc.close()`
                # would release them anyway -- but only at the END, which on
                # a thousand-page scan means a thousand live native handles
                # held for no reason inside one request.
                page = doc[i]
                textpage = page.get_textpage()
                try:
                    t = textpage.get_text_range()
                finally:
                    textpage.close()
                    page.close()
                if t:
                    parts.append(t)
                if sum(len(p) for p in parts) > MAX_EXTRACT_CHARS:
                    break
        finally:
            doc.close()
        return "\n".join(parts)
    except ImportError:
        return ""
    except Exception:
        return ""


def _preview_xlsx(file_path: str) -> dict:
    try:
        import openpyxl
    except ImportError:
        return {"type": "spreadsheet", "warning": "openpyxl not available"}
    try:
        wb = openpyxl.load_workbook(file_path, read_only=True, data_only=True)
        # THE CAP AND THE TRUTH TRAVEL TOGETHER.
        #
        # `sheets` has always been capped at 20 and the total was never sent, so
        # a client had no way to know it was holding a slice. Measured on the
        # reference workbook: 42 sheets, of which the client received 20 — and
        # the UI rendered "20 sheets read", which is a false statement about
        # somebody's file made by a platform whose first rule is that numbers
        # come from tools.
        #
        # `sheet_count` is the real number. A consumer that shows a count must
        # use it; the list is a sample and now says so by being shorter.
        all_sheets = wb.sheetnames
        sheet_names = all_sheets[:20]
        rows = []
        if sheet_names:
            ws = wb[sheet_names[0]]
            for i, row in enumerate(ws.iter_rows(values_only=True)):
                if i >= 5:
                    break
                rows.append([str(c) if c is not None else "" for c in row])
        wb.close()
        return {
            "type": "spreadsheet",
            "sheets": sheet_names,
            "sheet_count": len(all_sheets),
            "first_rows": rows,
        }
    except Exception as exc:
        # .xls files need xlrd; openpyxl only handles .xlsx
        return {"type": "spreadsheet",
                "warning": f"openpyxl extraction failed: {exc}. "
                           "Old .xls format may require xlrd."}


def _preview_xlsx_text(file_path: str) -> str:
    try:
        import openpyxl
        wb = openpyxl.load_workbook(file_path, read_only=True, data_only=True)
        parts = []
        for sname in wb.sheetnames[:10]:
            ws = wb[sname]
            parts.append(f"Sheet: {sname}")
            for i, row in enumerate(ws.iter_rows(values_only=True)):
                if i >= 50:
                    break
                parts.append("\t".join(str(c) if c is not None else "" for c in row))
        wb.close()
        return "\n".join(parts)
    except ImportError:
        return ""
    except Exception:
        return ""






def _preview_image(file_path: str) -> dict:
    try:
        from PIL import Image
    except ImportError:
        return {"type": "image", "warning": "Pillow not available"}
    try:
        img = Image.open(file_path)
        w, h = img.size
        return {"type": "image", "width": w, "height": h,
                "format": img.format or "unknown", "mode": img.mode}
    except Exception as exc:
        return {"type": "image", "warning": f"Pillow open failed: {exc}"}


def _preview_image_text(file_path: str) -> str:
    preview = _preview_image(file_path)
    if preview.get("warning"):
        return ""
    return f"Image: {preview.get('width')}x{preview.get('height')} {preview.get('format')}"


def _preview_text(file_path: str) -> dict:
    try:
        with open(file_path, "r", encoding="utf-8", errors="replace") as fh:
            text = fh.read(500)
        line_count = text.count("\n") + (1 if text else 0)
        return {"type": "text", "text": text, "line_count": line_count}
    except Exception as exc:
        return {"type": "text", "warning": f"read error: {exc}"}


def _preview_text_text(file_path: str) -> str:
    try:
        with open(file_path, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read(MAX_EXTRACT_CHARS)
    except Exception:
        return ""


def _preview_docx(file_path: str) -> dict:
    try:
        from docx import Document
    except ImportError:
        return {"type": "docx", "warning": "python-docx not available"}
    try:
        doc = Document(file_path)
        paragraphs = [p.text for p in doc.paragraphs if p.text.strip()]
        text = "\n\n".join(paragraphs[:5])
        return {"type": "docx", "paragraph_count": len(doc.paragraphs),
                "text": text[:500]}
    except Exception as exc:
        return {"type": "docx", "warning": f"python-docx error: {exc}"}


def _preview_docx_text(file_path: str) -> str:
    try:
        from docx import Document
        doc = Document(file_path)
        return "\n\n".join(p.text for p in doc.paragraphs if p.text.strip())
    except ImportError:
        return ""
    except Exception:
        return ""


# ── macro detection (S17-02) ─────────────────────────────────────────────────────


def detect_macros(file_path: str, filename: str) -> dict:
    """Detect VBA macros in .xlsm / .xls files WITHOUT executing them.

    Returns a dict with:
    - ``has_macros``: bool
    - ``method``: how detection was performed (e.g. "vba_archive", "oletools", "none")
    - ``warning``: human-readable warning if macros were found
    - ``details``: additional info (macro names, etc.)
    """
    ext = Path(filename).suffix.lower()

    # .xlsm — ZIP-based with a vbaProject.bin archive
    if ext == ".xlsm":
        return _detect_macros_xlsm(file_path)

    # .xls — OLE2 compound document format
    if ext == ".xls":
        return _detect_macros_xls(file_path)

    # Non-macro-enabled formats
    if ext == ".xlsx":
        return {"has_macros": False, "method": "format",
                "warning": None, "details": ".xlsx format does not support macros"}
    if ext == ".docx":
        return {"has_macros": False, "method": "format",
                "warning": None, "details": ".docx format does not support macros"}
    if ext == ".docm":
        return _detect_macros_docm(file_path)

    return {"has_macros": False, "method": "none",
            "warning": None, "details": f"Macro detection not applicable for {ext}"}


def _detect_macros_xlsm(file_path: str) -> dict:
    """Inspect .xlsm ZIP archive for xl/vbaProject.bin."""
    import zipfile
    try:
        with zipfile.ZipFile(file_path, "r") as zf:
            names = zf.namelist()
            vba_entries = [n for n in names if "vba" in n.lower()]
            has_vba = any("vbaProject.bin" in n for n in names)

            if has_vba:
                return {
                    "has_macros": True,
                    "method": "vba_archive",
                    "warning": (
                        "This .xlsm file contains VBA macros. For security, macros "
                        "are detected but NEVER executed, and a .xlsm cannot become "
                        "an analyzable project: its cached values may be "
                        "macro-tainted. Save it as .xlsx (Excel: File > Save As > "
                        ".xlsx) and re-upload to get exact results."
                    ),
                    "details": {
                        "vba_entries": vba_entries[:20],
                        "vba_entry_count": len(vba_entries),
                    },
                }
            return {"has_macros": False, "method": "vba_archive",
                    "warning": None, "details": None}
    except (zipfile.BadZipFile, OSError) as exc:
        return {"has_macros": False, "method": "error",
                "warning": f"Could not inspect .xlsm for macros: {exc}",
                "details": None}


def _detect_macros_xls(file_path: str) -> dict:
    """Inspect .xls OLE2 file for VBA storage streams.

    Tries oletools first (most reliable), falls back to raw OLE2 inspection.
    """
    # Try oletools first
    try:
        from oletools.olevba import VBA_Parser
        vbap = VBA_Parser(file_path)
        if vbap.detect_vba_macros():
            macro_names = []
            for (_, _, _, vba_filename) in vbap.extract_macros():
                macro_names.append(vba_filename)
            vbap.close()
            return {
                "has_macros": True,
                "method": "oletools",
                "warning": (
                    "This .xls file contains VBA macros. For security, macros "
                    "are detected but NEVER executed. The file will be processed "
                    "in data-only mode (formulas and macros stripped)."
                ),
                "details": {
                    "macro_count": len(macro_names),
                    "macro_names": macro_names[:20],
                },
            }
        vbap.close()
        return {"has_macros": False, "method": "oletools",
                "warning": None, "details": None}
    except ImportError:
        pass  # oletools not installed — fall through
    except Exception:
        pass  # oletools error — fall through

    # Fallback: raw OLE2 inspection for VBA storage marker
    try:
        with open(file_path, "rb") as fh:
            # Read the first 8 KB to look for VBA stream markers
            head = fh.read(8192)
        # OLE2 VBA storage markers
        vba_markers = [b"VBA", b"_VBA_PROJECT", b"PROJECT", b"PROJECTwm"]
        found = any(marker in head for marker in vba_markers)
        return {
            "has_macros": found,
            "method": "ole2_inspection",
            "warning": (
                "This .xls file contains VBA macros. For security, macros "
                "are detected but NEVER executed. The file will be processed "
                "in data-only mode (formulas and macros stripped)."
            ) if found else None,
            "details": {"method_note": "Raw OLE2 inspection (oletools not available)"} if found else None,
        }
    except OSError:
        return {"has_macros": False, "method": "error",
                "warning": "Could not read .xls file for macro inspection",
                "details": None}


def _detect_macros_docm(file_path: str) -> dict:
    """Inspect .docm ZIP archive for word/vbaProject.bin."""
    import zipfile
    try:
        with zipfile.ZipFile(file_path, "r") as zf:
            names = zf.namelist()
            vba_entries = [n for n in names if "vba" in n.lower()]
            has_vba = any("vbaData.xml" in n or "vbaProject.bin" in n for n in names)
            if has_vba:
                return {
                    "has_macros": True,
                    "method": "vba_archive",
                    "warning": (
                        "This .docm file contains VBA macros. For security, macros "
                        "are detected but NEVER executed."
                    ),
                    "details": {
                        "vba_entries": vba_entries[:20],
                        "vba_entry_count": len(vba_entries),
                    },
                }
            return {"has_macros": False, "method": "vba_archive",
                    "warning": None, "details": None}
    except (zipfile.BadZipFile, OSError):
        return {"has_macros": False, "method": "error",
                "warning": "Could not inspect .docm for macros", "details": None}


# ── PII detection & redaction (S17-03) ───────────────────────────────────────────

import logging
import re
import json

_pii_logger = logging.getLogger("arx.pii")

# ── PII patterns ─────────────────────────────────────────────────────────────────
# Email address
_RE_EMAIL = re.compile(
    r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b'
)

# Phone numbers.
#
# THIS PATTERN USED TO MATCH SPREADSHEET NUMBERS, WHICH IS MOST OF WHAT THIS
# PLATFORM READS. The old rule was "two to four groups of 2-4 digits, and at
# least 7 digits in total", and a PHPP workbook is made of exactly that:
# measured 2026-09-12 over the 247 chunks of one real project, it produced
# **1,852 matches, and the sample was entirely false** -- IEEE-754 mantissas
# (`0399999999999999`, `50450000000001`) and dimension lists
# (`1000 1000 2500 2600`, `100 170 13`). On the sentence
# `U-value 0.399999999999999 W/(m2K); areas 1000 1000 2500 2600 mm`,
# `scan_pii` reported three phone numbers.
#
# That is not a cosmetic defect: uploading a workbook is the platform's central
# action, and a PII scanner that cries wolf on every U-value teaches its reader
# to dismiss the one finding that matters.
#
# So a match now needs a POSITIVE SIGNAL that it is a phone number rather than
# merely digits: an international prefix (`+34`, `0034`), a parenthesised area
# code, or separator-delimited groups. A bare digit run no longer qualifies,
# whatever its length -- bare runs are what spreadsheets are full of. The digit
# count is bounded ABOVE as well as below (7 to 15, per ITU-T E.164), because
# a 16-digit run is a float, not a number anyone dials.
_RE_PHONE = re.compile(
    r'''(?x)
    (?<![\d.,])                      # not continuing a longer number
    (?:
        # (a) an international prefix, then groups
        (?:\+|00)\d{1,3}[\s.\-]?(?:\(?\d{1,4}\)?[\s.\-]?){1,5}\d{2,4}
      |
        # (b) a parenthesised area code, then groups
        \(\d{2,4}\)[\s.\-]?(?:\d{2,4}[\s.\-]?){1,4}\d{2,4}
      |
        # (c) separator-delimited groups. The separators are the signal, so at
        #     least two of them -- and every group is 3-4 digits, which is what
        #     separates `600-123-456` from the dimension list `100 170 13`:
        #     both are three separated groups of digits.
        #
        #     AND THE SEPARATOR MUST BE A DASH OR A DOT, NOT A SPACE, which is
        #     the rule the corpus itself dictated. With spaces allowed here,
        #     the real project still produced 96 matches in 32 chunks, and 86
        #     of them were dimension runs -- `2050 1650 890 3300`,
        #     `1000 700 800`. A phone number written with NO prefix and NO
        #     parentheses and only spaces is rare and ambiguous; a scanner that
        #     flags it flags far more data than phones, and a scanner that is
        #     always wrong gets ignored. The real phone numbers in that corpus
        #     (`+371…`, matching its Latvian supplier) carry a prefix and are
        #     caught by branch (a).
        \d{3,4}(?:[.\-]\d{3,4}){2,4}
    )
    (?!\d)(?![.,]\d)               # not the head of a longer number -- but a
                                    # SENTENCE-ending period is not a decimal
                                    # point, and rejecting it lost the existing
                                    # test case `(212) 555-0199.`
    '''
)

#: ITU-T E.164 caps a subscriber number at 15 digits. The lower bound was
#: already 7; the upper bound is what rejects a float mantissa.
_PHONE_MIN_DIGITS = 7
_PHONE_MAX_DIGITS = 15

# Physical address patterns — street number + name + city/state/postal
_RE_ADDRESS = re.compile(
    r'''(?ix)
    \b\d{1,6}\s+                    # street number
    (?:[A-Z][a-z]*\s+){1,4}         # street name words
    (?:Street|St\.?|Road|Rd\.?|Avenue|Ave\.?|Boulevard|Blvd\.?|Drive|Dr\.?|
       Lane|Ln\.?|Court|Ct\.?|Place|Pl\.?|Way|Circle|Cir\.?|Highway|Hwy\.?|
       Strasse|Straße|Gasse|Allee|Weg|Platz|Ring|
       Calle|Callejón|Avenida|Paseo|Plaza|Carretera|Camino|
       Rue|Avenue|Boulevard|Chemin|Route|Allée)\b
    '''
)

# Credit card numbers (basic PAN pattern: 13-19 digits with common grouping)
_RE_CREDIT_CARD = re.compile(
    r'\b(?:\d[ -]*?){13,19}\b'
)

# Names in metadata — common document metadata fields that may contain personal names
#: Metadata field names that carry a person, compared against `field.lower()`.
#:
#: EVERY ENTRY MUST BE LOWER-CASE, and three of them were not. The comparison at
#: the only call site is `field.lower() in _METADATA_PII_FIELDS`, so `lastAuthor`,
#: `pdf:Author` and `xmp:CreatorTool` could never match anything: no lower-cased
#: field equals a string containing capitals. Of the seven entries, four were
#: reachable, and measured against what a PDF Info dictionary actually contains
#: (`Author`, `CreationDate`, `Creator`, `ModDate`, `Producer`, `Title`) only two
#: of those ever fire. A scanner that looks for seven things and can find two is
#: worse than one that looks for two, because the list reads as coverage.
#:
#: Found 2026-09-11 while swapping the PDF backend: pypdfium2 returns the PDF's
#: own capitalisation where pymupdf lower-cased it, which is what made the
#: `.lower()` on the comparison side worth looking at.
#:
#: The XMP and legacy-spreadsheet names are kept rather than deleted: they cost
#: nothing, they document what a future caller reading richer metadata should
#: look for, and `test_every_metadata_pii_field_is_lower_case` now fails loudly
#: if one is added in a form the comparison cannot reach. The XLSX and DOCX
#: branches below do NOT use this set — they name their own attributes — so a
#: name here is only ever consulted for PDFs.
_METADATA_PII_FIELDS = frozenset({
    "author", "last_modified_by", "creator", "lastauthor",
    "dc:creator", "pdf:author", "xmp:creatortool",
})


def _is_valid_luhn(digits: str) -> bool:
    """Basic Luhn algorithm check for credit card numbers."""
    digits = digits.replace(" ", "").replace("-", "")
    if len(digits) < 13 or len(digits) > 19:
        return False
    total = 0
    reverse = digits[::-1]
    for i, ch in enumerate(reverse):
        n = int(ch)
        if i % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def scan_pii(text: str) -> list[dict]:
    """Scan *text* for PII patterns and return a list of findings.

    Each finding is a dict with:
    - ``type``: "email", "phone", "address", "credit_card"
    - ``match``: the matched text
    - ``span``: (start, end) character offsets
    """
    findings: list[dict] = []

    for match in _RE_EMAIL.finditer(text):
        findings.append({
            "type": "email",
            "match": match.group(),
            "span": (match.start(), match.end()),
        })

    for match in _RE_PHONE.finditer(text):
        raw = match.group().strip()
        digits = re.sub(r'\D', '', raw)
        # Bounded BOTH ways. Below 7 it is not a phone number; above 15 it is
        # not one either, and 16-17 digit runs are exactly what a spreadsheet
        # produces. See the pattern above for the measurement.
        if not (_PHONE_MIN_DIGITS <= len(digits) <= _PHONE_MAX_DIGITS):
            continue
        findings.append({
            "type": "phone",
            "match": raw,
            "span": (match.start(), match.end()),
        })

    for match in _RE_ADDRESS.finditer(text):
        findings.append({
            "type": "address",
            "match": match.group().strip(),
            "span": (match.start(), match.end()),
        })

    # Credit card — only flag if Luhn-valid
    for match in _RE_CREDIT_CARD.finditer(text):
        raw = match.group()
        digits_only = re.sub(r'\D', '', raw)
        if _is_valid_luhn(digits_only):
            findings.append({
                "type": "credit_card",
                "match": raw,
                "span": (match.start(), match.end()),
            })

    return findings


def redact_pii(text: str) -> tuple[str, list[dict], int]:
    """Scan *text* for PII and replace matches with [REDACTED] markers.

    Returns a tuple of:
    - ``redacted_text``: the text with PII replaced
    - ``redactions``: list of dicts describing each redaction
    - ``count``: total number of redactions made

    Redaction is performed from end-to-start (reverse span order) to preserve
    character offsets as replacements shift the text.
    """
    findings = scan_pii(text)
    if not findings:
        return text, [], 0

    # Sort by span start, descending (replace from end to start)
    findings.sort(key=lambda f: f["span"][0], reverse=True)

    redacted = text
    redactions: list[dict] = []

    for f in findings:
        start, end = f["span"]
        # Create the redaction marker
        marker = f"[REDACTED:{f['type']}]"
        if 0 <= start < end <= len(redacted):
            redacted = redacted[:start] + marker + redacted[end:]
            redactions.append({
                "type": f["type"],
                "replaced_with": marker,
                "original_length": end - start,
            })

    return redacted, redactions, len(redactions)


def redact_pii_from_extracted_text(file_path: str, filename: str) -> dict:
    """Extract text from a file, scan for PII, and return redacted text
    with a redaction audit log.

    Returns a dict:
    - ``redacted_text``: PII-safe text (ready for LLM context)
    - ``redacted_count``: number of redactions made
    - ``redactions``: list of redaction descriptions
    - ``original_length``: char count before redaction
    - ``redacted_length``: char count after redaction
    """
    # Extract raw text
    try:
        raw_text = extract_text(file_path, filename)
    except Exception:
        raw_text = ""

    if not raw_text:
        return {
            "redacted_text": "",
            "redacted_count": 0,
            "redactions": [],
            "original_length": 0,
            "redacted_length": 0,
        }

    # Also check metadata for name-PII
    metadata_pii = _extract_metadata_pii(file_path, filename)

    # Redact
    redacted_text, redactions, count = redact_pii(raw_text)

    # Add metadata redactions
    for meta_finding in metadata_pii:
        count += 1
        redactions.append({
            "type": "metadata_name",
            "field": meta_finding["field"],
            "original_value": meta_finding.get("value", ""),
            "replaced_with": "[REDACTED:name]",
        })
        # Also scrub from redacted text if it appears
        original_val = meta_finding.get("value", "")
        if original_val and original_val in redacted_text:
            redacted_text = redacted_text.replace(original_val, "[REDACTED:name]")

    # Log for audit
    if count > 0:
        _log_redaction_event(file_path, filename, count, redactions)

    return {
        "redacted_text": redacted_text,
        "redacted_count": count,
        "redactions": redactions[:50],  # cap the detail list
        "original_length": len(raw_text),
        "redacted_length": len(redacted_text),
    }


def _extract_metadata_pii(file_path: str, filename: str) -> list[dict]:
    """Extract names from document metadata fields that may contain PII."""
    ext = Path(filename).suffix.lower()
    findings: list[dict] = []

    # PDF metadata
    if ext == ".pdf":
        try:
            import pypdfium2 as pdfium
            doc = pdfium.PdfDocument(file_path)
            # pypdfium2 returns the PDF's own capitalisation (`Author`) where
            # pymupdf lower-cased it (`author`). The comparison below already
            # calls `.lower()`, so the scan is unaffected -- see
            # `_METADATA_PII_FIELDS` for the separate defect that measurement
            # exposed.
            meta = doc.get_metadata_dict()
            doc.close()
            for field, value in (meta or {}).items():
                if field and field.lower() in _METADATA_PII_FIELDS and value:
                    findings.append({"field": field, "value": str(value)})
        except ImportError:
            pass
        except Exception:
            pass

    # XLSX metadata
    if ext in (".xlsx", ".xlsm"):
        try:
            import openpyxl
            wb = openpyxl.load_workbook(file_path, read_only=True, data_only=True)
            props = wb.properties
            for attr in ("creator", "last_modified_by"):
                val = getattr(props, attr, None)
                if val:
                    findings.append({"field": attr, "value": str(val)})
            wb.close()
        except ImportError:
            pass
        except Exception:
            pass

    # DOCX metadata
    if ext == ".docx":
        try:
            from docx import Document
            doc = Document(file_path)
            props = doc.core_properties
            for attr in ("author", "last_modified_by"):
                val = getattr(props, attr, None)
                if val:
                    findings.append({"field": attr, "value": str(val)})
        except ImportError:
            pass
        except Exception:
            pass

    return findings


def _log_redaction_event(file_path: str, filename: str, count: int,
                         redactions: list[dict]) -> None:
    """Write a redaction event to the audit log."""
    try:
        _pii_logger.info(
            "PII redaction: file=%s redactions=%d types=%s",
            filename, count,
            ", ".join(sorted(set(r.get("type", "?") for r in redactions))),
        )
    except Exception:
        pass


def audit_redaction_log() -> list[dict]:
    """Return recent redaction events from the audit log (stub — real implementation
    would query a SQLite table)."""
    # In a production system this would read from a database table.
    # For now, return an empty list — the log is in the application log stream.
    return []
