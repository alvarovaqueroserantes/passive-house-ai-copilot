"""The durable task graph, and the gate that makes it mean something.

WHAT THE PREVIOUS ATTEMPT PROVED

The plan store deleted on 2026-09-08 left 372 ledgers behind (see `app/memory.py`).
Read once, they say the model plans in dependencies: 364 of the 372 used them, 870
edges. Read again, they say nothing advanced the plan: 144 of the 253 ledgers marked
`done` still had steps at `pending`, and one step in 1,179 was ever marked `failed`.

So a table with a `status` column is not the deliverable. The deliverable is the
refusal. Two independent halves, because one is a write path and a write path can be
bypassed:

  1. **`advance` refuses.** A transition outside `types.ALLOWED_TRANSITIONS` raises,
     and reaching `GROUNDED` with an unsatisfied dependency raises
     `DependencyNotSatisfied`. A caller cannot set a task done by asserting it.
  2. **`audit_grounded_without_dependencies` finds it anyway.** One query, no Python,
     that returns every task claiming `GROUNDED` over a dependency that never was. If
     it returns a row, something got in behind the write path — a migration, a manual
     fix, a future writer. The invariant is checkable after the fact, which is the part
     the last attempt had no way to do.

WHY `jobs` COULD NOT JUST GROW A COLUMN

The `jobs` table is flat: no `parent_job`, no `depends_on`. It is also a queue — one row
per unit of *execution*, keyed by content so a duplicate compile is refused. A task is a
unit of *obligation*, and the two do not correspond: one durable turn is one job and
many tasks. Adding edges to `jobs` would have made the queue's dedupe logic answer
questions about evidence.

WHAT THIS DOES NOT DO

It does not decide what to do — there is no planner here, and `DOC 01 §40` keeps the
answer path unchanged in this wave. It does not hold evidence: `evidence_refs` are ids,
and the Ledger owns the refs. And it is not a second Evidence Ledger (`DOC 03 §12`):
a requirement declares which lanes *may* satisfy an obligation; whether a claim is
citable is still the Ledger's question alone.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from typing import Any, Iterable, Optional

from .. import sqlite_store
from ..settings import settings
from . import types as T

_lock = threading.Lock()
_conn: Optional[sqlite3.Connection] = None

MAX_OBJECTIVE = 2000
MAX_SUMMARY = 4000
#: A task cannot depend on an unbounded number of others. The measured corpus had a
#: maximum of seven steps per plan, so this is generous rather than restrictive, and it
#: stops a malformed plan from writing a row nothing can evaluate.
MAX_DEPENDENCIES = 32

_SCHEMA = """
CREATE TABLE IF NOT EXISTS cognitive_tasks (
    id              TEXT PRIMARY KEY,
    conversation_id TEXT,
    owner           TEXT NOT NULL DEFAULT '',
    parent_id       TEXT,
    objective       TEXT NOT NULL DEFAULT '',
    kind            TEXT NOT NULL DEFAULT 'operation',
    state           TEXT NOT NULL,
    operator        TEXT,
    operator_id     TEXT,
    requirements_json TEXT,
    evidence_refs_json TEXT,
    attempts        INTEGER NOT NULL DEFAULT 0,
    result_summary  TEXT NOT NULL DEFAULT '',
    budget_s        REAL,
    created_at      REAL NOT NULL,
    updated_at      REAL NOT NULL
);

-- The edge the previous attempt used 870 times and `jobs` does not have. A row per
-- edge rather than a JSON list, so the dependency gate is a join and not a parse:
-- an invariant you can only check in Python is an invariant a migration can break.
CREATE TABLE IF NOT EXISTS cognitive_task_deps (
    task_id     TEXT NOT NULL,
    depends_on  TEXT NOT NULL,
    PRIMARY KEY (task_id, depends_on)
);

CREATE TABLE IF NOT EXISTS cognitive_task_evidence (
    task_id   TEXT NOT NULL,
    ref_id    TEXT NOT NULL,
    lane      TEXT NOT NULL DEFAULT '',
    added_at  REAL NOT NULL,
    PRIMARY KEY (task_id, ref_id)
);

CREATE INDEX IF NOT EXISTS idx_cognitive_tasks_conversation
    ON cognitive_tasks(conversation_id);
CREATE INDEX IF NOT EXISTS idx_cognitive_tasks_state
    ON cognitive_tasks(state);
CREATE INDEX IF NOT EXISTS idx_cognitive_task_deps_dep
    ON cognitive_task_deps(depends_on);
"""


def _now() -> float:
    return time.time()


def _connect() -> sqlite3.Connection:
    global _conn
    if _conn is not None:
        return _conn
    # Same file, same guard as every other store here. A scratch probe once wrote four
    # rows into the live database because only `conversations` was guarded.
    from .. import conversations as _conversations  # local: never a cycle
    _conversations.guard_production_db(settings.DB_PATH)
    conn = sqlite_store.connect(
        settings.DB_PATH,
        check_same_thread=False,
        busy_timeout_ms=10000,
        journal_mode="WAL",
        # Stated, not defaulted, and matching every sibling store. The dependency and
        # evidence tables reference `cognitive_tasks.id` by convention rather than by
        # constraint: turning enforcement on here would be a behaviour change for the
        # whole shared database, which does not ride a new table.
        foreign_keys=False,
    )
    conn.executescript(_SCHEMA)
    conn.commit()
    _conn = conn
    return conn


def init_db() -> None:
    with _lock:
        _connect()


def _row_to_task(row: sqlite3.Row, deps: tuple[str, ...]) -> T.CognitiveTask:
    raw_reqs = json.loads(row["requirements_json"] or "[]")
    return T.CognitiveTask(
        id=row["id"],
        conversation_id=row["conversation_id"] or "",
        owner=row["owner"] or "",
        parent_id=row["parent_id"],
        objective=row["objective"] or "",
        kind=row["kind"] or "operation",
        state=row["state"],
        depends_on=deps,
        operator=row["operator"],
        operator_id=row["operator_id"],
        requirements=tuple(
            T.EvidenceRequirement(
                name=str(r.get("name") or ""),
                allowed_lanes=frozenset(r.get("allowed_lanes") or ()),
                min_count=int(r.get("min_count") or 1),
                exact_required=bool(r.get("exact_required")),
                freshness=r.get("freshness"),
                scope=r.get("scope"),
            )
            for r in raw_reqs if isinstance(r, dict)
        ),
        evidence_refs=tuple(json.loads(row["evidence_refs_json"] or "[]")),
        attempts=int(row["attempts"] or 0),
        result_summary=row["result_summary"] or "",
        budget_s=row["budget_s"],
        created_at=float(row["created_at"]),
        updated_at=float(row["updated_at"]),
    )


def _requirements_json(reqs: Iterable[T.EvidenceRequirement]) -> str:
    return json.dumps([
        {
            "name": r.name,
            "allowed_lanes": sorted(r.allowed_lanes),
            "min_count": r.min_count,
            "exact_required": r.exact_required,
            "freshness": r.freshness,
            "scope": r.scope,
        }
        for r in reqs
    ], separators=(",", ":"))


def create(task: T.CognitiveTask) -> T.CognitiveTask:
    """Persist one task and its dependency edges.

    Refuses a dependency on a task that does not exist. A plan that names a
    predecessor nobody wrote is not a plan with a missing row — it is a plan whose
    completion gate would be vacuous, because a dependency the store cannot see is a
    dependency the gate cannot check.
    """
    if task.state not in T.STATES:
        raise ValueError(f"not a task state: {task.state!r}")
    if task.operator is not None:
        from . import operators as _ops
        _ops.get(task.operator)  # raises on an operator outside the closed algebra
    deps = tuple(dict.fromkeys(task.depends_on))  # de-duplicate, keep order
    if len(deps) > MAX_DEPENDENCIES:
        raise ValueError(
            f"{len(deps)} dependencies exceeds the {MAX_DEPENDENCIES} this store will "
            "evaluate")
    if task.id in deps:
        raise ValueError(f"task {task.id} cannot depend on itself")

    now = _now()
    task.created_at = task.created_at or now
    task.updated_at = now
    task.depends_on = deps

    with _lock:
        conn = _connect()
        missing = [d for d in deps if conn.execute(
            "SELECT 1 FROM cognitive_tasks WHERE id = ?", (d,)).fetchone() is None]
        if missing:
            raise ValueError(f"dependencies do not exist: {missing}")
        conn.execute(
            """INSERT INTO cognitive_tasks
               (id, conversation_id, owner, parent_id, objective, kind, state,
                operator, operator_id, requirements_json, evidence_refs_json,
                attempts, result_summary, budget_s, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (task.id, task.conversation_id or None, task.owner, task.parent_id,
             task.objective[:MAX_OBJECTIVE], task.kind, task.state,
             task.operator, task.operator_id, _requirements_json(task.requirements),
             json.dumps(list(task.evidence_refs), separators=(",", ":")),
             task.attempts, task.result_summary[:MAX_SUMMARY], task.budget_s,
             task.created_at, task.updated_at))
        conn.executemany(
            "INSERT OR IGNORE INTO cognitive_task_deps (task_id, depends_on) VALUES (?,?)",
            [(task.id, d) for d in deps])
        conn.commit()
    return task


def get(task_id: str) -> Optional[T.CognitiveTask]:
    with _lock:
        conn = _connect()
        row = conn.execute(
            "SELECT * FROM cognitive_tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            return None
        deps = tuple(r["depends_on"] for r in conn.execute(
            "SELECT depends_on FROM cognitive_task_deps WHERE task_id = ? "
            "ORDER BY depends_on", (task_id,)))
        return _row_to_task(row, deps)


def for_conversation(conversation_id: str, *, owner: Optional[str] = None,
                     limit: int = 200) -> list[T.CognitiveTask]:
    """Every task of one conversation, oldest first. Owner-scoped when asked."""
    sql = "SELECT * FROM cognitive_tasks WHERE conversation_id = ?"
    args: list[Any] = [conversation_id]
    if owner is not None:
        sql += " AND owner = ?"
        args.append(owner)
    sql += " ORDER BY created_at ASC, id ASC LIMIT ?"
    args.append(int(limit))
    with _lock:
        conn = _connect()
        rows = conn.execute(sql, args).fetchall()
        out = []
        for row in rows:
            deps = tuple(r["depends_on"] for r in conn.execute(
                "SELECT depends_on FROM cognitive_task_deps WHERE task_id = ? "
                "ORDER BY depends_on", (row["id"],)))
            out.append(_row_to_task(row, deps))
        return out


def turns(*, owner: str, limit: int = 100,
          terminal_only: bool = False) -> list[T.CognitiveTask]:
    """One owner's turn-level tasks, most recent first.

    Added for F8's extractor, which sweeps an owner's completed trajectories rather
    than one conversation's. `for_conversation` answers the other question and neither
    stands in for the other: an extractor that needed a conversation id could only ever
    learn from a turn somebody named.

    `owner` is not optional. Every read in this store that crosses conversations has to
    name a tenant, and a sweep is the shape most likely to be handed an empty string by
    a caller that did not check.
    """
    if not owner:
        raise ValueError("a cross-conversation read with no owner would cross tenants")
    sql = ["SELECT * FROM cognitive_tasks WHERE owner = ? AND kind = 'turn'"]
    args: list[Any] = [owner]
    if terminal_only:
        placeholders = ",".join("?" * len(T.TERMINAL_STATES))
        sql.append(f"AND state IN ({placeholders})")
        args += sorted(T.TERMINAL_STATES)
    sql.append("ORDER BY created_at DESC, id DESC LIMIT ?")
    args.append(int(limit))
    with _lock:
        conn = _connect()
        rows = conn.execute(" ".join(sql), args).fetchall()
        out = []
        for row in rows:
            deps = tuple(r["depends_on"] for r in conn.execute(
                "SELECT depends_on FROM cognitive_task_deps WHERE task_id = ? "
                "ORDER BY depends_on", (row["id"],)))
            out.append(_row_to_task(row, deps))
        return out


def children(parent_id: str) -> tuple[str, ...]:
    """Ids of the tasks hanging off `parent_id`, oldest first.

    `parent_id` is containment ("this operation belongs to that turn"), which is a
    different relation from `depends_on` ("this cannot be grounded until that is"). The
    two happen to coincide for a recorded turn and will not once a planner writes
    plans: a task can depend on a sibling it does not belong to.
    """
    with _lock:
        conn = _connect()
        return tuple(r["id"] for r in conn.execute(
            "SELECT id FROM cognitive_tasks WHERE parent_id = ? "
            "ORDER BY created_at ASC, id ASC", (parent_id,)))


def unsatisfied_dependencies(task_id: str) -> tuple[str, ...]:
    """Dependencies of `task_id` that have not reached a satisfied state.

    The gate's question, as one join. Includes a dependency that ended terminally but
    **unsuccessfully**: a predecessor that ended `insufficient` ended honestly and did
    not end *done*, so a task built on it has not earned `grounded` either.
    """
    satisfied = tuple(sorted(T.SATISFIED_STATES))
    placeholders = ",".join("?" * len(satisfied))
    with _lock:
        conn = _connect()
        rows = conn.execute(
            f"""SELECT d.depends_on AS dep
                  FROM cognitive_task_deps d
                  LEFT JOIN cognitive_tasks t ON t.id = d.depends_on
                 WHERE d.task_id = ?
                   AND (t.state IS NULL OR t.state NOT IN ({placeholders}))
                 ORDER BY d.depends_on""",
            (task_id, *satisfied)).fetchall()
        return tuple(r["dep"] for r in rows)


def add_dependency(task_id: str, depends_on: str) -> tuple[str, ...]:
    """Add one edge after the fact, and return the task's dependencies.

    Needed because a root task exists before the work it will depend on does: a
    durable turn is created when it starts, and its tool calls appear one at a time
    over the next several minutes. Declaring the edges up front is not an option, and
    leaving the root with no edges would make its gate vacuous.

    **Refused once the task is terminal.** Adding a dependency to something already
    grounded would let the gate be walked around from behind: ground first, attach the
    unfinished work afterwards, and the audit query has a violation nobody wrote
    deliberately. A terminal task's obligations are settled.
    """
    if task_id == depends_on:
        raise ValueError(f"task {task_id} cannot depend on itself")
    with _lock:
        conn = _connect()
        row = conn.execute(
            "SELECT state FROM cognitive_tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            raise KeyError(f"no task {task_id!r}")
        if T.is_terminal(row["state"]):
            raise T.TransitionRefused(
                f"{task_id} is {row['state']}: a terminal task's dependencies are "
                "settled, and attaching one now would bypass the completion gate")
        if conn.execute("SELECT 1 FROM cognitive_tasks WHERE id = ?",
                        (depends_on,)).fetchone() is None:
            raise ValueError(f"dependency does not exist: {depends_on!r}")
        n = conn.execute(
            "SELECT COUNT(*) c FROM cognitive_task_deps WHERE task_id = ?",
            (task_id,)).fetchone()["c"]
        if n >= MAX_DEPENDENCIES:
            raise ValueError(
                f"{task_id} already has {n} dependencies, the maximum this store will "
                f"evaluate is {MAX_DEPENDENCIES}")
        conn.execute(
            "INSERT OR IGNORE INTO cognitive_task_deps (task_id, depends_on) "
            "VALUES (?,?)", (task_id, depends_on))
        conn.execute("UPDATE cognitive_tasks SET updated_at = ? WHERE id = ?",
                     (_now(), task_id))
        conn.commit()
        return tuple(r["depends_on"] for r in conn.execute(
            "SELECT depends_on FROM cognitive_task_deps WHERE task_id = ? "
            "ORDER BY depends_on", (task_id,)))


def advance(task_id: str, to: str, *, summary: str = "",
            evidence_refs: Iterable[str] = (),
            bump_attempt: bool = False) -> T.CognitiveTask:
    """Move one task to `to`, or refuse and say why.

    The refusal is the feature. Three ways this raises, and each corresponds to a way
    the previous attempt's data went wrong:

      * an unknown state — a typo cannot invent one;
      * a transition the machine does not have — nothing skips from `planned` to
        `grounded`, which is how a plan gets marked complete without being run;
      * `grounded` with an unsatisfied dependency — `DependencyNotSatisfied`, the
        56% case.
    """
    if to not in T.STATES:
        raise T.TransitionRefused(f"not a task state: {to!r}")

    with _lock:
        conn = _connect()
        row = conn.execute(
            "SELECT state, attempts FROM cognitive_tasks WHERE id = ?",
            (task_id,)).fetchone()
        if row is None:
            raise KeyError(f"no task {task_id!r}")
        current = row["state"]
        if not T.may_transition(current, to):
            raise T.TransitionRefused(
                f"{task_id}: {current} -> {to} is not an allowed transition"
                + (f"; {current} is terminal" if T.is_terminal(current) else ""))

    # Checked outside the write lock and re-checked inside it: the read needs its own
    # cursor, and a concurrent worker could otherwise satisfy or unsatisfy a
    # dependency between the two statements.
    if to == T.GROUNDED:
        unmet = unsatisfied_dependencies(task_id)
        if unmet:
            raise T.DependencyNotSatisfied(
                f"{task_id} cannot be grounded: dependencies not satisfied: "
                f"{list(unmet)}")

    now = _now()
    refs = tuple(dict.fromkeys(evidence_refs))
    with _lock:
        conn = _connect()
        if to == T.GROUNDED:
            unmet = tuple(r["dep"] for r in conn.execute(
                f"""SELECT d.depends_on AS dep
                      FROM cognitive_task_deps d
                      LEFT JOIN cognitive_tasks t ON t.id = d.depends_on
                     WHERE d.task_id = ?
                       AND (t.state IS NULL OR t.state NOT IN
                            ({",".join("?" * len(T.SATISFIED_STATES))}))""",
                (task_id, *sorted(T.SATISFIED_STATES))))
            if unmet:
                raise T.DependencyNotSatisfied(
                    f"{task_id} cannot be grounded: dependencies not satisfied: "
                    f"{list(unmet)}")
        if refs:
            existing = tuple(json.loads(conn.execute(
                "SELECT evidence_refs_json FROM cognitive_tasks WHERE id = ?",
                (task_id,)).fetchone()["evidence_refs_json"] or "[]"))
            merged = tuple(dict.fromkeys(existing + refs))
            conn.execute(
                "UPDATE cognitive_tasks SET evidence_refs_json = ? WHERE id = ?",
                (json.dumps(list(merged), separators=(",", ":")), task_id))
            conn.executemany(
                "INSERT OR IGNORE INTO cognitive_task_evidence "
                "(task_id, ref_id, lane, added_at) VALUES (?,?,?,?)",
                [(task_id, r, "", now) for r in refs])
        conn.execute(
            "UPDATE cognitive_tasks SET state = ?, updated_at = ?, "
            "result_summary = CASE WHEN ? != '' THEN ? ELSE result_summary END, "
            "attempts = attempts + ? WHERE id = ?",
            (to, now, summary, summary[:MAX_SUMMARY], 1 if bump_attempt else 0,
             task_id))
        conn.commit()

    task = get(task_id)
    assert task is not None  # it existed two statements ago and nothing deletes
    return task


def audit_grounded_without_dependencies(*, limit: int = 100) -> list[dict[str, str]]:
    """Every task claiming `GROUNDED` over a dependency that never was.

    The second half of the gate, and the half `advance` cannot be. A write path can be
    bypassed — by a migration, by a manual repair, by a future writer that forgets. So
    the invariant is also a query, and this is it. **A non-empty result is a defect,
    not a report.**

    This is precisely what nobody could ask of the 372-ledger corpus: there, 144 of the
    253 completed plans held unfinished work, and finding that out needed a script
    written three weeks after the store was deleted.
    """
    satisfied = tuple(sorted(T.SATISFIED_STATES))
    placeholders = ",".join("?" * len(satisfied))
    with _lock:
        conn = _connect()
        rows = conn.execute(
            f"""SELECT t.id AS task_id, d.depends_on AS dep,
                       COALESCE(p.state, '<missing>') AS dep_state
                  FROM cognitive_tasks t
                  JOIN cognitive_task_deps d ON d.task_id = t.id
                  LEFT JOIN cognitive_tasks p ON p.id = d.depends_on
                 WHERE t.state = ?
                   AND (p.state IS NULL OR p.state NOT IN ({placeholders}))
                 ORDER BY t.updated_at DESC
                 LIMIT ?""",
            (T.GROUNDED, *satisfied, int(limit))).fetchall()
        return [dict(task_id=r["task_id"], dependency=r["dep"],
                     dependency_state=r["dep_state"]) for r in rows]


def state_counts(conversation_id: Optional[str] = None) -> dict[str, int]:
    """How many tasks sit in each state — the number the last attempt never had."""
    sql = "SELECT state, COUNT(*) n FROM cognitive_tasks"
    args: tuple[Any, ...] = ()
    if conversation_id is not None:
        sql += " WHERE conversation_id = ?"
        args = (conversation_id,)
    sql += " GROUP BY state"
    with _lock:
        conn = _connect()
        return {r["state"]: int(r["n"]) for r in conn.execute(sql, args)}


def close() -> None:
    """Drop the cached connection, symmetrically with the sibling stores."""
    global _conn
    with _lock:
        if _conn is not None:
            try:
                _conn.close()
            finally:
                _conn = None
