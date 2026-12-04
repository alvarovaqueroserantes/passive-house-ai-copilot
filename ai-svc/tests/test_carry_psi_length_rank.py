"""A carried ψ·length product is shown beside the ψ and the length it came from.

THE DEFECT, MEASURED (J-01, 2026-09-30)
---------------------------------------
``psi_contract.attach_evidence`` mints one ``computed`` ref per thermal-bridge row —
method ``psi * length``, inputs ``[ψ cell, length cell]`` — for
``inspect_thermal_bridges`` and ``review_certification_submission``, and
``brain._ref_tier`` put it in tier 0, the tier meant for a recalculation's product.

* The reference file fills six rows with a ψ and a length and nothing else, so one
  ``inspect_thermal_bridges`` call is 18 refs, 6 products. Alone it fits either
  brief under any ranking. Beside test 7's stacked sweep its six tier-0 products
  took one of the sweep's own lines — in the carry when the sweep ran first, in
  the closing brief when it ran second — and showed two products without their
  inputs.
* ``review_certification_submission`` on the same file is 28 refs, the same 6
  products among them: alone, the carry showed 4 of its 6 products without their
  ψ or length, and beside the sweep it lost one of the sweep's lines.
* A full schedule — 30 rows with ψ, length, fRsi and connector, the default
  ``limit`` — is 150 refs, 30 products: both briefs were 20 products and no cell,
  every one of them without its inputs.

The margin's shape again (``tests/test_carry_margin_rank.py``), and the share's
(``tests/test_carry_share_rank.py``), with their fix: ``PSI_LENGTH_METHODS`` joins
``READ_DERIVED_METHODS``.

THE CONTRACT THESE TESTS PIN
----------------------------
* a product ranks with the figures it rests on (tier 2), after them and ahead of
  refs with no value — at any cap, a brief that shows a product shows its ψ and
  its length;
* test 7's guarantee holds with a thermal-bridge read in the same carry or ledger;
* where there is room a product still arrives;
* this turn's payloads are byte-identical to the old ranking's, for both
  producers, at the tool's cap and at the general one.

THE COST, MEASURED: on the full schedule no product reaches either brief; each shows
five rows' four cells (the carry the last five, the closing brief the first five),
and a product is one multiplication of two figures on show. It was 20 products
with no figure behind any of them. docs/ai-agent.md §6.

``explain_number``'s ``derivation_chain`` has tier 0 by the same rule and does NOT
move: measured below on the real file, and in docs/ai-agent.md §6.

Every ref comes from the real producer and the carry is built by
``brain.remember_refs``, so the order the tie-breaks see is production's. The fast
tests run on a transcription of the reference file's schedule; the slow ones pin
that transcription, and both decisions, against the workbook itself.
"""
from __future__ import annotations

import json
import shutil
from types import SimpleNamespace

import pytest

from app import brain, psi_contract, toolkit

from .test_brain import _stacked_sweep_payload_fixture
from .test_carried_ref_limit_provenance import _lines
from .test_compliance_limit_refs import _run, workbook  # noqa: F401 — the producer's harness
from .test_kpi_breakdown import _PROJECT, _real_session
from .test_tool_specs_knowledge import _rag_rows

_RANK_NOW = brain._ref_rank


def _rank_before(ref: dict) -> tuple[int, int]:
    """``brain._ref_rank`` before this change, frozen: a product in tier 0 with the deltas."""
    if ref.get("method") == "psi * length":
        return (0, 1)
    return _RANK_NOW(ref)


# ── the schedules ────────────────────────────────────────────────────────────

_RANGES = {
    "label": "Flaechen_Waermebrueckeneingabe_Bezeichnung",
    "psi": "Flaechen_Waermebrueckeneingabe_Psi",
    "length": "Flaechen_Waermebrueckeneingabe_Ermittlung_Laenge",
    "fRsi": "Flaechen_Waermebrueckeneingabe_fRsi",
}
_CONNECTOR = "Flaechen_Waermebrueckeneingabe_Bausystem"
_COLUMN = {"label": "L", "psi": "V", "length": "P", "fRsi": "X", "connector": "AB"}
_TABLE = range(146, 246)

#: The reference file's schedule, transcribed: six rows with a ψ and a length and
#: nothing else — no fRsi, no connector. Rows 183-244 are labelled "-" and row 245
#: carries the designPH import's end marker; the other 31 rows are blank. These are
#: the junctions ``test_kpi_breakdown._ELEMENTS`` sums into Heating!O23:O25: 0.01
#: over 36.73 m, 0.04 over 74 m, 0.49 over 1 m.
_REFERENCE = {
    173: {"label": "Floor slab-external wall", "psi": 0.04, "length": 37},
    174: {"label": "Roof parapet 6360", "psi": 0.01, "length": 15.95},
    175: {"label": "Roof parapet 6030", "psi": 0.01, "length": 7.33},
    176: {"label": "Roof parapet 4880", "psi": 0.01, "length": 13.45},
    180: {"label": "Intermediate floor to external wall", "psi": 0.04, "length": 37},
    182: {"label": "Door treshold", "psi": 0.49, "length": 1},
    **{row: {"label": "-"} for row in range(183, 245)},
    245: {"label": "<End of designPH import!>"},
}


def _full(rows: int = 30) -> dict[int, dict]:
    """Every field filled on ``rows`` rows — ``inspect_thermal_bridges``' default limit."""
    return {146 + i: {"label": f"Junction {i + 1:02d} external wall - floor slab",
                      "psi": round(0.01 + 0.003 * i, 3), "length": round(5 + 1.7 * i, 2),
                      "fRsi": 0.8, "connector": f"detail-{i + 1:02d}"}
            for i in range(rows)}


def _schedule(rows: dict[int, dict]) -> SimpleNamespace:
    """The table as the reference file's named ranges lay it out: one column per
    field over rows 146-245, and the connector range over AA then AB ("Selection
    building system", "Detail selection" — two columns, not merged), of which the
    producer reads AB."""
    named = {name: {"cells": [f"Areas!{_COLUMN[f]}{r}" for r in _TABLE]}
             for f, name in _RANGES.items()}
    named[_CONNECTOR] = {"cells": [f"Areas!{c}{r}" for c in ("AA", "AB") for r in _TABLE]}
    nodes = {f"Areas!{_COLUMN[f]}{row}": {"sheet": "Areas", "value": value}
             for row, fields in rows.items() for f, value in fields.items()}
    return SimpleNamespace(graph=SimpleNamespace(nodes=nodes),
                           knowledge=SimpleNamespace(named_ranges=named))


def _inspect(monkeypatch, session, ctx: dict, args: dict | None = None) -> dict:
    monkeypatch.setattr(toolkit, "_session", lambda a, c: session)
    out = toolkit.inspect_thermal_bridges(dict(args or {}), dict(ctx))
    assert not out.get("error"), out
    return out


@pytest.fixture
def outs(workbook, monkeypatch):
    """check_compliance(file) over the reference file's criteria cells, then
    inspect_thermal_bridges over the reference schedule and over a full one, then
    test 7's stacked sweep."""
    monkeypatch.setattr(toolkit.phpp_brain, "query", lambda s, q, **k: {})
    found = {"file": _run(workbook, "file")[0]}
    found["reference"] = _inspect(monkeypatch, _schedule(_REFERENCE), workbook.ctx)
    found["full"] = _inspect(monkeypatch, _schedule(_full()), workbook.ctx)
    found["sweep"] = {"evidence": _stacked_sweep_payload_fixture()[1]}
    return found


def _carry(*batches: list[dict]) -> dict[str, dict]:
    """What the next turn is handed: one ``remember_refs`` per tool call, in order."""
    cid = "carry-psi-length-rank"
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


def _conversation(outs, *names: str) -> dict[str, dict]:
    return _carry(*(outs[n]["evidence"] for n in names))


def _derived(refs) -> list[dict]:
    """Every derived number in play. Read from the refs' kind, never from the method
    sets under test: a guard that filtered by ``READ_DERIVED_METHODS`` stays green
    with the products taken back out of it."""
    return [r for r in refs if r["kind"] == "computed"]


def _orphans(shown: set[str], refs: dict[str, dict]) -> list[str]:
    """Derived numbers on show whose inputs are not."""
    return [r["label"] for r in _derived(refs.values())
            if r["ref_id"] in shown and not set(r["inputs"]) <= shown]


def _sweep_product(outs) -> set[str]:
    """Written out, not read off ``_ref_tier`` — the function under test: the sweep's
    deltas and the after-values its recalculation read back."""
    product = {r["ref_id"] for r in outs["sweep"]["evidence"] if r["kind"] == "computed"
               or (r.get("lane") == "exact_recalc" and " after " in r["label"])}
    assert len(product) == 19 < brain.CARRY_BRIEF_REFS, "the sweep is no longer the measured one"
    return product


# ── the measured case ────────────────────────────────────────────────────────

def test_the_schedules_are_still_the_measured_ones(outs):
    for name, size, products in (("reference", 18, 6), ("full", 150, 30)):
        refs = outs[name]["evidence"]
        assert (len(refs), len(_derived(refs))) == (size, products), \
            f"the producer no longer mints the measured {name} schedule"
        assert {r["method"] for r in _derived(refs)} == {"psi * length"}
    data = outs["reference"]["data"]
    assert (data["group_count"], data["returned"]) == (69, 30)


def test_a_full_schedule_shows_no_product_without_its_psi_and_its_length(outs):
    """150 refs, 30 products. Both briefs were 20 products and no cell."""
    carried = _conversation(outs, "full")
    shown = set(_lines(brain._carry_notice(carried)))
    ledger = _turn_ledger(outs["full"]["evidence"])
    closing = set(_lines(brain._brief(ledger, brain._FailureLog())))
    for lines, refs in ((shown, carried), (closing, ledger)):
        assert len(lines) == brain.CARRY_BRIEF_REFS == brain.MAX_BRIEF_REFS
        assert _orphans(lines, refs) == [], "a product reached a brief without its inputs"
        # The cost, pinned: five rows' four cells and no product.
        assert {refs[i]["kind"] for i in lines} == {"cell"}
        assert len({refs[i]["group_id"] for i in lines}) == 5


@pytest.mark.parametrize("calls", [
    ("reference",), ("full",), ("file", "reference"), ("reference", "file"),
])
def test_at_any_cap_a_product_is_shown_only_beside_its_psi_and_its_length(
        outs, monkeypatch, calls):
    """The property the tier ordering buys, at every cap either brief could have and
    with the compliance margins in the same carry, not only at today's 20."""
    carried = _conversation(outs, *calls)
    ordered = list(carried.values())
    for cap in range(1, len(carried) + 1):
        monkeypatch.setattr(brain, "CARRY_BRIEF_REFS", cap)
        shown = set(_lines(brain._carry_notice(carried)))
        assert _orphans(shown, carried) == [], f"carry notice, cap {cap}"
        closing = {r["ref_id"] for r in brain._important_refs(ordered, cap)}
        assert _orphans(closing, carried) == [], f"closing brief, cap {cap}"
    # Not vacuous: at the full cap every product and margin is on show, beside its inputs.
    assert {r["ref_id"] for r in _derived(ordered)} <= shown


def test_a_product_outranks_a_ref_with_no_value(outs, monkeypatch):
    """Tier 2, not tier 3. search_knowledge after the reference schedule: six corpus
    passages are the newest refs and carry no value, so a product demoted past tier 2
    loses its line to them. Red when PSI_LENGTH_METHODS rank tier 3."""
    # Three sections of each passage: a ref's id is seeded by its section, not its chunk.
    rows = [dict(r, chunk_id=f"{r['chunk_id']}-{i}", section=f"{r['section']}.{i}")
            for i in range(3) for r in _rag_rows()]
    monkeypatch.setattr(toolkit.rag, "available", lambda: True)
    monkeypatch.setattr(toolkit.rag, "search", lambda q, k=6, source=None: rows)
    passages = toolkit.search_knowledge({"query": "psi of a roof parapet"}, {})["evidence"]
    assert len(passages) == 6 and all(brain._ref_tier(r) == 3 for r in passages)
    carried = _carry(outs["reference"]["evidence"], passages)
    assert len(carried) > brain.CARRY_BRIEF_REFS
    shown = set(_lines(brain._carry_notice(carried)))
    assert {r["ref_id"] for r in _derived(carried.values())} <= shown


# ── test 7's guarantee, with a thermal-bridge read beside the sweep ─────────

@pytest.mark.parametrize("first", ["sweep", "reference"])
def test_a_schedule_beside_a_sweep_no_longer_displaces_its_product(outs, first):
    """The stacked sweep of test 7's iteration 3 and one inspect_thermal_bridges on the
    reference schedule, in either order. The sweep's after-values and deltas are the
    turn's product: all of them lead the carry and the closing brief. The old ranking
    lost one in the carry when the sweep ran first, and one in the closing brief when
    it ran second."""
    product = _sweep_product(outs)
    second = "reference" if first == "sweep" else "sweep"
    batches = [outs[first]["evidence"], outs[second]["evidence"]]
    shown = set(_lines(brain._carry_notice(_carry(*batches))))
    assert product <= shown, "the sweep's product lost a carry line to a ψ·length product"
    closing = set(_lines(brain._brief(_turn_ledger(*batches), brain._FailureLog())))
    assert product <= closing, "the sweep's product lost a closing-brief line to a ψ·length product"


def test_every_product_the_producer_mints_ranks_below_its_psi_and_its_length(outs):
    """Read from the producer, not from a list: a derived family added to
    psi_contract without joining ``READ_DERIVED_METHODS`` takes tier 0 again, and
    fails here."""
    for name in ("reference", "full"):
        refs = {r["ref_id"]: r for r in outs[name]["evidence"]}
        derived = _derived(refs.values())
        assert derived, name
        for ref in derived:
            assert [refs[i]["field"] for i in ref["inputs"]] == ["psi", "length"], ref["label"]
            for rid in ref["inputs"]:
                assert brain._ref_rank(ref) > brain._ref_rank(refs[rid]), (name, ref["label"])
    assert not brain.PSI_LENGTH_METHODS & brain.SIGNED_BY_WORD_METHODS, \
        "a product is not a margin: the sign rule must not read it"


def test_where_there_is_room_the_product_still_arrives_with_its_inputs(outs):
    """The reference schedule is 18 refs, so every one fits under ANY ranking: this
    guards against a filter, not an order. Red when ``_carry_notice`` drops the
    products outright — the over-correction the demotion is not."""
    carried = _conversation(outs, "reference")
    assert len(carried) < brain.CARRY_BRIEF_REFS and len(_derived(carried.values())) == 6
    assert set(_lines(brain._carry_notice(carried))) == set(carried)
    closing = {r["ref_id"] for r in brain._important_refs(list(carried.values()),
                                                          brain.MAX_BRIEF_REFS)}
    assert closing == set(carried)


# ── this turn's payload: measured, and unchanged ────────────────────────────

def test_this_turns_payloads_are_unchanged(outs, monkeypatch):
    """`_fit_refs` sheds labels by the same ranking. The reference schedule's block is
    3,004 chars against a 3,900 budget and never reaches that step. The full
    schedule's does, and sheds every label of the 40 refs the model is sent under
    both rankings — the block is 4,578 chars with none — so its payload does not
    depend on the order either. Byte-identical at the tool's cap and the general one.
    Measured headroom: at a ``REF_BLOCK_SHARE`` of 0.50 against production's 0.65 the
    reference block reaches the drop step, one label goes, and it is a product's
    where it was a cell's — this test goes red there."""
    def payloads():
        return [(brain._tool_message(o, o["evidence"], "inspect_thermal_bridges", {}),
                 brain._tool_message(o, o["evidence"]))
                for o in (outs["reference"], outs["full"])]
    now = payloads()
    (reference, _), (full, _) = now
    assert all("label" in e for e in json.loads(reference)["citable_evidence"])
    sent = json.loads(full)["citable_evidence"]
    assert len(sent) == brain.MAX_REFS_TO_MODEL and not any("label" in e for e in sent), \
        "the full schedule's block no longer sheds every label: re-measure this test"
    monkeypatch.setattr(brain, "_ref_rank", _rank_before)
    assert payloads() == now


# ── against the workbook itself ─────────────────────────────────────────────

_REAL_KPIS = ("specific_heating_demand", "peak_heating_load", "cooling_demand",
              "overheating_frequency", "airtightness_n50", "per_demand")


@pytest.fixture
def real(monkeypatch, tmp_path):
    """The reference workbook, compiled once per process (``_real_session``), and a
    copy of it for the tools that open the file itself."""
    session = _real_session(_PROJECT)
    copy = tmp_path / _PROJECT.name
    shutil.copyfile(_PROJECT, copy)
    monkeypatch.setattr(toolkit, "_session", lambda a, c: session)
    monkeypatch.setattr(toolkit.phpp_brain, "query", lambda s, q, **k: {})
    return SimpleNamespace(session=session, ctx={"file_path": str(copy)})


@pytest.mark.xdist_group("kpi_real_workbooks")
@pytest.mark.slow
def test_the_transcribed_schedule_is_the_reference_files(real, monkeypatch):
    fixture = _schedule(_REFERENCE)
    assert psi_contract.extract_thermal_bridge_groups(fixture.graph, fixture.knowledge) == \
        psi_contract.extract_thermal_bridge_groups(real.session.graph, real.session.knowledge)
    from_file = toolkit.inspect_thermal_bridges({}, dict(real.ctx))["evidence"]
    assert _inspect(monkeypatch, fixture, real.ctx)["evidence"] == from_file


@pytest.mark.xdist_group("kpi_real_workbooks")
@pytest.mark.slow
def test_the_certification_review_carries_no_product_without_its_inputs(real, monkeypatch):
    """review_certification_submission on the reference file: 28 refs, the schedule's
    6 products among them. The old ranking's carry showed 4 of the 6 without their ψ
    or length, and beside the sweep it lost one of the sweep's lines."""
    out = toolkit.review_certification_submission({}, dict(real.ctx))
    assert not out.get("error"), out
    refs = out["evidence"]
    assert (len(refs), len(_derived(refs))) == (28, 6)
    assert {r["method"] for r in _derived(refs)} == {"psi * length"}
    carried = _carry(refs)
    assert _orphans(set(_lines(brain._carry_notice(carried))), carried) == []
    sweep = {"sweep": {"evidence": _stacked_sweep_payload_fixture()[1]}}
    product = _sweep_product(sweep)
    for batches in ([sweep["sweep"]["evidence"], refs], [refs, sweep["sweep"]["evidence"]]):
        assert product <= set(_lines(brain._carry_notice(_carry(*batches))))
        assert product <= set(_lines(brain._brief(_turn_ledger(*batches), brain._FailureLog())))
    now = brain._tool_message(out, refs, "review_certification_submission", {})
    monkeypatch.setattr(brain, "_ref_rank", _rank_before)
    assert brain._tool_message(out, refs, "review_certification_submission", {}) == now


@pytest.mark.xdist_group("kpi_real_workbooks")
@pytest.mark.slow
def test_derivation_chain_keeps_tier_0_so_the_carry_still_states_the_explained_number(real):
    """Why ``derivation_chain`` stays out of ``READ_DERIVED_METHODS``. explain_number
    publishes the chain's cells root first, then one ``computed`` ref over every other
    node (20 to 123 of them) whose value restates the root's. The carry's newest-first
    tie-break drops the root on five of these six KPIs, so the chain ref is the only
    line that states the number explained; ranked as a margin it drops too, and the
    carry stated 1 of the 6. Red when ``derivation_chain`` joins the set."""
    names = {k: c for c, k in toolkit.phpp_bridge.kpi_names().items()}
    stated = []
    for kpi in _REAL_KPIS:
        refs = toolkit.explain_number({"coordinate": names[kpi]}, dict(real.ctx))["evidence"]
        root, (chain,) = refs[0], [r for r in refs if r.get("method") == "derivation_chain"]
        assert chain["value"] == root["value"] and root["ref_id"] not in chain["inputs"]
        shown = set(_lines(brain._carry_notice(_carry(refs))))
        stated.append(kpi if {root["ref_id"], chain["ref_id"]} & shown else None)
    assert stated == list(_REAL_KPIS)
