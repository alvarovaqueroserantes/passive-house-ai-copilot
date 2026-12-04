"""Live supervision for long-horizon work: four rules, and no privilege at all.

`DOC 11 §0` scopes it: design search, deep research, multi-scenario optimisation, bulk
certification review, long-running knowledge acquisition. And the limit — *no usar
supervisor LLM en cada lookup o tool call barato.*

WHY THE ENTRY COST WAS ALREADY PAID

`DOC 11 §4` requires intervention only at **cooperative checkpoints**, to avoid race
conditions. The deployed runner already has exactly that shape:
`jobs_runner.checkpoint()` persists progress and stops the worker at a safe boundary, and
`cancellation_requested()` *"reads cancellation intent from SQLite, not from an
in-process flag"* — so it works across processes and survives a restart.

A directive is therefore the same shape as a cancellation: a row the supervisor writes
and the worker reads at its next checkpoint. Nothing here polls a thread, holds a lock or
interrupts anything mid-operation, and the property that makes that safe was built in
PR #130 rather than here.

STEERING IS PLANNING, NOT PRIVILEGE ESCALATION (`DOC 11 §14`)

The supervisor may not change owner or scope, relax the evidence policy, skip plan mode,
publish a claim, or run a write tool without the worker's own gate. Those are five
sentences in the document and **five absent fields** here: a `Directive` carries an
intervention name from a closed set, a reason, and at most a list of *branch labels to
stop pursuing*. There is no owner field, no lane field, no tool field and no value field,
so there is nothing to escalate with.

**`NARROW_SCOPE` is not about tenant scope**, and the collision of words is worth saying
out loud. It narrows the *search* — which questions or lever branches are still worth
paying for. `DOC 11 §14`'s prohibition is about *owner/scope*, the isolation boundary.
`Directive.drop` holds branch labels and `apply_to` refuses anything that looks like an
owner or a project id.

RULES BEFORE A MODEL (`DOC 11 §10`, `§6`)

The four deterministic rules come first, and `§6` adds the one that matters most:
*nunca sustituir el exact evaluator con supervisor guess.* A supervisor may stop a
branch; it may never supply the number the branch would have produced.

`§9` would put a small, fast model where the rules are not enough, and `§15`'s P3 calls
that a **shadow** supervisor. Neither is here: a model that steers real work needs the
three-arm comparison of `§13` — worker-only against rule-supervised against
LLM-supervised — and that comparison is real turns on the deployed machine.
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


class SupervisorError(ValueError):
    """A refused directive, with the reason named."""


class SteeringRefused(RuntimeError):
    """Raised inside a worker when a directive ends its run.

    Distinct from `jobs_runner.JobCancelled`: the owner did not ask for this, the
    supervisor did, and the job's outcome is *stopped for a reason* rather than
    *cancelled*. `DOC 11 §13` measures `abort correctness`, which needs the two apart.
    """

    def __init__(self, intervention: str, reason: str):
        super().__init__(f"{intervention}: {reason}")
        self.intervention = intervention
        self.reason = reason


#: `DOC 11 §3`'s seven, verbatim and in order.
INTERVENTIONS: tuple[str, ...] = (
    "CONTINUE", "REDIRECT", "NARROW_SCOPE", "ADD_CHECK", "PAUSE", "ABORT",
    "REQUEST_HUMAN",
)

#: What each intervention can actually do today, measured against the deployed runner.
#: Kept as data because the plan's own reading of `DOC 11 §3` was that three of the
#: seven had no channel at all — and now they do, through one that already survives a
#: restart.
INTERVENTION_STATE: dict[str, str] = {
    "CONTINUE": "implicit — the absence of a directive",
    "REDIRECT": "a reason and a set of branches to stop pursuing; the worker chooses "
                "what to do instead, because the supervisor may not supply an answer",
    "NARROW_SCOPE": "the same channel, and it narrows the SEARCH rather than the "
                    "tenant scope — see the module docstring",
    "ADD_CHECK": "names an obligation the worker must satisfy before finishing",
    "PAUSE": "the worker stops at its next checkpoint and the job is requeued, which "
             "`conversations.requeue_job` already does",
    "ABORT": "raises `SteeringRefused` at the checkpoint — distinct from the owner's "
             "own `JobCancelled`",
    "REQUEST_HUMAN": "persists the checkpoint and stops; `DOC 11 §11` wants the user "
                     "able to approve continuing or change the objective, and the "
                     "approval route is not built",
}

#: `DOC 11 §4`'s five checkpoint triggers.
CHECKPOINT_TRIGGERS: tuple[str, ...] = (
    "before_expensive_dispatch", "after_evidence_contradiction", "after_n_minutes",
    "after_failure_or_recovery", "before_commit_or_write",
)

#: How often a long worker should offer a checkpoint on time alone. Two minutes: long
#: enough that a checkpoint is not the cost, short enough that a 20-minute design
#: search offers ten chances to stop. `DOC 11 §9` notes the supervisor *puede
#: ejecutarse con menor frecuencia* than the worker.
CHECKPOINT_SECONDS = 120.0

#: `DOC 11 §10`'s rule names, in the order `decide` applies them.
RULES: tuple[str, ...] = (
    "identical_expensive_call", "budget_low", "contradiction_found",
    "no_primary_source",
)


#: J5. What each intervention costs if it is wrong, which is **not** the same as how
#: confident anybody is that it is right. `DOC 18 §7.11`'s bands are a function of
#: both, and the risk is the one that caps: *nunca permitir que System 1 mate o
#: modifique trabajo irreversible fuera de las políticas de System 0.*
#:
#: `DecisionPolicy.risk_class` cannot express this — it prices a whole decision, and
#: here the price is **per option**. `CONTINUE` costs nothing and `ABORT` ends work
#: the owner asked for, in the same choice.
INTERVENTION_RISK: dict[str, str] = {
    "CONTINUE": "low",        # the absence of an action
    "ADD_CHECK": "low",       # asks for more work; nothing already done is lost
    "NARROW_SCOPE": "medium", # stops spending on a branch — a path is lost, not work
    "REDIRECT": "medium",
    "PAUSE": "high",          # stops the worker
    "REQUEST_HUMAN": "high",
    "ABORT": "irreversible",  # ends work the owner asked for
}

#: `DOC 18 §7.11`'s three policy outcomes, in increasing order of who is involved.
BANDS: tuple[str, ...] = ("automatic", "system2", "human")


def steerable() -> tuple[str, ...]:
    """The interventions a decision model may propose, DERIVED from what stops work.

    The deterministic rule in `decide` reaches exactly four of the seven and never
    stops a worker — and that is not a coincidence to be preserved by hand. An
    intervention that stops a worker is, by `DOC 18 §7.11`'s last line, outside what
    System 1 may do at all, so the set is read off `Directive.stops_the_worker`
    rather than typed. Adding an eighth intervention therefore classifies itself.

    Same move as `context.keep_class` having no `must_keep` option in J3: a model
    that *can* return `ABORT` is a model that can also return it wrongly, and the
    failure mode is a customer's 20-minute design search ended on a guess.
    """
    out: list[str] = []
    for name in INTERVENTIONS:
        probe = Directive(job_id="probe", intervention=name, reason="classification")
        if not probe.stops_the_worker:
            out.append(name)
    return tuple(out)


def band(intervention: str, action: str) -> str:
    """`DOC 18 §7.11`'s three bands: the confidence band, **capped by the risk**.

    `action` is what `DecisionPolicy.decide_action` made of the confidence — `act`,
    `verify` or `fallback`. Three clauses, one per line of the document:

        clear + low-risk  → automatic supervisor action
        uncertain         → System 2 supervisor
        high-risk         → System 2 / human checkpoint

    The order matters and it is risk-first. A high-risk intervention at confidence
    0.999 is still a human checkpoint, because `§7.11`'s prohibition is about what
    the action DOES, not about how sure anybody is.
    """
    risk = INTERVENTION_RISK.get(intervention)
    if risk is None:
        raise SupervisorError(
            f"{intervention!r} has no risk class, so no band can be computed for it. "
            "An unpriced intervention would default to the cheapest, which is the "
            "one mistake this table exists to prevent.")
    if risk in ("high", "irreversible"):
        return "human"
    if risk == "low" and action == "act":
        return "automatic"
    return "system2"


# ── the compact stream (`DOC 11 §2`) and the heartbeat (`§8`) ───────────────

@dataclass(frozen=True)
class Observation:
    """What the supervisor sees. `DOC 11 §2`'s seven items and nothing else.

    *No necesita toda la conversación raw.* That is not an optimisation: a supervisor
    handed the transcript would be reading the user's words, and the decisions it is
    allowed to make are about budget, repetition and evidence — none of which is in
    the prose.
    """

    objective: str
    #: Task ids in the graph, and which of them are done.
    tasks: tuple[str, ...] = ()
    completed: tuple[str, ...] = ()
    #: The action about to happen, as a tool or operator name.
    current_action: str = ""
    #: Evidence ref ids admitted since the last checkpoint, and their lanes.
    new_evidence: tuple[str, ...] = ()
    lanes: tuple[str, ...] = ()
    #: Error codes, not messages.
    errors: tuple[str, ...] = ()
    seconds_left: Optional[float] = None
    expensive_calls_left: Optional[int] = None
    #: Counters the rules read. Names rather than payloads.
    expensive_calls_made: tuple[str, ...] = ()
    contradictions: int = 0
    primary_sources: int = 0
    sources_seen: int = 0


@dataclass(frozen=True)
class Heartbeat:
    """`DOC 11 §8`'s payload, which is what a worker publishes between checkpoints."""

    job_id: str
    stage: str
    objective_progress: float = 0.0
    seconds_left: Optional[float] = None
    expensive_calls_left: Optional[int] = None
    latest_evidence: tuple[str, ...] = ()
    failures: tuple[str, ...] = ()
    next_intent: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id, "stage": self.stage,
            "objective_progress": round(float(self.objective_progress), 3),
            "budget": {"seconds_left": self.seconds_left,
                       "expensive_calls_left": self.expensive_calls_left},
            "latest_evidence": list(self.latest_evidence),
            "failures": list(self.failures),
            "next_intent": self.next_intent,
        }


# ── the directive, and the five fields it does not have ────────────────────

@dataclass(frozen=True)
class Directive:
    """One bounded instruction to a worker.

    `DOC 11 §14`'s five prohibitions are five absent fields. There is no `owner`, no
    `scope`, no `lane`, no `tool` and no `value` — so a directive cannot change a
    tenant boundary, relax an evidence policy, skip plan mode, run a write or publish a
    claim, and no check has to remember to stop it.

    `drop` holds **branch labels**: questions, lever names, source classes the worker
    should stop spending on. `require` holds obligation names for `ADD_CHECK`.
    """

    job_id: str
    intervention: str
    reason: str
    rule: str = ""
    drop: tuple[str, ...] = ()
    require: tuple[str, ...] = ()
    created_at: float = 0.0

    def __post_init__(self) -> None:
        if self.intervention not in INTERVENTIONS:
            raise SupervisorError(
                f"{self.intervention!r} is not an intervention; the seven of "
                f"`DOC 11 §3` are {list(INTERVENTIONS)}")
        if not self.reason.strip():
            raise SupervisorError(
                "a directive with no reason cannot be audited, and `DOC 11 §13` "
                "measures `bad redirect rate` — which needs to know why each one "
                "happened")
        if self.rule and self.rule not in RULES:
            raise SupervisorError(f"{self.rule!r} is not a deterministic rule")
        for label in self.drop + self.require:
            _refuse_privilege(label)

    @property
    def stops_the_worker(self) -> bool:
        return self.intervention in ("PAUSE", "ABORT", "REQUEST_HUMAN")


#: Words that would turn a branch label into a privilege change. `DOC 11 §14` is about
#: owner and scope; `NARROW_SCOPE` is about the search. The two collide in English and
#: this is where they are kept apart.
_PRIVILEGE_WORDS = ("owner", "scope=", "project_id", "tenant", "@", "lane=",
                    "approve", "publish")


def _refuse_privilege(label: str) -> None:
    text = str(label).lower()
    for word in _PRIVILEGE_WORDS:
        if word in text:
            raise SupervisorError(
                f"{label!r} reads like a privilege change rather than a branch to "
                f"stop pursuing ({word!r}). `DOC 11 §14`: steering is planning, not "
                "privilege escalation — NARROW_SCOPE narrows the search, never the "
                "tenant boundary.")


# ── the four deterministic rules (`DOC 11 §10`) ────────────────────────────

def decide(observation: Observation, *, job_id: str,
           primary_source_threshold: int = 5) -> Directive:
    """Apply `DOC 11 §10`'s four rules, in order, and return one directive.

    Deterministic, and first for the reason `DOC 11 §6` gives: the rules come before a
    model, and **a supervisor never substitutes the exact evaluator's number with a
    guess.** Every branch below either stops work or asks for work; none of them
    supplies a result.

    `CONTINUE` is the default and it is the common case. `DOC 11 §0` is explicit that a
    supervisor is for work long enough to justify one.
    """
    if not job_id:
        raise SupervisorError("a directive with no job cannot reach a worker")

    # 1. identical expensive call → stop. The loop already refuses an identical call
    #    within a turn; this is the same defect across a long job's branches, where the
    #    refusal cannot see it because each branch looks new.
    repeated = _first_repeat(observation.expensive_calls_made)
    if repeated:
        return Directive(
            job_id=job_id, intervention="NARROW_SCOPE", rule="identical_expensive_call",
            reason=f"{repeated!r} has already been paid for in this job",
            drop=(repeated,))

    # 2. budget low → force synthesis. Not abort: the work done so far is worth
    #    reporting, and `DOC 06 §10`'s *útil y explícitamente incompleto* is the shape
    #    that reports it.
    if observation.seconds_left is not None and observation.seconds_left <= 60:
        return Directive(
            job_id=job_id, intervention="ADD_CHECK", rule="budget_low",
            reason=f"{observation.seconds_left:.0f}s left — finish with what is "
                   "already grounded rather than starting a branch that cannot land",
            require=("synthesise_now",))
    if observation.expensive_calls_left is not None and \
            observation.expensive_calls_left <= 0:
        return Directive(
            job_id=job_id, intervention="ADD_CHECK", rule="budget_low",
            reason="no expensive calls left in this job's budget",
            require=("synthesise_now",))

    # 3. contradiction found → require a resolution task. Not a decision about which
    #    side is right: `DOC 02 §9` keeps both and names the cause, and a supervisor
    #    picking one would be the collapse that document refuses.
    if observation.contradictions:
        return Directive(
            job_id=job_id, intervention="ADD_CHECK", rule="contradiction_found",
            reason=f"{observation.contradictions} unresolved contradiction(s) — "
                   "resolve or record them before continuing",
            require=("resolve_contradictions",))

    # 4. no primary source after a threshold → alter the source strategy. `DOC 11 §5`'s
    #    worked example, and the redirect names what to stop rather than what to find.
    if observation.sources_seen >= primary_source_threshold and \
            observation.primary_sources == 0:
        return Directive(
            job_id=job_id, intervention="REDIRECT", rule="no_primary_source",
            reason=f"{observation.sources_seen} sources and none primary — stop "
                   "spending on secondary reporting",
            drop=("secondary_article", "forum_community"))

    return Directive(job_id=job_id, intervention="CONTINUE",
                     reason="no rule fired")


def _first_repeat(calls: Iterable[str]) -> Optional[str]:
    seen: set[str] = set()
    for call in calls:
        key = str(call).strip()
        if not key:
            continue
        if key in seen:
            return key
        seen.add(key)
    return None


# ── the channel: a row, read at a cooperative boundary ─────────────────────

_SCHEMA = """
CREATE TABLE IF NOT EXISTS supervisor_directives (
    id           TEXT PRIMARY KEY,
    job_id       TEXT NOT NULL,
    intervention TEXT NOT NULL,
    reason       TEXT NOT NULL,
    rule         TEXT NOT NULL DEFAULT '',
    drop_json    TEXT NOT NULL DEFAULT '[]',
    require_json TEXT NOT NULL DEFAULT '[]',
    created_at   REAL NOT NULL,
    applied_at   REAL
);
CREATE INDEX IF NOT EXISTS idx_supervisor_directive_job
    ON supervisor_directives(job_id, applied_at, created_at);

CREATE TABLE IF NOT EXISTS supervisor_interventions (
    id            TEXT PRIMARY KEY,
    job_id        TEXT NOT NULL,
    intervention  TEXT NOT NULL,
    rule          TEXT NOT NULL DEFAULT '',
    reason        TEXT NOT NULL,
    trigger       TEXT NOT NULL DEFAULT '',
    outcome       TEXT NOT NULL DEFAULT '',
    observed_json TEXT NOT NULL DEFAULT '{}',
    at            REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_supervisor_intervention_job
    ON supervisor_interventions(job_id, at);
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


def direct(directive: Directive) -> Optional[str]:
    """Queue a directive for a worker. `CONTINUE` writes nothing.

    Written to SQLite rather than handed to a thread, for the reason
    `jobs_runner.cancellation_requested` states about cancellation: an in-process flag
    does not survive a restart and cannot cross a process. The supervisor may not even
    be the process running the worker.
    """
    if directive.intervention == "CONTINUE":
        return None
    did = f"sd_{uuid.uuid4().hex[:16]}"
    with _lock:
        conn = _connect()
        conn.execute(
            """INSERT INTO supervisor_directives
               (id, job_id, intervention, reason, rule, drop_json, require_json,
                created_at, applied_at)
               VALUES (?,?,?,?,?,?,?,?,NULL)""",
            (did, directive.job_id, directive.intervention, directive.reason,
             directive.rule, json.dumps(list(directive.drop)),
             json.dumps(list(directive.require)),
             directive.created_at or time.time()))
        conn.commit()
    return did


def pending(job_id: str) -> Optional[Directive]:
    """The oldest unapplied directive for this job, or `None`."""
    if not job_id:
        return None
    with _lock:
        conn = _connect()
        row = conn.execute(
            "SELECT * FROM supervisor_directives WHERE job_id = ? AND applied_at IS "
            "NULL ORDER BY created_at ASC LIMIT 1", (job_id,)).fetchone()
    if row is None:
        return None
    return Directive(
        job_id=row["job_id"], intervention=row["intervention"], reason=row["reason"],
        rule=row["rule"], drop=tuple(json.loads(row["drop_json"] or "[]")),
        require=tuple(json.loads(row["require_json"] or "[]")),
        created_at=row["created_at"])


def _mark_applied(job_id: str, intervention: str) -> None:
    with _lock:
        conn = _connect()
        conn.execute(
            """UPDATE supervisor_directives SET applied_at = ?
               WHERE id = (SELECT id FROM supervisor_directives
                           WHERE job_id = ? AND intervention = ? AND applied_at IS NULL
                           ORDER BY created_at ASC LIMIT 1)""",
            (time.time(), job_id, intervention))
        conn.commit()


def log_intervention(*, job_id: str, intervention: str, reason: str, rule: str = "",
                     trigger: str = "", outcome: str = "",
                     observed: Optional[dict[str, Any]] = None) -> str:
    """`DOC 11 §12`'s `intervention_log`, as a row.

    Every directive that reaches a worker is logged whether it changed anything or not.
    `DOC 11 §13` measures `bad redirect rate`, and a redirect nobody recorded cannot be
    counted as bad.
    """
    iid = f"si_{uuid.uuid4().hex[:16]}"
    with _lock:
        conn = _connect()
        conn.execute(
            """INSERT INTO supervisor_interventions
               (id, job_id, intervention, rule, reason, trigger, outcome,
                observed_json, at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (iid, job_id, intervention, rule, reason, trigger, outcome,
             json.dumps(observed or {}, default=str), time.time()))
        conn.commit()
    return iid


def interventions(job_id: str) -> tuple[dict[str, Any], ...]:
    """What supervision did to this job, oldest first."""
    with _lock:
        conn = _connect()
        rows = conn.execute(
            "SELECT * FROM supervisor_interventions WHERE job_id = ? ORDER BY at",
            (job_id,)).fetchall()
    return tuple({
        "intervention": r["intervention"], "rule": r["rule"], "reason": r["reason"],
        "trigger": r["trigger"], "outcome": r["outcome"], "at": r["at"],
        "observed": json.loads(r["observed_json"] or "{}"),
    } for r in rows)


# ── the worker side ────────────────────────────────────────────────────────

@dataclass
class Steering:
    """What a worker has been told, accumulated across its checkpoints.

    Mutable because a worker reads it repeatedly and the branches to avoid accumulate;
    the directives that produced it are immutable rows.
    """

    dropped: set[str] = field(default_factory=set)
    required: set[str] = field(default_factory=set)
    applied: list[str] = field(default_factory=list)

    def may_pursue(self, label: str) -> bool:
        """Whether a branch is still worth spending on."""
        return str(label) not in self.dropped


def supervise(*, job_id: str, trigger: str, observation: Optional[Observation] = None,
              steering: Optional[Steering] = None,
              primary_source_threshold: int = 5) -> Steering:
    """The worker's call at a cooperative checkpoint (`DOC 11 §4`).

    Three things happen, in this order and no other:

      1. the rules run on the observation, and a directive is queued if one fires —
         so a job with no external supervisor still gets `DOC 11 §10`'s protection;
      2. the oldest unapplied directive is read and folded into `Steering`;
      3. a stopping directive raises `SteeringRefused`, which the worker does not catch.

    `PAUSE`, `ABORT` and `REQUEST_HUMAN` stop. `REDIRECT`, `NARROW_SCOPE` and
    `ADD_CHECK` return, having changed what the worker may pursue and what it must
    satisfy — which is the whole of `DOC 11 §14`'s *steering is planning*.

    It raises nothing else. A supervision failure must not end work the owner asked
    for, so the store is reached through a guard and a read error leaves the worker
    running unsupervised rather than stopping it.
    """
    if trigger not in CHECKPOINT_TRIGGERS:
        raise SupervisorError(
            f"{trigger!r} is not a checkpoint trigger; the five of `DOC 11 §4` are "
            f"{list(CHECKPOINT_TRIGGERS)}")
    state = steering if steering is not None else Steering()

    if observation is not None:
        try:
            directive = decide(observation, job_id=job_id,
                               primary_source_threshold=primary_source_threshold)
            if directive.intervention != "CONTINUE":
                direct(directive)
        except SupervisorError:
            raise
        except Exception:  # pragma: no cover - never at the cost of the work
            _warn("the rules could not be applied")
        _shadow_intervention(observation, job_id=job_id)

    try:
        directive = pending(job_id)
    except Exception:  # pragma: no cover
        _warn("a directive could not be read")
        return state
    if directive is None:
        return state

    _mark_applied(job_id, directive.intervention)
    state.dropped |= set(directive.drop)
    state.required |= set(directive.require)
    state.applied.append(directive.intervention)
    log_intervention(
        job_id=job_id, intervention=directive.intervention, rule=directive.rule,
        reason=directive.reason, trigger=trigger,
        outcome="stopped" if directive.stops_the_worker else "steered",
        observed=_observed_summary(observation))

    if directive.stops_the_worker:
        raise SteeringRefused(directive.intervention, directive.reason)
    return state


def _shadow_intervention(observation: Observation, *, job_id: str) -> None:
    """`DOC 18 §7.11`'s micro-supervision, beside the rules, changing nothing.

    A discard-only provider shadow on a **worker's** path rather than off it entirely
    — which is deliberate and is where `§7.11` puts it: *Jev
    permite supervisión mucho más frecuente*, at the checkpoint, on the observation
    the rules already have. Three things make that affordable:

      * the observation is already a projection. `DOC 11 §2` gave it seven items and
        no transcript, so there is nothing here to strip;
      * a checkpoint is offered every `CHECKPOINT_SECONDS` (120 s) against a design
        search budget of 1 200 s, so ten calls at `PLATFORM_JEV_TIMEOUT_S` is under half a
        percent of the wall time it is supervising;
      * with `PLATFORM_JEV_ENABLED` false — the default — this is one attribute read.

    It returns nothing, and here the reason is the strongest of the five: a
    supervisor verdict that could be read is a supervisor verdict that could stop a
    customer's job.
    """
    try:
        from ..decision_models import ChoiceQuestion, shadow_turn

        shadow_turn(
            turn_id=job_id,
            questions=[ChoiceQuestion("supervisor.intervention", steerable())],
            state={"objective": observation.objective[:200],
                   "repeated_call": bool(_first_repeat(
                       observation.expensive_calls_made)),
                   "seconds_left": observation.seconds_left,
                   "expensive_calls_left": observation.expensive_calls_left,
                   "contradictions": observation.contradictions,
                   "primary_sources": observation.primary_sources,
                   "sources_seen": observation.sources_seen})
    except Exception:  # pragma: no cover - a shadow never costs a worker its job
        _warn("the supervision shadow was not recorded")


def _observed_summary(observation: Optional[Observation]) -> dict[str, Any]:
    """Counters only. `DOC 11 §2` keeps the raw conversation out, and this keeps it out
    of the log too — an intervention row is not a place for a user's words."""
    if observation is None:
        return {}
    return {
        "tasks": len(observation.tasks), "completed": len(observation.completed),
        "errors": sorted(set(observation.errors)),
        "lanes": sorted(set(observation.lanes)),
        "seconds_left": observation.seconds_left,
        "expensive_calls_left": observation.expensive_calls_left,
        "contradictions": observation.contradictions,
        "primary_sources": observation.primary_sources,
        "sources_seen": observation.sources_seen,
    }


def _warn(what: str) -> None:
    import logging
    logging.getLogger("arx.cognition.supervisor").warning(
        "supervision degraded: %s", what, exc_info=True)


def heartbeat(beat: Heartbeat) -> None:
    """Publish a heartbeat through the runner's own progress channel (`DOC 11 §8`).

    Not a second channel. `jobs_runner.checkpoint(progress=…)` already persists
    progress and is already read by `GET /jobs/{id}`, so a heartbeat is a shape on that
    channel rather than a new table — and it inherits the cancellation check the
    checkpoint performs.
    """
    from .. import jobs_runner

    try:
        jobs_runner.checkpoint(beat.job_id, progress=beat.to_dict(),
                               detail=beat.stage)
    except Exception:
        raise
