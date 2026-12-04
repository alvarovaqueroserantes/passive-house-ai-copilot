"""What a finite labelled sample can promise, and the order a threshold is chosen in.

J2's first promotion verdict for `turn.route` read **selective accuracy 1.0** over the
answers at or above 0.70, with no wrong one among them. An external review (2026-09-29)
was right to call that a number the sample cannot carry. *No errors in 65* is an
observation. What it **certifies** is weaker: the exact one-sided 95 % bound on the error
rate is `1 - 0.05^(1/65)`, about 4.5 %, and at `promotion.MIN_LABELLED`'s 30 it is about
9.5 %. A gate that reads "0 errors" as "100 %" promotes on the most flattering reading of
the smallest sample it accepts — the same shape `calibration.report` refuses when it
returns `None` rather than 1.0 over an empty set.

This module is the arithmetic that makes the gate say the weaker, true thing.

THE REVIEW'S FOUR CRITICISMS, AND WHAT ANSWERS EACH

  * **"0 errors is reported as 100 %."** `error_upper_bound` and `accuracy_lower_bound`
    are exact (Clopper–Pearson) one-sided bounds, and `n_needed_for_zero_error_bound`
    turns a caller's limit into the sample it costs: at 95 %, a 2 % limit needs **149**
    accepted answers with no error and a 1 % limit needs **299**. The review wrote
    "about 148" for the first; 148 answers bound the rate at 2.004 %, which is above 2 %,
    and a gate that rounds the other way is a gate that certifies what it did not see.
  * **"The threshold was chosen on the cohort that reports it."** `split_outcomes` makes
    a calibration half and a test half that cannot be re-rolled, and `select_threshold`
    chooses on the first by Learn-then-Test, so `promotion.evaluate_promotion` can judge
    on the second.
  * **"94.1 % against 91.6 % was never tested."** `mcnemar_exact`. On the same questions
    only the *discordant* pairs carry information, and three questions' difference can
    never be significant: even if all three are one-sided, the exact two-sided p is 0.25.
  * **"Per-lane coverage is not reported."** Not arithmetic; the report scripts print it,
    because `DOC 18 §12`'s *no promover por una media global* is a statement about slices
    and a coverage figure that averages five routes hides the one that is empty.

WHY EXACT, AND WHY NOT SCIPY

scipy is a dependency (the optimiser uses it) and `scipy.stats.beta.ppf` computes the same
bound. It is not imported here, for two measured reasons. On 2026-09-30 `scipy.stats` took
~2.1 s to import warm and ~15 s cold, against ~0.18 s for this whole package — and this
package is imported by the post-persist recorder. And a bound computed by the library its
test also uses is a bound checked against itself. So the arithmetic is the binomial CDF,
summed in log space and inverted by bisection, and `tests/test_promotion_bounds.py` checks
it against scipy, which is then an independent oracle rather than the implementation.

WHAT EVERY BOUND HERE ASSUMES, STATED BECAUSE IT IS THE WEAK POINT

The binomial model treats each labelled answer as an independent draw from the traffic the
threshold will face. A curated cohort is not that. The 119-question bootstrap set for
`turn.route` is balanced 24 per route by design, and the provider is shown only the
projected state (`DOC 18 §14`), of which those 119 questions produce **33** distinct ones
(measured 2026-09-30) — the largest shared by 23 questions, which the provider therefore
answers from one identical input. The bound is exact for the distribution the sample was
drawn from and silent about any other, which is why a bootstrap verdict stays provisional
until production shadow traffic re-measures it.
"""
from __future__ import annotations

import hashlib
import math
from collections.abc import Set
from dataclasses import dataclass
from typing import Iterable, Optional, Sequence

from .calibration import Outcome
from .schemas import DecisionError

#: The confidence every bound in the promotion gate is stated at. **One-sided**, because
#: the gate asks one question — could the error rate be *above* the caller's limit — and a
#: two-sided interval would spend half its error budget on the side nobody refuses on.
#: A constant rather than an argument: the caller's numbers are the limit and the floor,
#: and a confidence level that moves per call is a second knob to turn until it passes.
BOUND_CONFIDENCE = 0.95

#: Learn-then-Test's fixed sequence, strictest first. Fixed here, before any label, because
#: the order *is* the procedure: fixed-sequence testing pays for its lack of a multiplicity
#: correction by committing to the order in advance. Steps of 0.05 rather than 0.01 on
#: purpose — the walk stops at its first failure, and a fine grid gives a noisy band more
#: chances to end it. It begins at 0.95, not 0.99: a first step no answer reaches has
#: p = 1 and ends the walk before it starts, and a grid is chosen once, not per look.
DEFAULT_GRID: tuple[float, ...] = (
    0.95, 0.90, 0.85, 0.80, 0.75, 0.70, 0.65, 0.60, 0.55, 0.50)

#: Domain separation for the split hash. A constant and not a parameter: a split with a
#: seed is a split that can be re-drawn until the test half looks kind.
_SPLIT_DOMAIN = b"arx/decision_models/split/v1:"


# ── the binomial, exactly ────────────────────────────────────────────────────


def binomial_cdf(k: int, n: int, p: float) -> float:
    """`P(X <= k)` for `X ~ Binomial(n, p)`, accurate enough to invert.

    Summed in log space with the largest term factored out, because the individual
    terms of a large `n` underflow long before their sum does. Exact edges are returned
    as exact values rather than computed — `k == n` is certain, `k < 0` impossible —
    and `k > n` is refused, being no count of this sample.
    """
    if (isinstance(p, bool) or not isinstance(p, (int, float))
            or math.isnan(p) or not 0.0 <= p <= 1.0):
        raise DecisionError(f"{p!r} is not a probability")
    if isinstance(k, int) and not isinstance(k, bool) and k < 0:
        return 0.0
    _check_count(k, n)
    if k == n:
        return 1.0
    if p == 0.0:
        return 1.0
    if p == 1.0:
        return 0.0
    log_p, log_q = math.log(p), math.log1p(-p)
    log_n = math.lgamma(n + 1)
    terms = [log_n - math.lgamma(i + 1) - math.lgamma(n - i + 1)
             + i * log_p + (n - i) * log_q for i in range(k + 1)]
    peak = max(terms)
    return min(1.0, math.exp(peak) * math.fsum(math.exp(t - peak) for t in terms))


def error_upper_bound(errors: int, n: int,
                      confidence: float = BOUND_CONFIDENCE) -> float:
    """The exact one-sided Clopper–Pearson upper bound on an error rate.

    The largest rate `p` still consistent with seeing at most `errors` wrong answers in
    `n`: the root of `P(Bin(n, p) <= errors) = 1 - confidence`. With no error it has the
    closed form `1 - (1 - confidence)^(1/n)` — 4.50 % for 65 answers, 9.50 % for 30 —
    and that closed form is used rather than approximated.

    Nothing observed bounds nothing, so `n == 0` returns 1.0. That is the same refusal
    `calibration.report` makes with `None`: an empty measurement is unmeasured, never
    perfect. The bisection returns its **upper** end, so float rounding can only make
    the bound more conservative.
    """
    _check_count(errors, n)
    _check_confidence(confidence)
    if n == 0 or errors >= n:
        return 1.0
    alpha = 1.0 - confidence
    if errors == 0:
        # -expm1(log(a)/n) is 1 - a^(1/n) without the cancellation at large n.
        return -math.expm1(math.log(alpha) / n)
    lo, hi = errors / n, 1.0
    for _ in range(200):
        mid = (lo + hi) / 2.0
        if binomial_cdf(errors, n, mid) > alpha:
            lo = mid
        else:
            hi = mid
        if hi - lo <= 1e-15:
            break
    return hi


def accuracy_lower_bound(correct: int, n: int,
                         confidence: float = BOUND_CONFIDENCE) -> float:
    """The exact one-sided lower bound on an accuracy: one minus the error's upper bound.

    This is the figure a promotion reports in place of an observed 1.0. For 65 of 65 it
    is 95.5 %, and the verdict prints both, so a reader sees what was seen and what it
    promises side by side rather than having to know the difference.
    """
    _check_count(correct, n)
    if n == 0:
        return 0.0
    return 1.0 - error_upper_bound(n - correct, n, confidence)


def n_needed_for_zero_error_bound(max_error: float,
                                  confidence: float = BOUND_CONFIDENCE) -> int:
    """How many accepted answers, **all correct**, it takes to bound the error at `max_error`.

    `ceil(ln(1 - confidence) / ln(1 - max_error))`, then settled against
    `error_upper_bound` itself so the count and the gate can never disagree by a float:
    149 for 2 % at 95 %, 299 for 1 %, 59 for 5 %. It is the cheapest case — one error
    raises it — which is why a refusal quotes it as a floor on the work left, not an
    estimate of it.
    """
    _check_confidence(confidence)
    if (isinstance(max_error, bool) or not isinstance(max_error, (int, float))
            or not 0.0 < max_error < 1.0):
        raise DecisionError(
            f"{max_error!r} is not an error limit a sample can meet: 0 is a promise no "
            "finite sample bounds, and 1 limits nothing")
    n = max(1, math.ceil(math.log(1.0 - confidence) / math.log1p(-max_error)))
    while n > 1 and error_upper_bound(0, n - 1, confidence) <= max_error:
        n -= 1
    while error_upper_bound(0, n, confidence) > max_error:
        n += 1
    return n


def mcnemar_exact(b: int, c: int) -> float:
    """The exact two-sided McNemar test on the discordant pairs of a paired comparison.

    Two answerers graded on the **same** questions are not two independent samples,
    and comparing their accuracies as if they were counts every question both got
    right, or both got wrong, as evidence — it is none. Only the questions where they
    differ say which is better: `b` where the first alone was right, `c` where the
    second alone was. Under "neither is better" each discordant question is a fair
    coin, so the p-value is `min(1, 2 * P(Bin(b + c, 1/2) <= min(b, c)))`, computed in
    exact integer arithmetic.

    It is the answer to *94.1 % against 91.6 %*: a difference of three questions has
    at best `b = 3, c = 0`, and `2 / 2^3` is 0.25. No split of the discordant pairs
    makes that difference significant.
    """
    for name, value in (("b", b), ("c", c)):
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise DecisionError(f"McNemar's {name} must be a count, not {value!r}")
    n = b + c
    if n == 0:
        return 1.0
    tail = sum(math.comb(n, i) for i in range(min(b, c) + 1))
    return min(1.0, (2 * tail) / (2 ** n))


# ── choosing a threshold on one half and judging it on the other ─────────────


def split_outcomes(outcomes: Sequence[Outcome], *, test_fraction: float = 0.5
                   ) -> tuple[tuple[Outcome, ...], tuple[Outcome, ...]]:
    """A deterministic, disjoint `(calibration, test)` split keyed on each outcome's id.

    The review's second criticism is that the promoted threshold was chosen on the
    cohort that then reported its accuracy. A threshold picked to fit a sample and
    graded on that sample reports its own fit; the only cure is a half it never saw.

    **Keyed, not seeded.** Each outcome's side is `sha256(domain + outcome_id)`, so an
    outcome is on the same side in every run, on every machine, in any input order —
    and there is no seed to try again with. That is the property a random split cannot
    have: re-drawing until the test half is kind would be criticism (b) with extra steps.

    Refuses an outcome with no `outcome_id` (it has no side) and a repeated id (one
    answer counted twice is a sample size the evidence does not have).
    """
    if (isinstance(test_fraction, bool) or not isinstance(test_fraction, (int, float))
            or not 0.0 < test_fraction < 1.0):
        raise DecisionError("test_fraction must be strictly between 0 and 1")
    ids = [(o.outcome_id or "").strip() for o in outcomes]
    anonymous = sum(1 for i in ids if not i)
    if anonymous:
        raise DecisionError(
            f"{anonymous} outcomes carry no outcome_id. A split keyed on identity cannot "
            "place an outcome that has none; `shadow.outcomes()` sets it to the row id")
    repeated = len(ids) - len(set(ids))
    if repeated:
        raise DecisionError(
            f"{repeated} outcome ids repeat. One answer counted twice is a sample size "
            "the evidence does not have")
    calibration: list[Outcome] = []
    test: list[Outcome] = []
    for outcome, key in zip(outcomes, ids):
        (test if split_position(key) < test_fraction else calibration).append(outcome)
    return tuple(calibration), tuple(test)


def split_position(outcome_id: str) -> float:
    """Where an outcome falls in the keyed order, in `[0, 1)`: `sha256(domain + id)`.

    `split_outcomes` puts an outcome in the test half when this is below
    `test_fraction`, so a calibration half is always an **upper tail** of this order.
    `promotion.evaluate_promotion` uses exactly that to tell a drawn selection set from
    a chosen one: no id left to judge may sit above the lowest id that was excluded.
    """
    digest = hashlib.sha256(_SPLIT_DOMAIN + outcome_id.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") / float(1 << 64)


@dataclass(frozen=True)
class LTTStep:
    """One hypothesis in the fixed sequence: *the error at this threshold exceeds the limit*.

    `rejected` is True when the calibration data rejects it — when this threshold is
    certified. The walk records the step that stopped it, so a report shows **why** no
    looser threshold was reached rather than only that none was.
    """

    threshold: float
    n_accepted: int
    errors: int
    p_value: float
    rejected: bool


def ltt_path(calibration: Sequence[Outcome], *, max_error_rate: float,
             delta: float = 0.05,
             grid: Iterable[float] = DEFAULT_GRID) -> tuple[LTTStep, ...]:
    """Learn-then-Test's fixed-sequence walk, every step of it, up to the first failure.

    Angelopoulos, Bates, Candès, Jordan and Lei (arXiv 2110.01052) turn choosing a
    threshold into multiple testing. Each grid threshold `t` carries the null *the error
    among answers at or above `t` exceeds `max_error_rate`*, with the exact p-value
    `P(Bin(n_t, max_error_rate) <= errors_t)` over the `n_t` calibration answers it
    accepts. Fixed-sequence testing orders the nulls strictest first, tests each at the
    **full** `delta`, and stops at the first it cannot reject; every threshold before
    the stop is certified *jointly*, family-wise error at most `delta`, with no
    Bonferroni penalty. The order is what pays for that, which is why the grid is sorted
    here rather than taken in whatever order a caller supplies.

    The p-value is the Clopper–Pearson bound read the other way: `p <= delta` exactly
    when `error_upper_bound(errors_t, n_t, 1 - delta) <= max_error_rate`. So LTT on the
    calibration half and the gate on the test half apply one test, at two different
    moments, to two samples that share nothing.

    Its cost is real and deliberate. A band no calibration answer reaches has `n_t = 0`
    and `p = 1`, and ends the walk even when a looser threshold would pass. Skipping it
    would test the next threshold conditionally on the data, which is the guarantee
    gone; a band with no evidence is not certified, and a report that says so is right.
    """
    _check_rate(max_error_rate, "max_error_rate")
    _check_rate(delta, "delta")
    ordered = sorted({float(t) for t in grid}, reverse=True)
    if not ordered or any(not 0.0 < t <= 1.0 for t in ordered):
        raise DecisionError("every grid threshold must be in (0, 1]; an empty grid or "
                            "an unreachable threshold selects nothing")
    cohorts = {(o.answer.decision_id, o.answer.model_version, o.answer.policy_version)
               for o in calibration}
    if len(cohorts) > 1:
        raise DecisionError(
            f"calibration outcomes span {len(cohorts)} decision/model/policy cohorts. A "
            "threshold certified over a mixture certifies none of its members")
    steps: list[LTTStep] = []
    for threshold in ordered:
        accepted = [o for o in calibration if o.answer.confidence >= threshold]
        errors = sum(1 for o in accepted if not o.correct)
        p_value = binomial_cdf(errors, len(accepted), max_error_rate)
        rejected = p_value <= delta
        steps.append(LTTStep(threshold=threshold, n_accepted=len(accepted),
                             errors=errors, p_value=p_value, rejected=rejected))
        if not rejected:
            break
    return tuple(steps)


def select_threshold(calibration_outcomes: Sequence[Outcome], *,
                     max_error_rate: float, delta: float = 0.05,
                     grid: Iterable[float] = DEFAULT_GRID) -> Optional[float]:
    """The loosest threshold Learn-then-Test certifies on the calibration half, or `None`.

    Loosest, because every threshold the walk passed is certified together, so the one
    that lets the most answers act is free to take — coverage is the point of a
    threshold. `None` is the common answer on a small cohort and the honest one: with
    no error at all, certifying 2 % at `delta = 0.05` needs 149 accepted calibration
    answers, and a 60-question half has at most 60.

    `max_error_rate` has no default, for `evaluate_promotion`'s reason: it is the
    caller's number to state and to defend. `delta` defaults to the 0.05 the literature
    reports, and the gate's own bound is stated at the matching 95 %.
    """
    passed = [s.threshold for s in ltt_path(
        calibration_outcomes, max_error_rate=max_error_rate, delta=delta, grid=grid)
        if s.rejected]
    return passed[-1] if passed else None


# ── validation ───────────────────────────────────────────────────────────────


def _check_count(k: int, n: int) -> None:
    for name, value in (("count", k), ("n", n)):
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise DecisionError(f"{name} must be a non-negative integer, not {value!r}")
    if k > n:
        raise DecisionError(f"{k} of {n} is not a count of a sample")


def _check_confidence(confidence: float) -> None:
    if (isinstance(confidence, bool) or not isinstance(confidence, (int, float))
            or not 0.0 < confidence < 1.0):
        raise DecisionError(f"confidence {confidence!r} must be strictly between 0 and 1")


def _check_rate(value: float, name: str) -> None:
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or not 0.0 < value < 1.0):
        raise DecisionError(f"{name} {value!r} must be strictly between 0 and 1")


def is_selection_set(value: object) -> bool:
    """Whether `value` is a stated selection set: a set of non-empty outcome ids.

    A `str` is refused even though it iterates, because `frozenset("ds_1")` is four
    characters and not one id, and a gate that silently accepted it would exclude
    nothing while recording that it had.
    """
    return (isinstance(value, Set) and not isinstance(value, (str, bytes))
            and all(isinstance(i, str) and i.strip() for i in value))


__all__ = ["BOUND_CONFIDENCE", "DEFAULT_GRID", "LTTStep", "accuracy_lower_bound",
           "binomial_cdf", "error_upper_bound", "is_selection_set", "ltt_path",
           "mcnemar_exact", "n_needed_for_zero_error_bound", "select_threshold",
           "split_outcomes", "split_position"]
