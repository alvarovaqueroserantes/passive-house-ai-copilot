/**
 * RefHoverContext — cross-highlighting between inline citations and the
 * evidence table (P2: "brushing & linking" for the provenance signature).
 *
 * The same ref_id appears twice in an answer: as the inline citation chip in
 * the prose and as a row in the evidence table. Hovering (or focusing) either
 * side highlights the other, so the user can SEE which cell a number came from
 * without clicking. The provider lives in Conversation.tsx's AssistantBubble,
 * so the highlight is scoped to one answer and clears when the bubble unmounts.
 */
"use client";
import { createContext, useContext } from "react";

export interface RefHoverState {
  /** The ref_id currently hovered/focused, or null. */
  hoveredRef: string | null;
  setHoveredRef: (refId: string | null) => void;
}

export const RefHoverContext = createContext<RefHoverState>({
  hoveredRef: null,
  setHoveredRef: () => {},
});

export function useRefHover(): RefHoverState {
  return useContext(RefHoverContext);
}

/** True when this ref_id is the one being hovered/focused anywhere in the answer. */
export function isRefHovered(hoveredRef: string | null, refId: string): boolean {
  return hoveredRef === refId;
}
