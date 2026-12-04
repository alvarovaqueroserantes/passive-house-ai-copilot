/**
 * Follow a streaming answer, but only while the reader is watching it.
 *
 * TWO DEFECTS, AND THEY PULL IN OPPOSITE DIRECTIONS.
 *
 * The thread had exactly one scroll call: a `setTimeout(…, 100)` firing
 * `scrollIntoView` in the turn's `finally`. So —
 *
 *   1. WHILE THE ANSWER STREAMS, NOTHING FOLLOWS IT. A long answer, its tool
 *      cards and its evidence table grow below the fold and the reader has to
 *      chase them by hand for the whole turn.
 *   2. WHEN THE TURN ENDS, THE THREAD JUMPS — unconditionally. A reader who
 *      scrolled up to re-read an earlier answer while this one ran is yanked
 *      to the bottom at the moment it finishes.
 *
 * One rule fixes both: FOLLOW ONLY FROM THE LIVE EDGE. If the reader is at the
 * bottom, stay at the bottom as content arrives. The moment they scroll away
 * they have said they are reading something else, and nothing may move them
 * again until they ask.
 *
 * `atEdge` is what the caller renders a "jump to latest" control from — the
 * asking. Without it, scrolling up during a long turn is a one-way door.
 *
 * WHY A THRESHOLD AND NOT AN EQUALITY: `scrollTop + clientHeight` never lands
 * exactly on `scrollHeight`. Sub-pixel layout, a fractional device pixel ratio
 * and the last line's leading all leave a remainder, so an equality test reads
 * "not at the bottom" for a reader who is looking straight at it.
 */
"use client";
import { useCallback, useEffect, useRef, useState } from "react";

/** How close to the bottom still counts as being there, in CSS pixels. */
const EDGE_SLACK_PX = 64;

export function isAtLiveEdge(el: {
  scrollTop: number;
  clientHeight: number;
  scrollHeight: number;
}): boolean {
  return el.scrollHeight - el.scrollTop - el.clientHeight <= EDGE_SLACK_PX;
}

export interface LiveEdge {
  /** Attach to the scrolling element. */
  ref: React.RefObject<HTMLDivElement | null>;
  /** Is the reader at the bottom? Drives the "jump to latest" control. */
  atEdge: boolean;
  /** Go to the bottom, and resume following. */
  jumpToEdge: () => void;
}

/**
 * @param deps Anything whose change means content arrived — the turn list, the
 *   streaming flag. The hook does not inspect them; it re-checks on each.
 */
export function useLiveEdge(deps: unknown[]): LiveEdge {
  const ref = useRef<HTMLDivElement | null>(null);
  const [atEdge, setAtEdge] = useState(true);
  // Read by the content effect without making it depend on the state, so a
  // scroll does not re-run it and a re-render does not read a stale value.
  const atEdgeRef = useRef(true);

  const scroll = useCallback((behavior: ScrollBehavior) => {
    const el = ref.current;
    if (!el) return;
    el.scrollTo({ top: el.scrollHeight, behavior });
  }, []);

  const jumpToEdge = useCallback(() => {
    atEdgeRef.current = true;
    setAtEdge(true);
    scroll("smooth");
  }, [scroll]);

  // Watch where the reader is.
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const onScroll = () => {
      const now = isAtLiveEdge(el);
      atEdgeRef.current = now;
      setAtEdge((was) => (was === now ? was : now));
    };
    onScroll();
    el.addEventListener("scroll", onScroll, { passive: true });
    return () => el.removeEventListener("scroll", onScroll);
  }, []);

  // Follow new content — and ONLY from the edge.
  useEffect(() => {
    if (!atEdgeRef.current) return;
    // `auto`, not `smooth`: a smooth scroll re-triggered every few frames by a
    // token stream never arrives, and the thread visibly lags the text.
    scroll("auto");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);

  return { ref, atEdge, jumpToEdge };
}
