"""J1-2, as a command. Live only: it spends real money against the provider.

WHY THIS FILE EXISTS RATHER THAN AN INSTRUCTION IN THE HANDOFF

The deferred row used to read *set the key, take real turns, then read
`slice_report`*. That is three vague steps and a judgement about how many turns is
enough. This is one command that does all of it and prints the numbers J1-2 asks for:

    cd ai-svc && PLATFORM_JEV_LIVE=1 .venv/Scripts/python.exe -m pytest -q \\
        tests/test_jev_live.py -m "" -s

Prerequisites, and nothing else: `TYPESAFE_API_KEY` in `ai-svc/.env` or the
environment. `PLATFORM_JEV_ENABLED` is **not** required — this probe constructs the adapter
directly, because the flag governs whether *production* shadows turns, and measuring
the provider should not mean switching it on for real traffic first.

WHAT IT MEASURES, AND WHAT IT CANNOT

It measures what a shadow can: agreement with the deterministic rule, the confidence
distribution, latency, and how often the provider fails to answer. It **cannot**
measure accuracy — the rule is not ground truth — and it does not pretend to. What it
does instead is **export the disagreements**, which is the bounded labelling job that
turns J0-2 from a wall into a morning's work.

THE HARNESS IS TESTED OFFLINE

`tests/test_jev_live_harness.py` exercises every check in this file against
constructed data with no key and no network, for the reason `CLAUDE.md` records about
the agent evaluation: a live-only gate that nobody can run offline is a gate whose
failure modes are discovered in production, and a run without a key must verify the
harness rather than silently pass.
"""
from __future__ import annotations

import json
import os
import pathlib
import time

import pytest

from app.decision_models import ChoiceQuestion, policy
from app.decision_models import shadow as sh

pytestmark = pytest.mark.jev_live

#: The decisions this bounded smoke probe asks. `turn.route` has a live-turn
#: shadow caller and route boundary fixtures. J3's `experience.deep_reflection`
#: has an offline-extractor caller; it needs labelled real trajectories for its
#: own cohort rather than these constructed route states.
PROBE_DECISIONS = ("turn.route",)

#: Turn states to ask about. Deliberately the boundary cases of `planner.route`'s
#: ordered tests rather than a random sample: the orderings are where a classifier
#: and a model are most likely to differ, and a sample of easy cases would report a
#: flattering agreement that says nothing.
PROBE_STATES: tuple[tuple[str, dict], ...] = (
    ("no workbook, plain question",
     {"has_workbook": False, "intent_signals": {}}),
    ("no workbook, web asked for",
     {"has_workbook": False, "intent_signals": {"web_requested": True}}),
    ("workbook, nothing special",
     {"has_workbook": True, "intent_signals": {}}),
    ("workbook, optimisation",
     {"has_workbook": True, "intent_signals": {"optimization": True}}),
    ("workbook, certification",
     {"has_workbook": True, "intent_signals": {"certification_intent": True}}),
    ("workbook, supplier research",
     {"has_workbook": True, "intent_signals": {"supplier_research": True}}),
    ("the ordering that matters: optimisation outranks certification",
     {"has_workbook": True, "intent_signals": {"optimization": True,
                                               "certification_intent": True}}),
    ("the other ordering: research outranks certification",
     {"has_workbook": True, "intent_signals": {"certification_intent": True,
                                               "web_requested": True}}),
)

REPORT = pathlib.Path(__file__).resolve().parents[1] / "jev_live_run.json"


def _live() -> bool:
    if (os.environ.get("PLATFORM_JEV_LIVE") or "").strip() != "1":
        return False
    key = (os.environ.get("TYPESAFE_API_KEY") or "").strip()
    # A mock key is how CI is configured; it must not be mistaken for a real one.
    return bool(key) and not key.lower().removeprefix("sk-").startswith(
        ("test", "mock", "fake", "dummy"))


requires_live = pytest.mark.skipif(
    not _live(),
    reason="J1-2 is live-only: set PLATFORM_JEV_LIVE=1 with a real TYPESAFE_API_KEY")


@requires_live
def test_the_provider_answers_and_the_numbers_are_written_down():
    """The whole of J1-2 in one test. Prints the slice report and saves it.

    Writes `ai-svc/jev_live_run.json` — gitignored like `agent_eval_run.json` — so
    the numbers survive the terminal and can be pasted into `docs/HANDOFF.md`, which
    is what ticking the row requires. *A tick with no number is not evidence.*
    """
    from app.decision_models.jev_adapter import JevDecisionModel

    sh.init_db()
    model = JevDecisionModel()
    started = time.time()

    for decision_id in PROBE_DECISIONS:
        question = ChoiceQuestion(decision_id,
                                  policy(decision_id).allowed_options)
        for label, state in PROBE_STATES:
            comparison = sh.compare(question, state, model=model)
            sh.record(comparison, turn_id=f"probe::{label}",
                      state_hash=sh.__name__, model_version=model.version)
            print(f"  {label:<52} {comparison.summary()}")

    reports = {d: sh.slice_report(d) for d in PROBE_DECISIONS}
    pending = {d: sh.disagreements(d) for d in PROBE_DECISIONS}

    payload = {
        "ran_at": started,
        "model": model.version,
        "slices": {d: vars(r) for d, r in reports.items()},
        "disagreements_awaiting_a_label": {d: list(v) for d, v in pending.items()},
    }
    REPORT.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")

    for decision_id, report in reports.items():
        print(f"\n{decision_id}: n={report.n} agreement={report.agreement} "
              f"unavailable={report.unavailable} "
              f"mean_confidence={report.mean_confidence} "
              f"p95_latency_ms={report.p95_latency_ms} "
              f"awaiting_label={report.awaiting_label}")

    # The probe asserts that the provider ANSWERED, never that it agreed. Agreement
    # is the measurement; requiring it would make this a test of the rule.
    for decision_id, report in reports.items():
        assert report.n == len(PROBE_STATES), decision_id
        assert report.unavailable == 0, (
            f"{decision_id}: the provider failed to answer {report.unavailable} of "
            f"{report.n}. `DOC 18 §20` makes that a fallback rather than a fault, but "
            "a probe whose whole purpose is to measure the provider should see it "
            "answer — check the key, the base URL and the rate limit before reading "
            "any other number here.")
        assert report.mean_confidence is not None


@requires_live
def test_the_served_model_is_the_pinned_one():
    """The pin, end to end. `DOC 18 §11` and the provider's own advice.

    The adapter refuses an alias and checks the response, so this passing means a
    real request came back reporting `jev-1.13.0`. If the provider retires that
    version this is where it is noticed, rather than in a threshold that silently
    started applying to a different model.
    """
    from app.decision_models.jev_adapter import JevDecisionModel
    from app.settings import settings

    model = JevDecisionModel()
    batch = model.evaluate(
        {"has_workbook": True, "intent_signals": {"optimization": True}},
        [ChoiceQuestion("turn.route", policy("turn.route").allowed_options)])
    assert batch.answers[0].model_version == settings.JEV_MODEL
    assert batch.provider == "typesafe"


@requires_live
def test_a_noul_comes_back_as_a_probability_with_no_confidence_of_its_own():
    """The one provider fact that could change under us without warning.

    `NoulAnswer` having no `confidence` is why this repository derives one from
    TypeSafe's own formula. If a release adds the field, the derivation should be
    replaced by it — and this is where that is discovered.
    """
    from app.decision_models import BooleanQuestion
    from app.decision_models.jev_adapter import JevDecisionModel

    batch = JevDecisionModel().evaluate(
        {"question": "improve the heating demand before certification"},
        [BooleanQuestion("turn.intent_signals", prompt="optimization")])
    answer = batch.answers[0]
    assert isinstance(answer.value, bool)
    assert 0.0 <= answer.confidence <= 1.0
    assert set(answer.probabilities) == {"true", "false"}
