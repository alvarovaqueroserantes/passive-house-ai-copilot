"""Durable external knowledge for future agent sessions.

This store is separate from the BODYE corpus and from short conversational memory.
Knowledge is source-backed, owner-scoped where appropriate, and remains a
candidate until an operator or an explicit workflow approves it.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterable

from . import sqlite_store
from .settings import settings

_lock = threading.Lock()
_conn: sqlite3.Connection | None = None
SCOPES = ("global", "owner", "project")
STATUSES = ("candidate", "approved", "rejected")
_OBSERVATION_MAX_CHARS = 50_000
_OBSERVATION_TTL_S = 24 * 60 * 60


class KnowledgeValidationError(ValueError):
    """A correctable write refusal, not an unavailable search provider.

    Remains a ValueError for callers of the store; tool callers also receive the
    existing evidence code and a remedy specific to this knowledge operation.
    """

    def __init__(self, message: str, *, guidance: str, code: str = "VALUE_INVALID"):
        super().__init__(message)
        self.code = code
        self.guidance = guidance


_SCHEMA = """
CREATE TABLE IF NOT EXISTS web_knowledge_sources (
    id TEXT PRIMARY KEY,
    owner TEXT NOT NULL,
    project_id TEXT,
    scope TEXT NOT NULL CHECK(scope IN ('global','owner','project')),
    status TEXT NOT NULL CHECK(status IN ('candidate','approved','rejected')),
    url TEXT NOT NULL,
    canonical_url TEXT NOT NULL,
    domain TEXT NOT NULL,
    title TEXT NOT NULL,
    source_type TEXT NOT NULL,
    terms_status TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    UNIQUE(canonical_url, content_hash, owner, scope, project_id)
);
CREATE TABLE IF NOT EXISTS web_knowledge_chunks (
    id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL REFERENCES web_knowledge_sources(id) ON DELETE CASCADE,
    text TEXT NOT NULL,
    section TEXT,
    page INTEGER,
    content_hash TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_web_knowledge_source_scope
    ON web_knowledge_sources(scope, status, owner, project_id);
CREATE INDEX IF NOT EXISTS idx_web_knowledge_chunk_source
    ON web_knowledge_chunks(source_id);
CREATE TABLE IF NOT EXISTS web_search_cache (
    cache_key TEXT PRIMARY KEY,
    provider TEXT NOT NULL,
    query TEXT NOT NULL,
    domains_json TEXT NOT NULL,
    results_json TEXT NOT NULL,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_web_search_cache_expiry
    ON web_search_cache(expires_at);
CREATE TABLE IF NOT EXISTS web_knowledge_observations (
    id TEXT PRIMARY KEY,
    owner TEXT NOT NULL,
    conversation_id TEXT NOT NULL,
    project_id TEXT,
    requested_url TEXT NOT NULL,
    url TEXT NOT NULL,
    canonical_url TEXT NOT NULL,
    domain TEXT NOT NULL,
    title TEXT NOT NULL,
    text TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    retrieved_at TEXT NOT NULL,
    source_type TEXT NOT NULL,
    terms_status TEXT NOT NULL,
    extractor_version TEXT NOT NULL,
    truncated INTEGER NOT NULL,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    revoked_at REAL
);
CREATE TABLE IF NOT EXISTS web_knowledge_save_intents (
    id TEXT PRIMARY KEY,
    idempotency_key TEXT NOT NULL UNIQUE,
    observation_id TEXT NOT NULL REFERENCES web_knowledge_observations(id),
    owner TEXT NOT NULL,
    conversation_id TEXT NOT NULL,
    project_id TEXT,
    scope TEXT NOT NULL CHECK(scope IN ('global','owner','project')),
    intent_version TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('pending','confirmed','cancelled','expired','revoked')),
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    confirmed_at REAL,
    source_id TEXT REFERENCES web_knowledge_sources(id) ON DELETE SET NULL,
    chunk_id TEXT REFERENCES web_knowledge_chunks(id) ON DELETE SET NULL,
    created_source INTEGER
);
CREATE INDEX IF NOT EXISTS idx_web_knowledge_intent_context
    ON web_knowledge_save_intents(owner, conversation_id, project_id, created_at);
CREATE INDEX IF NOT EXISTS idx_web_knowledge_intent_source
    ON web_knowledge_save_intents(source_id);
CREATE INDEX IF NOT EXISTS idx_web_knowledge_observation_expiry
    ON web_knowledge_observations(expires_at);
"""


def _now() -> float:
    return time.time()


def _connect() -> sqlite3.Connection:
    global _conn
    if _conn is not None:
        return _conn
    from . import conversations
    conversations.guard_production_db(settings.DB_PATH)
    conn = sqlite_store.connect(settings.DB_PATH, check_same_thread=False,
                                busy_timeout_ms=10000, journal_mode="WAL",
                                foreign_keys=True)
    conn.executescript(_SCHEMA)
    conn.commit()
    _conn = conn
    return conn


def init_db() -> None:
    with _lock:
        _connect()


def _unavailable() -> KnowledgeValidationError:
    return KnowledgeValidationError(
        "Knowledge observation or save request is unavailable.", code="NOT_OBSERVED",
        guidance="Use web_open to open the source again and prepare a new save request; unavailable or expired requests cannot be confirmed.",
    )


def _require_context(*, owner: str, conversation_id: str, project_id: str | None) -> None:
    if not isinstance(owner, str) or not owner.strip():
        raise KnowledgeValidationError(
            "knowledge saving requires an authenticated owner", code="OWNER_SCOPE",
            guidance="Use an authenticated session before saving knowledge; the owner must come from trusted context.",
        )
    if not isinstance(conversation_id, str) or not conversation_id.strip():
        raise _unavailable()
    if project_id is not None and (not isinstance(project_id, str) or not project_id.strip()):
        raise _unavailable()


def validate_context(*, owner: str, conversation_id: str, project_id: str | None) -> None:
    """Caller-invoked ownership check before egress, enqueue and confirmation.

    The store APIs still enforce the exact immutable observation/intent binding.
    This independent check verifies the conversation's *current* DB authority;
    callers repeat it after long-running fetches or before background execution.
    """
    _require_context(owner=owner, conversation_id=conversation_id, project_id=project_id)
    from . import conversations, phpp_projects
    conversation = conversations.get(conversation_id, owner=owner)
    if (not conversation or conversation.get("owner") != owner
            or conversation.get("project_id") != project_id):
        raise _unavailable()
    if project_id is not None:
        project = phpp_projects.get(project_id, owner=owner)
        if not project or project.get("owner") != owner:
            raise _unavailable()


def _validate_current_context_sql(conn, *, owner, conversation_id, project_id):
    """Recheck authorization inside the same write transaction as confirmation."""
    try:
        conversation = conn.execute(
            "SELECT project_id FROM conversations WHERE id=? AND owner=?", (conversation_id, owner),
        ).fetchone()
        if not conversation or conversation["project_id"] != project_id:
            raise _unavailable()
        if project_id is not None and not conn.execute(
            "SELECT id FROM projects_phpp WHERE id=? AND owner=?", (project_id, owner),
        ).fetchone():
            raise _unavailable()
    except sqlite3.OperationalError as exc:
        raise _unavailable() from exc


@contextmanager
def _write_transaction():
    """One atomic writer, including other processes using this SQLite file."""
    with _lock:
        conn = _connect()
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            yield conn


def _cleanup_pending(conn: sqlite3.Connection, now: float) -> None:
    conn.execute(
        "UPDATE web_knowledge_save_intents SET state='expired' "
        "WHERE state='pending' AND expires_at<=?", (now,),
    )
    # Keep confirmed evidence independent of the observation's preparation TTL.
    # Metadata/tombstones remain so replay cannot recreate a cancelled write.
    conn.execute(
        "UPDATE web_knowledge_observations SET text='' "
        "WHERE (expires_at<=? OR revoked_at IS NOT NULL) AND NOT EXISTS "
        "(SELECT 1 FROM web_knowledge_save_intents i "
        "WHERE i.observation_id=web_knowledge_observations.id AND i.state='confirmed')", (now,),
    )


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=False).encode("utf-8")).hexdigest()


def _version(observation: sqlite3.Row, scope: str) -> str:
    return _digest({
        "contract": "observed-knowledge-save-v1", "scope": scope,
        **{key: observation[key] for key in (
            "id", "owner", "conversation_id", "project_id", "requested_url", "url",
            "canonical_url", "domain", "title", "content_hash", "retrieved_at",
            "source_type", "terms_status", "extractor_version", "truncated", "expires_at",
        )},
    })


def _observation_for(conn, observation_id, *, owner, conversation_id, project_id):
    return conn.execute(
        "SELECT * FROM web_knowledge_observations WHERE id=? AND owner=? "
        "AND conversation_id=? AND project_id IS ?",
        (observation_id, owner, conversation_id, project_id),
    ).fetchone()


def _intent_for(conn, intent_id, *, owner, conversation_id, project_id):
    return conn.execute(
        "SELECT * FROM web_knowledge_save_intents WHERE id=? AND owner=? "
        "AND conversation_id=? AND project_id IS ?",
        (intent_id, owner, conversation_id, project_id),
    ).fetchone()


def _observation_metadata(row) -> dict[str, Any]:
    return {
        "observation_id": row["id"],
        **{key: row[key] for key in (
            "url", "title", "content_hash", "retrieved_at", "source_type",
            "terms_status", "extractor_version", "expires_at",
        )},
        "truncated": bool(row["truncated"]),
    }


def record_observation(*, owner: str, conversation_id: str, project_id: str | None,
                       page: dict, requested_url: str | None = None,
                       extractor_version: str = "web-open-v1") -> dict[str, Any]:
    """Record a trusted fetch result, never a model-authored page or search snippet.

    This internal API is called only after URL/DNS/fetch policy succeeds. Hashes
    are computed here over the exact bounded bytes; supplied hashes are ignored.
    It neither creates searchable knowledge nor indexes a vector.
    """
    _require_context(owner=owner, conversation_id=conversation_id, project_id=project_id)
    if not isinstance(page, dict) or not isinstance(page.get("text"), str) or not page["text"].strip():
        raise KnowledgeValidationError("Fetched source text is required.",
                                       guidance="Open a source with readable text before preparing a save.")
    from .web_search import validate_web_url, WebSearchError
    try:
        url = validate_web_url(page.get("url") or "")
        requested = validate_web_url(requested_url or url.original)
    except WebSearchError as exc:
        raise KnowledgeValidationError(str(exc), guidance="Open a valid public source URL.") from exc
    text = page["text"][:_OBSERVATION_MAX_CHARS]
    now = _now()
    observation_id = str(uuid.uuid4())
    with _write_transaction() as conn:
        _cleanup_pending(conn, now)
        conn.execute(
            """INSERT INTO web_knowledge_observations
               (id,owner,conversation_id,project_id,requested_url,url,canonical_url,domain,
                title,text,content_hash,retrieved_at,source_type,terms_status,extractor_version,
                truncated,created_at,expires_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (observation_id, owner, conversation_id, project_id, requested.original,
             url.original, url.canonical, url.domain, str(page.get("title") or url.domain)[:1000],
             text, hashlib.sha256(text.encode("utf-8")).hexdigest(),
             str(page.get("retrieved_at") or datetime.fromtimestamp(now, timezone.utc).isoformat())[:80],
             str(page.get("source_type") or page.get("document_type") or "web_page")[:100],
             str(page.get("terms_status") or "unknown")[:100], str(extractor_version)[:100],
             int(bool(page.get("truncated")) or len(page["text"]) > _OBSERVATION_MAX_CHARS),
             now, now + _OBSERVATION_TTL_S),
        )
        row = _observation_for(conn, observation_id, owner=owner,
                               conversation_id=conversation_id, project_id=project_id)
        return _observation_metadata(row)


def _receipt(conn, intent, observation, *, replayed: bool) -> dict[str, Any]:
    row = conn.execute(
        "SELECT s.*, c.id AS chunk_id, c.text, c.content_hash AS chunk_hash "
        "FROM web_knowledge_sources s JOIN web_knowledge_chunks c ON c.source_id=s.id "
        "WHERE s.id=? AND c.id=? AND s.owner=?",
        (intent["source_id"], intent["chunk_id"], intent["owner"]),
    ).fetchone()
    if (not row or row["status"] == "rejected"
            or row["scope"] != intent["scope"] or row["project_id"] != intent["project_id"]
            or row["content_hash"] != observation["content_hash"]
            or row["chunk_hash"] != observation["content_hash"]
            or hashlib.sha256(row["text"].encode("utf-8")).hexdigest() != observation["content_hash"]
            or row["text"] != observation["text"]
            or row["canonical_url"] != observation["canonical_url"]):
        raise _unavailable()
    return {
        "intent_id": intent["id"], "observation_id": observation["id"],
        "source_id": row["id"], "chunk_id": row["chunk_id"],
        "status": row["status"], "scope": row["scope"], "content_hash": row["content_hash"],
        "created": bool(intent["created_source"]), "replayed": replayed,
        "verification": "persisted",
    }


def _intent_view(conn, intent, observation, *, replayed=True, tolerate_invalid=False):
    state = intent["state"]
    receipt = None
    if state in {"pending", "confirmed"}:
        try:
            if (intent["intent_version"] != _version(observation, intent["scope"])
                    or hashlib.sha256(observation["text"].encode("utf-8")).hexdigest() != observation["content_hash"]):
                raise _unavailable()
            if state == "confirmed":
                receipt = _receipt(conn, intent, observation, replayed=replayed)
        except KnowledgeValidationError:
            if not tolerate_invalid:
                raise
            state = "revoked"
            conn.execute("UPDATE web_knowledge_save_intents SET state='revoked' WHERE id=?", (intent["id"],))
            conn.execute("UPDATE web_knowledge_observations SET revoked_at=? WHERE id=?",
                         (_now(), observation["id"]))
    return {
        "intent_id": intent["id"], "intent_version": intent["intent_version"],
        "observation_id": intent["observation_id"], "state": state,
        "scope": intent["scope"], "project_id": intent["project_id"],
        "text": observation["text"] if state in {"pending", "confirmed"} else "",
        **{key: observation[key] for key in (
            "url", "title", "content_hash", "retrieved_at", "source_type", "terms_status",
        )},
        "expires_at": intent["expires_at"], "truncated": bool(observation["truncated"]),
        "receipt": receipt,
    }


def prepare_save(*, observation_id: str, scope: str = "owner", owner: str,
                 conversation_id: str, project_id: str | None) -> dict[str, Any]:
    """Prepare an immutable user-review request; no searchable write occurs."""
    _require_context(owner=owner, conversation_id=conversation_id, project_id=project_id)
    if scope not in SCOPES:
        raise KnowledgeValidationError("Unknown knowledge scope.", guidance="Use scope owner, project or global.")
    if scope == "project" and not project_id:
        raise KnowledgeValidationError("project scope requires project_id",
                                       guidance="Select an active project or use scope 'owner'.")
    key = _digest(["observed-save-v1", owner, conversation_id, project_id, observation_id, scope])
    now = _now()
    with _write_transaction() as conn:
        _cleanup_pending(conn, now)
        observation = _observation_for(conn, observation_id, owner=owner,
                                      conversation_id=conversation_id, project_id=project_id)
        if not observation or observation["revoked_at"] is not None:
            raise _unavailable()
        existing = conn.execute("SELECT * FROM web_knowledge_save_intents WHERE idempotency_key=?", (key,)).fetchone()
        if existing:
            if existing["state"] not in {"pending", "confirmed"}:
                raise _unavailable()
            return _intent_view(conn, existing, observation)
        if observation["expires_at"] <= now or not observation["text"]:
            raise _unavailable()
        intent_id = str(uuid.uuid4())
        conn.execute(
            """INSERT INTO web_knowledge_save_intents
               (id,idempotency_key,observation_id,owner,conversation_id,project_id,scope,
                intent_version,state,created_at,expires_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (intent_id, key, observation_id, owner, conversation_id, project_id, scope,
             _version(observation, scope), "pending", now, observation["expires_at"]),
        )
        intent = _intent_for(conn, intent_id, owner=owner, conversation_id=conversation_id, project_id=project_id)
        return _intent_view(conn, intent, observation)


def list_intents(*, owner: str, conversation_id: str, project_id: str | None,
                 limit: int = 20) -> list[dict[str, Any]]:
    _require_context(owner=owner, conversation_id=conversation_id, project_id=project_id)
    with _write_transaction() as conn:
        _cleanup_pending(conn, _now())
        intents = conn.execute(
            "SELECT * FROM web_knowledge_save_intents WHERE owner=? AND conversation_id=? "
            "AND project_id IS ? ORDER BY created_at DESC, id LIMIT ?",
            (owner, conversation_id, project_id, max(1, min(int(limit), 20))),
        ).fetchall()
        return [_intent_view(conn, intent, _observation_for(
            conn, intent["observation_id"], owner=owner, conversation_id=conversation_id,
            project_id=project_id), tolerate_invalid=True) for intent in intents]


def get_intent(*, intent_id: str, owner: str, conversation_id: str,
               project_id: str | None) -> dict[str, Any]:
    """Read one durable receipt without depending on the bounded queue page."""
    _require_context(owner=owner, conversation_id=conversation_id, project_id=project_id)
    with _write_transaction() as conn:
        _cleanup_pending(conn, _now())
        intent = _intent_for(conn, intent_id, owner=owner, conversation_id=conversation_id, project_id=project_id)
        if not intent:
            raise _unavailable()
        observation = _observation_for(conn, intent["observation_id"], owner=owner,
                                      conversation_id=conversation_id, project_id=project_id)
        return _intent_view(conn, intent, observation, tolerate_invalid=True)


def confirm_save(*, intent_id: str, intent_version: str, owner: str,
                 conversation_id: str, project_id: str | None,
                 validate_current_context: bool = True) -> dict[str, Any]:
    """HTTP user-confirmation boundary ONLY; never exposed as an agent tool."""
    _require_context(owner=owner, conversation_id=conversation_id, project_id=project_id)
    to_index = None
    now = _now()
    with _write_transaction() as conn:
        if validate_current_context:
            _validate_current_context_sql(conn, owner=owner, conversation_id=conversation_id, project_id=project_id)
        _cleanup_pending(conn, now)
        intent = _intent_for(conn, intent_id, owner=owner, conversation_id=conversation_id, project_id=project_id)
        if not intent or intent["intent_version"] != intent_version:
            raise _unavailable()
        observation = _observation_for(conn, intent["observation_id"], owner=owner,
                                      conversation_id=conversation_id, project_id=project_id)
        if not observation or intent_version != _version(observation, intent["scope"]):
            raise _unavailable()
        if intent["state"] == "confirmed":
            return _intent_view(conn, intent, observation)
        if (intent["state"] != "pending" or intent["expires_at"] <= now
                or observation["revoked_at"] is not None or observation["expires_at"] <= now
                or not observation["text"]
                or hashlib.sha256(observation["text"].encode("utf-8")).hexdigest() != observation["content_hash"]):
            raise _unavailable()
        existing = conn.execute(
            "SELECT s.*, (SELECT c.id FROM web_knowledge_chunks c WHERE c.source_id=s.id "
            "AND c.content_hash=s.content_hash ORDER BY c.created_at,c.id LIMIT 1) AS chunk_id "
            "FROM web_knowledge_sources s WHERE s.owner=? AND s.scope=? AND s.project_id IS ? "
            "AND s.canonical_url=? AND s.content_hash=? ORDER BY s.created_at,s.id LIMIT 1",
            (owner, intent["scope"], project_id, observation["canonical_url"], observation["content_hash"]),
        ).fetchone()
        created = existing is None
        if existing:
            source_id, chunk_id = existing["id"], existing["chunk_id"]
        else:
            source_id, chunk_id = str(uuid.uuid4()), str(uuid.uuid4())
            conn.execute(
                """INSERT INTO web_knowledge_sources
                   (id,owner,project_id,scope,status,url,canonical_url,domain,title,source_type,
                    terms_status,content_hash,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (source_id, owner, project_id, intent["scope"], "candidate", observation["url"],
                 observation["canonical_url"], observation["domain"], observation["title"],
                 observation["source_type"], observation["terms_status"], observation["content_hash"], now, now),
            )
            conn.execute(
                "INSERT INTO web_knowledge_chunks (id,source_id,text,content_hash,created_at) VALUES (?,?,?,?,?)",
                (chunk_id, source_id, observation["text"], observation["content_hash"], now),
            )
        conn.execute(
            "UPDATE web_knowledge_save_intents SET state='confirmed',confirmed_at=?,source_id=?,chunk_id=?,created_source=? WHERE id=?",
            (now, source_id, chunk_id, int(created), intent_id),
        )
        intent = _intent_for(conn, intent_id, owner=owner, conversation_id=conversation_id, project_id=project_id)
        view = _intent_view(conn, intent, observation, replayed=False)
        if created:
            to_index = {
                "source_id": source_id, "chunk_id": chunk_id, "owner": owner,
                "scope": intent["scope"], "project_id": project_id, "status": "candidate",
                **{key: observation[key] for key in (
                    "url", "canonical_url", "domain", "title", "text", "content_hash",
                    "source_type", "terms_status", "retrieved_at",
                )},
            }
    if to_index:
        try:
            from . import web_knowledge_vector
            web_knowledge_vector.index_chunk(chunk_id=to_index["chunk_id"], text=to_index["text"], payload=to_index)
        except Exception:  # noqa: BLE001 — committed SQLite receipt is authoritative
            pass
    return view


def cancel_intent(*, intent_id: str, intent_version: str, owner: str,
                  conversation_id: str, project_id: str | None,
                  validate_current_context: bool = True) -> dict[str, Any]:
    _require_context(owner=owner, conversation_id=conversation_id, project_id=project_id)
    with _write_transaction() as conn:
        if validate_current_context:
            _validate_current_context_sql(conn, owner=owner, conversation_id=conversation_id, project_id=project_id)
        _cleanup_pending(conn, _now())
        intent = _intent_for(conn, intent_id, owner=owner, conversation_id=conversation_id, project_id=project_id)
        if not intent or intent["intent_version"] != intent_version or intent["state"] not in {"pending", "cancelled"}:
            raise _unavailable()
        conn.execute("UPDATE web_knowledge_save_intents SET state='cancelled' WHERE id=?", (intent_id,))
        conn.execute(
            "UPDATE web_knowledge_observations SET text='',revoked_at=? WHERE id=? "
            "AND NOT EXISTS (SELECT 1 FROM web_knowledge_save_intents i "
            "WHERE i.observation_id=? AND i.state IN ('pending','confirmed'))",
            (_now(), intent["observation_id"], intent["observation_id"]),
        )
        intent = _intent_for(conn, intent_id, owner=owner, conversation_id=conversation_id, project_id=project_id)
        return _intent_view(conn, intent, _observation_for(conn, intent["observation_id"], owner=owner,
                                                        conversation_id=conversation_id, project_id=project_id))


def _revoke_source_intents(conn, source_id: str) -> None:
    conn.execute(
        "UPDATE web_knowledge_observations SET revoked_at=? WHERE id IN "
        "(SELECT observation_id FROM web_knowledge_save_intents WHERE source_id=?)", (_now(), source_id),
    )
    conn.execute("UPDATE web_knowledge_save_intents SET state='revoked' WHERE source_id=?", (source_id,))
    # Also invalidate still-pending alternative scopes for these observations.
    conn.execute(
        "UPDATE web_knowledge_save_intents SET state='revoked' WHERE state='pending' "
        "AND observation_id IN (SELECT id FROM web_knowledge_observations WHERE revoked_at IS NOT NULL)",
    )
    _cleanup_pending(conn, _now())


def delete_source(source_id: str, *, owner: str) -> bool:
    if not isinstance(owner, str) or not owner.strip():
        return False
    with _write_transaction() as conn:
        row = conn.execute("SELECT id FROM web_knowledge_sources WHERE id=? AND owner=?", (source_id, owner)).fetchone()
        if not row:
            return False
        chunk_ids = [row["id"] for row in conn.execute(
            "SELECT id FROM web_knowledge_chunks WHERE source_id=?", (source_id,),
        ).fetchall()]
        _revoke_source_intents(conn, source_id)
        conn.execute("DELETE FROM web_knowledge_sources WHERE id=? AND owner=?", (source_id, owner))
    _purge_vector_chunks(chunk_ids)
    return True


def reject_source(source_id: str) -> bool:
    """Operator-only caller boundary, analogous to approve_source."""
    with _write_transaction() as conn:
        row = conn.execute("SELECT id FROM web_knowledge_sources WHERE id=?", (source_id,)).fetchone()
        if not row:
            return False
        chunk_ids = [row["id"] for row in conn.execute(
            "SELECT id FROM web_knowledge_chunks WHERE source_id=?", (source_id,),
        ).fetchall()]
        conn.execute("UPDATE web_knowledge_sources SET status='rejected',updated_at=? WHERE id=?", (_now(), source_id))
        _revoke_source_intents(conn, source_id)
    _purge_vector_chunks(chunk_ids)
    return True


def _purge_vector_chunks(chunk_ids: list[str]) -> None:
    """Best effort after SQL commit; accelerator failure cannot undo revocation."""
    try:
        from . import web_knowledge_vector
        web_knowledge_vector.delete_chunks(chunk_ids=chunk_ids)
    except Exception:  # noqa: BLE001 — the SQL permission fence remains authoritative
        import logging
        logging.getLogger(__name__).warning("external knowledge vector cleanup failed", exc_info=True)


def _visible_source(source: sqlite3.Row, *, owner: str, project_id: str | None) -> bool:
    if source["status"] == "rejected":
        return False
    if source["status"] == "approved" and source["scope"] == "global":
        return True
    if source["owner"] != owner:
        return False
    if source["scope"] in {"owner", "global"}:
        return True
    return source["scope"] == "project" and bool(project_id) and source["project_id"] == project_id


def save_source(*, owner: str, scope: str, status: str, project_id: str | None,
                url: str, canonical_url: str, domain: str, title: str,
                source_type: str, terms_status: str, text: str,
                section: str | None = None, page: int | None = None) -> dict[str, Any]:
    if not isinstance(owner, str) or not owner.strip():
        raise KnowledgeValidationError(
            "knowledge saving requires an authenticated owner",
            code="OWNER_SCOPE",
            guidance="Use an authenticated session before saving knowledge; the owner must come from trusted context.",
        )
    if scope not in SCOPES:
        raise KnowledgeValidationError(
            f"unknown knowledge scope: {scope}",
            guidance="Choose scope 'owner', 'project', or 'global'; project scope requires an active project.",
        )
    if status not in STATUSES:
        raise KnowledgeValidationError(
            f"unknown knowledge status: {status}",
            guidance="Use a supported knowledge status; agent saves must remain candidates until operator review.",
        )
    if scope == "project" and (not isinstance(project_id, str) or not project_id.strip()):
        raise KnowledgeValidationError(
            "project scope requires project_id",
            guidance="Select an active project, or retry with scope 'owner' for personal knowledge; do not invent project_id.",
        )
    if scope == "global" and status == "approved":
        raise KnowledgeValidationError(
            "global knowledge must be approved by an operator",
            guidance="Save global knowledge as a candidate and request operator review; do not self-approve it.",
        )
    text = (text or "").strip()
    if not text:
        raise KnowledgeValidationError(
            "knowledge text is required",
            guidance="Provide non-empty extracted source text before saving knowledge.",
        )
    content_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
    now = _now()
    source_id = str(uuid.uuid4())
    chunk_id = str(uuid.uuid4())
    with _write_transaction() as conn:
        existing = conn.execute(
            "SELECT s.id, s.status, "
            "(SELECT c.id FROM web_knowledge_chunks c WHERE c.source_id=s.id "
            "AND c.content_hash=s.content_hash ORDER BY c.created_at, c.id LIMIT 1) AS chunk_id "
            "FROM web_knowledge_sources s WHERE s.canonical_url=? AND s.content_hash=? "
            "AND s.owner=? AND s.scope=? AND s.project_id IS ?",
            (canonical_url, content_hash, owner, scope, project_id),
        ).fetchone()
        if existing:
            # A retry does not change status. The receipt must describe the
            # stored record (possibly operator-reviewed), not the requested one.
            return {"source_id": existing["id"], "chunk_id": existing["chunk_id"],
                    "created": False, "status": existing["status"]}
        conn.execute(
            """INSERT INTO web_knowledge_sources
               (id,owner,project_id,scope,status,url,canonical_url,domain,title,source_type,
                terms_status,content_hash,created_at,updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (source_id, owner, project_id, scope, status, url, canonical_url, domain,
             title, source_type, terms_status, content_hash, now, now),
        )
        conn.execute(
            """INSERT INTO web_knowledge_chunks
               (id,source_id,text,section,page,content_hash,created_at)
               VALUES (?,?,?,?,?,?,?)""",
            (chunk_id, source_id, text, section, page, content_hash, now),
        )
    try:
        from . import web_knowledge_vector
        web_knowledge_vector.index_chunk(
            chunk_id=chunk_id,
            text=text,
            payload={
                "source_id": source_id, "chunk_id": chunk_id, "url": url,
                "canonical_url": canonical_url, "domain": domain, "title": title,
                "text": text, "section": section, "page": page, "scope": scope,
                "project_id": project_id, "owner": owner, "status": status,
                "source_type": source_type, "terms_status": terms_status,
                "content_hash": content_hash,
            },
        )
    except Exception:  # noqa: BLE001 — SQLite source remains authoritative
        pass
    return {"source_id": source_id, "chunk_id": chunk_id, "created": True, "status": status}


def search(*, owner: str, project_id: str | None, query: str, limit: int = 6) -> list[dict[str, Any]]:
    terms = [term.lower() for term in query.split() if len(term) > 2][:12]
    if not terms:
        return []
    limit = max(1, min(limit, 12))
    # The accelerator returns hints, never authoritative text or permissions.
    # Read SQLite AFTER the potentially slow vector call so a rejection/deletion
    # during embedding cannot resurrect a previously visible source.
    try:
        from . import web_knowledge_vector
        semantic = web_knowledge_vector.search(
            query=query, owner=owner, project_id=project_id, limit=limit,
        )
    except Exception:  # noqa: BLE001
        semantic = []
    with _lock:
        conn = _connect()
        rows = conn.execute(
            """SELECT s.*, c.id AS chunk_id, c.text, c.section, c.page, c.content_hash AS chunk_hash
               FROM web_knowledge_sources s JOIN web_knowledge_chunks c ON c.source_id=s.id
               WHERE s.status IN ('candidate','approved') AND
                 ((s.status='approved' AND s.scope='global')
                  OR (s.owner=? AND (s.scope IN ('owner','global') OR (s.scope='project' AND s.project_id IS ?))))""",
            (owner, project_id),
        ).fetchall()
    rows = [row for row in rows if row["chunk_hash"] == row["content_hash"]
            and hashlib.sha256(row["text"].encode("utf-8")).hexdigest() == row["content_hash"]]
    current = {row["chunk_id"]: row for row in rows}
    scored: list[tuple[int, sqlite3.Row]] = []
    for row in rows:
        haystack = f"{row['title']} {row['domain']} {row['text']}".lower()
        score = sum(haystack.count(term) for term in terms)
        if score:
            scored.append((score, row))
    scored.sort(key=lambda item: (-item[0], item[1]["updated_at"]))
    def payload(row, score):
        return {
            "source_id": row["id"], "chunk_id": row["chunk_id"], "url": row["url"],
            "canonical_url": row["canonical_url"], "domain": row["domain"],
            "title": row["title"], "text": row["text"], "section": row["section"],
            "page": row["page"], "scope": row["scope"], "status": row["status"],
            "source_type": row["source_type"], "terms_status": row["terms_status"],
            "content_hash": row["content_hash"], "score": score,
        }

    lexical = [payload(row, score) for score, row in scored[:limit]]
    merged: dict[str, dict[str, Any]] = {row["chunk_id"]: row for row in lexical}
    for row in semantic:
        chunk_id = row.get("chunk_id")
        if chunk_id not in current:
            continue
        try:
            score = float(row.get("semantic_score", 0.0))
        except (TypeError, ValueError):
            continue
        if not (-1.0 <= score <= 1.0):  # includes non-finite/NaN rejection
            continue
        existing = merged.get(chunk_id)
        if existing is None:
            existing = payload(current[chunk_id], score)
            merged[chunk_id] = existing
        else:
            existing["score"] = max(existing.get("score", 0), score)
        existing["semantic_score"] = score
    ordered = sorted(merged.values(), key=lambda row: row.get("score", 0), reverse=True)
    # One source may contribute many chunks. Keep the best chunk per source in
    # the answer surface so one long PDF cannot crowd out independent sources.
    unique: list[dict[str, Any]] = []
    seen_sources: set[str] = set()
    for row in ordered:
        source_key = str(row.get("canonical_url") or row.get("url") or row.get("source_id"))
        if source_key in seen_sources:
            continue
        seen_sources.add(source_key)
        unique.append(row)
        if len(unique) >= limit:
            break
    return unique


def approve_source(source_id: str) -> bool:
    """Operator approval cannot expand a user's observed-source consent scope.

    Historical sources written by the trusted internal save_source API keep its
    legacy promotion behavior. Once linked to a save intent, a private source
    needs a separately confirmed global intent before it can become public.
    """
    with _lock:
        conn = _connect()
        cur = conn.execute(
            "UPDATE web_knowledge_sources SET status='approved', scope='global', updated_at=? "
            "WHERE id=? AND status='candidate' AND (scope='global' OR NOT EXISTS "
            "(SELECT 1 FROM web_knowledge_save_intents i WHERE i.source_id=web_knowledge_sources.id))",
            (_now(), source_id),
        )
        conn.commit()
    approved = cur.rowcount == 1
    if approved:
        with _lock:
            row = _connect().execute(
                "SELECT s.*, c.id AS chunk_id, c.text, c.section, c.page "
                "FROM web_knowledge_sources s JOIN web_knowledge_chunks c ON c.source_id=s.id "
                "WHERE s.id=?", (source_id,),
            ).fetchone()
        if row:
            try:
                from . import web_knowledge_vector
                web_knowledge_vector.index_chunk(
                    chunk_id=row["chunk_id"], text=row["text"], payload={
                        "source_id": row["id"], "chunk_id": row["chunk_id"],
                        "url": row["url"], "canonical_url": row["canonical_url"],
                        "domain": row["domain"], "title": row["title"],
                        "text": row["text"], "section": row["section"],
                        "page": row["page"], "scope": "global", "project_id": row["project_id"],
                        "owner": row["owner"], "status": "approved",
                        "source_type": row["source_type"], "terms_status": row["terms_status"],
                        "content_hash": row["content_hash"],
                    },
                )
            except Exception:  # noqa: BLE001
                pass
    return approved


def candidates(*, owner: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    """Return candidate source metadata for an administrator review queue."""
    with _lock:
        conn = _connect()
        if owner:
            rows = conn.execute(
                "SELECT * FROM web_knowledge_sources WHERE status='candidate' AND owner=? "
                "ORDER BY created_at DESC LIMIT ?", (owner, max(1, min(limit, 500))),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM web_knowledge_sources WHERE status='candidate' "
                "ORDER BY created_at DESC LIMIT ?", (max(1, min(limit, 500)),),
            ).fetchall()
    return [{key: row[key] for key in row.keys()} for row in rows]


def get_search_cache(cache_key: str, *, now: float | None = None) -> list[dict[str, Any]] | None:
    """Return a fresh public search result cache entry, if one exists."""
    now = _now() if now is None else now
    with _lock:
        row = _connect().execute(
            "SELECT results_json, expires_at FROM web_search_cache WHERE cache_key=?",
            (cache_key,),
        ).fetchone()
    if row is None:
        return None
    if float(row["expires_at"]) <= now:
        with _lock:
            _connect().execute("DELETE FROM web_search_cache WHERE cache_key=?", (cache_key,))
            _connect().commit()
        return None
    import json
    return json.loads(row["results_json"])


def put_search_cache(cache_key: str, *, provider: str, query: str,
                     domains: list[str], results: list[dict[str, Any]],
                     ttl_s: float, now: float | None = None) -> None:
    """Store public results with a bounded expiry; never stores API credentials."""
    import json
    now = _now() if now is None else now
    expires = now + max(0.0, ttl_s)
    with _lock:
        conn = _connect()
        conn.execute(
            """INSERT INTO web_search_cache
               (cache_key,provider,query,domains_json,results_json,created_at,expires_at)
               VALUES (?,?,?,?,?,?,?)
               ON CONFLICT(cache_key) DO UPDATE SET results_json=excluded.results_json,
               created_at=excluded.created_at, expires_at=excluded.expires_at""",
            (cache_key, provider, query, json.dumps(domains), json.dumps(results), now, expires),
        )
        conn.commit()
