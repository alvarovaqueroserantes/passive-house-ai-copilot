"""Shadow mode: what the solver would have planned, beside what the loop actually did.

`DOC 03 §13` R3 is explicit about the order — *"solver shadow mode: generates plan,
current agent still executes, compare trajectories"* — and `DOC 14` Wave 3 makes the
comparison the gate: the solver has to improve contract completion and reduce tool
misuse **without raising critical regressions**. Neither claim is available until there
is a measurement, and a measurement is not available until the two run side by side.

So nothing here decides anything. The turn is answered exactly as it was; afterwards,
the planner routes the same signals, the solver solves the same contract, and the
result is compared against the tools the loop actually called.

WHAT THE COMPARISON CAN AND CANNOT SAY

It can say: which route this turn was on, which obligations its evidence left open,
which operators the loop reached for that no obligation asked for, and what the
solver's plan would have cost against what the turn spent. Those are the numbers Wave
3's gate is written in.

It cannot say the solver was *right*. The loop answered and the shadow did not, so
agreement is evidence about the solver and disagreement is a question, not a verdict.
Anything stronger needs the gold set and a provider, which is machine B's row.

WHY IT EMITS `cognitive.route` AND `planner.decompose`

F2 declared twelve span names and emitted seven; those two were declared and unemitted
because nothing routed or decomposed yet. This is what makes them real, which is also
why F2 left them in the vocabulary rather than adding them later: a span name that
arrives with its first caller is a name nobody can query the history of.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

from .. import otel
from . import logical_form as lf
from . import operators as _ops
from . import planner as _planner
from . import solver as _solver

log = logging.getLogger("arx.cognition.shadow")


@dataclass(frozen=True)
class Comparison:
    """One turn, planned and observed."""

    route: str
    #: Obligations the turn's evidence left open, by name.
    unmet: tuple[str, ...] = ()
    #: Operators the solver would have run, in order.
    planned: tuple[str, ...] = ()
    #: Operators the loop actually ran, deduplicated, in first-call order.
    observed: tuple[str, ...] = ()
    #: Tools the loop called that map to no operator at all.
    unmapped_tools: tuple[str, ...] = ()
    planned_cost_s: float = 0.0
    #: Why the solver could not plan, when it could not.
    unsolvable: Optional[str] = None
    notes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def agreed(self) -> tuple[str, ...]:
        return tuple(op for op in self.planned if op in self.observed)

    @property
    def planned_not_run(self) -> tuple[str, ...]:
        """What the plan asked for and the loop never did.

        The interesting half for contract completion: an obligation whose operator was
        never run is an obligation the turn did not discharge, whatever it answered.
        """
        return tuple(op for op in self.planned if op not in self.observed)

    @property
    def run_not_planned(self) -> tuple[str, ...]:
        """What the loop did that no obligation asked for.

        Wave 3's "tool misuse" number, and it is a question rather than an accusation:
        the loop legitimately looks things up on the way, and the contract table may
        simply be missing an obligation. Which of the two it is, is what a gold set
        decides.
        """
        return tuple(op for op in self.observed if op not in self.planned)

    def summary(self) -> str:
        if self.unsolvable:
            return f"{self.route}: unsolvable ({self.unsolvable})"
        return (f"{self.route}: planned {len(self.planned)}, ran {len(self.observed)}, "
                f"agreed {len(self.agreed)}, unplanned {len(self.run_not_planned)}, "
                f"cost~{self.planned_cost_s}s")


def observed_operators(tool_names: Iterable[str]) -> tuple[tuple[str, ...],
                                                           tuple[str, ...]]:
    """Map the tools a turn called onto operators, keeping the unmapped ones visible.

    Six live tools belong to no operator — a memory write, a spill re-open, a
    deprecated export — and folding them into the nearest-looking one would make every
    comparison report a disagreement that is really a vocabulary gap.
    """
    mapped: list[str] = []
    unmapped: list[str] = []
    for name in tool_names:
        operator = _ops.for_tool(name)
        if operator is None:
            if name and name not in unmapped:
                unmapped.append(str(name))
            continue
        if operator.name not in mapped:
            mapped.append(operator.name)
    return tuple(mapped), tuple(unmapped)


def compare(*, intent_signals: Optional[dict[str, Any]], has_workbook: bool,
            tool_names: Iterable[str],
            admitted_lanes: Iterable[str]) -> Comparison:
    """Route, solve and compare. Pure: reads nothing, writes nothing, calls nothing."""
    route = _planner.route(intent_signals, has_workbook=has_workbook)
    plan = _planner.plan(route, admitted_lanes=admitted_lanes)
    observed, unmapped = observed_operators(tool_names)

    if plan.complete:
        # Not a failure. The turn discharged its contract, so there was nothing left to
        # plan — which is the outcome the whole programme is aiming at.
        return Comparison(
            route=route, observed=observed, unmapped_tools=unmapped,
            notes=("contract complete before planning",))

    try:
        form = _solver.solve(plan)
    except _solver.Unsolvable as exc:
        return Comparison(
            route=route, unmet=plan.unmet, observed=observed,
            unmapped_tools=unmapped, unsolvable=str(exc))

    return Comparison(
        route=route,
        unmet=plan.unmet,
        planned=form.ops,
        observed=observed,
        unmapped_tools=unmapped,
        planned_cost_s=lf.estimated_cost_s(form),
    )


def record(comparison: Comparison, *, turn_id: str = "", task_id: str = "") -> None:
    """Emit the shadow as two spans. Never raises — it is an observation.

    `cognitive.route` and `planner.decompose` were declared by F2 and emitted by
    nothing. This is their first caller.
    """
    try:
        otel.record(
            otel.ROUTE, turn_id=turn_id, task_id=task_id,
            **{"arx.task_intent": comparison.route})
        otel.record(
            otel.PLAN, turn_id=turn_id, task_id=task_id,
            count=len(comparison.planned),
            ms=None,
            state="unsolvable" if comparison.unsolvable else "planned",
            **{"arx.evidence_contract": ",".join(comparison.unmet) or "complete",
               "arx.task_intent": comparison.route})
    except Exception as exc:  # noqa: BLE001 — an observation cannot break a turn
        log.debug("shadow spans dropped (%s: %s)", type(exc).__name__, exc)
