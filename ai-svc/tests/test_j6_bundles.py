"""J6 — `DOC 18 §18`: optimising the decision layer, and the two words that trap it.

WHAT THIS PHASE IS, GIVEN THAT IT CANNOT RUN

`DOC 18 §13` J6's gate is *todo bundle pasa held-out + regression + **calibration***.
Calibration needs a confidence distribution and a confidence distribution needs the
provider to have answered, so no bundle can be evaluated on this machine. J6 builds
the artefact and the gate and runs neither — the same shape as J2's promotion door,
and for the same reason: the door is what decides how much runs without a person.

THE TWO WORDS

**`calibration ↑`.** Every calibration metric `§10` lists is better when *lower*.
An optimiser that read the arrow literally and fed it ECE would promote the
worst-calibrated bundle while reporting an improvement — and that failure raises the
share of the workflow running without a person, which is the one number this layer
exists to control. `ece` is on the minimise side here and the tests below would go
red if it moved.

**`coverage`.** `DOC 05 §6` means `research_coverage`: how much of a mission's
question set was answered. `DOC 18 §18` means `coverage @ threshold` from `§10`:
what share of decisions clear the auto threshold. Same word, two measurements, both
optimised. The vectors are kept apart and `optimization.dominates` takes the vector
as a parameter rather than owning one.
"""
from __future__ import annotations

import pytest

from app.cognition import optimization as lab
from app.decision_models import bundles as B
from app.decision_models import calibration
from app.decision_models.calibration import Outcome
from app.decision_models.schemas import DecisionAnswer, DecisionError


def _answer(confidence: float) -> DecisionAnswer:
    return DecisionAnswer(
        decision_id="turn.route", value="compliance", confidence=confidence,
        model="jev", model_version="jev-1.13.0", policy_version="route-v1")


def _calibration_report(bundle: str, confidence: float, threshold: float,
                        cohort: str, split: str = "held_out"):
    outcomes = [Outcome(_answer(confidence), True),
                Outcome(_answer(confidence), False)]
    return calibration.report(
        outcomes, auto_threshold=threshold, bundle_id=bundle,
        cohort_id=cohort, evaluation_split=split)


def _calibration_pair(*, baseline_bundle="a", candidate_bundle="b",
                      baseline_cohort="holdout-v1", candidate_cohort="holdout-v1",
                      baseline_split="held_out", candidate_split="held_out",
                      candidate_confidence=0.55) -> B.CalibrationPair:
    baseline = _calibration_report(
        baseline_bundle, 0.9, 0.8, baseline_cohort, baseline_split)
    candidate = _calibration_report(
        candidate_bundle, candidate_confidence, 0.5,
        candidate_cohort, candidate_split)
    return B.CalibrationPair(baseline, candidate)


def _trial(**kw) -> B.BundleTrial:
    base = dict(id="t1", baseline_bundle="a", candidate_bundle="b",
                metrics={"task_success": 0.02, "latency": 0.0,
                         "cost": 0.0, "system2_calls": 0.0},
                slices={"S1-A.route": {"task_success": 0.0}},
                held_out_cohort="holdout-v1",
                calibration=_calibration_pair())
    base.update(kw)
    return B.BundleTrial(**base)


# ── the nine components ────────────────────────────────────────────────────


def test_the_components_are_the_documents_nine():
    assert B.COMPONENTS == (
        "policy_version", "state_projector", "question_wording",
        "question_decomposition", "choice_labels", "score_rubric", "thresholds",
        "batching_strategy", "fallback")
    assert set(B.MUTABILITY) == set(B.COMPONENTS)


def test_an_unlisted_component_is_refused_rather_than_assumed_optimisable():
    """The one default this table exists to prevent."""
    with pytest.raises(DecisionError):
        B.may_optimise("prompt_preamble")


def test_every_immutable_component_says_why():
    """A tuple of names rots; a mapping of reasons has to be argued with."""
    immutable = {c for c in B.COMPONENTS if not B.may_optimise(c)}
    assert immutable == {"policy_version", "thresholds", "fallback"}
    assert set(B.IMMUTABLE_BECAUSE) == immutable
    assert all(len(reason) > 60 for reason in B.IMMUTABLE_BECAUSE.values())


def test_thresholds_are_proposable_and_not_settable():
    """`§18` lists thresholds as optimisable and J2's promotion gate exists because
    a threshold decides how much runs without a person. Both hold — and the
    resolution is written down rather than left to whoever reads it next."""
    assert B.MUTABILITY["thresholds"] == "never_automatic"
    reason = B.IMMUTABLE_BECAUSE["thresholds"]
    assert "PROPOSE" in reason and "promotion.promote" in reason


def test_the_tiers_are_the_optimisation_labs_own_vocabulary():
    """`DOC 05 §3`'s three, not a fourth set of words for the same idea."""
    assert set(B.MUTABILITY.values()) <= {
        "optimizable", "engineering_only", "never_automatic"}


# ── the objective vector, and the sign the document gets wrong ────────────


def test_calibration_is_minimised_because_every_metric_of_it_is():
    """`§18` writes `calibration ↑`; Brier, ECE and NLL are all better when lower.

    If `ece` were on the maximise side, the trial below — where the candidate's
    calibration error FELL — would stop dominating, and an optimiser would learn to
    make the platform less able to tell when it is wrong.
    """
    assert "ece" in B.MINIMIZE and "ece" not in B.MAXIMIZE
    improved = {"task_success": 0.01, "ece": -0.05}
    assert lab.dominates(improved, {"task_success": 0.0, "ece": 0.0},
                         maximize=B.MAXIMIZE, minimize=B.MINIMIZE)
    worsened = {"task_success": 0.01, "ece": 0.05}
    assert not lab.dominates(worsened, {"task_success": 0.0, "ece": 0.0},
                             maximize=B.MAXIMIZE, minimize=B.MINIMIZE)


def test_the_two_coverages_are_not_the_same_measurement():
    """`DOC 05 §6`'s `research_coverage` and `§18`'s `coverage @ threshold`."""
    assert "coverage" in B.MAXIMIZE
    assert "research_coverage" in lab.MAXIMIZE
    assert "coverage" not in lab.MAXIMIZE and "research_coverage" not in B.MAXIMIZE
    assert "coverage@threshold" in B.OBJECTIVE_SOURCE["coverage"]
    assert "research_coverage" in B.OBJECTIVE_SOURCE["coverage"], (
        "the source note must name the collision, because the next reader will "
        "assume one word means one thing")


def test_every_objective_names_a_source_that_exists():
    """The check that keeps the vector derivable rather than aspirational.

    Three of the seven come off `CalibrationReport`, and this resolves them as
    attributes: a vector whose metrics nobody can produce is a vector that gets
    filled with zeros on the first run.
    """
    import dataclasses

    from app.decision_models.calibration import CalibrationReport

    assert set(B.OBJECTIVE_SOURCE) == set(B.MAXIMIZE) | set(B.MINIMIZE)
    fields = {f.name for f in dataclasses.fields(CalibrationReport)}
    for objective, attribute in (("coverage", "coverage"), ("ece", "ece"),
                                 ("false_auto_action", "false_auto_actions")):
        assert attribute in fields, f"{objective} names a field that is gone"
        assert attribute in B.OBJECTIVE_SOURCE[objective]

    from app.decision_models.schemas import DecisionAnswer
    assert "latency_ms" in {f.name for f in dataclasses.fields(DecisionAnswer)}


def test_cost_is_per_completed_task_and_the_note_says_so():
    """`DOC 18 §21`, and it is the kind of thing that gets quietly re-derived as
    cost-per-call because that number is easier to get."""
    assert "completed task" in B.OBJECTIVE_SOURCE["cost"].lower()
    assert "never per decision call" in B.OBJECTIVE_SOURCE["cost"]


def test_a_metric_outside_the_vector_is_refused_at_the_boundary():
    with pytest.raises(DecisionError) as excinfo:
        _trial(metrics={"answer_score": 0.9})
    assert "objective vector" in str(excinfo.value)


# ── the projector may narrow and never widen (`DOC 18 §19`) ───────────────


def test_dropping_a_feature_is_a_legitimate_optimisation():
    current = {"turn.route": ("has_workbook", "intent_signals")}
    assert B.narrows_only(current, {"turn.route": ("has_workbook",)}) == ()
    assert B.narrows_only(current, {}) == ()


def test_adding_a_feature_is_named_and_refused():
    """An optimiser has every incentive to add: more state usually scores better.

    This is the one refusal in J6 that is a **disclosure** rather than a quality
    loss, which is why `trial_verdict` checks it first.
    """
    current = {"turn.route": ("has_workbook",),
               "model.tier": ("round_kind",)}
    proposed = {"turn.route": ("has_workbook", "conversation_text"),
                "model.tier": ("round_kind",)}
    assert B.narrows_only(current, proposed) == ("turn.route",)


def test_a_policy_the_baseline_does_not_have_counts_as_widening():
    """A candidate cannot smuggle a feature in under a decision id nobody declared."""
    assert B.narrows_only({}, {"new.decision": ("owner",)}) == ("new.decision",)


# ── the bundle itself ──────────────────────────────────────────────────────


def test_the_live_bundle_holds_digests_and_not_content():
    """`optimization.Bundle` enforces it; this proves the decision layer's builder
    satisfies the same rule rather than getting an exemption."""
    bundle = B.policy_bundle_now()
    assert set(bundle.components) == set(B.COMPONENTS)
    assert all(len(v) <= 64 and "\n" not in v for v in bundle.components.values())
    assert bundle.created_by == "measured"


def test_the_bundle_is_stable_and_moves_when_a_policy_moves(monkeypatch):
    """A fingerprint that never changes records nothing; one that always changes
    cannot be diffed."""
    first = B.policy_bundle_now().fingerprint
    assert B.policy_bundle_now().fingerprint == first

    from app.decision_models import policies as P
    import dataclasses
    widened = dataclasses.replace(P.POLICIES[0], escalation_threshold=0.4,
                                  auto_action_threshold=0.9)
    monkeypatch.setattr(P, "POLICIES", (widened,) + tuple(P.POLICIES[1:]))
    assert B.policy_bundle_now().fingerprint != first


def test_the_pinned_model_travels_with_the_bundle():
    """`DOC 18 §11` refuses an alias in a benchmark, so a bundle measured against
    one provider version must not look identical to one measured against another."""
    from app.settings import settings

    assert settings.JEV_MODEL in B.policy_bundle_now().model


def test_the_bundle_goes_in_the_labs_store_rather_than_a_second_one():
    """`DOC 05 §11`'s rollback is *changing a bundle id*, and it has to mean the
    same thing for both kinds or there are two rollbacks."""
    lab.init_db()
    bundle = B.policy_bundle_now(bundle_id="j6-test")
    assert lab.save_bundle(bundle) == "j6-test"
    assert lab.get_bundle("j6-test") is not None
    assert lab.diff_bundles("j6-test", "j6-test") == {}


# ── the gate, and the refusal F12 does not have ───────────────────────────


def test_a_clean_trial_passes():
    """Without this every refusal below could pass by refusing everything."""
    ok, why = B.trial_verdict(_trial())
    assert ok, why


@pytest.mark.parametrize("kw,expected", [
    (dict(widened=("turn.route",)), "privacy boundary"),
    (dict(regressions=("owner_security",)), "regression gate"),
    (dict(slices={"S1-A.route": {"ece": 0.02}}), "a slice got worse"),
    (dict(slices={}), "no per-slice held-out evaluation"),
    (dict(held_out_cohort=""), "held-out cohort"),
    (dict(calibration=None), "calibration report"),
    (dict(metrics={}), "missing objective deltas"),
    (dict(metrics={"task_success": 0.0, "latency": 0.1,
                   "cost": 0.0, "system2_calls": 0.0}), "does not dominate"),
])
def test_each_refusal_fires_on_its_own(kw, expected):
    ok, why = B.trial_verdict(_trial(**kw))
    assert not ok and expected in why


def test_the_calibration_gate_is_what_j6_adds_to_the_labs_verdict():
    """Asserted from the other side, so the claim is checked rather than stated.

    `optimization.verdict` has four refusals and none of them is calibration —
    `DOC 05` never had a confidence to calibrate. A bundle that raises task success
    while getting worse-calibrated has bought throughput by automating decisions it
    should have escalated, and `DOC 18 §10` is the section that says why that is the
    expensive trade.
    """
    lab.init_db()
    experiment = lab.Experiment(
        id="e1", component="IntentClassifier", baseline_bundle="a",
        candidate_bundle="b", dataset_version="v1", status="held_out_evaluated",
        metrics={"task_success": 0.02})
    ok, _ = lab.verdict(experiment)
    assert ok, "F12's verdict passes a candidate with no calibration at all"

    ok, why = B.trial_verdict(_trial(calibration=None))
    assert not ok and "calibration" in why


def test_calibration_evidence_is_bound_to_both_trial_bundles():
    pair = _calibration_pair(baseline_bundle="different-baseline")
    ok, why = B.trial_verdict(_trial(calibration=pair))
    assert not ok and "baseline calibration report belongs" in why


def test_calibration_evidence_must_share_a_held_out_cohort():
    with pytest.raises(DecisionError, match="same cohort id"):
        _calibration_pair(candidate_cohort="another-holdout")
    with pytest.raises(DecisionError, match="held-out split"):
        _calibration_pair(candidate_split="validation")

    with pytest.raises(DecisionError, match="provenance must include"):
        calibration.report(
            [Outcome(_answer(0.8), True)], auto_threshold=0.5, bundle_id="a")


def test_calibration_objectives_come_from_reports_not_trial_deltas():
    with pytest.raises(DecisionError, match="derived from paired CalibrationReports"):
        _trial(metrics={"task_success": 0.02, "latency": 0.0, "cost": 0.0,
                        "system2_calls": 0.0, "ece": -0.5})

    worse_ece = _calibration_pair(candidate_confidence=0.99)
    ok, why = B.trial_verdict(_trial(calibration=worse_ece))
    assert not ok and "does not dominate" in why


def test_j6_refuses_a_non_paired_calibration_object():
    with pytest.raises(DecisionError, match="paired CalibrationPair"):
        _trial(calibration=object())


def test_the_widened_projector_is_refused_before_anything_is_computed():
    """Order matters: it is the only refusal that is a disclosure rather than a
    quality loss, so it must not be reachable only after a clean run."""
    ok, why = B.trial_verdict(_trial(widened=("turn.route",),
                                     regressions=("owner_security",),
                                     held_out_cohort="", calibration=None, metrics={}))
    assert not ok and "privacy boundary" in why


def test_a_trial_against_itself_measures_nothing():
    with pytest.raises(DecisionError):
        _trial(candidate_bundle="a")


def test_the_pareto_logic_has_one_implementation():
    """J6 passes a vector to F12's `dominates`; it does not carry a second loop.

    A duplicate would drift on the first fix, which is the reason `content_refusals`
    has one home and `_PHONE` was not copied in J3.
    """
    import ast
    import inspect

    tree = ast.parse(inspect.getsource(B))
    defined = {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
    assert "dominates" not in defined and "pareto_front" not in defined
    assert "lab.dominates" in inspect.getsource(B.trial_verdict)
