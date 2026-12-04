"""Sleep-time consolidation, and the assembler that refuses to concatenate.

`DOC 09 §3` is the shape, taken from LightMem:

    online path = fast retrieval / append
    sleep-time  = expensive consolidation

*Ideal para un sistema con recursos limitados* — and this system has roughly 1.2 GiB of
headroom on a 4 vCPU VPS, so the sentence is a constraint rather than a preference.

WHY THIS IS NOT A RESIDENT PROCESS

The plan's hard rule: a phase that adds a resident component needs F15 first, because
the memory budget is already ≈6.6 of 7.8 GiB with the development stack up. A nightly
daemon is a resident component. So consolidation is **on-demand work in the existing
jobs runner**, and the runner is already there.

WHY NOT A JOB PER TURN

`write_amplification` is one of `DOC 09 §11`'s ten metrics, and enqueuing a job every
time a turn closes is the metric going the wrong way for no gain: nothing has changed
enough to consolidate. So a closing turn does one cheap thing — it counts episodes —
and a job is submitted only when a trigger of `DOC 09 §5` actually fires. One job per
N episodes instead of one per turn.

WHAT THE PASSES CAN AND CANNOT DO

`DOC 09 §3`'s nightly list is *topic grouping, dedup, summarization, entity/fact merge,
experience extraction*. Three of those are deterministic over Brain C's own rows and
run here. **Summarization and experience extraction need a model** and are not faked:
the outcome vocabulary reports what happened, and a pass nobody wrote is a pass nobody
claims to have run.

    duplicate open facts        -> merged
    a closed window with no supersession relation -> needs_review
    an unresolved contradiction -> needs_review
    facts from one origin event -> linked
    a candidate with no salience -> ignored

`DOC 09 §8`: **never `updated` without saying what happened.** There is no `updated`
outcome here, which is the cheapest way to keep that rule.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

from .. import sqlite_store
from ..settings import settings
from . import memory_policy as _policy

_lock = threading.Lock()
_conn: sqlite3.Connection | None = None


class ConsolidationError(ValueError):
    """A refused consolidation, with the reason named."""


#: `DOC 09 §5`'s six windows, verbatim.
TRIGGERS: tuple[str, ...] = (
    "conversation_closed_or_idle", "research_mission_complete", "project_milestone",
    "n_new_episodes", "daily_maintenance", "memory_pressure",
)

#: `DOC 09 §8`'s six outcomes, and there is deliberately no seventh called `updated`.
OUTCOMES: tuple[str, ...] = (
    "new", "merged", "superseded", "linked", "ignored", "needs_review",
)

#: How many new episodes make consolidation worth a job. Not from the document, which
#: gives no number: chosen as the smallest count that cannot fire on a single turn,
#: because the trigger exists to keep `write_amplification` down and a threshold of one
#: is the job-per-turn this module rejects in its docstring. Tunable without a
#: deployment, because the right number is a measurement machine B can take.
EPISODE_THRESHOLD = 10

#: How long a conversation must be quiet before *closed or idle* counts. Twenty
#: minutes: long enough that a user stepping away mid-question does not trigger a pass
#: that will be invalidated by their next message.
IDLE_SECONDS = 1200.0


_SCHEMA = """
CREATE TABLE IF NOT EXISTS memory_consolidation_state (
    owner          TEXT NOT NULL,
    project_id     TEXT NOT NULL DEFAULT '',
    episodes_since INTEGER NOT NULL DEFAULT 0,
    last_activity  REAL NOT NULL DEFAULT 0,
    last_run       REAL,
    PRIMARY KEY (owner, project_id)
);

CREATE TABLE IF NOT EXISTS memory_consolidation_runs (
    id            TEXT PRIMARY KEY,
    owner         TEXT NOT NULL,
    project_id    TEXT NOT NULL DEFAULT '',
    trigger       TEXT NOT NULL,
    started_at    REAL NOT NULL,
    finished_at   REAL,
    outcomes_json TEXT NOT NULL DEFAULT '{}',
    notes         TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_memory_run_owner
    ON memory_consolidation_runs(owner, project_id, started_at);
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


# ── the cheap half, which is all a closing turn pays ────────────────────────

def note_episodes(*, owner: str, project_id: Optional[str] = None,
                  count: int = 1, now: Optional[float] = None) -> int:
    """Record that `count` episodes landed. Returns the running total.

    This is the only thing the online path does: one upsert, no reads of Brain C, no
    model, no pass. `DOC 09 §3`'s *fast append*.
    """
    if not owner:
        raise ConsolidationError("consolidation state is per owner")
    at = time.time() if now is None else now
    with _lock:
        conn = _connect()
        conn.execute(
            """INSERT INTO memory_consolidation_state
                   (owner, project_id, episodes_since, last_activity)
               VALUES (?,?,?,?)
               ON CONFLICT(owner, project_id) DO UPDATE SET
                   episodes_since = episodes_since + excluded.episodes_since,
                   last_activity = excluded.last_activity""",
            (owner, project_id or "", max(0, int(count)), at))
        conn.commit()
        row = conn.execute(
            "SELECT episodes_since FROM memory_consolidation_state "
            "WHERE owner = ? AND project_id = ?",
            (owner, project_id or "")).fetchone()
        return int(row["episodes_since"]) if row else 0


def due(*, owner: str, project_id: Optional[str] = None,
        now: Optional[float] = None,
        mission_finished: bool = False, milestone: bool = False,
        memory_pressure: bool = False) -> tuple[str, ...]:
    """Which of `DOC 09 §5`'s triggers have fired, in the order they are declared.

    The three a store cannot see for itself — a finished mission, a project milestone,
    memory pressure — are arguments, because inferring them is how a trigger fires on
    something that only looks like the event.
    """
    at = time.time() if now is None else now
    with _lock:
        conn = _connect()
        row = conn.execute(
            "SELECT episodes_since, last_activity, last_run "
            "FROM memory_consolidation_state WHERE owner = ? AND project_id = ?",
            (owner, project_id or "")).fetchone()
    episodes = int(row["episodes_since"]) if row else 0
    last_activity = float(row["last_activity"]) if row else 0.0
    last_run = float(row["last_run"]) if row and row["last_run"] else 0.0

    fired: list[str] = []
    if episodes and last_activity and (at - last_activity) >= IDLE_SECONDS:
        fired.append("conversation_closed_or_idle")
    if mission_finished:
        fired.append("research_mission_complete")
    if milestone:
        fired.append("project_milestone")
    if episodes >= EPISODE_THRESHOLD:
        fired.append("n_new_episodes")
    if episodes and (at - last_run) >= 86400.0:
        fired.append("daily_maintenance")
    if memory_pressure:
        fired.append("memory_pressure")
    return tuple(fired)


# ── the passes ──────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Consolidation:
    """What one run did, by `DOC 09 §8`'s outcome names."""

    run_id: str
    trigger: str
    counts: dict[str, int] = field(default_factory=dict)
    details: tuple[dict[str, Any], ...] = ()
    notes: str = ""

    @property
    def touched(self) -> int:
        return sum(self.counts.get(name, 0) for name in OUTCOMES)


def _project_filter(project_id: Optional[str]) -> tuple[str, list[Any]]:
    """The project half of a pass's WHERE clause.

    `None` means **every project this owner has**, which is what an owner-level trigger
    — daily maintenance, memory pressure — should consolidate. The first version
    passed `project_id or ""` into an `IFNULL(project_id,'') = ?` comparison, so an
    owner-level run filtered on the empty string and silently touched none of their
    project facts: every pass reported zero and the run looked clean.

    The owner is never optional in either form.
    """
    if project_id is None:
        return "", []
    return " AND IFNULL({alias}project_id,'') = ?", [project_id]


def _merge_duplicate_open_facts(conn: sqlite3.Connection, owner: str,
                                project_id: Optional[str]) -> list[dict[str, Any]]:
    """Two open facts saying the same thing become one with both attestations.

    F5's `assert_fact` already prevents this on the write path — an agreeing assertion
    attaches an episode instead of inserting a row. This pass exists because a write
    path is not the only way a row arrives: a migration, a direct writer, or the state
    before F5 existed. The fix is the same shape as F5's: keep the older fact, attest
    it with the newer one's episode, and close the duplicate rather than deleting it.
    """
    clause, args = _project_filter(project_id)
    rows = conn.execute(
        f"""SELECT subject_entity_id, predicate, object_value_json, scope,
                  GROUP_CONCAT(id) AS ids, COUNT(*) AS n
           FROM knowledge_facts
           WHERE owner = ? {clause.format(alias='')} AND invalidated_at IS NULL
           GROUP BY subject_entity_id, predicate, object_value_json, scope
           HAVING n > 1""",
        [owner, *args]).fetchall()

    import uuid
    merged: list[dict[str, Any]] = []
    now = time.time()
    for row in rows:
        ids = [i for i in str(row["ids"]).split(",") if i]
        ordered = conn.execute(
            f"SELECT id, valid_from, source_episode_id FROM knowledge_facts "
            f"WHERE id IN ({','.join('?' * len(ids))}) ORDER BY valid_from, created_at",
            ids).fetchall()
        keep = ordered[0]
        for extra in ordered[1:]:
            conn.execute(
                "INSERT OR IGNORE INTO knowledge_fact_episodes"
                "(fact_id, episode_id, observed_at) VALUES (?,?,?)",
                (keep["id"], extra["source_episode_id"], now))
            conn.execute(
                "UPDATE knowledge_facts SET valid_to = ?, invalidated_at = ? "
                "WHERE id = ? AND valid_to IS NULL",
                (extra["valid_from"], now, extra["id"]))
            # The closure needs an explanation, and `DOC 09 §8` is why: *never
            # `updated` without saying what happened*. Without this relation the next
            # pass — `_closed_without_a_supersession` — correctly reported the row
            # this one had just closed, which is the merge accusing itself. `duplicates`
            # is already in F5's `RELATION_TYPES`; it is the right word and it needed
            # no new vocabulary.
            conn.execute(
                """INSERT OR IGNORE INTO knowledge_fact_relations
                   (id, fact_id, relation_type, other_fact_id, method, score, cause,
                    created_at)
                   VALUES (?,?,'duplicates',?,'consolidation_merge',NULL,NULL,?)""",
                (f"fr_{uuid.uuid4().hex[:16]}", keep["id"], extra["id"], now))
            merged.append({"outcome": "merged", "kept": keep["id"],
                           "folded": extra["id"]})
    return merged


def _closed_without_a_supersession(conn: sqlite3.Connection, owner: str,
                                   project_id: Optional[str]) -> list[dict[str, Any]]:
    """A fact whose window was closed and nothing says by what.

    `DOC 09 §8` forbids *updated* with no explanation, and this is that shape in the
    data: something ended a fact and left no relation behind, so the history reads as
    *it stopped being true* with no successor. Reported for review, never repaired by
    guessing a successor.

    Two relations count as an explanation — `supersedes` (a later value replaced it)
    and `duplicates` (the merge pass above folded it into an identical fact). Only
    `supersedes` was accepted at first, so this pass reported every row the merge in
    the same run had just closed.
    """
    clause, args = _project_filter(project_id)
    rows = conn.execute(
        f"""SELECT f.id FROM knowledge_facts f
           LEFT JOIN knowledge_fact_relations r
             ON r.other_fact_id = f.id
             AND r.relation_type IN ('supersedes', 'duplicates')
           WHERE f.owner = ? {clause.format(alias='f.')}
             AND f.valid_to IS NOT NULL AND r.id IS NULL""",
        [owner, *args]).fetchall()
    return [{"outcome": "needs_review", "fact_id": r["id"],
             "reason": "closed with no supersession relation"} for r in rows]


def _unresolved_contradictions(conn: sqlite3.Connection, owner: str,
                               project_id: Optional[str]) -> list[dict[str, Any]]:
    clause, args = _project_filter(project_id)
    rows = conn.execute(
        f"""SELECT r.fact_id, r.other_fact_id, r.cause
           FROM knowledge_fact_relations r
           JOIN knowledge_facts f ON f.id = r.fact_id
           WHERE r.relation_type = 'contradicts' AND f.owner = ?
             {clause.format(alias='f.')} AND f.invalidated_at IS NULL
             AND r.fact_id < r.other_fact_id""",
        [owner, *args]).fetchall()
    return [{"outcome": "needs_review", "fact_id": r["fact_id"],
             "other_fact_id": r["other_fact_id"],
             "reason": f"unresolved contradiction ({r['cause']})"} for r in rows]


def _link_same_origin(conn: sqlite3.Connection, owner: str,
                      project_id: Optional[str]) -> list[dict[str, Any]]:
    """Facts that came from one origin event, linked to each other.

    `DOC 09 §4`'s problem, from StructMem: *hechos aislados pierden relaciones entre
    eventos* — a window strategy change, a supplier becoming unavailable and a design
    reverting are three summaries unless something holds them together.

    The link here is **not inferred**. Two facts share an origin when they share an
    episode, which is a fact about where they came from rather than a guess about what
    they mean. A learned or topical grouping is `DOC 02 §2.2`'s learned layer and needs
    curation first; an edge nobody reviewed is an edge an answer would cite.
    """
    clause, args = _project_filter(project_id)
    rows = conn.execute(
        f"""SELECT fe.episode_id, GROUP_CONCAT(fe.fact_id) AS ids, COUNT(*) AS n
           FROM knowledge_fact_episodes fe
           JOIN knowledge_facts f ON f.id = fe.fact_id
           WHERE f.owner = ? {clause.format(alias='f.')}
           GROUP BY fe.episode_id HAVING n > 1""",
        [owner, *args]).fetchall()

    import uuid
    linked: list[dict[str, Any]] = []
    now = time.time()
    for row in rows:
        ids = sorted(i for i in str(row["ids"]).split(",") if i)
        for left, right in zip(ids, ids[1:]):
            before = conn.total_changes
            conn.execute(
                """INSERT OR IGNORE INTO knowledge_fact_relations
                   (id, fact_id, relation_type, other_fact_id, method, score, cause,
                    created_at)
                   VALUES (?,?,'refines',?,'same_origin_episode',NULL,NULL,?)""",
                (f"fr_{uuid.uuid4().hex[:16]}", left, right, now))
            if conn.total_changes > before:
                linked.append({"outcome": "linked", "fact_id": left,
                               "other_fact_id": right,
                               "episode_id": row["episode_id"]})
    return linked


def consolidate(*, owner: str, trigger: str, project_id: Optional[str] = None,
                candidates: Iterable[_policy.Candidate] = ()) -> Consolidation:
    """Run the deterministic passes, and route any candidates that came with them.

    Never in the interactive path. The caller is the jobs runner, and the passes are
    SQL over rows this owner already has: no egress, no model, no workbook.
    """
    if not owner:
        raise ConsolidationError("consolidation is per owner")
    if trigger not in TRIGGERS:
        raise ConsolidationError(
            f"{trigger!r} is not a consolidation trigger; the six are {list(TRIGGERS)}")

    import uuid
    from . import temporal as _temporal

    _temporal.init_db()
    run_id = f"mc_{uuid.uuid4().hex[:16]}"
    started = time.time()
    # The state row keys on "" for an owner-level run; the passes take `None`, which
    # means every project this owner has. Two different meanings, kept apart.
    state_key = project_id or ""
    details: list[dict[str, Any]] = []

    for candidate in candidates:
        kind, why = _policy.classify(candidate)
        if kind is None:
            details.append({"outcome": "ignored", "reason": why})
            continue
        if kind in _policy.UNOWNED_TYPES:
            details.append({"outcome": "needs_review",
                            "reason": f"{why} — that store is F8 and does not exist"})
            continue
        details.append({"outcome": "new", "reason": why,
                        "write_class": candidate.write_class})

    # `DOC 04 §5` wants the Trajectory Intelligence Extractor to be an offline
    # background job and `DOC 04 §13` says the curator can keep it there — which is
    # this job. It was already scheduled by the six windows of `DOC 09 §5`, so Brain D
    # needs no second worker and no resident process of its own. Everything it writes
    # lands as a candidate; nothing is injected.
    details += _extract_experience(owner)
    # J4's claim verification rides the same window, and for the same reason
    # `DOC 04 §5` gives Brain D: it is a read over answers that are already
    # persisted, so it needs no worker of its own and can cost no turn anything.
    details += _verify_claims(owner)

    with _lock:
        conn = _connect()
        details += _merge_duplicate_open_facts(conn, owner, project_id)
        details += _link_same_origin(conn, owner, project_id)
        details += _closed_without_a_supersession(conn, owner, project_id)
        details += _unresolved_contradictions(conn, owner, project_id)

        counts: dict[str, int] = {}
        for entry in details:
            counts[entry["outcome"]] = counts.get(entry["outcome"], 0) + 1

        conn.execute(
            """INSERT INTO memory_consolidation_runs
               (id, owner, project_id, trigger, started_at, finished_at,
                outcomes_json, notes)
               VALUES (?,?,?,?,?,?,?,?)""",
            (run_id, owner, state_key, trigger, started, time.time(),
             json.dumps(counts, sort_keys=True),
             "summarization and experience extraction need a model and did not run"))
        conn.execute(
            """INSERT INTO memory_consolidation_state
                   (owner, project_id, episodes_since, last_activity, last_run)
               VALUES (?,?,0,?,?)
               ON CONFLICT(owner, project_id) DO UPDATE SET
                   episodes_since = 0, last_run = excluded.last_run""",
            (owner, state_key, started, time.time()))
        conn.commit()

    return Consolidation(
        run_id=run_id, trigger=trigger, counts=counts, details=tuple(details),
        notes="summarization and experience extraction need a model and did not run")


def _verify_claims(owner: str) -> list[dict[str, Any]]:
    """Run J4's claim verification over this owner's persisted answers.

    Reports the one number `DOC 18 §13` J4 is gated on — `unsupported_claim_rate` —
    and reports it as `needs_review` rather than as a count, because a quantitative
    claim citing nothing is `DOC 16 §4`'s `fabricated_exact_number` floor and a
    consolidation run that lists it among its tidy outcomes has misfiled it.

    Wrapped for the same reason the extractor is: Brain C's deterministic passes are
    what a project depends on, and a failure here must not cost them.
    """
    try:
        from . import claims as _claims
        rollup = _claims.verify_recent(owner)
    except Exception as exc:  # noqa: BLE001
        return [{"outcome": "needs_review",
                 "reason": f"claim verification did not run: {exc}"[:300]}]
    if not rollup.answers:
        return []
    out = [{"outcome": "ignored",
            "reason": f"verified {rollup.answers} answer(s), "
                      f"{rollup.quantitative_claims} quantitative claim(s)",
            "kind": "claims"}]
    if rollup.unsupported_claims:
        out.append({"outcome": "needs_review",
                    "reason": f"{rollup.unsupported_claims} quantitative claim(s) "
                              f"cite nothing (rate {rollup.rate:.3f}) — "
                              "`DOC 16 §4`'s fabricated_exact_number floor",
                    "kind": "claims"})
    if rollup.fabricated_citations:
        out.append({"outcome": "needs_review",
                    "reason": f"{rollup.fabricated_citations} citation(s) resolve "
                              "to nothing", "kind": "claims"})
    return out


def _extract_experience(owner: str) -> list[dict[str, Any]]:
    """Run F8's extractor as part of this pass, and report what it found.

    Wrapped: Brain D is the newest store and the deterministic Brain C passes are the
    ones a project depends on. A failing extractor must not cost them, and the
    consolidation run says so rather than looking clean.
    """
    try:
        from . import extractor as _extractor
        result = _extractor.extract(owner=owner)
        out = [{"outcome": "new", "reason": f"experience candidate {xid}",
                "kind": "experience"} for xid in result.stored]
        out += [{"outcome": "needs_review",
                 "reason": f"experience not stored: {entry.get('reason', '')}"[:300]}
                for entry in result.skipped]
        return out
    except Exception as exc:  # pragma: no cover - never at the cost of Brain C
        log = __import__("logging").getLogger("arx.cognition.consolidation")
        log.warning("experience extraction failed", exc_info=True)
        return [{"outcome": "needs_review",
                 "reason": f"experience extraction failed: {type(exc).__name__}"}]


def runs(*, owner: str, project_id: Optional[str] = None,
         limit: int = 20) -> tuple[dict[str, Any], ...]:
    """What consolidation has done for this owner, most recent first."""
    if not owner:
        raise ConsolidationError("a read with no owner would cross tenants")
    # Same rule as the passes, for the same reason: `None` is every project this owner
    # has. The first version compared against `project_id or ""`, so a read with no
    # project showed only the owner-level runs and a per-project run looked like it
    # had never happened.
    clause = "" if project_id is None else " AND project_id = ?"
    args: list[Any] = [owner]
    if project_id is not None:
        args.append(project_id)
    args.append(limit)
    with _lock:
        conn = _connect()
        rows = conn.execute(
            f"""SELECT * FROM memory_consolidation_runs
               WHERE owner = ?{clause}
               ORDER BY started_at DESC LIMIT ?""",
            args).fetchall()
    return tuple({
        "run_id": r["id"], "trigger": r["trigger"], "project_id": r["project_id"],
        "started_at": r["started_at"],
        "finished_at": r["finished_at"], "notes": r["notes"],
        "outcomes": json.loads(r["outcomes_json"] or "{}"),
    } for r in rows)
