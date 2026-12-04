"""Tests for POST /ask — the one endpoint the rebuilt platform answers through.

The agent loop itself is covered in ``test_brain.py``; here it is replaced by a
scripted stream, so what is under test is the endpoint's own job: resolving the
uploaded file, keeping the conversation, and putting the events on the wire
unaltered.
"""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from app import brain, conversations, events, main
from app.settings import settings


@pytest.fixture
def db(tmp_path, monkeypatch):
    """A private SQLite file, so a test turn never lands in the dev database."""
    monkeypatch.setattr(settings, "DB_PATH", str(tmp_path / "test.sqlite3"))
    monkeypatch.setattr(conversations, "_conn", None)
    yield
    if conversations._conn is not None:
        conversations._conn.close()
    conversations._conn = None


@pytest.fixture
def client(db, tmp_path, monkeypatch):
    monkeypatch.setattr(main, "_UPLOAD_DIR", tmp_path / "uploads")
    return TestClient(main.app)


def _script(monkeypatch, stream):
    """Replace the agent loop with a fixed event sequence, capturing its inputs."""
    seen: dict = {}

    async def fake(history, ctx=None, *, request_id=None):
        seen["history"] = history
        seen["ctx"] = ctx
        for event in stream:
            yield event

    monkeypatch.setattr(brain, "stream_reply", fake)
    return seen


def _lines(response) -> list[dict]:
    return [json.loads(line) for line in response.text.splitlines() if line.strip()]


def test_a_question_streams_the_events_verbatim(client, monkeypatch):
    _script(monkeypatch, [events.status("thinking"), events.text("15.2 kWh/m²a"),
                          events.done(ledger=[{"ref_id": "c1"}], lanes={"file_graph": 1})])

    res = client.post("/ask", json={"message": "what is the heating demand?"})

    assert res.status_code == 200
    assert res.headers["content-type"].startswith("application/x-ndjson")
    assert [e["type"] for e in _lines(res)] == ["status", "text", "done"]
    assert _lines(res)[-1]["lanes"] == {"file_graph": 1}


def test_the_turn_is_persisted_so_the_next_question_has_context(client, monkeypatch):
    seen = _script(monkeypatch, [events.text("15.2 kWh/m²a"),
                                 events.done(usage={"prompt": 10, "completion": 2})])

    res = client.post("/ask", json={"message": "first question"})
    cid = res.headers["X-Conversation-Id"]

    stored = conversations.messages(cid)
    assert [(m["role"], m["content"]) for m in stored] == [
        ("user", "first question"), ("assistant", "15.2 kWh/m²a")]

    client.post("/ask", json={"message": "and the cooling?", "conversation_id": cid})
    assert [m["content"] for m in seen["history"]] == [
        "first question", "15.2 kWh/m²a", "and the cooling?"]


def test_tool_calls_are_recorded_against_the_answer(client, monkeypatch):
    _script(monkeypatch, [events.tool_call("t1", "read_file", {"depth": 3}),
                          events.text("done"), events.done()])

    res = client.post("/ask", json={"message": "audit it"})
    assistant = conversations.messages(res.headers["X-Conversation-Id"])[-1]

    assert assistant["tool_calls"] == [{"name": "read_file", "args": {"depth": 3}}]


def test_the_uploaded_file_is_resolved_for_the_tools_not_the_model(client, monkeypatch,
                                                                  tmp_path):
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    # A real upload id: 32 hex characters, as uuid4().hex produces. Short or
    # patterned ids are refused before they reach the filesystem (2026-08-23) —
    # `file_id="*"` used to resolve to whichever workbook the directory listed
    # first, i.e. somebody else's.
    file_id = "abc123ab" * 4
    workbook = uploads / f"{file_id}_My Project.xlsx"
    workbook.write_bytes(b"x")
    seen = _script(monkeypatch, [events.text("ok"), events.done()])

    client.post("/ask", json={"message": "read it", "file_id": file_id})

    assert seen["ctx"]["file_path"] == str(workbook)
    assert seen["ctx"]["file_id"] == file_id


def test_a_file_id_that_no_longer_exists_is_refused_not_ignored(client, monkeypatch):
    _script(monkeypatch, [events.text("ok"), events.done()])

    res = client.post("/ask", json={"message": "read it", "file_id": "de" * 16})

    # Answering without the file the user asked about would silently change the
    # question, so this is a 404 rather than a fileless answer.
    assert res.status_code == 404


def test_a_question_with_no_file_is_still_answerable(client, monkeypatch):
    seen = _script(monkeypatch, [events.text("Upload a workbook first."), events.done()])

    res = client.post("/ask", json={"message": "what is a PHPP?"})

    assert res.status_code == 200
    assert seen["ctx"]["file_path"] is None


def test_a_failure_before_the_agent_emits_a_terminal_stream(client, monkeypatch):
    """A prologue failure must not become an HTTP 200 response with no bytes."""
    def broken_messages(*args, **kwargs):
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(conversations, "messages", broken_messages)

    res = client.post("/ask", json={"message": "what is the heating demand?"})

    assert res.status_code == 200
    streamed = _lines(res)
    assert [event["type"] for event in streamed] == ["error", "done"]
    assert "database unavailable" not in res.text


# ── the id is an id, and it is yours (2026-08-23 audit) ──────────────────────

def test_a_wildcard_file_id_never_reaches_the_filesystem(client, monkeypatch, tmp_path):
    """`file_id="*"` returned a real workbook out of 51 on the audited machine —
    then the agent read it, recalculated it and cited it as the caller's own."""
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    (uploads / f"{'ab' * 16}_Someone Elses Project.xlsx").write_bytes(b"x")
    monkeypatch.setattr(main, "_UPLOAD_DIR", uploads)

    for pattern in ("*", "?" * 32, "ab*", "../../etc/passwd", ""):
        assert main._uploaded_path_unscoped(pattern) is None, pattern


def test_a_workbook_someone_else_uploaded_is_not_available(client, monkeypatch, tmp_path):
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    mine, theirs = "aa" * 16, "bb" * 16
    (uploads / f"{mine}_Mine.xlsx").write_bytes(b"x")
    (uploads / f"{theirs}_Theirs.xlsx").write_bytes(b"x")
    monkeypatch.setattr(main, "_UPLOAD_DIR", uploads)
    main.conversations.register_upload(mine, "alvaro@example.com", "Mine.xlsx")
    main.conversations.register_upload(theirs, "other@example.com", "Theirs.xlsx")

    assert main._uploaded_path(mine, "alvaro@example.com") is not None
    assert main._uploaded_path(theirs, "alvaro@example.com") is None
    # …and with no owner scoping at all, both resolve — that is the internal
    # caller's contract, unchanged.
    assert main._uploaded_path_unscoped(theirs) is not None
