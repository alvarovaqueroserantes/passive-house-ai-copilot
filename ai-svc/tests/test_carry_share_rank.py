"""A carried breakdown share is shown beside the row and the total it came from.

THE DEFECT, MEASURED (J-01, 2026-09-30)
---------------------------------------
``toolkit.kpi_breakdown`` mints one ``computed`` ref per contributor row — method
``share_of_group_total``, inputs ``[row cell, group-total cell]`` — and
``brain._ref_tier`` put every ``computed`` ref outside the limit margins in tier 0,
the tier meant for a recalculation's product. On the reference heating chain
(``tests/test_kpi_breakdown.py``'s fixture) one breakdown is 40 refs, 28 cells and
12 shares, so:

* the next turn's carry notice was the 12 shares and the 8 newest driving inputs —
  "Windows [Heating!O21] share of Total transmission heat losses QT [Heating!O27]
  = 47.5 %" with neither the 5,004 kWh/a nor the QT total behind it, all 12 alike;
* the closing brief showed 9 of its 12 shares without their row;
* beside test 7's stacked sweep, the 12 shares took one of the sweep's own tier-0
  lines: in the carry when the breakdown ran second, in the closing brief when it
  ran first.

It is test 7's shape (a derived number with nothing to derive it FROM) and the
margin's shape (``tests/test_carry_margin_rank.py``), and it has the margin's fix.

THE CONTRACT THESE TESTS PIN
----------------------------
* a share ranks with the figures it rests on (tier 2), after them — at any cap, a
  brief that shows a share shows its row and its group total;
* test 7's guarantee holds with a breakdown in the same carry or ledger;
* the closing brief after a breakdown is the table in absolute terms: the KPI, the
  normaliser, every group total and every row;
* where there is room a share still arrives;
* this turn's kpi_breakdown payload changes, and how is pinned: ``_fit_refs`` used to
  shed the labels of the KPI, the normaliser, the totals and every row, and now
  sheds share labels only — a trade, not a gain (docs/ai-agent.md §6).

THE COST, MEASURED: at a cap of 20 the reference breakdown's 28 cells (the
``_BREAKDOWN_REF_CAP`` ceiling) fill both briefs, so no share reaches either — 12
of 12 did, orphaned. docs/ai-agent.md §6.

Every ref comes from the real producer and the carry is built by
``brain.remember_refs``, so the order the tie-breaks see is production's. Each
test was run red against the frozen ranking below; the PR record has the messages.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from app import brain, toolkit

from .test_brain import _stacked_sweep_payload_fixture
from .test_carried_ref_limit_provenance import _lines
from .test_compliance_limit_refs import _run, workbook  # noqa: F401 — the producer's harness
from .test_kpi_breakdown import _heating_fixture

_RANK_NOW = brain._ref_rank
ARGS = {"kpi": "specific_heating_demand"}


def _rank_before(ref: dict) -> tuple[int, int]:
    """``brain._ref_rank`` before this change, frozen: a share in tier 0 with the deltas."""
    if ref.get("method") == "share_of_group_total":
        return (0, 1)
    return _RANK_NOW(ref)


@pytest.fixture
def outs(workbook, monkeypatch, tmp_path):
    """read_file and check_compliance over the reference file's criteria cells, then
    kpi_breakdown over the measured heating chain, then test 7's stacked sweep."""
    monkeypatch.setattr(toolkit.phpp_brain, "query", lambda s, q, **k: {})
    found = {"read_file": toolkit.read_file({}, workbook.ctx),
             **{std: _run(workbook, std)[0] for std in ("file", "passive_house")}}
    assert not found["read_file"].get("error"), found["read_file"]
    graph, knowledge = _heating_fixture()
    path = tmp_path / "heating.xlsx"
    path.write_bytes(b"not really a workbook")
    session = SimpleNamespace(graph=graph, knowledge=knowledge, path=str(path))
    monkeypatch.setattr(toolkit, "_session", lambda args, ctx: session)
    monkeypatch.setattr(toolkit.phpp_bridge, "kpi_names",
                        lambda: {"Verification!I36": "specific_heating_demand"})
    ctx = {"file_path": str(path)}
    found["breakdown"] = _breakdown(ARGS, ctx)
    found["small_breakdown"] = _breakdown({**ARGS, "max_groups": 1, "max_rows": 2}, ctx)
    found["sweep"] = {"evidence": _stacked_sweep_payload_fixture()[1]}
    return found


def _breakdown(args: dict, ctx: dict) -> dict:
    out = toolkit.kpi_breakdown(args, ctx)
    assert not out.get("error"), out
    return out


def _carry(*batches: list[dict]) -> dict[str, dict]:
    """What the next turn is handed: one ``remember_refs`` per turn, in order."""
    cid = "carry-share-rank"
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
    """Every derived number in play — a breakdown's shares, a compliance check's
    margins. Read from the refs' kind, never from the method sets under test: a
    guard that filtered by ``READ_DERIVED_METHODS`` stayed green with the shares
    taken back out of it."""
    return [r for r in refs if r["kind"] == "computed"]


def _orphans(shown: set[str], refs: dict[str, dict]) -> list[str]:
    """Derived numbers on show whose inputs are not."""
    return [r["label"] for r in _derived(refs.values())
            if r["ref_id"] in shown and not set(r["inputs"]) <= shown]


def _table(out: dict) -> set[str]:
    """The breakdown's table as ids: the KPI, the normaliser, every group total and
    every row. Read from the payload and the shares, not from positions."""
    data = out["data"]
    by_coord = {r["coordinate"]: r["ref_id"] for r in out["evidence"] if r["kind"] == "cell"}
    heads = {by_coord[data["target"]["coordinate"]], by_coord[data["normalizer"]["coordinate"]]}
    totals = {by_coord[t["coordinate"]] for t in data["totals"]}
    rows = {s["inputs"][0] for s in _derived(out["evidence"])}
    return heads | totals | rows


# ── the measured case ────────────────────────────────────────────────────────

def test_the_breakdown_is_still_the_measured_one(outs):
    refs = outs["breakdown"]["evidence"]
    assert (len(refs), len(_derived(refs))) == (40, 12), \
        "the producer no longer mints the measured breakdown"
    assert {r["method"] for r in _derived(refs)} == {"share_of_group_total"}
    assert len(_table(outs["breakdown"])) == 17


@pytest.mark.parametrize("calls", [("breakdown",), ("read_file", "breakdown")])
def test_the_carry_shows_no_share_without_its_row_and_its_total(outs, calls):
    carried = _conversation(outs, *calls)
    shown = set(_lines(brain._carry_notice(carried)))
    assert len(shown) == brain.CARRY_BRIEF_REFS
    assert _orphans(shown, carried) == [], "a share reached the next turn without its inputs"


def test_the_closing_brief_after_a_breakdown_is_the_table_in_absolute_terms(outs):
    """The turn's own recovery material: every figure the percentages were computed
    from — the KPI, the normaliser, the three totals, the twelve rows."""
    ledger = _turn_ledger(outs["breakdown"]["evidence"])
    lines = _lines(brain._brief(ledger, brain._FailureLog()))
    assert len(lines) == brain.MAX_BRIEF_REFS
    assert _orphans(set(lines), ledger) == []
    missing = _table(outs["breakdown"]) - set(lines)
    assert not missing, [ledger[i]["label"] for i in missing]


@pytest.mark.parametrize("calls", [
    ("breakdown",),
    ("read_file", "file", "passive_house", "breakdown"),
    ("breakdown", "read_file", "file", "passive_house"),
])
def test_at_any_cap_a_share_is_shown_only_beside_its_row_and_its_total(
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
    # Not vacuous: at the full cap every share and margin is on show, beside its inputs.
    assert {r["ref_id"] for r in _derived(ordered)} <= shown


# ── test 7's guarantee, with a breakdown beside the sweep ───────────────────

@pytest.mark.parametrize("first", ["sweep", "breakdown"])
def test_a_breakdown_beside_a_sweep_no_longer_displaces_its_product(outs, first):
    """The stacked sweep of test 7's iteration 3 and one breakdown, in either order.
    The sweep's after-values and deltas are the turn's product: all of them lead the
    carry and the closing brief, and no share takes one of their lines."""
    sweep = outs["sweep"]["evidence"]
    second = "breakdown" if first == "sweep" else "sweep"
    batches = [outs[first]["evidence"], outs[second]["evidence"]]
    # Written out, not read off `_ref_tier` — the function under test: its deltas
    # and the after-values its recalculation read back.
    product = {r["ref_id"] for r in sweep if r["kind"] == "computed"
               or (r.get("lane") == "exact_recalc" and " after " in r["label"])}
    assert len(product) == 19 < brain.CARRY_BRIEF_REFS, "the sweep is no longer the measured one"
    shown = set(_lines(brain._carry_notice(_carry(*batches))))
    assert product <= shown, "the sweep's product lost a carry line to a share"
    closing = set(_lines(brain._brief(_turn_ledger(*batches), brain._FailureLog())))
    assert product <= closing, "the sweep's product lost a closing-brief line to a share"


def test_every_share_the_producer_mints_ranks_below_its_row_and_its_total(outs):
    """Read from the producer, not from a list: a derived family added to
    kpi_breakdown without joining ``READ_DERIVED_METHODS`` takes tier 0 again, and
    fails here."""
    for name in ("breakdown", "small_breakdown"):
        refs = {r["ref_id"]: r for r in outs[name]["evidence"]}
        derived = [r for r in refs.values() if r["kind"] == "computed"]
        assert derived, name
        for ref in derived:
            assert len(ref["inputs"]) == 2, ref["label"]
            for rid in ref["inputs"]:
                assert brain._ref_rank(ref) > brain._ref_rank(refs[rid]), (name, ref["label"])
    assert not brain.SHARE_METHODS & brain.SIGNED_BY_WORD_METHODS, \
        "a share is not a margin: the sign rule must not read it"


def test_where_there_is_room_the_share_still_arrives_with_its_inputs(outs):
    """kpi_breakdown(max_groups=1, max_rows=2) is 15 refs — every one fits, both
    shares with their rows and their total."""
    carried = _conversation(outs, "small_breakdown")
    shares = _derived(carried.values())
    assert len(carried) < brain.CARRY_BRIEF_REFS and len(shares) == 2
    assert set(_lines(brain._carry_notice(carried))) == set(carried)
    closing = {r["ref_id"] for r in brain._important_refs(list(carried.values()),
                                                          brain.MAX_BRIEF_REFS)}
    assert closing == set(carried)


# ── this turn's payload: measured, and changed ──────────────────────────────

def _payload(bd: dict) -> dict:
    return json.loads(brain._tool_message(bd, bd["evidence"], "kpi_breakdown", ARGS))


def test_the_breakdown_payload_now_names_every_workbook_cell(outs, monkeypatch):
    """`_fit_refs` sheds labels by the same ranking, and kpi_breakdown is the one
    producer here that reaches that step: its ref block is 5,008 chars against a
    3,900 budget (6,000 × ``REF_BLOCK_SHARE``) and still 4,757 at the 72-char floor.

    A trade, pinned as one. The old ranking shed the labels of the KPI, the
    normaliser, the three totals and all twelve rows: 17 of 28 cells arrived as a
    bare number, and with the render cut after row two, rows three to twelve had no
    name but the one inside their share's label. Now every cell keeps its name and
    eleven shares arrive bare — the render prints a share as a fraction, so tying
    one to its row takes arithmetic. Unmeasured live; docs/ai-agent.md §6."""
    bd = outs["breakdown"]
    by_id = {r["ref_id"]: r for r in bd["evidence"]}
    budget = int(brain._payload_cap("kpi_breakdown") * brain.REF_BLOCK_SHARE)

    now = _payload(bd)
    bare = [e["ref"] for e in now["citable_evidence"] if "label" not in e]
    assert bare, "the block no longer reaches label shedding: re-measure this test"
    assert all(by_id[i]["kind"] == "computed" for i in bare), \
        [by_id[i]["label"] for i in bare if by_id[i]["kind"] != "computed"]
    assert len(brain._dump(now["citable_evidence"])) <= budget

    monkeypatch.setattr(brain, "_ref_rank", _rank_before)
    before = _payload(bd)
    bare_before = {e["ref"] for e in before["citable_evidence"] if "label" not in e}
    assert bare_before == _table(bd), "the measured change is no longer the one recorded"
    assert len(now["result"]) >= len(before["result"])
