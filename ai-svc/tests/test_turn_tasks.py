"""The recorder that gives F1 a caller, and the gate doing real work on it.

A store nothing writes is what this repository keeps building. So these tests are
about the wiring: that a durable turn produces a task graph, that a failed tool stops
the turn from being recorded as grounded, and — the part that matters most — that the
recorder can never cost a reader an answer.

Offline: no key, no workbook, no network, no model.
"""
from __future__ import annotations

import pytest

from app.cognition import operators as ops
from app.cognition import task_graph as tg
from app.cognition import turn_tasks as tt
from app.cognition import types as T


def _open(msg: str = "what is the heating demand?") -> str:
    root = tt.open_turn(conversation_id="c1", owner="o1", message=msg)
    assert root is not None
    return root


# ── the happy path ───────────────────────────────────────────────────────────

def test_a_turn_with_two_good_tools_is_grounded():
    root = _open()
    assert tg.get(root).state == T.RUNNING
    assert tg.get(root).kind == "turn"

    tt.record_operation(root, tool="read_file", ok=True, conversation_id="c1",
                        owner="o1", refs=("cabc1234567",), detail="read the KPI")
    tt.record_operation(root, tool="search_knowledge", ok=True,
                        conversation_id="c1", owner="o1", detail="found it")

    assert len(tg.get(root).depends_on) == 2
    assert tt.close_turn(root, usage={"unresolved_citations": 0}) == T.GROUNDED
    assert tg.audit_grounded_without_dependencies() == []


def test_operations_are_labelled_with_the_operator_they_belong_to():
    root = _open()
    a = tt.record_operation(root, tool="evaluate_change", ok=True,
                            conversation_id="c1", owner="o1")
    b = tt.record_operation(root, tool="trace_impact", ok=True,
                            conversation_id="c1", owner="o1")
    assert tg.get(a).operator == "EXACT_RECALC"
    assert tg.get(b).operator == "TRACE_FORWARD"


def test_semantic_query_is_labelled_only_when_it_retrieves_project_history():
    root = _open("what decisions did we record?")
    history = tt.record_operation(
        root, tool="query_semantic_graph", tool_args={"query_type": "project_context"},
        ok=True, conversation_id="c1", owner="o1")
    profile = tt.record_operation(
        root, tool="query_semantic_graph", tool_args={"query_type": "concept_profile"},
        ok=True, conversation_id="c1", owner="o1")

    assert tg.get(history).operator == "RETRIEVE_PROJECT_CONTEXT"
    assert tg.get(profile).operator is None
    assert ops.for_tool("query_semantic_graph") is None


def test_a_tool_that_is_not_an_operator_is_left_unlabelled():
    """`None` is the right answer, not a gap to fill with the nearest guess.

    A false `operator_id` on a span is worse than none: a trace is worth less than
    nothing once it is confidently wrong.
    """
    root = _open()
    for tool in ("remember", "read_result", "export_answer"):
        task_id = tt.record_operation(root, tool=tool, ok=True,
                                      conversation_id="c1", owner="o1")
        assert tg.get(task_id).operator is None, tool
        assert ops.for_tool(tool) is None, tool


# ── the gate, doing real work ────────────────────────────────────────────────

def test_a_failed_tool_stops_the_turn_from_being_grounded():
    """The distinction 247 pending steps inside completed plans were missing."""
    root = _open()
    tt.record_operation(root, tool="read_file", ok=True,
                        conversation_id="c1", owner="o1")
    failed = tt.record_operation(root, tool="evaluate_change", ok=False,
                                 conversation_id="c1", owner="o1",
                                 detail="RECALC_UNVERIFIED")

    assert tg.get(failed).state == T.FAILED
    assert tt.close_turn(root, usage={"tool_failures": 1}) == T.INSUFFICIENT

    task = tg.get(root)
    assert task.state == T.INSUFFICIENT
    assert "unsatisfied" in task.result_summary
    # And the turn is NOT in the audit, because the refusal worked rather than
    # being worked around.
    assert tg.audit_grounded_without_dependencies() == []


def test_a_failed_tool_is_failed_and_not_merely_insufficient():
    """A tool that errored is not a tool that looked and found nothing.

    The previous store marked exactly one step `failed` out of 1,179 — the signature
    of a status field nobody distinguished.
    """
    root = _open()
    task_id = tt.record_operation(root, tool="check_compliance", ok=False,
                                  conversation_id="c1", owner="o1",
                                  detail="UNSUPPORTED_LAYOUT")
    task = tg.get(task_id)
    assert task.state == T.FAILED
    assert task.result_summary == "UNSUPPORTED_LAYOUT"


def test_a_turn_with_no_tools_at_all_is_grounded():
    """A knowledge answer that needed nothing is complete, not incomplete."""
    root = _open("hello")
    assert tt.close_turn(root, usage={}) == T.GROUNDED


def test_an_aborted_turn_does_not_stay_running():
    """An orphan left `running` forever is the shape of the previous store's bug."""
    root = _open()
    assert tt.abort_turn(root, reason="JobCancelled: cancel requested") == T.CANCELLED
    assert tg.get(root).state == T.CANCELLED
    # Aborting twice is a no-op rather than an error.
    assert tt.abort_turn(root, reason="again") is None


def test_an_unexpected_failure_aborts_as_failed_not_cancelled():
    root = _open()
    assert tt.abort_turn(root, reason="RuntimeError: provider exploded") == T.FAILED


# ── a dependency cannot be attached after the fact ───────────────────────────

def test_a_dependency_cannot_be_added_to_a_finished_turn():
    """Otherwise the gate is walkable from behind: ground first, attach later."""
    root = _open()
    tt.record_operation(root, tool="read_file", ok=True,
                        conversation_id="c1", owner="o1")
    assert tt.close_turn(root, usage={}) == T.GROUNDED

    late = tg.create(T.CognitiveTask(conversation_id="c1", owner="o1"))
    with pytest.raises(T.TransitionRefused) as caught:
        tg.add_dependency(root, late.id)
    assert "settled" in str(caught.value)
    assert tg.audit_grounded_without_dependencies() == []


# ── the recorder must never cost a reader an answer ──────────────────────────

def test_the_recorder_swallows_a_broken_store(monkeypatch):
    """The one-directional trade, asserted.

    Losing a task row is an observability gap. Losing the turn is a defect. So every
    entry point returns `None` on failure instead of raising into `async_turns.run`.
    """
    def explode(*_a, **_k):
        raise RuntimeError("database is on fire")

    monkeypatch.setattr(tg, "create", explode)
    assert tt.open_turn(conversation_id="c1", owner="o1", message="m") is None
    assert tt.record_operation("tnope", tool="read_file", ok=True,
                               conversation_id="c1", owner="o1") is None

    monkeypatch.setattr(tg, "unsatisfied_dependencies", explode)
    assert tt.close_turn("tnope", usage={}) is None
    monkeypatch.setattr(tg, "get", explode)
    assert tt.abort_turn("tnope", reason="x") is None


def test_the_recorder_is_bounded_per_turn():
    """A pathological turn must not write a row the gate cannot evaluate."""
    root = _open()
    for _ in range(tt.MAX_OPERATIONS_PER_TURN):
        assert tt.record_operation(root, tool="read_file", ok=True,
                                   conversation_id="c1", owner="o1") is not None
    assert tt.record_operation(root, tool="read_file", ok=True,
                               conversation_id="c1", owner="o1") is None
    assert len(tg.children(root)) == tt.MAX_OPERATIONS_PER_TURN
    # Under the dependency ceiling, so the gate can still evaluate the turn.
    assert tt.MAX_OPERATIONS_PER_TURN < tg.MAX_DEPENDENCIES


# ── the wiring itself ────────────────────────────────────────────────────────

def test_the_durable_turn_path_is_what_calls_the_recorder():
    """The anti-vacuity check for the whole phase.

    F1's claim is that the store has a caller in the production path. If this import
    stops naming the recorder, the store is orphaned again and no other test here
    would notice.
    """
    from pathlib import Path

    source = Path(__file__).resolve().parents[1] / "app" / "async_turns.py"
    text = source.read_text(encoding="utf-8")
    for expected in ("turn_tasks.open_turn(", "turn_tasks.record_operation(",
                     "turn_tasks.close_turn(", "turn_tasks.abort_turn("):
        assert expected in text, (
            f"app/async_turns.py no longer calls {expected} — the task graph has no "
            "caller in the production path, which is the failure mode this phase "
            "exists to avoid")


def test_the_interactive_answer_path_is_untouched():
    """`DOC 01 §40` keeps `POST /ask` unchanged in this wave, and that is checkable."""
    from pathlib import Path

    brain_src = Path(__file__).resolve().parents[1] / "app" / "brain.py"
    assert "turn_tasks" not in brain_src.read_text(encoding="utf-8"), (
        "the agent loop must not record tasks in this wave: the durable path is the "
        "host, and a recorder in the streaming path can cost a reader an answer")
