/**
 * The turn in flight, seen from the shell.
 *
 * The assertions that earn their place:
 *
 *   1. **Its name is not the composer's.** `tests/smoke.spec.ts` drives the
 *      composer's Stop with `getByRole("button", { name: "Stop streaming" })`
 *      — a strict locator that FAILS on two matches rather than picking one. A
 *      second control sharing that name would take the smoke suite red at a
 *      distance, in a file nobody was editing.
 *   2. **It stops the same stream.** The chip holds no controller of its own;
 *      it calls the one the composer's button calls.
 *   3. **It says what the AGENT said.** The stage comes from the same `status`
 *      event the phase strip renders. Where none has arrived yet it says
 *      "Working" rather than picking a phase the agent has not claimed.
 *
 * House style: `fireEvent` and plain vitest matchers, no jest-dom.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { I18nProvider } from "@/lib/i18n";
import { LiveTurnChip } from "./LiveTurn";

beforeEach(() => {
  localStorage.setItem("platform-locale", "en");
});

function show(over: Partial<React.ComponentProps<typeof LiveTurnChip>> = {}) {
  const stop = vi.fn();
  const props = { live: { stage: "working" as const, stop }, ...over };
  render(
    <I18nProvider>
      <LiveTurnChip {...props} />
    </I18nProvider>,
  );
  return { stop, ...props };
}

const STOP = "Stop the answer in progress";

describe("LiveTurnChip", () => {
  it("does NOT take the composer's accessible name", () => {
    // The smoke suite's locator is strict; two "Stop streaming" buttons is a
    // failure in a test file nobody touched.
    show();
    expect(screen.queryByRole("button", { name: "Stop streaming" })).toBeNull();
    expect(screen.getByRole("button", { name: STOP })).toBeTruthy();
  });

  it("aborts the same stream the composer's button aborts", () => {
    const { stop } = show();
    fireEvent.click(screen.getByRole("button", { name: STOP }));
    expect(stop).toHaveBeenCalledTimes(1);
  });

  it("names the stage the agent reported", () => {
    show({ live: { stage: "reading", stop: vi.fn() } });
    expect(screen.getByText("Reading")).toBeTruthy();
  });

  it("claims no stage before the agent has reported one", () => {
    // A turn's first frames arrive before any `status` event. Showing
    // "Reading" there would be the client inventing a phase.
    show({ live: { stop: vi.fn() } });
    expect(screen.getByText("Working")).toBeTruthy();
    expect(screen.queryByText("Reading")).toBeNull();
  });

  it("announces itself politely, with the stage and the wait", () => {
    vi.useFakeTimers();
    try {
      show({ live: { stage: "answering", stop: vi.fn() } });
      const region = screen.getByRole("status");
      expect(region.getAttribute("aria-live")).toBe("polite");
      // A reader who cannot see the spinner is told a turn is running…
      expect(region.getAttribute("aria-label")).toContain("Answering");
      expect(region.getAttribute("aria-label")).toContain("0 seconds");
      // …and the count is real, not decorative.
      act(() => {
        vi.advanceTimersByTime(3000);
      });
      expect(region.getAttribute("aria-label")).toContain("3 seconds");
    } finally {
      vi.useRealTimers();
    }
  });

  it("offers a way back to the turn from another surface", () => {
    const onGoToTurn = vi.fn();
    show({ onGoToTurn });
    fireEvent.click(screen.getByRole("button", { name: "Go to the answer in progress" }));
    expect(onGoToTurn).toHaveBeenCalled();
  });

  it("offers no way back when the reader is already there", () => {
    // A button that navigates to where you already are is a control that does
    // nothing. The chip still reports, and can still stop.
    show({ onGoToTurn: undefined });
    expect(screen.queryByRole("button", { name: "Go to the answer in progress" })).toBeNull();
    expect(screen.getByRole("button", { name: STOP })).toBeTruthy();
  });
});
