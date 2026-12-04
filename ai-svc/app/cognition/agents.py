"""The agent plane: six specialists, and the agent is a function of the operator.

`DOC 15 §3` names six — Workbook Intelligence, Standards, Research, Design, Knowledge
Curator, Synthesis — and `docs/cognitive-contracts.md §12` resolved the conflict between
that list and `DOC 01 §23`'s seven: the **Evidence Verifier is not an agent**. `DOC 01
§23.7` says why in its own words — *principalmente determinista*, and *no debería ser
simplemente otro LLM opinando sobre la respuesta*. It lives in the trust plane, it is
already built, and §7 below maps its eight checks onto the code that performs them.

`DOC 01 §23.1`'s Cognitive Orchestrator is not an agent either: it owns intent, the
planner, the task graph, the evidence contracts, delegation, the gap evaluation, the stop
condition and synthesis. An agent is what it delegates *to*.

WHY THE ROUTING NEEDS NO NEW DECISION

`DOC 03 §6`: *un agent puede ser el ejecutor especializado de un subconjunto de
operadores.* That subset is the thing `docs/cognitive-contracts.md §15` recorded as never
enumerated, and enumerating it is most of this module — because once it exists, **the
agent is a function of the operator** and F1's `CognitiveTask` already carries one. There
is no router to write, no classifier to train and nothing to get wrong at runtime:
`agent_for("EXACT_RECALC")` is a lookup.

`DOC 14` W9's rule falls out of the same fact: *no crear una "persona" por cada tool.*
Six agents own 34 operators over 35 tools, and a test pins the ratio.

WHAT THIS PHASE DOES NOT DO

It does not run them. `DOC 14` W9's gate is that **specialisation improves success and
efficiency against the single-loop baseline**, which is a live comparison against real
turns — money, a licensed workbook, the deployed machine. Building six executors whose
gate cannot run here would be six untested execution paths, so this phase builds the
**contracts**: what each agent may touch, what it may claim, what it must refuse, and
what a message between them looks like. The same order F3 used for the solver and F8 for
retrieval.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

from . import operators as _ops


class AgentError(ValueError):
    """A refused agent contract, with the reason named."""


#: The six of `DOC 15 §3`, in that order. Not seven: the Evidence Verifier is trust
#: plane, and not eight: the orchestrator is what delegates.
AGENTS: tuple[str, ...] = (
    "workbook_intelligence", "standards", "research", "design",
    "knowledge_curator", "synthesis",
)

#: `DOC 01 §23.1`. Named so a reader looking for it finds out why it is absent above.
ORCHESTRATOR = "cognitive_orchestrator"

#: `DOC 01 §23.7`. Deterministic, already built, and not a participant in the agent
#: plane — see `VERIFIER_CHECKS`.
VERIFIER = "evidence_verifier"


# ── the operator subset per agent, which is the open item this closes ──────

#: Operator → the agent that executes it. Every one of `DOC 03 §2`'s 34 is assigned, and
#: `validate()` refuses a registry where one is missing or claimed twice.
#:
#: The seven pure operators and `SEMANTIC_GRAPH_PATH` belong to **no agent**: they run
#: in the solver, in process, over evidence the turn already holds (`pure.py`). Giving
#: them an owner would imply a delegation that never happens.
_OWNER: dict[str, str] = {
    # Workbook Intelligence (`DOC 01 §23.2`): Brain A, and nothing else.
    "LOCATE_CONCEPT": "workbook_intelligence",
    "READ_CELL": "workbook_intelligence",
    "TRACE_BACKWARD": "workbook_intelligence",
    "TRACE_FORWARD": "workbook_intelligence",
    "KPI_BREAKDOWN": "workbook_intelligence",
    "FIND_LEVERS": "workbook_intelligence",
    "COMPARE_WORKBOOKS": "workbook_intelligence",
    "CHECK_COMPLIANCE": "workbook_intelligence",
    # Design / Optimization (`DOC 01 §23.3`): everything that writes a lever into a
    # copy and pays for a recalculation.
    "EXACT_RECALC": "design",
    "SWEEP": "design",
    "SEARCH_DESIGN": "design",
    # Standards / Domain (`DOC 01 §23.4`): Brain B and the reference data.
    "RETRIEVE_STANDARD": "standards",
    "LOOKUP_REFERENCE_DATA": "standards",
    "ATOMIC_FACT_RETRIEVAL": "standards",
    # Research (`DOC 01 §23.5`): egress, provenance, freshness.
    "SEARCH_WEB": "research",
    "OPEN_SOURCE": "research",
    "SPAWN_RESEARCH_MISSION": "research",
    "EXTRACT_CLAIMS": "research",
    "CROSS_VALIDATE_CLAIM": "research",
    # Knowledge Curator (`DOC 01 §23.6`): the temporal store, and it works in
    # background by preference.
    "RETRIEVE_PROJECT_CONTEXT": "knowledge_curator",
    "RETRIEVE_TEMPORAL_FACT": "knowledge_curator",
    "TRACE_FACT_HISTORY": "knowledge_curator",
    "FIND_CONTRADICTIONS": "knowledge_curator",
    # Brain D's three are the curator's too: `DOC 04 §13` says the curator or the
    # optimizer maintains Brain D offline, and `DOC 04` is explicit that Brain D needs
    # no resident Experience Agent of its own.
    "RETRIEVE_STRATEGY": "knowledge_curator",
    "RETRIEVE_RECOVERY": "knowledge_curator",
    "RETRIEVE_OPTIMIZATION_TIP": "knowledge_curator",
}

#: The operators no agent executes, with the reason. Kept as data rather than as an
#: absence, so `validate()` can tell "deliberately unowned" from "forgotten".
_UNOWNED: dict[str, str] = {
    "FILTER": "pure — runs in the solver over admitted evidence",
    "COMPARE": "pure — runs in the solver over admitted evidence",
    "GROUP": "pure — runs in the solver over admitted evidence",
    "RANK": "pure — runs in the solver over admitted evidence",
    "ARITHMETIC": "pure — runs in the solver and mints derived evidence with its inputs",
    "SET_DIFFERENCE": "pure — runs in the solver over admitted evidence",
    "CHECK_COMPLETENESS": "pure — it is the question the planner asks, not an answer",
    "SEMANTIC_GRAPH_PATH": "in-process over the prescribed relation table; mints no "
                           "lane, so there is nothing to delegate",
}


# ── the profile (`DOC 04 §13`) ─────────────────────────────────────────────

@dataclass(frozen=True)
class AgentProfile:
    """One agent's contract. Everything it may touch and everything it may claim.

    `may_claim` is the load-bearing field, and it is **derived** rather than declared:
    an agent may claim exactly the lanes its own operators mint. That is what turns
    `DOC 01 §23`'s per-agent prohibitions from prose into arithmetic — the Standards
    Agent *cannot* invent a workbook value because no operator it owns mints
    `file_graph`, and the Design Agent *cannot* publish a surrogate as exact because
    the only operators that mint `exact_recalc` are the three that pay LibreOffice for
    it.
    """

    name: str
    responsibilities: tuple[str, ...]
    #: The brains it reads. Vocabulary of `docs/cognitive-contracts.md`.
    brains: tuple[str, ...]
    operators: tuple[str, ...]
    #: What it must never do, in the document's own words.
    refusals: tuple[str, ...]
    #: Prompt sections from the deployed registry this agent's context would carry.
    #: Named rather than written: `DOC 04 §19`'s fourth gate is that nothing modifies
    #: runtime prompts automatically, and inventing new prompt text here would be a
    #: second prompt registry.
    prompt_sections: tuple[str, ...] = ()
    #: Background by preference (`DOC 01 §23.6`).
    background: bool = False

    @property
    def tools(self) -> tuple[str, ...]:
        """The tools its operators map onto. Derived, so it cannot drift."""
        out: list[str] = []
        for name in self.operators:
            out += list(_ops.tools_for(name))
        return tuple(dict.fromkeys(out))

    @property
    def may_claim(self) -> frozenset[str]:
        """The evidence lanes this agent's operators mint — and only those."""
        lanes: set[str] = set()
        for name in self.operators:
            lanes |= set(_ops.get(name).mints_lanes)
        return frozenset(lanes)

    @property
    def writes_workbook(self) -> bool:
        return any(_ops.get(n).writes_workbook for n in self.operators)

    @property
    def requires_web(self) -> bool:
        return any(_ops.get(n).requires_web for n in self.operators)


def _operators_of(agent: str) -> tuple[str, ...]:
    return tuple(name for name, owner in _OWNER.items() if owner == agent)


PROFILES: dict[str, AgentProfile] = {
    "workbook_intelligence": AgentProfile(
        name="workbook_intelligence",
        responsibilities=("locate concepts", "read values", "explain lineage",
                          "trace impact", "find levers", "audit integrity",
                          "compare workbooks"),
        brains=("A",),
        operators=_operators_of("workbook_intelligence"),
        refusals=("does not define BODYE norms — `DOC 01 §23.2`",),
        prompt_sections=("file_mode", "evidence"),
    ),
    "standards": AgentProfile(
        name="standards",
        responsibilities=("BODYE corpus", "reference data", "definitions",
                          "methodology", "certification"),
        brains=("B",),
        operators=_operators_of("standards"),
        refusals=("does not invent workbook values — `DOC 01 §23.4`",),
        prompt_sections=("knowledge", "evidence"),
    ),
    "research": AgentProfile(
        name="research",
        responsibilities=("web lookup", "research missions", "freshness",
                          "provenance", "candidate claims"),
        brains=("C",),
        operators=_operators_of("research"),
        refusals=(
            "a claim enters Brain C as a candidate, never as approved truth — "
            "`DOC 06 §8`",
            "the web is never promoted to authority on a standard — `DOC 13 §9`",
        ),
        prompt_sections=("web", "evidence"),
    ),
    "design": AgentProfile(
        name="design",
        responsibilities=("candidates", "sweeps", "design search", "scenarios",
                          "exact recalculation", "trade-offs"),
        brains=("A",),
        operators=_operators_of("design"),
        refusals=(
            "cannot publish a surrogate KPI as exact — `DOC 01 §23.3`",
            "may use heuristics to choose experiments, never to produce the outcome",
        ),
        prompt_sections=("plan_mode", "evidence"),
    ),
    "knowledge_curator": AgentProfile(
        name="knowledge_curator",
        responsibilities=("entity resolution", "aliases", "claims", "deduplication",
                          "contradictions", "temporal versioning",
                          "knowledge promotion", "semantic KG maintenance",
                          "Brain D upkeep"),
        brains=("C", "D"),
        operators=_operators_of("knowledge_curator"),
        refusals=(
            "global promotion is never autonomous — `DOC 02 §10`",
            "an experience never satisfies a factual evidence contract — `DOC 04 §19`",
        ),
        background=True,
    ),
    "synthesis": AgentProfile(
        name="synthesis",
        responsibilities=("build the answer from admitted evidence",),
        brains=(),
        # None. `DOC 15 §3`: *no hace retrieval ad hoc que el Task Graph no registre* —
        # an empty operator set is that sentence as a type. It reads the Ledger and
        # writes prose; every number in that prose came from somebody else's operator.
        operators=(),
        refusals=(
            "does no retrieval the Task Graph does not record — `DOC 15 §3`",
            "claims no lane of its own: an answer cites the evidence that was "
            "admitted, and synthesis admits none",
        ),
        prompt_sections=("answer", "evidence"),
    ),
}


#: `DOC 01 §23.7`'s eight checks, mapped onto the code that already performs them.
#: The verifier is *principalmente determinista* and it is not an agent, so this is an
#: inventory rather than a plan — and an honest one: two of the eight have no single
#: owner yet and say so.
VERIFIER_CHECKS: dict[str, str] = {
    "lanes": "evidence.EvidenceRef.lane, closed by the Literal in evidence.py",
    "refs": "brain._admit_refs and evidence.unresolved_computed_inputs",
    "scope": "identity + fs_policy + temporal._visible",
    "freshness": "research.is_stale — per class, inside a mission's coverage only; "
                 "a Brain C read does not check it (F6 left the lane open)",
    "authority": "temporal.prefers, per claim kind; and "
                 "audit_facts_claiming_absent_authority",
    "derived_inputs": "evidence.computed_ref refuses an empty input list; "
                      "pure.op_arithmetic returns a ref rather than a float",
    "exact_recalc_when_required": "EvidenceRequirement.exact_required, and "
                                  "verified_baseline in the toolkit",
    "conflicts": "temporal.contradictions — reported, never resolved by choosing",
}


# ── typed messages between agents (`DOC 01 §24`) ───────────────────────────

@dataclass(frozen=True)
class Finding:
    """One thing an agent established, with the refs that justify it.

    `evidence_refs` is ids only, exactly as `CognitiveTask.evidence_refs` is: the
    Ledger owns the refs, and a message carrying copies would be a second place a ref
    could exist with different contents.
    """

    concept_id: str
    relationship: str
    evidence_refs: tuple[str, ...] = ()
    note: str = ""


@dataclass(frozen=True)
class AgentReport:
    """What one agent hands back. `DOC 01 §24`'s contract, and it refuses prose.

    The document writes out what it is avoiding:

        Agent A: creo que...
        Agent B: estoy de acuerdo...

    and lists what the typed form buys: *validable, persistible, reproducible,
    auditable, fácil de testear, compatible con background work.* Every one of those is
    a property of a structure and none is a property of a paragraph.

    `status` reuses F1's nine task states rather than inventing a parallel vocabulary.
    A report is the outcome of a task; two enums for one thing drift, and F1 already
    paid for the closed transition table.
    """

    agent: str
    objective: str
    status: str
    findings: tuple[Finding, ...] = ()
    missing: tuple[str, ...] = ()
    next_actions: tuple[str, ...] = ()
    #: Ids of the tasks this report covers, so it joins to the graph and to a trace.
    task_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        from . import types as T

        if self.agent not in AGENTS:
            raise AgentError(f"{self.agent!r} is not one of the six agents")
        if self.status not in T.STATES:
            raise AgentError(
                f"{self.status!r} is not a task state; the nine of `DOC 01 §10` are "
                f"{sorted(T.STATES)}")
        if not self.objective.strip():
            raise AgentError("a report with no objective cannot be checked against one")
        if self.status == T.GROUNDED and not self.findings:
            raise AgentError(
                "a grounded report with no findings claims the work was satisfied and "
                "shows nothing for it")
        if self.status in (T.INSUFFICIENT, T.BLOCKED) and not self.missing:
            raise AgentError(
                f"a report that is {self.status} must name what is missing — that is "
                "the whole difference between it and a failure")
        for finding in self.findings:
            if not finding.concept_id.strip():
                raise AgentError("a finding about nothing is prose in a structure")

    def to_dict(self) -> dict[str, Any]:
        """The shape `DOC 01 §24` writes out, for persistence and for a span."""
        return {
            "agent": self.agent,
            "objective": self.objective,
            "status": self.status,
            "findings": [
                {"concept_id": f.concept_id, "relationship": f.relationship,
                 "evidence_refs": list(f.evidence_refs), "note": f.note}
                for f in self.findings],
            "missing": list(self.missing),
            "next_actions": list(self.next_actions),
            "task_ids": list(self.task_ids),
        }

    def json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True)


def check_report(report: AgentReport, *, admitted_lanes: Iterable[str]) -> tuple[str, ...]:
    """Whether a report's evidence is within what its agent may claim.

    Returns the violations, empty when there are none. This is the arithmetic form of
    `DOC 01 §23`'s per-agent prohibitions: a Standards Agent report resting on a
    `file_graph` ref is the *inventa valores del workbook* case, and it is caught by
    comparing lanes rather than by reading the prose.
    """
    allowed = profile(report.agent).may_claim
    violations: list[str] = []
    for lane in {str(lane) for lane in admitted_lanes}:
        if lane not in allowed:
            violations.append(
                f"{report.agent} rests on lane {lane!r}, which none of its operators "
                f"mints (it may claim {sorted(allowed) or 'nothing'})")
    if report.agent == "synthesis" and admitted_lanes:
        violations.append(
            "synthesis admits no evidence of its own — `DOC 15 §3`: it builds the "
            "answer from evidence already admitted, and does no retrieval the Task "
            "Graph does not record")
    return tuple(violations)


# ── routing: a lookup, not a decision ──────────────────────────────────────

def agent_for(operator: str) -> Optional[str]:
    """Which agent executes this operator. `None` when none does, by design.

    A lookup and not a classifier. `DOC 03 §6` makes the agent the specialised executor
    of a subset of operators, so once the subset is written down the routing is
    arithmetic — and a task already carries its operator since F1.
    """
    name = _ops.get(operator).name
    if name in _UNOWNED:
        return None
    return _OWNER.get(name)


def agent_for_task(task: Any) -> Optional[str]:
    """The agent that would own a `CognitiveTask`, from the operator it records."""
    operator = getattr(task, "operator", None)
    if not operator:
        return None
    try:
        return agent_for(str(operator))
    except KeyError:
        return None


def profile(agent: str) -> AgentProfile:
    if agent not in PROFILES:
        raise AgentError(
            f"{agent!r} is not an agent; the six of `DOC 15 §3` are {list(AGENTS)}. "
            f"The orchestrator ({ORCHESTRATOR}) delegates rather than executes, and "
            f"the verifier ({VERIFIER}) is deterministic and lives in the trust plane.")
    return PROFILES[agent]


def may_claim(agent: str, lane: str) -> bool:
    """Whether this agent could ever mint evidence in that lane.

    This is `DOC 01 §23`'s per-agent prohibitions made checkable. The Standards Agent
    does not *decide* to avoid inventing a workbook value — it owns no operator that
    mints `file_graph`, so it cannot.
    """
    return lane in profile(agent).may_claim


def validate() -> None:
    """Refuse a registry that lies. Called at import.

    Four ways it could: an operator owned by nobody and not declared unowned, an
    operator owned twice, an agent with no operators that is not Synthesis, or a
    profile naming an agent outside the six.
    """
    algebra = {op.name for op in _ops.OPERATORS}
    assigned = set(_OWNER) | set(_UNOWNED)

    missing = sorted(algebra - assigned)
    if missing:
        raise RuntimeError(
            f"{missing} belong to no agent and are not declared unowned. `DOC 03 §6` "
            "makes an agent the executor of a subset; an operator outside every "
            "subset is one nothing would run.")
    extra = sorted(assigned - algebra)
    if extra:
        raise RuntimeError(f"{extra} are not in the operator algebra")
    both = sorted(set(_OWNER) & set(_UNOWNED))
    if both:
        raise RuntimeError(f"{both} are both owned and declared unowned")

    for name, owner in _OWNER.items():
        if owner not in AGENTS:
            raise RuntimeError(f"{name} is owned by {owner!r}, which is not an agent")
    if set(PROFILES) != set(AGENTS):
        raise RuntimeError(
            f"profiles {sorted(PROFILES)} do not match the six agents {list(AGENTS)}")
    for agent, item in PROFILES.items():
        if item.name != agent:
            raise RuntimeError(f"profile {agent!r} is named {item.name!r}")
        if not item.operators and agent != "synthesis":
            raise RuntimeError(
                f"{agent} has no operators. Only Synthesis may — `DOC 15 §3`: it does "
                "no retrieval the Task Graph does not record.")
        # The profile and the mapping must agree, and this is not redundant with the
        # coverage check above. `PROFILES["synthesis"]` declares `operators=()` as a
        # literal — it is `DOC 15 §3`'s sentence as a type, not a derivation — so
        # moving an operator to `synthesis` in `_OWNER` left `agent_for` routing there
        # while `may_claim` said it claimed nothing. Two answers to one question, and
        # nothing noticed. Found by breaking the mapping on purpose.
        owned = set(_operators_of(agent))
        if set(item.operators) != owned:
            raise RuntimeError(
                f"{agent}'s profile lists {sorted(item.operators)} and the operator "
                f"mapping gives it {sorted(owned)}. A profile that disagrees with the "
                "routing means `agent_for` and `may_claim` answer differently about "
                "the same operator.")
        if not item.refusals:
            raise RuntimeError(
                f"{agent} names nothing it must not do. `DOC 01 §23` gives each agent "
                "a prohibition, and an agent with no boundary is a persona.")


validate()
