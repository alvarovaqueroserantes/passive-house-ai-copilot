"""A3.7 — what moving the carry notes behind the history would actually buy.

THE PRIZE, AND WHY IT NEEDS THE PROVIDER TO SETTLE IT. `_opening_messages`
inserts the carry, dead-end and pending notices AHEAD of the conversation
history. DeepSeek caches by prefix, so on any turn where the carry changed — most
of them — every byte of the history after those notices is re-sent uncached.
`tests/test_request_prefix_growth.py` already measures the offline half: the
common prefix runs 1,295 bytes past the anchor and dies at the first notice
carrying last turn's state, and it names the assertion a future C5 must flip.

What it cannot say is how much that is WORTH, because the answer is the
provider's own `prompt_cache_hit_tokens`, not a byte count. This sends both
shapes and reads it.

    python ai-svc/scripts/measure_carry_prefix_cache.py

TWO ARMS, and both are the real `_opening_messages` output rather than a mock-up:

  A (today)   notices ahead of the history
  B (C5)      the same notices moved to the tail, history untouched

Each arm sends turn 1, then turn 2, and reports turn 2's cache split. Turn 1
warms the prefix; turn 2 is the measurement, exactly as A3.7 specifies.

WHAT THIS DOES NOT DECIDE, said plainly because the number will look tempting.
The notices are CORRECTIONS the model currently obeys in the system role. Moving
them to a tail changes how they are weighted, and no cache figure speaks to that
— it needs the agent evaluation on the gold set, live. So a good number here is
permission to run THAT experiment, never permission to ship the change.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "ai-svc"))

CTX = {"file_path": "C:/tmp/Client.xlsx", "conversation_id": "c1"}
CARRIED = {"a1234567890": {"ref_id": "a1234567890", "kind": "cell",
                           "label": "heating", "value": 80.99,
                           "unit": "kWh/(m2a)", "lane": "exact_recalc",
                           "tool": "evaluate_change"}}
DEAD_ENDS = [{"kind": "breaks_model", "tool": "sweep_changes",
              "changes": {"frame_component": "X"}, "count": 1}]
FIRST_QUESTION = "what is the heating demand?"
SECOND_QUESTION = "and if I improve the glazing?"

#: A notice carries last turn's state; the anchor and the tool catalogue do not.
#: Arm B is built by MOVING these, not by deleting them — a cheaper prefix bought
#: by dropping a correction would measure nothing anyone would ship.
#: MEASURED FROM THE REAL OUTPUT, not guessed from the plan's vocabulary. The
#: first version looked for "arx:carried-evidence" and friends, found nothing,
#: and correctly refused to measure arm B against arm A. `_opening_messages`
#: actually emits these two sentences.
_VOLATILE_MARKERS = ("Established earlier in this conversation",
                     "KNOWN DEAD ENDS in this conversation",
                     "PENDING WORK in this conversation")


def _split_volatile(messages: list[dict]) -> tuple[list[dict], list[dict]]:
    """(stable, volatile) — the system messages that name last turn's state.

    Detected by CONTENT rather than by index, because the notice set is
    conditional: a turn with no dead ends has one fewer message and a positional
    rule would move the wrong one.
    """
    stable: list[dict] = []
    volatile: list[dict] = []
    for msg in messages:
        text = str(msg.get("content") or "")
        if msg.get("role") == "system" and any(m in text for m in _VOLATILE_MARKERS):
            volatile.append(msg)
        else:
            stable.append(msg)
    return stable, volatile


def _arm_b(messages: list[dict]) -> list[dict]:
    """The same messages with every volatile notice moved to the tail."""
    stable, volatile = _split_volatile(messages)
    return stable + volatile


def _send(client, model: str, messages: list[dict]) -> dict:
    reply = client.chat.completions.create(
        model=model, max_tokens=1, messages=messages,
        extra_body={"thinking": {"type": "disabled"}})
    u = reply.usage
    hits = getattr(u, "prompt_cache_hit_tokens", 0) or 0
    return {"prompt_tokens": u.prompt_tokens, "cache_hit_tokens": hits,
            "hit_ratio": round(hits / u.prompt_tokens, 4) if u.prompt_tokens else None}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repeats", type=int, default=1,
                    help="kept for the record and deliberately 1: repeating the "
                         "measured send makes it hit its OWN cache, which is how "
                         "the first version of this probe reported a delta of 0")
    ap.add_argument("--history-turns", type=int, nargs="+", default=[1, 4, 12],
                    help="THE ANSWER IS A CURVE, NOT A POINT. What C5 buys is "
                         "the history joining the cached prefix, so the gain is "
                         "a function of how long that history is. The first "
                         "version of this probe used the unit test's fixture, "
                         "whose whole history is 23 characters — it would have "
                         "reported ~0 and blamed the mechanism.")
    args = ap.parse_args()

    from app.settings import settings
    from app import brain
    from openai import OpenAI

    provider = settings.LLM_PROVIDER
    cfg = settings.PROVIDER_CONFIG.get(provider) or {}
    key = os.environ.get(cfg.get("api_key_env", ""))
    if not key:
        raise SystemExit("no API key configured")
    client = OpenAI(api_key=key,
                    base_url=settings.provider_api_base(provider)
                    or "https://api.deepseek.com", timeout=90.0, max_retries=1)
    model = settings.provider_model(provider, fast=True)

    tools = brain._tools_for(CTX)
    _, system_text = brain._cache_setup(tools, CTX)

    def history(turns: int) -> list[dict]:
        """A conversation of `turns` exchanges, sized like a real one.

        NOT the unit test's 23-character fixture. What C5 buys is the history
        joining the cached prefix, so a probe with a trivial history measures the
        notices alone (~470 bytes) and reports that the mechanism is worthless.
        Each exchange here is roughly the length of a real question and a real
        grounded answer.
        """
        rows: list[dict] = []
        for i in range(turns):
            rows.append({"role": "user", "content":
                         f"Turn {i}: what happens to the heating demand if I "
                         f"improve the glazing to a Uw of 0.{80 + i} W/(m2K), "
                         f"and does the result still clear the criterion?"})
            rows.append({"role": "assistant", "content":
                         f"The recalculation gives {80.99 - i * 0.4:.2f} "
                         f"kWh/(m2a) [a1234567890], which is above the 15 "
                         f"kWh/(m2a) criterion, so the change alone does not "
                         f"reach compliance; the airtightness term dominates."})
        rows.append({"role": "user", "content": SECOND_QUESTION})
        return rows

    report: dict = {"model": model, "arms": {}}

    for turns in args.history_turns:
        convo = history(turns)

        # TURN N AND TURN N+1, WHICH IS THE ONLY PAIR THAT MEASURES C5.
        #
        # The second version of this probe warmed with a ONE-ROW history and
        # measured a forty-row one, so the shared history was one row in both
        # arms and the delta was 0 by construction. And it reused the SAME carry
        # for both turns — but the carry CHANGING is the whole mechanism: an
        # unchanged notice does not break a prefix, so there was nothing for arm
        # B to rescue.
        #
        # Turn N sees the conversation minus its last exchange and last turn's
        # carry; turn N+1 sees everything and a carry with one more ref in it,
        # which is what actually happens after a tool call.
        prev_convo = convo[:-3] + [convo[-1]] if turns >= 2 else convo[:1]
        carried_then = dict(CARRIED)
        carried_now = dict(CARRIED)
        carried_now["b9876543210"] = {
            "ref_id": "b9876543210", "kind": "cell", "label": "primary energy",
            "value": 119.42, "unit": "kWh/(m2a)", "lane": "exact_recalc",
            "tool": "evaluate_change"}

        turn_n = brain._opening_messages(
            prev_convo, CTX, tools, carried=carried_then, dead_ends=DEAD_ENDS,
            system_text=system_text)
        turn_n1 = brain._opening_messages(
            convo, CTX, tools, carried=carried_now, dead_ends=DEAD_ENDS,
            system_text=system_text)

        stable, volatile = _split_volatile(turn_n1)
        if not volatile:
            print(json.dumps({"verdict": "no volatile notice identified -- arm B "
                              "is arm A and this measures nothing. Update "
                              "_VOLATILE_MARKERS."}, indent=2))
            return 1

        shared_chars = sum(len(str(m.get("content") or "")) for m in prev_convo)
        entry: dict = {"history_turns": turns,
                       "history_chars": sum(len(str(m.get("content") or ""))
                                            for m in convo),
                       "shared_history_chars": shared_chars,
                       "volatile_notices": len(volatile),
                       "volatile_chars": sum(len(str(m.get("content") or ""))
                                             for m in volatile),
                       "carry_changed_between_turns": True}

        for arm, warm_msgs, measured_msgs in (
                ("A_today", turn_n, turn_n1),
                ("B_notices_at_the_tail", _arm_b(turn_n), _arm_b(turn_n1))):
            # A per-arm salt, so arm B does not inherit the prefix arm A just
            # warmed — without it the comparison is a cold arm against a warm one.
            salt = f"[probe {arm} {turns} {time.time_ns()}] "

            def salted(msgs):
                return ([{**msgs[0], "content": salt + str(msgs[0]["content"])}]
                        + list(msgs[1:]))

            _send(client, model, salted(warm_msgs))
            time.sleep(2.0)
            entry[arm] = _send(client, model, salted(measured_msgs))

        a, b = entry["A_today"], entry["B_notices_at_the_tail"]
        entry["delta_cache_hit_tokens"] = (b["cache_hit_tokens"]
                                           - a["cache_hit_tokens"])
        entry["delta_hit_ratio"] = round(
            (b["hit_ratio"] or 0) - (a["hit_ratio"] or 0), 4)
        report["arms"][f"{turns}_turns"] = entry
        print(f"  {turns:>3} turns (shared history {shared_chars:>6,} chars): "
              f"A hit {a['cache_hit_tokens']:>6}/{a['prompt_tokens']:>6} "
              f"({a['hit_ratio']:.3f})  |  "
              f"B hit {b['cache_hit_tokens']:>6}/{b['prompt_tokens']:>6} "
              f"({b['hit_ratio']:.3f})  |  delta "
              f"{entry['delta_cache_hit_tokens']:+}", flush=True)

    report["note"] = (
        "A cache gain here is permission to run the LIVE agent evaluation, never "
        "permission to ship: the notices are corrections the model obeys in the "
        "system role, and no cache figure speaks to whether it still obeys them "
        "from a tail.")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
