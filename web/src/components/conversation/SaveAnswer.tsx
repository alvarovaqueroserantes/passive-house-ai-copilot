/**
 * "Save this answer" — the first thing that leaves this product as a file.
 *
 * Nothing did, before this. `grep -rn "download" web/src` returned nothing, and
 * the one tool that claimed to (`export_answer`) has failed 100% of its calls
 * since the rebuild. A consultant asks for this in the first five minutes.
 *
 * The component is deliberately almost empty: the document is rendered by
 * `lib/export-answer.ts` from the exact `Turn` the screen holds, so the only
 * thing that can go wrong HERE is the click. That is the whole reason the
 * blob-and-anchor lives in the library and not in this file — a component with a
 * side effect in it is a component whose test has to mock a DOM API to assert
 * anything at all.
 *
 * It renders only on a FINISHED turn that has text. A half-streamed answer would
 * save a truncated document that looks complete, which is the shape of artefact
 * this platform must not produce.
 */
"use client";
import { useI18n } from "@/lib/i18n";
import { downloadAnswerHtml } from "@/lib/export-answer";
import type { Turn } from "./turn-model";

export function SaveAnswer({
  turn,
  conversationId,
  conversationTitle,
}: {
  turn: Turn;
  conversationId?: string;
  /** OPTIONAL, and it is not threaded from anywhere today.
   *
   *  `AssistantBubble` knows the conversation ID and not its title, and pulling
   *  the title down through `Conversation` for a filename is a change to three
   *  files for a cosmetic gain. The document identifies itself by TURN ID and
   *  timestamp, which is the provenance that matters; the title is the label. If
   *  a caller has one it is used, and until one does the fallback is honest
   *  rather than invented. */
  conversationTitle?: string;
}) {
  const { t, locale } = useI18n();
  if (turn.streaming || !turn.text) return null;

  return (
    <button
      type="button"
      onClick={() =>
        downloadAnswerHtml(turn, {
          conversationTitle: conversationTitle || t("export.docTitle"),
          conversationId: conversationId ?? "",
          // `serverTurnId`, NOT `turn.id`. `AssistantBubble` says so in as many
          // words 15 lines from here: `turn.id` is a client-side UUID the server
          // has never seen, regenerated on every page reload. The document's own
          // docstring argued it "identifies itself by TURN ID and timestamp,
          // which is the provenance that matters" — and then stamped a number
          // that resolves to nothing: not /ops/turns, not a log line, not a
          // support request.
          turnId: turn.serverTurnId || turn.id,
          turnIdIsServerSide: Boolean(turn.serverTurnId),
          // Stamped at the click, not at render: a turn that has been on screen
          // for an hour would otherwise carry the time it arrived, and the
          // header would state a measurement nobody made.
          exportedAt: new Date().toISOString(),
          locale,
          t,
        })
      }
      title={t("export.saveTitle")}
      style={{
        background: "none",
        border: "1px solid var(--col-border)",
        borderRadius: "999px",
        padding: "2px 10px",
        fontSize: "0.72rem",
        fontFamily: "inherit",
        color: "var(--col-text-secondary)",
        cursor: "pointer",
      }}
    >
      {t("export.save")}
    </button>
  );
}
