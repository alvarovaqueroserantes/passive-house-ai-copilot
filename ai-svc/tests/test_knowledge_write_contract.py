"""Offline write/receipt contracts against a real, isolated SQLite store.

These tests retain the original validation, dedupe and tenant-boundary checks,
now requiring an observed source and explicit confirmation before persistence.
"""
from __future__ import annotations

import sqlite3
import hashlib
from datetime import datetime, timezone

import pytest

from app import conversations, evidence, phpp_projects, toolkit, web_knowledge, web_knowledge_vector
from app.settings import settings


URL = "https://example.com/window"
TEXT = "Synthetic manufacturer window installation detail for a timber frame."
PAGE = {"url": URL, "title": "Window detail", "domain": "example.com", "text": TEXT,
        "content_hash": hashlib.sha256(TEXT.encode()).hexdigest(), "links": [],
        "document_type": "html", "retrieved_at": datetime.now(timezone.utc).isoformat()}
BASE_CTX = {}
OBSERVATION_ID = ""


@pytest.fixture()
def knowledge_store(tmp_path, monkeypatch):
    """SQLite is real; optional embeddings never load or access the network."""
    monkeypatch.setattr(settings, "DB_PATH", str(tmp_path / "knowledge.sqlite3"))
    monkeypatch.setattr(web_knowledge, "_conn", None)
    monkeypatch.setattr(conversations, "_conn", None)
    monkeypatch.setattr(phpp_projects, "_conn", None)
    monkeypatch.setattr(web_knowledge_vector, "index_chunk", lambda **kwargs: None)
    monkeypatch.setattr(web_knowledge_vector, "search", lambda **kwargs: [])
    web_knowledge.init_db()
    conversations.init_db()
    phpp_projects.init_db()
    import sys
    context = {"owner": "alice", "conversation_id": conversations.create("Knowledge", owner="alice")["id"],
               "project_id": None, "web_mode": "search"}
    monkeypatch.setattr(sys.modules[__name__], "BASE_CTX", context)
    observation = web_knowledge.record_observation(
        owner="alice", conversation_id=context["conversation_id"], project_id=None, page=PAGE)
    monkeypatch.setattr(sys.modules[__name__], "OBSERVATION_ID", observation["observation_id"])
    yield web_knowledge
    if web_knowledge._conn is not None:
        web_knowledge._conn.close()
    web_knowledge._conn = None
    for module in (conversations, phpp_projects):
        if module._conn is not None:
            module._conn.close()
            module._conn = None


def _save(**overrides):
    params = dict(
        owner="alice", scope="owner", status="candidate", project_id=None,
        url=URL, canonical_url=URL, domain="example.com", title="Window detail",
        source_type="manufacturer", terms_status="unknown", text=TEXT,
    )
    return web_knowledge.save_source(**(params | overrides))


def _dispatch(args=None, ctx=None):
    return toolkit.dispatch(
        "save_web_knowledge", {"observation_id": OBSERVATION_ID} | (args or {}),
        BASE_CTX | (ctx or {}),
    )


def _confirm(result, ctx=None):
    intent = result["data"]["intent"]
    context = BASE_CTX | (ctx or {})
    return web_knowledge.confirm_save(
        intent_id=intent["intent_id"], intent_version=intent["intent_version"],
        owner=context["owner"], conversation_id=context["conversation_id"],
        project_id=context.get("project_id"))["receipt"]


@pytest.mark.parametrize("args,ctx,guidance", [
    ({"scope": "project"}, {}, "owner"),
    ({"scope": "invented"}, {}, "scope"),
    ({"text": " \n "}, {}, "text"),
])
def test_invalid_save_is_actionable_validation_not_provider_outage(
        knowledge_store, args, ctx, guidance):
    result = _dispatch(args, ctx)
    assert result["info"]["code"] == "VALUE_INVALID", result
    assert guidance in result["guidance"].lower()
    assert result["evidence"] == []
    assert result["data"] is None
    assert knowledge_store.candidates() == []


def test_blank_project_context_is_rejected_before_source_preparation(knowledge_store):
    result = _dispatch({"scope": "project"}, {"project_id": "   "})
    assert result["info"]["code"] == "NOT_OBSERVED", result
    assert knowledge_store.candidates() == []


@pytest.mark.parametrize("owner", [None, "", "  "])
def test_save_requires_owner_from_authenticated_context(knowledge_store, owner):
    result = _dispatch({"owner": "model-supplied-owner"}, {"owner": owner})
    assert result["info"]["code"] == "OWNER_SCOPE", result
    assert "authenticated" in result["guidance"].lower()
    assert "attachments" not in result["guidance"].lower()
    assert knowledge_store.candidates() == []


@pytest.mark.parametrize("owner", [None, "", "  "])
def test_store_itself_rejects_missing_owner_before_writing(knowledge_store, owner):
    with pytest.raises(ValueError, match="owner"):
        _save(owner=owner)
    assert knowledge_store.candidates() == []


def test_missing_project_can_be_corrected_to_owner_without_changing_context(knowledge_store):
    refused = _dispatch({"scope": "project"})
    assert refused["info"]["code"] == "VALUE_INVALID"
    assert "owner" in refused["guidance"]
    saved = _dispatch({"scope": "owner"})
    assert not saved.get("error"), saved
    assert saved["data"]["intent"]["state"] == "pending"
    assert knowledge_store.search(owner="alice", project_id=None, query="timber") == []
    assert _confirm(saved)["created"] is True
    assert len(knowledge_store.search(owner="alice", project_id=None, query="timber")) == 1


@pytest.mark.parametrize("status", ["candidate", "approved", "rejected"])
def test_duplicate_receipt_describes_persisted_status_and_chunk(knowledge_store, status):
    first = _save(status=status)
    duplicate = _save(status="candidate")
    assert duplicate == {
        "source_id": first["source_id"], "chunk_id": first["chunk_id"],
        "created": False, "status": status,
    }
    with sqlite3.connect(settings.DB_PATH) as reader:
        source = reader.execute(
            "SELECT status FROM web_knowledge_sources WHERE id=?", (first["source_id"],),
        ).fetchone()
        chunks = reader.execute(
            "SELECT id, text FROM web_knowledge_chunks WHERE source_id=?", (first["source_id"],),
        ).fetchall()
    assert source == (status,)
    assert chunks == [(first["chunk_id"], TEXT)]


def test_save_dedupe_reopen_then_read_offline_across_conversations(knowledge_store):
    first = _dispatch()
    receipt = _confirm(first)
    duplicate = _dispatch()
    assert duplicate["data"]["intent"]["receipt"]["chunk_id"] == receipt["chunk_id"]
    knowledge_store._conn.close()
    knowledge_store._conn = None  # a fresh connection, not a cached response
    read = toolkit.dispatch(
        "search_agent_knowledge", {"query": "window timber"},
        {"owner": "alice", "conversation_id": "conversation-2", "web_mode": "off"},
    )
    assert not read.get("error"), read
    assert read["data"]["returned"] == 1
    assert read["data"]["results"][0]["source_id"] == receipt["source_id"]
    assert read["data"]["results"][0]["chunk_id"] == receipt["chunk_id"]
    assert read["data"]["results"][0]["text"] == TEXT
    assert read["evidence"][0]["lane"] == "web"
    assert read["data"]["results"][0]["status"] == "candidate"


def test_duplicate_global_approval_is_not_reported_as_candidate(knowledge_store):
    first = _dispatch({"scope": "global"})
    source_id = _confirm(first)["source_id"]
    assert knowledge_store.approve_source(source_id)
    duplicate = _dispatch({"scope": "global"})
    assert duplicate["data"]["intent"]["receipt"]["status"] == "approved"
    assert duplicate["data"]["intent"]["receipt"]["replayed"] is True
    assert "candidate" not in duplicate["data"]["note"].lower()


def test_global_approval_still_requires_operator(knowledge_store):
    with pytest.raises(ValueError, match="operator"):
        _save(scope="global", status="approved")
    forged = _dispatch({"scope": "global", "status": "approved"})
    assert forged["info"]["code"] == "VALUE_INVALID"
    saved = _confirm(_dispatch({"scope": "global"}))
    assert saved["status"] == "candidate"
    assert knowledge_store.search(owner="bob", project_id=None, query="timber") == []
    assert knowledge_store.approve_source(saved["source_id"])
    assert len(knowledge_store.search(owner="bob", project_id=None, query="timber")) == 1


def test_project_scope_uses_context_and_isolated_owner_not_model_arguments(knowledge_store):
    project_id = phpp_projects.resolve("alice", [{"file_id": "synthetic-file", "content_sha": "synthetic-sha"}])["project"]["id"]
    assert phpp_projects.attach_conversation(BASE_CTX["conversation_id"], project_id, owner="alice")
    project_ctx = {"project_id": project_id}
    observation = knowledge_store.record_observation(
        owner="alice", conversation_id=BASE_CTX["conversation_id"], project_id=project_id, page=PAGE)
    denied = _dispatch(
        {"scope": "project", "project_id": "other-project", "owner": "bob"},
        project_ctx,
    )
    assert denied["info"]["code"] == "VALUE_INVALID"
    saved = _dispatch({"scope": "project", "observation_id": observation["observation_id"]}, project_ctx)
    assert not saved.get("error"), saved
    _confirm(saved, project_ctx)
    assert len(knowledge_store.search(owner="alice", project_id=project_id, query="timber")) == 1
    for owner, project in [("bob", project_id), ("alice", "other-project"), ("alice", None)]:
        assert knowledge_store.search(owner=owner, project_id=project, query="timber") == []


def test_duplicate_content_is_not_deduped_across_tenants(knowledge_store):
    alice = _save(owner="alice")
    bob = _save(owner="bob")
    assert alice["source_id"] != bob["source_id"]
    assert alice["chunk_id"] != bob["chunk_id"]
    assert _save(owner="alice")["source_id"] == alice["source_id"]


@pytest.mark.parametrize("url", ["", "file:///etc/passwd", "https://127.0.0.1/secret"])
def test_invalid_url_is_not_misreported_as_provider_outage(knowledge_store, url):
    result = _dispatch({"url": url})
    assert result["info"]["code"] == "VALUE_INVALID", result
    assert "url" in result["guidance"].lower()
    assert knowledge_store.candidates() == []


def test_web_disabled_still_precedes_any_save(knowledge_store):
    result = _dispatch(ctx={"web_mode": "off", "owner": ""})
    assert result["info"]["code"] == "WEB_DISABLED"
    assert result["evidence"] == []
    assert knowledge_store.candidates() == []


def test_existing_error_vocabulary_is_preserved(knowledge_store):
    result = _dispatch({"scope": "project"})
    assert result["info"]["code"] in evidence.ERROR_CODES


def test_owner_refusals_for_workbook_tools_keep_existing_guidance():
    result = toolkit._classify("read_file", evidence.error("denied", code="OWNER_SCOPE"))
    assert evidence.REMEDIES["OWNER_SCOPE"] in result["guidance"]
