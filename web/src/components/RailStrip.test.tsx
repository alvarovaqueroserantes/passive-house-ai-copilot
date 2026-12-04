/**
 * The rail's permanent edge.
 *
 * The assertions that earn their place are about what the strip says when it
 * can do NOTHING. A disabled button that names what the lane will hold is the
 * half of this feature that answers "it should not just be a hover thing" — and
 * it is also the half a later refactor is most likely to delete as dead chrome.
 *
 * House style: `fireEvent` and plain vitest matchers, no jest-dom.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { I18nProvider } from "@/lib/i18n";
import { RailStrip } from "./RailStrip";

beforeEach(() => {
  localStorage.setItem("platform-locale", "en");
});

function show(over: Partial<React.ComponentProps<typeof RailStrip>> = {}) {
  const onToggle = vi.fn();
  render(
    <I18nProvider>
      <RailStrip active={null} onToggle={onToggle} {...over} />
    </I18nProvider>,
  );
  return { onToggle };
}

describe("RailStrip", () => {
  it("is a toolbar, not navigation — these change a region, they do not go anywhere", () => {
    show();
    const bar = screen.getByRole("toolbar", { name: "Side panel" });
    expect(bar.getAttribute("aria-orientation")).toBe("vertical");
  });

  it("renders NO buttons until it holds something", () => {
    // The correction. The first version rendered both slots disabled-but-named,
    // arguing that said "this lane exists". The owner read it as broken —
    // "why is there a bar on the right with icons that cannot be clicked?" —
    // and a control whose only state a new reader ever sees is "cannot be
    // pressed" teaches them the interface is broken.
    show();
    expect(screen.queryAllByRole("button")).toEqual([]);
  });

  it("shows only the slot that holds something", () => {
    show({ cellLabel: "Heating!Q78" });
    expect(screen.getAllByRole("button").length).toBe(1);
    expect(
      screen.getByRole("button", { name: "Show the cell inspector: Heating!Q78" }),
    ).toBeTruthy();
  });

  it("names what it is holding, so the button is not a mystery icon", () => {
    show({ cellLabel: "Heating!Q78" });
    expect(
      screen.getByRole("button", { name: "Show the cell inspector: Heating!Q78" }),
    ).toBeTruthy();
  });

  it("opens a parked slot", () => {
    const { onToggle } = show({ toolLabel: "Break down heating" });
    fireEvent.click(
      screen.getByRole("button", { name: "Show the tool result: Break down heating" }),
    );
    expect(onToggle).toHaveBeenCalledWith("tool");
  });

  it("reports which slot is showing to assistive tech, not only in colour", () => {
    // WCAG 1.4.1. The active slot also carries a border, and `aria-pressed`
    // carries the same fact for anyone who cannot see either.
    show({ cellLabel: "A1", toolLabel: "T", active: "cell" });
    expect(
      screen.getByRole("button", { name: /cell inspector/ }).getAttribute("aria-pressed"),
    ).toBe("true");
    expect(
      screen.getByRole("button", { name: /tool result/ }).getAttribute("aria-pressed"),
    ).toBe("false");
  });

  it("sends the same slot again so the caller can collapse it", () => {
    // Clicking the open slot closes the rail. The strip does not decide that —
    // it reports the click and the shell owns the state.
    const { onToggle } = show({ cellLabel: "A1", active: "cell" });
    fireEvent.click(screen.getByRole("button", { name: /cell inspector/ }));
    expect(onToggle).toHaveBeenCalledWith("cell");
  });
});
