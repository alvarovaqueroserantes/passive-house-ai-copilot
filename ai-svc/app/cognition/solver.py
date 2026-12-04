"""The solver: obligations in, a typed plan out, cheapest path that satisfies them.

`DOC 03 §0`'s second half. The planner said *what must be proved*; this decides *which
typed operations prove it*, and `DOC 03 §11` gives the rule it optimises under:

> prefer the cheapest path that satisfies the contract — `READ_CELL` before
> `EXACT_RECALC`

That rule is not a preference here. An obligation declares the lanes that may satisfy
it, only some operators mint each lane, and among those the solver takes the cheapest
by the same measured cost classes the agent loop's affordability gate already uses. So
`READ_CELL` comes before `EXACT_RECALC` because 2 s is less than 55 s, not because a
comment says so — and when the obligation is `exact_recalc` the cheap path is not
eligible at all, which is the other half of the rule and the more important one.

TWO FILTERS, AND THEY ARE DIFFERENT IN KIND

A lane says which **authority** may answer. An obligation's `operators` say which
**question** the operator answers, and that field is not in `DOC 03 §4` — it was added
because a lane turned out to be too coarse to choose with. Six workbook operators mint
`file_graph`: asked for a computational path, a solver ranking on lane and price alone
picks `CHECK_COMPLIANCE`, which is cheap, in the right lane, and an answer about
criteria rather than about the path.

The same gap has a sharper form. `SEARCH_DESIGN` mints `exact_recalc` and its cost class
is `cheap` — because it returns a **job handle** rather than a number. On price alone it
wins every optimisation obligation and the plan never sees a KPI. Operators that behave
that way are marked `asynchronous` and excluded unless an obligation names one.

Both were found by running the solver over the five routes and reading what it chose,
which is the only reason they are not in it still.

WHAT IT CANNOT CHECK

Independence. `research` declares `min_count=2` for corroboration, and
`EvidenceRequirement.satisfied_by` counts refs **in the lane** — not distinct sources.
So two passages from one page satisfy it today. That is `CROSS_VALIDATE_CLAIM`'s job and
it is F6; until then the route is solvable in form and weaker in substance than
`DOC 06 §1`'s completion contract intends, and this paragraph is the honest version of
that rather than a `min_count` nobody reads.

WHAT IT DOES NOT DO

Execute. Decide authority — the lanes come from the contract. Or write a second Evidence
Ledger (`DOC 03 §12`): a step names the lanes that may discharge an obligation, and
whether a claim is citable stays the Ledger's question.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from . import logical_form as lf
from . import operators as _ops
from . import planner as _planner
from . import types as T
from .. import tool_schemas as _tool_schemas


class Unsolvable(ValueError):
    """No sequence of implemented operators discharges this contract."""


@dataclass(frozen=True)
class Choice:
    """One obligation and the operator picked for it, with the runners-up kept.

    `alternatives` is not decoration: it is what a later phase needs in order to say
    *the solver chose this and could have chosen that*, which is the comparison an
    optimisation lab runs. A choice with no recorded alternatives is a choice nobody
    can second-guess.
    """

    requirement: str
    operator: str
    cost_s: float
    alternatives: tuple[str, ...] = ()


def _cost_of(operator: _ops.Operator, *, warm: bool) -> float:
    """One operator's wall-clock price, from the same numbers the loop uses."""
    form = lf.LogicalForm(
        objective="_", steps=(lf.Step(id="s", op=operator.name),))
    return lf.estimated_cost_s(form, warm=warm)


def candidates_for(requirement: T.EvidenceRequirement, *,
                   warm: bool = False) -> tuple[_ops.Operator, ...]:
    """Implemented operators that can discharge this obligation, cheapest first.

    Four filters: implemented (an operator whose phase has not arrived is not a
    candidate however well it would fit), not asynchronous, in an allowed lane, and
    among the operators the obligation names. See the module docstring for why the
    last two are separate questions.
    """
    allowed = {n.strip().upper() for n in requirement.operators}
    out = []
    for operator in _ops.OPERATORS:
        if not operator.implemented:
            continue
        if not operator.mints_lanes:
            continue
        # Asynchronous operators return a job handle, not a result. They are `cheap`
        # for exactly that reason, so a cost ranking puts them first for obligations
        # they cannot discharge in the call. Excluded unless the obligation names one.
        if operator.asynchronous and operator.name not in allowed:
            continue
        if requirement.allowed_lanes and not (
                set(operator.mints_lanes) & requirement.allowed_lanes):
            continue
        # The lane says which AUTHORITY may answer; this says which QUESTION the
        # operator answers. Six operators mint `file_graph` and only two of them
        # return a computational path.
        if allowed and operator.name not in allowed:
            continue
        out.append(operator)
    # Cheapest first, then by name so the choice is reproducible rather than
    # dependent on registry order — a solver that picks differently on two runs
    # cannot be compared against itself.
    out.sort(key=lambda op: (_cost_of(op, warm=warm), op.name))
    return tuple(out)


def choose(requirement: T.EvidenceRequirement, *, warm: bool = False) -> Choice:
    """Pick the cheapest operator that can discharge one obligation."""
    options = candidates_for(requirement, warm=warm)
    if not options:
        raise Unsolvable(
            f"nothing implemented mints "
            f"{sorted(requirement.allowed_lanes) or 'any lane'} for requirement "
            f"{requirement.name!r}")
    best = options[0]
    return Choice(
        requirement=requirement.name,
        operator=best.name,
        cost_s=_cost_of(best, warm=warm),
        alternatives=tuple(op.name for op in options[1:]),
    )


def solve(plan: _planner.Plan, *, variables: Optional[dict] = None,
          warm: bool = False) -> lf.LogicalForm:
    """Turn one route's obligations into a validated plan.

    Every obligation becomes one step that claims it, so the contract check in
    `logical_form.validate` passes by construction — and still runs, because a check
    that only ever sees plans built to satisfy it is a check that will not notice the
    day something else builds one.

    Raises `Unsolvable` naming the obligation, rather than returning a plan whose
    second step cannot run.
    """
    if plan.complete:
        raise Unsolvable(
            f"{plan.intent}: the contract is already satisfied — there is nothing to "
            "solve, and a plan for it would spend a tool call to learn what the "
            "ledger knows")

    open_requirements = [plan.requirement(name) for name in plan.unmet]
    choices: list[Choice] = []
    for requirement in open_requirements:
        try:
            choices.append(choose(requirement, warm=warm))
        except Unsolvable as exc:
            raise Unsolvable(f"{plan.intent}: {exc}") from exc

    steps = []
    per_requirement = (variables or {}).get("concepts_by_requirement") or {}
    for index, choice in enumerate(choices, start=1):
        operator = _ops.get(choice.operator)
        requirement = plan.requirement(choice.requirement)
        explicit = per_requirement.get(choice.requirement)
        if explicit:
            concept_id = explicit
        elif choice.requirement == "the_limit":
            # This obligation is the standard's criterion, never the workbook KPI.
            concept_id = requirement.concept_id
        else:
            concept_id = ((variables or {}).get("concept")
                          or requirement.concept_id)
        if concept_id:
            from . import concepts as _concepts
            try:
                concept_id = _concepts.get(str(concept_id)).id
            except _concepts.UnknownConcept as exc:
                raise Unsolvable(
                    f"{operator.name}: unknown concept {concept_id!r}; declare or "
                    "resolve it before building this step") from exc
        # A contract carries its concept even while the solver is being used to
        # inspect an abstract plan without a concrete file or binding.
        has_binding_context = bool(
            (variables or {}).get("workbook_sha")
            or per_requirement.get(choice.requirement)
            or (variables or {}).get("concept"))
        steps.append(lf.Step(
            id=f"s{index}",
            op=operator.name,
            args=_args_for(operator, dict(variables or {}),
                           concept_id=str(concept_id or "") if has_binding_context else ""),
            emits=("rows",),
            requires=(choice.requirement,),
            concept_id=str(concept_id) if concept_id else None,
        ))

    form = lf.LogicalForm(
        objective=plan.intent,
        variables=dict(variables or {}),
        steps=tuple(steps),
    )
    # Validated against the OPEN obligations, not all of them: a requirement already
    # discharged must not be re-claimed, or the plan pays twice for evidence the turn
    # already holds. That is the `C3` gold row's failure — an 88-second recalculation
    # to learn what the ledger already knew.
    return lf.validate(form, requirements=tuple(open_requirements))


def _args_for(operator: _ops.Operator, variables: dict, *,
              concept_id: str = "") -> dict:
    """Fill schema-shaped arguments from the concept layer.

    F3 shipped `args={}` and said why: the operator could be chosen but the
    coordinates could not, because turning a word into a coordinate needs the concept
    layer. F4 is that layer, so this closes it.

    The rule is the same one the whole platform runs on: **an absent binding never
    produces a guessed coordinate.** `locate_concept` takes a `query` and returns
    candidates; it does not accept a concept id, and a candidate is not a reviewed
    binding. The solver cannot yet compose that lookup with a later read, so it refuses
    to return a plan whose selected operator cannot use the missing binding.

    Only workbook operators get a coordinate. A corpus operator gets the concept's own
    Brain B query, and the two are filled from different facets of the same resolution
    — which is the point of `DOC 15 §5` rather than a convenience.
    """
    if operator.name == "CHECK_COMPLIANCE":
        # The operator reads the workbook's full certification table; a single
        # coordinate is not part of its tool contract and would be ignored.
        return {"standard": str(variables.get("standard") or "file")}
    if operator.name == "EXACT_RECALC":
        changes = variables.get("changes")
        if not isinstance(changes, dict) or not changes:
            # Keep abstract capability inspection possible (`solvable_intents`),
            # but refuse to create an executable step once a real workbook scope
            # is attached. The runtime coordinator independently enforces this.
            if variables.get("workbook_sha"):
                raise Unsolvable(
                    "EXACT_RECALC requires an explicit, non-empty changes map; the "
                    "solver will not invent an intervention")
            return {}
        args = {"changes": dict(changes)}
        if variables.get("confirm_relabel") is not None:
            args["confirm_relabel"] = bool(variables["confirm_relabel"])
        return args

    if operator.name == "RETRIEVE_PROJECT_CONTEXT":
        return {"query_type": "project_context",
                "limit": max(1, min(int(variables.get("limit") or 12), 25))}

    concept_id = str(concept_id or variables.get("concept") or "").strip()
    if not concept_id:
        return {}

    from . import bindings as _bindings
    from . import concepts as _concepts

    try:
        resolution = _bindings.resolve(
            concept_id, workbook_sha=str(variables.get("workbook_sha") or ""),
            related_to=str(variables.get("relates_to") or ""))
    except _concepts.UnknownConcept as exc:
        # An explicit but unknown concept must not turn into a valid-looking step with
        # missing required arguments. A caller with no concept variable can still ask
        # for a skeleton plan; a caller that supplied one gets a named refusal.
        raise Unsolvable(
            f"{operator.name}: unknown concept {concept_id!r}; declare or resolve it "
            "before building this step") from exc

    if operator.name == "LOCATE_CONCEPT":
        # The tool's live schema requires `query`. Prefer the original user wording
        # when the caller has it; otherwise use the registry's human-facing name.
        query = str(variables.get("concept_query") or
                    _concepts.get(resolution.concept_id).canonical_name).strip()
        if not query:
            raise Unsolvable("LOCATE_CONCEPT: no query is available")
        return {"query": query}

    args: dict = {}
    if "file_graph" in operator.mints_lanes or "exact_recalc" in operator.mints_lanes:
        if resolution.brain_a:
            best = resolution.brain_a[0]
            schema = next((tool.get("function", {}).get("parameters", {})
                           for tool in _tool_schemas.TOOLS
                           if tool.get("function", {}).get("name") == operator.primary), {})
            properties = schema.get("properties") or {}
            if "coordinate" in properties:
                args["coordinate"] = best.coordinate
            elif "named_range" in properties and best.named_range:
                args["named_range"] = best.named_range
            elif operator.primary == "read_file":
                # This operator is the platform's whole-workbook briefing. Its
                # contract intentionally has no cell selector, so pass no invented
                # fields; the reviewed concept remains attached to the step.
                return {}
            else:
                raise Unsolvable(
                    f"{operator.name}: its tool schema cannot address the reviewed "
                    f"binding for {resolution.concept_id}")
        else:
            raise Unsolvable(
                f"{operator.name}: no reviewed workbook binding for "
                f"{resolution.concept_id}; locate and review a candidate, then bind "
                "it to this workbook before planning a read")
    elif "corpus" in operator.mints_lanes:
        args["query"] = resolution.brain_b_query
        if not args["query"]:
            raise Unsolvable(
                f"{operator.name}: concept {resolution.concept_id} has no corpus query")
    return args


def solvable_intents(*, warm: bool = False) -> tuple[str, ...]:
    """Routes whose whole contract can be discharged by what exists today."""
    out = []
    for intent in _planner.INTENTS:
        p = _planner.plan(intent)
        try:
            solve(p, warm=warm)
        except Unsolvable:
            continue
        out.append(intent)
    return tuple(out)


def explain(plan: _planner.Plan, *, warm: bool = False) -> str:
    """Why the solver would pick what it picks, for a trace or a shadow comparison."""
    lines = []
    for name in plan.unmet:
        requirement = plan.requirement(name)
        try:
            choice = choose(requirement, warm=warm)
        except Unsolvable as exc:
            lines.append(f"{name}: UNSOLVABLE ({exc})")
            continue
        alt = f" (over {', '.join(choice.alternatives)})" if choice.alternatives else ""
        lines.append(f"{name}: {choice.operator} @ {choice.cost_s}s{alt}")
    return " · ".join(lines)
