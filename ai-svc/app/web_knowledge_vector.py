"""Separate dense index for external web knowledge.

SQLite remains authoritative. This Qdrant index is a rebuildable accelerator and
never owns permissions or source truth.
"""
from __future__ import annotations

import logging
import atexit
import os
import threading
from pathlib import Path
from typing import Any

from .settings import REPO_DIR, settings

log = logging.getLogger(__name__)
_lock = threading.Lock()
_client = None
_embedder = None
_COLLECTION = "platform_external_web_knowledge"


def _close() -> None:
    global _client
    if _client is not None:
        try:
            _client.close()
        except Exception:  # noqa: BLE001
            pass
        _client = None


atexit.register(_close)


def _path() -> Path:
    return Path(settings.WEB_KNOWLEDGE_VECTOR_PATH)


def _load():
    global _client, _embedder
    if _client is not None and _embedder is not None:
        return _client, _embedder
    with _lock:
        if _client is not None and _embedder is not None:
            return _client, _embedder
        try:
            from fastembed import TextEmbedding
            from qdrant_client import QdrantClient
            from qdrant_client.models import Distance, VectorParams
            embedder = TextEmbedding(settings.WEB_KNOWLEDGE_VECTOR_MODEL)
            sample = list(embedder.embed(["dimension probe"]))[0]
            client = QdrantClient(path=str(_path()))
            if not client.collection_exists(_COLLECTION):
                client.create_collection(
                    collection_name=_COLLECTION,
                    vectors_config=VectorParams(size=len(sample), distance=Distance.COSINE),
                )
            _embedder, _client = embedder, client
        except Exception as exc:  # noqa: BLE001
            log.warning("external knowledge vector index unavailable: %s", exc)
            return None, None
    return _client, _embedder


def index_chunk(*, chunk_id: str, text: str, payload: dict[str, Any]) -> bool:
    client, embedder = _load()
    if client is None or embedder is None:
        return False
    try:
        from qdrant_client.models import PointStruct
        vector = list(embedder.embed([text]))[0].tolist()
        client.upsert(
            collection_name=_COLLECTION,
            points=[PointStruct(id=chunk_id, vector=vector, payload=payload)],
        )
        return True
    except Exception:  # noqa: BLE001
        log.warning("external knowledge vector upsert failed", exc_info=True)
        return False


def delete_chunks(*, chunk_ids: list[str]) -> bool:
    """Purge exact derived points without loading an embedder or creating a store.

    A cold existing local index is opened only for this deletion, then closed.
    Failure is reported; SQLite already denies retrieval and remains the safety
    boundary. A durable retry queue is not implied by this best-effort cleanup.
    """
    ids = list(dict.fromkeys(chunk_ids))
    if not ids:
        return True
    path = _path().resolve()
    if os.environ.get("PLATFORM_TESTING") and path == (REPO_DIR / "data" / "knowledge" / "external_vectors").resolve():
        log.warning("refusing test cleanup of the repository's live external vector index")
        return False
    with _lock:
        client = _client
        temporary = False
        try:
            if client is None:
                if not path.exists():
                    return True
                if not (path / "meta.json").is_file():
                    log.warning("external knowledge vector path has no existing Qdrant metadata; cleanup deferred")
                    return False
                from qdrant_client import QdrantClient
                client = QdrantClient(path=str(path))
                temporary = True
            if not client.collection_exists(_COLLECTION):
                return True
            from qdrant_client.models import PointIdsList
            client.delete(collection_name=_COLLECTION,
                          points_selector=PointIdsList(points=ids), wait=True)
            return True
        except Exception:  # noqa: BLE001
            log.warning("external knowledge vector purge failed", exc_info=True)
            return False
        finally:
            if temporary and client is not None:
                try:
                    client.close()
                except Exception:  # noqa: BLE001
                    log.warning("external knowledge vector cleanup client close failed", exc_info=True)


def search(*, query: str, owner: str, project_id: str | None, limit: int = 12) -> list[dict[str, Any]]:
    client, embedder = _load()
    if client is None or embedder is None:
        return []
    try:
        vector = list(embedder.embed([query]))[0].tolist()
        points = client.query_points(
            collection_name=_COLLECTION, query=vector, limit=max(1, min(limit * 3, 36)),
            with_payload=True,
        ).points
    except Exception:  # noqa: BLE001
        log.warning("external knowledge vector search failed", exc_info=True)
        return []
    rows = []
    for point in points:
        payload = dict(point.payload or {})
        if not (payload.get("status") == "approved" and payload.get("scope") == "global"):
            if payload.get("owner") != owner:
                continue
            if payload.get("scope") == "project" and payload.get("project_id") != project_id:
                continue
        payload["semantic_score"] = float(point.score)
        rows.append(payload)
    return rows[:limit]
