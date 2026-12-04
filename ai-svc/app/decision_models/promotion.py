"""J2: how a threshold stops being 1.01, and why that is the whole phase.

Every policy ships with `auto_action_threshold = UNREACHABLE`, so nothing the decision
fabric answers can act. That is J0's gate and J1 did not change it. **J2 is the phase
that builds the door**, and the door is what matters more than what walks through it:
a threshold is the number that decides how much of a workflow runs without a person,
and one lowered on a hunch is the single most expensive mistake this layer can make.

WHAT `DOC 18` DEMANDS OF A PROMOTION, AND WHERE EACH RULE COMES FROM

  * **`§12`: `no promover por una media global`.** A policy is promoted for *one
    slice* on that slice's evidence. An aggregate hides the case that fails — the
    same argument `test_retrieval_gate` makes about recall@6 reading identically for
    86 different questions, and the same one F12 makes about a mean improvement
    hiding a critical slice.
  * **`§10`: the metric is `accuracy where confidence >= auto_threshold`**, not
    accuracy. A model that is right 90 % of the time overall and 99 % of the time
    when it says it is sure is worth more than one that is right 93 % and never
    knows which. So a promotion is checked at the threshold being asked for.
  * **`§11`: a pinned version.** A threshold tuned against `jev-1.13.0` says nothing
    about `jev-1.14.0`, and the provider's own documentation gives the same warning.
  * **`§24` criterion 12: rollback in one change.** So a promotion writes a new
    policy *version* and the previous one stays readable; rolling back is selecting
    the old version, never editing a number back.
  * **`§9`: `global knowledge promotion` is *nunca autónomo*.** `never_autonomous`
    policies cannot be promoted at all, and the type already refuses to construct one
    with a reachable threshold.

WHAT THIS MODULE DOES NOT DO

It does not promote anything on this machine. J2's exploratory check needs 30
human-labelled answers overall and 30 at or above the proposed threshold, sampled
across agreements and disagreements, plus 100 successful observations from one pinned
model/policy cohort. The ≥1,000-label set remains required for the official benchmark
and active control. `disagreements()` is triage, not a correctness sample.
`evaluate_promotion` checks the exact cohort and `promote` re-reads it before recording
a policy version.

V2 (2026-09-30): WHAT A SAMPLE CERTIFIES, NOT WHAT IT SHOWED

The first `turn.route` verdict passed at 0.70 with *selective accuracy 1.0* — no wrong
answer among the ones that would have acted. An external review (2026-09-29) found four
things that verdict could not support, and v2 adds one condition for each of the first
two without loosening any condition above:

  * **An observed 1.0 is not a certified 1.0.** No errors in 65 answers bounds the
    error rate at 4.5 % (exact, one-sided, 95 %), and no errors in 30 at 9.5 %. So the
    caller now states `max_error_rate` — no default, for the same reason `floor` has
    none — and the gate refuses when the **upper bound** on the error among the answers
    at or above the threshold exceeds it. The refusal names the bound, the count, and
    how many all-correct answers the limit would take (`bounds`).
  * **A threshold chosen on the cohort that grades it grades its own fit.** So the
    caller states `selection_ids`, the outcomes that chose the threshold, and the gate
    refuses when they overlap the outcomes it judges — or, when it reads the store and
    removes them itself, when they were chosen rather than drawn, since a hand-picked
    exclusion is a way to drop the wrong answers. An empty set is allowed and means
    *fixed before any label was read*; the verdict and the recorded row both say which.
    `bounds.split_outcomes` and `bounds.select_threshold` are the intended way to make
    that set: a keyed split, then Learn-then-Test on the calibration half.

The other two findings — a comparison with the rule that was never tested, and coverage
never reported per route — are reports rather than conditions, and live in
`scripts/jev_bootstrap_eval.py --report` and `scripts/jev_promotion.py select`.

One thing v2 cannot see: each refused call to the gate is a look at the test half, and a
threshold iterated against the gate until it passes has been fitted to the test half
after all. The recorded row says how the threshold was selected; it cannot say how many
times somebody asked.
"""
from __future__ import annotations

import json
import math
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any, Optional, Sequence

from .. import sqlite_store
from ..settings import settings
from .bounds import (BOUND_CONFIDENCE, accuracy_lower_bound, error_upper_bound,
                     is_selection_set, n_needed_for_zero_error_bound, split_position)
from .calibration import Outcome, report
from .policies import DecisionPolicy, UNREACHABLE, policy
from .schemas import DecisionError

_lock = threading.Lock()
_conn: sqlite3.Connection | None = None

#: The floor a promotion must clear at the threshold being asked for. `DOC 18 §24`
#: criterion 4 says *accuracy selectiva por encima del floor* and prints no number, so
#: this one is **the caller's** — `evaluate_promotion` takes it as an argument and has
#: no default. A default here would be this repository inventing the most consequential
#: number in the decision layer, which is exactly what the 1.01 thresholds refuse to do.
#:
#: J2's exploratory threshold is 30 labels and 100 answered observations per exact
#: model/policy cohort. `DOC 18 §11`'s ≥1,000 is reserved for the official benchmark
#: and active control; it is not silently redefined here as J2's gate.
MIN_LABELLED = 30

#: `DOC 18 §12`: shadow mode lasts *hasta disponer de volumen suficiente por slice*.
#: Separate from `MIN_LABELLED` because these are observed provider answers, not
#: human labels; both floors apply to the same exact decision/model/policy cohort.
MIN_SHADOWED = 100


@dataclass(frozen=True)
class PromotionVerdict:
    """Whether one slice may have its threshold lowered, and every reason it may not.

    Plural on purpose. A verdict that stops at the first failure makes promotion an
    exercise in fixing one thing at a time; all of them at once is what lets somebody
    decide whether the gap is a morning's labelling or a different model.
    """

    decision_id: str
    proposed_threshold: float
    allowed: bool
    reasons: tuple[str, ...]
    n_shadowed: int
    n_unavailable: int
    n_labelled: int
    n_selective: int
    #: The OBSERVED fraction right among the answers that would have acted. Kept for
    #: the floor, which `DOC 18 §24` states on the observed rate; never printed alone,
    #: because 65 of 65 reads as 1.0 and certifies 95.5 %. See `accuracy_lower_bound`.
    selective_accuracy: Optional[float]
    coverage: Optional[float]
    false_auto_actions: Optional[int]
    model_version: str
    #: The caller's limit on the error rate among the answers that would act.
    max_error_rate: Optional[float] = None
    #: Exact one-sided bounds at `bound_confidence` over the `n_selective` answers:
    #: what the sample certifies, as opposed to `selective_accuracy`, what it showed.
    #: `None` when nothing labelled was evaluated at all.
    error_upper_bound: Optional[float] = None
    accuracy_lower_bound: Optional[float] = None
    #: How many accepted answers, all correct, `max_error_rate` would take to certify.
    #: The cheapest case; one error raises it.
    n_needed_for_bound: Optional[int] = None
    bound_confidence: float = BOUND_CONFIDENCE
    #: `"a_priori"` when the caller stated an empty selection set — the threshold was
    #: fixed before any label was read — and `"held_out"` when it was chosen on
    #: `n_selection` outcomes this verdict did not judge. Visible because the first is a
    #: claim the gate has to take on trust and the second is one it checked.
    #: `"unstated"` only on a refused verdict whose `selection_ids` was not a set.
    threshold_selection: str = "a_priori"
    n_selection: int = 0
    selection_ids: frozenset[str] = frozenset()

    def evidence(self) -> str:
        """The measured half of the verdict, stated as a bound and never as a bare 1.0.

        ASCII on purpose: operator scripts print it, and `>=` survives a cp1252
        console where the mathematical sign does not.
        """
        if not self.n_selective or self.accuracy_lower_bound is None:
            measured = ("selective accuracy unmeasured (no labelled answer reaches "
                        "the threshold)")
        else:
            correct = self.n_selective - (self.false_auto_actions or 0)
            measured = (
                f"selective accuracy >={self.accuracy_lower_bound:.1%} "
                f"({self.bound_confidence:.0%} lower bound; {correct}/{self.n_selective} "
                f"observed), error <={self.error_upper_bound:.2%} "
                f"({self.bound_confidence:.0%} upper bound")
            if self.max_error_rate is not None:
                measured += f"; limit {self.max_error_rate:.2%}"
                if self.n_needed_for_bound is not None:
                    measured += (f", which needs {self.n_needed_for_bound} accepted "
                                 "with zero errors")
            measured += ")"
        if self.threshold_selection == "held_out":
            chosen = (f"threshold selected on {self.n_selection} other outcomes "
                      "(held out from this verdict)")
        elif self.threshold_selection == "a_priori":
            chosen = "threshold fixed a priori (the caller's statement)"
        else:
            chosen = "how the threshold was selected is unstated"
        return f"{measured}; {chosen}"

    def summary(self) -> str:
        verdict = "ALLOWED" if self.allowed else "REFUSED"
        return (f"{self.decision_id} @ {self.proposed_threshold}: {verdict} — "
                f"{self.evidence()} | " + "; ".join(self.reasons))


def evaluate_promotion(decision_id: str, *, proposed_threshold: float,
                       floor: float, model_version: str,
                       max_unavailable_rate: float,
                       max_error_rate: float,
                       selection_ids: frozenset[str],
                       outcomes: Sequence[Outcome] | None = None,
                       n_shadowed: Optional[int] = None,
                       n_unavailable: Optional[int] = None) -> PromotionVerdict:
    """Decide whether a slice's threshold may be lowered, on that slice's evidence.

    `floor` has no default and that is deliberate: `DOC 18 §24` requires selective
    accuracy above a floor and prints no number, so the number is the caller's to
    state and to defend. Everything else is read from the shadow store.

    `max_error_rate` has no default for the same reason, and asks a different question
    from `floor`. The floor is checked on what was **observed**; the error limit is
    checked on what the sample **certifies** — the exact upper bound on the error rate
    among the answers at or above the threshold. A floor of 0.98 is met by 30 of 30; a
    2 % error limit is not met until 149 of 149.

    `selection_ids` has no default either: the ids of the outcomes that chose
    `proposed_threshold`, or an empty `frozenset()` to state that it was fixed before
    any label was read. What is judged depends on where the outcomes come from:

      * **supplied** — judged exactly as given, and any overlap with the selection set
        is refused. The caller said these are the test set; an overlap is the caller's
        mistake, and the gate names it rather than quietly dropping rows.
      * **read from the store** — the store holds every labelled row of the cohort,
        calibration rows included, so what is judged is the cohort **minus** the
        selection set, computed here from a fresh read. A selection id the store does
        not hold is refused: a selection set from another store proves nothing here.
        And the selection must be **drawn**, not chosen — the calibration half of the
        keyed split — because here the gate itself removes it from judgement, and
        without that check `selection_ids` would be a way to exclude the answers that
        were wrong.
    """
    rule = policy(decision_id)
    policy_version = rule.version
    reasons: list[str] = []
    selection_stated = is_selection_set(selection_ids)
    selection = (frozenset(i.strip() for i in selection_ids)
                 if selection_stated else frozenset())
    if not selection_stated:
        reasons.append(
            "`selection_ids` must be a set of outcome ids — the outcomes that chose "
            "this threshold — or an empty frozenset() to state that it was fixed "
            f"before any label was read; {type(selection_ids).__name__} is neither")
    unknown_selection = 0
    undrawn = 0
    if outcomes is None:
        cohort = list(_outcomes(decision_id, model_version=model_version,
                                policy_version=policy_version))
        held = {o.outcome_id for o in cohort if o.outcome_id}
        unknown_selection = len(selection - held)
        supplied = [o for o in cohort if o.outcome_id not in selection]
        # Here the GATE decides what is judged, by removing the selection set — so a
        # hand-picked set could remove exactly the wrong answers, and v2 would have
        # opened a door v1 did not have. A keyed calibration half is an upper tail of
        # `bounds.split_position`; anything left to judge above its lowest member means
        # the excluded set was chosen rather than drawn.
        excluded = selection & held
        if excluded:
            cut = min(split_position(i) for i in excluded)
            undrawn = sum(1 for o in supplied
                          if o.outcome_id and split_position(o.outcome_id) >= cut)
    else:
        supplied = list(outcomes)
    labelled = [o for o in supplied
                if o.answer.decision_id == decision_id
                and o.answer.model_version == model_version
                and o.answer.policy_version == policy_version]
    mismatched = len(supplied) - len(labelled)
    shadowed = (n_shadowed if n_shadowed is not None else _shadowed(
        decision_id, model_version=model_version, policy_version=policy_version))
    unavailable = (n_unavailable if n_unavailable is not None else _unavailable(
        decision_id, model_version=model_version, policy_version=policy_version))

    if rule.risk_class == "never_autonomous":
        reasons.append(
            "`DOC 18 §9`: this decision is never autonomous by the provider alone, "
            "whatever the evidence says")
    if not 0.0 < proposed_threshold <= 1.0:
        reasons.append(
            f"{proposed_threshold} is not a reachable threshold; a promotion that "
            "leaves it above 1.0 promotes nothing")
    if proposed_threshold < rule.escalation_threshold:
        reasons.append(
            f"the proposed auto threshold {proposed_threshold} is below the "
            f"escalation threshold {rule.escalation_threshold}, which inverts the "
            "bands")
    if len(labelled) < MIN_LABELLED:
        reasons.append(
            f"{len(labelled)} labelled outcomes for this exact cohort is below "
            f"{MIN_LABELLED}. Use `shadow.label_candidates()` to sample answered "
            "rows, including agreements; `shadow.disagreements()` is only for triage")
    if not model_version or model_version.endswith(("latest", "preview")):
        reasons.append(
            f"{model_version!r} is not a pinned version. `DOC 18 §11` refuses an "
            "alias, and a threshold tuned against one version silently applies to "
            "the next")
    if mismatched:
        reasons.append(
            f"{mismatched} labelled outcomes belong to another decision, model or "
            f"policy version; only {model_version!r}/{policy_version!r} can support "
            "this promotion")
    if not math.isfinite(floor) or not 0.0 <= floor <= 1.0:
        reasons.append("the selective-accuracy floor must be between 0 and 1")
    if (not math.isfinite(max_unavailable_rate)
            or not 0.0 <= max_unavailable_rate <= 1.0):
        reasons.append("the caller's unavailable-rate limit must be between 0 and 1")
    if shadowed < MIN_SHADOWED:
        reasons.append(
            f"{shadowed} answered decisions for this exact model and policy version "
            f"is below {MIN_SHADOWED}")
    attempts = shadowed + unavailable
    unavailable_rate = unavailable / attempts if attempts else None
    if (unavailable_rate is not None
            and math.isfinite(max_unavailable_rate)
            and 0.0 <= max_unavailable_rate <= 1.0
            and unavailable_rate > max_unavailable_rate):
        reasons.append(
            f"provider unavailable rate {unavailable_rate:.3f} exceeds the "
            f"caller-supplied limit {max_unavailable_rate:.3f}")

    # ── v2: the error limit, and the separation of choosing from judging ──────
    error_limit_stated = (
        isinstance(max_error_rate, (int, float)) and not isinstance(max_error_rate, bool)
        and math.isfinite(max_error_rate) and 0.0 < max_error_rate < 1.0)
    n_needed = None
    if error_limit_stated:
        n_needed = n_needed_for_zero_error_bound(max_error_rate, BOUND_CONFIDENCE)
    else:
        reasons.append(
            f"the caller's max_error_rate must be strictly between 0 and 1, not "
            f"{max_error_rate!r}: 0 is a promise no finite sample can bound — no error "
            "in n answers still bounds the rate only at 1 - 0.05^(1/n) — and 1 limits "
            "nothing")
    judged_ids = [(o.outcome_id or "").strip() for o in supplied]
    named = [i for i in judged_ids if i]
    overlap = len({i for i in named if i in selection})
    if overlap:
        reasons.append(
            f"{overlap} of the {len(supplied)} outcomes judged here also selected the "
            "threshold. A threshold chosen and graded on the same answers reports its "
            "own fit, which is optimistic by construction; judge it on outcomes the "
            "selection never saw (`bounds.split_outcomes`)")
    anonymous = len(judged_ids) - len(named)
    if selection and anonymous:
        reasons.append(
            f"{anonymous} of the outcomes judged here carry no outcome_id, so they "
            f"cannot be shown disjoint from the {len(selection)} that selected the "
            "threshold")
    repeated = len(named) - len(set(named))
    if repeated:
        reasons.append(
            f"{repeated} outcome ids appear more than once among the outcomes judged "
            "here. One answer counted twice is a sample size the evidence does not have")
    if undrawn:
        reasons.append(
            f"the {len(selection)} selection ids are not the calibration half of a keyed "
            f"split: {undrawn} of the outcomes left to judge hash above the lowest of "
            "them, so the excluded set was chosen rather than drawn. Read from the store, "
            "the gate removes the selection set from what it judges, and a hand-picked "
            "set could remove exactly the wrong answers. `jev_promotion select` draws it "
            "(`bounds.split_outcomes`); re-run it after new labels arrive")
    if unknown_selection:
        reasons.append(
            f"{unknown_selection} of the {len(selection)} selection ids are not "
            "labelled outcomes of this exact cohort in the store, so they cannot be "
            "excluded from what is judged. A selection set drawn from another store or "
            "cohort says nothing about this one")

    measured = None
    bound = lower = None
    n_selective = sum(
        1 for o in labelled if o.answer.confidence >= proposed_threshold)
    if labelled:
        measured = report(labelled, auto_threshold=proposed_threshold)
        if n_selective < MIN_LABELLED:
            reasons.append(
                f"only {n_selective} labelled answers meet the proposed threshold; "
                f"at least {MIN_LABELLED} are required to measure selective accuracy")
        if measured.selective_accuracy is None:
            reasons.append(
                f"no labelled decision reached {proposed_threshold}, so the "
                "threshold's accuracy is unmeasured rather than high — "
                "`DOC 18 §10`'s metric is accuracy WHERE confidence clears it")
        elif measured.selective_accuracy < floor:
            reasons.append(
                f"selective accuracy {measured.selective_accuracy:.3f} is below the "
                f"floor of {floor} at that threshold")
        if measured.false_auto_actions:
            reasons.append(
                f"{measured.false_auto_actions} of the decisions that would have "
                "acted were wrong")
        errors = measured.false_auto_actions
        bound = error_upper_bound(errors, n_selective, BOUND_CONFIDENCE)
        lower = accuracy_lower_bound(n_selective - errors, n_selective,
                                     BOUND_CONFIDENCE)
        if error_limit_stated and bound > max_error_rate:
            reasons.append(
                f"the {BOUND_CONFIDENCE:.0%} upper bound on the error rate at "
                f"{proposed_threshold} is {bound:.2%} ({errors} errors in {n_selective} "
                f"accepted answers), above the caller's max_error_rate of "
                f"{max_error_rate:.2%}. Bounding it at {max_error_rate:.2%} needs at "
                f"least {n_needed} accepted answers with zero errors — '{errors} errors' "
                "is what the sample showed, the bound is what it certifies")

    return PromotionVerdict(
        decision_id=decision_id, proposed_threshold=proposed_threshold,
        allowed=not reasons,
        reasons=tuple(reasons) or ("every condition is met",),
        n_shadowed=shadowed, n_unavailable=unavailable,
        n_labelled=len(labelled), n_selective=n_selective,
        selective_accuracy=measured.selective_accuracy if measured else None,
        coverage=measured.coverage if measured else None,
        false_auto_actions=measured.false_auto_actions if measured else None,
        model_version=model_version,
        max_error_rate=max_error_rate if error_limit_stated else None,
        error_upper_bound=bound, accuracy_lower_bound=lower,
        n_needed_for_bound=n_needed, bound_confidence=BOUND_CONFIDENCE,
        threshold_selection=("held_out" if selection
                             else "a_priori" if selection_stated else "unstated"),
        n_selection=len(selection), selection_ids=selection)


def promote(decision_id: str, *, proposed_threshold: float, floor: float,
            model_version: str, max_unavailable_rate: float,
            max_error_rate: float, selection_ids: frozenset[str],
            by: str, note: str = "") -> str:
    """Record a promotion, and re-read the evidence rather than trusting a verdict.

    `DOC 18 §24` criterion 12 wants rollback in one change, so this writes a new
    policy **version** with the promoted threshold; the previous version stays
    readable and rolling back is selecting it, never editing a number back.

    The verdict is recomputed here even if the caller already has one. F12 learned
    that the hard way: a gate that runs once is the gate a candidate walks past, and
    the gap between deciding and recording is where a stale verdict gets used.

    `max_error_rate` and `selection_ids` pass straight through to
    `evaluate_promotion`, which judges the store's cohort minus the selection set.
    The row records the bound, the limit, how the threshold was selected and the exact
    ids that selected it, so an auditor can recompute the split instead of trusting it.
    """
    if not (by or "").strip():
        raise DecisionError(
            "a promotion needs whoever made it. This is the number that decides how "
            "much of a workflow runs without a person; an unattributed one cannot be "
            "questioned later.")
    verdict = evaluate_promotion(decision_id, proposed_threshold=proposed_threshold,
                                 floor=floor, model_version=model_version,
                                 max_unavailable_rate=max_unavailable_rate,
                                 max_error_rate=max_error_rate,
                                 selection_ids=selection_ids)
    if not verdict.allowed:
        raise DecisionError(f"refused: {verdict.summary()}")

    rule = policy(decision_id)
    version = _next_version(decision_id, rule)
    promotion_id = f"pr_{uuid.uuid4().hex[:16]}"
    with _lock:
        conn = _connect()
        conn.execute(
            """INSERT INTO decision_promotions
               (id, decision_id, from_version, to_version, from_threshold,
                to_threshold, floor, model_version, n_shadowed, n_unavailable,
                max_unavailable_rate, n_labelled, n_selective, selective_accuracy,
                max_error_rate, bound_confidence, error_upper_bound,
                accuracy_lower_bound, n_needed_for_bound, n_selective_errors,
                threshold_selection, n_selection, selection_ids,
                promoted_by, note, created_at, active)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1)""",
            (promotion_id, decision_id, rule.version, version,
             rule.auto_action_threshold, proposed_threshold, floor, model_version,
             verdict.n_shadowed, verdict.n_unavailable, max_unavailable_rate,
             verdict.n_labelled, verdict.n_selective, verdict.selective_accuracy,
             verdict.max_error_rate, verdict.bound_confidence,
             verdict.error_upper_bound, verdict.accuracy_lower_bound,
             verdict.n_needed_for_bound, verdict.false_auto_actions,
             verdict.threshold_selection, verdict.n_selection,
             json.dumps(sorted(verdict.selection_ids)),
             by, note, time.time()))
        conn.execute(
            "UPDATE decision_promotions SET active = 0 WHERE decision_id = ? "
            "AND id != ?", (decision_id, promotion_id))
        conn.commit()
    return promotion_id


def active_threshold(decision_id: str) -> float:
    """The threshold in force: the promoted one, or the policy's own if none.

    Read by exactly one `app/` site — `cognition.turn_tasks`, the allowed decision
    host — and only when `PLATFORM_JEV_ROUTING` is on, so a promotion is inert until that
    flag is set (and `brain.py`, the answer path, never reads it). It is deliberately
    NOT wired into `DecisionPolicy.decide_action` (that would make a promotion change
    behaviour the moment it is written); the flag-gated read keeps the policy's frozen
    `UNREACHABLE` intact. `DOC 18 §13` J2's gate — an end-to-end comparison
    (`scripts/jev_route_compare.py`) — must be run before the flag is trusted live.
    """
    rule = policy(decision_id)
    with _lock:
        conn = _connect()
        row = conn.execute(
            "SELECT to_threshold FROM decision_promotions WHERE decision_id = ? "
            "AND active = 1", (decision_id,)).fetchone()
    return float(row["to_threshold"]) if row else rule.auto_action_threshold


def rollback(decision_id: str, *, by: str) -> Optional[str]:
    """Deactivate the active promotion. One change, as `DOC 18 §24` requires.

    Returns the id of what was rolled back, or `None` when nothing was active. It
    does **not** need a verdict: rolling back towards refusing more is always safe,
    which is the asymmetry that makes it a one-liner and promotion a gate.
    """
    if not (by or "").strip():
        raise DecisionError("a rollback needs whoever made it")
    with _lock:
        conn = _connect()
        row = conn.execute(
            "SELECT id FROM decision_promotions WHERE decision_id = ? AND active = 1",
            (decision_id,)).fetchone()
        if row is None:
            return None
        conn.execute(
            "UPDATE decision_promotions SET active = 0, note = note || ? "
            "WHERE id = ?", (f" | rolled back by {by}", row["id"]))
        conn.commit()
    return row["id"]


def history(decision_id: str = "") -> tuple[dict[str, Any], ...]:
    sql = ["SELECT * FROM decision_promotions"]
    args: list[Any] = []
    if decision_id:
        sql.append("WHERE decision_id = ?")
        args.append(decision_id)
    sql.append("ORDER BY created_at")
    with _lock:
        conn = _connect()
        rows = conn.execute(" ".join(sql), args).fetchall()
    return tuple(dict(r) for r in rows)


# ── the store ────────────────────────────────────────────────────────────────

_SCHEMA = """
CREATE TABLE IF NOT EXISTS decision_promotions (
    id                 TEXT PRIMARY KEY,
    decision_id        TEXT NOT NULL,
    from_version       TEXT NOT NULL,
    to_version         TEXT NOT NULL,
    from_threshold     REAL NOT NULL,
    to_threshold       REAL NOT NULL,
    floor              REAL NOT NULL,
    model_version      TEXT NOT NULL,
    n_shadowed         INTEGER NOT NULL,
    n_unavailable      INTEGER NOT NULL DEFAULT 0,
    max_unavailable_rate REAL NOT NULL DEFAULT 0.0,
    n_labelled         INTEGER NOT NULL,
    n_selective        INTEGER NOT NULL DEFAULT 0,
    selective_accuracy REAL,
    max_error_rate     REAL,
    bound_confidence   REAL,
    error_upper_bound  REAL,
    accuracy_lower_bound REAL,
    n_needed_for_bound INTEGER,
    n_selective_errors INTEGER,
    threshold_selection TEXT NOT NULL DEFAULT 'unrecorded',
    n_selection        INTEGER NOT NULL DEFAULT 0,
    selection_ids      TEXT NOT NULL DEFAULT '[]',
    promoted_by        TEXT NOT NULL,
    note               TEXT NOT NULL DEFAULT '',
    created_at         REAL NOT NULL,
    active             INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_decision_promotions_active
    ON decision_promotions(decision_id, active);
"""

#: Columns added after the table first shipped, each with the literal statement an
#: existing install runs. The v2 bound columns are **nullable** on purpose: a row written before v2 had
#: no bound computed, and NULL says "not measured" where a 0.0 default would say "no
#: error was possible" about a promotion that never asked. `threshold_selection`
#: defaults to 'unrecorded' for the same reason — not 'a_priori', which is a claim.
_ADDED_COLUMNS: tuple[tuple[str, str], ...] = (
    ("n_unavailable",
     "ALTER TABLE decision_promotions ADD COLUMN n_unavailable INTEGER NOT NULL DEFAULT 0"),
    ("max_unavailable_rate",
     "ALTER TABLE decision_promotions ADD COLUMN max_unavailable_rate "
     "REAL NOT NULL DEFAULT 0.0"),
    ("n_selective",
     "ALTER TABLE decision_promotions ADD COLUMN n_selective INTEGER NOT NULL DEFAULT 0"),
    ("max_error_rate",
     "ALTER TABLE decision_promotions ADD COLUMN max_error_rate REAL"),
    ("bound_confidence",
     "ALTER TABLE decision_promotions ADD COLUMN bound_confidence REAL"),
    ("error_upper_bound",
     "ALTER TABLE decision_promotions ADD COLUMN error_upper_bound REAL"),
    ("accuracy_lower_bound",
     "ALTER TABLE decision_promotions ADD COLUMN accuracy_lower_bound REAL"),
    ("n_needed_for_bound",
     "ALTER TABLE decision_promotions ADD COLUMN n_needed_for_bound INTEGER"),
    ("n_selective_errors",
     "ALTER TABLE decision_promotions ADD COLUMN n_selective_errors INTEGER"),
    ("threshold_selection",
     "ALTER TABLE decision_promotions ADD COLUMN threshold_selection "
     "TEXT NOT NULL DEFAULT 'unrecorded'"),
    ("n_selection",
     "ALTER TABLE decision_promotions ADD COLUMN n_selection INTEGER NOT NULL DEFAULT 0"),
    ("selection_ids",
     "ALTER TABLE decision_promotions ADD COLUMN selection_ids TEXT NOT NULL DEFAULT '[]'"),
)


def _connect() -> sqlite3.Connection:
    global _conn
    if _conn is not None:
        return _conn
    from .. import conversations as _conversations  # local: never a cycle

    _conversations.guard_production_db(settings.DB_PATH)
    conn = sqlite_store.connect(
        settings.DB_PATH, check_same_thread=False, busy_timeout_ms=10000,
        journal_mode="WAL", foreign_keys=False)
    conn.executescript(_SCHEMA)
    existing = {row["name"] for row in conn.execute(
        "PRAGMA table_info(decision_promotions)").fetchall()}
    for name, statement in _ADDED_COLUMNS:
        if name not in existing:
            conn.execute(statement)
    conn.commit()
    _conn = conn
    return conn


def init_db() -> None:
    with _lock:
        _connect()


def close() -> None:
    global _conn
    with _lock:
        if _conn is not None:
            try:
                _conn.close()
            finally:
                _conn = None


def _next_version(decision_id: str, rule: DecisionPolicy) -> str:
    with _lock:
        conn = _connect()
        n = conn.execute(
            "SELECT COUNT(*) AS n FROM decision_promotions WHERE decision_id = ?",
            (decision_id,)).fetchone()["n"]
    return f"v{n + 1}"


def _outcomes(decision_id: str, *, model_version: str,
              policy_version: str) -> tuple[Outcome, ...]:
    from .shadow import outcomes

    return outcomes(decision_id, model_version=model_version,
                    policy_version=policy_version)


def _shadowed(decision_id: str, *, model_version: str,
              policy_version: str) -> int:
    from .shadow import answered_count

    return answered_count(decision_id, model_version=model_version,
                          policy_version=policy_version)


def _unavailable(decision_id: str, *, model_version: str,
                 policy_version: str) -> int:
    from .shadow import unavailable_count

    return unavailable_count(decision_id, model_version=model_version,
                             policy_version=policy_version)


def unpromoted() -> tuple[str, ...]:
    """Every decision still refusing to act. All of them today, and that is the state."""
    from .policies import POLICIES

    return tuple(p.decision_id for p in POLICIES
                 if active_threshold(p.decision_id) > 1.0)


__all__ = ["MIN_LABELLED", "MIN_SHADOWED", "PromotionVerdict", "active_threshold",
           "close", "evaluate_promotion", "history", "init_db", "promote",
           "rollback", "unpromoted"]
