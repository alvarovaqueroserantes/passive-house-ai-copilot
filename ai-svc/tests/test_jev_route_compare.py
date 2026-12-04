"""The offline half of the J2 route comparison: every check with no key, no network.

`CLAUDE.md` records the rule for the agent evaluation and the J1 live probe, and it
applies here word for word: *its checks are unit-tested offline, so a run without a key
still verifies the harness rather than silently passing.* So this file drives
`scripts/jev_route_compare.py`'s own logic — the probe population, the comparison that
calls production's `select_route`, the aggregate arithmetic, the live gate and the
`--dry-run` command — against constructed answers. It spends nothing and needs nothing.

The load-bearing property it proves: the harness grades the SAME selection production
runs (`turn_tasks.select_route`), so a green comparison here is a statement about the
wiring rather than about a second copy of it.
"""
from __future__ import annotations

import pytest

from app.decision_models import policy
from scripts import jev_route_compare as harness
from scripts.jev_route_compare import JevAnswer, RouteRow


# ── the probe population ───────────────────────────────────────────────────────


def test_the_probe_states_cover_every_route_the_rule_can_return():
    """A probe of easy cases reports a flattering agreement. These are the boundaries.

    If a route becomes unreachable from this set, the harness has stopped measuring it —
    the same guard `tests/test_jev_live_harness.py` puts on the live probe.
    """
    from app.cognition import planner

    reached = {planner.route(state["intent_signals"],
                             has_workbook=state["has_workbook"])
               for _, state in harness.PROBE_STATES}
    assert reached == set(policy("turn.route").allowed_options), (
        f"unreached routes: "
        f"{sorted(set(policy('turn.route').allowed_options) - reached)}")


# ── compare_one calls production's own selection ───────────────────────────────


def _cert_state() -> dict:
    return {"has_workbook": True, "intent_signals": {"certification_intent": True}}


def test_with_the_flag_off_the_wired_route_is_the_rule_even_when_the_provider_differs(
        monkeypatch):
    from app.settings import settings

    monkeypatch.setattr(settings, "JEV_ROUTING", False)
    row = harness.compare_one(
        "cert", _cert_state(), jev=JevAnswer(route="explanation", confidence=0.99))
    assert row.rule_route == "compliance"
    assert row.jev_route == "explanation"
    assert row.agreed is False
    assert (row.wired_route, row.winner) == ("compliance", "rule"), (
        "with the flag off the provider never changes the route")


def test_with_the_flag_on_and_a_promotion_the_provider_can_win(monkeypatch):
    from app.settings import settings

    monkeypatch.setattr(settings, "JEV_ROUTING", True)
    monkeypatch.setattr("app.decision_models.active_threshold", lambda _d: 0.9)

    won = harness.compare_one(
        "cert", _cert_state(), jev=JevAnswer(route="explanation", confidence=0.95))
    assert (won.wired_route, won.winner) == ("explanation", "jev"), (
        "a promoted threshold the confidence clears takes the provider's route")

    # Below the promoted threshold, the rule is still the fallback.
    lost = harness.compare_one(
        "cert", _cert_state(), jev=JevAnswer(route="explanation", confidence=0.5))
    assert (lost.wired_route, lost.winner) == ("compliance", "rule")


def test_a_provider_that_did_not_answer_is_not_a_disagreement(monkeypatch):
    from app.settings import settings

    monkeypatch.setattr(settings, "JEV_ROUTING", True)
    row = harness.compare_one(
        "cert", _cert_state(),
        jev=JevAnswer(route=None, confidence=None, latency_ms=12.0,
                      error="TimeoutError"))
    assert row.agreed is None
    assert (row.wired_route, row.winner) == ("compliance", "rule"), (
        "no provider answer means nothing to act on — the rule stands")


# ── the aggregate arithmetic ───────────────────────────────────────────────────


def _row(rule, jev, *, wired, winner, agreed, latency=10.0, error=""):
    return RouteRow(label="r", rule_route=rule, jev_route=jev, jev_confidence=0.9,
                    wired_route=wired, winner=winner, agreed=agreed,
                    latency_ms=(None if error else latency), error=error)


def test_agreement_is_over_answered_turns_and_a_non_answer_is_not_a_disagreement():
    rows = [
        _row("explanation", "explanation", wired="explanation", winner="rule",
             agreed=True),
        _row("compliance", "explanation", wired="compliance", winner="rule",
             agreed=False, latency=20.0),
        _row("research", None, wired="research", winner="rule", agreed=None,
             error="TimeoutError"),
    ]
    report = harness.aggregate(rows)
    assert (report.n, report.answered, report.unavailable) == (3, 2, 1)
    assert report.provider_agreement == 0.5, "over the two answered, one agreed"
    assert report.wired_agreement == 1.0, "every wired route equals its rule route here"
    assert report.wired_changed == 0
    assert report.mean_latency_ms == 15.0 and report.p95_latency_ms == 20.0


def test_a_won_route_shows_up_as_wired_changed_and_lowers_wired_agreement():
    rows = [
        _row("compliance", "explanation", wired="explanation", winner="jev",
             agreed=False),
        _row("research", "research", wired="research", winner="rule", agreed=True),
    ]
    report = harness.aggregate(rows)
    assert report.wired_changed == 1
    assert report.wired_agreement == 0.5, "one of two wired routes differs from the rule"
    assert report.provider_agreement == 0.5


# ── the whole run, offline, with a stand-in and with an injected disagreement ──


def test_the_mirror_run_is_a_full_pass_of_the_plumbing_with_no_provider(monkeypatch):
    """`--dry-run`'s source: the provider column equals the rule, at confidence 1.0."""
    from app.settings import settings

    monkeypatch.setattr(settings, "JEV_ROUTING", False)
    report = harness.run(harness.PROBE_STATES, jev_source=harness.mirror_source)
    assert report.n == len(harness.PROBE_STATES)
    assert report.answered == report.n and report.unavailable == 0
    assert report.provider_agreement == 1.0
    assert report.wired_agreement == 1.0 and report.wired_changed == 0


def test_an_injected_disagreeing_source_is_measured(monkeypatch):
    """The harness detects a provider that would route differently — without a provider.

    With the flag off the wired route is still the rule (provider_won stays 0), which is
    the honest reading: the disagreement is real, but nothing acts on it yet.
    """
    from app.settings import settings

    monkeypatch.setattr(settings, "JEV_ROUTING", False)

    def contrarian(_label, state):
        rule = harness.planner.route(state["intent_signals"],
                                     has_workbook=state["has_workbook"])
        other = next(o for o in policy("turn.route").allowed_options if o != rule)
        return JevAnswer(route=other, confidence=0.99, latency_ms=5.0)

    report = harness.run(harness.PROBE_STATES, jev_source=contrarian)
    assert report.provider_agreement == 0.0, "the provider disagreed on every turn"
    assert report.wired_agreement == 1.0, "but with the flag off nothing changed"
    assert report.wired_changed == 0


# ── the live gate, and the command ─────────────────────────────────────────────


@pytest.mark.parametrize("env,key,expected", [
    ({}, "", False),
    ({"PLATFORM_JEV_LIVE": "1"}, "", False),
    ({"PLATFORM_JEV_LIVE": "0"}, "sk-real-looking-key", False),
    ({"PLATFORM_JEV_LIVE": "1"}, "sk-test-mock-key", False),
    ({"PLATFORM_JEV_LIVE": "1"}, "fake-key", False),
    ({"PLATFORM_JEV_LIVE": "1"}, "<REDACTED>", True),
])
def test_the_live_gate_refuses_a_mock_key_as_well_as_a_missing_one(
        env, key, expected, monkeypatch):
    """The same shape as the agent eval and the J1 probe: a placeholder is not a secret."""
    monkeypatch.delenv("PLATFORM_JEV_LIVE", raising=False)
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    if key:
        monkeypatch.setenv("TYPESAFE_API_KEY", key)
    assert harness._live() is expected


def test_dry_run_main_returns_zero_and_contacts_no_provider(monkeypatch, capsys):
    """`--dry-run` is what the test drives, and it must never reach the adapter.

    The provider adapter is replaced with a bomb: a dry run that constructed it would
    blow up here rather than in production.
    """
    import app.decision_models.jev_adapter as adapter

    def _bomb(*_a, **_k):
        raise AssertionError("--dry-run constructed the provider")

    monkeypatch.setattr(adapter, "JevDecisionModel", _bomb)
    assert harness.main(["--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "DRY-RUN" in out and "provider_calls=0" in out


def test_live_main_refuses_without_a_real_key(monkeypatch, capsys):
    monkeypatch.setenv("PLATFORM_JEV_LIVE", "1")
    monkeypatch.setenv("TYPESAFE_API_KEY", "sk-test-mock-key")
    assert harness.main(["--live"]) == 2
    assert "refused" in capsys.readouterr().out


def test_the_harness_grades_production_and_not_a_copy():
    """The anti-vacuity check: `compare_one` must call `turn_tasks.select_route`.

    If the harness ever grew its own selection, a green comparison would say nothing
    about what production runs. Asserted on the source so the coupling cannot rot.
    """
    import inspect

    source = inspect.getsource(harness.compare_one)
    assert "turn_tasks.select_route(" in source, (
        "compare_one no longer calls production's select_route — the harness would be "
        "grading a second copy of the selection rather than the one that runs")
