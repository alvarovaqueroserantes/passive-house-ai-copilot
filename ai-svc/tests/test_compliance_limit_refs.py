"""Every compliance row's LIMIT is a citable ref, and says where it came from.

THE DEFECT, MEASURED LIVE (agent eval v2, k=3, 2026-09-30, PR #195's record)
---------------------------------------------------------------------------
Compliance rows C2/C5/C7 ended in ``answer_source='integrity_fallback'``: the
answer was withheld because ``citation_value_mismatches`` > 0. Every detail had
one shape: the model cited a LIMIT figure against a ref that is not a limit.

    75.0  against 'Primary Energy Renewable (PER)'  (value 119.42)
    1.0   against 'Pressurization Airtightness (n50) margin ...' (value 0.4)
    75.0  against 'per_demand (limit)'  (value 60.0 — the Passive House table,
          not the 75 this file itself applies)

``check_compliance(standard="file")`` minted a ref for each KPI VALUE and none
for its limit. The limit — read from the workbook's own criteria cell, or the
``toolkit._PH_CRITERIA`` constant where the file states none — lived only in the
payload, so there was no correct id to cite and the ±2 % check withheld the whole
answer. The standard paths minted limit refs but with no unit and with a label
that did not name the standard, and no path minted its margin.

THE CONTRACT THESE TESTS PIN
----------------------------
* a workbook criteria cell is a CELL ref at ``limit_cell`` — value, unit,
  ``limit_source="workbook"``;
* a BODYE constant is a RECORD ref, never a cell: ``limit_source="bodye_constant"``,
  ``limit_exactness="not_from_workbook"``, and no coordinate to be mistaken for
  one of the file's;
* every judged row's margin is a computed ref over exactly those two inputs;
* every row names its refs, so the render can put the id beside the figure it
  backs (the live failures cited the RIGHT tool's WRONG id).
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app import brain, evidence, toolkit
from app.tool_specs import compliance as compliance_spec

from .test_derivation import FakeGraph, FakeKnowledge
from .test_criteria_standards import _base_values as _criteria_values


KPI_NAMES = {
    "Verification!I36": "specific_heating_demand",
    "Verification!I37": "peak_heating_load",
    "Verification!I39": "cooling_demand",
    "Verification!I43": "airtightness_n50",
    "Verification!I40": "overheating_frequency",
    "Verification!I55": "per_demand",
}

STANDARDS = ("passive_house", "enerphit", "enerphit_component", "bodye_low_energy_building")


@pytest.fixture
def workbook(monkeypatch, tmp_path):
    """The reference file's own criteria tables (fixtures/enerphit-cells.json,
    zone 3, selector '30-BODYE Low Energy Building'): column K reads 30 / 1 / 75
    and the heating-load limit cell is empty, so the ``file`` path has three
    workbook limits AND two BODYE-constant fallbacks — both shapes in one file."""
    path = tmp_path / "reference.xlsx"
    path.write_bytes(b"not really a workbook")
    nodes = {coord: {"value": v} for coord, v in _criteria_values().items()}
    session = SimpleNamespace(graph=FakeGraph(nodes), knowledge=FakeKnowledge(),
                              path=str(path))
    monkeypatch.setattr(toolkit, "_session", lambda args, ctx: session)
    monkeypatch.setattr(toolkit.phpp_bridge, "kpi_names", lambda: dict(KPI_NAMES))
    return SimpleNamespace(ctx={"file_path": str(path)}, nodes=nodes)


def _run(workbook, standard="file"):
    out = toolkit.check_compliance({"standard": standard}, workbook.ctx)
    assert not out.get("error"), out
    refs = {r["ref_id"]: r for r in out["evidence"]}
    rows = list(out["data"]["criteria"]) + list(out["data"].get("component_method") or [])
    return out, rows, refs


# ── the file path: the limit the workbook itself applies ─────────────────────

def test_a_workbook_limit_is_a_cell_ref_at_its_own_criteria_cell(workbook):
    _, rows, refs = _run(workbook)
    by_key = {r["criterion"]: r for r in rows}
    row = by_key["per_demand"]
    assert row["limit_source"] == "workbook" and row["limit"] == 75.0
    limit = refs[row["ref_ids"]["limit"]]
    assert limit["kind"] == "cell"
    assert limit["coordinate"] == row["limit_cell"] == "Verification!K55"
    assert limit["value"] == 75.0
    assert limit["unit"] == row["unit"], "a limit ref with no unit cannot be unit-checked"
    assert limit["limit_source"] == "workbook"
    assert limit["limit_exactness"] == "exact"
    # The agent evaluation's C7 reads the ledger for exactly this phrase.
    assert "workbook limit" in limit["label"]


def test_a_bodye_constant_is_a_record_ref_never_a_workbook_cell(workbook):
    """The flattening CLAUDE.md forbids, at the ref level: a platform constant
    minted as a cell would be published with a workbook's authority."""
    _, rows, refs = _run(workbook)
    row = {r["criterion"]: r for r in rows}["peak_heating_load"]
    assert row["limit_source"] == "bodye_constant" and row["limit_cell"] is None
    limit = refs[row["ref_ids"]["limit"]]
    assert limit["kind"] == "record", "a BODYE constant was minted as a workbook cell"
    assert "coordinate" not in limit
    assert limit["lane"] == "reference_data"
    assert limit["value"] == toolkit._PH_CRITERIA["peak_heating_load"]["limit"]
    assert limit["unit"] == row["unit"]
    assert limit["limit_source"] == "bodye_constant"
    assert limit["limit_exactness"] == "not_from_workbook"
    # The agent evaluation's C5 reads the ledger for exactly this phrase.
    assert "not from workbook" in limit["label"]


def test_every_file_row_with_a_limit_names_a_limit_ref_whose_value_is_that_limit(workbook):
    _, rows, refs = _run(workbook)
    assert len(rows) == len(KPI_NAMES)
    for row in rows:
        limit = refs[row["ref_ids"]["limit"]]
        assert limit["value"] == row["limit"], row["criterion"]
        assert limit["limit_source"] == row["limit_source"], row["criterion"]
        assert limit["limit_exactness"] == row["limit_exactness"], row["criterion"]


def test_a_judged_row_publishes_its_margin_over_exactly_its_limit_and_value(workbook):
    _, rows, refs = _run(workbook)
    judged = [r for r in rows if r["margin"] is not None]
    assert judged, "the fixture must have judged rows"
    for row in judged:
        ids = row["ref_ids"]
        margin = refs[ids["margin"]]
        assert margin["kind"] == "computed"
        assert margin["value"] == row["margin"], row["criterion"]
        assert margin["inputs"] == [ids["limit"], ids["value"]], row["criterion"]
        assert margin["unit"] == row["unit"]
    # An unjudged row has no margin to publish, and must not invent one.
    unjudged = [r for r in rows if r["margin"] is None]
    assert unjudged and all("margin" not in r["ref_ids"] for r in unjudged)


@pytest.mark.parametrize("standard", ("file",) + STANDARDS)
def test_a_failing_row_also_publishes_how_far_past_the_limit_it_is(workbook, standard):
    """read_file's shape (``kpi_value_above_limit``): "exceeds the limit by 59"
    states a magnitude, and a signed margin alone leaves that number unbacked."""
    _, rows, refs = _run(workbook, standard)
    failing = [r for r in rows if r["margin"] is not None and r["margin"] < 0]
    assert failing, standard
    for row in failing:
        ids = row["ref_ids"]
        assert row["beyond_limit"] == -row["margin"] > 0
        beyond = refs[ids["beyond_limit"]]
        assert beyond["kind"] == "computed" and beyond["value"] == row["beyond_limit"]
        assert set(beyond["inputs"]) == {ids["limit"], ids["value"]}
        assert standard in beyond["label"]
    for row in rows:
        if row["margin"] is None or row["margin"] >= 0:
            assert "beyond_limit" not in row
            assert "beyond_limit" not in (row.get("ref_ids") or {})


def test_the_value_ref_keeps_its_identity(workbook):
    """Additive: the value refs this path always minted keep their ids."""
    _, rows, refs = _run(workbook)
    row = {r["criterion"]: r for r in rows}["per_demand"]
    value = refs[row["ref_ids"]["value"]]
    assert value["coordinate"] == "Verification!I55"
    assert value["label"] == "per_demand"


# ── the standard paths ──────────────────────────────────────────────────────

@pytest.mark.parametrize("standard", STANDARDS)
def test_a_standard_limit_ref_carries_unit_provenance_and_names_its_standard(
        workbook, standard):
    _, rows, refs = _run(workbook, standard)
    checked = 0
    for row in rows:
        ids = row.get("ref_ids") or {}
        if "limit" not in ids:
            continue
        limit = refs[ids["limit"]]
        assert limit["coordinate"] == row["limit_cell"]
        assert limit["limit_source"] == "workbook"
        assert limit["limit_exactness"] == row["limit_exactness"]
        assert limit.get("unit") == row.get("unit")
        assert standard in limit["label"], (
            "C2-de cited the Passive House table's 60 as if it were this file's 75: "
            "a limit label that does not name its standard invites that")
        checked += 1
    assert checked


def test_two_standards_never_share_a_margin_id_for_one_criterion(workbook):
    """A computed ref's id is not seeded by its inputs, so two margins of one
    criterion against two different limits would collide on the label alone —
    and a ledger keyed by id would keep one number under both."""
    seen: dict[str, float] = {}
    for standard in ("file",) + STANDARDS:
        _, rows, refs = _run(workbook, standard)
        for row in rows:
            rid = (row.get("ref_ids") or {}).get("margin")
            if rid is None:
                continue
            assert rid not in seen or seen[rid] == refs[rid]["value"], (
                f"margin id {rid} reused for a different number under {standard}")
            seen[rid] = refs[rid]["value"]
    assert len(seen) >= 8


def test_every_computed_input_resolves_in_the_published_evidence(workbook):
    """The procedure `test_invariants_computed_ref`'s registry asks for: run the
    producer, hand its published evidence to the reporting door, expect nothing.
    A margin naming an input the result did not publish would be refused at
    admission and leave the answer a `[?]`."""
    for standard in ("file",) + STANDARDS:
        out, _, refs = _run(workbook, standard)
        assert any(r["kind"] == "computed" for r in refs.values()), standard
        assert evidence.unresolved_computed_inputs(out["evidence"]) == [], standard


def test_the_ref_cap_never_publishes_a_margin_without_its_inputs(workbook):
    """At a cap too small for every row, the margin unit is dropped whole — a
    signed margin whose magnitude twin was cut would be half a unit."""
    _, rows, _ = _run(workbook, "enerphit_component")
    for cap in range(1, 30):
        refs = toolkit._compliance_refs(
            workbook.nodes, [dict(r, ref_ids={}) for r in rows],
            standard="enerphit_component",
            comparators={r["criterion"]: "<=" for r in rows}, cap=cap)
        assert len(refs) <= cap
        rows_out = [ref.to_dict() for ref in refs]
        assert evidence.unresolved_computed_inputs(rows_out) == [], cap


def _synthetic_rows(n: int, failing: int) -> list[dict]:
    """``n`` component-shaped rows with their own cells, the first ``failing`` of
    them failing — a table bigger than the reference file's, which the ref cap
    has to ration."""
    rows = []
    for i in range(n):
        fail = i < failing
        rows.append({"criterion": f"component_{i}", "value_cell": f"Verification!I{100 + i}",
                     "limit_cell": f"Verification!Z{100 + i}", "value": 1.4 if fail else 0.1,
                     "limit": 0.85, "verdict": "fail" if fail else "pass",
                     "margin": -0.55 if fail else 0.75, "unit": "W/(m²K)",
                     "limit_exactness": "exact"})
    return rows


def test_margins_never_cost_a_row_the_value_and_limit_refs_it_had_before():
    """The review of #197 measured it: margins minted beside each row's cells
    spent the cap on early rows' margins, and on a 20-row table the rows with a
    citable value fell from 15 (dev) to 8. Values and limits go first, for every
    row the cap can hold; margins take what is left."""
    rows = _synthetic_rows(20, failing=6)
    refs = toolkit._compliance_refs({}, rows, standard="enerphit_component",
                                    comparators={r["criterion"]: "<=" for r in rows})
    cap = toolkit._COMPLIANCE_REF_CAP
    assert len(refs) <= cap
    with_value = [r for r in rows if "value" in (r.get("ref_ids") or {})]
    assert len(with_value) == cap // 2 == 15, "dev's coverage: two cell refs per row"
    assert all("limit" in r["ref_ids"] for r in with_value)
    # Failing rows are the ones kept first, exactly as before.
    assert all("value" in rows[i]["ref_ids"] for i in range(6))
    assert not [r for r in refs if r.kind == "computed"], "no budget was left for margins"

    # A table the cap can hold whole keeps every margin unit, failing rows first.
    rows = _synthetic_rows(10, failing=4)
    refs = toolkit._compliance_refs({}, rows, standard="enerphit_component",
                                    comparators={r["criterion"]: "<=" for r in rows})
    assert len(refs) == cap
    assert all({"value", "limit"} <= set(r["ref_ids"]) for r in rows)
    assert all({"margin", "beyond_limit"} <= set(rows[i]["ref_ids"]) for i in range(4))
    assert evidence.unresolved_computed_inputs([r.to_dict() for r in refs]) == []


def test_every_row_ref_id_resolves_in_the_same_result(workbook):
    for standard in ("file",) + STANDARDS:
        out, rows, refs = _run(workbook, standard)
        for row in rows:
            # Every row of the reference tables fits under the ref cap, so every
            # row must name at least its value and limit — never vacuously true.
            assert {"value", "limit"} <= set(row.get("ref_ids") or {}), (
                standard, row["criterion"])
            for kind, rid in row["ref_ids"].items():
                assert rid in refs, (standard, row["criterion"], kind)
        binding = out["data"]["binding_criterion"]
        for rid in (binding or {}).get("ref_ids", {}).values():
            assert rid in refs, (standard, "binding")


# ── the render puts the id beside the figure it backs ───────────────────────

def test_the_render_prints_each_figures_ref_beside_it(workbook):
    for standard in ("file", "passive_house"):
        out, rows, refs = _run(workbook, standard)
        args = {"standard": standard}
        text = compliance_spec._render_check_compliance(args, out["data"])
        printed = 0
        for row in rows:
            ids = row.get("ref_ids") or {}
            for kind in ("value", "limit", "margin", "beyond_limit", "alt_limit"):
                if kind in ids:
                    assert f"[{ids[kind]}]" in text, (standard, row["criterion"], kind)
                    printed += 1
        assert printed >= 3 * len(rows) - 2, (standard, printed)


def test_the_render_still_fits_the_tools_cap_beside_its_refs(workbook):
    for standard in ("file",) + STANDARDS:
        args = {"standard": standard}
        out = toolkit.check_compliance(args, workbook.ctx)
        message = brain._tool_message(out, out["evidence"], "check_compliance", args)
        assert len(message) <= brain._payload_cap("check_compliance"), standard


# ── the live failure, replayed against the value check ──────────────────────

def _ledger(*outs):
    return [ref for out in outs for ref in out["evidence"]]


def test_the_live_c7_sentence_now_has_a_correct_ref_to_cite(workbook):
    """C7 attempt 3: "75.0" cited against the PER VALUE ref. With the limit ref
    in the ledger the right citation passes and the wrong one still fails."""
    out, rows, refs = _run(workbook)
    row = {r["criterion"]: r for r in rows}["per_demand"]
    ids = row["ref_ids"]
    ledger = _ledger(out)
    right = (f"PER demand is 119.42 kWh/(m²a) [{ids['value']}] against this workbook's "
             f"limit of 75 kWh/(m²a) [{ids['limit']}].")
    assert brain._value_mismatches(right, ledger) == []
    wrong = f"The limit is 75 kWh/(m²a) [{ids['value']}]."
    assert len(brain._value_mismatches(wrong, ledger)) == 1, (
        "citing a limit against its value ref must still be caught")


def test_the_live_c2_margin_sentences_are_backed(workbook):
    """C2 attempt 1 published -66 / -21 / -59 with no ledger entry (the Passive
    House margins), and attempt 3 cited -59.42 against read_file's margin to a
    DIFFERENT limit. Both shapes now have a ref of their own."""
    out, rows, _ = _run(workbook, "passive_house")
    row = {r["criterion"]: r for r in rows}["per_demand"]
    ids = row["ref_ids"]
    ledger = _ledger(out)
    signed = f"Against Passive House the PER margin is -59.42 kWh/(m²a) [{ids['margin']}]."
    magnitude = (f"PER exceeds the Passive House limit by 59 kWh/(m²a) "
                 f"[{ids['beyond_limit']}].")
    assert brain._value_mismatches(signed, ledger) == []
    assert brain._value_mismatches(magnitude, ledger) == []


def test_the_live_c5_sentence_cites_the_bodye_constant_with_its_unit(workbook):
    out, rows, _ = _run(workbook)
    row = {r["criterion"]: r for r in rows}["peak_heating_load"]
    ids = row["ref_ids"]
    text = (f"The heating load is 31.49 W/m² [{ids['value']}]; the 10 W/m² "
            f"[{ids['limit']}] limit is a Passive House constant, not from this workbook.")
    assert brain._value_mismatches(text, _ledger(out)) == []


# ── what the model is shown beside each id ──────────────────────────────────

def test_the_model_sees_which_limit_is_a_bodye_constant(workbook):
    """`citable_evidence` is where the model picks an id. A BODYE constant and a
    workbook limit must not look alike there; an exact workbook limit already reads
    as the file's (`workbook_cached`), so only the qualifying words are spent."""
    _, rows, refs = _run(workbook)
    by_key = {r["criterion"]: r for r in rows}
    constant = brain._compact_ref(refs[by_key["peak_heating_load"]["ref_ids"]["limit"]])
    assert constant["limit_source"] == "bodye_constant"
    assert constant["limit_exactness"] == "not_from_workbook"
    exact = brain._compact_ref(refs[by_key["per_demand"]["ref_ids"]["limit"]])
    assert "limit_source" not in exact and "limit_exactness" not in exact
    qualified = brain._compact_ref(dict(refs[by_key["per_demand"]["ref_ids"]["limit"]],
                                        limit_exactness="selector_dependent"))
    assert qualified["limit_source"] == "workbook"
    assert qualified["limit_exactness"] == "selector_dependent"


# ── read_file's limit refs carry the same provenance ────────────────────────

def test_read_file_limit_refs_carry_limit_source_and_exactness(workbook, monkeypatch):
    monkeypatch.setattr(toolkit.phpp_brain, "query", lambda s, q, **k: {})
    monkeypatch.setattr(toolkit.phpp_bridge, "kpi_criteria", lambda: {
        key: {"label": key, "limit": spec["limit"], "unit": spec["unit"], "compare": "<="}
        for key, spec in toolkit._PH_CRITERIA.items()})
    out = toolkit.read_file({}, workbook.ctx)
    limits = [r for r in out["evidence"] if r.get("limit_source")]
    assert {r["limit_source"] for r in limits} == {"workbook", "bodye_constant"}
    for ref in limits:
        if ref["limit_source"] == "workbook":
            assert ref["kind"] == "cell" and ref["limit_exactness"] == "exact"
        else:
            assert ref["kind"] == "record" and ref["limit_exactness"] == "not_from_workbook"
