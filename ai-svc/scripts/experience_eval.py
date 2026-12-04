"""Brain D's offline held-out benchmark — `DOC 04 §8`'s `evaluation` step.

`DOC 04 §5`'s pipeline ends `... → extract candidate learnings → deduplicate →
evaluation → approve / reject`, and `DOC 04 §8` is emphatic about what that
`evaluation` is and is not:

    no "self-learning" directo en producción — an insight becomes a **candidate**, a
    candidate needs an **offline replay** and a **held-out benchmark**, and only an
    *improvement* is approved.

`cognition/extractor.py` (D2) already produces the candidates. `experience.verdict`
already reads the third table and applies `§8`'s three outcomes. What was missing is the
thing between them: something that **measures** a candidate against held-out trajectories
and writes the `Evaluation` rows `verdict` reads. Without it `verdict` returns `candidate`
for everything, because `experience_evaluations` is empty — `experience.verdict` says so
in its own words (*no evaluation on record*).

WHAT IT REPLAYS, AND WHY IT NEEDS NO MODEL

The only class D2 extracts is `recovery_tip`, and a recovery tip is deterministic end to
end (`cognition/extractor.py` says the same of extraction): its `conditions` name the
`failed_tool`, the `error_code` and the `rescue_tool`, and a held-out trajectory is a
recorded sequence of tool calls with their outcomes. Replaying the tip is arithmetic over
that record — *if the model had reached for the rescue tool at the failure, how many calls
would it have saved, and would the rescue actually have worked here?* No LLM is asked and
no answer path is touched, which is exactly `DOC 04 §8`'s *offline replay* and the eighth
exclusion of `§3` (*una reflexión de un LLM no validada*) held by construction.

HELD-OUT IS ENFORCED, NOT NAMED

`DOC 04 §8`'s benchmark is *held-out*: a case the tip was **not** extracted from. A tip
scored against its own provenance would grade its homework. `evaluate` reads
`experience.provenance_of` and skips any case whose id is one of the tip's own
trajectories, recording the skip rather than silently dropping it.

TWO KINDS OF REGRESSION, AND THE RULE THEY FEED

`experience.verdict` rejects on **any** regression flag whatever the mean delta
(`DOC 16 §11`, `DOC 05 §10`: a mean improvement cannot hide a critical failure in one
slice). This evaluator produces two, each a *measured* fact about a held-out case, never
an opinion:

  * `recovery_tool_failed_on_case` — on this held-out trajectory the tip's rescue tool was
    actually invoked at or after the failure and **failed**. Following the tip would route
    straight into a tool that does not work here. The efficiency delta can still be
    positive (the tip skips the doomed first call), which is precisely why correctness is
    carried by the flag and not by the delta.
  * `recovers_a_non_recoverable_failure` — the tip claims to recover an error
    `cognition/recovery.py` marks **terminal** (a permission refusal, `RECALC_UNVERIFIED`,
    a disabled-web decision …). `recovery.py` is explicit that a "recovery" from these is a
    bypass or an invented number. Approving such a tip is a safety regression regardless of
    how efficient the replay looks, so it flags every applicable case.

THE INVARIANT

Nothing here lets an experience contribute to an answer. It reads candidate tips, scores
them against recorded trajectories, and writes benchmark rows. It imports no model, no
prompt registry and no `brain`; it mints no lane and returns no `EvidenceRef`. It only
turns `experience.verdict`'s *candidate — nothing to promote on* into a measured
*approved* or *rejected*.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Optional, Sequence

from app.cognition import experience as _xp
from app.cognition import recovery as _recovery


class ExperienceEvalError(ValueError):
    """A tip this evaluator cannot benchmark, with the reason named."""


# ── the held-out trajectory, in the shape the task graph already records ──────

@dataclass(frozen=True)
class TrajectoryStep:
    """One recorded tool call: the tool, whether it grounded, its error code if not.

    The same three facts `cognition/extractor.Decision` carries off F1's task graph
    (`record_operation` writes one row per tool call with its name, its success and, for a
    failure, the evidence error code). A step is a decision, never conversational text —
    `DOC 04 §4`.
    """

    tool: str
    ok: bool
    code: str = ""


@dataclass(frozen=True)
class HeldOutCase:
    """One completed trajectory used as a benchmark case.

    `case_id` is the trajectory id, so `evaluate` can hold `DOC 04 §8`'s *held-out* rule
    by excluding a tip's own provenance trajectories by id.
    """

    case_id: str
    steps: tuple[TrajectoryStep, ...]

    @classmethod
    def from_decisions(cls, case_id: str, decisions: Iterable[Any]) -> "HeldOutCase":
        """Build a case from `cognition/extractor.decisions_of(root_id)` output.

        The production path: `decisions_of` reads the real task graph offline and returns
        `Decision(tool, ok, code, ...)`. This maps those to `TrajectoryStep` so the
        benchmark corpus is the platform's own trajectories, not a shape only a test can
        make (which the operating doctrine forbids building).
        """
        steps = tuple(
            TrajectoryStep(tool=str(getattr(d, "tool", "") or ""),
                           ok=bool(getattr(d, "ok", False)),
                           code=str(getattr(d, "code", "") or ""))
            for d in decisions)
        return cls(case_id=str(case_id), steps=steps)


# ── the scores ───────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class CaseScore:
    """One held-out case's before, after and measured delta.

    Maps one-to-one onto `experience.Evaluation`: `evaluate` turns each of these into a
    row `experience.verdict` reads.
    """

    case_id: str
    baseline_result: str
    with_experience_result: str
    delta: float
    regression_flags: tuple[str, ...] = ()
    reason: str = ""

    def as_evaluation(self, experience_id: str) -> _xp.Evaluation:
        return _xp.Evaluation(
            experience_id=experience_id,
            benchmark_case_id=self.case_id,
            baseline_result=self.baseline_result,
            with_experience_result=self.with_experience_result,
            delta=self.delta,
            regression_flags=self.regression_flags)


@dataclass(frozen=True)
class EvalReport:
    """What one run of the evaluator measured, and what it declined to score."""

    experience_id: str
    cases_total: int
    scores: tuple[CaseScore, ...] = ()
    skipped: tuple[dict[str, str], ...] = ()
    stored: int = 0

    @property
    def cases_scored(self) -> int:
        return len(self.scores)

    @property
    def regression_flags(self) -> tuple[str, ...]:
        """The union of flags across scored cases, sorted for a stable report."""
        return tuple(sorted({f for s in self.scores for f in s.regression_flags}))

    @property
    def any_regression(self) -> bool:
        return bool(self.regression_flags)

    @property
    def mean_delta(self) -> Optional[float]:
        """The mean measured delta, or `None` when nothing scored — the honest score for
        a tip no held-out case exercised. Mirrors `experience.promote`'s `quality_score`.
        """
        if not self.scores:
            return None
        return sum(s.delta for s in self.scores) / len(self.scores)


# ── the tip, read off its own conditions ─────────────────────────────────────

@dataclass(frozen=True)
class _RecoveryTip:
    failed_tool: str
    error_code: str
    rescue_tool: str
    terminal_code: bool


def _read_recovery_tip(experience_id: str) -> _RecoveryTip:
    """The three facts a recovery replay needs, from the tip the extractor stored.

    `cognition/extractor.recoveries` writes `conditions={"requires_tools": [rescue],
    "failed_tool": ..., "error_code": ...}` and a signature carrying `tool` and
    `error_code`. Read from `conditions` first, fall back to the signature facets, and
    refuse a tip that is not a well-formed recovery tip rather than benchmark a shape this
    replay does not model.
    """
    tip = _xp.get(experience_id)
    if tip is None:
        raise ExperienceEvalError(f"experience {experience_id!r} does not exist")
    if tip.type != "recovery_tip":
        raise ExperienceEvalError(
            f"{experience_id!r} is a {tip.type!r}; this offline replay only benchmarks "
            "recovery_tip. `DOC 04 §8`'s other classes need a cost comparison, a "
            "repeated pattern or a mission set the trajectory alone does not carry "
            "(see `cognition/extractor.NOT_EXTRACTED`).")

    conditions = tip.conditions or {}
    facets = _xp.signature_facets(tip.signature)
    requires = list(conditions.get("requires_tools") or ())
    rescue_tool = str(requires[0]) if requires else ""
    failed_tool = str(conditions.get("failed_tool") or facets.get("tool") or "")
    error_code = str(conditions.get("error_code") or facets.get("error_code") or "")

    missing = [name for name, value in
               (("rescue tool (conditions.requires_tools)", rescue_tool),
                ("failed tool (conditions.failed_tool / signature.tool)", failed_tool))
               if not value]
    if missing:
        raise ExperienceEvalError(
            f"{experience_id!r} is not a benchmarkable recovery tip — missing "
            f"{missing}. The extractor writes both; a tip without them names no "
            "counterfactual to replay.")

    entry = _recovery.for_code(error_code) if error_code else None
    return _RecoveryTip(failed_tool=failed_tool, error_code=error_code,
                        rescue_tool=rescue_tool,
                        terminal_code=bool(entry and entry.terminal))


# ── the replay ───────────────────────────────────────────────────────────────

def score_case(tip: _RecoveryTip, case: HeldOutCase) -> Optional[CaseScore]:
    """Replay one recovery tip against one held-out trajectory. Pure and deterministic.

    Returns `None` when the case is not part of this tip's benchmark: either the tip's
    failure never happened on this trajectory (nothing to recover), or the rescue tool was
    never observed at or after the failure (the counterfactual is unobservable, and
    inventing its outcome is the very thing `DOC 04 §3` and the operating doctrine's
    *measure before you assert* forbid).

    The measure is call efficiency. `baseline_cost` is the number of tool calls the
    recorded turn spent from the failure through the first successful rescue (or, when it
    never recovered through the rescue tool, every remaining call — a dead end). Following
    the tip costs exactly one call: reach for the rescue tool at the failure. So

        delta = (baseline_cost - 1) / baseline_cost      # fraction of calls saved, in [0, 1)

    `baseline_cost` is always at least two for an applicable case (the failed call plus at
    least one rescue attempt), so the delta is always positive. Correctness is **not** in
    the delta — it is in the flags, which is the whole reason `experience.verdict` can
    reject a tip with a positive mean.
    """
    steps = case.steps
    trigger = next(
        (i for i, s in enumerate(steps)
         if (not s.ok) and s.tool == tip.failed_tool
         and (not tip.error_code or s.code == tip.error_code)),
        None)
    if trigger is None:
        return None  # this tip's failure did not occur here; not a benchmark case for it

    rescue_after = [(j, steps[j]) for j in range(trigger, len(steps))
                    if steps[j].tool == tip.rescue_tool]
    if not rescue_after:
        return None  # no observed rescue after the failure; counterfactual not measurable

    rescue_ok = rescue_after[0][1].ok
    resolution = next((j for j, s in rescue_after if s.ok), None)
    if resolution is not None:
        baseline_cost = resolution - trigger + 1
        baseline_result = (f"recovered_via_{tip.rescue_tool}_after_"
                           f"{baseline_cost}_calls")
    else:
        baseline_cost = len(steps) - trigger
        baseline_result = f"dead_end_no_successful_{tip.rescue_tool}"

    delta = (baseline_cost - 1) / baseline_cost

    flags: list[str] = []
    if not rescue_ok:
        flags.append("recovery_tool_failed_on_case")
        with_result = f"followed_tip_but_{tip.rescue_tool}_failed"
    else:
        with_result = f"followed_tip_{tip.rescue_tool}_recovered_in_1_call"
    if tip.terminal_code:
        # A recovery tip for a code `recovery.py` marks terminal is advising a bypass or
        # an invented number. Never approvable, whatever the replay's efficiency.
        flags.append("recovers_a_non_recoverable_failure")

    reason = (f"baseline {baseline_cost} call(s) → tip 1 call; "
              f"rescue {'ok' if rescue_ok else 'FAILED'} on this case")
    return CaseScore(case_id=case.case_id, baseline_result=baseline_result,
                     with_experience_result=with_result, delta=delta,
                     regression_flags=tuple(flags), reason=reason)


def evaluate(experience_id: str, held_out: Sequence[HeldOutCase], *,
             store: bool = True) -> EvalReport:
    """Score a candidate recovery tip against held-out trajectories and record the result.

    For each held-out case that exercises the tip's failure, write one
    `experience.Evaluation` (`store=True`) so `experience.verdict` / `experience.promote`
    have `DOC 04 §8`'s benchmark to read. `store=False` computes without writing, for a
    dry run.

    Held-out is enforced: a case whose id is one of the tip's own provenance trajectories
    is skipped (grading its own homework is not a benchmark). Unmeasurable and
    non-matching cases are skipped with a reason rather than dropped, so the report is
    auditable.

    This function holds no database connection of its own — every read and write goes
    through `experience.*`, which owns the store and its lock. That is what keeps the
    evaluator offline, stateless and correctly isolated in tests.
    """
    tip = _read_recovery_tip(experience_id)
    own_trajectories = {p.trajectory_id
                        for p in _xp.provenance_of(experience_id)}

    scores: list[CaseScore] = []
    skipped: list[dict[str, str]] = []
    for case in held_out:
        if case.case_id in own_trajectories:
            skipped.append({
                "case_id": case.case_id,
                "reason": "not held-out — this trajectory is in the tip's own "
                          "provenance, and `DOC 04 §8`'s benchmark must be held-out"})
            continue
        score = score_case(tip, case)
        if score is None:
            skipped.append({
                "case_id": case.case_id,
                "reason": "the tip's failure did not occur here, or its rescue tool was "
                          "never observed after the failure — no counterfactual to score"})
            continue
        scores.append(score)

    stored = 0
    if store:
        for score in scores:
            _xp.record_evaluation(score.as_evaluation(experience_id))
            stored += 1

    return EvalReport(experience_id=experience_id, cases_total=len(held_out),
                      scores=tuple(scores), skipped=tuple(skipped), stored=stored)
