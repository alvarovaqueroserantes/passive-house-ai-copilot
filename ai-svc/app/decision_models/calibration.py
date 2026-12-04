"""`DOC 18 §10`: the measurement that matters is not accuracy, it is knowing when to doubt.

*El valor de Jev para Platform depende menos de su accuracy global que de cuándo sabe que
puede equivocarse.* The critical figure is **`accuracy where confidence >=
auto_threshold`**, because that is what decides how much of a workflow can run without
System 2 — a model that is 90 % accurate overall and 99 % accurate when it says it is
sure is worth far more than one that is 93 % accurate and never knows which.

THE REFUSAL THAT MAKES THE REST HONEST

A deterministic model is not calibrated, it is **correct or wrong**. A rule that
computes its answer reports confidence 1.0 because there is no distribution behind it,
and running a Brier score over a column of 1.0s produces a number that looks like
calibration and measures nothing. So `report()` refuses a deterministic model by name
rather than returning a flattering zero.

That refusal is the reason `RuleDecisionModel` may honestly report 1.0 at all, and it
is built now — at J0, where nothing acts — rather than at J2, where it would be
retrofitted under pressure to explain why the rules outscore the model.

NO NUMBERS ARE ASSERTED HERE

There is no labelled set to compute any of this against: `DOC 18 §11` wants ≥1 000
labelled microdecisions and `docs/cognitive-contracts.md §15` records that nobody has
decided who labels them. So this module computes metrics over outcomes a caller
supplies and states no floor. A floor before a measurement is the thing this programme
has refused four times already.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

from .schemas import DecisionAnswer, DecisionError


class NotCalibratable(DecisionError):
    """Raised for a deterministic model. See the module docstring."""


@dataclass(frozen=True)
class Outcome:
    """One answer and what turned out to be true.

    `correct` is the label, supplied by whoever built the benchmark slice. This module
    never decides it — `DOC 18 §11` puts labelling outside the model, and a metric
    that grades its own homework is not a metric.
    """

    answer: DecisionAnswer
    correct: bool
    #: The outcome's stable identity — the `decision_shadow` row id when it came from
    #: the store. Empty for an outcome a caller built by hand, which is enough for a
    #: metric and not enough for a promotion that separates the answers that chose a
    #: threshold from the answers that judge it: `bounds.split_outcomes` and
    #: `promotion.evaluate_promotion` refuse to place, or to prove disjoint, an outcome
    #: that has no identity.
    outcome_id: str = ""


@dataclass(frozen=True)
class CalibrationReport:
    """`DOC 18 §10`'s six, and the one that decides how much can be automated."""

    n: int
    brier: float
    ece: float
    nll: float
    #: Accuracy over the answers that cleared the auto threshold. `None` when none
    #: did — which is every policy in this repository today, and is the honest value
    #: rather than 1.0 over an empty set.
    selective_accuracy: float | None
    #: The fraction of decisions that cleared it. Together with the line above, this
    #: is `DOC 18 §10`'s coverage@threshold.
    coverage: float
    #: Answers that acted automatically and were wrong. `§24` criterion 4 is a floor on
    #: selective accuracy; this is the same fact counted the way an operator feels it.
    false_auto_actions: int
    auto_threshold: float
    #: Optional provenance for exploratory reports. J6 promotion requires all three
    #: and checks that the pair belongs to the exact trial bundles and held-out set.
    bundle_id: str | None = None
    cohort_id: str | None = None
    evaluation_split: str | None = None


def report(outcomes: Sequence[Outcome], *, auto_threshold: float,
           deterministic: bool = False, bundle_id: str | None = None,
           cohort_id: str | None = None,
           evaluation_split: str | None = None) -> CalibrationReport:
    """Compute `DOC 18 §10`'s metrics, or refuse for a model that does not predict.

    Provenance is optional for exploratory reports, but a J6 trial only accepts
    reports tagged with the exact bundle id, the same immutable cohort id, and the
    `held_out` split. The caller should use a dataset version or digest as cohort id.
    """
    if deterministic:
        raise NotCalibratable(
            "a deterministic model has no distribution to calibrate. Its answers are "
            "correct or wrong, and a Brier score over a column of 1.0s is a number "
            "that looks like calibration and measures nothing.")
    if not outcomes:
        raise DecisionError("no outcomes: calibration over an empty set is not a "
                            "measurement, it is a formatting exercise")
    provenance = (bundle_id, cohort_id, evaluation_split)
    if any(value is not None for value in provenance):
        if not all(isinstance(value, str) and value.strip()
                   for value in provenance):
            raise DecisionError(
                "calibration provenance must include bundle_id, cohort_id, and "
                "evaluation_split together")
        if evaluation_split not in {"train", "validation", "held_out"}:
            raise DecisionError(
                "evaluation_split must be train, validation, or held_out")

    n = len(outcomes)
    brier = sum((o.answer.confidence - (1.0 if o.correct else 0.0)) ** 2
                for o in outcomes) / n
    # NLL with the standard clamp: a confident wrong answer must cost a lot, and
    # log(0) costs infinity, which is a number no report can carry.
    eps = 1e-12
    nll = -sum(math.log(max(eps, o.answer.confidence if o.correct
                            else 1.0 - o.answer.confidence))
               for o in outcomes) / n

    # Expected calibration error over ten equal-width bins. Ten because that is what
    # the literature reports and a benchmark nobody can compare against is worth less
    # than one that is slightly coarse.
    bins: list[list[Outcome]] = [[] for _ in range(10)]
    for outcome in outcomes:
        index = min(9, int(outcome.answer.confidence * 10))
        bins[index].append(outcome)
    ece = 0.0
    for bucket in bins:
        if not bucket:
            continue
        mean_confidence = sum(o.answer.confidence for o in bucket) / len(bucket)
        accuracy = sum(1 for o in bucket if o.correct) / len(bucket)
        ece += (len(bucket) / n) * abs(mean_confidence - accuracy)

    acted = [o for o in outcomes if o.answer.confidence >= auto_threshold]
    selective = (sum(1 for o in acted if o.correct) / len(acted)) if acted else None
    return CalibrationReport(
        n=n, brier=brier, ece=ece, nll=nll,
        selective_accuracy=selective, coverage=len(acted) / n,
        false_auto_actions=sum(1 for o in acted if not o.correct),
        auto_threshold=auto_threshold, bundle_id=bundle_id,
        cohort_id=cohort_id, evaluation_split=evaluation_split)
