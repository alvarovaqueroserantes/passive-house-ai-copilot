#!/usr/bin/env python3
"""Bootstrap evaluation for turn.route: REAL Jev decisions on curated realistic questions,
labelled honestly, toward the promotion gate — WITHOUT production traffic.

LEGITIMACY, stated plainly. The shadow rows are real: each question runs through the SAME
`classify_turn_intent` + rule + Jev the platform uses, producing the exact `turn.route`
state a live turn would. The labels are an honest judgement of the correct route per the
route definitions (NOT copied from the rule or from Jev — the rule is wrong on several,
which is the point). This is a curated, diverse BOOTSTRAP cohort; it is NOT live production
traffic. A promotion made on it must be re-validated on real traffic (turn on shadow in
production) before it is trusted live. It is not gaming: rows come from real components,
labels are honest, questions are diverse and never duplicated to inflate a count.

THE V2 REPORT (2026-09-30). The first report printed "selective accuracy 1.0" at the
threshold it had just chosen on the same 119 questions. `--report` now prints what the
sample certifies instead, in the order that keeps choosing apart from judging:

  1. JEV's and the rule's accuracy on every answered question, each as an exact 95 %
     lower bound beside the observed count, and the exact McNemar test on the questions
     where exactly one of them was right — the only questions that say which is better;
  2. a keyed calibration/test split of the stored rows (`bounds.split_outcomes`);
  3. Learn-then-Test on the calibration half, every step printed, including the stop;
  4. `promotion.evaluate_promotion` on the TEST half, at the threshold LTT selected (and
     at `--threshold` if given), with the error bound, coverage per route label, and the
     McNemar test of the wired route (Jev above the threshold, the rule below) against
     the rule alone.

It reads the latest labelled bootstrap row per question for the exact cohort, read-only,
so it costs nothing and can be re-run against a copy of any store that holds the rows.
It also prints how many DISTINCT projected states the questions produce: the provider is
shown only that state, so questions sharing one are answered from an identical input.

    export PLATFORM_DB_PATH=.../arx.sqlite3
    cd ai-svc && .venv/bin/python -m scripts.jev_bootstrap_eval --dry-run
    PLATFORM_JEV_ENABLED=1 .venv/bin/python -m scripts.jev_bootstrap_eval --by claude-bootstrap-eval
    .venv/bin/python -m scripts.jev_bootstrap_eval --report \\
        --floor 0.95 --max-unavailable 0.05 --max-error 0.02 [--threshold 0.70]
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Sequence

from app.brain import classify_turn_intent
from app.decision_models import ChoiceQuestion, bounds, policy, promotion, shadow
from app.decision_models.calibration import Outcome
from app.decision_models.jev_adapter import available
from app.decision_models.projection import projection_hash
from app.decision_models.schemas import DecisionAnswer, DecisionError
from app.settings import settings

DECISION = "turn.route"
DATASET = Path(__file__).with_name("jev_route_eval.jsonl")
#: The turn id prefix this script records under, and the one `--report` reads back.
TURN_PREFIX = "eval-"


def _load() -> list[dict]:
    entries = []
    for line in DATASET.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            entries.append(json.loads(line))
    return entries


# ── the v2 report ────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class EvalRow:
    """One bootstrap question as the store recorded it: both answerers and the label."""

    row_id: str
    turn_id: str
    label: str
    jev: str
    confidence: float
    rule: str
    state_hash: str
    model_version: str
    policy_version: str

    @property
    def jev_correct(self) -> bool:
        return self.jev == self.label

    @property
    def rule_correct(self) -> bool:
        return self.rule == self.label

    def outcome(self) -> Outcome:
        """The row as the gate sees it, identified by its shadow row id."""
        return Outcome(
            answer=DecisionAnswer(
                decision_id=DECISION, value=self.jev, confidence=self.confidence,
                model="jev", model_version=self.model_version,
                policy_version=self.policy_version),
            correct=self.jev_correct, outcome_id=self.row_id)


def _turn_order(turn_id: str) -> tuple[int, str]:
    suffix = turn_id[len(TURN_PREFIX):]
    return (int(suffix), turn_id) if suffix.isdigit() else (sys.maxsize, turn_id)


def stored_rows(*, model_version: str, policy_version: str) -> list[EvalRow]:
    """The latest labelled, answered bootstrap row per question, for one exact cohort.

    Opened read-only: a report must not be able to change the evidence it reports.
    The LATEST row per turn id, because the bootstrap has been run more than once — at
    52 % before the shared routing signals were enriched and at 94.1 % after — and each
    run records fresh rows; an older row describes a state the rule no longer produces.
    """
    try:
        conn = sqlite3.connect(f"file:{settings.DB_PATH}?mode=ro", uri=True)
    except sqlite3.OperationalError:
        return []  # no store at that path: nothing recorded, not an error
    conn.row_factory = sqlite3.Row
    try:
        try:
            rows = conn.execute(
                "SELECT id, turn_id, rule_value, jev_value, jev_confidence, "
                "labelled_value, state_hash, model_version, policy_version "
                "FROM decision_shadow WHERE decision_id = ? AND model_version = ? "
                "AND policy_version = ? AND error = '' AND jev_value IS NOT NULL "
                "AND labelled_value IS NOT NULL AND turn_id LIKE ? "
                "ORDER BY created_at, id",
                (DECISION, model_version, policy_version,
                 TURN_PREFIX + "%")).fetchall()
        except sqlite3.OperationalError:
            return []  # the store has no shadow table yet
    finally:
        conn.close()
    latest = {r["turn_id"]: r for r in rows}  # ordered by time: the last one wins
    return [EvalRow(row_id=r["id"], turn_id=r["turn_id"],
                    label=json.loads(r["labelled_value"]),
                    jev=json.loads(r["jev_value"]),
                    confidence=float(r["jev_confidence"] or 0.0),
                    rule=json.loads(r["rule_value"]),
                    state_hash=r["state_hash"], model_version=r["model_version"],
                    policy_version=r["policy_version"])
            for r in sorted(latest.values(), key=lambda r: _turn_order(r["turn_id"]))]


def _bounded(correct: int, n: int) -> str:
    if not n:
        return "unmeasured (no answered question)"
    return (f"{correct}/{n} observed, >={bounds.accuracy_lower_bound(correct, n):.1%} "
            f"({bounds.BOUND_CONFIDENCE:.0%} lower bound)")


def _mcnemar_line(title: str, b: int, c: int) -> str:
    return (f"{title}: b={b} c={c} discordant={b + c}  exact two-sided "
            f"p={bounds.mcnemar_exact(b, c):.4g}")


def _per_lane(rows: Sequence[EvalRow], threshold: float,
              options: Sequence[str]) -> list[str]:
    """Coverage and error per honest route label: `DOC 18 §12` is about slices."""
    lines = [f"    per route label at t>={threshold} (test half):"]
    for route in options:
        lane = [r for r in rows if r.label == route]
        accepted = [r for r in lane if r.confidence >= threshold]
        errors = sum(1 for r in accepted if not r.jev_correct)
        coverage = f"{len(accepted) / len(lane):.0%}" if lane else "n/a"
        bound = (f"error<={bounds.error_upper_bound(errors, len(accepted)):.1%}"
                 if accepted else "error bound n/a (nothing accepted)")
        lines.append(f"      {route:<13} n={len(lane):<3} accepted={len(accepted):<3} "
                     f"coverage={coverage:<5} errors={errors:<2} {bound}")
    return lines


def v2_report(rows: Sequence[EvalRow], *, model_version: str, policy_version: str,
              floor: float, max_unavailable: float, max_error: float,
              delta: float = 0.05, test_fraction: float = 0.5,
              grid: Sequence[float] = bounds.DEFAULT_GRID,
              threshold: Optional[float] = None
              ) -> tuple[list[str], Optional[promotion.PromotionVerdict]]:
    """Every figure the v2 gate stands on, as printable ASCII lines, plus the verdict.

    The verdict returned is the one at the LTT-selected threshold when there is one,
    else the one at `--threshold`, else `None`. The operator threshold is labelled for
    what it is: held out only if it was fixed before this cohort was seen, and the
    0.70 of the first report was not.
    """
    if not rows:
        return ([f"no labelled bootstrap rows ({TURN_PREFIX}*) for {DECISION} "
                 f"{model_version}/{policy_version} in {settings.DB_PATH}. Run this "
                 "script live first, or point PLATFORM_DB_PATH at the store that has them."],
                None)
    options = policy(DECISION).allowed_options
    n = len(rows)
    lines = [
        f"{DECISION} v2 report  model={model_version}  policy={policy_version}",
        f"  labelled bootstrap questions={n}  distinct projected states="
        f"{len({r.state_hash for r in rows})}  (the provider is shown only the "
        "projected state)",
        f"  jev  accuracy, all answered : "
        f"{_bounded(sum(r.jev_correct for r in rows), n)}",
        f"  rule accuracy, same questions: "
        f"{_bounded(sum(r.rule_correct for r in rows), n)}",
        "  " + _mcnemar_line(
            "McNemar jev vs rule, no threshold (b=jev alone right, c=rule alone right)",
            sum(1 for r in rows if r.jev_correct and not r.rule_correct),
            sum(1 for r in rows if r.rule_correct and not r.jev_correct)),
    ]

    calibration, test = bounds.split_outcomes([r.outcome() for r in rows],
                                              test_fraction=test_fraction)
    lines.append(f"  split: keyed sha256 of the shadow row id, test_fraction="
                 f"{test_fraction}: calibration={len(calibration)} test={len(test)}")
    path = bounds.ltt_path(calibration, max_error_rate=max_error, delta=delta, grid=grid)
    selected = bounds.select_threshold(calibration, max_error_rate=max_error,
                                       delta=delta, grid=grid)
    lines.append(f"  Learn-then-Test on the calibration half, fixed sequence, "
                 f"max_error={max_error} delta={delta}:")
    for step in path:
        lines.append(f"    t>={step.threshold:<5} accepted={step.n_accepted:<4} "
                     f"errors={step.errors:<3} p={step.p_value:.4g}  "
                     f"{'certified' if step.rejected else 'STOP'}")
    need = bounds.n_needed_for_zero_error_bound(max_error, 1 - delta)
    if selected is None:
        lines.append(f"  LTT selected no threshold: a {max_error} limit at delta={delta} "
                     f"needs >= {need} accepted calibration answers with zero errors")
    else:
        lines.append(f"  LTT selected t={selected}")

    selection_ids = frozenset(o.outcome_id for o in calibration)
    by_id = {r.row_id: r for r in rows}
    test_rows = [by_id[o.outcome_id] for o in test]
    candidates: list[tuple[float, str]] = []
    if selected is not None:
        candidates.append((selected, "selected by LTT on the calibration half"))
    if threshold is not None:
        candidates.append((threshold, "operator-supplied: held out only if it was "
                                      "fixed without seeing this cohort"))
    verdict: Optional[promotion.PromotionVerdict] = None
    for t, why in candidates:
        v = promotion.evaluate_promotion(
            DECISION, proposed_threshold=t, floor=floor, model_version=model_version,
            max_unavailable_rate=max_unavailable, max_error_rate=max_error,
            selection_ids=selection_ids, outcomes=test)
        verdict = verdict or v
        lines.append(f"  verdict on the test half @ {t} ({why}):")
        lines.append(f"    {v.summary()}")
        lines.extend(_per_lane(test_rows, t, options))
        wired_right = [(r.jev_correct if r.confidence >= t else r.rule_correct)
                       for r in test_rows]
        lines.append("    " + _mcnemar_line(
            f"McNemar wired@{t} vs rule, test half (b=wired alone right, c=rule alone "
            "right)",
            sum(1 for w, r in zip(wired_right, test_rows) if w and not r.rule_correct),
            sum(1 for w, r in zip(wired_right, test_rows) if r.rule_correct and not w)))
    if not candidates:
        lines.append("  no threshold to judge. Pass --threshold T to see the test half "
                     "at T; it is a diagnostic, not a selection.")
    return lines, verdict


# ── the command ──────────────────────────────────────────────────────────────


def _gate_args_given(args) -> bool:
    return None not in (args.floor, args.max_unavailable, args.max_error)


def _print_report(args) -> int:
    model_version = args.model or settings.JEV_MODEL
    policy_version = policy(DECISION).version
    grid = (tuple(float(t) for t in args.grid.split(",")) if args.grid
            else bounds.DEFAULT_GRID)
    try:
        lines, verdict = v2_report(
            stored_rows(model_version=model_version, policy_version=policy_version),
            model_version=model_version, policy_version=policy_version,
            floor=args.floor, max_unavailable=args.max_unavailable,
            max_error=args.max_error, delta=args.delta,
            test_fraction=args.test_fraction, grid=grid, threshold=args.threshold)
    except DecisionError as exc:
        print(f"refused: {exc}")
        return 2
    for line in lines:
        print(line)
    return 0 if verdict is not None and verdict.allowed else 1


def main(argv=None) -> int:
    p = argparse.ArgumentParser(
        description="Bootstrap turn.route eval into real Jev shadow rows + honest labels")
    p.add_argument("--dry-run", action="store_true",
                   help="show label vs rule; call no provider, spend nothing")
    p.add_argument("--report", action="store_true",
                   help="the v2 report from rows already recorded; no provider call")
    p.add_argument("--by", default="claude-bootstrap-eval",
                   help="label author (kept honest: these are bootstrap, not human-expert)")
    p.add_argument("--model", default=None,
                   help="pinned model version (default: settings.JEV_MODEL)")
    p.add_argument("--floor", type=float, default=None,
                   help="selective-accuracy floor; yours to state, no default")
    p.add_argument("--max-unavailable", type=float, default=None,
                   dest="max_unavailable", help="provider unavailable-rate limit")
    p.add_argument("--max-error", type=float, default=None, dest="max_error",
                   help="limit on the 95%% upper bound of the error rate")
    p.add_argument("--delta", type=float, default=0.05,
                   help="Learn-then-Test family-wise error (default 0.05)")
    p.add_argument("--test-fraction", type=float, default=0.5, dest="test_fraction")
    p.add_argument("--grid", default="",
                   help="comma-separated LTT thresholds (default: bounds.DEFAULT_GRID)")
    p.add_argument("--threshold", type=float, default=None,
                   help="also judge this threshold on the test half (diagnostic)")
    args = p.parse_args(argv)

    if args.report:
        if not _gate_args_given(args):
            print("--report needs --floor, --max-unavailable and --max-error: the "
                  "gate's numbers are the caller's to state, and it has no defaults.")
            return 2
        return _print_report(args)

    entries = _load()
    rule_pol = policy(DECISION)
    opts = rule_pol.allowed_options
    bad = [e["q"] for e in entries if e["route"] not in opts]
    if bad:
        print(f"dataset has labels outside {list(opts)}: {bad[:3]}")
        return 2

    if args.dry_run:
        from app.decision_models.rules_adapter import RuleDecisionModel
        rule = RuleDecisionModel()
        rule_wrong = 0
        states: set[str] = set()
        for e in entries:
            intent = classify_turn_intent(e["q"], {"web_mode": "off"})
            state = {"has_workbook": bool(e["wb"]), "intent_signals": intent}
            states.add(projection_hash(rule_pol, state))
            rv = rule.evaluate(state, [ChoiceQuestion(DECISION, opts)]).answers[0].value
            if rv != e["route"]:
                rule_wrong += 1
            print(f"  [dry] label={e['route']:<12} rule={rv:<12} "
                  f"{'(rule off)' if rv != e['route'] else '':<10} «{e['q'][:48]}»")
        print(f"\n{len(entries)} entries; the rule disagrees with the honest label on "
              f"{rule_wrong} — headroom Jev could win or lose. No provider called.")
        print(f"{len(states)} distinct projected states: the provider sees only these, "
              "so questions sharing one are answered from an identical input.")
        return 0

    ok, why = available()
    if not ok:
        print(f"provider not reachable ({why}). Set PLATFORM_JEV_ENABLED=1 and TYPESAFE_API_KEY, "
              "or use --dry-run. Nothing was spent.")
        return 0
    print(f"running {len(entries)} REAL Jev decisions (one paid call each)...")

    q = ChoiceQuestion(DECISION, opts)
    correct = agreed = answered = 0
    for i, e in enumerate(entries):
        intent = classify_turn_intent(e["q"], {"web_mode": "off"})
        state = {"has_workbook": bool(e["wb"]), "intent_signals": intent}
        tid = f"{TURN_PREFIX}{i}"
        comp = shadow.compare(q, state, turn_id=tid)
        shadow.record(comp, turn_id=tid, state_hash=projection_hash(rule_pol, state))
        if comp.error or comp.jev_value is None:
            print(f"  {tid}: UNAVAILABLE ({comp.error})")
            continue
        answered += 1
        # label the just-recorded row (find it by the unique turn id)
        for cand in shadow.label_candidates(DECISION, limit=200):
            if cand["turn_id"] == tid:
                shadow.label(cand["id"], correct_value=e["route"], by=args.by)
                break
        if comp.jev_value == e["route"]:
            correct += 1
        if comp.agreed:
            agreed += 1
        mark = "OK" if comp.jev_value == e["route"] else "XX"
        print(f"  {mark} {tid}: jev={comp.jev_value:<12} label={e['route']:<12} "
              f"rule={comp.rule_value:<12} conf={comp.jev_confidence}")

    if answered:
        print(f"\nanswered={answered}  jev_correct={_bounded(correct, answered)}  "
              f"jev_agrees_rule={agreed}/{answered}")
        rep = shadow.slice_report(DECISION)
        print(f"cohort now: answered~{rep.n - rep.unavailable}, labelled={rep.labelled}.")
        if _gate_args_given(args):
            return _print_report(args)
        print("For the v2 verdict re-run with --report --floor F --max-unavailable R "
              "--max-error E (no provider call).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
