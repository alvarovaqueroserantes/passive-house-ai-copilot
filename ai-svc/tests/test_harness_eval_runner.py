"""Tests for the eval-runner loop — Read → Act → Validate.

The user's hard requirement is the contract: a failed simulation's error, fed
back to the agent, is truncated to MAX_ERROR_CHARS (200). The loop never leaks
a traceback, and a next round starts from the verified metrics, not a hunch.
"""
from __future__ import annotations

import pytest

from app.harness.eval_runner import (EvalReport, EvalRunner, SimulationError,
                                     feedback_for_model)
from app.harness.patch_engine import MAX_ERROR_CHARS, Patch, PatchAction, PatchWriter


class _FakeGraph:
    def __init__(self, nodes):
        self.nodes = nodes
        self.named_ranges = {}

    def predecessors(self, n):
        return set()

    def successors(self, n):
        return set()

    def edges(self):
        return iter(())


class _FakeSession:
    def __init__(self):
        self.graph = _FakeGraph({"Variants!G605": {"value": 0.8}})


class _FakeWriter(PatchWriter):
    def apply(self, resolution, ctx=None):
        return {"verified": True, "recalc": {"heating_demand": 12.5}, "verdicts": []}


def _patch():
    return Patch(action="UPDATE_NODE", target="Variants!G605", attr="value",
                 value=0.2, expect_old=0.8)


def _ok_calc(proposal, session, ctx, writer):
    return {"heating_demand": 12.5, "heating_load": 8.0}


def _fail_calc(proposal, session, ctx, writer):
    raise SimulationError("NOT_VERIFIED", "the recalc did not verify the write.")


def _boom_calc(proposal, session, ctx, writer):
    raise RuntimeError("segfault in soffice")


def _pass_rules(metrics, proposal, session, ctx):
    return [{"rule": "PH Classic", "verdict": "pass"}]


def _fail_rules(metrics, proposal, session, ctx):
    return [{"rule": "PH Classic", "verdict": "fail", "detail": "heating demand 18.5 > 15"}]


# ── the loop ───────────────────────────────────────────────────────────────

def test_ok_proposal_reports_metrics_and_feedback():
    runner = EvalRunner(calc=_ok_calc, rules=_pass_rules, writer=_FakeWriter())
    report = runner.run(_patch(), _FakeSession(), observed={"Variants!G605"})
    assert report.ok
    assert report.metrics["heating_demand"] == 12.5
    assert report.feedback.startswith("OK —")
    assert "heating_demand=12.5" in report.feedback


def test_rule_failure_flips_the_report():
    runner = EvalRunner(calc=_ok_calc, rules=_fail_rules, writer=_FakeWriter())
    report = runner.run(_patch(), _FakeSession(), observed={"Variants!G605"})
    assert not report.ok
    assert report.error is not None
    assert len(report.error) <= MAX_ERROR_CHARS


def test_simulation_error_is_truncated_to_200_chars():
    runner = EvalRunner(calc=_fail_calc, rules=_pass_rules, writer=_FakeWriter())
    report = runner.run(_patch(), _FakeSession(), observed={"Variants!G605"})
    assert not report.ok
    assert report.error is not None
    assert len(report.error) <= MAX_ERROR_CHARS
    assert "NOT_VERIFIED" in report.error


def test_unknown_crash_never_leaks_a_traceback():
    runner = EvalRunner(calc=_boom_calc, rules=_pass_rules, writer=_FakeWriter())
    report = runner.run(_patch(), _FakeSession(), observed={"Variants!G605"})
    assert not report.ok
    assert "Traceback" not in (report.error or "")
    assert "RuntimeError" in (report.error or "")


def test_validation_failure_stops_before_calc():
    calls = []

    def counting_calc(proposal, session, ctx, writer):
        calls.append(1)
        return {"heating_demand": 12.5}

    runner = EvalRunner(calc=counting_calc, rules=_pass_rules, writer=_FakeWriter())
    report = runner.run(_patch(), _FakeSession(), observed=set())  # NOT_OBSERVED
    assert not report.ok
    assert report.steps == 1
    assert calls == []


def test_long_error_detail_is_capped():
    err = SimulationError("WRITE_FAILED", "recalc blew up: " + "z" * 1000)
    assert len(err.feedback) <= MAX_ERROR_CHARS
    assert "truncated" in err.feedback


def test_iterate_stops_at_first_ok():
    runner = EvalRunner(calc=_ok_calc, rules=_pass_rules, writer=_FakeWriter())
    reports = list(runner.iterate(
        [_patch(), _patch(), _patch()], _FakeSession(), observed={"Variants!G605"}))
    assert len(reports) == 1
    assert reports[0].ok


def test_feedback_for_model_never_empty():
    report = EvalReport(ok=False, proposal=_patch(), error=None)
    assert feedback_for_model(report)
