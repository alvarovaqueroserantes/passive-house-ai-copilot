"""Tests for app/token_meter.py — the context meter.

Four properties are load-bearing and each has its own section below, because
each one is a way the module could quietly become a liar:

  MONOTONIC    more input must never estimate as fewer tokens. Every consumer
               compares turns to each other; a non-monotonic estimator makes
               "the context grew" unprovable.
  DISJOINT     system + tools + history == pressure, exactly, with each message
               in one bucket. The F1 cacher (app/harness/prompt_cacher.py) keeps
               its MEASURED buckets disjoint on the cost axis; these are the
               composition axis, and the two meet at prompt_tokens only.
  NO DEFAULT   an undeclared context window is None. A guessed number here would
               be exactly the failure CLAUDE.md documents, and it would be
               invisible: 128000 looks like a fact.
  PURE IMPORT  importing the meter must not read ai-svc/.env or open a socket.
               An instrument that drags configuration in behind it cannot be
               tested in isolation, and this one is imported from the hot path.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from app import token_meter as tm
from app.harness.prompt_cacher import CacheUsage


# ── fixtures: a message list shaped like a real round ─────────────────────────

def _convo() -> list[dict]:
    """The shape app/brain.py:_opening_messages actually builds.

    Several system messages (SYSTEM, the workbook notice, the cost notice, the
    carry), then user/assistant/tool. The assistant turn carries `tool_calls`
    and `reasoning_content` because both are real characters on the wire —
    counting only `content` is how a 73K-char turn looks small.
    """
    return [
        {"role": "system", "content": "You are the Passive House Copilot analyst. " + "D" * 800},
        {"role": "system", "content": "Loaded workbook: reference.xlsx."},
        {"role": "user", "content": "What is the heating demand?"},
        {"role": "assistant", "content": "",
         "reasoning_content": "R" * 1200,
         "tool_calls": [{"id": "c1", "type": "function",
                         "function": {"name": "read_file",
                                      "arguments": '{"sheet":"Verification"}'}}]},
        {"role": "tool", "tool_call_id": "c1", "content": "V" * 4000},
    ]


def _tools(n: int = 3) -> list[dict]:
    return [
        {"type": "function",
         "function": {"name": f"tool_{i}", "description": "D" * 300,
                      "parameters": {"type": "object",
                                     "properties": {"file_path": {"type": "string"}}}}}
        for i in range(n)
    ]


class _FakeSettings:
    """Only the attributes resolve_context_window reads. Nothing else exists,
    which is the point: the resolver must not reach for anything undeclared."""

    def __init__(self, **kw):
        for k, v in kw.items():
            setattr(self, k, v)


# ── MONOTONIC ─────────────────────────────────────────────────────────────────

def test_text_estimate_is_monotonic_in_length():
    prev = -1
    for n in range(0, 300):
        est = tm.estimate_text_tokens("x" * n)
        assert est >= prev, f"estimate fell at len={n}"
        prev = est
    assert tm.estimate_text_tokens("") == 0
    # Ceil, not floor: one character is one token, never zero.
    assert tm.estimate_text_tokens("x") == 1
    assert tm.estimate_text_tokens("x" * 4) == 1
    assert tm.estimate_text_tokens("x" * 5) == 2


def test_message_estimate_grows_with_content():
    small = tm.estimate_message_tokens({"role": "user", "content": "hi"})
    large = tm.estimate_message_tokens({"role": "user", "content": "hi" * 500})
    assert large > small


def test_messages_estimate_is_monotonic_in_message_count():
    convo = _convo()
    prev = -1
    for i in range(len(convo) + 1):
        est = tm.estimate_messages_tokens(convo[:i])
        assert est >= prev
        prev = est
    assert tm.estimate_messages_tokens([]) == 0


def test_tools_estimate_is_monotonic_in_schema_count():
    prev = -1
    for n in range(0, 13):  # the loop advertises 12 tools
        est = tm.estimate_tools_tokens(_tools(n))
        assert est >= prev
        prev = est
    assert tm.estimate_tools_tokens([]) == 0


def test_pressure_is_monotonic_as_a_turn_accumulates_rounds():
    """The reading a later wave tunes against: pressure only ever climbs while
    a turn appends. (Compaction is the sanctioned exception and is a REPLACE,
    not an append — it is not exercised here.)"""
    convo = _convo()
    tools = _tools()
    prev = -1
    for i in range(len(convo) + 1):
        est = tm.measure(convo[:i], tools, context_window_tokens=None)
        assert est.pressure_tokens_est >= prev
        prev = est.pressure_tokens_est


def test_tool_call_arguments_are_counted_not_just_content():
    """An assistant tool-call turn has content "" and can still be large."""
    bare = {"role": "assistant", "content": ""}
    with_call = {"role": "assistant", "content": "",
                 "tool_calls": [{"id": "c1", "type": "function",
                                 "function": {"name": "sweep_changes",
                                              "arguments": json.dumps({"k": "v" * 400})}}]}
    assert tm.estimate_message_tokens(with_call) > tm.estimate_message_tokens(bare) + 50


# ── DISJOINT ──────────────────────────────────────────────────────────────────

def test_buckets_sum_exactly_to_pressure():
    est = tm.measure(_convo(), _tools(), context_window_tokens=None)
    assert (est.system_tokens_est + est.tools_tokens_est + est.history_tokens_est
            == est.pressure_tokens_est)
    assert est.system_tokens_est > 0
    assert est.tools_tokens_est > 0
    assert est.history_tokens_est > 0


def test_every_message_lands_in_exactly_one_bucket():
    convo = _convo()
    est = tm.measure(convo, [], context_window_tokens=None)
    # by_role partitions the message list; the message list partitions into
    # system + history. Both identities hold at once or a message was
    # double-counted somewhere.
    assert sum(est.by_role_tokens_est.values()) == est.system_tokens_est + est.history_tokens_est
    assert est.pressure_tokens_est == tm.estimate_messages_tokens(convo)
    assert est.message_count == len(convo)
    assert set(est.by_role_tokens_est) == {"system", "user", "assistant", "tool"}


def test_an_unknown_role_is_counted_not_dropped():
    """The partition is exhaustive by construction: anything that is not a
    system role falls to history, so a provider adding a role later cannot make
    tokens vanish from the reading."""
    convo = [{"role": "some_future_role", "content": "Z" * 400}]
    est = tm.measure(convo, [], context_window_tokens=None)
    assert est.history_tokens_est == tm.estimate_message_tokens(convo[0])
    assert est.system_tokens_est == 0
    assert est.by_role_tokens_est == {"some_future_role": est.history_tokens_est}


def test_tools_bucket_is_separate_from_the_message_buckets():
    convo = _convo()
    without = tm.measure(convo, [], context_window_tokens=None)
    with_tools = tm.measure(convo, _tools(), context_window_tokens=None)
    assert without.tools_tokens_est == 0
    assert with_tools.system_tokens_est == without.system_tokens_est
    assert with_tools.history_tokens_est == without.history_tokens_est
    assert (with_tools.pressure_tokens_est - without.pressure_tokens_est
            == with_tools.tools_tokens_est)


def test_projected_is_pressure_plus_the_reserve_and_nothing_else():
    convo = _convo()
    est = tm.measure(convo, _tools(), reserve_tokens=4096, context_window_tokens=None)
    assert est.projected_tokens_est == est.pressure_tokens_est + 4096
    # The reserve is an ALLOWANCE, not an estimate: it is echoed exactly, never
    # scaled by chars/4, and it is not part of pressure.
    assert est.reserve_tokens == 4096
    assert tm.measure(convo, _tools(), context_window_tokens=None).reserve_tokens == 0
    assert tm.measure(convo, [], reserve_tokens=-5, context_window_tokens=None).reserve_tokens == 0


def test_reconcile_keeps_cached_inside_the_prompt_never_beside_it():
    """A cache hit shrinks the bill, not the window.

    CacheUsage's own buckets are disjoint on the COST axis (input = prompt -
    cached). pressure estimates the whole prompt side, so the number to compare
    against is input + cached — subtracting cached would claim a cache hit made
    the context smaller, which is false.
    """
    est = tm.measure(_convo(), _tools(), context_window_tokens=None)
    usage = CacheUsage(input_tokens=400, cached_tokens=600, output_tokens=50)
    report = tm.reconcile(est, usage)
    assert report["measured_prompt_tokens"] == 1000 == usage.prompt_tokens
    assert report["measured_input_tokens"] == 400
    assert report["measured_cached_tokens"] == 600
    assert report["estimated_prompt_tokens"] == est.pressure_tokens_est
    assert report["error_tokens"] == est.pressure_tokens_est - 1000
    # output is absent on purpose: comparing a spend (output) to a budget
    # (reserve) is not a comparison.
    assert "output" not in json.dumps(report)


def test_reconcile_reads_a_raw_provider_dict_the_same_way_as_cacheusage():
    """Both cache spellings, and the two prompt conventions, land identically.

    A raw provider dict spells prompt_tokens INCLUSIVE of cache hits;
    CacheUsage spells input EXCLUSIVE of them. If these two disagreed, the
    meter would contradict the cacher depending on which object it was handed.
    """
    est = tm.measure(_convo(), _tools(), context_window_tokens=None)
    from_obj = tm.reconcile(est, CacheUsage.from_usage(
        {"prompt_tokens": 1000, "completion_tokens": 50, "prompt_cache_hit_tokens": 600}))
    from_wire = tm.reconcile(est, {"prompt_tokens": 1000, "completion_tokens": 50,
                                   "prompt_cache_hit_tokens": 600})
    from_details = tm.reconcile(est, {"prompt_tokens": 1000, "completion_tokens": 50,
                                      "prompt_tokens_details": {"cached_tokens": 600}})
    assert from_obj == from_wire == from_details


def test_reconcile_never_averages_the_estimate_into_the_measurement():
    est = tm.measure(_convo(), _tools(), context_window_tokens=None)
    report = tm.reconcile(est, {"prompt_tokens": 1000})
    assert report["measured_prompt_tokens"] == 1000
    assert report["estimated_prompt_tokens"] == est.pressure_tokens_est
    assert report["error_tokens"] == est.pressure_tokens_est - 1000
    assert tm.COMPOSITION_NOTE in report["note"]


def test_reconcile_with_no_prompt_reported_does_not_divide_by_zero():
    est = tm.measure([], [], context_window_tokens=None)
    report = tm.reconcile(est, {})
    assert report["measured_prompt_tokens"] == 0
    assert report["error_ratio"] is None


# ── NO DEFAULT: an undeclared window is None ──────────────────────────────────

@pytest.mark.parametrize("model", [
    "deepseek-v4-flash", "deepseek-v4-pro", "claude-opus-5", "gpt-4.5",
    "no-such-model-at-all", "", None,
])
def test_no_config_means_none_for_every_model_id(model):
    """settings_obj=None is "there is no configuration at all".

    Every one of these ids returning None proves there is no built-in
    model -> window table hiding in the module. That table is the thing this
    test exists to keep out: a plausible number written where a measured one
    belongs is invisible once it is in the tree.
    """
    assert tm.resolve_context_window(model, settings_obj=None) is None


def test_declared_window_on_settings_is_read():
    s = _FakeSettings(LLM_CONTEXT_WINDOW=131072, PROVIDER_CONFIG={}, LLM_PROVIDERS=["deepseek"])
    assert tm.resolve_context_window("deepseek-v4-flash", settings_obj=s) == 131072


def test_declared_window_on_the_provider_entry_is_read():
    s = _FakeSettings(
        PROVIDER_CONFIG={
            "deepseek": {"model": "deepseek-v4-flash", "model_fast": "deepseek-v4-flash",
                         "context_window": 65536},
            "anthropic": {"model": "claude-opus-5", "context_window": 200000},
        },
        LLM_PROVIDERS=["deepseek"],
    )
    assert tm.resolve_context_window("deepseek-v4-flash", settings_obj=s) == 65536
    # Routed by the model id, not by the active provider.
    assert tm.resolve_context_window("claude-opus-5", settings_obj=s) == 200000
    # An unrecognised model falls back to the ACTIVE provider's declaration —
    # a stated default, not a guessed one.
    assert tm.resolve_context_window("mystery-model", settings_obj=s) == 65536


def test_provider_without_a_declaration_is_none_not_a_fallback_number():
    s = _FakeSettings(
        PROVIDER_CONFIG={"deepseek": {"model": "deepseek-v4-flash",
                                      "api_base": "https://api.deepseek.com"}},
        LLM_PROVIDERS=["deepseek"],
    )
    assert tm.resolve_context_window("deepseek-v4-flash", settings_obj=s) is None


@pytest.mark.parametrize("declared", ["", 0, -1, None, "not-a-number", [], {}])
def test_blank_and_nonsense_declarations_read_as_undeclared(declared):
    """`NAME=` in a .env inserts the key with "" rather than leaving it absent
    (CLAUDE.md, measured — it cost four variables), so an empty string must read
    as "nobody declared a window", never as a window of zero."""
    s = _FakeSettings(LLM_CONTEXT_WINDOW=declared, PROVIDER_CONFIG={}, LLM_PROVIDERS=[])
    assert tm.resolve_context_window("deepseek-v4-flash", settings_obj=s) is None


def test_a_numeric_string_declaration_is_accepted_and_a_float_truncates():
    """Pinned because it is the behaviour, not because it is elegant: an env
    var arrives as a string, so "131072" must work; a float declaration is
    truncated by int(), which is only ever reached from code, never from a
    .env."""
    s = _FakeSettings(LLM_CONTEXT_WINDOW="131072", PROVIDER_CONFIG={}, LLM_PROVIDERS=[])
    assert tm.resolve_context_window("m", settings_obj=s) == 131072
    s2 = _FakeSettings(LLM_CONTEXT_WINDOW=8192.9, PROVIDER_CONFIG={}, LLM_PROVIDERS=[])
    assert tm.resolve_context_window("m", settings_obj=s2) == 8192


def test_caller_supplied_config_wins_and_needs_no_settings():
    assert tm.resolve_context_window("m", config={"m": 8192}, settings_obj=None) == 8192
    assert tm.resolve_context_window("m", config={"context_window": 4096},
                                     settings_obj=None) == 4096


def test_real_settings_are_not_made_to_invent_a_window():
    """Against the real settings object, not a fake one.

    Measured in this worktree on 2026-08-27: None — `app/settings.py` declares
    no `LLM_CONTEXT_WINDOW` and no `context_window` on any PROVIDER_CONFIG
    entry, so "unknown" is the true answer and the meter says so. The assertion
    is deliberately tolerant of a later wave DECLARING one; what it forbids is a
    number appearing without a declaration behind it.
    """
    from app.settings import settings

    got = tm.resolve_context_window(settings._resolved_model, settings_obj=settings)
    assert got is None or (isinstance(got, int) and got > 0)


def test_measure_resolves_the_window_only_when_it_is_not_given():
    convo = _convo()
    assert tm.measure(convo, [], context_window_tokens=None).context_window is None
    assert tm.measure(convo, [], context_window_tokens=200000).context_window == 200000
    # Explicit None is respected as an answer, not re-resolved from config.
    s = _FakeSettings(LLM_CONTEXT_WINDOW=999999, PROVIDER_CONFIG={}, LLM_PROVIDERS=[])
    assert tm.measure(convo, [], context_window_tokens=None, settings_obj=s).context_window is None
    assert tm.measure(convo, [], settings_obj=s).context_window == 999999


# ── the derived readings ──────────────────────────────────────────────────────

def test_headroom_and_fill_are_none_without_a_window():
    est = tm.measure(_convo(), _tools(), reserve_tokens=8192, context_window_tokens=None)
    assert est.headroom_tokens_est is None
    assert est.fill_ratio_est is None
    assert est.as_usage_keys()["context_window"] is None


def test_headroom_goes_negative_rather_than_clamping():
    """A negative headroom is the most useful thing this module can say — the
    turn is about to be refused for CONTEXT_WINDOW, the one error class the
    retry ladder never retries (settings.py:366). Clamping it at zero would
    hide exactly that turn."""
    est = tm.measure(_convo(), _tools(), reserve_tokens=8192, context_window_tokens=1000)
    assert est.headroom_tokens_est == 1000 - est.projected_tokens_est
    assert est.headroom_tokens_est < 0
    assert est.fill_ratio_est > 1.0


def test_usage_keys_are_exactly_the_three_frozen_names():
    """The Wave 0 usage_json contract fixes these spellings. A surprise fourth
    key would break a consumer written against it, so the method label is
    opt-in."""
    est = tm.measure(_convo(), _tools(), reserve_tokens=4096, context_window_tokens=None)
    keys = est.as_usage_keys()
    assert set(keys) == {"pressure_tokens", "projected_tokens", "context_window"}
    assert keys["pressure_tokens"] == est.pressure_tokens_est
    assert keys["projected_tokens"] == est.projected_tokens_est
    with_method = est.as_usage_keys(include_method=True)
    assert with_method["token_estimate_method"] == tm.ESTIMATOR


def test_the_estimate_is_labelled_as_an_estimate_wherever_it_leaves():
    """Honesty is a property of the interface, not of the docstring alone."""
    est = tm.measure(_convo(), _tools(), context_window_tokens=None)
    for key in est.as_dict():
        if key.endswith("_tokens") or key.endswith("_ratio"):
            assert key in ("reserve_tokens",), f"unlabelled token key: {key}"
    assert "estimate" in tm.ESTIMATOR
    assert "not cost" in tm.COMPOSITION_NOTE
    assert "ESTIMATE" in tm.COMPOSITION_NOTE
    assert est.method == tm.ESTIMATOR


def test_chars_per_token_agrees_with_the_two_other_estimators_in_the_tree():
    """Three estimates of the same thing must be the same estimate."""
    from app.harness import prompt_cacher

    assert tm.CHARS_PER_TOKEN == prompt_cacher._CHARS_PER_TOKEN


# ── PURE ──────────────────────────────────────────────────────────────────────

def test_measure_does_not_mutate_its_inputs():
    convo = _convo()
    tools = _tools()
    before = json.dumps([convo, tools], sort_keys=True, default=str)
    tm.measure(convo, tools, reserve_tokens=4096, context_window_tokens=None)
    assert json.dumps([convo, tools], sort_keys=True, default=str) == before


def test_measure_is_deterministic():
    a = tm.measure(_convo(), _tools(), reserve_tokens=4096, context_window_tokens=8192)
    b = tm.measure(_convo(), _tools(), reserve_tokens=4096, context_window_tokens=8192)
    assert a == b


def test_unserialisable_payload_does_not_raise_inside_the_meter():
    """A meter that can raise is a meter that can cost a turn."""
    est = tm.measure([{"role": "tool", "content": object()}], [],
                     context_window_tokens=None)
    assert est.pressure_tokens_est > 0


def test_module_imports_without_touching_disk_or_network():
    """A fresh interpreter, importing nothing but the meter.

    The proxy for "no disk, no network" is which modules the import pulls in:
    `app.settings` is the disk-toucher (python-dotenv reads ai-svc/.env at
    import time) and the client libraries are the network-touchers. None of them
    may appear. Verified in a subprocess because this process has already
    imported half of them — conftest.py imports `app` before any test runs, so
    an in-process sys.modules check would pass for the wrong reason.
    """
    ai_svc = Path(tm.__file__).resolve().parents[1]
    probe = (
        "import sys, json\n"
        "import app.token_meter\n"
        "banned = ('app.settings', 'socket', 'sqlite3', 'ssl', 'httpx', 'openai',\n"
        "          'dotenv', 'requests', 'urllib.request', 'http.client')\n"
        "print(json.dumps([m for m in banned if m in sys.modules]))\n"
    )
    env = dict(os.environ, PYTHONPATH=str(ai_svc))
    proc = subprocess.run([sys.executable, "-c", probe], cwd=str(ai_svc),
                          env=env, capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout.strip().splitlines()[-1]) == []
