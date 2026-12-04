"""Exercise the real brain -> HTTP -> SQLite -> next-turn publication boundary.

Only the provider is scripted. Evidence is seeded as a prior verified result in
an isolated conversation; neither the brain nor the HTTP stream is replaced.
This is offline containment verification, not a live-model acceptance result.
"""
import json

import pytest
from fastapi.testclient import TestClient

from app import brain, evidence, main, web_knowledge, web_knowledge_vector
from app.settings import settings
from tests.test_brain import FakeLLM, _chunk, _tc, _run, _clean_carry, store  # noqa: F401


@pytest.mark.parametrize("candidate,blocked", [
    ("The airtightness is 50.00 1/h [{ref}].", True),
    ("The source establishes the result [cdeadbeef01].", True),
    ("The source establishes the result [?].", True),
    ("The airtightness is 0.60 1/h [{ref}].", False),
])
def test_only_checked_text_is_persisted_replayed_and_returned(
        store, monkeypatch, tmp_path, candidate, blocked):
    owner = "publication-owner"
    monkeypatch.setattr(settings, "TOKEN_METER", False)
    # Exercise a real non-admin identity: headerless laptop mode intentionally
    # gives its sole operator cross-owner operational visibility.
    monkeypatch.setattr(settings, "OWNER_HEADER", "Tailscale-User-Login")
    monkeypatch.setattr(settings, "OWNER_REQUIRED", True)
    monkeypatch.setattr(settings, "ADMIN_OWNERS", ())
    cid = store.create("Publication boundary", owner=owner)["id"]
    # T3 requires the actual authorized workbook identity even for a carried
    # fact. Preserve the T1 wrong-value/unknown-source controls with that binding.
    from app import claim_binding
    fid = "a" * 32
    path = tmp_path / f"{fid}_fixture.xlsx"
    path.write_bytes(b"synthetic workbook identity for scripted evidence")
    monkeypatch.setattr(main, "_UPLOAD_DIR", tmp_path)
    store.register_upload(fid, owner, "fixture.xlsx")
    ground = {"files": [{"file_id": fid, "file_path": str(path)}], "project_id": None}
    ctx = {"owner": owner, "project_id": None,
           "material_context": main._material_context(ground, owner)}
    ref = evidence.cell_ref("Verification!N27", label="n50", value=0.6, unit="1/h")
    row = claim_binding.bind_result("read_file", evidence.result({}, [ref]),
                                   claim_binding.capture(ctx, str(path), fid))["evidence"][0]
    brain.remember_refs(cid, [row])
    draft = candidate.format(ref=row["ref_id"])
    llm = FakeLLM([[_chunk(content=draft)]])
    monkeypatch.setattr(brain, "_client", lambda provider: llm)

    async def no_repair(*args, **kwargs):
        return ""

    monkeypatch.setattr(brain, "_repair_numeric_citations", no_repair)
    client = TestClient(main.app, headers={"Tailscale-User-Login": owner})
    response = client.post("/ask", json={
        "conversation_id": cid, "message": "Explain the airtightness result.",
        "web_mode": "off", "file_id": fid,
    })
    assert response.status_code == 200
    events = [json.loads(line) for line in response.iter_lines() if line]
    assert events[-1]["type"] == "done"
    published = "".join(e["text"] for e in events if e["type"] == "text")
    usage = events[-1]["usage"]
    assert published
    assert usage["answer_publication_blocked"] is blocked
    assert usage["published_citation_value_mismatches"] == 0
    assert usage["published_unresolved_citations"] == 0
    if blocked:
        assert published != draft
        assert "50.00" not in published and "[?]" not in published
        assert "cdeadbeef01" not in published
        assert (usage["citation_value_mismatches"] + usage["unresolved_citations"]
                + usage["answer_publication_unresolved_markers"]) >= 1
    else:
        assert events[-1]["publication"]["status"] == "partial"
        assert events[-1]["publication"]["claims"][0]["value"] == "0.6"
        assert "n50" in published and f"[{row['ref_id']}]" in published

    stored = store.messages(cid)[-1]
    assert stored["role"] == "assistant"
    assert stored["content"] == published
    row = store._connect().execute(
        "SELECT usage_json FROM messages WHERE conversation_id=? AND role='assistant' "
        "ORDER BY id DESC LIMIT 1", (cid,)).fetchone()
    stored_usage = json.loads(row["usage_json"])
    assert stored_usage["answer_publication_blocked"] is blocked
    assert stored_usage["boundary_value_mismatches"] == 0
    assert stored_usage["boundary_unresolved_citations"] == 0
    assert stored_usage["citation_value_mismatches"] == usage["citation_value_mismatches"]

    # The conversation API is the persisted input used by replay/export clients.
    history_response = client.get(f"/conversations/{cid}")
    assert history_response.status_code == 200
    returned_answers = [message["content"] for message in history_response.json()["messages"]
                        if message["role"] == "assistant"]
    assert returned_answers == [published]

    # Legacy rows are not silently represented as publication checks that passed.
    legacy_cid = store.create("Older turn", owner=owner)["id"]
    store.append(legacy_cid, "assistant", "Historical answer", tokens={"prompt": 1})
    other_cid = store.create("Not this owner", owner="someone-else")["id"]
    store.append(other_cid, "assistant", "Private", tokens={
        "answer_publication_blocked": True,
        "answer_publication_unresolved_markers": 9,
    })
    operations = client.get("/ops/turns").json()
    totals = operations["integrity_totals_in_window"]
    assert totals["answer_publication_blocked"] == int(blocked)
    assert totals["answer_publication_unresolved_markers"] == usage["answer_publication_unresolved_markers"]
    assert totals["published_citation_value_mismatches"] == 0
    assert totals["published_unresolved_citations"] == 0
    assert operations["publication_checked_turns_in_window"] == 1

    followup = FakeLLM([[_chunk(content="The prior answer is available above.")]])
    monkeypatch.setattr(brain, "_client", lambda provider: followup)
    replay = client.post("/ask", json={
        "conversation_id": cid, "message": "Continue from your previous answer.",
        "web_mode": "off",
    })
    assert replay.status_code == 200
    replayed = [message["content"] for message in followup.calls[0]["messages"]
                if message["role"] == "assistant"]
    assert published in replayed
    if blocked:
        assert draft not in replayed


def test_failed_project_scope_corrects_to_owner_through_real_tool_dispatch(store, monkeypatch):
    """The A19 failure sequence, using the actual loop, executor and SQLite."""
    monkeypatch.setattr(web_knowledge, "_conn", None)
    monkeypatch.setattr(web_knowledge_vector, "index_chunk", lambda **kwargs: None)
    monkeypatch.setattr(web_knowledge_vector, "search", lambda **kwargs: [])
    cid = store.create("Save authorized source", owner="save-owner")["id"]
    from tests.test_observed_knowledge_tools import PAGE
    observation = web_knowledge.record_observation(owner="save-owner", conversation_id=cid,
                                                   project_id=None, page=PAGE)
    args = {"observation_id": observation["observation_id"], "scope": "project"}
    llm = FakeLLM([
        [_chunk(tool_calls=[_tc(0, "project-save", "save_web_knowledge", json.dumps(args))])],
        [_chunk(tool_calls=[_tc(0, "owner-save", "save_web_knowledge",
                               json.dumps(args | {"scope": "owner"}))])],
        [_chunk(content="The requested source has been stored as candidate knowledge.")],
    ])
    monkeypatch.setattr(brain, "_client", lambda provider: llm)
    try:
        result = _run([{"role": "user", "content": "Save this source as my personal knowledge."}],
                      {"owner": "save-owner", "conversation_id": cid, "web_mode": "search"})
        writes = [event for event in result if event["type"] == "tool_result"
                  and event["name"] == "save_web_knowledge"]
        assert len(writes) == 2
        assert writes[0]["ok"] is False and writes[0]["code"] == "VALUE_INVALID"
        assert writes[1]["ok"] is True
        intent = writes[1]["data"]["intent"]
        assert intent["state"] == "pending" and intent["receipt"] is None
        assert web_knowledge.candidates() == []
        published = "".join(event.get("text", "") for event in result if event["type"] == "text")
        assert "has been stored" not in published and "NOT SAVED" in published
        receipt = web_knowledge.confirm_save(
            intent_id=intent["intent_id"], intent_version=intent["intent_version"],
            owner="save-owner", conversation_id=cid, project_id=None)["receipt"]
        assert receipt["created"] is True and receipt["status"] == "candidate"
        assert receipt["source_id"] and receipt["chunk_id"]
        rows = web_knowledge._connect().execute(
            "SELECT owner,scope,project_id,status FROM web_knowledge_sources").fetchall()
        assert [tuple(row) for row in rows] == [("save-owner", "owner", None, "candidate")]
        assert result[-1]["usage"]["tool_failures"] == 1
        assert result[-1]["usage"]["refused_calls"] == 0
    finally:
        if web_knowledge._conn is not None:
            web_knowledge._conn.close()
        web_knowledge._conn = None
