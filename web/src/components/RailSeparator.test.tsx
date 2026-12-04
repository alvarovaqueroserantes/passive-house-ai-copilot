/**
 * The rail's divider.
 *
 * The assertions that earn their place are the ones about a control that
 * ANNOUNCES itself. The library this replaced ships `role="separator"` with
 * `aria-valuenow` and no accessible name — a WCAG 4.1.2 failure on a control
 * added for keyboard users — so "it has a name, and the name is translated" is
 * not decoration here, it is the reason this file exists.
 *
 * House style: `fireEvent` and plain vitest matchers, no jest-dom.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { I18nProvider } from "@/lib/i18n";
import {
  RailSeparator,
  clampRail,
  readStoredRailWidth,
  storeRailWidth,
  RAIL_MIN_PX,
  RAIL_MAX_PX,
} from "./RailSeparator";

beforeEach(() => {
  localStorage.clear();
  localStorage.setItem("platform-locale", "en");
});

// ── the clamp, before any DOM ────────────────────────────────────────────────

describe("clampRail — the bounds, and the shell they live in", () => {
  const ROOM = 1680;

  it("keeps a width that is already sensible", () => {
    expect(clampRail(500, ROOM)).toBe(500);
  });

  it("refuses to go below the floor a cell inspector needs", () => {
    expect(clampRail(10, ROOM)).toBe(RAIL_MIN_PX);
  });

  it("refuses to let the rail become the page", () => {
    expect(clampRail(9999, ROOM)).toBe(RAIL_MAX_PX);
  });

  it("leaves the answer lane at least as much room as the rail's own floor", () => {
    // On a narrow shell the ceiling is not 640 — it is whatever leaves the
    // answer 360. A 640px rail on a 900px shell would make the panel wider
    // than the answer it describes.
    expect(clampRail(9999, 900)).toBe(900 - RAIL_MIN_PX);
  });

  it("never returns something impossible when the shell is smaller than two floors", () => {
    // The floor wins over the derived ceiling: a width below `RAIL_MIN_PX`
    // is not a rail, it is a sliver.
    expect(clampRail(9999, 400)).toBe(RAIL_MIN_PX);
  });

  it("survives a stored value that is not a number", () => {
    expect(clampRail(Number.NaN, ROOM)).toBe(RAIL_MIN_PX);
  });
});

describe("the stored width", () => {
  it("is absent until the reader sets one, so the CSS clamp decides", () => {
    // `null`, not a default number: the fallback is a `clamp()` in the
    // stylesheet, and inventing a px value here would silently override it.
    expect(readStoredRailWidth()).toBeNull();
  });

  it("round-trips", () => {
    storeRailWidth(512);
    expect(readStoredRailWidth()).toBe(512);
  });

  it("treats a corrupted value as absent rather than as zero", () => {
    localStorage.setItem("platform-rail-w", "not-a-number");
    expect(readStoredRailWidth()).toBeNull();
  });
});

// ── the control ──────────────────────────────────────────────────────────────

function show(over: Partial<React.ComponentProps<typeof RailSeparator>> = {}) {
  const onResize = vi.fn();
  render(
    <I18nProvider>
      <RailSeparator
        widthPx={571}
        availablePx={1680}
        onResize={onResize}
        controlsId="platform-rail-panel"
        {...over}
      />
    </I18nProvider>,
  );
  return { onResize, sep: screen.getByRole("separator") };
}

describe("RailSeparator", () => {
  it("has a name — the whole reason it is hand-written", () => {
    const { sep } = show();
    expect(sep.getAttribute("aria-label")).toBe("Resize the side panel");
  });

  it("names the panel it sizes", () => {
    const { sep } = show();
    expect(sep.getAttribute("aria-controls")).toBe("platform-rail-panel");
  });

  it("reports its position as a share of the shell, not in pixels", () => {
    // A pixel value in `aria-valuenow` is meaningless to a reader who cannot
    // see the window. 571 of 1680 is 34%.
    const { sep } = show();
    expect(sep.getAttribute("aria-valuenow")).toBe("34");
    expect(sep.getAttribute("aria-valuetext")).toBe("Side panel takes 34% of the width");
  });

  it("is reachable by keyboard", () => {
    const { sep } = show();
    expect(sep.getAttribute("tabindex")).toBe("0");
  });

  it("widens the rail with ArrowLeft and narrows it with ArrowRight", () => {
    // Left grows it because the rail is on the right: the key moves the
    // DIVIDER, and moving the divider left gives the rail more room.
    const { onResize, sep } = show();
    fireEvent.keyDown(sep, { key: "ArrowLeft" });
    expect(onResize).toHaveBeenCalledWith(571 + 24);
    fireEvent.keyDown(sep, { key: "ArrowRight" });
    expect(onResize).toHaveBeenLastCalledWith(571 - 24);
  });

  it("takes Home and End to the two bounds", () => {
    const { onResize, sep } = show();
    fireEvent.keyDown(sep, { key: "Home" });
    expect(onResize).toHaveBeenLastCalledWith(RAIL_MAX_PX);
    fireEvent.keyDown(sep, { key: "End" });
    expect(onResize).toHaveBeenLastCalledWith(RAIL_MIN_PX);
  });

  it("clamps what the keyboard asks for, so a held key cannot walk it out of bounds", () => {
    const { onResize, sep } = show({ widthPx: RAIL_MAX_PX });
    fireEvent.keyDown(sep, { key: "ArrowLeft" });
    expect(onResize).toHaveBeenCalledWith(RAIL_MAX_PX);
  });

  it("leaves keys it does not own to the page", () => {
    // A separator that swallows Tab or Escape is a keyboard trap.
    const { onResize, sep } = show();
    fireEvent.keyDown(sep, { key: "Tab" });
    fireEvent.keyDown(sep, { key: "Escape" });
    expect(onResize).not.toHaveBeenCalled();
  });
});
