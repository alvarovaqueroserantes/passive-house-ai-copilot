/**
 * The composer: the textarea, the reasoning-effort selector, Send, and Stop.
 *
 * Lifted out of `Conversation`'s own return (R3/W2).
 *
 * F3 rebuilt the layout and left the contracts alone. What was measured on a
 * 390px viewport before: the textarea was **190px wide** — under half the
 * screen, because it shared one non-wrapping flex row with a select and two
 * buttons and was the only child allowed to shrink — and it rendered at
 * **14.4px**, under the 16px below which iOS Safari zooms the viewport on focus
 * and does not zoom back out. So every question typed on a phone began by
 * zooming the page.
 *
 * It is now one bordered box: the field owns a full-width row, the controls sit
 * beneath it inside the same frame, and the frame takes the focus ring through
 * `focus-within` so the composite still reads as a single control.
 *
 * Four things are load-bearing and deliberately unchanged:
 *   - the plan switch stays a `<button role="switch">` with its visible text
 *     INSIDE it. That text is the accessible name, and `Composer.test.tsx` looks
 *     the control up by that name in both locales. It is not swapped for the
 *     `Switch` primitive, whose name comes from a sibling `<label>` — a
 *     different naming mechanism is not a restyle.
 *   - `aria-describedby="platform-plan-help"` and the `#platform-plan-help` paragraph.
 *   - the `title` that says the change is "measured on a copy", asserted by name.
 *   - the three `aria-label`s the Playwright suite drives the app with:
 *     Message input, Send message, Stop streaming.
 */
"use client";
import { useRef } from "react";
import { Square } from "lucide-react";
import type { ReasoningEffort, WebMode } from "@/lib/types";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/cn";
import { Button, Select, Textarea } from "@/components/ui";

export function Composer({
  fileId,
  input,
  setInput,
  streaming,
  reasoningEffort,
  setReasoningEffort,
  planMode,
  setPlanMode,
  planVisible,
  planStatus,
  webMode = "off",
  setWebMode = () => {},
  onSend,
  onStop,
}: {
  /** Absent in knowledge-only mode — only changes the placeholder here. */
  fileId?: string;
  input: string;
  setInput: (value: string) => void;
  streaming: boolean;
  reasoningEffort: ReasoningEffort;
  setReasoningEffort: (value: ReasoningEffort) => void;
  /** `Conversation`'s `send` — the composer never owns the stream. */
  onSend: (message: string) => void;
  /** Aborts the in-flight stream; rendered only while `streaming`. */
  onStop: () => void;
  /** The reader's switch, as a LEVEL. `null` means "not known yet" — the thread's
   *  stored value has not come back from `GET /conversations/{cid}` — and the
   *  switch renders DISABLED until it does. That one word closes an unsafe race:
   *  `Conversation.tsx` records that a turn sent before the replay fetch resolves
   *  lands in the same thread, and `initialQuestion` auto-sends from an effect, so
   *  an initial `false` would turn a thread's plan mode OFF with nobody touching
   *  anything. */
  planMode: boolean | null;
  setPlanMode: (value: boolean) => void;
  /** Whether this conversation can write to a workbook at all.
   *
   *  NOT `fileId`. The server decides by `ctx["file_path"]`, which `_grounding`
   *  fills in the order `file_ids` > `file_id` > THE CONVERSATION'S PROJECT FILES
   *  — and selecting a thread from the project sidebar sets the conversation id
   *  and nothing else. Gating on `fileId` alone would hide the switch in a state
   *  where all three gated tools are being offered. An empty project over-shows
   *  it, which is the cheap direction to be wrong in. */
  planVisible: boolean;
  /** `brain.PLAN_PRESENTED` etc. — `"presented"` is the one that means a plan is
   *  waiting on a decision from THIS reader. Empty for a thread with none. */
  planStatus?: string;
  webMode?: WebMode;
  setWebMode?: (value: WebMode) => void;
}) {
  const { t } = useI18n();
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const canSend = !!input.trim() && !streaming;

  const submit = () => {
    const msg = input.trim();
    if (!msg || streaming) return;
    setInput("");
    onSend(msg);
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      submit();
    }
  };

  return (
    <div
      className={cn(
        "border-t border-border bg-surface py-3",
        // Under a home indicator the last row of a docked bar is untappable
        // without this.
        "pb-[max(0.75rem,env(safe-area-inset-bottom))]",
      )}
    >
      {/* Same measure AND the same horizontal inset as the turn list, so the
          field's left edge lines up with the answers it produces. The padding
          is inside the max-width, not outside it: outside, the two columns end
          up the same width but offset by the padding. */}
      <div className="mx-auto w-full max-w-(--lane-max) px-4 @min-[40rem]/platform-lane:px-6">
        <div
          className={cn(
            "rounded-xl border border-border-control bg-surface",
            "transition-[border-color,box-shadow] duration-(--motion-fast) ease-(--ease-out)",
            // The frame carries the focus state for the field inside it — the
            // whole box is one control as far as the reader is concerned.
            "focus-within:border-accent focus-within:ring-2 focus-within:ring-ring",
          )}
        >
          <Textarea
            ref={inputRef}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={handleKeyDown}
            placeholder={fileId ? t("conv.placeholderFile") : t("conv.placeholderNoFile")}
            disabled={streaming}
            rows={2}
            autoGrowMaxRows={10}
            aria-label={t("conv.inputAria")}
            // The frame above owns the border and the ring; this is the field
            // inside it.
            className="rounded-none border-0 bg-transparent px-3.5 pt-3 focus-visible:ring-0 focus-visible:border-transparent"
          />

          <div className="flex items-center gap-2 px-2 pb-2">
            <Select
              value={reasoningEffort}
              onChange={(e) => {
                const v = e.target.value as ReasoningEffort;
                setReasoningEffort(v);
                try { localStorage.setItem("arx.reasoningEffort", v); } catch { /* private mode */ }
              }}
              disabled={streaming}
              /* Both were hardcoded English while the textarea beside them used
                 `t("conv.inputAria")`. Found while adding the switch: a screen-reader
                 user on the Spanish default heard one control in each language. */
              title={t("conv.effortTitle")}
              aria-label={t("conv.effortAria")}
              className="w-auto min-h-(--tap-target) border-0 bg-transparent px-2 text-xs text-text-secondary hover:bg-surface-sunken"
            >
              <option value="off">off</option>
              <option value="low">low</option>
              <option value="high">high</option>
              <option value="max">max</option>
            </Select>

            <button
              type="button"
              role="switch"
              aria-checked={webMode !== "off"}
              aria-label={t("conv.webSearchAria")}
              title={t("conv.webSearchTitle")}
              disabled={streaming}
              onClick={() => setWebMode(webMode === "off" ? "search" : "off")}
              className={cn(
                "inline-flex min-h-(--tap-target) items-center gap-2 rounded-md border-0 bg-transparent px-1 text-xs",
                "focus-ring disabled:cursor-not-allowed disabled:opacity-50",
                webMode !== "off" ? "text-accent" : "text-text-secondary hover:text-foreground",
              )}
            >
              <span
                aria-hidden
                className={cn(
                  "relative h-3.5 w-6.5 shrink-0 rounded-full",
                  "transition-colors duration-(--motion-fast) ease-(--ease-out)",
                  webMode !== "off" ? "bg-accent-solid" : "bg-(--border-control)",
                )}
              >
                <span
                  className={cn(
                    "absolute top-0.5 size-2.5 rounded-full bg-surface",
                    "transition-[left] duration-(--motion-fast) ease-(--ease-out)",
                    webMode !== "off" ? "left-3.5" : "left-0.5",
                  )}
                />
              </span>
              {t("conv.webSearchLabel", {
                state: t(webMode !== "off" ? "conv.webSearchStateOn" : "conv.webSearchStateOff"),
              })}
            </button>

            <div className="ml-auto flex items-center gap-2">
              {streaming && (
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => onStop()}
                  aria-label={t("conv.stopAria")}
                >
                  <Square aria-hidden className="fill-current" />
                  {t("conv.stop")}
                </Button>
              )}
              <Button
                variant="primary"
                size="sm"
                onClick={submit}
                disabled={!canSend}
                aria-label={t("conv.sendAria")}
              >
                {t("conv.send")}
              </Button>
            </div>
          </div>
        </div>

        {/* The control strip. Beneath the field's frame and not inside it: the
            frame is the message, and a mode switch is about the next message. */}
        <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1">
          {planVisible && (
            <button
              type="button"
              role="switch"
              aria-checked={planMode === true}
              aria-describedby="platform-plan-help"
              disabled={planMode === null || streaming}
              onClick={() => setPlanMode(!planMode)}
              title={t("plan.toggleHelp")}
              className={cn(
                "inline-flex min-h-(--tap-target) items-center gap-2 rounded-md border-0 bg-transparent px-1 text-xs",
                "focus-ring",
                "disabled:cursor-not-allowed disabled:opacity-50",
                planMode ? "text-accent" : "text-text-secondary hover:text-foreground",
              )}
            >
              <span
                aria-hidden
                className={cn(
                  "relative h-3.5 w-6.5 shrink-0 rounded-full",
                  "transition-colors duration-(--motion-fast) ease-(--ease-out)",
                  planMode ? "bg-accent-solid" : "bg-(--border-control)",
                )}
              >
                <span
                  className={cn(
                    "absolute top-0.5 size-2.5 rounded-full bg-surface",
                    "transition-[left] duration-(--motion-fast) ease-(--ease-out)",
                    planMode ? "left-3.5" : "left-0.5",
                  )}
                />
              </span>
              {/* The visible text IS the accessible name. No `aria-label`: one
                  would OVERRIDE this text, and a 20-word label breaks the
                  `getByRole("switch", { name })` lookup that proves a screen-reader
                  user can reach the control at all. */}
              {t("plan.toggle")}
            </button>
          )}
          <p id="platform-plan-help" className="m-0 text-xs text-text-muted">
            {planVisible && planStatus === "presented"
              ? t("plan.waiting")
              : planVisible && planMode === true
                ? t("plan.on")
                : t("conv.disclaimerHint")}
          </p>
        </div>
      </div>
    </div>
  );
}
