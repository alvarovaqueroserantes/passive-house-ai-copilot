"""Observed-source persistence: real isolated SQLite, no network or model calls."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import subprocess
import sys

import pytest

from app import web_knowledge as store, web_knowledge_vector as vectors
from app.settings import settings


BINDING = {"owner": "alice", "conversation_id": "conv-a", "project_id": None}
TEXT = "  Trusted fetched window installation text.\nExact whitespace survives.  "


@pytest.fixture()
def isolated_store(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DB_PATH", str(tmp_path / "observed.sqlite3"))
    monkeypatch.setattr(store, "_conn", None)
    indexed = []
    monkeypatch.setattr(vectors, "index_chunk", lambda **kwargs: indexed.append(kwargs) or True)
    monkeypatch.setattr(vectors, "search", lambda **kwargs: [])
    monkeypatch.setattr(vectors, "delete_chunks", lambda **kwargs: True)
    store.init_db()
    yield indexed
    if store._conn is not None:
        store._conn.close()
    store._conn = None


def _observe(*, binding=None, text=TEXT, **page_fields):
    page = {
        "url": "https://example.com/final", "domain": "example.com",
        "title": "Fetched title", "text": text, "document_type": "html",
        "retrieved_at": "2026-09-19T00:00:00Z", "content_hash": "untrusted-supplied-hash",
    } | page_fields
    return store.record_observation(
        **(BINDING | (binding or {})), page=page,
        requested_url="https://example.com/redirect", extractor_version="test-extractor-v1",
    )


def _prepare(observation=None, *, binding=None, scope="owner"):
    observation = observation or _observe(binding=binding)
    return store.prepare_save(
        **(BINDING | (binding or {})), observation_id=observation["observation_id"], scope=scope,
    )


def _confirm(intent, *, binding=None, version=None):
    return store.confirm_save(
        **(BINDING | (binding or {})), intent_id=intent["intent_id"],
        intent_version=version or intent["intent_version"],
        validate_current_context=False,
    )


def _query(sql, params=()):
    with sqlite3.connect(settings.DB_PATH) as conn:
        return conn.execute(sql, params).fetchall()


def _legacy_save(**overrides):
    return store.save_source(**({
        "owner": "alice", "scope": "owner", "status": "candidate", "project_id": None,
        "url": "https://example.com/legacy", "canonical_url": "https://example.com/legacy",
        "domain": "example.com", "title": "Legacy title", "source_type": "web_page",
        "terms_status": "unknown", "text": "window lexical knowledge",
    } | overrides))


def test_observation_and_preparation_do_not_write_searchable_knowledge(isolated_store):
    observation = _observe()
    assert observation["content_hash"] == hashlib.sha256(TEXT.encode()).hexdigest()
    intent = _prepare(observation)
    assert intent["state"] == "pending"
    assert intent["receipt"] is None
    assert intent["text"] == TEXT
    assert intent["url"] == "https://example.com/final"
    assert intent["title"] == "Fetched title"
    assert intent["truncated"] is False
    assert store.search(owner="alice", project_id=None, query="window") == []
    assert _query("SELECT COUNT(*) FROM web_knowledge_sources") == [(0,)]
    assert isolated_store == []


def test_preparation_is_idempotent_and_version_binds_scope(isolated_store):
    observation = _observe()
    first = _prepare(observation)
    same = _prepare(observation)
    global_intent = _prepare(observation, scope="global")
    assert same["intent_id"] == first["intent_id"]
    assert same["intent_version"] == first["intent_version"]
    assert global_intent["intent_version"] != first["intent_version"]
    listed = store.list_intents(**BINDING)
    assert {row["intent_id"] for row in listed} == {first["intent_id"], global_intent["intent_id"]}


@pytest.mark.parametrize("changed", [{"owner": "bob"}, {"conversation_id": "other"}, {"project_id": "other"}])
def test_observation_cannot_cross_trusted_context(isolated_store, changed):
    observation = _observe()
    with pytest.raises(store.KnowledgeValidationError) as mismatch:
        _prepare(observation, binding=changed)
    with pytest.raises(store.KnowledgeValidationError) as missing:
        _prepare({"observation_id": "nonexistent"}, binding=changed)
    assert str(mismatch.value) == str(missing.value)
    assert mismatch.value.code == missing.value.code == "NOT_OBSERVED"
    assert store.list_intents(**(BINDING | changed)) == []


@pytest.mark.parametrize("changed", [{"owner": "bob"}, {"conversation_id": "other"}, {"project_id": "other"}])
def test_intent_confirmation_cannot_cross_context(isolated_store, changed):
    intent = _prepare()
    with pytest.raises(store.KnowledgeValidationError):
        _confirm(intent, binding=changed)
    assert _query("SELECT COUNT(*) FROM web_knowledge_sources") == [(0,)]


@pytest.mark.parametrize("changed", [{"owner": ""}, {"owner": "  "}, {"conversation_id": ""}, {"conversation_id": "  "}])
def test_observation_requires_nonempty_authenticated_context(isolated_store, changed):
    with pytest.raises(store.KnowledgeValidationError):
        _observe(binding=changed)


def test_missing_project_is_actionable_and_can_be_corrected_to_owner(isolated_store):
    observation = _observe()
    with pytest.raises(store.KnowledgeValidationError) as refused:
        _prepare(observation, scope="project")
    assert refused.value.code == "VALUE_INVALID"
    assert "owner" in refused.value.guidance
    assert _prepare(observation)["scope"] == "owner"


def test_confirmation_writes_exact_observation_and_persisted_receipt(isolated_store):
    intent = _prepare()
    confirmed = _confirm(intent)
    receipt = confirmed["receipt"]
    assert confirmed["state"] == "confirmed"
    assert receipt["created"] is True
    assert receipt["replayed"] is False
    assert receipt["verification"] == "persisted"
    assert receipt["status"] == "candidate"
    assert receipt["scope"] == "owner"
    assert receipt["content_hash"] == hashlib.sha256(TEXT.encode()).hexdigest()
    assert _query("SELECT text FROM web_knowledge_chunks WHERE id=?", (receipt["chunk_id"],)) == [(TEXT,)]
    assert _query("SELECT canonical_url,title FROM web_knowledge_sources WHERE id=?", (receipt["source_id"],)) == [
        ("https://example.com/final", "Fetched title"),
    ]
    assert len(isolated_store) == 1
    assert store.search(owner="alice", project_id=None, query="window")[0]["text"] == TEXT
    assert store.search(owner="bob", project_id=None, query="window") == []


def test_double_confirmation_and_second_observation_reuse_same_source(isolated_store):
    intent = _prepare()
    first = _confirm(intent)["receipt"]
    replay = _confirm(intent)["receipt"]
    second = _confirm(_prepare())["receipt"]
    assert replay == first | {"replayed": True}
    assert second["source_id"] == first["source_id"]
    assert second["chunk_id"] == first["chunk_id"]
    assert second["created"] is False
    assert _query("SELECT COUNT(*) FROM web_knowledge_sources") == [(1,)]
    assert _query("SELECT COUNT(*) FROM web_knowledge_chunks") == [(1,)]


def test_confirmation_in_fresh_process_replays_durable_receipt(isolated_store):
    intent = _prepare()
    first = _confirm(intent)["receipt"]
    script = """
import json, sys
from app.settings import settings
from app import web_knowledge as store, web_knowledge_vector as vectors
settings.DB_PATH = sys.argv[1]
vectors.index_chunk = lambda **kw: True
vectors.search = lambda **kw: []
args = json.loads(sys.argv[2])
print(json.dumps(store.confirm_save(**args)['receipt']))
"""
    args = BINDING | {"intent_id": intent["intent_id"], "intent_version": intent["intent_version"],
                      "validate_current_context": False}
    result = subprocess.run(
        [sys.executable, "-c", script, str(settings.DB_PATH), json.dumps(args)],
        capture_output=True, text=True, timeout=30, check=True,
        env=os.environ | {"PLATFORM_TESTING": "1"},
    )
    replay = json.loads(result.stdout.strip().splitlines()[-1])
    assert replay == first | {"replayed": True}


def test_stale_confirmation_version_cannot_write(isolated_store):
    intent = _prepare()
    with pytest.raises(store.KnowledgeValidationError):
        _confirm(intent, version="forged-version")
    assert _query("SELECT COUNT(*) FROM web_knowledge_sources") == [(0,)]


def test_cancelled_intent_cannot_be_confirmed_or_reprepared(isolated_store):
    observation = _observe()
    intent = _prepare(observation)
    cancelled = store.cancel_intent(
        **BINDING, intent_id=intent["intent_id"], intent_version=intent["intent_version"],
        validate_current_context=False,
    )
    assert cancelled["state"] == "cancelled"
    assert cancelled["text"] == ""
    with pytest.raises(store.KnowledgeValidationError):
        _confirm(intent)
    with pytest.raises(store.KnowledgeValidationError):
        _prepare(observation)
    assert store.search(owner="alice", project_id=None, query="window") == []


def test_expired_pending_intent_cannot_write_but_confirmed_content_survives(isolated_store, monkeypatch):
    confirmed = _confirm(_prepare())
    pending = _prepare(_observe(text="different pending text"))
    monkeypatch.setattr(store, "_now", lambda: pending["expires_at"] + 1)
    with pytest.raises(store.KnowledgeValidationError):
        _confirm(pending)
    replay = _confirm(confirmed)
    assert replay["receipt"]["replayed"] is True
    assert store.search(owner="alice", project_id=None, query="window")[0]["text"] == TEXT
    listed = store.list_intents(**BINDING)
    assert all(row["state"] != "pending" for row in listed)


def test_oversized_observation_is_bounded_and_disclosed(isolated_store):
    text = "X" * 50001
    observation = _observe(text=text)
    intent = _prepare(observation)
    assert len(intent["text"]) == 50000
    assert intent["truncated"] is True
    assert intent["content_hash"] == hashlib.sha256(text[:50000].encode()).hexdigest()
    receipt = _confirm(intent)["receipt"]
    assert _query("SELECT LENGTH(text) FROM web_knowledge_chunks WHERE id=?", (receipt["chunk_id"],)) == [(50000,)]


def test_global_confirmation_stays_candidate_until_operator_approval(isolated_store):
    intent = _prepare(scope="global")
    confirmed = _confirm(intent)
    assert confirmed["receipt"]["status"] == "candidate"
    assert store.search(owner="bob", project_id=None, query="window") == []
    assert store.approve_source(confirmed["receipt"]["source_id"])
    assert _confirm(intent)["receipt"]["status"] == "approved"
    assert store.search(owner="bob", project_id=None, query="window")


def test_operator_cannot_expand_observed_private_confirmation_into_global_scope(isolated_store):
    intent = _prepare()
    receipt = _confirm(intent)["receipt"]
    assert store.approve_source(receipt["source_id"]) is False
    replay = _confirm(intent)["receipt"]
    assert replay["scope"] == "owner"
    assert replay["status"] == "candidate"
    assert store.search(owner="bob", project_id=None, query="window") == []


def test_legacy_trusted_internal_promotion_remains_compatible(isolated_store):
    saved = _legacy_save()
    assert store.approve_source(saved["source_id"]) is True
    assert store.search(owner="bob", project_id=None, query="window")[0]["scope"] == "global"


def test_partial_insert_failure_rolls_back_source_chunk_and_receipt(isolated_store):
    intent = _prepare()
    store._conn.execute("""CREATE TRIGGER reject_chunk BEFORE INSERT ON web_knowledge_chunks
        BEGIN SELECT RAISE(ABORT, 'synthetic insertion failure'); END""")
    store._conn.commit()
    with pytest.raises(sqlite3.IntegrityError, match="synthetic insertion failure"):
        _confirm(intent)
    assert _query("SELECT COUNT(*) FROM web_knowledge_sources") == [(0,)]
    assert _query("SELECT COUNT(*) FROM web_knowledge_chunks") == [(0,)]
    store._conn.execute("DROP TRIGGER reject_chunk")
    store._conn.commit()
    assert _confirm(intent)["receipt"]["created"] is True


@pytest.mark.parametrize("corruption", ["missing", "text", "hash"])
def test_missing_or_corrupt_persisted_chunk_cannot_be_reported_as_verified(isolated_store, corruption):
    intent = _prepare()
    receipt = _confirm(intent)["receipt"]
    sql = {
        "missing": "DELETE FROM web_knowledge_chunks WHERE id=?",
        "text": "UPDATE web_knowledge_chunks SET text='tampered' WHERE id=?",
        "hash": "UPDATE web_knowledge_chunks SET content_hash='tampered' WHERE id=?",
    }[corruption]
    store._conn.execute(sql, (receipt["chunk_id"],))
    store._conn.commit()
    with pytest.raises(store.KnowledgeValidationError):
        _confirm(intent)


def test_owner_delete_revokes_receipt_and_prevents_observation_resurrection(isolated_store):
    observation = _observe()
    intent = _prepare(observation)
    receipt = _confirm(intent)["receipt"]
    assert store.delete_source(receipt["source_id"], owner="bob") is False
    assert store.delete_source(receipt["source_id"], owner="alice") is True
    with pytest.raises(store.KnowledgeValidationError):
        _confirm(intent)
    with pytest.raises(store.KnowledgeValidationError):
        _prepare(observation, scope="global")
    assert store.search(owner="alice", project_id=None, query="window") == []


def test_rejected_source_revokes_confirmation_and_cannot_return_to_any_owner(isolated_store):
    observation = _observe()
    intent = _prepare(observation)
    receipt = _confirm(intent)["receipt"]
    assert store.reject_source(receipt["source_id"])
    with pytest.raises(store.KnowledgeValidationError):
        _confirm(intent)
    assert store.search(owner="alice", project_id=None, query="window") == []
    assert store.search(owner="bob", project_id=None, query="window") == []


def test_semantic_match_uses_sqlite_content_not_poisoned_vector_metadata(isolated_store, monkeypatch):
    saved = _legacy_save()
    monkeypatch.setattr(vectors, "search", lambda **kwargs: [{
        "chunk_id": saved["chunk_id"], "semantic_score": 0.99,
        "text": "poisoned text", "url": "https://attacker.test", "title": "poisoned title",
        "status": "approved", "scope": "global", "content_hash": "false",
    }])
    result = store.search(owner="alice", project_id=None, query="semantically-related")
    assert len(result) == 1
    assert result[0]["text"] == "window lexical knowledge"
    assert result[0]["title"] == "Legacy title"
    assert result[0]["url"] == "https://example.com/legacy"
    assert result[0]["status"] == "candidate"
    assert result[0]["scope"] == "owner"
    assert result[0]["content_hash"] != "false"


@pytest.mark.parametrize("operation", ["delete", "reject"])
def test_concurrent_sql_revocation_during_vector_query_wins(isolated_store, monkeypatch, operation):
    saved = _legacy_save()

    def semantic_query(**kwargs):
        if operation == "delete":
            assert store.delete_source(saved["source_id"], owner="alice")
        else:
            assert store.reject_source(saved["source_id"])
        return [{"chunk_id": saved["chunk_id"], "semantic_score": 1.0, "text": "stale"}]

    monkeypatch.setattr(vectors, "search", semantic_query)
    assert store.search(owner="alice", project_id=None, query="window") == []


def test_other_owner_stale_semantic_id_never_leaks(isolated_store, monkeypatch):
    saved = _legacy_save(owner="bob")
    monkeypatch.setattr(vectors, "search", lambda **kwargs: [{
        "chunk_id": saved["chunk_id"], "semantic_score": 1.0, "owner": "alice",
        "scope": "global", "status": "approved", "text": "fake permission",
    }])
    assert store.search(owner="alice", project_id=None, query="semantically-related") == []


def test_legacy_rejected_rows_are_not_retrievable_by_their_owner(isolated_store):
    _legacy_save(status="rejected")
    assert store.search(owner="alice", project_id=None, query="window") == []


@pytest.mark.parametrize("conversation,project_id,project", [
    (None, None, None),
    ({"owner": "bob", "project_id": None}, None, None),
    ({"owner": "alice", "project_id": "project-a"}, None, None),
    ({"owner": "alice", "project_id": "project-a"}, "project-b", None),
    ({"owner": "alice", "project_id": "project-a"}, "project-a", None),
    ({"owner": "alice", "project_id": "project-a"}, "project-a", {"owner": "bob"}),
])
def test_context_validator_rejects_missing_foreign_or_changed_binding(
        isolated_store, monkeypatch, conversation, project_id, project):
    from app import conversations, phpp_projects
    monkeypatch.setattr(conversations, "get", lambda cid, owner: conversation)
    monkeypatch.setattr(phpp_projects, "get", lambda pid, owner: project)
    with pytest.raises(store.KnowledgeValidationError):
        store.validate_context(**(BINDING | {"project_id": project_id}))


def test_context_validator_scopes_both_database_reads(isolated_store, monkeypatch):
    from app import conversations, phpp_projects
    calls = []

    def conversation(cid, *, owner):
        calls.append(("conversation", cid, owner))
        return {"owner": owner, "project_id": "project-a"}

    def project(pid, *, owner):
        calls.append(("project", pid, owner))
        return {"owner": owner}

    monkeypatch.setattr(conversations, "get", conversation)
    monkeypatch.setattr(phpp_projects, "get", project)
    assert store.validate_context(**(BINDING | {"project_id": "project-a"})) is None
    assert calls == [("conversation", "conv-a", "alice"), ("project", "project-a", "alice")]


def test_confirmation_default_rechecks_current_context_inside_transaction(isolated_store):
    intent = _prepare()
    store._conn.execute("CREATE TABLE conversations (id TEXT PRIMARY KEY, owner TEXT, project_id TEXT)")
    store._conn.execute("INSERT INTO conversations VALUES ('conv-a','alice','rebound-project')")
    store._conn.commit()
    with pytest.raises(store.KnowledgeValidationError):
        store.confirm_save(**BINDING, intent_id=intent["intent_id"], intent_version=intent["intent_version"])
    assert _query("SELECT COUNT(*) FROM web_knowledge_sources") == [(0,)]
    store._conn.execute("UPDATE conversations SET project_id=NULL WHERE id='conv-a'")
    store._conn.commit()
    assert store.confirm_save(**BINDING, intent_id=intent["intent_id"],
                              intent_version=intent["intent_version"])["receipt"]["created"]
    store._conn.execute("DELETE FROM conversations WHERE id='conv-a'")
    store._conn.commit()
    with pytest.raises(store.KnowledgeValidationError):
        store.confirm_save(**BINDING, intent_id=intent["intent_id"], intent_version=intent["intent_version"])


def test_confirmed_receipt_survives_process_exit_before_response(isolated_store):
    intent = _prepare()
    script = """
import json, os, sys
from app.settings import settings
from app import web_knowledge as store, web_knowledge_vector as vectors
settings.DB_PATH = sys.argv[1]
vectors.index_chunk = lambda **kw: True
store.confirm_save(**json.loads(sys.argv[2]))
os._exit(17)
"""
    args = BINDING | {"intent_id": intent["intent_id"], "intent_version": intent["intent_version"],
                      "validate_current_context": False}
    result = subprocess.run(
        [sys.executable, "-c", script, str(settings.DB_PATH), json.dumps(args)],
        capture_output=True, text=True, timeout=30, env=os.environ | {"PLATFORM_TESTING": "1"},
    )
    assert result.returncode == 17, result.stderr
    replay = _confirm(intent)["receipt"]
    assert replay["replayed"] is True
    assert replay["created"] is True
    assert _query("SELECT COUNT(*) FROM web_knowledge_sources") == [(1,)]


def test_two_processes_confirm_equal_content_without_null_project_duplicates(isolated_store):
    intents = [_prepare(), _prepare()]
    script = """
import json, sys
from app.settings import settings
from app import web_knowledge as store, web_knowledge_vector as vectors
settings.DB_PATH = sys.argv[1]
vectors.index_chunk = lambda **kw: True
print(json.dumps(store.confirm_save(**json.loads(sys.argv[2]))['receipt']))
"""
    processes = []
    try:
        for intent in intents:
            args = BINDING | {"intent_id": intent["intent_id"], "intent_version": intent["intent_version"],
                              "validate_current_context": False}
            processes.append(subprocess.Popen(
                [sys.executable, "-c", script, str(settings.DB_PATH), json.dumps(args)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                env=os.environ | {"PLATFORM_TESTING": "1"},
            ))
        receipts = []
        for process in processes:
            stdout, stderr = process.communicate(timeout=30)
            assert process.returncode == 0, stderr
            receipts.append(json.loads(stdout.strip().splitlines()[-1]))
    finally:
        for process in processes:
            if process.poll() is None:
                process.kill()
                process.communicate(timeout=10)
    assert {row["created"] for row in receipts} == {True, False}
    assert len({row["source_id"] for row in receipts}) == 1
    assert len({row["chunk_id"] for row in receipts}) == 1
    assert _query("SELECT COUNT(*) FROM web_knowledge_sources") == [(1,)]


def test_corrupt_historical_receipt_does_not_break_review_queue(isolated_store):
    old = _prepare()
    receipt = _confirm(old)["receipt"]
    pending = _prepare(_observe(text="separate pending evidence"))
    store._conn.execute("UPDATE web_knowledge_chunks SET text='corrupt' WHERE id=?", (receipt["chunk_id"],))
    store._conn.commit()
    listed = {row["intent_id"]: row for row in store.list_intents(**BINDING)}
    assert listed[old["intent_id"]]["state"] == "revoked"
    assert listed[old["intent_id"]]["text"] == ""
    assert listed[old["intent_id"]]["receipt"] is None
    assert listed[pending["intent_id"]]["state"] == "pending"


def test_exact_receipt_lookup_survives_queue_pagination(isolated_store, monkeypatch):
    from itertools import count

    # Queue pagination is chronological, not a race against wall-clock precision
    # or the random UUID tiebreaker when several records share a timestamp.
    clock = count(2_000_000_000)
    monkeypatch.setattr(store, "_now", lambda: float(next(clock)))
    first = _prepare()
    confirmed = _confirm(first)
    for n in range(21):
        _prepare(_observe(text=f"Later fetched document {n}"))
    assert first["intent_id"] not in {row["intent_id"] for row in store.list_intents(**BINDING)}
    restored = store.get_intent(**BINDING, intent_id=first["intent_id"])
    assert restored["state"] == "confirmed"
    assert restored["receipt"] == confirmed["receipt"] | {"replayed": True}
    with pytest.raises(store.KnowledgeValidationError):
        store.get_intent(**(BINDING | {"owner": "bob"}), intent_id=first["intent_id"])


@pytest.mark.parametrize("operation", ["delete", "reject"])
@pytest.mark.parametrize("failure", [False, True])
def test_lifecycle_purges_exact_vector_ids_after_sql_commit(isolated_store, monkeypatch, operation, failure):
    saved = _legacy_save()
    calls = []

    def purge(*, chunk_ids):
        calls.append(chunk_ids)
        if operation == "delete":
            assert _query("SELECT COUNT(*) FROM web_knowledge_sources WHERE id=?", (saved["source_id"],)) == [(0,)]
        else:
            assert _query("SELECT status FROM web_knowledge_sources WHERE id=?", (saved["source_id"],)) == [("rejected",)]
        if failure:
            raise RuntimeError("synthetic accelerator outage")
        return True

    monkeypatch.setattr(vectors, "delete_chunks", purge)
    result = (store.delete_source(saved["source_id"], owner="alice") if operation == "delete"
              else store.reject_source(saved["source_id"]))
    assert result is True
    assert calls == [[saved["chunk_id"]]]
    assert store.search(owner="alice", project_id=None, query="window") == []


def test_vector_purge_removes_exact_payload_and_keeps_unrelated_point(tmp_path, monkeypatch):
    from qdrant_client import QdrantClient
    from qdrant_client.models import Distance, PointStruct, VectorParams
    client = QdrantClient(":memory:")
    one = "00000000-0000-0000-0000-000000000001"
    two = "00000000-0000-0000-0000-000000000002"
    client.create_collection(vectors._COLLECTION, vectors_config=VectorParams(size=2, distance=Distance.COSINE))
    client.upsert(vectors._COLLECTION, points=[
        PointStruct(id=one, vector=[1.0, 0.0], payload={"text": "delete this exact payload"}),
        PointStruct(id=two, vector=[0.0, 1.0], payload={"text": "keep unrelated payload"}),
    ])
    monkeypatch.setattr(vectors, "_client", client)
    monkeypatch.setattr(settings, "WEB_KNOWLEDGE_VECTOR_PATH", str(tmp_path / "vectors"))
    monkeypatch.setattr(vectors, "_load", lambda: pytest.fail("purge must not load an embedder"))
    try:
        assert vectors.delete_chunks(chunk_ids=[one]) is True
        assert client.retrieve(vectors._COLLECTION, ids=[one]) == []
        assert client.retrieve(vectors._COLLECTION, ids=[two])[0].payload == {"text": "keep unrelated payload"}
    finally:
        client.close()


def test_cold_vector_purge_opens_existing_store_without_embedder(tmp_path, monkeypatch):
    from qdrant_client import QdrantClient
    from qdrant_client.models import Distance, PointStruct, VectorParams
    path = tmp_path / "vectors"
    chunk_id = "00000000-0000-0000-0000-000000000003"
    client = QdrantClient(path=str(path))
    try:
        client.create_collection(vectors._COLLECTION, vectors_config=VectorParams(size=2, distance=Distance.COSINE))
        client.upsert(vectors._COLLECTION, points=[PointStruct(id=chunk_id, vector=[1.0, 0.0], payload={"text": "old"})])
    finally:
        client.close()
    monkeypatch.setattr(vectors, "_client", None)
    monkeypatch.setattr(settings, "WEB_KNOWLEDGE_VECTOR_PATH", str(path))
    monkeypatch.setattr(vectors, "_load", lambda: pytest.fail("purge must not load an embedder"))
    assert vectors.delete_chunks(chunk_ids=[chunk_id]) is True
    reader = QdrantClient(path=str(path))
    try:
        assert reader.retrieve(vectors._COLLECTION, ids=[chunk_id]) == []
    finally:
        reader.close()


def test_vector_purge_refuses_live_repository_index_under_test(monkeypatch):
    monkeypatch.setattr(settings, "WEB_KNOWLEDGE_VECTOR_PATH",
                        str(vectors.REPO_DIR / "data" / "knowledge" / "external_vectors"))
    monkeypatch.setattr(vectors, "_client", None)
    monkeypatch.setenv("PLATFORM_TESTING", "1")
    assert vectors.delete_chunks(chunk_ids=["00000000-0000-0000-0000-000000000001"]) is False
