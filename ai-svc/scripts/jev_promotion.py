#!/usr/bin/env python3
"""Operator CLI for the Jev decision-promotion pipeline: label -> gate -> promote.

WHY THIS EXISTS. `app/decision_models/shadow.py` and `promotion.py` implement the whole
pipeline — sample answered rows, label them, compute the promotion verdict, write a
version-row promotion, roll it back — and every piece is unit-tested. But nothing in the
application calls any of it, so no shadow row is ever labelled and no threshold is ever
promoted: the pipeline had no human surface. This is that surface, and only that.

It never touches the answer path. `promote` writes an auditable version row into
`decision_promotions`; that row stays INERT until the live-routing wiring lands behind its
own human checkpoint. A promotion changes no behaviour on its own — `promotion.active_threshold`
is read by nothing yet, on purpose (see docs/cognitive-contracts.md, J2).

Point it at the store you mean, and export the DB path by hand (the test guard does not
protect a plain `python script.py`, so this is the operator's own responsibility):

    export PLATFORM_DB_PATH=/path/to/arx.sqlite3        # a production COPY is safest
    cd ai-svc && .venv/bin/python -m scripts.jev_promotion status

Subcommands (default decision: turn.route):
    status                        counts + slice report + the active threshold
    candidates [--limit N]        unlabelled answered rows to judge
    label --id ID --correct V --by NAME
    select   --max-error E [--delta D] [--test-fraction F] [--grid ...] --out FILE
    gate     --threshold T --floor F --max-unavailable R --max-error E
             (--selection-file FILE | --a-priori)
    promote  --threshold T --floor F --max-unavailable R --max-error E
             (--selection-file FILE | --a-priori) --by NAME [--note ...]
    rollback --by NAME
    history

The reachable gate is `promotion.MIN_LABELLED` (30) labelled + `promotion.MIN_SHADOWED`
(100) answered per EXACT model/policy cohort, plus a selective-accuracy floor, an
unavailable-rate and — since v2 — an error limit, all three yours to state and defend.
The error limit is checked on the exact 95 % UPPER BOUND, not on the observed rate: no
error in 65 accepted answers certifies 4.5 %, and 2 % needs 149 with none wrong. That is
NOT the 1,000-label official benchmark, which is a separate, later bar for active control.

v2 also separates choosing a threshold from judging it. `select` splits the labelled
cohort by a keyed hash, runs Learn-then-Test on the calibration half and writes the
calibration ids to FILE; `gate`/`promote --selection-file FILE` then judge the cohort
MINUS those ids. `--a-priori` states instead that the threshold was fixed before any
label was read — a claim the gate records and cannot check.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from app.decision_models import bounds, promotion, shadow
from app.decision_models.policies import policy
from app.decision_models.schemas import DecisionError
from app.settings import settings

DEFAULT_DECISION = "turn.route"


def _cohort(args) -> tuple[str, str, str]:
    decision = args.decision
    model_version = args.model or settings.JEV_MODEL
    policy_version = policy(decision).version
    return decision, model_version, policy_version


def cmd_status(args) -> int:
    decision, mv, pv = _cohort(args)
    rep = shadow.slice_report(decision)
    answered = shadow.answered_count(decision, model_version=mv, policy_version=pv)
    unavail = shadow.unavailable_count(decision, model_version=mv, policy_version=pv)
    active = promotion.active_threshold(decision)
    own = policy(decision).auto_action_threshold
    print(f"decision={decision}  model={mv}  policy={pv}")
    print(f"  answered (cohort)    : {answered}   (gate needs >= {promotion.MIN_SHADOWED})")
    print(f"  unavailable (cohort) : {unavail}")
    print(f"  labelled / awaiting  : {rep.labelled} / {rep.awaiting_label}   "
          f"(gate needs >= {promotion.MIN_LABELLED} labelled)")
    print(f"  agreement (NOT accuracy): {rep.agreement}")
    print(f"  mean_confidence      : {rep.mean_confidence}")
    print(f"  p95_latency_ms       : {rep.p95_latency_ms}")
    print(f"  active threshold     : {active}   (policy's own: {own}; a promoted number "
          f"is inert until live wiring, a separate checkpoint)")
    return 0


def cmd_candidates(args) -> int:
    decision, mv, pv = _cohort(args)
    rows = shadow.label_candidates(decision, model_version=mv, policy_version=pv,
                                   limit=args.limit)
    if not rows:
        print("no unlabelled answered rows for this cohort. Accumulate shadow traffic "
              "first: PLATFORM_JEV_ENABLED=1 + TYPESAFE_API_KEY on a running instance.")
        return 0
    for r in rows:
        print(f"{r['id']}  rule={r['rule_value']!r}  jev={r['jev_value']!r}  "
              f"agreed={r['agreed']}  conf={r['jev_confidence']}")
    print(f"\n{len(rows)} candidate(s). Label one with: "
          f"jev_promotion label --id <ID> --correct <VALUE> --by <you>")
    return 0


def cmd_label(args) -> int:
    correct: Any = args.correct
    shadow.label(args.id, correct_value=correct, by=args.by)
    print(f"labelled {args.id}: correct={correct!r} by={args.by}")
    return 0


def _selection(args) -> frozenset[str]:
    """The ids that chose the threshold: from a `select` file, or none (a priori).

    The file must belong to the cohort being judged. A selection written for another
    decision, model or policy version excludes nothing here and would be recorded as
    though it had, so it is refused before the gate ever sees it.
    """
    if args.a_priori:
        return frozenset()
    decision, mv, pv = _cohort(args)
    data = json.loads(Path(args.selection_file).read_text(encoding="utf-8"))
    cohort = (data.get("decision_id"), data.get("model_version"),
              data.get("policy_version"))
    if cohort != (decision, mv, pv):
        raise SystemExit(
            f"refused: {args.selection_file} was written for {cohort}, not for "
            f"{(decision, mv, pv)}")
    return frozenset(data["calibration_ids"])


def _verdict(args):
    decision, mv, _pv = _cohort(args)
    return promotion.evaluate_promotion(
        decision, proposed_threshold=args.threshold, floor=args.floor,
        model_version=mv, max_unavailable_rate=args.max_unavailable,
        max_error_rate=args.max_error, selection_ids=_selection(args))


def cmd_gate(args) -> int:
    v = _verdict(args)
    print(v.summary())
    print(f"  allowed={v.allowed}  labelled={v.n_labelled}  answered={v.n_shadowed}  "
          f"unavailable={v.n_unavailable}  n_selective={v.n_selective}")
    # Never the bare observed fraction: 65/65 reads as 1.0 and certifies 95.5 %.
    print(f"  {v.evidence()}")
    print(f"  coverage={v.coverage}  false_auto_actions={v.false_auto_actions}")
    if not v.allowed:
        for reason in v.reasons:
            print(f"  - {reason}")
    return 0 if v.allowed else 1


def _grid(args) -> tuple[float, ...]:
    if not args.grid:
        return bounds.DEFAULT_GRID
    return tuple(float(t) for t in args.grid.split(","))


def cmd_select(args) -> int:
    """Split the labelled cohort, run Learn-then-Test on the calibration half, write it.

    Prints every step of the fixed-sequence walk, including the one that stopped it,
    so "no threshold" arrives with its reason. Writes the calibration ids either way:
    they are what `gate --selection-file` must exclude, and a half that selected
    nothing still saw its labels.
    """
    decision, mv, pv = _cohort(args)
    cohort = shadow.outcomes(decision, model_version=mv, policy_version=pv)
    try:
        calibration, test = bounds.split_outcomes(cohort,
                                                  test_fraction=args.test_fraction)
        grid = _grid(args)
        path = bounds.ltt_path(calibration, max_error_rate=args.max_error,
                               delta=args.delta, grid=grid)
        chosen = bounds.select_threshold(calibration, max_error_rate=args.max_error,
                                         delta=args.delta, grid=grid)
    except DecisionError as exc:
        print(f"refused: {exc}")
        return 2
    print(f"decision={decision}  model={mv}  policy={pv}")
    print(f"  labelled cohort={len(cohort)}  calibration={len(calibration)}  "
          f"test={len(test)}  (keyed sha256 split, test_fraction={args.test_fraction})")
    print(f"  Learn-then-Test, fixed sequence: max_error={args.max_error}  "
          f"delta={args.delta}")
    for step in path:
        print(f"    t>={step.threshold:<5} accepted={step.n_accepted:<4} "
              f"errors={step.errors:<3} p={step.p_value:.4g}  "
              f"{'certified' if step.rejected else 'STOP'}")
    need = bounds.n_needed_for_zero_error_bound(args.max_error, 1 - args.delta)
    if chosen is None:
        print(f"  no threshold certified. At delta={args.delta} a {args.max_error} limit "
              f"needs >= {need} accepted calibration answers with zero errors.")
    else:
        print(f"  selected threshold: {chosen}  (judge it with gate --threshold "
              f"{chosen} --selection-file {args.out})")
    payload = {
        "method": "ltt-fixed-sequence", "decision_id": decision,
        "model_version": mv, "policy_version": pv,
        "max_error_rate": args.max_error, "delta": args.delta, "grid": list(grid),
        "test_fraction": args.test_fraction, "threshold": chosen,
        "calibration_ids": sorted(o.outcome_id for o in calibration),
        "test_ids": sorted(o.outcome_id for o in test),
    }
    Path(args.out).write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"  wrote {args.out}")
    return 0 if chosen is not None else 1


def cmd_promote(args) -> int:
    decision, mv, _pv = _cohort(args)
    try:
        pid = promotion.promote(
            decision, proposed_threshold=args.threshold, floor=args.floor,
            model_version=mv, max_unavailable_rate=args.max_unavailable,
            max_error_rate=args.max_error, selection_ids=_selection(args),
            by=args.by, note=args.note)
    except Exception as exc:  # noqa: BLE001 — print the refusal reasons, not a traceback
        print(f"promotion refused: {exc}")
        return 1
    print(f"promoted {decision} -> threshold {args.threshold} (id {pid}, by {args.by}).")
    print("NOTE: this writes an auditable version row and changes NO behaviour until the "
          "live-routing wiring lands behind its own human checkpoint.")
    return 0


def cmd_rollback(args) -> int:
    pid = promotion.rollback(args.decision, by=args.by)
    print(f"rolled back {pid}" if pid else "nothing active to roll back")
    return 0


def cmd_history(args) -> int:
    rows = promotion.history(args.decision)
    if not rows:
        print("no promotions recorded")
        return 0
    for h in rows:
        print(json.dumps(h, default=str))
    return 0


def main(argv=None) -> int:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--decision", default=DEFAULT_DECISION)
    common.add_argument("--model", default=None,
                        help="pinned model version (default: settings.JEV_MODEL)")

    parser = argparse.ArgumentParser(description="Jev decision-promotion operator CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", parents=[common])
    cand = sub.add_parser("candidates", parents=[common])
    cand.add_argument("--limit", type=int, default=50)
    lab = sub.add_parser("label", parents=[common])
    lab.add_argument("--id", required=True)
    lab.add_argument("--correct", required=True)
    lab.add_argument("--by", required=True)
    sel = sub.add_parser("select", parents=[common])
    sel.add_argument("--max-error", type=float, required=True, dest="max_error",
                     help="the error limit to certify; no default, it is yours")
    sel.add_argument("--delta", type=float, default=0.05)
    sel.add_argument("--test-fraction", type=float, default=0.5, dest="test_fraction")
    sel.add_argument("--grid", default="",
                     help="comma-separated thresholds (default: bounds.DEFAULT_GRID)")
    sel.add_argument("--out", required=True, help="where to write the selection file")
    for name in ("gate", "promote"):
        g = sub.add_parser(name, parents=[common])
        g.add_argument("--threshold", type=float, required=True)
        g.add_argument("--floor", type=float, required=True)
        g.add_argument("--max-unavailable", type=float, required=True,
                       dest="max_unavailable")
        g.add_argument("--max-error", type=float, required=True, dest="max_error",
                       help="limit on the 95%% upper bound of the error rate")
        how = g.add_mutually_exclusive_group(required=True)
        how.add_argument("--selection-file", dest="selection_file", default=None,
                         help="the file `select` wrote; its calibration ids are "
                              "excluded from what is judged")
        how.add_argument("--a-priori", action="store_true", dest="a_priori",
                         help="the threshold was fixed before any label was read")
        if name == "promote":
            g.add_argument("--by", required=True)
            g.add_argument("--note", default="")
    rb = sub.add_parser("rollback", parents=[common])
    rb.add_argument("--by", required=True)
    sub.add_parser("history", parents=[common])

    args = parser.parse_args(argv)
    handlers = {"status": cmd_status, "candidates": cmd_candidates, "label": cmd_label,
                "select": cmd_select, "gate": cmd_gate, "promote": cmd_promote,
                "rollback": cmd_rollback, "history": cmd_history}
    return handlers[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
