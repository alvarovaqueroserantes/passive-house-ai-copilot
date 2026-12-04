/**
 * The user's own message, right-aligned.
 *
 * Moved verbatim out of components/Conversation.tsx (R3/W2); restyled in F3.
 *
 * It used to be a saturated `--col-accent` fill with inverse text, which is the
 * heaviest element on a surface whose whole point is the ANSWER — the question
 * outweighed the thing it asked for. Subtle blue keeps the identity and gives
 * the weight back to the answer, and `--accent-border` at a hairline is what
 * stops the lighter fill from dissolving into the page.
 *
 * `break-words` because a user can paste a 200-character named range with no
 * spaces in it, and a bubble that cannot wrap pushes the whole column sideways.
 */
"use client";
import { memo } from "react";

/** Memoised for the same reason as `AssistantBubble` — it takes one string
 *  prop, so the comparison is exact and every re-render it skips during a
 *  stream is one the reader was never going to see. */
export const UserBubble = memo(function UserBubble({ message }: { message: string }) {
  return (
    <div className="mb-6 flex justify-end">
      <div
        className={[
          "max-w-[85%] rounded-xl rounded-br-sm",
          "border border-accent-border bg-accent-subtle",
          "px-3.5 py-2.5 text-md text-foreground",
          "whitespace-pre-wrap break-words",
        ].join(" ")}
      >
        {message}
      </div>
    </div>
  );
});
