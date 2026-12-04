/**
 * The turn's own actions.
 *
 * The assertions that earn their place are the ABSENCES. An "Ask again" on a
 * turn whose question was never persisted would have to invent one; a "Deeper"
 * at the top of the ladder would send the level it is already on and look like
 * it did something. Both are worse than no button, and both are what this file
 * pins.
 *
 * House style: `fireEvent` and plain vitest matchers, no jest-dom.
 */
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import { I18nProvider } from "@/lib/i18n";
import { TurnActions, nextEffort, EFFORT_LADDER } from "./TurnActions";

beforeEach(() => {
  localStorage.setItem("platform-locale", "en");
});

function mount(over: Partial<React.ComponentProps<typeof TurnActions>> = {}) {
  const props = {
    text: "Heating demand is 80.99 kWh/(m²a).",
    question: "What is the specific heating demand?",
    currentEffort: "high" as const,
    onAskAgain: vi.fn(),
    ...over,
  };
  render(
    <I18nProvider>
      <TurnActions {...props} />
    </I18nProvider>,
  );
  return props;
}

describe("nextEffort — the ladder, before any DOM", () => {
  it("climbs one rung", () => {
    expect(nextEffort("off")).toBe("low");
    expect(nextEffort("low")).toBe("high");
    expect(nextEffort("high")).toBe("max");
  });

  it("has nothing above the top", () => {
    expect(nextEffort("max")).toBeUndefined();
  });

  it("treats an unrecognised level as the top rather than promoting it", () => {
    // Offering "deeper" and then sending the same level is a control that lies.
    expect(nextEffort("nonsense" as never)).toBeUndefined();
  });

  it("the ladder is the four levels the composer offers, in order", () => {
    expect(EFFORT_LADDER).toEqual(["off", "low", "high", "max"]);
  });
});

describe("TurnActions", () => {
  it("copies the answer text, and says so", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.assign(navigator, { clipboard: { writeText } });
    const p = mount();
    fireEvent.click(screen.getByRole("button", { name: "Copy this answer to the clipboard" }));
    expect(writeText).toHaveBeenCalledWith(p.text);
    // The confirmation replaces the label rather than appearing beside it.
    expect(await screen.findByText("Copied")).toBeTruthy();
  });

  it("survives a clipboard the browser refuses, without shouting", async () => {
    // Permission-gated, and absent over plain HTTP. The text is on screen and
    // selectable, so nothing is lost and an error banner would overstate it.
    Object.assign(navigator, {
      clipboard: { writeText: vi.fn().mockRejectedValue(new Error("denied")) },
    });
    mount();
    fireEvent.click(screen.getByRole("button", { name: "Copy this answer to the clipboard" }));
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByText("Copy")).toBeTruthy();
  });

  it("asks the same question again, unchanged", () => {
    const p = mount();
    fireEvent.click(screen.getByRole("button", { name: "Ask the same question again" }));
    expect(p.onAskAgain).toHaveBeenCalledWith(p.question);
  });

  it("asks again one rung up, and names the rung", () => {
    const p = mount({ currentEffort: "high" });
    fireEvent.click(
      screen.getByRole("button", { name: "Ask the same question again at reasoning level max" }),
    );
    expect(p.onAskAgain).toHaveBeenCalledWith(p.question, "max");
  });

  it("offers no Deeper at the top of the ladder", () => {
    mount({ currentEffort: "max" });
    expect(screen.queryByRole("button", { name: /reasoning level/ })).toBeNull();
    // The other actions survive; only the one with nothing to do is gone.
    expect(screen.getByRole("button", { name: "Ask the same question again" })).toBeTruthy();
  });

  it("offers neither re-ask when the question was never persisted", () => {
    // A turn replayed from storage carries no question. Inventing one is worse
    // than offering nothing.
    mount({ question: undefined });
    expect(screen.queryByRole("button", { name: "Ask the same question again" })).toBeNull();
    expect(screen.queryByRole("button", { name: /reasoning level/ })).toBeNull();
    expect(screen.getByRole("button", { name: /Copy this answer/ })).toBeTruthy();
  });

  it("renders whatever the caller threads in — Save stays in the same row", () => {
    render(
      <I18nProvider>
        <TurnActions text="x">
          <button>Save answer</button>
        </TurnActions>
      </I18nProvider>,
    );
    expect(screen.getByRole("button", { name: "Save answer" })).toBeTruthy();
  });
});
