"""W3 — "what do I actually change?" (``app/change_plan``).

Same two tiers as ``test_resolve_input`` / ``test_kpi_breakdown``: the fast tests
are CI-real and run against a hand-built ``U-values`` assembly transcribed from
the real sheet's geometry (the ``U_Werte_Bauteil_<N>_*`` named ranges, the λ
header row, the picker column to the left of the block); the ``slow`` tests
re-run them against the real workbooks and are skipped by default.

The governing rule under test is the module's premise: a U-value is not an input,
so the plan must name the *layer build and the component picked* — and must
refuse, under D13, to name the formula cell that displays the number.
"""
from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import change_plan as CP
from app.tool_schemas import CELL_FIELDS


# ── fixtures ──────────────────────────────────────────────────────────────────

def _node(coord, value=None, formula=None):
    sheet, cell = coord.split("!", 1)
    return {"id": coord, "sheet": sheet, "cell": cell, "value": value,
            "formula": formula}


def _graph(nodes: dict, edges=()):
    import networkx as nx

    g = nx.DiGraph()
    g.add_nodes_from(nodes)
    g.add_edges_from(edges)
    return SimpleNamespace(nodes=nodes, graph=g)


#: The real shape of the roof block, transcribed: the thickness cell holds
#: ``=G99`` whose own formula is a three-argument ``INDEX`` into the Variants
#: material library — which ``resolve_input`` refuses, so this is the exact case
#: where a plan must fall back to the picker rather than to a coordinate.
_INDEX_LOOKUP = ('=IF(E14="","",INDEX(Variants!$E$370:$E$421,'
                 'MATCH(LEFT(E14,1),Variants!$B$370:$B$421,0)+1,1))')


def _roof_nodes():
    return {
        "U-values!L8": _node("U-values!L8", "Roof TBC"),
        # header row, one above the block — this is what identifies the λ columns
        "U-values!L12": _node("U-values!L12", "Area section 1"),
        "U-values!M12": _node("U-values!M12", "l [W/(mK)]"),
        "U-values!N12": _node("U-values!N12", "Area section 2 (optional)"),
        "U-values!O12": _node("U-values!O12", "l [W/(mK)]"),
        "U-values!R12": _node("U-values!R12", "Thickness [mm]"),
        # layer 1 — a thin finish, low thickness, high λ
        "U-values!L13": _node("U-values!L13", "EPDM"),
        "U-values!M13": _node("U-values!M13", 0.36),
        "U-values!R13": _node("U-values!R13", 1),
        # layer 2 — the insulation: both its λ and its thickness are computed
        "U-values!E14": _node("U-values!E14", "d-Roof PIR"),
        "U-values!L14": _node("U-values!L14", "Insulation roof"),
        "U-values!M14": _node("U-values!M14", 0.039, "=Variants!G376"),
        "U-values!R14": _node("U-values!R14", 100, "=G14"),
        "U-values!G14": _node("U-values!G14", 100, _INDEX_LOOKUP),
        "Variants!G376": _node("Variants!G376", 0.039),
        # layer 3 — typed straight in
        "U-values!L15": _node("U-values!L15", "Cross laminated timber"),
        "U-values!M15": _node("U-values!M15", 0.13),
        "U-values!R15": _node("U-values!R15", 100),
        # the U-value itself: a formula, and never a write target
        "U-values!R109": _node("U-values!R109", 0.2876778008630334,
                               "=IF(AND(ISNUMBER($M109),ISNUMBER($M108)),1/M108,\"\")"),
    }


def _roof_named_ranges():
    block = [f"U-values!{col}{row}"
             for col in ("L", "M", "N", "O", "P", "Q") for row in (13, 14, 15)]
    return {
        "U_Werte_Bauteil_1_Bezeichnung": {"sheet": "U-values",
                                          "cells": ["U-values!L8"], "is_range": True},
        "U_Werte_Bauteil_1_Teilflaechen": {"sheet": "U-values", "cells": block,
                                           "is_range": True},
        "U_Werte_Bauteil_1_Summe_Breite_Dicke": {
            "sheet": "U-values",
            "cells": ["U-values!R13", "U-values!R14", "U-values!R15"],
            "is_range": True},
        "Lueftung_Infiltrationsluftwechsel_Drucktestluftwechsel": {
            "sheet": "Ventilation", "cells": ["Ventilation!M23"], "is_range": False},
    }


@pytest.fixture
def roof():
    nodes = _roof_nodes()
    nodes["Ventilation!M23"] = _node("Ventilation!M23", 0.6)
    knowledge = SimpleNamespace(
        named_ranges=_roof_named_ranges(),
        labels={"U-values!E14": "Area section 1",
                "U-values!L14": "Insulation roof",
                "U-values!R14": "Thickness [mm]"},
        validations=[],
    )
    edges = [("U-values!G14", "U-values!R14"), ("U-values!E14", "U-values!G14"),
             ("Variants!G376", "U-values!M14")]
    return SimpleNamespace(graph=_graph(nodes, edges), knowledge=knowledge)


def _at(steps, coordinate, key="write_at"):
    for step in steps:
        if step[key] == coordinate:
            return step
    raise AssertionError(f"{coordinate} not among {[s[key] for s in steps]}")


# ── intent ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("text,direction,lever", [
    ("reduce the roof U-value", "reduce", "roof_u"),
    ("what if I improve the wall insulation", "reduce", "wall_u"),
    ("increase the overhang", "increase", "overhang_depth_m"),
    ("improve airtightness n50", "reduce", "n50"),
    ("lower the window Uw", "reduce", "window_uw"),
    ("better heat recovery", "reduce", "ventilation_hr_efficiency"),
    ("something about the garden", None, None),
])
def test_intent_parses_to_a_direction_and_a_known_lever(text, direction, lever):
    parsed = CP.parse_intent(text)

    assert parsed["direction"] == direction
    assert parsed["lever"] == lever


def test_the_physical_verb_follows_the_physics_not_the_wording():
    """``U = 1/(Rsi+Rse+Σ d/λ)``: to REDUCE U you INCREASE thickness."""
    assert CP._verb("reduce", "thickness") == "increase"
    assert CP._verb("reduce", "conductivity") == "reduce"
    assert CP._verb("increase", "thickness") == "reduce"
    assert CP._verb(None, "thickness") == "change"
    assert CP._verb("reduce", "material") == "change"


# ── the assembly route ────────────────────────────────────────────────────────

def test_the_roof_assembly_is_found_by_the_name_a_user_typed(roof):
    found = CP.find_assemblies(roof.graph, roof.knowledge, "roof")

    assert [a["name"] for a in found] == ["Roof TBC"]
    assert found[0]["designation_cell"] == "U-values!L8"


def test_the_insulation_layer_is_the_min_lambda_layer_with_thickness(roof):
    layers = CP.read_layers(roof.graph, roof.knowledge,
                            CP.find_assemblies(roof.graph, roof.knowledge, "roof")[0])

    assert [l["desc"] for l in layers] == ["EPDM", "Insulation roof",
                                           "Cross laminated timber"]
    insulation = CP._eval._find_insulation(layers)
    assert insulation["desc"] == "Insulation roof"
    assert insulation["lam"] == pytest.approx(0.039)
    assert insulation["thickness_cell"] == "U-values!R14"


def test_a_formula_thickness_cell_is_refused_under_d13(roof):
    out = CP.change_plan(roof, "reduce the roof U-value")

    refused = _at(out["blocked"], "U-values!R14", key="coordinate")
    assert refused["writable"] is False
    assert refused["write_at"] is None
    assert "D13" in refused["refusal"]
    assert "U-values!R14" not in [s["write_at"] for s in out["steps"]]


def test_the_u_value_display_cell_is_never_offered_as_a_write_target(roof):
    out = CP.change_plan(roof, "reduce the roof U-value")

    assert "U-values!R109" not in [s["write_at"] for s in out["steps"]]


def test_the_refusal_falls_back_to_the_component_picker_beside_it(roof):
    """The point of the whole module: E14 is where the change is really made."""
    out = CP.change_plan(roof, "reduce the roof U-value")

    picker = _at(out["steps"], "U-values!E14")
    assert picker["writable"] is True
    assert picker["quantity"] == "material"
    assert picker["current_value"] == "d-Roof PIR"
    assert "follow the component chosen" in picker["action"]


def test_a_mirrored_lambda_resolves_to_the_leaf_it_really_lives_in(roof):
    out = CP.change_plan(roof, "reduce the roof U-value")

    lam = _at(out["steps"], "Variants!G376")
    assert lam["coordinate"] == "U-values!M14"
    assert lam["mechanism"] == "resolved_input"
    assert lam["quantity"] == "conductivity"
    assert lam["verb"] == "reduce"
    assert lam["current_value"] == pytest.approx(0.039)


def test_a_writable_thickness_is_named_with_the_verb_and_the_assembly():
    """The other half of the same rule: when it IS a constant, say so plainly."""
    nodes = _roof_nodes()
    nodes["U-values!R14"] = _node("U-values!R14", 100)  # typed, not looked up
    session = SimpleNamespace(
        graph=_graph(nodes),
        knowledge=SimpleNamespace(named_ranges=_roof_named_ranges(), labels={},
                                  validations=[]))

    out = CP.change_plan(session, "reduce the roof U-value")

    step = _at(out["steps"], "U-values!R14")
    assert step["quantity"] == "thickness"
    assert step["verb"] == "increase"
    assert step["action"].startswith("Increase the thickness of the Insulation roof")
    assert "Roof TBC" in step["action"]
    assert step["context"]["thickness_mm"] == 100
    assert out["blocked"] == []


def test_the_row_scan_stays_inside_the_assembly_block(roof):
    """A coordinate from the material library two tables left is worse than none."""
    roof.graph.nodes["U-values!B14"] = _node("U-values!B14", "library entry d")
    roof.graph.nodes["U-values!C14"] = _node("U-values!C14", 230)

    out = CP.change_plan(roof, "reduce the roof U-value")

    named = {s["write_at"] for s in out["steps"]}
    assert "U-values!B14" not in named
    assert "U-values!C14" not in named
    assert "U-values!E14" in named


def test_no_matching_assembly_says_so_rather_than_inventing_one(roof):
    out = CP.change_plan(roof, "reduce the floor slab U-value")

    assert out["steps"] == []
    assert any("no U-values assembly" in n for n in out["notes"])


# ── the named-range route ─────────────────────────────────────────────────────

def test_a_scalar_lever_names_its_named_range_cell_and_its_executor(roof):
    out = CP.change_plan(roof, "improve airtightness n50")

    step = _at(out["steps"], "Ventilation!M23")
    assert step["lever"] == "n50"
    assert step["write_via"] == "evaluate_change"
    assert step["current_value"] == pytest.approx(0.6)
    assert step["context"]["named_range"].startswith("Lueftung_Infiltration")


def test_a_missing_named_range_is_reported_not_fabricated(roof):
    roof.knowledge.named_ranges.pop(
        "Lueftung_Infiltrationsluftwechsel_Drucktestluftwechsel")

    out = CP.change_plan(roof, "improve airtightness n50")

    assert all(s["lever"] != "n50" for s in out["steps"])
    assert any("declares no named range" in n for n in out["notes"])


# ── the component-selection levers ────────────────────────────────────────────

def test_window_uw_answers_with_the_component_rule_not_a_coordinate(roof, monkeypatch):
    """Measured: the concept index answers 'window Uw' with Data-sheet error text."""
    def _boom(*_a, **_kw):  # pragma: no cover - the assertion is that it is not called
        raise AssertionError("the concept index must not be consulted for a "
                             "component-selection lever")

    monkeypatch.setattr(CP, "_concept_steps", _boom)

    out = CP.change_plan(roof, "lower the window Uw")

    assert out["lever"] == "window_uw"
    assert out["steps"] == []
    assert any("component" in n for n in out["notes"])


# ── contract ──────────────────────────────────────────────────────────────────

def test_every_step_carries_a_cell_fields_row(roof):
    out = CP.change_plan(roof, "reduce the roof U-value")

    for step in out["steps"] + out["blocked"]:
        assert set(step["cell"]) == set(CELL_FIELDS), step["coordinate"]
        assert step["cell"]["protection"] in ("enforced", "declared_only")
        assert step["cell"]["editable"] in ("input", "override", "locked")


def test_the_premise_is_always_stated(roof):
    out = CP.change_plan(roof, "reduce the roof U-value")

    assert "cannot be written directly" in out["premise"]


def test_no_step_ever_carries_a_writer(roof):
    """``phpp_graph_eval`` owns the only write path; a plan only points at it."""
    out = CP.change_plan(roof, "reduce the roof U-value")

    for step in out["steps"]:
        assert step["write_via"] in ("evaluate_change", "manual")
        if step["write_via"] == "evaluate_change":
            assert step["lever"] in CP._eval._LEVER_SPECS


def test_no_graph_is_an_error_not_a_crash():
    out = CP.change_plan(SimpleNamespace(graph=None, knowledge=None), "anything")

    assert "error" in out
    assert out["steps"] == []


# ── the real workbooks (manual, one-machine) ──────────────────────────────────

# ── the real workbooks: resolved by tests/workbooks.py, overridable by env ────
from tests.workbooks import (TESTDATA_DIR as _RAW,
                             PROJECT_WORKBOOK as _PROJECT,
                             TEMPLATE_WORKBOOK as _TEMPLATE,
                             require_optional)


def _real_session(path: Path):
    from app import phpp_brain

    if path == _TEMPLATE:
        require_optional(path)
    elif not path.exists():
        pytest.skip(f"{path.name} not present")
    return phpp_brain.get_session(str(path))


@pytest.mark.slow
@pytest.mark.serial_perf
def test_real_file_roof_plan_names_writable_cells_and_refuses_the_formula():
    session = _real_session(_PROJECT)

    started = time.perf_counter()
    out = CP.change_plan(session, "reduce the roof U-value")
    elapsed_ms = (time.perf_counter() - started) * 1000

    # Session compilation is setup; the timer includes the first protection lookup.
    # That lookup reads only the sheets this plan queries, while ProtectionModel.summary()
    # remains the explicit full-workbook path. Keep the user-facing first-call budget here.
    assert elapsed_ms < 2000, f"one call took {elapsed_ms:.0f} ms"
    assert out["lever"] == "roof_u" and out["direction"] == "reduce"

    # Test 6 (2026-08-21): the thickness cell U-values!R99 holds `=G99`, a
    # formula into the variant table — it used to be REFUSED here ("D13 … =G99")
    # and the plan fell back to the material picker E99. `infer_thickness_cell`
    # now resolves it to the value-verified literal in the Variants block
    # (G377, mechanism `variant_table_literal`), so nothing is blocked and the
    # plan names the two explicit insulation levers. This pin was stale for
    # two days because it only runs under `-m ""`.
    assert out["blocked"] == [], out["blocked"]
    named = {s["write_at"] for s in out["steps"]}
    assert named == {"Variants!G377", "Variants!G376"}, named
    thickness = _at(out["steps"], "Variants!G377")
    assert thickness["coordinate"] == "U-values!R99"
    assert thickness["mechanism"] == "variant_table_literal"
    assert thickness["lever"] == "roof_insulation_thickness_mm"
    assert thickness["current_value"] == 100
    lam = _at(out["steps"], "Variants!G376")
    assert lam["coordinate"] == "U-values!M99"
    assert lam["lever"] == "roof_insulation_lambda"
    assert lam["current_value"] == pytest.approx(0.039)


@pytest.mark.slow
def test_real_file_n50_resolves_into_the_active_variant_column():
    session = _real_session(_PROJECT)

    out = CP.change_plan(session, "improve airtightness n50")

    step = _at(out["steps"], "Variants!G839")
    assert step["coordinate"] == "Ventilation!M23"
    assert step["current_value"] == pytest.approx(0.6)
    assert step["lever"] == "n50" and step["write_via"] == "evaluate_change"


@pytest.mark.slow
def test_template_workbook_has_no_named_assembly_and_says_so():
    session = _real_session(_TEMPLATE)

    out = CP.change_plan(session, "reduce the roof U-value")

    assert out["steps"] == []
    assert any("no U-values assembly" in n for n in out["notes"])
