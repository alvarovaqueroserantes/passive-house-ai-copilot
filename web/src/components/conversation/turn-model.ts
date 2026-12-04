/**
 * Turn model — the client-side shape of one conversation turn.
 *
 * Moved verbatim out of components/Conversation.tsx (R3/W1): the body below is
 * that file's `// ── Turn model ──` section, byte-for-byte, plus the `export`
 * keywords the new module boundary needs.
 */
"use client";
import type {
  EvidenceRef,
  ReviewKind,
  Stage,
  ToolCallEvent,
  ToolResultEvent,
} from "@/lib/types";

// ── Turn model ────────────────────────────────────────────────────────────────

export interface Turn {
  id: string;
  role: "user" | "assistant";
  // user
  message?: string;
  // assistant (accumulated)
  statusDetail?: string;
  /** Last stage seen on the "status" event — drives the agent phase strip. */
  stage?: Stage;
  reasoning?: string;
  text?: string;
  /** The same immutable payload on live done and persisted replay. */
  publication?: unknown;
  publicationError?: string;
  toolCalls: ToolCallEvent[];
  toolResults: ToolResultEvent[];
  ledger?: Map<string, EvidenceRef>;
  lanes?: Record<string, number>;
  /** From events.done — set by the backend loop, never the model, whenever the
   *  answer rests on the uploaded workbook. Empty for knowledge-only answers. */
  disclaimer?: string;
  errorMessage?: string;
  /** What to DO about the error, from `events.error(message, guidance)`.
   *
   *  Three producers in `brain.py` send one — an unusable provider, a turn that
   *  raised, and a turn that gathered evidence and never answered — and until
   *  F5.1 the client dropped it on the floor. The contract's own words: a dead
   *  end with no way out is a worse answer than none. */
  errorGuidance?: string;
  /** The user message that produced this turn — lets Retry re-send it verbatim. */
  retryMessage?: string;
  /** Set when the user pressed Stop (AbortError) — renders a muted note. */
  aborted?: boolean;
  /** From events.done usage: a limit (wall clock or rounds) cut the turn AND
   *  the platform had to close it (answer_source != "model"). Renders the
   *  "Continue" chip — the resumption half of the honest-cut contract: the
   *  closure text promises the next turn picks up from the cut, this button
   *  is the one-click way to hold it to that. */
  turnCut?: boolean;
  /** The turn's `done.usage` dict, KEPT WHOLE (U10).
   *
   *  `turnCut` above is a boolean folded out of four of these keys, and until
   *  now it was the only thing that survived the fold — every other counter the
   *  backend published per turn was computed, sent, and dropped at this
   *  boundary. Four of them are integrity signals `/ops/turns` already totals
   *  for an operator (`citation_value_mismatches`, `unresolved_citations`,
   *  `tool_failures`, `refused_calls` — main.py:876-877) and that ride on
   *  `done.usage` for everyone else; keeping the dict is what lets the person
   *  who asked the question see them too, with no new route.
   *
   *  `Record<string, unknown>`, not a named interface, and that mirrors the
   *  backend rather than being lazy: `events.done`'s own contract says "New keys
   *  may be added here", and its docstring lists ~20 a client "may rely on". A
   *  hand-kept interface would be a second copy of a deliberately open set with
   *  no gate holding it to the first. Read a key, coerce it, and treat a missing
   *  or non-numeric one as "not stated" — never as zero.
   *
   *  Absent on: a turn still streaming (`usage` arrives only with `done`), a
   *  turn that ended in an error or a Stop (no `done` at all), and a replayed
   *  row written before Wave 0 (`usage_json` NULL, which `conversations.py`
   *  reads back as `{}`). All three mean "this turn made no such statement",
   *  which is not the same fact as a clean turn.
   *
   *  `turnCut` is deliberately NOT removed in favour of deriving it from here:
   *  two call sites set it and one reads it, and re-deriving it would be a
   *  behaviour change smuggled into an additive field. */
  usage?: Record<string, unknown>;
  /** The BACKEND's id for this turn — `done.header.turn_id` on a live turn, and
   *  `messages.header_json`'s `turn_id` on a replayed one.
   *
   *  **Not `Turn.id`.** That one is `crypto.randomUUID()`, minted by `newTurn`
   *  below, and the server has never seen it. `turn_events` rows are keyed on
   *  THIS id — `events.done`'s own words: "header['turn_id'] is also the key the
   *  durable turn_events rows are bound to" — so it is the only value that can
   *  ask `GET /conversations/{cid}/trace` for the right turn.
   *
   *  Optional, and the trajectory toggle is HIDDEN when it is missing rather
   *  than falling back to the route's default. That default is "the latest turn
   *  of this conversation" (`main._latest_turn_id`), which for any turn but the
   *  newest would answer a question about a different turn while looking like an
   *  answer about this one — a fabricated provenance, which is the one failure
   *  this panel exists to make impossible. Missing is honest; guessing is not. */
  serverTurnId?: string;
  /** Millisecond epoch when the turn started, for the elapsed-seconds counter. */
  startedAt?: number;
  streaming: boolean;
  /** From `events.done.review` (Wave 4): what this turn is WAITING ON, having
   *  stopped — or absent when it simply ended. Today the one producer is A4's
   *  `exit_plan_mode` and the one kind is `"plan"`.
   *
   *  It is the only field that tells "stopped for the reader" apart from
   *  "finished". `turnCut` above is false here, correctly — a plan presented for
   *  review was cut by no limit and its text was written by the model — which is
   *  exactly why "Continue" must not appear on such a turn: it would invite the
   *  reader to spend a turn re-deciding what the platform stopped to ask them.
   *
   *  Typed as the wire type unnarrowed, so an unrecognised kind from a newer server
   *  is representable and can be handled at runtime (`isReviewKind`) rather than
   *  becoming a compile error somebody casts away.
   *
   *  Absent on a REPLAYED turn, always: `main.py` persists `usage_json`, `ledger`
   *  and `header_json`, and `review` is on none of the three. PlanCard.tsx records
   *  what that costs and why the alternative — smuggling the kind into `usage` —
   *  was refused. */
  review?: ReviewKind | (string & {});
  /** True only for a turn rebuilt from GET /conversations/{cid} on reload —
   *  never for a live turn, however it ended. Repair-round fix: `!streaming`
   *  used to stand in for "replayed", but `streaming` also goes false when a
   *  LIVE turn ends (Stop pressed, an `error` event, or a normal finish) —
   *  so a user who cancelled a turn with a tool call in flight saw that call
   *  labelled "replayed from a saved conversation", which is false: it ran
   *  in the turn the user is looking at, this session, and was cancelled, not
   *  loaded from storage. `replayed` is the one true signal for that wording;
   *  see the reload-restore effect below (sets it) and `ToolActivity` (reads
   *  it via the `replayed` prop instead of inferring from `streaming`). */
  replayed?: boolean;
}

/** A question to auto-send, tagged with a monotonic id so the same question
 *  text can be asked twice in a row and still fires — and so React's effect
 *  double-invoke (dev StrictMode) never sends it twice. */
export interface PendingQuestion {
  text: string;
  id: number;
}

// ── deriving the two Wave 3 fields from the wire ─────────────────────────────
//
// Both live here rather than in `Conversation.tsx` because they answer the same
// question twice — once for a live `done` event and once for a `StoredMessage`
// on reload — and a turn must look identical before and after a refresh. Two
// copies of "is this dict worth keeping" is how the live path and the replay
// path start disagreeing about the same turn.

/** `usage` unless it says nothing, in which case `undefined`.
 *
 *  `{}` and "absent" must not be conflated. `messages.usage_json` is NULL for
 *  every row written before Wave 0 and `conversations._row_to_message` reads
 *  that back as `{}` — so an empty dict means "this turn made no statement about
 *  itself", NOT "checked, and clean". The trajectory panel says "no integrity
 *  flags on this turn" for the second and stays silent for the first, and this
 *  is the one place that distinction is drawn.
 *
 *  `unknown` in, because this is `JSON.parse` output that nothing validates: an
 *  array, a string and `null` are all states the runtime can reach and the wire
 *  type cannot describe. An array is rejected explicitly — `typeof [] ===
 *  "object"` and `Object.keys([1]).length` is 1, so a list would otherwise sail
 *  through as a usage dict with a key named "0". */
export function usageOrUndefined(u: unknown): Record<string, unknown> | undefined {
  if (!u || typeof u !== "object" || Array.isArray(u)) return undefined;
  const dict = u as Record<string, unknown>;
  return Object.keys(dict).length > 0 ? dict : undefined;
}

/** The BACKEND's turn id off anything that carries the turn's `header`.
 *
 *  One function for both carriers on purpose: `events.done` puts the header on
 *  the wire and `main.py` persists the same object into `messages.header_json`,
 *  which `conversations._row_to_message` returns as `header`. So a live turn and
 *  a replayed one read it the same way, from the same key, and cannot drift.
 *
 *  Neither `DoneEvent` nor `StoredMessage` declares `header` in types.ts today,
 *  which is why the parameter is `unknown` and this narrows rather than
 *  asserting. That is not defensive padding: `events.done` OMITS `header`
 *  entirely when the producer supplied none, and every message row written
 *  before Wave 0 has `header_json` NULL, read back as `{}`. Absent is the
 *  ordinary case for old data.
 *
 *  `undefined` — never a fallback id. `GET /conversations/{cid}/trace` defaults
 *  to "the latest turn of this conversation", so a caller that substituted
 *  anything here would, on any turn but the newest, show one turn's rounds and
 *  durations under another turn's answer. */
export function serverTurnIdFrom(carrier: unknown): string | undefined {
  const header = (carrier as { header?: unknown } | null | undefined)?.header;
  if (!header || typeof header !== "object" || Array.isArray(header)) return undefined;
  const id = (header as Record<string, unknown>).turn_id;
  return typeof id === "string" && id ? id : undefined;
}

export function newTurn(role: "user" | "assistant", message?: string): Turn {
  return {
    id: crypto.randomUUID(),
    role,
    message,
    toolCalls: [],
    toolResults: [],
    streaming: role === "assistant",
    startedAt: role === "assistant" ? Date.now() : undefined,
  };
}
