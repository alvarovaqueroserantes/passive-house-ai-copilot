/**
 * The turn in flight, visible from anywhere — and stoppable from anywhere.
 *
 * A turn takes tens of seconds and its only sign of life lived inside the
 * conversation surface. Switch to the briefing to check a number while you wait
 * and the platform went silent: no indication anything was running, and — worse
 * — no way to stop it. The composer's own Stop button is mounted in the
 * conversation, so a reader on another surface who realised they had asked the
 * wrong question had to navigate back to cancel, which is exactly the moment
 * navigating is most annoying.
 *
 * So the chip lives in the top bar, which every surface has and which exists on
 * a phone. It says three things and no more:
 *
 *   what     the stage the agent reports — Reading / Thinking / Working /
 *            Answering. NOT invented: it is the same `status` event the phase
 *            strip renders, so the two can never disagree.
 *   how long elapsed, ticking. There is no percentage to show and inventing one
 *            would be a number that was not measured.
 *   stop     the same `AbortController` the composer's button holds.
 *
 * The body is a button too: it takes you to the turn. A live indicator you
 * cannot follow is a notification, and this is meant to be a way back.
 *
 * ONE NAMING CONSTRAINT, and it is load-bearing. The composer's Stop is named
 * `conv.stopAria` — "Stop streaming" — and `tests/smoke.spec.ts` drives it with
 * `getByRole("button", { name: "Stop streaming" })`, a STRICT locator that fails
 * on two matches rather than picking one. This button therefore carries its own
 * name. That is not a workaround: the two controls sit in different places and a
 * reader who tabs past both deserves to be told which is which.
 */
"use client";
import { useEffect, useState } from "react";
import { Square } from "lucide-react";
import type { Stage } from "@/lib/types";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/cn";
import { Spinner } from "@/components/ui";
import { formatElapsed } from "@/components/WorkbookStatus";

/** What `Conversation` reports upward while a turn is in flight. */
export interface LiveTurnState {
  /** The agent's own last reported stage, or undefined before the first one. */
  stage?: Stage;
  /** Abort the stream. The same controller the composer's Stop button holds. */
  stop: () => void;
}

/**
 * Seconds since this turn started.
 *
 * Keyed on nothing but mount: the component is rendered only while a turn is in
 * flight and unmounted when it ends, so its own lifetime IS the turn's. That
 * makes the elapsed count honest by construction — there is no stale start time
 * it could keep across two turns.
 */
function useTicker(): number {
  const [n, setN] = useState(0);
  useEffect(() => {
    const start = Date.now();
    const id = setInterval(() => setN(Math.round((Date.now() - start) / 1000)), 1000);
    return () => clearInterval(id);
  }, []);
  return n;
}

export function LiveTurnChip({
  live,
  onGoToTurn,
}: {
  live: LiveTurnState;
  /** Bring the reader to the turn. Absent when they are already looking at it. */
  onGoToTurn?: () => void;
}) {
  const { t } = useI18n();
  const elapsed = useTicker();
  const label = live.stage ? t(`stage.${live.stage}`) : t("live.working");

  const body = (
    <>
      <Spinner size="xs" />
      {/* The stage is the first thing to go at narrow widths: the spinner
          already says "something is happening" and the elapsed count says it is
          still alive, which is what a phone has room for. */}
      <span className="hidden truncate text-xs text-text-secondary sm:inline">{label}</span>
      <span className="tabular shrink-0 text-2xs text-text-muted">{formatElapsed(elapsed)}</span>
    </>
  );

  return (
    <div
      // A live region, so a reader who cannot see the spinner is told a turn is
      // running. `polite`, not `assertive`: it must not interrupt them reading
      // the answer to the previous question.
      role="status"
      aria-live="polite"
      aria-label={t("live.aria", { stage: label, seconds: elapsed })}
      className={cn(
        "flex shrink-0 items-center gap-1.5 rounded-md border border-accent-border",
        "bg-accent-subtle pl-2 pr-1",
      )}
    >
      {onGoToTurn ? (
        <button
          type="button"
          onClick={onGoToTurn}
          aria-label={t("live.goTo")}
          className={cn(
            "flex min-h-8 items-center gap-1.5 rounded-md px-0.5",
            "focus-ring",
          )}
        >
          {body}
        </button>
      ) : (
        <span className="flex min-h-8 items-center gap-1.5 px-0.5">{body}</span>
      )}

      <button
        type="button"
        onClick={live.stop}
        // NOT `conv.stopAria`. See the header: the composer's Stop owns that
        // name and the smoke suite's locator is strict.
        aria-label={t("live.stopAria")}
        title={t("live.stopAria")}
        className={cn(
          "grid size-7 shrink-0 place-items-center rounded text-text-secondary",
          "hover:bg-surface hover:text-foreground",
          "focus-ring",
        )}
      >
        <Square size={11} strokeWidth={2.5} fill="currentColor" aria-hidden />
      </button>
    </div>
  );
}
