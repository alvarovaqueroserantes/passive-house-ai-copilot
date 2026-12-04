/**
 * Where focus goes when the rail closes (F5.2, WCAG 2.4.3).
 *
 * THE DEFECT. Closing the rail with its X removes the focused element from the
 * document, and the browser's answer to that is `document.body`. A keyboard
 * reader who opened a cell inspector, read it and closed it landed nowhere —
 * and had to tab from the top of the page to get back to the conversation they
 * had been reading. Nothing crashed and nothing looked wrong; the panel took
 * the reader's place in the document with it.
 *
 * WHERE IT SHOULD GO, and the rail's own design decides this rather than
 * taste: the strip button. The rail PARKS its contents instead of destroying
 * them (`RailStrip`'s header), so the slot the reader came from is also the
 * control that brings the same artefact back. Anywhere else would be a guess.
 *
 * WHY IT IS A HOOK AND NOT SIX LINES IN `page.tsx`. `page.tsx` is the whole app
 * shell; a test that mounted it to assert one `document.activeElement` would be
 * mounting the router, the uploader and the command palette to check a focus
 * call. Extracted, the test drives the REAL code — which a harness reproducing
 * the same six lines would not.
 */
"use client";
import { useCallback, useRef } from "react";
import type { RailSlot } from "@/components/RailStrip";

export interface RailFocus {
  /** Pass to `RailStrip`'s `slotRef`. */
  registerSlot: (slot: RailSlot, el: HTMLButtonElement | null) => void;
  /** Close the rail and return focus to the slot it was showing. */
  closeRail: () => void;
}

export function useRailFocus(
  activeSlot: RailSlot | null,
  setSlot: (slot: RailSlot | null) => void,
): RailFocus {
  /**
   * A ref MAP filled by callback refs, not a `RefObject` per slot.
   *
   * A slot with nothing parked in it is not rendered at all — `RailStrip`
   * returns `null` for it — so a ref held across that gap would point at a node
   * that has left the document, and focusing it is silently the same bug in a
   * different place.
   */
  const slots = useRef<Partial<Record<RailSlot, HTMLButtonElement | null>>>({});

  const registerSlot = useCallback(
    (slot: RailSlot, el: HTMLButtonElement | null) => {
      slots.current[slot] = el;
    },
    [],
  );

  const closeRail = useCallback(() => {
    // Read BEFORE the state change: `activeSlot` in this closure is the slot
    // that was open, which is the one to return to. Its button survives the
    // close because the STRIP keeps it while the panel goes.
    const returnTo = activeSlot ? slots.current[activeSlot] : null;
    setSlot(null);
    // Deferred one frame so the focus lands after React has committed the
    // removal, rather than on a node React is in the middle of unmounting.
    if (returnTo) requestAnimationFrame(() => returnTo.focus());
  }, [activeSlot, setSlot]);

  return { registerSlot, closeRail };
}
