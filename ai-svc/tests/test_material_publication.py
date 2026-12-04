"""The final streaming boundary cannot publish material JSON or invented prose."""
from __future__ import annotations

import json

from app import brain, evidence, toolkit
from tests.test_brain import _chunk, _tc, _clean_carry, ask, store  # noqa: F401
from tests.test_claim_binding import context, reading


def test_unbacked_uncited_number_never_reaches_answer_text(ask):
    _, events = ask([[_chunk(content="The heating demand is 99.7 kWh/(m²a).")]], ctx={})
    text = "".join(e["text"] for e in events if e["type"] == "text")
    assert "99.7" not in text
    assert events[-1]["publication"]["status"] == "blocked"
    assert events[-1]["publication"]["rendered_text"] == text


def test_unknown_structured_claim_is_not_rendered_as_json_or_validated(ask):
    proposal = {"platform_result": 1, "items": [{"kind": "fact", "claim_id": "invented"}]}
    llm, events = ask([[_chunk(content=json.dumps(proposal))]], ctx={})
    text = "".join(e["text"] for e in events if e["type"] == "text")
    assert "platform_result" not in text
    assert "invented" not in text
    assert events[-1]["publication"]["status"] == "blocked"
    assert len(llm.calls) == 1, "deterministic finalization buys no extra model repair pass"


def test_plain_qualitative_answer_remains_explicitly_unverified(ask):
    original = "Please attach the workbook so I can inspect its inputs."
    _, events = ask([[_chunk(content=original)]], ctx={})
    text = "".join(e["text"] for e in events if e["type"] == "text")
    assert original in text
    assert events[-1]["publication"]["status"] == "unverified"
    assert events[-1]["publication"]["claims"] == []


def test_real_dispatch_descriptor_is_selected_and_rendered_without_model_number(ask, tmp_path, monkeypatch, store):
    from app import material_claims
    ctx = context(tmp_path)
    ctx["conversation_id"] = store.create("Material", owner="alice")["id"]
    monkeypatch.setitem(toolkit.EXECUTORS, "read_file", lambda args, ctx: evidence.result({}, [reading()]))
    real_dispatch = toolkit.dispatch
    row = real_dispatch("read_file", {}, ctx)["evidence"][0]
    claim = material_claims.descriptor_for_ref(row, ctx["material_context"])
    assert claim is not None, "a real bounded workbook reading must be selectable"
    proposal = {"platform_result": 1, "items": [{"kind": "fact", "claim_id": claim["claim_id"]}]}
    llm, events = ask([
        [_chunk(tool_calls=[_tc(0, "read", "read_file", "{}")])],
        [_chunk(content=json.dumps(proposal))],
    ], ctx=ctx, dispatch=real_dispatch)
    publication = events[-1]["publication"]
    assert publication["status"] == "validated"
    assert publication["claims"][0]["value"] == "12.5"
    text = "".join(e["text"] for e in events if e["type"] == "text")
    assert text == publication["rendered_text"] and "12.5" in text
    assert "platform_result" not in text
    assert any(claim["claim_id"] in str(message.get("content"))
               for message in llm.calls[-1]["messages"] if message["role"] == "tool")
    assert len(llm.calls) == 2


def test_bound_fact_is_reusable_after_cold_carry_rebuild(ask, tmp_path, monkeypatch, store):
    from app import material_claims
    ctx = context(tmp_path)
    cid = store.create("Cold material", owner="alice")["id"]
    ctx["conversation_id"] = cid
    monkeypatch.setitem(toolkit.EXECUTORS, "read_file", lambda args, ctx: evidence.result({}, [reading()]))
    row = toolkit.dispatch("read_file", {}, ctx)["evidence"][0]
    store.append(cid, "assistant", "Earlier observation", ledger=[row])
    brain.forget_conversation(cid)
    claim = material_claims.descriptor_for_ref(row, ctx["material_context"])
    proposal = {"platform_result": 1, "items": [{"kind": "fact", "claim_id": claim["claim_id"]}]}
    _, events = ask([[_chunk(content=json.dumps(proposal))]], ctx=ctx)
    assert events[-1]["publication"]["status"] == "validated"
    assert events[-1]["usage"]["carried_citations"] == 1
    assert events[-1]["ledger"][0]["ref_id"] == row["ref_id"]


def test_fragmented_fenced_json_is_not_scrubbed_as_prose():
    proposal = '```json\n{"platform_result":1,"items":[{"kind":"fact","claim_id":"mc_c1234567890"}]}\n```'
    scrub = brain._CitationScrub({})
    actual = "".join(scrub.feed(piece) for piece in [" ", "`", "`", "`json\n", proposal[8:]]) + scrub.flush()
    assert actual == " " + proposal
    assert not scrub.unknown


def test_tool_message_does_not_advertise_unresolved_computed_claim(tmp_path, monkeypatch):
    ctx = context(tmp_path)
    source = reading()
    derived = evidence.computed_ref("identity", label="Derived demand", inputs=[source], value=12.5)
    monkeypatch.setitem(toolkit.EXECUTORS, "read_file", lambda args, ctx: evidence.result({}, [source, derived]))
    out = toolkit.dispatch("read_file", {}, ctx)
    full = json.loads(brain._tool_message(out, out["evidence"]))["citable_evidence"]
    assert all(row.get("claim_id") for row in full)
    missing_input = json.loads(brain._tool_message(out, out["evidence"][1:]))["citable_evidence"]
    assert "claim_id" not in missing_input[0]
