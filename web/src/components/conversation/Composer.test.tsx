/**
 * The plan switch — the door the mode never had.
 *
 * Plan mode has been fully built on both sides since Wave 4 and reachable only by
 * typing `/plan`, which nothing on screen mentions: `grep -rn "/plan" web/src`
 * returned nothing. A mechanism nobody can reach is the shape of defect this
 * repository keeps finding, so the assertions below are about REACHABILITY —
 * whether a person, including one using a screen reader, can find the control and
 * tell what state it is in — and not about how it looks.
 *
 * The operator's decision, which these tests hold the shape to: the switch is the
 * entry point, the mode turns itself off when a plan is approved (it already did,
 * `brain.py`), and it is NEVER activated by text. That last one is why `planMode`
 * travels as a request field rather than as a literal `/plan` message the way the
 * "Continue" chip sends its sentence: a control whose behaviour depends on the
 * words it types is a control that behaves differently in another language, and
 * this platform's default locale is Spanish.
 */
import { beforeEach, describe, expect, it } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { I18nProvider } from "@/lib/i18n";
import { Composer } from "./Composer";

beforeEach(() => {
  localStorage.setItem("platform-locale", "en");
});

function mount(over: Partial<Parameters<typeof Composer>[0]> = {}) {
  const props = {
    input: "",
    setInput: () => {},
    streaming: false,
    reasoningEffort: "high" as const,
    setReasoningEffort: () => {},
    planMode: false as boolean | null,
    setPlanMode: () => {},
    planVisible: true,
    onSend: () => {},
    onStop: () => {},
    ...over,
  };
  return render(
    <I18nProvider>
      <Composer {...props} />
    </I18nProvider>,
  );
}

describe("a reader can find the switch and tell what it does", () => {
  it("is a switch, named by its own visible text", () => {
    // The visible text IS the accessible name. No `aria-label`: one would
    // OVERRIDE this text, and the long help string as a label would break exactly
    // this lookup — which is the one that proves the control is reachable.
    mount();
    const sw = screen.getByRole("switch", { name: "Show me the change first" });
    expect(sw.getAttribute("aria-checked")).toBe("false");
  });

  it("reports its state to a screen reader, not only in colour", () => {
    mount({ planMode: true });
    expect(
      screen.getByRole("switch", { name: "Show me the change first" }).getAttribute("aria-checked"),
    ).toBe("true");
  });

  it("says what it will do, in the reader's own terms", () => {
    // "measured", not "made" or "written": all three gated tools write to a COPY,
    // and a reader told their file was about to be modified would be told
    // something false.
    mount();
    const sw = screen.getByRole("switch", { name: "Show me the change first" });
    expect(sw.getAttribute("title")).toContain("measured on a copy");
    expect(sw.getAttribute("aria-describedby")).toBe("platform-plan-help");
  });
});

describe("the states that are not on or off", () => {
  it("is DISABLED until the thread's stored value has come back", () => {
    // `null` is one word and it closes an unsafe race: a turn sent before the
    // replay fetch resolves lands in the same thread, and `initialQuestion`
    // auto-sends from an effect — so a switch that rendered `false` here would
    // let a thread's plan mode be turned off with nobody touching anything.
    mount({ planMode: null });
    expect(
      (screen.getByRole("switch", { name: "Show me the change first" }) as HTMLButtonElement)
        .disabled,
    ).toBe(true);
  });

  it("is absent on a thread that cannot write to a workbook", () => {
    mount({ planVisible: false });
    expect(screen.queryByRole("switch", { name: "Show me the change first" })).toBeNull();
    expect(screen.getByRole("switch", { name: "Web search" })).toBeTruthy();
  });

  it("is disabled mid-answer, because the level is read when the turn is sent", () => {
    mount({ streaming: true });
    expect(
      (screen.getByRole("switch", { name: "Show me the change first" }) as HTMLButtonElement)
        .disabled,
    ).toBe(true);
  });
});

describe("flipping it", () => {
  it("hands the negation up, and never mutates anything itself", () => {
    const seen: boolean[] = [];
    mount({ planMode: false, setPlanMode: (v) => seen.push(v) });
    fireEvent.click(screen.getByRole("switch", { name: "Show me the change first" }));
    expect(seen).toEqual([true]);
  });

  it("turns off again from on", () => {
    const seen: boolean[] = [];
    mount({ planMode: true, setPlanMode: (v) => seen.push(v) });
    fireEvent.click(screen.getByRole("switch", { name: "Show me the change first" }));
    expect(seen).toEqual([false]);
  });

  it("replaces the standing hint with what the mode actually promises", () => {
    mount({ planMode: true });
    expect(
      screen.getByText(
        "On for this conversation — nothing will be measured until you approve it.",
      ),
    ).toBeTruthy();
  });
});

describe("the control beside it, found while adding this one", () => {
  it("keeps Web search independent from plan mode", () => {
    const webModes: string[] = [];
    mount({ setWebMode: (value) => webModes.push(value) });
    fireEvent.click(screen.getByRole("switch", { name: "Web search" }));
    expect(webModes).toEqual(["search"]);
    expect(screen.getByRole("switch", { name: "Show me the change first" })
      .getAttribute("aria-checked")).toBe("false");
  });

  it("labels the reasoning selector in the reader's language", () => {
    // Both its `title` and `aria-label` were hardcoded English while the textarea
    // next to them used `t("conv.inputAria")`, so a screen-reader user on the
    // Spanish default heard one control in each language.
    mount();
    expect(screen.getByLabelText("Reasoning effort")).toBeTruthy();
  });

  it("and in Spanish, which is the platform default", () => {
    localStorage.setItem("platform-locale", "es");
    mount();
    expect(screen.getByLabelText("Esfuerzo de razonamiento")).toBeTruthy();
    expect(screen.getByRole("switch", { name: "Muéstrame el cambio primero" })).toBeTruthy();
  });
});
