"""The surgical writer: what it preserves, and what it refuses.

TWO OF THESE TESTS EXIST BECAUSE RUNNING THE MODULE FOUND WHAT READING IT DID NOT.

* ``test_refuses_a_merged_continuation_cell`` — the first real run wrote ``0.4``
  into ``Verification!L14``, reported success, and its own internal verification
  passed: the cell was in the file, in the right row, in column order, with the
  original style, and openpyxl's STREAMING reader read it back as ``0.4``.
  openpyxl's normal reader said ``None``, because ``L14`` is inside the merged
  range ``K14:N14`` and a merged range holds content only in its anchor. The value
  was written, stored, and would never have been shown or calculated with.

* ``test_refuses_to_overwrite_a_formula`` — a lever that lands on a derived cell
  is the shape that made ``ventilation_hr_efficiency`` report ``+25.5
  kWh/(m2a)`` as a *verified* recalculation.

Both are silent-corruption bugs: the file opens, it recalculates, and it is
quietly a different building. Refusing loudly is the only correct behaviour, and
these tests are what keep it.

The integrity tests need the real EN V10.6 reference workbook, because the whole
point of this module is what happens to 551 parts of a 9.7 MB file that a small
synthetic fixture does not have. They skip when it is absent — ``.gitignore``
excludes ``*.xlsx``, so CI never sees it, exactly as the three other local-only
gates in CLAUDE.md.
"""
from __future__ import annotations

import hashlib
import zipfile
from pathlib import Path

import pytest

from app import workbook_writer as W

REFERENCE = (Path(__file__).resolve().parents[2]
             / "testdata" / "phpp" / "PHPP_EN_V10.6_Variants_AKTUELL.xlsx")
needs_reference = pytest.mark.skipif(
    not REFERENCE.is_file(),
    reason="needs the real PHPP EN V10.6 workbook (gitignored: *.xlsx)")


# ── reference parsing ────────────────────────────────────────────────────────

@pytest.mark.parametrize("ref,expect", [
    ("Verification!I36", ("Verification", "I36")),
    ("Variants!$G$376", ("Variants", "G376")),
    ("'Brief instructions'!A1", ("Brief instructions", "A1")),
    ("U-values!R55", ("U-values", "R55")),
])
def test_split_ref(ref, expect):
    assert W.split_ref(ref) == expect


def test_a_bare_coordinate_is_refused_rather_than_guessed():
    """42 sheets means a bare `I36` names 42 different cells."""
    with pytest.raises(W.WorkbookWriteError) as exc:
        W.split_ref("I36")
    assert "Sheet!Cell" in str(exc.value)


def test_empty_changes_is_refused_with_the_reason(tmp_path):
    """Any source file will do, and it must NOT be the licensed workbook.

    `write_cells` checks existence first and contents second, so on a machine
    without `testdata/phpp/` — which is every CI runner, since `.gitignore`
    excludes `*.xlsx` — this refused with "no such workbook" and the assertion
    about the EMPTY-CHANGES refusal never ran. The test passed where the file
    happened to be present and measured the filesystem where it was not.
    """
    src = tmp_path / "any.xlsx"
    src.write_bytes(b"PK\x03\x04")
    with pytest.raises(W.WorkbookWriteError) as exc:
        W.write_cells(src, tmp_path / "unused.xlsx", {})
    assert "not an artefact" in str(exc.value)


# ── merged ranges ────────────────────────────────────────────────────────────

_MERGE_XML = (
    '<worksheet><sheetData><row r="14"><c r="K14" s="1"/></row></sheetData>'
    '<mergeCells count="2"><mergeCell ref="K14:N14"/><mergeCell ref="B2:B3"/>'
    '</mergeCells></worksheet>'
)


def test_merged_ranges_parses_the_block():
    got = W.merged_ranges(_MERGE_XML)
    assert len(got) == 2
    assert ("K14", 11, 14, 14, 14) in got


def test_merge_anchor_for_returns_none_for_the_anchor_itself():
    """Writing the top-left cell of a merged range is completely normal."""
    ranges = W.merged_ranges(_MERGE_XML)
    assert W.merge_anchor_for("K14", ranges) is None
    assert W.merge_anchor_for("L14", ranges) == "K14"
    assert W.merge_anchor_for("N14", ranges) == "K14"
    assert W.merge_anchor_for("O14", ranges) is None   # outside the range


def test_no_regex_in_this_module_is_silently_corrupt():
    """A guard against exactly how this shipped broken, twice, in ten minutes.

    A pattern written into the module through a non-raw Python string had its
    ``\\b`` collapse to a literal BACKSPACE (0x08). The regex compiled, imported,
    and ran on every call — and matched nothing. `merged_ranges` returned `[]`, so
    the merged-cell guard was present, wired, and completely inert. A regex that
    silently matches nothing is indistinguishable from a feature that is switched
    off, and neither a syntax check nor a type check can see it.

    So the assertion is over the whole SOURCE rather than over the two patterns
    that happened to be hit: no control character may exist anywhere in this
    module.
    """
    import inspect
    src = inspect.getsource(W)
    control = sorted({hex(ord(c)) for c in src if ord(c) < 32 and c not in "\n\t"})
    assert control == [], (
        f"control characters in workbook_writer.py: {control}. A `\\b` written "
        "through a non-raw string becomes 0x08 and the pattern stops matching.")
    assert "\\b" in W._MERGE_BLOCK_RE.pattern
    assert "\\b" in W._SI_RE.pattern


# ── the real workbook ────────────────────────────────────────────────────────

@needs_reference
def test_sheet_names_resolve_through_rels_not_by_number():
    """`sheetId` does NOT match the file number, and guessing writes the wrong sheet.

    Measured on the reference workbook: Verification is sheet2.xml, Variants is
    sheet5.xml and Climate is sheet9.xml.
    """
    with zipfile.ZipFile(REFERENCE) as z:
        parts = W.sheet_part_map(z)
    assert len(parts) == 42
    assert parts["Verification"] == "xl/worksheets/sheet2.xml"
    assert parts["Variants"] == "xl/worksheets/sheet5.xml"
    assert parts["Climate"] == "xl/worksheets/sheet9.xml"


@needs_reference
def test_an_unknown_sheet_aborts_before_anything_is_written(tmp_path):
    dest = tmp_path / "out.xlsx"
    with pytest.raises(W.WorkbookWriteError) as exc:
        W.write_cells(REFERENCE, dest, {"NoSuchSheet!A1": 1})
    assert "does not have" in str(exc.value)
    assert not dest.exists(), "a refused write must leave no partial artefact"


@pytest.fixture(scope="module")
def written(tmp_path_factory):
    if not REFERENCE.is_file():
        pytest.skip("needs the real PHPP EN V10.6 workbook")
    dest = tmp_path_factory.mktemp("surgical") / "out.xlsx"
    report = W.write_cells(REFERENCE, dest, {
        "Verification!K14": 0.4,                    # merged ANCHOR — writable
        "Verification!L14": 0.4,                    # merged continuation — refused
        "Climate!D13": 7,                           # a formula — refused
        "Variants!G376": 0.022,                     # lambda, a real lever cell
        "Variants!G377": 250,                       # thickness
        "Variants!G842": "BODYE certified unit XYZ",  # a string, written inline
    })
    return dest, report


@needs_reference
def test_refuses_a_merged_continuation_cell(written):
    _dest, report = written
    refusals = {r["ref"]: r for r in report.refused}
    assert "Verification!L14" in refusals
    r = refusals["Verification!L14"]
    assert r["code"] == "MERGED_CONTINUATION"
    assert r["anchor"] == "Verification!K14", "the refusal must name where to write instead"
    assert "ignored" in r["reason"]


@needs_reference
def test_refuses_to_overwrite_a_formula(written):
    _dest, report = written
    refusals = {r["ref"]: r for r in report.refused}
    assert refusals["Climate!D13"]["code"] == "IS_A_FORMULA"


@needs_reference
def test_the_anchor_of_a_merged_range_is_written_normally(written):
    _dest, report = written
    assert "Verification!K14" in {w.ref for w in report.written}


@needs_reference
def test_every_write_is_visible_to_a_real_spreadsheet_reader(written):
    """The check that the module's own internal verification could not make.

    openpyxl's NORMAL loader, not `read_only=True`: the streaming reader happily
    returned the merged-continuation value that Excel would ignore, so it is not
    a witness to "a spreadsheet can see this".
    """
    openpyxl = pytest.importorskip("openpyxl")
    dest, _report = written
    wb = openpyxl.load_workbook(dest, data_only=False)
    try:
        assert wb["Verification"]["K14"].value == 0.4
        assert wb["Variants"]["G376"].value == 0.022
        assert wb["Variants"]["G377"] .value == 250
        assert wb["Variants"]["G842"].value == "BODYE certified unit XYZ"
        assert wb["Verification"]["L14"].value is None, "the refused cell must be untouched"
    finally:
        wb.close()


@needs_reference
def test_the_customers_workbook_survives_byte_for_byte(written):
    """THE POINT OF THE MODULE.

    The openpyxl round-trip the evaluator uses drops 321 of 551 parts — every
    chart, every drawing, the print settings and the images. This writer must
    change only the parts holding the cells it wrote.
    """
    dest, report = written

    def digests(p):
        with zipfile.ZipFile(p) as z:
            return {i.filename: hashlib.sha256(z.read(i.filename)).hexdigest()
                    for i in z.infolist()}

    a, b = digests(REFERENCE), digests(dest)
    identical = {k for k in a.keys() & b.keys() if a[k] == b[k]}
    changed = sorted(k for k in a.keys() & b.keys() if a[k] != b[k])

    assert len(a) == 551, "the reference workbook is not the one these numbers were measured on"
    assert sorted(set(a) - set(b)) == ["xl/calcChain.xml"], "only the calc chain may be dropped"
    assert set(b) - set(a) == set(), "the artefact must not invent parts"
    assert len(identical) == 546
    assert changed == [
        "[Content_Types].xml",       # the calcChain override removed
        "xl/workbook.xml",           # fullCalcOnLoad
        "xl/worksheets/sheet2.xml",  # Verification
        "xl/worksheets/sheet5.xml",  # Variants
    ]


@needs_reference
@pytest.mark.parametrize("group,count", [
    ("xl/charts/", 149), ("xl/drawings/", 210),
    ("xl/media/", 13), ("xl/printerSettings/", 42),
])
def test_the_parts_the_round_trip_destroyed_are_all_present(written, group, count):
    dest, _report = written
    with zipfile.ZipFile(dest) as z:
        got = sum(1 for n in z.namelist() if n.startswith(group))
    assert got == count


@needs_reference
def test_full_calc_on_load_is_set_and_calc_mode_is_the_customers(written):
    """`fullCalcOnLoad` is what makes writing only INPUTS correct.

    Every unwritten cell still carries the value Excel cached before the change.
    Without this flag a reader opens the artefact and sees old numbers beside the
    new input, which is worse than showing nothing. `calcMode` is left alone: it
    is the customer's setting and this flag already forces the calculation.
    """
    import re
    dest, report = written
    assert report.full_calc_on_load
    with zipfile.ZipFile(dest) as z:
        xml = z.read("xl/workbook.xml").decode("utf-8")
    tag = re.search(r"<calcPr[^>]*/?>", xml).group(0)
    assert 'fullCalcOnLoad="1"' in tag
    assert 'calcMode="autoNoTable"' in tag


@needs_reference
def test_the_artefact_is_a_valid_zip_no_part_corrupt(written):
    dest, _report = written
    with zipfile.ZipFile(dest) as z:
        assert z.testzip() is None


@needs_reference
def test_the_report_says_cell_before_and_after(written):
    """A certifier-facing artefact needs its provenance, and this is where it comes from."""
    _dest, report = written
    by_ref = {w["ref"]: w for w in report.as_dict()["written"]}
    assert by_ref["Variants!G376"]["before"] == 0.039
    assert by_ref["Variants!G376"]["after"] == 0.022
    assert by_ref["Variants!G377"]["before"] == 100
    assert by_ref["Variants!G842"]["before"] == (
        "99ud-Compact unit selected in 'Compact' worksheet"), (
        "a shared-string cell stores an INDEX into xl/sharedStrings.xml, not text. "
        "The report must resolve it to what a human saw in the cell: the first "
        "version printed `before: 16659`, which tells a certifier nothing and "
        "reads like a bug in our own arithmetic.")


# ── relationship targets: two legal forms, and one of them broke everything ───

@pytest.mark.parametrize("target,expect", [
    ("worksheets/sheet2.xml", "xl/worksheets/sheet2.xml"),      # relative
    ("/xl/worksheets/sheet2.xml", "xl/worksheets/sheet2.xml"),  # ABSOLUTE
    ("xl/worksheets/sheet2.xml", "xl/worksheets/sheet2.xml"),   # already resolved
    ("/xl/./worksheets/sheet2.xml", "xl/worksheets/sheet2.xml"),
])
def test_both_legal_relationship_target_forms_resolve(target, expect):
    """The absolute form produced `xl/xl/...` and broke the whole build.

    MEASURED: openpyxl writes the ABSOLUTE form — every Target in a workbook it
    saves begins `/xl/` — and openpyxl is this platform's own evaluator. The
    reference workbook happens to use the relative form, which is the only reason
    every other test passed while any customer file from such a producer would
    have failed with sheet names pointing at parts that do not exist.
    """
    assert W._resolve_target(target) == expect


def test_a_workbook_whose_rels_are_absolute_still_maps_its_sheets(tmp_path):
    """End to end on a real file in the form that broke: an openpyxl save.

    Not a unit test of the resolver — a map built from a package whose every
    relationship uses the absolute form, which is what the defect actually reached.
    """
    openpyxl = pytest.importorskip("openpyxl")
    src = tmp_path / "absolute.xlsx"
    wb = openpyxl.Workbook()
    wb.active.title = "First"
    wb.create_sheet("Second")["A1"] = 1
    wb.save(src)
    wb.close()

    with zipfile.ZipFile(src) as z:
        rels = z.read("xl/_rels/workbook.xml.rels").decode("utf-8")
        assert '"/xl/' in rels, "this fixture is meant to use the ABSOLUTE form"
        parts = W.sheet_part_map(z)
        names = set(z.namelist())

    assert set(parts) == {"First", "Second"}
    for sheet, part in parts.items():
        assert part in names, f"{sheet} -> {part}, which is not in the package"
        assert not part.startswith("xl/xl/")
