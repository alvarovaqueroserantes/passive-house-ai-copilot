"""The arithmetic the v2 promotion gate stands on, checked against values that can fail.

`app/decision_models/bounds.py` computes exact binomial bounds, Learn-then-Test's
fixed-sequence walk, a keyed calibration/test split and an exact McNemar test, all in
plain Python. Two kinds of check follow, and they fail differently:

  * **pinned values** — the numbers the 2026-09-29 review quoted (0/65 -> 4.50 %,
    0/30 -> 9.50 %, 299 for 1 %) and the one it rounded the wrong way (149, not 148, for
    2 %). A bound that drifts by a rounding convention moves one of these.
  * **an independent oracle** — scipy, which the module deliberately does *not* import.
    A bound checked against the library that computes it is checked against itself.
"""
from __future__ import annotations

import math
import random
from dataclasses import replace

import pytest

from app.decision_models import DecisionError, policy
from app.decision_models import bounds as B
from app.decision_models.calibration import Outcome
from app.decision_models.schemas import DecisionAnswer

DECISION = "turn.route"
PINNED = "jev-1.13.0"


def _outcome(confidence: float, correct: bool, outcome_id: str = "") -> Outcome:
    return Outcome(
        answer=DecisionAnswer(
            decision_id=DECISION, value="explanation", confidence=confidence,
            model="jev", model_version=PINNED,
            policy_version=policy(DECISION).version),
        correct=correct, outcome_id=outcome_id)


def _many(n: int, confidence: float, correct: bool = True, *, start: int = 0):
    return [_outcome(confidence, correct, f"o{start + i:05d}") for i in range(n)]


# ── the review's numbers, exactly ────────────────────────────────────────────


def test_zero_errors_bound_the_rate_where_the_review_said():
    assert B.error_upper_bound(0, 65) == pytest.approx(0.0450423, abs=1e-6)
    assert B.error_upper_bound(0, 30) == pytest.approx(0.0950339, abs=1e-6)
    assert B.accuracy_lower_bound(65, 65) == pytest.approx(0.9549577, abs=1e-6)
    # the closed form, stated independently of the implementation's own expression
    for n in (1, 7, 65, 119, 1000):
        assert B.error_upper_bound(0, n) == pytest.approx(1 - 0.05 ** (1 / n), rel=1e-12)


def test_n_needed_is_149_for_2_percent_and_299_for_1_percent():
    """The review wrote "about 148". The formula it gave says 149, and so does the bound.

    `ln(0.05) / ln(0.98)` is 148.28; 148 all-correct answers bound the error at
    2.0038 %, which is above 2 %. Rounding down would certify what was not seen.
    """
    assert B.n_needed_for_zero_error_bound(0.02, 0.95) == 149
    assert B.n_needed_for_zero_error_bound(0.01, 0.95) == 299
    assert B.n_needed_for_zero_error_bound(0.05, 0.95) == 59
    assert B.error_upper_bound(0, 148) > 0.02 >= B.error_upper_bound(0, 149)
    assert B.error_upper_bound(0, 298) > 0.01 >= B.error_upper_bound(0, 299)
    for limit in (0.001, 0.02, 0.037, 0.1, 0.25):
        n = B.n_needed_for_zero_error_bound(limit)
        assert n == math.ceil(math.log(0.05) / math.log(1 - limit)), limit
        assert B.error_upper_bound(0, n) <= limit < B.error_upper_bound(0, n - 1)


@pytest.mark.parametrize("bad", [0, 0.0, 1.0, -0.2, 1.5, True, None])
def test_an_impossible_or_vacuous_limit_has_no_sample_size(bad):
    with pytest.raises(DecisionError):
        B.n_needed_for_zero_error_bound(bad)


def test_nothing_observed_bounds_nothing():
    """The `calibration.report` refusal, in bound form: empty is unmeasured, not perfect."""
    assert B.error_upper_bound(0, 0) == 1.0
    assert B.accuracy_lower_bound(0, 0) == 0.0
    assert B.error_upper_bound(5, 5) == 1.0
    with pytest.raises(DecisionError):
        B.error_upper_bound(6, 5)
    with pytest.raises(DecisionError):
        B.error_upper_bound(-1, 5)


# ── against an oracle the module does not import ─────────────────────────────


def test_bounds_match_scipy_clopper_pearson():
    stats = pytest.importorskip("scipy.stats")
    for errors, n in [(1, 10), (3, 65), (7, 119), (0, 2), (12, 40), (49, 50),
                      (2, 300), (30, 1000)]:
        for confidence in (0.90, 0.95, 0.99):
            oracle = stats.beta.ppf(confidence, errors + 1, n - errors)
            assert B.error_upper_bound(errors, n, confidence) == pytest.approx(
                oracle, abs=1e-9), (errors, n, confidence)
            correct = n - errors
            assert B.accuracy_lower_bound(correct, n, confidence) == pytest.approx(
                1 - oracle, abs=1e-9)


def test_binomial_cdf_matches_scipy():
    stats = pytest.importorskip("scipy.stats")
    for k, n, p in [(0, 10, 0.1), (3, 65, 0.02), (10, 270, 0.05), (60, 119, 0.5),
                    (0, 1000, 0.003), (499, 1000, 0.5), (5, 5, 0.3)]:
        assert B.binomial_cdf(k, n, p) == pytest.approx(
            stats.binom.cdf(k, n, p), rel=1e-10, abs=1e-15), (k, n, p)
    assert B.binomial_cdf(-1, 10, 0.5) == 0.0
    assert B.binomial_cdf(0, 0, 0.5) == 1.0, "an empty band: p = 1, not certified"


# ── McNemar on discordant pairs ──────────────────────────────────────────────


def test_mcnemar_exact_on_small_cases_worked_by_hand():
    # b=1, c=6: P(X<=1 | n=7) = (1 + 7) / 128, doubled = 16/128.
    assert B.mcnemar_exact(1, 6) == pytest.approx(0.125, abs=1e-15)
    assert B.mcnemar_exact(6, 1) == B.mcnemar_exact(1, 6), "two-sided is symmetric"
    assert B.mcnemar_exact(0, 5) == pytest.approx(2 / 32, abs=1e-15)
    assert B.mcnemar_exact(2, 5) == pytest.approx(58 / 128, abs=1e-15)
    assert B.mcnemar_exact(0, 0) == 1.0, "no discordant pair is no evidence"
    assert B.mcnemar_exact(4, 4) == 1.0


def test_a_three_question_difference_can_never_be_significant():
    """94.1 % against 91.6 % on 119 is 112 against 109. The best case is b=3, c=0."""
    best = min(B.mcnemar_exact(3 + c, c) for c in range(0, 50))
    assert best == pytest.approx(0.25, abs=1e-15)


def test_mcnemar_matches_scipy_binomtest():
    stats = pytest.importorskip("scipy.stats")
    for b, c in [(1, 6), (3, 0), (10, 25), (40, 60), (0, 12), (7, 7)]:
        assert B.mcnemar_exact(b, c) == pytest.approx(
            stats.binomtest(b, b + c, 0.5).pvalue, abs=1e-12), (b, c)


def test_mcnemar_refuses_what_is_not_a_count():
    for bad in ((-1, 3), (1.5, 2), (True, 2)):
        with pytest.raises(DecisionError):
            B.mcnemar_exact(*bad)


# ── Learn-then-Test on the calibration half ──────────────────────────────────


def test_ltt_returns_none_when_the_calibration_half_is_too_small():
    """60 answers, every one right: certifying 2 % needs 149, so the first step fails."""
    calibration = _many(60, 0.97)
    assert B.select_threshold(calibration, max_error_rate=0.02, delta=0.05) is None
    path = B.ltt_path(calibration, max_error_rate=0.02, delta=0.05)
    assert len(path) == 1, "the walk stops at its first failure"
    assert path[0].threshold == 0.95 and path[0].n_accepted == 60
    assert path[0].p_value == pytest.approx(0.98 ** 60, rel=1e-12)
    assert not path[0].rejected


def test_ltt_selects_the_loosest_threshold_the_walk_certified():
    calibration = (_many(200, 0.97) + _many(50, 0.82, start=200)
                   + _many(10, 0.62, start=250) + _many(10, 0.62, False, start=260))
    path = B.ltt_path(calibration, max_error_rate=0.05, delta=0.05)
    assert [s.threshold for s in path] == [0.95, 0.90, 0.85, 0.80, 0.75, 0.70,
                                          0.65, 0.60]
    assert all(s.rejected for s in path[:-1]) and not path[-1].rejected
    assert path[-1].n_accepted == 270 and path[-1].errors == 10
    assert B.select_threshold(calibration, max_error_rate=0.05, delta=0.05) == 0.65


def test_ltt_is_the_clopper_pearson_bound_read_the_other_way():
    """`p <= delta` exactly when the (1 - delta) upper bound is within the limit."""
    rng = random.Random(20260930)
    for _ in range(300):
        n = rng.randint(1, 400)
        errors = rng.randint(0, n // 5)
        alpha = rng.uniform(0.005, 0.3)
        delta = rng.choice((0.01, 0.05, 0.1))
        p_value = B.binomial_cdf(errors, n, alpha)
        bound = B.error_upper_bound(errors, n, 1 - delta)
        if abs(bound - alpha) < 1e-9:
            continue  # a knife edge; float order is not the property under test
        assert (p_value <= delta) == (bound <= alpha), (errors, n, alpha, delta)


def test_ltt_is_monotone_in_the_limit_and_in_delta():
    """A looser limit or a larger delta can only certify as loose a threshold, or looser."""
    rng = random.Random(7)
    calibration = []
    for i in range(400):
        confidence = rng.uniform(0.45, 1.0)
        correct = rng.random() < (0.55 + 0.45 * confidence)
        calibration.append(_outcome(confidence, correct, f"m{i:04d}"))

    def rank(threshold):
        return math.inf if threshold is None else threshold

    previous = math.inf
    for limit in (0.01, 0.02, 0.03, 0.05, 0.08, 0.12, 0.2, 0.3):
        chosen = rank(B.select_threshold(calibration, max_error_rate=limit, delta=0.05))
        assert chosen <= previous, (limit, chosen, previous)
        previous = chosen
    previous = math.inf
    for delta in (0.001, 0.01, 0.05, 0.1, 0.2):
        chosen = rank(B.select_threshold(calibration, max_error_rate=0.08, delta=delta))
        assert chosen <= previous, (delta, chosen, previous)
        previous = chosen
    # and the walk only ever passes a prefix of the grid
    path = B.ltt_path(calibration, max_error_rate=0.08, delta=0.05)
    rejected = [s.rejected for s in path]
    assert rejected == sorted(rejected, reverse=True)


def test_an_empty_first_band_ends_the_walk_even_if_a_looser_one_would_pass():
    """Fixed sequence's price, pinned so nobody 'fixes' it by skipping empty bands."""
    calibration = _many(400, 0.80)
    path = B.ltt_path(calibration, max_error_rate=0.05, delta=0.05)
    assert len(path) == 1 and path[0].n_accepted == 0 and path[0].p_value == 1.0
    assert B.select_threshold(calibration, max_error_rate=0.05) is None
    started_lower = B.select_threshold(calibration, max_error_rate=0.05,
                                       grid=(0.80, 0.75))
    assert started_lower == 0.75


def test_the_grid_order_is_the_procedure_not_the_callers():
    calibration = _many(200, 0.97)
    shuffled = (0.5, 0.95, 0.7, 0.9)
    assert ([s.threshold for s in B.ltt_path(calibration, max_error_rate=0.05,
                                             grid=shuffled)]
            == [0.95, 0.9, 0.7, 0.5])
    with pytest.raises(DecisionError):
        B.ltt_path(calibration, max_error_rate=0.05, grid=())
    with pytest.raises(DecisionError):
        B.ltt_path(calibration, max_error_rate=0.05, grid=(1.01,))


def test_ltt_refuses_a_mixed_cohort_and_an_unstated_limit():
    calibration = _many(50, 0.97)
    other = replace(calibration[0], answer=replace(calibration[0].answer,
                                                   model_version="jev-1.12.0"))
    with pytest.raises(DecisionError, match="cohorts"):
        B.select_threshold(calibration + [other], max_error_rate=0.05)
    for bad in (0.0, 1.0, None):
        with pytest.raises(DecisionError):
            B.select_threshold(calibration, max_error_rate=bad)
    with pytest.raises(TypeError):
        B.select_threshold(calibration)  # max_error_rate has no default


# ── the split ────────────────────────────────────────────────────────────────


def test_the_split_is_deterministic_disjoint_complete_and_order_free():
    outcomes = [_outcome(0.9, True, f"ds_{i:05x}") for i in range(600)]
    calibration, test = B.split_outcomes(outcomes)
    ids_c = {o.outcome_id for o in calibration}
    ids_t = {o.outcome_id for o in test}
    assert ids_c.isdisjoint(ids_t)
    assert ids_c | ids_t == {o.outcome_id for o in outcomes}
    assert 0.43 < len(test) / len(outcomes) < 0.57, len(test)
    # The property the store-path gate relies on to tell a drawn selection from a
    # chosen one: a calibration half is an upper tail of the keyed order.
    assert (min(B.split_position(i) for i in ids_c)
            >= max(B.split_position(i) for i in ids_t))
    shuffled = outcomes[:]
    random.Random(3).shuffle(shuffled)
    again_c, again_t = B.split_outcomes(shuffled)
    assert {o.outcome_id for o in again_t} == ids_t, "a side depends on identity only"
    # Pinned: the split is sha256-keyed with no seed, so these sides are forever. A
    # change to the hash domain re-draws every side and must fail here, loudly —
    # re-drawing the split is exactly what the absence of a seed exists to prevent.
    sides = {o.outcome_id: ("test" if o.outcome_id in ids_t else "calibration")
             for o in outcomes[:8]}
    assert sides == {
        "ds_00000": "test", "ds_00001": "calibration", "ds_00002": "calibration",
        "ds_00003": "test", "ds_00004": "calibration", "ds_00005": "calibration",
        "ds_00006": "calibration", "ds_00007": "test"}


def test_the_split_fraction_is_respected():
    outcomes = [_outcome(0.9, True, f"id-{i}") for i in range(2000)]
    _, test = B.split_outcomes(outcomes, test_fraction=0.3)
    assert 0.26 < len(test) / 2000 < 0.34
    for bad in (0.0, 1.0, -0.5, True):
        with pytest.raises(DecisionError):
            B.split_outcomes(outcomes, test_fraction=bad)


def test_the_split_refuses_an_outcome_with_no_identity_or_a_repeated_one():
    with pytest.raises(DecisionError, match="no outcome_id"):
        B.split_outcomes([_outcome(0.9, True, "a"), _outcome(0.9, True, "")])
    with pytest.raises(DecisionError, match="repeat"):
        B.split_outcomes([_outcome(0.9, True, "a"), _outcome(0.9, False, "a")])


def test_a_selection_set_is_a_set_of_ids_and_a_string_is_not_one():
    assert B.is_selection_set(frozenset())
    assert B.is_selection_set(frozenset({"ds_1", "ds_2"})) and B.is_selection_set({"x"})
    for bad in (None, "ds_1", ["ds_1"], ("ds_1",), frozenset({""}), frozenset({3})):
        assert not B.is_selection_set(bad), bad
