"""Schema enums authorize corrected retries; arbitrary strings never do."""
from __future__ import annotations

import pytest

from app import brain


@pytest.mark.parametrize("name", ["save_web_knowledge"])
def test_current_scope_enum_can_correct_a_scope_miss(name):
    failures = brain._FailureLog()
    failures.record(name, {"scope": "private"}, "Unknown scope 'private'.")
    assert failures.refusal(name, {"scope": "owner"}) is None
    assert failures.last_refusal_kind == ""
    assert failures.failures == 1


def test_schema_correction_survives_a_prior_shape_ban():
    failures = brain._FailureLog()
    failures.record("save_web_knowledge", {"scope": ["bad"]}, "Scope must be a string.")
    failures.record("save_web_knowledge", {"scope": {"bad": True}}, "Scope must be a string.")
    assert failures.refusal("save_web_knowledge", {"scope": "owner"}) is None


def test_an_identical_failed_enum_is_still_refused():
    failures = brain._FailureLog()
    failures.record("save_web_knowledge", {"scope": "owner"}, "Store unavailable.")
    assert failures.refusal("save_web_knowledge", {"scope": "owner"})
    assert failures.last_refusal_kind == "identical"


@pytest.mark.parametrize("name,key,value", [
    ("save_web_knowledge", "url", "https://invented.example/owner"),
    ("web_open", "url", "owner"),
    ("explain_number", "coordinate", "owner"),
    ("save_web_knowledge", "scope", "OWNER"),
    ("save_web_knowledge", "scope", "invented"),
])
def test_enum_authority_never_leaks_to_other_properties_or_guesses(name, key, value):
    failures = brain._FailureLog()
    failures.record(name, {key: "absent-value"}, "Unknown 'absent-value'.")
    assert failures.refusal(name, {key: value})
    assert failures.last_refusal_kind == "unseen"


def test_schema_guidance_names_the_authoritative_values():
    failures = brain._FailureLog()
    failures.record("save_web_knowledge", {"scope": "private"}, "Unknown scope 'private'.")
    correction = failures.correction("save_web_knowledge")
    assert "schema" in correction.lower()
    assert "owner" in correction and "project" in correction and "global" in correction


def test_enum_authority_reads_the_current_tool_schema(monkeypatch):
    monkeypatch.setattr(brain, "_schema_of", lambda name: {
        "parameters": {"properties": {"scope": {"type": "string", "enum": ["isolated"]}}}
    })
    failures = brain._FailureLog()
    failures.record("save_web_knowledge", {"scope": "private"}, "Unknown 'private'.")
    assert failures.refusal("save_web_knowledge", {"scope": "isolated"}) is None
    assert failures.refusal("save_web_knowledge", {"scope": "owner"})
