"""The bootstrap eval runner: dataset integrity, the offline dry-run, and the v2 report.

The report is exercised against rows seeded into the isolated test store with the real
`shadow.record` / `shadow.label`, so what it reads is what a live run writes. No
provider is called anywhere in this file.
"""
from __future__ import annotations

import pytest

from app.decision_models import policy
from app.decision_models import shadow as sh
from app.settings import settings
from scripts import jev_bootstrap_eval as be


def test_dry_run_validates_and_runs_offline(capsys):
    assert be.main(["--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "[dry]" in out
    assert "rule disagrees with the honest label" in out
    assert "distinct projected states" in out


def test_dataset_labels_are_all_valid_routes():
    opts = set(policy("turn.route").allowed_options)
    entries = be._load()
    assert len(entries) >= 30
    for e in entries:
        assert e["route"] in opts, e
        assert isinstance(e["q"], str) and e["q"].strip()
        assert isinstance(e["wb"], bool)


def test_dataset_questions_are_never_duplicated_to_inflate_a_count():
    questions = [e["q"] for e in be._load()]
    assert len(questions) == len(set(questions))


def _seed(turn: int, *, label: str, jev: str, rule: str, confidence: float,
          state: str = "", created_at: float | None = None) -> str:
    row = sh.record(sh.Comparison(
        decision_id="turn.route", rule_value=rule, jev_value=jev,
        jev_confidence=confidence, agreed=(jev == rule), would_have="fallback",
        latency_ms=1.0, error=""), turn_id=f"eval-{turn}",
        state_hash=state or f"s{turn % 7}")
    sh.label(row, correct_value=label, by="tester")
    if created_at is not None:
        conn = sh._connect()
        conn.execute("UPDATE decision_shadow SET created_at = ? WHERE id = ?",
                     (created_at, row))
        conn.commit()
    return row


def _seed_cohort(n: int = 60) -> None:
    routes = policy("turn.route").allowed_options
    for i in range(n):
        label = routes[i % len(routes)]
        wrong = routes[(i + 1) % len(routes)]
        jev_right = i % 15 != 0          # four Jev misses in 60
        rule_right = i % 10 != 3         # six rule misses in 60
        _seed(i, label=label, jev=label if jev_right else wrong,
              rule=label if rule_right else wrong,
              confidence=0.95 if jev_right else 0.55)


def test_report_needs_the_callers_numbers(capsys):
    assert be.main(["--report"]) == 2
    assert "no defaults" in capsys.readouterr().out


def test_report_reads_the_latest_row_per_question_and_prints_every_v2_figure(capsys):
    _seed(0, label="compliance", jev="research", rule="research", confidence=0.99,
          created_at=1.0)  # an OLDER run's answer for eval-0; the newer one must win
    _seed_cohort(60)
    rows = be.stored_rows(model_version=settings.JEV_MODEL,
                          policy_version=policy("turn.route").version)
    assert len(rows) == 60, "one row per question, the latest"
    # the newer run's label for eval-0 ("explanation"), not the older run's
    assert rows[0].turn_id == "eval-0" and rows[0].label == "explanation"

    rc = be.main(["--report", "--floor", "0.9", "--max-unavailable", "0.05",
                  "--max-error", "0.02", "--threshold", "0.7"])
    out = capsys.readouterr().out
    assert rc == 1, "60 questions cannot certify 2%"
    for figure in ("labelled bootstrap questions=60", "distinct projected states=7",
                   "jev  accuracy, all answered : 56/60 observed, >=",
                   "(95% lower bound)", "McNemar jev vs rule, no threshold",
                   "Learn-then-Test on the calibration half", "STOP",
                   "LTT selected no threshold",
                   "verdict on the test half @ 0.7 (operator-supplied",
                   "per route label at t>=0.7 (test half):",
                   "McNemar wired@0.7 vs rule, test half"):
        assert figure in out, (figure, out)
    for route in policy("turn.route").allowed_options:
        assert f"      {route:<13} n=" in out, route
    assert "selective accuracy 1.0" not in out
    out.encode("cp1252")  # a Windows console prints every line of it


def test_the_report_judges_only_the_half_that_did_not_select():
    rows = [be.EvalRow(row_id=f"ds_{i:04d}", turn_id=f"eval-{i}", label="compliance",
                       jev="compliance", confidence=0.97, rule="compliance",
                       state_hash="s", model_version=settings.JEV_MODEL,
                       policy_version=policy("turn.route").version)
            for i in range(800)]
    lines, verdict = be.v2_report(
        rows, model_version=settings.JEV_MODEL,
        policy_version=policy("turn.route").version, floor=0.9, max_unavailable=0.05,
        max_error=0.02)
    assert verdict is not None, "\n".join(lines)
    # every confidence is 0.97, so every grid step passes and the loosest is taken
    assert "  LTT selected t=0.5" in lines, lines
    assert verdict.threshold_selection == "held_out"
    assert verdict.n_selection + verdict.n_labelled == 800
    assert not any("also selected the threshold" in r for r in verdict.reasons)
    assert verdict.error_upper_bound < 0.02
