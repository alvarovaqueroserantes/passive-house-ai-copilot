"""app.variants — the Variants-sheet manifest (U6).

Fast tests build a tiny synthetic workbook that reproduces the mechanism's shape
(mirror/lookup/input triad, a collapsed sub-section, a comparison-block agreement +
mismatch) without any real recalculation. The slow test re-verifies the concrete
facts found on the real project file (active variant, declared vs. populated variant
count, section coordinates, protection state, comparison-block self-agreement).
"""
import pytest

from app import variants as v
from app.tool_schemas import CELL_FIELDS

# ── the real workbooks: resolved by tests/workbooks.py, overridable by env ────
from tests.workbooks import (PROJECT_WORKBOOK as REAL_WORKBOOK,  # noqa: E402
                             TEMPLATE_WORKBOOK as REAL_TEMPLATE,
                             require_optional)


# ── synthetic workbook ───────────────────────────────────────────────────────────────

def _build_synthetic(tmp_path) -> v._Workbook:
    """A tiny Variants-shaped workbook: two views (formula strings vs. cached values)
    hand-assembled so the test never depends on an actual formula engine.
    """
    import openpyxl
    from openpyxl.styles import PatternFill

    input_fill = PatternFill(start_color="FFFFFFCC", end_color="FFFFFFCC", fill_type="solid")

    def _make(is_formula_view: bool):
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = v.SHEET

        # header / active variant
        ws["B7"] = 2
        ws["D8"] = "Select the active variant here"
        ws["E8"] = "1-A"
        ws["E9"] = "=VALUE(LEFT(E8,FIND(\"-\",E8)-1))" if is_formula_view else 1
        ws["F8"] = "0-Compare"
        ws["G2"], ws["H2"], ws["I2"] = "1-A", "2-B", "3-"
        ws["G8"], ws["H8"] = "Variant A", "Variant B"
        # I8 intentionally left empty: first unused slot

        # comparison block (rows 10-13): E = live, G = active-variant snapshot
        ws["E10"] = "=Verification!I36" if is_formula_view else 100.0
        ws["G10"] = 100.0 if not is_formula_view else 100.0
        ws["H10"] = 55.0
        ws["E11"] = "=Verification!I37" if is_formula_view else 42.0
        ws["G11"] = 42.0
        ws["H11"] = 20.0
        # a deliberate mismatch row: live says 9, snapshot (stale Data Table) says 8
        ws["E12"] = "=Verification!I40" if is_formula_view else 9.0
        ws["G12"] = 8.0
        ws["H12"] = 8.0
        ws["C13"] = "not a live row"  # E13 has no formula -> excluded from the count

        # a '▼' section: "Heat generator" (rows 20-27), with a collapsed sub-run
        ws["B20"], ws["C20"] = "▼", "Heat generator (test)"
        for row, label, des, g_val, h_val in (
            (21, "1. Heat generator", "Select", "HP compact unit", "Direct electricity"),
            (22, "Contribution margin", "%", 1.0, 0.0),
        ):
            ws[f"C{row}"] = label
            ws[f"D{row}"] = des
            ws[f"E{row}"] = f"=INDEX(F{row}:H{row},$E$9+1)" if is_formula_view else g_val
            ws[f"F{row}"] = f"=HLOOKUP(1,F:H,{row})" if is_formula_view else None
            ws[f"G{row}"] = g_val
            ws[f"H{row}"] = h_val
            if is_formula_view:
                ws[f"G{row}"].fill = input_fill
                ws[f"H{row}"].fill = input_fill
        # collapsed detail rows 23-25 (outline level 2, hidden)
        for row in (23, 24, 25):
            ws[f"C{row}"] = f"detail {row}"
            rd = ws.row_dimensions[row]
            rd.outlineLevel = 2
            rd.hidden = True

        # next section boundary
        ws["B30"], ws["C30"] = "▼", "Something else"

        # a second '▼' section: "Windows and shading" (rows 40-42)
        ws["B40"], ws["C40"] = "▼", "Windows and shading (test)"
        ws["C41"], ws["D41"] = "Type 1.1 glazing", "Select"
        ws["E41"] = "=INDEX(F41:H41,$E$9+1)" if is_formula_view else "01ud-triple glazing"
        ws["G41"] = "01ud-triple glazing"
        ws["H41"] = "02ud-double glazing"

        path = tmp_path / ("formula.xlsx" if is_formula_view else "values.xlsx")
        wb.save(str(path))
        wb.close()
        return path

    formula_path = _make(True)
    values_path = _make(False)

    import openpyxl
    wb = v._Workbook.__new__(v._Workbook)
    wb.path = formula_path
    wb.formula = openpyxl.load_workbook(formula_path, data_only=False, read_only=False)
    wb.values = openpyxl.load_workbook(values_path, data_only=True, read_only=False)
    return wb


def test_active_variant(tmp_path):
    wb = _build_synthetic(tmp_path)
    active = v.active_variant(wb)
    assert active["selector_value"] == "1-A"
    assert active["index_value"] == 1
    assert active["active_column"] == "G"  # slot 1 -> first variant column
    wb.close()


def test_variant_columns_populated_vs_unused(tmp_path):
    wb = _build_synthetic(tmp_path)
    columns, summary = v.variant_columns(wb)
    assert summary["declared_count"] == 2
    assert summary["populated_count"] == 2
    assert summary["first_unused_slot_column"] == "I"
    by_col = {c["column"]: c for c in columns}
    assert by_col["G"]["name"] == "Variant A"
    assert by_col["H"]["name"] == "Variant B"
    assert by_col["I"]["populated"] is False
    wb.close()


def test_section_located_by_marker_and_keyword(tmp_path):
    wb = _build_synthetic(tmp_path)
    section = v._find_section(wb, "Heat generator")
    assert section["header_row"] == 20
    assert section["start_row"] == 20
    assert section["end_row"] == 29  # bounded by the next '▼' at row 30

    windows = v._find_section(wb, "Windows and shading")
    assert windows["header_row"] == 40

    missing = v._find_section(wb, "Nonexistent Section Name")
    assert missing is None
    wb.close()


def test_collapsed_ranges_found_inside_section(tmp_path):
    wb = _build_synthetic(tmp_path)
    section = v._find_section(wb, "Heat generator")
    ranges = v.collapsed_ranges(wb, section["start_row"], section["end_row"])
    assert ranges == [{"start_row": 23, "end_row": 25, "outline_level": 2, "expander_row": 22}]
    wb.close()


def test_sample_cells_mirror_is_dead_input_is_authoritative(tmp_path):
    wb = _build_synthetic(tmp_path)
    cells = v.sample_cells(wb, 21, "G")
    for key in ("mirror", "lookup", "authoritative_input"):
        row = cells[key]
        assert set(row.keys()) >= set(CELL_FIELDS)

    assert cells["mirror"]["editable"] == "locked"
    assert cells["mirror"]["write_target"] is None
    assert cells["lookup"]["editable"] == "locked"
    assert cells["authoritative_input"]["editable"] == "input"
    assert cells["authoritative_input"]["write_target"] == "Variants!G21"
    assert cells["authoritative_input"]["resolved_under"] == {
        "Variants!E8": "1-A", "Variants!E9": 1,
    }
    wb.close()


def test_coord_in_range():
    assert v._coord_in_range("G998", "G998") is True
    assert v._coord_in_range("G998", "G998:DA998") is True
    assert v._coord_in_range("DA998", "G998:DA998") is True
    assert v._coord_in_range("E998", "G998:DA998") is False
    assert v._coord_in_range("G999", "G998:DA998") is False
    assert v._coord_in_range("$G$998", "$G$998:$DA$998") is True


def test_comparison_block_agreement_flags_the_stale_row(tmp_path):
    wb = _build_synthetic(tmp_path)
    result = v.comparison_block_agreement(wb, "G", start_row=10, end_row=13)
    # rows 10, 11, 12 all have a live formula in E; row 13 does not (excluded).
    assert result["rows_examined"] == 3
    assert result["agreements"] == 2
    assert result["fully_agrees"] is False
    assert result["mismatches"] == [{"row": 12, "live": 9.0, "snapshot": 8.0}]
    wb.close()


# ``build_manifest`` itself (the single-path, double-data_only-load public entry point)
# is exercised end-to-end against the real workbook below; the unit tests above already
# cover every function it composes against a workbook with no cached formula values.


# ── real workbook (slow) ─────────────────────────────────────────────────────────────

@pytest.mark.slow
@pytest.mark.parametrize("path", [REAL_WORKBOOK, REAL_TEMPLATE])
def test_manifest_against_real_workbook(path):
    """Facts that hold on BOTH the populated project file and the untouched template:
    same template layout, so protection state and section coordinates match; variant
    population and the comparison-block numbers differ (the template has none filled
    in), and are checked against the real project file only, below.
    """
    if path == REAL_TEMPLATE:
        require_optional(path)
    elif not path.exists():
        pytest.skip(f"real workbook not present: {path}")

    manifest = v.build_manifest(path)

    # Protection: declared (<sheetProtection> present) but NOT enforced (no sheet="1")
    # — verified on both files, so a "locked" cell here is design intent, not a real lock.
    assert manifest["protection"] == "declared_only"

    # Section coordinates, located dynamically (not hard-coded row numbers) — same on
    # both files since they share the same template layout.
    heat_gen = manifest["sections"]["heat_generator"]
    assert heat_gen is not None
    assert heat_gen["header_row"] == 997
    windows = manifest["sections"]["windows"]
    assert windows is not None
    assert windows["header_row"] == 602

    # The heat-generator block has at least one collapsed sub-run (the session's
    # [+]-expander breakthrough) inside its own extent.
    assert any(r["start_row"] >= heat_gen["start_row"] for r in heat_gen["collapsed_ranges"])

    # Comparison-block self-verification never errors and never disagrees — on the
    # empty template every row is a trivial 0-vs-0/blank match, still a valid proof
    # the live/snapshot comparison logic itself doesn't false-positive.
    block = manifest["comparison_block"]
    assert block["fully_agrees"] is True
    assert block["mismatches"] == []


@pytest.mark.slow
def test_manifest_facts_specific_to_the_real_project_file():
    """Only meaningful on the populated project file — the template has nothing filled in."""
    if not REAL_WORKBOOK.exists():
        pytest.skip(f"real workbook not present: {REAL_WORKBOOK}")
    manifest = v.build_manifest(REAL_WORKBOOK)

    active = manifest["active_variant"]
    assert active["selector_value"] == "1-Baseline"
    assert active["index_value"] == 1
    assert active["active_column"] == "G"

    # Declared count corrects the prior "seven variants" claim: the sheet itself
    # declares 6 (Variants!B7), and only 6 of the ~99 slot columns are populated.
    assert manifest["declared_variant_count"] == 6
    assert manifest["populated_variant_count"] == 6
    assert manifest["first_unused_slot_column"] == "M"

    block = manifest["comparison_block"]
    assert block["rows_examined"] > 50
    assert block["fully_agrees"] is True


@pytest.mark.slow
def test_manifest_validation_enrichment_on_real_file():
    """include_validations=True resolves the authoritative input cell's real dropdown."""
    if not REAL_WORKBOOK.exists():
        pytest.skip(f"real workbook not present: {REAL_WORKBOOK}")
    manifest = v.build_manifest(REAL_WORKBOOK, include_validations=True)

    heat_gen_validation = manifest["sections"]["heat_generator"]["sample_cells"]["authoritative_input"]["validation"]
    assert heat_gen_validation["source"] == "named_range"
    assert heat_gen_validation["named_range"] == "PHPP_Daten_Heizsystem"
    assert "1-HP compact unit" in heat_gen_validation["options"]

    windows_validation = manifest["sections"]["windows"]["sample_cells"]["authoritative_input"]["validation"]
    assert windows_validation["source"] == "named_range"
    assert windows_validation["named_range"] == "PHPP_Komponenten_Liste_Verglasung"
    assert len(windows_validation["options"]) > 50  # a real, long component catalog
