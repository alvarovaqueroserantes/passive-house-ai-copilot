"""Two silent readers in `ingest_margerita_project.py`, both of which answered a
question wrongly instead of raising.

1. `_extract_pdf_text` tried `pdfplumber`, then `PyPDF2`, each under a bare
   `except Exception: pass`. Neither is installed and neither is declared —
   `requirements-ingest.txt` names `pypdf`, a different import from `PyPDF2` — so
   both raised `ModuleNotFoundError`, both were swallowed, and the function
   returned `""`. Its eleven call sites read that as "no text in this PDF".
   Measured 2026-09-11: nine of the ten PDFs under `3. Drawings and engineering
   documents/` carry 702-8,146 words, and none was in the corpus.

2. The drawings branch skipped anything whose PATH contained "Flora windows",
   on the assumption that `ingest_window_comparison` had already read it. That
   branch reads a different directory, and four of those five files do have a
   copy there — but `1. Window door Specification...` does not, so it was read
   by no branch at all. It is also the one file in the archive over the Windows
   path limit, so it was missing twice, for two unrelated reasons.

These tests pin the behaviour, not the prose: the import guard parses the AST,
because the docstrings legitimately still name `pdfplumber` as history.
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

MODULE = REPO / "data" / "rag" / "ingest_margerita_project.py"

pymupdf = pytest.importorskip("pymupdf")

from data.rag import ingest_margerita_project as m  # noqa: E402


def _pdf(path: Path, text: str) -> Path:
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), text)
    doc.save(str(path))
    doc.close()
    return path


# ── the extractor ────────────────────────────────────────────────────────────

def test_it_reads_a_pdf_that_has_text(tmp_path):
    p = _pdf(tmp_path / "spec.pdf", "Uw 0.78 W/(m2K) triple glazing")
    assert "0.78" in m._extract_pdf_text(p)


def test_an_unreadable_pdf_returns_empty_but_is_recorded_and_announced(
        tmp_path, capsys):
    """The whole defect was that a failure and an empty PDF looked identical.
    They must still be distinguishable after the fix."""
    broken = tmp_path / "broken.pdf"
    broken.write_bytes(b"this is not a PDF at all")

    before = len(m._EXTRACT_FAILURES)
    assert m._extract_pdf_text(broken) == ""
    assert len(m._EXTRACT_FAILURES) == before + 1
    assert "WARNING" in capsys.readouterr().out


def test_a_pdf_with_no_text_layer_is_silent_and_empty(tmp_path):
    """An image-only PDF is a legitimate empty, and must NOT be reported as a
    failure — otherwise the warning becomes noise and stops being read."""
    doc = pymupdf.open()
    doc.new_page()
    doc.save(str(tmp_path / "blank.pdf"))
    doc.close()

    before = len(m._EXTRACT_FAILURES)
    assert m._extract_pdf_text(tmp_path / "blank.pdf") == ""
    assert len(m._EXTRACT_FAILURES) == before


def test_the_uninstalled_extractors_are_no_longer_imported():
    """Parses the AST rather than the text: both names still appear in the
    docstrings, on purpose, and a grep-based guard would pass on prose."""
    tree = ast.parse(MODULE.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])

    assert "pdfplumber" not in imported
    assert "PyPDF2" not in imported
    assert "pymupdf" in imported


def test_no_call_site_still_claims_pdfplumber_provenance():
    """Nine `_add_doc` calls labelled their extraction `pdfplumber`. Left alone
    they would have written a false claim about how the text was obtained."""
    tree = ast.parse(MODULE.read_text(encoding="utf-8"))
    labels = {
        kw.value.value
        for node in ast.walk(tree) if isinstance(node, ast.Call)
        for kw in node.keywords
        if kw.arg == "extraction" and isinstance(kw.value, ast.Constant)
    }
    assert "pdfplumber" not in labels
    assert "pymupdf" in labels


# ── the duplicate rule ───────────────────────────────────────────────────────

@pytest.mark.parametrize("filename,expected", [
    ("3. Renson-Fabric.pdf", "Renson-Fabric.pdf"),
    ("Renson-Fabric.pdf", "Renson-Fabric.pdf"),
    ("12. Something.pdf", "Something.pdf"),
    # Not an ordinal: a version number must survive intact.
    ("1.5 Spec.pdf", "1.5 Spec.pdf"),
    ("A. Spec.pdf", "A. Spec.pdf"),
])
def test_bare_name_strips_only_a_leading_ordinal(filename, expected):
    assert m._bare_name(filename) == expected


def test_a_numbered_copy_of_a_known_file_is_a_duplicate():
    known = {"Renson-Fabric.pdf", "Glazing uni.pdf"}
    assert m._is_duplicate("4. Renson-Fabric.pdf", known) is True


def test_the_orphan_is_not_treated_as_a_duplicate():
    """The regression that mattered: this file sits in the same directory as
    four genuine duplicates and has no copy anywhere, so a rule that skipped the
    directory skipped it too."""
    known = {"Renson-Fabric.pdf", "Glazing uni.pdf",
             "Glass spacer-Chromatech-Ultra-F-ROLLTECH.pdf"}
    orphan = ("1. Window door Specification to be updated for new drawings "
              "but U values can be used.pdf")
    assert m._is_duplicate(orphan, known) is False


def test_the_skip_no_longer_tests_the_path_for_flora_windows():
    """The old rule was `if "Flora windows" in str(pdf_path)`. Assert the string
    is not compared against a path anywhere in the module any more."""
    tree = ast.parse(MODULE.read_text(encoding="utf-8"))
    compares = [
        node for node in ast.walk(tree)
        if isinstance(node, ast.Compare)
        and isinstance(node.left, ast.Constant)
        and node.left.value == "Flora windows"
    ]
    assert compares == []
