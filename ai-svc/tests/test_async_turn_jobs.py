"""Durable copilot-turn surface: enqueue, poll, persist and recover."""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from app import async_turns, brain, conversations, events, jobs_runner, main
from app.cognition import turn_tasks
from app.settings import settings

OWNER = "alice@example.com"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DB_PATH", str(tmp_path / "async.sqlite3"))
    monkeypatch.setattr(conversations, "_conn", None)
    monkeypatch.setattr(main, "_UPLOAD_DIR", tmp_path / "uploads")
    with TestClient(main.app) as test_client:
        yield test_client
    jobs_runner.drain(10)
    if conversations._conn is not None:
        conversations._conn.close()
    conversations._conn = None


def _script(monkeypatch, context_seen=None):
    async def fake(history, ctx=None, *, request_id=None):
        if context_seen is not None:
            context_seen.update(ctx or {})
        yield events.status("thinking", detail="durable worker is running")
        yield events.text("Durable answer")
        yield events.done(usage={"prompt": 1, "completion": 1})

    monkeypatch.setattr(brain, "stream_reply", fake)


def _auth():
    return {"X-Platform-Owner": OWNER}


def test_async_ask_returns_before_worker_finishes_and_persists_the_turn(
        client, monkeypatch):
    context_seen = {}
    progress_seen = []
    checkpoint = jobs_runner.checkpoint

    def record_checkpoint(*args, **kwargs):
        if kwargs.get("progress"):
            progress_seen.append(dict(kwargs["progress"]))
        return checkpoint(*args, **kwargs)

    monkeypatch.setattr(jobs_runner, "checkpoint", record_checkpoint)
    _script(monkeypatch, context_seen)

    response = client.post(
        "/ask/jobs", json={"message": "run this asynchronously"}, headers=_auth())
    assert response.status_code == 200, response.text
    body = response.json()
    job_id = body["job"]["id"]
    cid = body["conversation_id"]
    assert body["job"]["name"] == jobs_runner.JOB_AGENT_TURN

    assert jobs_runner.drain(20)
    detail = client.get(f"/jobs/{job_id}", headers=_auth()).json()
    assert detail["status"] == conversations.JOB_DONE
    assert detail["progress"]["phase"] == "finished"
    assert context_seen["durable_job"] is True
    assert any(p.get("stage") == "thinking"
               and p.get("detail") == "durable worker is running"
               for p in progress_seen)
    output = client.get(
        f"/jobs/{job_id}/output?timeout_ms=0", headers=_auth()).json()
    assert output["status"] == conversations.JOB_DONE
    assert "[status: done]" in output["output"]
    messages = conversations.messages(cid)
    assert [m["content"] for m in messages] == [
        "run this asynchronously", "Durable answer"]


def test_shadow_failure_cannot_fail_or_duplicate_persisted_turn(client, monkeypatch):
    _script(monkeypatch)

    def fail_store(*args, **kwargs):
        raise RuntimeError("shadow store failed")

    # Break the real recorder underneath its `_safe` wrapper. That wrapper
    # returns None instead of raising; the child job must still report FAILED.
    monkeypatch.setattr(turn_tasks, "_choose_route", fail_store)
    response = client.post(
        "/ask/jobs", json={"message": "answer despite shadow"}, headers=_auth())
    assert response.status_code == 200, response.text
    assert jobs_runner.drain(10)
    body = response.json()
    cid = body["conversation_id"]
    assert conversations.get_job(body["job"]["id"])["status"] == conversations.JOB_DONE
    assert [m["content"] for m in conversations.messages(cid)] == [
        "answer despite shadow", "Durable answer"]
    shadows = [j for j in conversations.list_jobs(None, conversation_id=cid)
               if j["name"] == jobs_runner.JOB_AGENT_TURN_SHADOW]
    assert len(shadows) == 1
    assert shadows[0]["status"] == conversations.JOB_FAILED
    assert "turn shadow recording failed" in shadows[0]["exit_detail"]


def test_shadow_job_recovers_from_its_persisted_envelope(client, monkeypatch):
    calls = []

    def record_shadow(root_id, **kwargs):
        calls.append((root_id, kwargs))
        return {"recorded": True}

    monkeypatch.setattr(turn_tasks, "record_shadow", record_shadow)
    parent = conversations.create_job(
        name=jobs_runner.JOB_AGENT_TURN, owner=OWNER,
        args={"run_id": "previous-process"})
    assert conversations.set_job_status(parent["id"], conversations.JOB_DONE)
    shadow = conversations.create_job(
        name=jobs_runner.JOB_AGENT_TURN_SHADOW, owner=OWNER,
        args={"run_id": "previous-process", "after_job_id": parent["id"],
              "task_root": "saved-root", "intent_signals": {"optimize": True},
              "has_workbook": False, "tool_names": ["search"],
              "admitted_lanes": ["corpus"]})
    assert jobs_runner.recover_durable_jobs(async_turns.resume)["resumed"] == 1
    assert jobs_runner.drain(10)
    assert conversations.get_job(shadow["id"])["status"] == conversations.JOB_DONE
    assert calls == [("saved-root", {
        "intent_signals": {"optimize": True}, "has_workbook": False,
        "tool_names": ("search",), "admitted_lanes": ("corpus",)})]


def test_running_job_can_be_cancelled_cooperatively(client, monkeypatch):
    release = False

    async def slow(history, ctx=None, *, request_id=None):
        yield events.status("thinking")
        while not release:
            yield events.status("thinking")
            await __import__("asyncio").sleep(0.01)
        yield events.text("finished")
        yield events.done()

    monkeypatch.setattr(brain, "stream_reply", slow)
    response = client.post(
        "/ask/jobs", json={"message": "cancel me"}, headers=_auth())
    job_id = response.json()["job"]["id"]
    # Let the worker enter the model loop before asking it to stop.
    import time
    deadline = time.time() + 10
    while time.time() < deadline:
        row = conversations.get_job(job_id)
        if row and row["status"] == conversations.JOB_RUNNING:
            break
        time.sleep(0.01)
    cancel = client.post(f"/jobs/{job_id}/cancel-request", headers=_auth())
    assert cancel.status_code == 200, cancel.text
    release = True
    assert jobs_runner.drain(20)
    assert conversations.get_job(job_id)["status"] == conversations.JOB_CANCELLED


def test_queued_job_cancel_request_never_starts_body(client):
    calls = []

    def body():
        calls.append(True)

    jobs_runner.quiesce()
    try:
        row = jobs_runner.submit(
            "test_durable_queue", body, owner="local",
            lane=jobs_runner.LANE_HOUSEKEEPING)
        response = client.post(
            f"/jobs/{row['id']}/cancel-request", headers=_auth())
        assert response.status_code == 200, response.text
        assert response.json()["status"] == conversations.JOB_CANCELLED
    finally:
        jobs_runner.resume()
    assert jobs_runner.drain(20)
    assert calls == []


def test_recovery_requeues_only_jobs_with_a_reconstructable_envelope(
        tmp_path, monkeypatch):
    # The application lifespan reopens the process-global lanes at startup;
    # this unit invokes recovery directly, so establish the same invariant.
    jobs_runner.resume()
    monkeypatch.setattr(settings, "DB_PATH", str(tmp_path / "recover.sqlite3"))
    monkeypatch.setattr(conversations, "_conn", None)
    conversations.init_db()
    job = conversations.create_job(
        name=jobs_runner.JOB_AGENT_TURN, owner=OWNER,
        args={"run_id": "deadbeef" * 4, "conversation_id": "missing"},
        status=conversations.JOB_RUNNING)

    def resolver(row):
        if row["name"] != jobs_runner.JOB_AGENT_TURN:
            return None
        return (lambda: {"recovered": True}, jobs_runner.LANE_HOUSEKEEPING, None)

    result = jobs_runner.recover_durable_jobs(resolver)
    assert result["resumed"] == 1
    # Requeue commits before dispatch; a fast worker may already be running or
    # finished by the time this read happens. The new run id and terminal result
    # below prove the recovered envelope was actually executed.
    recovered = conversations.get_job(job["id"])
    assert recovered["status"] in (conversations.JOB_QUEUED,
                                   conversations.JOB_RUNNING,
                                   conversations.JOB_DONE)
    assert recovered["args"]["run_id"] == jobs_runner.RUN_ID
    jobs_runner.drain(20)
    assert conversations.get_job(job["id"])["status"] == conversations.JOB_DONE
    if conversations._conn is not None:
        conversations._conn.close()
    conversations._conn = None
