"""The plan body, as a typed structure rather than prose.

WHY A STRUCTURE AND NOT A STRING

The platform already has a plan: `exit_plan_mode` takes markdown, and a conversation
stores it with a status. The steps, their order and their dependencies exist only inside
English, so nothing can ask *is step 3 finished* without a language model, and nothing
can ask *does this plan even cover the obligation* at all.

F1 measured what that costs. The plan store deleted in September left 372 ledgers
behind: 364 used step dependencies — 870 edges — and 144 of the 253 marked `done` still
held steps at `pending`. The model plans in a DAG and nothing checked the DAG.

So a `LogicalForm` is validated, and the validation is the point. `validate()` refuses:

  * an operator outside the closed algebra of 34 (`DOC 03 §2`);
  * an operator with no implementation yet, naming the phase that owns it — a plan that
    plans for F5 today is a plan that cannot run;
  * a reference to a step that does not exist, or to one declared *later*;
  * a duplicate step id;
  * a cycle;
  * a plan whose `requires` do not line up with the contract it is meant to discharge.

That last one is the one with teeth, and it is what `DOC 03 §4` means by a contract
being an output type rather than a hope: a task does not finish because the model
believes it is done, it finishes because the obligations are covered.

WHAT THIS IS NOT

Not a planner — nothing here decides what the steps should be. Not an executor. And not
a second Evidence Ledger (`DOC 03 §12`): a step declares which lanes may satisfy an
obligation; whether a claim is citable stays the Ledger's question alone.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

from . import operators as _ops
from . import types as T

#: `$step_id.emit_name`, or `$variable`. The only reference syntax a plan may use,
#: because a plan that can name anything can name something nobody validated.
REF = re.compile(r"^\$([A-Za-z_][\w-]*)(?:\.([A-Za-z_]\w*))?$")

MAX_STEPS = 24
MAX_ARG_CHARS = 2000


class InvalidForm(ValueError):
    """A plan the solver refuses to execute, with the reason named."""


@dataclass(frozen=True)
class Step:
    """One typed operation in a plan.

    `emits` is what later steps may reference. Declaring it is not bookkeeping: it is
    what lets a reference be validated before anything runs, instead of failing
    halfway through a plan that has already spent a recalculation.
    """

    id: str
    op: str
    args: dict[str, Any] = field(default_factory=dict)
    emits: tuple[str, ...] = ()
    #: Names of evidence requirements this step is meant to discharge.
    requires: tuple[str, ...] = ()
    #: Domain concept attached to this obligation, independent of other steps.
    concept_id: Optional[str] = None

    @property
    def operator(self) -> _ops.Operator:
        return _ops.get(self.op)


@dataclass(frozen=True)
class LogicalForm:
    """A whole plan: an objective, its inputs, and the steps that discharge it."""

    objective: str
    variables: dict[str, Any] = field(default_factory=dict)
    steps: tuple[Step, ...] = ()

    def step(self, step_id: str) -> Step:
        for s in self.steps:
            if s.id == step_id:
                return s
        raise KeyError(f"no step {step_id!r}")

    @property
    def ops(self) -> tuple[str, ...]:
        return tuple(s.op for s in self.steps)

    def writes_workbook(self) -> bool:
        """Whether any step would write. What the plan gate has to know first."""
        return any(s.operator.writes_workbook for s in self.steps)

    def requires_web(self) -> bool:
        return any(s.operator.requires_web for s in self.steps)


def _refs_in(value: Any) -> list[tuple[str, Optional[str]]]:
    """Every `$step.emit` reference inside an argument, at any nesting depth."""
    found: list[tuple[str, Optional[str]]] = []
    if isinstance(value, str):
        m = REF.match(value.strip())
        if m:
            found.append((m.group(1), m.group(2)))
    elif isinstance(value, dict):
        for v in value.values():
            found.extend(_refs_in(v))
    elif isinstance(value, (list, tuple)):
        for v in value:
            found.extend(_refs_in(v))
    return found


def validate(form: LogicalForm,
             *, requirements: Iterable[T.EvidenceRequirement] = ()) -> LogicalForm:
    """Refuse a plan that cannot run, or that would not discharge its contract.

    Returns the form so a caller can write `form = validate(form)` and be sure the
    thing it holds afterwards was checked.
    """
    if not form.steps:
        raise InvalidForm("a plan with no steps discharges nothing")
    if len(form.steps) > MAX_STEPS:
        raise InvalidForm(
            f"{len(form.steps)} steps exceeds the {MAX_STEPS} this solver will run; "
            "the measured corpus had a maximum of seven")

    seen: dict[str, Step] = {}
    for step in form.steps:
        if step.id in seen:
            raise InvalidForm(f"duplicate step id {step.id!r}")

        # The operator must exist AND be runnable. An alias resolves; a name outside
        # the algebra, or a control-plane step like SYNTHESIZE, raises from `get`.
        try:
            operator = _ops.get(step.op)
        except KeyError as exc:
            raise InvalidForm(f"step {step.id}: {exc}") from exc
        if not operator.implemented and operator.family != "pure":
            # Name the BLOCKER, not the phase. This read `operator.owner_phase or 'a
            # later phase'` until the nine blocked operators had their phase cleared —
            # and once cleared, every one of them would have refused with "it belongs
            # to a later phase", which is both vaguer than before and wrong: they are
            # waiting on a decision nobody has taken or a pipeline nobody has wired.
            # `BLOCKED` is written to be read, so the refusal carries it whole.
            why = _ops.BLOCKED.get(operator.name) or (
                f"it belongs to {operator.owner_phase}" if operator.owner_phase
                else "no phase owes it and no blocker is recorded, which is itself "
                     "the thing to fix")
            raise InvalidForm(
                f"step {step.id} uses {operator.name}, which has no implementation "
                f"yet: {why} A plan that plans for a capability the platform does not "
                "have is a plan that cannot run.")

        for target, emit in _refs_in(step.args):
            if target in form.variables:
                continue
            if target not in seen:
                # Covers both "does not exist" and "declared later": `seen` holds only
                # the steps above this one, which is what makes a cycle impossible by
                # construction rather than by a graph walk.
                raise InvalidForm(
                    f"step {step.id} references ${target}, which is not a variable "
                    f"and is not an earlier step (earlier: {list(seen)})")
            if emit is not None and emit not in seen[target].emits:
                raise InvalidForm(
                    f"step {step.id} references ${target}.{emit}, but step {target} "
                    f"emits {list(seen[target].emits)}")

        if len(str(step.args)) > MAX_ARG_CHARS:
            raise InvalidForm(f"step {step.id}: arguments are too large to validate")
        seen[step.id] = step

    _check_contract(form, tuple(requirements))
    return form


def _check_contract(form: LogicalForm,
                    requirements: tuple[T.EvidenceRequirement, ...]) -> None:
    """Every obligation is claimed by a step, and every claim is of a real obligation.

    Both directions, because either alone is a hole. A plan missing an obligation would
    run and finish and leave the contract unmet — the 56% case from the previous store,
    arriving one layer earlier. A plan claiming an obligation nobody asked for is a
    typo that would otherwise pass as coverage.
    """
    if not requirements:
        return
    wanted = {r.name for r in requirements}
    claimed: set[str] = set()
    for step in form.steps:
        claimed.update(step.requires)

    # Both faults are accumulated rather than raised on the first. A plan with a typo
    # has TWO problems — an obligation nobody covers and a name nobody asked for — and
    # they are the same typo. Reporting only the missing one sends a reader looking for
    # a step to add, when the step is already there and misspelt.
    faults: list[str] = []
    unclaimed = sorted(wanted - claimed)
    if unclaimed:
        faults.append(
            f"no step discharges {unclaimed}; the contract would still be unmet when "
            "the plan finished")

    unknown = sorted(claimed - wanted)
    if unknown:
        faults.append(
            f"steps claim requirements the contract does not have: {unknown} "
            f"(contract: {sorted(wanted)})")

    if faults:
        raise InvalidForm(" · ".join(faults))

    # And a lane check, which is the part a name comparison cannot do: a step may only
    # claim an obligation its own operator can actually satisfy. `RETRIEVE_STANDARD`
    # mints `corpus`, so it cannot discharge a requirement whose lanes are
    # `{exact_recalc}` however confidently the plan says it does. This is the same
    # rule the platform already enforces when it refuses to let a file tool be the
    # source of a standard's limit.
    by_name = {r.name: r for r in requirements}
    for step in form.steps:
        for name in step.requires:
            req = by_name[name]
            if not req.allowed_lanes:
                continue
            mints = set(step.operator.mints_lanes)
            if mints and not (mints & req.allowed_lanes):
                raise InvalidForm(
                    f"step {step.id} claims {name!r}, which allows lanes "
                    f"{sorted(req.allowed_lanes)}, but {step.op} mints "
                    f"{sorted(mints)} — it cannot discharge that obligation")


def estimated_cost_s(form: LogicalForm, *, warm: bool = False) -> float:
    """What this plan would cost in wall-clock seconds, from the declared classes.

    Read from `settings` rather than hard-coded, because those numbers are measured and
    the affordability gate in the agent loop already prices tools off them. Two
    estimates that disagree would be worse than one.
    """
    from ..settings import settings
    from .. import tool_schemas

    per_class = {
        "cheap": float(settings.BRAIN_TOOL_COST_DEFAULT_S),
        "scan": float(settings.BRAIN_SCAN_COST_S),
        "compile": float(settings.BRAIN_COMPILE_COST_S),
        "recalc": float(settings.BRAIN_RECALC_COST_WARM_S if warm
                        else settings.BRAIN_RECALC_COST_S),
        "sweep": float(settings.BRAIN_SWEEP_COST_WARM_S if warm
                       else settings.BRAIN_SWEEP_COST_S),
    }
    total = 0.0
    for step in form.steps:
        primary = step.operator.primary
        if primary is None:
            continue          # a pure operator runs in-process; its cost is noise
        total += per_class.get(tool_schemas.cost_class(primary),
                               float(settings.BRAIN_TOOL_COST_DEFAULT_S))
    return round(total, 1)


def describe(form: LogicalForm) -> str:
    """One line per step, for a trace attribute or a failure message."""
    return "; ".join(
        f"{s.id}:{s.op}" + (f"->{'+'.join(s.emits)}" if s.emits else "")
        for s in form.steps)
