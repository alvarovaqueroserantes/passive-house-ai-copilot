"""The runtime reads PDFs with pypdfium2, not PyMuPDF, and the reason is licensing.

PyMuPDF is AGPL-or-commercial and `ai-svc/` is the DISTRIBUTED artefact.
pypdfium2 is BSD-3-Clause/Apache-2.0 and wraps the same PDFium that Chrome uses.
Measured 2026-09-11 over eleven real PDFs before the swap: 11/11 identical page
counts, 19,398 words against PyMuPDF's 19,589 (99.0%, per-document ratios
0.92-1.04), the same metadata fields, 0.91 s against 1.07 s.

PyMuPDF is NOT gone from the repository, and a test asserting that would be
wrong. `data/rag/ingest_criteria_tables.py` needs `find_tables()` and
`get_text("words")`; the course ingests need `get_text("blocks")`; pypdfium2 has
no equivalent of any of the three. Those run offline, ship to nobody, and keep
pymupdf via `data/rag/requirements-ingest.txt`. What these tests pin is that the
RUNTIME does not import it and the runtime requirements do not ask for it.
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "ai-svc"))

from app import file_processing as fp  # noqa: E402

MODULE = REPO / "ai-svc" / "app" / "file_processing.py"
REQS = REPO / "ai-svc" / "requirements.txt"
LOCK = REPO / "ai-svc" / "requirements.lock.txt"

TEXT = "Uw 0.78 W/(m2K) triple glazing"
AUTHOR = "Jane Doe"


def _minimal_pdf(path: Path, pages: int = 1) -> Path:
    """A valid PDF with known per-page text and a known /Author, built by hand.

    Built rather than fixtured because the point is to exercise the runtime's
    reader without importing the library this module just stopped depending on.
    Offsets are computed, so the xref is real and a strict parser accepts it.

    `pages` matters: `_preview_pdf_text` closes each page and textpage inside
    its loop, and a one-page document never runs that body twice.
    """
    font_id = 2 + 2 * pages + 1          # objects: catalog, pages, then 2/page
    info_id = font_id + 1

    kids = " ".join(f"{3 + 2 * i} 0 R" for i in range(pages))
    objs: list[bytes | None] = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {pages} >>".encode("latin-1"),
    ]
    for i in range(pages):
        content_id = 4 + 2 * i
        objs.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] "
            f"/Contents {content_id} 0 R /Resources << /Font "
            f"<< /F1 {font_id} 0 R >> >> >>".encode("latin-1"))
        # Each page carries the shared marker plus its own page number, so a
        # test can tell "read every page" from "read the first one twice".
        body = f"BT /F1 12 Tf 20 100 Td ({TEXT} page {i + 1}) Tj ET"
        stream = body.encode("latin-1")
        objs.append(b"<< /Length " + str(len(stream)).encode()
                    + b" >>\nstream\n" + stream + b"\nendstream")
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    objs.append(f"<< /Author ({AUTHOR}) /Title (Spec sheet) >>"
                .encode("latin-1"))

    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body_bytes in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + (body_bytes or b"") + b"\nendobj\n"

    xref_at = len(out)
    out += f"xref\n0 {len(objs) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += (f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R "
            f"/Info {info_id} 0 R >>\nstartxref\n{xref_at}\n%%EOF\n").encode()

    path.write_bytes(bytes(out))
    return path


@pytest.fixture
def pdf(tmp_path):
    return _minimal_pdf(tmp_path / "spec.pdf")


# ── the reader still does its job ────────────────────────────────────────────

def test_preview_reports_the_page_count_and_the_first_page_text(pdf):
    out = fp._preview_pdf(str(pdf))
    assert out["type"] == "pdf"
    assert out["page_count"] == 1
    assert "0.78" in (out.get("text") or ""), out


def test_whole_document_text_is_extracted(pdf):
    assert "0.78" in fp._preview_pdf_text(str(pdf))


def test_every_page_is_read(tmp_path):
    """Five pages, each with its own marker, so this distinguishes "read every
    page" from "read the first one five times"."""
    many = _minimal_pdf(tmp_path / "many.pdf", pages=5)
    assert fp._preview_pdf(str(many))["page_count"] == 5

    text = fp._preview_pdf_text(str(many))
    for n in range(1, 6):
        assert f"page {n}" in text, f"page {n} missing from {text!r}"


def test_each_page_handle_is_released_as_the_page_is_finished(tmp_path,
                                                             monkeypatch):
    """The handles are released as the loop goes, not all at once at the end.

    Two earlier versions of this test could not fail, and both are worth
    recording because they failed differently.

    The first asserted only that every page was READ, while being called
    `..._and_its_handles_released`. Deleting the per-page `close()` left it
    green: the promise was in the name and nowhere else.

    The second counted closes — and closing a document CASCADES into its
    AutoCloseable children, so the spies saw `pages` closes either way and
    `>= pages` passed with the per-page close deleted. What separates the two
    behaviours is ORDER, so that is what this asserts.

    None of this is a leak: dropping the per-page close retains one native
    handle per page until the document closes, which on a long scan is the whole
    document's worth held inside a single request.
    """
    import pypdfium2 as pdfium

    pages = 5
    doc = _minimal_pdf(tmp_path / "counted.pdf", pages=pages)
    log: list[str] = []

    for kind, cls in (("page", pdfium.PdfPage),
                      ("textpage", pdfium.PdfTextPage),
                      ("document", pdfium.PdfDocument)):
        real = cls.close

        def spy(self, *a, _k=kind, _r=real, **kw):
            log.append(_k)
            return _r(self, *a, **kw)

        monkeypatch.setattr(cls, "close", spy)

    fp._preview_pdf_text(str(doc))

    assert "document" in log, f"the document was never closed: {log}"
    before = log[:log.index("document")]
    assert before.count("textpage") >= pages, (
        f"only {before.count('textpage')} of {pages} textpages were released "
        f"before the document closed: {log}")
    assert before.count("page") >= pages, (
        f"only {before.count('page')} of {pages} pages were released before "
        f"the document closed: {log}")


def test_a_document_is_closed_even_when_a_page_raises(tmp_path, monkeypatch):
    """The loop body is wrapped in try/finally so one bad page cannot leak the
    document. Force a page to raise and assert close() still happened."""
    import pypdfium2 as pdfium

    doc = _minimal_pdf(tmp_path / "boom.pdf", pages=3)
    closed: list[bool] = []
    real_close = pdfium.PdfDocument.close

    def spy(self, *a, **k):
        closed.append(True)
        return real_close(self, *a, **k)

    def explode(self, *a, **k):
        raise RuntimeError("page is unreadable")

    monkeypatch.setattr(pdfium.PdfDocument, "close", spy)
    monkeypatch.setattr(pdfium.PdfPage, "get_textpage", explode)

    assert fp._preview_pdf_text(str(doc)) == ""   # swallowed, as before
    assert closed, "the document was not closed on the exception path"


def test_a_file_that_is_not_a_pdf_warns_instead_of_raising(tmp_path):
    bad = tmp_path / "not.pdf"
    bad.write_bytes(b"this is not a PDF at all")
    out = fp._preview_pdf(str(bad))
    assert "warning" in out and out["type"] == "pdf"


def test_the_regex_fallback_still_counts_pages(pdf):
    """The degradation path for a missing library is a shipped behaviour, and
    the swap must not have quietly removed it."""
    out = fp._pdf_page_count_fallback(str(pdf))
    assert out["page_count"] == 1
    assert "regex" in out["warning"]


# ── the licensing property, which is the point ───────────────────────────────

def test_the_runtime_module_does_not_import_pymupdf():
    """AST, not text: the module's comments name pymupdf on purpose, explaining
    why the ingest pipeline still uses it. A grep guard would fail on prose."""
    tree = ast.parse(MODULE.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert "fitz" not in imported
    assert "pymupdf" not in imported
    assert "pypdfium2" in imported


def test_no_runtime_module_imports_pymupdf():
    """The whole distributed package, not just this file."""
    offenders = []
    for path in (REPO / "ai-svc" / "app").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name.split(".")[0] for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module.split(".")[0]]
            if {"fitz", "pymupdf"} & set(names):
                offenders.append(f"{path.name}:{node.lineno}")
    assert offenders == [], f"AGPL library imported by the runtime: {offenders}"


def test_the_runtime_requirements_do_not_ask_for_pymupdf():
    reqs = [ln.split("#")[0].strip()
            for ln in REQS.read_text(encoding="utf-8").splitlines()]
    named = [ln for ln in reqs if ln]
    assert not any(ln.lower().startswith("pymupdf") for ln in named)
    assert any(ln.lower().startswith("pypdfium2") for ln in named)


def test_the_lockfile_agrees_with_the_requirements():
    """The lock is what actually gets installed. pymupdf was once in the lock
    with no requirer at all, which is how this whole thread started."""
    pins = [ln.strip() for ln in LOCK.read_text(encoding="utf-8").splitlines()
            if ln.strip() and not ln.strip().startswith("#")]
    assert not any(p.lower().startswith("pymupdf") for p in pins)
    assert any(p.lower().startswith("pypdfium2==") for p in pins)


# ── the metadata PII scan, which mostly was not scanning ─────────────────────

def test_every_metadata_pii_field_is_lower_case():
    """The comparison is `field.lower() in _METADATA_PII_FIELDS`, so an entry
    carrying a capital can never match anything.

    Three of the seven did: `lastAuthor`, `pdf:Author`, `xmp:CreatorTool`. They
    were not wrong names — they were unreachable ones, and the list read as
    coverage the scanner did not have.
    """
    from app.file_processing import _METADATA_PII_FIELDS

    unreachable = sorted(f for f in _METADATA_PII_FIELDS if f != f.lower())
    assert not unreachable, (
        f"{unreachable} can never match: the call site lower-cases the field "
        f"before comparing, so these entries are decoration")


def test_the_metadata_scan_finds_an_author_in_a_real_pdf(pdf):
    """End to end, because the invariant above only says the set is well formed.

    This is the assertion that says the scanner scans: a PDF whose Info
    dictionary names a person must produce a finding carrying that name.
    """
    findings = fp._extract_metadata_pii(str(pdf), "spec.pdf")
    values = [f.get("value") for f in findings]
    assert AUTHOR in values, f"the /Author was not reported: {findings}"


def test_the_metadata_scan_reports_nothing_for_a_pdf_with_no_author(tmp_path):
    """The other half: no person named, no finding. Otherwise a scanner that
    always fires is as useless as one that never does."""
    bare = tmp_path / "anon.pdf"
    _minimal_pdf(bare)
    # Strip the /Author entry, leaving the rest of the document intact.
    bare.write_bytes(bare.read_bytes().replace(
        f"/Author ({AUTHOR})".encode("latin-1"), b"", 1))

    findings = fp._extract_metadata_pii(str(bare), "anon.pdf")
    assert AUTHOR not in [f.get("value") for f in findings], findings


def test_the_metadata_scan_reports_only_person_bearing_fields(pdf):
    """Over-reporting is a failure too, and the first version of the test above
    could not see it.

    That test asserted only that one particular name was absent, so deleting the
    field filter entirely — reporting every metadata key as personal data — left
    it green: the PDF's `/Title` is not the author's name. A PII scanner that
    flags `Producer` and `Title` teaches its reader to ignore it.
    """
    from app.file_processing import _METADATA_PII_FIELDS

    findings = fp._extract_metadata_pii(str(pdf), "spec.pdf")
    assert findings, "nothing at all was reported; the fixture has an /Author"
    for f in findings:
        assert f["field"].lower() in _METADATA_PII_FIELDS, (
            f"{f['field']!r} is not a person-bearing field and was reported "
            f"as one: {findings}")


def test_the_ci_import_guard_names_the_library_the_runtime_actually_requires():
    """`.github/workflows/ci.yml` imports the PDF library by name to prove the
    lock still carries it. Nothing tied that name to `requirements.txt`, so the
    swap left the guard asking for `fitz` and CI went red 40 seconds in — which
    is the guard working, and this test is the part that was missing.

    Asserts the RELATIONSHIP, not a literal: rename the library in both places
    and this stays green; rename it in one and it goes red.
    """
    import re

    ci = (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    # Only the lines that actually run, so the comment above them explaining the
    # history — which names fitz on purpose — cannot satisfy this.
    imported = set(re.findall(
        r'^\s*\.venv/bin/python -c "import (\w+)"', ci, re.MULTILINE))
    assert imported, "the CI import guard no longer imports anything by name"

    declared = {ln.split("#")[0].strip().split(">=")[0].split("==")[0].lower()
                for ln in REQS.read_text(encoding="utf-8").splitlines()
                if ln.split("#")[0].strip()}

    pdf_libs = {"pypdfium2", "pymupdf", "fitz", "pypdf"}
    ci_pdf = imported & pdf_libs
    assert ci_pdf, f"the CI guard imports no PDF library; it imports {imported}"
    for name in ci_pdf:
        # `fitz` is pymupdf's legacy alias; map it before comparing.
        pkg = "pymupdf" if name == "fitz" else name
        assert pkg in declared, (
            f"CI imports {name!r} but requirements.txt does not declare "
            f"{pkg!r} — the guard is testing an undeclared dependency")


def test_the_ingest_pipeline_keeps_pymupdf():
    """The other half of the claim. If this ever goes red, the criteria-table
    ingest has lost find_tables() and nobody said so.

    Reads REQUIREMENT LINES, not the file. The first version of this asserted
    `"pymupdf" in <whole file>` and stayed green when the requirement was
    replaced by the comment `# pymupdf removed` — the string was still there.
    A guard must not be satisfiable by prose that mentions what it guards.
    """
    lines = [ln.split("#")[0].strip() for ln in
             (REPO / "data" / "rag" / "requirements-ingest.txt"
              ).read_text(encoding="utf-8").splitlines()]
    named = [ln.lower() for ln in lines if ln]
    assert any(ln.startswith("pymupdf") for ln in named), (
        "the ingest pipeline no longer requires pymupdf — "
        "ingest_criteria_tables.find_tables() has no replacement")
