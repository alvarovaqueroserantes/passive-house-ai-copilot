"""U4 — the write address and the editability verdict (``app/resolve_input``).

Two tiers, and the difference matters for CI:

* The **fast** tests run against hand-built node maps and a purpose-built ~6 kB
  workbook generated into ``tmp_path``.  They are CI-real: they need no PHPP file,
  and ``.gitignore`` excludes ``*.xlsx`` so a committed real-workbook fixture is not
  an option (``git ls-files '*.xlsx'`` returns nothing).  Every governing rule —
  the alias hop, the ``INDEX`` selector hop, the ambiguity refusal, the VLOOKUP
  join, D13, D14 and the protection lattice — is pinned here.
* The ``slow`` tests re-run the same rules against the real PHPP_EN_V10.6 workbooks.
  They are the manual, one-machine proof of the measured numbers quoted in the
  module docstring; the default run skips them.

The node maps below are transcribed verbatim from the real workbook (formula text
and cached value both), so a fast test failing means the *rule* changed, not that a
fixture drifted.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from app import resolve_input as R
from app.tool_schemas import CELL_FIELDS, EDITABLE_STATES, PRECISION_STATES, PROTECTION_STATES

# ── fixtures: the real chains, transcribed cell by cell ────────────────────────


def _node(coord, value=None, formula=None):
    sheet, cell = coord.split("!", 1)
    return {"id": coord, "sheet": sheet, "cell": cell, "value": value, "formula": formula}


def _nodes(*rows):
    return {r["id"]: r for r in rows}


#: The n50 chain, exactly as measured on PHPP_EN_V10.6_Variants_AKTUELL.xlsx:
#: Ventilation!D23 -> Variants!E839 (mirror) -> Variants!G839 (the literal 0.6).
#: G839..L839 all hold 0.6, which is precisely why the INDEX selector has to be
#: *evaluated* rather than value-matched.
N50_NODES = _nodes(
    _node("Ventilation!D23", 0.6, "=Variants!E839"),
    _node("Ventilation!M23", 0.6, "=D23"),
    _node("Variants!E839", 0.6,
          '=IF(INDEX(F839:DA839,$E$9+1)="","",INDEX(F839:DA839,$E$9+1))'),
    _node("Variants!F839", "#VALUE!",
          "=HLOOKUP(IF(Comparison!$AN$15=4,Comparison!$AN$20,Comparison!$AN$21),F:DA,ROW())"),
    _node("Variants!G839", 0.6),
    _node("Variants!H839", 0.6),
    _node("Variants!I839", 0.6),
    _node("Variants!J839", 0.6),
    _node("Variants!K839", 0.6),
    _node("Variants!L839", 0.6),
    _node("Variants!E8", "1-Baseline"),
    _node("Variants!E9", 1, '=IF(E8<>"",VALUE(LEFT(E8,FIND("-",E8)-1)),"")'),
)

#: The roof-insulation lambda chain: U-values!M98 -> F98 (a string-keyed VLOOKUP
#: into the Variants assembly block) -> Variants!E374 (mirror) -> Variants!G374.
LAMBDA_NODES = _nodes(
    _node("U-values!M98", 0.039, "=F98"),
    _node("U-values!F98", 0.039,
          '=IF(E98="","",VLOOKUP(LEFT(E98,1),Variants!$B$370:$DA$421,$C106,0))'),
    _node("U-values!E98", "c-Insulation roof kingspan TT46"),
    _node("U-values!C106", 4, "=4+IF(Q92=1,2,0)"),
    _node("Variants!B370", "a"), _node("Variants!E370", 0.023, "=INDEX(F370:DA370,$E$9+1)"),
    _node("Variants!B372", "b"), _node("Variants!E372", 0.035, "=INDEX(F372:DA372,$E$9+1)"),
    _node("Variants!B374", "c"),
    _node("Variants!E374", 0.039, "=INDEX(F374:DA374,$E$9+1)"),
    _node("Variants!G374", 0.039),
    _node("Variants!H374", 0.039),
    _node("Variants!I374", 0.024),
    _node("Variants!B376", "d"),
    _node("Variants!E376", 0.039, "=INDEX(F376:DA376,$E$9+1)"),
    _node("Variants!G376", 0.039),
    _node("Variants!E8", "1-Baseline"),
    _node("Variants!E9", 1, '=IF(E8<>"",VALUE(LEFT(E8,FIND("-",E8)-1)),"")'),
)

#: The same n50 chain as it arrives in the *untouched template*: identical formulas,
#: no cached values at all.  A value-only rule would refuse the whole chain here,
#: which is why the alias hop is structural and ``_reproduces`` accepts both-empty.
EMPTY_NODES = _nodes(
    _node("Ventilation!D23", None, "=Variants!E839"),
    _node("Variants!E839", None,
          '=IF(INDEX(F839:DA839,$E$9+1)="","",INDEX(F839:DA839,$E$9+1))'),
    _node("Variants!E8", "1-"),
    _node("Variants!E9", 1, '=IF(E8<>"",VALUE(LEFT(E8,FIND("-",E8)-1)),"")'),
)


# ── resolution ─────────────────────────────────────────────────────────────────


def test_n50_display_cell_resolves_to_the_active_variant_slot():
    """The gate: Ventilation!D23 -> Variants!G839, not one hop short at E839."""
    res = R.resolve_input(N50_NODES, "Ventilation!D23")

    assert res["status"] == "resolved"
    assert res["write_target"] == "Variants!G839"
    assert [h["kind"] for h in res["hops"]] == ["alias", "index"]
    assert res["reached_via"] == ["Variants!E839", "Variants!G839"]
    assert res["precision"] == "exact"


def test_resolution_records_the_selectors_it_was_resolved_under():
    """D14 — the last hop depends on Variants!E9, itself parsed out of E8."""
    res = R.resolve_input(N50_NODES, "Ventilation!D23")

    assert res["resolved_under"] == {"Variants!E8": "1-Baseline", "Variants!E9": 1}


def test_index_hop_is_not_a_value_match_when_six_members_share_the_value():
    """G839..L839 all hold 0.6; only the *evaluated* selector picks G."""
    matches = [c for c in ("Variants!G839", "Variants!H839", "Variants!I839",
                           "Variants!J839", "Variants!K839", "Variants!L839")
               if N50_NODES[c]["value"] == 0.6]
    assert len(matches) == 6, "the fixture must keep the ambiguity it exists to prove"

    assert R.resolve_input(N50_NODES, "Variants!E839")["write_target"] == "Variants!G839"


def test_index_hop_follows_the_active_variant_selector():
    """Change E9 and the write address moves with it — resolution is value-dependent."""
    shifted = dict(N50_NODES)
    shifted["Variants!E9"] = _node("Variants!E9", 3, N50_NODES["Variants!E9"]["formula"])

    res = R.resolve_input(shifted, "Variants!E839")

    assert res["write_target"] == "Variants!I839"      # F + 3 = I
    assert res["resolved_under"]["Variants!E9"] == 3


def test_unevaluable_index_selector_with_many_equal_members_is_refused():
    """Ambiguity is a refusal, never a guess."""
    blind = dict(N50_NODES)
    blind["Variants!E9"] = _node("Variants!E9", None, "=broken")

    res = R.resolve_input(blind, "Variants!E839")

    assert res["status"] == "refused"
    assert res["write_target"] is None
    assert res["stopped_at"] == "Variants!E839"
    assert "ambiguous" in res["reason"]


def test_unevaluable_index_selector_with_one_matching_member_is_table_precision():
    """A unique value match is accepted, but only as the weaker `table` claim."""
    blind = dict(N50_NODES)
    blind["Variants!E9"] = _node("Variants!E9", None, "=broken")
    for c in ("H839", "I839", "J839", "K839", "L839"):
        blind[f"Variants!{c}"] = _node(f"Variants!{c}", 0.9)

    res = R.resolve_input(blind, "Variants!E839")

    assert res["write_target"] == "Variants!G839"
    assert res["precision"] == "table"


def test_u_value_lambda_resolves_through_the_string_keyed_vlookup():
    """The gate: U-values!M98 -> Variants!G374, reported as a `joined` claim."""
    res = R.resolve_input(LAMBDA_NODES, "U-values!M98")

    assert res["status"] == "resolved"
    assert res["write_target"] == "Variants!G374"
    assert [h["kind"] for h in res["hops"]] == ["alias", "vlookup", "index"]
    assert res["precision"] == "joined", "a string-keyed join is a weaker claim"
    assert res["resolved_under"]["U-values!C106"] == 4
    assert res["resolved_under"]["Variants!E9"] == 1


def test_vlookup_with_an_ambiguous_key_is_refused():
    """Two rows carrying the same key must refuse, not take the first."""
    dupe = dict(LAMBDA_NODES)
    dupe["Variants!B376"] = _node("Variants!B376", "c")

    res = R.resolve_input(dupe, "U-values!M98")

    assert res["status"] == "refused"
    assert "matches 2 rows" in res["reason"]


def test_approximate_vlookup_is_refused():
    """range_lookup TRUE means the row it lands on is not statically resolvable."""
    approx = dict(LAMBDA_NODES)
    approx["U-values!F98"] = _node(
        "U-values!F98", 0.039,
        '=IF(E98="","",VLOOKUP(LEFT(E98,1),Variants!$B$370:$DA$421,$C106,1))')

    res = R.resolve_input(approx, "U-values!M98")

    assert res["status"] == "refused"
    assert "approximate-match" in res["reason"]


def test_a_transform_is_never_mistaken_for_a_pass_through():
    """=A1*1.2 references one cell but is not a mirror — the value check catches it."""
    nodes = _nodes(_node("S!B1", 12.0, "=A1*1.2"), _node("S!A1", 10.0))

    res = R.resolve_input(nodes, "S!B1")

    assert res["status"] == "refused"
    assert "transform" in res["reason"]


def test_a_formula_free_cell_is_its_own_write_target():
    res = R.resolve_input(N50_NODES, "Variants!G839")

    assert res["status"] == "input"
    assert res["write_target"] == "Variants!G839"
    assert res["hops"] == []


def test_a_cycle_is_refused_rather_than_walked():
    nodes = _nodes(_node("S!A1", 1.0, "=B1"), _node("S!B1", 1.0, "=A1"))

    res = R.resolve_input(nodes, "S!A1")

    assert res["status"] == "refused"
    assert "circular" in res["reason"]


def test_resolution_is_file_agnostic_on_an_empty_template():
    """The same rule, the same target, on a workbook with no cached values at all.

    Nothing is matched by name, sheet or coordinate: the alias hop is structural
    and the INDEX hop reads the template's own E9=1.  This is the file-agnosticism
    proof in miniature; its full-workbook twin is the ``slow`` test below.
    """
    res = R.resolve_input(EMPTY_NODES, "Ventilation!D23")

    assert res["write_target"] == "Variants!G839"
    assert res["resolved_under"] == {"Variants!E8": "1-", "Variants!E9": 1}


# ── protection ─────────────────────────────────────────────────────────────────


@pytest.fixture()
def protected_workbook(tmp_path: Path) -> Path:
    """A ~6 kB workbook with one enforced sheet, one declared-only sheet.

    ``Locked!`` asserts ``<sheetProtection sheet="1">`` and has one unlocked input
    cell; ``Open!`` declares protection *without* ``sheet="1"`` — the exact shape an
    ``.xlsx`` re-save of a protected ``.xlsm`` degrades to.
    """
    import openpyxl
    from openpyxl.styles import Protection

    wb = openpyxl.Workbook()
    locked = wb.active
    locked.title = "Locked"
    locked.protection.sheet = True
    locked["A1"] = 1.0                                   # locked by default
    locked["B1"] = 2.0
    locked["B1"].protection = Protection(locked=False)   # a real input cell
    locked["C1"] = "=A1"                                 # locked formula

    open_sheet = wb.create_sheet("Open")
    open_sheet.protection.sheet = False
    open_sheet.protection.formatCells = False            # declared, not enforced
    open_sheet["A1"] = 3.0
    open_sheet["A1"].protection = Protection(locked=True)

    path = tmp_path / "protection.xlsx"
    wb.save(path)
    return path


def test_protection_distinguishes_enforced_from_declared_only(protected_workbook):
    model = R.build_protection_model(protected_workbook)

    assert model.sheet_state("Locked") == "enforced"
    assert model.sheet_state("Open") == "declared_only"
    assert model.locked("Locked!A1") is True
    assert model.locked("Locked!B1") is False
    assert model.locked("Open!A1") is True
    assert model.summary()["unlocked_cells"] == 1


def test_an_unreadable_file_degrades_to_declared_only(tmp_path):
    """The conservative reading — never a crash, and never a promotion to writable."""
    bogus = tmp_path / "not-a-workbook.xlsx"
    bogus.write_bytes(b"this is not a zip")

    model = R.build_protection_model(bogus)

    assert model.sheet_state("Anything") == "declared_only"
    assert model.locked("Anything!A1") is True


# ── the verdict ────────────────────────────────────────────────────────────────


def _protection(**sheets):
    """A hand-built ProtectionModel: ``_protection(Variants="declared_only")``."""
    unlocked = sheets.pop("_unlocked", {})
    return R.ProtectionModel(dict(sheets), {k: set(v) for k, v in unlocked.items()},
                             source="test")


def test_verdict_row_matches_the_cell_fields_contract():
    verdict = R.cell_verdict(N50_NODES, "Variants!E839")

    for field in CELL_FIELDS:
        assert field in verdict, field
    assert verdict["protection"] in PROTECTION_STATES
    assert verdict["editable"] in EDITABLE_STATES
    assert verdict["precision"] in PRECISION_STATES


def test_writing_the_variant_mirror_is_refused_citing_d13_with_the_formula():
    """The gate: a write to Variants!E839 is refused, D13 is cited, the formula quoted."""
    prot = _protection(Variants="declared_only")

    decision = R.may_write(N50_NODES, "Variants!E839", protection=prot)

    assert decision["allowed"] is False
    assert "D13" in decision["reason"]
    assert 'INDEX(F839:DA839,$E$9+1)' in decision["reason"]
    assert decision["target"] == "Variants!G839"
    assert decision["redirect"] is True


def test_a_refusal_carries_the_alternatives_not_just_the_no():
    prot = _protection(Variants="declared_only")

    verdict = R.cell_verdict(N50_NODES, "Variants!E839", protection=prot)

    assert verdict["writable"] is False
    assert verdict["editable"] == "override"   # unlocked formula: typeable, not writable
    assert [c["coordinate"] for c in verdict["change_instead"]] == ["Variants!G839"]
    assert len(verdict["change_instead"]) <= R.MAX_ALTERNATIVES


def test_an_unlocked_formula_cell_needs_an_explicit_override_and_yields_a_restore():
    prot = _protection(Variants="declared_only")

    refused = R.may_write(N50_NODES, "Variants!E839", protection=prot)
    allowed = R.may_write(N50_NODES, "Variants!E839", protection=prot, override=True)

    assert refused["allowed"] is False
    assert allowed["allowed"] is True
    assert allowed["restore"] == N50_NODES["Variants!E839"]["formula"]


def test_a_locked_formula_cell_is_never_unlocked_by_an_override():
    prot = _protection(Ventilation="enforced")

    decision = R.may_write(N50_NODES, "Ventilation!D23", protection=prot, override=True)

    assert decision["allowed"] is False
    assert decision["verdict"]["editable"] == "locked"


def test_the_write_path_routes_to_the_leaf_and_the_leaf_is_writable():
    prot = _protection(Ventilation="enforced", Variants="declared_only",
                       _unlocked={"Variants": {"G839"}})

    decision = R.resolve_write(N50_NODES, "Ventilation!D23", protection=prot)

    assert decision["allowed"] is True
    assert decision["target"] == "Variants!G839"
    assert decision["redirect"] is True


def test_verdict_without_a_protection_model_still_refuses_every_formula_cell():
    """Formula presence decides a write on its own, so a missing model is safe."""
    for coord in ("Ventilation!D23", "Ventilation!M23", "Variants!E839"):
        assert R.may_write(N50_NODES, coord)["allowed"] is False


def test_histogram_does_not_call_everything_editable():
    prot = _protection(Ventilation="enforced", Variants="declared_only",
                       _unlocked={"Variants": {"G839", "H839"}})

    hist = R.editability_histogram(
        N50_NODES,
        ["Ventilation!D23", "Ventilation!M23", "Variants!E839", "Variants!G839",
         "Variants!H839", "Variants!E8"],
        protection=prot,
    )

    assert hist["examined"] == 6
    assert hist["editable"]["locked"] == 2       # D23, M23 — locked formulas
    assert hist["editable"]["override"] == 1     # E839 — unlocked formula
    assert hist["editable"]["input"] == 3        # G839, H839, E8
    assert hist["redirected_to_a_deeper_cell"] == 3


# ── the real workbooks (manual, one-machine — see the module docstring) ─────────

# ── the real workbooks: resolved by tests/workbooks.py, overridable by env ────
from tests.workbooks import (TESTDATA_DIR as _RAW,
                             PROJECT_WORKBOOK as _PROJECT,
                             TEMPLATE_WORKBOOK as _TEMPLATE,
                             require_optional)


def _session_graph(path: Path):
    from app import phpp_brain

    if path == _TEMPLATE:
        require_optional(path)
    elif not path.exists():
        pytest.skip(f"{path.name} not present")
    return phpp_brain.get_session(str(path)).graph


@pytest.mark.slow
@pytest.mark.parametrize("path", [_PROJECT, _TEMPLATE], ids=["project", "template"])
def test_n50_resolves_to_the_same_slot_in_both_workbooks(path):
    """File-agnosticism: identical target, zero name/sheet/coordinate matching."""
    graph = _session_graph(path)

    res = R.resolve_input(graph, "Ventilation!D23")

    assert res["write_target"] == "Variants!G839"
    assert set(res["resolved_under"]) == {"Variants!E8", "Variants!E9"}


@pytest.mark.slow
def test_lambda_resolves_through_the_real_assembly_block():
    graph = _session_graph(_PROJECT)

    res = R.resolve_input(graph, "U-values!M98")

    assert res["write_target"] == "Variants!G374"
    assert res["precision"] == "joined"


@pytest.mark.slow
def test_measured_protection_states_on_the_real_files():
    """Protection states measured on the .xlsx pair (the format this platform analyzes).

    The .xlsm asserted 39/42 enforced sheets — the three not enforced (Check,
    U-values, Variants) are where writes land. A .xlsx re-save strips all of it:
    the project carries 0 enforced sheets and the template carries 1 ("Brief
    instructions"). The code must read that from the XML, not assume it.
    """
    if not _PROJECT.exists():
        pytest.skip("reference workbooks not present")
    require_optional(_TEMPLATE)

    project = R.build_protection_model(_PROJECT).summary()
    template = R.build_protection_model(_TEMPLATE).summary()

    assert len(project["enforced_sheets"]) == 0  # the .xlsx re-save strips the .xlsm's 39/42
    assert len(template["enforced_sheets"]) == 1


@pytest.mark.slow
def test_fifty_named_range_targets_write_no_formula_cell():
    """The fuzz gate, on the real file: zero formula-cell writes."""
    import random
    import zipfile

    from app.phpp_graph_store import _defined_names_from_xml, _sheet_file_map

    graph = _session_graph(_PROJECT)
    protection = R.build_protection_model(_PROJECT)
    with zipfile.ZipFile(_PROJECT) as zf:
        _sheets, wb_xml = _sheet_file_map(zf)
        names = _defined_names_from_xml(wb_xml)

    coords = set()
    for ref in names.values():
        sheet, _, body = ref.split(",")[0].strip().rpartition("!")
        body = body.replace("$", "").split(":")[0]
        sheet = sheet.strip().strip("'")
        if sheet and R._CELL_RE.match(body):
            coords.add(f"{sheet}!{body}")

    random.seed(4)
    nodes = R._nodes_of(graph)
    for coord in random.sample(sorted(coords), 50):
        decision = R.resolve_write(graph, coord, protection=protection)
        if decision["allowed"]:
            assert R._formula(nodes, decision["target"]) is None, decision["target"]


def test_infer_thickness_cell_is_the_row_below_the_lambda_literal_only_when_the_value_agrees():
    from app.resolve_input import infer_thickness_cell
    values = {"Variants!G377": 100, "Variants!G371": 120, "Variants!G373": 0.12}
    assert infer_thickness_cell("Variants!G376", 100, values.get) == "Variants!G377"
    assert infer_thickness_cell("Variants!G370", 120.0, values.get) == "Variants!G371"
    # the neighbour holds a different number → not the thickness → no target
    assert infer_thickness_cell("Variants!G372", 175, values.get) is None
    assert infer_thickness_cell("Variants!G376", None, values.get) is None
    assert infer_thickness_cell("nonsense", 100, values.get) is None
