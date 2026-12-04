"""HTTP consent boundary over real isolated SQLite; no model or network."""
from collections import defaultdict, deque

import pytest
from fastapi.testclient import TestClient

from app import conversations, main, phpp_projects, web_knowledge as store
from app import web_knowledge_vector as vectors
from app.settings import settings


@pytest.fixture()
def api(monkeypatch):
    monkeypatch.setattr(settings, "OWNER_HEADER", "Tailscale-User-Login")
    monkeypatch.setattr(settings, "OWNER_REQUIRED", True)
    monkeypatch.setattr(settings, "ADMIN_OWNERS", ())
    monkeypatch.setattr(settings, "API_KEY", "")
    monkeypatch.setattr(main, "_rl_hits", defaultdict(deque))
    monkeypatch.setattr(store, "_conn", None)
    monkeypatch.setattr(vectors, "index_chunk", lambda **kw: True)
    monkeypatch.setattr(vectors, "search", lambda **kw: [])
    conversations.init_db()
    phpp_projects.init_db()
    store.init_db()
    client = TestClient(main.app, headers={"Tailscale-User-Login": "alice"})
    yield client
    client.close()
    if store._conn is not None:
        store._conn.close()
    store._conn = None


def _pending(*, cid=None, project_id=None, scope="owner"):
    cid = cid or conversations.create("Observed knowledge", owner="alice")["id"]
    context = {"owner": "alice", "conversation_id": cid, "project_id": project_id}
    observation = store.record_observation(**context, page={
        "url": "https://example.com/observed", "title": "Observed window guide",
        "text": "  Window installation evidence, exactly fetched.\n",
        "retrieved_at": "2026-09-19T00:00:00Z", "domain": "example.com",
    })
    return cid, store.prepare_save(**context, observation_id=observation["observation_id"], scope=scope)


def _decision(api, cid, intent, action="confirm", **kwargs):
    return api.post(f"/conversations/{cid}/knowledge-saves/{intent['intent_id']}/{action}",
                    json={"intent_version": intent["intent_version"]}, **kwargs)


def test_confirm_reads_back_and_reload_restores_receipt(api):
    cid, intent = _pending()
    listed = api.get(f"/conversations/{cid}/knowledge-saves")
    assert listed.status_code == 200
    assert listed.json()["intents"][0]["state"] == "pending"
    assert store.search(owner="alice", project_id=None, query="window") == []
    confirmed = _decision(api, cid, intent)
    assert confirmed.status_code == 200, confirmed.text
    view = confirmed.json()["intent"]
    assert view["state"] == "confirmed"
    assert view["receipt"]["verification"] == "persisted"
    assert view["receipt"]["status"] == "candidate"
    duplicate = _decision(api, cid, intent).json()["intent"]
    assert duplicate["receipt"]["replayed"] is True
    assert duplicate["receipt"]["source_id"] == view["receipt"]["source_id"]
    store._conn.close()
    store._conn = None
    restored = api.get(f"/conversations/{cid}/knowledge-saves").json()["intents"][0]
    assert restored["receipt"]["source_id"] == view["receipt"]["source_id"]
    assert store.search(owner="alice", project_id=None, query="window")[0]["text"] == intent["text"]
    assert store.search(owner="bob", project_id=None, query="window") == []


@pytest.mark.parametrize("method", ["list", "confirm", "cancel"])
def test_foreign_owner_cannot_read_or_decide(api, method):
    cid, intent = _pending()
    headers = {"Tailscale-User-Login": "bob"}
    response = (api.get(f"/conversations/{cid}/knowledge-saves", headers=headers)
                if method == "list" else _decision(api, cid, intent, method, headers=headers))
    assert response.status_code == 404
    assert intent["text"] not in response.text
    assert store.search(owner="alice", project_id=None, query="window") == []


def test_same_owner_other_conversation_cannot_confirm(api):
    _, intent = _pending()
    other = conversations.create("Other", owner="alice")["id"]
    assert _decision(api, other, intent).status_code == 404


@pytest.mark.parametrize("extra", [{"text": "replacement"}, {"scope": "global"},
                                   {"owner": "bob"}, {"confirmed": True}])
def test_confirmation_accepts_no_replacement_fields(api, extra):
    cid, intent = _pending()
    response = api.post(f"/conversations/{cid}/knowledge-saves/{intent['intent_id']}/confirm",
                        json={"intent_version": intent["intent_version"], **extra})
    assert response.status_code == 422
    assert store.search(owner="alice", project_id=None, query="window") == []


@pytest.mark.parametrize("content_type", ["text/plain", "application/x-www-form-urlencoded"])
def test_browser_simple_posts_cannot_confirm(api, content_type):
    import json
    cid, intent = _pending()
    response = api.post(f"/conversations/{cid}/knowledge-saves/{intent['intent_id']}/confirm",
                        content=json.dumps({"intent_version": intent["intent_version"]}),
                        headers={"Content-Type": content_type})
    assert response.status_code in (415, 422)
    assert store.search(owner="alice", project_id=None, query="window") == []


def test_cancel_is_terminal_and_stale_version_is_refused(api):
    cid, intent = _pending()
    assert _decision(api, cid, {**intent, "intent_version": "stale"}).status_code == 404
    assert _decision(api, cid, intent, "cancel").json()["intent"]["state"] == "cancelled"
    assert _decision(api, cid, intent).status_code == 404


def test_current_project_is_rechecked_before_confirmation(api):
    cid, intent = _pending()
    project = phpp_projects.resolve("alice", [{"file_id": "file-a", "content_sha": "a" * 64,
                                              "filename": "project.xlsx"}])["project"]
    assert phpp_projects.attach_conversation(cid, project["id"], owner="alice")
    assert _decision(api, cid, intent).status_code == 404
    assert store.search(owner="alice", project_id=project["id"], query="window") == []


def test_project_knowledge_reused_in_new_conversation_with_web_off(api):
    from app import toolkit
    project = phpp_projects.resolve("alice", [{"file_id": "project-file", "content_sha": "b" * 64,
                                              "filename": "project.xlsx"}])["project"]
    cid = conversations.create("Project research", owner="alice")["id"]
    assert phpp_projects.attach_conversation(cid, project["id"], owner="alice")
    cid, intent = _pending(cid=cid, project_id=project["id"], scope="project")
    assert _decision(api, cid, intent).status_code == 200
    other = conversations.create("Later session", owner="alice")["id"]
    assert phpp_projects.attach_conversation(other, project["id"], owner="alice")
    result = toolkit.dispatch("search_agent_knowledge", {"query": "window"}, {
        "owner": "alice", "conversation_id": other, "project_id": project["id"], "web_mode": "off"})
    assert not result.get("error"), result
    assert result["data"]["results"][0]["text"] == intent["text"]
    assert store.search(owner="alice", project_id=None, query="window") == []
    assert store.search(owner="bob", project_id=project["id"], query="window") == []


def test_project_rebind_between_route_check_and_commit_is_refused(api, monkeypatch):
    cid, intent = _pending()
    project = phpp_projects.resolve("alice", [{"file_id": "race-file", "content_sha": "c" * 64,
                                              "filename": "race.xlsx"}])["project"]
    confirm = store.confirm_save

    def rebind_then_commit(**kwargs):
        assert phpp_projects.attach_conversation(cid, project["id"], owner="alice")
        return confirm(**kwargs)

    monkeypatch.setattr(store, "confirm_save", rebind_then_commit)
    assert _decision(api, cid, intent).status_code == 404
    assert store.search(owner="alice", project_id=None, query="window") == []


def test_owner_deletion_revokes_receipt_and_cannot_recreate(api):
    cid, intent = _pending()
    view = _decision(api, cid, intent).json()["intent"]
    sid = view["receipt"]["source_id"]
    assert api.delete(f"/web-knowledge/{sid}", headers={"Tailscale-User-Login": "bob"}).status_code == 404
    assert api.delete(f"/web-knowledge/{sid}").status_code == 200
    assert _decision(api, cid, intent).status_code == 404
    assert store.search(owner="alice", project_id=None, query="window") == []


def test_rejection_requires_operator_and_revokes_pending_replay(api, monkeypatch):
    cid, intent = _pending(scope="global")
    view = _decision(api, cid, intent).json()["intent"]
    sid = view["receipt"]["source_id"]
    assert api.post(f"/ops/web-knowledge/{sid}/reject", json={}).status_code == 403
    monkeypatch.setattr(settings, "ADMIN_OWNERS", ("alice",))
    assert api.post(f"/ops/web-knowledge/{sid}/reject", json={}).status_code == 200
    assert _decision(api, cid, intent).status_code == 404
    assert store.search(owner="alice", project_id=None, query="window") == []
