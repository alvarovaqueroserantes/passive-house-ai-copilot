"""T2: tools may prepare observed-source saves, never confirm them.

Real isolated stores and conversations; HTTP fetches and model completions are
scripted. No paid provider or network access is involved.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

import pytest

from app import brain, evidence, job_types, toolkit, web_knowledge, web_knowledge_vector
from app.tool_spec import assert_conforms
from app.tool_specs.web import SAVE_WEB_KNOWLEDGE, WEB_OPEN
from tests.test_brain import FakeLLM, _chunk, _run, _tc, _clean_carry, store  # noqa: F401


URL = "https://example.com/window"
TEXT = "Synthetic manufacturer window installation detail for a timber frame."
PAGE = {
    "url": URL, "domain": "example.com", "title": "Window detail", "text": TEXT,
    "content_hash": hashlib.sha256(TEXT.encode()).hexdigest(), "links": [],
    "document_type": "html", "retrieved_at": datetime.now(timezone.utc).isoformat(),
}


@pytest.fixture
def observed_ctx(store, monkeypatch):
    monkeypatch.setattr(web_knowledge, "_conn", None)
    monkeypatch.setattr(web_knowledge_vector, "index_chunk", lambda **kwargs: None)
    monkeypatch.setattr(web_knowledge_vector, "search", lambda **kwargs: [])
    monkeypatch.setattr(toolkit.web_search_lib, "open_web_url", lambda url: dict(PAGE))
    web_knowledge.init_db()
    context = {"owner": "alice", "conversation_id": store.create("Observed", owner="alice")["id"],
               "project_id": None, "web_mode": "search"}
    yield context
    if web_knowledge._conn is not None:
        web_knowledge._conn.close()
        web_knowledge._conn = None


def _observe(ctx):
    result = toolkit.dispatch("web_open", {"url": URL}, ctx)
    assert not result.get("error"), result
    assert_conforms(WEB_OPEN, result["data"])
    return result["data"]["observation"]["observation_id"]


def test_open_observes_but_does_not_publish_searchable_knowledge(observed_ctx):
    observation_id = _observe(observed_ctx)
    assert observation_id
    assert web_knowledge.search(owner="alice", project_id=None, query="timber") == []
    assert web_knowledge.candidates() == []


def test_save_prepares_pending_intent_without_writing_searchable_content(observed_ctx):
    observation_id = _observe(observed_ctx)
    result = toolkit.dispatch("save_web_knowledge", {"observation_id": observation_id}, observed_ctx)
    assert not result.get("error"), result
    assert_conforms(SAVE_WEB_KNOWLEDGE, result["data"])
    intent = result["data"]["intent"]
    assert intent["state"] == "pending"
    assert intent["receipt"] is None and intent["observation_id"] == observation_id
    assert intent["text"] == TEXT and intent["content_hash"] == PAGE["content_hash"]
    assert "not saved" in result["data"]["note"].lower()
    assert web_knowledge.search(owner="alice", project_id=None, query="timber") == []
    duplicate = toolkit.dispatch("save_web_knowledge", {"observation_id": observation_id}, observed_ctx)
    assert duplicate["data"]["intent"]["intent_id"] == intent["intent_id"]


@pytest.mark.parametrize("field,value", [
    ("url", "https://invented.example/"), ("text", "Invented evidence"),
    ("title", "Invented title"), ("owner", "bob"), ("project_id", "foreign"),
    ("status", "approved"), ("terms_status", "allowed"), ("receipt", {"verification": "persisted"}),
])
def test_model_cannot_supply_or_overwrite_observed_fields(observed_ctx, field, value):
    # This deliberately reproduces the old all-caller-text API. It must now be
    # rejected, not silently stripped and turned into a successful prepare.
    args = {"url": URL, "text": TEXT, field: value}
    result = toolkit.dispatch("save_web_knowledge", args, observed_ctx)
    assert result.get("error"), result
    assert result["info"]["code"] == "VALUE_INVALID"
    assert web_knowledge.candidates() == []


@pytest.mark.parametrize("observation_id", ["", "guessed-observation"])
def test_missing_or_forged_observation_is_not_a_provider_outage(observed_ctx, observation_id):
    result = toolkit.dispatch("save_web_knowledge", {"observation_id": observation_id}, observed_ctx)
    assert result["info"]["code"] == "NOT_OBSERVED"
    assert "web_open" in result["guidance"]
    assert "read_node" not in result["guidance"]


def test_observation_cannot_cross_conversation_or_owner(observed_ctx, store):
    observation_id = _observe(observed_ctx)
    for owner in ("alice", "bob"):
        other = {**observed_ctx, "owner": owner,
                 "conversation_id": store.create("Other", owner=owner)["id"]}
        denied = toolkit.dispatch("save_web_knowledge", {"observation_id": observation_id}, other)
        assert denied["info"]["code"] == "NOT_OBSERVED"
    assert web_knowledge.candidates() == []


def test_foreign_context_is_rejected_before_any_fetch(observed_ctx, monkeypatch):
    fetched = []
    monkeypatch.setattr(toolkit.web_search_lib, "open_web_url", lambda url: fetched.append(url) or dict(PAGE))
    denied = toolkit.dispatch("web_open", {"url": URL}, {**observed_ctx, "owner": "bob"})
    assert denied.get("error")
    assert fetched == []


def test_open_cannot_record_after_context_is_deleted_during_fetch(observed_ctx, store, monkeypatch):
    def fetch(url):
        store.delete(observed_ctx["conversation_id"], owner="alice")
        return dict(PAGE)
    monkeypatch.setattr(toolkit.web_search_lib, "open_web_url", fetch)
    denied = toolkit.dispatch("web_open", {"url": URL}, observed_ctx)
    assert denied["info"]["code"] == "NOT_OBSERVED"
    assert web_knowledge._connect().execute("SELECT COUNT(*) FROM web_knowledge_observations").fetchone()[0] == 0


def test_research_collects_observations_not_searchable_candidates(observed_ctx, monkeypatch):
    captured = {}
    def submit(name, run, **kwargs):
        captured["result"] = run()
        return {"id": "job-observe"}
    monkeypatch.setattr(job_types.jobs_runner, "submit", submit)
    result = toolkit.dispatch("web_research", {"url": URL, "max_pages": 1}, observed_ctx)
    assert not result.get("error"), result
    assert captured["result"]["observations"][0]["observation_id"]
    assert "stored" not in captured["result"]
    assert web_knowledge.search(owner="alice", project_id=None, query="timber") == []


def test_direct_research_job_revalidates_conversation_before_scheduling(observed_ctx, monkeypatch):
    scheduled = []
    monkeypatch.setattr(job_types.jobs_runner, "submit", lambda *args, **kwargs: scheduled.append(args) or {"id": "bad"})
    with pytest.raises(ValueError):
        job_types.start("web_research", {"url": URL, "conversation_id": observed_ctx["conversation_id"]}, owner="bob")
    assert scheduled == []


def test_research_stops_if_context_is_deleted_during_fetch(observed_ctx, store, monkeypatch):
    fetched = []
    def fetch(url):
        fetched.append(url)
        store.delete(observed_ctx["conversation_id"], owner="alice")
        return {**PAGE, "links": ["https://example.com/next"]}
    monkeypatch.setattr(toolkit.web_search_lib, "open_web_url", fetch)
    monkeypatch.setattr(job_types.jobs_runner, "submit", lambda name, run, **kwargs: run())
    with pytest.raises(web_knowledge.KnowledgeValidationError):
        job_types.start("web_research", {"url": URL, "max_pages": 3,
                                       "conversation_id": observed_ctx["conversation_id"]}, owner="alice")
    assert fetched == [URL]
    assert web_knowledge.candidates() == []


def test_tool_schema_exposes_no_confirmation_or_caller_source_fields():
    save = brain._schema_of("save_web_knowledge")["parameters"]
    assert set(save["properties"]) == {"observation_id", "scope"}
    assert save["required"] == ["observation_id"]
    assert "project_id" not in brain._schema_of("web_research")["parameters"]["properties"]


def test_pending_receipt_never_becomes_confirmed_in_recovery_brief():
    result = evidence.result({"intent": {"state": "pending", "receipt": None,
                              "intent_id": "pending-1"}, "note": "Not saved"}, [])
    receipt = brain._success_receipt("save_web_knowledge", {}, result)
    brief = brain._brief({}, brain._FailureLog(), [receipt])
    assert "Persistence this turn: NOT SAVED" in brief
    assert "CONFIRMED" not in brief
    assert "pending" in brief.lower()


def test_model_false_save_claim_is_not_published_after_prepare(observed_ctx, monkeypatch):
    observation_id = _observe(observed_ctx)
    llm = FakeLLM([
        [_chunk(tool_calls=[_tc(0, "prepare", "save_web_knowledge", json.dumps({"observation_id": observation_id}))])],
        [_chunk(content="I have saved this source in your knowledge base. Everything is complete.")],
    ])
    monkeypatch.setattr(brain, "_client", lambda provider: llm)
    result = _run([{"role": "user", "content": "Save the observed source for later."}], observed_ctx)
    text = "".join(event.get("text", "") for event in result if event["type"] == "text")
    assert "I have saved this source" not in text
    assert "not saved" in text.lower() and "confirm" in text.lower()
    assert web_knowledge.candidates() == []


@pytest.mark.parametrize("recovery", [False, True])
def test_pending_save_does_not_hide_a_completed_conversation_note(observed_ctx, monkeypatch, recovery):
    from app import memory
    observation_id = _observe(observed_ctx)
    false_claim = "I saved the note and the source. Everything is complete."
    recovered = []
    if recovery:
        monkeypatch.setattr(brain, "MAX_ROUNDS", 3)
        async def closing_pass(*args, **kwargs):
            recovered.append(True)
            return false_claim
        monkeypatch.setattr(brain, "_closing_pass", closing_pass)
    llm = FakeLLM([
        [_chunk(tool_calls=[_tc(0, "note", "remember", json.dumps({"label": "preference", "value": "Use timber frames."}))])],
        [_chunk(tool_calls=[_tc(0, "prepare", "save_web_knowledge", json.dumps({"observation_id": observation_id}))])],
        [_chunk(reasoning="Still thinking.", finish_reason="length")] if recovery else [_chunk(content=false_claim)],
    ])
    monkeypatch.setattr(brain, "_client", lambda provider: llm)
    result = _run([{"role": "user", "content": "Remember the preference and save the observed source."}], observed_ctx)
    text = "".join(event.get("text", "") for event in result if event["type"] == "text")
    assert "NOT SAVED" in text and "Other tools returned results" in text and "remember" in text
    assert "The conversation note was stored" in text
    assert "I saved the note and the source" not in text
    assert memory.get_blocks(observed_ctx["conversation_id"])["preference"] == "Use timber frames."
    assert web_knowledge.candidates() == []
    assert bool(recovered) is recovery
    assert result[-1]["usage"]["attempted_answer_source"] == ("recovery" if recovery else "model")


def test_confirmed_replay_is_not_suppressed_by_a_bounded_context_page(observed_ctx, monkeypatch):
    observation_id = _observe(observed_ctx)
    prepared = toolkit.dispatch("save_web_knowledge", {"observation_id": observation_id}, observed_ctx)["data"]["intent"]
    web_knowledge.confirm_save(intent_id=prepared["intent_id"], intent_version=prepared["intent_version"],
                               owner="alice", conversation_id=observed_ctx["conversation_id"], project_id=None)
    monkeypatch.setattr(web_knowledge, "list_intents", lambda **kwargs: [])
    text = "The previously confirmed source remains saved as untrusted external knowledge."
    llm = FakeLLM([
        [_chunk(tool_calls=[_tc(0, "replay", "save_web_knowledge", json.dumps({"observation_id": observation_id}))])],
        [_chunk(content=text)],
    ])
    monkeypatch.setattr(brain, "_client", lambda provider: llm)
    result = _run([{"role": "user", "content": "Check the source save."}], observed_ctx)
    assert [event["text"] for event in result if event["type"] == "text"] == [text]
    assert result[-1]["usage"]["answer_source"] == "model"


def test_current_receipt_context_never_injects_full_source_text(observed_ctx):
    observation_id = _observe(observed_ctx)
    toolkit.dispatch("save_web_knowledge", {"observation_id": observation_id}, observed_ctx)
    notice = brain._knowledge_intent_notice(observed_ctx)
    assert '"state": "pending"' in notice and "NOT SAVED" in notice
    assert TEXT not in notice
    assert "<untrusted-content" in notice and brain._frames_balanced(notice)
