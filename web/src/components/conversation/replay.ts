/**
 * Replay helpers — turn the record persisted per message back into exactly what
 * the live `done` handler builds from the wire.
 *
 * Moved verbatim out of components/Conversation.tsx (R3/W1).
 *
 * ai-svc/tests/test_wiring_invariants.py reads THIS FILE AS SOURCE TEXT and
 * pulls the disclaimer out of its declaration below with a regex, then compares
 * it to toolkit.DISCLAIMER. Keep that declaration a single double-quoted string
 * literal, and do not restate it anywhere in this file, comments included — a
 * doc comment matching the same shape IS the first match. (Measured: one did,
 * on the first draft of this header.)
 */
"use client";
import type { ConversationDetail, EvidenceRef, ToolCallEvent } from "@/lib/types";
import { isBrainA } from "@/lib/lanes";
import { newTurn, serverTurnIdFrom, usageOrUndefined, type Turn } from "./turn-model";

// ── Replay helpers ────────────────────────────────────────────────────────────
// Turn the turn record now persisted per message (ai-svc/app/conversations.py,
// test 7 — conversation 787d964f7cff) into exactly what the live "done" handler
// below builds from the wire, so a reloaded thread's turns look the same as
// they did live: evidence table, lane badges, disclaimer, "Continue" chip.

/** Lane counts over a ledger, keyed exactly as brain.py builds `done.lanes`
 *  right before it yields the event (`lanes[ref.get("lane") or "unknown"] += 1`
 *  over `final_ledger`). The counts dict itself is never persisted — only the
 *  `ledger` it was built from is — so a replayed turn recomputes it the same
 *  way instead of reading a third, redundant copy back off the row. */
export function laneCountsFromLedger(ledger: EvidenceRef[]): Record<string, number> {
  const lanes: Record<string, number> = {};
  for (const ref of ledger) {
    const lane = ref.lane || "unknown";
    lanes[lane] = (lanes[lane] ?? 0) + 1;
  }
  return lanes;
}

/** Client copy of ai-svc/app/toolkit.py's `DISCLAIMER` (source of truth: that
 *  constant, ~line 63). The live path (below) never hardcodes this string —
 *  it renders whatever the "done" event sent — but that string is not one of
 *  the fields conversations.py persists (only `usage` and `ledger` are, since
 *  test 7), so a replayed turn cannot read it back verbatim. Used only as a
 *  fallback: the reload-restore effect checks `usage.disclaimer` first (in
 *  case a future backend ever echoes the real string back on `usage`) and
 *  falls back to this constant, shown under the same precondition brain.py
 *  gates the real one on: the turn's ledger carries at least one Brain A
 *  (file-derived) ref. If ai-svc/app/toolkit.py's DISCLAIMER wording ever
 *  changes, this needs to change with it — a known, documented duplication,
 *  not an oversight. */
export const FILE_DISCLAIMER =
  "Design-stage estimate from the uploaded workbook — not a Passive House certification.";

/** Rebuild replay-time `ToolCallEvent`s from `StoredMessage.tool_calls`.
 *
 *  main.py persists only `{name, args}` per call (`tool_log.append(...)`,
 *  main.py:1071) — no `id`, `ok`, `summary`, `data` or `evidence`, because
 *  those live on the `tool_result` event and main.py never captures
 *  tool_result at all. So a replayed card can narrate WHAT ran
 *  (`narrateToolCall`, which reads `name`/`args` and the locale dictionary, and
 *  nothing else) but never its outcome —
 *  `id` is synthesized (nothing joins against it, since no result exists to
 *  match), and the caller must leave `toolResults` empty rather than invent
 *  one. See `ToolActivity`'s `streaming` prop for how the card renders that
 *  honestly instead of spinning forever. Entries are validated defensively —
 *  `tool_calls` is `unknown[]` on the wire (types.ts) — so a malformed or
 *  pre-test-7 row degrades to fewer cards, never a crash. */
export function toolCallsFromPersisted(raw: unknown[]): ToolCallEvent[] {
  const out: ToolCallEvent[] = [];
  raw.forEach((entry, i) => {
    if (!entry || typeof entry !== "object" || !("name" in entry)) return;
    const name = (entry as { name?: unknown }).name;
    if (typeof name !== "string") return;
    const rawArgs = (entry as { args?: unknown }).args;
    const args =
      rawArgs && typeof rawArgs === "object" && !Array.isArray(rawArgs)
        ? (rawArgs as Record<string, unknown>)
        : {};
    out.push({ type: "tool_call", id: `replay-${i}`, name, args });
  });
  return out;
}


// ── the whole thread, rebuilt ─────────────────────────────────────────────────

/**
 * Every persisted message, as the `Turn[]` the live handlers would have built.
 *
 * MOVED OUT OF `Conversation.tsx`'S MOUNT EFFECT, because a reload is no longer
 * the only caller. F5.13 needed the same rebuild on a RETRY: `POST /ask` runs to
 * completion and persists its turn even when the client is gone (the honest-cut
 * contract, `main.py`'s `finally`), so a reader whose connection dropped was
 * shown a Retry button for an answer the server had already finished — and
 * pressing it bought a second full turn, with its own tool runs and its own
 * bill, for a question that was already answered.
 *
 * Pure: it reads the payload and returns turns. The decision about what to DO
 * with them belongs to the component.
 */
export function replayTurns(conv: ConversationDetail): Turn[] {
  const replayed: Turn[] = [];
  for (const m of conv.messages) {
    if (m.role === "user") {
      if (!m.content) continue;
      const t = newTurn("user", m.content);
      t.streaming = false;
      replayed.push(t);
    } else {
      const t = newTurn("assistant");
      t.streaming = false;
      // The one true signal that this turn's tool cards must render the
      // replay wording, not "still running" or "call did not finish" —
      // see Turn.replayed's doc comment (repair-round fix: `!streaming`
      // was a false proxy for this).
      t.replayed = true;
      if (m.content) t.text = m.content;
      t.publication = m.publication;
      t.publicationError = m.publication_error;
      if (m.reasoning) t.reasoning = m.reasoning;

      // Tool-activity cards — restored from the persisted {name, args}
      // log so a replayed turn shows the same nouns the live path
      // narrates from tool_call events, not an empty list. `toolResults`
      // is deliberately left [] — main.py never persists tool_result,
      // so there is nothing honest to put there (see
      // toolCallsFromPersisted and ToolActivity's `streaming` prop).
      t.toolCalls = toolCallsFromPersisted(m.tool_calls);

      // Guarded: `m.ledger` is only guaranteed by StoredMessage's type,
      // not by every row that will ever come back from an older backend
      // or a partial/legacy write — `?? []` keeps a reload from
      // throwing on a row test 7 predates.
      const ledgerRefs = m.ledger ?? [];
      t.ledger = new Map(ledgerRefs.map((r) => [r.ref_id, r]));
      t.lanes = laneCountsFromLedger(ledgerRefs);

      // Prefer the real string if the backend ever echoes it back on
      // `usage` (it does not today — see FILE_DISCLAIMER); otherwise
      // fall back to the same precondition the backend gates the real
      // one on: a Brain A (file-derived) ref somewhere in this turn's
      // ledger.
      const usage = m.usage;
      const usageDisclaimer = usage?.disclaimer;
      if (typeof usageDisclaimer === "string" && usageDisclaimer) {
        t.disclaimer = usageDisclaimer;
      } else if (ledgerRefs.some((r) => isBrainA(r.lane))) {
        t.disclaimer = FILE_DISCLAIMER;
      }

      // Same double condition as the live "done" handler below: a limit
      // actually cut the turn AND the platform had to close it, or the
      // turn left something to resume regardless of how it ended.
      t.turnCut =
        (usage?.turn_cut === true && usage?.answer_source !== "model") ||
        Number(usage?.pending_calls ?? 0) > 0 ||
        Number(usage?.background_tasks ?? 0) > 0;

      // Wave 3 / U10 — keep the dict, not just the boolean folded out of
      // it. Four of its keys are the per-turn integrity counters
      // (`citation_value_mismatches`, `unresolved_citations`,
      // `tool_failures`, `refused_calls`) that `/ops/turns` already totals
      // for an operator; the reader of the answer got none of them because
      // this boundary kept `turnCut` and dropped the rest. Through
      // `usageOrUndefined` rather than assigned raw: a row written before
      // Wave 0 has `usage_json` NULL and reads back as `{}`, and an empty
      // dict must not be rendered as a turn that was checked and found
      // clean. See Turn.usage.
      t.usage = usageOrUndefined(usage);

      // Wave 3 / U7 — the BACKEND's turn id off the row's `header`, which
      // is the only key `turn_events` rows are bound to. Same helper the
      // live `done` handler below uses, on purpose: a turn must look
      // identical before and after a reload. Absent on every pre-Wave-0
      // row (`header_json` NULL → `{}`), and the trajectory toggle stays
      // hidden for those rather than asking the route for "the latest
      // turn" and captioning it as this one.
      t.serverTurnId = serverTurnIdFrom(m);

      replayed.push(t);
    }
  }
  return replayed;
}
