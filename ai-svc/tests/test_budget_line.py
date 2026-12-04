"""A3.9 — the loop tells the model what budget it has left.

THE HALF `runway_s` WAS MISSING. The loop has always priced its remaining TIME:
`runway_s` refuses to start a tool that cannot finish before the deadline. It has
never told the model. So a model with twelve seconds left would open a
`sweep_changes` it could not have, and the refusal arrived as a surprise the
answer then had to explain away.

THE PROPERTY THAT MATTERS MOST HERE IS WHAT THE LINE DOES NOT SAY. `token_meter`
resolves `context_window` to None until a provider config declares one, and it
says why in as many words: "a plausible 128000 nobody sourced is exactly the
unmeasured number this file's rules forbid." DeepSeek declares none. A line
telling a model it has "104,000 tokens left" out of a window nobody sourced would
be the same defect as the price table this branch just spent a day replacing —
so the line states tokens SPENT, which is measured, and adds the remaining half
only when a window actually exists.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import brain  # noqa: E402


def test_no_window_means_no_claim_about_what_is_left():
    """The doctrine, as a test: never state a number nobody sourced."""
    line = brain._budget_line(round_i=2, max_rounds=10, seconds_left=58.4,
                              tokens_used=24_100, context_window=None)
    assert "24,100 tokens used" in line
    for forbidden in ("left", "of 128,000", "remaining", "%"):
        assert forbidden not in line, (
            f"the line claims {forbidden!r} with no declared context window: "
            f"{line!r}")


def test_a_declared_window_earns_the_other_half():
    line = brain._budget_line(round_i=9, max_rounds=10, seconds_left=3.2,
                              tokens_used=131_072, context_window=200_000)
    assert "of 200,000" in line and "68,928 left" in line


def test_a_window_already_exceeded_makes_no_negative_claim():
    """`pressure_tokens_est` is an ESTIMATE, so it can exceed a real window. A
    line reading "-4,000 left" would be worse than saying nothing."""
    line = brain._budget_line(round_i=1, max_rounds=10, seconds_left=10.0,
                              tokens_used=210_000, context_window=200_000)
    assert "left" not in line and "-" not in line


def test_the_line_is_the_same_width_at_both_extremes():
    """FIXED SHAPE, and it is not cosmetic. This rides on every tool message; a
    field that grows from `9` to `100` rewrites the tail of the context on a
    schedule nobody chose."""
    narrow = brain._budget_line(round_i=0, max_rounds=10, seconds_left=120.0,
                                tokens_used=1, context_window=None)
    wide = brain._budget_line(round_i=9, max_rounds=10, seconds_left=9.0,
                              tokens_used=999_999, context_window=None)
    assert len(narrow) == len(wide), f"{len(narrow)} vs {len(wide)}"


def test_a_negative_deadline_reads_as_zero_not_as_minus_four():
    """`tool_deadline - now` goes negative the moment the deadline passes, and
    the round head computes it without clamping."""
    line = brain._budget_line(round_i=5, max_rounds=10, seconds_left=-4.2,
                              tokens_used=100, context_window=None)
    assert "-" not in line and "0s for tools" in line


# ── it reaches the model, and it is recorded as what the model saw ──────────

def test_the_composed_message_is_still_valid_json():
    """THE ASSERTION THAT WAS MISSING, and it cost a whole gate run.

    A tool message is a JSON DOCUMENT. The first version of `_with_budget`
    appended a blank line and `[budget] ...` AFTER it, which is invalid JSON —
    every consumer that parses a tool message broke, and the container gate
    caught three at once with `JSONDecodeError: Extra data`. My own test passed
    the whole time, because it compared strings and never asked whether the
    result could still be read.
    """
    import json

    line = "[budget] round  1/10 |  120s for tools | ~      1 tokens used"
    payload = json.dumps({"ok": True, "value": 42}, ensure_ascii=False)

    out = brain._with_budget(payload, line)
    parsed = json.loads(out)          # the assertion, and it is the whole point
    assert parsed["_budget"] == line
    assert parsed["ok"] is True and parsed["value"] == 42, (
        "the payload the model needs was disturbed by the budget note")


def test_no_line_leaves_the_message_byte_identical():
    payload = '{"ok": true}'
    assert brain._with_budget(payload, "") == payload


def test_a_message_that_is_not_a_json_object_is_left_alone():
    """A budget note must never cost a tool result.

    Nothing in the loop produces these today; they are the shapes that would
    silently corrupt a result if the function assumed a dict.
    """
    line = "[budget] round  1/10"
    for odd in ("not json at all", "[1, 2, 3]", '"a bare string"', "null", ""):
        assert brain._with_budget(odd, line) == odd


def test_the_tool_message_site_composes_through_that_function():
    """The one thing only the source can say: WHERE it is used.

    Placement is the design — the provider caches by prefix, so a per-round
    counter in the system prompt would invalidate the cached prefix on every
    round; carried inside the tool message it rides the tail of the context,
    where the bytes are new regardless. The composer's behaviour is tested above;
    this pins that the round loop routes the model-facing content through it, and
    that the prompt registry does not.
    """
    import inspect
    source = inspect.getsource(brain)
    site = source.index('tool_msg = {"role": "tool", "tool_call_id": slot["id"],')
    assert "_with_budget(" in source[site:site + 400], (
        "the tool message no longer composes through _with_budget")
    saw = source.index('failures.saw(tool_msg["content"])')
    assert saw > site, "failures.saw no longer reads the composed content"

    from app import prompts
    assert "[budget]" not in inspect.getsource(prompts), (
        "the budget marker reached the prompt registry, which is the cached "
        "prefix this deliberately stays out of")


def test_the_flag_exists_and_defaults_on():
    from app.settings import settings
    assert settings.BRAIN_BUDGET_LINE is True


def test_the_marker_is_stable_because_a_reader_greps_for_it():
    """`[budget]` is what makes the line findable in `turn_events` and in a
    transcript. Renaming it silently would strand every existing record."""
    assert brain._BUDGET_LINE.startswith("[budget] round ")
