"""Persistent copilot memory: named memory blocks (SQLite).

Memory blocks (Letta-style, project-scoped) are a small set of always-in-context,
self-editable notes — `project` / `assumptions` / `decisions_log` / `open_questions` /
`next_steps`. Each is capped so it stays cheap to keep pinned in the prompt. The
copilot writes them via the `update_memory` meta-tool; the user can view and edit them
in the UI. The store lives in the shared DB file (settings.DB_PATH) and mirrors
conversations.py / projects.py: stdlib sqlite3, WAL, a shared lock and a singleton
connection, schema self-healing on connect.

THE TASK LEDGER WAS DELETED ON 2026-09-08 (A3.6), with the owner's explicit approval.
It was the second store here — an Anthropic-harness-style plan with per-step status,
meant to let a resumed turn rehydrate from the plan instead of the transcript. At the
time of deletion `create_ledger` had no caller anywhere in the repository and the one
route that read it (`GET /conversations/{cid}/ledger`) could only ever return `{}`.

CORRECTION, MEASURED 2026-09-21. This docstring also said `task_ledger` "held 0 rows".
It does not, and it did not: the production database holds **372 ledgers with 1,179
steps**, written between 2026-07-24 and 2026-08-17. So the store was wired at some
point before the deletion, ran for about three and a half weeks against real turns,
and was then removed under a claim about its contents that was false. The table
survives, orphaned, with no code that creates it.

That data is the closest prior art this repository has for a task graph, and it says
two things. The shape worked: 364 of the 372 ledgers (97%) used step dependencies, 870
dependency edges in total, with `kind` drawn from the STEP_KINDS below and a median of
three steps. And the shape was not driven: of the 253 ledgers marked `done`, **144
(56%) still had steps left `pending`** — 247 such steps. Exactly one step in the whole
corpus is `failed`, and it carries a real reason.

The lesson for any successor is therefore not about the schema, which was fine. A plan
that nothing drives to completion is decoration, and marking the plan done while its
steps stay pending is how that goes unnoticed. Resuming a turn is still a real goal;
a ledger nothing advances was not progress towards it.

STEP_STATUSES and STEP_KINDS are kept below because they are the vocabulary those 372
rows are written in, and dropping them would make the surviving data unreadable.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from typing import Optional

from . import sqlite_store
from .settings import settings

_lock = threading.Lock()
_conn: Optional[sqlite3.Connection] = None

# The fixed set of memory-block labels the copilot curates (Letta memory-blocks model).
BLOCK_LABELS = ("project", "assumptions", "decisions_log", "open_questions", "next_steps")
BLOCK_CAP = 800  # chars per block — keep it small enough to stay pinned in context cheaply

STEP_STATUSES = ("pending", "active", "done", "failed")
STEP_KINDS = ("research", "compute", "propose", "answer")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS memory_blocks (
    scope       TEXT NOT NULL,
    label       TEXT NOT NULL,
    value       TEXT NOT NULL,
    updated_at  REAL NOT NULL,
    PRIMARY KEY (scope, label)
);


"""


def _now() -> float:
    return time.time()


def _connect() -> sqlite3.Connection:
    global _conn
    if _conn is not None:
        return _conn
    # Same file, same guard.  The incident this defends against wrote
    # `memory_blocks` and a `projects` row into the live database from a
    # scratch probe, so guarding only conversations.py left the two tables
    # it actually touched open.  See conversations.guard_production_db.
    from . import conversations as _conversations  # local: never a cycle
    _conversations.guard_production_db(settings.DB_PATH)
    # The pragmas are stated, not defaulted — see app/sqlite_store.py. The guard
    # above stays here: it has to run before the mkdir this call performs.
    #
    # ``foreign_keys=False`` is what this store has always run (measured: 0), and
    # it is inert — ``memory_blocks`` declares no foreign key. It is written out rather than omitted so the next reader can
    # see it is the state, not an oversight; turning it on is a behaviour change
    # and does not ride a move.
    conn = sqlite_store.connect(
        settings.DB_PATH,
        check_same_thread=False,
        busy_timeout_ms=10000,   # fail fast on lock, never hang
        journal_mode="WAL",
        foreign_keys=False,
    )
    conn.executescript(_SCHEMA)  # idempotent — self-heals on first connect
    conn.commit()
    _conn = conn
    return conn


def init_db() -> None:
    with _lock:
        _connect()


# ── memory blocks ────────────────────────────────────────────────────────────────
def get_blocks(scope: str) -> dict[str, str]:
    """Return {label: value} for a scope (project id, or conversation id as fallback)."""
    with _lock:
        conn = _connect()
        rows = conn.execute(
            "SELECT label, value FROM memory_blocks WHERE scope = ?", (scope,)
        ).fetchall()
    return {r["label"]: r["value"] for r in rows}


def upsert_block(scope: str, label: str, value: str, cap: int = BLOCK_CAP,
                 *, owner: str = "") -> dict:
    """Write/replace one memory block (value truncated to ``cap``). Unknown labels are kept
    too (the model may coin a useful one), but the canonical set is BLOCK_LABELS.

    ``cap`` defaults to the pinned-in-context BLOCK_CAP, but larger structured blocks
    (the JSON ``reasoning`` trail / ``file_fingerprint``) can request a bigger budget —
    they are still rendered compactly in context, so a bigger backing store does not
    bloat the prompt.

    THE OVERWRITE IS DELIBERATE, AND SINCE F5 IT IS NO LONGER LOSSY.
    The ``DO UPDATE SET value = excluded.value`` below is what keeps a block small
    enough to stay pinned in every prompt, and it is also why a project's previous
    airtightness target used to vanish along with its date. When ``owner`` is supplied,
    the write is additionally recorded in the temporal store
    (``cognition.project_history``), which keeps the history this statement discards —
    the block is still the current value and nothing about the answer path changes.

    ``owner`` is optional because this store predates identity being available at every
    call site, and a history row scoped to nobody would be worse than no history row:
    ``cognition.temporal`` refuses an unscoped fact outright. So a caller that knows who
    is asking passes it, and one that does not keeps the old behaviour."""
    value = (value or "").strip()[:cap]
    now = _now()
    with _lock:
        conn = _connect()
        conn.execute(
            """INSERT INTO memory_blocks(scope, label, value, updated_at) VALUES (?,?,?,?)
               ON CONFLICT(scope, label) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at""",
            (scope, label, value, now),
        )
        conn.commit()
    if owner:
        # After the commit, never before, and it cannot raise: see
        # `project_history.record_block`.
        from .cognition import project_history as _history  # local: never a cycle
        _history.record_block(scope=scope, label=label, value=value, owner=owner,
                              now=now)
    return {"scope": scope, "label": label, "value": value, "updated_at": now}


def delete_block(scope: str, label: str) -> bool:
    with _lock:
        conn = _connect()
        cur = conn.execute("DELETE FROM memory_blocks WHERE scope = ? AND label = ?", (scope, label))
        conn.commit()
        return cur.rowcount > 0














