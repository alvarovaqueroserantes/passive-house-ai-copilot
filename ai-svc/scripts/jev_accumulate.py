#!/usr/bin/env python3
"""Accumulate Jev shadow evidence for `turn.route` by REPLAYING real stored turns.

The promotion gate needs real evidence (>= promotion.MIN_SHADOWED answered, and
>= promotion.MIN_LABELLED labelled) — and since v2, enough accepted answers on a held-out
half for the exact error bound to clear the caller's limit (`bounds`). Turning on shadow in production would spend a Jev
call on every live turn; this instead replays the turns already in the store, so the
evidence is real questions with a faithfully-reconstructed routing state and no new
production traffic.

FAITHFULNESS. The `turn.route` state is `{has_workbook, intent_signals}`.
`intent_signals` is `brain.classify_turn_intent(question, ctx)`, which reads only the
question text plus `ctx["web_mode"]` (defaulted to "off" here, as most turns are);
`has_workbook` is reconstructed as "the conversation is bound to a project" (`project_id`).
Both are approximations of the exact live state and are documented as such — good enough to
accumulate toward the gate, not a substitute for live shadow.

COST. `--dry-run` reconstructs and prints state, calls no provider, spends nothing. A real
run makes ONE Jev call per replayed turn (money), and only runs when the provider is
reachable (`PLATFORM_JEV_ENABLED=1` + `TYPESAFE_API_KEY`). It is idempotent: a turn already
replayed (its `replay-<id>` shadow row exists) is skipped.

    export PLATFORM_DB_PATH=/path/to/a/copy/of/arx.sqlite3        # real questions live here
    cd ai-svc && .venv/bin/python -m scripts.jev_accumulate --dry-run --limit 20
    PLATFORM_JEV_ENABLED=1 .venv/bin/python -m scripts.jev_accumulate --limit 50   # spends money
"""
from __future__ import annotations

import argparse
import sqlite3
import sys

from app.brain import classify_turn_intent
from app.decision_models import ChoiceQuestion, policy, shadow
from app.decision_models.jev_adapter import available
from app.settings import settings

DECISION = "turn.route"


def _recent_user_turns(limit: int) -> list[tuple[str, str, bool]]:
    """(message_id, question, has_workbook) for recent user turns, newest first."""
    try:
        conn = sqlite3.connect(settings.DB_PATH)
    except sqlite3.OperationalError:
        return []  # no store yet — a clean no-op, not an error
    conn.row_factory = sqlite3.Row
    try:
        try:
            rows = conn.execute(
                "SELECT m.id AS id, m.content AS content, c.project_id AS project_id "
                "FROM messages m JOIN conversations c ON m.conversation_id = c.id "
                "WHERE m.role = 'user' AND m.content IS NOT NULL AND m.content != '' "
                "ORDER BY m.id DESC LIMIT ?", (max(1, limit * 4),)).fetchall()
        except sqlite3.OperationalError:
            return []  # this store has no conversations schema: no turns to replay
    finally:
        conn.close()
    return [(f"replay-{r['id']}", r["content"], bool(r["project_id"])) for r in rows]


def _already_replayed() -> set[str]:
    try:
        conn = sqlite3.connect(settings.DB_PATH)
    except sqlite3.OperationalError:
        return set()  # no store yet
    conn.row_factory = sqlite3.Row
    try:
        try:
            rows = conn.execute(
                "SELECT DISTINCT turn_id FROM decision_shadow WHERE decision_id = ?",
                (DECISION,)).fetchall()
        except sqlite3.OperationalError:
            return set()  # the table does not exist yet: nothing replayed
        return {r["turn_id"] for r in rows}
    finally:
        conn.close()


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Replay real turns into Jev shadow evidence")
    p.add_argument("--limit", type=int, default=25, help="how many new turns to replay")
    p.add_argument("--dry-run", action="store_true",
                   help="reconstruct and print state; call no provider, spend nothing")
    args = p.parse_args(argv)

    q_options = policy(DECISION).allowed_options
    done = _already_replayed()
    candidates = [(tid, q, wb) for (tid, q, wb) in _recent_user_turns(args.limit)
                  if tid not in done][:args.limit]

    if not candidates:
        print("no un-replayed user turns found in this store "
              f"(PLATFORM_DB_PATH={settings.DB_PATH}). Point it at a store with real turns.")
        return 0

    if not args.dry_run:
        ok, why = available()
        if not ok:
            print(f"provider not reachable ({why}). Set PLATFORM_JEV_ENABLED=1 and "
                  "TYPESAFE_API_KEY, or use --dry-run. Nothing was spent.")
            return 0
        print(f"replaying {len(candidates)} turn(s) — this spends ONE Jev call each.")

    recorded = 0
    for turn_id, question, has_workbook in candidates:
        intent = classify_turn_intent(question, {"web_mode": "off"})
        state = {"has_workbook": has_workbook, "intent_signals": intent}
        preview = question.strip().replace("\n", " ")[:70]
        if args.dry_run:
            flags = [k for k, v in intent.items() if v is True]
            print(f"  [dry] {turn_id}  wb={has_workbook}  signals={flags}  «{preview}»")
            continue
        comparisons = shadow.shadow_turn(turn_id=turn_id, questions=[
            ChoiceQuestion(DECISION, q_options)], state=state)
        for c in comparisons:
            recorded += 1
            print(f"  {turn_id}: rule={c.rule_value!r} jev={c.jev_value!r} "
                  f"agreed={c.agreed} conf={c.jev_confidence}  «{preview}»")

    rep = shadow.slice_report(DECISION)
    print(f"\n{'dry-run' if args.dry_run else f'recorded {recorded}'} — cohort now: "
          f"answered~{rep.n - rep.unavailable}, labelled={rep.labelled}, "
          f"awaiting_label={rep.awaiting_label}")
    print("Next: label with `jev_promotion label`, then `jev_promotion select` and "
          "`jev_promotion gate`. Gate needs 100 answered + 30 labelled for the exact "
          "cohort, AND enough accepted answers for the error bound: with zero errors, "
          "a 2% limit needs 149 on the held-out half (1% needs 299).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
