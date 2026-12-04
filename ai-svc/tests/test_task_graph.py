"""The task graph, and proof that its completion gate refuses.

The previous plan store had a `status` column anything could set to anything, and the
data says what that cost: 144 of 253 plans marked done still held unfinished steps. So
the tests that matter here are the refusals, and each one is written to fail if the
refusal is removed.

Offline: no key, no workbook, no network.
"""
from __future__ import annotations

import pytest

from app.cognition import task_graph as tg
from app.cognition import types as T


def _task(**kw) -> T.CognitiveTask:
    kw.setdefault("conversation_id", "c1")
    kw.setdefault("owner", "o1")
    kw.setdefault("objective", "objective")
    return T.CognitiveTask(**kw)


# ── the state machine is closed ──────────────────────────────────────────────

def test_the_nine_states_are_the_nine_the_corpus_specifies():
    assert T.STATES == ("planned", "ready", "running", "grounded", "blocked",
                        "insufficient", "conflicted", "failed", "cancelled")
    assert T.TERMINAL_STATES == frozenset(
        {"grounded", "insufficient", "conflicted", "failed", "cancelled"})
    # The distinction the whole gate rests on: five states are terminal, one means the
    # obligation was met. Collapsing those is how unfinished work reads as done.
    assert T.SATISFIED_STATES == frozenset({"grounded"})
    assert T.SATISFIED_STATES < T.TERMINAL_STATES


def test_every_state_has_a_transition_entry():
    """A state missing from the table would be a state nothing can leave by accident."""
    assert set(T.ALLOWED_TRANSITIONS) == set(T.STATES)
    for state in T.TERMINAL_STATES:
        assert T.ALLOWED_TRANSITIONS[state] == frozenset(), (
            f"{state} is terminal and must have no outgoing transitions")
    for state, nxt in T.ALLOWED_TRANSITIONS.items():
        assert nxt <= set(T.STATES), f"{state} points at a state that does not exist"


def test_a_plan_cannot_skip_to_done():
    """The shape of the previous failure: a plan marked complete without being run."""
    task = tg.create(_task())
    with pytest.raises(T.TransitionRefused) as caught:
        tg.advance(task.id, T.GROUNDED)
    assert "planned -> grounded" in str(caught.value)


def test_a_terminal_task_stays_terminal():
    task = tg.create(_task())
    tg.advance(task.id, T.READY)
    tg.advance(task.id, T.RUNNING)
    tg.advance(task.id, T.FAILED, summary="tool refused")
    for target in (T.RUNNING, T.GROUNDED, T.READY):
        with pytest.raises(T.TransitionRefused) as caught:
            tg.advance(task.id, target)
        assert "terminal" in str(caught.value)


def test_an_unknown_state_is_refused_rather_than_stored():
    task = tg.create(_task())
    with pytest.raises(T.TransitionRefused):
        tg.advance(task.id, "done")          # the previous store's vocabulary
    assert tg.get(task.id).state == T.PLANNED


# ── the dependency gate ──────────────────────────────────────────────────────

def test_grounded_is_refused_while_a_dependency_is_unfinished():
    """The 56% case, as a test.

    Two tasks, one depending on the other. The dependent may run; it may not claim
    the obligation was met while its predecessor is still pending.
    """
    first = tg.create(_task(objective="read the cell"))
    second = tg.create(_task(objective="explain it", depends_on=(first.id,)))

    tg.advance(second.id, T.READY)
    tg.advance(second.id, T.RUNNING)

    with pytest.raises(T.DependencyNotSatisfied) as caught:
        tg.advance(second.id, T.GROUNDED)
    assert first.id in str(caught.value)
    assert tg.unsatisfied_dependencies(second.id) == (first.id,)

    # Satisfy the predecessor, and the same transition is now allowed.
    tg.advance(first.id, T.READY)
    tg.advance(first.id, T.RUNNING)
    tg.advance(first.id, T.GROUNDED)
    assert tg.unsatisfied_dependencies(second.id) == ()
    assert tg.advance(second.id, T.GROUNDED).state == T.GROUNDED


def test_a_dependency_that_ended_honestly_still_does_not_count_as_done():
    """`insufficient` is terminal and is NOT satisfied.

    A predecessor that reported it could not find the evidence ended correctly. A task
    built on it has not earned `grounded`, and treating every terminal state as success
    is the subtler version of the same bug.
    """
    first = tg.create(_task())
    second = tg.create(_task(depends_on=(first.id,)))
    tg.advance(first.id, T.READY)
    tg.advance(first.id, T.RUNNING)
    tg.advance(first.id, T.INSUFFICIENT, summary="no corpus passage covers it")

    tg.advance(second.id, T.READY)
    tg.advance(second.id, T.RUNNING)
    with pytest.raises(T.DependencyNotSatisfied):
        tg.advance(second.id, T.GROUNDED)
    # But it may end honestly itself.
    assert tg.advance(second.id, T.INSUFFICIENT).state == T.INSUFFICIENT


def test_a_task_with_no_dependencies_is_not_gated():
    task = tg.create(_task())
    tg.advance(task.id, T.READY)
    tg.advance(task.id, T.RUNNING)
    assert tg.advance(task.id, T.GROUNDED).state == T.GROUNDED


def test_a_dependency_on_a_task_that_does_not_exist_is_refused_at_write():
    """A gate cannot check an edge the store cannot see, so the edge is refused."""
    with pytest.raises(ValueError) as caught:
        tg.create(_task(depends_on=("tdoesnotexist",)))
    assert "do not exist" in str(caught.value)


def test_a_task_cannot_depend_on_itself():
    task = _task()
    with pytest.raises(ValueError) as caught:
        tg.create(_task(id=task.id, depends_on=(task.id,)))
    assert "itself" in str(caught.value)


# ── the audit half, which the write path cannot be ───────────────────────────

def test_the_audit_query_is_clean_on_a_healthy_graph():
    first = tg.create(_task())
    second = tg.create(_task(depends_on=(first.id,)))
    for t in (first, second):
        tg.advance(t.id, T.READY)
        tg.advance(t.id, T.RUNNING)
    tg.advance(first.id, T.GROUNDED)
    tg.advance(second.id, T.GROUNDED)
    assert tg.audit_grounded_without_dependencies() == []


def test_the_audit_query_finds_what_the_write_path_would_have_refused():
    """Proof the second half is independent of the first.

    A write path can be bypassed — by a migration, a manual repair, a future writer.
    So the invariant is also a query. This test bypasses `advance` with raw SQL,
    exactly as such a writer would, and the audit still finds it.
    """
    first = tg.create(_task(objective="predecessor"))
    second = tg.create(_task(objective="dependent", depends_on=(first.id,)))

    conn = tg._connect()
    conn.execute("UPDATE cognitive_tasks SET state = ? WHERE id = ?",
                 (T.GROUNDED, second.id))
    conn.commit()

    found = tg.audit_grounded_without_dependencies()
    assert len(found) == 1, found
    assert found[0] == {"task_id": second.id, "dependency": first.id,
                        "dependency_state": T.PLANNED}


def test_the_audit_query_reports_a_missing_dependency_row():
    """An edge whose target was deleted is unsatisfied, not absent."""
    first = tg.create(_task())
    second = tg.create(_task(depends_on=(first.id,)))
    conn = tg._connect()
    conn.execute("UPDATE cognitive_tasks SET state = ? WHERE id = ?",
                 (T.GROUNDED, second.id))
    conn.execute("DELETE FROM cognitive_tasks WHERE id = ?", (first.id,))
    conn.commit()
    found = tg.audit_grounded_without_dependencies()
    assert found and found[0]["dependency_state"] == "<missing>"


# ── evidence requirements ────────────────────────────────────────────────────

def test_a_requirement_counts_refs_in_its_own_lanes_only():
    """Five corpus passages do not add up to one exact recalculation."""
    req = T.EvidenceRequirement(
        name="modified_kpi", allowed_lanes=frozenset({"exact_recalc"}),
        min_count=1, exact_required=True)
    assert not req.satisfied_by(["corpus", "corpus", "corpus", "file_graph"])
    assert req.satisfied_by(["corpus", "exact_recalc"])


def test_a_requirement_with_no_lanes_is_unconstrained_but_still_counts():
    req = T.EvidenceRequirement(name="anything", min_count=2)
    assert not req.satisfied_by(["corpus"])
    assert req.satisfied_by(["corpus", "web"])


def test_unmet_requirements_name_themselves():
    task = _task(requirements=(
        T.EvidenceRequirement(name="current_value",
                              allowed_lanes=frozenset({"file_graph"})),
        T.EvidenceRequirement(name="the_limit",
                              allowed_lanes=frozenset({"corpus"})),
    ))
    assert task.unmet_requirements(["file_graph"]) == ("the_limit",)
    assert task.unmet_requirements(["file_graph", "corpus"]) == ()


def test_requirements_survive_the_round_trip():
    req = T.EvidenceRequirement(
        name="modified_kpi", allowed_lanes=frozenset({"exact_recalc", "derived"}),
        min_count=2, exact_required=True, freshness="P30D", scope="project")
    created = tg.create(_task(requirements=(req,)))
    read = tg.get(created.id)
    assert read is not None and len(read.requirements) == 1
    assert read.requirements[0] == req


# ── operators, refs, and the shape of the store ──────────────────────────────

def test_a_task_cannot_name_an_operator_outside_the_closed_algebra():
    with pytest.raises(KeyError):
        tg.create(_task(operator="RECALCULATE_EVERYTHING"))
    # And a real one is accepted, alias included.
    assert tg.create(_task(operator="EXACT_RECALC")).operator == "EXACT_RECALC"


def test_evidence_refs_accumulate_without_duplicating():
    task = tg.create(_task())
    tg.advance(task.id, T.READY)
    tg.advance(task.id, T.RUNNING, evidence_refs=["c1234567890", "c1234567890"])
    tg.advance(task.id, T.GROUNDED, evidence_refs=["cabcdefabcd", "c1234567890"])
    read = tg.get(task.id)
    assert read.evidence_refs == ("c1234567890", "cabcdefabcd")


def test_attempts_only_move_when_asked():
    task = tg.create(_task())
    tg.advance(task.id, T.READY)
    assert tg.get(task.id).attempts == 0
    tg.advance(task.id, T.RUNNING, bump_attempt=True)
    assert tg.get(task.id).attempts == 1


def test_tasks_are_readable_by_conversation_and_owner_scoped():
    mine = tg.create(_task(conversation_id="cA", owner="me"))
    tg.create(_task(conversation_id="cA", owner="someone_else"))
    tg.create(_task(conversation_id="cB", owner="me"))

    assert [t.id for t in tg.for_conversation("cA", owner="me")] == [mine.id]
    assert len(tg.for_conversation("cA")) == 2
    assert tg.for_conversation("cNothing") == []


def test_state_counts_answer_the_question_the_last_attempt_could_not():
    tg.create(_task())
    running = tg.create(_task())
    tg.advance(running.id, T.READY)
    tg.advance(running.id, T.RUNNING)
    counts = tg.state_counts()
    assert counts == {T.PLANNED: 1, T.RUNNING: 1}
    assert tg.state_counts("nope") == {}


def test_the_dependency_limit_counts_distinct_edges_not_repeats():
    """De-duplication happens first, so the limit is about edges the gate must join.

    The first version of this test asserted the wrong thing — it passed 36 entries
    over 3 distinct ids and expected a refusal — and then hid the mistake behind an
    `or` in the assertion. Both halves are now separate and neither can pass vacuously.
    """
    three = [tg.create(_task()) for _ in range(3)]
    repeated = tuple(p.id for p in three) * 12       # 36 entries, 3 distinct edges
    ok = tg.create(_task(depends_on=repeated))
    assert ok.depends_on == tuple(p.id for p in three), (
        "repeats must collapse to distinct edges, in first-seen order")

    over = [tg.create(_task()) for _ in range(tg.MAX_DEPENDENCIES + 1)]
    with pytest.raises(ValueError) as caught:
        tg.create(_task(depends_on=tuple(p.id for p in over)))
    assert str(tg.MAX_DEPENDENCIES) in str(caught.value)


def test_advancing_a_task_that_does_not_exist_raises_rather_than_creating_one():
    with pytest.raises(KeyError):
        tg.advance("tnope", T.READY)
