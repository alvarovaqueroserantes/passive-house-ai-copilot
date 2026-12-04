/**
 * `ToolActivity` — the U5 dispatch (on the producer's card, not the tool name)
 * and the U6 own-duration, tested together because they ship in one file for one
 * reason: `ToolActivity` is wanted by both, and splitting them yields either a
 * re-keyed dispatch with no timing or timing on a dispatch that no longer
 * compiles.
 *
 * `ToolResultView.test.tsx` covers which component a card resolves to. THIS file
 * covers the two decisions that live here and nowhere else: whether the expanded
 * panel is the structured view or the raw-JSON `<pre>`, and what the header row
 * prints for `ms`.
 *
 * The `<pre>` is what "falls back to `generic`" means on this side of the wire.
 * `events.CardKind`'s own gloss for `generic` is "no declared view — render the
 * payload plainly", and plainly is this component's `JSON.stringify(...)`. So
 * "renders the fallback" below is the contract clause, not a proxy for it.
 */
import { beforeEach, describe, expect, it } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { I18nProvider } from "@/lib/i18n";
import type { ToolCallEvent, ToolResultEvent } from "@/lib/types";
import { formatOwnDuration, ToolActivity } from "./ToolActivity";

beforeEach(() => {
  // These assertions read English out of the dictionary; the app's default is es.
  localStorage.setItem("platform-locale", "en");
});

const CALL: ToolCallEvent = {
  type: "tool_call",
  id: "call-1",
  name: "kpi_breakdown",
  args: { kpi: "heating" },
  round: 0,
};

/** A `tool_result` as `events.tool_result` builds one: `card` and `ms` are
 *  OPTIONAL and OMITTED when unsupplied — never `null` — so a fixture that wants
 *  them absent must not carry the key at all. */
function result(over: Partial<ToolResultEvent> = {}): ToolResultEvent {
  return {
    type: "tool_result",
    id: "call-1",
    name: "kpi_breakdown",
    ok: true,
    summary: "a breakdown",
    data: { groups: [], sentinel_for_the_raw_fallback: 1 },
    evidence: [],
    round: 0,
    ...over,
  };
}

function mount(res?: ToolResultEvent, opts: { streaming?: boolean; replayed?: boolean } = {}) {
  const out = render(
    <I18nProvider>
      <ToolActivity
        call={CALL}
        result={res}
        streaming={opts.streaming ?? false}
        replayed={opts.replayed ?? false}
      />
    </I18nProvider>,
  );
  return out;
}

/** Open the card. The disclosure is the one button carrying `aria-expanded`;
 *  a structured view can add buttons of its own once it is open. */
function expand(container: HTMLElement) {
  const toggle = container.querySelector("[aria-expanded]");
  expect(toggle).toBeTruthy();
  fireEvent.click(toggle!);
}

const KPI_VIEW_SENTINEL = "No contributor table for this KPI.";
const DURATION_TITLE = "This call's own wall-clock duration — not the round's.";

// ── the dispatch is on the card, and only on the card ─────────────────────────

describe("the expanded panel dispatches on result.card", () => {
  it("a card with a view renders that view", () => {
    const { container } = mount(result({ card: "kpis" }));
    expand(container);
    expect(screen.getByText(KPI_VIEW_SENTINEL)).toBeTruthy();
    expect(container.querySelector("pre")).toBeNull();
  });

  it("an unrecognised card renders the raw payload instead of throwing", () => {
    const { container } = mount(result({ card: "sankey" }));
    expand(container);
    expect(screen.queryByText(KPI_VIEW_SENTINEL)).toBeNull();
    expect(container.querySelector("pre")?.textContent).toContain(
      "sentinel_for_the_raw_fallback",
    );
  });

  it.each([
    ["a number", 42],
    ["an object", { card: "kpis" }],
    ["null", null],
    ["the empty string", ""],
  ])("a malformed card (%s) renders the raw payload instead of throwing", (_l, card) => {
    // `card` is `CardKind | (string & {})` on the wire type, so a non-string is
    // not expressible there — and is reachable at runtime, because the event
    // comes off `JSON.parse` and nothing validates it. The cast is the test
    // saying exactly that, and is why `hasCardView` takes `unknown`.
    const { container } = mount(result({ card: card as ToolResultEvent["card"] }));
    expand(container);
    expect(screen.queryByText(KPI_VIEW_SENTINEL)).toBeNull();
    expect(container.querySelector("pre")?.textContent).toContain(
      "sentinel_for_the_raw_fallback",
    );
  });

  it("NO card — 22 of the 27 tools — renders the raw payload", () => {
    const { container } = mount(result());
    expand(container);
    expect(screen.queryByText(KPI_VIEW_SENTINEL)).toBeNull();
    expect(container.querySelector("pre")).toBeTruthy();
  });

  it("the TOOL NAME no longer selects a view, even when it is `kpi_breakdown`", () => {
    // The whole point of the re-key. Before U5 this exact result opened
    // `KpiBreakdownView`, because the dispatch read `call.name`. `call.name` is
    // still `kpi_breakdown` here and the payload is unchanged; only the card is
    // absent, and that is now the only thing the client reads.
    const { container } = mount(result());
    expand(container);
    expect(screen.queryByText(KPI_VIEW_SENTINEL)).toBeNull();
  });

  it("a FAILED result takes the raw path even carrying a valid card", () => {
    // `events.tool_result` drops `card` on a failure alongside `data` and
    // `evidence`, so this cannot arrive from our own backend. The `result.ok`
    // half of the gate is what makes that true here rather than true upstream.
    const { container } = mount(
      result({ ok: false, card: "kpis", error: "boom", data: { still: "here" } }),
    );
    expand(container);
    expect(screen.queryByText(KPI_VIEW_SENTINEL)).toBeNull();
    expect(container.querySelector("pre")?.textContent).toContain("still");
  });
});

// ── the own-duration ──────────────────────────────────────────────────────────

describe("the header prints this call's own duration from `ms`", () => {
  it("renders sub-second durations in ms", () => {
    mount(result({ ms: 42.4 }));
    expect(screen.getByTitle(DURATION_TITLE).textContent).toBe("42 ms");
  });

  it("renders long calls in seconds — the 55 s recalculation this platform is for", () => {
    mount(result({ ms: 56123.4 }));
    expect(screen.getByTitle(DURATION_TITLE).textContent).toBe("56.1 s");
  });

  it("renders it collapsed, without expanding the card", () => {
    const { container } = mount(result({ ms: 42 }));
    expect(container.querySelector("[aria-expanded]")?.getAttribute("aria-expanded")).toBe(
      "false",
    );
    expect(screen.getByTitle(DURATION_TITLE)).toBeTruthy();
  });

  it("renders it for a FAILED call too — that is how a run is told from a refusal", () => {
    mount(result({ ok: false, error: "boom", ms: 0.4 }));
    expect(screen.getByTitle(DURATION_TITLE).textContent).toBe("0 ms");
  });

  it("keeps the chevron at the right edge whether or not there is a duration", () => {
    // The property under test is unchanged: the disclosure chevron sits at the
    // right edge of the row, with or without a duration beside it. The
    // MECHANISM changed in F4 — it was a `marginLeft: "auto"` that hopped from
    // the chevron onto the duration whenever there was one, and it is now a
    // single growing narration span that pushes both to the edge. This test
    // used to assert that inline style, which is the mechanism; a chevron
    // correctly placed by flex would have failed it, and a chevron misplaced
    // for some other reason would have passed.
    //
    // jsdom runs no layout — every getBoundingClientRect is zero — so "at the
    // right edge" cannot be measured here. What can be checked is what produces
    // it: the chevron is LAST in the row, and the narration is the one element
    // allowed to grow. Real geometry is the Playwright suite's job.
    const rowOf = (c: HTMLElement) => c.querySelector("[aria-expanded]")!;
    const grower = (c: HTMLElement) => rowOf(c).querySelector(".flex-1");

    const withMs = mount(result({ ms: 42 }));
    const withMsChildren = Array.from(rowOf(withMs.container).children);
    expect(withMsChildren.at(-1)!.tagName.toLowerCase()).toBe("svg");
    expect(withMsChildren.at(-2)!.getAttribute("title")).toBe(DURATION_TITLE);
    expect(grower(withMs.container)).not.toBeNull();
    withMs.unmount();

    const withoutMs = mount(result());
    const withoutMsChildren = Array.from(rowOf(withoutMs.container).children);
    expect(withoutMsChildren.at(-1)!.tagName.toLowerCase()).toBe("svg");
    expect(grower(withoutMs.container)).not.toBeNull();
  });
});

describe("a missing `ms` renders nothing — not NaN, and not 0 ms", () => {
  it("no `ms` key at all: no duration element, and no stray text", () => {
    const { container } = mount(result());
    expect(screen.queryByTitle(DURATION_TITLE)).toBeNull();
    expect(container.textContent).not.toMatch(/NaN/);
    expect(container.textContent).not.toMatch(/\bms\b/);
    expect(container.textContent).not.toMatch(/0 ms/);
  });

  it.each([
    ["NaN", NaN],
    ["Infinity", Infinity],
    ["-Infinity", -Infinity],
    ["a JSON string", "56123.4"],
    ["null", null],
  ])("a malformed `ms` (%s) renders nothing", (_l, ms) => {
    // Same reasoning as the malformed card: `ms?: number` cannot describe what
    // `JSON.parse` can deliver, and `NaN ms` is a measurement no one can read.
    const { container } = mount(result({ ms: ms as ToolResultEvent["ms"] }));
    expect(screen.queryByTitle(DURATION_TITLE)).toBeNull();
    expect(container.textContent).not.toMatch(/NaN/);
  });

  it("no result at all — still streaming — renders no duration", () => {
    mount(undefined, { streaming: true });
    expect(screen.queryByTitle(DURATION_TITLE)).toBeNull();
  });

  it("a replayed call, whose outcome was never persisted, renders no duration", () => {
    // `main.py` persists {name, args} and never the tool_result, so a replayed
    // turn has no `ms` to print. A "0 ms" here would be a fabricated measurement
    // on every historical tool card in the app.
    const { container } = mount(undefined, { replayed: true });
    expect(screen.queryByTitle(DURATION_TITLE)).toBeNull();
    expect(container.textContent).not.toMatch(/0 ms/);
  });
});

// ── the formatter, directly ───────────────────────────────────────────────────
//
// The component tests above cover what a reader sees. These cover the boundary
// values that are cheap here and expensive there.

describe("formatOwnDuration", () => {
  const t = (key: string, vars?: Record<string, string | number>) =>
    key === "trajectory.durationMs" ? `${vars!.ms} ms` : `${vars!.s} s`;

  it("returns null for a missing or unreadable value, never a string", () => {
    for (const bad of [undefined, null, NaN, Infinity, -Infinity, "42", {}, [], true]) {
      expect(formatOwnDuration(bad, t, "en")).toBeNull();
    }
  });

  it("0 is a measurement, not a missing value", () => {
    // brain.py:4589 emits `ms` on a refusal, and a near-zero duration is exactly
    // what separates a call that RAN and failed from one declined before
    // dispatch. A truthiness guard (`ms && …`) would erase that; this is the
    // test that would go red if one were ever introduced.
    expect(formatOwnDuration(0, t, "en")).toBe("0 ms");
  });

  it("switches unit on the ROUNDED value, so 999.6 ms is never `1000 ms`", () => {
    expect(formatOwnDuration(999.4, t, "en")).toBe("999 ms");
    expect(formatOwnDuration(999.6, t, "en")).toBe("1.0 s");
    expect(formatOwnDuration(1000, t, "en")).toBe("1.0 s");
  });

  it("shows a negative as what arrived rather than clamping it to something plausible", () => {
    // Our emitter cannot produce one — `(finished_at - call_started) * 1000.0`.
    // If one ever appears, the clock went backwards, and hiding that behind a
    // floor would turn a visible defect into an invisible one.
    expect(formatOwnDuration(-3, t, "en")).toBe("-3 ms");
    expect(formatOwnDuration(-2500, t, "en")).toBe("-2.5 s");
  });

  it("rounds to whole ms and one decimal second", () => {
    expect(formatOwnDuration(42.4, t, "en")).toBe("42 ms");
    expect(formatOwnDuration(42.6, t, "en")).toBe("43 ms");
    expect(formatOwnDuration(88_000, t, "en")).toBe("88.0 s");
    expect(formatOwnDuration(195_400, t, "en")).toBe("195.4 s");
  });
});

// ── a refused call's way out (F5.1) ──────────────────────────────────────────
//
// `evidence.error(message, guidance=...)` is how every refusing tool says what
// to call instead — the whole `NOT_AN_INPUT` / `UNSUPPORTED_LAYOUT` /
// `RECALC_UNVERIFIED` vocabulary carries one, and `ToolResultEvent.guidance` has
// been on the wire and in the types the whole time. The card printed
// "name failed: message" and dropped it.

describe("a failed result's guidance", () => {
  const FAILED: Partial<ToolResultEvent> = {
    ok: false,
    error: "n50 is derived by PHPP, not a cell anyone writes.",
    guidance: "Use ventilation_unit_component and pass a certified unit name.",
  };

  it("is shown on a failed call", () => {
    mount(result(FAILED));
    expect(
      screen.getByText(/Use ventilation_unit_component/),
    ).toBeTruthy();
  });

  it("is shown WITHOUT expanding the card", () => {
    // A refusal the reader has to click to understand is a refusal they act on
    // without reading. Nothing is expanded here — no `expand()` call.
    const { container } = mount(result(FAILED));
    expect(container.querySelector("[aria-expanded='true']")).toBeNull();
    expect(screen.getByText(/Use ventilation_unit_component/)).toBeTruthy();
  });

  it("still shows the error itself", () => {
    // The guidance is an addition, not a replacement: the reader needs to know
    // WHAT was refused as well as what to do instead.
    mount(result(FAILED));
    expect(screen.getByText(/n50 is derived by PHPP/)).toBeTruthy();
  });

  it("prints nothing when the producer sent no guidance", () => {
    // Most refusals carry one; a bare `{ok: false, error}` must not render an
    // empty element that reads as a missing sentence.
    const { container } = mount(result({ ok: false, error: "boom" }));
    expect(container.textContent).toContain("boom");
    expect(container.querySelectorAll("p").length).toBe(0);
  });

  it("prints nothing on a SUCCESSFUL call that happens to carry one", () => {
    // `ok: true` with guidance is not a refusal, and rendering advice beside a
    // result that worked reads as a warning about it.
    mount(result({ ok: true, guidance: "should not appear" }));
    expect(screen.queryByText(/should not appear/)).toBeNull();
  });
});

// ── the raw fallback says when it cut (F5.8) ─────────────────────────────────
//
// `.slice(0, 2000)` ended mid-token with nothing marking it, on the one surface
// whose whole job is to show what actually arrived — a limit applied without a
// marker, which is the failure this platform names in its own doctrine.
//
// It was not theoretical. `cert_review.review_submission` had begun ORDERING ITS
// OWN RETURN DICT around this cut, with a comment saying "the client slices the
// first 2,000 characters" and that with `requirements` first "the counts a
// reader needs to see sat past the cut". That tool has a card now; the payloads
// still here say when they have been clipped.

describe("the raw payload fallback", () => {
  /** A payload whose pretty-printed JSON is comfortably over the 2,000 cap. */
  const big = { rows: Array.from({ length: 200 }, (_, i) => ({ i, label: `row ${i}` })) };

  it("shows the whole payload, and says nothing, when it fits", () => {
    const { container } = mount(result({ data: { a: 1 } }));
    expand(container);
    expect(container.querySelector("pre")?.textContent).toContain('"a": 1');
    expect(container.textContent).not.toContain("Showing the first");
  });

  it("says how much it is showing, and of how much", () => {
    const { container } = mount(result({ data: big }));
    expand(container);
    const full = JSON.stringify(big, null, 2);
    expect(full.length).toBeGreaterThan(2000);
    const note = screen.getByText(/Showing the first/);
    expect(note.textContent).toContain("2,000");
    // The real total, in the reader's locale — not a rounded "over 2000".
    expect(note.textContent).toContain(full.length.toLocaleString("en-US"));
  });

  it("still cuts — the note is not a licence to render 138,000 characters", () => {
    // ANTI-VACUITY. A component that stopped clipping would pass the assertion
    // above and blow out the panel: a 20x `sweep_changes` render has been
    // measured at 138,722 characters.
    const { container } = mount(result({ data: big }));
    expand(container);
    expect((container.querySelector("pre")?.textContent ?? "").length).toBe(2000);
  });
});
