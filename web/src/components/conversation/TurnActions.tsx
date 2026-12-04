/**
 * What a reader can do with a finished answer.
 *
 * A turn had exactly one affordance before this — "Save answer" — so a reader
 * who wanted the text somewhere else selected it by hand, and a reader whose
 * turn came back thin had no way to ask for more than the effort the last one
 * used. The actions here are deliberately NOT a generic copy/regenerate bar:
 * they are the things this product's readers actually do with a number that
 * traces to a cell.
 *
 *   Copy      the answer as text, for a report or an email.
 *   Ask again the same question, unchanged — the honest move when a turn was
 *             cut short, or when a lane the answer needed was unavailable.
 *   Deeper    the same question at the next reasoning level up. Absent at `max`,
 *             because there is nothing above it and an inert control is worse
 *             than none.
 *   Save      the existing exporter, kept in place.
 *
 * Visibility follows the 2026 convention and the reason behind it: revealed on
 * hover or focus at pointer widths, ALWAYS VISIBLE on touch — a hover-only
 * control does not exist on a phone. `focus-within` is what makes the keyboard
 * path work; without it the actions would be reachable by Tab and invisible
 * while focused.
 */
"use client";
import { useCallback, useEffect, useState } from "react";
import { Check, Copy, RefreshCw, Sparkles } from "lucide-react";
import type { ReasoningEffort } from "@/lib/types";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/cn";
import { Button } from "@/components/ui";

/** The ladder the composer offers, in order. `undefined` at the top. */
export const EFFORT_LADDER: ReasoningEffort[] = ["off", "low", "high", "max"];

export function nextEffort(current: ReasoningEffort): ReasoningEffort | undefined {
  const i = EFFORT_LADDER.indexOf(current);
  // An unknown value is treated as the top rung rather than silently promoted:
  // offering "deeper" and then sending the same level is a control that lies.
  if (i < 0) return undefined;
  return EFFORT_LADDER[i + 1];
}

export function TurnActions({
  text,
  question,
  currentEffort,
  onAskAgain,
  children,
}: {
  /** The answer, for the clipboard. */
  text: string;
  /** The question that produced this turn, if it is known. Live turns carry it;
   *  a turn replayed from storage may not, and then the two re-ask actions are
   *  absent rather than sending something invented. */
  question?: string;
  currentEffort?: ReasoningEffort;
  onAskAgain?: (message: string, effort?: ReasoningEffort) => void;
  /** `SaveAnswer`, threaded in so the row is one group. */
  children?: React.ReactNode;
}) {
  const { t } = useI18n();
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (!copied) return;
    const id = setTimeout(() => setCopied(false), 2000);
    return () => clearTimeout(id);
  }, [copied]);

  const copy = useCallback(async () => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
    } catch {
      // Clipboard is permission-gated and absent over plain HTTP on some
      // browsers. Staying silent is right: the text is on screen and
      // selectable, so nothing is lost and a red banner would overstate it.
    }
  }, [text]);

  const deeper = currentEffort ? nextEffort(currentEffort) : undefined;
  const canAskAgain = Boolean(question && onAskAgain);

  return (
    <div
      className={cn(
        "mt-2 flex flex-wrap items-center gap-1",
        // Touch: always there. Pointer: revealed on hover or keyboard focus.
        "opacity-100 transition-opacity duration-(--motion-fast) ease-(--ease-out)",
        "[@media(hover:hover)]:opacity-0",
        "[@media(hover:hover)]:group-hover/turn:opacity-100",
        "[@media(hover:hover)]:group-focus-within/turn:opacity-100",
      )}
    >
      <Button size="xs" variant="ghost" onClick={copy} aria-label={t("turn.copyAria")}>
        {copied ? <Check aria-hidden /> : <Copy aria-hidden />}
        {copied ? t("turn.copied") : t("turn.copy")}
      </Button>

      {canAskAgain && (
        <Button
          size="xs"
          variant="ghost"
          onClick={() => onAskAgain!(question!)}
          aria-label={t("turn.askAgainAria")}
        >
          <RefreshCw aria-hidden />
          {t("turn.askAgain")}
        </Button>
      )}

      {canAskAgain && deeper && (
        <Button
          size="xs"
          variant="ghost"
          onClick={() => onAskAgain!(question!, deeper)}
          aria-label={t("turn.deeperAria", { level: deeper })}
          title={t("turn.deeperAria", { level: deeper })}
        >
          <Sparkles aria-hidden />
          {t("turn.deeper")}
        </Button>
      )}

      {children}
    </div>
  );
}
