"""The offline half of J1-2: every check in the live probe, with no key and no network.

`CLAUDE.md` records the rule for the agent evaluation and it applies here word for
word: *its checks are unit-tested offline, so a run without a key still verifies the
harness rather than silently passing.* A live-only gate nobody can exercise offline is
a gate whose failure modes are found in production.

So this file drives `test_jev_live.py`'s own logic — the live gate, the probe states,
the slice arithmetic, the labelling loop — against constructed rows. It spends nothing
and needs nothing.
"""
from __future__ import annotations

import pytest

from app.decision_models import DecisionError, policy
from app.decision_models import shadow as sh
from tests import test_jev_live as probe


# ── the live gate itself ─────────────────────────────────────────────────────


@pytest.mark.parametrize("env,key,expected", [
    ({}, "", False),
    ({"PLATFORM_JEV_LIVE": "1"}, "", False),
    ({"PLATFORM_JEV_LIVE": "0"}, "sk-real-looking-key", False),
    ({"PLATFORM_JEV_LIVE": "1"}, "sk-test-mock-key", False),
    ({"PLATFORM_JEV_LIVE": "1"}, "sk-mockvalue", False),
    ({"PLATFORM_JEV_LIVE": "1"}, "fake-key", False),
    ({"PLATFORM_JEV_LIVE": "1"}, "<REDACTED>", True),
])
def test_the_live_gate_refuses_a_mock_key_as_well_as_a_missing_one(
        env, key, expected, monkeypatch):
    """CI is configured with a mock key, and the gate must not mistake it for one.

    The same shape `test_agent_eval._live` uses, and for the same reason: a gate that
    bills somebody because a placeholder looked like a secret is a gate that gets
    turned off.
    """
    monkeypatch.delenv("PLATFORM_JEV_LIVE", raising=False)
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    if key:
        monkeypatch.setenv("TYPESAFE_API_KEY", key)
    assert probe._live() is expected


def test_the_probe_is_marked_so_a_plain_run_never_reaches_the_provider():
    """`-m ""` runs everything marked `slow`; `jev_live` is deliberately not `slow`.

    That is the distinction `CLAUDE.md` draws for `agent_eval` and the reasoning
    carries: `slow` means *the full gate must run it*, which is the opposite of true
    for something that spends money on every merge.
    """
    import pathlib

    assert probe.pytestmark.name == "jev_live"
    ini = (pathlib.Path(__file__).resolve().parents[1] / "pytest.ini").read_text(
        encoding="utf-8")
    assert "jev_live:" in ini, "the marker is unregistered, so a typo would be silent"
    source = pathlib.Path(probe.__file__).read_text(encoding="utf-8")
    assert "pytest.mark.slow" not in source


# ── the probe's population ───────────────────────────────────────────────────


def test_the_probe_states_cover_every_route_the_rule_can_return():
    """A probe that only asks easy questions reports a flattering agreement.

    So the states are the boundary cases of `planner.route`'s ordered tests, and this
    asserts they actually reach every outcome — including the two orderings that
    matter, optimisation outranking certification and research outranking it too. If
    a route becomes unreachable from this set, the probe has stopped measuring it.
    """
    from app.cognition import planner

    reached = {planner.route(state["intent_signals"],
                             has_workbook=state["has_workbook"])
               for _, state in probe.PROBE_STATES}
    assert reached == set(policy("turn.route").allowed_options), (
        f"unreached routes: {sorted(set(policy('turn.route').allowed_options) - reached)}")


def test_every_probe_decision_has_a_policy_and_a_rule():
    from app.decision_models.rules_adapter import RULES

    for decision_id in probe.PROBE_DECISIONS:
        assert policy(decision_id)
        assert decision_id in RULES


# ── the labelling loop, which is what makes J0-2 bounded ────────────────────


def _row(agreed, *, confidence=0.8, error="", decision_id="turn.route",
         jev="explanation"):
    return sh.Comparison(
        decision_id=decision_id, rule_value="compliance",
        jev_value=None if error else jev, jev_confidence=None if error else confidence,
        agreed=agreed, would_have="verify", latency_ms=10.0, error=error)


def test_disagreement_triage_is_not_the_correctness_label_sample():
    """Triage disagreements separately from a correctness sample.

    Agreement cannot stand in for correctness: both answerers can be wrong. The
    triage queue therefore stays focused on disagreements, while the promotion
    sample includes answered agreements too and excludes provider failures.
    """
    sh.init_db()
    for i, row in enumerate((_row(True), _row(True), _row(False), _row(False),
                             _row(None, error="RuntimeError: down"))):
        sh.record(row, turn_id=f"t-{i}", state_hash="h")

    pending = sh.disagreements("turn.route")
    assert len(pending) == 2, "disagreements remain a focused triage queue"
    assert all(p["rule_value"] == "compliance" and p["jev_value"] == "explanation"
               for p in pending)
    assert all("id" in p and "state_hash" in p for p in pending), (
        "a labeller needs the row id to write back and the state to judge on")

    sample = sh.label_candidates("turn.route", limit=20)
    assert len(sample) == 4, "the correctness sample includes agreements, not failures"
    assert {row["agreed"] for row in sample} == {True, False}


def test_a_label_needs_an_author_and_a_row_that_exists():
    sh.init_db()
    sh.record(_row(False), turn_id="t", state_hash="h")
    row_id = sh.disagreements("turn.route")[0]["id"]
    with pytest.raises(DecisionError) as exc:
        sh.label(row_id, correct_value="compliance", by="  ")
    assert "needs whoever made it" in str(exc.value)
    with pytest.raises(DecisionError):
        sh.label("ds_nope", correct_value="compliance", by="alvaro")
    sh.label(row_id, correct_value="compliance", by="alvaro")
    assert sh.disagreements("turn.route") == (), "a labelled row leaves the queue"


def test_calibration_becomes_runnable_only_on_the_labelled_rows():
    """The bridge J0 left unbuildable, and the line it must not cross.

    `calibration.report` needs `Outcome(answer, correct)`. Unlabelled rows are
    **excluded** rather than assumed agreed: treating agreement as correctness is the
    one substitution that would make every number here meaningless.
    """
    from app.decision_models import calibration

    sh.init_db()
    for i, row in enumerate((_row(False), _row(False, confidence=0.3), _row(True))):
        sh.record(row, turn_id=f"t-{i}", state_hash="h")

    assert sh.outcomes("turn.route") == (), "nothing is labelled yet"
    with pytest.raises(DecisionError):
        calibration.report(list(sh.outcomes("turn.route")), auto_threshold=0.9)

    pending = sh.disagreements("turn.route")
    sh.label(pending[0]["id"], correct_value="explanation", by="alvaro")  # jev right
    sh.label(pending[1]["id"], correct_value="compliance", by="alvaro")   # rule right

    outcomes = sh.outcomes("turn.route")
    assert len(outcomes) == 2, "the agreed row is still unlabelled and stays out"
    assert [o.correct for o in outcomes] == [True, False]

    report = calibration.report(list(outcomes), auto_threshold=0.5)
    assert report.n == 2
    assert report.coverage == 0.5, "only the 0.8 row cleared a 0.5 threshold"
    assert report.selective_accuracy == 1.0
    assert report.false_auto_actions == 0


def test_the_slice_report_counts_the_labelling_job_that_is_left():
    sh.init_db()
    for i, row in enumerate((_row(True), _row(False), _row(False))):
        sh.record(row, turn_id=f"t-{i}", state_hash="h")
    before = sh.slice_report("turn.route")
    assert (before.labelled, before.awaiting_label) == (0, 3)

    sh.label(sh.disagreements("turn.route")[0]["id"],
             correct_value="compliance", by="alvaro")
    after = sh.slice_report("turn.route")
    assert (after.labelled, after.awaiting_label) == (1, 2)
    assert after.n == 3, "labelling does not change how many were shadowed"
