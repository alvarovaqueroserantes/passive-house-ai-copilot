"""The artefact carries its source's format, not a hard-coded one (W4.10).

MEASURED 2026-09-08
-------------------
`workbook_writer.write_cells` is a ZIP-level copier: every part that is not a
modified worksheet is copied byte for byte, at its original compression type.
Run against a synthetic macro-enabled workbook, the artefact it produced carried

    xl/vbaProject.bin                                        present
    application/vnd.ms-excel.sheet.macroEnabled.main+xml     declared

while being named `..._copilot.xlsx`. The extension and the declared content type
disagree, and the parts the content type promises are all there.

WHY IT IS FIXED ANYWAY
----------------------
Today it cannot happen: `main.py` refuses an `.xlsm` at project creation
(`_WORKBOOK_EXTS == (".xlsx",)`), so no `.xlsm` reaches the artefact builder.
That is a fact about a DIFFERENT module, one tuple wide, and widening it is a
reasonable edit somebody will make. Nothing in that change would say the artefact
lane had started handing customers a file their spreadsheet cannot open.

So this unit does two things: derives the suffix from the source, and pins the
coupling below so the day the tuple widens, the artefact question is asked rather
than silently answered wrong.
"""
from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from app import artefact

MACRO_MAIN = "application/vnd.ms-excel.sheet.macroEnabled.main+xml"
SHEET_MAIN = ("application/vnd.openxmlformats-officedocument"
              ".spreadsheetml.sheet.main+xml")


# -- the suffix rule ----------------------------------------------------------

@pytest.mark.parametrize("source,expected", [
    ("Casa.xlsx", ".xlsx"),
    ("Casa.xlsm", ".xlsm"),
    ("Casa.XLSM", ".xlsm"),          # a suffix is not case-sensitive to a user
    ("Casa.XLSX", ".xlsx"),
])
def test_the_artefact_keeps_its_sources_format(source, expected):
    assert artefact._artefact_suffix(Path(source)) == expected


@pytest.mark.parametrize("source", ["Casa.exe", "Casa.pdf", "Casa", "Casa.xls"])
def test_an_unrecognised_source_does_not_get_its_suffix_copied(source):
    """A suffix copied blindly from an unknown source is how a `.exe` gets handed
    back to a customer under the platform's own name."""
    assert artefact._artefact_suffix(Path(source)) == ".xlsx"


def test_the_default_is_the_platforms_own_format():
    assert artefact._DEFAULT_ARTEFACT_SUFFIX == ".xlsx"
    assert artefact._DEFAULT_ARTEFACT_SUFFIX in artefact._ARTEFACT_SUFFIXES.values()


# -- the coupling this rests on ----------------------------------------------

def test_the_upload_layer_still_refuses_the_format_that_would_break_the_artefact():
    """ANTI-VACUITY, AND A TRIPWIRE.

    Every claim above is only interesting because `.xlsm` can reach the artefact
    builder in principle. If `main._WORKBOOK_EXTS` ever grows, that stops being
    hypothetical -- and this test is where a reader finds out that the artefact
    lane has an opinion about it, instead of finding out from a customer whose
    Excel refuses the download.
    """
    from app import main

    assert ".xlsx" in main._WORKBOOK_EXTS
    if ".xlsm" in main._WORKBOOK_EXTS:
        pytest.fail(
            "main._WORKBOOK_EXTS now accepts .xlsm as a project. That is a real "
            "decision, not a bug -- but check it end to end before deleting this "
            "line: workbook_writer copies xl/vbaProject.bin and the macroEnabled "
            "content type byte for byte, so the artefact must now be named .xlsm "
            "(it is, see _artefact_suffix) AND the download path must serve the "
            "macro-enabled MIME type, which is a separate change.")


# -- the measurement, reproduced -------------------------------------------

def _macro_enabled_copy(source: Path, dest: Path) -> None:
    """A real macro-enabled package: the source, with the content type switched
    and a `vbaProject.bin` added."""
    with zipfile.ZipFile(source) as zin, \
            zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "[Content_Types].xml":
                text = data.decode("utf-8")
                assert SHEET_MAIN in text, "the fixture workbook is not an .xlsx"
                text = text.replace(SHEET_MAIN, MACRO_MAIN).replace(
                    "</Types>",
                    '<Default Extension="bin" '
                    'ContentType="application/vnd.ms-office.vbaProject"/></Types>')
                data = text.encode("utf-8")
            zout.writestr(item, data)
        zout.writestr("xl/vbaProject.bin", b"\\xd0\\xcf\\x11\\xe0 not a real project")


@pytest.mark.slow
def test_the_writer_really_does_carry_the_macro_parts_through(tmp_path):
    """The measurement this unit is built on, kept runnable.

    Without it, the docstrings above are a story about what `write_cells` does.
    A byte-for-byte copier is exactly the kind of thing that acquires a filter
    later and quietly makes the reasoning obsolete.
    """
    from app import workbook_writer as writer
    from tests import workbooks

    workbooks.require(workbooks.PROJECT_WORKBOOK)
    macro_source = tmp_path / "project.xlsm"
    _macro_enabled_copy(workbooks.PROJECT_WORKBOOK, macro_source)

    dest = tmp_path / f"project_copilot{artefact._artefact_suffix(macro_source)}"
    writer.write_cells(macro_source, dest, {"Areas!AC35": 1.5})

    assert dest.suffix == ".xlsm", (
        "the artefact was named .xlsx while carrying macro parts")
    with zipfile.ZipFile(dest) as z:
        assert "xl/vbaProject.bin" in z.namelist(), (
            "write_cells now drops the macro project — the suffix rule above is "
            "no longer needed, and this test is the place to say so")
        assert MACRO_MAIN in z.read("[Content_Types].xml").decode("utf-8")


@pytest.mark.slow
def test_the_build_names_the_artefact_after_its_source(tmp_path):
    """DRIVEN THROUGH `build_workbook_artefact`, and nothing else here did.

    The suffix rule is worth nothing if the call site ignores it: mutating the
    filename back to a hard-coded `.xlsx` left every other test in this file
    green, because they all asked `_artefact_suffix` directly and built the name
    themselves.
    """
    import openpyxl

    from app import conversations
    from tests import workbooks

    workbooks.require(workbooks.PROJECT_WORKBOOK)
    conversations.init_db()

    macro_source = tmp_path / "Casa.xlsm"
    _macro_enabled_copy(workbooks.PROJECT_WORKBOOK, macro_source)

    # The evaluator's copy, produced the way the evaluator produces it.
    modified = tmp_path / "evaluated.xlsx"
    wb = openpyxl.load_workbook(workbooks.PROJECT_WORKBOOK, data_only=False,
                                keep_vba=False)
    try:
        wb["Variants"]["G376"] = 0.022
        wb.save(modified)
    finally:
        wb.close()

    out = artefact.build_workbook_artefact(
        original=macro_source, modified=modified, owner="o@example",
        uploads_root=tmp_path / "uploads", verification_status="verified")
    assert out["filename"] == "Casa_copilot.xlsm", (
        f"the artefact is named {out['filename']!r} while carrying its source's "
        "macro parts")
