"""Tests for the tool surface.

Tools are the only thing in this platform allowed to produce a number, so what is
pinned here is their contract rather than their prose: a tool that cannot ground a
claim returns an error with a way forward, an error never carries evidence, and no
tool ever substitutes an estimate for a value it failed to obtain.

The workbook itself is faked — compiling the real one takes minutes and
recalculating it takes minutes more, and neither is needed to hold the contract.
"""
from __future__ import annotations

import json
import re
from types import SimpleNamespace

import pytest

from app import criteria_standards, evidence, phpp_graph_eval, toolkit

from .test_derivation import FakeGraph, FakeKnowledge, _ventilation_graph
# The three units that landed behind this surface each own a fixture that IS the
# measured shape of the real workbook (the heating chain, the roof assembly, the
# PHPP window pick). They are imported rather than transcribed again: a second
# copy of a fixture is a second thing to keep true.
from .test_change_plan import _graph as _plain_graph, _roof_named_ranges, _roof_nodes
from .test_criteria_standards import _base_values as _criteria_values
from .test_component_select import mini  # noqa: F401 — a pytest fixture, used by name
from .test_kpi_breakdown import _heating_fixture
# ── the real workbook: resolved by tests/workbooks.py, overridable by env ────
# Only the two `slow` tests at the end of this module touch it; everything above
# them fakes the workbook on purpose (see the module docstring).
from tests.workbooks import PROJECT_WORKBOOK as REAL_WORKBOOK


KPI_NAMES = {
    "Verification!I36": "specific_heating_demand",
    "Verification!I37": "peak_heating_load",
    "Verification!I39": "cooling_demand",
}


@pytest.fixture
def workbook(monkeypatch, tmp_path):
    """A loaded file whose graph is a handful of cells, wired into the tool layer."""
    path = tmp_path / "project.xlsx"
    path.write_bytes(b"not really a workbook")

    graph = FakeGraph({
        "Verification!I36": {"value": 15.2, "formula": "=Annual!M20/Areas!G10"},
        "Verification!I37": {"value": 9.4, "formula": "=Load!M20"},
        "Verification!I39": {"value": 2.0, "formula": "=Cooling!M20"},
    })
    session = SimpleNamespace(
        graph=graph,
        knowledge=FakeKnowledge(named_ranges={
            # n50's real PHPP defined name, so the graph-derived writable-lever
            # catalogue reports it writable in this fake workbook too.
            "Lueftung_Infiltrationsluftwechsel_Drucktestluftwechsel": {
                "sheet": "Ventilation", "cells": ["Ventilation!M23"], "is_range": False}}),
        path=str(path))

    monkeypatch.setattr(toolkit, "_session", lambda args, ctx: session)
    monkeypatch.setattr(toolkit.phpp_bridge, "kpi_names", lambda: dict(KPI_NAMES))
    return SimpleNamespace(ctx={"file_path": str(path)}, session=session, graph=graph)


# ── grounding ─────────────────────────────────────────────────────────────────

def test_every_file_tool_refuses_to_answer_without_a_file():
    file_tools = ["read_file", "explain_number", "kpi_breakdown", "find_levers",
                  "audit_file", "change_plan", "list_component_options",
                  "evaluate_change", "check_compliance"]
    for name in file_tools:
        out = toolkit.dispatch(name, {"changes": {"n50": 0.4}}, {})
        assert out["error"], name
        assert out["data"] is None and out["evidence"] == [], name
    # The first thing a user needs to hear is how to make the tool work.
    assert "Upload" in toolkit.dispatch("read_file", {}, {})["guidance"]


def test_a_file_that_vanished_is_named_not_glossed_over(tmp_path):
    out = toolkit.dispatch("read_file", {}, {"file_path": str(tmp_path / "gone.xlsx")})

    assert out["error"] == "File not found: gone.xlsx"


def test_read_file_cites_every_kpi_it_reports(workbook):
    out = toolkit.read_file({}, workbook.ctx)

    kpis = {k["kpi"]: k["value"] for k in out["data"]["kpis"]}
    assert kpis["specific_heating_demand"] == 15.2
    cells = [r for r in out["evidence"] if r["kind"] == "cell"]
    assert len(cells) == len(KPI_NAMES)
    assert all(r["lane"] == "file_graph" for r in cells)
    assert evidence.unresolved_computed_inputs(out["evidence"]) == []
    assert any(r.get("method") == "kpi_limit_minus_value" for r in out["evidence"])
    excess = [r for r in out["evidence"] if r.get("method") == "kpi_value_above_limit"]
    assert any(r["value"] == pytest.approx(0.2) for r in excess)
    assert out["data"]["disclaimer"] == toolkit.DISCLAIMER


def test_read_file_kpi_rows_carry_the_margin_and_the_limits_source(workbook):
    """The model must never subtract 57.53−15 itself: the margin travels with the row.

    And the limit next to it is a BODYE criterion the platform applies — the
    LIMITS_SOURCE sentence says so, because the evidence beside it is a workbook
    cell and a silent payload would read as if the cell sourced the limit.
    """
    out = toolkit.read_file({}, workbook.ctx)
    rows = {k["kpi"]: k for k in out["data"]["kpis"]}

    assert rows["specific_heating_demand"]["margin"] == pytest.approx(15 - 15.2)
    assert rows["peak_heating_load"]["margin"] == pytest.approx(10 - 9.4)
    assert rows["cooling_demand"]["margin"] == pytest.approx(15 - 2.0)
    assert out["data"]["limits_source"] == toolkit.LIMITS_SOURCE

    workbook.graph.nodes["Verification!I39"]["value"] = ""
    rows = {k["kpi"]: k for k in toolkit.read_file({}, workbook.ctx)["data"]["kpis"]}
    assert rows["cooling_demand"]["margin"] is None


# ── compliance ────────────────────────────────────────────────────────────────

def test_heating_complies_by_load_even_when_demand_fails(workbook, monkeypatch):
    # 18 kWh/(m²·a) is over the 15 limit, but the 9.4 W/m² load is under 10 — which
    # is exactly the alternative Passive House grants, and a naive per-criterion
    # verdict would wrongly fail this building.
    workbook.graph.nodes["Verification!I36"]["value"] = 18.0
    out = toolkit.check_compliance({}, workbook.ctx)

    rows = {r["criterion"]: r for r in out["data"]["criteria"]}
    assert rows["specific_heating_demand"]["status"] == "fail"
    assert rows["peak_heating_load"]["status"] == "pass"
    assert out["data"]["groups"]["heating"] == "pass"
    assert out["data"]["verdict"] == "pass"


def test_a_group_fails_only_when_both_of_its_criteria_fail(workbook):
    workbook.graph.nodes["Verification!I36"]["value"] = 18.0
    workbook.graph.nodes["Verification!I37"]["value"] = 12.0
    out = toolkit.check_compliance({}, workbook.ctx)

    assert out["data"]["groups"]["heating"] == "fail"
    assert out["data"]["verdict"] == "fail"


def test_a_blank_kpi_is_unknown_never_assumed_compliant(workbook):
    workbook.graph.nodes["Verification!I39"]["value"] = ""
    out = toolkit.check_compliance({}, workbook.ctx)

    rows = {r["criterion"]: r for r in out["data"]["criteria"]}
    assert rows["cooling_demand"]["status"] == "unknown"
    assert rows["cooling_demand"]["margin"] is None
    assert out["data"]["verdict"] == "incomplete"


def test_the_binding_criterion_is_the_tightest_margin(workbook):
    out = toolkit.check_compliance({}, workbook.ctx)

    # 15.2 against a 15 limit is the tightest row here. Under PHPP's OWN rule
    # (ROUND(I,0) <= K — Lote C ruling, criteria_standards.judge) it is a pass
    # ON the line: margin 0.0, not the raw -0.2 the old `value <= cap` gave.
    binding = out["data"]["binding_criterion"]
    assert binding["criterion"] == "specific_heating_demand"
    assert binding["status"] == "pass"
    assert binding["margin"] == pytest.approx(0.0)


def test_a_workbook_without_kpi_cells_says_so_instead_of_passing_it(workbook, monkeypatch):
    monkeypatch.setattr(toolkit.phpp_bridge, "kpi_names", lambda: {"Nowhere!A1": "per_demand"})
    out = toolkit.check_compliance({}, workbook.ctx)

    assert out["error"] and "audit_file" in out["guidance"]
    assert out["data"] is None


# ── what-if ───────────────────────────────────────────────────────────────────

def test_a_what_if_without_changes_explains_how_to_ask_for_one(workbook):
    out = toolkit.evaluate_change({}, workbook.ctx)

    assert out["error"] == "No changes given."
    assert "find_levers" in out["guidance"]


def test_no_recalculation_engine_means_no_number_not_an_estimate(workbook, monkeypatch):
    monkeypatch.setattr(toolkit.phpp_bridge, "soffice_available", lambda: False)
    out = toolkit.evaluate_change({"changes": {"n50": 0.4}}, workbook.ctx)

    assert "LibreOffice" in out["error"]
    assert "will not show an approximated KPI" in out["guidance"]
    assert out["data"] is None


def test_a_non_writable_lever_is_refused_before_any_recalculation(workbook, monkeypatch):
    """A wrong lever guess must not pay for a 43-second recalc that writes nothing.

    window_uw is a component lookup, not a cell anyone writes, and the graph-derived
    writable catalogue knows it — so evaluate_design (the LibreOffice path) is never
    reached and the reasons come back immediately.
    """
    monkeypatch.setattr(toolkit.phpp_bridge, "soffice_available", lambda: True)

    def must_not_run(path, changes, **kwargs):
        raise AssertionError("evaluate_design must not run when no lever is writable")

    monkeypatch.setattr(toolkit.phpp_graph_eval, "evaluate_design", must_not_run)
    out = toolkit.evaluate_change({"changes": {"window_uw": 0.8}}, workbook.ctx)
    data = out["data"]

    assert data["verification"]["status"] == "no_changes_applied"
    assert data["applied"] == []
    assert data["exact_outputs"] == {} and data["deltas"] == {}
    assert data["not_writable"][0]["lever"] == "window_uw"
    assert "component lookup" in data["not_writable"][0]["action"]
    assert "window_uw" in data["effect"]
    assert out["evidence"] == []        # nothing was read or written — nothing to cite


def test_an_unknown_lever_is_refused_without_a_recalculation(workbook, monkeypatch):
    monkeypatch.setattr(toolkit.phpp_bridge, "soffice_available", lambda: True)
    monkeypatch.setattr(toolkit.phpp_graph_eval, "evaluate_design",
                        lambda path, changes, **kwargs: (_ for _ in ()).throw(
                            AssertionError("must not run")))

    out = toolkit.evaluate_change({"changes": {"insulation": 5}}, workbook.ctx)

    assert out["data"]["verification"]["status"] == "no_changes_applied"
    assert out["data"]["not_writable"] == [
        {"lever": "insulation",
         "action": "'insulation' is not a lever this platform knows."}]

    # A refusal that does not carry the vocabulary invites the next guess: asked how
    # to improve a built house, the model tried window_u, roof_u and wall_u in turn
    # and spent its whole budget finding out which existed.
    catalogue = out["data"]["levers_available"]
    assert {r["lever"] for r in catalogue} == set(toolkit.phpp_graph_eval._LEVER_SPECS)
    assert all("writable" in r and "action" in r for r in catalogue)


def test_nothing_written_is_reported_not_recalculated(workbook, monkeypatch):
    """If the write machinery itself ends up writing nothing, the honest terminal
    state is `no_changes_applied` — never a KPI list that equals the baseline."""
    monkeypatch.setattr(toolkit.phpp_bridge, "soffice_available", lambda: True)
    monkeypatch.setattr(toolkit.phpp_graph_eval, "evaluate_design",
                        lambda path, changes, **kwargs: {
                            "recalc": {"status": "exact", "baseline_checked": 6},
                            "exact_outputs": {}, "baseline_outputs": {},
                            "deltas": {}, "applied": [],
                            "not_writable": [{"lever": "n50",
                                              "action": "named range missing from this file"}]})
    out = toolkit.evaluate_change({"changes": {"n50": 0.4}}, workbook.ctx)

    assert out["data"]["verification"]["status"] == "no_changes_applied"
    assert out["data"]["exact_outputs"] == {}
    assert out["data"]["not_writable"][0]["lever"] == "n50"
    assert "named range missing" in out["data"]["effect"]


def test_an_unverified_recalculation_reports_nothing_at_all(workbook, monkeypatch):
    monkeypatch.setattr(toolkit.phpp_bridge, "soffice_available", lambda: True)
    monkeypatch.setattr(toolkit.phpp_graph_eval, "evaluate_design",
                        lambda path, changes, **kwargs: {"recalc": {"status": "unverified",
                                                          "reason": "baseline drifted"},
                                               "exact_outputs": {"heating": 11.1}})
    out = toolkit.evaluate_change({"changes": {"n50": 0.4}}, workbook.ctx)

    # The KPI in exact_outputs must not leak: the gate that proves it trustworthy failed.
    assert "baseline drifted" in out["error"]
    assert out["data"] is None and out["evidence"] == []


def test_a_recalc_process_failure_keeps_its_operational_code(workbook, monkeypatch):
    monkeypatch.setattr(toolkit.phpp_bridge, "soffice_available", lambda: True)
    monkeypatch.setattr(toolkit.phpp_graph_eval, "evaluate_design",
                        lambda path, changes, **kwargs: {
                            "recalc": {"status": "failed",
                                        "reason": "BrokenProcessPool: soffice exited 134"},
                            "exact_outputs": {"heating": 11.1}})

    out = toolkit.evaluate_change({"changes": {"n50": 0.4}}, workbook.ctx)

    assert toolkit.failure_code(out) == "RECALC_PROCESS_FAILED"
    assert evidence.REMEDIES["RECALC_PROCESS_FAILED"] in out["guidance"]
    assert out["data"] is None


def test_an_exact_recalculation_derives_its_kpis_from_the_levers(workbook, monkeypatch):
    monkeypatch.setattr(toolkit.phpp_bridge, "soffice_available", lambda: True)
    monkeypatch.setattr(toolkit.phpp_graph_eval, "evaluate_design",
                        lambda path, changes, **kwargs: {
                            "recalc": {"status": "exact", "baseline_checked": 6},
                            "exact_outputs": {"specific_heating_demand": 13.9},
                            "baseline_outputs": {"specific_heating_demand": 15.2},
                            "deltas": {"specific_heating_demand": -1.3},
                            "applied": ["n50"], "not_writable": []})
    out = toolkit.evaluate_change({"changes": {"n50": 0.4}}, workbook.ctx)

    assert out["data"]["exact_outputs"]["specific_heating_demand"] == 13.9
    assert out["data"]["verification"]["status"] == "verified"
    derived = [r for r in out["evidence"] if r["kind"] == "computed"]
    lever = next(r for r in out["evidence"] if r["kind"] == "cell")
    # A derived number that names no source is a fabrication — each KPI points back
    # at the lever that produced it.
    assert derived and all(lever["ref_id"] in r["inputs"] for r in derived)
    delta_ref = next(r for r in derived if r["method"] == "phpp_recalc_delta_scalar")
    by_id = {r["ref_id"]: r for r in out["evidence"]}
    assert delta_ref["value"] == -1.3
    assert {by_id[r]["value"] for r in delta_ref["inputs"]} == {15.2, 13.9, 0.4}
    # A coordinate identifies the cell, not which recalculated copy it came
    # from. Machine-readable roles must survive the model's compact ref view.
    from app.brain import _compact_ref
    kpis = [by_id[r] for r in delta_ref["inputs"]
            if by_id[r].get("coordinate") == "Verification!I36"]
    assert {r.get("field", "after"): r["value"] for r in kpis} == {"before": 15.2, "after": 13.9}
    assert {r["coordinate"] for r in kpis} == {"Verification!I36"}
    assert len({r["ref_id"] for r in kpis}) == 2
    after = next(r for r in kpis if r.get("field") != "before")
    assert after["ref_id"] == evidence.cell_ref(
        "Verification!I36", label="specific_heating_demand after the change",
        value=13.9, unit=after["unit"], exact=True).ref_id
    for ref in kpis:
        compact = _compact_ref(ref)
        assert compact.get("field") == ref.get("field")
    assert not evidence.unresolved_computed_inputs(out["evidence"])


def test_engine_output_keys_keep_the_graph_units_and_coordinates(workbook):
    coords, criteria = toolkit._recalc_kpi_metadata()
    assert coords["specific_heating_demand_kwh_m2"] == "Verification!I36"
    assert coords["heating_load_w_m2"] == "Verification!I37"
    assert criteria["specific_heating_demand_kwh_m2"]["unit"] == "kWh/(m2a)"
    assert criteria["heating_load_w_m2"]["unit"] == "W/m2"
    assert criteria["per_primary_kwh_m2a"]["unit"] == "kWh/(m2a)"


# ── levers ────────────────────────────────────────────────────────────────────

def test_the_lever_list_leads_with_its_safety_statement_not_with_the_levers(
        workbook, monkeypatch):
    """Payloads are trimmed element-wise against a budget, first key first.

    With `levers` composed ahead of them, a long lever list could push `note` and
    `blocked_by_dormant_terms` out of the model's copy — leaving the recommendation
    standing without the reason it cannot work.
    """
    workbook.session.graph = _ventilation_graph()
    monkeypatch.setattr(toolkit.phpp_bridge, "kpi_names",
                        lambda: {"Verification!I36": "specific_heating_demand"})

    data = toolkit.find_levers({"kpi": "specific_heating_demand"}, workbook.ctx)["data"]

    assert list(data)[:2] == ["note", "blocked_by_dormant_terms"]
    assert list(data).index("levers") > list(data).index("note")
    # …and each lever is trimmed to what an answer uses. The full node (formula,
    # taxonomy, degrees) still reaches the UI on the tool_result event.
    # `levers` now leads with the write catalogue, so a row carries the lever name
    # and how it routes to the KPI. The cone rows kept their old shape and moved
    # to `also_in_cone`.
    assert set(data["levers"][0]) <= {
        "lever", "coordinate", "cell_count", "value", "kind",
        "writable_by_platform", "reaches_kpi", "reached_via",
        # `takes` says what evaluate_change expects; `current` replaces the raw
        # first-cell value on u_value levers — a thickness masquerading as a
        # U-value that cost two real turns of decoding.
        "takes", "current"}
    for row in data["also_in_cone"]:
        assert set(row) <= {
            "coordinate", "label", "named_range", "value", "kind", "distance",
            "writable_by_platform", "reaches_kpi"}


def test_the_default_lever_list_is_eight_rows_not_twenty_five(workbook, monkeypatch):
    asked = {}

    def spy(graph, knowledge, target, *, limit, named_only):
        asked["limit"] = limit
        return []

    monkeypatch.setattr(toolkit.derivation, "levers_for", spy)
    toolkit.find_levers({"kpi": "specific_heating_demand"}, workbook.ctx)

    assert asked["limit"] == 8


def test_a_lever_that_cannot_reach_the_kpi_is_flagged_before_it_is_recommended(
        workbook, monkeypatch):
    """n50 is in the cone of the heating KPI and still provably cannot move it.

    In the reference workbook the net air volume is 0, so the infiltration term's
    own IF guard blanks it — and every route from n50 to the KPI runs through that
    term. Recommending "tighten n50" here would be advice the file itself refutes.
    """
    workbook.session.graph = _ventilation_graph()
    monkeypatch.setattr(toolkit.phpp_bridge, "kpi_names",
                        lambda: {"Verification!I36": "specific_heating_demand"})

    out = toolkit.find_levers({"kpi": "specific_heating_demand"}, workbook.ctx)

    levers = {lv["coordinate"]: lv for lv in out["data"]["levers"]}
    assert levers["Ventilation!M23"]["reaches_kpi"] is False
    assert out["data"]["blocked_by_dormant_terms"][0]["coordinate"] == "Ventilation!M27"
    assert "reaches_kpi: false" in out["data"]["note"]


# ── the forward cone ──────────────────────────────────────────────────────────
#
# Every other graph tool is built on the reverse cone: explain_number, find_levers
# and audit_file all reason backwards about what feeds a cell. "What happens if I
# change this?" is the forward question, and with no tool to answer it the model
# reached for a 34-second recalculation and then guessed which KPI to walk back
# from. trace_impact is the forward cone — a proof, in milliseconds.

@pytest.fixture
def ventilation(workbook, monkeypatch):
    """n50 wired to a KPI through the infiltration term the workbook switched off."""
    workbook.session.graph = _ventilation_graph()
    workbook.session.knowledge = FakeKnowledge(
        {"Ventilation!M27": "nV,Rest"},
        {"Lueftung_Infiltrationsluftwechsel_Drucktestluftwechsel": {
            "sheet": "Ventilation", "cells": ["Ventilation!M23"], "is_range": False}},
    )
    monkeypatch.setattr(toolkit.phpp_bridge, "kpi_names",
                        lambda: {"Verification!I36": "specific_heating_demand"})
    monkeypatch.setattr(toolkit.phpp_bridge, "kpi_targets", lambda: ["Verification!I36"])
    return workbook


def test_trace_impact_resolves_a_lever_and_names_the_kpis_it_reaches(ventilation):
    out = toolkit.trace_impact({"lever": "n50"}, ventilation.ctx)
    data = out["data"]

    # The lever name the user knows resolved through the PHPP defined name to a cell.
    assert data["traced"]["coordinate"] == "Ventilation!M23"
    assert data["traced"]["resolved_via"] == "lever"
    assert data["traced"]["current_value"] == 0.6
    assert [k["kpi"] for k in data["affected_kpis"]] == ["specific_heating_demand"]
    # One citable cell per affected KPI, in the file lane — the forward claim is
    # about this workbook's formulas, not about a recalculation.
    refs = {r["coordinate"]: r for r in out["evidence"]}
    assert "Verification!I36" in refs
    assert all(r["kind"] == "cell" and r["lane"] == "file_graph" for r in out["evidence"])


def test_trace_impact_will_not_claim_a_kpi_moves_through_a_switched_off_term(ventilation):
    """The whole point of answering this question from the graph instead of guessing.

    n50 is genuinely in the KPI's forward cone, and changing it still cannot move
    that KPI: every route runs through Ventilation!M27, which the workbook's own IF
    guard has blanked. A bare cone would have reported "yes, heating demand changes".
    """
    data = toolkit.trace_impact({"coordinate": "Ventilation!M23"}, ventilation.ctx)["data"]

    assert data["affected_kpis"][0]["reaches_kpi"] is False
    assert data["blocked_by_dormant_terms"][0]["coordinate"] == "Ventilation!M27"
    assert "reaches_kpi: false" in data["note"]
    assert list(data)[:2] == ["note", "blocked_by_dormant_terms"]


def test_trace_impact_says_which_cells_move_never_by_how_much(ventilation):
    note = toolkit.trace_impact({"lever": "n50"}, ventilation.ctx)["data"]["note"]

    assert "never of by how much" in note
    assert "evaluate_change" in note


def test_a_cone_of_thousands_of_cells_arrives_as_a_dozen_sheet_rows(workbook, monkeypatch):
    """37,815 downstream cells is a fact about the file, not a list anyone can read."""
    nodes = {"Input!A1": {"value": 0.6, "formula": None, "taxonomy": "LEAF_INPUT"}}
    for i in range(1200):
        nodes[f"Sheet{i % 30}!B{i}"] = {"value": i, "deps": ["Input!A1"],
                                        "formula": "=Input!A1"}
    nodes["Verification!I36"] = {"value": 57.5, "deps": ["Sheet0!B0"],
                                 "formula": "=Sheet0!B0"}
    workbook.session.graph = FakeGraph(nodes)
    monkeypatch.setattr(toolkit.phpp_bridge, "kpi_names",
                        lambda: {"Verification!I36": "specific_heating_demand"})
    monkeypatch.setattr(toolkit.phpp_bridge, "kpi_targets", lambda: ["Verification!I36"])

    out = toolkit.trace_impact({"coordinate": "Input!A1"}, workbook.ctx)
    data = out["data"]

    assert data["downstream_cell_count"] == 1201
    assert data["sheets_touched"] == 31
    assert len(data["downstream_by_sheet"]) == 12          # rolled up, then capped
    assert data["downstream_by_sheet"][0] == {"sheet": "Sheet0", "cells": 40}
    assert sum(r["cells"] for r in data["downstream_by_sheet"]) == 480
    # No key holds the cone: the whole payload stays smaller than one truncated
    # tool result, however large the file is.
    assert len(evidence.dumps(data)) < 4000


def test_the_kpi_rollup_queries_every_resolved_seed_not_just_the_first_eight(
        workbook, monkeypatch):
    """A named range resolves to many cells; the 8th one can be the KPI feeder.

    The rollup used to iterate ``seeds[:8]`` — three of these twelve seeds would
    have been invisible, and a what-if trace could answer "no KPI is downstream"
    for the one seed that actually reaches it.
    """
    nodes = {}
    for i in range(12):
        nodes[f"Windows!AW{i + 20}"] = {"value": i, "formula": None,
                                        "taxonomy": "LEAF_INPUT"}
    nodes["Verification!I36"] = {"value": 57.5, "formula": "=SUM(Windows!AW20:AW31)"}
    workbook.session.graph = FakeGraph(nodes)
    workbook.session.knowledge = FakeKnowledge(named_ranges={
        "Fenster_X": {"sheet": "Windows",
                      "cells": [f"Windows!AW{i + 20}" for i in range(12)]}})
    seen = []

    def spy(session, qtype, **kw):
        if qtype == "impact":
            seen.append(kw["coordinate"])
            return {"affected_kpis": [{"kpi": "specific_heating_demand",
                                       "coordinate": "Verification!I36",
                                       "current_value": 57.5}]}
        return {}

    monkeypatch.setattr(toolkit.phpp_brain, "query", spy)
    monkeypatch.setattr(toolkit.phpp_bridge, "kpi_names",
                        lambda: {"Verification!I36": "specific_heating_demand"})
    monkeypatch.setattr(toolkit.phpp_bridge, "kpi_targets", lambda: ["Verification!I36"])

    data = toolkit.trace_impact({"named_range": "Fenster_X"}, workbook.ctx)["data"]

    assert set(seen) == {f"Windows!AW{i + 20}" for i in range(12)}
    assert data["affected_kpi_count"] == 1


def test_a_cell_inside_a_collapsed_table_reports_range_routed_kpis(
        workbook, monkeypatch):
    """The toolkit-side wiring of the collapsed-table escape (graph-level helper
    landed earlier): a cell whose own formula edges reach no KPI is answered
    through the collapsed range it sits inside, with `precision: table` marking
    the weaker membership-routed claim — not with "changing it moves nothing"."""
    workbook.session.graph = FakeGraph({
        "Windows!AW23": {"value": 0.5, "formula": None, "taxonomy": "LEAF_INPUT"},
        "Windows!AW23:AW175": {"value": None, "formula": None, "taxonomy": "LEAF_INPUT"},
        "Verification!I36": {"value": 57.5, "formula": "=SUM(Windows!AW23:AW175)"},
    })

    def no_impact(session, qtype, **kw):
        assert qtype == "impact"
        return {"affected_kpis": []}

    monkeypatch.setattr(toolkit.phpp_brain, "query", no_impact)
    monkeypatch.setattr(toolkit.phpp_graph_eval, "collapsed_table_impact",
                        lambda session, coord, **kw: {
                            "coordinate": coord,
                            "enclosing_ranges": ["Windows!AW23:AW175"],
                            "ranges_used": ["Windows!AW23:AW175"],
                            "kpi_count": 1,
                            "kpis": [{"coordinate": "Verification!I36",
                                      "kpi": "specific_heating_demand",
                                      "label": "Specific Space Heating Demand",
                                      "unit": "kWh/(m2a)", "limit": 15.0,
                                      "value": 57.5, "precision": "table",
                                      "reached_via": ["Windows!AW23:AW175"],
                                      "hops": 1, "resolved_under": {}}]})
    monkeypatch.setattr(toolkit.phpp_bridge, "kpi_names",
                        lambda: {"Verification!I36": "specific_heating_demand"})
    monkeypatch.setattr(toolkit.phpp_bridge, "kpi_targets", lambda: ["Verification!I36"])

    out = toolkit.trace_impact({"coordinate": "Windows!AW23"}, workbook.ctx)
    data = out["data"]

    assert data["affected_kpi_count"] == 1
    assert data["table_mediated_kpi_count"] == 1
    row = data["affected_kpis"][0]
    assert row["precision"] == "table"
    assert row["reached_via"] == ["Windows!AW23:AW175"]
    assert "precision: table" in data["note"]
    assert "No Passive House KPI is downstream" not in data["note"]
    # The range node the membership claim was routed through is part of the evidence.
    assert any(r["coordinate"] == "Windows!AW23:AW175" for r in out["evidence"])


def test_a_cell_that_feeds_no_kpi_is_told_so_plainly(workbook, monkeypatch):
    workbook.session.graph = FakeGraph({
        "Notes!A1": {"value": 1, "formula": None, "taxonomy": "LEAF_INPUT"},
        "Notes!A2": {"value": 2, "deps": ["Notes!A1"], "formula": "=A1"},
        "Verification!I36": {"value": 57.5, "formula": None},
    })
    monkeypatch.setattr(toolkit.phpp_bridge, "kpi_names",
                        lambda: {"Verification!I36": "specific_heating_demand"})
    monkeypatch.setattr(toolkit.phpp_bridge, "kpi_targets", lambda: ["Verification!I36"])

    data = toolkit.trace_impact({"coordinate": "Notes!A1"}, workbook.ctx)["data"]

    assert data["affected_kpis"] == []
    assert "No Passive House KPI is downstream" in data["note"]


def test_a_starting_point_outside_the_graph_is_a_named_miss_not_an_empty_cone(ventilation):
    out = toolkit.trace_impact({"coordinate": "Nowhere!Z9"}, ventilation.ctx)

    # An empty cone would read as "this changes nothing" — the opposite of the truth.
    assert "Nowhere!Z9" in out["error"]
    assert "find_levers" in out["guidance"]
    assert out["data"] is None and out["evidence"] == []


def test_a_component_lookup_lever_explains_itself_rather_than_reporting_not_found(
        ventilation):
    # window_uw is chosen from the certified-component list, not typed into a cell.
    out = toolkit.trace_impact({"lever": "window_uw"}, ventilation.ctx)

    assert out["error"] and "Windows" in out["guidance"]


def test_a_lever_with_no_named_range_is_traced_through_its_write_targets(
        ventilation, monkeypatch):
    """Measured live: asked what to modify on a built house, the model tried
    `wall_u`, `roof_u`, `floor_u` and `glazing_component` on trace_impact and got
    four failures — for levers this platform had just advertised to it in the same
    turn. Those levers declare no named range; their cells are derived per workbook
    by the write catalogue, which is the only thing that can resolve them.
    """
    monkeypatch.setattr(toolkit.phpp_graph_eval, "writable_levers", lambda s: [
        {"lever": "roof_u", "kind": "u_value",
         "cells": ["Ventilation!M23", "U-values!R9999"]}])

    out = toolkit.trace_impact({"lever": "roof_u"}, ventilation.ctx)

    assert not out.get("error")
    assert out["data"]["traced"]["coordinate"] == "Ventilation!M23"
    # A cell the graph does not carry walks no cone and must not be reported as
    # "the cell traced" — the write catalogue's rows are filtered like any other.
    assert out["data"]["traced"]["seed_count"] == 1


def test_an_empty_cone_from_a_writable_lever_never_says_it_cannot_move_a_kpi(
        ventilation, monkeypatch):
    """`roof_u` seeds at `U-values!R97` and the cone ends 25 cells later at the roof
    U-value itself, because the envelope reads that assembly through a lookup the
    compiled graph does not carry as an edge.

    Reporting "changing it cannot move a KPI" there would contradict the write
    catalogue that offers the lever — and would be false about the workbook. The
    graph's silence is reported as the graph's silence.
    """
    monkeypatch.setattr(toolkit.phpp_graph_eval, "writable_levers", lambda s: [
        {"lever": "roof_u", "kind": "u_value", "cells": ["Ventilation!M19"]}])
    monkeypatch.setattr(toolkit.phpp_brain, "query",
                        lambda s, q, **kw: {"affected_kpis": []})

    note = toolkit.trace_impact({"lever": "roof_u"}, ventilation.ctx)["data"]["note"]

    assert "cannot move one" not in note
    assert "THROUGH FORMULA EDGES" in note
    assert "evaluate_change can settle it" in note


def test_an_invented_lever_is_answered_with_the_vocabulary_that_exists(ventilation):
    out = toolkit.trace_impact({"lever": "insulation_thickness"}, ventilation.ctx)

    assert "not a lever this platform knows" in out["error"]
    assert "n50" in out["guidance"] and "wall_u" in out["guidance"]


def test_trace_impact_with_no_starting_point_says_how_to_give_one(ventilation):
    out = toolkit.trace_impact({}, ventilation.ctx)

    assert out["error"] == "No starting point given."
    assert "lever" in out["guidance"]


# ── the exact-recalculation lane ──────────────────────────────────────────────

def test_the_exact_recalculation_is_visible_as_its_own_lane(workbook, monkeypatch):
    """The strongest claim this platform makes was invisible in the ledger.

    Every ref evaluate_change emitted landed in `file_graph` or `derived`, so a
    number that came out of a real LibreOffice recalculation of the user's workbook
    was indistinguishable from one read off the cached graph.
    """
    monkeypatch.setattr(toolkit.phpp_bridge, "soffice_available", lambda: True)
    monkeypatch.setattr(toolkit.phpp_graph_eval, "evaluate_design",
                        lambda path, changes, **kwargs: {
                            "recalc": {"status": "exact", "baseline_checked": 6},
                            "exact_outputs": {"specific_heating_demand": 13.9},
                            "baseline_outputs": {"specific_heating_demand": 15.2},
                            "deltas": {"specific_heating_demand": -1.3},
                            "applied": ["n50"], "not_writable": []})
    out = toolkit.evaluate_change({"changes": {"n50": 0.4}}, workbook.ctx)

    refs = {r["label"]: r for r in out["evidence"]}
    kpi = refs["specific_heating_demand after the change"]
    assert kpi["lane"] == "exact_recalc" and kpi["value"] == 13.9
    # …resolved to the coordinate it was read back from, not left as a bare key.
    assert kpi["coordinate"] == "Verification!I36"
    # The lever was written into the workbook that was recalculated, so it is exact too.
    assert refs["n50 set to 0.4"]["lane"] == "exact_recalc"
    # Only the delta is derived — and it names every ref it was derived from.
    delta = next(r for r in out["evidence"] if r["kind"] == "computed")
    assert delta["lane"] == "derived"
    assert {kpi["ref_id"], refs["n50 set to 0.4"]["ref_id"]} <= set(delta["inputs"])


def test_the_lever_ref_label_carries_no_write_detail_number(workbook, monkeypatch):
    """Defect 1: the numeric write detail ("thickness 175 -> 341 mm ...") must not be
    folded into the CITABLE lever label.

    This ref's scalar is the lever VALUE (341), not the thickness prose. A
    free-standing number in a label the model may cite is a number it can quote
    against this ref — and "175" would then contradict the ref's own 341, the exact
    citation_value_mismatch the ledger exists to catch. The detail is not lost: it
    stays as non-citable `write_details`, and the real cell that changed stays
    citable through the write journal, grounded on its own value.
    """
    monkeypatch.setattr(toolkit.phpp_bridge, "soffice_available", lambda: True)
    # A real production state: with no graph-derived lever catalogue the preflight
    # returns None and does not short-circuit (Optional[set] -> None), so any change
    # key reaches the recalc. Lets this test drive a digit-free thickness lever
    # without transcribing its German named range into the fake workbook.
    monkeypatch.setattr(toolkit, "_writable_lever_set", lambda session: None)
    monkeypatch.setattr(toolkit.phpp_graph_eval, "evaluate_design",
                        lambda path, changes, **kwargs: {
                            "recalc": {"status": "exact", "baseline_checked": 6},
                            "exact_outputs": {"specific_heating_demand": 13.9},
                            "baseline_outputs": {"specific_heating_demand": 15.2},
                            "deltas": {"specific_heating_demand": -1.3},
                            "applied": ["wall_insulation_thickness_mm"],
                            "not_writable": [],
                            "writes": {"wall_insulation_thickness_mm": {
                                "detail": "Exterior wall: EPS thickness 175 -> 341 mm "
                                          "at Components!X5 (lambda 0.032 unchanged) "
                                          "to reach U 0.15",
                                "writes": [{"coordinate": "Components!X5",
                                            "before": 175, "after": 341,
                                            "unit": "mm"}]}}})

    out = toolkit.evaluate_change(
        {"changes": {"wall_insulation_thickness_mm": 341}}, workbook.ctx)

    lever = next(r for r in out["evidence"]
                 if r.get("coordinate") == "lever:wall_insulation_thickness_mm")
    assert lever["value"] == 341 and lever["lane"] == "exact_recalc"
    # The only number the citable label carries is the lever's own scalar.
    assert [float(n) for n in re.findall(r"\d+(?:\.\d+)?", lever["label"])] == [341.0], (
        f"the citable label leaked a non-value number: {lever['label']!r}")
    assert "175" not in lever["label"]      # the detail's before-thickness is gone
    # …but the detail survives as non-citable presentation text,
    assert "175 -> 341" in out["data"]["write_details"]["wall_insulation_thickness_mm"]
    # …and the cell that actually changed is still citable, on its own value.
    after = next(r for r in out["evidence"]
                 if r.get("coordinate") == "Components!X5" and r.get("field") == "after")
    assert after["value"] == 341 and after["lane"] == "exact_recalc"


# ── B2b: certification verdicts + element_u riding evaluate_change's recalc ────

def test_evaluate_change_passes_criteria_coords_through_extra_coords(workbook, monkeypatch):
    """The lever wiring: evaluate_change must hand phpp_graph_eval's hook the
    criteria_standards coordinate list, not silently skip it."""
    monkeypatch.setattr(toolkit.phpp_bridge, "soffice_available", lambda: True)
    seen = {}

    def spy(path, changes, **kwargs):
        seen["extra_coords"] = kwargs.get("extra_coords")
        return {"recalc": {"status": "exact", "baseline_checked": 6},
               "exact_outputs": {"specific_heating_demand": 13.9},
               "baseline_outputs": {"specific_heating_demand": 15.2},
               "deltas": {"specific_heating_demand": -1.3},
               "applied": ["n50"], "not_writable": []}

    monkeypatch.setattr(toolkit.phpp_graph_eval, "evaluate_design", spy)
    toolkit.evaluate_change({"changes": {"n50": 0.4}}, workbook.ctx)

    assert seen["extra_coords"] == criteria_standards.required_coords()


def _enerphit_after_package():
    """The recalculated copy's own criteria cells after a package that drops
    heating demand to ~25.5 — the shape B2a's `extra.after` hands back."""
    after = dict(_criteria_values())
    after["Verification!I36"] = 25.5
    return after


def test_evaluate_change_surfaces_verdicts_from_the_copy_not_the_baseline(
        workbook, monkeypatch):
    monkeypatch.setattr(toolkit.phpp_bridge, "soffice_available", lambda: True)
    after = _enerphit_after_package()
    monkeypatch.setattr(toolkit.phpp_graph_eval, "evaluate_design",
                        lambda path, changes, **kwargs: {
                            "recalc": {"status": "exact", "baseline_checked": 6},
                            "exact_outputs": {"specific_heating_demand": 25.5},
                            "baseline_outputs": {"specific_heating_demand": 80.99},
                            "deltas": {"specific_heating_demand": -55.49},
                            "applied": ["roof_insulation_thickness_mm"], "not_writable": [],
                            "extra": {"before": {}, "after": after,
                                     "before_source": "the recalculated baseline"},
                            "element_u": {"roof": {
                                "cell": "U-values!R109", "before": 0.2877, "after": 0.1366,
                                "unit": "W/(m²K)", "levers": ["roof_insulation_thickness_mm"],
                                "applied": ["roof_insulation_thickness_mm"],
                                "assemblies": [{"assembly": "Roof TBC", "cell": "U-values!R109",
                                              "before": 0.2877, "after": 0.1366}],
                                "before_source": "the recalculated baseline"}}})

    out = toolkit.evaluate_change({"changes": {"n50": 0.4}}, workbook.ctx)
    data = out["data"]

    verdicts = data["verdicts"]
    # The zone-array fix: I36 was written to 25.5 in `after`, and the EnerPHit
    # (energy-demand) limit for zone 3 is 25 — read from AX36, never AO36.
    enerphit_heating = next(r for r in verdicts["enerphit"]["criteria"]
                            if r["criterion"] == "specific_heating_demand")
    assert enerphit_heating["limit"] == 25 and enerphit_heating["verdict"] == "fail"

    # The component method carries no heating-demand row and lists the window row.
    component_keys = {r["criterion"] for r in verdicts["enerphit_component"]["criteria"]}
    assert "specific_heating_demand" not in component_keys
    windows = next(r for r in verdicts["enerphit_component"]["component"]
                  if r["criterion"] == "windows_uw_installed_vertical")
    assert windows["value"] == pytest.approx(1.401)

    # element_u is forwarded verbatim (A3's RULE 1: cell/before/after quoted).
    assert data["element_u"]["roof"]["after"] == 0.1366
    assert data["element_u"]["roof"]["cell"] == "U-values!R109"

    # Every verdict row's value/limit cell and every element_u cell/after pair is
    # citable — an uncited number is not one the model may state.
    refs = {r.get("label"): r for r in out["evidence"]}
    assert any("(value) after the change" in lbl or "(limit) after the change" in lbl
              for lbl in refs if lbl)
    assert any(lbl and lbl.startswith("roof U-value after the change") for lbl in refs)
    computed = [r for r in out["evidence"] if r["kind"] == "computed"
               and "certification verdicts" in (r.get("label") or "")]
    # The ref carries a per-standard SUMMARY, not the whole `verdicts` dict a
    # second time — repair round fix, see `_verdicts_summary`'s own docstring:
    # duplicating it inside the ref was what starved `data["verdicts"]` off
    # the payload in the first place.
    assert computed and computed[0]["value"] == toolkit._verdicts_summary(verdicts)
    assert computed[0]["value"]["enerphit"] == "fail"


def test_verdicts_are_absent_without_criteria_layout_recognised(workbook, monkeypatch):
    """A non-PHPP-shaped `after` (missing the E59 header) degrades to an honest
    `recognised: False`, never a guess dressed as a verdict."""
    monkeypatch.setattr(toolkit.phpp_bridge, "soffice_available", lambda: True)
    after = _enerphit_after_package()
    del after["Verification!E59"]
    monkeypatch.setattr(toolkit.phpp_graph_eval, "evaluate_design",
                        lambda path, changes, **kwargs: {
                            "recalc": {"status": "exact", "baseline_checked": 6},
                            "exact_outputs": {"specific_heating_demand": 25.5},
                            "baseline_outputs": {"specific_heating_demand": 80.99},
                            "deltas": {"specific_heating_demand": -55.49},
                            "applied": ["roof_insulation_thickness_mm"], "not_writable": [],
                            "extra": {"before": {}, "after": after,
                                     "before_source": "the recalculated baseline"}})

    out = toolkit.evaluate_change({"changes": {"n50": 0.4}}, workbook.ctx)
    verdicts = out["data"]["verdicts"]
    assert verdicts["recognised"] is False
    assert isinstance(verdicts["reason"], str) and "E59" in verdicts["reason"]


def test_evaluate_change_payload_stays_under_the_recalc_cap_with_verdicts(
        workbook, monkeypatch):
    """The concrete constraint B2b was told to respect: brain's 9,000-char recalc
    cap (MAX_TOOL_PAYLOAD_CHARS_RECALC), now that verdicts and element_u ride the
    same payload.

    Repair round finding #3: this test used to pass VACUOUSLY — the `workbook`
    fixture's writable-lever set does not contain any of the five levers below,
    so `evaluate_change`'s own pre-flight short-circuit (`_no_changes_applied`)
    fired before `evaluate_design` (the monkeypatch below) was ever called, and
    the assertion held on a payload with no `verdicts`, no `element_u` and 0
    evidence refs — none of what this test's own name claims to pin. Exercised
    for real (the five levers marked writable, matching how `picks`/`workbook`
    tests elsewhere in this file declare a lever writable) BEFORE this repair
    round's fix, the SAME payload minted 84 refs, 44 of which
    `brain._tool_message` dropped before the model — every `element_u` ref and
    the certification-verdicts computed ref among them — and `data["verdicts"]`
    itself came back `"[omitted: 4930 chars ...]"`. `_filter_informative` (drop
    the "-" rows) and the bounded `_verdict_refs` (finding #2) are what brings
    this under 20 refs now; assert the fields actually SURVIVE the fitted
    message, not merely that the message fits.
    """
    from app import brain
    monkeypatch.setattr(toolkit.phpp_bridge, "soffice_available", lambda: True)
    monkeypatch.setattr(toolkit.phpp_graph_eval, "writable_levers", lambda s: [
        {"lever": "glazing_component"}, {"lever": "window_frame_component"},
        {"lever": "roof_insulation_thickness_mm"}, {"lever": "wall_insulation_thickness_mm"},
        {"lever": "floor_insulation_thickness_mm"}])
    after = _enerphit_after_package()
    monkeypatch.setattr(toolkit.phpp_graph_eval, "evaluate_design",
                        lambda path, changes, **kwargs: {
                            "recalc": {"status": "exact", "baseline_checked": 6},
                            "exact_outputs": {
                                "specific_heating_demand": 25.5, "heating_load_w_m2": 14.32,
                                "per_demand_kwh_m2a": 46.55, "overheating_frequency_pct": 1.66},
                            "baseline_outputs": {
                                "specific_heating_demand": 80.99, "heating_load_w_m2": 31.49,
                                "per_demand_kwh_m2a": 119.42, "overheating_frequency_pct": 0.27},
                            "deltas": {
                                "specific_heating_demand": -55.49, "heating_load_w_m2": -17.17,
                                "per_demand_kwh_m2a": -72.87, "overheating_frequency_pct": 1.39},
                            "applied": ["glazing_component", "window_frame_component",
                                       "roof_insulation_thickness_mm",
                                       "wall_insulation_thickness_mm",
                                       "floor_insulation_thickness_mm"],
                            "not_writable": [],
                            "writes": {k: {"detail": f"{k}: detail text about cells "
                                                     f"and values changed in the sheet"}
                                      for k in ("glazing_component", "window_frame_component",
                                               "roof_insulation_thickness_mm",
                                               "wall_insulation_thickness_mm",
                                               "floor_insulation_thickness_mm")},
                            "extra": {"before": {}, "after": after,
                                     "before_source": "the recalculated baseline"},
                            "element_u": {
                                "roof": {"cell": "U-values!R109", "before": 0.2877, "after": 0.1366,
                                        "unit": "W/(m²K)", "levers": ["roof_insulation_thickness_mm"],
                                        "applied": ["roof_insulation_thickness_mm"], "assemblies": [],
                                        "before_source": "the recalculated baseline"},
                                "wall": {"cell": "U-values!R88", "before": 0.31, "after": 0.15,
                                        "unit": "W/(m²K)", "levers": ["wall_insulation_thickness_mm"],
                                        "applied": ["wall_insulation_thickness_mm"], "assemblies": [],
                                        "before_source": "the recalculated baseline"},
                                "floor": {"cell": "U-values!R70", "before": 0.28, "after": 0.14,
                                         "unit": "W/(m²K)", "levers": ["floor_insulation_thickness_mm"],
                                         "applied": ["floor_insulation_thickness_mm"], "assemblies": [],
                                         "before_source": "the recalculated baseline"}}})

    out = toolkit.evaluate_change(
        {"changes": {"glazing_component": "95ud-Quadruple low-E glazing 12mm Krypton",
                     "window_frame_component": "09ud-Enersign",
                     "roof_insulation_thickness_mm": 360,
                     "wall_insulation_thickness_mm": 300,
                     "floor_insulation_thickness_mm": 250}},
        workbook.ctx)

    # Make sure this actually exercised the path it claims to: the write
    # machinery ran (the monkeypatched `evaluate_design` above), not the
    # pre-flight short-circuit — and verdicts/element_u are real, non-empty
    # data, not the `_no_changes_applied` shape's absence of both.
    assert out["data"]["verdicts"] and out["data"]["element_u"]
    assert len(out["evidence"]) >= 15, "too few refs minted to be the real path"

    msg = brain._tool_message(out, out["evidence"], "evaluate_change")
    assert len(msg) <= brain._payload_cap("evaluate_change")
    fitted = json.loads(msg)["data"]

    def _omitted(v):
        return isinstance(v, str) and v.startswith("[omitted")

    assert not _omitted(fitted.get("verdicts")), "verdicts must survive the fitted message"
    assert fitted["verdicts"]["enerphit"]["criteria"], "enerphit criteria emptied out"
    assert not _omitted(fitted.get("element_u")), "element_u must survive the fitted message"
    assert fitted["element_u"]["roof"]["after"] == pytest.approx(0.1366)
    refs_shown = json.loads(msg)["citable_evidence"]
    assert any("roof U-value" in (r.get("label") or "") for r in refs_shown), (
        "element_u refs must not be crowded out by verdict refs")


# ── the second brain: corpus + reference data ─────────────────────────────────
#
# Every observed /ask run streamed a ledger of only `file_graph` and `derived`:
# the corpus and reference-data lanes had never once appeared. The tools were
# registered and the store was healthy — the model simply had no obligation to
# reach for them, because the file tools printed PH limits themselves and the
# corpus tool's description said what it *was* rather than when to use it. These
# tests pin both halves of the fix so the second brain cannot go quiet again.

def test_search_knowledge_lands_in_the_corpus_lane(monkeypatch):
    monkeypatch.setattr(toolkit.rag, "available", lambda: True)
    monkeypatch.setattr(toolkit.rag, "search", lambda q, k=6, source=None: [
        {"text": "The n50 limit is 0.6 h⁻¹ at 50 Pa.", "title": "Airtightness",
         "source": "PHPP manual", "section": "9.2", "score": 0.81},
    ])
    out = toolkit.search_knowledge({"query": "n50 limit"}, {})

    assert out["data"]["hit_count"] == 1
    ref = out["evidence"][0]
    assert ref["kind"] == "passage" and ref["lane"] == "corpus"
    assert ref["document"] == "PHPP manual" and ref["section"] == "9.2"


def test_an_unavailable_corpus_is_reported_never_answered_from_memory(monkeypatch):
    monkeypatch.setattr(toolkit.rag, "available", lambda: False)
    out = toolkit.search_knowledge({"query": "n50 limit"}, {})

    assert out["error"] and out["data"] is None and out["evidence"] == []


def test_lookup_reference_data_lands_in_the_reference_data_lane(monkeypatch):
    store = SimpleNamespace(
        search_components=lambda **kw: [{"id": "c1", "name": "Certified window"}],
        search_buildings=lambda **kw: [], search_climate=lambda **kw: [])
    monkeypatch.setattr(toolkit.data, "get_store", lambda: store)
    out = toolkit.lookup_reference_data({"dataset": "components", "query": "window"}, {})

    ref = out["evidence"][0]
    assert ref["kind"] == "record" and ref["lane"] == "reference_data"
    assert ref["dataset"] == "components"


def _bodye_store():
    """A store returning the shapes the real one returns — including the dict."""
    return SimpleNamespace(
        search_components=lambda **kw: [
            {"pk": "win-1", "cert_id": "0123wi", "type": "window",
             "name": "Certified window", "manufacturer": "Optiwin"}],
        # search_buildings returns {"total", "count", "buildings"}, NOT a list.
        search_buildings=lambda **kw: {"total": 143, "count": 2, "buildings": [
            {"id": "9001", "city": "Madrid", "country": "E", "object_type": "Residential",
             "construction_type": "Timber", "heating_demand_kwh_m2a": 12.4},
            {"id": "9002", "city": "Bilbao", "country": "E", "object_type": "School",
             "construction_type": "Masonry", "heating_demand_kwh_m2a": 9.8}]},
        search_climate=lambda **kw: [
            {"uid": "ES:0004a", "id": "0004a", "name": "Madrid", "country": "ES",
             "lat": 40.4, "lon": -3.7}],
    )


def test_every_reference_dataset_returns_dict_rows_with_evidence(monkeypatch):
    """The test that was missing, and the reason 6,388 projects were dark.

    Only `components` was ever dispatched here, so nobody noticed that
    `search_buildings` returns a dict: iterating it yielded its keys as strings and
    every buildings lookup died on `str.get` with a 92-character error.
    """
    monkeypatch.setattr(toolkit.data, "get_store", _bodye_store)

    for dataset in ("components", "buildings", "climates"):
        out = toolkit.dispatch("lookup_reference_data", {"dataset": dataset}, {})

        assert out.get("error") is None, f"{dataset}: {out.get('error')}"
        rows = out["data"]["rows"]
        assert rows and all(isinstance(r, dict) for r in rows), dataset
        assert len(out["evidence"]) == len(rows), dataset
        for ref in out["evidence"]:
            assert ref["kind"] == "record" and ref["lane"] == "reference_data", dataset
            assert ref["dataset"] == dataset and ref["record_id"], dataset
            # A record cited as "buildings record" with no fields is not an identity.
            assert ref["label"] and ref["label"] != f"{dataset} record", dataset
            assert ref["value"], dataset


def test_a_building_search_reports_how_many_matched_not_just_how_many_it_showed(
        monkeypatch):
    monkeypatch.setattr(toolkit.data, "get_store", _bodye_store)
    out = toolkit.lookup_reference_data({"dataset": "buildings", "country": "ES"}, {})

    assert out["data"]["matched"] == 143 and out["data"]["returned"] == 2
    assert "143" in out["data"]["note"]
    assert out["data"]["filters"] == {"country": "ES"}
    assert out["data"]["rows"][0]["city"] == "Madrid"


def test_a_dataset_that_never_counted_its_matches_does_not_report_a_total(monkeypatch):
    """`matched: 25` next to 25 rows would read as "this is all there is"."""
    monkeypatch.setattr(toolkit.data, "get_store", _bodye_store)
    out = toolkit.lookup_reference_data({"dataset": "climates", "limit": 1}, {})

    assert "matched" not in out["data"]
    assert "more records may match" in out["data"]["note"]


def test_an_unknown_dataset_never_pays_to_load_the_bodye_extract(monkeypatch):
    def explode():
        raise AssertionError("the store must not be loaded for an unknown dataset")

    monkeypatch.setattr(toolkit.data, "get_store", explode)
    out = toolkit.lookup_reference_data({"dataset": "windows"}, {})

    assert out["error"] == "Unknown dataset 'windows'."
    assert "components, buildings, climates" in out["guidance"]


def _climate_store(rows, epw=()):
    store = object.__new__(toolkit.data.Store)   # no BODYE extract, no geocoding pass
    store.climate = list(rows)
    store._epw_index = list(epw)
    return store


def test_a_climate_station_is_reachable_by_country_and_by_station_id():
    """1,009 stations were unreachable through the tool's own arguments.

    `query` matched the station *name* only, so the two identifiers PHPP itself uses
    for a station — its country and its id — found nothing.
    """
    store = _climate_store([
        {"uid": "ES:0004a", "id": "0004a", "name": "Madrid", "country": "ES",
         "lat": 40.4, "lon": -3.7},
        {"uid": "DE:0001a", "id": "0001a", "name": "Berlin", "country": "DE",
         "lat": 52.5, "lon": 13.4},
    ])

    assert [c["name"] for c in store.search_climate(q="Madrid")] == ["Madrid"]
    assert [c["name"] for c in store.search_climate(q="0001a")] == ["Berlin"]
    assert [c["name"] for c in store.search_climate(q="DE")] == ["Berlin"]
    assert [c["name"] for c in store.search_climate(country="DE")] == ["Berlin"]
    # A vehicle-registration code resolves to its ISO equivalent rather than nothing.
    assert [c["name"] for c in store.search_climate(country="D")] == ["Berlin"]


def test_the_reference_data_schema_says_country_is_an_iso_code():
    schema = next(t for t in toolkit.TOOLS
                  if t["function"]["name"] == "lookup_reference_data")
    country = schema["function"]["parameters"]["properties"]["country"]["description"]

    # "Spain" silently returns nothing; the model has no way to learn that at runtime.
    assert "ISO" in country and "ES" in country


def test_the_corpus_tools_tell_the_model_when_to_reach_for_them():
    described = {t["function"]["name"]: t["function"]["description"] for t in toolkit.TOOLS}

    # A description that only says what a tool *is* loses every time to a file tool
    # that says when to use it — which is exactly how the corpus lane went silent.
    knowledge = described["search_knowledge"].lower()
    assert "whenever" in knowledge
    assert "limit" in knowledge and "standard" in knowledge
    assert "whenever" in described["lookup_reference_data"].lower()


def test_file_tools_never_pass_a_ph_limit_off_as_a_workbook_value(workbook):
    """The `limit` beside a KPI is a BODYE criterion; the evidence next to it is a cell.

    Without saying so, the only honest reading of the payload is that the cell
    sources the limit — so "where does the 0.6 come from?" resolved entirely inside
    the file lane and the corpus was never consulted.
    """
    compliance = toolkit.check_compliance({}, workbook.ctx)["data"]

    assert compliance["limits_source"] == toolkit.LIMITS_SOURCE
    assert "NOT from the user's workbook" in compliance["limits_source"]
    assert "search_knowledge" in compliance["limits_source"]
    # …and no ref it carries passes a PH limit off as a workbook value. This read
    # "every ref is in the file lane" while the only refs were the KPI cells; the
    # limits are refs now too (2026-09-30), and this file states none of its own,
    # so every limit here is a BODYE constant — which must sit in the reference lane
    # as a record, never in the file lane as a cell. The property is the same one,
    # stated about the refs that can now break it.
    refs = toolkit.check_compliance({}, workbook.ctx)["evidence"]
    constants = [r for r in refs if r.get("limit_source") == "bodye_constant"]
    assert len(constants) == len(KPI_NAMES), "every limit here is a BODYE constant"
    for r in refs:
        if r["lane"] == "file_graph":
            # This file states no limit of its own, so no file-lane cell may claim
            # to be one — not even a "workbook" limit.
            assert r["kind"] == "cell" and r.get("limit_source") is None, r
        elif r.get("limit_source") == "bodye_constant":
            assert (r["kind"], r["lane"]) == ("record", "reference_data")
            assert "coordinate" not in r
            assert r["limit_exactness"] == "not_from_workbook"
        else:
            assert (r["kind"], r["lane"]) == ("computed", "derived"), r


# ── anchor_quantity: the bidirectional join ───────────────────────────────────
#
# The two brains used to answer "what is n50 and does my building comply?" in
# separate calls stitched together by prose. anchor_quantity makes the join a
# tool: one call returns the file's cell (lane A) AND the standard's definition
# (lane C), with query-time passage anchors and a pre-computed consistency line.

@pytest.fixture
def anchored(workbook, monkeypatch):
    """n50 as a KPI + named range in the file, and the corpus defining it."""
    workbook.session.graph = FakeGraph({
        "Verification!I43": {"value": 0.6, "formula": "=Ventilation!M23"},
        "Ventilation!M23": {"value": 0.6,
                            "formula": '=IF(easyPH!Q168="","",easyPH!Q168)',
                            "named_range": "Lueftung_Infiltrationsluftwechsel_Drucktestluftwechsel"},
    })
    workbook.session.knowledge = FakeKnowledge(named_ranges={
        "Lueftung_Infiltrationsluftwechsel_Drucktestluftwechsel": {
            "sheet": "Ventilation", "cells": ["Ventilation!M23"], "is_range": False}})
    monkeypatch.setattr(toolkit.phpp_bridge, "kpi_names",
                        lambda: {"Verification!I43": "airtightness_n50"})
    monkeypatch.setattr(toolkit.rag, "available", lambda: True)
    monkeypatch.setattr(toolkit.rag, "search", lambda q, k=6, source=None: [
        {"text": "The airtightness n50 limit is 0.6 h-1 at a 50 Pa pressure difference.",
         "title": "Airtightness", "source": "PHPP manual", "section": "9.2",
         "score": 0.81},
    ])
    return workbook


def test_anchor_quantity_joins_both_brains_in_one_call(anchored):
    out = toolkit.anchor_quantity({"quantity": "n50"}, anchored.ctx)
    data = out["data"]

    kpi = data["file_side"]["kpi"]
    assert kpi["key"] == "airtightness_n50"
    assert kpi["coordinate"] == "Verification!I43" and kpi["value"] == 0.6
    assert kpi["limit"] == 0.60
    assert any(r["name"] == "Lueftung_Infiltrationsluftwechsel_Drucktestluftwechsel"
               for r in data["file_side"]["named_ranges"])

    assert data["knowledge_side"]["available"] is True
    assert data["knowledge_side"]["hit_count"] == 1
    assert data["passage_anchors"][0]["matched_tokens"] == ["n50"]
    assert "meets it exactly" in data["consistency"]
    assert data["limits_source"] == toolkit.LIMITS_SOURCE

    lanes = {r["lane"] for r in out["evidence"]}
    assert lanes == {"file_graph", "corpus"}
    file_refs = [r for r in out["evidence"] if r["kind"] == "cell"]
    corpus_refs = [r for r in out["evidence"] if r["kind"] == "passage"]
    assert file_refs and corpus_refs
    assert corpus_refs[0]["document"] == "PHPP manual"


def test_anchor_quantity_says_when_its_corpus_half_is_not_grounded(anchored, monkeypatch):
    """The corpus half must carry a VERDICT, not just a hit count.

    This tool used raw ``rag.search``, which always returns k passages and has no
    notion of "nothing here" — so the corpus half of an off-topic anchor was
    shaped exactly like the corpus half of a well-answered one: six nearest
    neighbours, ``hit_count: 6``, and nothing telling the model they do not
    address the question. ``search_knowledge`` has had ``rag.classify``'s
    grounding gate since the measurement that motivated it (on-topic
    +0.6..+4.5, off-topic -2.4..-9.3); the tool whose whole purpose is to
    resolve a quantity in BOTH brains is the last place it should be missing.

    Measured against the live corpus: "how do I bake sourdough bread" comes back
    with three passages at ``level: weak``, ``top_score: -5.46``.
    """
    monkeypatch.setattr(toolkit.rag, "search", lambda q, k=6, source=None: [
        {"text": "A green roof lowers the surface solar absorptivity.",
         "title": "Green roofs", "source": "Passipedia", "section": "1.1",
         "score": -6.2, "rerank_score": -6.2},
    ])

    out = toolkit.anchor_quantity({"quantity": "n50"}, anchored.ctx)
    knowledge = out["data"]["knowledge_side"]

    assert knowledge.get("grounding") not in (None, "grounded"), (
        "an off-topic corpus half reported no grounding verdict, so it reads "
        f"exactly like a well-answered one: {knowledge}")
    assert "NOT grounded" in (knowledge.get("note") or ""), (
        "the payload carries a weak verdict with nothing telling the model what "
        "that means for the answer it is about to write")
    # And the verdict has to reach the RENDER, or no answer built from this can
    # carry it — the same lesson the criteria rows' provenance taught.
    from app import tool_spec
    tool_spec.load_specs()          # the registry is populated on demand
    rendered = tool_spec.REGISTRY.get("anchor_quantity").render(
        {"quantity": "n50"}, out["data"])
    assert "grounding" in rendered, (
        f"the verdict reached the payload and not the render: {rendered[:300]}")


def test_anchor_quantity_resolves_spoken_aliases_like_tfa(workbook, monkeypatch):
    workbook.session.graph = FakeGraph({
        "Verification!I35": {"value": 112.4, "formula": "=Areas!G10"},
    })
    monkeypatch.setattr(toolkit.phpp_bridge, "kpi_names",
                        lambda: {"Verification!I35": "energy_reference_area"})
    monkeypatch.setattr(toolkit.rag, "available", lambda: False)

    out = toolkit.anchor_quantity({"quantity": "TFA"}, workbook.ctx)
    data = out["data"]

    kpi = data["file_side"]["kpi"]
    assert kpi["key"] == "energy_reference_area"
    assert kpi["matched_via"] == "alias"
    assert kpi["value"] == 112.4
    assert data["consistency"] is None      # TFA has no certification limit
    assert data["knowledge_side"]["available"] is False
    assert all(r["lane"] == "file_graph" for r in out["evidence"])


def test_anchor_quantity_names_the_vocabulary_miss(workbook, monkeypatch):
    monkeypatch.setattr(toolkit.rag, "available", lambda: False)

    out = toolkit.anchor_quantity({"quantity": "R-value"}, workbook.ctx)

    assert "R-value" in out["error"]
    assert "read_file" in out["guidance"]
    assert out["data"] is None and out["evidence"] == []


def test_anchor_quantity_needs_a_quantity(workbook):
    out = toolkit.anchor_quantity({}, workbook.ctx)

    assert out["error"] == "No quantity given."
    assert "quantity" in out["guidance"]


# ── the contributor table: one call instead of ten ────────────────────────────
#
# Measured failure: asked why the heating demand was 81 kWh/(m²a) against a limit
# of 15 and what the main contributors were, the platform spent TEN explain_number
# calls on one table — one per element row, then six more fetching the area and the
# U-value behind each row, one number per call. All ten read the same table.

@pytest.fixture
def heating(workbook, monkeypatch):
    """The measured Verification!I36 → Heating!SUM(O14:O25) chain of the real file."""
    graph, knowledge = _heating_fixture()
    workbook.session.graph = graph
    workbook.session.knowledge = knowledge
    monkeypatch.setattr(toolkit.phpp_bridge, "kpi_names",
                        lambda: {"Verification!I36": "specific_heating_demand"})
    return workbook


def _group(data, coordinate):
    return next(g for g in data["groups"] if g["coordinate"] == coordinate)


def test_the_whole_contributor_table_arrives_in_one_call(heating):
    out = toolkit.kpi_breakdown({"kpi": "specific_heating_demand"}, heating.ctx)
    data = out["data"]

    assert data["target"]["coordinate"] == "Verification!I36"
    # The normaliser is what turns kWh/a into the KPI's own kWh/(m²a) — naming it
    # is what saved a second call to find out what the rows were divided by.
    assert data["normalizer"]["coordinate"] == "Heating!O9"

    qt = _group(data, "Heating!O27")
    assert qt["label"] == "Total transmission heat losses QT"
    assert [c["label"] for c in qt["contributors"]][:3] == [
        "Windows", "External wall - ambient", "Roof / ceiling - ambient"]
    windows = qt["contributors"][0]
    assert windows["coordinate"] == "Heating!O21"
    assert windows["value"] == pytest.approx(5004.3417, abs=1e-3)
    assert windows["share"] == pytest.approx(0.475, abs=0.001)
    # The area and the U-value behind the row — the six extra calls, gone.
    assert [i["value"] for i in windows["inputs"]][:2] == [
        pytest.approx(41.60998), pytest.approx(1.4009660)]
    assert [i["coordinate"] for i in windows["inputs"]][:2] == [
        "Heating!G21", "Heating!I21"]


def test_every_row_of_the_table_is_citable_and_only_the_share_is_derived(heating):
    out = toolkit.kpi_breakdown({"kpi": "specific_heating_demand"}, heating.ctx)

    cells = {r["coordinate"] for r in out["evidence"] if r["kind"] == "cell"}
    assert {"Verification!I36", "Heating!O9", "Heating!O27", "Heating!O21",
            "Heating!G21", "Heating!I21"} <= cells
    assert all(r["lane"] == "file_graph" for r in out["evidence"] if r["kind"] == "cell")
    # `share` is the only arithmetic this tool performs, and it names the rows it
    # was performed on rather than arriving as a bare percentage.
    derived = [r for r in out["evidence"] if r["kind"] == "computed"]
    assert derived and all(r["lane"] == "derived" for r in derived)
    assert all(r["method"] == "share_of_group_total" and r["unit"] == "%" for r in derived)
    assert derived[0]["value"] == pytest.approx(47.5, abs=0.1)
    assert evidence.unresolved_computed_inputs(out["evidence"]) == []
    assert any(r["ref_id"] in derived[0]["inputs"] for r in out["evidence"]
               if r.get("coordinate") == "Heating!O21")


def test_kpi_breakdown_labels_are_unique_when_rows_share_a_base_label(
        heating, monkeypatch):
    """Defect 2: contributor rows that share ONE base label must not mint refs the
    model cannot tell apart.

    A twelve-month `Heizwarme` series is the real case (app/kpi_breakdown.py's
    `_is_series`): every summand carries the same label at a different coordinate.
    `ref_id` already differs by coordinate, so resolution was never the bug — but
    the DISPLAY label was identical across rows, so the model cited whichever
    `Heizwarme` ref it liked and quoted a value that belonged to another row. Every
    minted ref label must be unique within one result. LABEL-ONLY: no value moves.
    """
    # The shape app.kpi_breakdown returns (its return docstring; `_contributor`,
    # `_cell_brief`): a group whose contributors share a label at distinct cells.
    fake = {
        "target": {"coordinate": "Verification!I36", "label": "Heating demand",
                   "value": 15.0, "unit": "kWh/(m2a)", "formula": "=Heating!AG117"},
        "normalizer": {"coordinate": "Heating!O9", "label": "Treated floor area",
                       "value": 100.0, "unit": "m2"},
        "groups": [{
            "coordinate": "Heating!AG117", "label": "Heizwarme", "series": True,
            "total": 600.0, "unit": "kWh/a", "row_count": 6, "truncated": False,
            "omitted_total": None,
            "contributors": [
                {"coordinate": f"Heating!{col}117", "label": "Heizwarme",
                 "value": 100.0, "unit": "kWh/a", "share": 1 / 6, "formula": None,
                 "inputs": [{"coordinate": f"Heating!{col}9", "value": 1.0,
                             "unit": None, "column_header": "month",
                             "label": "Heizwarme", "source": "input"}]}
                for col in ("T", "U", "V", "W", "X", "Y")
            ],
        }],
    }
    monkeypatch.setattr(toolkit.kpi_breakdown_lib, "kpi_breakdown",
                        lambda *a, **k: fake)

    out = toolkit.kpi_breakdown({"coordinate": "Verification!I36"}, heating.ctx)

    labels = [r["label"] for r in out["evidence"]]
    assert len(labels) == len(set(labels)), (
        "duplicate citable labels: "
        + repr(sorted(lbl for lbl in set(labels) if labels.count(lbl) > 1)))
    # The collision scenario really ran (group total + several rows shared the base
    # label), and each colliding ref is now distinguished by the coordinate it
    # already carried, not by a new invented number.
    shared = [lbl for lbl in labels if lbl.startswith("Heizwarme")]
    assert len(shared) > 1 and all("[Heating!" in lbl for lbl in shared)


def test_the_share_ref_names_only_rows_the_cap_actually_published(heating,
                                                                  monkeypatch):
    """O3 at the tool: a `computed` ref's inputs must be openable in the result
    that carries it.

    `kpi_breakdown` trims `refs` to `_BREAKDOWN_REF_CAP` and mints the share ref
    AFTER the trim, naming `row_refs` wholesale — so every row the cap had just
    dropped was still named as an input to a derived number, by a result that
    did not publish it. Arithmetic on a real three-table heating sheet: 1 KPI +
    1 normaliser + 3 group totals + 3 x `_BREAKDOWN_ROWS` (12) rows = 41 refs
    against a cap of 28.

    The cap is lowered here rather than the fixture inflated, because the
    property under test is cap-INDEPENDENT: at whatever cap, the share may only
    name rows the reader can open. `_BREAKDOWN_REF_CAP` is an ordinary module
    constant the production path reads on every call, so lowering it produces a
    real result and not a contrived one.
    """
    from app.evidence import unresolved_computed_inputs
    monkeypatch.setattr(toolkit, "_BREAKDOWN_REF_CAP", 6)

    out = toolkit.kpi_breakdown({"kpi": "specific_heating_demand"}, heating.ctx)

    assert unresolved_computed_inputs(out["evidence"]) == [], (
        "the share of a group total may not rest on rows this result dropped")
    # And the fix is not "stop deriving": the share is still published, resting
    # on the rows that did survive.
    derived = [r for r in out["evidence"] if r["kind"] == "computed"]
    assert derived and all(r["method"] == "share_of_group_total" for r in derived)
    published = {r["ref_id"] for r in out["evidence"]}
    assert set(derived[0]["inputs"]) <= published and derived[0]["inputs"]


def test_the_leading_table_survives_the_payload_budget_whole(heating):
    """`brain._fit` drops whole list elements and stops at the first that does not
    fit, so an over-budget leading table would return *zero* tables. The tool trims
    itself first: the table that was asked for keeps its rows and its drivers."""
    out = toolkit.kpi_breakdown({"kpi": "specific_heating_demand"}, heating.ctx)
    data = out["data"]

    assert len(evidence.dumps(data["groups"])) <= toolkit._BREAKDOWN_GROUP_CHARS
    qt = _group(data, "Heating!O27")
    assert qt["row_count"] == 7 and len(qt["contributors"]) == 7
    assert qt["contributors"][0]["inputs"], "the leading rows keep their drivers"


def test_a_table_the_budget_dropped_is_still_named_with_the_call_that_returns_it(
        heating):
    out = toolkit.kpi_breakdown({"kpi": "specific_heating_demand"}, heating.ctx)
    data = out["data"]

    # Every aggregation found is in `totals` with its coordinate and its value,
    # even when the table itself did not fit — a trimmed payload must not read as
    # "there were only two".
    found = {t["coordinate"]: t for t in data["totals"]}
    assert set(found) == {"Heating!O27", "Heating!O43", "Heating!O61"}
    assert found["Heating!O43"]["total"] == pytest.approx(889.0653, abs=1e-3)
    dropped = [c for c in found if c not in {g["coordinate"] for g in data["groups"]}]
    for coord in dropped:
        assert coord in data["note"], "a dropped table must say how to ask for it"


def test_a_label_the_workbook_never_resolved_is_dropped_and_counted(workbook,
                                                                    monkeypatch):
    """Measured on a session restored from the cross-turn graph cache: every
    transmission row came back labelled `'='` and every U-value header `'*'`.

    Printing that is worse than printing the coordinate — the reader cannot tell it
    is broken — and hiding it silently would bury a data-quality problem. So the
    label is dropped, the row keeps its coordinate, and the payload says how many.
    """
    graph, knowledge = _heating_fixture()
    workbook.session.graph = graph
    workbook.session.knowledge = SimpleNamespace(
        cell_context={c: {"row_label": "=", "column_header": "*"}
                      for c in graph.nodes},
        labels={})
    monkeypatch.setattr(toolkit.phpp_bridge, "kpi_names",
                        lambda: {"Verification!I36": "specific_heating_demand"})

    data = toolkit.kpi_breakdown({"kpi": "specific_heating_demand"},
                                 workbook.ctx)["data"]
    rows = data["groups"][0]["contributors"]

    assert all("label" not in r for r in rows)
    assert all(r["coordinate"] for r in rows)
    assert "no readable label" in data["note"]
    # A verdict read off those labels is unknowable, not false: `over_time_series`
    # is computed from "do the rows all say the same word", so with no readable
    # words it is omitted rather than asserted.
    assert all("over_time_series" not in t for t in data["totals"])


def test_a_monthly_series_is_marked_wherever_it_is_reported(heating):
    """`Heating!AG117` sums twelve months of the same quantity to 7,183.6 — the
    KPI's own numerator, not a fourth loss category. Beside three real totals it
    reads as a contributor unless it says what it is."""
    graph, knowledge = _heating_fixture()
    graph.nodes["Heating!AG117"] = {
        "id": "Heating!AG117", "sheet": "Heating", "cell": "AG117",
        "value": 7183.6, "formula": "=SUM(T117:AE117)"}
    for i, col in enumerate(("T", "U", "V")):
        graph.nodes[f"Heating!{col}117"] = {
            "id": f"Heating!{col}117", "sheet": "Heating", "cell": f"{col}117",
            "value": 2394.5, "formula": None}
        knowledge.cell_context[f"Heating!{col}117"] = {"row_label": "Heizwärme",
                                                       "unit": "kWh/a"}
    graph.nodes["Heating!O78"]["formula"] = '=IF(ISNUMBER(O45),O45-O74,AG117)'
    heating.session.graph = graph
    heating.session.knowledge = knowledge

    data = toolkit.kpi_breakdown({"kpi": "specific_heating_demand"},
                                 heating.ctx)["data"]
    series = next(t for t in data["totals"] if t["coordinate"] == "Heating!AG117")

    assert series["over_time_series"] is True
    assert all(t.get("over_time_series") is None
               for t in data["totals"] if t["coordinate"] != "Heating!AG117")


def test_a_kpi_with_no_contributor_table_reports_that_rather_than_a_row(workbook):
    out = toolkit.kpi_breakdown({"coordinate": "Verification!I37"}, workbook.ctx)

    assert out["data"]["groups"] == []
    assert "no breakdown to report" in out["data"]["note"]
    assert out["data"]["notes"], "the reason the walk found nothing is stated"


def test_a_breakdown_of_an_unknown_kpi_names_the_miss(workbook):
    out = toolkit.kpi_breakdown({"kpi": "embodied_carbon"}, workbook.ctx)

    assert "embodied_carbon" in out["error"]
    assert "read_file" in out["guidance"]
    assert out["data"] is None and out["evidence"] == []


# ── the plan: what do I actually change, and where ────────────────────────────
#
# Measured failure: asked what could be modified on an already-built house, the
# model guessed window_u / roof_u / wall_u, spent its budget discovering which
# existed, and returned a ranking with no numbers. The deeper problem the lever
# catalogue did not fix is that "the roof U-value" is not a cell: PHPP computes it
# from a layer build and a component lookup.

@pytest.fixture
def roof(workbook, monkeypatch):
    """The measured U-values roof assembly: picker → INDEX lookup → =G14 → U."""
    nodes = _roof_nodes()
    nodes["Ventilation!M23"] = {"id": "Ventilation!M23", "sheet": "Ventilation",
                                "cell": "M23", "value": 0.6, "formula": None}
    edges = [("U-values!G14", "U-values!R14"), ("U-values!E14", "U-values!G14"),
             ("Variants!G376", "U-values!M14")]
    workbook.session.graph = _plain_graph(nodes, edges)
    workbook.session.knowledge = SimpleNamespace(
        named_ranges=_roof_named_ranges(),
        labels={"U-values!E14": "Area section 1", "U-values!L14": "Insulation roof",
                "U-values!R14": "Thickness [mm]"},
        validations=[])
    return workbook


def test_a_plan_names_the_input_and_refuses_the_cell_that_only_displays_it(roof):
    out = toolkit.change_plan({"intent": "reduce the roof U-value"}, roof.ctx)
    data = out["data"]

    assert data["lever"] == "roof_u" and data["direction"] == "reduce"
    # D13: the thickness cell holds `=G14` and is never named as a place to type.
    blocked = data["blocked"][0]
    assert blocked["refusal"].startswith("D13")
    assert "U-values!R14" in blocked["refusal"]
    assert blocked.get("change_instead"), "a refusal has to say what to change instead"
    # …and what a person can actually act on comes back with the physical verb.
    steps = {s["write_at"]: s for s in data["steps"]}
    assert "Variants!G376" in steps
    assert steps["Variants!G376"]["verb"] == "reduce"        # lower U ⇒ lower λ
    assert steps["Variants!G376"]["shown_at"] == "U-values!M14"
    assert "U-values!E14" in steps                            # the material picker


def test_a_plan_says_which_steps_this_platform_can_execute_and_which_it_cannot(roof):
    out = toolkit.change_plan({"intent": "reduce the roof U-value"}, roof.ctx)
    data = out["data"]

    # The λ step names the explicit lever that does exactly that; the thickness
    # step on this fake stays blocked (no variant literal to infer from), and the
    # U-target route is advertised in the note, not on a cell (test 6).
    assert data["executable_levers"] == ["roof_insulation_lambda"]
    assert all(s["write_via"] in ("evaluate_change", "manual") for s in data["steps"])
    # A plan recalculates nothing, so it must not be read as an effect.
    assert "evaluate_change" in data["note"]
    assert "no KPI effect" in data["note"]
    assert "U-value cannot be written directly" in data["note"]


def test_a_plan_is_evidence_from_the_graph_not_a_recommendation(roof):
    out = toolkit.change_plan({"intent": "reduce the roof U-value"}, roof.ctx)

    cited = {r["coordinate"] for r in out["evidence"]}
    assert {"Variants!G376", "U-values!R14", "U-values!E14"} <= cited
    assert all(r["lane"] == "file_graph" for r in out["evidence"])


def test_an_airtightness_intent_lands_on_the_lever_evaluate_change_takes(roof):
    out = toolkit.change_plan({"intent": "improve airtightness"}, roof.ctx)
    step = out["data"]["steps"][0]

    assert step["lever"] == "n50" and step["write_via"] == "evaluate_change"
    assert step["write_at"] == "Ventilation!M23"
    assert step["current_value"] == 0.6


def test_an_intent_that_matched_no_lever_carries_the_vocabulary_that_exists(roof):
    """Measured on the reference workbook: "better windows" matches no lever, so
    the plan falls back to a name search and returns `Components!IM8` and
    `Data!A743` — cells that look like coordinates and mean nothing.

    A miss that does not carry the vocabulary invites the next guess, which is the
    loop that spent a whole turn on window_u / roof_u / wall_u.
    """
    out = toolkit.change_plan({"intent": "better windows"}, roof.ctx)
    data = out["data"]

    assert data["lever"] is None
    assert "matched none of the levers" in data["note"]
    assert {r["lever"] for r in data["levers_available"]} == set(
        toolkit.phpp_graph_eval._LEVER_SPECS)
    assert any(r["lever"] == "glazing_component" for r in data["levers_available"])


def test_a_plan_without_an_intent_asks_for_one_in_the_users_words(roof):
    out = toolkit.change_plan({}, roof.ctx)

    assert out["error"] == "No intent given."
    assert "roof U-value" in out["guidance"]


# ── the categorical pick: a component name is not a number ────────────────────
#
# Windows!F23 = 'a-Type 1.1' is a CONSTANT chosen from a validated list; G23 looks
# the component up; W16 computes the area-weighted Uw. You do not set a window's
# U-value — you pick a certified component and the U follows.

@pytest.fixture
def picks(workbook, monkeypatch, mini):
    """A session over a real generated workbook carrying PHPP's window shape."""
    nodes = {
        "Windows!F23": {"value": "a-Type 1.1", "formula": None, "sheet": "Windows"},
        "Windows!Z23": {"value": "01ud-Triple 52mm", "formula": None, "sheet": "Windows"},
        "Windows!U23": {"value": "01ud-Triple 52mm", "formula": "=G23", "sheet": "Windows"},
        "Windows!W16": {"value": 1.4, "formula": "=IF(V16<>0,U23,0)", "sheet": "Windows"},
    }
    workbook.session.graph = FakeGraph(nodes)
    workbook.session.knowledge = FakeKnowledge()
    workbook.session.path = str(mini)
    workbook.ctx["file_path"] = str(mini)
    return workbook


def test_the_only_legal_component_names_are_the_ones_the_file_carries(picks):
    out = toolkit.list_component_options({"lever": "glazing_component"}, picks.ctx)
    data = out["data"]

    assert data["lever"] == "glazing_component"
    assert data["options"] == ["01ud-Triple 52mm", "02ud-Solid panel",
                               "05ud-Energsign", "06ud-Flora new"]
    assert data["apply_with"]["tool"] == "evaluate_change"
    assert data["write_targets"] == ["Windows!Z23"]
    # The catalogue is a range of the workbook and is cited as one.
    assert any(r["coordinate"] == "Comp!ACG13:ACG16" for r in out["evidence"])
    assert all(r["lane"] == "file_graph" for r in out["evidence"])


def test_reserved_empty_slots_are_counted_and_never_offered(picks):
    """`'c-'` and `'d-'` are legal Excel choices that select nothing.

    Listing them as choices would invite one: picking a reserved slot removes the
    component from the model, which on the real file *improved* heating demand by
    deleting a window.
    """
    out = toolkit.list_component_options({"coordinate": "Windows!F23"}, picks.ctx)
    data = out["data"]

    assert data["options"] == ["a-Type 1.1", "b-Type 1.2"]
    assert data["reserved_empty_slots"] == 2
    assert "reserved slots" in data["note"]
    # Nothing writes the window-type picker, so the tool says so rather than
    # implying a lever exists for it.
    assert data["apply_with"]["tool"] is None
    assert "will not write it" in data["apply_with"]["how"]


def test_an_outcome_lever_is_redirected_to_the_pick_that_actually_moves_it(picks):
    out = toolkit.list_component_options({"lever": "window_uw"}, picks.ctx)
    data = out["data"]

    assert data["lever"] == "glazing_component"
    assert "'window_uw' is an outcome, not an input" in data["note"]
    assert data["options"]


def test_a_numeric_lever_is_not_a_component_pick(picks):
    out = toolkit.list_component_options({"lever": "n50"}, picks.ctx)

    assert "not a categorical pick" in out["error"]
    assert "glazing_component" in out["guidance"]


def test_a_cell_with_no_list_is_told_so_instead_of_returning_nothing(picks):
    out = toolkit.list_component_options({"coordinate": "Windows!W16"}, picks.ctx)

    assert "not a list-validated component pick" in out["error"]
    assert "find_levers" in out["guidance"]


def test_a_component_name_the_catalogue_lacks_is_refused_before_the_recalculation(
        picks, monkeypatch):
    """A wrong component name costs the same 45 seconds as a right one, writes
    nothing, and is fixable from a string the file itself can hand over."""
    monkeypatch.setattr(toolkit.phpp_bridge, "soffice_available", lambda: True)
    monkeypatch.setattr(toolkit.phpp_graph_eval, "writable_levers",
                        lambda s: [{"lever": "glazing_component"}])
    monkeypatch.setattr(toolkit.phpp_graph_eval, "evaluate_design",
                        lambda path, changes, **kwargs: (_ for _ in ()).throw(
                            AssertionError("must not recalculate a refused name")))

    out = toolkit.evaluate_change(
        {"changes": {"glazing_component": "Energsign 3000"}}, picks.ctx)
    data = out["data"]

    assert data["verification"]["status"] == "no_changes_applied"
    assert data["exact_outputs"] == {} and out["evidence"] == []
    refusal = data["not_writable"][0]
    assert "silently removes the component" in refusal["action"]
    assert refusal["suggestions"] == ["05ud-Energsign"]
    assert refusal["get_values_from"] == "list_component_options"


def test_a_legal_name_in_the_wrong_case_is_not_refused(picks, monkeypatch):
    """Excel's list validation is trimmed and case-insensitive, and this workbook
    is itself inconsistent ('05ud-Energsign' vs '05ud-energsign'). A pre-flight
    stricter than Excel would refuse a value the file accepts."""
    monkeypatch.setattr(toolkit.phpp_bridge, "soffice_available", lambda: True)
    monkeypatch.setattr(toolkit.phpp_graph_eval, "writable_levers",
                        lambda s: [{"lever": "glazing_component"}])
    ran = {}
    monkeypatch.setattr(toolkit.phpp_graph_eval, "evaluate_design",
                        lambda path, changes, **kwargs: ran.setdefault("changes", changes) and {})

    toolkit.evaluate_change({"changes": {"glazing_component": " 05UD-ENERGSIGN "}},
                            picks.ctx)

    assert ran["changes"] == {"glazing_component": " 05UD-ENERGSIGN "}


def test_the_lever_catalogue_says_which_levers_take_a_name_not_a_number(workbook,
                                                                        monkeypatch):
    monkeypatch.setattr(toolkit.phpp_bridge, "soffice_available", lambda: True)
    monkeypatch.setattr(toolkit.phpp_graph_eval, "evaluate_design",
                        lambda path, changes, **kwargs: (_ for _ in ()).throw(
                            AssertionError("must not run")))

    out = toolkit.evaluate_change({"changes": {"window_u": 0.8}}, workbook.ctx)
    catalogue = {r["lever"]: r for r in out["data"]["levers_available"]}

    # The same key with a different value type is exactly the mistake a catalogue
    # exists to prevent: a component lever takes a NAME.
    assert catalogue["glazing_component"]["value_type"] == "component_name"
    assert catalogue["glazing_component"]["get_values_from"] == "list_component_options"
    assert catalogue["n50"]["value_type"] == "number"
    # …and an outcome names the lever that does exist instead of ending the turn.
    assert catalogue["window_uw"]["instead"] == "glazing_component"


# ── O3, as a property of the source rather than of one call ───────────────────

#: The five factories in `app/evidence.py`. A call to any of them MAKES a ref;
#: a ref that is made inside an `inputs=` list is, by construction, the only
#: expression that holds it — nothing else can append it to the result — so the
#: id it contributes cannot be published and cannot be opened.
_REF_FACTORIES = frozenset({"cell_ref", "passage_ref", "record_ref",
                            "document_ref", "web_ref", "computed_ref"})


def _called_name(call) -> str:
    """`cell_ref(...)` and `evidence.cell_ref(...)` are the same factory here."""
    import ast
    fn = call.func
    if isinstance(fn, ast.Attribute):
        return fn.attr
    if isinstance(fn, ast.Name):
        return fn.id
    return ""


def test_no_computed_ref_names_an_input_it_builds_on_the_spot():
    """The whole class, not the four instances that were found.

    Measured on this file before the fix: eight `computed_ref` calls passed
    `inputs=[cell_ref("workbook", label="source workbook")]`, or that expression
    as the `or` fallback of an empty list. Four of them — `search_design`'s —
    fired on every single call.

    It is a fabrication wearing the shape of provenance. `computed_ref` refuses
    a derived number with *no* inputs ("a derived number with no provenance is a
    fabrication"); handing it a freshly built ref satisfies the letter of that
    rule while producing something strictly worse, an id that reads as traceable
    and resolves to nothing. `evidence._input_faults` is the layer that can see
    it, and `main._check_citation_invariant` counts it in production — but a
    count is not a gate, and this is: the idiom cannot come back without this
    test going red first.

    Asserted over the SOURCE because the four in `evaluate_change` and
    `sweep_changes` sat on branches this executor cannot reach today (`applied`
    is always a subset of `changes`, and an empty `applied` returns earlier), so
    no call to those tools can demonstrate them. A landmine nobody can currently
    step on is still a landmine, and a structural rule is the honest way to hold
    it.
    """
    import ast
    import pathlib

    tree = ast.parse(pathlib.Path(toolkit.__file__).read_text(encoding="utf-8"))
    offenders = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or _called_name(node) != "computed_ref":
            continue
        for kw in node.keywords:
            if kw.arg != "inputs":
                continue
            offenders += [f"{toolkit.__name__}:{node.lineno} builds "
                          f"{_called_name(inner)}() inside inputs="
                          for inner in ast.walk(kw.value)
                          if isinstance(inner, ast.Call)
                          and _called_name(inner) in _REF_FACTORIES]

    assert offenders == [], (
        "an input built inside the inputs= list is never published, so the "
        "derived number names an id nobody can open: " + "; ".join(offenders))


# ── registry ──────────────────────────────────────────────────────────────────

def test_every_advertised_tool_is_executable():
    advertised = {t["function"]["name"] for t in toolkit.TOOLS}

    assert advertised == set(toolkit.EXECUTORS)


def test_every_tool_schema_declares_its_required_arguments():
    for tool in toolkit.TOOLS:
        params = tool["function"]["parameters"]
        assert set(params["required"]) <= set(params["properties"]), tool["function"]["name"]
        assert tool["function"]["description"].strip()


def test_every_tool_declares_what_it_costs():
    """The loop refuses an expensive call it cannot finish, so an unpriced tool is
    scheduled as if it were free — dispatched with no runway and abandoned mid-run.

    The class lives with the tool (here); ``brain.py`` maps a class to measured
    seconds. A tool registered without one cannot be priced by anybody.
    """
    from app import tool_schemas

    advertised = {t["function"]["name"] for t in toolkit.TOOLS}
    assert set(tool_schemas.TOOL_COST_CLASS) == advertised
    assert set(tool_schemas.TOOL_COST_CLASS.values()) <= set(tool_schemas.COST_CLASSES)
    assert tool_schemas.cost_class("evaluate_change") == "recalc"
    assert tool_schemas.cost_class("kpi_breakdown") == "cheap"


def test_the_write_side_tools_route_to_each_other_instead_of_to_a_guess():
    """Every measured failure on this surface was a routing failure, not a missing
    capability: ten explain_number calls to read one table, three guessed lever
    names, a 45-second recalculation spent on a component name that did not exist.
    Each description now says which tool the neighbouring question belongs to."""
    # The whole schema, because an argument's description is read by the model
    # exactly as the tool's is — and that is where `changes` says what a value is.
    described = {t["function"]["name"]: evidence.dumps(t["function"])
                 for t in toolkit.TOOLS}

    assert "kpi_breakdown" in described["explain_number"]
    assert "contributors" in described["kpi_breakdown"]
    assert "NOT explain_number" in described["kpi_breakdown"]
    assert "change_plan" in described["evaluate_change"]
    assert "evaluate_change" in described["change_plan"]
    assert "list_component_options" in described["evaluate_change"]
    # The one that has to survive a paraphrase: a component name is never invented.
    assert "never from memory" in described["evaluate_change"]
    assert "refused" in described["list_component_options"]


def test_an_unknown_tool_is_a_result_not_a_crash():
    out = toolkit.dispatch("teleport", {}, {})

    assert out["error"] == "Unknown tool 'teleport'."


def test_a_crashing_tool_ends_the_call_not_the_turn(monkeypatch):
    def boom(args, ctx):
        raise RuntimeError("openpyxl exploded")

    monkeypatch.setitem(toolkit.EXECUTORS, "read_file", boom)
    out = toolkit.dispatch("read_file", {}, {})

    assert "openpyxl exploded" in out["error"]
    assert out["data"] is None and out["evidence"] == []


@pytest.mark.parametrize(("message", "code"), [
    ("BrokenProcessPool: soffice exited 134", "RECALC_PROCESS_FAILED"),
    ("[Errno 28] No space left on device in TMPDIR", "TEMP_STORAGE_EXHAUSTED"),
    ("LibreOffice resource busy", "LIBREOFFICE_BUSY"),
])
def test_recalc_process_failures_are_classified(monkeypatch, message, code):
    def boom(args, ctx):
        raise RuntimeError(message)

    monkeypatch.setitem(toolkit.EXECUTORS, "evaluate_change", boom)
    out = toolkit.dispatch("evaluate_change", {}, {})

    assert toolkit.failure_code(out) == code
    assert evidence.REMEDIES[code] in out["guidance"]


# ── find_levers: the write catalogue leads ────────────────────────────────────
#
# Before this suite existed, find_levers(kpi="specific_heating_demand") on the
# reference workbook returned 8 rows, ZERO with a non-null writable_by_platform,
# and rank 2 was Verification!I35 / Output_EBF — a cell the compiled graph itself
# tags TARGET_KPI, holding "=Areas!L8". The model was being told to edit the
# formula that computes the treated floor area. Meanwhile all nine levers the
# platform can actually write were absent, eight of them not merely ranked low but
# missing from the reverse cone entirely.

class TestFindLeversLeadsWithWritableLevers:

    def _levers(self, workbook, monkeypatch):
        workbook.session.graph = _ventilation_graph()
        monkeypatch.setattr(toolkit.phpp_bridge, "kpi_names",
                            lambda: {"Verification!I36": "specific_heating_demand"})
        return toolkit.find_levers({"kpi": "specific_heating_demand"},
                                   workbook.ctx)["data"]

    def test_every_primary_lever_is_one_the_platform_can_write(self, workbook, monkeypatch):
        data = self._levers(workbook, monkeypatch)
        assert data["levers"], "find_levers returned no writable levers at all"
        for row in data["levers"]:
            assert row.get("writable_by_platform"), (
                f"{row.get('coordinate')} offered as a lever with no way to write it")
            assert row["writable_by_platform"] == row["lever"]

    def test_no_row_offers_an_output_of_the_model_as_an_input(self, workbook, monkeypatch):
        """D13 at the recommendation layer.

        Note what is NOT asserted: that a lever cell holds no formula. PHPP mirrors
        its inputs — n50's cell is `=IF(easyPH!Q168="","",easyPH!Q168)` — and
        `_write_scalar` resolves such a mirror to its leaf (`easyPH!Q168`), refusing
        if the leaf is itself computed. A mirror is an input wearing a formula. What
        must never appear is a genuine OUTPUT: a node the graph tags TARGET_KPI, or a
        PHPP `Output_*` name. `Output_EBF` (`=Areas!L8`, tagged TARGET_KPI) was the
        second-ranked lever for heating demand.
        """
        data = self._levers(workbook, monkeypatch)
        nodes = workbook.session.graph.nodes or {}
        for row in data["levers"] + data["also_in_cone"]:
            node = nodes.get(row["coordinate"]) or {}
            assert (node.get("taxonomy") or "").upper() != "TARGET_KPI", (
                f"{row['coordinate']} is tagged TARGET_KPI and was offered as a lever")
            assert not str(row.get("named_range") or "").startswith("Output_")

    def test_the_advisory_tail_carries_no_computed_cell(self, workbook, monkeypatch):
        """`also_in_cone` says "influences this KPI but you cannot write it".

        A formula cell there is noise at best: the user cannot act on it and the
        model cannot write it. This is where the three Output_* cells appeared.
        """
        data = self._levers(workbook, monkeypatch)
        nodes = workbook.session.graph.nodes or {}
        for row in data["also_in_cone"]:
            assert not (nodes.get(row["coordinate"]) or {}).get("formula"), (
                f"{row['coordinate']} is computed and was listed as an influence")

    def test_the_completeness_proof_is_not_claimed_over_the_primary_list(
            self, workbook, monkeypatch):
        """The cone's guarantee is true only of the cone.

        "Cells outside this list cannot change it" was a real proof while the list
        WAS the cone. The primary list is a write-capability claim drawn from the
        catalogue, so repeating the proof over it would assert something false.
        """
        data = self._levers(workbook, monkeypatch)
        assert "cannot change it" not in data["note"]
        assert "cannot change it" in data["also_in_cone_note"]

    def test_a_writable_lever_the_workbook_refutes_is_not_recommended(
            self, workbook, monkeypatch):
        """Writability is not effectiveness.

        n50 is writable and in the cone, and in this workbook the net air volume is
        0, so the infiltration term's own guard blanks it. Moving the primary list
        off the cone once dropped this check silently.
        """
        data = self._levers(workbook, monkeypatch)
        n50 = next((r for r in data["levers"] if r["lever"] == "n50"), None)
        if n50 is not None and n50["reaches_kpi"] is False:
            assert n50["reached_via"] == "blocked_by_dormant_term"
            assert "refutes" in data["note"]


class TestWritableLeverAnnotator:

    def test_every_lever_in_the_catalogue_can_be_named(self, workbook):
        """The regression that makes a missing ``named_ranges`` key impossible.

        ``_writable_lever`` used to scan ``_LEVER_SPECS`` for ``named_ranges``.
        Only four of eleven specs carry that key — the u_value specs identify their
        assembly by ``role`` and the component specs by ``option_list`` — so five of
        the nine levers this workbook can write could never be named, while the
        catalogue mapped them correctly all along.
        """
        rows = toolkit._writable_lever_rows(workbook.session) or []
        named = [r for r in rows if r.get("lever")]
        if not named:
            pytest.skip("no writable levers in this fixture")
        for row in named:
            got = toolkit._writable_lever(
                workbook.session, row.get("named_range"), row.get("coordinate"))
            assert got == row["lever"], (
                f"catalogue writes {row['lever']} but the annotator says {got!r}")

    def test_a_component_lever_is_named_by_coordinate(self, workbook):
        """Component rows carry no named range — glazing_component writes cells."""
        rows = toolkit._writable_lever_rows(workbook.session) or []
        comp = next((r for r in rows if r.get("kind") == "component"), None)
        if comp is None:
            pytest.skip("fixture has no component lever")
        assert comp.get("named_range") is None
        assert toolkit._writable_lever(
            workbook.session, None, comp["coordinate"]) == comp["lever"]


class TestLeverSpecsCannotSilentlyWriteTheWrongCell:
    """`ventilation_hr_efficiency` wrote a float over a text enum and called it exact.

    It was specified as a scalar targeting
    `Lueftung_Effektiver_Waermebereitstellungsgrad_Geraet`, which in PHPP V10.6 does
    not hold an efficiency: it resolves to Ventilation!K86:M86, whose value is
    "1-Inside thermal envelope" — where the unit sits. Writing 0.90 there was
    accepted, reported `applied` with `not_writable: []` and a **verified** recalc,
    and returned heating demand +25.5 kWh/(m²a) with PER -94.0 — impossible for a
    heat-recovery improvement, presented as an exact number.
    """

    def test_a_not_an_input_lever_names_a_lever_that_exists_and_is_writable(self):
        specs = phpp_graph_eval._LEVER_SPECS
        refusals = {k: v for k, v in specs.items() if v.get("kind") == "not_an_input"}
        assert refusals, "the constructive-refusal levers have disappeared"
        for lever, spec in refusals.items():
            alt = spec.get("instead")
            assert alt, f"{lever} refuses without naming an alternative"
            assert alt in specs, f"{lever} points at {alt!r}, which is not a lever"
            assert specs[alt]["kind"] != "not_an_input", (
                f"{lever} points at {alt!r}, which also refuses")
            assert not spec.get("named_ranges"), (
                f"{lever} refuses but still carries write targets")

    def test_heat_recovery_efficiency_is_a_component_lookup_not_a_scalar(self):
        specs = phpp_graph_eval._LEVER_SPECS
        assert specs["ventilation_hr_efficiency"]["kind"] == "not_an_input"
        assert specs["ventilation_hr_efficiency"]["instead"] == "ventilation_unit_component"
        unit = specs["ventilation_unit_component"]
        assert unit["kind"] == "component"
        assert unit["option_list"] == "PHPP_Komponenten_Liste_Waermerueckgewinnungsgeraet"

    def test_every_component_lever_selects_from_a_catalogue(self):
        for lever, spec in phpp_graph_eval._LEVER_SPECS.items():
            if spec.get("kind") == "component":
                assert spec.get("option_list"), (
                    f"{lever} is categorical but names no certified catalogue, so the "
                    "model would have to invent a component name")


def test_a_truncated_reachability_walk_is_not_reported_as_unreachable(monkeypatch, workbook):
    """"Not found within budget" and "cannot reach" are different answers.

    The membership reverse walk is bounded by member count. When it exhausts that
    budget it returns truncated: True — and _reach_cones dropped the flag, so
    find_levers reported reaches_kpi: false for levers it had simply run out of
    budget to find. On this workbook nothing truncates at the shipped budget; a
    larger one will.
    """
    workbook.session.graph = _ventilation_graph()
    monkeypatch.setattr(toolkit.phpp_bridge, "kpi_names",
                        lambda: {"Verification!I36": "specific_heating_demand"})
    monkeypatch.setattr(toolkit.phpp_bridge, "membership_reverse_cone",
                        lambda g, seeds, **kw: {"cone": set(), "truncated": True})
    for attr in ("_tk_reach_cones", "_tk_writable_rows", "_tk_lever_index"):
        if hasattr(workbook.session, attr):
            delattr(workbook.session, attr)

    data = toolkit.find_levers({"kpi": "specific_heating_demand"}, workbook.ctx)["data"]
    assert "NOT FOUND WITHIN BUDGET" in data["note"], (
        "a budget exhaustion was reported as a negative finding")


class TestClimateIsALever:
    """PHPP resolves ONE of ~995 BODYE climate datasets through Klima_Standort.

    Everything downstream moves with it — degree hours, solar radiation, the
    ground model, the cooling limit — and it was not a lever at all, so "what
    would this building do in another climate" had no answer. Verified end to
    end on the reference workbook: De Bilt -> De Kooy applies, recalc verified,
    heating demand -2.55 kWh/(m2a).
    """

    def test_the_climate_lever_is_categorical_not_numeric(self):
        spec = phpp_graph_eval._LEVER_SPECS["climate_dataset"]
        assert spec["kind"] == "climate", (
            "a station NAME written through a numeric kind would trip the "
            "text-cell guard, and rightly so")
        assert spec["named_ranges"] == ["Klima_Standort"]

    def test_the_country_refuses_and_names_the_lever_that_works(self):
        spec = phpp_graph_eval._LEVER_SPECS["climate_country"]
        assert spec["kind"] == "not_an_input"
        assert spec["instead"] == "climate_dataset"
        assert not spec["named_ranges"]

    def test_a_warming_scenario_does_not_need_a_new_station(self):
        spec = phpp_graph_eval._LEVER_SPECS["summer_temp_increase_k"]
        assert spec["kind"] == "scalar"
        assert spec["named_ranges"] == ["Klima_Temperaturerhoehung_Sommer"]


class TestComplianceUsesTheStandardTheFileTargets:
    """check_compliance judged every workbook against Passive House.

    PHPP writes the applicable criterion beside each KPI on the Verification
    sheet, and it reflects the standard THAT building targets. On the reference
    workbook column K reads 30 / 1 / 75 — the BODYE Low Energy Building limits —
    while the hardcoded constants are 15 / 0.6 / 60. n50 is the clearest case:
    0.6 against a hardcoded 0.6 reported a marginal pass, where the file allows
    1.0 and it passes comfortably. Right number, wrong standard, reaching the
    user as a verdict.
    """

    def test_a_dash_is_not_a_zero(self):
        nodes = {"Verification!K36": {"value": "-"},
                 "Verification!K37": {"value": None},
                 "Verification!K43": {"value": 1.0}}
        assert toolkit._workbook_limit(nodes, "Verification!I36") is None
        assert toolkit._workbook_limit(nodes, "Verification!I37") is None
        assert toolkit._workbook_limit(nodes, "Verification!I43") == 1.0

    def test_a_malformed_coordinate_is_refused_not_guessed(self):
        assert toolkit._workbook_limit({}, "not-a-coordinate") is None


@pytest.fixture
def compliance_workbook(monkeypatch, tmp_path):
    """A fake graph carrying the reference file's own EnerPHit/Passive House/LEB
    criteria tables (ai-svc/tests/fixtures/enerphit-cells.json, zone 3) — the same values
    dict test_criteria_standards.py builds, reused here so the toolkit-wiring
    tests measure against the identical numbers the module-level ones do."""
    path = tmp_path / "enerphit.xlsx"
    path.write_bytes(b"not really a workbook")
    values = _criteria_values()
    nodes = {coord: {"value": v} for coord, v in values.items()}
    graph = FakeGraph(nodes)
    session = SimpleNamespace(graph=graph, knowledge=FakeKnowledge(), path=str(path))
    monkeypatch.setattr(toolkit, "_session", lambda args, ctx: session)
    monkeypatch.setattr(toolkit.phpp_bridge, "kpi_names", lambda: {
        "Verification!I36": "specific_heating_demand",
        "Verification!I37": "peak_heating_load",
        "Verification!I39": "cooling_demand",
        "Verification!I43": "airtightness_n50",
        "Verification!I40": "overheating_frequency",
        "Verification!I55": "per_demand",
    })
    return SimpleNamespace(ctx={"file_path": str(path)}, session=session, graph=graph)


class TestCheckComplianceStandardArgument:
    """Test 7 (2026-08-21), conversation 787d964f7cff, turn 3: "check it against
    the EnerPHit component method instead of Classic" — check_compliance had no
    argument to reach for. These pin the fix: a `standard` a caller can name."""

    def test_unknown_standard_is_refused_with_the_vocabulary(self, compliance_workbook):
        out = toolkit.check_compliance({"standard": "enerphit_deluxe"}, compliance_workbook.ctx)
        assert out["error"] and "enerphit_component" in out["guidance"]
        assert out["data"] is None

    def test_file_standard_names_the_selected_standard_and_zone(self, compliance_workbook):
        out = toolkit.check_compliance({}, compliance_workbook.ctx)["data"]
        assert out["standard"] == "file"
        assert out["selected_standard"]["standard_name"] == "bodye_low_energy_building"
        assert out["zone"]["zone"] == 3 and out["zone"]["name"] == "Cool-temperate"
        assert "30-BODYE Low Energy Building" in out["note"]

    def test_localized_v10_6_metadata_allows_structurally_valid_compliance(
            self, compliance_workbook, monkeypatch):
        monkeypatch.setattr(toolkit, "workbook_template",
                            lambda ctx: {"language": "DE", "phpp_version": "10.6"})
        out = toolkit.check_compliance({"standard": "enerphit"},
                                       compliance_workbook.ctx)
        assert out["data"]["standard"] == "enerphit"

    def test_enerphit_reads_the_zone_indexed_heating_limit_never_the_masked_ao36(
            self, compliance_workbook):
        """The concrete test-7 bug: this file's own selector is LEB, not EnerPHit
        component method, so Verification!AO36 already holds 25 here — but the fix
        must not depend on that coincidence, which criteria_standards' own unit
        tests pin directly. Here the toolkit-level contract is what's checked."""
        out = toolkit.check_compliance({"standard": "enerphit"}, compliance_workbook.ctx)["data"]
        rows = {r["criterion"]: r for r in out["criteria"]}
        heating = rows["specific_heating_demand"]
        assert heating["limit"] == 25 and heating["limit_cell"] == "Verification!AX36"
        assert heating["verdict"] == "fail"
        assert out["component_method"] is None

    def test_enerphit_component_has_no_heating_criterion_and_lists_the_window_row(
            self, compliance_workbook):
        out = toolkit.check_compliance(
            {"standard": "enerphit_component"}, compliance_workbook.ctx)["data"]
        criteria_keys = {r["criterion"] for r in out["criteria"]}
        assert "specific_heating_demand" not in criteria_keys
        assert "peak_heating_load" not in criteria_keys

        component = {r["criterion"]: r for r in out["component_method"]}
        windows = component["windows_uw_installed_vertical"]
        assert windows["label"] == "Windows/Entrance doors (UW/D,installed)"
        # Rounded to PHPP's own digits for display (repair round finding #1):
        # 1.401 -> 1.4 at digits=2, never Python's own full float precision.
        assert windows["value"] == pytest.approx(1.4)
        assert windows["verdict"] == "fail"
        assert windows["limit_cell"] == "Verification!Z72"
        assert windows["limit_exactness"] == "exact"
        assert windows["limit_source"] == "workbook"

        # Refs are minted for the rows actually returned — the window row's value
        # cell must be citable, or "the window U-value" is a number without an id.
        refs = toolkit.check_compliance(
            {"standard": "enerphit_component"}, compliance_workbook.ctx)["evidence"]
        # `.get`: the evidence now also carries each row's margin, a computed ref
        # with no coordinate of its own (2026-09-30, limits and margins citable).
        assert any(r.get("coordinate") == "Verification!I72" for r in refs)

    def test_no_criterion_rows_are_dropped_not_printed_as_a_dash(self, compliance_workbook):
        """Repair round finding #1: 14 of the reference file's 18 EnerPHit
        component rows read "-" in every column on this file (no adjacent
        temperature zone, a broken SRI/g-value cell, ...) — printing all 18 to
        say fourteen are "-" is exactly what starved the window row itself off
        the payload. Dropped rows are named, never silently gone."""
        out = toolkit.check_compliance(
            {"standard": "enerphit_component"}, compliance_workbook.ctx)["data"]
        component_keys = {r["criterion"] for r in out["component_method"]}
        assert "envelope_to_zone_x" not in component_keys   # value is None here
        # PHPP's own legend on the block (Verification!E59 footnote 2): "Empty
        # field: data missing; '-': No requirement". A blank VALUE against a
        # numeric limit is data PHPP could not judge → `unknowns`, never
        # `no_criterion` (Lote C ruling: the two lists are disjoint).
        assert "envelope_to_zone_x" in out["unknowns"]
        assert "envelope_to_zone_x" not in out["no_criterion"]
        assert out["verdict"] != "pass"   # something was not judged
        assert "windows_uw_installed_vertical" in component_keys   # a real fail stays
        assert "windows_uw_installed_vertical" not in out["no_criterion"]

    def test_the_criteria_and_component_table_survive_the_model_payload(
            self, compliance_workbook):
        """The concrete failure test 7 measured (repair round finding #1): on the
        pre-fix payload, `enerphit_component` minted 50 refs / showed 40 at
        5,875 of the 6,000-char "cheap" cap, and `brain._fit` evicted
        `criteria`, `component_method`, `limits_note` AND `limits_source` —
        leaving the model a verdict word and nothing else, not even the
        provenance disclaimer that stops a workbook cell being cited as the
        origin of a BODYE criterion. Assert the fields actually SURVIVE
        `_tool_message`, never just that the message fits under the cap."""
        from app import brain
        for standard in ("file", "passive_house", "enerphit",
                         "enerphit_component", "bodye_low_energy_building"):
            out = toolkit.check_compliance({"standard": standard}, compliance_workbook.ctx)
            msg = brain._tool_message(out, out["evidence"], "check_compliance")
            assert len(msg) <= brain._payload_cap("check_compliance"), standard
            data = json.loads(msg)["data"]

            def _omitted(v):
                return isinstance(v, str) and v.startswith("[omitted")

            assert not _omitted(data.get("criteria")), (standard, "criteria")
            assert data["criteria"], (standard, "criteria is empty")
            assert not _omitted(data.get("limits_source")), (standard, "limits_source")
            if standard == "enerphit_component":
                assert not _omitted(data.get("component_method")), "component_method"
                assert data["component_method"], "component_method is empty"
                windows = {r["criterion"]: r for r in data["component_method"]}
                assert windows["windows_uw_installed_vertical"]["value"] == pytest.approx(1.4)

    def test_every_standards_rows_carry_limit_cell_exactness_and_source(
            self, compliance_workbook):
        """Repair round finding #4: `_check_compliance_file`'s rows carried
        neither `limit_cell` nor `limit_exactness`, and the standard-specific
        rows carried those two but no `limit_source` — so a caller reading
        `check_compliance(standard="file")` could not tell a workbook-read limit
        from a BODYE-constant fallback the SAME WAY it could for every other
        standard. All five now share the three fields, always."""
        for standard in ("file", "passive_house", "enerphit",
                         "enerphit_component", "bodye_low_energy_building"):
            out = toolkit.check_compliance(
                {"standard": standard}, compliance_workbook.ctx)["data"]
            rows = list(out["criteria"]) + list(out.get("component_method") or [])
            assert rows, standard
            for row in rows:
                assert "limit_cell" in row, (standard, row["criterion"])
                assert "limit_exactness" in row, (standard, row["criterion"])
                assert "limit_source" in row and row["limit_source"], (
                    standard, row["criterion"])

    def test_passive_house_and_leb_read_their_own_columns(self, compliance_workbook):
        ph = toolkit.check_compliance({"standard": "passive_house"}, compliance_workbook.ctx)["data"]
        ph_rows = {r["criterion"]: r for r in ph["criteria"]}
        assert ph_rows["airtightness_n50"]["limit"] == 0.6
        assert ph_rows["airtightness_n50"]["verdict"] == "pass"

        leb = toolkit.check_compliance(
            {"standard": "bodye_low_energy_building"}, compliance_workbook.ctx)["data"]
        leb_rows = {r["criterion"]: r for r in leb["criteria"]}
        assert leb_rows["per_demand"]["limit"] == 75
        assert leb_rows["per_demand"].get("per_class") is None

    def test_passive_house_group_passes_via_the_load_alternative(self, monkeypatch, tmp_path):
        """The concrete BODYE rule (Verification!AD36): heating demand fails on this
        file (80.99 > 15) but the group must still PASS if the load clears the
        10 W/m² alternative — never both columns judged independently."""
        path = tmp_path / "alt.xlsx"
        path.write_bytes(b"not really a workbook")
        values = _criteria_values()
        values["Verification!I37"] = 8.0
        nodes = {coord: {"value": v} for coord, v in values.items()}
        graph = FakeGraph(nodes)
        session = SimpleNamespace(graph=graph, knowledge=FakeKnowledge(), path=str(path))
        monkeypatch.setattr(toolkit, "_session", lambda args, ctx: session)
        monkeypatch.setattr(toolkit.phpp_bridge, "kpi_names", lambda: {})

        out = toolkit.check_compliance(
            {"standard": "passive_house"}, {"file_path": str(path)})["data"]
        assert out["groups"]["heating"] == "pass"

    def test_a_layout_that_does_not_match_refuses_constructively(self, monkeypatch, tmp_path):
        path = tmp_path / "odd.xlsx"
        path.write_bytes(b"not really a workbook")
        values = _criteria_values()
        del values["Verification!E59"]
        nodes = {coord: {"value": v} for coord, v in values.items()}
        graph = FakeGraph(nodes)
        session = SimpleNamespace(graph=graph, knowledge=FakeKnowledge(), path=str(path))
        monkeypatch.setattr(toolkit, "_session", lambda args, ctx: session)
        monkeypatch.setattr(toolkit.phpp_bridge, "kpi_names", lambda: {})

        out = toolkit.check_compliance({"standard": "enerphit"}, {"file_path": str(path)})
        assert out["error"] and "E59" in out["error"]
        assert "standard='file'" in out["guidance"]


# ── C1 repair round (2026-08-23): margins/binding, unknowns, the retrofit
# relabel gate, and the sweep verdicts label ─────────────────────────────────

def test_compliance_margin_direction_matches_the_comparator():
    """Repair round finding #1 (BLOCKING), pinned directly on the function
    whose branch was starved of `comparator` by the display-trim loop: a
    "<=" row's margin is limit-minus-value (positive with room to spare), a
    ">=" row's is value-minus-limit — never the other way round regardless
    of which key order a caller happens to build the row in."""
    passing_le = {"value": 119.42171659336289, "limit": 176, "comparator": "<="}
    m = toolkit._compliance_margin(passing_le)
    assert m == pytest.approx(176 - 119.42171659336289) and m > 0

    failing_le = {"value": 1.401, "limit": 0.8527, "comparator": "<="}
    m2 = toolkit._compliance_margin(failing_le)
    assert m2 == pytest.approx(0.8527 - 1.401) and m2 < 0

    passing_ge = {"value": 79.53, "limit": 75, "comparator": ">="}
    m3 = toolkit._compliance_margin(passing_ge)
    assert m3 == pytest.approx(79.53 - 75) and m3 > 0

    failing_ge = {"value": 60, "limit": 75, "comparator": ">="}
    m4 = toolkit._compliance_margin(failing_ge)
    assert m4 == pytest.approx(60 - 75) and m4 < 0


class TestBindingCriterionNamesAFailure:
    """Repair round (2026-08-23) BLOCKING finding #1: the display-trim loop in
    `_check_compliance_standard` popped `comparator` BEFORE `_compliance_margin`
    read it, so every "<=" row's margin was sign-inverted and `binding_criterion`
    (`min(margins)`) named the row FURTHEST from failing. Measured on the
    compliance fixture, standard="enerphit_component": pre-fix, binding named
    per_demand (119.42 vs a limit of 176 — a genuine PASS with margin to spare)
    over windows_uw_installed_vertical (1.4 vs 0.85) and
    envelope_to_exterior_air (0.22 vs 0.15), both genuine FAILs."""

    def test_binding_criterion_is_a_failing_row_on_every_standard_path(
            self, compliance_workbook):
        """Repair round finding #4 (row-shape parity, Tech-Lead ruling): the
        four non-"file" standards' rows now carry `status` — the SAME key
        the "file" path's rows use — alongside their own `verdict`, so a
        caller (this test included) never has to branch `standard == "file"`
        to know which key names a row's pass/fail. The forbidden branch this
        replaced (`key = "status" if standard == "file" else "verdict"`) was
        itself flagged as the symptom of the missing parity."""
        for standard in ("file", "passive_house", "enerphit",
                         "enerphit_component", "bodye_low_energy_building"):
            out = toolkit.check_compliance(
                {"standard": standard} if standard != "file" else {},
                compliance_workbook.ctx)["data"]
            rows = list(out["criteria"]) + list(out.get("component_method") or [])
            failing = [r for r in rows if r.get("status") == "fail"]
            binding = out["binding_criterion"]
            if failing:
                assert binding is not None, standard
                assert binding.get("status") == "fail", (standard, binding)
                assert binding["margin"] < 0, (standard, binding)
            elif binding is not None:
                # No failure anywhere: the tightest margin is still a real
                # positive number, never a fabricated zero.
                assert binding["margin"] > 0, (standard, binding)

    def test_enerphit_component_binding_is_a_real_failure_not_the_passing_per_demand(
            self, compliance_workbook):
        out = toolkit.check_compliance(
            {"standard": "enerphit_component"}, compliance_workbook.ctx)["data"]
        binding = out["binding_criterion"]
        assert binding["criterion"] != "per_demand", (
            "per_demand (119.42 <= 176) is a genuine PASS with 56+ kWh/(m²a) "
            "of margin — it must never be named the binding constraint over "
            "a real failure")
        assert binding["verdict"] == "fail"
        assert binding["criterion"] in (
            "windows_uw_installed_vertical", "envelope_to_exterior_air",
            "wall_interior_insulation_to_exterior_air")


class TestRowShapeParity:
    """Repair round finding #4 (BLOCKING, Tech-Lead ruling): the four
    non-"file" standards' rows must carry the SAME keys as the "file" path
    (`status`/`margin`/`coordinate`) IN ADDITION TO `limit_cell`/
    `limit_exactness`/`limit_source` — never force a caller to special-case
    `standard` to find a row's own verdict, value cell or margin. Measured,
    pre-fix, on this exact fixture: `standard="file"` rows carried
    ['coordinate', 'criterion', 'group', 'limit', 'limit_cell',
    'limit_exactness', 'limit_source', 'margin', 'status', 'unit', 'value'],
    the four others carried a DIFFERENT set with none of status/margin/
    coordinate at all."""

    _PARITY_KEYS = {"status", "margin", "coordinate",
                    "limit_cell", "limit_exactness", "limit_source"}

    def test_every_row_on_every_standard_carries_the_parity_keys(
            self, compliance_workbook):
        for standard in ("file", "passive_house", "enerphit",
                         "enerphit_component", "bodye_low_energy_building"):
            out = toolkit.check_compliance(
                {"standard": standard} if standard != "file" else {},
                compliance_workbook.ctx)["data"]
            rows = list(out["criteria"]) + list(out.get("component_method") or [])
            assert rows, standard
            for row in rows:
                assert self._PARITY_KEYS <= row.keys(), (standard, row)
                # `status` and `verdict` (when the row also carries the
                # richer, standard-native key) must never disagree — parity
                # is an ADDITIVE alias, not a second, independently-derived
                # verdict.
                if "verdict" in row:
                    # …in ONE vocabulary (Lote C ruling): the sheet's own "-"
                    # reads `no_criterion`, a None verdict reads `unknown`.
                    expected = toolkit._STATUS_WORDS.get(row["verdict"], row["verdict"])
                    assert row["status"] == expected, (standard, row)

    def test_binding_criterion_carries_the_parity_keys_too(
            self, compliance_workbook):
        for standard in ("file", "passive_house", "enerphit",
                         "enerphit_component", "bodye_low_energy_building"):
            out = toolkit.check_compliance(
                {"standard": standard} if standard != "file" else {},
                compliance_workbook.ctx)["data"]
            binding = out["binding_criterion"]
            if binding is not None:
                assert {"status", "margin", "coordinate"} <= binding.keys(), (
                    standard, binding)


def _unjudged_criteria_values() -> dict:
    """Every I-cell blank — PHPP measured nothing on this (synthetic) file.
    The bug's own trigger case (repair round finding #2): 'a workbook whose
    Verification I-cells are empty' must never read as a pass."""
    values = dict(_criteria_values())
    for row in (36, 37, 39, 40, 41, 43, 53, 55):
        values[f"Verification!I{row}"] = None
    for row in range(61, 79):
        values[f"Verification!I{row}"] = None
    return values


def _all_dash_criteria_values() -> dict:
    """`_criteria_values()` with EVERY standard's limit/alternative column,
    and the zone-indexed row-36/row-55 arrays, set to PHPP's own literal "-"
    ("no criterion applies") — never `None` (that is BLOCKING finding #2's
    trigger; this is the residual, different one: `criteria_standards.
    _verdict` returns the STRING "-" for a dash limit, not `None`, so
    `unknown` — which only catches `verdict is None` — stays empty while
    every row is still dropped as uninformative)."""
    values = dict(_criteria_values())
    for row_def in criteria_standards.CRITERIA_ROWS:
        for crit_col, alt_col in criteria_standards._STANDARD_COLUMNS.values():
            values[f"Verification!{crit_col}{row_def['row']}"] = "-"
            values[f"Verification!{alt_col}{row_def['row']}"] = "-"
    for col in criteria_standards._ZONE_ARRAY_ROW36_COLUMNS:
        values[f"Verification!{col}36"] = "-"
    for cols in criteria_standards._PER_CLASS_COLUMNS.values():
        for col in cols:
            values[f"Verification!{col}55"] = "-"
    for row_def in criteria_standards.COMPONENT_ROWS:
        values[f"Verification!Z{row_def['row']}"] = "-"
    return values


def test_dash_limits_are_incomplete_never_pass(monkeypatch, tmp_path):
    """Repair round non-blocking finding (residual "pass where nothing was
    measured", same guardrail class as BLOCKING finding #2): dashing every
    criterion's own limit columns used to return `{"verdict": "pass",
    "criteria": [], "unknowns": [], "groups": {}}` for every non-"file"
    standard — no row survived to be judged, `unknown` stayed empty (a "-"
    limit is not `None`), and the pass/fail line above read that combination
    as "pass"."""
    path = tmp_path / "alldash.xlsx"
    path.write_bytes(b"not really a workbook")
    values = _all_dash_criteria_values()
    nodes = {coord: {"value": v} for coord, v in values.items()}
    graph = FakeGraph(nodes)
    session = SimpleNamespace(graph=graph, knowledge=FakeKnowledge(), path=str(path))
    monkeypatch.setattr(toolkit, "_session", lambda args, ctx: session)
    monkeypatch.setattr(toolkit.phpp_bridge, "kpi_names", lambda: {})
    ctx = {"file_path": str(path)}

    for standard in ("passive_house", "enerphit", "enerphit_component",
                     "bodye_low_energy_building"):
        out = toolkit.check_compliance({"standard": standard}, ctx)["data"]
        assert out["verdict"] == "incomplete", (standard, out)
        assert not out["criteria"]
        assert not (out.get("component_method") or [])


def test_an_unjudged_workbook_is_incomplete_never_pass(monkeypatch, tmp_path):
    """Repair round (2026-08-23) BLOCKING finding #2: `unknown` was computed
    from the ALREADY-FILTERED rows, and `_filter_informative` drops a row
    whose verdict is None — so a workbook whose Verification I-cells are all
    empty returned `{"verdict": "pass", "criteria": [], "unknowns": []}` for
    every non-"file" standard: a PASS asserted where nothing was measured."""
    path = tmp_path / "unjudged.xlsx"
    path.write_bytes(b"not really a workbook")
    values = _unjudged_criteria_values()
    nodes = {coord: {"value": v} for coord, v in values.items()}
    graph = FakeGraph(nodes)
    session = SimpleNamespace(graph=graph, knowledge=FakeKnowledge(), path=str(path))
    monkeypatch.setattr(toolkit, "_session", lambda args, ctx: session)
    monkeypatch.setattr(toolkit.phpp_bridge, "kpi_names", lambda: {})
    ctx = {"file_path": str(path)}

    for standard in ("passive_house", "enerphit", "enerphit_component",
                     "bodye_low_energy_building"):
        out = toolkit.check_compliance({"standard": standard}, ctx)["data"]
        assert out["verdict"] == "incomplete", (standard, out["verdict"])
        assert out["unknowns"], (standard, "nothing was measured, so nothing "
                                 "should read as silently absent")
        assert not out["criteria"], (standard, "nothing informative to show")


# ── the retrofit relabel gate (item 3) ────────────────────────────────────────

class TestRetrofitRelabelGate:
    """`new_build_or_retrofit` writes Verification!T9 — a certification-pathway
    claim about the building, not a design change. The platform must never
    make it unprompted (CLAUDE.md's hard guardrails; the concrete mechanism
    is docs/phpp-graph.md: EnerPHit is only offered on
    a retrofit file)."""

    def test_evaluate_change_refuses_the_relabel_without_confirmation(self, workbook):
        out = toolkit.evaluate_change(
            {"changes": {"new_build_or_retrofit": "2-Retrofit"}}, workbook.ctx)
        assert out["error"] and "new_build_or_retrofit" in out["error"]
        assert "confirm_relabel" in out["guidance"]
        assert out["data"] is None

    def test_confirm_relabel_accepts_only_true_or_the_string_true(self):
        """Non-blocking finding (repair round): gating on bare truthiness let
        the STRING "false" — truthy in Python — sail past the guard. Only an
        actual `True` or a case-insensitive "true" string may unlock the
        relabel; every other JSON-representable value refuses."""
        assert toolkit._confirm_relabel({"confirm_relabel": True}) is True
        assert toolkit._confirm_relabel({"confirm_relabel": "true"}) is True
        assert toolkit._confirm_relabel({"confirm_relabel": "True"}) is True
        assert toolkit._confirm_relabel({"confirm_relabel": "TRUE"}) is True
        assert toolkit._confirm_relabel({"confirm_relabel": "false"}) is False
        assert toolkit._confirm_relabel({"confirm_relabel": False}) is False
        assert toolkit._confirm_relabel({"confirm_relabel": "yes"}) is False
        assert toolkit._confirm_relabel({"confirm_relabel": 1}) is False
        assert toolkit._confirm_relabel({}) is False

    def test_evaluate_change_refuses_the_relabel_when_confirm_is_the_string_false(
            self, workbook):
        """Reproduces the bypass exactly: `confirm_relabel: "false"` used to
        sail past `if not args.get("confirm_relabel")` (a non-empty string is
        truthy) and only failed later, deep inside the LibreOffice check."""
        out = toolkit.evaluate_change(
            {"changes": {"new_build_or_retrofit": "2-Retrofit"},
             "confirm_relabel": "false"}, workbook.ctx)
        assert out["error"] and "new_build_or_retrofit" in out["error"]
        assert "confirm_relabel" in out["guidance"]
        assert out["data"] is None

    def test_evaluate_change_confirmed_relabel_carries_the_loud_note(
            self, workbook, monkeypatch):
        monkeypatch.setattr(toolkit.phpp_bridge, "soffice_available", lambda: True)
        # The relabel gate is checked before the writable-lever catalogue —
        # `_writable_lever_set` returning None (unknown) is what a degraded
        # catalogue looks like, and it is not what this test is about.
        monkeypatch.setattr(toolkit, "_writable_lever_set", lambda session: None)
        monkeypatch.setattr(toolkit, "_component_preflight", lambda session, changes: [])
        monkeypatch.setattr(toolkit.phpp_graph_eval, "evaluate_design",
                            lambda path, changes, **kwargs: {
                                "recalc": {"status": "exact", "baseline_checked": 6},
                                "exact_outputs": {}, "baseline_outputs": {}, "deltas": {},
                                "applied": ["new_build_or_retrofit"], "not_writable": []})
        out = toolkit.evaluate_change(
            {"changes": {"new_build_or_retrofit": "2-Retrofit"},
             "confirm_relabel": True}, workbook.ctx)
        assert out["data"]["relabelled"] == toolkit.RELABELLED_NOTE

    def test_evaluate_change_without_the_lever_carries_no_relabel_note(
            self, workbook, monkeypatch):
        """No regression: a change-set that never touches the relabel lever
        neither refuses nor prints the note."""
        monkeypatch.setattr(toolkit.phpp_bridge, "soffice_available", lambda: True)
        monkeypatch.setattr(toolkit.phpp_graph_eval, "evaluate_design",
                            lambda path, changes, **kwargs: {
                                "recalc": {"status": "exact", "baseline_checked": 6},
                                "exact_outputs": {"specific_heating_demand": 13.9},
                                "baseline_outputs": {"specific_heating_demand": 15.2},
                                "deltas": {"specific_heating_demand": -1.3},
                                "applied": ["n50"], "not_writable": []})
        out = toolkit.evaluate_change({"changes": {"n50": 0.4}}, workbook.ctx)
        assert "relabelled" not in out["data"]

    def test_sweep_changes_refuses_a_variant_with_the_relabel_lever(self, workbook):
        out = toolkit.sweep_changes(
            {"variants": [{"n50": 0.4},
                          {"new_build_or_retrofit": "2-Retrofit"}]}, workbook.ctx)
        assert out["error"] and "new_build_or_retrofit" in out["error"]
        assert "confirm_relabel" in out["guidance"]
        assert out["data"] is None

    def test_sweep_changes_confirmed_relabel_notes_the_row_it_landed_on(
            self, workbook, monkeypatch):
        monkeypatch.setattr(toolkit.phpp_graph_eval, "evaluate_designs",
                            lambda path, variants, **kwargs: [
                                {"changes": {"n50": 0.4}, "applied": ["n50"],
                                 "not_writable": [], "recalc": {"status": "exact"},
                                 "deltas": {"specific_heating_demand": -1.3},
                                 "exact_outputs": {"specific_heating_demand": 13.9}},
                                {"changes": {"new_build_or_retrofit": "2-Retrofit"},
                                 "applied": ["new_build_or_retrofit"], "not_writable": [],
                                 "recalc": {"status": "exact"}, "deltas": {},
                                 "exact_outputs": {}},
                            ])
        out = toolkit.sweep_changes(
            {"variants": [{"n50": 0.4}, {"new_build_or_retrofit": "2-Retrofit"}],
             "confirm_relabel": True}, workbook.ctx)
        rows = out["data"]["results"]
        relabelled_rows = [r for r in rows if r.get("relabelled")]
        assert len(relabelled_rows) == 1
        assert relabelled_rows[0]["relabelled"] == toolkit.RELABELLED_NOTE
        n50_rows = [r for r in rows if r.get("changes") == {"n50": 0.4}]
        assert "relabelled" not in n50_rows[0]

    def test_enerphit_relabel_note_names_t9_and_the_confirm_flag(self):
        session = SimpleNamespace(graph=FakeGraph({
            "Verification!T9": {"value": "1-New building"}}))
        note = toolkit._enerphit_relabel_note(
            session, "21-EnerPHit (Component method)")
        assert note is not None
        assert "Verification!T9" in note and "1-New building" in note
        assert "new_build_or_retrofit" in note and "confirm_relabel" in note

    def test_enerphit_relabel_note_is_none_off_a_retrofit_file(self):
        session = SimpleNamespace(graph=FakeGraph({
            "Verification!T9": {"value": "2-Retrofit"}}))
        assert toolkit._enerphit_relabel_note(
            session, "21-EnerPHit (Component method)") is None

    def test_enerphit_relabel_note_is_none_for_a_non_enerphit_value(self):
        session = SimpleNamespace(graph=FakeGraph({
            "Verification!T9": {"value": "1-New building"}}))
        assert toolkit._enerphit_relabel_note(
            session, "30-BODYE Low Energy Building") is None

    def test_component_preflight_names_t9_and_the_lever_on_a_new_build_refusal(
            self, monkeypatch):
        """The generic membership refusal (`component_select.check_option`)
        only ever said the string was not one of the options — never WHY.
        `_component_preflight` now names T9's value, the blank options and
        the lever+confirm flag for this one concrete case."""
        session = SimpleNamespace(graph=FakeGraph({
            "Verification!T9": {"value": "1-New building"}}))
        monkeypatch.setattr(toolkit, "_component_cells",
                            lambda session, option_list: ["Verification!T11"])
        monkeypatch.setattr(toolkit, "_options_at",
                            lambda session, coord: {"kind": "categorical", "options": []})
        monkeypatch.setattr(toolkit.component_select, "check_option",
                            lambda options, value: {
                                "ok": False, "value": None, "placeholder": False,
                                "reason": (f"{value!r} is not one of the 3 options "
                                          f"validated at Data!A123:A127 (...)."),
                                "suggestions": ["10-Passive House", "40-Other"]})
        refused = toolkit._component_preflight(
            session, {"certification_standard": "21-EnerPHit (Component method)"})
        assert len(refused) == 1
        action = refused[0]["action"]
        assert "Verification!T9" in action and "1-New building" in action
        assert "new_build_or_retrofit" in action and "confirm_relabel" in action


# ── item 5: sweep_changes' verdict-ref label and _element_u_refs ranking ─────

def test_sweep_verdicts_ref_label_does_not_overclaim_full_detail(
        workbook, monkeypatch):
    """Repair round finding #5: the label said 'full detail in this row's own
    `verdicts`' regardless of whether that field survives the payload cap
    (measured: 1 full row + an omitted marker on a 3-variant sweep). The new
    label must point at what the ref's own `value` actually carries and name
    a call that is guaranteed to have the detail."""
    after = dict(_criteria_values())
    monkeypatch.setattr(toolkit.phpp_graph_eval, "evaluate_designs",
                        lambda path, variants, **kwargs: [
                            {"changes": {"n50": 0.4}, "applied": ["n50"],
                             "not_writable": [], "recalc": {"status": "exact"},
                             "deltas": {"specific_heating_demand": -1.3},
                             "exact_outputs": {"specific_heating_demand": 13.9},
                             "extra": {"after": after}},
                        ])
    out = toolkit.sweep_changes({"variants": [{"n50": 0.4}]}, workbook.ctx)
    computed = [r for r in out["evidence"] if r.get("kind") == "computed"
               and "certification verdicts" in (r.get("label") or "")]
    assert computed
    label = computed[0]["label"]
    assert "full detail in this row" not in label
    assert "per-standard" in label or "headline" in label
    assert "evaluate_change" in label


def test_element_u_refs_ranks_the_applied_role_first():
    """Repair round finding #5: plain dict order is `phpp_graph_eval`'s own
    role enumeration, not which lever the caller asked for — a caller's own
    budget slice must never cut the role an applied lever actually touched in
    favour of one nobody asked to change."""
    element_u = {
        "roof": {"cell": "U-values!R109", "after": 0.1366, "unit": "W/(m²K)",
                 "applied": []},
        "wall": {"cell": "U-values!R55", "after": 0.15, "unit": "W/(m²K)",
                 "applied": ["wall_u"]},
    }
    refs = toolkit._element_u_refs(element_u)
    assert refs[0].coordinate == "U-values!R55", (
        "the role whose OWN lever applied must sort first")


def test_element_u_refs_publish_before_and_after_fields():
    refs = toolkit._element_u_refs({
        "wall": {"cell": "U-values!R55", "before": 0.18, "after": 0.15,
                 "unit": "W/(m²K)", "applied": ["wall_u"]},
    })
    assert [(r.coordinate, r.value, r.field) for r in refs] == [
        ("U-values!R55", 0.18, "before"),
        ("U-values!R55", 0.15, "after"),
    ]


def test_write_refs_publish_journal_values_as_exact_cells():
    refs = toolkit._write_refs({
        "wall_insulation_thickness_mm": {
            "writes": [{"coordinate": "U-values!R55", "before": 350, "after": 341,
                        "unit": "mm"}],
        },
    })
    assert [(r.coordinate, r.value, r.unit, r.field) for r in refs] == [
        ("U-values!R55", 350, "mm", "before"),
        ("U-values!R55", 341, "mm", "after"),
    ]


def test_a_wall_u_change_publishes_its_thickness_cells_in_mm_never_as_a_u_value():
    """``wall_u`` is a U-value TARGET; what it writes is insulation thickness.
    Live on 2026-09-30 (agent eval v2, C1-de) the model wrote a correct
    "175 → 350 mm" and the only 350 in the ledger was Variants!G373 labelled
    349.665 W/(m²K) — the lever's unit on a different quantity. Cited, that is
    a ``unit_mismatch`` and the publication boundary withholds the answer.

    Built from the journal the production write path produces, on the in-memory
    PHPP U-values layout."""
    import dataclasses

    from app import brain
    from .test_phpp_graph_eval import _u_values_workbook

    wb = _u_values_workbook()
    writes: dict = {}
    applied, _nw = phpp_graph_eval._apply_changes(
        wb, wb, {"wall_u": 0.15}, None, writes_out=writes)
    assert applied == ["wall_u"]

    refs = toolkit._write_refs(writes)

    assert [(r.coordinate, r.field, r.unit) for r in refs] == [
        ("U-values!R34", "before", "mm"), ("U-values!R34", "after", "mm"),
        ("U-values!R55", "before", "mm"), ("U-values!R55", "after", "mm"),
    ]
    # The unit is not part of the content-derived id: correcting it moves no id.
    assert all(dataclasses.replace(r, unit="W/(m²K)").ref_id == r.ref_id for r in refs)
    after = next(r for r in refs if r.coordinate == "U-values!R34" and r.field == "after")
    ledger = [r.to_dict() for r in refs]
    assert brain._value_mismatches(
        f"insulation 175 → 224 mm [{after.ref_id}]", ledger) == []
    # …and a thickness quoted as a U-value is still caught.
    wrong = brain._value_mismatches(f"U 224 W/(m²K) [{after.ref_id}]", ledger)
    assert [m["reason"] for m in wrong] == ["unit_mismatch"]


def test_trace_impact_does_not_serve_the_raw_u_value_trap(workbook, monkeypatch):
    """find_levers was cured of wall_u=100 (a thickness cell, not a U-value);
    trace_impact still served it, and a real transcript shows the model warning
    the user about 'the wall_u=100 placeholder problem' across two turns."""
    traced = toolkit._traced_block(
        {"asked": "wall_u", "via": "lever"}, ["U-values!R55"], {"value": 100})
    assert "current_value" not in traced, "the raw thickness is back as a value"
    assert "TARGET U-value" in traced["takes"] and "NOT a λ" in traced["takes"]

    # A scalar lever keeps its honest value AND gains the takes hint.
    n50 = toolkit._traced_block(
        {"asked": "n50", "via": "lever"}, ["Ventilation!M23"], {"value": 0.6})
    assert n50["current_value"] == 0.6 and "n50" in n50["takes"]

    # A coordinate trace (no lever) is untouched.
    plain = toolkit._traced_block(
        {"asked": "Heating!O14", "via": "coordinate"}, ["Heating!O14"], {"value": 5.2})
    assert plain["current_value"] == 5.2 and "takes" not in plain


def test_sweep_delta_label_states_applied_not_requested():
    """The delta ref's label must name what was APPLIED and flag what was
    refused. Test 4 (2026-08-21): a variant asked {wall_u, roof_u, floor_u},
    only wall_u applied, and the requested-set label archived a wall-only
    -10.75 kWh/(m2a) as a three-lever package — two later turns then attributed
    the delta to insulation work that was never measured."""
    changes = {"wall_u": 0.022, "roof_u": 0.022, "floor_u": 0.022}

    label = toolkit._sweep_delta_label(changes, ["wall_u"])
    assert "wall_u=0.022" in label
    assert "roof_u=0.022" not in label.split("NOT applied")[0], \
        "a refused lever is being presented as measured"
    assert "NOT applied" in label and "roof_u" in label and "floor_u" in label

    # Fully-applied variant: clean label, no refusal clause.
    full = toolkit._sweep_delta_label(changes, list(changes))
    assert "NOT applied" not in full and "floor_u=0.022" in full


# ── test 5 (2026-08-21): what a broken recalculation can say, and what a
# catalogue listing must carry ────────────────────────────────────────────────

def test_breakage_diagnosis_names_sheets_and_the_culprit_slot():
    rc = {"status": "broken_by_change", "broken_kpis": ["specific_heating_demand_kwh_m2"],
          "unreadable_cells": {"count": 5581, "by_sheet": {"Summer": 5016, "Areas": 245},
                               "first_by_sheet": {"Summer": ["Summer!C5"], "Areas": ["Areas!AC35"]}},
          "slot_diagnosis": {"lever": "window_frame_component",
                             "targets": ["Variants!G605", "Variants!G614"],
                             "breaking": ["Variants!G614"],
                             "per_slot": {"Variants!G605": {"status": "exact", "current": "T&T",
                                                            "deltas": {"specific_heating_demand_kwh_m2": -18.7571}},
                                          "Variants!G614": {"status": "broken", "current": "F",
                                                            "broken_kpis": ["x"],
                                                            "unreadable_cells": {"count": 9}}}}}
    d = toolkit._breakage_diagnosis(rc)
    assert d["unreadable_cells"]["by_sheet"]["Summer"] == 5016
    assert d["slot_diagnosis"]["breaking"] == ["Variants!G614"]
    assert d["slot_diagnosis"]["per_slot"]["Variants!G605"]["deltas"]["specific_heating_demand_kwh_m2"] == -18.757
    assert "unreadable_cells" not in d["slot_diagnosis"]["per_slot"]["Variants!G614"], "cell lists are not for the model"
    g = toolkit._breakage_guidance(rc)
    assert "Summer (5016 cells)" in g and "different component" in g
    # every slot broken → the component itself is incompatible
    rc2 = dict(rc, slot_diagnosis={"targets": ["a", "b"], "breaking": ["a", "b"], "per_slot": {}})
    assert "incompatible" in toolkit._breakage_guidance(rc2)


def test_broken_compound_change_exposes_isolation_recovery_plan(
        compliance_workbook, monkeypatch):
    monkeypatch.setattr(toolkit.phpp_bridge, "soffice_available", lambda: True)
    monkeypatch.setattr(toolkit, "_writable_lever_set",
                        lambda session: {"n50", "wall_u"})
    monkeypatch.setattr(toolkit.phpp_graph_eval, "evaluate_design", lambda *args, **kwargs: {
        "applied": ["n50", "wall_u"],
        "recalc": {"status": "broken_by_change", "reason": "KPIs unreadable",
                   "broken_kpis": ["specific_heating_demand_kwh_m2"],
                   "unreadable_cells": {"count": 2, "by_sheet": {"Summer": 2}}},
    })
    out = toolkit.evaluate_change(
        {"changes": {"n50": 0.4, "wall_u": 0.15}}, compliance_workbook.ctx)
    assert out["error"]
    assert out["recovery_plan"]["strategy"] == "isolate_changes"
    assert [item["changes"] for item in out["recovery_plan"]["next_changes"]] == [
        {"n50": 0.4}, {"wall_u": 0.15}]


def test_rank_by_u_orders_the_catalogue_numbers_best_first():
    """Names alone made the model choose frames by reputation (test 5). The
    ranking is read from the workbook's own catalogue, best U first, and for
    glazing carries g alongside Ug."""
    key, ranked = toolkit._rank_by_u({
        "52ud-PH-RAHMEN: gute therm. Qualität": {"uf": 0.72, "uf_sides": 4},
        "01ud-Flora - Wood Alu IV78 T&T": {"uf": 0.95},
        "1885wi02-smartwin arctic": {"uf": 0.58},
    })
    assert key == "uf" and [r["value"] for r in ranked][:2] == \
        ["1885wi02-smartwin arctic", "52ud-PH-RAHMEN: gute therm. Qualität"]
    key, ranked = toolkit._rank_by_u({"0412gl03-Guardian": {"ug": 0.6, "g": 0.62},
                                      "01ud-Flora": {"ug": 0.7, "g": 0.5}})
    assert key == "ug" and ranked[0] == {"value": "0412gl03-Guardian", "ug": 0.6, "g": 0.62}
    assert toolkit._rank_by_u({"x": {"width_mm": 140}}) == (None, [])
    # a catalogue pseudo-entry ("11ud-No skylight", Uf 0.0001) must never win
    key, ranked = toolkit._rank_by_u({"11ud-No skylight": {"uf": 0.0001},
                                      "52ud-PH-RAHMEN": {"uf": 0.72}})
    assert [r["value"] for r in ranked] == ["52ud-PH-RAHMEN"]


@pytest.mark.slow
def test_list_component_options_on_the_real_workbook_carries_u_values_and_relabels_slots():
    """Against the reference workbook: frames carry Uf, glazing Ug and g, the
    ranked entries are legal catalogue strings, and the other slots' refs no
    longer read as alternative options."""
    wb = REAL_WORKBOOK
    if not wb.exists():
        pytest.skip("PHPP AKTUELL workbook not present")
    ctx = {"file_path": str(wb)}
    out = toolkit.list_component_options({"lever": "window_frame_component", "limit": 40}, ctx)
    data = out["data"]
    assert data, f"tool failed: {out.get('error')}"
    assert data["ranked_by_u"], "no ranked_by_u for the frame catalogue"
    best = data["ranked_by_u"][0]
    assert "uf" in best and 0.3 < best["uf"] < 2.0
    assert best["value"] in data["options"], "ranked entries must be legal option strings"
    labels = [r.get("label") or "" for r in out["evidence"]]
    assert not any("would be written into" in l for l in labels)
    assert any("NOT an alternative option" in l for l in labels)
    gl = toolkit.list_component_options({"lever": "glazing_component", "limit": 40}, ctx)["data"]
    assert gl["ranked_by_u"] and "ug" in gl["ranked_by_u"][0] and "g" in gl["ranked_by_u"][0]
    # ventilation units rank by heat-recovery efficiency, highest first — test 6
    # read "only dormant placeholders" off the first 12 names of this list.
    vu = toolkit.list_component_options({"lever": "ventilation_unit_component", "limit": 60}, ctx)["data"]
    assert vu["ranked_by_u"] and vu["ranked_by_u"][0]["hr_efficiency"] >= 0.9
    assert not vu["ranked_by_u"][0]["value"].endswith("ud-Default")
    # the insulation levers point at the insulation layer's own cell — not at a
    # 1 mm membrane or the 2 mm PVC finish that happens to come first (test 7)
    session = toolkit._session({}, ctx)
    rows = {r["lever"]: r for r in toolkit.phpp_graph_eval.writable_levers(session, limit=0)
            if r.get("role") in ("roof", "floor")}
    assert rows["roof_insulation_thickness_mm"]["coordinate"] == "Variants!G377"
    assert rows["roof_insulation_thickness_mm"]["value"] == 100
    assert rows["floor_insulation_thickness_mm"]["coordinate"] == "Variants!G371"
    assert rows["floor_insulation_thickness_mm"]["value"] == 120
    assert rows["roof_insulation_lambda"]["coordinate"] == "Variants!G376"


@pytest.mark.slow
def test_evaluate_change_on_the_real_workbook_carries_enerphit_verdicts_and_element_u():
    """Test 7, conversation 787d964f7cff, turn 3's package, run for real: quadruple
    glazing + Enersign frame + roof/wall/floor insulation thickness. Pins the
    concrete numbers the B2b unit brief asked for — heating drops to ~25.5
    kWh/(m²a); the EnerPHit ENERGY-DEMAND limit for zone 3 is 25, read from the
    zone-indexed table (Verification!AX36), never the masked AO36; the component
    method's window row (I72, "Windows/Entrance doors (UW/D,installed)") carries
    the design's own installed Uw; element_u.roof/wall/floor carry real numbers
    or an honest note — never a solver output restated as measured (test 7's
    original defect, one layer down from where A3/B2a fixed it).
    """
    wb = REAL_WORKBOOK
    if not wb.exists():
        pytest.skip("PHPP AKTUELL workbook not present")
    if not toolkit.phpp_bridge.soffice_available():
        pytest.skip("LibreOffice not available")
    ctx = {"file_path": str(wb)}

    changes = {"glazing_component": "95ud-Quadruple low-E glazing 12mm Krypton",
              "window_frame_component": "09ud-Enersign",
              "roof_insulation_thickness_mm": 360,
              "wall_insulation_thickness_mm": 300,
              "floor_insulation_thickness_mm": 250}
    out = toolkit.evaluate_change({"changes": changes}, ctx)
    data = out["data"]
    assert data, f"tool failed: {out.get('error')}"
    assert data["applied"], f"nothing applied: {data.get('not_writable')}"

    # exact_outputs keys are phpp_graph_eval's own KPI names (unit-suffixed),
    # distinct from phpp_bridge.kpi_names()'s — verdicts below use the LATTER
    # (criteria_standards.CRITERIA_ROWS' keys), which is why the two blocks below
    # read "specific_heating_demand_kwh_m2" and "specific_heating_demand" respectively.
    heating_after = data["exact_outputs"].get("specific_heating_demand_kwh_m2")
    assert heating_after == pytest.approx(25.5, abs=0.3)

    verdicts = data["verdicts"]
    assert verdicts.get("recognised") is not False, verdicts.get("reason")
    enerphit_heating = next(r for r in verdicts["enerphit"]["criteria"]
                            if r["criterion"] == "specific_heating_demand")
    assert enerphit_heating["limit"] == 25          # zone 3, AV36:BB36 — never AO36's mask

    component_rows = {r["criterion"]: r for r in verdicts["enerphit_component"]["component"]}
    windows = component_rows["windows_uw_installed_vertical"]
    assert isinstance(windows["value"], (int, float))
    # the label PHPP itself carries for this row (I72) — checked against the
    # module the compact payload's `criterion` key resolves to, not re-typed.
    label = next(r["label"] for r in criteria_standards.COMPONENT_ROWS
                if r["key"] == "windows_uw_installed_vertical")
    assert label == "Windows/Entrance doors (UW/D,installed)"
    # the component method applies no heating-demand criterion (module docstring)
    assert "specific_heating_demand" not in {r["criterion"] for r in
                                             verdicts["enerphit_component"]["criteria"]}

    element_u = data["element_u"]
    for role in ("roof", "wall", "floor"):
        row = element_u.get(role)
        assert row, f"element_u missing {role!r}"
        # A3's RULE 1: a single-assembly role (roof, floor here) carries `cell`;
        # a multi-assembly role (wall = EW-1 + EW-2 on this file) carries no
        # single `cell` but a real area-weighted `after` plus `mean_basis` and
        # the per-assembly `cells` it was computed from — never a mean this
        # module invented itself. Either shape, or an honest `note`, is a pass.
        has_number = row.get("after") is not None
        assert has_number or row.get("note"), f"{role}: neither a number nor a note"
        if has_number and row.get("cell") is None:
            assert row.get("mean_basis") and row.get("cells"), (
                f"{role}: an after-value with no single cell must carry mean_basis/cells")


# ── test 6 (2026-08-21): honest insulation levers, after-values, ranked families ──

def test_lever_takes_names_the_three_insulation_routes():
    assert "TARGET U-value" in toolkit._LEVER_TAKES["u_value"]
    assert "λ" in toolkit._LEVER_TAKES["insulation_lambda"]
    assert "mm" in toolkit._LEVER_TAKES["insulation_thickness"]
    assert "1.5 m" in toolkit._LEVER_TAKES["u_value"], "the live mistake must be named"


def test_rank_by_family_ranks_ventilation_units_highest_efficiency_first():
    key, ranked = toolkit._rank_by_u({
        "1234vu01-Unit A": {"hr_efficiency": 0.86, "electric_w_per_m3h": 0.31},
        "1235vu01-Unit B": {"hr_efficiency": 0.92, "electric_w_per_m3h": 0.45},
        "99ud-placeholder": {"hr_efficiency": 0.0},
    })
    assert key == "hr_efficiency"
    assert [r["value"] for r in ranked] == ["1235vu01-Unit B", "1234vu01-Unit A"]
    assert ranked[0]["electric_w_per_m3h"] == 0.45


def test_sweep_rows_carry_after_values_and_write_details(workbook, monkeypatch):
    """'How would my design look' must be a tool number: each row carries the
    recalculated KPI values (`after`) and what each lever physically wrote."""
    monkeypatch.setattr(toolkit.phpp_bridge, "soffice_available", lambda: True)
    rows = [{
        "changes": {"roof_insulation_thickness_mm": 250}, "applied": ["roof_insulation_thickness_mm"],
        "not_writable": [], "recalc": {"status": "exact"},
        "exact_outputs": {"specific_heating_demand_kwh_m2": 71.5}, "baseline_outputs": {"specific_heating_demand_kwh_m2": 81.0},
        "deltas": {"specific_heating_demand_kwh_m2": -9.5},
        "writes": {"roof_insulation_thickness_mm": {"detail": "Roof TBC: Insulation roof 100 → 250 mm at Variants!G377 (λ 0.039 W/(mK) unchanged)"}},
        "source": "x",
    }]
    monkeypatch.setattr(toolkit.phpp_graph_eval, "evaluate_designs", lambda path, variants, **kwargs: rows)
    out = toolkit.sweep_changes({"variants": [{"roof_insulation_thickness_mm": 250}]}, workbook.ctx)
    row = out["data"]["results"][0]
    assert row["after"] == {"specific_heating_demand_kwh_m2": 71.5}
    assert "Variants!G377" in row["write_details"]["roof_insulation_thickness_mm"]
    # …and the after-value is CITABLE: test 7 had `after` in the payload and
    # still wrote "I only have its deltas" — an uncited number is not a number
    # the model may state.
    after = [r for r in out["evidence"] if "after variant 1" in (r.get("label") or "")]
    assert after and after[0]["value"] == 71.5 and after[0].get("lane") == "exact_recalc"
    assert "roof_insulation_thickness_mm=250" in after[0]["label"]
    assert "after" in out["data"]["note"] and "never by adding a delta" in out["data"]["note"]
    lever = [r for r in out["evidence"] if (r.get("label") or "").startswith("roof_insulation_thickness_mm set to 250")]
    # The applied lever stays a citable ref, but the number-rich write detail (with
    # its own cell, Variants!G377, and the 100 -> 250 mm figures) is kept OUT of the
    # CITABLE label: it is a quotable number that is NOT this ref's scalar, and a
    # model citing it against this ref would mismatch its own value. "What was
    # written" is preserved in `write_details` (asserted above), not the label.
    assert lever, "the applied lever must still be a citable ref"
    assert "Variants!G377" not in lever[0]["label"], (
        "the number-rich write detail must not ride in the citable lever label")


def test_sweep_passes_criteria_coords_through_extra_coords(workbook, monkeypatch):
    monkeypatch.setattr(toolkit.phpp_bridge, "soffice_available", lambda: True)
    seen = {}

    def spy(path, variants, **kwargs):
        seen["extra_coords"] = kwargs.get("extra_coords")
        return []

    monkeypatch.setattr(toolkit.phpp_graph_eval, "evaluate_designs", spy)
    toolkit.sweep_changes({"variants": [{"n50": 0.4}]}, workbook.ctx)

    assert seen["extra_coords"] == criteria_standards.required_coords()


def test_sweep_rows_carry_verdicts_and_element_u_from_the_variants_own_copy(
        workbook, monkeypatch):
    """Same B2b contract as evaluate_change's, one row per variant: verdicts come
    from THIS variant's own recalculated criteria cells, and element_u is
    forwarded verbatim (A3's RULE 1/RULE 2)."""
    monkeypatch.setattr(toolkit.phpp_bridge, "soffice_available", lambda: True)
    after = _enerphit_after_package()
    rows = [{
        "changes": {"roof_insulation_thickness_mm": 360},
        "applied": ["roof_insulation_thickness_mm"], "not_writable": [],
        "recalc": {"status": "exact"},
        "exact_outputs": {"specific_heating_demand_kwh_m2": 25.5},
        "baseline_outputs": {"specific_heating_demand_kwh_m2": 80.99},
        "deltas": {"specific_heating_demand_kwh_m2": -55.49},
        "writes": {"roof_insulation_thickness_mm": {"detail": "Roof TBC: 100 → 360 mm"}},
        "extra": {"before": {}, "after": after, "before_source": "the recalculated baseline"},
        "element_u": {"roof": {"cell": "U-values!R109", "before": 0.2877, "after": 0.1366,
                              "unit": "W/(m²K)", "levers": ["roof_insulation_thickness_mm"],
                              "applied": ["roof_insulation_thickness_mm"], "assemblies": [],
                              "before_source": "the recalculated baseline"}},
        "source": "x",
    }]
    monkeypatch.setattr(toolkit.phpp_graph_eval, "evaluate_designs",
                        lambda path, variants, **kwargs: rows)

    out = toolkit.sweep_changes(
        {"variants": [{"roof_insulation_thickness_mm": 360}]}, workbook.ctx)
    row = out["data"]["results"][0]

    assert "_verdict_rows" not in row       # the transient carrier never reaches the payload
    enerphit_heating = next(r for r in row["verdicts"]["enerphit"]["criteria"]
                            if r["criterion"] == "specific_heating_demand")
    assert enerphit_heating["limit"] == 25    # zone-array fix, not the masked AO36
    assert row["element_u"]["roof"]["after"] == 0.1366

    refs = out["evidence"]
    assert any(r["kind"] == "computed" and "certification verdicts" in (r.get("label") or "")
              for r in refs)
    assert any((r.get("label") or "").startswith("roof U-value after variant 1") for r in refs)


def test_stacked_sweep_keeps_every_variants_after_values_citable(workbook, monkeypatch):
    """Repair round finding #2 (REGRESSION): 3 variants x 5 levers, each with its
    own verdicts + element_u. BEFORE this unit's fix: variant 1's own verdict
    rows alone minted 68 refs — `brain._tool_message` shows `refs[
    :MAX_REFS_TO_MODEL]` (40) BEFORE any per-ref shrinking, so variant 1 ate the
    model's entire ref budget and variant 2/3's `after` refs went from 5/5/5 to
    5/0/0. This is the exact case `sweep_payload_probe2.py` was written to probe
    (test 7, 2026-08-21, iteration 3) — pinned here with real toolkit output,
    not a hand-built refs list."""
    monkeypatch.setattr(toolkit.phpp_bridge, "soffice_available", lambda: True)
    changes = {"glazing_component": "95ud-Quadruple low-E glazing 12mm Krypton",
              "window_frame_component": "09ud-Enersign",
              "roof_insulation_thickness_mm": 500, "wall_insulation_thickness_mm": 400,
              "floor_insulation_thickness_mm": 250}
    levers = list(changes)

    def _variant_row(n: int) -> dict:
        after = _enerphit_after_package()
        after["Verification!I36"] = 25.5 + n   # a distinct number per variant
        heat = 25.5 + n
        return {
            "changes": changes, "applied": levers, "not_writable": [],
            "recalc": {"status": "exact"},
            "exact_outputs": {"specific_heating_demand_kwh_m2": heat,
                              "heating_load_w_m2": 14.0 + n, "per_demand_kwh_m2a": 46.0 + n,
                              "overheating_frequency_pct": 1.6 + n},
            "baseline_outputs": {"specific_heating_demand_kwh_m2": 80.99},
            "deltas": {"specific_heating_demand_kwh_m2": heat - 80.99,
                      "heating_load_w_m2": -17.0, "per_demand_kwh_m2a": -72.0,
                      "overheating_frequency_pct": 1.3},
            "writes": {k: {"detail": f"{k}: 4 cell(s) set — detail text about the sheet"}
                      for k in levers},
            "extra": {"before": {}, "after": after,
                     "before_source": "the recalculated baseline"},
            "element_u": {
                "roof": {"cell": "U-values!R109", "before": 0.2877, "after": 0.14 - n / 100,
                        "unit": "W/(m²K)", "levers": ["roof_insulation_thickness_mm"],
                        "applied": ["roof_insulation_thickness_mm"], "assemblies": [],
                        "before_source": "the recalculated baseline"},
                "wall": {"cell": "U-values!R88", "before": 0.31, "after": 0.15 - n / 100,
                        "unit": "W/(m²K)", "levers": ["wall_insulation_thickness_mm"],
                        "applied": ["wall_insulation_thickness_mm"], "assemblies": [],
                        "before_source": "the recalculated baseline"},
                "floor": {"cell": "U-values!R70", "before": 0.28, "after": 0.14 - n / 100,
                         "unit": "W/(m²K)", "levers": ["floor_insulation_thickness_mm"],
                         "applied": ["floor_insulation_thickness_mm"], "assemblies": [],
                         "before_source": "the recalculated baseline"}},
        }

    rows = [_variant_row(n) for n in range(3)]
    monkeypatch.setattr(toolkit.phpp_graph_eval, "evaluate_designs",
                        lambda path, variants, **kwargs: rows)

    out = toolkit.sweep_changes({"variants": [dict(changes)] * 3}, workbook.ctx)
    assert len(out["data"]["results"]) == 3
    # The per-variant ref budget (`per_variant_ref_budget`) keeps the total at
    # or just under `settings.BRAIN_MAX_REFS` (40) by design — the fix for this
    # regression is exactly that every variant's core+verdict refs now FIT the
    # model's own cap instead of variant 1 alone blowing through it.
    assert 30 <= len(out["evidence"]) <= 40, len(out["evidence"])
    deltas = [r for r in out["evidence"] if r.get("method") == "phpp_sweep_delta_scalar"]
    assert len(deltas) == 3
    assert all(r["unit"] == "kWh/(m2a)" for r in deltas)
    assert evidence.unresolved_computed_inputs(out["evidence"]) == []

    from app import brain
    msg = brain._tool_message(out, out["evidence"], "sweep_changes")
    assert len(msg) <= brain._payload_cap("sweep_changes")
    payload = json.loads(msg)
    refs_shown = payload["citable_evidence"]

    def _labels_for(n: int, needle: str) -> list:
        return [r for r in refs_shown
               if f"after variant {n}" in (r.get("label") or "") and needle in (r.get("label") or "")]

    # The regression's own measurement: variant 1 had 5, variants 2/3 had 0.
    # Every variant must keep AT LEAST its own KPI-after refs citable.
    for n in (1, 2, 3):
        after_refs = [r for r in refs_shown
                     if (r.get("label") or "").startswith(tuple(
                         f"{k} after variant {n}" for k in (
                             "specific_heating_demand_kwh_m2", "heating_load_w_m2",
                             "per_demand_kwh_m2a", "overheating_frequency_pct")))]
        assert after_refs, f"variant {n} lost every KPI-after ref"

    # And every variant gets ITS OWN certification-verdicts computed ref — the
    # regression measured "zero ... for any variant". `_compact_ref` (brain.py)
    # does not carry `kind` in the fitted shape the model sees, so this reads
    # the (possibly abbreviated) label — "certification verdicts after variant
    # N" is stable across every `REF_LABEL_STEPS` abbreviation floor because
    # it is FRONT-loaded, per `_compact_ref`'s own head…tail rule.
    verdict_labels = [r.get("label") or "" for r in refs_shown]
    for n in (1, 2, 3):
        assert any(f"certification verdicts after variant {n}" in lbl
                  for lbl in verdict_labels), f"variant {n} lost its verdicts ref"

    data = payload["data"]
    assert isinstance(data.get("results"), list) and len(data["results"]) >= 1


def test_a_change_brief_abbreviates_values_and_never_a_lever_name():
    """Test 7 (2026-08-21), iteration 3: a stacked sweep of 3 variants × 5 levers
    put this brief in 18 ref labels. At the old 90-char hard cut each label named
    two of the five levers and truncated the second one mid-word, and those 33
    refs serialised to 7,044 chars — over the model's whole tool-payload budget on
    their own, so `results` was dropped and the ids arrived with no numbers.

    A lever name is what the model passes back into the next write, so it is never
    shortened; a 41-character catalogue name is prose and is.
    """
    brief = toolkit._changes_brief({
        "glazing_component": "95ud-Quadruple low-E glazing 12mm Krypton",
        "window_frame_component": "09ud-Enersign",
        "roof_insulation_thickness_mm": 500,
        "wall_insulation_thickness_mm": 400,
        "floor_insulation_thickness_mm": 250})

    assert len(brief) <= 120
    assert "glazing_component=95ud-Quadruple…Krypton" in brief
    assert brief.endswith("+2 more"), "whole entries are dropped, never cut mid-name"
    # Every lever name that appears is intact — a truncated one names nothing.
    for entry in brief.replace(" +2 more", "").split(", "):
        assert entry.split("=", 1)[0] in {
            "glazing_component", "window_frame_component",
            "roof_insulation_thickness_mm", "wall_insulation_thickness_mm",
            "floor_insulation_thickness_mm"}
    # A short change-set is untouched: the abbreviation must not cost readability
    # where there was no problem.
    assert toolkit._changes_brief({"n50": 0.4}) == "n50=0.4"
    assert toolkit._changes_brief({}) == ""
    # The 120 binds every entry after the first. Keys come from model-supplied
    # JSON, so one can be longer than the whole budget — it is kept WHOLE and the
    # brief overruns, because a cut lever name is a name that does not exist.
    # `brain._fit_refs` is what bounds the label it ends up in.
    long_key = "x" * 200
    over = toolkit._changes_brief({long_key: 1, "n50": 0.4})
    assert over.startswith(f"{long_key}=1") and over.endswith("+1 more")


# ── Lote C rulings (2026-08-23) ───────────────────────────────────────────────

def test_file_path_status_uses_phpp_rounding_rule_like_the_standard_paths(compliance_workbook, monkeypatch):
    """Same KPI, same limit, same `status` key → same verdict on every path.
    The file path judged `value <= cap` raw; now it uses criteria_standards.judge."""
    from app import toolkit
    graph, ctx = compliance_workbook.graph, compliance_workbook.ctx
    monkeypatch.setitem(graph.nodes["Verification!I36"], "value", 30.4)
    monkeypatch.setitem(graph.nodes["Verification!K36"], "value", 30)
    res = toolkit.check_compliance({"standard": "file"}, ctx)
    row = next(r for r in res["data"]["criteria"] if r["criterion"] == "specific_heating_demand")
    assert row["status"] == "pass" and row["margin"] == 0.0 and row["value"] == 30.4


def test_standard_paths_share_the_status_vocabulary_and_keep_lists_disjoint(compliance_workbook):
    from app import toolkit
    ctx = compliance_workbook.ctx
    for standard in ("passive_house", "enerphit", "enerphit_component", "bodye_low_energy_building"):
        res = toolkit.check_compliance({"standard": standard}, ctx)
        data = res["data"]
        rows = list(data["criteria"]) + list(data.get("component_method") or [])
        for r in rows:
            assert r["status"] in ("pass", "fail", "unknown", "no_criterion"), (standard, r)
        listed = [k for k in (data.get("no_criterion") or []) if not k.startswith("+")]
        assert not set(listed) & set(data["unknowns"]), (standard, listed, data["unknowns"])
