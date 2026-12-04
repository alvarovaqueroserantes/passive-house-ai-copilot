/**
 * "Download this workbook" — the customer's own file, with the change applied.
 *
 * This is the thing a Passive House consultant asks for in the first five
 * minutes, and until now the platform's answer was a number on a screen.
 *
 * WHAT MAKES IT WORTH OFFERING, AND THE SENTENCE THAT SAYS SO
 * ----------------------------------------------------------
 *
 * The file is THEIR file. Nearly all of the reference workbook's 551 zip parts
 * come across byte-for-byte — every chart, every drawing, every print layout —
 * because the deliverable is written surgically into the original bytes. The copy
 * the evaluator makes, which was the obvious thing to hand over, drops 321 of them.
 *
 * The exact count is CONDITIONAL — 551 minus calcChain, minus two, minus one
 * worksheet part per SHEET TOUCHED, so 547 for a one-sheet change and 546 for a
 * two-sheet one — which is why this comment does not name one and the caption
 * below reads `parts_copied`/`parts_total` off the response instead.
 *
 * So the button's caption is not decoration: it is the difference between a
 * workbook a consultant can put in front of a client and one they cannot. The
 * count comes back from the server, measured on THIS file, and is shown.
 *
 * It renders only when the recalculation was VERIFIED. A change measured against
 * a baseline the platform could not reproduce gets no KPI on screen, and a file is
 * a stronger claim than a number.
 *
 * The build is slow — the real lever write path runs, tens of seconds on a full
 * PHPP workbook — so there is a pending state and it says what is happening.
 */
"use client";
import { useState } from "react";
import { useI18n } from "@/lib/i18n";
import { apiUrl, buildWorkbookArtefact, type WorkbookArtefact } from "@/lib/api";

type State =
  | { phase: "idle" }
  | { phase: "building" }
  | { phase: "ready"; artefact: WorkbookArtefact }
  | { phase: "refused"; reason: string };

export function SaveWorkbook({
  fileId,
  changes,
  verified,
  skipTargets,
}: {
  fileId?: string;
  /** The change set this card measured, in the lever vocabulary. */
  changes?: Record<string, unknown>;
  /** `verification.status === "verified"`. */
  verified: boolean;
  /** `slot_diagnosis.breaking` — the slots this measurement left alone. */
  skipTargets?: string[];
}) {
  const { t } = useI18n();
  const [state, setState] = useState<State>({ phase: "idle" });

  if (!fileId || !verified || !changes || Object.keys(changes).length === 0) return null;

  async function build() {
    setState({ phase: "building" });
    try {
      const artefact = await buildWorkbookArtefact(
        fileId!, changes!, skipTargets ?? []);
      setState({ phase: "ready", artefact });
    } catch (e) {
      // A refusal names what is wrong and what to do instead — the builder has no
      // other kind of error — so it is shown rather than reduced to "failed".
      setState({ phase: "refused", reason: e instanceof Error ? e.message : String(e) });
    }
  }

  if (state.phase === "ready") {
    const a = state.artefact;
    return (
      <div className="my-2 mx-0 text-xs">
        <a
          // ABSOLUTE, against the API's origin. A relative href resolves
          // against the PAGE, and in dev the page is :3001 while the API is
          // :8011 — the download 404'd. Every other call in this client goes
          // through `apiUrl`; an `<a href>` has to as well.
          href={apiUrl(a.download_url)}
          download={a.filename}
          style={{
            display: "inline-block",
            padding: "3px 11px",
            borderRadius: "999px",
            border: "1px solid var(--col-accent)",
            color: "var(--col-accent)",
            textDecoration: "none",
            fontWeight: 600,
          }}
        >
          {t("workbook.download", { name: a.filename })}
        </a>
        <p className="mt-1.5 mx-0 mb-0 text-text-secondary leading-relaxed">
          {t("workbook.intact", {
            copied: String(a.parts_copied),
            total: String(a.parts_total),
          })}{" "}
          {t("workbook.recalcOnOpen")}
        </p>
      </div>
    );
  }

  if (state.phase === "refused") {
    return (
      <p
        className="my-2 mx-0 py-1.5 px-2 rounded-sm text-xs leading-snug text-(--status-warn) bg-(--status-warn-bg) border border-(--status-warn-border)"
      >
        {state.reason}
      </p>
    );
  }

  return (
    <div className="my-2 mx-0">
      <button
        type="button"
        onClick={build}
        disabled={state.phase === "building"}
        title={t("workbook.buildTitle")}
        style={{
          background: "none",
          border: "1px solid var(--col-border)",
          borderRadius: "999px",
          padding: "2px 10px",
          fontSize: "0.72rem",
          fontFamily: "inherit",
          color: "var(--col-text-secondary)",
          cursor: state.phase === "building" ? "wait" : "pointer",
        }}
      >
        {state.phase === "building" ? t("workbook.building") : t("workbook.build")}
      </button>
    </div>
  );
}
