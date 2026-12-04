"""Projects: the workbook a conversation is about, recognised by its content.

Until now a workbook was attached to a *turn*. Ask a second question in a new
thread and you re-uploaded the same file; the platform had no idea it had seen it
before. Count ``ai-svc/data/uploads`` on this machine and that shows up as 26
copies of ``034_PHPP_EN_V10.6_easyPH_New2.2_FloraWindows.xlsx`` and 20 of
``PHPP_EN_V10.6_Variants_AKTUELL.xlsx`` — 46 files describing two buildings.

A **project** is what those rows were trying to say: a user attaches a PHPP
workbook, the system recognises it, and every conversation in that project
reaches that workbook's graph without re-attaching anything. Attaching a *set*
of two or three workbooks is a different project — one that reasons across them.
On disk every graph stays independent (``phpp_graph_store`` keys them by content
sha256); a project **combines** graphs, it never merges them.

Recognition is not a guess. ``phpp_brain._content_key`` is the sha256 of the file
bytes and the graph store writes the compiled graph under that same hash, so
"have I seen this workbook before?" is a lookup. A project's ``fingerprint`` is
the sha256 of its members' sorted content shas, which makes the two rules fall
out of one column:

* the same workbook re-uploaded under a new ``file_id`` has the same sha, so it
  has the same fingerprint, so it lands in the SAME project;
* ``[A, B]`` and ``[B, A]`` sort to the same string, so a set is a set.

``UNIQUE(owner, fingerprint)`` puts that rule in the **database** rather than in
a lookup: two simultaneous uploads of one workbook cannot race into two projects,
because the second INSERT loses and re-reads the winner. And it is ``(owner,
fingerprint)``, not ``fingerprint`` — two people who happen to own the same
workbook get two projects and never see each other's.

NOTE the table name. ``app/projects.py`` is a DIFFERENT concept — saved building
designs from the pre-rebuild studio, still routed — and owns the table
``projects``. This module owns ``projects_phpp`` and touches nothing of its.

Scope limit, deliberate: this module answers "which workbooks does this
conversation reach". The agent loop still grounds on ONE primary workbook per
turn; a multi-file project passes the first as primary and the rest as context.
Full multi-graph reasoning inside a single turn is a later unit.
"""
from __future__ import annotations

import hashlib
import logging
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Optional

from . import conversations, identity, sqlite_store
from .settings import settings

log = logging.getLogger(__name__)

_lock = threading.Lock()
_conn: Optional[sqlite3.Connection] = None

#: A project name is a label, not a document. Same cap as a conversation title.
NAME_MAX = 200

_SCHEMA = """
CREATE TABLE IF NOT EXISTS projects_phpp (
    id          TEXT PRIMARY KEY,
    owner       TEXT NOT NULL,
    name        TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    created_at  REAL NOT NULL,
    updated_at  REAL NOT NULL,
    UNIQUE(owner, fingerprint)
);
CREATE INDEX IF NOT EXISTS idx_projects_phpp_owner ON projects_phpp(owner, updated_at DESC);
CREATE TABLE IF NOT EXISTS project_files (
    project_id  TEXT NOT NULL REFERENCES projects_phpp(id) ON DELETE CASCADE,
    file_id     TEXT NOT NULL,
    content_sha TEXT NOT NULL,
    filename    TEXT NOT NULL DEFAULT '',
    added_at    REAL NOT NULL,
    PRIMARY KEY (project_id, file_id)
);
CREATE INDEX IF NOT EXISTS idx_project_files_sha ON project_files(content_sha);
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
    conversations.guard_production_db(settings.DB_PATH)
    # The pragmas are stated, not defaulted — see app/sqlite_store.py. The guard
    # above stays here: it has to run before the mkdir this call performs.
    conn = sqlite_store.connect(
        settings.DB_PATH,
        check_same_thread=False,
        busy_timeout_ms=10000,   # fail fast on lock, never hang
        journal_mode="WAL",
        foreign_keys=True,       # project_files rides the CASCADE
    )
    conn.executescript(_SCHEMA)                # idempotent — self-heals on first connect
    conn.commit()
    _conn = conn
    return conn


def init_db() -> None:
    """Ensure the store exists. Idempotent; called at startup.

    There is no ``_migrate_*`` here on purpose: both tables are new, so
    ``CREATE TABLE IF NOT EXISTS`` is the whole story and there is nothing in the
    wild to migrate FROM. The two columns this module writes that it does not own
    — ``conversations.project_id`` and ``uploads.content_sha`` — are migrated by
    ``conversations.init_db``, which is called here rather than assumed, so a
    caller cannot get the startup order wrong and end up with a project that
    cannot attach a conversation.
    """
    try:
        conversations.init_db()
    except Exception as exc:  # noqa: BLE001 — a failed migration must not block startup
        log.error("conversations.init_db FAILED from phpp_projects (%s: %s) — projects "
                  "will still resolve, but attaching a conversation to one needs "
                  "conversations.project_id and will fail until it is fixed",
                  type(exc).__name__, exc)
    with _lock:
        _connect()


# ── the fingerprint: what makes one workbook one project ─────────────────────

def fingerprint_of(content_shas: list[str]) -> str:
    """The identity of a *set* of workbooks: sha256 of the sorted shas, "\\n"-joined.

    Sorted, and de-duplicated, so ``[A, B]`` and ``[B, A]`` are one project and
    attaching the same workbook twice (two ``file_id``s, one file) is still one
    workbook. Empty in → empty out; ``resolve`` refuses that case rather than
    creating a project nothing identifies.
    """
    keys = sorted({str(s or "").strip().lower() for s in (content_shas or [])
                   if str(s or "").strip()})
    if not keys:
        return ""
    return hashlib.sha256("\n".join(keys).encode("utf-8")).hexdigest()


def _clean_files(files: list[dict]) -> list[dict]:
    """``[{file_id, content_sha, filename}]`` keeping only entries that name a file
    AND its content. A row without a sha cannot be recognised on re-upload, so it
    is not a project member — it is a file we failed to hash."""
    out: list[dict] = []
    seen: set[str] = set()
    for f in files or []:
        if not isinstance(f, dict):
            continue
        sha = str(f.get("content_sha") or "").strip().lower()
        fid = str(f.get("file_id") or "").strip()
        if not sha or not fid or sha in seen:
            continue
        seen.add(sha)
        out.append({"file_id": fid, "content_sha": sha,
                    "filename": str(f.get("filename") or "")[:400]})
    return out


def _default_name(entries: list[dict]) -> str:
    """A project is named after its workbook — the name the user recognises."""
    stems = [Path(e["filename"]).stem.strip() for e in entries if e["filename"].strip()]
    stems = [s for s in stems if s]
    if not stems:
        return "PHPP project"
    return " + ".join(stems)[:NAME_MAX]


def _resolve_owner(owner: Optional[str]) -> str:
    """``None`` → the single-owner identity, mirroring ``conversations.create``.
    A project always belongs to somebody; "nobody" is not a bucket."""
    if owner is None:
        return identity.normalise(getattr(settings, "DEFAULT_OWNER", "local")) or "local"
    return identity.normalise(owner)


def _owner_clause(owner: Optional[str]) -> tuple[str, list]:
    """``(sql_fragment, params)`` scoping a query to ``owner``; ``None`` = unscoped.
    Same contract as ``conversations._owner_clause`` — internal callers rely on it."""
    if owner is None:
        return "", []
    return " AND owner = ?", [identity.normalise(owner)]


def _row_to_project(r: sqlite3.Row) -> dict:
    return {
        "id": r["id"],
        "owner": r["owner"],
        "name": r["name"],
        "fingerprint": r["fingerprint"],
        "created_at": r["created_at"],
        "updated_at": r["updated_at"],
    }


def _files(conn: sqlite3.Connection, pid: str) -> list[dict]:
    rows = conn.execute(
        "SELECT file_id, content_sha, filename, added_at FROM project_files "
        "WHERE project_id = ? ORDER BY added_at ASC, file_id ASC", (pid,)).fetchall()
    return [dict(r) for r in rows]


def _find(conn: sqlite3.Connection, owner: str, fingerprint: str) -> Optional[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM projects_phpp WHERE owner = ? AND fingerprint = ?",
        (owner, fingerprint)).fetchone()


def _by_id(conn: sqlite3.Connection, pid: str, owner: Optional[str] = None) -> Optional[sqlite3.Row]:
    clause, params = _owner_clause(owner)
    return conn.execute(f"SELECT * FROM projects_phpp WHERE id = ?{clause}",
                        [pid] + params).fetchone()


def _conversation_count(conn: sqlite3.Connection, pid: str) -> int:
    try:
        r = conn.execute("SELECT COUNT(*) AS n FROM conversations WHERE project_id = ?",
                         (pid,)).fetchone()
    except sqlite3.OperationalError:
        # A database whose `conversations.project_id` migration never ran: no
        # conversation can be attached, so zero is the true answer, not an error.
        return 0
    return int(r["n"] if r else 0)


def _sync_files(conn: sqlite3.Connection, pid: str, entries: list[dict], now: float) -> None:
    """One row per *content sha*, pointing at the newest upload of that content.

    A re-upload produces a new ``file_id`` for the same bytes. Adding a row per
    upload would have made one project list the same workbook 26 times, and the
    row must name a file that is still on disk — the newest one is the one the
    user just attached. ``added_at`` is NOT refreshed: it records when this
    workbook joined the project, and re-pointing is not a new join.
    """
    for e in entries:
        row = conn.execute(
            "SELECT file_id, filename FROM project_files WHERE project_id = ? AND content_sha = ?",
            (pid, e["content_sha"])).fetchone()
        if row is None:
            conn.execute(
                "INSERT OR IGNORE INTO project_files(project_id, file_id, content_sha, "
                "filename, added_at) VALUES (?,?,?,?,?)",
                (pid, e["file_id"], e["content_sha"], e["filename"], now))
        elif row["file_id"] != e["file_id"]:
            try:
                conn.execute(
                    "UPDATE project_files SET file_id = ?, filename = ? "
                    "WHERE project_id = ? AND content_sha = ?",
                    (e["file_id"], e["filename"] or row["filename"], pid, e["content_sha"]))
            except sqlite3.IntegrityError as exc:
                # The new file_id is already a member under another sha — impossible
                # for real uploads (one id, one file), so keep the row we have.
                log.warning("project %s keeps file %s for sha %s: %s",
                            pid, row["file_id"], e["content_sha"][:12], exc)


def resolve(owner: Optional[str], files: list[dict], name_hint: str = "") -> dict:
    """The dedup entry point: the project these workbooks belong to.

    ``files`` is ``[{"file_id", "content_sha", "filename"}]``. Returns
    ``{"project": {...with "files"...}, "created": bool}``. Re-attaching a
    workbook that already has a project returns that project with
    ``created: False`` — the conversation joins it, a second project is never
    made.

    ``name_hint`` names a project only when one is being created. Re-attaching
    never renames: the name is the user's, and a filename that happens to differ
    on the second upload must not overwrite what they called it.

    Raises ``ValueError`` when no entry carries a content sha: a project is
    defined by the workbooks in it, and one that nothing identifies could never
    be found again. Callers on the upload path must treat that as "no project",
    never as a failed upload.
    """
    who = _resolve_owner(owner)
    entries = _clean_files(files)
    if not entries:
        raise ValueError("resolve() needs at least one file with a content_sha — "
                         "a project is identified by the workbooks in it")
    fingerprint = fingerprint_of([e["content_sha"] for e in entries])
    name = (str(name_hint or "").strip() or _default_name(entries))[:NAME_MAX]
    now = _now()

    with _lock:
        conn = _connect()
        created = False
        row = _find(conn, who, fingerprint)
        if row is None:
            pid = uuid.uuid4().hex[:12]
            try:
                conn.execute(
                    "INSERT INTO projects_phpp(id, owner, name, fingerprint, created_at, "
                    "updated_at) VALUES (?,?,?,?,?,?)",
                    (pid, who, name, fingerprint, now, now))
                created = True
            except sqlite3.IntegrityError:
                # UNIQUE(owner, fingerprint) fired: another writer registered this
                # same workbook between our SELECT and this INSERT. The database is
                # what enforces "one workbook, one project" — a lookup alone would
                # have let two simultaneous uploads race into two projects. Re-read
                # the winner and join it.
                conn.rollback()
            row = _find(conn, who, fingerprint)
            if row is None:                      # neither our INSERT nor a winner
                conn.rollback()
                raise RuntimeError(
                    f"project for fingerprint {fingerprint[:12]} could not be created "
                    "or read back")
        pid = row["id"]
        _sync_files(conn, pid, entries, now)
        conn.execute("UPDATE projects_phpp SET updated_at = ? WHERE id = ?", (now, pid))
        conn.commit()
        project = _row_to_project(_by_id(conn, pid))
        project["files"] = _files(conn, pid)
        project["conversation_count"] = _conversation_count(conn, pid)
    return {"project": project, "created": created}


def get(pid: str, owner: Optional[str] = None) -> Optional[dict]:
    """One project with its files, or ``None`` — including when it is somebody
    else's, which is why the route can answer 404 rather than filter a row out."""
    with _lock:
        conn = _connect()
        r = _by_id(conn, pid, owner)
        if not r:
            return None
        project = _row_to_project(r)
        project["files"] = _files(conn, pid)
        project["conversation_count"] = _conversation_count(conn, pid)
    return project


def list_for(owner: Optional[str], limit: int = 100) -> list[dict]:
    """This owner's projects, most recently touched first."""
    clause, params = _owner_clause(owner)
    with _lock:
        conn = _connect()
        rows = conn.execute(
            f"SELECT * FROM projects_phpp WHERE 1=1{clause} ORDER BY updated_at DESC LIMIT ?",
            params + [max(1, min(int(limit), 500))]).fetchall()
        out = []
        for r in rows:
            project = _row_to_project(r)
            project["files"] = _files(conn, r["id"])
            project["conversation_count"] = _conversation_count(conn, r["id"])
            out.append(project)
    return out


def files_of(pid: str, owner: Optional[str] = None) -> list[dict]:
    """The workbooks this project reaches. Empty for a project this owner cannot see."""
    with _lock:
        conn = _connect()
        if _by_id(conn, pid, owner) is None:
            return []
        return _files(conn, pid)


def rename(pid: str, name: str, owner: Optional[str] = None) -> bool:
    clause, params = _owner_clause(owner)
    with _lock:
        conn = _connect()
        cur = conn.execute(
            f"UPDATE projects_phpp SET name = ?, updated_at = ? WHERE id = ?{clause}",
            [str(name or "").strip()[:NAME_MAX] or "PHPP project", _now(), pid] + params)
        conn.commit()
        return cur.rowcount > 0


def delete(pid: str, owner: Optional[str] = None) -> bool:
    """Delete a project. ``project_files`` rides the CASCADE; conversations are
    **detached** (``project_id`` → NULL), never deleted — the thread is the user's
    work, the project is only what it was about. The count of detached threads
    comes from ``conversations.search_conversations(project_id=pid)`` *before*
    this call, which is what the route reports.
    """
    clause, params = _owner_clause(owner)
    with _lock:
        conn = _connect()
        if _by_id(conn, pid, owner) is None:
            return False
        try:
            conn.execute("UPDATE conversations SET project_id = NULL WHERE project_id = ?",
                         (pid,))
        except sqlite3.OperationalError as exc:
            # No project_id column (migration never ran): nothing can be attached,
            # so there is nothing to detach. Delete anyway — a project the user
            # asked to remove must go.
            log.error("could not detach conversations from project %s (%s) — deleting "
                      "the project regardless; a dangling project_id resolves to "
                      "'no project', never to another one", pid, exc)
        cur = conn.execute(f"DELETE FROM projects_phpp WHERE id = ?{clause}", [pid] + params)
        conn.commit()
        return cur.rowcount > 0


# ── conversations ↔ projects ─────────────────────────────────────────────────

def project_of_conversation(cid: str) -> Optional[dict]:
    """The project a conversation belongs to, or ``None`` for a loose thread.

    Not owner-scoped: the caller already established whose conversation this is
    (``conversations.get(cid, owner=...)``), and asking again here would only
    invent a second answer to the same question.
    """
    with _lock:
        conn = _connect()
        try:
            r = conn.execute("SELECT project_id FROM conversations WHERE id = ?",
                             (cid,)).fetchone()
        except sqlite3.OperationalError:
            return None      # legacy database: no thread can belong to a project
    if not r or not r["project_id"]:
        return None
    return get(r["project_id"])


def attach_conversation(cid: str, pid: str, owner: Optional[str] = None) -> bool:
    """Point a conversation at a project. False when either is not this owner's —
    attaching somebody else's thread to my project must not be possible."""
    if get(pid, owner) is None:
        return False
    clause, params = _owner_clause(owner)
    with _lock:
        conn = _connect()
        try:
            cur = conn.execute(
                f"UPDATE conversations SET project_id = ? WHERE id = ?{clause}",
                [pid, cid] + params)
        except sqlite3.OperationalError as exc:
            log.error("could not attach conversation %s to project %s (%s) — run "
                      "conversations.init_db on %s", cid, pid, exc, settings.DB_PATH)
            conn.rollback()
            return False
        conn.commit()
        return cur.rowcount > 0
