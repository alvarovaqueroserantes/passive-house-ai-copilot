"""The provider's error, read in the shape the SDK actually delivers.

WHY THIS FILE EXISTS AS A SEPARATE FILE. ``tests/test_wave0_brain.py`` already had
four green tests over ``CONTEXT_WINDOW``. They built the exception like this::

    class _E(Exception): pass
    exc = _E("boom"); exc.status_code = 400
    exc.body = {"error": {"code": "context_length_exceeded", ...}}

That object cannot occur. The openai SDK unwraps the wire envelope before it
constructs the exception — ``data = body.get("error", body) if is_mapping(body) else
body``, ``openai/_client.py:763`` and ``:1448`` — so a real ``BadRequestError``
carries the INNER object and has no ``"error"`` key at all. ``_error_code`` read
``body["error"]["code"]``, found nothing, and ``_classify_llm_error`` answered
``INVALID_REQUEST`` for every over-window rejection the provider ever sent.

So the suite was green over a class the taxonomy promised and the code could not
produce — which is what the docstring of ``_classify_llm_error`` says the fix was
FOR. A test that constructs an object the production path cannot produce is a test
that cannot fail, the same shape as a check that cannot reach the code it guards.

Every test here builds its exception through ``_make_status_error_from_response`` —
the constructor the SDK itself uses — and nothing here hand-assembles a ``body``.
"""
from __future__ import annotations

import httpx
import pytest
from openai import OpenAI

import app.brain as brain

CONTEXT_LENGTH_BODY = {
    "error": {
        "message": "This model's maximum context length is 65536 tokens. "
                   "However, you requested 71204 tokens.",
        "type": "invalid_request_error",
        "param": "messages",
        "code": "context_length_exceeded",
    }
}


def _sdk_error(status: int, body: dict):
    """An exception built exactly as the SDK builds it on a real response."""
    request = httpx.Request("POST", "https://api.deepseek.com/chat/completions")
    response = httpx.Response(status, json=body, request=request)
    client = OpenAI(api_key="not-a-real-key", base_url="https://api.deepseek.com")
    return client._make_status_error_from_response(response)


def test_the_sdk_really_does_unwrap_the_envelope():
    """The premise, asserted rather than assumed — if a future SDK stops unwrapping,
    this fails first and the rest of the file stops being about the right thing."""
    exc = _sdk_error(400, CONTEXT_LENGTH_BODY)
    assert isinstance(exc.body, dict)
    assert "error" not in exc.body
    assert exc.body["code"] == "context_length_exceeded"


def test_an_over_window_rejection_classifies_as_context_window_on_a_real_exception():
    exc = _sdk_error(400, CONTEXT_LENGTH_BODY)
    assert brain._error_code(exc) == "context_length_exceeded"
    assert brain._classify_llm_error(exc) == "CONTEXT_WINDOW"


def test_the_user_is_told_the_providers_reason_and_not_a_dict_repr():
    """``_error_message`` carried the identical defect, and it is the half the user
    reads: it fell through to ``str(exc)``, which is
    ``Error code: 400 - {'error': {'message': ...}}`` — the reason inside a dict
    repr instead of the reason."""
    msg = brain._error_message(_sdk_error(400, CONTEXT_LENGTH_BODY))
    assert msg.startswith("BadRequestError: ")
    assert msg.endswith("However, you requested 71204 tokens.")
    assert "{" not in msg and "Error code:" not in msg


def test_the_raw_envelope_still_reads_because_not_every_caller_is_the_sdk():
    """A replayed log line, an httpx probe or a fixture hands over the wire shape.
    Dropping that path would trade one blind spot for another."""
    class _Raw(Exception):
        pass

    _Raw.__name__ = "BadRequestError"
    raw = _Raw("boom")
    raw.status_code = 400
    raw.body = CONTEXT_LENGTH_BODY
    assert brain._error_code(raw) == "context_length_exceeded"
    assert brain._classify_llm_error(raw) == "CONTEXT_WINDOW"
    assert brain._error_message(raw).endswith("However, you requested 71204 tokens.")


@pytest.mark.parametrize("status,code,expected", [
    (400, "context_length_exceeded", "CONTEXT_WINDOW"),
    (400, "invalid_request_error", "INVALID_REQUEST"),
    # AUTH and QUOTA, implemented 2026-09-08 (A3.2). They were INVALID_REQUEST for
    # their whole life — non-retryable either way, so nothing about the REQUEST
    # changed — and the cost was that a revoked key and an exhausted balance read
    # identically to a malformed request in the log a human arrives with at 3am.
    # Those are three different actions.
    (401, "invalid_api_key", "AUTH"),
    (403, "forbidden", "AUTH"),
    (402, "insufficient_balance", "QUOTA"),
    (429, "rate_limit_reached", "RATE_LIMIT"),
    (500, "server_error", "SERVER"),
    (503, "service_unavailable", "SERVER"),
])
def test_the_taxonomy_over_real_exceptions(status, code, expected):
    """The taxonomy, proven for the first time over exceptions the SDK built.

    Every prior assertion of it used a hand-assembled object, so 'a 429 classifies
    as RATE_LIMIT' was known about a shape and not about a response."""
    body = {"error": {"message": "m", "type": "t", "code": code}}
    assert brain._classify_llm_error(_sdk_error(status, body)) == expected


def test_the_docstring_and_the_function_now_agree():
    """The marker this replaces did its job, which is why it is gone.

    It asserted that AUTH and QUOTA appeared in the docstring and could NOT be
    returned — a failing-when-fixed marker, so that implementing them would point
    whoever did it at the parametrisation above. It fired on 2026-09-08 and both
    classes exist; keeping it would now assert the defect.

    What replaces it is the same idea pointed the other way: every class the
    docstring names must be producible, so the taxonomy cannot grow another promise
    the code does not keep.
    """
    import re

    doc = brain._classify_llm_error.__doc__ or ""
    named = set(re.findall(r"(AUTH|QUOTA|CONTEXT_WINDOW|INVALID|RATE_LIMIT|SERVER|"
                           r"TIMEOUT|TRANSPORT)", doc))
    producible = {
        brain._classify_llm_error(_sdk_error(s, {"error": {"code": c}}))
        for s, c in [(401, "invalid_api_key"), (402, "insufficient_balance"),
                     (403, "forbidden"), (429, "rate_limit_reached"),
                     (500, "server_error"), (400, "context_length_exceeded"),
                     (400, "invalid_request_error")]
    }
    # INVALID is how the docstring abbreviates INVALID_REQUEST.
    producible |= {"INVALID"} if "INVALID_REQUEST" in producible else set()
    unproducible = named - producible
    assert not unproducible, (
        f"the docstring names {sorted(unproducible)} and no input produces them — "
        "the same defect the CONTEXT_WINDOW note in that docstring describes fixing")


def test_a_retryable_class_with_no_producer_is_not_a_policy():
    """"TIMEOUT" sat in `_RETRYABLE_LLM_CODES` for its whole life with nothing
    returning it — a timeout classifies as TRANSPORT (`"timeout" in name`).

    That is not harmless. A retryable class reads as a decision somebody made, so
    the next reader reasons about a branch that cannot be taken, and the set stops
    describing what the code does.
    """
    producible = {
        brain._classify_llm_error(_sdk_error(s, {"error": {"code": c}}))
        for s, c in [(401, "x"), (402, "x"), (403, "x"), (429, "x"), (500, "x"),
                     (503, "x"), (400, "context_length_exceeded"), (400, "x")]
    }
    producible.add(brain._classify_llm_error(TimeoutError("slow")))
    producible.add(brain._classify_llm_error(ConnectionError("down")))
    orphans = brain._RETRYABLE_LLM_CODES - producible
    assert not orphans, (
        f"{sorted(orphans)} is retryable and nothing produces it")


def test_neither_new_class_is_retryable():
    """Re-sending a request with a revoked key, or against an account with no
    credit, spends the backoff to be rejected identically."""
    assert "AUTH" not in brain._RETRYABLE_LLM_CODES
    assert "QUOTA" not in brain._RETRYABLE_LLM_CODES


def test_each_non_retryable_class_tells_the_operator_what_to_do():
    """"The provider rejected the request" is not an action. A dead key, an empty
    balance and an over-window request need three different ones."""
    for code in ("AUTH", "QUOTA", "CONTEXT_WINDOW", "INVALID_REQUEST"):
        guidance = brain._LLM_OPERATOR_GUIDANCE.get(code, "")
        assert len(guidance) > 40, f"{code} has no operator guidance"
    for code in ("AUTH", "QUOTA"):
        assert "will not help" in brain._LLM_OPERATOR_GUIDANCE[code], (
            f"{code} must say plainly that asking again does not help")


def test_a_context_window_failure_is_never_retried():
    """The class is not retryable, and that is the whole reason naming it matters:
    an over-window request retried unchanged burns the rest of a turn's wall clock."""
    assert "CONTEXT_WINDOW" not in brain._RETRYABLE_LLM_CODES


def test_an_error_with_no_code_at_all_does_not_invent_one():
    exc = _sdk_error(400, {"error": {"message": "no code here", "type": "t"}})
    assert brain._error_code(exc) == ""
    assert brain._classify_llm_error(exc) == "INVALID_REQUEST"


# ── the provider's refusal reaches a probe (A3.2, 2026-09-08) ─────────────────
#
# A revoked key or an empty balance stops every turn, and the only trace was a log
# line. "The copilot stopped answering" therefore arrived with no answer attached.
# The rejection is now latched and reported on `/health`, with what to do about it.

@pytest.fixture(autouse=True)
def _clear_rejection():
    """A module-level latch is process state, so it is cleared around each test."""
    from app import brain as _b
    _b._clear_llm_rejection()
    yield
    _b._clear_llm_rejection()


def _refusing_client(status: int, code: str):
    """A client whose every call raises the SDK error the provider would."""
    from app import brain as _b

    class _Client:
        class chat:  # noqa: N801 — mirrors the SDK's own shape
            class completions:
                @staticmethod
                async def create(**kwargs):
                    raise _sdk_error(status, {"error": {"code": code, "message": "no"}})
    return _Client()


@pytest.mark.parametrize("status,code,expected", [
    (402, "insufficient_balance", "QUOTA"),
    (401, "invalid_api_key", "AUTH"),
    (403, "forbidden", "AUTH"),
])
def test_a_provider_refusal_becomes_a_health_degradation(status, code, expected):
    """The gate the plan names: after a 402, `/health` says `llm_provider_rejecting`."""
    import asyncio

    from app import brain, main

    with pytest.raises(Exception):
        asyncio.run(brain._chat_stream(_refusing_client(status, code), model="m"))

    rejection = brain.llm_rejection()
    assert rejection and rejection["code"] == expected, rejection
    assert "will not help" in rejection["guidance"] or "not a transient" in rejection["guidance"]

    degradations = main._degradations(_StoreStub(), {"store_available": True,
                                                     "hybrid_sparse_available": True,
                                                     "reranker_available": True})
    line = next((d for d in degradations if d.startswith("llm_provider_rejecting")), None)
    assert line is not None, degradations
    assert line.startswith(f"llm_provider_rejecting:{expected}")
    # The operator has to be told what to DO, not only what happened.
    assert len(line) > 60, line


def test_a_transient_failure_is_not_reported_as_a_refusal():
    """RATE_LIMIT and SERVER are retried and recover. Latching them would put a
    permanent-sounding line on the probe for a blip."""
    import asyncio

    from app import brain

    with pytest.raises(Exception):
        asyncio.run(brain._chat_stream(_refusing_client(500, "server_error"), model="m"))
    assert brain.llm_rejection() is None


def test_a_working_provider_clears_the_refusal():
    """A key fixed mid-session must stop being reported the moment it works, not
    one turn later."""
    import asyncio

    from app import brain

    with pytest.raises(Exception):
        asyncio.run(brain._chat_stream(_refusing_client(402, "insufficient_balance"),
                                       model="m"))
    assert brain.llm_rejection() is not None

    class _Working:
        class chat:  # noqa: N801
            class completions:
                @staticmethod
                async def create(**kwargs):
                    return "a stream"

    assert asyncio.run(brain._chat_stream(_Working(), model="m")) == "a stream"
    assert brain.llm_rejection() is None


def test_the_refusal_does_not_block_readiness():
    """The workbook lanes do not need the LLM. A worker with a dead key can still
    read a file, recalculate a lever and check compliance, so it should keep taking
    traffic — the degradation is a report, not a withdrawal."""
    from app import main

    assert not any(
        "llm_provider_rejecting".startswith(prefix) or prefix in "llm_provider_rejecting"
        for prefix in main.BLOCKING_DEGRADATIONS), (
        "llm_provider_rejecting must not be in BLOCKING_DEGRADATIONS")


# ── one owner for retries ─────────────────────────────────────────────────────

def test_the_sdk_does_not_retry_behind_the_policy():
    """Two retry owners meant a failing round could issue 6 x 3 = 18 HTTP requests,
    and two thirds of them were invisible to the jittered policy, to the log line
    that reports a retry, and to the turn deadline meant to bound the whole thing.

    `_chat_stream` keeps the job because it is the layer that can see the
    classification: it refuses to spend a backoff on AUTH, QUOTA, CONTEXT_WINDOW or
    INVALID_REQUEST. The SDK retries on status alone.
    """
    import ast as _ast
    from pathlib import Path

    src = (Path(__file__).resolve().parents[1] / "app" / "brain.py").read_text(
        encoding="utf-8")
    tree = _ast.parse(src)
    values = [kw.value for node in _ast.walk(tree)
              if isinstance(node, _ast.Call)
              for kw in node.keywords if kw.arg == "max_retries"]
    assert values, "brain.py no longer sets max_retries on the client"
    for v in values:
        assert isinstance(v, _ast.Constant) and v.value == 0, (
            f"max_retries={getattr(v, 'value', '?')} — the SDK is retrying behind "
            "_chat_stream's policy again")


def test_a_non_retryable_class_is_attempted_exactly_once():
    """The measurement that matters: a dead key costs one request, not eighteen."""
    import asyncio

    from app import brain

    class _Counting:
        attempts = 0

        class chat:  # noqa: N801
            class completions:
                @staticmethod
                async def create(**kwargs):
                    _Counting.attempts += 1
                    raise _sdk_error(402, {"error": {"code": "insufficient_balance"}})

    with pytest.raises(Exception):
        asyncio.run(brain._chat_stream(_Counting(), model="m"))
    assert _Counting.attempts == 1, (
        f"a 402 was sent {_Counting.attempts} times; it can never succeed")


class _StoreStub:
    """The two attributes `_degradations` reads off the data store."""
    components = [1]
    climate = [1]
    buildings = [1]
    manufacturers = [1]


# ── the endpoint override actually reaches the client (A3.7b, 2026-09-08) ─────
#
# `PLATFORM_LLM_BASE_URL` was decorative. `_client` read `cfg.get("api_base", ...)`
# straight out of PROVIDER_CONFIG, so the whole
# `_resolved_base_url` -> `provider_api_base` -> `LLM_BASE_URL` chain had no
# production consumer — and `provider_api_base` itself could never fall back, because
# it was `cfg.get("api_base", self.LLM_BASE_URL)` and every provider has an api_base.
#
# Measured with the variable pointed at an unreachable host: the chain reported the
# override, the client used https://api.deepseek.com, and nothing said so. An
# operator pointing at a compatible gateway got no error and no effect.

def test_an_explicit_endpoint_override_reaches_the_client(monkeypatch):
    from app import brain
    from app.settings import settings

    monkeypatch.setenv("DEEPSEEK_API_KEY", "fake-key-for-construction")
    monkeypatch.setattr(settings, "LLM_BASE_URL", "https://gateway.example.invalid/v1")
    client = brain._client("deepseek")
    assert client is not None
    assert "gateway.example.invalid" in str(client.base_url), (
        f"PLATFORM_LLM_BASE_URL is decorative again: the client uses {client.base_url}")


def test_without_an_override_the_provider_default_stands(monkeypatch):
    from app import brain
    from app.settings import settings

    monkeypatch.setenv("DEEPSEEK_API_KEY", "fake-key-for-construction")
    monkeypatch.setattr(settings, "LLM_BASE_URL", "")
    client = brain._client("deepseek")
    assert "api.deepseek.com" in str(client.base_url)


def test_the_override_wins_over_the_provider_default():
    """An explicit override beats a default — what the name and the docstring have
    always said, and what the code did not do."""
    from app.settings import settings

    cfg_base = settings.PROVIDER_CONFIG["deepseek"]["api_base"]
    assert cfg_base, "the deepseek provider has no api_base; this test must move"

    class _Probe:
        LLM_BASE_URL = "https://override.invalid"
        PROVIDER_CONFIG = settings.PROVIDER_CONFIG
        provider_api_base = type(settings).provider_api_base

    assert _Probe.provider_api_base(_Probe(), "deepseek") == "https://override.invalid"


def test_the_client_does_not_read_the_provider_config_behind_settings():
    """The chain must have a consumer, or it grows back into decoration.

    Parsed rather than grepped: `cfg.get("api_base"` appears in this file's own
    explanation of the defect, and a guard that matches its own prose is a guard that
    passes with the fix removed.
    """
    import ast as _ast
    from pathlib import Path

    src = (Path(__file__).resolve().parents[1] / "app" / "brain.py").read_text(
        encoding="utf-8")
    fn = next(n for n in _ast.walk(_ast.parse(src))
              if isinstance(n, _ast.FunctionDef) and n.name == "_client")
    base_url = [kw.value for n in _ast.walk(fn) if isinstance(n, _ast.Call)
                for kw in n.keywords if kw.arg == "base_url"]
    assert base_url, "_client no longer passes base_url"
    rendered = _ast.dump(base_url[0])
    assert "provider_api_base" in rendered, (
        "_client reads the provider config directly again, so PLATFORM_LLM_BASE_URL is "
        "decorative once more")


def test_a_blank_override_is_treated_as_absent():
    """The `NAME=` trap, on the variable that decides which host receives the prompts.

    It was a bare `os.environ.get("PLATFORM_LLM_BASE_URL", "")`, exactly the shape
    CLAUDE.md warns about: a default that fires only when the key is ABSENT, on a
    setting where a present-but-empty value must mean the same thing.

    IN A SUBPROCESS, not by reloading the module. The first version of this test
    called `importlib.reload(app.settings)`, which replaces the `settings` singleton
    while every module that did `from .settings import settings` keeps the old
    object — 144 tests in `test_brain.py` errored, but only when this file ran first.
    A test that poisons the process for later modules is worse than the defect it
    checks, and `test_settings.py` already solved this with a subprocess.
    """
    import os
    import subprocess
    import sys
    from pathlib import Path

    ai_svc = Path(__file__).resolve().parents[1]
    probe = (
        "from app.settings import settings;"
        "print(repr(settings.LLM_BASE_URL));"
        "print(settings.provider_api_base('deepseek'))"
    )
    env = {**os.environ, "PLATFORM_LLM_BASE_URL": "", "PYTHONIOENCODING": "utf-8"}
    proc = subprocess.run([sys.executable, "-c", probe], cwd=str(ai_svc), env=env,
                          capture_output=True, text=True, timeout=180)
    assert proc.returncode == 0, proc.stderr[-800:]
    blank, resolved = proc.stdout.split(chr(10))[:2]
    assert blank == "''", f"a blank PLATFORM_LLM_BASE_URL became {blank}"
    assert "api.deepseek.com" in resolved, (
        f"a blank override changed the endpoint to {resolved}")


def test_the_override_is_read_through_the_blankness_rule():
    """Asserted on the declaration, so the subprocess above is not the only thing
    standing between a blank line in a .env and a client pointed nowhere."""
    import ast as _ast
    from pathlib import Path

    src = (Path(__file__).resolve().parents[1] / "app" / "settings.py").read_text(
        encoding="utf-8")
    for node in _ast.walk(_ast.parse(src)):
        if (isinstance(node, _ast.AnnAssign)
                and getattr(node.target, "id", "") == "LLM_BASE_URL"):
            call = node.value
            assert isinstance(call, _ast.Call) and getattr(call.func, "id", "") == "_s", (
                "LLM_BASE_URL is read with a bare os.environ.get again")
            return
    raise AssertionError("LLM_BASE_URL is no longer declared in settings.py")
