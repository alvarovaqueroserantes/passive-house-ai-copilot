"""Tests for the audit fixes — the measured failures of the live loop.

Audit cd638dc44874 (2026): the agent called tools 47 times with zero failures
but never converged inside MAX_ROUNDS, every turn died at an intention with a
closure that contradicted complete answers, four silent "continue" turns were
never persisted, the carry was ignored, and reasoning saturated the context.
Each fix is a small testable unit; loop-level behaviour is covered in
test_brain.py.
"""
from __future__ import annotations

import anyio

import pytest

import app.brain as brain
import app.main as main
from app.settings import settings


# ── Fix A: the round budget ────────────────────────────────────────────────────

def test_max_rounds_default_is_12():
    # The audit measured a turn that needed exactly one more round to converge;
    # 8 + 2 stall retries was a ceiling every exploratory turn hit.
    assert settings.BRAIN_MAX_ROUNDS == 12


# ── Fix B: substance vs plan ──────────────────────────────────────────────────

def test_an_answer_with_a_citation_is_substantial():
    assert brain._answer_has_substance("... [c93d8cf49c8] and that is the result.")


def test_a_long_answer_with_numbers_is_substantial():
    assert brain._answer_has_substance("The demand is 81.0 kWh/(m2a). " * 20)


def test_an_intention_alone_is_not_substantial():
    assert not brain._answer_has_substance("")
    assert not brain._answer_has_substance("Now let me run the sweep")
    assert not brain._answer_has_substance(
        "Now let me run the evaluate_change on the airtightness and wall levers")


# ── Fix E: reasoning in the history ───────────────────────────────────────────

def test_reasoning_history_passes_short_through():
    assert brain._reasoning_history("think think") == "think think"


def test_reasoning_history_truncates_to_the_tail():
    out = brain._reasoning_history("x" * 5000)
    assert len(out) <= settings.BRAIN_REASONING_HISTORY_CHARS + 40
    assert out.endswith("x" * 100)
    assert "omitted" in out


# ── harness retry discipline (dsh-llm-retry) ──────────────────────────────────

def _make_error(status=None, cls="Exception"):
    class _E(Exception):
        pass

    _E.__name__ = cls
    e = _E("boom")
    if status is not None:
        e.status_code = status
    return e


def test_classify_llm_error_maps_to_the_harness_taxonomy():
    assert brain._classify_llm_error(_make_error(429)) == "RATE_LIMIT"
    assert brain._classify_llm_error(_make_error(500)) == "SERVER"
    assert brain._classify_llm_error(_make_error(503)) == "SERVER"
    assert brain._classify_llm_error(_make_error(400)) == "INVALID_REQUEST"
    # 401 became AUTH on 2026-09-08 (A3.2). It was INVALID_REQUEST for its whole
    # life — non-retryable either way, so no request behaves differently — and the
    # cost was that a revoked key read exactly like a malformed request.
    assert brain._classify_llm_error(_make_error(401)) == "AUTH"
    assert brain._classify_llm_error(_make_error(403)) == "AUTH"
    assert brain._classify_llm_error(_make_error(402)) == "QUOTA"
    assert brain._classify_llm_error(_make_error(None, "APIConnectionError")) == "TRANSPORT"
    assert brain._classify_llm_error(_make_error(None, "APITimeoutError")) == "TRANSPORT"
    assert brain._classify_llm_error(_make_error(None, "ValueError")) == "UNKNOWN"


class _FakeCompletions:
    def __init__(self, owner):
        self.owner = owner

    async def create(self, **kwargs):
        o = self.owner
        o.calls += 1
        if o.calls <= o.failures:
            raise o.error
        return "STREAM"


class _FakeClient:
    """Shape-compatible with the real AsyncOpenAI client the loop calls:
    client.chat.completions.create(**kwargs)."""

    def __init__(self, failures=0, error=None):
        self.failures = failures
        self.error = error or _make_error(429)
        self.calls = 0
        self.chat = _FakeChat(self)


class _FakeChat:
    def __init__(self, owner):
        self.completions = _FakeCompletions(owner)


def _fast_retry(monkeypatch):
    monkeypatch.setattr(brain.settings, "BRAIN_LLM_RETRY", True)
    monkeypatch.setattr(brain.settings, "BRAIN_LLM_RETRY_MAX", 5)
    monkeypatch.setattr(brain.settings, "BRAIN_LLM_RETRY_BACKOFF_MS", 1)
    monkeypatch.setattr(brain.settings, "BRAIN_LLM_RETRY_MAX_DELAY_MS", 10)


def _run_coro(coro_factory):
    """Run a coroutine from a sync test without colliding with any loop
    pytest may hold in this thread — the same pattern the suite's own
    circuit-breaker reset uses (conftest.py)."""
    import asyncio
    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(1) as pool:
        return pool.submit(lambda: asyncio.run(coro_factory())).result(timeout=30)


def test_chat_stream_retries_rate_limit_with_backoff(monkeypatch):
    _fast_retry(monkeypatch)
    client = _FakeClient(failures=2)
    out = _run_coro(lambda: brain._chat_stream(client, model="m"))
    assert out == "STREAM"
    assert client.calls == 3  # two retries after the two failures


def test_chat_stream_never_retries_auth(monkeypatch):
    _fast_retry(monkeypatch)
    client = _FakeClient(failures=99, error=_make_error(401))
    with pytest.raises(Exception):
        _run_coro(lambda: brain._chat_stream(client, model="m"))
    assert client.calls == 1


def test_chat_stream_gives_up_after_max_retries(monkeypatch):
    _fast_retry(monkeypatch)
    monkeypatch.setattr(brain.settings, "BRAIN_LLM_RETRY_MAX", 3)
    client = _FakeClient(failures=99)
    with pytest.raises(Exception):
        _run_coro(lambda: brain._chat_stream(client, model="m"))
    assert client.calls == 4  # initial + 3 retries


def test_chat_stream_retry_off_is_a_single_attempt(monkeypatch):
    monkeypatch.setattr(brain.settings, "BRAIN_LLM_RETRY", False)
    client = _FakeClient(failures=99)
    with pytest.raises(Exception):
        _run_coro(lambda: brain._chat_stream(client, model="m"))
    assert client.calls == 1


# ── Fix C: silent-turn persistence ─────────────────────────────────────────────

def test_persisted_text_keeps_an_answer():
    assert main._persisted_assistant_text("hello", [], {}) == "hello"


def test_persisted_text_keeps_tool_only_turns_as_is():
    assert main._persisted_assistant_text("", [{"name": "read_file"}], {}) == ""


def test_silent_turn_with_usage_gets_a_marker():
    out = main._persisted_assistant_text("", [], {"prompt": 100})
    assert out and "continue" in out


def test_nothing_at_all_persists_nothing():
    assert main._persisted_assistant_text("", [], {}) == ""


# ── Fix D: the carry notice counts ─────────────────────────────────────────────

def test_carry_notice_states_the_ref_count():
    refs = [{"ref_id": f"c{i:010d}", "label": f"r{i}", "value": i} for i in range(3)]
    notice = brain._carry_notice({r["ref_id"]: r for r in refs})
    assert "3 refs still citable" in notice
    assert "do not spend a call" in notice

# ── V4-Flash por defecto (consenso DeepSeek Harness) ──────────────────────────

def test_loop_model_defaults_to_flash():
    # FINAL operator decision (2026-08-26): the loop runs V4-Flash (Harness
    # consensus: flash for the work); V4-Pro is reserved for the final answering
    # round via PLATFORM_LLM_MODEL_REASONING. Do not change this silently.
    #
    # 2026-09-30: the decision is unchanged, the NAME is not. DeepSeek serves
    # V4.1-Flash as `deepseek-flash`; `deepseek-v4-flash` is a retired alias.
    assert settings.provider_model("deepseek") == "deepseek-flash"

# ── Reasoning effort configurable (Harness off|low|high|max) ───────────────────

def test_reasoning_effort_validates_the_vocabulary():
    assert settings.reasoning_effort() == "high"          # default
    assert settings.reasoning_effort("max") == "max"
    assert settings.reasoning_effort("off") == "off"
    assert settings.reasoning_effort("ultra") == "high"  # invalid never reaches the wire


def test_extra_body_off_disables_thinking():
    import app.brain as b

    assert b._extra_body(True, "off") == {"thinking": {"type": "disabled"}}
    assert b._extra_body(True, "max") == {"thinking": {"type": "enabled"}, "reasoning_effort": "max"}
    assert b._extra_body(True) == {"thinking": {"type": "enabled"}, "reasoning_effort": "high"}


def test_ask_request_accepts_reasoning_effort():
    from app.main import AskRequest

    assert AskRequest(message="x", reasoning_effort="max").reasoning_effort == "max"
    assert AskRequest(message="x").reasoning_effort is None



def test_answer_model_defaults_to_pro_for_the_final_round():
    # The loop works in flash; the written deliverable gets Pro by default.
    assert settings.provider_model("deepseek") == "deepseek-flash"
    assert settings.answer_model("deepseek") == "deepseek-v4-pro"


def test_answer_model_honours_the_reasoning_override(monkeypatch):
    monkeypatch.setattr(settings, "LLM_MODEL_REASONING", "deepseek-flash")
    assert settings.answer_model("deepseek") == "deepseek-flash"


def test_provider_config_can_override_the_default(monkeypatch):
    # The explicit override path: DEEPSEEK_MODEL / PLATFORM_LLM_MODEL feed the
    # provider config; flipping the config entry repoints the whole loop.
    monkeypatch.setitem(settings.PROVIDER_CONFIG["deepseek"], "model", "deepseek-v4-pro")
    assert settings.provider_model("deepseek") == "deepseek-v4-pro"

