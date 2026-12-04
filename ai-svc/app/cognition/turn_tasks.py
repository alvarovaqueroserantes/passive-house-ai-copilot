"""Record a durable turn as a task graph, from events that already happened.

THE CALLER THIS PHASE NEEDED

A store nothing writes is the failure this repository keeps repeating: the plan ledger
had no caller when it was deleted, and the jobs runner had no submission half for four
waves. So F1 does not ship a task graph and wait for F3's planner to use it.

The caller is the **durable** turn (`POST /ask/jobs`), deliberately not `POST /ask`.
`DOC 01 §40` keeps the interactive answer path unchanged in this wave, and the durable
path is the better host anyway: it already owns the whole event stream, already
checkpoints, already survives a restart, and its failure does not cost a reader their
answer mid-stream.

WHY THE EDGES ARE NOT SEQUENTIAL

The obvious move is to make each tool call depend on the previous one. That would be
fabrication. The 870 dependency edges in the previous store were written by the model
declaring a plan; observing that `check_compliance` ran after `read_file` says nothing
about whether it needed it. An invented edge would make the completion gate refuse
things for reasons that were never true, which is worse than having no gate.

The edge that *is* real: the turn's answer depends on every tool result admitted into
it. So the root turn task gains one dependency per operation as the operations appear,
and its own grounding is gated on all of them. When a tool fails, the turn cannot be
grounded — it ends `insufficient`, honestly, which is exactly the distinction 247
pending steps inside completed plans were missing.

WHAT THIS DOES NOT DO

It does not decide anything: no plan, no routing, no change to what the model is asked
or told. It is a recorder. And it never raises into the turn — see `record_*` below.
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from .. import otel
from ..settings import settings
from . import agents as _agents
from . import operators as _ops
from . import shadow as _shadow
from . import task_graph as _store
from . import types as T

log = logging.getLogger("arx.cognition.turn_tasks")

MAX_OPERATIONS_PER_TURN = 24
_SUMMARY_CHARS = 400


def _safe(what: str):
    """Swallow and log. A recorder must never be the reason an answer is lost.

    The store is a new table on the shared database, and the turn it observes is the
    product. If this module raises into `async_turns.run`, a reader loses an answer
    that was already computed and paid for — so every entry point below is wrapped and
    returns `None` on failure. The trade is deliberate and it is one-directional:
    losing a task row is an observability gap, losing the turn is a defect.
    """
    def decorate(fn):
        def wrapper(*args, **kwargs):
            try:
                return fn(*args, **kwargs)
            except Exception as exc:  # noqa: BLE001 — see the docstring
                log.warning("task graph: %s failed (%s: %s)",
                            what, type(exc).__name__, exc)
                return None
        wrapper.__name__ = fn.__name__
        wrapper.__doc__ = fn.__doc__
        return wrapper
    return decorate


@_safe("open turn")
def open_turn(*, conversation_id: str, owner: str, message: str,
              budget_s: Optional[float] = None) -> Optional[str]:
    """Create the root task for one durable turn and mark it running."""
    task = _store.create(T.CognitiveTask(
        conversation_id=conversation_id,
        owner=owner,
        objective=(message or "").strip()[:_store.MAX_OBJECTIVE],
        kind="turn",
        budget_s=budget_s,
    ))
    _store.advance(task.id, T.READY)
    _store.advance(task.id, T.RUNNING, bump_attempt=True)
    return task.id


@_safe("record operation")
def record_operation(root_id: str, *, tool: str, ok: bool,
                     conversation_id: str, owner: str,
                     refs: tuple[str, ...] = (),
                     detail: str = "", tool_args: Optional[dict] = None) -> Optional[str]:
    """Record one completed tool call as an operation, and hang it off the turn.

    `operator` is only set when the tool actually belongs to the algebra. Six live
    tools do not — a memory write, a spill re-open, a deprecated export — and labelling
    them with the nearest-looking operator would put a false `operator_id` on a span.
    A trace is worth less than nothing once it is confidently wrong.
    """
    if _at_operation_cap(root_id):
        return None
    operator = _ops.for_tool(tool, args=tool_args)
    # Which of the six specialists owns this operator (`DOC 15 §3`). A lookup, not a
    # decision: F9 enumerated the operator subset per agent, so the agent follows from
    # the operator that F1 was already recording. Six live tools map to no operator and
    # therefore to no agent, which is the same honest `None` as the operator itself.
    agent = _agents.agent_for(operator.name) if operator else None
    task = _store.create(T.CognitiveTask(
        conversation_id=conversation_id,
        owner=owner,
        objective=f"{tool}",
        kind="operation",
        parent_id=root_id,
        operator=operator.name if operator else None,
        operator_id=None,
        evidence_refs=tuple(refs),
    ))
    _store.advance(task.id, T.READY)
    _store.advance(task.id, T.RUNNING)
    # `task_id` is the second of the two ids `DOC 08 §3` requires a trace and the
    # record to share. It is what lets a span be joined to the row that says whether
    # the obligation was met — the join F2 exists to make possible.
    otel.record(otel.TASK, task_id=task.id, turn_id=root_id, tool_name=tool,
                ok=ok, operator=operator.name if operator else "none",
                agent=agent or "none",
                state=T.GROUNDED if ok else T.FAILED)
    if ok:
        _store.advance(task.id, T.GROUNDED, summary=detail[:_SUMMARY_CHARS],
                       evidence_refs=refs)
    else:
        # `failed` rather than `insufficient`: the tool errored, which is not the same
        # as looking and finding nothing. The previous store marked exactly one step
        # failed in 1,179, which is the sign of a status field nobody used.
        _store.advance(task.id, T.FAILED, summary=detail[:_SUMMARY_CHARS])
    _store.add_dependency(root_id, task.id)
    return task.id


def _at_operation_cap(root_id: str) -> bool:
    """A turn records a bounded number of operations.

    The loop's own ceilings make a long turn possible — twelve rounds, several calls a
    round — and the dependency limit is 32. Stopping at 24 leaves headroom and keeps a
    pathological turn from writing a row the gate cannot evaluate.
    """
    return len(_store.children(root_id)) >= MAX_OPERATIONS_PER_TURN


@_safe("shadow")
def record_shadow(root_id: str, *, intent_signals: Optional[dict[str, Any]],
                  has_workbook: bool, tool_names: tuple[str, ...],
                  admitted_lanes: tuple[str, ...]) -> Optional[str]:
    """Compare what the solver would have planned against what the turn did.

    `DOC 03 §13` R3: the solver runs in shadow while the current loop executes, and
    Wave 3's gate is the comparison. Nothing here changes the answer — by the time
    this runs the turn is already persisted.
    """
    comparison = _shadow.compare(
        intent_signals=intent_signals, has_workbook=has_workbook,
        tool_names=tool_names, admitted_lanes=admitted_lanes)
    _shadow.record(comparison, turn_id=root_id, task_id=root_id)
    log.info("shadow: %s", comparison.summary())
    _shadow_decisions(root_id, intent_signals=intent_signals,
                      has_workbook=has_workbook)
    return comparison.summary()


def _shadow_decisions(root_id: str, *, intent_signals: Optional[dict[str, Any]],
                      has_workbook: bool) -> None:
    """`DOC 18 §12` shadow + `DOC 18 §13` J2 route selection, hosted here and returning
    nothing.

    Still the place F3 put a shadow: it runs after the turn is persisted, it is wrapped
    by `@_safe`, and it is handed exactly the state J1/J2 need — the intent signals and
    whether there is a workbook. It hosts `_choose_route`, which records the decision
    shadow (`shadow_turn` owns the `PLATFORM_JEV_ENABLED`, reachability and sampling gates),
    decides the final route — the rule's, unless `PLATFORM_JEV_ROUTING` is on AND a promotion
    has made the threshold reachable AND the provider clears it — and traces the winner.

    It returns nothing to the caller, on purpose and unchanged from J1. The recorder
    runs after the answer is persisted, so the chosen route is audited, never applied to
    THIS turn — `tests/test_decision_models.py` asserts this host leaks no result to the
    turn. Acting on the route on the LIVE answer path is `brain.py`'s wiring, a human
    checkpoint deliberately not here — and `brain.py` may not import the decision
    contract at all.
    """
    # Unexpected route/recorder failures must reach the outer `_safe` wrapper.
    # The durable shadow child then records FAILED while the persisted turn stays
    # DONE; swallowing here would make a missing JEV observation look successful.
    _choose_route(root_id, intent_signals=intent_signals,
                  has_workbook=has_workbook)


def _choose_route(root_id: str, *, intent_signals: Optional[dict[str, Any]],
                  has_workbook: bool) -> str:
    """Decide the turn's FINAL route: the rule's, unless a promoted provider wins.

    The rule route (`cognition.planner.route`) is computed unconditionally and is the
    fallback in every branch. The decision shadow runs once — recording the comparison
    for the promotion pipeline and returning it — and, when `PLATFORM_JEV_ROUTING` is on and
    a `turn.route` promotion has made the threshold reachable, the provider's route is
    taken iff its confidence clears that threshold. Both routes and the winner are
    traced. Returns the chosen route.

    Invariant-safe: it selects a lane among options the code produced, never a number.
    With the flag off, this returns the rule route and does not even read the promoted
    threshold — behaviour is byte-for-byte today's.

    It runs inside `record_shadow`, AFTER the answer is persisted, so the choice does
    not change THIS turn's answer: it is the measured, audited selection the J2
    end-to-end comparison (`scripts/jev_route_compare.py`) grades before the effect is
    wired onto the live answer path, which is a human checkpoint and not in `brain.py`.
    """
    from . import planner as _planner

    rule_route = _planner.route(intent_signals, has_workbook=has_workbook)
    jev_route, jev_confidence = _decision_shadow_route(
        root_id, intent_signals=intent_signals, has_workbook=has_workbook)
    chosen, winner = select_route(
        rule_route=rule_route, jev_route=jev_route, jev_confidence=jev_confidence)
    _trace_route(root_id, rule_route=rule_route, jev_route=jev_route,
                 jev_confidence=jev_confidence, chosen=chosen, winner=winner)
    return chosen


def select_route(*, rule_route: str, jev_route: Optional[str],
                 jev_confidence: Optional[float]) -> tuple[str, str]:
    """Choose the final route, and say who won: `(chosen_route, "rule"|"jev")`.

    Pure and total, and the whole of the J2 selection rule in one place so the harness
    grades exactly what production runs. The rule is ALWAYS the fallback: the provider's
    route is taken only when `PLATFORM_JEV_ROUTING` is on, it actually answered, and
    `_acts_on_jev` finds its confidence clears the PROMOTED threshold.

    With the flag off the promoted threshold is never read — Python short-circuits `and`
    before `_acts_on_jev` — so this returns the rule route with no side effect, which is
    what keeps the flag-off path identical to today's. Invariant-safe: it selects among
    routes the caller already produced and never emits a number.
    """
    if (settings.JEV_ROUTING and jev_route is not None
            and _acts_on_jev(jev_confidence)):
        return jev_route, "jev"
    return rule_route, "rule"


def _acts_on_jev(confidence: Optional[float]) -> bool:
    """Whether the provider's `turn.route` confidence clears the PROMOTED threshold.

    `decide_action` is the policy's own three-band rule (`DOC 18 §9`), but the policy's
    frozen `auto_action_threshold` is `UNREACHABLE` and a promotion never edits it — it
    writes a version row that `promotion.active_threshold` reads (`DOC 18 §24` c12). So
    the band is evaluated against that promoted number: with no active promotion it is
    `UNREACHABLE`, and this is always False, which is why turning the flag on is inert
    until a promotion lands. This is the ONE reader of the promoted threshold under
    `app/`, and only `select_route`'s flag-gated branch calls it.
    """
    if confidence is None:
        return False
    from dataclasses import replace

    from ..decision_models import active_threshold, policy

    threshold = active_threshold("turn.route")
    if threshold > 1.0:
        return False
    promoted = replace(policy("turn.route"), auto_action_threshold=threshold)
    return promoted.decide_action(float(confidence)) == "act"


def _decision_shadow_route(root_id: str, *, intent_signals: Optional[dict[str, Any]],
                           has_workbook: bool) -> tuple[Optional[str], Optional[float]]:
    """Run the `turn.route` decision shadow once and read the provider's route back.

    The single place the provider is consulted for `turn.route`: `shadow_turn` records
    the comparison for the promotion pipeline (`DOC 18 §12`) AND returns it, so the J2
    selection reads the same answer rather than paying for a second call. Every gate
    lives inside `shadow_turn` — `PLATFORM_JEV_ENABLED`, provider reachability and sampling —
    so this is `(None, None)` on every offline run and whenever shadowing is off, which
    is what leaves the rule as the default.
    """
    from ..decision_models import ChoiceQuestion, policy, shadow_turn

    question = ChoiceQuestion("turn.route", policy("turn.route").allowed_options)
    state = {"has_workbook": bool(has_workbook),
             "intent_signals": dict(intent_signals or {})}
    for comparison in shadow_turn(turn_id=root_id, questions=[question], state=state):
        if (comparison.decision_id == "turn.route" and not comparison.error
                and comparison.jev_value is not None):
            return comparison.jev_value, comparison.jev_confidence
    return None, None


def _trace_route(root_id: str, *, rule_route: str, jev_route: Optional[str],
                 jev_confidence: Optional[float], chosen: str, winner: str) -> None:
    """Record which route won, and both candidates, for audit — never to the turn.

    The chosen route and the winner go on a `cognitive.route` span (the closed
    vocabulary's route name) keyed by `turn_id`; the rule route, the provider route and
    the confidence are in the same turn's `decision_shadow` row, so a reader joins the
    two on `turn_id`. The full line is also logged. `otel.record` never raises.
    """
    log.info("route: rule=%s jev=%s conf=%s -> chosen=%s (winner=%s)",
             rule_route, jev_route, jev_confidence, chosen, winner)
    otel.record(otel.ROUTE, turn_id=root_id, source=winner,
                **{"arx.task_intent": chosen})


@_safe("close turn")
def close_turn(root_id: str, *, usage: dict[str, Any],
               refs: tuple[str, ...] = ()) -> Optional[str]:
    """End the turn, and let the gate decide whether it may be grounded.

    This is where the phase earns its keep. The turn is only `grounded` if every
    operation it depended on was satisfied; otherwise the store refuses and the turn
    is recorded `insufficient` — the honest state, and the one the previous attempt
    had no way to express. Neither outcome changes the answer the reader already has.
    """
    unmet = _store.unsatisfied_dependencies(root_id)
    integrity = _integrity_summary(usage)
    otel.record(otel.VERIFY, task_id=root_id, count=len(unmet),
                state=T.INSUFFICIENT if unmet else T.GROUNDED)
    if unmet:
        task = _store.advance(
            root_id, T.INSUFFICIENT,
            summary=f"{len(unmet)} operation(s) unsatisfied; {integrity}",
            evidence_refs=refs)
        # Either outcome accumulated episodes, so either one may open a consolidation
        # window. A turn that ended `insufficient` is a turn whose memory still grew.
        _shadow_context(root_id)
        _maybe_consolidate(root_id)
        return task.state
    try:
        task = _store.advance(root_id, T.GROUNDED, summary=integrity,
                              evidence_refs=refs)
    except T.DependencyNotSatisfied:
        # Lost a race with a concurrently-recorded failure. The refusal is the correct
        # outcome, not an error to retry past.
        task = _store.advance(root_id, T.INSUFFICIENT, summary=integrity)
    _shadow_context(root_id)
    _maybe_consolidate(root_id)
    return task.state


def _shadow_context(root_id: str) -> None:
    """Assemble the context this turn would have had, and use none of it.

    The third shadow in this repository, after F3's plan and J1's decision, and for
    the reason both of those exist: the comparison is what you need **before** you
    are allowed to change behaviour. #150 recorded that F7's context assembler had no
    caller at all, so nobody could say what it would inject or what it would cost —
    and wiring it for real changes every answer the platform gives, which is a phase
    with a measurement in front of it.

    This is that measurement. It runs after `close_turn` has already advanced the
    task, reads the four sources of `DOC 09 §9`, calls `assemble`, writes a row and
    returns nothing.

    It is also the first thing able to say **how empty Brain D is** as a dated
    number — candidates written against candidates retrievable — rather than as a
    claim argued from the absence of a caller.
    """
    try:
        from . import context_shadow

        task = _store.get(root_id)
        if task is None or not task.owner:
            return
        context_shadow.shadow_context(
            turn_id=root_id, owner=task.owner,
            scope=f"conv:{task.conversation_id}", signature=root_id)
    except Exception:  # pragma: no cover - the same rule as every entry point here
        log.warning("context shadow was not recorded", exc_info=True)


def _maybe_consolidate(root_id: str) -> None:
    """Submit sleep-time consolidation, but only when a trigger has actually fired.

    `DOC 09 §3` puts consolidation off the online path, so this does **not** run the
    passes: it does one cheap read of a counter row and submits a durable job when one
    of `DOC 09 §5`'s windows has opened. `write_amplification` is one of `DOC 09 §11`'s
    ten metrics, and a job per closing turn is that metric going the wrong way for
    nothing — nothing has changed enough to consolidate.

    The caller is already off the interactive path: `close_turn` is wired to
    `POST /ask/jobs` and deliberately never to `POST /ask`.
    """
    try:
        from .. import jobs_runner
        from . import consolidation as _consolidation

        task = _store.get(root_id)
        owner = (task.owner if task else "") or ""
        if not owner:
            return
        fired = _consolidation.due(owner=owner)
        if not fired:
            return
        trigger = fired[0]

        def _run() -> dict[str, Any]:
            result = _consolidation.consolidate(owner=owner, trigger=trigger)
            return {"run_id": result.run_id, "trigger": result.trigger,
                    "outcomes": result.counts, "notes": result.notes}

        jobs_runner.submit(
            jobs_runner.JOB_CONSOLIDATE_MEMORY, _run, owner=owner,
            lane=jobs_runner.LANE_HOUSEKEEPING,
            args={"trigger": trigger}, output_suffix=".json")
    except Exception:  # pragma: no cover - the same rule as every entry point here
        log.warning("consolidation was not scheduled", exc_info=True)


def _integrity_summary(usage: dict[str, Any]) -> str:
    """The counters the platform already publishes, as one line on the task."""
    keys = ("unresolved_citations", "citation_value_mismatches",
            # J4's, and it belongs beside the other two: a resolvable id is not a
            # true claim, and a figure with no id at all is neither.
            "unsupported_claims", "claim_verdict",
            "tool_failures", "refused_calls", "deadline_hit")
    parts = [f"{k}={usage.get(k)!r}" for k in keys if k in usage]
    return ", ".join(parts) or "no usage counters"


@_safe("abort turn")
def abort_turn(root_id: str, *, reason: str) -> Optional[str]:
    """Mark a turn cancelled or failed when it did not reach its own end."""
    task = _store.get(root_id)
    if task is None or T.is_terminal(task.state):
        return None
    target = T.CANCELLED if "cancel" in reason.lower() else T.FAILED
    return _store.advance(root_id, target, summary=reason[:_SUMMARY_CHARS]).state
