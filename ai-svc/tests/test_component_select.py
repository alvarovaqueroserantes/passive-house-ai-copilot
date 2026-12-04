"""W1 — a component choice is a writable lever (``app/component_select.py``).

The fast tests build a *synthetic* workbook that reproduces the exact PHPP shape
measured on ``PHPP_EN_V10.6_Variants_AKTUELL.xlsx``: a list-validated picker cell,
a mirror formula that reads it, and a computed area-weighted U-value.  They are
CI-real — no ``.xlsx`` fixture is committed (``.gitignore`` excludes them), the
file is generated per test.

The reference-workbook tests are marked ``slow``: they need the real .xlsm and a
LibreOffice recalculation (~25 s each), so they are a manual check, not CI.  What
they assert is recorded in the docstrings as measured numbers so a reader can see
what "green" meant.
"""
from __future__ import annotations

from pathlib import Path

import openpyxl
import pytest
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.datavalidation import DataValidation

from app import component_select as cs

# ── the real workbooks: resolved by tests/workbooks.py, overridable by env ────
from tests.workbooks import (PROJECT_WORKBOOK as REFERENCE,
                             TEMPLATE_WORKBOOK as TEMPLATE, require_optional)


# ── synthetic workbook: the PHPP window shape, in miniature ────────────────────

@pytest.fixture()
def mini(tmp_path) -> Path:
    """A workbook shaped like PHPP's windows: pick → mirror → computed Uw.

    ``Windows!F23`` is the list-validated picker (source ``Windows!FS177:FS180``),
    ``Windows!G23`` mirrors it through the type table, ``Windows!U23`` mirrors that
    again, and ``Windows!W16`` is the area-weighted result.  ``Comp!ACG13:ACG16``
    is a named catalogue, exactly as ``PHPP_Komponenten_Liste_Verglasung`` is.
    """
    wb = openpyxl.Workbook()
    win = wb.active
    win.title = "Windows"
    comp = wb.create_sheet("Comp")

    for i, name in enumerate(["01ud-Triple 52mm", "02ud-Solid panel",
                              "05ud-Energsign", "06ud-Flora new"]):
        comp[f"ACG{13 + i}"] = name
    wb.defined_names.add(DefinedName("PHPP_Komponenten_Liste_Verglasung",
                                     attr_text="Comp!$ACG$13:$ACG$16"))

    for i, name in enumerate(["a-Type 1.1", "b-Type 1.2", "c-", "d-"]):
        win[f"FS{177 + i}"] = name
    win["F23"] = "a-Type 1.1"                    # the pick (a constant)
    win["G23"] = '=IF(F23="","",F23)'            # mirror
    win["U23"] = "=G23"                          # mirror of the mirror
    win["Z23"] = "01ud-Triple 52mm"              # a direct component pick
    win["Y23"] = "=Z23"                          # a mirror OF that pick
    win["W16"] = "=IF(V16<>0,U23,0)"             # the computed outcome
    win["V16"] = 41.61

    dv_type = DataValidation(type="list", formula1="$FS$177:$FS$180")
    dv_type.add("F23:F174")
    win.add_data_validation(dv_type)
    dv_glaz = DataValidation(type="list",
                             formula1="PHPP_Komponenten_Liste_Verglasung")
    dv_glaz.add("U23:U174")
    dv_glaz.add("Y23:Y174")
    dv_glaz.add("Z23:Z174")
    win.add_data_validation(dv_glaz)

    path = tmp_path / "mini.xlsx"
    wb.save(path)
    wb.close()
    return path


# ── 1. enumerate the legal options, and say where the list comes from ──────────

def test_options_are_enumerated_with_their_source(mini):
    out = cs.list_options(mini, "Windows!F23")
    assert out["kind"] == "categorical"
    assert out["current"] == "a-Type 1.1"
    assert [o["value"] for o in out["options"]] == [
        "a-Type 1.1", "b-Type 1.2", "c-", "d-"]
    assert out["source"]["sheet"] == "Windows"
    assert out["source"]["ref"] == "FS177:FS180"
    assert "Windows!F23:F174" in out["source"]["cited_as"]
    # exactly one option is flagged current
    assert [o["value"] for o in out["options"] if o["current"]] == ["a-Type 1.1"]


def test_named_range_backed_list_is_cited_by_name(mini):
    out = cs.list_options(mini, "Windows!Z23")
    assert out["source"]["named_range"] == "PHPP_Komponenten_Liste_Verglasung"
    assert out["source"]["sheet"] == "Comp"
    assert "05ud-Energsign" in [o["value"] for o in out["options"]]


def test_empty_reserved_slots_are_flagged_not_hidden(mini):
    """``'c-'``/``'d-'`` are legal Excel choices that resolve to nothing.

    They are enumerated (the list is a property of the file) and flagged, because
    selecting one silently zeroes the item — the failure this unit exists to stop.
    """
    out = cs.list_options(mini, "Windows!F23")
    assert out["option_count"] == 4
    assert out["usable_count"] == 2
    assert {o["value"] for o in out["options"] if o["placeholder"]} == {"c-", "d-"}


def test_non_validated_cell_says_so(mini):
    out = cs.list_options(mini, "Windows!V16")
    assert out["kind"] is None
    assert "no data validation" in out["reason"]


# ── 2. membership: refuse, never blank the cell ────────────────────────────────

def test_option_match_is_case_and_whitespace_insensitive(mini):
    """The workbook itself is inconsistent (``05ud-Energsign`` in the catalogue vs
    ``05ud-energsign`` in ``Variants!I604``), and Excel's list validation is
    case-insensitive — so matching is, and the *catalogue's* spelling is written."""
    out = cs.list_options(mini, "Windows!Z23")
    check = cs.check_option(out, "  05UD-energsign ")
    assert check["ok"] is True
    assert check["value"] == "05ud-Energsign"


def test_near_miss_is_refused_with_suggestions(mini):
    out = cs.list_options(mini, "Windows!F23")
    check = cs.check_option(out, "Type 1.2")
    assert check["ok"] is False
    assert "b-Type 1.2" in check["suggestions"]
    assert "silently removes the component" in check["reason"]


def test_placeholder_choice_is_refused_by_plan(mini):
    plan = cs.plan_choice(mini, "Windows!F23", "c-")
    assert plan["status"] == "refused"
    assert "reserved empty slot" in plan["reason"]


def test_invalid_value_leaves_the_cell_untouched(mini, tmp_path):
    result = cs.apply_choices(mini, {"Windows!F23": "z-Not a type"},
                              out_dir=tmp_path / "out")
    assert result["applied"] == []
    assert len(result["refused"]) == 1
    wb = openpyxl.load_workbook(result["path"], data_only=False)
    try:
        assert wb["Windows"]["F23"].value == "a-Type 1.1"     # unchanged
        assert wb["Windows"]["G23"].value == '=IF(F23="","",F23)'
    finally:
        wb.close()


# ── 3. write a choice; never write a mirror ────────────────────────────────────

def test_valid_choice_is_written_and_mirrors_are_byte_identical(mini, tmp_path):
    result = cs.apply_choices(mini, {"Windows!F23": "b-Type 1.2"},
                              out_dir=tmp_path / "out")
    assert result["refused"] == []
    assert result["applied"][0]["write_target"] == "Windows!F23"
    assert result["applied"][0]["was"] == "a-Type 1.1"
    audit = result["formula_audit"]
    assert audit["status"] == "identical"
    assert audit["formulas_changed_count"] == 0
    assert audit["formula_cells_checked"] >= 3          # G23, U23, W16
    wb = openpyxl.load_workbook(result["path"], data_only=False)
    try:
        assert wb["Windows"]["F23"].value == "b-Type 1.2"
        assert wb["Windows"]["G23"].value == '=IF(F23="","",F23)'
        assert wb["Windows"]["U23"].value == "=G23"
    finally:
        wb.close()


def test_a_mirror_write_is_redirected_to_its_leaf(mini, tmp_path):
    """``Windows!Y23`` is list-validated *and* holds ``=Z23``.  The write lands on
    ``Z23``, the cell that actually holds the pick — never on the mirror (D13)."""
    result = cs.apply_choices(mini, {"Windows!Y23": "05ud-Energsign"},
                              out_dir=tmp_path / "out")
    assert result["refused"] == []
    assert result["applied"][0]["write_target"] == "Windows!Z23"
    wb = openpyxl.load_workbook(result["path"], data_only=False)
    try:
        assert wb["Windows"]["Y23"].value == "=Z23"          # mirror intact
        assert wb["Windows"]["Z23"].value == "05ud-Energsign"
    finally:
        wb.close()


def test_a_value_the_leafs_own_dropdown_rejects_is_refused(mini, tmp_path):
    """``Windows!U23`` is validated against the *glazing* catalogue but resolves
    back to ``Windows!F23``, whose dropdown lists window *types*.  A value legal at
    the shown cell but illegal at the leaf is refused, not written — otherwise the
    write lands in a cell whose own validation rejects it."""
    result = cs.apply_choices(mini, {"Windows!U23": "05ud-Energsign"},
                              out_dir=tmp_path / "out")
    assert result["applied"] == []
    reason = result["refused"][0]["reason"]
    assert "resolves to Windows!F23" in reason
    wb = openpyxl.load_workbook(result["path"], data_only=False)
    try:
        assert wb["Windows"]["U23"].value == "=G23"
        assert wb["Windows"]["F23"].value == "a-Type 1.1"
    finally:
        wb.close()


# ── 4. the lever surface ───────────────────────────────────────────────────────

def test_component_cells_skips_mirrors_and_foreign_values(mini):
    """Only ``Z23`` qualifies: ``U23`` is a formula (D13) and the rest of the
    validated block is empty.  A cell whose current value is not a member of the
    catalogue is not a target either."""
    cells = cs.component_cells(mini, "PHPP_Komponenten_Liste_Verglasung")
    assert cells == ["Windows!Z23"]


def test_component_lever_is_registered_and_refuses_scalars():
    from app import phpp_graph_eval

    specs = phpp_graph_eval._LEVER_SPECS
    assert specs["glazing_component"]["kind"] == "component"
    assert specs["glazing_component"]["option_list"] == \
        "PHPP_Komponenten_Liste_Verglasung"
    assert specs["window_frame_component"]["option_list"] == \
        "PHPP_Komponenten_Liste_Fensterrahmen"
    # window_uw / glazing_g are outcomes, not inputs — they refuse constructively.
    assert specs["window_uw"]["kind"] == "not_an_input"
    assert specs["window_uw"]["instead"] == "glazing_component"
    assert specs["glazing_g"]["instead"] == "glazing_component"


def test_writable_levers_reports_the_component_lever(mini):
    """Registration only bites if the graph-derived catalogue reports it: the
    toolkit short-circuits ``evaluate_change`` (before a 43-second recalc) on
    exactly this set, so a lever missing here is a lever that cannot be used."""
    from types import SimpleNamespace

    from app import phpp_bridge, phpp_graph_eval, phpp_graph_store

    graph = phpp_bridge.compile_graph(str(mini))
    knowledge = phpp_bridge.build_knowledge(graph, str(mini))
    # what phpp_brain._upgrade_validations_in_place does on every real session
    knowledge.validations = phpp_graph_store._extract_validations_from_xml(mini)
    session = SimpleNamespace(graph=graph, knowledge=knowledge, path=str(mini),
                              sha256="")
    rows = {r["lever"]: r for r in phpp_graph_eval.writable_levers(session)}
    assert "glazing_component" in rows
    row = rows["glazing_component"]
    assert row["kind"] == "component"
    assert row["cells"] == ["Windows!Z23"]
    assert row["option_list"] == "PHPP_Komponenten_Liste_Verglasung"
    # the catalogue itself (Comp!ACG13:ACG16) is never a write target
    assert not any(c.startswith("Comp!") for c in row["cells"])


def test_not_an_input_lever_never_writes(mini, tmp_path):
    from app import phpp_graph_eval

    wb = openpyxl.load_workbook(mini, data_only=False)
    wbc = openpyxl.load_workbook(mini, data_only=True)
    try:
        applied, not_writable = phpp_graph_eval._apply_changes(
            wb, wbc, {"window_uw": 0.8}, mini)
    finally:
        wb.close()
        wbc.close()
    assert applied == []
    assert not_writable[0]["lever"] == "window_uw"
    assert not_writable[0]["instead"] == "glazing_component"
    assert "not a cell anyone writes" in not_writable[0]["action"]
    # the refusal carries the vocabulary — a refusal without it invites the next guess
    options = not_writable[0]["options"]
    assert "05ud-Energsign" in options["values"]
    assert options["write_targets"] == ["Windows!Z23"]
    assert "Comp!ACG13:ACG16" in options["source"]


def test_component_lever_writes_through_apply_changes(mini, tmp_path):
    from app import phpp_graph_eval

    out = tmp_path / "lever.xlsx"
    import shutil

    shutil.copyfile(mini, out)
    wb = openpyxl.load_workbook(out, data_only=False)
    wbc = openpyxl.load_workbook(mini, data_only=True)
    try:
        applied, not_writable = phpp_graph_eval._apply_changes(
            wb, wbc, {"glazing_component": "06ud-Flora new"}, mini)
        wb.save(out)
    finally:
        wb.close()
        wbc.close()
    assert applied == ["glazing_component"]
    assert not_writable == []
    check = openpyxl.load_workbook(out, data_only=False)
    try:
        assert check["Windows"]["Z23"].value == "06ud-Flora new"
        assert check["Windows"]["U23"].value == "=G23"      # mirror untouched
    finally:
        check.close()


def test_component_lever_refuses_an_uncertified_name(mini, tmp_path):
    from app import phpp_graph_eval

    wb = openpyxl.load_workbook(mini, data_only=False)
    wbc = openpyxl.load_workbook(mini, data_only=True)
    try:
        applied, not_writable = phpp_graph_eval._apply_changes(
            wb, wbc, {"glazing_component": "Some triple glazing"}, mini)
    finally:
        wb.close()
        wbc.close()
    assert applied == []
    assert "Legal choices include" in not_writable[0]["action"]


# ── 5. reference workbook (manual, not CI) ─────────────────────────────────────

@pytest.mark.slow
def test_reference_options_for_windows_f23():
    """Measured on the real file: 26 options from ``Windows!FS177:FS203``, of
    which 4 are real window types (``a-Type 1.1`` … ``d-Type 1.4``) and 22 are
    empty reserved slots."""
    if not REFERENCE.exists():
        pytest.skip("reference workbook not present")
    out = cs.list_options(REFERENCE, "Windows!F23")
    assert out["current"] == "a-Type 1.1"
    assert out["option_count"] == 26
    assert out["usable_count"] == 4
    assert out["source"]["ref"] == "FS177:FS203"


@pytest.mark.slow
def test_template_options_for_windows_f23():
    """The optional empty template exposes 26 slots and no usable window types."""
    require_optional(TEMPLATE)
    tpl = cs.list_options(TEMPLATE, "Windows!F23")
    assert tpl["option_count"] == 26
    assert tpl["usable_count"] == 0


@pytest.mark.slow
def test_reference_glazing_targets_are_the_active_variant_column():
    """The glazing catalogue is offered at 26 window-type rows × 100 variant
    columns; only the 4 populated rows of the **active** column (``Variants!E9``=1
    → column G) are write targets."""
    if not REFERENCE.exists():
        pytest.skip("reference workbook not present")
    cells = cs.component_cells(REFERENCE, "PHPP_Komponenten_Liste_Verglasung")
    assert cells == ["Variants!G604", "Variants!G613",
                     "Variants!G622", "Variants!G631"]


@pytest.mark.slow
def test_reference_write_moves_the_area_weighted_uw(tmp_path):
    """Measured: ``Windows!F23`` 'a-Type 1.1' → 'd-Type 1.4' (frame 01ud, Uf 1.59,
    120 mm → frame 04ud, Uf 1.94, 80 mm) moves ``Windows!W16`` off 1.4009660431."""
    if not REFERENCE.exists():
        pytest.skip("reference workbook not present")
    result = cs.apply_choices(REFERENCE, {"Windows!F23": "d-Type 1.4"},
                              out_dir=tmp_path)
    assert result["refused"] == []
    assert result["formula_audit"]["status"] == "identical"
    v = cs.verify_choice(REFERENCE, result["path"],
                         ["Windows!W16", "Windows!V16"])
    assert v["status"] == "moved"
    assert "Windows!W16" in v["moved"]
    assert v["witnesses"]["Windows!V16"]["moved"] is False   # no window was lost
