/**
 * The turn's evidence, in the order that numbers it — derived ONCE.
 *
 * WHY THIS FILE EXISTS
 * ====================
 *
 * `AssistantBubble` derives a 1-based index over the turn's deduped evidence, and
 * every inline citation chip and every row of the evidence table reads it. When
 * the reader saves an answer, the saved document has to carry THE SAME numbering:
 * a `[3]` in the file that is a different ref from the `[3]` on the screen is a
 * provenance failure, and provenance is the whole product.
 *
 * The obvious implementation — let the exporter re-derive it — is the failure.
 * The two derivations would start identical and drift, and nothing would notice,
 * because both would look right in isolation. So there is one function and two
 * callers.
 *
 * AND WHY IT CANNOT BE DONE ON THE SERVER
 * ---------------------------------------
 *
 * The tempting alternative is a `POST /conversations/{cid}/export` that renders
 * the document server-side. It cannot produce the same numbers. `main.py:2500`
 * persists `tool_calls`, `reasoning`, `tokens` and `ledger` — and never
 * `tool_result`. `Conversation.tsx` says so in as many words: *"`toolResults` is
 * deliberately left [] — main.py never persists tool_result."*
 *
 * So the first half of the input below (`turn.toolResults.flatMap(r =>
 * r.evidence)`) does not exist on the server at all. A server-side renderer would
 * build its index from the ledger alone and hand the reader a document whose
 * numbering disagreed with the screen it was saved from — silently, and only for
 * turns whose tool results carried refs the ledger later deduped differently.
 *
 * The dedupe is what makes the two halves safe to concatenate: a ref that appears
 * in both a tool result and the ledger is one row, and `Map` keeps the FIRST
 * insertion's position, so a ref cited during the turn keeps the number it had
 * while the answer was streaming.
 */
import type { EvidenceRef } from "@/lib/types";
import type { Turn } from "./turn-model";

export interface TurnEvidence {
  /** Deduped, in numbering order. The evidence table renders these rows. */
  refs: EvidenceRef[];
  /** `ref_id` → its 1-based number. The inline chips read this. */
  refIndex: Map<string, number>;
}

/** The one derivation. `AssistantBubble` and the exporter both call this. */
export function evidenceForTurn(turn: Turn): TurnEvidence {
  const all = [
    // Typed publications use the final, persisted ledger's order. Tool-result
    // history is not persisted, so including it would renumber the same claim
    // after reload. Legacy turns retain their historical presentation.
    ...(turn.publication == null ? turn.toolResults.flatMap((r) => r.evidence ?? []) : []),
    ...(turn.ledger ? Array.from(turn.ledger.values()) : []),
  ];
  const refs = Array.from(new Map(all.map((r) => [r.ref_id, r])).values());
  return { refs, refIndex: new Map(refs.map((r, i) => [r.ref_id, i + 1])) };
}
