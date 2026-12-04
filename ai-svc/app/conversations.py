"""Server-side conversation persistence for the copilot (SQLite).

The copilot used to be fully stateless — the browser resent the whole transcript on
every turn and a reload wiped it. This module gives conversations a home so a user can
keep **multiple** threads that survive reloads, and so the server (not the client)
assembles history and can summarise long threads.

Design:
- stdlib `sqlite3` (no new dependency), WAL mode, one shared connection guarded by a
  lock. All calls are synchronous and are invoked from the async endpoints via
  `anyio.to_thread.run_sync`, so the event loop never blocks on disk I/O.
- Thin repository API (`create/list/get/messages/append/rename/delete/touch_context`)
  behind which a Postgres implementation can later drop in unchanged.

Schema:
    conversations(id TEXT pk, title TEXT, created_at, updated_at, design_context JSON,
                  owner TEXT, carry_json JSON, project_id TEXT NULL,
                  plan_json JSON, plan_mode_json JSON)
    messages(id INTEGER pk, conversation_id FK, role, content, tool_calls JSON,
             reasoning TEXT, tokens INT|JSON, created_at,
             usage_json JSON, total_tokens INT, ledger_json JSON, header_json JSON)
    uploads(file_id TEXT pk, owner TEXT, filename TEXT, created_at, content_sha TEXT)
    turn_events(id TEXT pk, conversation_id FK, message_id TEXT, turn_id TEXT,
                seq INT, round INT, type TEXT, name TEXT, t_start REAL, t_end REAL,
                ok INT, code TEXT, card TEXT, meta_json JSON, refs_json JSON)
    jobs(id TEXT pk, owner TEXT, conversation_id FK NULL, name TEXT, args_json JSON,
         status TEXT, started_at REAL, ended_at REAL, output_path TEXT,
         exit_detail TEXT, updated_at REAL, progress_json JSON,
         cancel_requested INT)

``conversations.plan_json`` and ``conversations.plan_mode_json`` (Wave 4) are
COLUMNS, and not a fold into ``carry_json``, for a measured reason:
``brain._persist_carry`` builds ``{"pending", "dead_ends", "saved_at"}`` and hands
that whole dict to ``set_carry``, which is a **wholesale replace**. A plan folded
into the carry is therefore destroyed by the next turn that persists one — which is
every turn, because ``remember_pending`` runs on all of them. ``get_plan``/
``set_plan`` and ``tests/test_wave4_schema.py`` pin that the two survive each other.

``jobs`` (Wave 4) is the long-work register: a unit of work that OUTLIVES the turn
that started it. Two consequences of that one sentence are written into the DDL
rather than left to a caller. Its ``conversation_id`` FK is ``ON DELETE SET NULL``
and not CASCADE, because a cascade destroys exactly the property the table exists
for (measured three ways — see the DDL). And it carries its OWN ``owner`` rather
than joining to its conversation's, following the rule this tree already applies
three times (``conversations.owner``, ``uploads.owner``, ``projects_phpp``): a row
that can outlive its parent carries its own owner; a fragment of its parent joins.
``output_path`` is a FILE PATH IN A DATABASE, which this repository has paid for
before, so it is fenced by ``jobs_root``/``job_output_path``/``is_job_output`` at
the foot of this module and is never a caller-supplied string. Retention
(``prune_jobs``) ships with the table, not after it.

``conversations.project_id`` is NULL for a thread with no workbook — a supported
first-class mode, not a missing value — and otherwise names a row in
``projects_phpp`` (``app/phpp_projects.py``, a different concept from the studio's
``projects`` table in ``app/projects.py``). ``uploads.content_sha`` is the sha256
of the uploaded bytes, the same key ``phpp_brain._content_key`` compiles a graph
under, so re-uploading a workbook resolves to the project it already belongs to
rather than making another one.

The turn record (``usage_json``, ``total_tokens``, ``ledger_json``) is written at
INSERT time, not by a startup migration. Test 7 (conversation 787d964f7cff) showed
why that matters: ``append`` used to write the usage dict only into the legacy
``tokens`` column and left ``usage_json``/``total_tokens`` for the migration in
``init_db`` to fill — so ``GET /ops/turns``, which reads ``usage_json``, listed
message 1266 (written before a reload) and was blind to 1268, 1270 and 1272,
three of the run's four turns. A turn's ledger — every ref its answer cites —
was not persisted at all, so a mismatch count could never be audited and a
replayed thread rendered text only.

``turn_events`` (Wave 0, 2026-08-27) is the durable SHAPE of a turn, next to that
per-turn RESULT: one row per round boundary, tool call, tool result and compaction
step. The same information already flows to the browser as NDJSON (``app/events.py``),
and the browser is where it stopped — once the connection closed, "how many rounds
did that take, which tool ate the budget, what was pruned" could only be answered by
re-running a live test. Rows are owner-scoped by INNER JOIN onto ``conversations``,
the same ruling ``GET /ops/turns`` carries: a row whose conversation is gone has no
owner, and "no owner" must never read as "yours". The join is from ``turn_events``
itself rather than through ``messages`` — see ``turn_events_for``, which states why
in full: a turn's events exist for the whole turn, and its message does not.

It is also the one table here that only ever grew. Wave 0 shipped it with six
writers and nothing that deletes: ``ON DELETE CASCADE`` covers the conversation
that goes and nothing covered the conversation that stays. ``prune_turn_events``
(2026-08-28) is the retention policy — whole turns, by age and by per-conversation
count, bounded per sweep, driven off the ``turn/end`` this module already writes.
The block above ``TURN_EVENTS_MAX_AGE_DAYS`` carries the measurements the numbers
were chosen against.
"""
from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Optional

from . import fs_policy, sqlite_store
from .evidence import normalise_stored_ref
from .settings import REPO_DIR, settings

log = logging.getLogger(__name__)

_lock = threading.Lock()
_conn: Optional[sqlite3.Connection] = None

#: The columns of ``messages`` that a database older than the turn record may not
#: have. ``append`` writes them when they exist and degrades when they do not —
#: see ``_message_columns``.
_TURN_RECORD_COLUMNS = ("usage_json", "total_tokens", "ledger_json", "header_json", "publication_json")
#: Which of them this database actually has. ``None`` = not probed yet; reset
#: whenever a new connection is opened, because that is the only way the file
#: under us can change (tests repoint ``settings.DB_PATH``).
_message_cols: Optional[tuple[str, ...]] = None
_degraded_logged = False


def _now() -> float:
    return time.time()


def _conversation_cost(cid: str) -> float:
    """Aggregate token cost across all messages in a conversation.

    ONE conversation. Every list path goes through :func:`_conversation_costs`
    instead — see the paragraph there for what this function cost when a page of
    100 threads called it 100 times.
    """
    return _conversation_costs([cid]).get(cid, 0.0)


#: How many ids go into one ``IN (...)``. SQLite's default host-parameter ceiling
#: is 999 (`SQLITE_MAX_VARIABLE_NUMBER`); newer builds raise it, older ones do
#: not, and a list path with no `limit` — `search_conversations(sort="cost")` —
#: passes every row the filter matched. 500 is under the oldest ceiling with room
#: for the query's own parameters.
_COST_BATCH = 500


def _conversation_costs(cids: "list[str]") -> "dict[str, float]":
    """``{conversation_id: usd}`` for a whole page, in ONE statement.

    THE N+1 THIS REPLACES, measured 2026-09-09 on a store of 371 threads x 8
    messages (the shape production had):

        50 rows  -> 51 statements
        100 rows -> 101 statements

    One list query, then one ``SELECT * FROM messages WHERE conversation_id = ?``
    per row — each fetching every column of every message, including
    ``ledger_json``, to read one token blob out of it.

    PRICED BY :func:`cost.total_cost`, NOT BY SQL. The plan offered `json_extract`
    against the rate table as the alternative, and it is the wrong half of the
    trade: `cost_for_usage` prefers the per-model `by_model` split and falls back
    to flat totals for records written before it existed, and re-expressing that
    in SQL is a second pricing implementation that can disagree with the audited
    one. What moves into SQL here is the FETCH; the arithmetic stays where the
    rates are.

    Two columns, not ``*``: the cost needs the token blob and nothing else, and
    a page of 100 threads was reading 800 ledgers to ignore them.
    """
    out: "dict[str, float]" = {c: 0.0 for c in cids}
    if not cids:
        return out
    try:
        from .cost import total_cost as _total_cost
    except ImportError:
        return out

    grouped: "dict[str, list[dict]]" = {c: [] for c in cids}
    with _lock:
        conn = _connect()
        for start in range(0, len(cids), _COST_BATCH):
            chunk = cids[start:start + _COST_BATCH]
            rows = conn.execute(
                "SELECT conversation_id, tokens FROM messages "
                f"WHERE conversation_id IN ({', '.join('?' * len(chunk))})",
                chunk,
            ).fetchall()
            for r in rows:
                grouped.setdefault(r["conversation_id"], []).append(
                    {"tokens": _parse_tokens(r["tokens"])})

    for cid, msgs in grouped.items():
        out[cid] = _total_cost(msgs)
    return out


_SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    id             TEXT PRIMARY KEY,
    title          TEXT NOT NULL,
    created_at     REAL NOT NULL,
    updated_at     REAL NOT NULL,
    design_context TEXT,
    owner          TEXT NOT NULL DEFAULT '',
    carry_json     TEXT,
    project_id     TEXT,
    -- Wave 4. The plan is NOT part of ``carry_json`` — ``brain._persist_carry``
    -- replaces that column wholesale on every turn, so a plan folded into it has
    -- a lifetime of one turn. Both are opaque JSON here; the brain owns the shape.
    plan_json      TEXT,
    plan_mode_json TEXT
);
-- NOTE: no index on project_id here, and none on uploads.content_sha below.
-- ``_connect`` runs this script on EVERY fresh connection, and CREATE TABLE IF
-- NOT EXISTS leaves a legacy table exactly as it was — so a CREATE INDEX naming
-- a column that only the migration adds raises `no such column` and takes the
-- whole connection down with it. Both indexes are created in
-- ``_migrate_project_columns``, after the ALTERs that make them possible.
CREATE TABLE IF NOT EXISTS messages (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role            TEXT NOT NULL,
    content         TEXT,
    tool_calls      TEXT,
    reasoning       TEXT,
    tokens          INTEGER DEFAULT 0,
    created_at      REAL NOT NULL,
    usage_json      TEXT,
    total_tokens    INTEGER,
    ledger_json     TEXT,
    header_json     TEXT,
    publication_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_messages_conv ON messages(conversation_id, id);
CREATE TABLE IF NOT EXISTS uploads (
    file_id     TEXT PRIMARY KEY,
    owner       TEXT NOT NULL DEFAULT '',
    filename    TEXT NOT NULL DEFAULT '',
    created_at  REAL NOT NULL,
    content_sha TEXT NOT NULL DEFAULT '',
    size_bytes  INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_uploads_owner ON uploads(owner);

-- Blobs queued for deletion: durable intent, written inside the same
-- transaction that dropped the last ``uploads`` row naming them.  ``unlink`` is
-- not transactional, so the order is COMMIT then unlink, and a crash in between
-- must leak a blob rather than lose one.  This table is how the sweeper finds
-- the leak.  Rows here are ALWAYS re-checked against the refcount before
-- anything is removed — see ``gc_claim``.
CREATE TABLE IF NOT EXISTS blob_gc (
    content_sha TEXT PRIMARY KEY,
    queued_at   REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS message_feedback (
    message_id  INTEGER PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
    value       TEXT NOT NULL,
    created_at  REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS design_snapshots (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    description     TEXT NOT NULL,
    building        TEXT NOT NULL,
    climate         TEXT,
    result          TEXT,
    created_at      REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_snapshots_conv ON design_snapshots(conversation_id, id);
-- ``agent_checkpoints`` USED TO BE DECLARED HERE (AG2-T7, "agent-tree
-- checkpointing for crash recovery"). It was removed on 2026-08-27 because it was
-- never written: ``save_checkpoint`` and ``get_last_checkpoint`` had ZERO callers
-- anywhere in the tree (verified by grepping app/, tests/, training/ and web/ for
-- both names and for the bare word "checkpoint"), while ``cleanup_old_checkpoints``
-- WAS called from ``main.py`` on every startup — so the platform deleted rows
-- nothing wrote, and a dormant recovery mechanism read as coverage. The sprint doc
-- that specified it still carries "[ ] On resume, restores from last checkpoint"
-- unticked, which is the other half of the same evidence. What replaced it is
-- ``turn_events`` below: a turn's shape, written as it happens, by a caller that
-- exists.
--
-- The table is NOT dropped from databases that already have it. Nothing wrote it,
-- so it should be empty everywhere — but "should be" is not a measurement, and this
-- worktree cannot read the production database to take one. An empty legacy table
-- costs a page; a DROP taken on an assumption cannot be undone.

-- The durable per-turn event log (Wave 0). One row per boundary the agent loop
-- crosses. ``turn_id`` groups a turn's rows; ``seq`` orders them within it and is
-- assigned by the caller, so the ordering survives rows written out of order by
-- concurrent tool futures. ``message_id`` is bound at the END of the turn, once the
-- assistant message exists (``bind_turn_events_to_message``) — it is NULL for the
-- whole live turn, which is exactly the window the log is most needed in.
--
-- Both the table and its index are created here rather than in a migration, and
-- the warning at the top of this script does not apply: it is about CREATE INDEX
-- naming a column a LEGACY table lacks. There is no legacy ``turn_events`` — no
-- database in existence has one under a different shape — so the CREATE TABLE
-- immediately above the CREATE INDEX is the only definition there has ever been.
CREATE TABLE IF NOT EXISTS turn_events (
    id              TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    message_id      TEXT,
    turn_id         TEXT NOT NULL,
    seq             INTEGER NOT NULL,
    round           INTEGER,
    type            TEXT NOT NULL,
    name            TEXT,
    t_start         REAL NOT NULL,
    t_end           REAL,
    ok              INTEGER,
    code            TEXT,
    card            TEXT,
    meta_json       TEXT,
    refs_json       TEXT
);
CREATE INDEX IF NOT EXISTS idx_turn_events_conv ON turn_events(conversation_id, turn_id, seq);
-- The retention index (2026-08-28). ``prune_turn_events`` asks one question on
-- every sweep — "is anything older than the horizon?" — and without an index on
-- ``t_start`` that question is a full table scan, paid on the event-loop thread
-- (``_TurnLog.emit`` calls ``append_turn_event`` synchronously from inside the
-- async generator, not through ``anyio.to_thread``). With it the pre-check is a
-- b-tree descent and the age sweep reads a bounded index range instead of the
-- table. MEASURED on this machine, 5,000 turns / 150,000 rows, in the ordinary
-- case where the answer is "nothing is old enough": the sweep's opening question
-- costs 0.0026 ms with this index and 33.41 ms without it (median of 21, warm).
--
-- What it costs back, also measured, so the trade is not asserted: +5,091,328
-- bytes on the same 150,000 rows (78,573,568 with, 73,482,240 without — ~34 B/row,
-- +6.9%), and on the write path 0.9772 vs 0.9718 ms per row through the real
-- ``append_turn_event`` over 3,000 rows. That 0.55% is inside the noise of this
-- measurement, because every event is its own committed transaction and the WAL
-- commit dominates both numbers. On Linux, where that commit is cheaper, the
-- index's SHARE of the write will be larger; nobody has measured it there and
-- this comment does not claim to.
--
-- Safe to declare here for the same reason the index above it is: the warning at
-- the top of this script is about CREATE INDEX naming a column a LEGACY table
-- lacks, and ``t_start`` is in the original CREATE TABLE — a Wave 0 database that
-- predates this line has the column and simply gains the index on next connect.
CREATE INDEX IF NOT EXISTS idx_turn_events_age ON turn_events(t_start);

-- The long-work register (Wave 4). One row per unit of work that outlives the
-- turn that started it — ``_warm_graph_bg``, ``run_backup``, the ``blob_gc``
-- drain. What makes it a TABLE rather than a status field somewhere is the
-- outliving: the turn is gone, the browser is gone, and something still has to be
-- able to answer "what is running, whose is it, and where did its output go".
--
-- IT IS DECLARED HERE, NOT IN A MIGRATION, and not in a store module of its own.
-- Three measured reasons, each of which fails the build if ignored:
--   1. ``tests/test_sqlite_store.py::test_every_store_is_covered`` does real AST
--      discovery over ``app/*.py`` for a module-level ``_connect`` and asserts the
--      set against a 7-row pragma table. An 8th store fails it until its pragmas
--      are read back off a live connection and added.
--   2. ``conftest._isolate_state``'s ``stores`` tuple is 6. An 8th store not added
--      there leaks a connection across every test in the suite.
--   3. An FK to ``conversations`` from a separate database module cannot work at
--      all: sqlite resolves foreign keys at DML time, so even an INSERT with
--      ``conversation_id = NULL`` raises ``no such table: main.conversations``.
--
-- ``ON DELETE SET NULL``, and this is the clause to get right. Measured on this
-- machine across all three variants, ``PRAGMA foreign_keys = 1`` (which is what
-- this connection runs, pinned in ``tests/test_sqlite_store.EXPECTED``), one job
-- row, then ``DELETE FROM conversations``:
--     CASCADE   -> jobs is []                       — the row is GONE
--     SET NULL  -> ('j1', None, 'alvaro@example.com', 'running', '/out/j1.json')
--     no clause -> IntegrityError: FOREIGN KEY constraint failed
-- A job outliving the turn that started it is this table's entire point, so
-- CASCADE deletes exactly what it exists to keep. The third is worse than it
-- looks and is the reason the clause may not simply be omitted: ``delete(cid)``
-- below is a bare ``DELETE FROM conversations``, so a running job would make
-- ``DELETE /conversations/{id}`` raise — one 500 per thread with live work.
--
-- ``owner`` is its own column and not a join through ``conversation_id``, for the
-- same reason the clause is SET NULL: after that SET NULL there is nothing left to
-- join to, and "no owner" must never read as "yours" (the ruling ``/ops/turns``
-- already carries). The rule this tree follows three times over — a row that can
-- outlive its parent carries its own owner; a fragment of its parent joins.
CREATE TABLE IF NOT EXISTS jobs (
    id              TEXT PRIMARY KEY,
    owner           TEXT NOT NULL DEFAULT '',
    conversation_id TEXT REFERENCES conversations(id) ON DELETE SET NULL,
    name            TEXT NOT NULL,
    args_json       TEXT,
    status          TEXT NOT NULL,
    started_at      REAL NOT NULL,
    ended_at        REAL,
    output_path     TEXT,
    exit_detail     TEXT,
    updated_at      REAL,
    progress_json   TEXT,
    cancel_requested INTEGER NOT NULL DEFAULT 0
);
-- The retention index, and it is the ONLY index on this table. Same safety
-- argument as ``idx_turn_events_age`` above: the warning at the top of this script
-- is about a CREATE INDEX naming a column a LEGACY table lacks, and no database in
-- existence has a ``jobs`` table under any other shape, so the CREATE TABLE
-- immediately above is the only definition there has ever been.
--
-- MEASURED on this machine (medians of 21, warm, `PRAGMA optimize` run), the age
-- sweep's candidate query -- ``WHERE status IN (terminal) AND started_at < ?
-- ORDER BY started_at ASC LIMIT 500``:
--     1,000 rows: 0.1328 ms without -> 0.0249 ms with   (SCAN + TEMP B-TREE -> SEARCH)
--    10,000 rows: 0.5712 ms without -> 0.0258 ms with
-- It costs +20,480 B at 1,000 rows and +311,296 B at 10,000 (+21%).
--
-- A SECOND index on ``(owner, started_at)`` was measured and REJECTED, so nobody
-- re-derives it. The owner listing (``WHERE owner = ? ORDER BY started_at DESC
-- LIMIT 50``) is already 0.0996 ms at 10,000 rows with only this index, against
-- 0.0984 ms with both — inside the noise, because this index alone removes the
-- temp B-tree the ORDER BY would otherwise need. It buys something in exactly one
-- shape, a skewed multi-tenant table (10 rows of 10,000 belonging to the owner
-- asking, and the oldest): 0.4240 ms -> 0.0405 ms. That is 0.38 ms, for +618,496 B
-- on a table retention already bounds, on a deployment that today has one owner.
-- If a real instance ever shows that skew, this measurement is the warrant.
CREATE INDEX IF NOT EXISTS idx_jobs_age ON jobs(started_at);
"""


# ── the production database, and the tripwire that keeps tests out of it ────────
#
# ``ai-svc/conftest.py`` repoints every writable path at a tmp directory for every
# test pytest collects, and that is the primary defence.  But a conftest protects
# only what pytest loads a conftest FOR.  On 2026-08-24 a reviewer ran a scratch
# pytest module from a directory outside this repository — its own rootdir, none
# of our conftests — and put 2 rows into ``uploads``, 2 into ``conversations`` and
# one into ``projects`` in the LIVE ``data/arx.sqlite3``.  Nothing in this codebase
# noticed; it was found afterwards by diffing row counts.
#
# So the store refuses from its own side.  The rule is deliberately narrow,
# because a guard that blocks the real server is far worse than the bug it
# prevents:
#
#     refuse  ⟺  the file being opened IS this repository's production database
#                AND this process carries a signal that says it is a test or an
#                in-process probe.
#
# Four signals, none of which a ``uvicorn app.main:app`` worker sets:
#
#   PLATFORM_TESTING                           set by ai-svc/conftest.py at import, and
#                                         inherited by subprocesses a test spawns
#   PYTEST_CURRENT_TEST                   pytest, during setup/call/teardown
#   "pytest" in sys.modules               pytest, incl. collection and import time
#   "starlette.testclient" in sys.modules  a TestClient driving the app in-process
#
# The negative direction — a process with none of them may open the production
# file — is asserted in a SUBPROCESS with the environment scrubbed, in
# ``tests/test_production_db_guard.py``; inside pytest ``sys.modules`` cannot be
# unpolluted, so testing it in-process would prove nothing.
#
# ``PLATFORM_ALLOW_PRODUCTION_DB=1`` overrides the refusal, for a maintenance script
# that genuinely means the live file.  It has to be typed out loud.
#
# CORRECTED.  The note that stood here said this refusal is deliberately NOT
# copied into ``phpp_graph_store``, because ``tests/test_phpp_graph_levers.py``'s
# module-scoped ``reference_session`` "reads the compiled reference graph out of
# the production store ON PURPOSE" and refusing there "would turn 5 real
# assertions into skips".  Measured, and false on every clause:
#
#   * ``reference_session`` reads nothing out of the production store.  It calls
#     ``phpp_brain.get_session(PROJECT_WORKBOOK)`` and compiles the workbook —
#     the upload id it used to look up named one machine's database row, which is
#     why it was rewritten.  This note went on describing the fixture it had
#     before that rewrite.
#   * It is 4 tests, not 5: the module defines 7 and 4 of them take the fixture.
#   * A refusal in that store cannot produce a skip at all.  ``phpp_brain``'s
#     ``_load_from_store`` and ``_save_to_store`` swallow every failure into
#     ``return None`` / ``pass`` — the store is documented there as an optional
#     cold cache — so a refusal degrades to a recompile.  Measured with the store
#     redirected away from production: ``pytest -q
#     tests/test_phpp_graph_levers.py`` -> ``7 passed, 3 warnings in 145.13s``,
#     0 skipped.
#
# What the un-refusing store actually bought was a leak, and this guard's own
# success is the evidence for it.  This worktree's ``data/arx.sqlite3`` held
# ``phpp_imports`` (1 row) and ``phpp_named_ranges`` (2,212 rows) and no
# ``conversations``, no ``messages``, no ``uploads``: every store that calls
# ``guard_production_db`` was refused, and the one store that calls nothing wrote
# — those 2,212 rows plus 31 MB of gzip graph artifacts under
# ``data/phpp_graphs/`` and ``ai-svc/data/graph_cache/``.
#
# It is closed by fixture SCOPE rather than by a second guard.  The ordering the
# old note treated as a feature is the defect itself: a function-scoped autouse
# fixture is set up AFTER a module-scoped one, so ``conftest._isolate_state`` had
# not applied yet at the moment the writing happened.
# ``conftest._isolate_graph_artifacts`` is session-scoped and therefore has, and
# ``tests/test_isolation_order.py`` pins that ordering by measurement rather than
# by assertion in prose — which is precisely what this note was.
#
# Whether ``phpp_graph_store`` should ALSO refuse from its own side is a real
# question, and it is left open here rather than answered: that is a change to
# that module, which this change does not own.  The same false claim is still
# quoted at ``app/phpp_graph_store.py:124``, ``app/sqlite_store.py:73``,
# ``app/telemetry.py:35`` and ``CLAUDE.md``.

#: The database the deployed server uses.  Derived from the same expression
#: ``settings.DB_PATH`` defaults to, so it cannot drift away from it.
PRODUCTION_DB_PATH = os.path.realpath(str(REPO_DIR / "data" / "arx.sqlite3"))


#: How the interpreter was started when there is no script to name. ``python -c``
#: reports ``-c``, ``python -`` (stdin) reports ``-``, and an interactive REPL
#: reports ``''``. A server never does: uvicorn, ``python -m uvicorn`` and
#: ``python script.py`` all put a real path in ``sys.argv[0]``.
_HANDRUN_ARGV0 = frozenset({"-c", "-", ""})


def production_db_probe_signal() -> Optional[str]:
    """Name the signal saying this process is a test or a probe, or ``None``."""
    if os.environ.get("PLATFORM_TESTING"):
        return "PLATFORM_TESTING is set"
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return "PYTEST_CURRENT_TEST is set (a test is running)"
    if "pytest" in sys.modules:
        return "pytest is imported (running under pytest)"
    if "starlette.testclient" in sys.modules:
        return "starlette.testclient is imported (a TestClient probe)"
    # THE CASE THAT ACTUALLY HAPPENED, and it took seven empty tables in the live
    # database to notice. Every store calls this guard — measured, twenty of them
    # directly and ``telemetry`` at its ``_db_path`` chokepoint — so nothing was
    # bypassing anything. The guard was *asked* and correctly said nothing,
    # because a hand-run ``python -c`` carries none of the four signals above and
    # is indistinguishable from a server.
    #
    # CLAUDE.md already warned about it — *neither protects a plain `python
    # script.py`* — and a warning that relies on somebody remembering is the kind
    # this repository keeps converting into a check. ``sys.argv[0]`` is the
    # difference: a one-liner has no script to name and a server always does.
    #
    # Safe for CI, measured rather than assumed: `.github/workflows/ci.yml` runs
    # ``python -c "from app import brain, toolkit, main, ..."`` as a smoke import,
    # and a spy on ``sqlite3.connect`` across that whole chain opens **zero**
    # connections — the one import-time write this module used to do is the
    # comment further down.
    if (sys.argv[0] if sys.argv else "") in _HANDRUN_ARGV0:
        return (f"sys.argv[0] is {(sys.argv[0] if sys.argv else '')!r} — a hand-run "
                "interpreter (python -c, a pipe, or a REPL), not a server")
    return None


def guard_production_db(db_path: str) -> None:
    """Raise unless this process has any business opening ``db_path``.

    A no-op for every path that is not the production database, and a no-op for
    the production database in a process that shows no sign of being a test.
    """
    if os.environ.get("PLATFORM_ALLOW_PRODUCTION_DB") in ("1", "true", "yes"):
        return
    resolved = os.path.realpath(db_path)
    if resolved != PRODUCTION_DB_PATH:
        return
    why = production_db_probe_signal()
    if why is None:
        return
    msg = (
        "REFUSING to open the production database from a test or probe process.\n"
        f"  database : {resolved}\n"
        f"  signal   : {why}\n"
        "This process was about to write into the live Platform database — the same file\n"
        "the server on :8011 serves from. Point it somewhere else BEFORE importing\n"
        "any app.* module:\n"
        "    export PLATFORM_DB_PATH=\"$(mktemp -d)/arx.sqlite3\"\n"
        "(a test under ai-svc/ needs nothing: conftest.py does it per test). If you\n"
        "really do mean the live database, set PLATFORM_ALLOW_PRODUCTION_DB=1."
    )
    # Logged as well as raised: several callers in this module swallow exceptions
    # and only log, so a bare raise could still end up silent.
    log.error("%s", msg)
    raise RuntimeError(msg)


def _connect() -> sqlite3.Connection:
    global _conn, _message_cols
    if _conn is not None:
        return _conn
    guard_production_db(settings.DB_PATH)   # before the mkdir, before the connect
    _message_cols = None      # a new file: whatever we knew about the old one is void
    # The pragmas are stated, not defaulted — see app/sqlite_store.py. The guard
    # above stays here: it has to run before the mkdir this call performs.
    conn = sqlite_store.connect(
        settings.DB_PATH,
        check_same_thread=False,
        busy_timeout_ms=10000,   # fail fast on lock, never hang
        journal_mode="WAL",
        foreign_keys=True,
    )
    conn.executescript(_SCHEMA)  # ensure schema on first connect (idempotent)
    conn.commit()
    _conn = conn
    return conn


# ``_migrate_checkpoints_fk`` stood here and was deleted on 2026-08-27 with the
# rest of AG2-T7. It rebuilt ``agent_checkpoints`` to add ON DELETE CASCADE to a
# table nothing ever inserted into — a table copy, a DROP and a RENAME, on every
# startup that met a legacy database, to fix cascade behaviour for rows that do
# not exist. Its ``except Exception: pass`` said "deletion will fail gracefully",
# which is true and is the whole point: the deletion had nothing to delete.


def _migrate_usage_columns() -> None:
    """Split the overloaded ``tokens`` column without destroying what it holds.

    ``messages.tokens`` is declared INTEGER and, since the agent loop started
    recording per-turn telemetry, has been storing a JSON blob instead. Measured
    on the live database: 359 integer rows and 224 JSON rows in the same column.
    SQLite's dynamic typing let that pass, and ``SUM(tokens)`` silently skips
    every JSON row — so the per-conversation totals have been counting 359 of 583
    turns.

    The blob is NOT junk to be cleaned up. It is the only production record of the
    platform's own honesty promises: 16 turns with
    ``citation_value_mismatches > 0`` and 5 with ``unresolved_citations > 0``,
    plus tool_failures, refused_calls, unaffordable_calls, deadline_hit and
    burned_rounds. "Fix the column" by coercing it to an integer and that evidence
    is gone. So it moves to a column that can hold it, and the numeric total gets
    its own.
    """
    # NOTE: no ``with _lock`` here. ``init_db`` already holds it, and _lock is a
    # plain threading.Lock — re-acquiring it deadlocked the whole test suite on
    # import. The sibling migration below has the same contract.
    try:
        if True:
            conn = _connect()
            cols = {r[1] for r in conn.execute("PRAGMA table_info(messages)")}
            if "usage_json" not in cols:
                conn.execute("ALTER TABLE messages ADD COLUMN usage_json TEXT")
            if "total_tokens" not in cols:
                conn.execute("ALTER TABLE messages ADD COLUMN total_tokens INTEGER")
            # Backfill once. A JSON row's total is prompt+completion — there is no
            # `total_tokens` key in the recorded shape, so it is derived, not read.
            conn.execute("""
                UPDATE messages
                   SET usage_json = tokens
                 WHERE usage_json IS NULL
                   AND tokens IS NOT NULL
                   AND substr(ltrim(CAST(tokens AS TEXT)), 1, 1) = '{'
            """)
            conn.execute("""
                UPDATE messages
                   SET total_tokens = COALESCE(
                         CAST(json_extract(usage_json, '$.prompt')     AS INTEGER), 0) +
                       COALESCE(
                         CAST(json_extract(usage_json, '$.completion') AS INTEGER), 0)
                 WHERE total_tokens IS NULL AND usage_json IS NOT NULL
            """)
            conn.execute("""
                UPDATE messages
                   SET total_tokens = CAST(tokens AS INTEGER)
                 WHERE total_tokens IS NULL
                   AND tokens IS NOT NULL
                   AND substr(ltrim(CAST(tokens AS TEXT)), 1, 1) <> '{'
            """)
            conn.commit()
    except Exception as exc:  # noqa: BLE001 — a failed migration must not block startup
        # A backfill that does not run costs history, not a turn: the columns it
        # fills are read by /ops/turns, and `append` writes them itself from now on.
        # Its sibling below is the one that can take a write down with it.
        log.warning("usage-column migration skipped: %s", exc)


def _migrate_turn_record_columns() -> None:
    """Add the columns a turn record needs on a database created before them.

    ``messages.ledger_json`` holds the refs the answer was allowed to cite (the
    ``done`` event's ledger), ``messages.header_json`` the header the turn was
    composed with (Wave 0), ``conversations.carry_json`` the honest-cut carry
    (pending plan, dead ends) that lived only in ``brain._CARRY`` — a process
    cache — until test 7. All three are plain ``ALTER TABLE ... ADD COLUMN`` so a
    fresh database (which gets them from ``_SCHEMA``) and a legacy one end up
    identical. No backfill: there is nothing to backfill from, the data was
    never written anywhere.

    Note what this migration does NOT do, deliberately: it adds the ``header_json``
    COLUMN and never a value. ``append`` writes the value in the same INSERT as the
    row, for the reason recorded twice in this file and in CLAUDE.md — ``usage_json``
    was once filled only by the startup migration, so ``/ops/turns`` was blind to
    every turn since the last restart and 3 of test 7's 4 turns were invisible until
    they were recovered from the legacy ``tokens`` column.

    Same lock contract as ``_migrate_usage_columns``: ``init_db`` holds ``_lock``.

    A failure here is logged at ERROR, not warning, and it says the cause. A2's
    reviewer found why it has to: ``append`` writes ``usage_json``/``total_tokens``/
    ``ledger_json`` unconditionally now, so a migration that quietly gave up left
    the very next INSERT raising ``no such column`` and ``POST /ask`` returning
    500 — a whole turn lost to a schema hiccup, explained by one WARNING nobody
    reads. The other half of the fix is ``_message_columns``: ``append`` writes
    what the table has and says so once, instead of failing.
    """
    global _message_cols
    try:
        conn = _connect()
        msg_cols = {r[1] for r in conn.execute("PRAGMA table_info(messages)")}
        if "ledger_json" not in msg_cols:
            conn.execute("ALTER TABLE messages ADD COLUMN ledger_json TEXT")
        if "header_json" not in msg_cols:
            conn.execute("ALTER TABLE messages ADD COLUMN header_json TEXT")
        if "publication_json" not in msg_cols:
            conn.execute("ALTER TABLE messages ADD COLUMN publication_json TEXT")
        conv_cols = {r[1] for r in conn.execute("PRAGMA table_info(conversations)")}
        if "carry_json" not in conv_cols:
            conn.execute("ALTER TABLE conversations ADD COLUMN carry_json TEXT")
        conn.commit()
    except Exception as exc:  # noqa: BLE001 — a failed migration must not block startup
        log.error("turn-record column migration FAILED (%s: %s) — the turn record "
                  "degrades to what this database can hold; /ops/turns and the "
                  "durable carry will be incomplete until it is fixed",
                  type(exc).__name__, exc)
    finally:
        # Re-probe either way: the columns are whatever the table now has, not
        # whatever the migration intended.
        _message_cols = None


def _migrate_owner_columns() -> None:
    """Give every conversation an owner, and every upload a row that names one.

    Until 2026-08-23 there was no user anywhere in this schema: with the platform
    behind a proxy that authenticates the whole Workspace domain, ten people
    shared one conversation list and one pool of uploaded workbooks — everyone
    saw everyone's projects. The owner is not a permission system; it is the
    answer to "whose is this", which is the question the data could not answer.

    Existing rows are backfilled to ``settings.DEFAULT_OWNER`` rather than left
    blank: they were all created by the one person who has been using this, so
    attributing them to the single-owner identity is the truth, and an empty
    owner would make them invisible the moment filtering switches on.

    Same lock contract as the other migrations: ``init_db`` holds ``_lock``.
    """
    try:
        conn = _connect()
        cols = {r[1] for r in conn.execute("PRAGMA table_info(conversations)")}
        if "owner" not in cols:
            conn.execute("ALTER TABLE conversations ADD COLUMN owner TEXT NOT NULL DEFAULT ''")
        default_owner = str(getattr(settings, "DEFAULT_OWNER", "local") or "local").strip().lower()
        conn.execute("UPDATE conversations SET owner = ? WHERE owner IS NULL OR owner = ''",
                     (default_owner,))
        # The uploads table is created by _SCHEMA on a fresh database; on a legacy
        # one it may be absent, and CREATE TABLE IF NOT EXISTS is the whole
        # migration. Files already on disk are registered lazily by
        # `register_upload` the first time they are touched.
        conn.execute("""CREATE TABLE IF NOT EXISTS uploads (
            file_id     TEXT PRIMARY KEY,
            owner       TEXT NOT NULL DEFAULT '',
            filename    TEXT NOT NULL DEFAULT '',
            created_at  REAL NOT NULL
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_uploads_owner ON uploads(owner)")
        conn.commit()
    except Exception as exc:  # noqa: BLE001 — a failed migration must not block startup
        log.error("owner column migration FAILED (%s: %s) — conversations and "
                  "uploads cannot be scoped to a user until it is fixed; treat "
                  "this instance as single-tenant", type(exc).__name__, exc)


def _migrate_project_columns() -> None:
    """Give a conversation a project, and an upload the sha that finds one.

    A workbook used to be attached to a *turn*, so a second thread about the same
    building meant a second upload: 26 rows in ``uploads`` for one workbook and 20
    for another, on this machine, describing two buildings. ``conversations.project_id``
    is what a thread joins; ``uploads.content_sha`` is what makes the join possible
    at all, because the sha is already the key ``phpp_brain._content_key`` and
    ``phpp_graph_store`` compile under — so "have I seen this file before" is a
    lookup, not a guess.

    Both are nullable/defaulted: a conversation with no workbook is a first-class
    mode, and NULL is exactly what it means. No backfill for ``content_sha`` — the
    bytes of an upload are on disk, not here, and inventing a sha from a filename
    would be a false identity, which is the one thing a dedup key must never be.

    Same lock contract as its siblings: ``init_db`` holds ``_lock``. Failure is an
    ERROR, not a warning, because ``phpp_projects`` writes both columns and a
    silent skip turns every attach into a 500 nobody can explain.
    """
    try:
        conn = _connect()
        conv_cols = {r[1] for r in conn.execute("PRAGMA table_info(conversations)")}
        if "project_id" not in conv_cols:
            conn.execute("ALTER TABLE conversations ADD COLUMN project_id TEXT")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_conversations_project "
                     "ON conversations(project_id)")
        # `uploads` is created by _SCHEMA on connect and by _migrate_owner_columns
        # on a legacy database, so it exists by the time we get here.
        up_cols = {r[1] for r in conn.execute("PRAGMA table_info(uploads)")}
        if up_cols and "content_sha" not in up_cols:
            conn.execute("ALTER TABLE uploads ADD COLUMN content_sha TEXT NOT NULL DEFAULT ''")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_uploads_sha ON uploads(content_sha)")
        # HERE AND NOT IN `_SCHEMA`, for the reason the schema's own note gives:
        # `_connect` runs that script on every fresh connection, and a CREATE
        # INDEX naming a column only the migration adds raises `no such column`
        # and takes the whole connection down. `owner` is added by
        # `_migrate_owner_columns`, which runs before this.
        #
        # `(owner, updated_at DESC)` because that is the sidebar's query, in that
        # order: `search_conversations` scopes by owner and then orders by
        # `updated_at DESC`, so an index on owner alone still leaves a sort.
        conn.execute("CREATE INDEX IF NOT EXISTS idx_conversations_owner_updated "
                     "ON conversations(owner, updated_at DESC)")
        # The other half of the page: `_conversation_costs` fetches every
        # message for a page of ids in one `IN (...)`. `idx_messages_conv` is
        # `(conversation_id, id)`, which already serves it — named here so the
        # next reader does not add a second one.
        conn.commit()
    except Exception as exc:  # noqa: BLE001 — a failed migration must not block startup
        log.error("project column migration FAILED (%s: %s) — conversations cannot "
                  "join a project and a re-uploaded workbook will not be recognised "
                  "until it is fixed", type(exc).__name__, exc)


def _migrate_upload_storage_columns() -> None:
    """Give an upload its size, and the store a deletion queue.

    ``size_bytes`` is not decoration: it is the cheap half of blob verification
    (compare the size before re-hashing 9.63 MiB) and it is what lets
    ``GET /files`` answer "how much am I holding" without stat-ing the disk.
    It defaults to 0, which means "we never recorded it" — deliberately distinct
    from a genuinely empty file, which cannot be uploaded (the routes reject a
    zero-length body upstream) — and the migration script fills it in from disk.

    ``blob_gc`` is created here as well as in ``_SCHEMA`` because a legacy
    database never runs the script; CREATE TABLE IF NOT EXISTS is the whole
    migration.

    Same lock contract as its siblings: ``init_db`` holds ``_lock``.  Failure is
    an ERROR and not a raise, because a store that cannot record a size is still
    a store that can record an owner, and the owner is what stops a cross-tenant
    read.
    """
    try:
        conn = _connect()
        up_cols = {r[1] for r in conn.execute("PRAGMA table_info(uploads)")}
        if up_cols and "size_bytes" not in up_cols:
            conn.execute("ALTER TABLE uploads ADD COLUMN size_bytes INTEGER NOT NULL DEFAULT 0")
        conn.execute("""CREATE TABLE IF NOT EXISTS blob_gc (
            content_sha TEXT PRIMARY KEY,
            queued_at   REAL NOT NULL
        )""")
        conn.commit()
    except Exception as exc:  # noqa: BLE001 — a failed migration must not block startup
        log.error("upload storage migration FAILED (%s: %s) — uploads keep working, "
                  "but sizes are not recorded and a deleted blob will leak rather "
                  "than be swept", type(exc).__name__, exc)


def _migrate_plan_columns() -> None:
    """Give a conversation somewhere to keep a plan that survives the next turn.

    ``plan_json`` and ``plan_mode_json`` are in ``_SCHEMA``, so a fresh database
    already has them; this is the ALTER for one that does not, and the two paths
    end identical. Note what is NOT here: ``jobs`` needs no migration at all.
    ``_connect`` runs the whole of ``_SCHEMA`` on every fresh connection and
    ``CREATE TABLE IF NOT EXISTS jobs`` therefore reaches a legacy database too —
    the thing a script cannot do is ADD A COLUMN to a table that already exists,
    which is exactly and only what these two are.

    No backfill, because there is nothing to backfill from: before Wave 4 a plan
    lived in ``brain``'s process memory, or — worse, and the reason these are
    columns — nowhere, because folding it into ``carry_json`` would have had
    ``brain._persist_carry``'s wholesale replace destroy it on the next turn.

    Same lock contract as its siblings: ``init_db`` holds ``_lock``. Failure is a
    WARNING and not an ERROR, unlike ``_migrate_turn_record_columns`` next door,
    and the difference is deliberate: ``append`` names its columns in an
    unconditional INSERT, so a skipped migration there costs the TURN. Nothing
    writes these two unconditionally — ``set_plan`` fails open exactly like
    ``set_carry`` — so a skipped migration here costs the plan and not the answer.
    """
    try:
        conn = _connect()
        cols = {r[1] for r in conn.execute("PRAGMA table_info(conversations)")}
        if "plan_json" not in cols:
            conn.execute("ALTER TABLE conversations ADD COLUMN plan_json TEXT")
        if "plan_mode_json" not in cols:
            conn.execute("ALTER TABLE conversations ADD COLUMN plan_mode_json TEXT")
        conn.commit()
    except Exception as exc:  # noqa: BLE001 — a failed migration must not block startup
        log.warning("plan column migration skipped (%s: %s) — a plan will not "
                "survive the turn that made it until this is fixed; the turn "
                "itself is unaffected", type(exc).__name__, exc)


def _migrate_job_columns() -> None:
    """Add the durable-job heartbeat and cancellation columns to old stores.

    Jobs were originally a five-column state register.  A long-running request
    needs a last-known progress snapshot and a cancellation intent that survives
    the HTTP connection, so the worker can observe it between tool/model steps.
    The migration is additive and idempotent; existing rows remain valid and are
    treated as having no progress and no cancellation request.
    """
    try:
        conn = _connect()
        cols = {r[1] for r in conn.execute("PRAGMA table_info(jobs)")}
        if "updated_at" not in cols:
            conn.execute("ALTER TABLE jobs ADD COLUMN updated_at REAL")
        if "progress_json" not in cols:
            conn.execute("ALTER TABLE jobs ADD COLUMN progress_json TEXT")
        if "cancel_requested" not in cols:
            conn.execute("ALTER TABLE jobs ADD COLUMN cancel_requested INTEGER NOT NULL DEFAULT 0")
        conn.execute("UPDATE jobs SET updated_at = COALESCE(updated_at, started_at)")
        conn.commit()
    except Exception as exc:  # noqa: BLE001 — an old job store must not block boot
        log.warning("job durability columns migration skipped (%s: %s)",
                    type(exc).__name__, exc)


def init_db() -> None:
    """Ensure the store exists. Idempotent; called at startup (schema also self-heals on connect)."""
    with _lock:
        _connect()
        _migrate_usage_columns()
        _migrate_turn_record_columns()
        _migrate_owner_columns()
        _migrate_project_columns()
        _migrate_upload_storage_columns()
        _migrate_plan_columns()
        _migrate_job_columns()
    # Job retention, OUTSIDE the lock — ``_lock`` is a plain ``threading.Lock``
    # and ``prune_jobs`` takes it, so calling this one line higher deadlocks the
    # process at startup.
    #
    # It is called HERE, from a function ``main.py`` already runs at boot, rather
    # than being left as a handoff note naming a line in a file this unit may not
    # write. This table is the fourth of its shape in this schema and the note is
    # how the other three came to need one late: ``turn_events`` shipped with six
    # writers and nothing that deletes, and its own retention still ends in a
    # HANDOFF block asking someone to add the startup call. A sweep nobody calls
    # is not retention. ``prune_jobs`` never raises and is bounded per sweep, so
    # the worst this can do to a boot is spend its budget once.
    prune_jobs()


def _row_to_conversation(r: sqlite3.Row) -> dict:
    return {
        "id": r["id"],
        "title": r["title"],
        "created_at": r["created_at"],
        "updated_at": r["updated_at"],
        "design_context": json.loads(r["design_context"]) if r["design_context"] else {},
        "owner": _col(r, "owner") or "",
        # NULL = a loose conversation, no workbook. That is a supported first-class
        # mode, not a missing value, so it stays None rather than becoming "".
        "project_id": _col(r, "project_id"),
    }


def _parse_tokens(val) -> dict | int:
    """Parse a stored tokens value: JSON string → dict, raw int → int, else 0."""
    if isinstance(val, str) and val.strip():
        try:
            return json.loads(val)
        except (json.JSONDecodeError, TypeError):
            try:
                return int(val)
            except (ValueError, TypeError):
                return 0
    if isinstance(val, (int, float)):
        return int(val)
    return 0


def _col(r: sqlite3.Row, name: str):
    """A column's value, or None when this row predates the column.

    ``messages`` is read with ``SELECT *``, so a row from a database that never
    ran the migration simply lacks the key; ``r[name]`` would raise IndexError.
    """
    return r[name] if name in r.keys() else None


def _parse_json(val, default):
    """A stored JSON column → its value, or ``default`` when NULL or unparseable."""
    if not isinstance(val, str) or not val.strip():
        return default
    try:
        parsed = json.loads(val)
    except (json.JSONDecodeError, TypeError):
        return default
    return parsed if isinstance(parsed, type(default)) else default


def _row_to_message(r: sqlite3.Row) -> dict:
    tokens = _parse_tokens(r["tokens"])
    # Extract cost_usd from stored tokens if present, otherwise compute it.
    cost_usd = 0.0
    if isinstance(tokens, dict):
        cost_usd = tokens.get("cost_usd", 0.0)
        if not cost_usd:
            try:
                # PER MODEL. This read used to hard-code "deepseek-v4-pro" as the
                # fallback, and since no stored record ever carried a `model` the
                # fallback was the only path — so a turn whose research rounds ran on
                # flash was priced entirely at pro. `cost_for_usage` prefers the
                # `by_model` split and keeps that same fallback for older records.
                from .cost import cost_for_usage as _cost_for_usage
                cost_usd = _cost_for_usage(tokens)
            except ImportError:
                pass
    message = {
        "id": r["id"],
        "role": r["role"],
        "content": r["content"] or "",
        "tool_calls": json.loads(r["tool_calls"]) if r["tool_calls"] else [],
        "reasoning": r["reasoning"] or "",
        "tokens": tokens,
        "cost_usd": cost_usd,
        "created_at": r["created_at"],
        # The turn record, readable per message so a replayed thread can open the
        # refs its answer cites and so a mismatch count can be traced to its turn.
        "usage": _parse_json(_col(r, "usage_json"), {}),
        "ledger": _parse_json(_col(r, "ledger_json"), []),
        # The header the turn was composed with. ``{}`` for every message written
        # before Wave 0 and for every one whose caller passes nothing — the column
        # is nullable and no migration invents a value for it.
        "header": _parse_json(_col(r, "header_json"), {}),
    }
    stored = _col(r, "publication_json")
    if stored is not None:
        from .material_claims import validate_stored_publication
        publication = validate_stored_publication(
            _parse_json(stored, {}), message["content"], message["ledger"])
        if publication is None:
            # A damaged new record is NOT an old unverified answer. Withhold its
            # body too, otherwise replay would launder corrupted material prose.
            message["content"] = (
                "This saved answer could not be validated. Please run the question again.")
            message["publication_error"] = "invalid_stored_publication"
        else:
            message["publication"] = publication
    # AFTER the publication block, never before it. A BODYE-constant limit ref saved
    # between 9569135 and #197 lacks `limit_source`/`limit_exactness`, and
    # `normalise_stored_ref` restores them for every reader of this message. But
    # `validate_stored_publication` rebuilds each stored claim from the ledger it
    # is handed and requires equality, and `material_claims._snapshot` hashes every
    # field of the row: a normalised row builds a `limit` descriptor with another
    # snapshot hash, so validating against it would fail a sound record and
    # withhold the saved answer as "could not be validated". The publication is
    # checked against the RAW stored ledger — what it was built from. Serving the
    # normalised ledger beside it is safe: the web checks a claim's ref only by
    # `ledger.has(ref_id)`, never by recomputing its snapshot hash, and the id is
    # unchanged. Nothing is written back.
    message["ledger"] = [normalise_stored_ref(ref) for ref in message["ledger"]]
    return message


def create(title: str = "New conversation", design_context: Optional[dict] = None,
           owner: Optional[str] = None, project_id: Optional[str] = None) -> dict:
    cid = uuid.uuid4().hex[:12]
    now = _now()
    who = str(owner if owner is not None else getattr(settings, "DEFAULT_OWNER", "local") or "local")
    who = who.strip().lower()
    cols = ["id", "title", "created_at", "updated_at", "design_context", "owner"]
    vals = [cid, title[:200] or "New conversation", now, now,
            json.dumps(design_context or {}, ensure_ascii=False), who]
    if project_id is not None:
        # Named only when there is one, so a thread with no workbook — still a
        # first-class mode — inserts exactly the row it always did.
        cols.append("project_id")
        vals.append(str(project_id))
    with _lock:
        conn = _connect()
        conn.execute(
            f"INSERT INTO conversations({', '.join(cols)}) "
            f"VALUES ({', '.join('?' * len(cols))})", vals,
        )
        conn.commit()
    return {"id": cid, "title": title, "created_at": now, "updated_at": now,
            "design_context": design_context or {}, "owner": who,
            "project_id": str(project_id) if project_id is not None else None}


def list_all(limit: int = 100) -> list[dict]:
    with _lock:
        conn = _connect()
        rows = conn.execute(
            """SELECT c.*, (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) AS message_count,
               (SELECT SUM(total_tokens) FROM messages m WHERE m.conversation_id = c.id AND total_tokens IS NOT NULL) AS total_tokens
               FROM conversations c ORDER BY c.updated_at DESC LIMIT ?""",
            (limit,),
        ).fetchall()
    out = [_row_to_conversation(r) for r in rows]
    costs = _conversation_costs([d["id"] for d in out])
    for d, r in zip(out, rows):
        d["message_count"] = r["message_count"]
        d["total_tokens"] = r["total_tokens"] or 0
        d["total_cost_usd"] = costs.get(d["id"], 0.0)
    return out


# ── LIKE is an operator language; the user's text is not ─────────────────────
#
# `search_conversations` binds the caller's words into a `LIKE` pattern. The
# pattern was always parameterised — there is no injection and no cross-owner
# leak — but the metacharacters *inside* the user's own text were still read as
# operators. Measured on a throwaway store of 7 titles, before this fix:
#
#   q='%'          -> all 7 threads       (one character returns everything)
#   q='_'          -> all 7 threads       (matches any single character)
#   q='snake_case' -> 'snake_case ...' AND 'snakeXcase ...'
#   q='100%'       -> '100% of the heating load' AND '1000 of the heating load'
#
# `100%` is an ordinary thing to type about a Passive House result, and what it
# did was a prefix match on `100`. Note the failure mode is corpus-dependent: it
# over-matches where a near-miss exists, and goes silent where none does.
#
# The cure is to escape, never to strip. The user typed `100%` and means it; a
# search that quietly deletes characters is a different lie from one that
# misreads them.
_LIKE_ESCAPE = "\\"


def _like_contains(text: str) -> str:
    """Build a LIKE pattern matching ``text`` **literally**, anywhere in a value.

    Only valid against SQL that declares ``ESCAPE '\\'`` — without that clause
    the escapes emitted here are themselves matched as literal backslashes.

    The backslash is doubled FIRST, and that order is load-bearing. SQLite's
    LIKE has no default escape character, so a backslash is literal today; the
    moment ``ESCAPE`` is declared, an escape character sitting before an
    ordinary character silently means *that ordinary character*. Measured on
    SQLite 3.45.1, with ``ESCAPE '\\'``: ``'ab' LIKE '%a\\b%'`` is 1, while
    ``'a\\b'`` against that same pattern is 0. Doubling is the whole of what
    keeps a user's backslash a backslash — and it has to happen before the other
    two replacements, or it would double the escapes they just introduced.

    Nothing else needs escaping: SQLite's LIKE knows only ``%`` and ``_``.
    Bracket sets are a SQL Server dialect — measured here, ``'aXc' LIKE
    '%a[XY]c%'`` is 0 and ``'a[XY]c'`` is 1, so brackets are literal already.
    """
    escaped = (
        str(text)
        .replace(_LIKE_ESCAPE, _LIKE_ESCAPE * 2)
        .replace("%", _LIKE_ESCAPE + "%")
        .replace("_", _LIKE_ESCAPE + "_")
    )
    return f"%{escaped}%"


def search_conversations(
    query: str = None,
    before: float = None,
    after: float = None,
    sort: str = "updated",
    limit: int = 50,
    owner: Optional[str] = None,
    project_id: Optional[str] = None,
) -> list[dict]:
    """Search/filter conversations with optional title query and date range.

    ``query`` is matched as a **literal substring** of the title, case-insensitively
    (SQLite's LIKE folds ASCII case). It is not a pattern language: ``%`` and ``_``
    in the caller's text mean a percent sign and an underscore. See
    ``_like_contains`` for why, and for what that cost before it was true.

    ``sort`` is one of ``"updated"`` (default), ``"created"``, ``"tokens"``,
    or ``"cost"``.  The ``"cost"`` sort is computed in Python (cost is not a
    stored column) and thus fetches all matching rows before sorting.

    ``project_id`` scopes to one project's threads, which is how a project lists
    what has been asked about its workbook. ``None`` does not filter — a loose
    conversation and a project's conversation are listed together, because the
    sidebar shows one list.
    """
    base_sql = (
        "SELECT c.*, "
        "(SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) AS message_count, "
        "(SELECT SUM(total_tokens) FROM messages m WHERE m.conversation_id = c.id AND total_tokens IS NOT NULL) AS total_tokens "
        "FROM conversations c WHERE 1=1"
    )
    params: list = []

    if owner is not None:
        base_sql += " AND c.owner = ?"
        params.append(str(owner or "").strip().lower())
    if project_id is not None:
        base_sql += " AND c.project_id = ?"
        params.append(str(project_id))
    if query:
        # `_like_contains` escapes with a backslash, so the clause MUST declare
        # it — the two are one unit and neither is correct alone.
        base_sql += " AND title LIKE ? ESCAPE '\\'"
        params.append(_like_contains(query))
    if before is not None:
        base_sql += " AND created_at < ?"
        params.append(before)
    if after is not None:
        base_sql += " AND created_at > ?"
        params.append(after)

    # For cost sort we must compute in Python (total_cost_usd is not a column).
    if sort == "cost":
        with _lock:
            conn = _connect()
            rows = conn.execute(base_sql + " ORDER BY c.updated_at DESC", params).fetchall()
        # UNLIMITED by construction: the sort key is not a column, so every
        # matching row has to be priced before any of them can be dropped. That
        # is why `_conversation_costs` chunks its `IN (...)` — this is the one
        # caller whose list is not bounded by a page size.
        results = [_row_to_conversation(r) for r in rows]
        costs = _conversation_costs([d["id"] for d in results])
        for d, r in zip(results, rows):
            d["message_count"] = r["message_count"]
            d["total_tokens"] = r["total_tokens"] or 0
            d["total_cost_usd"] = costs.get(d["id"], 0.0)
        results.sort(key=lambda x: x["total_cost_usd"], reverse=True)
        return results[:limit]

    # For all other sorts we can ORDER BY + LIMIT in SQL.
    order = {
        "updated": "c.updated_at DESC",
        "created": "c.created_at DESC",
        "tokens": "total_tokens DESC",
    }
    order_clause = order.get(sort, "c.updated_at DESC")
    with _lock:
        conn = _connect()
        rows = conn.execute(
            f"{base_sql} ORDER BY {order_clause} LIMIT ?", params + [limit]
        ).fetchall()
    out = [_row_to_conversation(r) for r in rows]
    costs = _conversation_costs([d["id"] for d in out])
    for d, r in zip(out, rows):
        d["message_count"] = r["message_count"]
        d["total_tokens"] = r["total_tokens"] or 0
        d["total_cost_usd"] = costs.get(d["id"], 0.0)
    return out


def _owner_clause(owner: Optional[str]) -> tuple[str, list]:
    """``(sql_fragment, params)`` scoping a query to ``owner``.

    ``owner=None`` means "do not scope" — the shape every internal caller and
    every pre-2026-08-23 test already relies on. A string scopes; the comparison
    is on the normalised (lower-cased, trimmed) spelling so one person is one
    owner however they typed their address.
    """
    if owner is None:
        return "", []
    return " AND owner = ?", [str(owner or "").strip().lower()]


def owner_of(cid: str) -> Optional[str]:
    """Who owns this conversation, or ``None`` if it does not exist."""
    with _lock:
        conn = _connect()
        r = conn.execute("SELECT owner FROM conversations WHERE id = ?", (cid,)).fetchone()
    return (r["owner"] if r else None)


# ── the upload registry ──────────────────────────────────────────────────────
# An uploaded workbook used to be a bare file on disk whose id was interpolated
# into a glob, so `file_id="*"` resolved to whichever file the filesystem listed
# first — someone else's (2026-08-23 audit, reproduced on 51 real uploads). The
# id is now validated as an id AND looked up here, so "does this file exist" and
# "is it yours" are one question with one answer.

def register_upload(file_id: str, owner: str, filename: str = "",
                    content_sha: str = "", size_bytes: int = 0) -> None:
    """Record an uploaded workbook's owner and, when known, its content sha.

    Idempotent; re-uploading keeps the first owner rather than silently
    transferring the file. ``content_sha`` is the sha256 of the bytes —
    ``phpp_brain._content_key``, the same key the compiled graph is stored under —
    and it is what lets a re-upload find the project it already belongs to instead
    of starting a 27th one. A blank sha is filled in later if it arrives; a sha
    that is already recorded is never overwritten, because that would re-point an
    upload at different bytes.
    """
    if not file_id:
        return
    fid = str(file_id)
    sha = str(content_sha or "").strip().lower()
    row = (fid, str(owner or "").strip().lower(), str(filename or "")[:400], _now())
    with _lock:
        conn = _connect()
        try:
            # Which INSERT is safe is a question about the table, so ask the table —
            # the same PRAGMA check `_migrate_project_columns` already uses. Catching
            # the error instead does NOT work, and the first version of this function
            # got it wrong: SQLite says "table uploads has no column named content_sha"
            # for an INSERT and only "no such column: content_sha" for an UPDATE
            # (measured 2026-08-24 on sqlite3 in this venv), so a matcher written for
            # the UPDATE text lets the INSERT error escape and the row is never
            # written at all. That is not a lost sha, it is a lost *owner*:
            # An unregistered upload used to be readable by anyone who knew its
            # id, twice over: main.py's upload path read `registered is None` as
            # "adopt this file for the caller" (gated since 2026-08-25 —
            # `identity.may_adopt_unregistered_upload`), and
            # `GET /files/{id}/download` then treated the same None as "keep
            # looking" and globbed the directory (closed the same day). Both are
            # shut; the row still matters, because a file nobody owns is a file
            # nobody can reach.
            # Reachable because `_migrate_project_columns` deliberately swallows a
            # failed migration so startup continues.
            up_cols = {r[1] for r in conn.execute("PRAGMA table_info(uploads)")}
            has_sha = "content_sha" in up_cols
            has_size = "size_bytes" in up_cols
            size = max(0, int(size_bytes or 0))
            if has_sha and has_size:
                conn.execute(
                    "INSERT OR IGNORE INTO uploads(file_id, owner, filename, created_at, "
                    "content_sha, size_bytes) VALUES (?,?,?,?,?,?)", row + (sha, size))
                if sha:
                    conn.execute(
                        "UPDATE uploads SET content_sha = ? WHERE file_id = ? "
                        "AND (content_sha IS NULL OR content_sha = '')", (sha, fid))
                if size:
                    # Same rule as the sha: fill in a blank, never re-point a row
                    # that already knows.  A changed size on a fixed file_id would
                    # mean the bytes changed under it, which is exactly the thing
                    # content addressing exists to make impossible.
                    conn.execute(
                        "UPDATE uploads SET size_bytes = ? WHERE file_id = ? "
                        "AND (size_bytes IS NULL OR size_bytes = 0)", (size, fid))
                if sha:
                    # These bytes are referenced again, so they are not garbage —
                    # whatever a pending sweep believed a moment ago.  Nested try:
                    # a legacy database with no ``blob_gc`` has nothing to clear,
                    # and that must not roll back the row that records the OWNER.
                    try:
                        conn.execute("DELETE FROM blob_gc WHERE content_sha = ?", (sha,))
                    except sqlite3.OperationalError:
                        pass
            elif has_sha:
                conn.execute(
                    "INSERT OR IGNORE INTO uploads(file_id, owner, filename, created_at, "
                    "content_sha) VALUES (?,?,?,?,?)", row + (sha,))
                if sha:
                    conn.execute(
                        "UPDATE uploads SET content_sha = ? WHERE file_id = ? "
                        "AND (content_sha IS NULL OR content_sha = '')", (sha, fid))
            else:
                # A database whose ``uploads`` predates the sha (init_db never ran
                # here, or its migration failed and said so). Registering the owner
                # is worth more than registering the sha: the owner is what stops a
                # cross-tenant read; the sha only costs us the project layer.
                log.error("uploads has no content_sha column — %s is registered "
                          "without it, so a re-upload will not be recognised; "
                          "run init_db on %s", fid, settings.DB_PATH)
                conn.execute(
                    "INSERT OR IGNORE INTO uploads(file_id, owner, filename, created_at) "
                    "VALUES (?,?,?,?)", row)
            conn.commit()
        except Exception as exc:  # noqa: BLE001 — an unregistered upload must not lose the upload
            conn.rollback()
            log.error("could not register upload %s (%s: %s) — it will be treated as "
                      "unowned until the uploads table is available",
                      file_id, type(exc).__name__, exc)


def upload_content_sha(file_id: str) -> Optional[str]:
    """The sha256 of an upload's bytes as recorded at upload time, or ``None``.

    ``None`` means "this upload predates the registry"; ``""`` means "registered,
    but we never hashed it" — a project cannot be resolved from either, and the
    two are kept apart so a caller can tell a legacy row from a failed hash.
    """
    if not file_id:
        return None
    with _lock:
        conn = _connect()
        try:
            r = conn.execute("SELECT content_sha FROM uploads WHERE file_id = ?",
                             (str(file_id),)).fetchone()
        except sqlite3.OperationalError:  # column or table absent on a legacy DB
            return None
    return r["content_sha"] if r else None


def upload_owner(file_id: str) -> Optional[str]:
    """The owner of an uploaded workbook, or ``None`` when no row names one.

    ``None`` is deliberately distinct from ``""``: it means "this file predates
    the registry", which the caller may choose to adopt (a laptop's own history)
    rather than treat as a stranger's.
    """
    if not file_id:
        return None
    with _lock:
        conn = _connect()
        try:
            r = conn.execute("SELECT owner FROM uploads WHERE file_id = ?",
                             (str(file_id),)).fetchone()
        except Exception:  # noqa: BLE001 — table missing on a legacy DB
            return None
    return r["owner"] if r else None


def upload_row(file_id: str) -> Optional[dict]:
    """The whole registry row for an upload, or ``None``.

    Callers that need two of ``owner`` / ``content_sha`` / ``filename`` /
    ``size_bytes`` should use this rather than two single-column reads, so the
    answers cannot come from two different moments.
    """
    if not file_id:
        return None
    with _lock:
        conn = _connect()
        try:
            r = conn.execute("SELECT * FROM uploads WHERE file_id = ?",
                             (str(file_id),)).fetchone()
        except Exception:  # noqa: BLE001 — table missing on a legacy DB
            return None
    if not r:
        return None
    d = dict(r)
    d.setdefault("content_sha", "")
    d.setdefault("size_bytes", 0)
    return d


def uploads_with_sha(sha: str) -> int:
    """How many uploads name these bytes.  THE reference count, and the only one.

    Not ``st_nlink``: the blob itself contributes a link, and every materialised
    ``{file_id}_{filename}`` contributes another, so the filesystem's count
    answers a different question than "may these bytes be deleted".
    """
    s = str(sha or "").strip().lower()
    if not s:
        return 0
    with _lock:
        conn = _connect()
        try:
            r = conn.execute("SELECT COUNT(*) AS n FROM uploads WHERE content_sha = ?",
                             (s,)).fetchone()
        except Exception:  # noqa: BLE001
            return 0
    return int(r["n"] if r else 0)


def delete_upload(file_id: str, owner: Optional[str] = None) -> Optional[dict]:
    """Remove one upload's registry row.  Returns what the caller must now do.

    ``None`` means "no such upload of yours" — which the route answers as 404,
    never 403, so an id that is not yours is indistinguishable from an id that
    does not exist.

    Otherwise ``{"file_id", "filename", "content_sha", "size_bytes",
    "remaining", "orphaned"}``.  ``orphaned`` is the dangerous bit and it is the
    whole reason this is one transaction rather than a delete followed by a
    count: **another file_id may point at the same bytes**, and on this machine
    that is not hypothetical — 34 uploads share one workbook's sha.  Deleting
    one of them must leave the other 33 readable.

    ``BEGIN IMMEDIATE`` explicitly, as the first statement: ``_connect`` leaves
    ``isolation_level`` at its default, so Python would otherwise open a
    DEFERRED transaction that acquires the write lock only at the DELETE — after
    the SELECT that decided whether the bytes were orphaned.  Flipping
    ``isolation_level`` globally would change every other write in this module,
    so the transaction is declared here and nowhere else.

    The blob is NOT unlinked here.  ``unlink`` cannot be rolled back, so it
    happens after COMMIT (see ``main.delete_file``), and the ``blob_gc`` row
    written inside the transaction is what makes a crash in between leak a blob
    instead of losing one.
    """
    fid = str(file_id or "")
    if not fid:
        return None
    with _lock:
        conn = _connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM uploads WHERE file_id = ?", (fid,)).fetchone()
            if row is None:
                conn.rollback()
                return None
            if owner is not None:
                want = str(owner or "").strip().lower()
                if str(row["owner"] or "").strip().lower() != want:
                    conn.rollback()
                    return None
            d = dict(row)
            sha = str(d.get("content_sha") or "").strip().lower()
            conn.execute("DELETE FROM uploads WHERE file_id = ?", (fid,))
            remaining = 0
            if sha:
                r = conn.execute("SELECT COUNT(*) AS n FROM uploads WHERE content_sha = ?",
                                 (sha,)).fetchone()
                remaining = int(r["n"] if r else 0)
                if remaining == 0:
                    conn.execute(
                        "INSERT OR IGNORE INTO blob_gc(content_sha, queued_at) VALUES (?,?)",
                        (sha, _now()))
            conn.commit()
        except Exception as exc:  # noqa: BLE001
            try:
                conn.rollback()
            except Exception:  # noqa: BLE001
                pass
            log.error("could not delete upload %s (%s: %s) — nothing was removed",
                      fid, type(exc).__name__, exc)
            return None
    return {
        "file_id": fid,
        "filename": d.get("filename") or "",
        "content_sha": sha,
        "size_bytes": int(d.get("size_bytes") or 0),
        "remaining": remaining,
        "orphaned": bool(sha) and remaining == 0,
    }


def gc_claim(sha: str) -> bool:
    """May these bytes be unlinked?  Re-checked under the write lock.

    Between ``delete_upload``'s COMMIT and the unlink, a concurrent ingest can
    store the same bytes again and insert a row for them — and it would then
    find its file gone.  SQLite admits one writer at a time, so taking
    ``BEGIN IMMEDIATE`` here makes ingest and collection mutually exclusive by
    construction; no new lock is introduced and none is needed.

    Returns ``True`` only when the queue still names ``sha`` AND no upload does.
    Either way the queue row is cleared: a resurrected blob is not garbage, and
    leaving it queued would mean re-asking the same settled question forever.
    """
    s = str(sha or "").strip().lower()
    if not s:
        return False
    with _lock:
        conn = _connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            r = conn.execute("SELECT COUNT(*) AS n FROM uploads WHERE content_sha = ?",
                             (s,)).fetchone()
            n = int(r["n"] if r else 0)
            conn.execute("DELETE FROM blob_gc WHERE content_sha = ?", (s,))
            conn.commit()
        except Exception as exc:  # noqa: BLE001
            try:
                conn.rollback()
            except Exception:  # noqa: BLE001
                pass
            log.error("could not claim blob %s for collection (%s: %s) — it stays",
                      s[:12], type(exc).__name__, exc)
            return False
    return n == 0


def gc_queue(sha: str) -> None:
    """Put a sha back on the queue after an unlink that did not happen.

    ``gc_claim`` clears the queue row before the caller acts, because the
    question it answers is settled either way.  When the unlink then fails, the
    bytes leak — and a leak nobody has recorded is the one kind this queue was
    built to prevent.
    """
    s = str(sha or "").strip().lower()
    if not s:
        return
    with _lock:
        conn = _connect()
        try:
            conn.execute("INSERT OR IGNORE INTO blob_gc(content_sha, queued_at) VALUES (?,?)",
                         (s, _now()))
            conn.commit()
        except Exception as exc:  # noqa: BLE001
            log.error("could not re-queue blob %s (%s: %s) — it leaks unrecorded",
                      s[:12], type(exc).__name__, exc)


def gc_pending(limit: int = 500) -> list[str]:
    """Blobs queued for deletion whose unlink has not been confirmed.

    Non-empty at startup means a process died between COMMIT and unlink.  That
    is the leak this queue exists to make findable.
    """
    with _lock:
        conn = _connect()
        try:
            rows = conn.execute(
                "SELECT content_sha FROM blob_gc ORDER BY queued_at LIMIT ?",
                (max(1, min(int(limit), 5000)),)).fetchall()
        except Exception:  # noqa: BLE001
            return []
    return [str(r["content_sha"]) for r in rows]


def uploads_for(owner: Optional[str], limit: int = 100) -> list[dict]:
    """This owner's uploaded workbooks, newest first."""
    clause, params = _owner_clause(owner)
    with _lock:
        conn = _connect()
        try:
            # SELECT * rather than a column list: a database whose ``content_sha``
            # migration has not run still lists its uploads instead of failing the
            # whole call over one missing column.
            rows = conn.execute(
                f"SELECT * FROM uploads WHERE 1=1{clause} ORDER BY created_at DESC LIMIT ?",
                params + [max(1, min(int(limit), 500))],
            ).fetchall()
        except Exception:  # noqa: BLE001
            return []
    out = []
    for r in rows:
        d = dict(r)
        d.setdefault("content_sha", "")
        d.setdefault("size_bytes", 0)
        out.append(d)
    return out


def get(cid: str, owner: Optional[str] = None) -> Optional[dict]:
    with _lock:
        conn = _connect()
        clause, params = _owner_clause(owner)
        r = conn.execute(f"SELECT * FROM conversations WHERE id = ?{clause}",
                         [cid] + params).fetchone()
    if not r:
        return None
    d = _row_to_conversation(r)
    with _lock:
        conn = _connect()
        stats = conn.execute(
            "SELECT COUNT(*) AS message_count, SUM(total_tokens) AS total_tokens FROM messages WHERE conversation_id = ? AND total_tokens IS NOT NULL",
            (cid,),
        ).fetchone()
    d["message_count"] = stats["message_count"] if stats else 0
    d["total_tokens"] = stats["total_tokens"] or 0 if stats else 0
    d["total_cost_usd"] = _conversation_cost(cid)
    return d


def messages(cid: str) -> list[dict]:
    with _lock:
        conn = _connect()
        rows = conn.execute(
            "SELECT * FROM messages WHERE conversation_id = ? ORDER BY id ASC", (cid,)
        ).fetchall()
    return [_row_to_message(r) for r in rows]


def _as_int(val) -> int:
    try:
        return int(val or 0)
    except (TypeError, ValueError):
        return 0


def _message_columns(conn: sqlite3.Connection) -> tuple[str, ...]:
    """Which turn-record columns this database actually has. Probed once per
    connection; a database that never ran ``init_db`` (or whose migration failed)
    simply has fewer, and ``append`` writes fewer rather than raising."""
    global _message_cols, _degraded_logged
    if _message_cols is None:
        try:
            present = {r[1] for r in conn.execute("PRAGMA table_info(messages)")}
        except sqlite3.Error:
            present = set()
        _message_cols = tuple(c for c in _TURN_RECORD_COLUMNS if c in present)
        missing = [c for c in _TURN_RECORD_COLUMNS if c not in present]
        if missing and not _degraded_logged:
            _degraded_logged = True
            log.error("messages is missing %s — turns are stored WITHOUT the turn "
                      "record (usage/ledger/header) rather than lost; run init_db on %s",
                      ", ".join(missing), settings.DB_PATH)
    return _message_cols


def append(cid: str, role: str, content: str = "", *,
           tool_calls: Optional[list] = None, reasoning: str = "", tokens = 0,
           ledger: Optional[list] = None, header: Optional[dict] = None,
           publication: Optional[dict] = None) -> int:
    """Append a message, writing the whole turn record in the same INSERT.

    ``tokens`` is either a number or the turn's usage dict (prompt/completion/
    cached plus the integrity counters — ``citation_value_mismatches``,
    ``unresolved_citations``, ``tool_failures``, ``refused_calls``, ``deadline_hit``).
    The legacy ``tokens`` column keeps receiving it as before (an int, or the JSON
    string) so nothing that reads it changes; ``usage_json`` and ``total_tokens``
    are written here too, rather than left for the startup migration, because
    that is what made ``GET /ops/turns`` blind to every turn since the last
    restart (test 7: 1268/1270/1272 NULL, 1266 filled by the reload before them).

    ``ledger`` is the ``done`` event's ref list — what the answer was allowed to
    cite. Stored as JSON in ``ledger_json`` when given; NULL otherwise.

    ``header`` (Wave 0) is the header this turn was composed with. It is written
    HERE, at append time, beside ``usage_json`` and ``ledger_json``, and never by a
    startup migration — that exact mistake is on record twice above. NULL when the
    caller passes nothing, which is a real distinction from ``{}``: "this turn
    recorded no header" rather than "this turn had an empty one".

    All four of those columns are written only if the table HAS them. A2's
    reviewer: ``_migrate_turn_record_columns`` swallowed every exception, so a
    database whose migration failed (or which never ran ``init_db``) met an INSERT
    naming columns that do not exist, raised ``no such column``, and took ``POST
    /ask`` down with it — losing the whole turn to save the telemetry about it.
    A turn is never lost to a schema hiccup: it degrades to the legacy shape, once,
    loudly.
    """
    if publication is not None:
        from .material_claims import validate_stored_publication
        if (role != "assistant" or
                validate_stored_publication(publication, content, ledger or []) is None):
            raise ValueError("invalid publication record")
    now = _now()
    # Normalise: JSON dict → serialised string; numeric → int. A JSON *string*
    # is the legacy calling shape and is treated as the dict it encodes.
    usage: Optional[dict] = None
    if isinstance(tokens, str):
        token_val = tokens
        parsed = _parse_tokens(tokens)
        usage = parsed if isinstance(parsed, dict) else None
        total = _as_int(parsed) if usage is None else None
    elif isinstance(tokens, dict):
        token_val = json.dumps(tokens, ensure_ascii=False)
        usage = tokens
        total = None
    else:
        token_val = _as_int(tokens)
        total = token_val
    if usage is not None:
        # prompt+completion, the same derivation the migration uses — there is no
        # `total_tokens` key in the recorded shape, so it is derived, not read.
        total = _as_int(usage.get("prompt")) + _as_int(usage.get("completion"))
    usage_val = json.dumps(usage, ensure_ascii=False) if usage is not None else None
    ledger_val = (json.dumps(list(ledger), ensure_ascii=False, default=str)
                  if ledger is not None else None)
    header_val = (json.dumps(header, ensure_ascii=False, default=str)
                  if header is not None else None)
    extra = {"usage_json": usage_val, "total_tokens": total,
             "ledger_json": ledger_val, "header_json": header_val,
             "publication_json": (json.dumps(publication, ensure_ascii=False)
                                  if publication is not None else None)}
    base_cols = ["conversation_id", "role", "content", "tool_calls", "reasoning",
                 "tokens", "created_at"]
    base_vals = [cid, role, content,
                 json.dumps(tool_calls, ensure_ascii=False) if tool_calls else None,
                 reasoning or None, token_val, now]

    def _insert(conn: sqlite3.Connection) -> sqlite3.Cursor:
        cols = base_cols + list(_message_columns(conn))
        vals = base_vals + [extra[c] for c in _message_columns(conn)]
        return conn.execute(
            f"INSERT INTO messages({', '.join(cols)}) "
            f"VALUES ({', '.join('?' * len(cols))})", vals)

    global _message_cols
    with _lock:
        conn = _connect()
        try:
            try:
                cur = _insert(conn)
            except sqlite3.OperationalError as exc:
                if "no such column" not in str(exc).lower():
                    raise
                # The probe was stale (another process altered the table, or the
                # migration ran after we looked). Re-probe and write what fits —
                # a turn is worth more than its telemetry.
                conn.rollback()
                _message_cols = None
                log.error("messages rejected the turn record (%s) — re-probing and "
                          "storing the turn without it", exc)
                cur = _insert(conn)
            conn.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (now, cid))
            conn.commit()
            return int(cur.lastrowid)
        except Exception:
            # Never leave a dangling transaction on the shared connection — a failed
            # write (e.g. FK violation for a missing conversation) must not poison
            # subsequent writes on other modules' connections to the same DB.
            conn.rollback()
            raise


# ── the durable turn record: refs and carry that survive a restart ──────────────
#
# ``brain._CARRY`` used to be a process cache: the refs a conversation had
# established, its pending plan and its dead ends lived there and nowhere else, so
# a reload (uvicorn --reload fires on every edit under app/) forgot them and the
# next turn could not resolve a ref the user could still see on screen — test 7,
# 13:36, `carried_available: 0`. These are what it is now a write-through cache
# OVER: `conversation_refs` rebuilds the refs from the turn records, and
# `get_carry`/`set_carry` hold the plan and the dead ends, in a shape that is
# brain's and opaque here. `brain._merge_carry_from_db` is the reader.

CONVERSATION_REFS_CAP = 400


def conversation_refs(cid: str, cap: int = CONVERSATION_REFS_CAP) -> dict[str, dict]:
    """Every ref the conversation's answers were allowed to cite, by ``ref_id``.

    The union of ``ledger_json`` across the assistant messages in message order:
    a ref that reappears in a later turn replaces the earlier copy and moves to
    the end, so the dict is ordered oldest → newest and, when it exceeds ``cap``,
    it is the oldest that are dropped — the newest ``cap`` survive. 400 is the
    in-memory carry's own default (``settings.BRAIN_CARRY_MAX_REFS``), so a carry
    rebuilt from here is never larger than one that was never lost. Messages
    whose ``ledger_json`` is NULL (written before the column) contribute nothing.
    """
    with _lock:
        conn = _connect()
        try:
            rows = conn.execute(
                "SELECT * FROM messages "
                "WHERE conversation_id = ? AND role = 'assistant' AND ledger_json IS NOT NULL "
                "ORDER BY id ASC",
                (cid,),
            ).fetchall()
        except sqlite3.OperationalError:
            # A legacy database that never ran ``init_db``: the column is absent,
            # so nothing was ever recorded — an empty carry is the true answer.
            return {}
    refs: dict[str, dict] = {}
    for r in rows:
        ledger = _parse_json(r["ledger_json"], [])
        stored = _col(r, "publication_json")
        if stored is not None:
            from .material_claims import validate_stored_publication
            # Against the RAW ledger, for the reason `_row_to_message` gives:
            # the publication was built from it, and a normalised row would not
            # rebuild the same claim.
            if validate_stored_publication(_parse_json(stored, {}), r["content"] or "",
                                           ledger) is None:
                continue
        for ref in ledger:
            rid = (ref or {}).get("ref_id") if isinstance(ref, dict) else None
            if not rid:
                continue
            refs.pop(rid, None)        # re-inserted at the end: later wins, and ages last
            # Normalised on the way into the carry, under its STORED id: this is
            # the only durable source `brain._merge_carry_from_db` rebuilds from.
            # What changes is the typed row, so the carry notice prints its limit
            # provenance and a claim_id that selects the BODYE-constant descriptor —
            # a new answer citing a constant saved before #197 publishes it as one.
            refs[rid] = normalise_stored_ref(ref)
    while len(refs) > max(0, int(cap)):
        refs.pop(next(iter(refs)))
    return refs


def get_carry(cid: str) -> dict:
    """The conversation's persisted honest-cut carry, or ``{}``.

    Opaque here — ``{"pending": …, "dead_ends": […]}`` is the brain's shape, and
    this module only guarantees it comes back as it went in.
    """
    with _lock:
        conn = _connect()
        try:
            r = conn.execute("SELECT carry_json FROM conversations WHERE id = ?", (cid,)).fetchone()
        except sqlite3.OperationalError:
            return {}   # column absent (legacy database, ``init_db`` never ran): nothing stored
    if not r:
        return {}
    return _parse_json(r["carry_json"], {})


def set_carry(cid: str, carry: dict) -> bool:
    """Persist the carry for a conversation (whole-value replace). True iff the row exists.

    Deliberately does not bump ``updated_at``: the carry is written as a side
    effect of a turn, and ``append`` has already dated that turn.

    Fails OPEN, like ``get_carry``: on a database without the column or opened
    read-only this returns False instead of raising. The carry is a cache with a
    durable backing — losing the backing costs a citation next turn, and must
    never cost the turn being written.
    """
    with _lock:
        conn = _connect()
        try:
            cur = conn.execute(
                "UPDATE conversations SET carry_json = ? WHERE id = ?",
                (json.dumps(carry or {}, ensure_ascii=False, default=str), cid),
            )
            conn.commit()
        except sqlite3.OperationalError as exc:
            conn.rollback()
            log.warning("carry not persisted for %s: %s", cid, exc)
            return False
        return cur.rowcount > 0


# ── the plan, which is NOT the carry ────────────────────────────────────────────
#
# ``plan_json`` and ``plan_mode_json`` are their own columns because ``set_carry``
# above is a WHOLE-VALUE REPLACE and ``brain._persist_carry`` calls it with a dict
# it builds from scratch every time — ``{"pending", "dead_ends", "saved_at"}``.
# Fold a plan into the carry and the next turn's ``remember_pending`` erases it;
# that is not a race or a rare interleaving, it is every turn.
#
# Two columns rather than one, and the split is on lifetime. ``plan_json`` is the
# plan: what the turn intends to do. ``plan_mode_json`` is how the platform is to
# execute one — which survives a plan being finished, replaced or abandoned, and
# so must not be destroyed by a write that only means "new plan".
#
# The value is opaque here, exactly like the carry: this module guarantees only
# that it comes back as it went in. The brain owns the shape, and putting a schema
# on it here would be a second definition to drift.

#: The plan columns, by the name a caller passes. A closed set: the column name is
#: interpolated into the SQL below (a column cannot be a bound parameter), so it
#: may never come from a caller's string unchecked.
_PLAN_COLUMNS = ("plan_json", "plan_mode_json")


def _get_plan_column(cid: str, column: str) -> dict:
    if column not in _PLAN_COLUMNS:      # pragma: no cover — programmer error
        raise ValueError(f"not a plan column: {column!r}")
    with _lock:
        conn = _connect()
        try:
            r = conn.execute(
                f"SELECT {column} FROM conversations WHERE id = ?", (cid,)).fetchone()
        except sqlite3.OperationalError:
            return {}     # column absent (legacy database, ``init_db`` never ran)
    if not r:
        return {}
    return _parse_json(r[column], {})


def _set_plan_column(cid: str, column: str, value: Optional[dict]) -> bool:
    if column not in _PLAN_COLUMNS:      # pragma: no cover — programmer error
        raise ValueError(f"not a plan column: {column!r}")
    with _lock:
        conn = _connect()
        try:
            cur = conn.execute(
                f"UPDATE conversations SET {column} = ? WHERE id = ?",
                (json.dumps(value or {}, ensure_ascii=False, default=str), cid))
            conn.commit()
        except sqlite3.OperationalError as exc:
            conn.rollback()
            log.warning("%s not persisted for %s: %s", column, cid, exc)
            return False
        return cur.rowcount > 0


def get_plan(cid: str) -> dict:
    """The conversation's persisted plan, or ``{}``. Opaque — the brain's shape."""
    return _get_plan_column(cid, "plan_json")


def set_plan(cid: str, plan: Optional[dict]) -> bool:
    """Persist the plan (whole-value replace). True iff the row exists.

    Fails OPEN and does not bump ``updated_at``, for the same two reasons
    ``set_carry`` does not: the plan is written as a side effect of a turn that has
    already been dated, and a store that cannot hold it must cost the plan rather
    than the answer.

    Writes ``plan_json`` and nothing else — a new plan is not a statement about
    ``plan_mode_json``, which outlives it.
    """
    return _set_plan_column(cid, "plan_json", plan)


def get_plan_mode(cid: str) -> dict:
    """How this conversation executes a plan, or ``{}``. Opaque, as above."""
    return _get_plan_column(cid, "plan_mode_json")


def set_plan_mode(cid: str, mode: Optional[dict]) -> bool:
    """Persist the plan mode (whole-value replace). True iff the row exists."""
    return _set_plan_column(cid, "plan_mode_json", mode)


def rename(cid: str, title: str, owner: Optional[str] = None) -> bool:
    with _lock:
        conn = _connect()
        clause, params = _owner_clause(owner)
        cur = conn.execute(
            f"UPDATE conversations SET title = ?, updated_at = ? WHERE id = ?{clause}",
            [title[:200], _now(), cid] + params,
        )
        conn.commit()
        return cur.rowcount > 0


def get_design_context(cid: str) -> dict:
    """Return the stored design_context for a conversation, or {} if none exists."""
    with _lock:
        conn = _connect()
        r = conn.execute("SELECT design_context FROM conversations WHERE id = ?", (cid,)).fetchone()
    if not r:
        return {}
    return json.loads(r["design_context"]) if r["design_context"] else {}


def touch_context(cid: str, design_context: dict) -> None:
    with _lock:
        conn = _connect()
        conn.execute(
            "UPDATE conversations SET design_context = ?, updated_at = ? WHERE id = ?",
            (json.dumps(design_context or {}, ensure_ascii=False), _now(), cid),
        )
        conn.commit()


def update_last_user(cid: str, content: str) -> bool:
    """Edit the most recent user message and drop everything after it (its assistant answer),
    so the copilot can re-answer the revised question. Returns False if there's no user turn."""
    with _lock:
        conn = _connect()
        row = conn.execute(
            "SELECT id FROM messages WHERE conversation_id = ? AND role = 'user' ORDER BY id DESC LIMIT 1",
            (cid,),
        ).fetchone()
        if not row:
            return False
        uid = row["id"]
        conn.execute("DELETE FROM messages WHERE conversation_id = ? AND id > ?", (cid, uid))
        conn.execute("UPDATE messages SET content = ? WHERE id = ?", (content, uid))
        conn.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (_now(), cid))
        conn.commit()
        return True


def set_feedback(cid: str, value: str) -> bool:
    """Record thumbs feedback against the latest assistant message (for future eval)."""
    if value not in ("up", "down"):
        return False
    with _lock:
        conn = _connect()
        row = conn.execute(
            "SELECT id FROM messages WHERE conversation_id = ? AND role = 'assistant' ORDER BY id DESC LIMIT 1",
            (cid,),
        ).fetchone()
        if not row:
            return False
        conn.execute(
            "INSERT INTO message_feedback(message_id, value, created_at) VALUES (?,?,?) "
            "ON CONFLICT(message_id) DO UPDATE SET value = excluded.value, created_at = excluded.created_at",
            (row["id"], value, _now()),
        )
        conn.commit()
        return True


def get_feedback(message_id: int) -> Optional[str]:
    with _lock:
        conn = _connect()
        r = conn.execute("SELECT value FROM message_feedback WHERE message_id = ?", (message_id,)).fetchone()
    return r["value"] if r else None


def delete_last_assistant(cid: str) -> bool:
    """Drop the most recent message iff it's an assistant turn (used by regenerate)."""
    with _lock:
        conn = _connect()
        row = conn.execute(
            "SELECT id, role FROM messages WHERE conversation_id = ? ORDER BY id DESC LIMIT 1", (cid,)
        ).fetchone()
        if not row or row["role"] != "assistant":
            return False
        conn.execute("DELETE FROM messages WHERE id = ?", (row["id"],))
        conn.commit()
        return True


def delete(cid: str, owner: Optional[str] = None) -> bool:
    with _lock:
        conn = _connect()
        clause, params = _owner_clause(owner)
        cur = conn.execute(f"DELETE FROM conversations WHERE id = ?{clause}", [cid] + params)
        conn.commit()
        return cur.rowcount > 0


def exists(cid: str) -> bool:
    with _lock:
        conn = _connect()
        r = conn.execute("SELECT 1 FROM conversations WHERE id = ?", (cid,)).fetchone()
    return r is not None


def message_cost(msg: dict) -> dict:
    """Token counts and cost for one stored message, priced PER MODEL.

    ``cost_usd`` — and it always was. Every rate in `cost.py` is USD per 1M tokens
    from a USD rate card, and this key called them euros, which is a currency error
    on a number a user reads. ``cost_eur`` is still emitted alongside, with the same
    value, because a stored turn rendered by an older client must not lose its cost
    line; it is a compatibility alias, not a second measurement.

    ``model`` is now a LIST when a turn used more than one, which is the normal case:
    research rounds on the loop model, the answering round on the answer model.
    """
    tokens = msg.get("tokens")
    if isinstance(tokens, dict):
        from .cost import LEGACY_MODEL, cost_for_usage, unpriced_models
        prompt = tokens.get("prompt", 0)
        completion = tokens.get("completion", 0)
        cached = tokens.get("cached", 0)
        by_model = tokens.get("by_model")
        if isinstance(by_model, dict) and by_model:
            models = sorted(by_model)
        else:
            models = [tokens.get("model") or msg.get("model") or LEGACY_MODEL]
        cost = cost_for_usage(
            tokens if (isinstance(by_model, dict) and by_model)
            else {**tokens, "model": models[0]})
        return {
            "tokens_in": prompt,
            "tokens_out": completion,
            "tokens_cached": cached,
            "model": models[0] if len(models) == 1 else ", ".join(models),
            "models": models,
            # A zero here means "not priced", never "free" — see cost.cost_for.
            "unpriced_models": unpriced_models(tokens),
            "cost_usd": cost,
            "cost_eur": cost,   # compatibility alias; the value is USD
        }
    if isinstance(tokens, (int, float)) and tokens > 0:
        return {"tokens_in": 0, "tokens_out": int(tokens), "tokens_cached": 0,
                "model": "deepseek-v4-pro", "models": ["deepseek-v4-pro"],
                "unpriced_models": [], "cost_usd": 0.0, "cost_eur": 0.0}
    return {"tokens_in": 0, "tokens_out": 0, "tokens_cached": 0, "model": "",
            "models": [], "unpriced_models": [], "cost_usd": 0.0, "cost_eur": 0.0}


# ── design snapshots (undo/redo for design changes, S14-D2) ──────────────────────

def snapshot_design(cid: str, description: str, design_context: dict) -> int:
    """Save the current design state as a named snapshot. Returns the snapshot id.

    The *design_context* dict is expected to have ``building``, ``climate``, and
    ``result`` keys.  Each is stored in its own column so restores can be partial.
    """
    now = _now()
    building = json.dumps(design_context.get("building") or {}, ensure_ascii=False)
    climate = json.dumps(design_context.get("climate") or {}, ensure_ascii=False)
    result = json.dumps(design_context.get("result") or {}, ensure_ascii=False)
    with _lock:
        conn = _connect()
        cur = conn.execute(
            """INSERT INTO design_snapshots(conversation_id, description, building, climate, result, created_at)
               VALUES (?,?,?,?,?,?)""",
            (cid, str(description)[:300], building, climate, result, now),
        )
        conn.commit()
        return int(cur.lastrowid)


def list_snapshots(cid: str) -> list[dict]:
    """Return all snapshots for a conversation, newest first."""
    with _lock:
        conn = _connect()
        rows = conn.execute(
            "SELECT id, description, created_at FROM design_snapshots "
            "WHERE conversation_id = ? ORDER BY id DESC",
            (cid,),
        ).fetchall()
    return [{"id": r["id"], "description": r["description"], "created_at": r["created_at"]}
            for r in rows]


def get_snapshot(cid: str, snapshot_id: int) -> Optional[dict]:
    """Return a single snapshot dict (building + climate + result), or None."""
    with _lock:
        conn = _connect()
        r = conn.execute(
            "SELECT id, description, building, climate, result, created_at "
            "FROM design_snapshots WHERE conversation_id = ? AND id = ?",
            (cid, snapshot_id),
        ).fetchone()
    if not r:
        return None
    return {
        "id": r["id"],
        "description": r["description"],
        "building": json.loads(r["building"]) if r["building"] else {},
        "climate": json.loads(r["climate"]) if r["climate"] else {},
        "result": json.loads(r["result"]) if r["result"] else {},
        "created_at": r["created_at"],
    }


def restore_snapshot(cid: str, snapshot_id: int) -> Optional[dict]:
    """Restore a design snapshot: write its building/climate/result back to the
    conversation's design_context and optionally create a restoration note snapshot.
    Returns the restored design_context dict, or None if the snapshot doesn't exist."""
    snap = get_snapshot(cid, snapshot_id)
    if not snap:
        return None
    restored_ctx = {
        "building": snap["building"],
        "climate": snap["climate"],
        "result": snap["result"],
    }
    touch_context(cid, restored_ctx)
    return restored_ctx


# ── AG2-T7 agent-tree checkpointing: REMOVED 2026-08-27, and why ────────────────
#
# ``save_checkpoint(cid, step_id, state_json)`` and ``get_last_checkpoint(cid)``
# stood here. Both are deleted. They had ZERO callers: grepping the whole tree —
# ``app/``, ``tests/``, ``training/``, ``web/src/`` — for either name, and then for
# the bare word "checkpoint", found nothing but this module, ``training/train_pinn.py``
# (a PyTorch checkpoint, unrelated) and ONE line of ``main.py``, which calls
# ``cleanup_old_checkpoints`` on every startup. So the shape was: a table nothing
# wrote, swept on every boot, with a recovery path that could only ever restore
# ``None``. The sprint that specified it carried "[ ] On resume, restores from
# last checkpoint (zero work loss)" UNTICKED — the write half shipped, the read half
# never did, and the sweeper made the pair look alive from the outside.
#
# That mattered because it read as coverage. "Deep-path turns survive process
# crashes via agent-tree checkpointing" is a claim a reader would have believed off
# the presence of this code, and a crash would have proved it false at the worst
# possible moment — the same failure mode CLAUDE.md names for a CI job that cannot
# fail and for a gate that stopped asking its question.
#
# WHAT REPLACES IT: ``turn_events`` (below). Not as crash RESUME — nothing resumes a
# turn today and this wave does not pretend otherwise — but as the durable record of
# what a turn actually did, which is the half of the promise that was worth keeping
# and the only half that had a caller.


def cleanup_old_checkpoints(max_age_hours: float = 24.0) -> int:
    """Sweep the legacy ``agent_checkpoints`` table. Returns rows deleted.

    Kept ONLY because ``main.py``'s startup path still calls it, and ``main.py`` is
    not this unit's file to edit. It is dead weight the day that call goes — see the
    block above for why the rest of AG2-T7 was deleted — and it is a no-op returning
    0 on any database created after 2026-08-27, because ``_SCHEMA`` no longer
    declares the table.

    It must therefore tolerate the table's absence. main.py wraps the call in
    ``except Exception: pass``, so a bare ``no such table`` would be swallowed there
    and every startup would carry an invisible error — a silence this codebase has
    paid for before. So the absence is handled here, where it can be named.
    """
    cutoff = _now() - (max_age_hours * 3600.0)
    with _lock:
        conn = _connect()
        try:
            cur = conn.execute(
                "DELETE FROM agent_checkpoints WHERE created_at < ?", (cutoff,)
            )
            conn.commit()
            return cur.rowcount
        except sqlite3.OperationalError as exc:
            if "no such table" not in str(exc).lower():
                raise
            conn.rollback()
            return 0


# ── turn_events: the durable shape of a turn ────────────────────────────────────
#
# The agent loop already narrates itself: eight NDJSON event types in
# ``app/events.py`` describe every round, tool call, tool result and compaction step
# as it happens. That narration has exactly one consumer — the browser tab that
# asked the question — and exactly one lifetime: the connection. Close it and the
# turn's shape is gone. Every question about loop behaviour so far ("how many rounds
# did that take", "which tool ate the budget", "what did compaction prune") has had
# to be answered by running a fresh live test and watching, which is why so few of
# them have been answered.
#
# So the same boundaries are written here as rows, next to the per-turn RESULT
# ``append`` already stores. This table is an INSTRUMENT: nothing reads it to decide
# anything, and a row that fails to be written costs a row and never an answer.
# ``append_turn_event`` swallows and logs its own exceptions for that reason — the
# opposite ruling to ``append``, which re-raises, because there a lost write is a
# lost turn.

#: Ceiling on one event's ``meta_json``/``refs_json``, in UTF-8 bytes. A tool result
#: card can be ~9,000 chars and a sweep's payload far more; without a ceiling one
#: pathological turn writes tens of MB into a diagnostics table. 64 KiB holds
#: everything a boundary needs to record and is two orders of magnitude above the
#: typical row.
TURN_EVENT_META_CAP = 65536


# ── retention ───────────────────────────────────────────────────────────────────
#
# WHAT THIS COSTS, MEASURED (2026-08-28, this machine, Windows, stdlib sqlite3,
# WAL, page_size 4096). Marginal on-disk bytes for one turn's rows, taken as
# (file size after N turns − file size of the same database with the conversation
# row and no events) / N, at N = 200, with the WAL checkpointed TRUNCATE first so
# the pages are really in the file:
#
#   turn shape                                   rows   bytes/turn   bytes/row
#   knowledge-only (2 rounds, 0 tool calls)         4       1,761       440
#   light          (2 rounds, 1 call, 3 refs)       6       2,683       447
#   typical        (8 rounds, 10 calls, 6 refs)    30      14,008       467
#   heavy          (8 rounds, 19 calls, 12 refs)   48      26,870       560
#
# The payloads are the real ones: the ``turn/start`` meta is a full request header
# (12 tool names, tools_hash, anchor, deadlines), ``tool/call`` carries an args
# dict, ``tool/result`` a 300-char card plus a refs list. Index included — both
# indexes on the table are in that figure.
#
# WHAT IT DOES NOT SAY: the production turn RATE. This worktree cannot read the
# live database (it has its own empty one) and no measurement of turns/day exists
# anywhere in the tree, so the horizon below is anchored to a size CEILING rather
# than to an observed rate: 90 days at a sustained 50 turns/day — far above one
# operator's real load — is 4,500 typical turns, 63 MB. That is the number these
# defaults are chosen against, and it is an upper bound, not a forecast.
#
# WHY BOTH RULES, AND WHY NEITHER ALONE:
#
#   * ON DELETE CASCADE already covers the case where the conversation goes. A
#     turn's trace is worthless once the thread it belongs to is gone, and the FK
#     says so. Nothing here duplicates that.
#   * What CASCADE cannot see is a conversation that never goes. A thread someone
#     keeps for a year accumulates every turn it ever ran, so the per-conversation
#     TURN cap (rule B) is the only thing bounding a single live thread.
#   * And a count cap alone bounds no total: 371 conversations each just under the
#     cap is still unbounded in aggregate as conversations accumulate. The age
#     horizon (rule A) is what bounds the table.
#
# WHY THE UNIT IS TURNS AND NEVER ROWS. A turn writes between 4 and 48 rows
# (measured, table above). A row cap would cut a turn in half, and a half-logged
# turn is indistinguishable from a turn that crashed mid-round — which is exactly
# the fact this log exists to record. Both rules therefore delete WHOLE turns or
# nothing.
#
# THE CONSEQUENCE, STATED PLAINLY: past the horizon a conversation replays as text
# only — the shape is gone, the messages are not. That is what every conversation
# on the platform looked like before Wave 0, so it is a return to the old floor and
# not a regression below it.
#
# WHAT THE SWEEP COSTS, MEASURED (same machine, same day, medians of 9, through
# ``prune_turn_events`` itself). Steady state — the table already inside the
# policy, so every sweep deletes nothing, which is what almost every sweep does:
#
#   turns per conversation   rows      scoped (every turn end)   global (hourly)
#   50                        15,000     0.165 ms                 0.662 ms
#   100  ← the default cap    30,000     0.363 ms                 2.727 ms
#   500                      150,000     7.488 ms                15.949 ms
#
# The age half of the global sweep is 0.005 ms at every one of those sizes — that
# is the index doing its job. The count half is what grows, which is the argument
# for keeping the cap at 100 rather than raising it.
#
# Worst case, which happens on the first sweeps after this policy meets a table
# that accumulated without one: a full-budget global age sweep deletes 500 turns /
# 15,000 rows in 344 ms and reports ``capped: true``; the next sweep takes the next
# 500. On the event-loop thread that is a 344 ms hiccup once an hour while a
# backlog drains, against tool calls this platform advertises at 35-60 s and has on
# record at 195 s.
#
# AND WHAT IT DOES NOT DO: the file does not shrink. Measured — 78,553,088 bytes
# before a 500-turn sweep and 78,553,088 after, WAL checkpointed both times.
# SQLite puts freed pages on its freelist and reuses them, so this bounds the
# table's GROWTH, not the file's high-water mark. Only VACUUM returns the bytes,
# and a VACUUM rewrites the whole database — not something to do from a turn.


def _env_num(name: str, default: float) -> float:
    """An ``PLATFORM_*`` number, with garbage and the empty string falling back.

    ``NAME=`` in a ``.env`` is NOT the same as omitting ``NAME`` — python-dotenv
    puts the key in the environment with the value ``""`` (CLAUDE.md records four
    variables that already cost this platform for exactly that reason). Here a
    bare ``float("")`` would raise at IMPORT time, and this module is imported by
    ``app.main``: a blank line in a ``.env`` would take the whole service down at
    boot. So the parse is total, and a value that cannot be read is logged and
    replaced by the default rather than being silently treated as 0 — 0 means
    "rule off" below, which is the opposite of what a typo should buy.
    """
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        return float(str(raw).strip())
    except (TypeError, ValueError):
        log.warning("%s=%r is not a number — using the default %s", name, raw, default)
        return default


#: Rule A. Turns whose LAST event is older than this are deleted. ``<= 0`` turns
#: the rule off (keep everything, forever) — an operator who wants that has to
#: type it out loud.
TURN_EVENTS_MAX_AGE_DAYS: float = _env_num("PLATFORM_TURN_EVENTS_MAX_AGE_DAYS", 90.0)

#: Rule B. Per conversation, the most recent N turns are kept and the rest go.
#: 100 typical turns is 1.4 MB (measured above) — a ceiling a real thread does not
#: approach, which is the point: this bounds the pathological one. ``<= 0`` off.
TURN_EVENTS_MAX_TURNS: int = int(_env_num("PLATFORM_TURN_EVENTS_MAX_TURNS", 100.0))

#: How many turns one sweep may delete. The sweep runs on the event-loop thread
#: (see the index comment in ``_SCHEMA``), so its worst case has to be a number,
#: not a function of how long the platform has been running. A backlog drains over
#: successive sweeps instead of in one stall.
TURN_EVENTS_PRUNE_MAX_TURNS: int = int(_env_num("PLATFORM_TURN_EVENTS_PRUNE_MAX_TURNS", 500.0))

#: Minimum seconds between two GLOBAL sweeps in one process. The per-conversation
#: rule is cheap enough to run on every turn end and is not gated by this.
TURN_EVENTS_PRUNE_EVERY_S: float = _env_num("PLATFORM_TURN_EVENTS_PRUNE_EVERY_S", 3600.0)

#: Rows the age sweep may read to find its candidate turns. Bounds the INPUT as
#: well as the output: without it, "find old turns" scans every old row before the
#: turn budget can apply. 64 is a heavy turn's 48 rows with headroom.
_AGE_SCAN_ROWS = 64

#: Monotonic timestamp of the last global sweep in this process. Starts at
#: ``-inf`` rather than 0.0 so the first turn end after a boot sweeps — that is
#: this unit's stand-in for the startup sweeper it cannot wire (see
#: ``prune_turn_events``' handoff note).
_last_global_prune: float = float("-inf")


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _utf8_len(text: str) -> int:
    # The cap is stated in BYTES, and a meta dict full of German named ranges or
    # em-dashes is not one byte per character.
    return len(text.encode("utf-8", "surrogatepass"))


def _truncated_dict(value: dict) -> dict:
    """``value`` with its largest keys dropped until it fits, marked as truncated.

    Largest-first, because the thing that blew the cap is one payload and the
    twenty scalars beside it are what a human reads. Note the one collision this
    accepts: a meta dict that itself carries a ``truncated`` or ``dropped`` key has
    it overwritten by the marker. Naming the truncation is worth more than
    preserving a key whose value is being destroyed anyway.
    """
    order = sorted(value.keys(), key=lambda k: _utf8_len(_dumps(value[k])), reverse=True)
    kept = dict(value)
    dropped: list[str] = []
    for key in order:
        kept.pop(key, None)
        dropped.append(str(key)[:120])
        candidate = {**kept, "truncated": True, "dropped": list(dropped)}
        if _utf8_len(_dumps(candidate)) <= TURN_EVENT_META_CAP:
            return candidate
    # Everything dropped and still over: the key NAMES alone exceed the cap.
    return {"truncated": True, "dropped_keys": len(dropped)}


def _truncated_list(value: list) -> dict:
    """The longest prefix of ``value`` that fits, wrapped in a truncation marker.

    The wrapper turns a list into a dict on purpose. A list that has been quietly
    shortened reads exactly like a complete one, and a refs list that reports 6 refs
    when the event had 900 is a lie a reader cannot detect. Readers of ``refs`` must
    therefore accept either shape — in practice this never fires, since
    ``CONVERSATION_REFS_CAP`` is 400 and 400 ref ids are ~4 KB.
    """
    lo, hi, best = 0, len(value), 0
    while lo <= hi:
        mid = (lo + hi) // 2
        candidate = {"truncated": True, "kept": value[:mid], "dropped": len(value) - mid}
        if _utf8_len(_dumps(candidate)) <= TURN_EVENT_META_CAP:
            best, lo = mid, mid + 1
        else:
            hi = mid - 1
    return {"truncated": True, "kept": value[:best], "dropped": len(value) - best}


def _capped_json(value: Any, *, field: str, event_type: str) -> Optional[str]:
    """JSON text for an event payload column, never above ``TURN_EVENT_META_CAP``.

    ``None`` in, ``None`` out — a NULL column means "this event carried none",
    which is a different fact from "this event carried ``{}``".
    """
    if value is None:
        return None
    try:
        text = _dumps(value)
    except (TypeError, ValueError) as exc:  # default=str catches most, not all
        log.warning("turn_events %s.%s is not serialisable (%s) — storing the marker",
                    event_type, field, exc)
        return _dumps({"truncated": True, "unserialisable": type(value).__name__})
    if _utf8_len(text) <= TURN_EVENT_META_CAP:
        return text
    if isinstance(value, dict):
        out = _truncated_dict(value)
    elif isinstance(value, list):
        out = _truncated_list(value)
    else:
        out = {"truncated": True, "bytes": _utf8_len(text)}
    log.info("turn_events %s.%s exceeded %d bytes (%d) — stored truncated",
             event_type, field, TURN_EVENT_META_CAP, _utf8_len(text))
    return _dumps(out)


def _event_json(val: Any, default: Any) -> Any:
    """A stored event payload column → its value, whatever type that is.

    Deliberately unlike ``_parse_json``, which coerces a type mismatch back to the
    default: a truncated ``refs`` list is stored as a marker DICT, and returning
    ``[]`` for it would report "no refs" for the one event that had too many.
    """
    if not isinstance(val, str) or not val.strip():
        return default
    try:
        return json.loads(val)
    except (json.JSONDecodeError, TypeError):
        return default


_TURN_EVENT_COLUMNS = ("id", "conversation_id", "message_id", "turn_id", "seq",
                       "round", "type", "name", "t_start", "t_end", "ok", "code",
                       "card", "meta_json", "refs_json")


def append_turn_event(*, conversation_id: str, turn_id: str, seq: int, type: str,
                      t_start: float, round: Optional[int] = None,
                      name: Optional[str] = None, t_end: Optional[float] = None,
                      ok: Optional[bool] = None, code: Optional[str] = None,
                      card: Optional[str] = None, meta: Optional[dict] = None,
                      refs: Optional[list] = None,
                      message_id: Optional[Any] = None) -> str:
    """Record one boundary the agent loop crossed. Returns its id, or ``""``.

    ``type`` is one of ``turn/start``, ``round/start``, ``tool/call``,
    ``tool/result``, ``compaction/prune``, ``compaction/summary``, ``turn/end``.
    ``seq`` is assigned by the caller and orders the rows within ``turn_id`` — the
    column exists because tool futures complete out of order, so insertion order is
    not turn order.

    ``type`` and ``round`` shadow builtins. They are named that way because the
    event contract froze these names before this function existed, and a store whose
    keyword arguments disagree with the wire shape is a store every caller has to
    translate for.

    Returns ``""`` — never raises — in all three of these cases, which the caller is
    not expected to distinguish:

      * ``settings.TURN_EVENTS`` is off. Nothing is written.
      * the INSERT failed (a conversation deleted mid-turn violates the FK; the disk
        is full; the table is missing on a database that never ran ``init_db``).
      * ``meta``/``refs`` could not be serialised at all.

    That is the whole point of the return value being ignorable. This is an
    instrument bolted to a load-bearing path: it may lose its own data, and it may
    not cost a turn. ``append`` makes the opposite trade for the opposite reason.
    """
    if not getattr(settings, "TURN_EVENTS", False):
        return ""
    try:
        ev_id = uuid.uuid4().hex
        row = (
            ev_id,
            str(conversation_id),
            None if message_id is None else str(message_id),
            str(turn_id),
            int(seq),
            None if round is None else int(round),
            str(type),
            None if name is None else str(name)[:200],
            float(t_start),
            None if t_end is None else float(t_end),
            None if ok is None else int(bool(ok)),
            None if code is None else str(code)[:120],
            None if card is None else str(card),
            _capped_json(meta, field="meta", event_type=str(type)),
            _capped_json(refs, field="refs", event_type=str(type)),
        )
        with _lock:
            conn = _connect()
            try:
                conn.execute(
                    f"INSERT INTO turn_events({', '.join(_TURN_EVENT_COLUMNS)}) "
                    f"VALUES ({', '.join('?' * len(_TURN_EVENT_COLUMNS))})", row)
                conn.commit()
            except Exception:
                # Never leave a dangling transaction on the shared connection: this
                # handle is the same one ``append`` writes the TURN through.
                conn.rollback()
                raise
    except Exception as exc:  # noqa: BLE001 — an instrument may not break its subject
        log.warning("turn_events INSERT failed (%s: %s) — event dropped, turn "
                    "unaffected [conversation=%s turn=%s seq=%s type=%s]",
                    exc.__class__.__name__, exc, conversation_id, turn_id, seq, type)
        return ""

    # Retention, amortised onto the boundary the turn has already crossed.
    #
    # Two things about WHERE this line sits, both load-bearing:
    #
    #   * OUTSIDE the ``try`` above. A failure here is not an INSERT failure, and
    #     logging it as one would make the row that WAS written look lost.
    #     ``_prune_after_turn`` is total — the third of the three guards described
    #     above ``_delete_turns`` — so the id is returned either way.
    #   * OUTSIDE the ``with _lock``. ``_lock`` is a plain ``threading.Lock`` and
    #     ``prune_turn_events`` takes it itself, so moving this one line earlier
    #     deadlocks the store on the first ``turn/end`` — permanently, because
    #     nothing would ever release it. The same non-reentrancy
    #     ``_migrate_usage_columns`` carries a note about, in the direction that
    #     is easier to get wrong.
    if str(type) == "turn/end":
        _prune_after_turn(str(conversation_id))
    return ev_id


def _row_to_turn_event(r: sqlite3.Row) -> dict:
    return {
        "id": r["id"],
        "conversation_id": r["conversation_id"],
        # messages.id is an INTEGER rowid; this column is declared TEXT (frozen
        # contract), so SQLite's TEXT affinity stores its decimal spelling and it
        # reads back as a string. Compare it as one.
        "message_id": r["message_id"],
        "turn_id": r["turn_id"],
        "seq": r["seq"],
        "round": r["round"],
        "type": r["type"],
        "name": r["name"],
        "t_start": r["t_start"],
        "t_end": r["t_end"],
        # NULL means "this boundary has no pass/fail" (a round start), which is not
        # the same fact as False.
        "ok": None if r["ok"] is None else bool(r["ok"]),
        "code": r["code"],
        "card": r["card"],
        "meta": _event_json(r["meta_json"], {}),
        "refs": _event_json(r["refs_json"], []),
    }


def turn_events_for(conversation_id: str, *, owner: Optional[str],
                    turn_id: Optional[str] = None) -> list[dict]:
    """This conversation's events, oldest turn first and in ``seq`` order within it.

    ``owner`` is a REQUIRED keyword argument: forgetting it raises ``TypeError``
    rather than returning somebody else's turns. An explicit ``None`` means "do not
    scope", the shape ``_owner_clause`` already defines for the rest of this module
    and the shape ``/ops/turns`` gives an operator named in ``PLATFORM_ADMIN_OWNERS``. It
    has to be typed out loud; no request path produces it by accident, because
    ``identity.owner_of`` returns ``ANONYMOUS`` rather than ``None``.

    The scoping join is INNER, carrying the ruling ``/ops/turns`` already carries: a
    row whose conversation row is gone has no owner, and "no owner" must never read
    as "yours". ON DELETE CASCADE should mean such a row cannot exist — this is the
    second lock on that door, and it is the one that still holds if
    ``PRAGMA foreign_keys`` is ever off on the connection that did the delete.

    ONE DELIBERATE DEVIATION from the ``/ops/turns`` query, stated so it is not read
    as an oversight: that query resolves owner ``messages -> conversations`` because
    its row IS a message. A ``turn_events`` row carries ``conversation_id`` itself
    and its ``message_id`` is NULL until ``bind_turn_events_to_message`` runs at the
    END of the turn — so joining through ``messages`` would hide every event of
    every turn still in flight, which is precisely the window this log exists for.
    The join is ``turn_events -> conversations``: same table, same INNER, same rule.
    """
    sql = ("SELECT e.* FROM turn_events e "
           "JOIN conversations c ON c.id = e.conversation_id "
           "WHERE e.conversation_id = ?")
    params: list = [str(conversation_id)]
    if owner is not None:
        sql += " AND c.owner = ?"
        params.append(str(owner or "").strip().lower())
    if turn_id is not None:
        sql += " AND e.turn_id = ?"
        params.append(str(turn_id))
    # Turns ordered by when they STARTED, not by turn_id: a turn id is a uuid and
    # sorts lexicographically, which is not chronologically. Within a turn, `seq` —
    # never t_start, which a tool result written when its future returned would
    # order wrongly.
    sql += (" ORDER BY (SELECT MIN(x.t_start) FROM turn_events x "
            "          WHERE x.conversation_id = e.conversation_id "
            "            AND x.turn_id = e.turn_id) ASC, e.seq ASC, e.rowid ASC")
    with _lock:
        conn = _connect()
        try:
            rows = conn.execute(sql, params).fetchall()
        except sqlite3.OperationalError as exc:
            if "no such table" not in str(exc).lower():
                raise
            return []          # a database that never ran init_db has no events
    return [_row_to_turn_event(r) for r in rows]


def bind_turn_events_to_message(conversation_id: str, turn_id: str,
                                message_id: Any) -> int:
    """Attach this turn's events to the assistant message they produced.

    Called once the message exists, which is after the last event was written —
    hence a second statement rather than a column ``append_turn_event`` could have
    filled. Returns the number of rows bound.

    Only rows still unbound are touched, so a second call is a 0 and not a silent
    re-pointing of one turn's events at another turn's message. Not gated on
    ``settings.TURN_EVENTS``: rows written while the flag was on stay bindable after
    it is turned off, and with no rows this is a 0-row UPDATE either way.
    """
    if message_id is None:
        return 0
    try:
        with _lock:
            conn = _connect()
            try:
                cur = conn.execute(
                    "UPDATE turn_events SET message_id = ? "
                    " WHERE conversation_id = ? AND turn_id = ? AND message_id IS NULL",
                    (str(message_id), str(conversation_id), str(turn_id)))
                conn.commit()
                return int(cur.rowcount or 0)
            except Exception:
                conn.rollback()
                raise
    except Exception as exc:  # noqa: BLE001 — an instrument may not break its subject
        log.warning("turn_events bind failed (%s: %s) — this turn's events stay "
                    "unbound [conversation=%s turn=%s]",
                    exc.__class__.__name__, exc, conversation_id, turn_id)
        return 0


# ── retention: the sweep ────────────────────────────────────────────────────────
#
# WHERE THIS RUNS, and why not where the last sweeper ran.
#
# The pattern this replaces is in the git history: ``cleanup_old_checkpoints``, a
# startup sweeper called once from ``main.py``'s lifespan. That slot is STILL THERE
# and still calls that function (``app/main.py:122``, verified 2026-08-28) — and
# the function is now a measured no-op, because Wave 0 deleted the table it swept.
# So the natural home for this sweep is that line, replacing a call that deletes
# nothing with one that deletes something.
#
# THIS UNIT CANNOT MAKE THAT EDIT. ``app/main.py`` belongs to another writer in
# this wave, and a second writer in one file is how a wave loses work. It is filed
# as a handoff instead (see the note at the bottom of this block), and in the
# meantime the sweep drives itself from the only file this unit owns:
#
#   * ``append_turn_event`` calls ``_prune_after_turn`` after — never before, and
#     never inside the INSERT's own try — it has successfully written a
#     ``turn/end`` row. That is the one boundary in a turn where the answer has
#     already been assembled and the loop is not waiting on anything.
#   * The PER-CONVERSATION rule runs on every one of those, scoped to the
#     conversation that just grew, because that is the only conversation whose
#     count can have changed. It is index-prefixed on ``idx_turn_events_conv``.
#   * The GLOBAL age rule runs at most once per ``TURN_EVENTS_PRUNE_EVERY_S`` per
#     process, and ``_last_global_prune`` starts at ``-inf`` so the first turn end
#     after a boot takes it. That is deliberately a stand-in for the startup sweep
#     — not as good (it fires on the first turn rather than before any), and good
#     enough to bound the table without editing another agent's file.
#
# NOT A TIMER, and the instruction not to use one was right for a reason beyond
# ownership: this service is one worker by construction (Qdrant is single-writer),
# a timer thread would contend the single shared sqlite3 connection with the
# load-bearing ``append``, and a background writer is a thing to own forever. A
# sweep amortised onto a boundary the turn already crossed owns nothing.
#
# IT MAY NOT COST A TURN, and that is guarded three times over, in the same shape
# ``_TurnLog`` uses on the other side of this contract:
#   1. ``prune_turn_events`` swallows and logs its own exceptions and returns a
#      report carrying ``error``. Same ruling as ``append_turn_event``: an
#      instrument may lose its own data and may not lose an answer.
#   2. ``_prune_after_turn`` wraps the call again, because the failure (1) cannot
#      catch is the function being absent or its signature having drifted.
#   3. Every sweep is BOUNDED — by turns deleted (``TURN_EVENTS_PRUNE_MAX_TURNS``)
#      and by rows read (``_AGE_SCAN_ROWS``) — so a backlog drains across sweeps
#      rather than in one stall, and the bound does not grow with uptime.
#
#      It is NOT a constant, and the measurement below says so rather than this
#      sentence claiming otherwise. ``EXPLAIN QUERY PLAN`` on the per-conversation
#      count rule reports ``SCAN turn_events USING COVERING INDEX
#      idx_turn_events_conv``: a full index scan, where ``LIMIT`` bounds the OUTPUT
#      and not the ``GROUP BY`` work. Measured steady-state cost grows with the
#      table — 0.662 / 2.727 / 15.949 ms at 15k / 30k / 150k rows. So the honest
#      bound is TABLE SIZE, which retention itself is what bounds. The distinction
#      is load-bearing: "constant" was the whole argument for running this on the
#      event-loop thread, and constant is not what was measured.


def _delete_turns(conn: sqlite3.Connection, keys: list[tuple[str, str]]) -> int:
    """Delete every row of each ``(conversation_id, turn_id)``. Returns rows.

    Whole turns, one indexed DELETE each — never a row-level cut. See the block
    above ``TURN_EVENTS_MAX_AGE_DAYS`` for why a half-logged turn is worse than no
    turn at all.
    """
    rows = 0
    for cid, tid in keys:
        cur = conn.execute(
            "DELETE FROM turn_events WHERE conversation_id = ? AND turn_id = ?",
            (cid, tid))
        rows += int(cur.rowcount or 0)
    return rows


def _turn_last_event(conn: sqlite3.Connection, conversation_id: str,
                     turn_id: str) -> Optional[float]:
    """When this turn's LAST event happened, or ``None`` if it has none left.

    ``MAX(COALESCE(t_end, t_start))`` over one turn, index-prefixed on
    ``idx_turn_events_conv``. Both age paths go through here so they cannot drift
    apart on the one question that decides whether a turn is old.
    """
    row = conn.execute(
        "SELECT MAX(COALESCE(t_end, t_start)) FROM turn_events "
        " WHERE conversation_id = ? AND turn_id = ?",
        (str(conversation_id), str(turn_id))).fetchone()
    return None if row is None else row[0]


def _turns_over_age(conn: sqlite3.Connection, cutoff: float,
                    budget: int) -> list[tuple[str, str]]:
    """Up to ``budget`` turns whose LAST event is older than ``cutoff``.

    Two steps, and the first one is why the age index exists. The inner SELECT
    walks ``idx_turn_events_age`` in ``t_start`` order and stops after a bounded
    number of rows, so the sweep reads a fixed slice of the OLDEST rows rather
    than every row below the horizon — the difference between constant work and
    work proportional to the backlog.

    The second step is what makes the rule whole-turn safe. A row being old does
    not make its TURN old: a turn that started just before the horizon and ran for
    its full 600 s deadline has rows on both sides of it. So each candidate is
    re-checked by its own last event, and a turn still finishing after the cutoff
    is left entirely alone — it will be swept once it too is wholly past.
    """
    cand = conn.execute(
        "SELECT conversation_id, turn_id FROM ("
        "    SELECT conversation_id, turn_id FROM turn_events "
        "     WHERE t_start < ? ORDER BY t_start ASC LIMIT ?) "
        " GROUP BY conversation_id, turn_id LIMIT ?",
        (cutoff, budget * _AGE_SCAN_ROWS, budget)).fetchall()
    out: list[tuple[str, str]] = []
    for cid, tid in cand:
        last = _turn_last_event(conn, cid, tid)
        if last is not None and last < cutoff:
            out.append((str(cid), str(tid)))
    return out


def _turns_over_count(conn: sqlite3.Connection, conversation_id: str, keep: int,
                      budget: int) -> list[tuple[str, str]]:
    """This conversation's turns beyond the ``keep`` most recent.

    Ordered by ``MIN(t_start) DESC`` — when the turn STARTED, never by ``turn_id``,
    which is a uuid4 hex and sorts lexicographically rather than chronologically.
    The same expression ``turn_events_for`` orders by, for the same reason.
    """
    rows = conn.execute(
        "SELECT turn_id FROM turn_events WHERE conversation_id = ? "
        " GROUP BY turn_id ORDER BY MIN(t_start) DESC LIMIT ? OFFSET ?",
        (str(conversation_id), budget, keep)).fetchall()
    return [(str(conversation_id), str(r[0])) for r in rows]


def _oldest_turns_of(conn: sqlite3.Connection, conversation_id: str,
                     budget: int) -> list[tuple[str, str]]:
    """This conversation's ``budget`` OLDEST turns, oldest first.

    A separate function from ``_turns_over_count`` and not a flag on it, because
    getting the direction wrong here is silent: the scoped age sweep first read
    this conversation's NEWEST turns and filtered them for being old, which on a
    long thread means examining exactly the turns that cannot qualify and deleting
    nothing, forever, while reporting success. Caught by reading, not by a test —
    the tests all used short conversations, where the two orders agree.
    """
    rows = conn.execute(
        "SELECT turn_id FROM turn_events WHERE conversation_id = ? "
        " GROUP BY turn_id ORDER BY MIN(t_start) ASC LIMIT ?",
        (str(conversation_id), budget)).fetchall()
    return [(str(conversation_id), str(r[0])) for r in rows]


def _conversations_over_count(conn: sqlite3.Connection, keep: int,
                              budget: int) -> list[str]:
    """Conversations holding more than ``keep`` turns.

    Index-only on ``idx_turn_events_conv``: both columns this touches
    (``conversation_id``, ``turn_id``) are in that index, so it never reads a table
    row. Only the global sweep needs it — the write path already knows which
    conversation grew.
    """
    rows = conn.execute(
        "SELECT conversation_id, COUNT(DISTINCT turn_id) AS n FROM turn_events "
        " GROUP BY conversation_id HAVING n > ? LIMIT ?",
        (keep, budget)).fetchall()
    return [str(r[0]) for r in rows]


def prune_turn_events(*, conversation_id: Optional[str] = None,
                      max_age_days: Optional[float] = None,
                      max_turns: Optional[int] = None,
                      budget: Optional[int] = None) -> dict:
    """Apply the retention policy to ``turn_events``. Never raises.

    Two rules, both deleting WHOLE turns, both bounded:

      * **age** — a turn whose last event is older than ``max_age_days``
        (default ``TURN_EVENTS_MAX_AGE_DAYS``). ``<= 0`` turns the rule off.
      * **count** — per conversation, everything beyond the ``max_turns`` most
        recent turns (default ``TURN_EVENTS_MAX_TURNS``). ``<= 0`` turns it off.

    ``conversation_id`` scopes BOTH rules to one thread; that is the write path's
    call, and it is the cheap one. ``None`` is the global sweep: the age rule
    across the table, then the count rule for each conversation found over the cap.

    NOT gated on ``settings.TURN_EVENTS``, deliberately and for the same reason
    ``bind_turn_events_to_message`` is not: turning the writer off must not strand
    the rows it already wrote. What IS gated is the caller — ``_prune_after_turn``
    only ever runs from inside ``append_turn_event``, which returns before writing
    anything when the flag is off, so a platform with the log switched off does no
    sweeping either. That is a real gap and it is named here rather than hidden: an
    operator who turns the log off and wants the old rows gone needs the startup
    caller in the handoff note below, or one manual call.

    Returns a report — ``turns``, ``rows``, ``by_age``, ``by_count``,
    ``conversations``, ``capped``, ``ms``, and ``error`` when something failed.
    ``capped`` true means a rule hit its per-sweep budget and there is more to do
    next time; it says the table is still draining, not that anything went wrong.
    """
    # `perf_counter`, not `monotonic`: on Windows `time.monotonic()` ticks at the
    # ~15.6 ms scheduler interval, so a sweep this fast reports 0.0 or 15.6 and
    # nothing between. Measured — the first benchmark of the noop sweep came back
    # as exact multiples of 15.6 ms until this line changed. The hourly gate in
    # `_prune_after_turn` still uses `monotonic`, where that resolution is
    # irrelevant against a 3,600 s interval.
    started = time.perf_counter()
    age_days = TURN_EVENTS_MAX_AGE_DAYS if max_age_days is None else float(max_age_days)
    keep = TURN_EVENTS_MAX_TURNS if max_turns is None else int(max_turns)
    cap = TURN_EVENTS_PRUNE_MAX_TURNS if budget is None else int(budget)
    report: dict = {"turns": 0, "rows": 0, "by_age": 0, "by_count": 0,
                    "conversations": 0, "capped": False, "ms": 0.0}
    if cap <= 0:
        report["ms"] = round((time.perf_counter() - started) * 1000.0, 3)
        return report
    try:
        with _lock:
            conn = _connect()
            try:
                keys: list[tuple[str, str]] = []
                if age_days > 0:
                    cutoff = _now() - (age_days * 86400.0)
                    if conversation_id is None:
                        keys = _turns_over_age(conn, cutoff, cap)
                    else:
                        # Scoped: this conversation's OLDEST turns off the
                        # conversation index, then the same whole-turn check. No
                        # table scan — the write path runs this on every turn end.
                        for key in _oldest_turns_of(conn, str(conversation_id), cap):
                            last = _turn_last_event(conn, key[0], key[1])
                            if last is not None and last < cutoff:
                                keys.append(key)
                    report["by_age"] = len(keys)
                    if len(keys) >= cap:
                        report["capped"] = True

                seen = set(keys)
                remaining = cap - len(keys)
                if keep > 0 and remaining > 0:
                    if conversation_id is None:
                        # ``remaining`` is a TURN budget being spent as a
                        # CONVERSATION limit here, deliberately: one conversation
                        # over the cap owes at least one turn, so listing more
                        # conversations than turns left to delete can only find
                        # work this sweep has no budget for. The loop below stops
                        # on the same counter, so the bound holds either way.
                        cids = _conversations_over_count(conn, keep, remaining)
                    else:
                        cids = [str(conversation_id)]
                    report["conversations"] = len(cids)
                    for cid in cids:
                        if remaining <= 0:
                            break
                        extra = [k for k in _turns_over_count(conn, cid, keep, remaining)
                                 if k not in seen]
                        seen.update(extra)
                        keys.extend(extra)
                        report["by_count"] += len(extra)
                        remaining -= len(extra)
                    # Checked AFTER the loop, not only at the top of the next
                    # iteration: with one conversation there is no next iteration,
                    # and a sweep that spent its whole budget on that one thread
                    # would otherwise report ``capped: false`` while leaving work
                    # behind. ``capped`` is the only signal that says "call me
                    # again", so it may not be a function of how many
                    # conversations happened to be in the list.
                    if remaining <= 0:
                        report["capped"] = True

                if keys:
                    report["rows"] = _delete_turns(conn, keys)
                    report["turns"] = len(keys)
                    conn.commit()
                    log.info("turn_events pruned %d turns / %d rows "
                             "(age=%d count=%d scope=%s capped=%s)",
                             report["turns"], report["rows"], report["by_age"],
                             report["by_count"], conversation_id or "*",
                             report["capped"])
            except Exception:
                # The shared connection is the one ``append`` writes a TURN
                # through. Never hand it back mid-transaction.
                conn.rollback()
                raise
    except sqlite3.OperationalError as exc:
        # A database that never ran ``init_db`` has no table — the same tolerance
        # ``turn_events_for`` carries, and nothing to report.
        if "no such table" not in str(exc).lower():
            report["error"] = f"{exc.__class__.__name__}: {exc}"
            log.warning("turn_events prune failed (%s: %s) — nothing deleted, "
                        "turns unaffected", exc.__class__.__name__, exc)
    except Exception as exc:  # noqa: BLE001 — an instrument may not break its subject
        report["error"] = f"{exc.__class__.__name__}: {exc}"
        log.warning("turn_events prune failed (%s: %s) — nothing deleted, "
                    "turns unaffected", exc.__class__.__name__, exc)
    report["ms"] = round((time.perf_counter() - started) * 1000.0, 3)
    return report


def _prune_after_turn(conversation_id: str) -> None:
    """Amortise retention onto the ``turn/end`` that just landed. Never raises.

    Two sweeps with different budgets, for the reason in the block above: the
    conversation that just grew is the only one whose COUNT can have changed and it
    is index-prefixed, so it is swept every time; the age rule is the one that
    reads across the table, so it is rate-limited to once per
    ``TURN_EVENTS_PRUNE_EVERY_S`` per process.

    The scoped sweep passes ``max_age_days=0.0`` — age OFF — on purpose. Age is a
    property of the whole table, not of the conversation that happens to have just
    answered, and paying for it on every turn end would buy nothing the hourly
    global sweep does not already collect.

    ``_last_global_prune`` is stamped BEFORE the sweep, not after. A sweep that
    fails must not become a sweep retried on every turn end for the rest of the
    process's life — the failure mode where an instrument's recovery attempt
    becomes the load.
    """
    global _last_global_prune
    try:
        prune_turn_events(conversation_id=conversation_id, max_age_days=0.0)
        now = time.monotonic()
        if now - _last_global_prune >= TURN_EVENTS_PRUNE_EVERY_S:
            _last_global_prune = now
            prune_turn_events()
    except Exception as exc:  # noqa: BLE001 — retention may not break a turn
        # ``prune_turn_events`` already swallows its own failures. What reaches
        # here is the one it cannot: the function being absent, or its signature
        # having drifted. The same doubled guard ``_TurnLog.emit`` puts on the
        # other half of this contract, and for the same reason.
        log.warning("turn_events retention unavailable (%s: %s) — the table will "
                    "grow; the turn is unaffected", type(exc).__name__, exc)


# HANDOFF (2026-08-28) — one line in a file this unit may not write.
#
# ``app/main.py:122`` still calls ``conversations.cleanup_old_checkpoints()`` on
# every startup, inside a ``try: ... except Exception: pass``. That function is now
# a no-op: Wave 0 removed ``agent_checkpoints`` from ``_SCHEMA``, so on any database
# created since it returns 0 without touching a row. The natural home for this
# sweep is that line — replacing a call that deletes nothing with one that deletes
# something:
#
#     report = conversations.prune_turn_events()
#     if report.get("turns"):
#         _log.info("Pruned %d turn_events turns (%d rows)",
#                   report["turns"], report["rows"])
#
# and ``cleanup_old_checkpoints`` can then go with its comment block.
#
# What that buys, exactly — it is a real improvement and a small one, so both
# halves are worth stating. Today the first global sweep of a process happens on
# its first ``turn/end`` instead of at boot, so a process that never answers a turn
# never sweeps, a process that does pays the sweep inside a turn rather than before
# any, and a deployment running with ``PLATFORM_TURN_EVENTS=0`` never sweeps at all.
# Moving it to startup fixes all three. What it does NOT change: the bound. One
# sweep deletes at most ``TURN_EVENTS_PRUNE_MAX_TURNS`` turns either way.


# ══ jobs: work that outlives the turn ═══════════════════════════════════════════
#
# WHAT THE TABLE IS FOR, in the words of the census that warranted it. Three
# things in this platform already run past the end of the turn that started them:
# ``main._warm_graph_bg`` (a daemon thread whose result is discarded under
# ``except Exception: pass``, and which the client then polls for ten minutes),
# ``run_backup``, and the ``blob_gc`` drain. None of them is visible anywhere
# after the turn's stream closes, so "is it still going", "did it fail", "whose
# was it" and "where did the output go" have no answer at all.
#
# AND THE RULE THAT MATTERS MORE THAN THE STATUS COLUMN. ``phpp_brain.get_session``
# evicts BEFORE compiling under a one-slot LRU (``_MAX_SESSIONS=1`` in production),
# so a background job that touches a SECOND workbook evicts the live turn's
# session and the turn's next tool call silently pays a recompile — 37.4 s cold,
# 3.80 s from the content-hashed disk cache, with no error, no event and no
# telemetry. That is a serialisation rule, and this unit deliberately does not
# invent one: it is a property of the runner, not of the register. What the
# register owes the runner is the ability to STATE it — ``status`` and ``name`` are
# what a "one workbook-touching job at a time" rule is enforced against, and
# ``list_jobs(status=JOB_ACTIVE_STATUSES)`` is the question it has to ask on every
# job start. The rule itself belongs to the unit that owns ``app/main.py``.

#: The five statuses. A closed set, checked on the way in: ``status`` is what
#: decides whether ``prune_jobs`` may delete a row, so a typo that landed an
#: unknown value in the column would make that row either immortal (it matches no
#: terminal set) or — with the membership test written the other way round —
#: mortal while it is still running.
JOB_QUEUED = "queued"
JOB_RUNNING = "running"
JOB_DONE = "done"
JOB_FAILED = "failed"
JOB_CANCELLED = "cancelled"

#: Work that has not finished. Never pruned, at any age. A ``running`` row older
#: than the horizon is a STUCK job, and it is the only evidence that it is stuck.
JOB_ACTIVE_STATUSES: tuple[str, ...] = (JOB_QUEUED, JOB_RUNNING)
#: Work that has finished, one way or another. Only these are prunable.
JOB_TERMINAL_STATUSES: tuple[str, ...] = (JOB_DONE, JOB_FAILED, JOB_CANCELLED)
JOB_STATUSES: tuple[str, ...] = JOB_ACTIVE_STATUSES + JOB_TERMINAL_STATUSES

#: A job id is 32 lowercase hex — ``uuid4().hex``. The SAME rule the upload
#: registry applies to a ``file_id``, and for the same reason: it becomes part of
#: a filename. CLAUDE.md records what the absence of that rule cost there — a
#: ``file_id`` interpolated into a glob served a stranger's workbook, and an
#: unvalidated multipart ``filename`` created a directory tree outside the store
#: and wrote into it.
_JOB_ID_RE = re.compile(r"^[0-9a-f]{32}$")

#: One or two dot-separated alphanumeric extension components — ``.json``,
#: ``.xlsx``, ``.json.gz``. Closed, because this is the only other thing that
#: reaches the filename.
_JOB_SUFFIX_RE = re.compile(r"^(\.[A-Za-z0-9]{1,8}){1,2}$")

#: A filename this store may create or unlink: a valid job id followed by a valid
#: suffix, and nothing else. Spelled out of the same two patterns above so the
#: three cannot drift apart.
_JOB_OUTPUT_NAME_RE = re.compile(r"^[0-9a-f]{32}(\.[A-Za-z0-9]{1,8}){1,2}$")

#: The directory name, under the database's own directory.
JOBS_DIR_NAME = "job_outputs"


# ── the fence around output_path ───────────────────────────────────────────────
#
# ``output_path`` IS A FILE PATH IN A DATABASE. This repository built
# ``app/fs_policy.py`` because a ``file_id`` was interpolated into a glob and
# served a stranger's workbook, and it has paid for the same shape three more
# times since. So the rule is stated once and enforced on both sides:
#
#   CONSTRUCTION — a job's output path is built by ``job_output_path`` from the
#   job's own id and a closed suffix, and by nothing else. There is no code path
#   in this module that writes a CALLER-SUPPLIED string into ``output_path``:
#   ``create_job`` takes ``output_suffix``, not a path, and no UPDATE statement
#   anywhere touches the column. A traversal is therefore not merely rejected, it
#   is not expressible — 32 hex characters and ``.json`` have nowhere to put a
#   ``..``.
#
#   VALIDATION — ``is_job_output`` is asked again before anything is UNLINKED,
#   even though construction already guarantees it. That is not belt-and-braces
#   for its own sake: ``prune_jobs`` unlinks a path it read back OUT OF A ROW, and
#   a row is a thing a restore, a hand-run UPDATE or a future writer can put
#   anything into. A pruner that trusts its own table is an arbitrary-file deleter
#   waiting for one bad row.
#
# The root is DERIVED from ``settings.DB_PATH``, not declared as a module
# constant. That is what makes it honest under test: ``conftest._isolate_state``
# repoints ``settings.DB_PATH`` for every test, while a constant like
# ``backup.BACKUP_DIR`` only moves because conftest names it — and conftest is a
# file this unit may not write. Derived, the outputs follow the database whose
# rows name them, and a test that forgets to repoint them is impossible rather
# than merely unlikely.


def jobs_root() -> Path:
    """The one directory a job output may live in.

    Derived from ``settings.DB_PATH`` so it cannot drift from the database whose
    rows name its files, and so it follows the test isolation without a second
    thing for anyone to remember.

    Refuses a blank ``DB_PATH`` rather than falling back. ``NAME=`` in a ``.env``
    is not the same as omitting ``NAME`` — python-dotenv sets the key to ``""``
    and every ``os.environ.get(name, default)`` in ``settings.py`` then keeps the
    empty string — and CLAUDE.md records that ``PLATFORM_DB_PATH=`` already produced a
    working connection to an ANONYMOUS TEMPORARY DATABASE that vanished with the
    process. Under that misconfiguration ``Path("").parent`` is the current
    directory, so a silent fallback would scatter job outputs into whatever the
    cwd happens to be, named by rows in a database that no longer exists.
    """
    raw = str(getattr(settings, "DB_PATH", "") or "").strip()
    if not raw:
        raise RuntimeError(
            "settings.DB_PATH is empty, so there is no directory to put job "
            "outputs in. `PLATFORM_DB_PATH=` in a .env sets it to the empty string "
            "rather than leaving it at its default — comment the line out.")
    return Path(raw).parent / JOBS_DIR_NAME


def _checked_job_id(job_id: Any) -> str:
    jid = str(job_id or "")
    if not _JOB_ID_RE.match(jid):
        raise ValueError(f"not a job id (expected 32 lowercase hex): {jid!r}")
    return jid


def job_output_path(job_id: str, *, suffix: str = ".json") -> Path:
    """Where job ``job_id`` may write its output. The ONLY constructor.

    Both components are validated before either reaches the filesystem, so the
    result is inside :func:`jobs_root` by construction rather than by inspection.
    """
    jid = _checked_job_id(job_id)
    suf = str(suffix or "")
    if not _JOB_SUFFIX_RE.match(suf):
        raise ValueError(
            f"not an accepted job-output suffix: {suf!r} (one or two "
            f"dot-separated alphanumeric parts, e.g. '.json' or '.json.gz')")
    return jobs_root() / f"{jid}{suf}"


def is_job_output(path: Any) -> bool:
    """May this store create or unlink ``path``? Never raises.

    Two independent halves, because either alone is insufficient. The NAME check
    constrains only the last component, so ``<root>/../../etc/<32hex>.json`` would
    pass it on its own; the PATH check alone would admit ``<root>/anything/at/all``.

    ``is_path_under(root, p.parent)`` is that second half spelled as containment
    on purpose: combined with ``is_path_under(p, root)`` it says ``p.parent`` IS
    the root — directly in it, never in a subdirectory. Both go through
    ``fs_policy.is_path_under``, which realpaths and normcases (Windows is
    case-insensitive; ``C:\\Users`` and ``c:\\users`` are one path), rather than
    adding a fourth hand-rolled path comparison to a codebase that has already
    been bitten by two of them drifting.
    """
    if not path:
        return False
    try:
        p = Path(str(path))
        if not _JOB_OUTPUT_NAME_RE.match(p.name):
            return False
        root = jobs_root()
    except (OSError, ValueError, RuntimeError):
        return False
    return (fs_policy.is_path_under(p, root)
            and fs_policy.is_path_under(root, p.parent))


# ── the register ───────────────────────────────────────────────────────────────

def _row_to_job(r: sqlite3.Row) -> dict:
    progress = _parse_json(r["progress_json"], {}) if "progress_json" in r.keys() else {}
    return {
        "id": r["id"],
        "owner": r["owner"] or "",
        # NULL means the conversation that started this job is GONE (ON DELETE SET
        # NULL), or that no conversation started it. Both are real states of a job
        # that outlives its turn, and neither is an error.
        "conversation_id": r["conversation_id"],
        "name": r["name"],
        "args": _parse_json(r["args_json"], {}),
        "status": r["status"],
        "started_at": r["started_at"],
        "ended_at": r["ended_at"],
        "output_path": r["output_path"],
        "exit_detail": r["exit_detail"],
        "updated_at": r["updated_at"] if "updated_at" in r.keys() else r["started_at"],
        "progress": progress if isinstance(progress, dict) else {},
        "cancel_requested": bool(r["cancel_requested"])
        if "cancel_requested" in r.keys() else False,
    }


def create_job(*, name: str, owner: str, conversation_id: Optional[str] = None,
               args: Optional[dict] = None, status: str = JOB_QUEUED,
               output_suffix: Optional[str] = None,
               job_id: Optional[str] = None) -> dict:
    """Register a unit of long work. Returns the row.

    ``output_suffix`` — a suffix, never a path. When it is given, the output path
    is constructed here and stored NOW, before the job runs and before a single
    byte is written. That ordering is the point: the row is the only thing that
    names the file, so a crash between "started" and "wrote its output" has to
    leave a row pointing at a file that may or may not exist (recoverable, and
    ``prune_jobs`` tolerates the absence) rather than a file no row names
    (unrecoverable — it is 32 hex characters in a flat directory). Same
    durable-intent ordering ``blob_gc`` uses one table up.

    ``None`` means this job produces no file of its own. That is the honest value
    for ``run_backup``, whose bytes land in ``backup.BACKUP_DIR`` under that
    module's own retention: a second retention policy pointed at somebody else's
    directory is how one file comes to be deleted twice by two owners.

    ``conversation_id`` may be ``None``, and must otherwise name a real
    conversation — ``PRAGMA foreign_keys = 1`` on this connection turns a typo into
    an ``IntegrityError`` here instead of a job nobody can attribute later.

    ``owner`` is required and is NOT defaulted to the conversation's. See the DDL:
    after an ``ON DELETE SET NULL`` there is nothing left to join to, and "no
    owner" must never read as "yours".
    """
    if status not in JOB_STATUSES:
        raise ValueError(f"not a job status: {status!r} (one of {JOB_STATUSES})")
    if not str(name or "").strip():
        raise ValueError("a job needs a name — it is what a serialisation rule "
                         "gets stated against")
    jid = _checked_job_id(job_id) if job_id else uuid.uuid4().hex
    out = str(job_output_path(jid, suffix=output_suffix)) if output_suffix else None
    row = {
        "id": jid,
        "owner": str(owner or "").strip().lower(),
        "conversation_id": conversation_id or None,
        "name": str(name).strip()[:200],
        "args_json": json.dumps(args or {}, ensure_ascii=False, default=str),
        "status": status,
        "started_at": _now(),
        "ended_at": None,
        "output_path": out,
        "exit_detail": None,
        "updated_at": _now(),
        "progress_json": json.dumps({}, ensure_ascii=False),
        "cancel_requested": 0,
    }
    with _lock:
        conn = _connect()
        conn.execute(
            "INSERT INTO jobs (id, owner, conversation_id, name, args_json, status, "
            "                  started_at, ended_at, output_path, exit_detail, "
            "                  updated_at, progress_json, cancel_requested) "
            "VALUES (:id, :owner, :conversation_id, :name, :args_json, :status, "
            "        :started_at, :ended_at, :output_path, :exit_detail, "
            "        :updated_at, :progress_json, :cancel_requested)", row)
        conn.commit()
    return get_job(jid) or {}


def set_job_status(job_id: str, status: str, *,
                   exit_detail: Optional[str] = None) -> bool:
    """Move a job to ``status``. True iff THE MOVE HAPPENED.

    That return value used to mean "the row exists", which is a different and
    much weaker claim: a caller could not tell a real transition from one the
    database had silently refused. It is the admission decision now —
    ``jobs_runner._execute`` starts a body only when its own move to ``running``
    returns True — so a job cancelled while it sat in the queue never runs, and
    nothing has to re-read the row to find that out.

    **A job that is already terminal cannot be moved. The call returns False and
    changes nothing.**

    ``ended_at`` is stamped by this function when — and only when — ``status`` is
    terminal, and is cleared when it is not. It is not a separate argument, for
    the reason ``usage_json`` taught this file twice: a field a caller has to
    remember to set is a field that is only sometimes set, and ``ended_at IS
    NULL`` is what ``prune_jobs`` and any operator view read as "still going".

    ``output_path`` is deliberately NOT settable here. It is written once, by
    ``create_job``, from the job's own id — see the fence above.
    """
    if status not in JOB_STATUSES:
        raise ValueError(f"not a job status: {status!r} (one of {JOB_STATUSES})")
    ended = _now() if status in JOB_TERMINAL_STATUSES else None
    with _lock:
        conn = _connect()
        # THE PRECONDITION IS THE FIX, AND ITS ABSENCE WAS A LIE THE DATABASE
        # TOLD. Without it this UPDATE moved a job out of `cancelled` and back
        # into `running`, which is what made cancellation unimplementable in
        # practice rather than merely unimplemented. Reproduced before the fix,
        # two jobs on one lane:
        #
        #     precondition        A=running  B=queued
        #     set B cancelled ->  True    readback: cancelled
        #     after the lane picked it up -> status='done'
        #     B's body actually ran: 1
        #
        # A status that can be overwritten from a terminal state is not a state,
        # it is a hint — and a `job_kill` built on the old behaviour would have
        # returned success while the job ran to completion, which is the
        # `ventilation_hr_efficiency` shape this repository names: accepted,
        # reported applied, and wrong.
        #
        # `done`, `failed` and `cancelled` are terminal BY NAME, so this is an
        # invariant rather than an option. There is deliberately no `force=`
        # escape: the only caller that wanted one was the bug.
        cancel_reset = ", cancel_requested = 0" if status in JOB_TERMINAL_STATUSES else ""
        cur = conn.execute(
            "UPDATE jobs SET status = ?, ended_at = ?, exit_detail = ?, "
            "updated_at = ?" + cancel_reset + " "
            "WHERE id = ? AND status NOT IN (%s)"
            % ",".join("?" * len(JOB_TERMINAL_STATUSES)),
            (status, ended, (str(exit_detail)[:2000] if exit_detail else None),
             _now(), str(job_id), *JOB_TERMINAL_STATUSES))
        conn.commit()
        return cur.rowcount > 0


def update_job_progress(job_id: str, progress: Optional[dict] = None, *,
                        detail: Optional[str] = None) -> bool:
    """Persist a bounded progress snapshot without changing job status."""
    payload = dict(progress or {})
    if detail is not None:
        payload["detail"] = str(detail)[:1000]
    encoded = json.dumps(payload, ensure_ascii=False, default=str)
    if len(encoded) > 8000:
        # Never cut JSON in the middle of a string/object: a malformed progress
        # blob would silently read back as ``{}`` and turn a useful heartbeat
        # into an apparent stall. Keep the stable phase/detail fields and mark
        # the snapshot as abbreviated instead.
        compact = {}
        for key in ("phase", "status", "step", "event", "detail"):
            if key in payload:
                compact[key] = str(payload[key])[:1000]
        compact["truncated"] = True
        encoded = json.dumps(compact, ensure_ascii=False, default=str)
    try:
        with _lock:
            conn = _connect()
            cur = conn.execute(
                "UPDATE jobs SET progress_json = ?, updated_at = ? "
                "WHERE id = ? AND status IN (%s)"
                % ",".join("?" * len(JOB_ACTIVE_STATUSES)),
                (encoded, _now(), str(job_id), *JOB_ACTIVE_STATUSES))
            conn.commit()
            return cur.rowcount > 0
    except Exception as exc:  # noqa: BLE001 — progress must never kill the job
        log.warning("job %s progress update unavailable (%s: %s)",
                    job_id, type(exc).__name__, exc)
        return False


def request_job_cancel(job_id: str, owner: Optional[str] = None) -> bool:
    """Cancel queued work or record intent for a running worker.

    Queued work has not entered a provider/tool call, so it can be moved to a
    terminal state immediately. Running work receives a durable flag and exits
    at its next checkpoint; the distinction keeps the API truthful without
    pretending a provider request can be killed mid-flight.
    """
    clause, params = _owner_clause(owner)
    with _lock:
        conn = _connect()
        now = _now()
        cur = conn.execute(
            "UPDATE jobs SET status = ?, ended_at = ?, exit_detail = ?, "
            "cancel_requested = 1, updated_at = ? "
            "WHERE id = ? AND status = ?%s" % clause,
            [JOB_CANCELLED, now, "cancelled by its owner before it started",
             now, str(job_id), JOB_QUEUED, *params])
        if cur.rowcount == 0:
            cur = conn.execute(
                "UPDATE jobs SET cancel_requested = 1, updated_at = ? "
                "WHERE id = ? AND status = ?%s" % clause,
                [now, str(job_id), JOB_RUNNING, *params])
        conn.commit()
        return cur.rowcount > 0


def clear_job_cancel(job_id: str) -> bool:
    """Clear a cancellation flag when a durable job is requeued for retry."""
    with _lock:
        conn = _connect()
        cur = conn.execute(
            "UPDATE jobs SET cancel_requested = 0, updated_at = ? WHERE id = ?",
            (_now(), str(job_id)))
        conn.commit()
        return cur.rowcount > 0


def requeue_job(job_id: str, *, run_id: str, lane: str,
                detail: Optional[str] = None) -> bool:
    """Put a non-terminal job back in the durable queue after a restart."""
    with _lock:
        conn = _connect()
        row = conn.execute("SELECT args_json, status FROM jobs WHERE id = ?",
                           (str(job_id),)).fetchone()
        if not row or row["status"] in JOB_TERMINAL_STATUSES:
            return False
        args = _parse_json(row["args_json"], {})
        if not isinstance(args, dict):
            args = {}
        args.update({"run_id": str(run_id), "lane": str(lane)})
        cur = conn.execute(
            "UPDATE jobs SET args_json = ?, status = ?, ended_at = NULL, "
            "exit_detail = ?, cancel_requested = 0, updated_at = ? "
            "WHERE id = ? AND status IN (%s)"
            % ",".join("?" * len(JOB_ACTIVE_STATUSES)),
            (json.dumps(args, ensure_ascii=False, default=str), JOB_QUEUED,
             detail, _now(), str(job_id), *JOB_ACTIVE_STATUSES))
        conn.commit()
        return cur.rowcount > 0


def get_job(job_id: str, owner: Optional[str] = None) -> Optional[dict]:
    """One job, or ``None``. ``owner=None`` does not scope — the internal call."""
    with _lock:
        conn = _connect()
        clause, params = _owner_clause(owner)
        r = conn.execute(f"SELECT * FROM jobs WHERE id = ?{clause}",
                         [str(job_id)] + params).fetchone()
    return _row_to_job(r) if r else None


def list_jobs(owner: Optional[str] = None, *, conversation_id: Optional[str] = None,
              status: Any = None, limit: int = 50) -> list[dict]:
    """Jobs, newest first. ``owner=None`` does not scope — the internal call.

    ``status`` takes one status or a sequence of them, so the two group constants
    can be passed straight in: ``list_jobs(status=JOB_ACTIVE_STATUSES)`` is "what
    is still going", which is the question a serialisation rule has to ask before
    it starts anything.
    """
    where: list[str] = []
    params: list = []
    clause, owner_params = _owner_clause(owner)
    if clause:
        where.append("owner = ?")
        params += owner_params
    if conversation_id is not None:
        where.append("conversation_id = ?")
        params.append(str(conversation_id))
    if status is not None:
        wanted = (status,) if isinstance(status, str) else tuple(status)
        bad = [s for s in wanted if s not in JOB_STATUSES]
        if bad:
            raise ValueError(f"not a job status: {bad!r} (one of {JOB_STATUSES})")
        where.append(f"status IN ({','.join('?' * len(wanted))})")
        params += list(wanted)
    sql = "SELECT * FROM jobs"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY started_at DESC LIMIT ?"
    with _lock:
        conn = _connect()
        rows = conn.execute(sql, params + [max(1, int(limit))]).fetchall()
    return [_row_to_job(r) for r in rows]


def active_jobs_page(*, after: Optional[tuple[float, str]] = None,
                     limit: int = 500) -> list[dict]:
    """A bounded startup scan of every active job, newest first.

    ``list_jobs`` is the owner-facing, limited API. Recovery needs a stable keyset
    cursor so more than 500 abandoned jobs cannot leave older rows active forever.
    The cursor uses the immutable ``(started_at, id)`` pair: changing status or
    ``updated_at`` while processing one page cannot skip the next one.
    """
    size = max(1, min(500, int(limit)))
    sql = ("SELECT * FROM jobs WHERE status IN (%s)" %
           ",".join("?" * len(JOB_ACTIVE_STATUSES)))
    params: list[Any] = list(JOB_ACTIVE_STATUSES)
    if after is not None:
        started, job_id = after
        sql += " AND (started_at < ? OR (started_at = ? AND id < ?))"
        params.extend((float(started), float(started), str(job_id)))
    sql += " ORDER BY started_at DESC, id DESC LIMIT ?"
    params.append(size)
    with _lock:
        conn = _connect()
        rows = conn.execute(sql, params).fetchall()
    return [_row_to_job(r) for r in rows]


# ── retention, shipped WITH the table ──────────────────────────────────────────
#
# This is the fourth table of this shape in this schema, and the previous three
# are why it may not wait: ``turn_events`` shipped with six writers and nothing
# that deletes and needed a retention unit added later; uploads needed a
# refcounted GC; spills needed an age sweep. A retention sweep added later is a
# retention sweep that is never added.
#
# THE HORIZON IS A GUESS AND IS LABELLED ONE. Nothing writes a job yet, and the
# measurement puts that more sharply than "no rows would": this worktree contains
# exactly ONE sqlite file (``data/arx.sqlite3``) and it has NO ``jobs`` TABLE,
# because this commit is what introduces one. So the per-row disk cost of a job's
# output is not knowable here and this comment does not invent one. What IS decided:
# the horizon has to be finite (that is the whole lesson of the other three), it
# has to be an env var so an operator can move it without a deploy, and 30 days is
# the order of magnitude at which somebody back from a fortnight away still finds
# their output. The number is the weakest thing on this page; the finiteness is
# not.

#: Terminal jobs whose last activity is older than this are deleted, with their
#: output file. ``<= 0`` turns the rule off — an operator who wants a register
#: that only grows has to type it out loud.
JOBS_MAX_AGE_DAYS: float = _env_num("PLATFORM_JOBS_MAX_AGE_DAYS", 30.0)

#: How many jobs one sweep may delete. Bounded for the same reason
#: ``TURN_EVENTS_PRUNE_MAX_TURNS`` is: a backlog drains over successive sweeps
#: rather than in one stall, and the worst case is a number rather than a function
#: of how long the platform has been running.
JOBS_PRUNE_MAX: int = int(_env_num("PLATFORM_JOBS_PRUNE_MAX", 500.0))


def prune_jobs(*, max_age_days: Optional[float] = None,
               budget: Optional[int] = None) -> dict:
    """Delete terminal jobs past the horizon, FILE FIRST. Never raises.

    THE ORDER IS THE CONTRACT: unlink, then DELETE the row. The row is the only
    thing that names the file — the name is 32 hex characters in a flat directory,
    and there is no second index to recover it from — so a row deleted first turns
    its output into garbage nobody can attribute. The reverse ordering leaks
    nothing worse than a row pointing at a file that is already gone, which is a
    state this function tolerates by design (``missing`` in the report).

    AND A FAILED UNLINK KEEPS THE ROW. Measured on this machine: unlinking a file
    another handle holds open raises ``PermissionError [WinError 32]`` and the file
    survives — which on Windows is the ordinary state of a job output something is
    still reading. Delete the row anyway and that live file becomes exactly the
    orphan the ordering above exists to prevent. So the row stays, the sweep
    reports ``unlink_failed``, and the next sweep tries again.

    NON-TERMINAL JOBS ARE NEVER PRUNED, at any age. A ``running`` row older than
    the horizon is not stale, it is a STUCK JOB, and that row is the only evidence
    that it is stuck. They are COUNTED, as ``skipped_active``, rather than passed
    over silently: a register that is quietly refusing to shrink and a register
    with nothing to shrink look identical from the outside.

    Returns ``{"jobs", "files", "missing", "skipped_active", "unlink_failed",
    "capped", "ms"}``, plus ``"error"`` when something failed. ``capped`` means the
    budget ran out and there is more to do next sweep.
    """
    started = time.perf_counter()
    age_days = JOBS_MAX_AGE_DAYS if max_age_days is None else float(max_age_days)
    cap = JOBS_PRUNE_MAX if budget is None else int(budget)
    report: dict = {"jobs": 0, "files": 0, "missing": 0, "skipped_active": 0,
                    "unlink_failed": 0, "capped": False, "ms": 0.0}
    if cap <= 0 or age_days <= 0:
        report["ms"] = round((time.perf_counter() - started) * 1000.0, 3)
        return report
    try:
        cutoff = _now() - (age_days * 86400.0)
        with _lock:
            conn = _connect()
            try:
                # Candidates off ``idx_jobs_age``: ``started_at`` is the indexed
                # column, so the sweep reads a bounded slice of the OLDEST rows
                # instead of the table (0.0258 ms against 0.5712 ms at 10,000 rows,
                # measured — see the index comment in ``_SCHEMA``).
                placeholders = ",".join("?" * len(JOB_TERMINAL_STATUSES))
                cand = conn.execute(
                    f"SELECT id, status, started_at, ended_at, output_path FROM jobs"
                    f" WHERE started_at < ? AND status IN ({placeholders})"
                    f" ORDER BY started_at ASC LIMIT ?",
                    [cutoff, *JOB_TERMINAL_STATUSES, cap]).fetchall()
                # A row being old does not make the JOB old. A job that started
                # before the horizon and then ran for a week has its ``ended_at``
                # on the other side of it, and it is the ENDING retention is about.
                # The re-check is here rather than in the WHERE because
                # ``COALESCE(ended_at, started_at) < ?`` is not sargable against
                # ``idx_jobs_age`` — putting it there would turn the candidate
                # query back into the full scan the index was measured to remove.
                doomed = [r for r in cand
                          if float(r["ended_at"] if r["ended_at"] is not None
                                   else r["started_at"]) < cutoff]
                report["capped"] = len(cand) >= cap

                for r in doomed:
                    out = r["output_path"]
                    if out:
                        if not is_job_output(out):
                            # A path this store could not have written. Refused
                            # rather than unlinked, and THE ROW IS KEPT: deleting
                            # it would destroy the only record of where the bad
                            # value came from, and unlinking it would make this
                            # sweep an arbitrary-file deleter.
                            log.error("job %s names an output outside the job root "
                                      "and was NOT pruned: %r", r["id"], out)
                            report["unlink_failed"] += 1
                            continue
                        try:
                            os.unlink(out)
                            report["files"] += 1
                        except FileNotFoundError:
                            report["missing"] += 1      # already gone: fine
                        except OSError as exc:
                            log.warning("job %s output not unlinked (%s: %s) — the "
                                        "row is KEPT so the file stays findable",
                                        r["id"], type(exc).__name__, exc)
                            report["unlink_failed"] += 1
                            continue
                    conn.execute("DELETE FROM jobs WHERE id = ?", (r["id"],))
                    report["jobs"] += 1

                report["skipped_active"] = int(conn.execute(
                    f"SELECT COUNT(*) FROM jobs WHERE started_at < ? AND status IN "
                    f"({','.join('?' * len(JOB_ACTIVE_STATUSES))})",
                    [cutoff, *JOB_ACTIVE_STATUSES]).fetchone()[0])

                if report["jobs"]:
                    conn.commit()
                    log.info("jobs pruned %d rows / %d files (missing=%d "
                             "unlink_failed=%d skipped_active=%d capped=%s)",
                             report["jobs"], report["files"], report["missing"],
                             report["unlink_failed"], report["skipped_active"],
                             report["capped"])
            except Exception:
                # The shared connection is the one ``append`` writes a TURN
                # through. Never hand it back mid-transaction.
                conn.rollback()
                raise
    except sqlite3.OperationalError as exc:
        # A database that never ran this schema has no table — the same tolerance
        # ``prune_turn_events`` carries, and nothing to report.
        if "no such table" not in str(exc).lower():
            report["error"] = f"{exc.__class__.__name__}: {exc}"
            log.warning("jobs prune failed (%s: %s) — nothing deleted",
                        exc.__class__.__name__, exc)
    except Exception as exc:  # noqa: BLE001 — retention may not break its subject
        report["error"] = f"{exc.__class__.__name__}: {exc}"
        log.warning("jobs prune failed (%s: %s) — nothing deleted",
                    exc.__class__.__name__, exc)
    report["ms"] = round((time.perf_counter() - started) * 1000.0, 3)
    return report
