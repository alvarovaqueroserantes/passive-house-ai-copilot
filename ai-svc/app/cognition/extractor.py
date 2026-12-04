"""The Trajectory Intelligence Extractor: offline, read-only, and it injects nothing.

`DOC 04 §5` gives the pipeline and one rule:

    completed trajectory → segment by task → identify decision points →
    outcome attribution → extract candidate learnings → deduplicate →
    evaluation → approve / reject

    **Nunca bloquear la respuesta interactiva esperando a que se extraiga
    experiencia.**

`DOC 04 §18` calls this D2 — *extractor offline read-only: generar candidate tips sin
inyectarlos* — and that is exactly what this is. Nothing here is retrieved by a turn,
nothing here changes a prompt, and everything it writes lands as `candidate`.

WHY IT NEEDS NO MODEL

`DOC 04 §6`'s worked example is deterministic end to end:

    Decision D14: called web_search before inspect_thermal_bridges
    Outcome:      the tool layer refused external PSI research
    Learning:     for supplier PSI research, inspect the workbook's junction groups first

Every part of that is already in F1's task graph. `record_operation` writes one row per
tool call with the tool's name, whether it succeeded, and — for a failure —
`detail=str(event.get("code") …)`, which is the evidence error code. A failed operation
followed by a successful one **is** the attribution; nothing has to be inferred, which
is why `DOC 04 §3`'s eighth exclusion (*una reflexión de un LLM no validada*) cannot
arise here.

It is also why the learnings are content-free by construction: they name tools and
error codes, never numbers. A tip that said *the target is 0.45* would trip
`experience.content_refusals`, and this extractor has nothing to put there.

WHAT IT DELIBERATELY DOES NOT EXTRACT

Recovery only. `DOC 14` W8's initial activation is *sólo recovery skills en tareas de
bajo riesgo*, and the other four classes of `DOC 04 §2` each need something this cannot
see: a strategy tip needs to know the turn was *good*, which is the evaluation;
an optimization tip needs a cost comparison against an alternative nobody ran;
a safety constraint needs a repeated pattern across turns; a research heuristic needs
missions to compare. Each is named in `NOT_EXTRACTED` with what it would need.
"""
from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

from . import experience as _xp
from . import types as T

log = logging.getLogger("arx.cognition.extractor")

#: Evidence error code → one of `DOC 04 §14`'s eleven classes.
#:
#: Partial on purpose, and the same discipline F3's recovery table used: the platform
#: emits 26 codes and this maps the ones whose class is unambiguous. An unmapped code
#: becomes `DEAD_END` when nothing recovered it and `RECOVERY_SUCCESS` when something
#: did, which are the two the trajectory itself proves.
_CODE_CLASS: dict[str, str] = {
    "OWNER_SCOPE": "ROUTING_ERROR",
    "FS_SANDBOX_DENIED": "ROUTING_ERROR",
    "WEB_DISABLED": "ROUTING_ERROR",
    "WEB_UNAVAILABLE": "RESEARCH_SOURCE_FAILURE",
    "NOT_OBSERVED": "RESEARCH_SOURCE_FAILURE",
    "VALUE_INVALID": "BAD_ARGUMENT",
    "UNKNOWN_TARGET": "BAD_ARGUMENT",
    "AMBIGUOUS_TARGET": "TOOL_SELECTION_ERROR",
    "NO_WORKBOOK": "MISSING_EVIDENCE",
    "RECALC_UNVERIFIED": "MISSING_EVIDENCE",
    "TOOL_TIMEOUT": "DEAD_END",
}

#: The four classes of `DOC 04 §2` this extractor does not produce, and what each needs.
NOT_EXTRACTED: dict[str, str] = {
    "strategy_tip": "needs to know the turn was good, which is the evaluation "
                    "(`DOC 04 §8`) rather than anything in the trajectory",
    "optimization_tip": "needs a cost comparison against an alternative nobody ran",
    "safety_constraint_learned": "needs the same weak-evidence pattern across several "
                                 "turns; one occurrence is not `DOC 09 §7`'s *se "
                                 "repite*",
    "research_heuristic": "needs missions to compare, which is `DOC 06 §16` and F6's "
                          "gold sets on the deployed machine",
}


@dataclass(frozen=True)
class Decision:
    """One decision point inside a trajectory (`DOC 04 §5`, `§6`)."""

    task_id: str
    tool: str
    ok: bool
    code: str
    at: float


@dataclass(frozen=True)
class Learning:
    """A candidate learning, before anything stores it."""

    type: str
    signature: str
    strategy: tuple[str, ...]
    anti_pattern: tuple[str, ...]
    conditions: dict[str, Any]
    provenance: tuple[_xp.Provenance, ...]
    scope: str = "turn"


@dataclass(frozen=True)
class Extraction:
    """What one run of the extractor found, and what it declined to look for."""

    trajectories: int = 0
    decisions: int = 0
    learnings: tuple[Learning, ...] = ()
    stored: tuple[str, ...] = ()
    skipped: tuple[dict[str, str], ...] = ()
    not_extracted: dict[str, str] = field(default_factory=lambda: dict(NOT_EXTRACTED))


def decisions_of(root_id: str) -> tuple[Decision, ...]:
    """The decision points of one turn, in the order they happened.

    A tool call is a decision: the model chose that tool, with those arguments, at that
    moment. `DOC 04 §4` is explicit that this is the point of building on the task
    graph — Brain D learns about *decisiones de ejecución reales*, not conversational
    text.
    """
    from . import task_graph as _store

    out: list[Decision] = []
    for child_id in _store.children(root_id):
        task = _store.get(child_id)
        if task is None or task.kind != "operation":
            continue
        out.append(Decision(
            task_id=task.id, tool=task.objective or "",
            ok=task.state == T.GROUNDED,
            code=(task.result_summary or "").strip(),
            at=task.created_at))
    return tuple(sorted(out, key=lambda d: d.at))


def _error_class(code: str, *, recovered: bool) -> str:
    if code in _CODE_CLASS:
        return _CODE_CLASS[code]
    return "RECOVERY_SUCCESS" if recovered else "DEAD_END"


def recoveries(root_id: str, *, intent: str = "") -> tuple[Learning, ...]:
    """Every failure in this turn that a later call recovered from.

    The pattern `DOC 04 §6` describes, read straight off the graph: a failed tool, then
    a different tool that worked. The learning names both — *try the one that worked
    first* — and it carries the failure's code so `retrieve` can find it by the failure
    that actually happened (`DOC 04 §14`).

    A failure followed by the **same** tool succeeding is not a recovery: that is a
    retry, the loop already owns retries, and a tip saying *try again* is advice nobody
    needs. A failure with nothing after it is a dead end and produces no learning here,
    because the trajectory contains no strategy to record.
    """
    steps = decisions_of(root_id)
    learnings: list[Learning] = []
    for index, step in enumerate(steps):
        if step.ok or not step.tool:
            continue
        later = [s for s in steps[index + 1:] if s.ok and s.tool and s.tool != step.tool]
        if not later:
            continue
        rescue = later[0]
        code = step.code or "UNKNOWN"
        signature = _xp.trigger_signature(
            error_class=_error_class(code, recovered=True),
            error_code=code if code != "UNKNOWN" else "",
            tool=step.tool, intent=intent)
        learnings.append(Learning(
            type="recovery_tip",
            signature=signature,
            strategy=(
                f"when {step.tool} fails with {code}, use {rescue.tool} instead",
                f"reach for {rescue.tool} before {step.tool} in this situation",
            ),
            anti_pattern=(f"calling {step.tool} first when {code} is likely",),
            conditions={"requires_tools": [rescue.tool], "failed_tool": step.tool,
                        "error_code": code},
            provenance=(_xp.Provenance(
                experience_id="", trajectory_id=root_id, task_id=step.task_id,
                decision_event_id=step.task_id,
                outcome=f"{step.tool} refused with {code}; {rescue.tool} succeeded",
                # Adjacency in one turn is strong evidence and not proof: the model may
                # have reached for the second tool for an unrelated reason. Stated as a
                # number rather than as certainty, and `DOC 04 §8` makes a benchmark
                # decide either way.
                attribution_confidence=0.7),),
            scope=intent or "turn",
        ))
    return tuple(learnings)


def extract(*, owner: str, conversation_id: str = "", limit: int = 50,
            store: bool = True) -> Extraction:
    """Run the extractor over this owner's completed turns.

    Read-only over the task graph, write-only into `experience_items` as candidates.
    It never touches a prompt, never returns anything a turn consumes, and can be run
    at any time because it holds no lock the answer path needs.

    Duplicate learnings — the same signature and the same strategy — are merged into
    one experience with both trajectories in its provenance, which is `DOC 04 §5`'s
    *deduplicate / merge* step and what makes `DOC 09 §7`'s *se repite* countable.
    """
    from . import task_graph as _store

    _xp.init_db()
    turns = [t for t in _store.turns(owner=owner, limit=limit)
             if not conversation_id or t.conversation_id == conversation_id]

    decisions = 0
    found: list[Learning] = []
    skipped: list[dict[str, str]] = []
    for turn in turns:
        if not T.is_terminal(turn.state):
            skipped.append({"trajectory_id": turn.id,
                            "reason": f"still {turn.state} — `DOC 04 §5` extracts "
                                      "from a *completed* trajectory"})
            continue
        steps = decisions_of(turn.id)
        decisions += len(steps)
        _shadow_triage(turn.id, steps)
        found += list(recoveries(turn.id, intent=turn.objective[:40]))

    # Merge by (signature, strategy): one experience, many trajectories.
    merged: dict[tuple[str, tuple[str, ...]], Learning] = {}
    for learning in found:
        key = (learning.signature, learning.strategy)
        if key in merged:
            previous = merged[key]
            merged[key] = Learning(
                type=previous.type, signature=previous.signature,
                strategy=previous.strategy, anti_pattern=previous.anti_pattern,
                conditions=previous.conditions,
                provenance=previous.provenance + learning.provenance,
                scope=previous.scope)
        else:
            merged[key] = learning

    stored: list[str] = []
    if store:
        for learning in merged.values():
            try:
                stored.append(_xp.record(
                    _xp.Experience(
                        id="", type=learning.type, scope=learning.scope,
                        signature=learning.signature, strategy=learning.strategy,
                        anti_pattern=learning.anti_pattern,
                        conditions=learning.conditions, owner=owner,
                        created_from_version=_version(),
                        successes=len(learning.provenance)),
                    provenance=learning.provenance))
            except _xp.ExperienceError as exc:
                skipped.append({"signature": learning.signature, "reason": str(exc)})

    return Extraction(
        trajectories=len(turns), decisions=decisions,
        learnings=tuple(merged.values()), stored=tuple(stored),
        skipped=tuple(skipped))


def _shadow_triage(turn_id: str, steps: "tuple[Decision, ...]") -> None:
    """`DOC 18 §7.10`'s trajectory triage, beside the extractor, changing nothing.

    J3's production caller, and it is here because here is the only place a decision
    can be shadowed at **zero risk to an answer**: `extract` is offline by
    construction (`DOC 04 §5` — *nunca bloquear la respuesta interactiva*), it holds
    no lock the answer path needs, and it already walks exactly the trajectory the
    decision is about.

    It returns nothing, and `tests/test_j3_fabric.py` asserts that the result is
    neither returned nor assigned. A triage whose answer could be read is one commit
    away from gating the extractor, and that is J3's gate rather than J3.

    Three gates run before anything is spent, all inside `shadow_turn`: the feature
    flag, whether the provider is reachable, and sampling. With `PLATFORM_JEV_ENABLED`
    false — the default — this is one attribute read per turn.
    """
    try:
        from ..decision_models import BooleanQuestion, shadow_turn

        failures = [s for s in steps if not s.ok and s.tool]
        rescued = any(
            any(later.ok and later.tool and later.tool != step.tool
                for later in steps[steps.index(step) + 1:])
            for step in failures)
        shadow_turn(
            turn_id=turn_id,
            questions=[BooleanQuestion("experience.deep_reflection",
                                       "worth deep reflection")],
            state={"has_failure": bool(failures),
                   "recovered_by_a_different_tool": rescued,
                   "error_code": (failures[0].code or "") if failures else "",
                   "steps": len(steps)})
    except Exception:  # pragma: no cover - a shadow never costs the extractor a turn
        log.warning("trajectory triage shadow was not recorded", exc_info=True)


def _version() -> str:
    """Which build produced a learning (`DOC 04 §7`'s `created_from_version`).

    The tool catalogue's fingerprint, because that is what a skill's validity actually
    depends on: `DOC 04 §12` says a tool change sends affected skills to
    `needs_revalidation`, and a version string that did not move when a schema moved
    would make that rule unenforceable.
    """
    try:
        from .. import tool_schemas
        names = ",".join(sorted(t["function"]["name"]
                                for t in tool_schemas.TOOLS))
        import hashlib
        return "tools:" + hashlib.sha256(names.encode("utf-8")).hexdigest()[:12]
    except Exception:  # pragma: no cover - a version is not worth an exception
        return "unknown"
