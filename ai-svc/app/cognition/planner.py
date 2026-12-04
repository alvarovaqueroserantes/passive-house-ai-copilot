"""The evidence-gap planner: what would this question have to prove?

`DOC 03 §0` splits the work in two. The planner asks *what evidence is missing*; the
solver asks *what typed operations can obtain it*. This module is the first half, and
`DOC 13 §4` is explicit that these are layers rather than alternatives — PIKE is not
chosen instead of KAG.

WHY IT IS DETERMINISTIC

The obvious build is an LLM that proposes obligations. That is the wrong first version,
for three reasons and none of them is caution:

1. **It would be unverifiable here.** A planner that needs a provider cannot be tested
   on the machine that writes it, so its behaviour would be a claim until someone ran
   it somewhere else with money.
2. **`DOC 03 §13` orders it this way.** R1 is the operator registry, R2 is evidence
   contracts for high-value routes, and only R3 is the solver in shadow. Contracts
   before the thing that fills them.
3. **A deterministic planner is the baseline an LLM one has to beat.** `DOC 05 §8`
   names task decomposition as optimisation target D; without a measured predecessor
   that comparison has nothing on the left-hand side.

So the contracts are declared, per intent, and the planner reads the intent the
platform already classifies. The contract table is the interesting artefact here — it
is where the platform's doctrine about authority becomes machine-readable.

WHAT IT DOES NOT DO

Decide steps. Call anything. Touch the answer path. `plan()` returns obligations; a
turn that never runs them is a turn that never changes.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Optional

from . import pure
from . import types as T

#: The five rollout routes in `DOC 14` plus the explicit Brain C project-history route:
#: explanation → compliance → cross-source → research → optimization.
#: Optimization is last because it is the one that spends a recalculation.
INTENTS: tuple[str, ...] = (
    "explanation", "compliance", "cross_source", "project_context", "research",
    "optimization",
)


def _req(name: str, *lanes: str, by: tuple[str, ...] = (), exact: bool = False,
         min_count: int = 1, concept_id: str | None = None) -> T.EvidenceRequirement:
    return T.EvidenceRequirement(
        name=name, allowed_lanes=frozenset(lanes), min_count=min_count,
        exact_required=exact, operators=by, concept_id=concept_id)


#: What each route must prove. This table is doctrine expressed as types.
#:
#: The compliance row is the one worth reading twice. It carries THREE obligations, not
#: two, because a compliance answer makes two different claims: what this file's value
#: is and what the standard requires. `check_compliance` reads the workbook's own
#: criteria cells — so the verdict is `file_graph` — but a limit printed by a file tool
#: is never the source of that limit, and only the corpus may cite the standard. A
#: contract with one merged "limit" obligation would let a workbook cell answer a
#: question about BODYE, which is the exact flattening the platform refuses elsewhere.
#: Each obligation also names the operators that may discharge it, because a lane is
#: too coarse to choose with: six workbook operators mint `file_graph` and they answer
#: different questions. Cost breaks ties inside the named set.
CONTRACTS: dict[str, tuple[T.EvidenceRequirement, ...]] = {
    "explanation": (
        _req("current_value", "file_graph", by=("READ_CELL", "KPI_BREAKDOWN"),
             concept_id="phpp.heating_demand"),
        # The path, not the value. `TRACE_BACKWARD` walks the workbook's own formula
        # graph; `KPI_BREAKDOWN` returns the whole contributor table in one call, which
        # answers the same obligation at the same price.
        _req("computational_path", "file_graph",
             by=("TRACE_BACKWARD", "KPI_BREAKDOWN"),
             concept_id="phpp.heating_demand"),
    ),
    "compliance": (
        _req("current_value", "file_graph", by=("READ_CELL", "KPI_BREAKDOWN"),
             concept_id="phpp.heating_demand"),
        _req("verdict", "file_graph", by=("CHECK_COMPLIANCE",),
             concept_id="phpp.heating_demand"),
        _req("the_limit", "corpus", by=("RETRIEVE_STANDARD",),
             concept_id="phpp.heating_demand_limit"),
    ),
    "cross_source": (
        _req("current_value", "file_graph", by=("READ_CELL", "KPI_BREAKDOWN"),
             concept_id="phpp.heating_demand"),
        _req("the_limit", "corpus", by=("RETRIEVE_STANDARD",),
             concept_id="phpp.heating_demand_limit"),
    ),
    "project_context": (
        _req("recorded_project_context", "project_context",
             by=("RETRIEVE_PROJECT_CONTEXT",)),
    ),
    "research": (
        _req("external_claim", "web", by=("SEARCH_WEB", "OPEN_SOURCE")),
        # Two independent sources, which is `DOC 06 §1`'s completion contract stated
        # as a type rather than as a habit.
        _req("corroboration", "web", by=("OPEN_SOURCE",), min_count=2),
    ),
    "optimization": (
        # `exact_recalc` and nothing else, and named operators on top of that: the
        # cheapest thing that mints this lane is `SEARCH_DESIGN`, which is cheap
        # BECAUSE it returns a job handle instead of a number. Ranking on price alone
        # picks it and the plan never sees a KPI.
        _req("modified_kpi", "exact_recalc", by=("EXACT_RECALC", "SWEEP"), exact=True,
             concept_id="phpp.heating_demand"),
    ),
}


@dataclass(frozen=True)
class Plan:
    """One route's obligations, and what is still missing of them."""

    intent: str
    requirements: tuple[T.EvidenceRequirement, ...]
    unmet: tuple[str, ...] = ()

    @property
    def complete(self) -> bool:
        return not self.unmet

    def requirement(self, name: str) -> T.EvidenceRequirement:
        for r in self.requirements:
            if r.name == name:
                return r
        raise KeyError(f"{self.intent} has no requirement {name!r}")


def route(intent_signals: Optional[dict[str, Any]], *, has_workbook: bool) -> str:
    """Which route this turn is on, from the signals the platform already classifies.

    Reads `brain.classify_turn_intent`'s output rather than re-classifying. That
    classifier is keyword matching and its replacement is `DOC 18 §7.1`'s work, not
    this module's — reading it here means one classifier to improve later instead of
    two that can disagree.

    The order of these tests is the routing decision, and it is not alphabetical:
    optimization outranks compliance because "improve this and tell me the new demand"
    is a measurement request that happens to mention a criterion, and answering it from
    the criteria cells would skip the recalculation the question is actually asking for.
    The full precedence with a workbook is: optimization → research → comparison →
    compliance → explanation. Comparison sits AHEAD of compliance because "how far is
    my n50 from the standard's limit?" relates a result to the standard (cross_source)
    even though it names a limit, whereas "does my n50 pass the 0.6 ACH limit?" asks a
    pass/fail verdict (compliance) — the classifier sets `comparison` on the first and
    `certification_intent` on the second, and where a phrasing sets both, comparison
    wins by this ordering.
    """
    signals = dict(intent_signals or {})

    if signals.get("project_context") or signals.get("project_history"):
        return "project_context"

    if not has_workbook:
        # With no file there is nothing to explain or recalculate. A question is either
        # about the standard or about the world.
        return "research" if signals.get("web_requested") else "cross_source"

    if signals.get("optimization"):
        return "optimization"
    if signals.get("supplier_research") or signals.get("web_requested"):
        return "research"
    if signals.get("comparison"):
        # A workbook question that asks to relate a result to the standard,
        # a recommendation or a typical building needs both the file and the
        # corpus — that is cross_source, not a plain explanation.
        return "cross_source"
    if signals.get("certification_intent"):
        return "compliance"
    return "explanation"


def plan(intent: str, *, admitted_lanes: Iterable[str] = ()) -> Plan:
    """The obligations for `intent`, and which of them the evidence so far leaves open.

    The gap is computed by `pure.op_check_completeness`, the same operator a plan may
    call as a step. One implementation, so the planner's idea of "complete" and the
    solver's cannot drift.
    """
    if intent not in CONTRACTS:
        raise KeyError(
            f"no contract for intent {intent!r}; the routes are {list(CONTRACTS)}")
    requirements = CONTRACTS[intent]
    gap = pure.op_check_completeness(admitted_lanes, requirements=requirements)
    return Plan(intent=intent, requirements=requirements,
                unmet=tuple(gap["unmet"]))


def replan(current: Plan, *, admitted_lanes: Iterable[str]) -> Plan:
    """Re-evaluate the same obligations against evidence gathered since.

    This is the loop of `DOC 03 §5`: the gap is described, the planner proposes against
    it, and the contract is re-checked. Deliberately **not** a rewrite — the same
    requirements are re-measured. A planner that changed its own contract when it could
    not meet it would be marking its own homework, which is the shape of the previous
    store's 56%.
    """
    return plan(current.intent, admitted_lanes=admitted_lanes)


def describe_gap(p: Plan) -> str:
    """The gap in words, for a trace attribute or a turn's own explanation."""
    if p.complete:
        return f"{p.intent}: contract complete"
    detail = ", ".join(
        f"{name} (needs {'|'.join(sorted(p.requirement(name).allowed_lanes)) or 'any'})"
        for name in p.unmet)
    return f"{p.intent}: missing {detail}"
