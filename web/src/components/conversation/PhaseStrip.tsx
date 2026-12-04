/**
 * Reading -> Thinking -> Working -> Answering, with the active stage highlighted
 * and the finished ones checked.
 *
 * Moved verbatim out of components/Conversation.tsx (R3/W2). Wave 4 (A5) adds the
 * review badge and is the only change since.
 */
"use client";
import type { ReviewKind, Stage } from "@/lib/types";
import { ChevronRight, Circle, CircleCheck, CircleDot, Pause } from "lucide-react";
import { cn } from "@/lib/cn";
import { Badge } from "@/components/ui";
import { useI18n } from "@/lib/i18n";

// ── Agent phase strip ─────────────────────────────────────────────────────────

const STAGE_ORDER: Stage[] = ["reading", "thinking", "working", "answering"];

/** Exported (A5) so the dictionary-parity test can iterate the real map instead
 *  of re-typing these four — a hand-copied list is what stops matching the map
 *  the day the map changes, which is the only day the gate has a job to do. */
export const STAGE_KEYS: Record<Stage, string> = {
  reading: "stage.reading",
  thinking: "stage.thinking",
  working: "stage.working",
  answering: "stage.answering",
};

/** The one key the strip names that is not a stage label. Exported with
 *  `STAGE_KEYS` and `REVIEW_KEYS` for the same reason: so the parity gate covers
 *  every string this component can render, from the component's own declarations. */
export const STRIP_ARIA_KEY = "stage.agentStatus";

/** The review channel's label, one key per kind of stop.
 *
 *  `Record<ReviewKind, string>` is the gate, and it is the reason this map exists
 *  rather than a template literal: the vocabulary is spelled in three places by
 *  necessity (the Python `Literal`, the TypeScript union, the dictionaries), and
 *  a `Record` keyed on the union makes the compiler refuse a build where a new
 *  kind has no label. The dictionary half is caught by this component's own test,
 *  which resolves every key below in BOTH locales and fails if either falls back
 *  to the key itself.
 *
 *  Exported so that test can iterate it instead of re-typing the list — a
 *  hand-copied list is exactly what would go stale on the second kind. */
export const REVIEW_KEYS: Record<ReviewKind, string> = {
  plan: "review.plan",
};

/** Whether a value off the wire names a review this client can render.
 *
 *  `DoneEvent.review` is typed `ReviewKind | (string & {})` because the backend
 *  can only be TRUSTED to send one of the vocabulary — it drops an unrecognised
 *  kind server-side — and a newer server is still free to know a kind this build
 *  does not. An unknown kind must render nothing rather than a raw key or an
 *  empty badge, so the check is membership in `REVIEW_KEYS`, not a truthiness
 *  test on the string.
 *
 *  Exported for the same reason `traceable` is in AssistantBubble.tsx: a rule
 *  enforced only by a `&&` inside JSX cannot be asserted without rendering. */
export function isReviewKind(value: unknown): value is ReviewKind {
  return typeof value === "string" && Object.hasOwn(REVIEW_KEYS, value);
}

/** Reading → Thinking → Working → Answering, with the active stage highlighted
 *  and finished stages checked. The stage arrives on the "status" event and
 *  was previously discarded; it is the one signal that turns a multi-minute
 *  agent turn into a legible pipeline (P1).
 *
 *  `review` (A5) is the fifth thing this strip can say and deliberately NOT a
 *  fifth stage: `STAGE_ORDER` draws one box per member of `Stage`, and the four
 *  are things the agent is DOING, whereas a review is the agent having stopped
 *  and handed the next move to the reader. It renders as a badge beside the
 *  strip, not as a box in it, so the pipeline still reads as four steps.
 *
 *  It is also why this component may outlive `turn.streaming`. Its caller renders
 *  it under that flag today, which is correct while `review` has no producer;
 *  once A4 supplies one, a turn that stopped for a decision is exactly the turn
 *  whose strip must stay on screen. Nothing here assumes either. */
export function PhaseStrip({
  stage,
  detail,
  review,
}: {
  stage?: Stage;
  detail?: string;
  /** Typed as the wire type, unnarrowed, so this component performs the same
   *  fallback the contract requires rather than making its caller do it. */
  review?: ReviewKind | (string & {});
}) {
  const { t } = useI18n();
  const activeIdx = stage ? STAGE_ORDER.indexOf(stage) : -1;
  const reviewKind = isReviewKind(review) ? review : null;
  return (
    <div
      className="mb-1.5 flex flex-wrap items-center gap-2 text-2xs"
      aria-live="polite"
      aria-label={t(STRIP_ARIA_KEY)}
    >
      <div className="flex items-center gap-1">
        {STAGE_ORDER.map((s, i) => {
          const done = activeIdx > i;
          const active = activeIdx === i;
          return (
            <span
              key={s}
              // The stage's state, said once and read by both the styling below
              // and the tests. It used to be inferred from which of "✓ / ● / ○"
              // the span happened to contain, which is a weak proxy twice over:
              // the marker is decorative, and any of those characters appearing
              // in a `detail` string would have inflated the count.
              data-state={done ? "done" : active ? "active" : "pending"}
              className={cn(
                "inline-flex items-center gap-1 whitespace-nowrap uppercase tracking-wider",
                active
                  ? "font-bold text-accent"
                  : done
                  ? "font-medium text-(--status-pass)"
                  : "font-medium text-text-muted",
              )}
            >
              {/* Was "✓ / ● / ○" — three system glyphs at three different
                  optical weights standing in for one three-state marker. */}
              {done ? (
                <CircleCheck size={11} strokeWidth={2.5} aria-hidden className="shrink-0" />
              ) : active ? (
                <CircleDot size={11} strokeWidth={2.5} aria-hidden className="shrink-0" />
              ) : (
                <Circle size={11} strokeWidth={2.5} aria-hidden className="shrink-0" />
              )}
              {t(STAGE_KEYS[s])}
              {i < STAGE_ORDER.length - 1 && (
                <ChevronRight
                  size={11}
                  strokeWidth={2}
                  aria-hidden
                  className="mx-0.5 shrink-0 text-border-control"
                />
              )}
            </span>
          );
        })}
      </div>
      {reviewKind && (
        <Badge tone="warn" size="sm" className="font-bold uppercase tracking-wider">
          <Pause size={10} strokeWidth={2.5} aria-hidden className="fill-current" />
          {t(REVIEW_KEYS[reviewKind])}
        </Badge>
      )}
      {detail && <span className="text-text-muted">{detail}</span>}
    </div>
  );
}
