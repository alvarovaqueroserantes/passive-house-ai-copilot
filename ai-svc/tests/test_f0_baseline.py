"""The F0 gate: the tool catalogue and the system prompt are what they were.

Not a style check. This is the *before* half of every later comparison in the
cognitive-evolution programme, and it is written to fail in a way somebody can act
on: when the catalogue moves it names the tool, and when the prompt moves it names
the section.

It runs offline with no key, no workbook and no network, so it is a gate that always
has an opinion — unlike the parts of this suite that skip when a licensed workbook is
absent.

Re-freeze deliberately, never to make a red test green:

    cd ai-svc && .venv/bin/python -m tests.baseline
"""
from __future__ import annotations

import pytest

from tests import baseline

REFREEZE = "cd ai-svc && .venv/bin/python -m tests.baseline"


@pytest.fixture(scope="module")
def live() -> dict:
    return baseline.snapshot()


@pytest.fixture(scope="module")
def was() -> dict:
    frozen = baseline.frozen()
    if frozen is None:
        pytest.skip(f"no frozen baseline yet — create it with: {REFREEZE}")
    return frozen


def test_the_tool_catalogue_has_not_moved_unnoticed(live, was):
    """An aggregate cannot see a swap, so this compares per tool name."""
    moved = baseline.drift(live, was, "tools")
    assert not any(moved.values()), (
        "the tool catalogue changed:\n"
        f"  added:   {moved['added'] or '-'}\n"
        f"  removed: {moved['removed'] or '-'}\n"
        f"  changed: {moved['changed'] or '-'}\n"
        "A removed tool is a lost feature and a gate failure unless it was replaced\n"
        "on purpose. A *changed* one is a schema change: the name is the same and the\n"
        f"contract is not. If this is intended: {REFREEZE}")


def test_the_tool_count_matches_the_names(live):
    """Guards the guard: a count that drifts from its own map proves nothing."""
    assert live["tool_count"] == len(live["tools"]), (
        f"tool_count={live['tool_count']} but {len(live['tools'])} names were read")


def test_no_tool_lost_its_cost_class(live, was):
    """The affordability gate prices a turn off these; an unpriced tool is free."""
    moved = baseline.drift(live, was, "tool_cost_classes")
    assert not any(moved.values()), (
        f"cost classes changed: {moved}. A tool whose class moved from `recalc` to\n"
        f"`cheap` stops being refused when the turn cannot afford it. {REFREEZE}")

    unpriced = sorted(set(live["tools"]) - set(live["tool_cost_classes"]))
    assert not unpriced, (
        f"these tools have no declared cost class, so the loop prices them at the\n"
        f"default and may promise a deadline it cannot keep: {unpriced}")


def test_the_system_prompt_has_not_moved_unnoticed(live, was):
    """Prompt identity, per section. `DOC 05 §4`: no current prompt without identity."""
    moved = baseline.drift(live, was, "prompt_sections")
    assert not any(moved.values()), (
        "the system prompt changed:\n"
        f"  added:   {moved['added'] or '-'}\n"
        f"  removed: {moved['removed'] or '-'}\n"
        f"  changed: {moved['changed'] or '-'}\n"
        f"Every prompt change is a behaviour change. If intended: {REFREEZE}")


def test_the_evidence_lane_vocabulary_has_not_moved(live, was):
    """A new lane is an authority decision, never an incidental addition."""
    assert live["evidence_lanes"] == was["evidence_lanes"], (
        f"lanes were {was['evidence_lanes']}, are now {live['evidence_lanes']}.\n"
        "A lane is a class of authority: adding one decides what may be cited and\n"
        f"from where. Record the decision in docs/cognitive-contracts.md. {REFREEZE}")


def test_the_fingerprints_follow_their_own_contents():
    """Anti-vacuity: a fingerprint that ignores a change cannot gate anything."""
    live = baseline.snapshot()
    mutated = dict(live)
    mutated["tools"] = dict(live["tools"])
    mutated["tools"]["read_file"] = "0" * 12

    assert baseline._digest(mutated["tools"]) != live["catalogue_fingerprint"], (
        "the catalogue fingerprint did not move when a tool's schema digest did")

    sections = dict(live["prompt_sections"])
    first = next(iter(sections))
    sections[first] = dict(sections[first], text="0" * 12)
    assert baseline._digest(sections) != live["prompt_fingerprint"], (
        "the prompt fingerprint did not move when a section's text did")


def test_the_drift_helper_reports_all_three_kinds():
    """The failure messages above are only useful if this is."""
    now = {"m": {"a": "1", "b": "2"}}
    old = {"m": {"b": "9", "c": "3"}}
    moved = baseline.drift(now, old, "m")
    assert moved == {"added": ["a"], "removed": ["c"], "changed": ["b"]}, moved
    assert baseline.drift({"m": {}}, {"m": {}}, "m") == {
        "added": [], "removed": [], "changed": []}
