"""J2: the door a threshold walks through, and every reason it stays shut.

`DOC 18 §13` J2 is *routing de bajo riesgo* with a gate of **end-to-end success no
baja y coste/latencia mejoran materialmente**. That gate is a comparison over real
traffic, so J2 on this machine is not "switch four decisions on". It is the three
remaining low-risk policies written down with rules that already exist, and the
**promotion gate** — the thing that decides whether a threshold may stop being 1.01.

The gate matters more than what walks through it. A threshold is the number that
decides how much of a workflow runs without a person; one lowered on a hunch is the
most expensive mistake this layer can make, and `DOC 18 §12`'s *no promover por una
media global* is the shape of the mistake it prevents.

Nothing is promoted here and nothing can be: the evidence comes from a live probe on
a machine with a key and human labels from the exact model/policy cohort. What these tests assert is that
each refusal fires for its own reason, and that a promotion that clears them all is
recorded in a way that can be rolled back in one change.
"""
from __future__ import annotations

import inspect
import json
from dataclasses import replace

import pytest

from app.decision_models import DecisionError, policy
from app.decision_models import promotion as pr
from app.decision_models import shadow as sh
from app.decision_models.calibration import Outcome
from app.decision_models.schemas import DecisionAnswer

PINNED = "jev-1.13.0"
DECISION = "agent.route"


def _outcome(confidence: float, correct: bool) -> Outcome:
    rule = policy(DECISION)
    return Outcome(
        answer=DecisionAnswer(
            decision_id=DECISION, value="standards", confidence=confidence,
            model="jev", model_version=PINNED, policy_version=rule.version),
        correct=correct)


def _good(n: int = pr.MIN_LABELLED) -> list[Outcome]:
    """Enough labelled outcomes, all confident and all right."""
    return [_outcome(0.97, True) for _ in range(n)]


def _verdict(**over):
    kwargs = dict(proposed_threshold=0.95, floor=0.95, model_version=PINNED,
                  max_unavailable_rate=0.05, max_error_rate=0.10,
                  selection_ids=frozenset(), outcomes=_good(),
                  n_shadowed=pr.MIN_SHADOWED)
    kwargs.update(over)
    return pr.evaluate_promotion(DECISION, **kwargs)


# ── nothing is promoted, and that is the state rather than an omission ──────


def test_every_decision_still_refuses_to_act():
    pr.init_db()
    from app.decision_models import POLICIES

    assert len(pr.unpromoted()) == len(POLICIES), (
        "a decision has a reachable threshold. That is J2's door being walked "
        "through, which needs the end-to-end comparison first — see docs/HANDOFF.md")
    for rule in POLICIES:
        assert pr.active_threshold(rule.decision_id) > 1.0


def test_the_active_threshold_is_the_policys_own_until_something_is_promoted():
    pr.init_db()
    assert pr.active_threshold(DECISION) == policy(DECISION).auto_action_threshold


# ── the refusals, one per reason `DOC 18` gives ─────────────────────────────


def test_a_promotion_that_clears_everything_is_allowed():
    """The happy path exists so the refusals below mean something.

    Without it every assertion underneath could be satisfied by a gate that refuses
    unconditionally, which is the failure mode a list of negative tests hides.
    """
    pr.init_db()
    verdict = _verdict()
    assert verdict.allowed, verdict.summary()
    assert verdict.selective_accuracy == 1.0, "the OBSERVED fraction is still kept"
    assert verdict.coverage == 1.0 and verdict.false_auto_actions == 0
    # ...and v2 says what 30 of 30 certifies, which is not 1.0.
    assert verdict.error_upper_bound == pytest.approx(0.0950339, abs=1e-6)
    assert verdict.accuracy_lower_bound == pytest.approx(1 - 0.0950339, abs=1e-6)
    assert verdict.n_needed_for_bound == 29  # ceil(ln 0.05 / ln 0.90) = ceil(28.43)
    assert verdict.threshold_selection == "a_priori"


def test_too_few_shadowed_decisions_is_refused_even_when_accuracy_is_perfect():
    """`DOC 18 §12`: shadow lasts *hasta disponer de volumen suficiente por slice*."""
    verdict = _verdict(n_shadowed=pr.MIN_SHADOWED - 1)
    assert not verdict.allowed
    assert any("exact model and policy version" in r for r in verdict.reasons)


def test_too_few_labels_is_refused_and_the_message_names_the_queue():
    verdict = _verdict(outcomes=_good(pr.MIN_LABELLED - 1))
    assert not verdict.allowed
    assert any("label_candidates()" in r for r in verdict.reasons)
    assert any("disagreements()` is only for triage" in r for r in verdict.reasons)


def test_few_answers_above_the_proposed_threshold_cannot_pass_on_a_single_row():
    # Thirty labels overall do not measure selective accuracy if only one would act.
    outcomes = [_outcome(0.40, True) for _ in range(pr.MIN_LABELLED - 1)]
    outcomes.append(_outcome(0.97, True))
    verdict = _verdict(outcomes=outcomes, proposed_threshold=0.95)
    assert not verdict.allowed
    assert verdict.n_labelled == pr.MIN_LABELLED
    assert verdict.n_selective == 1
    assert any("at least 30 are required" in r for r in verdict.reasons)


def test_outcomes_from_a_different_model_version_cannot_support_promotion():
    verdict = _verdict(model_version="jev-9.99.0")
    assert not verdict.allowed
    assert verdict.n_labelled == 0
    assert any("another decision, model or policy version" in r
               for r in verdict.reasons)


def test_outcomes_from_a_different_policy_version_cannot_support_promotion():
    from dataclasses import replace

    stale = [replace(o, answer=replace(o.answer, policy_version="v-old"))
             for o in _good()]
    verdict = _verdict(outcomes=stale)
    assert not verdict.allowed
    assert verdict.n_labelled == 0
    assert any("another decision, model or policy version" in r
               for r in verdict.reasons)


def test_unavailable_rate_is_checked_and_reported_separately():
    verdict = _verdict(n_shadowed=100, n_unavailable=6,
                       max_unavailable_rate=0.05)
    assert not verdict.allowed
    assert verdict.n_unavailable == 6
    assert any("unavailable rate" in r for r in verdict.reasons)


def test_an_alias_cannot_carry_a_promotion():
    """`DOC 18 §11`, and the provider's own warning: an alias moves under you."""
    for alias in ("jev-latest", "jev-preview"):
        verdict = _verdict(model_version=alias)
        assert not verdict.allowed
        assert any("pinned version" in r for r in verdict.reasons)


def test_a_threshold_above_one_promotes_nothing():
    verdict = _verdict(proposed_threshold=1.01)
    assert not verdict.allowed
    assert any("promotes nothing" in r for r in verdict.reasons)


def test_accuracy_below_the_callers_floor_is_refused():
    outcomes = _good(pr.MIN_LABELLED - 6) + [_outcome(0.97, False) for _ in range(6)]
    verdict = _verdict(outcomes=outcomes, floor=0.95)
    assert not verdict.allowed
    assert any("below the floor" in r for r in verdict.reasons)
    assert any("were wrong" in r for r in verdict.reasons), (
        "a wrong decision that would have acted is worth naming separately from the "
        "rate it contributes to"
    )


def test_a_threshold_nothing_reached_is_unmeasured_and_not_high():
    """`DOC 18 §10`'s metric is accuracy WHERE confidence clears the threshold.

    Over a set where nothing clears it, `selective_accuracy` is `None`. Reading that
    as success would promote on an empty measurement — the most flattering possible
    lie, and the exact shape `calibration` refuses elsewhere.
    """
    verdict = _verdict(outcomes=[_outcome(0.4, True) for _ in range(pr.MIN_LABELLED)],
                       proposed_threshold=0.9)
    assert not verdict.allowed
    assert verdict.selective_accuracy is None
    assert any("unmeasured rather than high" in r for r in verdict.reasons)


def test_a_never_autonomous_decision_is_refused_whatever_the_evidence():
    """`DOC 18 §9`: global knowledge promotion is *nunca autónomo sólo por Jev*."""
    import app.decision_models.policies as P

    frozen = P.DecisionPolicy(
        decision_id="knowledge.promote", purpose="promote to global scope",
        question_type="boolean", allowed_options=(), required_features=(),
        forbidden_features=(), minimum_confidence=0.0,
        auto_action_threshold=P.UNREACHABLE, escalation_threshold=0.0,
        fallback="human", risk_class="never_autonomous", owner_scope="global",
        logging_policy="decision metadata only", benchmark_slice="S1-Z")
    original = P.POLICIES
    P.POLICIES = original + (frozen,)
    try:
        verdict = pr.evaluate_promotion(
            "knowledge.promote", proposed_threshold=0.99, floor=0.5,
            model_version=PINNED, max_unavailable_rate=0.05,
            max_error_rate=0.10, selection_ids=frozenset(),
            outcomes=_good(), n_shadowed=10_000)
        assert not verdict.allowed
        assert any("never autonomous" in r for r in verdict.reasons)
    finally:
        P.POLICIES = original


def test_every_failing_reason_is_reported_at_once():
    """A verdict that stops at the first failure makes promotion whack-a-mole.

    All of them together is what lets somebody see whether the gap is a morning's
    labelling or a different model.
    """
    verdict = _verdict(n_shadowed=1, outcomes=_good(2), model_version="jev-latest")
    assert len(verdict.reasons) >= 3, verdict.reasons


# ── v2: what a sample certifies, and choosing a threshold apart from judging it ──
#
# The 2026-09-29 review: an observed 1.0 was reported where the sample certifies less,
# and the threshold was chosen on the cohort that then graded it. Each test below pins
# one of the conditions v2 adds; none of the refusals above was loosened to make room.


def _named(n: int, *, prefix: str = "ds_", confidence: float = 0.97,
           correct: bool = True) -> list[Outcome]:
    """Outcomes with identities, the shape `shadow.outcomes()` produces."""
    return [replace(_outcome(confidence, correct), outcome_id=f"{prefix}{i:04d}")
            for i in range(n)]


def test_no_errors_in_65_is_reported_as_a_bound_and_never_as_one_point_oh():
    """The review's first finding, in the form an operator reads: the summary."""
    verdict = _verdict(outcomes=_good(65), max_error_rate=0.05)
    assert verdict.allowed, verdict.summary()
    assert verdict.error_upper_bound == pytest.approx(0.0450423, abs=1e-6)
    summary = verdict.summary()
    assert ">=95.5% (95% lower bound; 65/65 observed)" in summary, summary
    assert "error <=4.50% (95% upper bound" in summary, summary
    assert "100" not in verdict.evidence() and "1.0 " not in verdict.evidence()
    assert summary.encode("cp1252"), "operator scripts print this on Windows consoles"


def test_a_limit_the_sample_cannot_certify_is_refused_and_says_what_it_would_take():
    """0/65 certifies 4.50 %, so a 2 % limit is refused — and the reason is a plan."""
    verdict = _verdict(outcomes=_good(65), max_error_rate=0.02)
    assert not verdict.allowed
    assert verdict.false_auto_actions == 0, "refused with no error at all: that is the point"
    reason = next(r for r in verdict.reasons if "upper bound on the error rate" in r)
    assert "is 4.50% (0 errors in 65 accepted answers)" in reason, reason
    assert "max_error_rate of 2.00%" in reason
    assert "needs at least 149 accepted answers with zero errors" in reason


def test_the_2_percent_edge_is_149_answers_and_not_148():
    """`ceil(ln 0.05 / ln 0.98)` is `ceil(148.28)`. 148 all-correct bound it at 2.004 %."""
    refused = _verdict(outcomes=_good(148), max_error_rate=0.02)
    assert not refused.allowed
    assert refused.error_upper_bound == pytest.approx(0.0200380, abs=1e-6)
    allowed = _verdict(outcomes=_good(149), max_error_rate=0.02)
    assert allowed.allowed, allowed.summary()
    assert allowed.error_upper_bound == pytest.approx(0.0199048, abs=1e-6)


def test_the_30_label_floor_alone_certifies_nothing_tighter_than_9_5_percent():
    verdict = _verdict(max_error_rate=0.09)
    assert not verdict.allowed
    assert any("is 9.50% (0 errors in 30 accepted answers)" in r
               for r in verdict.reasons), verdict.reasons


def test_max_error_rate_and_selection_ids_have_no_default():
    """The `floor` doctrine: the caller states and defends the number, or nothing runs."""
    for function in (pr.evaluate_promotion, pr.promote):
        params = inspect.signature(function).parameters
        for name in ("max_error_rate", "selection_ids", "floor"):
            assert params[name].kind is inspect.Parameter.KEYWORD_ONLY, (function, name)
            assert params[name].default is inspect.Parameter.empty, (
                f"{function.__name__}({name}=...) grew a default; that is this "
                "repository inventing the caller's number")
    with pytest.raises(TypeError, match="max_error_rate"):
        pr.evaluate_promotion(DECISION, proposed_threshold=0.95, floor=0.95,
                              model_version=PINNED, max_unavailable_rate=0.05,
                              selection_ids=frozenset(), outcomes=_good(),
                              n_shadowed=pr.MIN_SHADOWED)
    with pytest.raises(TypeError, match="selection_ids"):
        pr.evaluate_promotion(DECISION, proposed_threshold=0.95, floor=0.95,
                              model_version=PINNED, max_unavailable_rate=0.05,
                              max_error_rate=0.10, outcomes=_good(),
                              n_shadowed=pr.MIN_SHADOWED)


@pytest.mark.parametrize("limit", [0.0, 1.0, -0.1, float("nan"), None, True])
def test_an_error_limit_no_sample_can_meet_or_that_limits_nothing_is_refused(limit):
    verdict = _verdict(max_error_rate=limit)
    assert not verdict.allowed
    assert any("max_error_rate must be strictly between 0 and 1" in r
               for r in verdict.reasons), verdict.reasons
    assert verdict.n_needed_for_bound is None


@pytest.mark.parametrize("selection", [None, ["ds_0001"], "ds_0001",
                                       frozenset({""}), frozenset({1})])
def test_selection_ids_must_be_a_stated_set_of_ids(selection):
    """A `str` iterates into characters; a list is not a statement of a set."""
    verdict = _verdict(selection_ids=selection)
    assert not verdict.allowed
    assert any("`selection_ids` must be a set of outcome ids" in r
               for r in verdict.reasons), verdict.reasons
    assert verdict.threshold_selection == "unstated", "never recorded as a priori"
    assert "fixed a priori" not in verdict.summary()


def test_outcomes_that_selected_the_threshold_cannot_also_judge_it():
    """The review's second finding: a threshold graded on its own sample grades its fit."""
    outcomes = _named(40)
    chosen_on = frozenset(o.outcome_id for o in outcomes[:5])
    verdict = _verdict(outcomes=outcomes, selection_ids=chosen_on)
    assert not verdict.allowed
    assert any("5 of the 40 outcomes judged here also selected the threshold" in r
               for r in verdict.reasons), verdict.reasons


def test_a_disjoint_selection_is_allowed_and_the_verdict_says_it_was_held_out():
    verdict = _verdict(outcomes=_named(40, prefix="test_"),
                       selection_ids=frozenset({"cal_0001", "cal_0002"}))
    assert verdict.allowed, verdict.summary()
    assert verdict.threshold_selection == "held_out"
    assert verdict.n_selection == 2
    assert "threshold selected on 2 other outcomes (held out" in verdict.summary()


def test_an_empty_selection_is_the_a_priori_claim_and_it_is_visible():
    verdict = _verdict(outcomes=_named(40))
    assert verdict.allowed
    assert verdict.threshold_selection == "a_priori" and verdict.n_selection == 0
    assert "threshold fixed a priori (the caller's statement)" in verdict.summary()


def test_outcomes_with_no_identity_cannot_be_shown_disjoint_from_a_selection():
    verdict = _verdict(outcomes=_good(40), selection_ids=frozenset({"cal_0001"}))
    assert not verdict.allowed
    assert any("carry no outcome_id" in r for r in verdict.reasons), verdict.reasons


def test_one_answer_counted_twice_is_refused():
    outcomes = _named(30)
    outcomes.append(outcomes[0])
    verdict = _verdict(outcomes=outcomes)
    assert not verdict.allowed
    assert any("1 outcome ids appear more than once" in r for r in verdict.reasons)


def _drawn(cohort: list[Outcome]) -> tuple[frozenset[str], int]:
    """The calibration ids of the keyed split, and how many outcomes it leaves to judge."""
    from app.decision_models.bounds import split_outcomes

    calibration, test = split_outcomes(cohort)
    return frozenset(o.outcome_id for o in calibration), len(test)


def test_from_the_store_the_selection_is_excluded_and_an_unknown_id_refused(monkeypatch):
    """Read from the store, what is judged is the cohort minus the selection set."""
    cohort = _named(80)
    monkeypatch.setattr(pr, "_outcomes", lambda *a, **kw: tuple(cohort))
    chosen_on, n_test = _drawn(cohort)
    assert n_test >= pr.MIN_LABELLED, "fixture: the keyed half must be measurable"
    verdict = _verdict(outcomes=None, selection_ids=chosen_on)
    assert verdict.allowed, verdict.summary()
    assert verdict.n_labelled == n_test and verdict.n_selective == n_test
    assert verdict.n_selection == 80 - n_test
    assert verdict.error_upper_bound == pytest.approx(1 - 0.05 ** (1 / n_test),
                                                      abs=1e-9)

    stranger = _verdict(outcomes=None, selection_ids=chosen_on | {"ds_elsewhere"})
    assert not stranger.allowed
    assert any(f"1 of the {len(chosen_on) + 1} selection ids are not labelled "
               "outcomes of this exact cohort" in r for r in stranger.reasons), (
        stranger.reasons)


def test_from_the_store_a_hand_picked_selection_cannot_exclude_the_wrong_answers(
        monkeypatch):
    """The door v2 would have opened: list the errors as "selection" and judge the rest.

    Read from the store the gate REMOVES the selection set from what it judges, so a
    selection that is chosen rather than drawn could remove exactly the answers that
    were wrong. v1 judged every labelled row; v2 may only ever refuse more.
    """
    cohort = _named(60) + _named(5, prefix="bad_", correct=False)
    monkeypatch.setattr(pr, "_outcomes", lambda *a, **kw: tuple(cohort))
    assert not _verdict(outcomes=None).allowed, "v1's reading: five acted and were wrong"
    errors = frozenset(o.outcome_id for o in cohort if not o.correct)
    verdict = _verdict(outcomes=None, selection_ids=errors)
    assert verdict.false_auto_actions == 0, "the errors really were excluded..."
    assert not verdict.allowed, "...and that must not be a way through the gate"
    assert any("not the calibration half of a keyed split" in r
               and "chosen rather than drawn" in r for r in verdict.reasons), (
        verdict.reasons)


def test_promote_records_the_bound_and_how_the_threshold_was_selected(monkeypatch):
    """The row carries v2's facts, so an auditor can recompute rather than trust."""
    pr.init_db()
    cohort = _named(80)
    monkeypatch.setattr(pr, "_outcomes", lambda *a, **kw: tuple(cohort))
    monkeypatch.setattr(pr, "_shadowed", lambda *a, **kw: pr.MIN_SHADOWED)
    chosen_on, n_test = _drawn(cohort)
    pr.promote(DECISION, proposed_threshold=0.95, floor=0.95, model_version=PINNED,
               max_unavailable_rate=0.05, max_error_rate=0.10,
               selection_ids=chosen_on, by="alvaro")
    row = pr.history(DECISION)[-1]
    assert row["threshold_selection"] == "held_out"
    assert row["n_selection"] == len(chosen_on) == 80 - n_test
    assert json.loads(row["selection_ids"]) == sorted(chosen_on)
    assert row["n_labelled"] == n_test and row["n_selective_errors"] == 0
    assert row["max_error_rate"] == 0.10 and row["bound_confidence"] == 0.95
    assert row["error_upper_bound"] == pytest.approx(1 - 0.05 ** (1 / n_test), abs=1e-9)
    assert row["accuracy_lower_bound"] == pytest.approx(0.05 ** (1 / n_test), abs=1e-9)
    assert row["n_needed_for_bound"] == 29
    pr.rollback(DECISION, by="alvaro")


def test_promote_refuses_a_limit_the_held_out_half_cannot_certify(monkeypatch):
    pr.init_db()
    cohort = _named(65)
    monkeypatch.setattr(pr, "_outcomes", lambda *a, **kw: tuple(cohort))
    monkeypatch.setattr(pr, "_shadowed", lambda *a, **kw: pr.MIN_SHADOWED)
    with pytest.raises(DecisionError) as exc:
        pr.promote(DECISION, proposed_threshold=0.95, floor=0.95,
                   model_version=PINNED, max_unavailable_rate=0.05,
                   max_error_rate=0.02, selection_ids=frozenset(), by="alvaro")
    assert "149 accepted answers with zero errors" in str(exc.value)
    assert pr.active_threshold(DECISION) > 1.0, "nothing moved"


# ── recording, and rolling back in one change ───────────────────────────────


def test_promote_refuses_without_a_person():
    pr.init_db()
    with pytest.raises(DecisionError) as exc:
        pr.promote(DECISION, proposed_threshold=0.95, floor=0.95,
                   model_version=PINNED, max_unavailable_rate=0.05,
                   max_error_rate=0.10, selection_ids=frozenset(), by="  ")
    assert "whoever made it" in str(exc.value)


def test_promote_recomputes_the_verdict_instead_of_trusting_the_caller(monkeypatch):
    """F12's lesson, applied here: a gate that runs once is one a candidate walks past.

    The caller may have evaluated an hour ago against a different population. This
    re-reads the shadow store at the moment of writing, so a promotion cannot be
    recorded on a verdict that was true and no longer is.
    """
    pr.init_db()
    # No shadowed decisions at all, so the live evidence refuses even though a
    # caller could have held a passing verdict from somewhere else.
    with pytest.raises(DecisionError) as exc:
        pr.promote(DECISION, proposed_threshold=0.95, floor=0.95,
                   model_version=PINNED, max_unavailable_rate=0.05,
                   max_error_rate=0.10, selection_ids=frozenset(), by="alvaro")
    assert "refused" in str(exc.value)
    assert pr.active_threshold(DECISION) > 1.0, "nothing moved"


def test_a_recorded_promotion_changes_the_active_threshold_and_rolls_back(monkeypatch):
    """`DOC 18 §24` criterion 12: rollback in one change, never editing a number back."""
    pr.init_db()
    monkeypatch.setattr(pr, "_outcomes", lambda *a, **kw: tuple(_good()))
    monkeypatch.setattr(pr, "_shadowed", lambda *a, **kw: pr.MIN_SHADOWED)

    before = pr.active_threshold(DECISION)
    promotion_id = pr.promote(DECISION, proposed_threshold=0.95, floor=0.95,
                              model_version=PINNED, max_unavailable_rate=0.05,
                              max_error_rate=0.10, selection_ids=frozenset(),
                              by="alvaro",
                              note="first slice, measured on machine B")
    assert promotion_id.startswith("pr_")
    assert pr.active_threshold(DECISION) == 0.95
    assert before > 1.0

    rows = pr.history(DECISION)
    assert len(rows) == 1
    assert rows[0]["promoted_by"] == "alvaro"
    assert rows[0]["model_version"] == PINNED
    assert rows[0]["max_unavailable_rate"] == 0.05
    assert rows[0]["n_unavailable"] == 0
    assert rows[0]["from_threshold"] > 1.0 and rows[0]["to_threshold"] == 0.95
    assert rows[0]["n_labelled"] == pr.MIN_LABELLED
    assert rows[0]["n_selective"] == pr.MIN_LABELLED

    rolled = pr.rollback(DECISION, by="alvaro")
    assert rolled == promotion_id
    assert pr.active_threshold(DECISION) == before, (
        "rolling back restores the policy's own threshold rather than a stored copy")
    assert pr.rollback(DECISION, by="alvaro") is None, "nothing left to roll back"


def test_a_rollback_needs_no_verdict_because_refusing_more_is_always_safe():
    """The asymmetry that makes one a one-liner and the other a gate."""
    import inspect

    source = inspect.getsource(pr.rollback)
    assert "evaluate_promotion" not in source
    assert "always safe" in (pr.rollback.__doc__ or "")


def test_a_second_promotion_supersedes_the_first_rather_than_adding_one(monkeypatch):
    pr.init_db()
    monkeypatch.setattr(pr, "_outcomes", lambda *a, **kw: tuple(_good()))
    monkeypatch.setattr(pr, "_shadowed", lambda *a, **kw: pr.MIN_SHADOWED)
    first = pr.promote(DECISION, proposed_threshold=0.95, floor=0.9,
                       model_version=PINNED, max_unavailable_rate=0.05,
                       max_error_rate=0.10, selection_ids=frozenset(),
                       by="alvaro")
    second = pr.promote(DECISION, proposed_threshold=0.92, floor=0.9,
                        model_version=PINNED, max_unavailable_rate=0.05,
                        max_error_rate=0.10, selection_ids=frozenset(),
                        by="alvaro")
    assert first != second
    assert pr.active_threshold(DECISION) == 0.92
    rows = pr.history(DECISION)
    assert [r["active"] for r in rows] == [0, 1], "exactly one is in force"
    assert rows[1]["to_version"] == "v2", "the version is the rollback handle"


# ── J2 live wiring: the promoted threshold is READ now, behind a flag ───────
#
# This replaces `nothing_reads_the_active_threshold_yet`. The threshold is wired into
# the FINAL route decision (`cognition.turn_tasks.select_route`), behind
# `PLATFORM_JEV_ROUTING` (default off) and with `cognition.planner.route` as the fallback in
# every branch. The reader lives on the post-persist recorder, so it audits rather than
# changes the answer; acting on it on the LIVE answer path is `brain.py`'s wiring, a
# human checkpoint deliberately not done here.
#
# IMPORTANT: the end-to-end comparison (`scripts/jev_route_compare.py`, exercised
# offline by `tests/test_jev_route_compare.py`) must be run before this wiring is
# trusted live — J2's gate is *end-to-end success no baja y coste/latencia mejoran
# materialmente*, which is a comparison over real traffic, not a code change.


def _spy_active_threshold(monkeypatch, value):
    """Count reads of the promoted threshold, and return `value` for each.

    `turn_tasks._acts_on_jev` does `from ..decision_models import active_threshold`, so
    the name it binds at call time is `app.decision_models.active_threshold` — patch
    that, not `promotion.active_threshold`, which the package re-exported by value at
    import and so would not be seen.
    """
    calls: list[str] = []

    def spy(decision_id: str) -> float:
        calls.append(decision_id)
        return value

    monkeypatch.setattr("app.decision_models.active_threshold", spy)
    return calls


def test_with_the_flag_off_the_threshold_is_not_read_and_the_route_is_the_rule(
        monkeypatch):
    """(a): `PLATFORM_JEV_ROUTING=False` reads nothing and returns the rule's route."""
    from app.cognition import turn_tasks
    from app.settings import settings

    monkeypatch.setattr(settings, "JEV_ROUTING", False)
    # A value that WOULD let the provider win, to prove it is never consulted.
    calls = _spy_active_threshold(monkeypatch, 0.5)
    chosen, winner = turn_tasks.select_route(
        rule_route="explanation", jev_route="compliance", jev_confidence=0.99)
    assert (chosen, winner) == ("explanation", "rule")
    assert calls == [], "the promoted threshold was read with the flag off"


def test_the_threshold_is_read_only_in_the_flag_gated_path(monkeypatch):
    """(b): it is consulted only when the flag is on AND a provider answer exists."""
    from app.cognition import turn_tasks
    from app.settings import settings

    monkeypatch.setattr(settings, "JEV_ROUTING", True)
    calls = _spy_active_threshold(monkeypatch, 0.9)

    chosen, winner = turn_tasks.select_route(
        rule_route="explanation", jev_route="compliance", jev_confidence=0.95)
    assert calls == ["turn.route"], "the flag-gated path must read the threshold"
    assert (chosen, winner) == ("compliance", "jev"), (
        "a promoted threshold a confidence clears takes the provider's route")

    # Flag on, but the provider did not answer: nothing to act on, so it is not read.
    calls.clear()
    chosen, winner = turn_tasks.select_route(
        rule_route="explanation", jev_route=None, jev_confidence=None)
    assert (chosen, winner) == ("explanation", "rule")
    assert calls == [], "with no provider answer the threshold is not even read"


def test_a_confidence_below_the_promoted_threshold_falls_back_to_the_rule(monkeypatch):
    """The rule is the fallback below the bar, even with the flag on and a promotion."""
    from app.cognition import turn_tasks
    from app.settings import settings

    monkeypatch.setattr(settings, "JEV_ROUTING", True)
    _spy_active_threshold(monkeypatch, 0.9)
    chosen, winner = turn_tasks.select_route(
        rule_route="explanation", jev_route="compliance", jev_confidence=0.5)
    assert (chosen, winner) == ("explanation", "rule")


def test_flag_on_with_no_active_promotion_still_falls_back_to_the_rule(monkeypatch):
    """(c): the flag alone is inert — with no promotion the threshold is UNREACHABLE.

    No monkeypatch of `active_threshold`: the real one returns the policy's own
    `UNREACHABLE` because nothing is promoted for `turn.route` in this isolated
    database, so `_acts_on_jev` is False and the rule stands.
    """
    from app.cognition import turn_tasks
    from app.settings import settings

    pr.init_db()
    monkeypatch.setattr(settings, "JEV_ROUTING", True)
    assert pr.active_threshold("turn.route") > 1.0, "a promotion leaked into the test DB"
    chosen, winner = turn_tasks.select_route(
        rule_route="explanation", jev_route="compliance", jev_confidence=0.999)
    assert (chosen, winner) == ("explanation", "rule")


def test_turn_tasks_is_the_only_reader_of_the_promoted_threshold_under_app():
    """The single-reader property, so a fifth call site cannot slip in unnoticed.

    Was `readers == []`; the live-routing wiring makes it exactly the one flag-gated
    host. A new reader is a new place a promotion can change behaviour and it needs a
    reason here before it needs code — and `brain.py` must never be it.
    """
    import ast
    import pathlib

    app = pathlib.Path(__file__).resolve().parents[1] / "app"
    readers: list[str] = []
    for path in sorted(app.rglob("*.py")):
        if path.name == "promotion.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                name = getattr(node.func, "attr", getattr(node.func, "id", ""))
                if name == "active_threshold":
                    readers.append(path.name)
    assert readers == ["turn_tasks.py"], (
        f"{readers} read the promoted threshold; only the flag-gated turn.route host "
        "may. A new reader needs a reason here first — and never brain.py.")


def test_the_end_to_end_comparison_harness_exists_before_this_is_trusted_live():
    """J2's gate is a comparison that must run before the effect reaches the answer.

    The wiring is real, but on the post-persist recorder only; the live effect is
    `brain.py`'s, a human checkpoint. The comparison that grades the wiring is
    `scripts/jev_route_compare.py` — asserted present so "run it first" cannot decay
    into folklore.
    """
    import pathlib

    harness = (pathlib.Path(__file__).resolve().parents[1] / "scripts"
               / "jev_route_compare.py")
    assert harness.is_file(), (
        "the J2 end-to-end route comparison harness is missing; it must exist and be "
        "run before the promoted threshold is trusted on the live answer path")


def test_shadow_labels_and_counts_are_scoped_to_model_and_policy(tmp_path, monkeypatch):
    """Human labels cover agreements too, and evidence never crosses cohorts."""
    from app.settings import settings

    # These module caches otherwise keep the previous test database open.
    pr.close()
    sh.close()
    monkeypatch.setattr(settings, "DB_PATH", str(tmp_path / "shadow.sqlite3"))
    sh.init_db()
    pr.init_db()

    def record(value, *, agreed, version=PINNED, error=""):
        return sh.record(sh.Comparison(
            decision_id=DECISION, rule_value="standards", jev_value=value,
            jev_confidence=0.97 if not error else None,
            agreed=agreed, would_have="verify", latency_ms=1.0, error=error),
            turn_id=f"turn-{value or error}", state_hash="hash", model_version=version)

    try:
        agreement = record("standards", agreed=True)
        disagreement = record("code", agreed=False)
        other_model = record("standards", agreed=True, version="jev-1.12.0")
        unavailable = record(None, agreed=None, error="TimeoutError")

        candidates = sh.label_candidates(DECISION, limit=20)
        assert {row["id"] for row in candidates} == {
            agreement, disagreement, other_model}
        assert {row["agreed"] for row in candidates} == {True, False}
        policy_version = policy(DECISION).version
        exact_candidates = sh.label_candidates(
            DECISION, model_version=PINNED, policy_version=policy_version, limit=20)
        assert {row["id"] for row in exact_candidates} == {agreement, disagreement}
        assert sh.slice_report(DECISION).awaiting_label == 3

        sh.label(agreement, correct_value="standards", by="reviewer")
        sh.label(disagreement, correct_value="code", by="reviewer")
        sh.label(other_model, correct_value="standards", by="reviewer")
        assert sh.slice_report(DECISION).awaiting_label == 0
        with pytest.raises(DecisionError, match="successful provider answer"):
            sh.label(unavailable, correct_value="standards", by="reviewer")
        # Model this formerly valid label being retained under an older policy.
        conn = sh._connect()
        conn.execute("UPDATE decision_shadow SET policy_version = ? WHERE id = ?",
                     ("v-old", disagreement))
        conn.commit()

        current = sh.outcomes(DECISION, model_version=PINNED,
                              policy_version=policy_version)
        old_policy = sh.outcomes(DECISION, model_version=PINNED,
                                 policy_version="v-old")
        assert [o.answer.value for o in current] == ["standards"]
        assert [o.answer.value for o in old_policy] == ["code"]
        # v2 separates choosing from judging by identity, so the bridge carries it.
        assert [o.outcome_id for o in current] == [agreement]
        assert [o.outcome_id for o in old_policy] == [disagreement]
        assert sh.answered_count(DECISION, model_version=PINNED,
                                 policy_version=policy_version) == 1
        assert sh.unavailable_count(DECISION, model_version=PINNED,
                                    policy_version=policy_version) == 1
    finally:
        pr.close()
        sh.close()


def test_replayed_shadow_cannot_inflate_promotion_evidence(tmp_path, monkeypatch):
    """A crash after INSERT but before child DONE is still one observation."""
    from app.settings import settings

    pr.close()
    sh.close()
    monkeypatch.setattr(settings, "DB_PATH", str(tmp_path / "replay.sqlite3"))
    sh.init_db()
    pr.init_db()
    comparison = sh.Comparison(
        decision_id=DECISION, rule_value="standards", jev_value="standards",
        jev_confidence=0.97, agreed=True, would_have="verify",
        latency_ms=1.0)
    try:
        first = sh.record(comparison, turn_id="one-real-turn",
                          state_hash="hash", model_version=PINNED)
        replay = sh.record(comparison, turn_id="one-real-turn",
                           state_hash="hash", model_version=PINNED)
        assert replay == first, "a recovered child wrote a second row"

        # A pre-fix database may already contain a second UUID for this same
        # logical observation. Its different outcome cannot become a second
        # answer or an outage in the promotion denominator.
        conn = sh._connect()
        conn.execute(
            """INSERT INTO decision_shadow
               (id, turn_id, decision_id, policy_version, model_version,
                rule_value, jev_value, jev_confidence, agreed, would_have,
                latency_ms, error, state_hash, created_at)
               SELECT ?, turn_id, decision_id, policy_version, model_version,
                      rule_value, NULL, NULL, NULL, would_have, latency_ms,
                      'TimeoutError: replay', state_hash, created_at + 1
               FROM decision_shadow WHERE id = ?""",
            ("ds_old_replay", first))
        conn.commit()
        cohort = policy(DECISION).version
        assert sh.answered_count(DECISION, model_version=PINNED,
                                 policy_version=cohort) == 1
        assert sh.unavailable_count(DECISION, model_version=PINNED,
                                    policy_version=cohort) == 0
        assert sh.slice_report(DECISION).n == 1
        assert [r["id"] for r in sh.label_candidates(
            DECISION, model_version=PINNED, policy_version=cohort)] == [first]

        sh.label(first, correct_value="standards", by="reviewer")
        assert [o.outcome_id for o in sh.outcomes(
            DECISION, model_version=PINNED, policy_version=cohort)] == [first]
        verdict = pr.evaluate_promotion(
            DECISION, proposed_threshold=0.95, floor=0.95,
            model_version=PINNED, max_unavailable_rate=0.05,
            max_error_rate=0.10, selection_ids=frozenset())
        assert (verdict.n_shadowed, verdict.n_unavailable,
                verdict.n_labelled) == (1, 0, 1)
        assert not verdict.allowed, "one real turn cannot clear the sample floor"
    finally:
        pr.close()
        sh.close()


def test_existing_promotion_table_gets_auditable_cohort_columns(tmp_path, monkeypatch):
    """An install with J2's original table can still record the strengthened gate."""
    import sqlite3

    from app.settings import settings

    pr.close()
    legacy_path = tmp_path / "legacy.sqlite3"
    conn = sqlite3.connect(legacy_path)
    conn.execute("""CREATE TABLE decision_promotions (
        id TEXT PRIMARY KEY, decision_id TEXT NOT NULL,
        from_version TEXT NOT NULL, to_version TEXT NOT NULL,
        from_threshold REAL NOT NULL, to_threshold REAL NOT NULL,
        floor REAL NOT NULL, model_version TEXT NOT NULL,
        n_shadowed INTEGER NOT NULL, n_labelled INTEGER NOT NULL,
        selective_accuracy REAL, promoted_by TEXT NOT NULL,
        note TEXT NOT NULL DEFAULT '', created_at REAL NOT NULL,
        active INTEGER NOT NULL DEFAULT 1)""")
    conn.commit()
    conn.close()

    monkeypatch.setattr(settings, "DB_PATH", str(legacy_path))
    try:
        pr.init_db()
        columns = {row["name"] for row in pr._connect().execute(
            "PRAGMA table_info(decision_promotions)").fetchall()}
        assert {"n_unavailable", "max_unavailable_rate", "n_selective"} <= columns
        # v2's facts, on a table that predates them. NULL bounds on old rows say
        # "never measured", which is true; a 0.0 default would say "no error possible".
        assert {"max_error_rate", "bound_confidence", "error_upper_bound",
                "accuracy_lower_bound", "n_needed_for_bound", "n_selective_errors",
                "threshold_selection", "n_selection", "selection_ids"} <= columns
    finally:
        pr.close()
