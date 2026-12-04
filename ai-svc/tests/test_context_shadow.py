"""The half of #150's finding that closes without changing an answer.

#150 measured that **Brain C and Brain D reach no answer**: the tool half is blocked
by `DOC 07 §11`'s rule and by Brain D's store being write-only, and the assembler half
is blocked by the fact that wiring it changes every answer the platform gives.

What was *not* blocked, and is what made the finding hard to act on, is that
`cognition/assembler.py` had **no caller at all** — so nobody could say what it would
inject, what it would cost, or whether F7's four budgets bind on real traffic. These
tests cover the caller that now exists: it runs after the turn is persisted, records
what would have been assembled, and returns it to nobody.

The diagnostic matters as much as the mechanism. Each source says **why** it was
silent, because an empty source and an unreachable one look identical in a count — and
the whole of #150 is that Brain D is not quiet, it is unreachable.
"""
from __future__ import annotations

import pytest

from app.cognition import assembler, context_shadow as cs


@pytest.fixture(autouse=True)
def _stores():
    from app.cognition import experience, task_graph, temporal

    for module in (task_graph, temporal, experience):
        module.init_db()
    # This store opens lazily in production and intentionally has no public
    # init_db wrapper; create its schema through the same connection path tests use.
    cs._connect()
    return None


# ── the caller exists, and it changes nothing ───────────────────────────────


def test_the_assembler_now_has_a_caller_in_the_production_path():
    """#150's *wire or delete*, answered with `wire — in shadow`.

    `cognition/assembler.py` had zero importers in `app/`, which is the pattern this
    repository has been bitten by three times. Asserted from the other side now:
    something imports it, and it is the shadow.
    """
    import ast
    import pathlib

    app = pathlib.Path(__file__).resolve().parents[1] / "app"
    importers: set[str] = set()
    for path in sorted(app.rglob("*.py")):
        if path.name == "assembler.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            names = ([a.name for a in node.names] if isinstance(node, (ast.Import,))
                     else [a.name for a in node.names]
                     if isinstance(node, ast.ImportFrom) else [])
            if "assembler" in names:
                importers.add(path.name)
    assert importers == {"context_shadow.py"}, (
        f"{sorted(importers)} import the assembler. One is the shadow; a second is "
        "something injecting context into an answer, which is a phase and needs the "
        "measurement this shadow exists to produce.")


def test_the_turn_recorder_discards_what_the_shadow_returns():
    """The same construction J1's decision shadow uses, and for the same reason.

    A recorder whose result can be read is one commit away from being read, and
    reading this one would change every answer.
    """
    import ast
    import inspect

    from app.cognition import turn_tasks

    fn = ast.parse(inspect.getsource(turn_tasks._shadow_context).strip()).body[0]
    assert getattr(fn.returns, "value", None) is None
    assert not any(isinstance(n, ast.Return) and n.value is not None
                   for n in ast.walk(fn))
    assert not [n for n in ast.walk(fn)
                if isinstance(n, ast.Assign)
                and isinstance(n.value, ast.Call)
                and getattr(n.value.func, "attr", "") == "shadow_context"], (
        "the shadow's result is assigned, so a turn could consult it")


# ── what it measures ────────────────────────────────────────────────────────


def test_an_empty_platform_reports_four_silent_sources_each_with_its_reason():
    """The diagnostic #150 needed: *why* silent, not just *how many*.

    An empty source and an unreachable one are the same number and different facts.
    """
    record = cs.shadow_context(turn_id="t1", owner="a@b.c", scope="conv:1")
    assert record is not None and not record.error
    assert record.total_tokens == 0
    reasons = {o.name: o.reason for o in record.offers}
    assert set(reasons) == set(assembler.SOURCES)
    assert all(reasons.values()), "a silent source with no reason explains nothing"
    assert "Brain C holds no current fact" in reasons["temporal"]


def test_brain_d_reports_its_emptiness_as_two_numbers():
    """The write-only state, dated and countable instead of argued from the code.

    `experiences_total` against `experiences_retrievable` is the gap: the extractor
    writes candidates and nothing in `app/` promotes one, so the second number stays
    at zero however large the first grows. A single count could not show that.
    """
    from app.cognition import experience as xp

    record = cs.shadow_context(turn_id="t1", owner="a@b.c", scope="conv:1")
    assert (record.experiences_total, record.experiences_retrievable) == (0, 0)
    assert "no experience has been extracted yet" in {
        o.name: o.reason for o in record.offers}["experience"]

    xp.record(
        xp.Experience(
            id="", type="recovery_tip", scope="turn", owner="a@b.c",
            signature=xp.trigger_signature(error_code="WEB_DISABLED",
                                           tool="web_search"),
            strategy=("read the workbook's junction groups first",),
            created_from_version="tools:abc123"),
        provenance=[xp.Provenance(
            experience_id="", trajectory_id="t1", task_id="task-1",
            decision_event_id="task-1", outcome="the graph tool answered",
            attribution_confidence=0.7)])

    record = cs.shadow_context(turn_id="t2", owner="a@b.c", scope="conv:1")
    assert record.experiences_total == 1
    assert record.experiences_retrievable == 0, (
        "a candidate is not retrievable, and nothing promotes it — that is #150")
    reason = {o.name: o.reason for o in record.offers}["experience"]
    assert "0 retrievable of 1 written" in reason
    assert "promotes an experience" in reason, (
        "the reason should name the missing step, not only the shortfall")


def test_the_budgets_are_reported_so_somebody_can_tell_whether_they_bind():
    """`DOC 09 §9`'s claim is *no concatenar todo lo encontrado*. Untested until now.

    F7 anchored the budgets on a measured 1 000 tokens and nothing has ever run them
    against real content. The record carries the budget, what was spent and what was
    dropped per source, which is what makes *do they bind* answerable.
    """
    record = cs.shadow_context(turn_id="t1", owner="a@b.c", scope="conv:1")
    assert set(record.budget) == set(assembler.SOURCES)
    assert sum(record.budget.values()) > 0
    assert set(record.dropped) == set(assembler.SOURCES)


def test_a_source_over_its_budget_is_reported_as_dropped_rather_than_truncated():
    """The assembler's own claim, exercised through the shadow's gather limit."""
    from app import memory

    for i in range(30):
        memory.upsert_block("conv:1", f"label{i}", "x" * 400, owner="a@b.c")
    record = cs.shadow_context(turn_id="t1", owner="a@b.c", scope="conv:1")
    assert record.spent["memories"] > 0
    assert record.dropped["memories"] > 0, (
        "thirty 400-character blocks against a 1 000-token budget must drop some; if "
        "not, the budget is not binding and that is the finding")
    assert record.total_tokens <= sum(record.budget.values())


# ── it never costs the turn anything ────────────────────────────────────────


def test_a_broken_source_contributes_nothing_and_names_itself(monkeypatch):
    """A shadow that can fail the turn it observes is worse than no shadow."""
    from app.cognition import temporal

    def boom(**kwargs):
        raise RuntimeError("store is gone")

    monkeypatch.setattr(temporal, "facts_at", boom)
    record = cs.shadow_context(turn_id="t1", owner="a@b.c", scope="conv:1")
    assert record is not None and not record.error
    reasons = {o.name: o.reason for o in record.offers}
    assert reasons["temporal"] == "RuntimeError"
    assert reasons["memories"] != "RuntimeError", "one broken source is not four"


def test_a_failure_in_the_assembler_itself_is_recorded_and_not_raised(monkeypatch):
    monkeypatch.setattr(assembler, "assemble",
                        lambda *a, **k: (_ for _ in ()).throw(ValueError("nope")))
    record = cs.shadow_context(turn_id="t1", owner="a@b.c", scope="conv:1")
    assert record is not None
    assert "ValueError" in record.error and record.total_tokens == 0


def test_closing_a_turn_writes_a_context_row_and_survives_a_broken_shadow(monkeypatch):
    """The wiring, through the real entry point on the real exit."""
    from app.cognition import task_graph, turn_tasks
    from app.cognition import types as T

    root = turn_tasks.open_turn(conversation_id="c1", owner="a@b.c",
                                message="how much heating demand")
    assert turn_tasks.close_turn(root, usage={}) == T.GROUNDED
    rows = cs.records(root)
    assert len(rows) == 1 and rows[0]["error"] == ""

    monkeypatch.setattr(cs, "shadow_context",
                        lambda **k: (_ for _ in ()).throw(RuntimeError("down")))
    second = turn_tasks.open_turn(conversation_id="c1", owner="a@b.c", message="again")
    assert turn_tasks.close_turn(second, usage={}) == T.GROUNDED, (
        "a broken shadow must not change what the turn reports")


# ── the rollup, which is the question a single turn cannot answer ──────────


def test_the_rollup_names_the_sources_that_never_said_anything():
    for i in range(3):
        cs.shadow_context(turn_id=f"t{i}", owner="a@b.c", scope="conv:1")
    summary = cs.rollup()
    assert summary.turns == 3
    assert set(summary.silent_sources) == set(assembler.SOURCES), (
        "on an empty platform every source is silent, and naming them is the point — "
        "a source that is silent across a real population is either unreachable or "
        "not worth its budget, and those need different fixes")
    assert summary.turns_with_a_drop == 0


def test_the_rollup_is_empty_rather_than_zero_when_nothing_has_run():
    assert cs.rollup().turns == 0
    assert cs.rollup().mean_tokens == 0.0
    assert cs.rollup().silent_sources == (), (
        "with no turns there is nothing to call silent; claiming four would be a "
        "finding invented out of an empty table")
