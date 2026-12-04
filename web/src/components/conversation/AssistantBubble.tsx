/**
 * One assistant turn, whole: phase strip, the collapsible reasoning channel, the
 * tool-activity cards, the answer card with its citations, the lane summary, the
 * evidence table, the turn's own footer (integrity chips + trajectory toggle),
 * the disclaimer, and the error card with Retry.
 *
 * It owns the `RefHoverContext.Provider` that cross-highlights a citation chip
 * against its evidence row; `ref-hover.tsx` itself stays where it is.
 *
 * Moved verbatim out of components/Conversation.tsx (R3/W2); the footer row is
 * Wave 3 (U7 + U10) and is the only addition since.
 */
"use client";
import { useEffect, useRef, useState } from "react";
import { AlertTriangle, ChevronRight, Play, RotateCcw } from "lucide-react";
import { cn } from "@/lib/cn";
import { Button, Card } from "@/components/ui";
import type { ReasoningEffort } from "@/lib/types";
import { useI18n } from "@/lib/i18n";
import { publicationText, publicationView } from "@/lib/material-publication";
import type { RailItem } from "@/components/Rail";
import { memo } from "react";
import { EvidenceTable } from "../EvidenceTable";
import { RefHoverContext } from "../ref-hover";
import { AnswerText } from "./AnswerText";
import { evidenceForTurn } from "./evidence-order";
import { SaveAnswer } from "./SaveAnswer";
import { TurnActions } from "./TurnActions";
import { ElapsedSeconds, SmallSpinner } from "./atoms";
import { IntegrityChips, integrityFlags } from "./IntegrityChips";
import { LaneSummary } from "./LaneSummary";
import { PhaseStrip } from "./PhaseStrip";
import { PlanCard, planAwaitingDecision } from "./PlanCard";
import { PublicationStatus } from "./PublicationStatus";
import { ToolActivity } from "./ToolActivity";
import { TrajectoryPanel } from "./TrajectoryPanel";
import type { Turn } from "./turn-model";

// ── what the turn's own footer row can say ───────────────────────────────────

/** Whether this turn's trace can be asked for HONESTLY.
 *
 *  Both halves are required and neither is defaultable. Without a conversation
 *  id there is no route; without the BACKEND's turn id
 *  (`Turn.serverTurnId` — not `Turn.id`, which the server has never seen) the
 *  route falls back to "the latest turn of this conversation", which under any
 *  turn but the newest would render another turn's rounds and durations as if
 *  they were this one's. A missing toggle is a small loss; a toggle that shows
 *  the wrong turn's shape while looking right is the exact failure this panel
 *  was built to prevent. So it is hidden, not guessed.
 *
 *  Exported for the test that pins it: a rule enforced only by a `&&` inside
 *  JSX is a rule nobody can assert without rendering the whole bubble. */
export function traceable(turn: Turn, conversationId?: string): boolean {
  return Boolean(conversationId) && Boolean(turn.serverTurnId);
}

/** Whether the integrity half of the footer will render anything at all.
 *
 *  Deliberately NOT a re-implementation of `integrityFlags`: it calls it. The
 *  row's visibility and the chips' visibility must agree, and two copies of
 *  "greater than zero" is how they stop agreeing — leaving an empty flex row
 *  holding 0.75rem of margin under every clean answer. */
export function integrityRowVisible(turn: Turn): boolean {
  return integrityFlags(turn.usage).length > 0;
}

// ── Assistant bubble ─────────────────────────────────────────────────────────

/**
 * MEMOISED, and the measurement is why (F5.7).
 *
 * `Conversation.patch` maps over every turn on every `text` event —
 * `prev.map((t) => t.id === live ? { ...t, ...updates } : t)` — which is
 * correct, and gives every turn that did NOT change the same object identity it
 * had. Without `memo` React re-renders them all anyway, so an answer arriving
 * one token at a time re-renders the whole thread once per token.
 *
 * Measured with `Conversation.profile.test.tsx`, 200 `text` events into a
 * replayed thread, jsdom (which does no layout, so a browser pays more):
 *
 *     prior turns      1      5     20     50
 *     before          7ms   10ms   20ms   45ms
 *     after           5ms    5ms    4ms    5ms
 *
 * Linear in the length of the thread, and all of the slope is turns that did
 * not change. `memo` is only worth anything because the props are already
 * stable during a stream: `onCoordinateClick`, `onOpenInRail`, `onRetry` and
 * `onRetryAfterError` are all `useCallback`s whose deps do not move per token,
 * and `isLast`/`conversationId`/`reasoningEffort` do not either. If one of them
 * ever becomes an inline arrow, this comparison silently stops matching and the
 * cost comes back — with nothing red to say so, which is why the probe is a
 * committed file rather than something that ran once.
 */
export const AssistantBubble = memo(function AssistantBubble({
  turn,
  onCoordinateClick,
  onOpenInRail,
  onRetry,
  onRetryAfterError,
  isLast,
  conversationId,
  reasoningEffort,
}: {
  turn: Turn;
  onCoordinateClick: (c: string) => void;
  /** Open a tool result in the right rail. Threaded straight through to
   *  `ToolActivity`, which is the only thing here that has one to open. */
  onOpenInRail?: (item: RailItem) => void;
  /** Re-send a message. The optional second argument raises the reasoning level
   *  for that turn alone — see `Conversation.send`. */
  onRetry: (message: string, effort?: ReasoningEffort) => void;
  /** The ERROR CARD's Retry, which is a different act from "Ask again" and
   *  "Deeper": those are new questions, this one is a reader trying to get back
   *  an answer whose stream broke. `Conversation.retryAfterError` looks for it
   *  in the thread before spending a second turn on it. Falls back to `onRetry`
   *  so a caller that has not wired it keeps today's behaviour. */
  onRetryAfterError?: (message: string) => void;
  /** The level the composer is currently set to, so the turn's "Deeper" action
   *  knows which rung is next and hides itself at the top of the ladder. */
  reasoningEffort?: ReasoningEffort;
  /** Only the newest assistant turn may offer "Continue" — a cut turn earlier
   *  in the thread has already been continued past. */
  isLast?: boolean;
  /** The thread this turn belongs to. Absent until the backend has named the
   *  conversation — the very first turn of a new thread streams before its id
   *  comes back — and the trajectory toggle simply does not appear until then,
   *  because there is no route to call without it. */
  conversationId?: string;
}) {
  const { t } = useI18n();
  const [reasoningOpen, setReasoningOpen] = useState(false);
  // Collapsed by default once the turn is done: the answer is what the
  // reader came for, and the working is one click away.
  const [processOpen, setProcessOpen] = useState(false);
  const [hoveredRef, setHoveredRef] = useState<string | null>(null);

  // During the silent "Composing answer…" window the user cannot see that
  // anything is happening — auto-expand the reasoning strip the moment the
  // first thought arrives so the activity is visible. Once. The user can
  // still collapse it again; we never fight that.
  const autoExpandedRef = useRef(false);
  useEffect(() => {
    if (turn.streaming && turn.reasoning && !autoExpandedRef.current) {
      autoExpandedRef.current = true;
      setReasoningOpen(true);
    }
  }, [turn.streaming, turn.reasoning]);

  // Stable 1-based numbering shared by the inline citation chips, the
  // evidence-table rows (P2) AND the saved document. Derived in one place on
  // purpose: a `[3]` in a file the reader saved that is a different ref from the
  // `[3]` on the screen it came from is a provenance failure, and a second copy
  // of this derivation would drift without either copy looking wrong.
  const publication = publicationView(turn);
  const answerText = publicationText(turn, publication, t);
  const answerTurn = publication.kind === "invalid"
    ? { ...turn, text: answerText, ledger: new Map(), toolResults: [] }
    : turn;
  const { refs: dedupedEvidence, refIndex } = evidenceForTurn(answerTurn);

  // Wave 4 / A4 — this turn presented a plan and stopped for the reader. Computed
  // once: it decides three things below (the strip stays, the card appears,
  // "Continue" does not), and three copies of one condition is how they stop
  // agreeing about the same turn.
  const awaitingPlan = planAwaitingDecision(turn, isLast);

  // ── The process block: the phase strip, the reasoning channel and the tool
  //    calls. Extracted so it can be rendered in TWO positions.
  //
  //    While the turn streams it goes ABOVE, because the process is the only
  //    thing there is to look at and watching it is the point. The moment
  //    `done` lands it moves BELOW the answer and collapses behind one line.
  //
  //    That inversion is the whole change. Reading the tool calls before the
  //    answer is reading the working before the result, and a reader who came
  //    for a number had to scroll past four cards to reach it. Progressive
  //    disclosure puts the verdict first and the depth behind a control — and
  //    the depth here is not decoration, it is the provenance this platform
  //    exists to show, so it stays one click away and never further.
  const toolCount = turn.toolCalls.length;

  // The phase strip is NOT part of the collapsible block, and that distinction
  // is load-bearing.
  //
  // `|| awaitingPlan` is the case A5's own note anticipated: "once A4 supplies
  // [a review], a turn that stopped for a decision is exactly the turn whose
  // strip must stay on screen". `review` arrives on `done`, at which moment
  // `streaming` goes false — so gated on `streaming` alone the badge would have
  // had exactly zero frames in which to render.
  //
  // Folding it into the disclosure alongside the tool calls hid it on exactly
  // that turn, which `AssistantBubble.test.tsx` caught. The strip is not part of
  // the working: while a turn streams it says what is happening, and when a turn
  // stops for a decision it says the platform is WAITING FOR THE READER. Neither
  // belongs one click away.
  const strip = (turn.streaming || awaitingPlan) && (
    <PhaseStrip stage={turn.stage} detail={turn.statusDetail} review={turn.review} />
  );

  // The working: what the agent read and ran to get there. This is the half that
  // moves below the answer and collapses once the turn is done.
  const working = (
    <>
      {/* Reasoning — visually separate, collapsible */}
      {turn.reasoning && (
        <div className="mb-2 overflow-hidden rounded-lg border border-border">
          <button
            onClick={() => setReasoningOpen((o) => !o)}
            className={cn(
              "flex w-full min-h-(--tap-target) items-center gap-1.5 px-3 text-left",
              "border-0 bg-surface-sunken text-xs font-semibold text-text-secondary",
              "cursor-pointer hover:text-foreground",
              "focus-ring focus-visible:-outline-offset-2",
            )}
            aria-expanded={reasoningOpen}
          >
            {/* One chevron, rotated — was two glyphs, "▾" and "▸", which are
                different shapes at different optical weights in the system font. */}
            <ChevronRight
              size={14}
              strokeWidth={2}
              aria-hidden
              className={cn(
                "shrink-0 transition-transform duration-(--motion-fast) ease-(--ease-out)",
                reasoningOpen && "rotate-90",
              )}
            />
            {t("conv.thinking")}
            {turn.streaming && !turn.text && <SmallSpinner />}
          </button>
          {reasoningOpen && (
            <div
              className={cn(
                "max-h-56 overflow-y-auto overscroll-contain border-t border-border",
                "px-3 py-2.5 text-sm italic text-text-secondary whitespace-pre-wrap",
              )}
            >
              {turn.reasoning}
            </div>
          )}
        </div>
      )}

      {/* Tool activity narration */}
      {turn.toolCalls.map((tc, i) => {
        const result = turn.toolResults.find((r) => r.id === tc.id);
        return (
          <ToolActivity
            key={tc.id ?? i}
            call={tc}
            result={result}
            streaming={turn.streaming}
            replayed={turn.replayed ?? false}
            onCoordinateClick={onCoordinateClick}
            onOpenInRail={onOpenInRail}
          />
        );
      })}
    </>
  );

  /** Is there anything in the working worth a disclosure at all? */
  const hasWorking = Boolean(turn.reasoning) || toolCount > 0;

  return (
    // `group/turn` is what the action row's hover and focus reveal hangs off.
    // Named rather than bare, so a nested group inside a card cannot capture it.
    <div className="group/turn mb-8">
      {/* The strip renders in place, in both states. */}
      {strip}

      {/* Live: the working leads, because it is all there is to look at. */}
      {turn.streaming && working}

      {/* Main answer card */}
      {(answerText || turn.streaming || turn.aborted) && (
        <Card level="raised" padding="none" className="px-5 py-4">
          <RefHoverContext.Provider value={{ hoveredRef, setHoveredRef }}>
          <PublicationStatus view={publication} />
          {answerText ? (
            <AnswerText
              text={answerText}
              ledger={answerTurn.ledger}
              material={Boolean(publication.publication)}
              indexMap={refIndex}
              onCoordinateClick={onCoordinateClick}
            />
          ) : (
            !turn.aborted && (
              <div className="flex items-center gap-2 text-base text-text-muted">
                <SmallSpinner />
                <span>{t("conv.composing")}</span>
                {/* The silent window — an elapsed counter proves the agent is
                    alive while no text has arrived yet. */}
                {turn.startedAt && (
                  <span
                    className="tabular text-text-muted"
                    // Was the hardcoded English "Elapsed time" beside labels
                    // that all went through t().
                    aria-label={t("conv.elapsedAria")}
                  >
                    · <ElapsedSeconds startedAt={turn.startedAt} />
                  </span>
                )}
              </div>
            )
          )}

          {/* Stop pressed — the answer was cut short; say so, muted. */}
          {turn.aborted && (
            <p className={cn("mb-0 text-sm italic text-text-muted", turn.text ? "mt-2" : "mt-0")}>
              {t("conv.stopped")}
            </p>
          )}

          {/* Plan mode's reviewable card (Wave 4 / A4): this turn stopped to ask,
              rather than finishing. It sits above "Continue" and excludes it —
              see the `!awaitingPlan` below. */}
          {awaitingPlan && <PlanCard onApprove={onRetry} />}

          {/* The resumption half of the honest-cut contract. The closure text
              (backend, brain.py) promises the next turn resumes from the cut;
              this chip is the one-click way to invoke that promise. Rendered
              only when the backend says a limit cut the turn AND the platform
              had to close it (turnCut), and only on the newest turn.

              `!awaitingPlan` is belt to the braces of the four `usage` keys
              `turnCut` is folded from: a plan presented for review is false on all
              four (nothing cut it, the model wrote it, nothing is pending, nothing
              is running), so the two are already mutually exclusive today. It is
              written out because if that ever stops being true the failure is
              silent and pointed the wrong way — the reader would be offered
              "Continue" for a decision that is theirs to make, and would spend a
              turn re-deciding what the platform stopped to ask them. */}
          {!turn.streaming && turn.turnCut && isLast && !awaitingPlan && (
            <Button
              size="sm"
              variant="secondary"
              className="mt-2.5 rounded-full border-accent text-accent hover:bg-accent-subtle"
              onClick={() =>
                onRetry(
                  "Continue — run the pending measurement from where the last turn stopped.",
                )
              }
            >
              {/* The glyph used to live INSIDE the translated string
                  (`"conv.continue": "▶ Continue — …"`), which made it part of the
                  button's accessible name — every other decorative glyph in the
                  app is wrapped in aria-hidden, and this one was announced. It is
                  an icon now, and the string is words only. */}
              <Play aria-hidden className="fill-current" />
              {t("conv.continue")}
            </Button>
          )}

          {/* Lane counts — how much rests on which source */}
          {turn.lanes && Object.keys(turn.lanes).length > 0 && (
            <LaneSummary
              lanes={turn.lanes}
              ledger={turn.ledger ? Array.from(turn.ledger.values()) : undefined}
            />
          )}

          {/* The one thing that leaves this product as a file.
              Beside the evidence table on purpose: that table is what the saved
              document is FOR, so the control sits where the reader is already
              looking at the provenance they are about to keep. */}
          {!turn.streaming && turn.text && (
            <TurnActions
              text={answerText}
              // The question is `retryMessage`, set on every live turn. A turn
              // replayed from storage has none, and then the re-ask actions are
              // simply absent — sending an invented question would be worse than
              // offering nothing.
              question={turn.retryMessage}
              currentEffort={reasoningEffort}
              onAskAgain={onRetry}
            >
              <SaveAnswer turn={turn} conversationId={conversationId} />
            </TurnActions>
          )}

          {/* Evidence table */}
          {dedupedEvidence.length > 0 && (
            <EvidenceTable
              refs={dedupedEvidence}
              refIndex={refIndex}
              onCoordinateClick={onCoordinateClick}
            />
          )}
          </RefHoverContext.Provider>

          {/* The turn's account of itself: what it flagged, and what it did.
              Both halves are read from data the backend already published and
              the client already received — `done.usage` for the chips, the
              durable `turn_events` rows for the panel — so nothing here is
              derived, estimated or re-computed on this side of the wire.

              `!turn.streaming` gates the whole row. `usage` arrives only with
              `done`, and `serverTurnId` with it, so mid-stream there is nothing
              to show; stating that explicitly beats relying on both fields
              happening to be undefined.

              The chips are SILENT on a clean turn (IntegrityChips returns null)
              and the trajectory toggle is hidden when this turn cannot be named
              to the server — so on the ordinary case this row collapses to
              nothing and costs no vertical space.

              It sits INSIDE the answer card, so a turn that errored before
              producing any text has no footer. That is right rather than a gap:
              such a turn never reached `done`, so it carries neither a usage
              dict nor a turn id, and both halves would be empty anyway.

              The two `!` below are justified by `traceable` and by nothing else
              — it is the single place that rule lives, and TypeScript cannot
              follow a predicate across a call. Do not replace them with an
              inline `conversationId && turn.serverTurnId &&`: that would put a
              second copy of the rule here, and the copy is what drifts. */}
          {!turn.streaming &&
            (integrityRowVisible(turn) || traceable(turn, conversationId)) && (
              <div className="mt-3 flex flex-col items-start gap-1.5">
                <IntegrityChips usage={turn.usage} />
                {traceable(turn, conversationId) && (
                  <div className="self-stretch">
                    <TrajectoryPanel
                      conversationId={conversationId!}
                      turnId={turn.serverTurnId!}
                      usage={turn.usage}
                    />
                  </div>
                )}
              </div>
            )}

          {/* Trust disclaimer — deterministic, from events.done, not the model.
              A quiet statement of fact, not a warning, so it is styled muted
              rather than in the fail/alarm palette. Absent entirely for
              knowledge-only answers (the backend sends "" in that case). */}
          {!turn.streaming && turn.disclaimer && (
            <p className="mb-0 mt-3 border-t border-border-subtle pt-2 text-xs italic leading-relaxed text-text-muted">
              {turn.disclaimer}
            </p>
          )}
        </Card>
      )}

      {/* Finished: the process moves under the answer, behind one line that says
          how much of it there is. Silent when there is nothing to disclose — a
          turn that answered from the corpus alone shows no empty toggle. */}
      {!turn.streaming && hasWorking && (
        <div className="mt-2">
          <button
            onClick={() => setProcessOpen((o) => !o)}
            className={cn(
              "flex min-h-9 items-center gap-1.5 rounded-md px-1 text-xs",
              "border-0 bg-transparent text-text-muted",
              "cursor-pointer hover:text-foreground",
              "focus-ring",
            )}
            aria-expanded={processOpen}
          >
            <ChevronRight
              size={13}
              strokeWidth={2}
              aria-hidden
              className={cn(
                "shrink-0 transition-transform duration-(--motion-fast) ease-(--ease-out)",
                processOpen && "rotate-90",
              )}
            />
            {t("conv.howItGotHere", { n: toolCount })}
          </button>
          {processOpen && <div className="mt-1.5">{working}</div>}
        </div>
      )}

      {/* Error — friendly headline first, raw detail second, Retry re-sends the
          exact same message as a new turn. */}
      {turn.errorMessage && (
        <Card
          role="alert"
          level="flat"
          tone="fail"
          padding="sm"
          className="text-base text-(--status-fail)"
        >
          <div className="flex items-start gap-2">
            <AlertTriangle size={16} strokeWidth={1.75} aria-hidden className="mt-0.5 shrink-0" />
            <div className="min-w-0 flex-1">
              <p className="m-0 font-semibold">{t("conv.errorHeadline")}</p>
              {/* The raw detail stays plain text and stays selectable: the smoke
                  suite reads it back (`/POST \/ask → 500/`), and a reader pasting
                  it into a bug report is the point of showing it at all. */}
              <p className="m-0 mt-0.5 whitespace-pre-wrap break-words text-xs opacity-85">
                {turn.errorMessage}
              </p>
              {/* WHAT TO DO ABOUT IT, above the Retry button rather than below
                  the fold: the guidance often says whether retrying is the right
                  move at all ("set the key and restart", "ask again more
                  narrowly"), so a reader who sees Retry first has already been
                  answered by the wrong control. Server prose, shown as sent —
                  same as the detail above it. */}
              {turn.errorGuidance && (
                <p className="m-0 mt-1.5 whitespace-pre-wrap break-words text-xs text-text-secondary">
                  {turn.errorGuidance}
                </p>
              )}
              {turn.retryMessage && !turn.streaming && (
                <Button
                  size="sm"
                  variant="secondary"
                  className="mt-2.5 border-(--status-fail-border) text-(--status-fail) hover:bg-(--status-fail-bg)"
                  onClick={() => (onRetryAfterError ?? onRetry)(turn.retryMessage!)}
                  aria-label={t("conv.retryAria")}
                >
                  <RotateCcw aria-hidden />
                  {t("common.retry")}
                </Button>
              )}
            </div>
          </div>
        </Card>
      )}
    </div>
  );
});
