"""
Error telemetry — records upload, import, export, engine, and optimizer failures
to a SQLite table for operational visibility.

No external service needed.  The table lives in the same SQLite database as
conversations and projects.  Logged failures are queryable via a summary endpoint.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Optional

from .settings import settings

# ── constants ────────────────────────────────────────────────────────────────────
_TABLE = "error_telemetry"
_CATEGORIES = ("upload", "import", "export", "engine", "optimizer")
_RETENTION_DAYS = 90  # auto-purge records older than this

_lock = threading.Lock()


def _db_path() -> str:
    # Same file, same guard as the other stores.  ``telemetry`` was the one store
    # that never asked.  It has no cached ``_conn`` to guard at the way
    # ``conversations``/``memory``/``projects``/``workspace``/``phpp_projects`` do —
    # it opens a fresh connection per call, in five places — and ``_db_path`` is the
    # single chokepoint all five go through.  (``phpp_graph_store`` is the other
    # un-guarded store and stays that way ON PURPOSE: see the note above
    # ``conversations.PRODUCTION_DB_PATH`` — refusing there would turn 5 real
    # assertions in ``test_phpp_graph_levers.py`` into skips.  Nothing reads
    # telemetry that way.)  See conversations.guard_production_db.
    from . import conversations as _conversations  # local: never a cycle
    _conversations.guard_production_db(settings.DB_PATH)
    return settings.DB_PATH


# ── init ─────────────────────────────────────────────────────────────────────────

def init_db() -> None:
    """Create the error_telemetry table if it does not exist."""
    db_path = _db_path()
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {_TABLE} (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                category TEXT NOT NULL CHECK(category IN {str(_CATEGORIES)}),
                file_type TEXT DEFAULT '',
                error_message TEXT NOT NULL DEFAULT '',
                error_traceback TEXT DEFAULT '',
                file_size INTEGER,
                timestamp REAL NOT NULL DEFAULT (CAST(strftime('%s','now') AS REAL))
            )
            """
        )
        conn.execute(
            f"CREATE INDEX IF NOT EXISTS idx_{_TABLE}_category ON {_TABLE}(category)"
        )
        conn.execute(
            f"CREATE INDEX IF NOT EXISTS idx_{_TABLE}_timestamp ON {_TABLE}(timestamp)"
        )
        conn.commit()


# ── log failure ──────────────────────────────────────────────────────────────────

def log_failure(
    category: str,
    error_message: str = "",
    *,
    file_type: str = "",
    file_size: Optional[int] = None,
    error_traceback: str = "",
) -> int:
    """Record an error in the telemetry table.

    *category* must be one of: upload, import, export, engine, optimizer.
    Returns the row id of the inserted record.
    """
    if category not in _CATEGORIES:
        raise ValueError(f"Unknown category '{category}'. Must be one of {_CATEGORIES}")

    db_path = _db_path()
    now = time.time()

    def _insert() -> int:
        with sqlite3.connect(db_path) as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            cur = conn.execute(
                f"INSERT INTO {_TABLE} (category, file_type, error_message, error_traceback, file_size, timestamp) "
                f"VALUES (?, ?, ?, ?, ?, ?)",
                (category, file_type, str(error_message)[:1000], str(error_traceback)[:5000], file_size, now),
            )
            conn.commit()
            return cur.lastrowid

    with _lock:
        return _insert()


def log_failure_async_safe(
    category: str,
    error_message: str = "",
    *,
    file_type: str = "",
    file_size: Optional[int] = None,
    error_traceback: str = "",
) -> Optional[int]:
    """Same as log_failure but never raises — safe to call from any context."""
    try:
        return log_failure(
            category=category,
            error_message=error_message,
            file_type=file_type,
            file_size=file_size,
            error_traceback=error_traceback,
        )
    except Exception:
        return None


# ── query ────────────────────────────────────────────────────────────────────────

def get_recent_errors(
    category: Optional[str] = None,
    limit: int = 50,
    hours: int = 24,
) -> list[dict]:
    """Return recent error records, optionally filtered by *category*.

    *hours* controls the lookback window.  *limit* caps the result size.
    """
    db_path = _db_path()
    since = time.time() - hours * 3600

    params: list = [since]
    where = "WHERE timestamp >= ?"
    if category and category in _CATEGORIES:
        where += " AND category = ?"
        params.append(category)

    try:
        with sqlite3.connect(db_path) as conn:
            conn.row_factory = sqlite3.Row
            cur = conn.execute(
                f"SELECT id, category, file_type, error_message, file_size, timestamp "
                f"FROM {_TABLE} {where} ORDER BY timestamp DESC LIMIT ?",
                params + [limit],
            )
            rows = cur.fetchall()
    except sqlite3.OperationalError:
        return []

    return [dict(r) for r in rows]


def get_error_summary(hours: int = 24) -> dict:
    """Return a count of failures by category within the last *hours* hours."""
    db_path = _db_path()
    since = time.time() - hours * 3600

    try:
        with sqlite3.connect(db_path) as conn:
            cur = conn.execute(
                f"SELECT category, COUNT(*) as cnt FROM {_TABLE} "
                f"WHERE timestamp >= ? GROUP BY category ORDER BY cnt DESC",
                (since,),
            )
            rows = cur.fetchall()
    except sqlite3.OperationalError:
        return {"total": 0, "by_category": {}, "period_hours": hours}

    by_cat = {row[0]: row[1] for row in rows}
    return {
        "total": sum(by_cat.values()),
        "by_category": by_cat,
        "period_hours": hours,
    }


# ── maintenance ──────────────────────────────────────────────────────────────────

def purge_old_records() -> int:
    """Delete records older than _RETENTION_DAYS.  Returns count of deleted rows."""
    db_path = _db_path()
    cutoff = time.time() - _RETENTION_DAYS * 86400

    try:
        with sqlite3.connect(db_path) as conn:
            cur = conn.execute(
                f"DELETE FROM {_TABLE} WHERE timestamp < ?", (cutoff,)
            )
            conn.commit()
            return cur.rowcount
    except sqlite3.OperationalError:
        return 0


# NO ``init_db()`` AT IMPORT — and it must not come back.
#
# A call to ``init_db()`` stood here, wrapped in ``try/except Exception: pass``
# and commented "ensure the table exists at import time (idempotent)".  Idempotent
# it was; harmless it was not.  Measured 2026-08-29 with ``PLATFORM_DB_PATH`` pointed at
# a path that did not exist:
#
#     exists BEFORE `import app.telemetry` : False
#     exists AFTER                          : True
#     tables created by the import          : ['error_telemetry', 'sqlite_sequence']
#
#     pytest tests/test_telemetry.py --collect-only -q
#     exists before collection: no  ->  exists after: yes
#
# An import runs during pytest COLLECTION, before any function-scoped fixture
# exists, so ``conftest._isolate_state`` cannot repoint ``settings.DB_PATH`` in
# time — its own comment ("telemetry re-reads settings.DB_PATH per call") is true
# of every function in this module and was false of exactly this line.  The write
# therefore landed in whatever ``DB_PATH`` was at import: the production database.
# A spy on ``sqlite3.connect`` across the whole ``import app.main`` chain found
# ONE connection, and it was this line.
#
# What it cost was a ``CREATE TABLE IF NOT EXISTS``, a ``PRAGMA journal_mode=WAL``
# and the file itself if absent — not rows.  But it is the same mechanism as the
# incident that put 17 rows into the live ``uploads`` table, and it is the reason
# a bare ``--collect-only`` touched production at all.
#
# Nothing needs the table at import.  ``main``'s lifespan calls ``init_db()`` on
# every server start, and the tests that need it call it in their fixture.
#
# ``tests/test_telemetry.py::test_importing_telemetry_creates_no_database`` and
# ``::test_collecting_the_telemetry_tests_creates_no_database`` go red if it returns.
