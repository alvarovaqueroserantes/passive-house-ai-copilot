"""The cognitive types: a task, what counts as proof for it, and the operators.

WHY THESE EXIST, AND WHAT KILLED THE LAST ATTEMPT

This repository already built a plan store with per-step status and dependencies. It
ran for about three and a half weeks against real turns and produced 372 ledgers with
1,179 steps before being deleted on 2026-09-08 (see `app/memory.py`, which now carries
the correction: the deletion note said it held zero rows).

The surviving data says two separate things, and only one of them is a design problem.

The **shape was right**. 364 of the 372 ledgers — 97% — used step dependencies, 870
edges in all, with a median of three steps. Nobody has to guess whether a DAG is the
correct model here; it was used that way, at volume, by the model itself.

The shape was **not driven**. Of the 253 ledgers marked `done`, 144 of them — 56% —
still had steps sitting at `pending`, 247 such steps between them. Exactly one step in
the entire corpus was ever marked `failed`. So the plan was written, the plan was
declared complete, and more than half the time the work inside it was not finished and
nothing noticed.

That is the failure this module is shaped around. A status field that anything may set
to anything is decoration. So:

  * the state machine here is **closed**: `advance` refuses a transition that is not in
    `ALLOWED_TRANSITIONS`, rather than accepting a string;
  * reaching `GROUNDED` is **gated on the dependencies**, not on the caller's opinion;
  * and the same invariant is expressible as a query, so a bug that bypasses the write
    path is still detectable afterwards (`task_graph.audit_grounded_without_dependencies`).

A convention would have been cheaper and would have failed the same way twice.

WHAT THIS IS NOT

Not a second Evidence Ledger. An `EvidenceRequirement` says which lanes may satisfy an
obligation; the Ledger remains the only thing that decides whether a claim is citable
(`DOC 03 §12`: "no crear un segundo Evidence Ledger dentro del solver"). Not a planner
either — nothing here decides what to do. And it does not touch the interactive answer
path: `DOC 01 §40` is explicit that Wave 1 leaves that alone.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Literal, Optional

# ── state ────────────────────────────────────────────────────────────────────
#
# The nine states of `DOC 01 §10`, verbatim. Five are terminal, and the split
# matters more than the list: `GROUNDED` is the only terminal state that means the
# obligation was met, which is what makes the dependency gate expressible.

PLANNED = "planned"
READY = "ready"
RUNNING = "running"
GROUNDED = "grounded"
BLOCKED = "blocked"
INSUFFICIENT = "insufficient"
CONFLICTED = "conflicted"
FAILED = "failed"
CANCELLED = "cancelled"

STATES: tuple[str, ...] = (
    PLANNED, READY, RUNNING, GROUNDED, BLOCKED,
    INSUFFICIENT, CONFLICTED, FAILED, CANCELLED,
)

#: Nothing leaves these.
TERMINAL_STATES: frozenset[str] = frozenset(
    {GROUNDED, INSUFFICIENT, CONFLICTED, FAILED, CANCELLED})

#: The only terminal state that means the obligation was actually satisfied. A task
#: that ended `insufficient` ended honestly; it did not end *done*, and a dependent
#: task must not treat it as one. Conflating these two is how 247 pending steps ended
#: up inside ledgers marked complete.
SATISFIED_STATES: frozenset[str] = frozenset({GROUNDED})

#: A closed transition table. Anything absent from it is refused, so a typo cannot
#: invent a state and a caller cannot skip the middle of the machine.
ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    PLANNED: frozenset({READY, BLOCKED, CANCELLED, FAILED}),
    # BLOCKED is reachable from READY too: a dependency can fail after this task was
    # already eligible to run.
    READY: frozenset({RUNNING, BLOCKED, CANCELLED, FAILED}),
    RUNNING: frozenset({GROUNDED, INSUFFICIENT, CONFLICTED, FAILED, CANCELLED, BLOCKED}),
    # A block is not a death sentence — the dependency may land later.
    BLOCKED: frozenset({READY, CANCELLED, FAILED, INSUFFICIENT}),
    GROUNDED: frozenset(),
    INSUFFICIENT: frozenset(),
    CONFLICTED: frozenset(),
    FAILED: frozenset(),
    CANCELLED: frozenset(),
}


def is_terminal(state: str) -> bool:
    return state in TERMINAL_STATES




def may_transition(current: str, nxt: str) -> bool:
    return nxt in ALLOWED_TRANSITIONS.get(current, frozenset())


class TransitionRefused(ValueError):
    """A state change the machine does not allow, named rather than silently taken."""


class DependencyNotSatisfied(TransitionRefused):
    """`GROUNDED` was claimed while a dependency had not been satisfied.

    The specific refusal the 2026-08 data says is needed. Separate from its parent so
    a caller can distinguish "that transition does not exist" from "that transition
    exists and this task has not earned it yet".
    """


# ── what counts as proof ─────────────────────────────────────────────────────

@dataclass(frozen=True)
class EvidenceRequirement:
    """One obligation: what must be shown, and which lanes may show it.

    The shape is `DOC 03 §4`'s, which is the only one of the corpus's three that is
    complete; the other two are its serialisations (see `docs/cognitive-contracts.md`).

    `allowed_lanes` is an authority policy, not a hint. A corpus passage cannot satisfy
    a requirement whose lanes are `{"exact_recalc"}`, however well it reads — that is
    the same rule the platform already enforces when it refuses to let a file tool be
    the source of a standard's limit.
    """

    name: str
    allowed_lanes: frozenset[str] = frozenset()
    min_count: int = 1
    exact_required: bool = False
    freshness: Optional[str] = None
    scope: Optional[str] = None
    #: The PHPP ontology concept this obligation concerns. A value and a criterion
    #: in the same plan may intentionally name different concepts.
    concept_id: Optional[str] = None
    #: Operators that may discharge this obligation. Empty means "any that mints an
    #: allowed lane".
    #:
    #: NOT IN `DOC 03 §4`, AND ADDED BECAUSE A LANE IS TOO COARSE. Six workbook
    #: operators all mint `file_graph` and they answer completely different questions:
    #: asked for a computational path, a solver ranking only on lane and cost picks
    #: `CHECK_COMPLIANCE` — cheap, correct lane, and an answer about criteria rather
    #: than about the path. Cost is the tie-breaker among operators that actually
    #: answer the obligation, which is what `DOC 03 §11` means and not quite what it
    #: says.
    operators: tuple[str, ...] = ()

    def satisfied_by(self, lanes: "list[str] | tuple[str, ...] | frozenset[str]") -> bool:
        """Whether evidence drawn from `lanes` can discharge this requirement.

        Counts refs **in an allowed lane**, not refs in total: five corpus passages do
        not add up to one exact recalculation. With no lanes declared the requirement
        is unconstrained and any `min_count` refs will do.
        """
        if not self.allowed_lanes:
            return len(tuple(lanes)) >= self.min_count
        usable = [lane for lane in lanes if lane in self.allowed_lanes]
        return len(usable) >= self.min_count


# ── the task ─────────────────────────────────────────────────────────────────

TaskKind = Literal["turn", "operation", "synthesis"]

#: Deliberately the vocabulary the 372 surviving ledgers were written in
#: (`memory.STEP_KINDS`), so that corpus stays readable against the new model rather
#: than becoming an orphan a second time.
LEGACY_STEP_KINDS: tuple[str, ...] = ("research", "compute", "propose", "answer")


def new_task_id() -> str:
    return "t" + uuid.uuid4().hex[:15]


@dataclass
class CognitiveTask:
    """One unit of obligated work, and what it depends on.

    Mutable on purpose: the store advances `state` in place and the caller reads it
    back. `depends_on` holds task ids — the edge the previous attempt used 870 times
    and the current `jobs` table does not have at all.
    """

    id: str = field(default_factory=new_task_id)
    conversation_id: str = ""
    owner: str = ""
    objective: str = ""
    kind: TaskKind = "operation"
    state: str = PLANNED
    #: Ids of tasks that must be satisfied before this one may be grounded.
    depends_on: tuple[str, ...] = ()
    #: The operator this task runs, when it runs one. `DOC 14` Wave 2 requires spans to
    #: carry an `operator_id`; this is where it comes from, rather than from nowhere.
    operator: Optional[str] = None
    #: Stable id of the step within its plan, so a trace can be joined back to it.
    operator_id: Optional[str] = None
    requirements: tuple[EvidenceRequirement, ...] = ()
    #: Ref ids admitted against this task. Ids only: the Ledger owns the refs.
    evidence_refs: tuple[str, ...] = ()
    parent_id: Optional[str] = None
    attempts: int = 0
    result_summary: str = ""
    #: Wall-clock seconds this task is allowed. `DOC 15 §2.4` requires a budget on the
    #: task; the `cognitive_tasks` table of `DOC 01 §26` does not have the column.
    budget_s: Optional[float] = None
    created_at: float = 0.0
    updated_at: float = 0.0

    def unmet_requirements(self, lanes: "list[str] | tuple[str, ...]") -> tuple[str, ...]:
        """Which obligations the given evidence lanes do not discharge, by name."""
        return tuple(r.name for r in self.requirements if not r.satisfied_by(lanes))
