"""A carried limit margin is shown beside the value and the limit it came from.

THE DEFECT, MEASURED (J-01, 2026-09-30)
---------------------------------------
``brain._ref_tier`` put every ``computed`` ref in tier 0, the tier meant for a
recalculation's deltas. ``check_compliance`` mints a ``computed`` margin per judged
row and an excess beside it on every failing row (``toolkit._margin_refs``);
``read_file`` does the same per KPI. So after read_file, check_compliance(file) and
check_compliance(passive_house) every one of the 20 lines of the next turn's carry
notice was a margin — "per_demand passive_house margin (limit minus value) = -59.0"
with neither the 60 nor the 119 it came from, no value, no limit, no BODYE constant —
and the closing brief ranks the same way and read the same. On the reference file's
six KPI cells that carry is 51 refs (23 computed) with read_file labelled by KPI key,
as ``tests/test_compliance_limit_refs.py`` builds it, and 61 refs (23 computed) with
the production ``KPI_MAP`` labels; adding check_compliance(enerphit_component) makes
74 and 84 (33 computed). It is test 7's shape, a delta with nothing to change FROM,
and it undid test 7's own fix: after evaluate_change, the same two compliance checks
took every line behind the after-values, so the next turn saw none of the six
deltas and verdicts the recalculation produced.

THE CONTRACT THESE TESTS PIN
----------------------------
* a limit margin ranks with the figures it rests on (tier 2), after them and ahead
  of refs with no value — so at any cap, a brief that shows a margin shows both of
  its inputs, while both are carried;
* at the measured sizes, the carry and the closing brief restate values and limits
  where they printed bare margins, and the closing brief reaches a BODYE constant with
  its provenance. The carry does not: its newest-first tie-break fills tier 2 with
  the newest call's workbook figures (a known residual, left to its own decision);
* every computed ref a recalculation mints keeps tier 0, and after evaluate_change
  all of its product still leads a carry that ends with compliance checks;
* where there is room a margin still arrives, and this turn's tool payloads are
  byte-identical to the old ranking's at the default caps.

Every ref comes from a real producer: read_file and check_compliance over the
reference file's criteria cells, evaluate_change with only LibreOffice
(``phpp_graph_eval.evaluate_design``) stubbed, and search_knowledge with only the
index stubbed. The carry is built by ``remember_refs``, so the order the tie-break
sees is production's. The tests of the ranking go red against the reverted tier
rule; each guard names the mutation that turns it red.
"""
from __future__ import annotations

import collections

import pytest

from app import brain, toolkit

from .test_carried_ref_limit_provenance import BODYE, _lines
from .test_compliance_limit_refs import _run, workbook  # noqa: F401 — the producer's harness
from .test_criteria_standards import _base_values as _criteria_values
from .test_tool_specs_knowledge import _rag_rows


def _rank_before(ref: dict) -> tuple[int, int]:
    """``brain._ref_rank`` before this change, frozen: every ``computed`` ref tier 0."""
    if ref.get("kind") == "computed":
        return (0, 1)
    exact = ref.get("lane") == "exact_recalc"
    if exact and " after " in str(ref.get("label") or ""):
        return (0, 0)
    if exact:
        return (1, 0)
    return (2, 0) if ref.get("value") not in (None, "") else (3, 0)


def _stub_kpi_labels(monkeypatch):
    """read_file labelled by KPI key — ``test_compliance_limit_refs``'s own read_file
    case, and the setup the J-01 measurement ran on."""
    monkeypatch.setattr(toolkit.phpp_bridge, "kpi_criteria", lambda: {
        key: {"label": key, "limit": spec["limit"], "unit": spec["unit"], "compare": "<="}
        for key, spec in toolkit._PH_CRITERIA.items()})


def _carry(*batches: list[dict]) -> dict[str, dict]:
    """What the next turn is handed: one ``remember_refs`` per tool call, in order."""
    cid = "carry-margin-rank"
    brain.forget_conversation(cid)
    try:
        for batch in batches:
            brain.remember_refs(cid, batch)
        return brain.carried_refs(cid)
    finally:
        brain.forget_conversation(cid)


def _turn_ledger(*batches: list[dict]) -> dict[str, dict]:
    """A turn's own ledger, as the round loop fills it: a ref keeps its first place."""
    ledger: dict[str, dict] = {}
    for batch in batches:
        for ref in batch:
            ledger.setdefault(ref["ref_id"], ref)
    return ledger


def _margins(refs: dict[str, dict]) -> list[dict]:
    return [r for r in refs.values() if r.get("method") in brain.LIMIT_MARGIN_METHODS]


def _orphans(shown: set[str], refs: dict[str, dict]) -> list[str]:
    """Margins on show whose value or limit is not."""
    return [r["label"] for r in _margins(refs)
            if r["ref_id"] in shown and not set(r["inputs"]) <= shown]


@pytest.fixture
def outs(workbook, monkeypatch):
    """Each producer's result once, over the reference file's criteria cells."""
    monkeypatch.setattr(toolkit.phpp_brain, "query", lambda s, q, **k: {})
    results = {"read_file:production": toolkit.read_file({}, workbook.ctx)}
    _stub_kpi_labels(monkeypatch)
    results["read_file:key"] = toolkit.read_file({}, workbook.ctx)
    for std in ("file", "passive_house", "enerphit", "enerphit_component",
                "bodye_low_energy_building"):
        results[std] = _run(workbook, std)[0]
    for name, out in results.items():
        assert not out.get("error") and out["evidence"], name
    return results


#: The recalculated copy's KPIs, as `phpp_graph_eval.evaluate_design` hands them back.
_AFTER = {"specific_heating_demand_kwh_m2": 20.99, "heating_load_w_m2": 14.32,
          "per_demand_kwh_m2a": 46.55, "per_primary_kwh_m2a": 96.68,
          "overheating_frequency_pct": 1.66}
_BEFORE = {"specific_heating_demand_kwh_m2": 80.99, "heating_load_w_m2": 31.49,
           "per_demand_kwh_m2a": 119.42, "per_primary_kwh_m2a": 180.0,
           "overheating_frequency_pct": 0.27}


@pytest.fixture
def recalc(workbook, monkeypatch):
    """evaluate_change({"n50": 0.4}) with LibreOffice stubbed at its one boundary,
    and the lever catalogue unknown (``None``) — the fake graph holds no n50 cell."""
    after_cells = dict(_criteria_values(), **{"Verification!I36": 20.99})
    monkeypatch.setattr(toolkit.phpp_bridge, "soffice_available", lambda: True)
    monkeypatch.setattr(toolkit, "_writable_lever_set", lambda session: None)
    monkeypatch.setattr(toolkit.phpp_graph_eval, "evaluate_design", lambda path, changes, **kw: {
        "recalc": {"status": "exact", "baseline_checked": 6},
        "exact_outputs": _AFTER, "baseline_outputs": _BEFORE,
        "deltas": {k: round(_AFTER[k] - _BEFORE[k], 2) for k in _AFTER},
        "applied": list(changes), "not_writable": [],
        "extra": {"before": {}, "after": after_cells,
                  "before_source": "the recalculated baseline"}})
    out = toolkit.evaluate_change({"changes": {"n50": 0.4}}, workbook.ctx)
    assert not out.get("error") and out["evidence"], out.get("data")
    return out


def _calls(outs, labels: str, *standards: str) -> list[list[dict]]:
    return [outs[f"read_file:{labels}"]["evidence"], *(outs[s]["evidence"] for s in standards)]


MEASURED = [
    # (read_file labels, compliance standards after it, carried refs, of them computed)
    ("key", ("file", "passive_house"), 51, 23),
    ("key", ("file", "passive_house", "enerphit_component"), 74, 33),
    ("production", ("file", "passive_house"), 61, 23),
    ("production", ("file", "passive_house", "enerphit_component"), 84, 33),
]
_IDS = [f"{labels}-{len(stds) + 1}calls" for labels, stds, _, _ in MEASURED]


# ── the measured case ────────────────────────────────────────────────────────

@pytest.mark.parametrize("labels,standards,size,computed", MEASURED, ids=_IDS)
def test_the_carry_restates_values_and_limits_where_it_printed_bare_margins(
        outs, labels, standards, size, computed):
    carried = _carry(*_calls(outs, labels, *standards))
    assert (len(carried), sum(r["kind"] == "computed" for r in carried.values())) == \
        (size, computed), "the producers no longer mint the measured carry"
    shown = set(_lines(brain._carry_notice(carried)))
    assert len(shown) == brain.CARRY_BRIEF_REFS
    assert _orphans(shown, carried) == [], "a margin reached the next turn without its inputs"
    # More values and limits are carried than there are lines, so every line is one.
    figures = {i for i, r in carried.items() if r["kind"] != "computed"}
    assert len(figures) > brain.CARRY_BRIEF_REFS
    assert shown <= figures, collections.Counter(
        carried[i].get("method") or carried[i]["kind"] for i in shown)


def test_the_margin_the_measurement_quoted_now_has_its_value_and_limit(outs):
    """"per_demand passive_house margin = -59.0" reached the next turn alone. Its
    119 and its 60 come first now; the margin itself waits for room."""
    carried = _carry(*_calls(outs, "key", "file", "passive_house"))
    row = {r["criterion"]: r for r in outs["passive_house"]["data"]["criteria"]}["per_demand"]
    ids = row["ref_ids"]
    assert (carried[ids["value"]]["value"], carried[ids["limit"]]["value"]) == (119.0, 60)
    shown = set(_lines(brain._carry_notice(carried)))
    assert {ids["value"], ids["limit"]} <= shown


@pytest.mark.parametrize("labels", ["key", "production"])
def test_the_closing_brief_restates_figures_and_reaches_a_bodye_constant(outs, labels):
    """One turn that ran read_file and both compliance checks. The closing brief keeps
    its oldest-first tie-break, so read_file's and the file path's limits lead, and
    their BODYE constants arrive with their provenance — the old ranking showed none.
    Measured here: all four in both label sets. Pinned: at least one, because which
    constants fit is the tie-break's business, not this ranking's."""
    ledger = _turn_ledger(*_calls(outs, labels, "file", "passive_house"))
    lines = _lines(brain._brief(ledger, brain._FailureLog()))
    assert len(lines) == brain.MAX_BRIEF_REFS
    assert _orphans(set(lines), ledger) == []
    assert all(ledger[i]["kind"] != "computed" for i in lines)
    constants = [r["ref_id"] for r in ledger.values() if r.get("limit_source") == "bodye_constant"]
    assert any(BODYE in lines.get(rid, "") for rid in constants), lines


@pytest.mark.parametrize("labels,standards,size,computed", MEASURED, ids=_IDS)
def test_at_any_cap_a_margin_is_shown_only_beside_both_of_its_inputs(
        outs, monkeypatch, labels, standards, size, computed):
    """The property the tier ordering buys, checked at every cap either brief could
    have rather than only at today's 20."""
    carried = _carry(*_calls(outs, labels, *standards))
    ledger = _turn_ledger(*_calls(outs, labels, *standards))
    for cap in range(1, len(carried) + 1):
        monkeypatch.setattr(brain, "CARRY_BRIEF_REFS", cap)
        shown = set(_lines(brain._carry_notice(carried)))
        assert _orphans(shown, carried) == [], f"carry notice, cap {cap}"
        closing = {r["ref_id"] for r in brain._important_refs(list(ledger.values()), cap)}
        assert _orphans(closing, ledger) == [], f"closing brief, cap {cap}"


def test_a_margin_outranks_a_ref_with_no_value(outs, monkeypatch):
    """Tier 2, not tier 3. search_knowledge after check_compliance(file): the corpus
    passages are the newest refs and carry no value, so a margin demoted past tier 2
    would lose its line to them. Red when LIMIT_MARGIN_METHODS rank tier 3."""
    monkeypatch.setattr(toolkit.rag, "available", lambda: True)
    monkeypatch.setattr(toolkit.rag, "search", lambda q, k=6, source=None: _rag_rows())
    passages = toolkit.search_knowledge({"query": "PER limit for Passive House"}, {})["evidence"]
    assert passages and all(brain._ref_tier(r) == 3 for r in passages)
    carried = _carry(outs["file"]["evidence"], passages)
    assert len(carried) > brain.CARRY_BRIEF_REFS
    shown = set(_lines(brain._carry_notice(carried)))
    assert {r["ref_id"] for r in _margins(carried)} <= shown
    assert not shown & {r["ref_id"] for r in passages}


# ── test 7's guarantee, with a compliance check in the same carry ───────────

def test_a_compliance_check_after_a_recalculation_no_longer_displaces_its_deltas(
        outs, recalc):
    """evaluate_change, then check_compliance under the file's standard and Passive
    House. The recalculation's after-values, deltas and verdicts are the turn's
    product: all of them lead the carry, and no margin takes a delta's line. The old
    ranking showed the after-values and 0 of the 6 computed refs."""
    product = {r["ref_id"] for r in recalc["evidence"] if brain._ref_tier(r) == 0}
    deltas = {r["ref_id"] for r in recalc["evidence"] if r["kind"] == "computed"}
    assert deltas and deltas < product and len(product) < brain.CARRY_BRIEF_REFS
    carried = _carry(recalc["evidence"], outs["file"]["evidence"],
                     outs["passive_house"]["evidence"])
    shown = set(_lines(brain._carry_notice(carried)))
    assert product <= shown, "the recalculation's product lost a line to a compliance margin"
    assert not shown & {r["ref_id"] for r in _margins(carried)}


def test_every_margin_the_producers_mint_ranks_below_what_it_was_computed_from(outs):
    """Read from the producers, not from a list: a margin-like family added to
    read_file or check_compliance without joining ``LIMIT_MARGIN_METHODS`` takes
    tier 0 again, and fails here."""
    for name, out in outs.items():
        refs = {r["ref_id"]: r for r in out["evidence"]}
        derived = [r for r in refs.values() if r["kind"] == "computed"]
        assert derived, name
        for ref in derived:
            for rid in ref["inputs"]:
                assert brain._ref_rank(ref) > brain._ref_rank(refs[rid]), (name, ref["label"])
    assert brain.SIGNED_BY_WORD_METHODS <= brain.LIMIT_MARGIN_METHODS


def test_every_computed_ref_a_recalculation_mints_keeps_tier_0(recalc):
    """Red when the demotion reaches past the limit margins — every computed ref
    tier 2, say — and takes a recalculation's deltas and verdicts with it."""
    derived = [r for r in recalc["evidence"] if r["kind"] == "computed"]
    assert {r["method"] for r in derived} >= {"phpp_recalc_delta_scalar",
                                              "phpp_certification_verdicts"}
    assert all(brain._ref_rank(r) == (0, 1) for r in derived)


# ── and nothing else moves ──────────────────────────────────────────────────

def test_where_there_is_room_the_margins_still_arrive(outs):
    """check_compliance(file) alone is 20 refs, so every one fits under ANY ranking:
    this guards against a filter, not an order. Red when ``_carry_notice`` drops
    limit margins outright — the over-correction the demotion is not."""
    carried = _carry(outs["file"]["evidence"])
    assert len(carried) == brain.CARRY_BRIEF_REFS and _margins(carried)
    assert set(_lines(brain._carry_notice(carried))) == set(carried)


def test_this_turns_tool_payloads_are_unchanged(outs, monkeypatch):
    """`_fit_refs` sheds labels by the same ranking. At the default caps no producer
    here reaches that step, so the model's view of this turn's read_file and
    check_compliance payloads is byte-identical to the old ranking's, at the tool's
    own cap and at the general one. Measured headroom: the first to reach it is
    check_compliance(enerphit_component) at the general cap, at a `REF_BLOCK_SHARE`
    of 0.50 against production's 0.65; at 0.50 this test goes red."""
    def payloads():
        tool = {n: n.split(":")[0] if n.startswith("read_file") else "check_compliance"
                for n in outs}
        return ([brain._tool_message(o, o["evidence"], tool[n]) for n, o in outs.items()],
                [brain._tool_message(o, o["evidence"]) for o in outs.values()])
    now = payloads()
    monkeypatch.setattr(brain, "_ref_rank", _rank_before)
    assert payloads() == now
