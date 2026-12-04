/**
 * One tool call, narrated: what ran, how it ended, how long it took, and —
 * expanded — either the structured view for that payload or the raw payload.
 *
 * The three "no result" states it distinguishes (replayed / unresolved-live /
 * still running) are the repair-round fix; do not collapse them.
 *
 * Moved verbatim out of components/Conversation.tsx (R3/W2).
 *
 * Two Wave 3 changes, in one unit because they are in one file (U5+U6):
 *
 *   * the expanded panel dispatches on `result.card` — the view the PRODUCER
 *     declared — instead of on `call.name`, which had the client deciding for
 *     itself which of five hard-coded tool names deserved a view out of 27;
 *   * the header prints this call's OWN duration from `result.ms`, which has
 *     been on the wire since Wave 2 (`(finished_at - call_started) * 1000.0`,
 *     brain.py:4700) and was discarded at the TypeScript boundary until U4
 *     declared it.
 */
"use client";
import { useState } from "react";
import type { ToolCallEvent, ToolResultEvent } from "@/lib/types";
import { Check, ChevronRight, Minus, PanelRight, X } from "lucide-react";
import { cn } from "@/lib/cn";
import { useI18n } from "@/lib/i18n";
import type { RailItem } from "@/components/Rail";
import { hasCardView, ToolResultView } from "../ToolResultView";
import { SmallSpinner } from "./atoms";
import { narrateToolCall, narrateToolResult } from "./narrate";
import { formatCount, formatFixed } from "@/lib/format";
import type { Locale } from "@/lib/i18n";

// ── the raw payload, and the fact that it was cut ────────────────────────────

/** How much JSON the fallback shows before it says it stopped. */
const GENERIC_CHARS = 2000;

/**
 * A payload with no declared card, rendered plainly — and honestly.
 *
 * This is a debugging aid, not a card: a tool whose payload belongs in a panel
 * declares one (`events.CardKind`, and the biconditional the backend group tests
 * hold). What it must not do is CUT SILENTLY, which is what
 * `.slice(0, 2000)` did — ending mid-token with nothing to say so.
 */
function GenericPayload({ data }: { data: unknown }) {
  const { t, locale } = useI18n();
  const full = JSON.stringify(data, null, 2) ?? "";
  const clipped = full.length > GENERIC_CHARS;
  return (
    <>
      <pre className="mono mt-1.5 max-h-56 overflow-auto overscroll-contain rounded-md bg-surface-sunken p-2 text-xs text-text-secondary">
        {clipped ? full.slice(0, GENERIC_CHARS) : full}
      </pre>
      {clipped && (
        <p className="m-0 mt-1 text-2xs text-text-muted">
          {t("tool.generic.clipped", {
            shown: formatCount(GENERIC_CHARS, locale),
            total: formatCount(full.length, locale),
          })}
        </p>
      )}
    </>
  );
}

// ── this call's own wall clock ────────────────────────────────────────────────

/** `result.ms` as a string, or `null` when there is nothing honest to print.
 *
 *  **`null` for a missing `ms`, and that is the whole point of the signature.**
 *  `ms` is OPTIONAL on the wire — `events.py` omits an unsupplied optional field
 *  rather than emitting `null`, so `undefined` means "this producer did not
 *  supply it" and never "it was zero". A turn replayed from
 *  `StoredMessage.tool_calls` carries no `ms` at all. Rendering `0 ms` there
 *  would state a measurement nobody made, and `NaN ms` would state one nobody
 *  can read; both are the invented-number failure this platform exists to
 *  refuse. The caller renders nothing.
 *
 *  **`0` is NOT missing.** `Number.isFinite(0)` is true and this returns
 *  `"0 ms"`, deliberately: brain.py:4589 emits `ms` on a REFUSAL too, and a
 *  near-zero duration is what separates a call that ran and failed from one
 *  declined before dispatch. Which is why the guard is `typeof`/`isFinite` and
 *  never a truthiness test — `ms && …` would silently erase exactly that fact.
 *
 *  `unknown` rather than `number | undefined` for the same reason `card` is
 *  `unknown` in ToolResultView: this arrives from `JSON.parse` of a network
 *  stream that nothing validates, so `NaN`, `Infinity` and a JSON string are
 *  states the runtime can reach and the wire type cannot describe.
 *
 *  The ms/s threshold is applied to the ROUNDED value, so 999.6 ms prints
 *  "1.0 s" and never the self-contradicting "1000 ms". `Math.abs` is there so a
 *  negative — which our own emitter cannot produce — is still shown as what
 *  arrived rather than clamped into a plausible-looking lie. */
export function formatOwnDuration(
  ms: unknown,
  t: (key: string, vars?: Record<string, string | number>) => string,
  // The APP's locale. `toFixed` always emits a `.`, whatever the language, so a
  // Spanish page printed "1.4 s" beside "80,99" — two decimal separators in one
  // sentence about the same turn.
  locale: Locale,
): string | null {
  if (typeof ms !== "number" || !Number.isFinite(ms)) return null;
  const rounded = Math.round(ms);
  if (Math.abs(rounded) < 1000) return t("trajectory.durationMs", { ms: rounded });
  return t("trajectory.durationS", { s: formatFixed(ms / 1000, locale, 1) });
}

// ── Tool activity card ────────────────────────────────────────────────────────

export function ToolActivity({
  call,
  result,
  streaming,
  replayed,
  onCoordinateClick,
  onOpenInRail,
}: {
  call: ToolCallEvent;
  result?: ToolResultEvent;
  /** The owning turn's live-streaming state — true only while THIS turn is
   *  still receiving events. Goes false both when a turn finishes normally
   *  AND when it is stopped/errors/is honest-cut, so on its own it cannot
   *  distinguish "still running" from "ended without this call resolving". */
  streaming: boolean;
  /** True only for a turn rebuilt from a saved conversation (Turn.replayed) —
   *  never for a live turn, however that turn ended. Repair-round fix: this
   *  card used to infer "replayed" from `!result && !streaming`, which is
   *  also true for a LIVE turn whose tool call never got a result because the
   *  user pressed Stop, an `error` event ended the stream, or an honest-cut
   *  closure left it unresolved — telling the user, mid-session, that the
   *  call they just cancelled was "replayed from a saved conversation". */
  replayed: boolean;
  onCoordinateClick?: (c: string) => void;
  /** Open this call's own result in the right rail, by value. Absent when the
   *  surface has no rail (the trajectory view, for one). */
  onOpenInRail?: (item: RailItem) => void;
}) {
  const { t, locale } = useI18n();
  const [open, setOpen] = useState(false);
  const narration = narrateToolCall(call.name, call.args, t);
  const outcome = result ? narrateToolResult(call.name, result, t) : null;
  // Dispatch on the card the PRODUCER declared, not on the tool's name (U5).
  // `Boolean(result?.ok)` stays: `events.tool_result` already drops `card` on a
  // failure, alongside `data` and `evidence`, so this is belt-and-braces — but
  // it is the belt that was here before the re-key, it keeps the failure path
  // byte-identical, and a client that opened a structured panel because it
  // trusted a server to have scrubbed a field is the shape of defect this
  // whole wave is about.
  const structured = Boolean(result?.ok) && hasCardView(result?.card);
  // This call's own wall clock — `null`, and therefore nothing rendered, when
  // the producer supplied no `ms`. See `formatOwnDuration`.
  const duration = formatOwnDuration(result?.ms, t, locale);
  // Replayed conversation, no persisted outcome — main.py never persists
  // tool_result, so this is the ONLY case where "no result" is expected and
  // permanent. Gated on the explicit `replayed` flag now, not on `!streaming`.
  const historical = replayed && !result;
  // Live turn (never replayed), already finished (not streaming), and this
  // call still has no result: the turn ended — stopped, errored, or honest-
  // cut — before this call's tool_result ever arrived. Distinct from
  // `historical`: this call ran in the turn the user is looking at right now.
  const unresolvedLive = !replayed && !result && !streaming;

  /** Can this card be read beside the answer instead of inside it? Only a
   *  STRUCTURED result can: the raw-JSON fallback is a debugging aid, and
   *  promoting it to a 360px document panel would dignify it as an artefact. */
  const railable = structured && Boolean(onOpenInRail) && result?.data != null;

  return (
    <div className="mb-1.5 border-l-2 border-accent-border pl-3">
      {/* The row is a container, not one button: the rail control has to be a
          sibling of the disclosure, not nested inside it. A button inside a
          button is invalid, and its click would toggle the disclosure too. */}
      <div className="flex w-full items-center gap-0.5">
      <button
        onClick={() => setOpen((o) => !o)}
        className={cn(
          "flex min-h-9 min-w-0 flex-1 items-center gap-2 rounded-md px-1 text-left text-sm",
          "border-0 bg-transparent cursor-pointer hover:bg-surface-sunken",
          "focus-ring",
        )}
        aria-expanded={open}
      >
        {result ? (
          // Was a "✓" / "✗" glyph pair at weight 700. Both the tick and the
          // cross are system-font glyphs whose shape and optical weight differ
          // per platform; these are one icon set at one stroke.
          <span
            className={cn(
              "flex size-4 shrink-0 items-center justify-center rounded-full",
              result.ok
                ? "bg-(--status-pass-bg) text-(--status-pass)"
                : "bg-(--status-fail-bg) text-(--status-fail)",
            )}
            aria-label={result.ok ? t("conv.toolSucceeded") : t("conv.toolFailed")}
          >
            {result.ok ? (
              <Check size={11} strokeWidth={3} aria-hidden />
            ) : (
              <X size={11} strokeWidth={3} aria-hidden />
            )}
          </span>
        ) : historical ? (
          // Replayed call, no persisted outcome — a static dot, never the
          // spinner: spinning here would read as "still running" forever.
          <span
            aria-label={t("conv.outcomeNotRecorded")}
            title={t("conv.outcomeNotRecordedHelp")}
            className="flex size-4 shrink-0 items-center justify-center text-text-muted"
          >
            <Minus size={12} strokeWidth={2.5} aria-hidden />
          </span>
        ) : unresolvedLive ? (
          // Live turn, already ended, this call has no result — stopped,
          // errored, or honest-cut. Also a static dot (a spinner would lie
          // the same way), but distinct wording: this call ran THIS turn,
          // it was not loaded from a saved conversation.
          <span
            aria-label={t("conv.callDidNotFinish")}
            title={t("conv.callDidNotFinishHelp")}
            className="flex size-4 shrink-0 items-center justify-center text-text-muted"
          >
            <Minus size={12} strokeWidth={2.5} aria-hidden />
          </span>
        ) : (
          <SmallSpinner />
        )}

        <span className="min-w-0 flex-1 truncate text-text-secondary">
          {narration}
          {outcome && (
            <span className="text-text-muted">
              {" · "}
              {outcome}
            </span>
          )}
        </span>

        {duration && (
          // Rendered only when the producer measured one, and tabular so a
          // column of them lines up down a round.
          <span
            title={t("trajectory.durationLabel")}
            className="tabular shrink-0 whitespace-nowrap text-xs text-text-muted"
          >
            {duration}
          </span>
        )}
        <ChevronRight
          size={14}
          strokeWidth={2}
          aria-hidden
          className={cn(
            "shrink-0 text-text-muted transition-transform duration-(--motion-fast) ease-(--ease-out)",
            open && "rotate-90",
          )}
        />
      </button>

      {railable && (
        <button
          type="button"
          onClick={() =>
            onOpenInRail!({
              kind: "tool",
              id: call.id,
              title: narration,
              card: result!.card,
              data: result!.data,
            })
          }
          aria-label={t("rail.open")}
          title={t("rail.open")}
          className={cn(
            "grid size-8 shrink-0 place-items-center rounded-md text-text-muted",
            "hover:bg-surface-sunken hover:text-foreground",
            "focus-ring",
          )}
        >
          <PanelRight size={14} strokeWidth={1.5} aria-hidden />
        </button>
      )}
      </div>

      {open && result?.data != null && (
        structured ? (
          <div className="mt-1.5 max-h-[30rem] overflow-y-auto overscroll-contain rounded-lg border border-border bg-surface px-3 py-2.5">
            <ToolResultView card={result!.card} data={result!.data} onCoordinateClick={onCoordinateClick} />
          </div>
        ) : (
          // THE FALLBACK SAYS WHEN IT CUT. `.slice(0, 2000)` ended mid-token
          // with nothing marking it, on the one surface whose whole job is to
          // show what actually arrived — a limit applied without a marker, which
          // is the failure this platform names in its own doctrine.
          //
          // It was not theoretical. `cert_review.review_submission` had begun
          // ORDERING ITS OWN RETURN DICT around this cut, with a comment saying
          // "the client slices the first 2,000 characters" and that with the
          // requirement list first "the counts a reader needs to see sat past
          // the cut". A producer arranging its payload around a debugging aid is
          // that aid doing a job it was never meant to do; that tool has a card
          // now, and the ones still here say when they have been clipped.
          <GenericPayload data={result.data} />
        )
      )}

      {/* A FAILED CALL'S WAY OUT. `evidence.error(message, guidance=...)` is how
          every refusing tool says what to call instead — the whole `NOT_AN_INPUT`
          / `UNSUPPORTED_LAYOUT` / `RECALC_UNVERIFIED` vocabulary carries one —
          and the card printed only "name failed: message". Shown whether or not
          the row is expanded, because a refusal the reader has to click to
          understand is a refusal they act on without reading. */}
      {result && result.ok === false && result.guidance && (
        <p className="mb-0 mt-1.5 text-xs text-text-secondary">{result.guidance}</p>
      )}

      {open && historical && (
        // Say so rather than invent a result: main.py persists {name, args}
        // only (main.py:1071), never the tool_result payload, so a replayed
        // card genuinely has nothing else to show here.
        <p className="mb-0 mt-1.5 text-xs italic text-text-muted">{t("conv.replayNote")}</p>
      )}

      {open && unresolvedLive && (
        // Distinct from `historical`'s note above (repair-round fix): this
        // call ran in the turn the user is looking at right now, not one
        // loaded from storage. Kept generic rather than naming one specific
        // cause (Stop / error / honest-cut) — the card has no signal for
        // which of the three actually happened, and guessing would be
        // exactly the kind of invented claim this fix exists to remove.
        <p className="mb-0 mt-1.5 text-xs italic text-text-muted">{t("conv.unresolvedNote")}</p>
      )}
    </div>
  );
}
