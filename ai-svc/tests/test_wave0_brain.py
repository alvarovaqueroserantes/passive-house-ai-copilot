"""Wave 0 instrumentation on the agent loop.

Four things are under test here, and none of them is the model's judgement:

* the **request header** — what produced a turn (models, effort, tool set,
  round ceiling, deadline), which a stored turn carried nowhere;
* **malformed tool arguments** — which used to degrade to ``{}`` and RUN;
* the **CONTEXT_WINDOW** class, which the retry taxonomy's own docstring
  promised and the code could not return;
* the **durable turn-event log**, and its two hard properties: it is off under
  its flag, and it can never break a turn.

Everything runs against a scripted fake LLM, in the shape ``tests/test_brain.py``
established: each test states exactly what the model emits, so what is measured
is the loop. No network, no workbook, no recalculation.
"""
from __future__ import annotations

import asyncio
import re
from types import SimpleNamespace

import pytest

from app import brain, events as events_mod, evidence
from app.settings import settings


# ── scripted fake LLM (same shape as tests/test_brain.py) ─────────────────────

def _chunk(*, content: str = "", reasoning: str = "", tool_calls=None, usage=None,
           finish_reason=None):
    delta = SimpleNamespace(content=content or None, tool_calls=tool_calls,
                            reasoning_content=reasoning or None)
    return SimpleNamespace(choices=[SimpleNamespace(delta=delta,
                                                    finish_reason=finish_reason)],
                           usage=usage)


def _tc(index: int, call_id: str, name: str, args: str):
    return SimpleNamespace(index=index, id=call_id,
                           function=SimpleNamespace(name=name, arguments=args))


class FakeLLM:
    """Replays one scripted round per ``create`` call and records its kwargs."""

    def __init__(self, rounds: list[list]):
        self.rounds = rounds
        self.calls: list[dict] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    async def _create(self, **kwargs):
        self.calls.append({**kwargs,
                           "messages": [{**m} for m in kwargs.get("messages") or []]})
        chunks = self.rounds[min(len(self.calls) - 1, len(self.rounds) - 1)]

        async def _stream():
            for c in chunks:
                yield c
        return _stream()


def _run(history, ctx=None, **kw):
    async def _go():
        return [e async for e in brain.stream_reply(history, ctx or {}, **kw)]
    return asyncio.run(_go())


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    """A private conversation store — the real one is single-writer and live."""
    from app import conversations as cv

    monkeypatch.setattr(settings, "DB_PATH", str(tmp_path / "wave0.sqlite3"))
    previous, cv._conn = cv._conn, None
    cv.init_db()
    yield cv
    if cv._conn is not None:
        cv._conn.close()
    cv._conn = previous


@pytest.fixture(autouse=True)
def _clean_carry():
    """The conversation carry is process-global; no test may inherit another's."""
    brain.forget_conversation()
    yield
    brain.forget_conversation()


@pytest.fixture
def ask(monkeypatch):
    """Install a scripted LLM and return a caller for one turn."""
    default_ctx = {"file_path": __file__, "conversation_id": "c1"}

    def _install(rounds, *, dispatch=None, ctx=default_ctx, history=None):
        llm = FakeLLM(rounds)
        monkeypatch.setattr(brain, "_client", lambda provider: llm)
        if dispatch is not None:
            monkeypatch.setattr(brain.toolkit, "dispatch", dispatch)
        ev = _run(history or [{"role": "user", "content": "what is the heating demand?"}],
                  ctx)
        return llm, ev
    return _install


@pytest.fixture
def turn_events(monkeypatch):
    """Capture every ``append_turn_event`` call.

    Installed with ``raising=False`` on purpose: ``app/conversations.py`` is
    another agent's file in this wave, so these tests must measure the loop's
    EMISSION contract whether or not the sink has landed yet.
    """
    rows: list[dict] = []

    def _append(**kw):
        rows.append(kw)
        return f"ev{len(rows)}"

    from app import conversations as cv
    monkeypatch.setattr(cv, "append_turn_event", _append, raising=False)
    return rows


def _types(ev):
    return [e["type"] for e in ev]


def _first(ev, type_):
    return next(e for e in ev if e["type"] == type_)


def _all(ev, type_):
    return [e for e in ev if e["type"] == type_]


# ── 0.4 the per-turn request header ───────────────────────────────────────────

HEADER_KEYS = {"turn_id", "loop_model", "answer_model", "reasoning_effort",
               "tools", "tools_hash", "anchor", "max_rounds", "deadline_s",
               "started_at", "deadline_at"}


def test_done_carries_the_request_header(ask):
    """A stored turn used to record what it COST and never what RAN it."""
    _, ev = ask([[_chunk(content="80.99 kWh/(m2a).")]])
    header = _first(ev, "done")["header"]

    assert set(header) == HEADER_KEYS
    assert re.fullmatch(r"[0-9a-f]{32}", header["turn_id"])
    assert header["loop_model"] == settings.provider_model("deepseek")
    assert header["answer_model"] == settings.answer_model("deepseek")
    assert header["max_rounds"] == brain.MAX_ROUNDS
    assert header["deadline_s"] == settings.COPILOT_DEADLINE_S
    # An epoch instant, not a monotonic reading: a monotonic number means nothing
    # to anything outside the process that took it.
    assert header["deadline_at"] == header["started_at"] + header["deadline_s"]
    assert header["started_at"] > 1_600_000_000


def test_the_header_records_the_tool_set_that_was_offered(ask):
    """Two turns that disagree must be separable by what CHANGED between them."""
    _, with_file = ask([[_chunk(content="ok")]])
    _, knowledge = ask([[_chunk(content="ok")]], ctx={"conversation_id": "c2"})

    file_tools = _first(with_file, "done")["header"]["tools"]
    knowledge_tools = _first(knowledge, "done")["header"]["tools"]

    assert set(knowledge_tools) == set(brain.KNOWLEDGE_TOOLS - brain.WEB_TOOLS)
    assert set(knowledge_tools) < set(file_tools), "knowledge mode offers fewer tools"
    # The hash is the F1 cacher's own anchor hash, not a second hash of the same
    # list that could drift from it — so a different tool set is a different hash.
    assert (_first(with_file, "done")["header"]["tools_hash"]
            != _first(knowledge, "done")["header"]["tools_hash"])


def test_the_header_records_the_turns_reasoning_effort(ask):
    _, ev = ask([[_chunk(content="ok")]],
                ctx={"file_path": __file__, "conversation_id": "c1",
                     "reasoning_effort": "low"})
    assert _first(ev, "done")["header"]["reasoning_effort"] == "low"


def test_an_invalid_effort_is_recorded_as_the_one_actually_used(ask):
    """settings.reasoning_effort falls back to high; the header must not claim
    the value that was rejected."""
    _, ev = ask([[_chunk(content="ok")]],
                ctx={"file_path": __file__, "conversation_id": "c1",
                     "reasoning_effort": "turbo"})
    assert _first(ev, "done")["header"]["reasoning_effort"] == "high"


def test_the_header_survives_a_turn_that_failed(ask, monkeypatch):
    """Built before the first round, so a turn that dies still says what ran it."""
    llm = FakeLLM([[_chunk(content="never")]])

    async def _boom(**kwargs):
        raise RuntimeError("provider exploded")

    llm.chat.completions.create = _boom
    monkeypatch.setattr(brain, "_client", lambda provider: llm)
    ev = _run([{"role": "user", "content": "q"}],
              {"file_path": __file__, "conversation_id": "c1"})

    assert "error" in _types(ev)
    assert set(_first(ev, "done")["header"]) == HEADER_KEYS


# ── 0.6 malformed tool arguments ──────────────────────────────────────────────

def test_malformed_tool_arguments_are_refused_not_dispatched(ask, monkeypatch):
    """They used to degrade to ``{}`` and RUN — a call whose arguments were
    silently replaced with nothing, with no trace of the substitution."""
    monkeypatch.setattr(settings, "TOKEN_METER", True)
    seen: list[dict] = []

    def dispatch(name, args, ctx, request_id=None):
        seen.append(args)
        return evidence.result({"ok": 1}, [])

    _, ev = ask([[_chunk(tool_calls=[_tc(0, "t1", "read_file", "{not json")])],
                 [_chunk(content="I could not read that call.")]],
                dispatch=dispatch)

    assert seen == [], "the tool must not run on arguments nobody could read"
    result = _first(ev, "tool_result")
    assert result["ok"] is False
    assert "not valid JSON" in result["error"]
    assert "JSON object" in result["guidance"]

    usage = _first(ev, "done")["usage"]
    assert usage["malformed_tool_args"] == 1
    assert usage["refused_calls"] == 1
    assert usage["tool_calls"] == 0


def test_a_malformed_call_does_not_kill_the_turn(ask):
    """The loop continues: the next round still answers, from real evidence."""
    ref = evidence.cell_ref("Verification!I36", label="Heating demand", value=15.2)
    _, ev = ask([[_chunk(tool_calls=[_tc(0, "t1", "read_file", "{oops")])],
                 [_chunk(tool_calls=[_tc(0, "t2", "read_file", '{"file_path": "x"}')])],
                 [_chunk(content="Heating demand is 15.2 kWh/(m2a).")]],
                dispatch=lambda *a, **k: evidence.result({"kpi": 15.2}, [ref]))

    assert "".join(e["text"] for e in _all(ev, "text")).startswith("Heating demand")
    usage = _first(ev, "done")["usage"]
    assert usage["malformed_tool_args"] == 1
    assert usage["tool_calls"] == 1, "the well-formed retry ran"
    assert usage["answer_source"] == "model"


def test_valid_json_that_is_not_an_object_is_refused_too(ask):
    """`[1, 2]` parses. It is still not a set of arguments."""
    seen: list[dict] = []
    _, ev = ask([[_chunk(tool_calls=[_tc(0, "t1", "read_file", "[1, 2]")])],
                 [_chunk(content="done")]],
                dispatch=lambda n, a, c, r=None: (seen.append(a),
                                                  evidence.result({"ok": 1}, []))[1])

    assert seen == []
    assert "not an object" in _first(ev, "tool_result")["error"]
    assert _first(ev, "done")["usage"]["malformed_tool_args"] == 1


def test_a_malformed_call_never_reaches_the_failure_log_as_an_empty_call(ask):
    """The gates below key on ``_canon(args)``. A degraded ``{}`` reaching them
    would record the model's identical-call counter, its failure log and this
    conversation's dead ends against arguments it never sent."""
    _, ev = ask([[_chunk(tool_calls=[_tc(0, "t1", "read_file", "{bad")])],
                 [_chunk(tool_calls=[_tc(0, "t2", "read_file", "{bad")])],
                 [_chunk(content="ok")]],
                dispatch=lambda *a, **k: evidence.result({"ok": 1}, []))

    usage = _first(ev, "done")["usage"]
    assert usage["malformed_tool_args"] == 2
    # Both are refused for being unreadable — never as "an identical call that
    # already failed", which is what the empty-args degradation used to make them
    # look like from the second one on.
    for res in _all(ev, "tool_result"):
        assert "not valid JSON" in res["error"]
    assert usage["tool_failures"] == 0, "nothing failed; nothing ran"


def test_the_malformed_counter_survives_the_token_meter_being_off(ask, monkeypatch):
    """An INTEGRITY counter is not a measurement and does not switch off with one.

    This test first asserted the opposite — that `malformed_tool_args` disappeared
    when PLATFORM_TOKEN_METER was off — because the key's settings entry names that flag
    as its owner. Review caught it: /ops/turns publishes this number inside
    `integrity_totals_in_window`, where an absent counter reads to an auditor as
    "no malformed calls happened". A switch that silently turns a promise into a
    zero is the exact shape this repository has already paid for twice (usage_json
    written only by a startup migration; a RAG job carrying continue-on-error).

    So: the meter's own ESTIMATES are gated, and this counter is not.
    """
    monkeypatch.setattr(settings, "TOKEN_METER", False)
    seen: list[dict] = []
    _, ev = ask([[_chunk(tool_calls=[_tc(0, "t1", "read_file", "{bad")])],
                 [_chunk(content="ok")]],
                dispatch=lambda n, a, c, r=None: (seen.append(a),
                                                  evidence.result({"ok": 1}, []))[1])

    usage = _first(ev, "done")["usage"]
    assert usage["malformed_tool_args"] == 1, "an integrity counter is never gated"
    assert "pressure_tokens" not in usage, "the meter's estimates ARE gated"
    assert seen == [], "the refusal itself does not switch off with the meter"
    assert usage["refused_calls"] == 1


# ── 0.7 the CONTEXT_WINDOW class ──────────────────────────────────────────────

def _api_error(status=None, *, code=None, cls="BadRequestError", message="boom"):
    class _E(Exception):
        pass

    _E.__name__ = cls
    exc = _E(message)
    if status is not None:
        exc.status_code = status
    if code is not None:
        exc.body = {"error": {"code": code, "message": message}}
    return exc


class _CountingClient:
    """Counts how many times the loop re-issued the request."""

    def __init__(self, exc):
        self.exc = exc
        self.attempts = 0
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    async def _create(self, **kwargs):
        self.attempts += 1
        raise self.exc


def test_an_over_window_error_classifies_as_context_window():
    exc = _api_error(400, code="context_length_exceeded")
    assert brain._classify_llm_error(exc) == "CONTEXT_WINDOW"
    assert "CONTEXT_WINDOW" not in brain._RETRYABLE_LLM_CODES


def test_a_context_window_error_is_never_retried(monkeypatch):
    """Re-sending a request that did not fit cannot make it fit: it spends the
    backoff, the tokens and the round to be rejected identically."""
    monkeypatch.setattr(settings, "BRAIN_LLM_RETRY", True)
    monkeypatch.setattr(settings, "BRAIN_LLM_RETRY_MAX", 4)
    monkeypatch.setattr(settings, "BRAIN_LLM_RETRY_BACKOFF_MS", 0)
    client = _CountingClient(_api_error(400, code="context_length_exceeded"))

    with pytest.raises(Exception):
        asyncio.run(brain._chat_stream(client, model="m"))
    assert client.attempts == 1

    # The contrast, on the same settings: a retryable class really does re-issue.
    retryable = _CountingClient(_api_error(429))
    with pytest.raises(Exception):
        asyncio.run(brain._chat_stream(retryable, model="m"))
    assert retryable.attempts == 5, "1 attempt + BRAIN_LLM_RETRY_MAX retries"


def test_an_unrecognised_400_keeps_todays_behaviour():
    """DeepSeek's real over-window body has never been captured here, so the
    matcher is deliberately incomplete. An unrecognised 400 must stay
    INVALID_REQUEST — which is non-retryable for the same reason, so nothing is
    retried that was not retried before."""
    assert brain._classify_llm_error(_api_error(400)) == "INVALID_REQUEST"
    assert brain._classify_llm_error(
        _api_error(400, code="invalid_request_error")) == "INVALID_REQUEST"
    # No substring guessing: a prose message that merely sounds like an
    # over-window failure is not one.
    assert brain._classify_llm_error(
        _api_error(400, message="prompt is too long")) == "INVALID_REQUEST"
    # 401 left this test on 2026-09-08 (A3.2): it is AUTH now. The subject here is
    # the UNRECOGNISED 400, and a status the classifier handles by number was never
    # part of that claim — it only ever rode along.
    assert brain._classify_llm_error(_api_error(401)) == "AUTH"


def test_the_taxonomy_the_docstring_promises_is_unchanged_otherwise():
    assert brain._classify_llm_error(_api_error(429)) == "RATE_LIMIT"
    assert brain._classify_llm_error(_api_error(503)) == "SERVER"
    assert brain._classify_llm_error(
        _api_error(None, cls="APITimeoutError")) == "TRANSPORT"
    assert brain._classify_llm_error(_api_error(None, cls="ValueError")) == "UNKNOWN"


# ── the durable turn-event log ────────────────────────────────────────────────

def test_the_turn_is_logged_round_by_round(ask, turn_events, monkeypatch):
    monkeypatch.setattr(settings, "TURN_EVENTS", True)
    ref = evidence.cell_ref("Verification!I36", label="Heating demand", value=15.2)
    ask([[_chunk(tool_calls=[_tc(0, "t1", "read_file", '{"file_path": "x"}')])],
         [_chunk(content="15.2 kWh/(m2a).")]],
        dispatch=lambda *a, **k: evidence.result({"kpi": 15.2}, [ref]))

    kinds = [r["type"] for r in turn_events]
    assert kinds[0] == "turn/start" and kinds[-1] == "turn/end"
    assert kinds.count("round/start") == 2
    assert kinds.count("tool/call") == 1 and kinds.count("tool/result") == 1

    # seq is the only ordering worth trusting — t_start is wall clock.
    assert [r["seq"] for r in turn_events] == list(range(1, len(turn_events) + 1))
    assert {r["conversation_id"] for r in turn_events} == {"c1"}
    assert len({r["turn_id"] for r in turn_events}) == 1

    call = next(r for r in turn_events if r["type"] == "tool/call")
    assert call["name"] == "read_file" and call["round"] == 0
    assert call["meta"]["args"] == {"file_path": "x"}

    result = next(r for r in turn_events if r["type"] == "tool/result")
    assert result["ok"] is True and result["refs"] == [ref.ref_id]
    assert result["t_end"] >= result["t_start"]

    end = turn_events[-1]
    assert end["card"] == "model" and end["meta"]["tool_calls"] == 1


def test_the_rows_reach_the_real_store(ask, store, monkeypatch):
    """The one test here that does NOT stub the sink.

    Everything above measures what the loop EMITS. This measures that the emission
    and ``app/conversations.py``'s ``append_turn_event`` — the other half of the
    frozen contract, written by another agent in this same wave — agree on the
    keyword arguments, which two files that never call each other in a test would
    otherwise discover in production.
    """
    if not hasattr(store, "turn_events_for"):
        pytest.skip("conversations.turn_events_for has not landed yet")
    monkeypatch.setattr(settings, "TURN_EVENTS", True)
    convo = store.create(title="wave 0", owner="alvaro@example.com")

    _, ev = ask([[_chunk(tool_calls=[_tc(0, "t1", "read_file", "{}")])],
                 [_chunk(content="ok")]],
                dispatch=lambda *a, **k: evidence.result({"ok": 1}, []),
                ctx={"file_path": __file__, "conversation_id": convo["id"]})

    rows = store.turn_events_for(convo["id"], owner="alvaro@example.com")
    assert [r["type"] for r in rows] == ["turn/start", "round/start", "tool/call",
                                         "tool/result", "round/start", "turn/end"]
    assert {r["turn_id"] for r in rows} == {_first(ev, "done")["header"]["turn_id"]}
    # …and another owner's INNER JOIN sees none of it.
    assert store.turn_events_for(convo["id"], owner="other@example.com") == []


def test_the_turn_id_on_the_log_is_the_one_the_header_publishes(ask, turn_events):
    """``main.py`` binds the rows to a message by this id, so the two must be the
    same string or the log is unreachable from the turn it describes."""
    _, ev = ask([[_chunk(content="ok")]])
    assert {r["turn_id"] for r in turn_events} == {_first(ev, "done")["header"]["turn_id"]}


def test_turn_event_emission_is_a_no_op_under_the_flag(ask, turn_events, monkeypatch):
    monkeypatch.setattr(settings, "TURN_EVENTS", False)
    _, ev = ask([[_chunk(tool_calls=[_tc(0, "t1", "read_file", "{}")])],
                 [_chunk(content="ok")]],
                dispatch=lambda *a, **k: evidence.result({"ok": 1}, []))

    assert turn_events == []
    # …and the turn is otherwise identical.
    assert _first(ev, "done")["usage"]["answer_source"] == "model"
    assert "".join(e["text"] for e in _all(ev, "text")) == "ok"


def test_nothing_is_logged_without_a_conversation_to_attach_to(ask, turn_events):
    """``turn_events`` references ``conversations(id)``; a turn with no id would
    orphan every row against an id that does not exist."""
    ask([[_chunk(content="EnerPHit is the retrofit standard.")]], ctx={})
    assert turn_events == []


def test_a_broken_log_can_never_break_a_turn(ask, monkeypatch, caplog):
    """A missing table, a read-only store, or an ``app.conversations`` that does
    not carry the function yet: the row is lost, never the answer."""
    calls = {"n": 0}

    def _explode(**kw):
        calls["n"] += 1
        raise RuntimeError("no such table: turn_events")

    from app import conversations as cv
    monkeypatch.setattr(cv, "append_turn_event", _explode, raising=False)
    monkeypatch.setattr(settings, "TURN_EVENTS", True)

    _, ev = ask([[_chunk(tool_calls=[_tc(0, "t1", "read_file", "{}")])],
                 [_chunk(content="still answered")]],
                dispatch=lambda *a, **k: evidence.result({"ok": 1}, []))

    assert "".join(e["text"] for e in _all(ev, "text")) == "still answered"
    assert _first(ev, "done")["usage"]["answer_source"] == "model"
    assert calls["n"] == 1, "the logger latches off after the first failure"


# ── 5. the event contract ─────────────────────────────────────────────────────

def test_the_eight_event_types_are_unchanged():
    assert events_mod.EventType.__args__ == (
        "status", "reasoning", "text", "tool_call", "tool_result",
        "evidence", "error", "done")


def test_an_event_built_without_the_new_fields_is_byte_identical_to_before():
    """The rule that makes an additive field safe: omitted, never ``null``."""
    assert events_mod.tool_call("id", "read_file", {"a": 1}) == {
        "type": "tool_call", "id": "id", "name": "read_file", "args": {"a": 1}}
    assert events_mod.tool_result("id", "read_file", ok=True, data={"x": 1},
                                  summary="s") == {
        "type": "tool_result", "id": "id", "name": "read_file", "ok": True,
        "summary": "s", "data": {"x": 1}, "evidence": []}
    assert "header" not in events_mod.done(usage={"a": 1})


def test_the_additive_fields_are_present_on_a_real_turn(ask):
    ref = evidence.cell_ref("Verification!I36", label="Heating demand", value=15.2)
    _, ev = ask([[_chunk(tool_calls=[_tc(0, "t1", "read_file", '{"file_path": "x"}')])],
                 [_chunk(content="15.2")]],
                dispatch=lambda *a, **k: evidence.result({"kpi": 15.2}, [ref]))

    assert set(_types(ev)) <= set(events_mod.EventType.__args__)

    call = _first(ev, "tool_call")
    assert call["round"] == 0 and call["t"] > 1_600_000_000

    result = _first(ev, "tool_result")
    assert result["round"] == 0
    assert result["t"] >= call["t"]
    assert result["ms"] >= 0.0


def test_a_refusal_is_distinguishable_from_a_call_that_ran(ask):
    """``ms`` is what separates them once the stream is gone: a refusal completes
    in about a millisecond because nothing was dispatched."""
    _, ev = ask([[_chunk(tool_calls=[_tc(0, "t1", "read_file", "{bad")])],
                 [_chunk(content="ok")]],
                dispatch=lambda *a, **k: evidence.result({"ok": 1}, []))

    refused = _first(ev, "tool_result")
    assert refused["ok"] is False
    assert refused["ms"] < 500.0
    assert refused["round"] == 0
