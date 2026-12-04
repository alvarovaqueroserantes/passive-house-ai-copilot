/**
 * `IntegrityChips` (U10) — the fold from `done.usage` to chips, and the two
 * silences that make the chips worth reading.
 *
 * The load-bearing assertion in this file is the one that checks NOTHING is
 * rendered. "A zero must not render as a chip" is the unit's actual requirement:
 * a permanent "0 mismatches" badge is decoration, and decoration standing where
 * a warning appears teaches the reader to stop looking there. A test suite that
 * only proves the chip appears would pass just as happily against a component
 * that always shows all four.
 *
 * The coercion tests are the second half. `usage` is `Record<string, unknown>`
 * because `events.done`'s own contract says new keys may be added — so every
 * value arrives unvalidated out of `JSON.parse`, and `Number(true) === 1` is one
 * `??`-shaped mistake away from a chip reading "1 unresolved citation" that no
 * counter ever produced.
 */
import { beforeEach, describe, expect, it } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { I18nProvider } from "@/lib/i18n";
import {
  INTEGRITY_COUNTERS,
  IntegrityChips,
  integrityFlags,
  mismatchDetails,
} from "./IntegrityChips";

beforeEach(() => {
  // These assertions read English out of the dictionary; the app's default is es.
  localStorage.setItem("platform-locale", "en");
});

function mount(usage?: Record<string, unknown>) {
  return render(
    <I18nProvider>
      <IntegrityChips usage={usage} />
    </I18nProvider>,
  );
}

describe("integrityFlags — what the server actually stated", () => {
  it("returns nothing for an absent usage dict", () => {
    expect(integrityFlags(undefined)).toEqual([]);
  });

  it("returns nothing for an empty usage dict", () => {
    // `messages.usage_json` is NULL for every pre-Wave-0 row and reads back as
    // `{}`. Nothing to show, and Conversation.tsx maps this to `undefined`
    // upstream so the panel does not call it "clean" either.
    expect(integrityFlags({})).toEqual([]);
  });

  it("returns nothing when every counter is zero", () => {
    expect(
      integrityFlags({
        citation_value_mismatches: 0,
        unresolved_citations: 0,
        tool_failures: 0,
        refused_calls: 0,
      }),
    ).toEqual([]);
  });

  it("returns only the counters above zero, with their counts", () => {
    const flags = integrityFlags({
      citation_value_mismatches: 2,
      unresolved_citations: 0,
      tool_failures: 1,
      refused_calls: 0,
    });
    expect(flags.map((f) => [f.usageKey, f.n])).toEqual([
      ["citation_value_mismatches", 2],
      ["tool_failures", 1],
    ]);
  });

  it("keeps the declared order regardless of key order in the dict", () => {
    // A chip row whose members move between turns is one a reader has to
    // re-read every time. The order is INTEGRITY_COUNTERS', not the object's.
    const flags = integrityFlags({
      refused_calls: 1,
      tool_failures: 1,
      unresolved_citations: 1,
      citation_value_mismatches: 1,
    });
    expect(flags.map((f) => f.usageKey)).toEqual(
      INTEGRITY_COUNTERS.map((c) => c.usageKey),
    );
  });

  it("separates the two severities: the answer's own evidence vs. the loop coping", () => {
    const byKey = Object.fromEntries(
      INTEGRITY_COUNTERS.map((c) => [c.usageKey, c.severity]),
    );
    expect(byKey).toEqual({
      citation_value_mismatches: "answer",
      unresolved_citations: "answer",
      tool_failures: "operational",
      refused_calls: "operational",
    });
  });

  it.each([
    ["a numeric string", "3"],
    ["a boolean", true],
    ["null", null],
    ["a list", [1, 2, 3]],
    ["NaN", Number.NaN],
    ["Infinity", Number.POSITIVE_INFINITY],
    ["a negative", -1],
  ])("ignores %s rather than coercing it into a count", (_label, value) => {
    // Every one of these becomes a plausible number under some coercion —
    // `Number("3")` is 3, `Number(true)` is 1, `[1,2,3].length` is 3 — and each
    // would put a count on screen that no counter produced. A display must show
    // what arrived or nothing; it must not repair its input.
    expect(integrityFlags({ tool_failures: value })).toEqual([]);
  });

  it("does not invent counters the dict never carried", () => {
    expect(integrityFlags({ rounds_used: 8, tool_calls: 19 })).toEqual([]);
  });
});

describe("IntegrityChips — the silence, and the chip", () => {
  it("renders NOTHING at all for a clean turn", () => {
    const { container } = mount({
      citation_value_mismatches: 0,
      unresolved_citations: 0,
      tool_failures: 0,
      refused_calls: 0,
    });
    expect(container.firstChild).toBeNull();
  });

  it("renders nothing when the turn said nothing about itself", () => {
    expect(mount(undefined).container.firstChild).toBeNull();
  });

  it("shows the count beside the label, not folded into it", () => {
    mount({ citation_value_mismatches: 2 });
    const chip = screen.getByRole("listitem");
    expect(chip.textContent).toContain("2");
    expect(chip.textContent).toContain("Citation value mismatches");
  });

  it("carries the count for assistive tech on the chip's accessible name", () => {
    // U8's own note: the labels are bare noun phrases so the number can sit
    // beside them rather than encoding two languages' plural agreement inside
    // one string, and `integrity.chipAria` restates it for a reader who gets no
    // visual grouping.
    mount({ unresolved_citations: 3 });
    expect(
      screen.getByLabelText("Unresolved citations: 3"),
    ).toBeTruthy();
  });

  it("explains each counter in its title, taken from the dictionary", () => {
    mount({ refused_calls: 1 });
    const chip = screen.getByRole("listitem");
    expect(chip.getAttribute("title")).toBe(
      "Calls the platform declined instead of running — a bad or unseen argument, a dead end, or arguments it could not read.",
    );
  });

  it("colours an answer-integrity flag and an operational one differently", () => {
    mount({ citation_value_mismatches: 1, tool_failures: 1 });
    const [answerChip, operationalChip] = screen.getAllByRole("listitem");
    expect(answerChip.style.color).toBe("var(--col-fail)");
    expect(operationalChip.style.color).toBe("var(--col-warn)");
  });

  it("renders one chip per flagged counter and no more", () => {
    mount({
      citation_value_mismatches: 1,
      unresolved_citations: 2,
      tool_failures: 0,
      refused_calls: 4,
    });
    expect(screen.getAllByRole("listitem")).toHaveLength(3);
  });

  it("translates — the label is Spanish under the es dictionary", () => {
    localStorage.setItem("platform-locale", "es");
    mount({ tool_failures: 2 });
    expect(screen.getByLabelText("Fallos de herramienta: 2")).toBeTruthy();
  });
});

// ── which figures, not how many (F5.9) ───────────────────────────────────────
//
// `brain.py` has published these since the counter existed: `_value_mismatches`
// returns one `{figure, ref, value, label}` per mismatch and
// `usage["citation_value_mismatch_details"]` carries the first 8. Its own
// comment says why — "The count is the metric; the pairs are what makes it
// auditable. Test 7 left 6 mismatches across four turns and no way to see which
// sentences they were." The client read the count and dropped the pairs, so a
// reader was told the answer contradicted its evidence and given nowhere to look.

const DETAIL = { figure: 50, ref: "a1234567890", value: 0.6, label: "n50 Heating!O21" };

describe("mismatchDetails — nothing is repaired on the way in", () => {
  it("returns the well-formed rows", () => {
    expect(mismatchDetails({ citation_value_mismatch_details: [DETAIL] },
                           "citation_value_mismatches")).toEqual([DETAIL]);
  });

  it("drops an entry missing a number rather than coercing it", () => {
    // The same rule `integrityFlags` states for the counts, and for a sharper
    // reason: a row here names a figure the ANSWER printed and a value a CELL
    // holds. `Number("")` is 0, and a repaired row would be this component
    // inventing exactly the kind of claim it exists to expose.
    const bad = [
      { ...DETAIL, figure: "50" },
      { ...DETAIL, value: null },
      { ...DETAIL, figure: Number.NaN },
      { ...DETAIL, ref: "" },
      "not an object",
      null,
    ];
    expect(mismatchDetails({ citation_value_mismatch_details: bad },
                           "citation_value_mismatches")).toEqual([]);
  });

  it("keeps a row whose ref carried no label", () => {
    const bare = { ...DETAIL, label: undefined };
    expect(mismatchDetails({ citation_value_mismatch_details: [bare] },
                           "citation_value_mismatches"))
      .toEqual([{ ...DETAIL, label: "" }]);
  });

  it("is empty for a counter that has no details, and for a missing key", () => {
    expect(mismatchDetails({ citation_value_mismatch_details: [DETAIL] },
                           "tool_failures")).toEqual([]);
    expect(mismatchDetails(undefined, "citation_value_mismatches")).toEqual([]);
    expect(mismatchDetails({}, "citation_value_mismatches")).toEqual([]);
  });
});

describe("opening the mismatch details", () => {
  const usage = { citation_value_mismatches: 1, citation_value_mismatch_details: [DETAIL] };

  it("is closed until the reader asks", () => {
    mount(usage);
    const toggle = screen.getByRole("button", { name: /show which figures/i });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByText(/answer said/i)).toBeNull();
  });

  it("names the figure, the ref's label and the value it holds", () => {
    mount(usage);
    fireEvent.click(screen.getByRole("button", { name: /show which figures/i }));
    const row = screen.getByText(/answer said/i).textContent ?? "";
    expect(row).toContain("50");
    expect(row).toContain("n50 Heating!O21");
    expect(row).toContain("0.6");
    expect(screen.getByRole("button", { name: /hide/i }).getAttribute("aria-expanded"))
      .toBe("true");
  });

  it("falls back to the ref id when the ledger gave it no label", () => {
    mount({ citation_value_mismatches: 1,
            citation_value_mismatch_details: [{ ...DETAIL, label: "" }] });
    fireEvent.click(screen.getByRole("button", { name: /show which figures/i }));
    expect(screen.getByText(/a1234567890/)).toBeTruthy();
  });

  it("says so when the server capped the list below the count", () => {
    // `MAX_MISMATCH_DETAILS` is 8. A list shorter than its own count must not be
    // a list with something missing silently.
    mount({ citation_value_mismatches: 11,
            citation_value_mismatch_details: [DETAIL] });
    fireEvent.click(screen.getByRole("button", { name: /show which figures/i }));
    expect(screen.getByText(/at most 8/)).toBeTruthy();
    expect(screen.getByText(/at most 8/).textContent).toContain("11");
  });

  it("offers nothing to open when the server sent no details", () => {
    // ANTI-VACUITY, and the ordinary case for any row written before this
    // existed: a count with no pairs is still a real count, and a toggle that
    // opened an empty box would be worse than no toggle.
    mount({ citation_value_mismatches: 3 });
    expect(screen.getByLabelText(/Citation value mismatches: 3/)).toBeTruthy();
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("does not offer one on a counter that has no details to give", () => {
    mount({ tool_failures: 2, citation_value_mismatch_details: [DETAIL] });
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("closes again, and shows one counter's details at a time", () => {
    mount(usage);
    const open = screen.getByRole("button", { name: /show which figures/i });
    fireEvent.click(open);
    expect(screen.queryByText(/answer said/i)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /hide/i }));
    expect(screen.queryByText(/answer said/i)).toBeNull();
  });
});
