"""A provider failure part-way through a stream (A3.3, 2026-09-08).

THE GAP
-------
`_chat_stream` retries the CREATE with a jittered backoff. Nothing retried the
ITERATION. A connection dropped after the request was accepted therefore killed the
whole turn through the handler at the bottom of `run_turn` — the user got
`events.error` and lost every round of work already done, for a fault that is
transient by definition.

THE CONDITION THAT MAKES IT SAFE
---------------------------------
**Nothing may have been emitted.** Re-running a stream that already produced text
would emit that text twice, and duplicated prose in an answer is worse than an honest
error. A partially accumulated tool call is the same hazard in a different shape: the
accumulator would hold fragments of two attempts and dispatch a call neither made.

That is why the second test here matters more than the first. Anyone can make a
retry work; the risk is retrying when you must not.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from app import brain


@pytest.fixture(autouse=True)
def _store(tmp_path, monkeypatch):
    """A private conversation store, as `test_brain.py` does: the real one is
    single-writer and a running backend holds it."""
    from app import conversations as cv
    from app.settings import settings as s

    monkeypatch.setattr(s, "DB_PATH", str(tmp_path / "midstream.sqlite3"))
    previous, cv._conn = cv._conn, None
    cv.init_db()
    yield
    if cv._conn is not None:
        cv._conn.close()
    cv._conn = previous


@pytest.fixture(autouse=True)
def _clean_carry():
    brain.forget_conversation()
    brain._clear_llm_rejection()
    yield
    brain.forget_conversation()
    brain._clear_llm_rejection()


class _ScriptedLLM:
    """One scripted round per `create`. A round is either a list of chunks or an
    object with `__aiter__` — which is how a stream that DIES part-way is scripted."""

    def __init__(self, rounds):
        self.rounds = rounds
        self.calls = 0
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    async def _create(self, **kwargs):
        round_ = self.rounds[min(self.calls, len(self.rounds) - 1)]
        self.calls += 1
        if hasattr(round_, "__aiter__"):
            return round_

        async def _stream():
            for c in round_:
                yield c
        return _stream()


@pytest.fixture
def ask(monkeypatch):
    """Run one turn against a scripted provider; return (answer_text, events)."""
    def _install(rounds, ctx=None):
        monkeypatch.setattr(brain, "_client", lambda provider: _ScriptedLLM(rounds))

        async def _go():
            return [e async for e in brain.stream_reply(
                [{"role": "user", "content": "what is the heating demand?"}],
                ctx or {"file_path": __file__, "conversation_id": "c1"})]

        events = asyncio.run(_go())
        answer = "".join(e.get("text", "") for e in events if e.get("type") == "text")
        return answer, events
    return _install


def _chunk(content: str = "", *, tool_name: str = "", tool_args: str = "",
           finish: str | None = None):
    """One SSE chunk in the shape the SDK yields."""
    delta = SimpleNamespace(content=content or None, reasoning_content=None,
                            tool_calls=None)
    if tool_name or tool_args:
        delta.tool_calls = [SimpleNamespace(
            index=0, id="call_1",
            function=SimpleNamespace(name=tool_name or None, arguments=tool_args))]
    return SimpleNamespace(
        choices=[SimpleNamespace(delta=delta, finish_reason=finish)], usage=None)


class _FailingStream:
    """Yields `before`, then raises `exc` — a stream that dies part-way through."""

    def __init__(self, before, exc):
        self._before = list(before)
        self._exc = exc

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self._before:
            return self._before.pop(0)
        raise self._exc


def _sdk_timeout():
    """The real SDK exception, built the way the SDK builds it.

    Not a hand-made object: `_classify_llm_error` reads `status_code` and the type
    NAME, so a stand-in class called `FakeTimeout` would classify as UNKNOWN and this
    test would be measuring its own fixture.
    """
    import httpx
    from openai import APITimeoutError

    return APITimeoutError(request=httpx.Request("POST", "https://api.deepseek.com"))


def test_a_timeout_is_classified_as_retryable():
    """The premise of the whole unit, checked before anything depends on it."""
    assert brain._classify_llm_error(_sdk_timeout()) == "TRANSPORT"
    assert "TRANSPORT" in brain._RETRYABLE_LLM_CODES


def test_an_unresponsive_provider_is_bounded_by_the_request_timeout(monkeypatch):
    """The SDK timeout is not the only boundary around an awaited stream."""
    class UnresponsiveLLM:
        def __init__(self):
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

        async def _create(self, **kwargs):
            await asyncio.Event().wait()

    monkeypatch.setattr(brain.settings, "BRAIN_LLM_RETRY", False)

    async def run():
        return await brain._chat_stream(UnresponsiveLLM(), timeout=0.001)

    with pytest.raises(TimeoutError):
        asyncio.run(run())


def test_a_stream_that_dies_before_emitting_anything_is_retried(ask):
    """One round burned, the turn survives, the answer arrives.

    The first attempt raises on its second chunk having produced nothing; the second
    attempt answers normally.
    """
    answer, ev = ask([
        _FailingStream([], _sdk_timeout()),
        [_chunk(content="The heating demand limit is 15 kWh/(m2a).")],
    ])
    assert "15" in answer, answer
    done = ev[-1]
    assert done["usage"]["burned_rounds"] >= 1, done["usage"]
    assert done["usage"]["answer_source"] == "model"
    assert not any(e.get("type") == "error" for e in ev), (
        "a transient mid-stream failure ended the turn instead of costing a round")


def test_a_stream_that_dies_after_emitting_text_is_not_retried(ask, monkeypatch):
    """THE ONE THAT MATTERS. Duplicated prose is worse than an honest error.

    ON THE ANSWERING ROUND, because that is the only place the hazard is real, and
    the first version of this test did not know that. Text on a RESEARCH round is
    held in `text_buf` and never reaches the user; a retry discards it, so removing
    the guard changed nothing observable and the test passed against the defect.

    `MAX_ROUNDS = 1` makes round 0 the answering round, where text streams live as it
    arrives (`brain.py`: `if last_round: ... yield events.text(out)`). The stream
    emits past TEMPLATE_SNIFF_CHARS — so `said_something` is true and the characters
    are on the wire — and then dies. A retry would send them a second time.
    """
    monkeypatch.setattr(brain, "MAX_ROUNDS", 1)
    sentence = "The heating demand limit is 15 kWh/(m2a) for the Classic standard. "
    text = sentence * 3          # comfortably past the template sniff threshold
    answer, ev = ask([
        _FailingStream([_chunk(content=text)], _sdk_timeout()),
        [_chunk(content=text)],          # the retry that must never happen
    ])
    emitted = "".join(e.get("text", "") for e in ev if e.get("type") == "text")
    assert emitted.count("Classic standard") <= 3, (
        f"the answer repeats its own text after a mid-stream retry: {emitted!r}")


def test_a_stream_that_dies_after_a_partial_tool_call_is_not_retried(ask):
    """The same hazard wearing a different shape.

    A retry would leave the accumulator holding fragments of two attempts and
    dispatch a call neither of them made.
    """
    _, ev = ask([
        _FailingStream([_chunk(tool_name="read_file", tool_args='{"path": "a')],
                       _sdk_timeout()),
        [_chunk(content="recovered")],
    ])
    calls = [e for e in ev if e.get("type") == "tool_call"]
    assert not any((c.get("args") or {}).get("path") == "a" for c in calls), (
        "a tool call assembled from two attempts was dispatched")


def test_a_non_retryable_failure_ends_the_turn_even_with_nothing_emitted(ask):
    """A 402 mid-stream can only fail again. Spending the backoff costs the turn's
    wall clock to be rejected identically."""
    import httpx
    from openai import APIStatusError

    resp = httpx.Response(402, request=httpx.Request("POST", "https://x"),
                          json={"error": {"code": "insufficient_balance"}})
    exc = APIStatusError("no credit", response=resp, body=resp.json())

    _, ev = ask([
        _FailingStream([], exc),
        [_chunk(content="this retry must never run")],
    ])
    answer = "".join(e.get("text", "") for e in ev if e.get("type") == "text")
    assert "must never run" not in answer
    assert brain.llm_rejection() is not None, (
        "a non-retryable mid-stream failure did not reach /health")


def test_the_retry_budget_is_shared_with_the_other_stall_causes():
    """One budget, because they compete for the same thing: the turn's time.

    A second, independent allowance would let a round that already burned its stall
    retries burn `MAX_STALL_RETRIES` more on transport, which is how a deadline gets
    spent on nothing.
    """
    import ast
    from pathlib import Path

    src = (Path(__file__).resolve().parents[1] / "app" / "brain.py").read_text(
        encoding="utf-8")
    tree = ast.parse(src)
    names = {n.id for n in ast.walk(tree)
             if isinstance(n, ast.Name) and "STALL" in n.id.upper()}
    assert names == {"MAX_STALL_RETRIES"}, (
        f"a second retry budget appeared: {sorted(names)}")


def test_the_retry_respects_the_round_deadline():
    """A retry that starts after the round's limit is a retry that will be cut on
    its first chunk — it spends the backoff and buys nothing.

    Read off the condition rather than driven, because forcing a real turn to sit on
    the boundary is a race; what is asserted is that the deadline is IN the decision.
    """
    import ast
    from pathlib import Path

    src = (Path(__file__).resolve().parents[1] / "app" / "brain.py").read_text(
        encoding="utf-8")
    tree = ast.parse(src)
    assign = next(n for n in ast.walk(tree)
                  if isinstance(n, ast.Assign)
                  and any(getattr(t, "id", "") == "may_retry" for t in n.targets))
    rendered = ast.dump(assign.value)
    for needed in ("round_limit", "backoff_s", "retries", "_RETRYABLE_LLM_CODES"):
        assert needed in rendered, (
            f"the mid-stream retry decision no longer considers {needed}")
