"""Tests for BodyEPromptCacher — prefix-anchored DeepSeek context caching.

The platform's promise is measurable cost: the loop already sums
prompt_cache_hit_tokens into usage["cached"]; this module makes the prefix that
produces that number byte-observable and the accounting disjoint (input excludes
cache reads, exactly like the harness TokenUsage buckets).
"""
from __future__ import annotations

from app.harness.prompt_cacher import CacheUsage, BodyEPromptCacher


# ── disjoint usage accounting ───────────────────────────────────────────────

def test_deepseek_spelling_parses_cache_hits():
    u = CacheUsage.from_usage(
        {"prompt_tokens": 5000, "completion_tokens": 300, "prompt_cache_hit_tokens": 4200}
    )
    assert u.input_tokens == 800
    assert u.cached_tokens == 4200
    assert u.prompt_tokens == 5000
    assert u.output_tokens == 300


def test_anthropic_spelling_is_accepted_too():
    u = CacheUsage.from_usage(
        {"prompt_tokens": 5000, "completion_tokens": 300,
         "prompt_tokens_details": {"cached_tokens": 4200}}
    )
    assert u.cached_tokens == 4200
    assert u.input_tokens == 800


def test_reasoning_tokens_are_carried_not_folded():
    u = CacheUsage.from_usage(
        {"prompt_tokens": 100, "completion_tokens": 900,
         "completion_tokens_details": {"reasoning_tokens": 700}}
    )
    assert u.reasoning_tokens == 700
    assert u.output_tokens == 900  # reasoning already inside completion


def test_hit_ratio():
    assert CacheUsage(input_tokens=800, cached_tokens=4200).hit_ratio == 0.84
    assert CacheUsage(input_tokens=100, cached_tokens=0).hit_ratio == 0.0
    assert CacheUsage().hit_ratio == 0.0


def test_accumulation_is_disjoint_and_additive():
    total = CacheUsage.from_usage({"prompt_tokens": 5000, "completion_tokens": 300,
                                   "prompt_cache_hit_tokens": 4200})
    total = total + CacheUsage.from_usage({"prompt_tokens": 6000, "completion_tokens": 200,
                                           "prompt_cache_hit_tokens": 6000})
    # Second sample: prompt=6000, cached=6000 -> input 0 (fully cached).
    assert total.input_tokens == 800
    assert total.cached_tokens == 10200
    assert total.billed_tokens == 800 + 10200 + 500


# ── the byte-stable envelope ────────────────────────────────────────────────

TOOLS = [{"type": "function", "function": {"name": "a", "parameters": {}}},
         {"type": "function", "function": {"name": "b", "parameters": {}}}]


def test_build_anchor_is_deterministic():
    c = BodyEPromptCacher()
    a = c.build_anchor(tools=TOOLS, graph_brief="KPI summary")
    b = BodyEPromptCacher().build_anchor(tools=TOOLS, graph_brief="KPI summary")
    assert a.text == b.text
    assert a.fingerprint == b.fingerprint


def test_build_anchor_hashes_the_brief():
    c = BodyEPromptCacher()
    a = c.build_anchor(tools=TOOLS, graph_brief="KPI summary")
    b = c.build_anchor(tools=TOOLS, graph_brief="KPI summary changed")
    assert a.fingerprint != b.fingerprint
    assert a.graph_brief_hash != b.graph_brief_hash


def test_prefix_fingerprint_is_stable_across_appends():
    c = BodyEPromptCacher()
    c.build_anchor(tools=TOOLS, graph_brief="brief")
    r1 = [{"role": "user", "content": "hello"},
          {"role": "assistant", "content": "let me check"},
          {"role": "user", "content": "tool result 1"}]
    r2 = r1 + [{"role": "assistant", "content": "tool call 2"}]
    # Round 2's cacheable prefix (everything before its new last message) equals
    # round 1's ENTIRE list — the exact condition DeepSeek's prefix cache needs.
    assert c.prefix_fingerprint(r2) == c.full_fingerprint(r1)
    assert c.prefix_fingerprint(r1) == c.full_fingerprint([r1[0], r1[1]])


def test_check_drift_detects_a_rewritten_earlier_message():
    c = BodyEPromptCacher()
    c.build_anchor(tools=TOOLS, graph_brief="brief")
    stable = [{"role": "user", "content": "hello"},
              {"role": "assistant", "content": "answer"}]
    mutated = [{"role": "user", "content": "hello EDITED IN PLACE"},
               {"role": "assistant", "content": "answer"}]
    assert c.check_drift(c.prefix_fingerprint(stable), c.prefix_fingerprint(mutated)) is not None
    assert c.check_drift(c.prefix_fingerprint(stable), c.prefix_fingerprint(stable)) is None


# ── measurement, not hope ───────────────────────────────────────────────────

def test_report_warns_below_threshold():
    c = BodyEPromptCacher(warn_threshold=0.3)
    c.build_anchor(tools=TOOLS, graph_brief="brief")
    c.record({"prompt_tokens": 2000, "completion_tokens": 100, "prompt_cache_hit_tokens": 100})
    report = c.report()
    assert report["cached"] == 100
    assert report["warn"] is True
    assert report["advice"]


def test_report_stays_silent_above_threshold():
    c = BodyEPromptCacher(warn_threshold=0.3)
    c.build_anchor(tools=TOOLS, graph_brief="brief")
    c.record({"prompt_tokens": 2000, "completion_tokens": 100, "prompt_cache_hit_tokens": 1900})
    report = c.report()
    assert report["warn"] is False
    assert "advice" not in report
