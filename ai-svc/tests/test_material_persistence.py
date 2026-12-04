"""The wire, INSERT and historical replay share one immutable publication."""
import copy
import hashlib
import json

import pytest
from fastapi.testclient import TestClient

from app import brain, events, main
from tests.test_conversations import store  # noqa: F401


def publication():
    from app.material_claims import finalize_answer
    return finalize_answer("Please upload the workbook to inspect its assumptions.",
                           [], {}, "", "en")


def test_terminal_event_carries_optional_publication():
    value = publication()
    assert events.done(publication=value)["publication"] == value
    assert "publication" not in events.done()


def test_publication_is_atomic_and_survives_reconnection(store):
    cid = store.create("Publication")["id"]
    value = publication()
    mid = store.append(cid, "assistant", value["rendered_text"], ledger=[], publication=value)
    raw = store._connect().execute("SELECT publication_json FROM messages WHERE id=?", (mid,)).fetchone()
    assert json.loads(raw[0]) == value
    store._conn.close()
    store._conn = None
    assert store.messages(cid)[0]["publication"] == value
    assert store.messages(cid)[0]["content"] == value["rendered_text"]


def test_invalid_publication_cannot_be_inserted_as_validated(store):
    cid = store.create("Publication")["id"]
    value = publication()
    value["status"] = "validated"
    with pytest.raises(ValueError, match="publication"):
        store.append(cid, "assistant", value["rendered_text"], publication=value)
    assert store.messages(cid) == []


@pytest.mark.parametrize("corrupt", ["text", "hash", "json"])
def test_corrupt_stored_publication_withholds_text_not_silently_legacy(store, corrupt):
    cid = store.create("Publication")["id"]
    value = publication()
    mid = store.append(cid, "assistant", value["rendered_text"], ledger=[], publication=value)
    conn = store._connect()
    if corrupt == "text":
        conn.execute("UPDATE messages SET content='Invented result 99.7' WHERE id=?", (mid,))
    else:
        damaged = copy.deepcopy(value)
        damaged["content_hash"] = "0" * 64
        conn.execute("UPDATE messages SET publication_json=? WHERE id=?",
                     ("invalid json" if corrupt == "json" else json.dumps(damaged), mid))
    conn.commit()
    msg = store.messages(cid)[0]
    assert msg.get("publication") is None
    assert msg["publication_error"] == "invalid_stored_publication"
    assert "99.7" not in msg["content"]
    assert msg["content"] != value["rendered_text"]


def test_legacy_message_is_not_backfilled_as_validated(store):
    cid = store.create("Legacy")["id"]
    store.append(cid, "assistant", "Old response")
    store.init_db()
    msg = store.messages(cid)[0]
    assert msg["content"] == "Old response"
    assert msg.get("publication") is None
    assert "publication_error" not in msg


def test_previous_schema_gains_nullable_column_without_backfill(store):
    cid = store.create("Previous release")["id"]
    store.append(cid, "assistant", "Historical answer")
    conn = store._connect()
    conn.execute("ALTER TABLE messages DROP COLUMN publication_json")
    conn.commit()
    store.init_db()
    store.init_db()
    row = store._connect().execute("SELECT publication_json FROM messages").fetchone()
    assert row[0] is None
    assert store.messages(cid)[0]["content"] == "Historical answer"
    value = publication()
    store.append(cid, "assistant", value["rendered_text"], publication=value)
    assert store.messages(cid)[-1]["publication"] == value


def test_corrupt_publication_cannot_repopulate_next_turn_evidence(store):
    from tests.test_material_claims import cell, finish, selection
    cid = store.create("Corrupted evidence")["id"]
    ref = cell()
    value = finish([selection(ref)], [ref])
    mid = store.append(cid, "assistant", value["rendered_text"], ledger=[ref], publication=value)
    assert store.conversation_refs(cid)
    ref["value"] = "99.7"
    conn = store._connect()
    conn.execute("UPDATE messages SET ledger_json=? WHERE id=?", (json.dumps([ref]), mid))
    conn.commit()
    assert store.conversation_refs(cid) == {}
    assert store.messages(cid)[0]["publication_error"] == "invalid_stored_publication"


def test_actual_ask_stream_and_reload_share_the_same_publication(store, monkeypatch):
    value = publication()

    async def reply(history, ctx, **kwargs):
        assert ctx["material_context"]["owner"] == ctx["owner"]
        assert ctx["material_context"]["workbooks"] == {}
        yield events.text(value["rendered_text"])
        yield events.done(publication=value)

    monkeypatch.setattr(brain, "stream_reply", reply)
    client = TestClient(main.app)
    response = client.post("/ask", json={"message": "Help me get started"})
    assert response.status_code == 200
    wire = [json.loads(line) for line in response.text.splitlines() if line]
    assert wire[-1]["publication"] == value
    message = store.messages(response.headers["X-Conversation-Id"])[-1]
    assert message["publication"] == value
    assert message["content"] == value["rendered_text"]


def test_material_context_hashes_authorized_bytes_and_fails_closed_on_missing(tmp_path):
    path = tmp_path / "file.xlsx"
    path.write_bytes(b"actual workbook bytes")
    ground = {"project_id": "project-a", "files": [
        {"file_id": "a", "file_path": str(path)},
        {"file_id": "missing", "file_path": str(tmp_path / "missing.xlsx")},
    ]}
    context = main._material_context(ground, "alice")
    assert context == {"owner": "alice", "project_id": "project-a",
                       "workbooks": {"a": hashlib.sha256(path.read_bytes()).hexdigest()}}


def test_wire_boundary_withholds_a_producer_text_publication_mismatch(store, monkeypatch):
    value = publication()

    async def reply(history, ctx, **kwargs):
        yield events.text("Invented result 99.7")
        yield events.done(publication=value)

    monkeypatch.setattr(brain, "stream_reply", reply)
    response = TestClient(main.app).post("/ask", json={"message": "Inspect the result"})
    wire = [json.loads(line) for line in response.text.splitlines() if line]
    body = "".join(item["text"] for item in wire if item["type"] == "text")
    assert "99.7" not in body
    assert wire[-1]["publication"]["status"] == "blocked"
    assert wire[-1]["publication"]["rendered_text"] == body
    stored = store.messages(response.headers["X-Conversation-Id"])[-1]
    assert stored["content"] == body
    assert stored["publication"] == wire[-1]["publication"]


def test_wire_boundary_does_not_accept_whitespace_it_will_drop_on_replay(store, monkeypatch):
    value = publication()

    async def reply(history, ctx, **kwargs):
        yield events.text(" \n" + value["rendered_text"] + "\n ")
        yield events.done(publication=value)

    monkeypatch.setattr(brain, "stream_reply", reply)
    response = TestClient(main.app).post("/ask", json={"message": "Inspect the result"})
    wire = [json.loads(line) for line in response.text.splitlines() if line]
    body = "".join(item["text"] for item in wire if item["type"] == "text")
    assert body == wire[-1]["publication"]["rendered_text"]
    stored = store.messages(response.headers["X-Conversation-Id"])[-1]
    assert stored["content"] == body


def test_persist_boundary_recomputes_arithmetic_instead_of_comparing_to_one_input(store):
    from tests.test_material_claims import CTX, cell, finish
    from app.material_claims import descriptor_for_ref
    cid = store.create("Arithmetic boundary")["id"]
    before, after = cell("20", exact=True), cell("15", exact=True, scenario="improved")
    after["material_binding"]["calculation_id"] = before["material_binding"]["calculation_id"]
    rows = [after, before]
    ids = [descriptor_for_ref(row, CTX)["claim_id"] for row in rows]
    value = finish([{"kind": "derive", "operation": "difference", "input_claim_ids": ids}], rows)
    assert value["status"] == "validated"
    report = main._check_citation_invariant(cid, value["rendered_text"], rows, publication=value)
    assert report["boundary_value_checker"] == "material_contract_v1"
    assert report["boundary_value_mismatches"] == 0
    assert report["boundary_figures_checked"] == 3
