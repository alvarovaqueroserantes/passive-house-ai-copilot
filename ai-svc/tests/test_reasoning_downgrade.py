"""A3.8 — the reasoning downgrade sends a value the provider will accept.

`settings.py` said the budget "downgrades to medium" until 2026-09-10, and
"medium" is NOT in `REASONING_EFFORTS`. Had the code matched its own comment,
`settings.reasoning_effort()` would have rejected it and fallen back to "high":
the downgrade would have set a flag, written `reasoning_downgraded` into `usage`,
and changed nothing on the wire — a knob reporting an effect it did not have,
which is the defect the same settings block already records about
`COPILOT_REASONING_EFFORT` itself.

`brain.py` sends "low", so the behaviour was right and only the prose was wrong.
This file is what stops them drifting apart again.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import brain  # noqa: E402
from app.settings import settings  # noqa: E402


def _downgrade_effort() -> str:
    """The literal the round loop sends when the budget is spent.

    Read from the source because the alternative is a live turn that has already
    burned 12,000 reasoning tokens. Anchored on the EXPRESSION, not on a comment:
    the match is the ternary that feeds `_extra_body`.
    """
    source = brain._extract = __import__("inspect").getsource(brain)
    m = re.search(r'else \("([a-z]+)" if reasoning_downgraded else None\)', source)
    assert m, ("the downgrade no longer picks an effort with that expression; "
               "this test must be re-anchored rather than deleted")
    return m.group(1)


def test_the_downgrade_sends_an_effort_the_validator_accepts():
    effort = _downgrade_effort()
    assert effort in settings.REASONING_EFFORTS, (
        f"the downgrade sends {effort!r}, which is not in "
        f"{settings.REASONING_EFFORTS}. `reasoning_effort()` would fall back to "
        f"'high', so the downgrade would report itself in `usage` and change "
        f"nothing on the wire.")


def test_the_downgrade_is_actually_cheaper_than_the_default():
    """A "downgrade" to the same or a deeper tier is a no-op wearing a name."""
    order = list(settings.REASONING_EFFORTS)     # off < low < high < max
    effort = _downgrade_effort()
    assert order.index(effort) < order.index(settings.COPILOT_REASONING_EFFORT), (
        f"downgrading from {settings.COPILOT_REASONING_EFFORT!r} to {effort!r} "
        f"is not a reduction")


def test_no_comment_claims_the_downgrade_goes_to_a_value_that_does_not_exist():
    """The specific stale claim A3.8 was raised for, checked by MEANING.

    The first version of this test scanned a 1,200-character window around
    `COPILOT_MAX_REASONING_TOKENS` and stopped catching the regression as soon as
    another settings block landed between them — a guard measured by distance
    rather than by content. This one looks for the CLAIM anywhere in the file:
    a line that says the effort is downgraded, and names something the validator
    would reject.

    The historical note explaining the old error is allowed to say "medium", and
    is what the exclusion is for. Its shape is the explanation, not the claim.
    """
    import inspect
    source = inspect.getsource(type(settings))
    valid = set(settings.REASONING_EFFORTS)
    bad = []
    for line in source.splitlines():
        text = line.strip()
        if not text.startswith("#"):
            continue
        if "downgrad" not in text.lower():
            continue
        for word in re.findall(r'"([a-z]+)"|\*\*"([a-z]+)"\*\*', text):
            name = word[0] or word[1]
            if name and name not in valid and name.isalpha() and len(name) > 2:
                bad.append(text)
    assert not bad, (
        f"a comment says the reasoning effort downgrades to a value "
        f"`reasoning_effort()` would reject: {bad}")
