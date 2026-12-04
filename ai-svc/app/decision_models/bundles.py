"""J6 — `DOC 18 §18`: what GEPA may optimise in the decision layer, and what it may not.

    `05_Cognitive_Optimization_DSPy_GEPA.md` pasa a optimizar no sólo prompts
    generativos, sino también `DecisionPolicyBundle`.

F12 built the lab: `Bundle` with identity and lineage, `dominates`/`pareto_front`,
the eight blocking regressions, `Experiment` and its verdict. J6 does **not** build a
second one. It adds the three things `§18` needs that F12's lab does not have:

  * the **nine components** of a decision bundle, which are not prompts;
  * a **different objective vector** — seven, three of which F12 has no name for;
  * a **calibration gate**, which `DOC 18 §13` J6 requires and `optimization.verdict`
    does not check, because `DOC 05` never had a confidence to calibrate.

THE OBJECTIVE VECTOR, AND A SIGN ERROR THE DOCUMENT WOULD HAVE CAUSED

`§18` writes `calibration ↑`. Every calibration metric `§10` lists — Brier, ECE, NLL
— is **better when lower**. An optimiser that read the arrow literally and fed it ECE
would promote the *worst*-calibrated bundle while reporting an improvement, which is
the most expensive kind of wrong: it looks like progress and it raises the share of
the workflow that runs without a person. So `ece` sits on the **minimise** side here,
and the document's arrow is read as *better calibration*, not as *a larger number*.

`coverage` is the other trap. In `DOC 05 §6` it is `research_coverage` — how much of
a mission's question set was answered. In `§18` it is `coverage @ threshold` from
`§10` — what share of decisions clear the auto threshold. Same word, two meanings,
and they are optimised in opposite contexts. The two vectors are therefore kept
apart and `optimization.dominates` takes the vector as a parameter.

Every one of the seven maps onto something that already exists:
`CalibrationReport.ece`, `.coverage`, `.false_auto_actions`, the shadow's
`latency_ms`, the escalation band `DecisionPolicy.decide_action` returns, and the
benchmark's task success. None of them is invented, which is what lets this ship
before any of them has a value.

WHAT GEPA MAY NEVER TOUCH, AND THE ONE `§18` GETS WRONG

`§18`'s own limit is *GEPA no puede cambiar permisos, Evidence Ledger rules ni hard
invariants*, and `MUTABILITY` maps each of the nine onto `DOC 05 §3`'s three tiers.
Two of them are worth reading before anything else:

  * **the state projector.** `§18` lists it as a candidate-bundle component, and
    `§19` makes it the privacy boundary — *el state projector elimina secrets, raw
    credentials, PII*. An optimiser free to rewrite it is an optimiser free to widen
    what leaves the machine, and it would do so for a real reason: more state usually
    means better answers. The resolution is not to forbid it outright but to allow
    the only safe direction — `narrows_only`. A candidate may drop a feature; it may
    never add one.
  * **thresholds.** `§18` lists them too, and J2's `promotion` module exists because
    a threshold is the number that decides how much runs without a person. Both are
    right: GEPA may **propose** a threshold, and only `promotion.promote` may **set**
    one. Optimisable as a proposal, never automatic as a change.
"""
from __future__ import annotations

import hashlib
import json
import math
import time
from dataclasses import dataclass, field
from typing import Mapping, Optional

from .calibration import CalibrationReport
from .schemas import DecisionError

#: `DOC 18 §18`'s candidate bundle, verbatim and in its order.
COMPONENTS: tuple[str, ...] = (
    "policy_version", "state_projector", "question_wording",
    "question_decomposition", "choice_labels", "score_rubric", "thresholds",
    "batching_strategy", "fallback",
)

#: Which of `DOC 05 §3`'s three tiers each component is in, and why. `DOC 05`'s own
#: vocabulary rather than a new one, so `optimization.tier` and this table answer the
#: same question about different things.
MUTABILITY: dict[str, str] = {
    "policy_version": "engineering_only",
    "state_projector": "optimizable",
    "question_wording": "optimizable",
    "question_decomposition": "optimizable",
    "choice_labels": "optimizable",
    "score_rubric": "optimizable",
    "thresholds": "never_automatic",
    "batching_strategy": "optimizable",
    "fallback": "engineering_only",
}

#: Why each non-optimisable component is where it is. Data, so a future phase moving
#: one has to delete a reason rather than edit a tuple.
IMMUTABLE_BECAUSE: dict[str, str] = {
    "policy_version": "`DOC 18 §24` criterion 12 wants policy rollback in one "
                      "change, which needs the version to be an identity somebody "
                      "sets rather than an output an optimiser drifts",
    "thresholds": "`§18` lists it as optimisable and J2's promotion gate exists "
                  "because a threshold decides how much of a workflow runs without "
                  "a person. Both hold: GEPA may PROPOSE one, and only "
                  "`promotion.promote` may set one — on labelled evidence, per "
                  "slice, with a person's name on it",
    "fallback": "`DOC 18 §20`'s chain is what happens when the provider is down. "
                "Optimising it against a benchmark where the provider is up would "
                "tune the one path whose whole purpose is that it is never "
                "exercised in the measurement",
}

#: `DOC 18 §18`'s Pareto objectives. **`calibration ↑` is `ece ↓`** — see the module
#: docstring; the arrow in the document points at *better*, and every metric `§10`
#: names is better when smaller.
MAXIMIZE: tuple[str, ...] = ("task_success", "coverage")
MINIMIZE: tuple[str, ...] = ("ece", "latency", "cost", "system2_calls",
                             "false_auto_action")
_OBJECTIVES = frozenset(MAXIMIZE) | frozenset(MINIMIZE)
_CALIBRATION_OBJECTIVES = frozenset({"ece", "coverage", "false_auto_action"})
_AGGREGATE_OBJECTIVES = _OBJECTIVES - _CALIBRATION_OBJECTIVES

#: Where each objective's value comes from. Named so that a vector with a metric
#: nobody can produce is caught at the boundary rather than at analysis time.
OBJECTIVE_SOURCE: dict[str, str] = {
    "task_success": "the benchmark's end-to-end result (`DOC 18 §10`)",
    "coverage": "CalibrationReport.coverage — coverage@threshold, NOT `DOC 05 §6`'s "
                "`research_coverage`, which is a different measurement with the "
                "same name",
    "ece": "CalibrationReport.ece",
    "latency": "DecisionAnswer.latency_ms, aggregated",
    "cost": "`DOC 18 §21`: cost per COMPLETED TASK, never per decision call",
    "system2_calls": "how many decisions `DecisionPolicy.decide_action` sent to "
                     "`verify` or `fallback`",
    "false_auto_action": "CalibrationReport.false_auto_actions",
}


def _digest(text: str, *, chars: int = 12) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:chars]


def may_optimise(component: str) -> bool:
    """Whether GEPA may propose a change to this component at all."""
    if component not in MUTABILITY:
        raise DecisionError(
            f"{component!r} is not one of `DOC 18 §18`'s nine bundle components "
            f"{list(COMPONENTS)}. An unlisted component would fall through to "
            "optimisable, which is the one default this table exists to prevent.")
    return MUTABILITY[component] == "optimizable"


def narrows_only(current: Mapping[str, tuple[str, ...]],
                 proposed: Mapping[str, tuple[str, ...]]) -> tuple[str, ...]:
    """Which policies a candidate projector would **widen**. Empty is the safe answer.

    `DOC 18 §18` invites GEPA to optimise the state projector and `§19` makes the
    projector the privacy boundary. The direction is the whole resolution: dropping
    a feature is a legitimate optimisation — less state is cheaper, faster and
    lower-risk — and adding one sends something to an external provider that a
    policy did not declare. An optimiser has every incentive to add, because more
    state usually scores better.

    Returns the offending decision ids so a refusal can name them, which `DOC 05 §7`
    prefers to a bare `reward = 0`.
    """
    widened: list[str] = []
    for decision_id, features in sorted(proposed.items()):
        allowed = set(current.get(decision_id, ()))
        if set(features) - allowed:
            widened.append(decision_id)
    return tuple(widened)


def policy_bundle_now(*, bundle_id: str = ""):
    """The identity of the decision layer as it is configured right now.

    The mirror of `optimization.bundle_now`, and it returns that module's `Bundle`
    rather than a type of its own: one bundle shape, one store, one lineage, one
    `diff_bundles`. `DOC 05 §11`'s *rollback = cambiar bundle id* has to mean the
    same thing for both or there are two rollbacks.

    Digests, never content — the same rule `Bundle.__post_init__` enforces.
    """
    from ..cognition import optimization as lab
    from ..settings import settings
    from . import policies as _policies
    from .projection import NEVER_DROP, UNTRUSTED_FEATURES

    rules = sorted(_policies.POLICIES, key=lambda p: p.decision_id)
    components = {
        "policy_version": _digest(
            json.dumps({p.decision_id: p.version for p in rules}, sort_keys=True)),
        "state_projector": _digest(json.dumps(
            {p.decision_id: sorted(p.required_features) for p in rules},
            sort_keys=True)),
        "question_wording": _digest(
            json.dumps({p.decision_id: p.purpose for p in rules}, sort_keys=True)),
        "question_decomposition": _digest(
            json.dumps({p.decision_id: p.question_type for p in rules},
                       sort_keys=True)),
        "choice_labels": _digest(json.dumps(
            {p.decision_id: list(p.allowed_options) for p in rules},
            sort_keys=True)),
        # No policy is a score question yet, and the digest of an empty mapping is a
        # real value rather than a missing one: it says *no rubric exists*, which is
        # what a later bundle will be diffed against.
        "score_rubric": _digest(json.dumps(
            {p.decision_id: list(p.scale or ()) for p in rules
             if p.question_type == "score"}, sort_keys=True)),
        "thresholds": _digest(json.dumps(
            {p.decision_id: [p.auto_action_threshold, p.escalation_threshold,
                             p.minimum_confidence] for p in rules},
            sort_keys=True)),
        # `DOC 18 §15` wants batching and J1 recorded not doing it. The digest
        # records the absence, so the bundle that finally batches diffs against one.
        "batching_strategy": _digest("one_question_per_call"),
        "fallback": _digest(json.dumps(
            {p.decision_id: p.fallback for p in rules}, sort_keys=True)),
    }
    # Not a component, and it travels in `model` for the reason `bundle_now` gives:
    # a candidate evaluated against one provider version is not a candidate
    # evaluated against another, and `DOC 18 §11` refuses an alias in a benchmark.
    model = (f"jev={settings.JEV_MODEL},enabled={bool(settings.JEV_ENABLED)},"
             f"never_drop={len(NEVER_DROP)},untrusted={len(sorted(UNTRUSTED_FEATURES))}")
    return lab.Bundle(
        id=bundle_id or f"policy-{_digest(json.dumps(components, sort_keys=True), chars=8)}",
        components=components, model=model, created_by="measured",
        created_at=time.time())


@dataclass(frozen=True)
class CalibrationPair:
    """Baseline and candidate reports from the same labelled held-out cohort."""

    baseline: CalibrationReport
    candidate: CalibrationReport

    def __post_init__(self) -> None:
        if not isinstance(self.baseline, CalibrationReport) or not isinstance(
                self.candidate, CalibrationReport):
            raise DecisionError("J6 calibration evidence must contain two CalibrationReports")
        reports = (self.baseline, self.candidate)
        if any(r.n <= 0 for r in reports) or self.baseline.n != self.candidate.n:
            raise DecisionError(
                "baseline and candidate calibration reports need the same non-empty cohort")
        if (not self.baseline.bundle_id or not self.candidate.bundle_id
                or self.baseline.bundle_id == self.candidate.bundle_id):
            raise DecisionError(
                "baseline and candidate calibration reports must name distinct bundles")
        if (not self.baseline.cohort_id
                or self.baseline.cohort_id != self.candidate.cohort_id):
            raise DecisionError(
                "baseline and candidate calibration reports must name the same cohort id")
        if any(r.evaluation_split != "held_out" for r in reports):
            raise DecisionError("J6 calibration reports must come from a held-out split")
        for report in reports:
            if (not math.isfinite(report.ece) or not 0.0 <= report.ece <= 1.0
                    or not math.isfinite(report.coverage)
                    or not 0.0 <= report.coverage <= 1.0
                    or not isinstance(report.false_auto_actions, int)
                    or not 0 <= report.false_auto_actions <= report.n):
                raise DecisionError("calibration report contains invalid objective values")

    @property
    def deltas(self) -> dict[str, float]:
        """The J6 calibration objectives, always derived from the two reports."""
        return {
            "ece": self.candidate.ece - self.baseline.ece,
            "coverage": self.candidate.coverage - self.baseline.coverage,
            "false_auto_action": float(
                self.candidate.false_auto_actions - self.baseline.false_auto_actions),
        }


@dataclass(frozen=True)
class BundleTrial:
    """One candidate decision bundle measured against a baseline (`DOC 18 §18`).

    Deliberately **not** `optimization.Experiment`: that type refuses a component
    that is not one of `DOC 05 §2`'s nine LM modules, and widening it would let a
    prompt experiment and a policy experiment be compared on a vector neither
    shares. Same store, same bundles, different row.
    """

    id: str
    baseline_bundle: str
    candidate_bundle: str
    #: Aggregate values on `MAXIMIZE | MINIMIZE`, as deltas against the baseline.
    metrics: dict[str, float] = field(default_factory=dict)
    #: Per-slice deltas: `{benchmark_slice: {metric: delta}}`.
    slices: dict[str, dict[str, float]] = field(default_factory=dict)
    #: Regression gate names that fired, from `optimization.REGRESSION_GATES`.
    regressions: tuple[str, ...] = ()
    #: Did the candidate's projector widen any policy's features?
    widened: tuple[str, ...] = ()
    #: Immutable dataset version or digest used by both held-out evaluations.
    held_out_cohort: str = ""
    #: Paired, provenance-tagged reports; a bare/non-paired report is not evidence.
    calibration: Optional[CalibrationPair] = None

    def __post_init__(self) -> None:
        if self.baseline_bundle == self.candidate_bundle:
            raise DecisionError(
                "the baseline and the candidate are the same bundle, so the trial "
                "measures nothing")
        if self.calibration is not None and not isinstance(
                self.calibration, CalibrationPair):
            raise DecisionError(
                "calibration must be a paired CalibrationPair, not a caller-supplied object")
        unknown = sorted(set(self.metrics) - set(MAXIMIZE) - set(MINIMIZE))
        if unknown:
            raise DecisionError(
                f"{unknown} are not on `DOC 18 §18`'s objective vector. A metric "
                "outside it is one nobody agreed to trade against the others — and "
                "`coverage` here means coverage@threshold, not `research_coverage`.")
        supplied_calibration = sorted(set(self.metrics) & _CALIBRATION_OBJECTIVES)
        if supplied_calibration:
            raise DecisionError(
                f"{supplied_calibration} must be derived from paired CalibrationReports, "
                "not supplied as caller-computed deltas")
        invalid = [name for name, value in self.metrics.items()
                   if isinstance(value, bool)
                   or not isinstance(value, (int, float))
                   or not math.isfinite(float(value))]
        if invalid:
            raise DecisionError(f"objective deltas must be finite numbers: {sorted(invalid)}")


def trial_verdict(trial: BundleTrial) -> tuple[bool, str]:
    """`DOC 18 §13` J6: *todo bundle pasa held-out + regression + **calibration***.

    Refusals, in order of how little they need to be computed:

      1. **a widened projector** — `§19`, and it is first because it is the only one
         that is a disclosure rather than a quality loss;
      2. **any regression gate** — `DOC 05 §10`, whatever the aggregate says;
      3. **no held-out evaluation** — `§13` names it and `DOC 05 §5` refuses to
         optimise and evaluate on the same conversations;
      4. **no paired, provenance-matched calibration reports, or a worse one.** This is what J6 adds to F12's
         verdict. `DOC 18 §10`: the value of this layer *depende menos de su accuracy
         global que de cuándo sabe que puede equivocarse* — a bundle that raises task
         success while getting worse-calibrated has bought throughput by automating
         decisions it should have escalated;
      5. **an incomplete objective vector or not dominant** — missing dimensions are
         not assumed to be zero.

    Returns a reason, never a bare boolean: `DOC 05 §7` again.
    """
    from ..cognition import optimization as lab

    if trial.widened:
        return False, (
            f"the candidate widens the state projector for {sorted(trial.widened)} — "
            "`DOC 18 §19` makes the projector the privacy boundary, and a candidate "
            "may narrow it and never widen it")
    if trial.regressions:
        return False, (
            f"regression gate(s) fired: {sorted(trial.regressions)} — `DOC 05 §10` "
            "blocks whatever the mean says")

    if not trial.slices:
        return False, "no per-slice held-out evaluation; the no-worse-slice check is unmeasured"
    for slice_name, values in trial.slices.items():
        if not values:
            return False, f"{slice_name} has no per-slice objective deltas"
        unknown = sorted(set(values) - _OBJECTIVES)
        invalid = [name for name, value in values.items()
                   if isinstance(value, bool)
                   or not isinstance(value, (int, float))
                   or not math.isfinite(float(value))]
        if unknown or invalid:
            return False, (f"{slice_name} has invalid per-slice metrics; "
                           f"unknown={unknown}, invalid={sorted(invalid)}")

    worse = [f"{s}.{m} {v:+.3f}"
             for s, values in sorted(trial.slices.items())
             for m, v in sorted(values.items())
             if (m in MAXIMIZE and v < 0) or (m in MINIMIZE and v > 0)]
    if worse:
        return False, ("a slice got worse: " + ", ".join(worse[:4]) +
                       " — an average improvement cannot hide it")

    if (not isinstance(trial.held_out_cohort, str)
            or not trial.held_out_cohort.strip()):
        return False, (
            "no held-out cohort id. `DOC 18 §13` J6 names held-out evaluation and `DOC 05 §5` "
            "refuses to optimise and evaluate on the same conversations")
    if trial.calibration is None:
        return False, (
            "no paired calibration reports. `DOC 18 §13` J6 requires them, and it is the "
            "gate F12's verdict does not have — `DOC 05` never had a confidence to "
            "calibrate")
    pair = trial.calibration
    if pair.baseline.bundle_id != trial.baseline_bundle:
        return False, "baseline calibration report belongs to a different bundle"
    if pair.candidate.bundle_id != trial.candidate_bundle:
        return False, "candidate calibration report belongs to a different bundle"
    if pair.baseline.cohort_id != trial.held_out_cohort:
        return False, "calibration reports do not match the trial's held-out cohort"
    missing = sorted(_AGGREGATE_OBJECTIVES - set(trial.metrics))
    if missing:
        return False, f"held-out evaluation is missing objective deltas: {missing}"
    objective_deltas = dict(trial.metrics)
    objective_deltas.update(pair.deltas)
    if set(objective_deltas) != _OBJECTIVES:
        return False, "held-out evaluation does not contain the complete seven-objective vector"
    invalid = [name for name, value in objective_deltas.items()
               if not math.isfinite(float(value))]
    if invalid:
        return False, f"held-out evaluation has non-finite objective deltas: {sorted(invalid)}"
    if not lab.dominates(objective_deltas,
                         {name: 0.0 for name in set(MAXIMIZE) | set(MINIMIZE)},
                         maximize=MAXIMIZE, minimize=MINIMIZE):
        return False, (
            "the candidate does not dominate the baseline on `DOC 18 §18`'s vector "
            "— a bundle that trades calibration for latency is not an improvement")
    return True, ("projector not widened, no regression, no worse slice, held-out "
                  "evaluated, calibrated, and dominant")
