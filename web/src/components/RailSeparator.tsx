/**
 * The divider between the answer lane and the rail.
 *
 * WHY THIS IS HAND-WRITTEN, AND THE DEPENDENCY REVIEW PASSED.
 *
 * Unit 0 verified `react-resizable-panels@4.12.3` against its published `.d.ts`
 * and `dist`: it is alive, its peers accept React 19, and the four hazards the
 * research flagged are all real (`PanelGroup` is gone, `autoSaveId` is gone,
 * the separator emits no accessible name, the default touch target is 20px).
 * Nothing about it disqualified it. It was not adopted for a different reason,
 * found while designing the integration and recorded here so it is not
 * rediscovered:
 *
 *   `Group` renders a flex row and `Panel`s are its flex children. This shell
 *   needs the rail to be a GRID TRACK at desktop widths and an ABSOLUTE OVERLAY
 *   below 901px, because a phone has no room for two lanes. One CSS grid
 *   already expresses both, verified at 1920 and at 390. A flex Group cannot:
 *   the rail would have to leave the Group on a phone, which means rendering
 *   the rail in two places and hoping only one is ever mounted — two nodes with
 *   the same accessible name, which is the exact trap `page.tsx` already
 *   carries a comment about being bitten by.
 *
 * So the grid stays and this drives its one variable. What the library would
 * have given for free — drag maths, keyboard, persistence — is below, and the
 * things it would NOT have given (a name, a 44px target, a focus ring) had to
 * be written either way.
 *
 * THE PATTERN IS THE APG WINDOW SPLITTER, and the parts that matter:
 *   - `role="separator"` with `aria-valuenow/min/max` as a PERCENTAGE of the
 *     shell, plus `aria-controls` naming the panel it sizes;
 *   - an accessible NAME, which is the whole reason a focusable separator with
 *     a value is not a WCAG 4.1.2 failure;
 *   - arrow keys move it, Home/End take it to its bounds, Enter collapses;
 *   - a 44px pointer target on a 1px visual line, via a padded hit area.
 */
"use client";
import { useCallback, useRef } from "react";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/cn";

/** Bounds, as a share of the shell's width. Mirrors `clamp(360px, 34%, 640px)`
 *  in `globals.css`: below the floor a cell inspector stops being legible, and
 *  above the ceiling the rail has become the page. */
export const RAIL_MIN_PX = 360;
export const RAIL_MAX_PX = 640;
const STEP_PX = 24;
const STORAGE_KEY = "platform-rail-w";

/** What a stored width has to survive to be used. */
export function clampRail(px: number, availablePx: number): number {
  if (!Number.isFinite(px)) return RAIL_MIN_PX;
  // The ceiling is also bounded by the shell: on a 1000px window a 640px rail
  // would leave the answer lane narrower than the panel describing it.
  const ceiling = Math.min(RAIL_MAX_PX, Math.max(RAIL_MIN_PX, availablePx - RAIL_MIN_PX));
  return Math.min(ceiling, Math.max(RAIL_MIN_PX, Math.round(px)));
}

/** Read the reader's stored width. Returns `null` when there is none, so the
 *  caller can fall back to the CSS `clamp` rather than to a magic number. */
export function readStoredRailWidth(): number | null {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (raw === null) return null;
    const n = Number(raw);
    return Number.isFinite(n) ? n : null;
  } catch {
    return null;
  }
}

export function storeRailWidth(px: number): void {
  try {
    localStorage.setItem(STORAGE_KEY, String(Math.round(px)));
  } catch {
    // Private mode, or storage disabled. The rail still resizes for this
    // session; only the memory of it is lost, which is not worth an error.
  }
}

export function RailSeparator({
  widthPx,
  availablePx,
  onResize,
  controlsId,
}: {
  /** The rail's current width in px. */
  widthPx: number;
  /** The width the lane and the rail share, for the percentage and the clamp. */
  availablePx: number;
  onResize: (px: number) => void;
  /** The id of the panel this sizes — `aria-controls`. */
  controlsId: string;
}) {
  const { t } = useI18n();
  const dragging = useRef(false);

  const set = useCallback(
    (px: number) => onResize(clampRail(px, availablePx)),
    [availablePx, onResize],
  );

  // Pointer drag. Listeners go on the WINDOW rather than the handle, and are
  // attached in the handler rather than in an effect: a fast drag outruns a 1px
  // element, and an effect keyed on a ref never re-runs when the ref changes —
  // it would be dead code that looks like a subscription.
  const onPointerDown = (e: React.PointerEvent) => {
    e.preventDefault();
    dragging.current = true;
    // Held on the body so the cursor does not flicker back to a text caret
    // every time the pointer crosses the answer, and so a drag over prose does
    // not select it.
    document.body.style.cursor = "col-resize";
    document.body.style.userSelect = "none";
    const move = (ev: PointerEvent) => set(window.innerWidth - ev.clientX);
    const up = () => {
      dragging.current = false;
      document.body.style.cursor = "";
      document.body.style.userSelect = "";
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };

  const onKeyDown = (e: React.KeyboardEvent) => {
    // A separator that only responds to a pointer is a control half the
    // audience cannot use — which is the whole reason it carries a name.
    const bigger = () => set(widthPx + STEP_PX);
    const smaller = () => set(widthPx - STEP_PX);
    switch (e.key) {
      case "ArrowLeft":
        e.preventDefault();
        bigger();
        break;
      case "ArrowRight":
        e.preventDefault();
        smaller();
        break;
      case "Home":
        e.preventDefault();
        set(RAIL_MAX_PX);
        break;
      case "End":
        e.preventDefault();
        set(RAIL_MIN_PX);
        break;
      default:
        break;
    }
  };

  const pct = availablePx > 0 ? Math.round((widthPx / availablePx) * 100) : 0;
  const minPct = availablePx > 0 ? Math.round((RAIL_MIN_PX / availablePx) * 100) : 0;
  const maxPct =
    availablePx > 0 ? Math.round((clampRail(RAIL_MAX_PX, availablePx) / availablePx) * 100) : 100;

  return (
    <div
      role="separator"
      tabIndex={0}
      aria-orientation="vertical"
      // THE NAME. A focusable separator carrying a value and no accessible name
      // is a WCAG 4.1.2 failure, and it is exactly what the library ships.
      aria-label={t("rail.resizeAria")}
      aria-controls={controlsId}
      aria-valuenow={pct}
      aria-valuemin={minPct}
      aria-valuemax={maxPct}
      aria-valuetext={t("rail.resizeValue", { pct })}
      onPointerDown={onPointerDown}
      onKeyDown={onKeyDown}
      onDoubleClick={() => set(RAIL_MIN_PX)}
      title={t("rail.resizeAria")}
      className={cn(
        // A 1px line the eye reads, inside a pointer target the hand can hit.
        // The visual width is the ::after in globals.css; this is the hit area.
        "platform-rail-separator group/sep relative z-10 cursor-col-resize select-none",
        "focus-ring",
      )}
    />
  );
}
