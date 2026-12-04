#!/usr/bin/env python3
"""Operator CLI for Brain D experience promotion: a HUMAN promotes an evaluated tip.

WHY THIS EXISTS. `app/cognition/experience.py` is the whole learning store — record a
candidate tip, record an offline benchmark `Evaluation`, read the promotion `verdict`,
`promote` (which RE-READS the verdict at approval time), retire. Every piece is
unit-tested, and Phase D1 writes the Evaluations the verdict reads. What was missing is a
*person's* surface: a way to look at what is eligible and press the button. This is that
surface, and only that.

PROMOTION IS NEVER AUTOMATIC. `DOC 04 §8`: *no "self-learning" directo en producción.* An
insight becomes a candidate; a candidate needs an offline replay and a held-out benchmark;
only a measured improvement is approved, and a human presses the button. So `promote` here
is deliberately a manual action that names the human, and the CLI refuses anything the
verdict does not make approved-eligible.

THE GATE IS RE-READ, NOT TRUSTED. `promote <id>` calls `experience.promote`, which
re-reads the `verdict` from the Evaluations on record *at the moment of approval* and
writes the status the verdict dictates. There is no way to hand it an `approved`: `record`
lands everything as `candidate`, and `promote` returns `approved` only when a held-out
benchmark measured a positive mean delta with no regression flag. A tip with no
evaluation, a neutral one, or a regressing one is REFUSED, and the CLI reports the reason.

WHAT IT IS NOT. It never touches the answer path, and an experience never becomes a
citable ref: `DOC 04 §19`'s first gate is that experience cannot satisfy a factual
Evidence Contract, and `DOC 04 §9` says a retrieved tip is *never citable as factual
knowledge*. This CLI only moves candidate -> approved so approved-only GUIDANCE retrieval
(`experience.retrieve`) can find it later. It mints no lane, invents no number, calls no
model.

Point it at the store you mean, and export the DB path by hand (the guard does not protect
a plain `python script.py`, so this is the operator's own responsibility):

    export PLATFORM_DB_PATH="$(mktemp -d)/arx.sqlite3"   # NEVER the production file
    cd ai-svc && .venv/bin/python -m scripts.experience_promotion status

Subcommands:
    status                     counts by lifecycle state
    candidates [--limit N]     candidate tips awaiting a human, each with its verdict
    show <id>                  one tip in full: fields, verdict, provenance
    promote <id> --by NAME     re-read the verdict and approve iff approved-eligible
    rollback <id> --by NAME    retire an approved tip (pull it from GUIDANCE retrieval)
    seed [--yes-scratch]       write synthetic candidates into a SCRATCH db to smoke-test

Every subcommand accepts --dry-run, which spends nothing and mutates nothing: for
`promote`/`rollback`/`seed` it previews the outcome and writes nothing at all.
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
import time

from app import sqlite_store
from app.cognition import experience
from app.settings import settings

log = logging.getLogger("arx.experience_promotion")

#: The lifecycle order to print, so `status` shows every state even at zero.
_STATE_ORDER = experience.STATUSES


def _read_conn():
    """A read-only connection for enumeration the public API does not expose.

    `experience.py` offers `get`/`verdict`/`promote`/`retrieve` but no "list by state",
    and `retrieve` returns approved rows only — so `status` and `candidates` read the
    `experience_items` table directly, exactly as `tests/test_experience.py` already does
    against `settings.DB_PATH`. `init_db()` runs first so the schema and the production
    guard (`guard_production_db`) are both in place; this connection only ever SELECTs,
    with the same pragma vector `experience._connect` uses.
    """
    experience.init_db()  # creates schema + runs guard_production_db(settings.DB_PATH)
    return sqlite_store.connect(
        settings.DB_PATH, check_same_thread=False, busy_timeout_ms=10000,
        journal_mode="WAL", foreign_keys=True)


def _stamp() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# ── read-only reporting ──────────────────────────────────────────────────────

def cmd_status(args) -> int:
    conn = _read_conn()
    try:
        counts = {s: 0 for s in _STATE_ORDER}
        for row in conn.execute(
                "SELECT status, COUNT(*) AS n FROM experience_items GROUP BY status"):
            counts[row["status"]] = row["n"]
    finally:
        conn.close()
    total = sum(counts.values())
    print(f"db={settings.DB_PATH}")
    print(f"experience_items: {total} total")
    for state in _STATE_ORDER:
        mark = "  (retrievable as GUIDANCE)" if state in experience.RETRIEVABLE else ""
        print(f"  {state:<20}: {counts[state]}{mark}")
    print("\nPromotion is a human action; nothing here is automatic. An approved tip is "
          "GUIDANCE for retrieval, never a citable ref (DOC 04 §8, §9, §19).")
    return 0


def cmd_candidates(args) -> int:
    conn = _read_conn()
    try:
        rows = conn.execute(
            "SELECT id, type, scope, trigger_signature, created_at "
            "FROM experience_items WHERE status = 'candidate' "
            "ORDER BY created_at DESC LIMIT ?", (max(1, args.limit),)).fetchall()
    finally:
        conn.close()
    if not rows:
        print("no candidate tips for this store. Extract trajectories (offline) and "
              "record evaluations (Phase D1) first, or run `seed --yes-scratch` against a "
              "scratch db to smoke-test the CLI.")
        return 0
    for r in rows:
        # `verdict` is read-only and uses experience's own connection; it re-reads the
        # recorded evaluations, so this preview is exactly what `promote` would decide.
        status, why = experience.verdict(r["id"])
        eligible = "PROMOTABLE" if status == "approved" else f"not yet ({status})"
        digest = r["trigger_signature"].split(":", 1)[0]
        print(f"{r['id']}  type={r['type']}  scope={r['scope']}  sig={digest}  "
              f"-> {eligible}")
        print(f"    verdict: {why}")
    print(f"\n{len(rows)} candidate(s). Promote one with: "
          f"experience_promotion promote <id> --by <you>")
    return 0


def _print_experience(xp) -> None:
    print(f"id        : {xp.id}")
    print(f"type      : {xp.type}")
    print(f"status    : {xp.status}"
          + ("  (retrievable as GUIDANCE)" if xp.retrievable else ""))
    print(f"scope     : {xp.scope}")
    print(f"owner     : {xp.owner or '(global)'}")
    print(f"signature : {xp.signature}")
    print(f"quality   : {xp.quality_score}  (mean benchmark delta, set only on approval)")
    print(f"counts    : successes={xp.successes} failures={xp.failures}")
    print("strategy  :")
    for step in xp.strategy:
        print(f"    - {step}")
    for anti in xp.anti_pattern:
        print(f"    avoid: {anti}")


def cmd_show(args) -> int:
    experience.init_db()
    xp = experience.get(args.id)
    if xp is None:
        print(f"no experience {args.id!r}")
        return 1
    _print_experience(xp)
    status, why = experience.verdict(args.id)
    print(f"verdict   : {status} — {why}")
    prov = experience.provenance_of(args.id)
    print(f"provenance: {len(prov)} decision(s)")
    for p in prov:
        print(f"    - trajectory={p.trajectory_id} decision={p.decision_event_id} "
              f"outcome={p.outcome!r}")
    return 0


# ── the human actions ────────────────────────────────────────────────────────

def cmd_promote(args) -> int:
    experience.init_db()
    xp = experience.get(args.id)
    if xp is None:
        print(f"no experience {args.id!r}; nothing to promote")
        return 1

    if args.dry_run:
        # Read-only preview: `verdict` writes nothing. This is exactly what the real
        # `promote` would re-read and decide.
        status, why = experience.verdict(args.id)
        eligible = status == "approved"
        verb = "PROMOTE to approved" if eligible else f"REFUSE (verdict is {status!r})"
        print(f"[dry-run] {args.id}: would {verb}. Nothing written.")
        print(f"[dry-run] verdict: {why}")
        return 0 if eligible else 1

    # The real thing. `experience.promote` RE-READS the verdict from the recorded
    # evaluations and writes the status it dictates — it can never be handed an
    # `approved`. A non-approved return is the human gate refusing.
    status, why = experience.promote(args.id)
    if status == "approved":
        line = f"PROMOTED {args.id} -> approved by {args.by} at {_stamp()}"
        log.info("%s (%s)", line, why)
        print(line)
        print(f"  {why}")
        print("  This tip is now GUIDANCE for approved-only retrieval. It is NOT a "
              "citable ref and changes no answer path (DOC 04 §9, §19).")
        return 0

    log.info("REFUSED promote %s by %s: verdict %s (%s)", args.id, args.by, status, why)
    print(f"REFUSED to promote {args.id}: verdict is {status!r}, not approved-eligible.")
    print(f"  reason: {why}")
    print("  A tip is approved only on an approving held-out evaluation (DOC 04 §8): "
          "never automatically, never an unevaluated or regressing tip.")
    return 1


def cmd_rollback(args) -> int:
    experience.init_db()
    xp = experience.get(args.id)
    if xp is None:
        print(f"no experience {args.id!r}; nothing to roll back")
        return 1
    if xp.status != "approved":
        print(f"{args.id} is {xp.status!r}, not approved — nothing to roll back.")
        return 0
    if args.dry_run:
        print(f"[dry-run] {args.id}: would retire (approved -> retired). Nothing written.")
        return 0
    # `retired` keeps the row (DOC 04 §16: *no borrar histórico; marcar supersession*)
    # and removes it from GUIDANCE retrieval, since `approved` is the only retrievable
    # state. `mark` never deletes.
    experience.mark(args.id, status="retired", reason=f"rolled back by {args.by}")
    line = f"ROLLED BACK {args.id} -> retired by {args.by} at {_stamp()}"
    log.info("%s", line)
    print(line)
    print("  Retired keeps the history and removes the tip from GUIDANCE retrieval; "
          "approved is the only retrievable state (DOC 04 §16).")
    return 0


# ── a scratch-db smoke test, so the CLI can be validated end-to-end ──────────

def _seed_pair() -> tuple[str, str]:
    """One approvable candidate (with an approving evaluation) and one unevaluated one.

    Both strategies are pure procedure with no numbers, prices, coordinates, PII or
    secrets, so `experience.record`'s `DOC 04 §3` content filter admits them.
    """
    approvable = experience.record(
        experience.Experience(
            id="", type="recovery_tip", scope="turn",
            signature=experience.trigger_signature(
                error_code="WEB_DISABLED", tool="web_search"),
            strategy=("when web_search is disabled, read the workbook's junction groups "
                      "before searching the web",),
            anti_pattern=("calling web_search first for a junction question",),
            owner="", created_from_version="seed"),
        provenance=[experience.Provenance(
            experience_id="", trajectory_id="seed-traj-approvable",
            task_id="seed-task-a", decision_event_id="seed-dec-a",
            outcome="web_search refused; the graph tool answered",
            attribution_confidence=0.7)])
    experience.record_evaluation(experience.Evaluation(
        experience_id=approvable, benchmark_case_id="seed-case-1",
        baseline_result="fail", with_experience_result="pass", delta=0.8,
        regression_flags=()))

    unevaluated = experience.record(
        experience.Experience(
            id="", type="recovery_tip", scope="turn",
            signature=experience.trigger_signature(
                error_class="DEAD_END", intent="thermal_bridge_lookup"),
            strategy=("retry at most twice before changing strategy",),
            owner="", created_from_version="seed"),
        provenance=[experience.Provenance(
            experience_id="", trajectory_id="seed-traj-unevaluated",
            task_id="seed-task-b", decision_event_id="seed-dec-b",
            outcome="retried the same failing tool twice",
            attribution_confidence=0.6)])
    return approvable, unevaluated


def cmd_seed(args) -> int:
    from app import conversations  # local: PRODUCTION_DB_PATH, avoids an import cycle

    resolved = os.path.realpath(settings.DB_PATH)
    if resolved == conversations.PRODUCTION_DB_PATH and \
            os.environ.get("PLATFORM_ALLOW_PRODUCTION_DB") not in ("1", "true", "yes"):
        print("REFUSING to seed synthetic tips into the production database.\n"
              f"  database: {resolved}\n"
              "  export PLATFORM_DB_PATH=\"$(mktemp -d)/arx.sqlite3\" first — `seed` is a "
              "scratch-db smoke-test only.")
        return 1
    if not args.yes_scratch:
        print("`seed` writes synthetic candidates. Confirm with --yes-scratch, and be "
              f"sure PLATFORM_DB_PATH points at a scratch file (currently {settings.DB_PATH}).")
        return 1
    if args.dry_run:
        print("[dry-run] would seed 1 approvable + 1 unevaluated candidate. "
              "Nothing written.")
        return 0

    experience.init_db()
    approvable, unevaluated = _seed_pair()
    print(f"seeded approvable candidate : {approvable}  (has an approving evaluation)")
    print(f"seeded unevaluated candidate: {unevaluated}  (no evaluation -> refused)")
    print("\nnow try:")
    print(f"  experience_promotion promote {approvable} --by tester   # approved")
    print(f"  experience_promotion promote {unevaluated} --by tester   # REFUSED")
    return 0


def main(argv=None) -> int:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--dry-run", action="store_true", dest="dry_run",
                        help="spend nothing and mutate nothing; preview only")

    parser = argparse.ArgumentParser(
        description="Brain D experience-promotion operator CLI (human-gated).")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", parents=[common])
    cand = sub.add_parser("candidates", parents=[common])
    cand.add_argument("--limit", type=int, default=50)
    show = sub.add_parser("show", parents=[common])
    show.add_argument("id")
    for name in ("promote", "rollback"):
        act = sub.add_parser(name, parents=[common])
        act.add_argument("id")
        act.add_argument("--by", required=True,
                         help="the human taking responsibility; recorded in the log line")
    seed = sub.add_parser("seed", parents=[common])
    seed.add_argument("--yes-scratch", action="store_true", dest="yes_scratch",
                      help="confirm this is a scratch db, not production")

    args = parser.parse_args(argv)
    handlers = {"status": cmd_status, "candidates": cmd_candidates, "show": cmd_show,
                "promote": cmd_promote, "rollback": cmd_rollback, "seed": cmd_seed}
    return handlers[args.cmd](args)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    sys.exit(main())
