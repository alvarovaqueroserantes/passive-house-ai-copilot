/**
 * Where focus goes when the rail closes (F5.2, WCAG 2.4.3).
 *
 * THE DEFECT. Closing the rail with its X removes the focused element from the
 * document, and the browser's answer to that is `document.body`. A keyboard
 * reader who opened a cell inspector, read it, and closed it landed nowhere —
 * and had to tab from the top of the page to get back to the conversation they
 * had been reading. Nothing crashed and nothing looked wrong; the panel simply
 * took the reader's place in the document with it.
 *
 * WHERE IT SHOULD GO, and this is the part the rail's own design decides: the
 * strip button. The rail PARKS its contents rather than destroying them
 * (`RailStrip`'s header), so the slot the reader came from is also the control
 * that brings the same artefact back. Anywhere else would be a guess.
 *
 * WHY THIS IS ITS OWN FILE. It is the interaction BETWEEN the panel and the
 * strip, and neither component owns it — `page.tsx` does. Testing it inside
 * `RailStrip.test.tsx` would mean asserting about a callback rather than about
 * `document.activeElement`, which is the only thing a reader actually
 * experiences.
 *
 * House style: `fireEvent` and plain vitest matchers, no jest-dom.
 */
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";

import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { I18nProvider } from "@/lib/i18n";
import { useRailFocus } from "@/lib/use-rail-focus";
import { RailStrip, type RailSlot } from "./RailStrip";

beforeEach(() => {
  localStorage.setItem("platform-locale", "en");
  // jsdom has no rAF scheduler worth waiting on; run the callback immediately so
  // the assertion sees the same end state a browser reaches one frame later.
  vi.stubGlobal("requestAnimationFrame", (cb: FrameRequestCallback) => {
    cb(0);
    return 0;
  });
});

/**
 * `page.tsx`'s rail, reduced to the two parts that matter.
 *
 * THE HOOK IS THE REAL ONE. An earlier version of this file reproduced the six
 * lines instead of importing them, and would have stayed green through any
 * change to the app — a harness that re-implements what it tests is a harness
 * that tests itself. The panel and the strip below are stand-ins because the
 * real ones bring the whole shell with them; the logic under test is not.
 */
function Harness() {
  const [railSlot, setRailSlot] = useState<RailSlot | null>(null);
  const { registerSlot: register, closeRail } = useRailFocus(railSlot, setRailSlot);

  return (
    <>
      {railSlot && (
        <div role="complementary" aria-label="Cell inspector: Heating!O21">
          <button type="button" onClick={closeRail} aria-label="Close">
            ×
          </button>
        </div>
      )}
      <RailStrip
        cellLabel="Heating!O21"
        toolLabel="kpi_breakdown"
        active={railSlot}
        onToggle={(slot) => setRailSlot((s) => (s === slot ? null : slot))}
        slotRef={register}
      />
    </>
  );
}

const CELL_SLOT = "Show the cell inspector: Heating!O21";
const TOOL_SLOT = "Show the tool result: kpi_breakdown";

describe("closing the rail returns focus to the slot it came from", () => {
  it("focuses the CELL slot after closing a cell panel", () => {
    render(<I18nProvider><Harness /></I18nProvider>);
    fireEvent.click(screen.getByLabelText(CELL_SLOT));
    act(() => {
      fireEvent.click(screen.getByLabelText("Close"));
    });
    expect(document.activeElement).toBe(screen.getByLabelText(CELL_SLOT));
  });

  it("focuses the TOOL slot after closing a tool panel", () => {
    // The slot, not "the first button in the strip". With one slot rendered
    // those are the same element, which is why both are tested.
    render(<I18nProvider><Harness /></I18nProvider>);
    fireEvent.click(screen.getByLabelText(TOOL_SLOT));
    act(() => {
      fireEvent.click(screen.getByLabelText("Close"));
    });
    expect(document.activeElement).toBe(screen.getByLabelText(TOOL_SLOT));
  });

  it("does not leave focus on the body", () => {
    // The defect stated as the reader experiences it: `document.body` is where
    // a removed focused element sends you, and from there Tab starts at the top
    // of the page.
    render(<I18nProvider><Harness /></I18nProvider>);
    fireEvent.click(screen.getByLabelText(CELL_SLOT));
    act(() => {
      fireEvent.click(screen.getByLabelText("Close"));
    });
    expect(document.activeElement).not.toBe(document.body);
  });

  it("the panel really is gone — the focus is not a consolation prize", () => {
    // ANTI-VACUITY. A close that did not close would also leave focus somewhere
    // sensible, and this test would pass while the feature did nothing.
    render(<I18nProvider><Harness /></I18nProvider>);
    fireEvent.click(screen.getByLabelText(CELL_SLOT));
    expect(screen.queryByRole("complementary")).toBeTruthy();
    act(() => {
      fireEvent.click(screen.getByLabelText("Close"));
    });
    expect(screen.queryByRole("complementary")).toBeNull();
  });
});

describe("opening from the strip keeps focus on the opener", () => {
  it("leaves focus where the reader put it", () => {
    // The other half of 2.4.3: a control that moves focus somewhere the reader
    // did not ask for is as disorienting as one that drops it. The strip button
    // stays focused and `aria-pressed` tells a screen reader what changed.
    render(<I18nProvider><Harness /></I18nProvider>);
    const opener = screen.getByLabelText(CELL_SLOT);
    opener.focus();
    fireEvent.click(opener);
    expect(document.activeElement).toBe(opener);
    expect(opener.getAttribute("aria-pressed")).toBe("true");
  });
});

describe("the app shell actually uses it", () => {
  it("wires the hook into the rail and the strip", () => {
    // A SOURCE SCAN, and the alternative was worse. The hook above is driven by
    // the real thing, but nothing asserted that `page.tsx` CALLS it: reverting
    // `onClose` to a bare `setRailSlot(null)` left every test in this file green
    // and the feature gone. Mounting the whole shell — router, uploader,
    // command palette — to check one focus call is not proportionate; reading
    // the four lines that wire it is.
    const page = readFileSync(
      path.join(path.dirname(fileURLToPath(import.meta.url)), "..", "app", "page.tsx"),
      "utf8",
    );
    expect(page).toContain("useRailFocus(railSlot, setRailSlot)");
    expect(page).toContain("onClose={closeRail}");
    expect(page).toContain("slotRef={registerRailSlot}");
    // And that the old path is gone rather than merely shadowed.
    expect(page).not.toContain("onClose={() => setRailSlot(null)}");
  });
});
