/**
 * Plan mode's reviewable card (Wave 4 / A4) — the reader's half of the checkpoint.
 *
 * The plan itself is NOT rendered here. It arrived as `text` events and is already
 * on screen as the turn's answer, through `AnswerText`, with its citations resolved
 * and its markdown intact — because the plan IS the answer (`exit_plan_mode`
 * concludes the turn). Re-rendering it here would put the same document on screen
 * twice and, worse, would render it through a second path that does not resolve
 * citations. What this card adds is the three things the prose cannot say for
 * itself: that the turn STOPPED rather than finished, what the platform will and
 * will not do about it, and one button.
 *
 * **IT SAYS, IN WORDS, THAT THE ENFORCEMENT IS SOFT.** That is a requirement of the
 * unit and not a caption: what stops a workbook-writing tool is one refusal in
 * `brain.py`'s pre-dispatch cascade — `if refusal is None and plan_mode_on and
 * writes_workbook(name)` — and nothing else. No file is locked, nothing is mounted
 * read-only, and the model is still free to answer without a plan at all.
 * `dsh-plan-mode`'s README is emphatic about why this has to be visible: a soft mode
 * presented as a hard gate is worse than no mode, because a reader who believes the
 * file is protected stops reading the plan, which is the only thing protecting it.
 *
 * **ONE BUTTON, AND THE ABSENCE OF THE SECOND IS THE DESIGN.** Approve sends the
 * literal `Approve` as the next user message — the backend matches it against a
 * closed set (`brain._PLAN_APPROVALS`) and anything else is carried back to the
 * model as feedback, verbatim, under `arx:plan-feedback`. There is deliberately no
 * "Revise" button: a button can only send words nobody typed, and those words would
 * reach the model quoted as the reader's own judgement of the plan. Revision is a
 * sentence the reader writes, so the card says so and leaves the composer to it.
 *
 * The literal is NOT translated, and that follows the precedent already in the
 * tree: the "Continue" chip sends `"Continue — run the pending measurement…"` in
 * English whatever the locale is. It is a protocol token the backend matches, not
 * prose for a human; the BUTTON is translated, the message is not.
 *
 * **LIVE-ONLY, and stated rather than discovered.** `DoneEvent.review` is not
 * persisted — `main.py` writes `usage_json`, `ledger` and `header_json`, and this
 * field is on none of them — so a reloaded thread renders a presented plan as an
 * ordinary answer and this card does not come back. The degradation is cosmetic and
 * not behavioural: the plan is still on screen (it is the answer text), the BACKEND
 * still holds it as `presented`, and typing "Approve" still decides it. Putting the
 * kind into `usage` to survive the reload was available and was refused —
 * `events.py` rules that channel out, `usage` is the turn's account of what it COST,
 * and its sanctioned key shape is a counter `/ops/turns` aggregates.
 */
"use client";
import { Pause } from "lucide-react";
import { useI18n } from "@/lib/i18n";
import { isReviewKind } from "./PhaseStrip";
import type { Turn } from "./turn-model";

/** The exact message the Approve button sends. A protocol token, matched by
 *  `brain.is_plan_approval` against a closed set — see the header for why it is
 *  not translated. */
export const APPROVE_MESSAGE = "Approve";

/** Whether this turn should offer the plan review affordance.
 *
 *  Three conditions and none is decorative:
 *
 *  * `isReviewKind(turn.review)` — membership in the vocabulary, not truthiness. A
 *    newer server may know a review kind this build does not, and an unknown kind
 *    must render nothing rather than a card whose text describes plan mode.
 *  * `!turn.streaming` — `review` arrives on `done`, so a card before that would be
 *    describing a decision the turn has not yet asked for.
 *  * `isLast` — the same rule "Continue" already follows. A plan earlier in the
 *    thread has been decided past; offering Approve on it would send an approval
 *    the backend reads against whatever plan is presented NOW, which may be a
 *    different one.
 *
 *  Exported because a rule enforced only by a `&&` inside JSX cannot be asserted
 *  without rendering — the reason `traceable` in AssistantBubble.tsx is exported. */
export function planAwaitingDecision(turn: Turn, isLast?: boolean): boolean {
  return Boolean(isLast) && !turn.streaming && isReviewKind(turn.review)
    && turn.review === "plan";
}

export function PlanCard({
  onApprove,
}: {
  /** Sends the next user message. `AssistantBubble` passes the same `onRetry` the
   *  Continue chip uses, so an approval is an ordinary turn — no second route, no
   *  in-process rendezvous, and nothing blocking `COPILOT_DEADLINE_S`. */
  onApprove: (message: string) => void;
}) {
  const { t } = useI18n();
  return (
    <div
      className="mt-3 py-3 px-3.5 border border-(--status-warn-border) bg-(--status-warn-bg) rounded-lg"
    >
      <div
        className="flex items-center gap-1.5 text-sm font-bold text-(--status-warn)"
      >
        <Pause size={13} strokeWidth={2.5} aria-hidden className="shrink-0 fill-current" />
        {/* A5's key, reused rather than copied: the badge on the phase strip and
            this heading name the same state, and two strings for one state are two
            things to keep in step. */}
        {t("review.plan")}
      </div>

      <p
        className="mt-1.5 mx-0 mb-0 text-sm leading-relaxed text-text-secondary"
      >
        {t("plan.decide")}
      </p>

      <p
        className="mt-1.5 mx-0 mb-0 text-xs leading-relaxed text-text-muted"
      >
        {t("plan.soft")}
      </p>

      <button
        onClick={() => onApprove(APPROVE_MESSAGE)}
        style={{
          marginTop: "0.6rem",
          padding: "0.35rem 0.9rem",
          fontSize: "0.8rem",
          fontWeight: 600,
          borderRadius: "999px",
          border: "1px solid var(--col-accent)",
          background: "transparent",
          color: "var(--col-accent)",
          cursor: "pointer",
        }}
      >
        {t("plan.approve")}
      </button>
    </div>
  );
}
