"""Smoke test for the Jev promotion operator CLI — it wires to the real pipeline.

The pipeline (shadow.py + promotion.py) is already unit-tested; what was missing was a
human surface. This proves the CLI reaches it: seed one answered shadow row, list it,
label it, and confirm the gate REFUSES a one-label cohort with its reasons.
"""
from __future__ import annotations

from app.decision_models.shadow import Comparison, record
from scripts import jev_promotion as cli


def _seed_answered_row() -> str:
    comp = Comparison(
        decision_id="turn.route", rule_value="compliance", jev_value="research",
        jev_confidence=0.72, agreed=False, would_have="verify", latency_ms=12.3,
        error="")
    return record(comp, turn_id="t-smoke", state_hash="h-smoke")


def test_candidates_label_and_gate_flow(capsys):
    row_id = _seed_answered_row()

    assert cli.main(["candidates"]) == 0
    out = capsys.readouterr().out
    assert row_id in out and "research" in out

    assert cli.main(["label", "--id", row_id, "--correct", "compliance",
                     "--by", "tester"]) == 0
    assert "labelled" in capsys.readouterr().out

    # One label is far below the 30/100 gate, so the gate must REFUSE and say why.
    rc = cli.main(["gate", "--threshold", "0.8", "--floor", "0.9",
                   "--max-unavailable", "0.05", "--max-error", "0.05", "--a-priori"])
    assert rc == 1
    out = capsys.readouterr().out
    assert "REFUSED" in out
    assert "below 30" in out or "labelled outcomes" in out
    assert "threshold fixed a priori" in out
    assert "selective_accuracy=" not in out, "the bare observed fraction is not printed"


def test_status_reports_the_cohort_counts(capsys):
    _seed_answered_row()
    assert cli.main(["status"]) == 0
    out = capsys.readouterr().out
    assert "decision=turn.route" in out
    assert "labelled / awaiting" in out


def test_gate_needs_the_error_limit_and_a_statement_of_how_the_threshold_was_chosen():
    """v2's two statements are required on the command line too, not defaulted."""
    import pytest

    base = ["gate", "--threshold", "0.8", "--floor", "0.9", "--max-unavailable", "0.05"]
    for argv in (base + ["--a-priori"], base + ["--max-error", "0.05"],
                 base + ["--max-error", "0.05", "--a-priori",
                         "--selection-file", "x.json"]):
        with pytest.raises(SystemExit) as exc:
            cli.main(argv)
        assert exc.value.code == 2, argv


def _seed_labelled(n: int, *, confidence: float = 0.9) -> list[str]:
    ids = []
    for i in range(n):
        row = record(Comparison(
            decision_id="turn.route", rule_value="compliance", jev_value="compliance",
            jev_confidence=confidence, agreed=True, would_have="verify",
            latency_ms=1.0, error=""), turn_id=f"t-{i}", state_hash="h")
        cli.shadow.label(row, correct_value="compliance", by="tester")
        ids.append(row)
    return ids


def test_select_writes_the_calibration_ids_and_says_why_nothing_was_certified(
        tmp_path, capsys):
    import json

    ids = _seed_labelled(40)
    out_file = tmp_path / "selection.json"
    rc = cli.main(["select", "--max-error", "0.02", "--out", str(out_file)])
    out = capsys.readouterr().out
    assert rc == 1, "40 labels cannot certify 2%: no threshold"
    assert "STOP" in out and "no threshold certified" in out
    assert "needs >= 149 accepted calibration answers" in out
    data = json.loads(out_file.read_text(encoding="utf-8"))
    assert data["method"] == "ltt-fixed-sequence" and data["threshold"] is None
    assert set(data["calibration_ids"]) | set(data["test_ids"]) == set(ids)
    assert not set(data["calibration_ids"]) & set(data["test_ids"])

    # The gate then judges the cohort MINUS the calibration ids.
    rc = cli.main(["gate", "--threshold", "0.8", "--floor", "0.9",
                   "--max-unavailable", "0.05", "--max-error", "0.10",
                   "--selection-file", str(out_file)])
    out = capsys.readouterr().out
    assert rc == 1
    assert f"labelled={len(data['test_ids'])}" in out
    assert f"threshold selected on {len(data['calibration_ids'])} other outcomes" in out


def test_a_selection_file_from_another_cohort_is_refused(tmp_path):
    import json

    import pytest

    stale = tmp_path / "stale.json"
    stale.write_text(json.dumps({
        "decision_id": "turn.route", "model_version": "jev-1.12.0",
        "policy_version": "v0", "calibration_ids": ["ds_x"]}), encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        cli.main(["gate", "--threshold", "0.8", "--floor", "0.9",
                  "--max-unavailable", "0.05", "--max-error", "0.05",
                  "--selection-file", str(stale)])
    assert "was written for" in str(exc.value.code)
