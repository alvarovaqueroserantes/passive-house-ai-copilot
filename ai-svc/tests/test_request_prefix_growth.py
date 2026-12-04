"""Where the cacheable prefix of a request dies, measured — the baseline C5 lacked.

C5 ("runtime context projection: volatile state out of the head block") is NOT built.
Three measurements, taken before writing any of it, are why, and this file is the one
piece of it worth having on its own: the check that would tell anyone who builds it
later whether it did anything.

WHAT WAS MEASURED, AND WHAT IT COST THE UNIT.

1. The plan's motivating example is false. It says ``_cost_notice`` has a text that
   "depends on the remaining seconds, so it differs turn-to-turn BY CONSTRUCTION".
   It is called ``_cost_notice(tools, settings.COPILOT_DEADLINE_S - ANSWER_RESERVE_S)``
   — a CONSTANT. Its text varies with the tool list and with nothing else, so it is
   stable for every turn of a conversation in one mode. The single largest item on
   the plan's list of volatile head content is not volatile.

2. The list is stale in the other direction too: the plan names seven notices; the
   function emits up to ten, and ``_settled_notice`` is not among the seven.

3. C5's own acceptance gate — "measure ``cacher.report()`` across turns before and
   after" — cannot be executed. ``BodyEPromptCacher`` is constructed per turn inside
   ``_cache_setup``, so no cross-turn report exists; ``check_drift`` compares rounds
   WITHIN one turn; and no consumer of a cache ratio exists anywhere in ``web/``.
   A unit whose gate cannot run is a unit whose benefit is a matter of opinion.

WHAT THIS FILE PINS INSTEAD.

The one assertion neither a builder nor a reviewer can fake: build the request for
turn N and turn N+1 of the same conversation, and measure the common byte prefix.
Today it reaches past the anchor — the anchor, the workbook notice and the cost
notice are all byte-stable — and it dies at the first notice that carries state from
the previous turn. If C5 is ever built, THE SHARED HISTORY MUST FALL INSIDE THE
COMMON PREFIX, and this test says so in a way that fails while it does not.

The number here also corrects a figure that was reported during this wave's review as
"it stops dead at the anchor". It does not; it runs 1,295 bytes further.
"""
from __future__ import annotations

import json

import pytest

import app.brain as brain

CTX = {"file_path": "C:/tmp/Client.xlsx", "conversation_id": "c1"}
CARRIED = {"a1234567890": {"ref_id": "a1234567890", "kind": "cell", "label": "heating",
                           "value": 80.99, "unit": "kWh/(m2a)",
                           "lane": "exact_recalc", "tool": "evaluate_change"}}
DEAD_ENDS = [{"kind": "breaks_model", "tool": "sweep_changes",
              "changes": {"frame_component": "X"}, "count": 1}]
FIRST_QUESTION = "what is the heating demand?"
#: NEITHER turn may be an optimization request, and this line is why.
#:
#: The follow-up here used to read *"and if I improve the glazing?"*, and it was
#: invisible: `"heating demand"` was itself an optimization term, so turn 1 was
#: misrouted too and BOTH turns carried `_optimization_route_note`'s system
#: message. The route note cancelled out, and this file measured a prefix with
#: a confound in both arms. Once the classifier stopped firing on a topic noun
#: (2026-09-17) the asymmetry surfaced here: turn 2 gained a message turn 1 did
#: not have, and the prefix died at the route rather than at the carry.
#:
#: The route note is TURN-LOCAL — it is derived from the current user message —
#: so it is not what this file is about. It gets its own test at the bottom.
FOLLOW_UP = "and what is the glazing U-value?"


def _wire(messages: list[dict]) -> str:
    """The messages as they would be serialised for the provider."""
    return "".join(json.dumps(m, sort_keys=True, ensure_ascii=False) for m in messages)


def _common_prefix(a: str, b: str) -> int:
    n = 0
    while n < min(len(a), len(b)) and a[n] == b[n]:
        n += 1
    return n


@pytest.fixture
def two_turns():
    tools = brain._tools_for(CTX)
    _, system_text = brain._cache_setup(tools, CTX)
    turn1 = brain._opening_messages(
        [{"role": "user", "content": FIRST_QUESTION}], CTX, tools,
        system_text=system_text)
    turn2 = brain._opening_messages(
        [{"role": "user", "content": FIRST_QUESTION},
         {"role": "assistant", "content": "80.99 kWh/(m2a) [a1234567890]"},
         {"role": "user", "content": FOLLOW_UP}],
        CTX, tools, carried=CARRIED, dead_ends=DEAD_ENDS, system_text=system_text)
    return turn1, turn2, system_text


def test_the_prefix_reaches_past_the_anchor(two_turns):
    """Not "it stops dead at the anchor" — measured, it runs well past it, because
    the workbook notice and the cost notice are both byte-stable across turns."""
    turn1, turn2, system_text = two_turns
    a, b = _wire(turn1), _wire(turn2)
    anchor_bytes = len(json.dumps(turn1[0], sort_keys=True, ensure_ascii=False))
    common = _common_prefix(a, b)
    assert common > anchor_bytes
    assert common - anchor_bytes > 1000, (
        "the two stable notices after the anchor are worth about 1.2 KB; if this "
        "shrank, something turned one of them volatile")


def test_the_cost_notice_is_stable_and_the_plan_says_otherwise(two_turns):
    """`_cost_notice(tools, COPILOT_DEADLINE_S - ANSWER_RESERVE_S)` — a constant.
    Asserted directly rather than inferred from the prefix, so the reason survives
    even if the prefix measurement is later restructured."""
    turn1, turn2, _ = two_turns
    costs = [m["content"] for m in turn1 + turn2 if m["content"].startswith("TOOL COSTS.")]
    assert len(costs) == 2
    assert costs[0] == costs[1]


def test_the_prefix_dies_at_the_first_notice_carrying_last_turns_state(two_turns):
    """And names which one, so a change of order is legible as a change of order."""
    turn1, turn2, _ = two_turns
    a, b = _wire(turn1), _wire(turn2)
    n = _common_prefix(a, b)
    assert b[n:n + 60].startswith("Established earlier in this conversation")
    # …and the thing turn 1 had there instead was already the history.
    assert FIRST_QUESTION in a[n:n + 120]


def test_the_shared_history_is_outside_the_prefix_and_that_is_the_whole_of_c5(two_turns):
    """THE ASSERTION A FUTURE C5 MUST FLIP.

    Both turns contain the first question verbatim. Today it falls AFTER the
    divergence, because the carry and dead-end notices are inserted ahead of the
    history — so every byte of a conversation's history is re-sent uncached on any
    turn where the carry changed, which is most of them.

    Move the volatile block to the tail and this assertion becomes false: the shared
    history joins the common prefix, and the win is the length of that history rather
    than the ~470 bytes of the notices themselves.

    **THAT WIN IS NOW MEASURED, against the provider (A3.7, 2026-09-10).**
    `ai-svc/scripts/measure_carry_prefix_cache.py` sends turn N and turn N+1 in
    both shapes and reads `prompt_cache_hit_tokens`:

        shared history   arm A (today)        arm B (notices at the tail)
           345 chars     8,448 / 8,927 94.6%  8,448 /  8,931  94.6%   delta      0
         2,241 chars     8,448 / 9,491 89.0%  9,088 /  9,495  95.7%   delta   +640
         7,631 chars     8,448 /11,089 76.2%  10,624/ 11,093  95.8%   delta +2,176

    Arm A's cached prefix is **frozen at 8,448 tokens** however long the
    conversation gets — which is this test, confirmed from the outside. Arm B's
    grows with the history and holds ~95.8 %.

    **AND THE MONEY IS SMALL.** At the rates measured the same week, 2,176 tokens
    moved from miss to hit is $0.0027 a turn on `deepseek-v4-pro` and $0.0006 on
    flash — $2.73 per thousand long turns. So C5 is a CONTEXT-PRESSURE and
    latency argument, not a cost one, and anybody selling it as a cost saving is
    quoting a number nobody measured.

    Still not built here, and the reason is unchanged: the carry and dead-end
    notices are CORRECTIONS the model currently obeys in the system role, and
    moving them to a user-role snapshot changes how they are weighted. The cache
    figure is permission to run the live agent evaluation, never permission to
    ship.
    """
    turn1, turn2, _ = two_turns
    n = _common_prefix(_wire(turn1), _wire(turn2))
    assert FIRST_QUESTION in _wire(turn1) and FIRST_QUESTION in _wire(turn2)
    assert _wire(turn2).index(FIRST_QUESTION) > n, (
        "the shared history is inside the common prefix — if this is intentional, "
        "C5 (or something like it) has landed and this test should be inverted, "
        "with the new baseline recorded here")


def test_the_volatile_block_is_what_it_is_claimed_to_be(two_turns):
    """Anti-vacuity for the three tests above: the notices actually exist in turn 2
    and actually do not exist in turn 1. Without this, all of them would pass over a
    fixture where nothing was carried at all."""
    turn1, turn2, _ = two_turns
    t1 = [m["content"][:40] for m in turn1]
    t2 = [m["content"][:40] for m in turn2]
    assert len(turn2) - len(turn1) == 4          # carry + dead ends + 2 history rows
    assert not any(c.startswith("Established earlier") for c in t1)
    assert any(c.startswith("Established earlier") for c in t2)
    assert any(c.startswith("KNOWN DEAD ENDS") for c in t2)
    # The confound this file used to carry in both arms. Neither question asks
    # for anything to be changed, so neither turn may hold a route.
    assert not any(c.startswith("OPTIMIZATION ROUTE") for c in t1 + t2)


def test_an_optimization_follow_up_kills_the_prefix_earlier_than_the_carry_does():
    """A turn-local note, recorded here because this file is the prefix baseline.

    ``_optimization_route_note`` is appended from the CURRENT user message, ahead
    of the carry and dead-end notices. So a plain turn followed by an
    optimization turn diverges at the route — earlier than the carry, and for a
    different reason. It was invisible until 2026-09-17 because the classifier
    fired on the topic noun alone, which put a route on the plain turn too.

    Not a regression and not a target: an optimization turn is a turn that is
    about to spend ~55 s recalculating, and ~400 bytes of uncached prefix is not
    what that turn costs.
    """
    tools = brain._tools_for(CTX)
    _, system_text = brain._cache_setup(tools, CTX)
    plain = brain._opening_messages(
        [{"role": "user", "content": FIRST_QUESTION}], CTX, tools,
        system_text=system_text)
    optimizing = brain._opening_messages(
        [{"role": "user", "content": FIRST_QUESTION},
         {"role": "assistant", "content": "80.99 kWh/(m2a) [a1234567890]"},
         {"role": "user", "content": "and if I improve the glazing?"}],
        CTX, tools, system_text=system_text)

    assert not any(m["content"].startswith("OPTIMIZATION ROUTE") for m in plain)
    assert any(m["content"].startswith("OPTIMIZATION ROUTE") for m in optimizing)

    n = _common_prefix(_wire(plain), _wire(optimizing))
    assert _wire(optimizing)[n:n + 60].startswith("OPTIMIZATION ROUTE")
