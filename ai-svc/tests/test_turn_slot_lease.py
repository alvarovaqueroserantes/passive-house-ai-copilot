"""The turn slot is released on every path out of the handler, including the two
that never reach the body.

The lease was acquired NINE LINES above the `try` that releases it, with an
`await …run_sync(conversations.messages)` in between. Two reachable escapes leaked
it, both reproduced by review: the prologue raising (SQLite "database is locked")
and a client disconnecting inside that await.

`SessionSlots.reset()` is tests-only, so a leaked key is held for the LIFE OF THE
WORKER — and production runs one worker at capacity 1. Measured at that capacity:
every later workbook upload blocked the lane's single worker for the full 600 s
`JOB_SLOT_WAIT_S` and then failed, while `Briefing.tsx` polled `ready:false` for
ten minutes and the graph never compiled. `_warm_graph_bg` was a daemon thread
that always compiled before this wave, so it was a regression — on the very
client-disconnect path `main.py` says it cares about.

These tests drive the LEASE, not `main.gen()`: the defect was the ordering of an
acquire against a `try`, and that ordering is what is asserted, in the same shape
the handler now has.
"""

from __future__ import annotations

import pytest

from app import jobs_runner


@pytest.fixture
def slots():
    s = jobs_runner.SessionSlots()
    yield s
    s.reset()


def _handler(slots, key, *, raise_in_prologue=False, raise_in_body=False):
    """The handler's shape after the fix: acquire INSIDE the try."""
    hold = None
    try:
        hold = slots.turn_slot(key)
        if raise_in_prologue:
            raise RuntimeError("database is locked")
        if raise_in_body:
            raise GeneratorExit  # what a client disconnect raises into a generator
        return "ok"
    finally:
        if hold is not None:
            hold.release()


def test_the_normal_path_releases(slots):
    assert _handler(slots, "wb") == "ok"
    assert slots.snapshot()["distinct"] == 0


def test_a_prologue_that_raises_releases(slots):
    """The SQLite-locked case. Before the fix this left `held = 1` forever."""
    with pytest.raises(RuntimeError):
        _handler(slots, "wb", raise_in_prologue=True)
    assert slots.snapshot()["distinct"] == 0


def test_a_client_disconnect_before_the_body_releases(slots):
    """`GeneratorExit` is what a disconnect raises into a streaming handler."""
    with pytest.raises(GeneratorExit):
        _handler(slots, "wb", raise_in_body=True)
    assert slots.snapshot()["distinct"] == 0


def test_the_lane_still_works_after_a_failed_turn(slots):
    """The consequence, not just the counter.

    At production capacity 1 a leaked key starves the lane permanently. This
    asserts the property that matters to a user: after a turn that died in its
    prologue, the next acquirer gets the slot.
    """
    with pytest.raises(RuntimeError):
        _handler(slots, "wb", raise_in_prologue=True)
    hold = slots.turn_slot("wb")
    try:
        assert slots.snapshot()["distinct"] == 1
    finally:
        hold.release()
    assert slots.snapshot()["distinct"] == 0


def test_the_handler_acquires_inside_its_try(slots):
    """Read the source, because the defect was ordering and nothing else.

    A counter test passes on both spellings if the body never raises; only the
    ORDER of the acquire against the `try` distinguishes them.
    """
    import inspect
    import re

    from app import main

    src = inspect.getsource(main)
    i = src.index("turn_hold = jobs_runner.slots.turn_slot(turn_key)")
    before = src[:i]
    # The nearest `try:` above the acquire must be nearer than the nearest
    # `turn_hold = None`, i.e. the acquire sits inside the try.
    assert "try:" in before, "no `try:` precedes the turn-slot acquire"
    assert before.rindex("try:") > before.rindex("turn_hold = None"), (
        "the turn slot is acquired OUTSIDE the try that releases it — a prologue "
        "that raises, or a client disconnect, leaks the lease for the life of the "
        "worker, and production runs one worker at capacity 1")
    assert re.search(r"if turn_hold is not None:\s*\n\s*turn_hold\.release\(\)", src), (
        "the release must tolerate a None hold, or a failed acquire is masked by "
        "an AttributeError inside the finally")
