"""Can an agent turn run inside a job body? The seam Ralph rests on, measured.

WHY THIS FILE EXISTS. Wave 7 declined to build the Ralph loop, and one of the
reasons was that nobody had ever run the thing it is made of. `brain.stream_reply`
is an ``async def -> AsyncIterator[dict]`` whose only production caller is
``main.py`` inside an async request; a job body is a **synchronous**
``Callable[[], Any]`` invoked directly on a plain daemon thread with no event
loop (``jobs_runner._execute`` -> ``fn()``, worker thread at ``_Lane._ensure_worker``).

Everything about that is plausible and none of it had been tried. Four things
could have made it impossible, and each would have been discovered late:

  * ``asyncio.run`` needs to create and own an event loop on that thread;
  * SQLite connections are refused across threads unless the module opened them
    with ``check_same_thread=False``, and every turn now reads and writes
    ``app.conversations`` because the carry stopped being process-only after
    test 7;
  * the durable carry is a write-through cache over that same handle;
  * a workbook-lane job holds the session slot while it runs, so a turn inside
    one is a turn holding a lease it did not take.

These tests answer it by running a real turn — the real loop, the real ledger,
the real store — with only the LLM stubbed. **They are the evidence for or
against the whole of Wave 8**, so they assert the turn's OUTPUT and not merely
that nothing raised: a body that swallowed an exception and returned an empty
list would pass "it did not crash" and prove nothing.
"""
from __future__ import annotations

import asyncio
import threading
import time
from types import SimpleNamespace

import pytest

from app import brain, conversations, jobs_runner, phpp_brain
from app.settings import settings

ALICE = "alice@example.com"


# ── the scripted model, copied in shape from tests/test_brain.py ─────────────

def _chunk(content=None, finish_reason=None, usage=None):
    delta = SimpleNamespace(content=content or None, tool_calls=None,
                            reasoning_content=None)
    return SimpleNamespace(
        choices=[SimpleNamespace(delta=delta, finish_reason=finish_reason)],
        usage=usage)


class ScriptedLLM:
    """One scripted round per ``create`` call. Records the thread it ran on."""

    def __init__(self, text: str):
        self.text = text
        self.threads: list[str] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    async def _create(self, **kwargs):
        self.threads.append(threading.current_thread().name)

        async def _stream():
            yield _chunk(content=self.text)
            yield _chunk(finish_reason="stop")
        return _stream()


ANSWER = "The heating demand is 80.99 kWh/(m2a)."


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DB_PATH", str(tmp_path / "seam.sqlite3"))
    previous, conversations._conn = conversations._conn, None
    conversations.init_db()
    brain.forget_conversation()
    yield conversations
    brain.forget_conversation()
    if conversations._conn is not None:
        conversations._conn.close()
    conversations._conn = previous


@pytest.fixture
def runner(monkeypatch):
    """A private lane set, torn down after the test."""
    jobs_runner.slots.reset()
    monkeypatch.setattr(phpp_brain, "_MAX_SESSIONS", 1, raising=False)
    yield jobs_runner
    jobs_runner.drain(10)
    jobs_runner.slots.reset()


def _turn(history, ctx):
    """One agent turn, consumed to a list. The shape a job body would use."""
    async def _go():
        return [e async for e in brain.stream_reply(history, ctx)]
    return asyncio.run(_go())


QUESTION = [{"role": "user", "content": "what is the heating demand?"}]


def _ctx(cid: str) -> dict:
    return {"file_path": __file__, "conversation_id": cid}


def _answer_text(events: list[dict]) -> str:
    return "".join(e.get("text") or "" for e in events if e.get("type") == "text")


# ── the control: the same turn on the main thread ────────────────────────────

def test_the_same_turn_on_the_main_thread_is_the_control(store, monkeypatch):
    """Every assertion below compares against this. Without it, "the job produced
    an answer" would not distinguish a working seam from a turn that degrades
    identically everywhere."""
    llm = ScriptedLLM(ANSWER)
    monkeypatch.setattr(brain, "_client", lambda provider: llm)
    events = _turn(QUESTION, _ctx("control"))
    assert _answer_text(events) == ANSWER
    assert any(e.get("type") == "done" for e in events)
    assert llm.threads == ["MainThread"]


# ── the seam ─────────────────────────────────────────────────────────────────

def test_an_agent_turn_runs_to_completion_inside_a_job_body(store, runner, monkeypatch):
    """THE MEASUREMENT WAVE 7 SAID NOBODY HAD MADE.

    A job body is synchronous, on a daemon thread, with no event loop. This runs
    a real turn there — real loop, real ledger, real SQLite store — and asserts
    the ANSWER, not the absence of an exception.
    """
    llm = ScriptedLLM(ANSWER)
    monkeypatch.setattr(brain, "_client", lambda provider: llm)
    box: dict = {}

    def body():
        box["thread"] = threading.current_thread().name
        box["events"] = _turn(QUESTION, _ctx("in-a-job"))
        return {"events": len(box["events"])}

    job = jobs_runner.submit("agent_turn", body, owner=ALICE,
                             lane=jobs_runner.LANE_HOUSEKEEPING)
    assert jobs_runner.drain(30), "the lane did not finish the job"

    row = conversations.get_job(job["id"])
    assert row["status"] == conversations.JOB_DONE, row.get("exit_detail")
    assert box.get("thread") != "MainThread", "the body did not run on a worker thread"
    assert _answer_text(box["events"]) == ANSWER
    assert any(e.get("type") == "done" for e in box["events"])
    # …and the model call itself happened on that worker thread, not marshalled
    # back to the main one by something in between.
    assert llm.threads and llm.threads[0] == box["thread"]


def test_the_turn_writes_through_to_the_store_from_the_lane_thread(store, runner,
                                                                   monkeypatch):
    """SQLite refuses a connection used from a thread other than the one that
    opened it unless the module said otherwise, and every turn touches the store
    because the carry is a write-through cache over it. If this seam were closed,
    the failure would be a `ProgrammingError` deep inside a background job — the
    least observable place in the system."""
    llm = ScriptedLLM(ANSWER)
    monkeypatch.setattr(brain, "_client", lambda provider: llm)
    cid = conversations.create(title="seam", owner=ALICE)["id"]

    def body():
        events = _turn(QUESTION, _ctx(cid))
        conversations.append(cid, "assistant", _answer_text(events))
        return {"ok": True}

    job = jobs_runner.submit("agent_turn_write", body, owner=ALICE,
                             lane=jobs_runner.LANE_HOUSEKEEPING)
    assert jobs_runner.drain(30)
    assert conversations.get_job(job["id"])["status"] == conversations.JOB_DONE

    rows = conversations.messages(cid)
    assert any(m.get("content") == ANSWER for m in rows), \
        "the turn ran but nothing reached the store"


def test_a_workbook_lane_job_holds_the_session_slot_for_the_whole_turn(store, runner,
                                                                       monkeypatch):
    """THE SENTENCE THAT MAKES RALPH DANGEROUS, ASSERTED RATHER THAN ARGUED.

    ``_execute`` wraps the whole of ``fn()`` in the lease, so a job on the
    workbook lane holds the single session slot for its entire life. For a 70 s
    graph compile that is correct. For a multi-round loop it is a lease measured
    in tens of minutes on a box with ONE slot — and this test is what a future
    Wave 8 has to make false by taking the slot per ROUND instead.
    """
    llm = ScriptedLLM(ANSWER)
    monkeypatch.setattr(brain, "_client", lambda provider: llm)
    held_during: list = []
    inside = threading.Event()
    release = threading.Event()

    def body():
        held_during.append(jobs_runner.slots.snapshot()["distinct"])
        inside.set()
        release.wait(10)
        _turn(QUESTION, _ctx("slot-holder"))
        return {"ok": True}

    job = jobs_runner.submit("agent_turn_gated", body, owner=ALICE,
                             lane=jobs_runner.LANE_WORKBOOK,
                             workbook_path=__file__)
    assert inside.wait(20), "the gated job never started"
    # The precondition: a slot IS held while the body runs.
    assert jobs_runner.slots.snapshot()["distinct"] == 1
    release.set()
    assert jobs_runner.drain(30)

    assert conversations.get_job(job["id"])["status"] == conversations.JOB_DONE
    assert held_during == [1]
    # …and it is given back when the body returns, not leaked.
    assert jobs_runner.slots.snapshot()["distinct"] == 0


def test_two_turns_in_one_job_do_not_leak_an_event_loop(store, runner, monkeypatch):
    """A Ralph round is one turn; a run is many, sequentially, in one body.
    ``asyncio.run`` closes the loop it made, so the second round must be able to
    make another — a leaked loop would fail on round 2, i.e. never in a test that
    ran one round."""
    llm = ScriptedLLM(ANSWER)
    monkeypatch.setattr(brain, "_client", lambda provider: llm)
    box: dict = {}

    def body():
        box["rounds"] = [_answer_text(_turn(QUESTION, _ctx(f"round-{i}")))
                         for i in range(3)]
        return {"rounds": len(box["rounds"])}

    job = jobs_runner.submit("agent_rounds", body, owner=ALICE,
                             lane=jobs_runner.LANE_HOUSEKEEPING)
    assert jobs_runner.drain(60)
    assert conversations.get_job(job["id"])["status"] == conversations.JOB_DONE, \
        conversations.get_job(job["id"]).get("exit_detail")
    assert box.get("rounds") == [ANSWER, ANSWER, ANSWER]


def test_a_turn_that_raises_inside_a_job_fails_the_job_and_frees_the_slot(store, runner,
                                                                          monkeypatch):
    """The failure path matters more than the happy one: a Ralph round that dies
    must not take the platform's only session slot with it. CLAUDE.md records a
    turn-slot lease leak that permanently disabled graph compilation."""
    def exploding(provider):
        raise RuntimeError("the provider is gone")

    monkeypatch.setattr(brain, "_client", exploding)

    def body():
        return _turn(QUESTION, _ctx("boom"))

    job = jobs_runner.submit("agent_turn_boom", body, owner=ALICE,
                             lane=jobs_runner.LANE_WORKBOOK,
                             workbook_path=__file__)
    assert jobs_runner.drain(30)
    row = conversations.get_job(job["id"])
    # The turn's own error handling may absorb it into an `error` event rather
    # than raising — either is acceptable; leaking the slot is not.
    assert row["status"] in (conversations.JOB_DONE, conversations.JOB_FAILED)
    assert jobs_runner.slots.snapshot()["distinct"] == 0
    assert jobs_runner.slots.snapshot()["turn_overruns"] == 0
