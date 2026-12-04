"""The operator algebra, mapped onto the tools that already exist.

`DOC 03 §2` names 34 typed operators in six families. `DOC 03 §13` states the rule this
module obeys: **it does not duplicate execution logic.** An operator is an abstract
obligation — "trace this KPI backwards" — and the thing that does the work is the
canonical tool in `app/toolkit.py` that already does it, has a spec, a cost class, a
timeout and a permission gate.

So this file is a mapping, and its value is in the honesty of the mapping rather than
its completeness. Measured against the live catalogue: **17 of the 34 operators have a
tool by default; 18 when the semantic graph flag is enabled.** That is the same shape
`tests/benchmark_families.py` uses, for the same
reason — a registry that claims coverage it does not have is worse than no registry,
because a later phase will build against the claim.

THE OTHER SIXTEEN, AND WHY "EACH ONE SAYS WHICH PHASE OWNS IT" WAS WRONG

This paragraph used to say the remaining seventeen *name capabilities that do not exist
yet, and each one says which phase owns it*. Both halves were false, and the guard that
should have caught it — `CLOSED_PHASES` in `tests/test_concepts.py` — had been frozen at
F4 while ten phases shipped, so it could not fire.

The sixteen are three different things, and conflating them is what let nine of them
name a closed phase for eight phases running:

  * **eight are implemented without a tool, on purpose.** The seven pure operators run
    in the solver and `SEMANTIC_GRAPH_PATH` walks the prescribed relation table. They
    name their implementation in `implemented_by`, as data, so a claim pointing at a
    function nobody wrote goes red — the idiom F12 used for `optimization.MODULES`.
  * **eight are BLOCKED**, and in every case their store already exists. Each names the
    measured thing that is missing, which is never the tool: for Brain D the store is
    **write-only in production** — nothing calls `record_evaluation` or `promote`, so
    `RETRIEVABLE = {"approved"}` can never match — and the remaining temporal reads
    still lack their source/conflict contracts. `RETRIEVE_PROJECT_CONTEXT` now has its
    separate `project_context` lane and an owner/project-scoped query.
  * **none of the sixteen is owed by a shipped phase.** `owner_phase` now means what
    it says, and is empty when no phase owes the work.

`tests/test_concepts.py` partitions the sixteen exhaustively, so a new unimplemented
operator has to be classified rather than appended to a list nobody reads.

WHY THE MAPPING IS NOT ONE-TO-ONE

Several operators have more than one plausible tool, and picking silently would hide a
real decision. `READ_CELL` is the clearest: `read_file` briefs the whole workbook,
`trace_cell` returns one cell with its neighbourhood, `find_cells` filters by kind, and
`search_nodes` searches labels. They are not interchangeable, and which one a plan wants
depends on what the plan already knows. `primary` is the tool the solver should reach for
by default; `alternates` are the ones a plan may legitimately choose instead, and the
solver's cost rule decides — `DOC 03 §11`: prefer the cheapest path that satisfies the
contract, which is why `READ_CELL` before `EXACT_RECALC` is a rule and not a preference.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Literal, Optional

Family = Literal["workbook", "domain", "temporal", "experience", "research", "pure"]

#: The exactness an operator's output carries, which is what decides the evidence lane
#: it may mint. `DOC 15 §11` calls these the exactness tiers.
Exactness = Literal["exact", "derived", "authoritative", "external", "procedural", "none"]


@dataclass(frozen=True)
class Operator:
    """One typed operation: what implements it, what it costs, what it may claim."""

    name: str
    family: Family
    #: The canonical tool the solver should reach for. `None` means no tool exists yet.
    primary: Optional[str] = None
    #: Tools a plan may legitimately choose instead of `primary`.
    alternates: tuple[str, ...] = ()
    exactness: Exactness = "none"
    writes_workbook: bool = False
    requires_web: bool = False
    #: Returns a JOB HANDLE, not a result. The distinction the cost class cannot make:
    #: these are `cheap` precisely because they do not do the work in the call, so a
    #: solver ranking on cost alone picks them for the obligations they cannot
    #: discharge. A plan that treats one as synchronous never sees its numbers.
    asynchronous: bool = False
    #: Evidence lanes this operator's results may be admitted under.
    mints_lanes: tuple[str, ...] = ()
    #: What runs this operator when no TOOL does, as dotted paths under `app.`. For
    #: the pure operators and `SEMANTIC_GRAPH_PATH` that is the whole answer: they are
    #: executed in the solver, and having no tool is correct rather than pending.
    #: Named as data rather than prose so a path to a function nobody wrote goes red —
    #: the same reason `optimization.MODULES` carries `implemented_by`.
    implemented_by: tuple[str, ...] = ()
    #: The phase that owns building it, when nothing implements it yet. Empty when no
    #: phase owes it — which for a blocked operator is the honest value, because the
    #: thing in its way is a decision or a missing pipeline rather than a phase's
    #: workload. See `BLOCKED`.
    owner_phase: str = ""
    note: str = ""

    @property
    def implemented(self) -> bool:
        # Whether a PLAN can execute it, which means: whether it has a tool.
        #
        # Deliberately NOT widened to cover `implemented_by`. The solver reads this to
        # decide whether an obligation is dischargeable by a tool call; a pure operator
        # it runs in process is a different question, one this property has never been
        # asked and should not start answering.
        return self.primary is not None

    @property
    def tools(self) -> tuple[str, ...]:
        return ((self.primary,) if self.primary else ()) + self.alternates


OPERATORS: tuple[Operator, ...] = (
    # ── workbook: eleven, and all eleven exist ────────────────────────────────
    Operator("LOCATE_CONCEPT", "workbook", "locate_concept",
             exactness="exact", mints_lanes=("file_graph",),
             note="Turns a word into coordinates. Deliberately a curated lexicon over "
                  "PHPP's own closed vocabulary rather than an embedding — the runtime "
                  "encoder is English-only and has no representation of the German "
                  "terms a localised workbook is full of."),
    Operator("READ_CELL", "workbook", "read_file",
             alternates=("trace_cell", "find_cells", "search_nodes",
                         "get_node_neighbors", "anchor_quantity"),
             exactness="exact", mints_lanes=("file_graph",),
             note="Six tools read cells and they are not interchangeable; see the "
                  "module docstring."),
    Operator("TRACE_BACKWARD", "workbook", "explain_number",
             alternates=("trace_cell",), exactness="exact",
             mints_lanes=("file_graph",),
             note="Reverse derivation by walking the workbook's own formula graph."),
    Operator("TRACE_FORWARD", "workbook", "trace_impact",
             alternates=("trace_cell",), exactness="exact",
             mints_lanes=("file_graph",),
             note="What a change reaches. Computational dependency, never causality."),
    Operator("KPI_BREAKDOWN", "workbook", "kpi_breakdown",
             exactness="exact", mints_lanes=("file_graph",)),
    Operator("FIND_LEVERS", "workbook", "find_levers",
             alternates=("change_plan", "list_component_options"),
             exactness="exact", mints_lanes=("file_graph",)),
    Operator("COMPARE_WORKBOOKS", "workbook", "compare_files",
             exactness="exact", mints_lanes=("file_graph",)),
    Operator("CHECK_COMPLIANCE", "workbook", "check_compliance",
             alternates=("review_certification_submission",),
             exactness="exact", mints_lanes=("file_graph",),
             note="Reads the workbook's own criteria cells. Where the workbook states "
                  "no limit a Passive House constant is supplied and the row says so — "
                  "an answer must carry that distinction, never flatten it."),
    Operator("EXACT_RECALC", "workbook", "evaluate_change",
             alternates=("propose_change",), exactness="exact",
             writes_workbook=True, mints_lanes=("exact_recalc",),
             note="The only source of a what-if number. Behind verified_baseline: if "
                  "the unmodified copy cannot reproduce its own cached values, no KPI "
                  "is reported at all."),
    Operator("SWEEP", "workbook", "sweep_changes",
             exactness="exact", writes_workbook=True,
             mints_lanes=("exact_recalc",)),
    Operator("SEARCH_DESIGN", "workbook", "search_design",
             exactness="exact", writes_workbook=True, asynchronous=True,
             mints_lanes=("exact_recalc",),
             note="Returns a job handle, not a result. A plan that treats it as "
                  "synchronous never sees its numbers, and because its cost class is "
                  "`cheap` a solver ranking on price alone would choose it over the "
                  "operator that actually recalculates."),

    # ── domain knowledge: three of four ───────────────────────────────────────
    Operator("RETRIEVE_STANDARD", "domain", "search_knowledge",
             exactness="authoritative", mints_lanes=("corpus",),
             note="The only operator that may cite what the standard requires. A limit "
                  "printed by a file tool is never a source for that limit."),
    Operator("LOOKUP_REFERENCE_DATA", "domain", "lookup_reference_data",
             alternates=("get_thermal_bridge_data",),
             exactness="authoritative", mints_lanes=("reference_data",)),
    Operator("ATOMIC_FACT_RETRIEVAL", "domain", "query_passivhaus_metric",
             exactness="derived", mints_lanes=("derived",),
             note="A deterministic engine metric, not a workbook read — so it is "
                  "`derived` and must carry its input refs."),
    Operator("SEMANTIC_GRAPH_PATH", "domain",
             implemented_by=("cognition.concepts.path_between",),
             note="Built in F4 and, like the seven pure operators, has no tool on "
                  "purpose: it walks the prescribed relation table in "
                  "`concepts.path_between` and mints nothing. `DOC 03 §12` is why it "
                  "mints nothing — a relation in the graph is not evidence — so its "
                  "only reachable use is widening a corpus QUERY along a reviewed "
                  "path, which the solver does through `variables[\"relates_to\"]`. "
                  "Capped at one intermediate; see `concepts.corpus_query`."),

    # ── temporal context: project history has a typed evidence route ─────────
    #
    # F5 built `cognition/temporal.py` and every one of these has a store call behind
    # it now — `search`, `facts_at`, `history`, `contradictions`, all bitemporal and
    # all tenant-scoped. Only explicitly recorded project history has the new
    # project_context lane and an allowlisted semantic query. Other temporal reads
    # remain blocked until their source and conflict contracts are wired.
    #
    # An operator is something a *plan* executes, so it needs a tool, and a tool that
    # returns a fact needs a lane to admit it under. The seven deployed lanes are
    # `file_graph exact_recalc derived corpus reference_data supplied_doc web`, and a
    # project's own recorded decision is none of them. Choosing one is an evidence-model
    # decision `DOC 02` does not make, and guessing it would put a project note in the
    # same lane as a BODYE passage or a recalculated KPI. It is recorded as an open design
    # item in `docs/cognitive-contracts.md §15`.
    #
    # It was assigned to F6 — *where a temporal read first has a consumer* — and **F6
    # shipped without taking the decision**, which is what the frozen `CLOSED_PHASES`
    # guard failed to say. F14 then measured what taking it costs: minting a lane
    # touches eight faces and re-freezes the F0 baseline. So the assignment is removed
    # rather than moved to the next phase along: no phase in the plan owns this, an
    # open authority decision does, and `BLOCKED` says so per operator.
    Operator("RETRIEVE_PROJECT_CONTEXT", "temporal", "query_semantic_graph",
             mints_lanes=("project_context",),
             note="F5 made this real and unreachable: `project_history.block_history` "
                  "and `temporal.search` supply explicitly recorded project decisions. "
                  "The allowlisted query materializes only owner/project-scoped facts; "
                  "these refs remain separate from workbook, BODYE and web authority."),
    Operator("RETRIEVE_TEMPORAL_FACT", "temporal",
             note="Two clocks exist since F5: `temporal.facts_at(as_of=, known_at=)` "
                  "answers 'what was true then, as we understood it then', which is "
                  "the question a single `as_of` silently gets wrong."),
    Operator("TRACE_FACT_HISTORY", "temporal",
             note="`temporal.history` — every window a subject and predicate had, "
                  "oldest first."),
    Operator("FIND_CONTRADICTIONS", "temporal",
             note="Supersession without deletion was the prerequisite and F5 has it: "
                  "`temporal.contradictions` returns both sides and the cause, never a "
                  "winner. Which side is the higher authority depends on the claim, "
                  "which is `temporal.prefers`."),

    # ── experience: none of three ─────────────────────────────────────────────
    Operator("RETRIEVE_STRATEGY", "experience", exactness="procedural",
             note="Procedural guidance only. It never mints a citable lane."),
    Operator("RETRIEVE_RECOVERY", "experience", exactness="procedural"),
    Operator("RETRIEVE_OPTIMIZATION_TIP", "experience", exactness="procedural"),

    # ── research: three of five ───────────────────────────────────────────────
    Operator("SEARCH_WEB", "research", "web_search",
             exactness="external", requires_web=True, mints_lanes=("web",)),
    Operator("OPEN_SOURCE", "research", "web_open",
             exactness="external", requires_web=True, mints_lanes=("web",)),
    Operator("SPAWN_RESEARCH_MISSION", "research", "web_research",
             alternates=("search_agent_knowledge",), asynchronous=True,
             exactness="external", requires_web=True, mints_lanes=("web",),
             note="Bounded background research from a URL. Not yet the planner/worker "
                  "mission engine, which is F6."),
    Operator("EXTRACT_CLAIMS", "research",
             note="`save_web_knowledge` prepares a save intent for human confirmation, "
                  "which is consent, not extraction: nothing decomposes a page into "
                  "subject/predicate/value claims."),
    Operator("CROSS_VALIDATE_CLAIM", "research",
             note="Needs two independent sources and the contradiction states."),

    # ── pure: seven, none of them tools, and that is correct ──────────────────
    #
    # These run in the solver. They are listed because a plan must be able to name
    # them, and because ARITHMETIC carries the rule that makes the whole algebra safe.
    Operator("FILTER", "pure", exactness="derived", mints_lanes=("derived",),
             implemented_by=("cognition.pure.op_filter",),
             note="In-process over already-admitted evidence."),
    Operator("COMPARE", "pure", exactness="derived", mints_lanes=("derived",),
             implemented_by=("cognition.pure.op_compare",)),
    Operator("GROUP", "pure", exactness="derived", mints_lanes=("derived",),
             implemented_by=("cognition.pure.op_group",)),
    Operator("RANK", "pure", exactness="derived", mints_lanes=("derived",),
             implemented_by=("cognition.pure.op_rank",)),
    Operator("ARITHMETIC", "pure", exactness="derived", mints_lanes=("derived",),
             implemented_by=("cognition.pure.op_arithmetic",),
             note="May calculate over already-evidenced inputs and MUST mint derived "
                  "evidence carrying the exact input refs. An operator that produces a "
                  "number without input refs is the defect the whole platform is built "
                  "to refuse."),
    Operator("SET_DIFFERENCE", "pure", exactness="derived",
             mints_lanes=("derived",),
             implemented_by=("cognition.pure.op_set_difference",)),
    Operator("CHECK_COMPLETENESS", "pure", exactness="none",
             implemented_by=("cognition.pure.op_check_completeness",),
             note="Reads the evidence contract and reports which obligations are "
                  "unmet. Mints nothing — it is the question, not an answer."),
)

#: The eight unimplemented operators whose STORE ALREADY EXISTS, with the measured
#: reason each has no tool. None of them is waiting for a phase's workload, which is why
#: `owner_phase` is empty on all eight: they are waiting for a decision nobody has taken
#: or for a pipeline nobody has wired, and those are different things from unfinished
#: work.
#:
#: WHY THIS IS A DICTIONARY AND NOT A COMMENT
#:
#: For eight phases these operators carried `owner_phase="F6"` or `"F8"` while F6 and F8 were
#: closed, and the guard that existed to catch exactly that had been frozen at F4. A
#: comment would have rotted the same way. `tests/test_concepts.py` partitions every
#: unimplemented operator across this map, `implemented_by`, and the open phases, so a
#: ninth arrival has to be classified — and it pins the two measurements that make these
#: reasons TRUE, so wiring a promotion path or a context assembler reddens a test and
#: forces the entry to be re-read rather than left standing.
#:
#: THE DECISION THIS RECORDS: do not offer the tools. `DOC 04 §9` names
#: `retrieve_experience` and `DOC 02 §8` names `search_temporal_context` and
#: `trace_fact_history`, and all three would be tools the production path cannot feed —
#: the rule `DOC 07 §11` states for the causal tools and `CLAUDE.md` states generally.
#: An offered tool that always returns nothing costs catalogue budget (`DOC 01 §35`) and
#: teaches the model that a whole brain is empty.
BLOCKED: dict[str, str] = {
    # ── Brain D: the store is WRITE-ONLY in production ────────────────────────
    #
    # Extraction is wired — `consolidation` calls `extractor.extract`, which
    # `turn_tasks` schedules when a durable turn closes — so candidates really are
    # written. Promotion is not: `record_evaluation`, `verdict` and `promote` exist,
    # are tested, and have **no caller anywhere in `app/`**. `RETRIEVABLE` is
    # `{"approved"}`, so `experience.retrieve` can never return a row, and a tool over
    # it would be one that cannot work until somebody approves an experience.
    #
    # `DOC 04 §8` makes promotion a replay benchmark, which is `DOC 05 §9`'s three
    # replay modes — F12's O3, still open as deferred row F12-2. This is the flywheel
    # of `DOC 15 §19` open at exactly one link.
    "RETRIEVE_RECOVERY":
        "`experience.retrieve` implements `DOC 04 §9` in full — the eight ranking "
        "dimensions, the tool-availability filter, owner isolation — and can never "
        "return a row: `RETRIEVABLE` is `{'approved'}` and nothing in `app/` calls "
        "`record_evaluation` or `promote`, so every tip the extractor writes stays "
        "`candidate` for ever. The missing piece is the replay benchmark `DOC 04 §8` "
        "requires for promotion, which is F12's O3 (deferred row F12-2).",
    "RETRIEVE_STRATEGY":
        "Blocked twice. Same write-only store as `RETRIEVE_RECOVERY`, and one step "
        "further back there is nothing to approve: `extractor` produces recovery tips "
        "only, because `DOC 14` W8 activates only those and a strategy tip needs a "
        "trajectory comparison rather than a failure followed by a success.",
    "RETRIEVE_OPTIMIZATION_TIP":
        "As `RETRIEVE_STRATEGY`. `DOC 04 §2`'s optimisation class needs an outcome to "
        "compare against, which is the replay harness of F12's O3 — the same missing "
        "piece that blocks promotion, arriving from the other direction.",

    "RETRIEVE_TEMPORAL_FACT":
        "`temporal.facts_at(as_of=, known_at=)` exists and answers the two-clock "
        "question a single `as_of` gets wrong. Same lane blocker: admitting the fact "
        "into an answer needs a lane `DOC 15 §10` does not have.",
    "TRACE_FACT_HISTORY":
        "`temporal.history` exists. Same lane blocker, and `DOC 02 §8` is emphatic "
        "that what a tool publishes is **source refs** rather than graph refs — which "
        "is the decision, not a detail of it.",
    "FIND_CONTRADICTIONS":
        "`temporal.contradictions` exists and returns both sides with the cause, never "
        "a winner. Same lane blocker, and the harder half: a contradiction shown in an "
        "answer cites two facts, so it needs the lane twice over.",

    # ── research: the claim extractor does not exist ──────────────────────────
    "EXTRACT_CLAIMS":
        "`DOC 05 §2`'s `ClaimExtractor` is the one module of the nine that F12 "
        "recorded as having no implementation at all. `save_web_knowledge` prepares a "
        "save intent for human confirmation, which is consent rather than extraction: "
        "nothing decomposes a page into subject/predicate/value claims.",
    "CROSS_VALIDATE_CLAIM":
        "Needs `EXTRACT_CLAIMS` first. `DOC 06 §9`'s six cross-validation states "
        "compare claims across independent sources, and nothing produces a claim to "
        "compare.",
}


#: Names that appear only in `DOC 03`'s worked examples and are not operators of their
#: own. Recorded so a plan naming one is corrected rather than silently accepted, and
#: so the algebra stays closed at 34.
EXAMPLE_ALIASES: dict[str, str] = {
    "LOCATE": "LOCATE_CONCEPT",
    "DIFF": "COMPARE_WORKBOOKS",
    "RESOLVE_CONCEPT": "LOCATE_CONCEPT",
    "RETRIEVE_PROJECT_RATIONALE": "RETRIEVE_PROJECT_CONTEXT",
    "RETRIEVE_STANDARD_IF_NEEDED": "RETRIEVE_STANDARD",
    "FILTER_BY_FORWARD_IMPACT": "FILTER",
    "SEARCH_NODES": "READ_CELL",
}

#: Not operators at all: the contract check and the synthesis step of the control
#: plane. `DOC 03 §1` uses them in a plan sketch, which is where the confusion starts.
NOT_OPERATORS: frozenset[str] = frozenset({"VERIFY_EVIDENCE", "SYNTHESIZE"})

_BY_NAME = {op.name: op for op in OPERATORS}


def get(name: str) -> Operator:
    """Resolve an operator, following an example alias rather than inventing one."""
    key = name.strip().upper()
    if key in _BY_NAME:
        return _BY_NAME[key]
    if key in EXAMPLE_ALIASES:
        return _BY_NAME[EXAMPLE_ALIASES[key]]
    if key in NOT_OPERATORS:
        raise KeyError(
            f"{key} is a control-plane step, not an operator — it belongs to the "
            "contract check or to synthesis")
    raise KeyError(f"no operator {name!r}; the algebra is closed at {len(OPERATORS)}")


def names() -> tuple[str, ...]:
    return tuple(op.name for op in OPERATORS)


def by_family(family: Family) -> tuple[Operator, ...]:
    return tuple(op for op in OPERATORS if op.family == family)


def implemented() -> tuple[Operator, ...]:
    return tuple(op for op in OPERATORS if op.implemented)


def unimplemented() -> tuple[Operator, ...]:
    """Operators with no tool, each naming the phase that owns it."""
    return tuple(op for op in OPERATORS if not op.implemented)


def tools_for(name: str) -> tuple[str, ...]:
    return get(name).tools


#: Tool name -> operator. Built once, primary before alternates, so a tool that is
#: several operators' alternate resolves to the one that owns it. `read_file` is
#: `READ_CELL`'s primary and nobody else's, while `trace_cell` is an alternate of three
#: and resolves to the first that declares it — which is deliberate rather than
#: arbitrary: the reverse direction is a convenience for labelling an observed call,
#: not the solver's forward choice.
_BY_TOOL: dict[str, str] = {}
for _op in OPERATORS:
    if _op.primary and _op.primary not in _BY_TOOL:
        _BY_TOOL[_op.primary] = _op.name
for _op in OPERATORS:
    for _alt in _op.alternates:
        _BY_TOOL.setdefault(_alt, _op.name)
del _op


def for_tool(tool_name: str, args: Optional[dict] = None) -> Optional[Operator]:
    """Which operator an observed tool call belongs to, or None.

    `None` is a real answer, not a gap to paper over: several live tools are not
    operators of this algebra — `remember` writes a memory block, `read_result`
    re-opens a spilled payload, `export_answer` is deprecated. Labelling them with the
    nearest-looking operator would put a false `operator_id` on a span, and a trace is
    worth less than nothing once it is confidently wrong.
    """
    # One allowlisted tool serves several typed semantic queries. Only its project
    # history query mints the project_context lane; labelling metadata navigation the
    # same way would assign false authority to it.
    if (str(tool_name) == "query_semantic_graph"
            and (not isinstance(args, dict)
                 or args.get("query_type") != "project_context")):
        return None
    name = _BY_TOOL.get(str(tool_name))
    return _BY_NAME[name] if name else None


def unmapped_tools(live_tools: Iterable[str]) -> tuple[str, ...]:
    """Live tools no operator claims — the honest complement of `for_tool`."""
    return tuple(sorted(t for t in live_tools if t not in _BY_TOOL))
