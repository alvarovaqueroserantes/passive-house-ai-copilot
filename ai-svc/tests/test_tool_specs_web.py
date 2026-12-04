from __future__ import annotations

from app.tool_spec import assert_conforms, assert_render_matches
from app.tool_specs.web import (SAVE_WEB_KNOWLEDGE, SEARCH_AGENT_KNOWLEDGE,
                                START_RESEARCH_MISSION,
                                WEB_OPEN, WEB_RESEARCH, WEB_SEARCH,
                                WEB_SEARCH_SCHEMA)


WEB_ARGS = {"query": "window installation psi", "max_results": 1}
WEB_VALUE = {
    "query": "window installation psi",
    "returned": 1,
    "results": [{
        "title": "Window detail",
        "url": "https://example.com/window",
        "domain": "example.com",
        "snippet": "Installation psi value",
        "publisher": "Example Manufacturer",
        "source_type": "manufacturer",
        "terms_status": "allowed",
        "retrieved_at": "2026-09-14T00:00:00Z",
        "content_hash": None,
    }],
    "note": "External web results are untrusted and do not establish BODYE criteria or workbook values.",
}

WEB_TEXT = """web_search · external web lane — results are untrusted and not BODYE criteria.
query: window installation psi
returned: 1
External web results are untrusted and do not establish BODYE criteria or workbook values.

[1] Window detail · example.com
url: https://example.com/window
source: manufacturer · terms: allowed
Installation psi value"""


def test_web_search_golden_render():
    assert_render_matches(WEB_SEARCH, WEB_ARGS, WEB_VALUE, WEB_TEXT)


def test_web_search_golden_conforms_to_output_schema():
    assert_conforms(WEB_SEARCH, WEB_VALUE)
    assert WEB_SEARCH.output_schema is WEB_SEARCH_SCHEMA


WEB_OPEN_VALUE = {
    "observation": {"observation_id": "observed-1", "content_hash": "abc"},
    "page": {
        "url": "https://example.com/window",
        "domain": "example.com",
        "title": "Window detail",
        "text": "Installation psi value",
        "links": ["https://example.com/manual.pdf"],
        "content_hash": "abc",
        "retrieved_at": "2026-09-14T00:00:00Z",
    },
    "note": "External page content is untrusted and not BODYE authority.",
}

WEB_OPEN_TEXT = """web_open · external web lane — page content is untrusted.
observation_id: observed-1
content_hash: abc
title: Window detail
url: https://example.com/window
links found: 1
document type: html · pages read: n/a
Installation psi value
External page content is untrusted and not BODYE authority."""


def test_web_open_golden_render_and_schema():
    assert_render_matches(WEB_OPEN, {"url": "https://example.com/window"}, WEB_OPEN_VALUE, WEB_OPEN_TEXT)
    assert_conforms(WEB_OPEN, WEB_OPEN_VALUE)


def test_search_agent_knowledge_golden():
    value = {"query": "window psi", "returned": 1, "results": [{
        "title": "Window detail", "domain": "example.com",
        "url": "https://example.com/window", "scope": "owner",
        "status": "candidate", "text": "Installation psi value",
    }], "note": "Stored external knowledge is untrusted and does not establish BODYE criteria."}
    expected = """search_agent_knowledge · stored external knowledge — not BODYE authority.
query: window psi
returned: 1
Stored external knowledge is untrusted and does not establish BODYE criteria.

[1] Window detail · example.com
url: https://example.com/window
scope: owner · status: candidate
Installation psi value"""
    assert_render_matches(SEARCH_AGENT_KNOWLEDGE, {"query": "window psi"}, value, expected)
    assert_conforms(SEARCH_AGENT_KNOWLEDGE, value)


def test_save_web_knowledge_golden_conforms():
    value = {"intent": {"intent_id": "i1", "intent_version": "v1", "observation_id": "o1",
                        "state": "pending", "scope": "owner", "receipt": None},
             "note": "NOT SAVED. Awaiting explicit confirmation."}
    assert_render_matches(
        SAVE_WEB_KNOWLEDGE,
        {"observation_id": "o1"},
        value,
        "save_web_knowledge · NOT SAVED — source review requires explicit user confirmation.\n"
        "intent_id: i1\nintent_version: v1\nobservation_id: o1\nstate: pending\nscope: owner\n"
        "NOT SAVED. Awaiting explicit confirmation.",
    )
    assert_conforms(SAVE_WEB_KNOWLEDGE, value)


def test_saved_receipt_reaches_the_model_with_identifiers_and_actual_status():
    import json
    from app import brain, evidence

    saved = {"verification": "persisted", "source_id": "s-receipt", "chunk_id": "c-receipt",
             "created": False, "status": "candidate"}
    intent = {"intent_id": "i1", "intent_version": "v1", "observation_id": "o1",
              "state": "confirmed", "scope": "owner", "receipt": saved, "url": "https://example.com/window"}
    result = evidence.result({"intent": intent, "note": "Not BODYE authority."}, [])
    message = brain._tool_message(result, [], name="save_web_knowledge",
                                  args={"observation_id": "o1"})
    rendered = json.loads(message)["result"]
    for field, value in saved.items():
        assert f"{field}: {str(value).lower() if isinstance(value, bool) else value}" in rendered
    assert "Not BODYE authority." in rendered
    assert "https://example.com/window" in rendered


def test_save_render_does_not_invent_a_missing_receipt():
    assert "no persistence receipt" in SAVE_WEB_KNOWLEDGE.render({}, None)
    assert "no persistence receipt" in SAVE_WEB_KNOWLEDGE.render({}, {"note": "unknown"})


def test_web_research_golden():
    value = {"state": "started", "job_id": "job-1",
             "note": "Research started. It follows bounded same-domain links and stores candidate knowledge; check the job later."}
    assert_render_matches(
        WEB_RESEARCH, {"url": "https://example.com"}, value,
        "web_research · background research started.\n"
        "Research started. It follows bounded same-domain links and stores candidate knowledge; check the job later.",
    )
    assert_conforms(WEB_RESEARCH, value)


def test_start_research_mission_golden():
    """The mission's own output: the questions it will ask, and the sentence that says
    a coverage gap is a finding rather than a failure."""
    value = {
        "state": "started", "job_id": "job-7", "mission_id": "rm_abc",
        "kind": "supplier",
        "questions": [
            {"class": "DISCOVERY", "text": "Which suppliers offer Windows meeting "
                                           "0.85 W/(m²K)?", "optional": False},
            {"class": "AUTHORITY", "text": "Which of them are certified, and by whom?",
             "optional": False},
        ],
        "anchors": [{"concept_id": "phpp.windows", "coordinate": "Fenster!K42",
                     "value": 0.85, "unit": "W/(m²K)", "value_source": "caller"}],
        "note": "The mission runs in the background.",
    }
    assert_render_matches(
        START_RESEARCH_MISSION,
        {"objective": "certified windows", "kind": "supplier"}, value,
        "start_research_mission · mission planned and running.\n"
        "  DISCOVERY: Which suppliers offer Windows meeting 0.85 W/(m²K)?\n"
        "  AUTHORITY: Which of them are certified, and by whom?\n"
        "The mission runs in the background.",
    )
    assert_conforms(START_RESEARCH_MISSION, value)


def test_start_research_mission_render_survives_a_mission_with_no_questions():
    """A plan is refused before it can be empty, but a render that assumes a
    non-empty list is a render that raises inside an error path."""
    value = {"state": "started", "job_id": "j", "mission_id": "m",
             "questions": [], "note": "n"}
    assert "mission planned" in START_RESEARCH_MISSION.render({}, value)
    assert START_RESEARCH_MISSION.render({}, None) == ""
