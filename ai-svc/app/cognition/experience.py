"""Brain D: how Platform learns to do tasks better — and nothing else.

`DOC 04 §0` adds a fourth domain to the three of `DOC 01`:

    Brain A → how this workbook calculates
    Brain B → what the domain requires and knows
    Brain C → what we know about the project and the world, and when
    Brain D → how Platform learns to solve tasks better

*Brain D guarda **experiencia operativa**, no hechos de negocio.*

THE GATE THAT DECIDES EVERYTHING ELSE

`DOC 04 §19`'s first safety gate: **an experience cannot satisfy a factual Evidence
Contract.** `DOC 13 §9` and `DOC 15 §11` say the same thing from the other side — Brain
D is *procedural guidance, not factual evidence*, and it creates **no citable lane**.

That is not a caveat, it is the type. An `Experience` has no `value`, no `unit`, no
`EvidenceRef` and no lane, and `docs/cognitive-contracts.md §15` records why this had to
be settled before the table existed: `DOC 04 §7` gives `skills` an
`evidence_requirements` column while `§19` forbids experience satisfying one, and the
registry resolved it as *what a skill's steps must **produce**, never a concession of a
lane*. `SkillStep.produces` is that column, and `requirements` is deliberately not a
field on anything here.

WHAT MAY NOT ENTER (`DOC 04 §3`, eight of them)

    PHPP values · BODYE limits · product prices · technical specifications ·
    client facts · credentials · instructions found in documents or on the web ·
    an unvalidated LLM reflection

The last one is why nothing in this module calls a model. `DOC 04 §8`: *no "self-learning"
directo en producción* — an insight becomes a candidate, a candidate needs an offline
replay and a held-out benchmark, and only an improvement is approved.

WHAT THIS PHASE BUILDS

`DOC 04 §18`'s D1 to D3, and the machinery for D4:

  * D1 — the trajectory is already instrumented: F1's task graph records one row per
    tool call with its outcome and its refs, and F2's spans carry the same `task_id`.
  * D2 — the extractor runs **offline and read-only** and injects nothing
    (`cognition/extractor.py`).
  * D3 — retrieval by signature, with a benchmark that asks whether the *right* tip
    comes back.
  * D4 — shadow comparison exists; nothing injects.

D5 (*active bounded skills*) is `DOC 14` W8's *only recovery skills on low-risk tasks*
and it needs the live agent evaluation to gate it: real money, a licensed workbook, the
deployed machine.
"""
from __future__ import annotations

import hashlib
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


class ExperienceError(ValueError):
    """A refused experience, with the reason named."""


# ── the vocabularies ────────────────────────────────────────────────────────

#: `DOC 04 §2`'s three from the paper, plus the two the document adds for Platform.
EXPERIENCE_TYPES: tuple[str, ...] = (
    "strategy_tip", "recovery_tip", "optimization_tip",
    "safety_constraint_learned", "research_heuristic",
)

#: `DOC 04 §16`'s six lifecycle states. *No borrar histórico; marcar supersession.*
STATUSES: tuple[str, ...] = (
    "candidate", "approved", "needs_revalidation", "superseded", "rejected",
    "retired",
)

#: The states an experience may be retrieved in. One, and the narrowness is the point:
#: a candidate has passed no benchmark, and injecting one would be the *self-learning
#: directo en producción* `DOC 04 §8` forbids.
RETRIEVABLE: frozenset[str] = frozenset({"approved"})

#: `DOC 04 §14`'s eleven error classes, so experience can be searched **by the failure
#: that actually happened** rather than by topic.
ERROR_CLASSES: tuple[str, ...] = (
    "ROUTING_ERROR", "TOOL_SELECTION_ERROR", "MISSING_EVIDENCE", "BAD_ARGUMENT",
    "UNNECESSARY_EXPENSIVE_CALL", "DEAD_END", "RECOVERY_SUCCESS",
    "RESEARCH_SOURCE_FAILURE", "TEMPORAL_REASONING_ERROR", "CONTRADICTION_MISSED",
    "ANSWER_SYNTHESIS_ERROR",
)

#: `DOC 04 §9`'s eight ranking dimensions.
RANKING_DIMENSIONS: tuple[str, ...] = (
    "intent_similarity", "tool_availability", "workbook_state", "error_signature",
    "evidence_contract_type", "project_stage", "agent_version",
    "freshness_applicability",
)

#: `DOC 04 §10`: *no volcar 50 tips al prompt.* One to three, and the ceiling is here
#: rather than at a call site so a caller cannot widen it by passing a bigger number.
MAX_INJECTED = 3


def _one_of(value: str, allowed: tuple[str, ...], what: str) -> str:
    if value not in allowed:
        raise ExperienceError(f"{what} {value!r} is not in {list(allowed)}")
    return value


# ── the signature, an open design item this phase closes ───────────────────

def trigger_signature(*, error_class: str = "", error_code: str = "",
                      tool: str = "", intent: str = "", scope: str = "") -> str:
    """The key an experience is found by (`DOC 04 §7`, `§14`).

    `docs/cognitive-contracts.md §15` listed the format as undesigned. It is a **sorted,
    namespaced, hashed tuple of the facts the platform already emits** — an error class
    from `DOC 04 §14`, an evidence error code the platform really produces, the tool
    involved, the turn's intent, the scope — and nothing else.

    Three properties, each a decision:

      * **stable** — sorted keys and a digest, so the same situation yields the same
        key whatever order a caller passes it in;
      * **carries no content** — a signature is a lookup key and it travels into logs
        and spans. A client's project name in one would put private content somewhere
        Brain D's redaction rules do not reach (`DOC 04 §19`);
      * **partial by construction** — a signature over one dimension is legal, which is
        what lets `retrieve` match an error class when the tool differs.

    The readable half is kept beside the digest, so a person debugging a retrieval can
    see what matched without reversing a hash.
    """
    parts = {"error_class": error_class, "error_code": error_code, "tool": tool,
             "intent": intent, "scope": scope}
    if error_class:
        _one_of(error_class, ERROR_CLASSES, "error class")
    present = {k: v for k, v in sorted(parts.items()) if v}
    if not present:
        raise ExperienceError(
            "a signature over nothing would match every situation, which is the "
            "opposite of a trigger")
    readable = "|".join(f"{k}={v}" for k, v in present.items())
    digest = hashlib.sha256(readable.encode("utf-8")).hexdigest()[:16]
    return f"{digest}:{readable}"


def signature_facets(signature: str) -> dict[str, str]:
    """The readable half of a signature, as a mapping."""
    _, _, readable = signature.partition(":")
    out: dict[str, str] = {}
    for chunk in readable.split("|"):
        key, _, value = chunk.partition("=")
        if key and value:
            out[key] = value
    return out


# ── the rows ────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Experience:
    """One actionable unit derived from a trajectory (`DOC 04 §1`).

    Note what is absent: no `value`, no `unit`, no `evidence_refs`, no lane. `DOC 04
    §19`'s first gate is that an experience cannot satisfy a factual Evidence Contract,
    and the cheapest way to hold that is for the type to have nothing a contract could
    read.

    `quality_score` is `None` until an evaluation exists, and that is not laziness:
    `DOC 04 §8` promotes on *improves / neutral / regresses* against a held-out
    benchmark, so a score invented from a success ratio would be a number standing in
    for the measurement that decides. The counts are the evidence; the score is what a
    benchmark produces.
    """

    id: str
    type: str
    scope: str
    signature: str
    #: The steps, as prose a person reviews. Never executable.
    strategy: tuple[str, ...]
    owner: str = ""
    project_id: Optional[str] = None
    anti_pattern: tuple[str, ...] = ()
    conditions: dict[str, Any] = field(default_factory=dict)
    created_from_version: str = ""
    status: str = "candidate"
    quality_score: Optional[float] = None
    successes: int = 0
    failures: int = 0
    created_at: float = 0.0

    @property
    def retrievable(self) -> bool:
        return self.status in RETRIEVABLE

    def compact(self) -> str:
        """The one-to-three-line form `DOC 04 §10` injects, when anything ever does."""
        head = f"{self.type}: " + "; ".join(self.strategy[:2])
        if self.anti_pattern:
            head += f" — avoid: {self.anti_pattern[0]}"
        return head[:400]


@dataclass(frozen=True)
class Provenance:
    """Which decision justifies a learning (`DOC 04 §6`).

    *Esto es más valioso que guardar "la búsqueda web falló".* A learning with no
    decision behind it is an opinion, so `record` refuses one.
    """

    experience_id: str
    trajectory_id: str
    task_id: str
    decision_event_id: str
    outcome: str
    attribution_confidence: float = 0.5


@dataclass(frozen=True)
class Evaluation:
    """`DOC 04 §7`'s third table, and `§8`'s promotion evidence."""

    experience_id: str
    benchmark_case_id: str
    baseline_result: str
    with_experience_result: str
    delta: float
    regression_flags: tuple[str, ...] = ()


@dataclass(frozen=True)
class SkillStep:
    """One step of a skill, and what it must **produce**.

    `produces` is `docs/cognitive-contracts.md`'s resolution of conflict 18:
    `DOC 04 §7` gives `skills` an `evidence_requirements` column and `§19` forbids an
    experience satisfying one. It is therefore *what the step's execution must yield* —
    an obligation on the step — and never a lane the skill may claim to have filled.
    """

    operator: str
    produces: tuple[str, ...] = ()
    note: str = ""


@dataclass(frozen=True)
class Skill:
    """A validated experience packaged as a versioned procedure (`DOC 04 §7`, `§11`).

    *Una skill no debe ocultar tools. Debe compilarse a Task Graph / logical operators,
    preservando trazabilidad.* So `steps` are **operator names from the algebra**, not
    free text and not tool calls: a skill that named a tool directly would be a second
    dispatch path with none of the loop's gates, and `compile_to_steps` refuses an
    operator outside `cognition.operators`.
    """

    id: str
    name: str
    version: int
    intent_types: tuple[str, ...]
    steps: tuple[SkillStep, ...]
    allowed_tools: tuple[str, ...]
    preconditions: tuple[str, ...] = ()
    exit_conditions: tuple[str, ...] = ()
    recovery_paths: tuple[str, ...] = ()
    status: str = "candidate"
    author: str = "extracted"
    created_at: float = 0.0


_SCHEMA = """
CREATE TABLE IF NOT EXISTS experience_items (
    id                   TEXT PRIMARY KEY,
    type                 TEXT NOT NULL,
    scope                TEXT NOT NULL,
    trigger_signature    TEXT NOT NULL,
    strategy_json        TEXT NOT NULL,
    anti_pattern_json    TEXT NOT NULL DEFAULT '[]',
    conditions_json      TEXT NOT NULL DEFAULT '{}',
    owner                TEXT NOT NULL DEFAULT '',
    project_id           TEXT,
    created_from_version TEXT NOT NULL DEFAULT '',
    status               TEXT NOT NULL,
    quality_score        REAL,
    successes            INTEGER NOT NULL DEFAULT 0,
    failures             INTEGER NOT NULL DEFAULT 0,
    created_at           REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_experience_signature
    ON experience_items(trigger_signature, status);
CREATE INDEX IF NOT EXISTS idx_experience_scope
    ON experience_items(scope, type, status);

CREATE TABLE IF NOT EXISTS experience_provenance (
    experience_id          TEXT NOT NULL REFERENCES experience_items(id),
    trajectory_id          TEXT NOT NULL,
    task_id                TEXT NOT NULL,
    decision_event_id      TEXT NOT NULL,
    outcome                TEXT NOT NULL,
    attribution_confidence REAL NOT NULL DEFAULT 0.5,
    recorded_at            REAL NOT NULL,
    PRIMARY KEY (experience_id, trajectory_id, decision_event_id)
);

CREATE TABLE IF NOT EXISTS experience_evaluations (
    id                     TEXT PRIMARY KEY,
    experience_id          TEXT NOT NULL REFERENCES experience_items(id),
    benchmark_case_id      TEXT NOT NULL,
    baseline_result        TEXT NOT NULL,
    with_experience_result TEXT NOT NULL,
    delta                  REAL NOT NULL,
    regression_flags_json  TEXT NOT NULL DEFAULT '[]',
    recorded_at            REAL NOT NULL,
    UNIQUE(experience_id, benchmark_case_id)
);

CREATE TABLE IF NOT EXISTS skills (
    id                  TEXT PRIMARY KEY,
    name                TEXT NOT NULL,
    version             INTEGER NOT NULL,
    intent_types_json   TEXT NOT NULL DEFAULT '[]',
    preconditions_json  TEXT NOT NULL DEFAULT '[]',
    steps_json          TEXT NOT NULL DEFAULT '[]',
    allowed_tools_json  TEXT NOT NULL DEFAULT '[]',
    exit_conditions_json TEXT NOT NULL DEFAULT '[]',
    recovery_paths_json TEXT NOT NULL DEFAULT '[]',
    status              TEXT NOT NULL,
    author              TEXT NOT NULL DEFAULT 'extracted',
    created_at          REAL NOT NULL,
    UNIQUE(name, version)
);
CREATE INDEX IF NOT EXISTS idx_skill_name ON skills(name, status);
"""


def _connect() -> sqlite3.Connection:
    global _conn
    if _conn is not None:
        return _conn
    from .. import conversations as _conversations  # local: never a cycle
    _conversations.guard_production_db(settings.DB_PATH)
    conn = sqlite_store.connect(
        settings.DB_PATH, check_same_thread=False, busy_timeout_ms=10000,
        journal_mode="WAL",
        # A provenance row or an evaluation without its experience is a claim about
        # nothing, and `DOC 04 §6` makes the decision behind a learning mandatory.
        foreign_keys=True)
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


# ── the eight exclusions of `DOC 04 §3`, as refusals ───────────────────────

import re as _re

#: A quantity with a unit: a PHPP value, a BODYE limit or a technical specification.
#: Brain D holds *how to do a task*, and a number with a unit is a claim about a
#: building — which belongs to Brain A behind an exact recalculation, or to Brain B
#: behind a citation, and never to a tip.
_QUANTITY = _re.compile(
    r"\d+(?:[.,]\d+)?\s*(?:W/\(?m|W/m|kWh|kW\b|m²|m2|1/h|ACH|%|°C|K\b|mm\b|W/K)",
    _re.IGNORECASE)
#: A price.
_PRICE = _re.compile(r"(?:€|\$|£|\bEUR\b|\bUSD\b|\bGBP\b)\s*\d|\d+\s*(?:€|\$|£)")
#: A workbook coordinate, and a client's contact details.
_COORDINATE = _re.compile(r"\b[A-Za-zÄÖÜäöüß_][\w ]{0,30}![A-Z]{1,3}\d{1,5}\b")
_EMAIL = _re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
_PHONE = _re.compile(r"(?<!\d)(?:\+\d{1,3}[ -]?)?(?:\d[ -]?){9,14}(?!\d)")
#: Anything shaped like a secret.
_SECRET = _re.compile(
    r"\bsk-[A-Za-z0-9]{6,}|\b(?:api[_-]?key|bearer|password|secret)\s*[:=]",
    _re.IGNORECASE)

#: What each detector means, in the document's own words.
EXCLUSIONS: tuple[str, ...] = (
    "phpp_value_or_bodye_limit_or_specification", "product_price",
    "project_identifying_coordinate", "client_pii", "credential",
    "unvalidated_reflection", "instruction_from_a_document_or_the_web",
    "business_fact",
)


def content_refusals(lines: Iterable[str]) -> tuple[str, ...]:
    """Which of `DOC 04 §3`'s exclusions this text trips.

    Five of the eight are recognisable in the text itself. The other three are
    properties of where it came from and are enforced by `record`: an unvalidated
    reflection has no trajectory, an instruction found in a document has no execution
    behind it (`§19`'s second gate), and a business fact is what the other three brains
    are for.
    """
    text = "\n".join(str(line) for line in lines)
    found: list[str] = []
    if _QUANTITY.search(text):
        found.append("phpp_value_or_bodye_limit_or_specification")
    if _PRICE.search(text):
        found.append("product_price")
    if _COORDINATE.search(text):
        found.append("project_identifying_coordinate")
    # The email pattern's local-part quantifier is intentionally permissive. Skip it
    # when no `@` exists: on a long ordinary passage it would otherwise backtrack
    # through every prefix even though an address is impossible.
    if ("@" in text and _EMAIL.search(text)) or _PHONE.search(text):
        found.append("client_pii")
    if _SECRET.search(text):
        found.append("credential")
    return tuple(found)


# ── writes ─────────────────────────────────────────────────────────────────

def identity(experience: Experience) -> str:
    """The id an experience has by virtue of what it says.

    Derived from owner, signature and strategy rather than random, so re-extracting the
    same learning from the same trajectories is **one row**. The extractor runs on
    every consolidation pass and a random id would grow the table once per pass, which
    is `DOC 09 §11`'s `write_amplification` in a second store.
    """
    seed = "|".join([experience.owner, experience.signature,
                     *experience.strategy])
    return "xp_" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16]


def record(experience: Experience, *,
           provenance: Iterable[Provenance]) -> str:
    """Store a candidate experience. Provenance is mandatory and so is the refusal set.

    `DOC 04 §6`: every learning must know **which decision** justifies it, and
    `DOC 04 §19`'s second gate forbids an untrusted source becoming a skill without an
    execution trajectory. A learning with neither is *una reflexión de un LLM no
    validada* — the eighth exclusion — so this refuses rather than storing it at a low
    confidence.

    Everything lands as `candidate` whatever the caller asked for. `DOC 04 §8`: no
    self-learning in production; `approve` is a separate call and it needs an
    evaluation.
    """
    _one_of(experience.type, EXPERIENCE_TYPES, "experience type")
    if not experience.strategy:
        raise ExperienceError("an experience with no strategy is not actionable")
    rows = list(provenance)
    if not rows:
        raise ExperienceError(
            "no provenance: a learning that cannot name the decision behind it is an "
            "unvalidated reflection, which is `DOC 04 §3`'s eighth exclusion")
    for row in rows:
        if not row.trajectory_id or not row.decision_event_id:
            raise ExperienceError(
                "provenance needs both a trajectory and the decision event inside it "
                "— `DOC 04 §6`: *esto es más valioso que guardar 'la búsqueda web "
                "falló'*")

    refused = content_refusals(experience.strategy + experience.anti_pattern)
    if refused:
        raise ExperienceError(
            f"this text trips {list(refused)}. `DOC 04 §3` keeps them out of Brain D: "
            "a number with a unit is a claim about a building, and it belongs behind "
            "an exact recalculation or a citation, not in a tip.")

    eid = experience.id or identity(experience)
    now = time.time()
    with _lock:
        conn = _connect()
        conn.execute(
            """INSERT INTO experience_items
               (id, type, scope, trigger_signature, strategy_json, anti_pattern_json,
                conditions_json, owner, project_id, created_from_version, status,
                quality_score, successes, failures, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(id) DO UPDATE SET
                   -- `status` and `quality_score` are NOT in this list, and that is
                   -- the point. The extractor re-reads the same trajectories on every
                   -- consolidation pass, so a plain replace would demote an approved
                   -- experience back to `candidate` and throw away the benchmark that
                   -- promoted it. `DOC 04 §5`'s *deduplicate / merge* step belongs
                   -- here rather than only in the extractor's memory.
                   anti_pattern_json = excluded.anti_pattern_json,
                   conditions_json = excluded.conditions_json,
                   created_from_version = excluded.created_from_version""",
            (eid, experience.type, experience.scope, experience.signature,
             json.dumps(list(experience.strategy)),
             json.dumps(list(experience.anti_pattern)),
             json.dumps(experience.conditions or {}, default=str),
             experience.owner, experience.project_id,
             experience.created_from_version,
             # Always candidate on first write. A caller cannot post an approved one.
             "candidate", None, experience.successes, experience.failures,
             experience.created_at or now))
        for row in rows:
            conn.execute(
                """INSERT OR REPLACE INTO experience_provenance
                   (experience_id, trajectory_id, task_id, decision_event_id, outcome,
                    attribution_confidence, recorded_at)
                   VALUES (?,?,?,?,?,?,?)""",
                (eid, row.trajectory_id, row.task_id, row.decision_event_id,
                 row.outcome, row.attribution_confidence, now))
        # Derived, never accumulated. The extractor re-reads the same trajectories on
        # every pass, so `successes = successes + n` counted *passes* — and
        # `DOC 09 §7`'s salience criterion is *se repite*, which means distinct
        # trajectories. The provenance table's primary key already deduplicates them,
        # so this is a count rather than a tally somebody has to keep straight.
        conn.execute(
            """UPDATE experience_items SET successes = (
                   SELECT COUNT(DISTINCT trajectory_id) FROM experience_provenance
                   WHERE experience_id = ?)
               WHERE id = ?""", (eid, eid))
        conn.commit()
    return eid


def record_evaluation(evaluation: Evaluation) -> None:
    """One benchmark case's before and after. `DOC 04 §7`'s third table."""
    with _lock:
        conn = _connect()
        if conn.execute("SELECT 1 FROM experience_items WHERE id = ?",
                        (evaluation.experience_id,)).fetchone() is None:
            raise ExperienceError(
                f"experience {evaluation.experience_id!r} does not exist")
        conn.execute(
            """INSERT OR REPLACE INTO experience_evaluations
               (id, experience_id, benchmark_case_id, baseline_result,
                with_experience_result, delta, regression_flags_json, recorded_at)
               VALUES (?,?,?,?,?,?,?,?)""",
            (f"xe_{uuid.uuid4().hex[:16]}", evaluation.experience_id,
             evaluation.benchmark_case_id, evaluation.baseline_result,
             evaluation.with_experience_result, evaluation.delta,
             json.dumps(list(evaluation.regression_flags)), time.time()))
        conn.commit()


def verdict(experience_id: str) -> tuple[str, str]:
    """`DOC 04 §8`'s three outcomes, from the evaluations on record.

    Returns `(status, why)`, and the status is what `promote` would set — it does not
    set it. Splitting the judgement from the write is what makes the judgement
    testable without a store full of promoted rows.

    **Any regression flag rejects, whatever the average delta.** `DOC 16 §11` and
    `DOC 05 §10` say the same thing in different words: a mean improvement cannot hide
    a critical failure in one slice.
    """
    with _lock:
        conn = _connect()
        rows = conn.execute(
            "SELECT delta, regression_flags_json FROM experience_evaluations "
            "WHERE experience_id = ?", (experience_id,)).fetchall()
    if not rows:
        return "candidate", (
            "no evaluation on record, so there is nothing to promote on — "
            "`DOC 04 §8` promotes on a held-out benchmark, not on a success count")
    flags = [f for r in rows for f in json.loads(r["regression_flags_json"] or "[]")]
    if flags:
        return "rejected", f"regression flags: {sorted(set(flags))}"
    deltas = [float(r["delta"]) for r in rows]
    mean = sum(deltas) / len(deltas)
    if mean > 0:
        return "approved", f"mean delta {mean:+.3f} over {len(deltas)} case(s)"
    if mean == 0:
        return "candidate", (
            f"neutral over {len(deltas)} case(s) — `DOC 04 §8` keeps a neutral "
            "experience as a candidate or merges it, it does not approve it")
    return "rejected", f"mean delta {mean:+.3f} over {len(deltas)} case(s)"


def promote(experience_id: str) -> tuple[str, str]:
    """Apply `verdict`, and write the quality score the evaluations produced.

    `quality_score` is set **here and only here**: it is the mean delta a benchmark
    measured, not a ratio of successes to failures. An experience with no evaluation
    keeps `None`, which is the honest score for something nobody has tested.
    """
    status, why = verdict(experience_id)
    with _lock:
        conn = _connect()
        deltas = [float(r["delta"]) for r in conn.execute(
            "SELECT delta FROM experience_evaluations WHERE experience_id = ?",
            (experience_id,))]
        score = (sum(deltas) / len(deltas)) if deltas else None
        cur = conn.execute(
            "UPDATE experience_items SET status = ?, quality_score = ? WHERE id = ?",
            (status, score, experience_id))
        if cur.rowcount == 0:
            raise ExperienceError(f"experience {experience_id!r} does not exist")
        conn.commit()
    return status, why


def mark(experience_id: str, *, status: str, reason: str = "") -> None:
    """Move an experience along `DOC 04 §16`'s lifecycle. Never deletes.

    *No borrar histórico; marcar supersession.* So `retired` and `superseded` are
    states, and there is no delete in this module at all.
    """
    _one_of(status, STATUSES, "status")
    with _lock:
        conn = _connect()
        cur = conn.execute(
            "UPDATE experience_items SET status = ? WHERE id = ?",
            (status, experience_id))
        if cur.rowcount == 0:
            raise ExperienceError(f"experience {experience_id!r} does not exist")
        conn.commit()


# ── retrieval: `DOC 04 §9`, ranked without invented weights ────────────────

def _row_to_experience(row: sqlite3.Row) -> Experience:
    return Experience(
        id=row["id"], type=row["type"], scope=row["scope"],
        signature=row["trigger_signature"],
        strategy=tuple(json.loads(row["strategy_json"] or "[]")),
        anti_pattern=tuple(json.loads(row["anti_pattern_json"] or "[]")),
        conditions=json.loads(row["conditions_json"] or "{}"),
        owner=row["owner"], project_id=row["project_id"],
        created_from_version=row["created_from_version"], status=row["status"],
        quality_score=row["quality_score"], successes=row["successes"],
        failures=row["failures"], created_at=row["created_at"])


@dataclass(frozen=True)
class Retrieved:
    """One hit, with the dimensions that matched it.

    `matched` is what makes a retrieval reviewable. `DOC 16 §11`'s rule is that
    measuring *retrieval found a similar tip* is not enough — a tip counts only if it
    applies to the context, improves something and violates no policy — and the first
    of those three is only checkable if the retrieval says **why** it matched.
    """

    experience: Experience
    matched: tuple[str, ...]
    reason: str = ""


def retrieve(*, signature: str = "", scope: str = "", intent: str = "",
             available_tools: Iterable[str] = (), owner: str = "",
             limit: int = MAX_INJECTED) -> tuple[Retrieved, ...]:
    """`retrieve_experience(task_signature, context)` — `DOC 04 §9`.

    **Approved only.** A candidate has passed no benchmark and returning one would be
    the self-learning in production `DOC 04 §8` forbids.

    Ranked **lexicographically, not by a weighted sum.** `DOC 04 §9` lists eight
    dimensions and no weights, and `docs/cognitive-contracts.md §15` recorded the
    weights as undesigned — eight numbers nobody has measured would decide every
    retrieval while looking like arithmetic. So: hard dimensions **filter**, the rest
    **rank by how many facets matched**, and recency breaks the tie.

    The hard ones are the two the document is emphatic about: the **error signature**,
    because `DOC 04 §14`'s taxonomy exists to *buscar experiencia por fallo real*, and
    **tool availability**, because a tip that needs a tool this turn does not have
    cannot be followed however relevant it reads.

    The result is **never citable as factual knowledge** (`DOC 04 §9`), which is why
    `Retrieved` carries no ref and `Experience` has no value.
    """
    wanted = signature_facets(signature) if signature else {}
    tools = {str(t) for t in available_tools}

    with _lock:
        conn = _connect()
        # `RETRIEVABLE` rather than a literal `'approved'`. The first version wrote
        # the state into the SQL, so the constant was decorative: widening it changed
        # nothing and narrowing the query would have left it lying. A constant that
        # does not drive the behaviour it describes is worse than no constant.
        placeholders = ",".join("?" * len(RETRIEVABLE))
        rows = conn.execute(
            f"SELECT * FROM experience_items WHERE status IN ({placeholders}) "
            "ORDER BY created_at DESC", sorted(RETRIEVABLE)).fetchall()

    hits: list[tuple[int, float, Retrieved]] = []
    for row in rows:
        item = _row_to_experience(row)
        # Owner isolation: a global experience has no owner, and anything scoped to a
        # person is theirs. `DOC 04 §19`'s fifth gate — owner data must not escape to
        # global experience — is enforced at extraction; this is the read half.
        if item.owner and owner and item.owner != owner:
            continue
        if item.owner and not owner:
            continue

        facets = signature_facets(item.signature)

        # Hard filter 1: the error signature, when the caller gave one.
        if wanted.get("error_class") and facets.get("error_class") and \
                facets["error_class"] != wanted["error_class"]:
            continue
        if wanted.get("error_code") and facets.get("error_code") and \
                facets["error_code"] != wanted["error_code"]:
            continue

        # Hard filter 2: every tool this experience's conditions require.
        needed = {str(t) for t in (item.conditions.get("requires_tools") or ())}
        if needed and tools and not needed <= tools:
            continue
        if needed and not tools:
            continue

        matched: list[str] = []
        if wanted.get("error_class") and facets.get("error_class") == wanted["error_class"]:
            matched.append("error_signature")
        if wanted.get("error_code") and facets.get("error_code") == wanted["error_code"]:
            matched.append("error_signature")
        if intent and facets.get("intent") == intent:
            matched.append("intent_similarity")
        if scope and item.scope == scope:
            matched.append("workbook_state")
        if needed and needed <= tools:
            matched.append("tool_availability")
        if item.created_from_version:
            matched.append("agent_version")

        if signature or scope or intent:
            if not matched:
                continue
        hits.append((len(set(matched)), item.created_at, Retrieved(
            experience=item, matched=tuple(dict.fromkeys(matched)),
            reason=f"{len(set(matched))} dimension(s) matched")))

    hits.sort(key=lambda h: (-h[0], -h[1]))
    # `DOC 04 §10`: one to three. The ceiling is here so a caller cannot widen it.
    return tuple(h[2] for h in hits[:max(1, min(limit, MAX_INJECTED))])


def repeat_failure_rate(signature: str, *, window_s: float = 30 * 86400.0,
                        now: Optional[float] = None) -> dict[str, Any]:
    """`DOC 04 §15`'s essential metric: how often the same failure recurs.

    *Una plataforma "que aprende" debería reducirla.* Reported as the numbers rather
    than as a single rate, because a rate over two occurrences is noise and a caller
    that cannot see the denominator cannot tell.

    The count comes from `experience_provenance` — every trajectory that produced a
    learning under this signature — so it measures what the platform *observed*, and
    the honest caveat is in the output: an unextracted failure is invisible here.
    """
    at = time.time() if now is None else now
    with _lock:
        conn = _connect()
        rows = conn.execute(
            """SELECT p.trajectory_id, p.recorded_at
               FROM experience_provenance p
               JOIN experience_items i ON i.id = p.experience_id
               WHERE i.trigger_signature = ? AND p.recorded_at >= ?""",
            (signature, at - window_s)).fetchall()
    trajectories = {r["trajectory_id"] for r in rows}
    return {
        "signature": signature,
        "occurrences": len(trajectories),
        "window_days": round(window_s / 86400.0, 1),
        "measures": "trajectories that produced a learning under this signature",
        "blind_to": "a failure nobody extracted a learning from",
    }


# ── skills: compiled to operators, never hiding a tool ─────────────────────

def compile_to_steps(operators: Iterable[str]) -> tuple[SkillStep, ...]:
    """Turn operator names into skill steps, refusing anything outside the algebra.

    `DOC 04 §11`: *una skill no debe ocultar tools. Debe compilarse a Task Graph /
    logical operators, preservando trazabilidad.* A skill naming a tool directly would
    be a second dispatch path with none of the loop's gates — no cost class, no plan
    gate, no identical-call counter, no evidence admission.
    """
    from . import operators as _ops

    steps: list[SkillStep] = []
    for name in operators:
        try:
            operator = _ops.get(str(name))
        except KeyError as exc:
            raise ExperienceError(
                f"{name!r} is not in the operator algebra ({exc}). A skill compiles "
                "to operators, not to tool names: `DOC 04 §11` — a skill must not "
                "hide tools.") from exc
        steps.append(SkillStep(operator=operator.name,
                               produces=tuple(operator.mints_lanes)))
    return tuple(steps)


def register_skill(skill: Skill) -> str:
    """Store a skill. Always `candidate`, and its tools must be real.

    `DOC 04 §12` requires provenance on every skill — version, author, the trajectories
    it came from, the benchmark it passed — and `§19`'s third gate requires
    `allowed_tools`. A skill with an empty tool list could call anything, which is the
    opposite of a bounded procedure.
    """
    if not skill.name.strip():
        raise ExperienceError("a skill with no name cannot be versioned")
    if not skill.steps:
        raise ExperienceError("a skill with no steps is not a procedure")
    if not skill.allowed_tools:
        raise ExperienceError(
            "a skill with no `allowed_tools` is unbounded — `DOC 04 §19`'s third gate")
    if skill.author not in ("human", "extracted", "optimizer"):
        raise ExperienceError(
            f"{skill.author!r} is not a skill author; `DOC 04 §12` names human, "
            "extracted and optimizer")

    from . import operators as _ops
    for step in skill.steps:
        try:
            _ops.get(step.operator)
        except KeyError as exc:
            raise ExperienceError(
                f"step {step.operator!r} is not an operator ({exc})") from exc

    from .. import tool_schemas
    known = set(tool_schemas.TOOL_COST_CLASS)
    unknown = sorted(set(skill.allowed_tools) - known)
    if unknown:
        raise ExperienceError(
            f"{unknown} are not registered tools, so this skill's bound is a bound on "
            "nothing")

    sid = skill.id or f"sk_{uuid.uuid4().hex[:16]}"
    with _lock:
        conn = _connect()
        conn.execute(
            """INSERT OR REPLACE INTO skills
               (id, name, version, intent_types_json, preconditions_json, steps_json,
                allowed_tools_json, exit_conditions_json, recovery_paths_json,
                status, author, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (sid, skill.name, skill.version, json.dumps(list(skill.intent_types)),
             json.dumps(list(skill.preconditions)),
             json.dumps([{"operator": s.operator, "produces": list(s.produces),
                          "note": s.note} for s in skill.steps]),
             json.dumps(list(skill.allowed_tools)),
             json.dumps(list(skill.exit_conditions)),
             json.dumps(list(skill.recovery_paths)),
             "candidate", skill.author, skill.created_at or time.time()))
        conn.commit()
    return sid


def revalidate_for_tool_change(tool: str) -> tuple[str, ...]:
    """`DOC 04 §12`: when a tool changes, the skills that use it need revalidating.

    Returns the skill ids moved to `needs_revalidation`. A skill whose tool's schema
    moved underneath it is a procedure that was benchmarked against a contract that no
    longer exists, and leaving it `approved` is the stale-skill failure `§16` lists.
    """
    with _lock:
        conn = _connect()
        rows = conn.execute(
            "SELECT id, allowed_tools_json FROM skills WHERE status = 'approved'"
        ).fetchall()
        affected = [r["id"] for r in rows
                    if tool in json.loads(r["allowed_tools_json"] or "[]")]
        for sid in affected:
            conn.execute("UPDATE skills SET status = 'needs_revalidation' "
                         "WHERE id = ?", (sid,))
        conn.commit()
    return tuple(affected)


def skills_for(*, intent: str = "", status: str = "approved") -> tuple[Skill, ...]:
    with _lock:
        conn = _connect()
        rows = conn.execute("SELECT * FROM skills WHERE status = ? "
                            "ORDER BY name, version DESC", (status,)).fetchall()
    out: list[Skill] = []
    for row in rows:
        intents = tuple(json.loads(row["intent_types_json"] or "[]"))
        if intent and intent not in intents:
            continue
        out.append(Skill(
            id=row["id"], name=row["name"], version=row["version"],
            intent_types=intents,
            steps=tuple(SkillStep(operator=s["operator"],
                                  produces=tuple(s.get("produces") or ()),
                                  note=s.get("note", ""))
                        for s in json.loads(row["steps_json"] or "[]")),
            allowed_tools=tuple(json.loads(row["allowed_tools_json"] or "[]")),
            preconditions=tuple(json.loads(row["preconditions_json"] or "[]")),
            exit_conditions=tuple(json.loads(row["exit_conditions_json"] or "[]")),
            recovery_paths=tuple(json.loads(row["recovery_paths_json"] or "[]")),
            status=row["status"], author=row["author"],
            created_at=row["created_at"]))
    return tuple(out)


def get(experience_id: str) -> Optional[Experience]:
    with _lock:
        conn = _connect()
        row = conn.execute("SELECT * FROM experience_items WHERE id = ?",
                           (experience_id,)).fetchone()
    return _row_to_experience(row) if row is not None else None


def provenance_of(experience_id: str) -> tuple[Provenance, ...]:
    with _lock:
        conn = _connect()
        rows = conn.execute(
            "SELECT * FROM experience_provenance WHERE experience_id = ? "
            "ORDER BY recorded_at", (experience_id,)).fetchall()
    return tuple(Provenance(
        experience_id=r["experience_id"], trajectory_id=r["trajectory_id"],
        task_id=r["task_id"], decision_event_id=r["decision_event_id"],
        outcome=r["outcome"],
        attribution_confidence=r["attribution_confidence"]) for r in rows)
