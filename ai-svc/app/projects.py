"""Server-side persistence for design *projects* (SQLite).

A project is one saved building design + chosen climate, so the app is a connected,
persistent workspace rather than a set of ephemeral sliders. Mirrors conversations.py:
stdlib sqlite3, WAL, a shared lock + singleton connection, schema self-heals on connect.
Shares the same DB file as conversations (settings.DB_PATH).
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Optional

from .settings import settings

_lock = threading.Lock()
_conn: Optional[sqlite3.Connection] = None

_SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    id            TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    building_json TEXT NOT NULL,
    climate_uid   TEXT,
    created_at    REAL NOT NULL,
    updated_at    REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS design_versions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id    TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    version       INTEGER NOT NULL,
    parent_version INTEGER,
    building_json TEXT NOT NULL,
    result_json   TEXT,
    source        TEXT NOT NULL,
    rationale_json TEXT,
    created_at    REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_versions_project ON design_versions(project_id, version);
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
    Path(settings.DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(settings.DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(_SCHEMA)  # idempotent — self-heals on first connect
    conn.commit()
    _conn = conn
    return conn


def init_db() -> None:
    with _lock:
        _connect()


def _row(r: sqlite3.Row) -> dict:
    return {
        "id": r["id"],
        "name": r["name"],
        "building": json.loads(r["building_json"]),
        "climate_uid": r["climate_uid"],
        "created_at": r["created_at"],
        "updated_at": r["updated_at"],
    }


def create(name: str, building: dict, climate_uid: Optional[str]) -> dict:
    pid = uuid.uuid4().hex[:12]
    now = _now()
    with _lock:
        conn = _connect()
        conn.execute(
            "INSERT INTO projects(id, name, building_json, climate_uid, created_at, updated_at) VALUES (?,?,?,?,?,?)",
            (pid, (name or "Untitled project")[:200], json.dumps(building, ensure_ascii=False), climate_uid, now, now),
        )
        conn.commit()
    return {"id": pid, "name": name, "building": building, "climate_uid": climate_uid,
            "created_at": now, "updated_at": now}


def list_all(limit: int = 100) -> list[dict]:
    with _lock:
        conn = _connect()
        rows = conn.execute(
            "SELECT id, name, climate_uid, created_at, updated_at FROM projects ORDER BY updated_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
    # list view omits the (large) building payload
    return [{"id": r["id"], "name": r["name"], "climate_uid": r["climate_uid"],
             "created_at": r["created_at"], "updated_at": r["updated_at"]} for r in rows]


def get(pid: str) -> Optional[dict]:
    with _lock:
        conn = _connect()
        r = conn.execute("SELECT * FROM projects WHERE id = ?", (pid,)).fetchone()
    return _row(r) if r else None


def update(pid: str, *, name: Optional[str] = None, building: Optional[dict] = None,
           climate_uid: Optional[str] = None) -> bool:
    sets, vals = [], []
    if name is not None:
        sets.append("name = ?"); vals.append(name[:200])
    if building is not None:
        sets.append("building_json = ?"); vals.append(json.dumps(building, ensure_ascii=False))
    if climate_uid is not None:
        sets.append("climate_uid = ?"); vals.append(climate_uid)
    if not sets:
        return False
    sets.append("updated_at = ?"); vals.append(_now())
    vals.append(pid)
    with _lock:
        conn = _connect()
        cur = conn.execute(f"UPDATE projects SET {', '.join(sets)} WHERE id = ?", vals)
        conn.commit()
        return cur.rowcount > 0


def delete(pid: str) -> bool:
    with _lock:
        conn = _connect()
        cur = conn.execute("DELETE FROM projects WHERE id = ?", (pid,))
        conn.commit()
        return cur.rowcount > 0


def exists(pid: str) -> bool:
    with _lock:
        conn = _connect()
        r = conn.execute("SELECT 1 FROM projects WHERE id = ?", (pid,)).fetchone()
    return r is not None


def save_version(project_id: str, building: dict, result: Optional[dict] = None,
                 source: str = "user", parent_version: Optional[int] = None,
                 rationale: Optional[str] = None) -> int:
    """Snapshot the current design state as a version row. Returns the version number."""
    with _lock:
        conn = _connect()
        cur = conn.execute(
            "SELECT COALESCE(MAX(version), 0) + 1 FROM design_versions WHERE project_id = ?",
            (project_id,),
        )
        ver = cur.fetchone()[0]
        conn.execute(
            "INSERT INTO design_versions(project_id, version, parent_version, "
            "building_json, result_json, source, rationale_json, created_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (project_id, ver, parent_version,
             json.dumps(building, ensure_ascii=False),
             json.dumps(result, ensure_ascii=False) if result else None,
             source, rationale, _now()),
        )
        conn.commit()
        return ver


def list_versions(project_id: str) -> list[dict]:
    with _lock:
        conn = _connect()
        rows = conn.execute(
            "SELECT version, parent_version, source, created_at, building_json, result_json, rationale_json "
            "FROM design_versions WHERE project_id = ? ORDER BY version DESC LIMIT 100",
            (project_id,),
        ).fetchall()
    return [{"version": r["version"], "parent_version": r["parent_version"],
             "source": r["source"], "created_at": r["created_at"],
             "building": json.loads(r["building_json"]),
             "result": json.loads(r["result_json"]) if r["result_json"] else None,
             "rationale": r["rationale_json"]}
            for r in rows]


def decision_graph(project_id: str) -> dict:
    """Return a DAG of design decisions: nodes are versions, edges are parent→child
    with rationale."""
    with _lock:
        conn = _connect()
        rows = conn.execute(
            "SELECT version, parent_version, source, created_at, building_json, "
            "result_json, rationale_json "
            "FROM design_versions WHERE project_id = ? ORDER BY version ASC",
            (project_id,),
        ).fetchall()
    nodes = []
    edges = []
    for r in rows:
        b = json.loads(r["building_json"])
        res = json.loads(r["result_json"]) if r["result_json"] else None
        heating = (res or {}).get("specific_heating_demand_kwh_m2") if res else None
        nodes.append({
            "version": r["version"], "source": r["source"],
            "created_at": r["created_at"], "heating": heating,
            "rationale": r["rationale_json"],
        })
        if r["parent_version"] is not None:
            edges.append({
                "from": r["parent_version"], "to": r["version"],
                "rationale": r["rationale_json"],
            })
    return {"nodes": nodes, "edges": edges}


def restore_version(project_id: str, version: int) -> Optional[dict]:
    """Roll back to a previous design version. Returns the building dict or None."""
    with _lock:
        conn = _connect()
        r = conn.execute(
            "SELECT building_json FROM design_versions WHERE project_id = ? AND version = ?",
            (project_id, version),
        ).fetchone()
        if not r:
            return None
        building = json.loads(r["building_json"])
        conn.execute(
            "UPDATE projects SET building_json = ?, updated_at = ? WHERE id = ?",
            (json.dumps(building, ensure_ascii=False), _now(), project_id),
        )
        conn.commit()
        return building
