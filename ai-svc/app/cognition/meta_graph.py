"""The Meta Agent Graph: the architecture of cognition, derived rather than authored.

`DOC 10 §0`: model the cognitive architecture as a **meta graph separated from every
knowledge graph**, so a failure can be attributed to a component instead of answered by
optimising a global prompt.

`DOC 10 §1` and `DOC 13 §3` insist on the separation, and by now this tree has all five:

    Formula DAG          exact computational dependency inside one workbook
    Semantic KG          domain concepts and their prescribed relations   (F4)
    Temporal Context     facts with validity, and episodes                (F5)
    Meta Agent Graph     the architecture of cognition                    here
    Causal Graph         hypotheses and mechanisms                        (F14)

**Never infer one edge type from another.** A `USES` edge here says one component
invokes another; it says nothing about a formula, a concept or a fact.

WHY IT IS DERIVED

An authored architecture graph is a second description of the system, and a second
description drifts from the first on the next commit. So every node comes from a
registry that already exists and is already tested:

    Agent            <- cognition.agents.AGENTS                     (F9)
    Tool             <- tool_schemas.TOOLS                          deployed
    PromptPolicy     <- prompts.SECTIONS                            deployed
    Router           <- the three routers, named explicitly
    Workflow         <- job_types.known() + planner.CONTRACTS       (F1, F3)
    EvidenceContract <- planner.CONTRACTS                           (F3)
    Skill            <- the `skills` table                          (F8)
    Evaluator        <- tests/benchmark_families.py                 (F0)

That is `DOC 10 §13`'s TPGO1 — *represent the current cognitive architecture as
metadata* — and it means the graph cannot be stale while the tests are green.

WHAT THE PHASE IS FOR

`DOC 10 §5`: **attribution before optimisation.** Decide whether the failure was
routing, the planner, the operator mapping, the tool implementation, retrieval, memory
or synthesis — *y sólo después proponer cambio*, because *esto evita arreglar con prompts
un bug de código.*

And `§12`'s six architecture invariants, which are the gate: a lint pass over the derived
graph that either holds or names what does not.

WHAT IT MAY NOT DO

`DOC 10 §13`: **no autonomous production mutation.** Nothing here writes a prompt, a
policy or a configuration. `§9`: *no inyectar meta-optimization advice a agentes
normales* — optimisation experience is kept apart from runtime experience, and F8's store
holds only the second kind.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

from .. import sqlite_store
from ..settings import settings

_lock = threading.Lock()
_conn: sqlite3.Connection | None = None


class MetaGraphError(ValueError):
    """A refused node, edge or attribution, with the reason named."""


#: `DOC 10 §0`'s eight node types, verbatim.
NODE_TYPES: tuple[str, ...] = (
    "Agent", "PromptPolicy", "Tool", "Router", "Workflow", "EvidenceContract",
    "Skill", "Evaluator",
)

#: `DOC 10 §2`'s five relations.
RELATIONS: tuple[str, ...] = ("USES", "DELEGATES", "POLICY", "TOOL", "EVALUATED_BY")

#: `DOC 10 §5`'s seven attribution categories, in the order the document asks them.
ATTRIBUTIONS: tuple[str, ...] = (
    "routing", "planner", "operator_mapping", "tool_implementation", "retrieval",
    "memory", "synthesis",
)

#: `DOC 10 §3`. What a meta-optimiser may propose a change to, and what it may not.
OPTIMIZABLE_NODES: tuple[str, ...] = (
    "PromptPolicy", "Router", "Agent", "Skill",
)
FROZEN_CONCERNS: tuple[str, ...] = (
    "security policy", "evidence admission", "workbook writer constraints",
    "owner scope", "numerical formulas", "standard definitions",
)


@dataclass(frozen=True)
class Node:
    """One architecture component (`DOC 10 §10`).

    `config_hash` is what makes a release comparable: `§7` wants a versioned snapshot
    so *which nodes and edges changed between releases* is answerable, and a node
    without a hash can only be compared by name.
    """

    id: str
    type: str
    version: str = ""
    config_hash: str = ""
    status: str = "active"
    #: Where it comes from, so a reader can check the derivation.
    source: str = ""

    def __post_init__(self) -> None:
        if self.type not in NODE_TYPES:
            raise MetaGraphError(
                f"{self.type!r} is not a node type; the eight of `DOC 10 §0` are "
                f"{list(NODE_TYPES)}")
        if not self.id.strip():
            raise MetaGraphError("a node with no id cannot be an edge's endpoint")

    @property
    def optimizable(self) -> bool:
        return self.type in OPTIMIZABLE_NODES


@dataclass(frozen=True)
class Edge:
    """One relation between two components."""

    source: str
    relation: str
    target: str

    def __post_init__(self) -> None:
        if self.relation not in RELATIONS:
            raise MetaGraphError(
                f"{self.relation!r} is not a relation; the five of `DOC 10 §2` are "
                f"{list(RELATIONS)}")
        if self.source == self.target:
            raise MetaGraphError(f"{self.source!r} cannot relate to itself")


@dataclass(frozen=True)
class Graph:
    """A snapshot of the architecture. Immutable, hashable, comparable."""

    nodes: tuple[Node, ...]
    edges: tuple[Edge, ...]
    taken_at: float = 0.0

    def node(self, node_id: str) -> Optional[Node]:
        for item in self.nodes:
            if item.id == node_id:
                return item
        return None

    def of_type(self, node_type: str) -> tuple[Node, ...]:
        return tuple(n for n in self.nodes if n.type == node_type)

    def out(self, node_id: str, relation: str = "") -> tuple[Edge, ...]:
        return tuple(e for e in self.edges
                     if e.source == node_id and (not relation or e.relation == relation))

    def into(self, node_id: str, relation: str = "") -> tuple[Edge, ...]:
        return tuple(e for e in self.edges
                     if e.target == node_id and (not relation or e.relation == relation))

    @property
    def fingerprint(self) -> str:
        import hashlib
        seed = json.dumps({
            "nodes": sorted((n.id, n.type, n.config_hash) for n in self.nodes),
            "edges": sorted((e.source, e.relation, e.target) for e in self.edges),
        }, sort_keys=True)
        return hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16]


def _digest(text: str, *, chars: int = 12) -> str:
    import hashlib
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:chars]


# ── the derivation (`DOC 10 §13` TPGO1) ───────────────────────────────────

#: The three routers this platform actually has, named because a router is a *decision*
#: and the code that makes one is not discoverable by shape. Each is a real callable.
ROUTERS: dict[str, str] = {
    "IntentRouter": "brain.classify_turn_intent",
    "AgentRouter": "cognition.agents.agent_for",
    "RetrievalRouter": "cognition.event_memory.route",
}


def derive() -> Graph:
    """Build the graph from the registries. Reads only; writes nothing.

    Every node names its source, so the derivation is checkable rather than asserted —
    and `test_meta_graph.py` checks that each named source exists.
    """
    from .. import prompts, tool_schemas
    from . import agents as _agents
    from . import experience as _experience
    from . import operators as _ops
    from . import planner as _planner

    nodes: list[Node] = []
    edges: list[Edge] = []

    # Prompt policies. `config_hash` is the section's text digest, which is the same
    # identity F12's bundles record — one notion of "which prompt", not two.
    for section in prompts.SECTIONS:
        nodes.append(Node(id=f"prompt:{section.name}", type="PromptPolicy",
                          config_hash=_digest(section.text),
                          source="prompts.SECTIONS"))

    # Tools, with their cost class as the version-ish identity.
    for entry in tool_schemas.TOOLS:
        name = entry["function"]["name"]
        nodes.append(Node(
            id=f"tool:{name}", type="Tool",
            version=tool_schemas.cost_class(name),
            config_hash=_digest(json.dumps(entry, sort_keys=True)),
            source="tool_schemas.TOOLS"))

    # Agents, and the two edges an agent has by construction: the tools its operators
    # map onto, and the prompt sections its profile names.
    for name in _agents.AGENTS:
        profile = _agents.profile(name)
        nodes.append(Node(id=f"agent:{name}", type="Agent",
                          config_hash=_digest(",".join(sorted(profile.operators))),
                          source="cognition.agents.AGENTS"))
        for tool in profile.tools:
            edges.append(Edge(f"agent:{name}", "TOOL", f"tool:{tool}"))
        for section in profile.prompt_sections:
            target = f"prompt:{section}"
            # A profile may name a section that is not a real prompt-section name —
            # F9 wrote them as intent labels. The edge is only drawn when both ends
            # exist, and `lint` reports an agent with no policy.
            if any(n.id == target for n in nodes):
                edges.append(Edge(f"agent:{name}", "POLICY", target))

    # Routers.
    for name, where in ROUTERS.items():
        nodes.append(Node(id=f"router:{name}", type="Router", source=where))

    # Evidence contracts, from the planner's table — doctrine as types (F3).
    for route, requirements in _planner.CONTRACTS.items():
        nodes.append(Node(id=f"contract:{route}", type="EvidenceContract",
                          config_hash=_digest(",".join(
                              sorted(r.name for r in requirements))),
                          source="cognition.planner.CONTRACTS"))
        # A contract is reached through the planner, and the planner through the
        # orchestrator's router. `USES` and not `POLICY`: a contract is invoked, not
        # configured.
        edges.append(Edge("router:AgentRouter", "USES", f"contract:{route}"))

    # Workflows: the registered job types, each a unit of durable work.
    from .. import job_types
    for name in job_types.known():
        nodes.append(Node(id=f"workflow:{name}", type="Workflow",
                          source="job_types.known()"))

    # Skills, from Brain D. Candidates included: `DOC 10 §12`'s fifth invariant is
    # about what a skill may do, and a candidate that could bypass the guard is the
    # one worth catching before it is approved.
    try:
        for status in ("candidate", "approved", "needs_revalidation"):
            for skill in _experience.skills_for(status=status):
                nodes.append(Node(
                    id=f"skill:{skill.name}", type="Skill",
                    version=str(skill.version), status=skill.status,
                    config_hash=_digest(",".join(s.operator for s in skill.steps)),
                    source="cognition.experience.skills_for"))
                for tool in skill.allowed_tools:
                    edges.append(Edge(f"skill:{skill.name}", "TOOL", f"tool:{tool}"))
    except Exception:  # pragma: no cover - a graph must derive without Brain D's store
        pass

    # Evaluators, from F0's benchmark family map.
    try:
        from tests import benchmark_families as _families  # type: ignore
        for family in _families.FAMILIES:
            nodes.append(Node(id=f"evaluator:{family.key}", type="Evaluator",
                              status=family.status,
                              source="tests/benchmark_families.py"))
    except Exception:
        # The app must not depend on the test tree. When it is not importable the
        # graph has no evaluators, and `lint` reports every agent as unevaluated —
        # which is the honest answer rather than a silent pass.
        pass

    # Operator mapping: each agent's operators as `USES` edges onto the tools, already
    # drawn above, plus the orchestrator's delegation.
    for name in _agents.AGENTS:
        edges.append(Edge("router:AgentRouter", "DELEGATES", f"agent:{name}"))

    # Evaluator coverage, by the modules a family names.
    _attach_evaluators(nodes, edges)

    seen: set[tuple[str, str, str]] = set()
    unique_edges: list[Edge] = []
    for edge in edges:
        key = (edge.source, edge.relation, edge.target)
        if key in seen:
            continue
        seen.add(key)
        unique_edges.append(edge)
    return Graph(nodes=tuple(nodes), edges=tuple(unique_edges), taken_at=time.time())


#: Which benchmark family evaluates which agent. Named rather than inferred: a family
#: lists test modules, and *which agent a test module exercises* is a judgement about
#: what the family measures, not something a filename says.
_FAMILY_AGENT: dict[str, str] = {
    "A": "workbook_intelligence",
    "B": "design",
    "C": "standards",
    "D": "standards",
    "E": "knowledge_curator",
    "F": "research",
    "G": "knowledge_curator",
    "H": "workbook_intelligence",
    "I": "research",
    "K": "synthesis",
}
# `J` (causal) is absent, and F14 did NOT close it. F13 recorded the reason as *F14 has
# not run*; having run, the reason is better: **no agent exercises family J.** No profile
# may claim `causal_analysis`, no operator mints it, and `DOC 07 §11` offers no tool
# until a cohort exists. Mapping it to the nearest-looking agent would put an
# `EVALUATED_BY` edge on a relationship nobody has — which is what "named rather than
# inferred" above exists to prevent. It closes when C4 wires a tool to an agent.


def _attach_evaluators(nodes: list[Node], edges: list[Edge]) -> None:
    ids = {n.id for n in nodes}
    for key, agent in _FAMILY_AGENT.items():
        evaluator, target = f"evaluator:{key}", f"agent:{agent}"
        if evaluator in ids and target in ids:
            edges.append(Edge(target, "EVALUATED_BY", evaluator))


# ── architecture linting (`DOC 10 §12`) ───────────────────────────────────

@dataclass(frozen=True)
class Finding:
    """One invariant that does not hold, with the nodes that break it."""

    invariant: str
    nodes: tuple[str, ...]
    detail: str


#: `DOC 10 §12`'s six invariants, verbatim, in order.
INVARIANTS: tuple[str, ...] = (
    "every_tool_has_an_evidence_policy",
    "every_agent_has_an_evaluator",
    "every_write_tool_is_behind_an_approval_policy",
    "every_optimizer_target_has_a_rollback_version",
    "no_brain_d_skill_bypasses_the_logical_solver_guard",
    "no_agent_path_emits_exact_recalc_without_the_tool",
)


def lint(graph: Optional[Graph] = None) -> tuple[Finding, ...]:
    """Check `DOC 10 §12`'s six invariants against the derived graph.

    This is the phase's gate: it *localises* rather than scoring. A finding names the
    invariant and the nodes, which is `DOC 10 §5`'s attribution one level up — the
    difference between *the architecture is wrong somewhere* and *these three tools
    have no evidence policy*.
    """
    from .. import tool_schemas
    from . import agents as _agents
    from . import operators as _ops

    g = graph if graph is not None else derive()
    findings: list[Finding] = []

    # 1. Every tool has an evidence policy. A tool's policy is the lanes its operator
    #    may mint — or, for the six tools that belong to no operator, the explicit
    #    "mints nothing". A tool with neither is one whose output nobody decided the
    #    status of.
    unpoliced: list[str] = []
    for node in g.of_type("Tool"):
        name = node.id.split(":", 1)[1]
        operator = _ops.for_tool(name)
        if operator is None:
            continue  # explicitly no operator, therefore explicitly no lane
        if not operator.mints_lanes and operator.exactness == "none":
            unpoliced.append(name)
    if unpoliced:
        findings.append(Finding(
            "every_tool_has_an_evidence_policy", tuple(sorted(unpoliced)),
            "these tools map to an operator that declares neither a lane nor an "
            "exactness, so the status of their output was never decided"))

    # 2. Every agent has an evaluator.
    unevaluated = tuple(sorted(
        n.id for n in g.of_type("Agent") if not g.out(n.id, "EVALUATED_BY")))
    if unevaluated:
        findings.append(Finding(
            "every_agent_has_an_evaluator", unevaluated,
            "no benchmark family of `DOC 16 §2` is mapped to these agents, so a "
            "regression in one would show up as a regression in nothing"))

    # 3. Every write tool is behind an approval policy. The deployed gate is plan
    #    mode, and the predicate is read **from the loop** rather than reimplemented
    #    here: `brain.writes_workbook` exists precisely so *a fourth recalc tool
    #    inherits the gate instead of quietly slipping under it*, and a lint carrying
    #    its own copy of the rule checks its author's opinion instead of the gate.
    #
    #    Asynchronous operators are excluded, and that exclusion is the loop's own
    #    history: `brain.writes_workbook`'s docstring records that `search_design` was
    #    once priced `sweep` to borrow a payload cap, which silently added it to the
    #    write set — and plan mode then refused the *retrieval* of a finished search.
    #    The gate for starting one lives in the executor's `started` branch, where the
    #    branch is known.
    #
    #    The first version hardcoded `{"recalc", "compile"}` and flagged
    #    `sweep_changes` — whose class is `sweep` — and `search_design`, which is
    #    `cheap` *because it is asynchronous*: it returns a job handle and the job does
    #    the writing behind its own gate. Both were the lint being wrong.
    from .. import brain as _brain

    unguarded: list[str] = []
    for operator in _ops.OPERATORS:
        if not operator.writes_workbook or operator.asynchronous:
            continue
        for tool in operator.tools:
            if not _brain.writes_workbook(tool):
                unguarded.append(tool)
    if unguarded:
        findings.append(Finding(
            "every_write_tool_is_behind_an_approval_policy",
            tuple(sorted(set(unguarded))),
            "a workbook-writing tool that `brain.writes_workbook` does not cover "
            "would be dispatched without the plan gate"))

    # 4. Every optimizer target has a rollback version. F12's targets are the five
    #    staged components; a rollback version is a bundle with a parent.
    from . import optimization as _lab
    targeted = tuple(m.name for m in _lab.MODULES if m.target)
    try:
        _lab.init_db()
        rollbackable = {b for b in _saved_bundle_ids() }
    except Exception:  # pragma: no cover
        rollbackable = set()
    if targeted and not rollbackable:
        findings.append(Finding(
            "every_optimizer_target_has_a_rollback_version", targeted,
            "no bundle is on record, so `DOC 05 §11`'s rollback — changing a bundle "
            "id — has nothing to change to. Nothing has been optimised yet, so this "
            "is expected until F12's O3 runs"))

    # 5. No Brain D skill bypasses the logical solver guard. A skill's steps are
    #    operators, and `experience.compile_to_steps` refuses anything else — so a
    #    skill whose step is not in the algebra could only arrive another way.
    escaping: list[str] = []
    for node in g.of_type("Skill"):
        tools = (edge.target.split(":", 1)[1]
                 for edge in g.out(node.id, "TOOL"))
        for tool in _ops.unmapped_tools(tools):
            escaping.append(f"{node.id}→{tool}")
    if escaping:
        findings.append(Finding(
            "no_brain_d_skill_bypasses_the_logical_solver_guard",
            tuple(sorted(escaping)),
            "a skill allows a tool that belongs to no operator, so following it would "
            "dispatch outside the algebra the solver validates"))

    # 6. No agent path emits `exact_recalc` without the corresponding tool.
    minters = {op.name for op in _ops.OPERATORS if "exact_recalc" in op.mints_lanes}
    claiming = tuple(sorted(
        f"agent:{name}" for name in _agents.AGENTS
        if _agents.may_claim(name, "exact_recalc")
        and not (set(_agents.profile(name).operators) & minters)))
    if claiming:
        findings.append(Finding(
            "no_agent_path_emits_exact_recalc_without_the_tool", claiming,
            "an agent may claim the exact lane and owns none of the operators that "
            "pay LibreOffice for it"))

    return tuple(findings)


def _saved_bundle_ids() -> tuple[str, ...]:
    from . import optimization as _lab
    with _lab._lock:  # noqa: SLF001 — one store, one lock
        conn = _lab._connect()
        return tuple(r["id"] for r in conn.execute(
            "SELECT id FROM cognitive_bundles WHERE parent IS NOT NULL"))


# ── blast radius (`DOC 10 §11`) ───────────────────────────────────────────

def blast_radius(node_id: str, *, graph: Optional[Graph] = None,
                 max_depth: int = 4) -> tuple[str, ...]:
    """What a change to this node can reach, breadth-first.

    `DOC 10 §11`'s worked example: changing the research agent's prompt affects the
    research mission, which affects claim extraction context, which affects Brain C
    writes. Before deploying, **select the regression suites by reachability** rather
    than running everything or guessing.

    Reachability follows the edges *out* of the node, because the question is what this
    change affects — not what affects it. Depth-bounded, because a four-hop radius over
    eighty nodes is "everything", which is the same as no answer.
    """
    g = graph if graph is not None else derive()
    if g.node(node_id) is None:
        raise MetaGraphError(f"{node_id!r} is not a node in this graph")
    seen = {node_id}
    frontier = [node_id]
    for _ in range(max_depth):
        nxt: list[str] = []
        for current in frontier:
            for edge in g.out(current):
                if edge.target not in seen:
                    seen.add(edge.target)
                    nxt.append(edge.target)
        if not nxt:
            break
        frontier = nxt
    return tuple(sorted(seen - {node_id}))


def suites_for(node_id: str, *, graph: Optional[Graph] = None) -> tuple[str, ...]:
    """Which benchmark families a change to this node can reach.

    The answer `DOC 10 §11` asks for: the regression suites selected by reachability.
    `DOC 16 §14` adds the limit — the meta graph may *derive* the minimal suite, *"pero
    el release gate final ejecuta la critical suite completa"* — so this narrows a
    development loop and never a release.
    """
    reached = blast_radius(node_id, graph=graph)
    return tuple(sorted(n for n in reached if n.startswith("evaluator:")))


# ── attribution before optimisation (`DOC 10 §5`) ─────────────────────────

@dataclass(frozen=True)
class Trajectory:
    """What a failed turn leaves behind, as the attribution needs it.

    Counters and names, never the conversation — the same rule `DOC 11 §2` sets for the
    supervisor's stream, for the same reason: the decisions this makes are about tools,
    lanes and obligations, and none of them is in the prose.
    """

    #: Tool names in the order they ran, with whether each succeeded.
    calls: tuple[tuple[str, bool], ...] = ()
    #: Evidence error codes the turn produced.
    codes: tuple[str, ...] = ()
    #: Lanes admitted.
    admitted_lanes: tuple[str, ...] = ()
    #: Obligation names the contract required, and which went unmet.
    required: tuple[str, ...] = ()
    unmet: tuple[str, ...] = ()
    #: Whether the failing obligation demanded an exact recalculation.
    exact_required: bool = False
    #: Integrity counters the loop already publishes.
    unresolved_citations: int = 0
    citation_value_mismatches: int = 0
    #: How many refs the retrieval operations admitted.
    corpus_refs: int = 0
    #: Whether a temporal or memory read returned anything.
    memory_hits: Optional[int] = None


@dataclass(frozen=True)
class Attribution:
    """Which component to look at, and why — before anything proposes a change."""

    category: str
    node: str
    reason: str
    confidence: str = "medium"

    def __post_init__(self) -> None:
        if self.category not in ATTRIBUTIONS:
            raise MetaGraphError(
                f"{self.category!r} is not one of `DOC 10 §5`'s seven categories")
        if self.confidence not in ("low", "medium", "high"):
            raise MetaGraphError(f"{self.confidence!r} is not a confidence")


#: Which node type owns each attribution category. `DOC 10 §5`'s question is *which
#: component*, and this is the answer per category — so an attribution points at a node
#: rather than at a layer.
_CATEGORY_NODE: dict[str, str] = {
    "routing": "router:IntentRouter",
    "planner": "contract:",           # completed with the route
    "operator_mapping": "router:AgentRouter",
    "tool_implementation": "tool:",   # completed with the tool
    "retrieval": "tool:search_knowledge",
    "memory": "agent:knowledge_curator",
    "synthesis": "agent:synthesis",
}


def attribute(trajectory: Trajectory, *, route: str = "") -> Attribution:
    """Decide **which component** failed, in `DOC 10 §5`'s order.

    The order is the point and it is not arbitrary: the earliest stage that went wrong
    is the attribution, because fixing a later symptom of an earlier cause is exactly
    the *"arreglar con prompts un bug de código"* the document warns against. A turn
    that retrieved nothing because the planner never required a corpus obligation is a
    planner failure, and tuning the retrieval prompt would make it worse.

    Deterministic. Every signal below is a counter or a name the platform already
    publishes — `DOC 05 §1` lists them — so this is a reading rather than a judgement,
    and `DOC 10 §13`'s TPGO3 asks for an *assistant* rather than an oracle.
    """
    failed = [name for name, ok in trajectory.calls if not ok]

    # 1. Routing. A tool ran that no operator owns, or the turn reached for the web
    #    with nothing asking it to. The router chose, and it chose wrong.
    from . import operators as _ops

    orphaned = [name for name, _ in trajectory.calls if _ops.for_tool(name) is None]
    if orphaned and not trajectory.required:
        return Attribution(
            "routing", _CATEGORY_NODE["routing"],
            f"{orphaned} ran with no obligation on record: nothing asked for them",
            confidence="medium")

    # 2. Planner. The obligation that would have caught the failure was never
    #    required. This outranks everything downstream: a missing obligation makes a
    #    correct tool choice impossible.
    if trajectory.unresolved_citations == 0 and trajectory.unmet == () and \
            trajectory.exact_required and "exact_recalc" not in trajectory.admitted_lanes:
        return Attribution(
            "planner", f"contract:{route or 'unknown'}",
            "the answer needed an exact recalculation, the contract did not require "
            "one, and nothing went unmet — so the plan was satisfied while the answer "
            "was not",
            confidence="high")
    if trajectory.unmet:
        return Attribution(
            "planner", f"contract:{route or 'unknown'}",
            f"obligations went unmet: {sorted(trajectory.unmet)}",
            confidence="high")

    # 3. Operator mapping. A tool succeeded but admitted a lane its operator cannot
    #    mint, which is the mapping and not the tool.
    for name, ok in trajectory.calls:
        if not ok:
            continue
        operator = _ops.for_tool(name)
        if operator is None:
            continue
        if operator.mints_lanes and not (
                set(operator.mints_lanes) & set(trajectory.admitted_lanes)):
            return Attribution(
                "operator_mapping", _CATEGORY_NODE["operator_mapping"],
                f"{name} maps to {operator.name}, which mints "
                f"{sorted(operator.mints_lanes)}, and none was admitted",
                confidence="medium")

    # 4. Tool implementation. A tool failed with a tool-level code.
    if failed:
        return Attribution(
            "tool_implementation", f"tool:{failed[0]}",
            f"{failed[0]} failed"
            + (f" with {trajectory.codes[0]}" if trajectory.codes else ""),
            confidence="high")

    # 5. Retrieval. The corpus was consulted and returned nothing.
    if any(_ops.for_tool(n) and "corpus" in (_ops.for_tool(n).mints_lanes or ())
           for n, ok in trajectory.calls if ok) and trajectory.corpus_refs == 0:
        return Attribution(
            "retrieval", _CATEGORY_NODE["retrieval"],
            "a corpus operation ran and admitted no refs",
            confidence="high")

    # 6. Memory. A temporal read returned nothing.
    if trajectory.memory_hits == 0:
        return Attribution(
            "memory", _CATEGORY_NODE["memory"],
            "a temporal or project-memory read returned nothing",
            confidence="medium")

    # 7. Synthesis. Everything upstream held and the answer still did not.
    if trajectory.unresolved_citations or trajectory.citation_value_mismatches:
        return Attribution(
            "synthesis", _CATEGORY_NODE["synthesis"],
            f"{trajectory.unresolved_citations} unresolved citation(s) and "
            f"{trajectory.citation_value_mismatches} value mismatch(es) with every "
            "obligation met — the evidence was there and the prose did not use it",
            confidence="high")

    return Attribution(
        "synthesis", _CATEGORY_NODE["synthesis"],
        "no upstream signal fired. Synthesis is the residual and the confidence is "
        "low: this is the case `DOC 10 §13`'s TPGO3 calls an assistant rather than an "
        "oracle",
        confidence="low")


def textual_gradient(attribution: Attribution, *, symptom: str,
                     trace_refs: Iterable[str] = (),
                     suggested_change: str = "") -> dict[str, Any]:
    """`DOC 10 §4`'s structured feedback, as a shape rather than as a generated text.

    The document's example is a mapping with six keys and it calls the result a
    *textual gradient*. Generating the `suggested_change` is a model's job; producing
    the envelope, checking that it points at a node that exists and refusing one aimed
    at something frozen is not.

    `DOC 10 §3`: a gradient may only target an optimisable node type. A suggestion
    aimed at security policy, evidence admission, a workbook writer constraint, owner
    scope, a numerical formula or a standard definition is refused — *"esto evita
    arreglar con prompts un bug de código"* applied to the proposal rather than to the
    diagnosis.
    """
    graph = derive()
    node = graph.node(attribution.node)
    if node is None:
        raise MetaGraphError(
            f"{attribution.node!r} is not a node in the graph, so a gradient aimed at "
            "it would propose a change to something that does not exist")
    if not node.optimizable:
        raise MetaGraphError(
            f"{node.id} is a {node.type}, which `DOC 10 §3` does not list as "
            f"optimizable (the four are {list(OPTIMIZABLE_NODES)}). The finding may "
            "still be right — it is the *change* that has to be engineered rather "
            "than optimised.")
    lowered = (suggested_change or "").lower()
    for frozen in FROZEN_CONCERNS:
        if frozen in lowered:
            raise MetaGraphError(
                f"the suggestion names {frozen!r}, which `DOC 10 §3` keeps out of "
                "automatic optimisation")
    return {
        "failing_node": node.id,
        "node_type": node.type,
        "category": attribution.category,
        "symptom": symptom,
        "trace_refs": list(trace_refs),
        "reason": attribution.reason,
        "suggested_change": suggested_change,
        "confidence": attribution.confidence,
        "blast_radius": list(blast_radius(node.id, graph=graph)),
        "suites": list(suites_for(node.id, graph=graph)),
    }


# ── the versioned graph (`DOC 10 §7`, `§10`) ──────────────────────────────

_SCHEMA = """
CREATE TABLE IF NOT EXISTS cognitive_components (
    snapshot    TEXT NOT NULL,
    id          TEXT NOT NULL,
    type        TEXT NOT NULL,
    version     TEXT NOT NULL DEFAULT '',
    config_hash TEXT NOT NULL DEFAULT '',
    status      TEXT NOT NULL DEFAULT 'active',
    source      TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (snapshot, id)
);

CREATE TABLE IF NOT EXISTS cognitive_edges (
    snapshot   TEXT NOT NULL,
    source     TEXT NOT NULL,
    relation   TEXT NOT NULL,
    target     TEXT NOT NULL,
    PRIMARY KEY (snapshot, source, relation, target)
);

CREATE TABLE IF NOT EXISTS cognitive_snapshots (
    name        TEXT PRIMARY KEY,
    fingerprint TEXT NOT NULL,
    nodes       INTEGER NOT NULL,
    edges       INTEGER NOT NULL,
    taken_at    REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS optimization_attempts (
    id               TEXT PRIMARY KEY,
    target_component TEXT NOT NULL,
    category         TEXT NOT NULL DEFAULT '',
    diagnosis        TEXT NOT NULL,
    candidate_version TEXT NOT NULL DEFAULT '',
    dataset_version  TEXT NOT NULL DEFAULT '',
    results_json     TEXT NOT NULL DEFAULT '{}',
    regressions_json TEXT NOT NULL DEFAULT '[]',
    created_at       REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_optimization_attempt_target
    ON optimization_attempts(target_component, created_at);
"""


def _connect() -> sqlite3.Connection:
    global _conn
    if _conn is not None:
        return _conn
    from .. import conversations as _conversations  # local: never a cycle
    _conversations.guard_production_db(settings.DB_PATH)
    conn = sqlite_store.connect(
        settings.DB_PATH, check_same_thread=False, busy_timeout_ms=10000,
        journal_mode="WAL", foreign_keys=False)
    conn.executescript(_SCHEMA)
    conn.commit()
    _conn = conn
    return conn


def init_db() -> None:
    with _lock:
        _connect()


def close() -> None:
    global _conn
    with _lock:
        if _conn is not None:
            try:
                _conn.close()
            finally:
                _conn = None


def save_snapshot(name: str, *, graph: Optional[Graph] = None) -> str:
    """Freeze the architecture under a name (`DOC 10 §7`: `meta-graph-v23`).

    Idempotent on the name. Re-saving the same name with a different architecture
    **replaces** it, which is deliberate: a snapshot is a label for a release, and two
    architectures under one label is the ambiguity the version exists to remove.
    """
    if not name.strip():
        raise MetaGraphError("a snapshot with no name cannot be compared against")
    g = graph if graph is not None else derive()
    with _lock:
        conn = _connect()
        conn.execute("DELETE FROM cognitive_components WHERE snapshot = ?", (name,))
        conn.execute("DELETE FROM cognitive_edges WHERE snapshot = ?", (name,))
        conn.executemany(
            "INSERT INTO cognitive_components"
            "(snapshot, id, type, version, config_hash, status, source)"
            " VALUES (?,?,?,?,?,?,?)",
            [(name, n.id, n.type, n.version, n.config_hash, n.status, n.source)
             for n in g.nodes])
        conn.executemany(
            "INSERT INTO cognitive_edges(snapshot, source, relation, target)"
            " VALUES (?,?,?,?)",
            [(name, e.source, e.relation, e.target) for e in g.edges])
        conn.execute(
            "INSERT OR REPLACE INTO cognitive_snapshots"
            "(name, fingerprint, nodes, edges, taken_at) VALUES (?,?,?,?,?)",
            (name, g.fingerprint, len(g.nodes), len(g.edges),
             g.taken_at or time.time()))
        conn.commit()
    return name


def load_snapshot(name: str) -> Optional[Graph]:
    with _lock:
        conn = _connect()
        head = conn.execute("SELECT * FROM cognitive_snapshots WHERE name = ?",
                            (name,)).fetchone()
        if head is None:
            return None
        nodes = conn.execute(
            "SELECT * FROM cognitive_components WHERE snapshot = ? ORDER BY id",
            (name,)).fetchall()
        edges = conn.execute(
            "SELECT * FROM cognitive_edges WHERE snapshot = ? "
            "ORDER BY source, relation, target", (name,)).fetchall()
    return Graph(
        nodes=tuple(Node(id=r["id"], type=r["type"], version=r["version"],
                         config_hash=r["config_hash"], status=r["status"],
                         source=r["source"]) for r in nodes),
        edges=tuple(Edge(source=r["source"], relation=r["relation"],
                         target=r["target"]) for r in edges),
        taken_at=head["taken_at"])


def compare(left: str, right: str) -> dict[str, Any]:
    """Which nodes and edges changed between two releases (`DOC 10 §7`).

    The question the version exists to answer, and `§7`'s second purpose: *relacionar
    regressions con cambios de arquitectura.* A changed `config_hash` under an
    unchanged id is a component whose configuration moved — which is the case a list
    of names cannot see.
    """
    a, b = load_snapshot(left), load_snapshot(right)
    if a is None or b is None:
        raise MetaGraphError(f"both snapshots must exist: {left!r}, {right!r}")
    a_nodes = {n.id: n for n in a.nodes}
    b_nodes = {n.id: n for n in b.nodes}
    a_edges = {(e.source, e.relation, e.target) for e in a.edges}
    b_edges = {(e.source, e.relation, e.target) for e in b.edges}
    return {
        "nodes_added": sorted(set(b_nodes) - set(a_nodes)),
        "nodes_removed": sorted(set(a_nodes) - set(b_nodes)),
        "nodes_reconfigured": sorted(
            i for i in set(a_nodes) & set(b_nodes)
            if a_nodes[i].config_hash != b_nodes[i].config_hash),
        "edges_added": sorted(b_edges - a_edges),
        "edges_removed": sorted(a_edges - b_edges),
        "fingerprint_moved": a.fingerprint != b.fingerprint,
    }


def record_attempt(*, target_component: str, diagnosis: str, category: str = "",
                   candidate_version: str = "", dataset_version: str = "",
                   results: Optional[dict[str, Any]] = None,
                   regressions: Iterable[str] = ()) -> str:
    """`DOC 10 §6`'s optimisation attempt: what was changed, diagnosed and measured.

    Kept **separate from Brain D's runtime experience**, which is `DOC 10 §9`'s rule:
    *no inyectar meta-optimization advice a agentes normales.* F8's store holds skills
    and recovery tips an agent may be shown; this holds what an optimiser learned about
    optimising, and nothing retrieves it into a turn.
    """
    if not diagnosis.strip():
        raise MetaGraphError(
            "an attempt with no diagnosis is the `reward = 0` `DOC 10 §4` replaces")
    if category and category not in ATTRIBUTIONS:
        raise MetaGraphError(f"{category!r} is not an attribution category")
    aid = f"oa_{uuid.uuid4().hex[:16]}"
    with _lock:
        conn = _connect()
        conn.execute(
            """INSERT INTO optimization_attempts
               (id, target_component, category, diagnosis, candidate_version,
                dataset_version, results_json, regressions_json, created_at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (aid, target_component, category, diagnosis, candidate_version,
             dataset_version, json.dumps(results or {}, sort_keys=True),
             json.dumps(sorted(regressions)), time.time()))
        conn.commit()
    return aid


def attempts(*, target_component: str = "",
             limit: int = 20) -> tuple[dict[str, Any], ...]:
    sql = ["SELECT * FROM optimization_attempts"]
    args: list[Any] = []
    if target_component:
        sql.append("WHERE target_component = ?")
        args.append(target_component)
    sql.append("ORDER BY created_at DESC LIMIT ?")
    args.append(limit)
    with _lock:
        conn = _connect()
        rows = conn.execute(" ".join(sql), args).fetchall()
    return tuple({
        "id": r["id"], "target_component": r["target_component"],
        "category": r["category"], "diagnosis": r["diagnosis"],
        "candidate_version": r["candidate_version"],
        "dataset_version": r["dataset_version"],
        "results": json.loads(r["results_json"] or "{}"),
        "regressions": json.loads(r["regressions_json"] or "[]"),
        "created_at": r["created_at"],
    } for r in rows)
