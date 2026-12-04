"""The F1 gate: every critical intent is representable without free-form hidden state.

`DOC 14` Wave 1 states the exit criterion in those words, and it is worth being precise
about what it means, because the loose reading is trivially satisfiable — anything can
be "represented" if the representation is allowed a free-text field.

What it means here: for each intent the platform must handle, the representation is
built **entirely out of closed vocabularies** — task states from `types.STATES`,
operators from the algebra of 34, evidence lanes from what `app.evidence` can mint —
and no decision is carried in prose. A field like `objective` is allowed to hold the
user's words, because it is a label; what is not allowed is for the *machine* to have
to parse prose in order to know what happens next.

That is exactly the property today's plan mode lacks. A plan is one markdown blob with
a status: the steps, their order and their dependencies exist only inside English, so
nothing can ask "is step 3 finished" without a language model. The 372-ledger corpus
shows the cost — 56% of completed plans held unfinished steps, and no query could have
said so.

Offline: no key, no workbook, no network, no model.
"""
from __future__ import annotations

import typing

import pytest

from app import evidence, tool_schemas
from app.cognition import operators as ops
from app.cognition import task_graph as tg
from app.cognition import types as T
from tests.agent_gold import GOLD

LIVE_LANES = frozenset(typing.get_args(evidence.Lane))
LIVE_TOOLS = frozenset(t["function"]["name"] for t in tool_schemas.TOOLS)


def _represent(row) -> str:
    """Build the task graph for one gold row and return the root id.

    One task per tool the intent requires, plus a root that depends on all of them,
    with the row's lane expectations as the root's evidence contract. Nothing here
    reads prose.
    """
    leaves = []
    for tool in row.expects_tools:
        operator = ops.for_tool(tool)
        leaf = tg.create(T.CognitiveTask(
            conversation_id=f"gold-{row.id}", owner="gold",
            objective=tool, kind="operation",
            operator=operator.name if operator else None))
        leaves.append(leaf.id)

    requirements = tuple(
        T.EvidenceRequirement(
            name=f"{lane}_evidence",
            allowed_lanes=frozenset({lane}),
            min_count=1,
            exact_required=(lane == "exact_recalc"))
        for lane in row.expects_lanes)

    root = tg.create(T.CognitiveTask(
        conversation_id=f"gold-{row.id}", owner="gold",
        objective=row.question, kind="turn",
        requirements=requirements))
    for leaf in leaves:
        tg.add_dependency(root.id, leaf)
    return root.id


@pytest.mark.parametrize("row", GOLD, ids=[r.id for r in GOLD])
def test_every_critical_intent_is_representable(row):
    """The Wave 1 gate, one gold row at a time."""
    root_id = _represent(row)
    root = tg.get(root_id)
    assert root is not None

    # Closed vocabularies, all the way down.
    assert root.state in T.STATES
    assert len(root.depends_on) == len(row.expects_tools)
    for dep_id in root.depends_on:
        dep = tg.get(dep_id)
        assert dep.state in T.STATES
        if dep.operator is not None:
            assert dep.operator in ops.names(), dep.operator
            assert dep.objective in LIVE_TOOLS
    for req in root.requirements:
        assert req.allowed_lanes <= LIVE_LANES, req
        assert req.min_count >= 1


@pytest.mark.parametrize("row", GOLD, ids=[r.id for r in GOLD])
def test_each_intent_reaches_a_terminal_state_through_the_machine(row):
    """Representable is not enough: the graph must be *drivable* to an end.

    A representation that cannot be advanced is the previous store again — a plan
    written and never moved. So every gold row is driven to a terminal state through
    the real transition table, with the real gate in the way.
    """
    root_id = _represent(row)
    for dep_id in tg.get(root_id).depends_on:
        tg.advance(dep_id, T.READY)
        tg.advance(dep_id, T.RUNNING)
        tg.advance(dep_id, T.GROUNDED)
    tg.advance(root_id, T.READY)
    tg.advance(root_id, T.RUNNING)
    assert tg.advance(root_id, T.GROUNDED).state == T.GROUNDED
    assert tg.audit_grounded_without_dependencies() == []


@pytest.mark.parametrize("row", [r for r in GOLD if r.expects_tools],
                         ids=[r.id for r in GOLD if r.expects_tools])
def test_an_unfinished_operation_blocks_the_intent(row):
    """And the gate is in the way for every one of them, not just in the abstract."""
    root_id = _represent(row)
    tg.advance(root_id, T.READY)
    tg.advance(root_id, T.RUNNING)
    with pytest.raises(T.DependencyNotSatisfied):
        tg.advance(root_id, T.GROUNDED)


def test_the_gate_is_measured_over_the_whole_gold_set():
    """The Wave 1 criterion is 100%, so the count is part of the assertion."""
    represented = 0
    for row in GOLD:
        _represent(row)
        represented += 1
    assert represented == len(GOLD) == 12, (
        f"represented {represented} of {len(GOLD)} critical intents; Wave 1's exit "
        "criterion is all of them")


def test_the_registered_job_types_are_representable_too():
    """Long-running work is an intent as much as a question is."""
    from app import job_types

    for name in job_types.known():
        task = tg.create(T.CognitiveTask(
            conversation_id="jobs", owner="gold", objective=name, kind="turn"))
        assert task.state in T.STATES
    assert set(job_types.known()) == {"design_search", "graph_compile",
                                      "web_research", "research_mission"}


# ── what "without free-form hidden state" rules out ──────────────────────────

def test_no_decision_is_carried_in_prose_on_the_task():
    """The fields a machine reads are typed; only labels hold words.

    `objective` and `result_summary` are prose and that is fine — they are what a
    human reads. Nothing in the control flow consults them: state, dependencies,
    operator and requirements are all that decide anything, and all four are closed.
    """
    task = tg.create(T.CognitiveTask(
        conversation_id="c", owner="o",
        objective="improve the wall U-value and tell me the new demand",
        operator="EXACT_RECALC",
        requirements=(T.EvidenceRequirement(
            name="modified_kpi", allowed_lanes=frozenset({"exact_recalc"}),
            exact_required=True),)))

    # The gate's decision is reachable with the prose fields blanked out.
    conn = tg._connect()
    conn.execute("UPDATE cognitive_tasks SET objective = '', result_summary = '' "
                 "WHERE id = ?", (task.id,))
    conn.commit()

    read = tg.get(task.id)
    assert read.objective == ""
    assert read.operator == "EXACT_RECALC"
    assert read.requirements[0].allowed_lanes == frozenset({"exact_recalc"})
    assert tg.unsatisfied_dependencies(task.id) == ()
    assert T.may_transition(read.state, T.READY) is True


def test_the_plan_blob_is_not_where_this_state_lives():
    """Plan mode's markdown is untouched, and is not load-bearing here.

    Today a plan is one string with a status: `brain.PLAN_KEYS` is
    `(plan, status, turn_id, at, decided_at, feedback)` and the steps live inside the
    English. This phase does not change that — `DOC 01 §40` keeps the answer path as
    it is — but it must not inherit it either, and the task graph has no free-text
    field that anything branches on.
    """
    from app import brain

    assert "plan" in brain.PLAN_KEYS and "status" in brain.PLAN_KEYS
    assert not any(k in brain.PLAN_KEYS for k in ("steps", "depends_on", "operator")), (
        "if plan mode grows structured steps, this test should be revisited rather "
        "than deleted: two step models would be worse than one")

    # The task dataclass carries no field a machine parses out of prose.
    import dataclasses
    prose_fields = {"objective", "result_summary"}
    typed = {f.name for f in dataclasses.fields(T.CognitiveTask)} - prose_fields
    assert {"state", "depends_on", "operator", "requirements"} <= typed
