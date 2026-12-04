/**
 * The right rail, once it stopped being only the cell inspector.
 *
 * Three claims are worth pinning, and they are all about restraint:
 *
 *   1. **Only a structured result is railable.** The raw-JSON `<pre>` is a
 *      debugging fallback; promoting it to a 360px document panel would dignify
 *      it as an artefact and put unlabelled JSON beside a certified number.
 *   2. **The rail renders by value.** It receives the `card` and `data` the turn
 *      already got. Re-running a tool to fill a panel would be a second,
 *      unbudgeted call whose result could differ from the answer on screen —
 *      the one thing this platform must never do.
 *   3. **The cell branch keeps its accessible name.** `Cell inspector: {coord}`
 *      is what the smoke suite matches on, and a silent rename here would leave
 *      the suite green until it wasn't.
 *
 * House style: `fireEvent` and plain vitest matchers, no jest-dom.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { I18nProvider } from "@/lib/i18n";
import type { ToolCallEvent, ToolResultEvent } from "@/lib/types";
import { ToolActivity } from "./conversation/ToolActivity";
import { Rail, railLabel, type RailItem } from "./Rail";

// The cell branch fetches; this file is about the rail's dispatch, not about
// `CellInspector`, which has the network to itself in its own surface.
vi.mock("./CellInspector", () => ({
  CellInspector: ({ coordinate }: { coordinate: string }) => (
    <div data-testid="cell-inspector">{coordinate}</div>
  ),
}));

beforeEach(() => {
  localStorage.setItem("platform-locale", "en");
});

const CALL: ToolCallEvent = {
  type: "tool_call",
  id: "call-1",
  name: "kpi_breakdown",
  args: { kpi: "heating" },
  round: 0,
};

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

function mountCard(res?: ToolResultEvent, onOpenInRail?: (i: RailItem) => void) {
  return render(
    <I18nProvider>
      <ToolActivity
        call={CALL}
        result={res}
        streaming={false}
        replayed={false}
        onOpenInRail={onOpenInRail}
      />
    </I18nProvider>,
  );
}

const OPEN = "Open beside the answer";

describe("the rail control on a tool card", () => {
  it("appears for a structured result and hands over what the turn already has", () => {
    const onOpenInRail = vi.fn();
    const res = result({ card: "kpis" });
    mountCard(res, onOpenInRail);
    fireEvent.click(screen.getByRole("button", { name: OPEN }));

    const item = onOpenInRail.mock.calls[0][0] as RailItem & { kind: "tool" };
    expect(item.kind).toBe("tool");
    expect(item.id).toBe(CALL.id);
    // By value, and the SAME value — not a refetch, not a copy that could drift.
    expect(item.card).toBe("kpis");
    expect(item.data).toBe(res.data);
    // Named by the same narration the card's own row shows, so the panel and
    // the row that opened it agree about what this is.
    expect(item.title.length).toBeGreaterThan(0);
  });

  it("is absent for a result with no structured view", () => {
    // `sankey` has no registered view: the card falls back to raw JSON, which
    // is a debugging aid and not an artefact.
    mountCard(result({ card: "sankey" }), vi.fn());
    expect(screen.queryByRole("button", { name: OPEN })).toBeNull();
  });

  it("is absent for a failed call", () => {
    // `events.tool_result` drops `card` and `data` on a failure, so there is
    // nothing to open — and a control that opens an empty panel is worse than none.
    mountCard(result({ card: "kpis", ok: false }), vi.fn());
    expect(screen.queryByRole("button", { name: OPEN })).toBeNull();
  });

  it("is absent on a surface that has no rail to open", () => {
    mountCard(result({ card: "kpis" }));
    expect(screen.queryByRole("button", { name: OPEN })).toBeNull();
  });

  it("does not also toggle the disclosure it sits beside", () => {
    // The two used to be one button; nesting them would have made every rail
    // click expand the inline card as well.
    const { container } = mountCard(result({ card: "kpis" }), vi.fn());
    const toggle = container.querySelector("[aria-expanded]")!;
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(screen.getByRole("button", { name: OPEN }));
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
  });
});

describe("Rail", () => {
  const noop = vi.fn();

  function show(item: RailItem, fileId?: string) {
    return render(
      <I18nProvider>
        <Rail
          item={item}
          fileId={fileId}
          onClose={noop}
          onCoordinateClick={noop}
          onOpenGraph={noop}
        />
      </I18nProvider>,
    );
  }

  it("shows the cell inspector for a cell, and adds no second chrome around it", () => {
    const { container } = show({ kind: "cell", coordinate: "Heating!Q78" }, "f1");
    expect(screen.getByTestId("cell-inspector").textContent).toBe("Heating!Q78");
    // `CellInspector` owns its own header and close button; a wrapper header
    // would give the panel two of each.
    expect(container.querySelector("header")).toBeNull();
  });

  it("renders nothing for a cell with no workbook, rather than a broken panel", () => {
    const { container } = show({ kind: "cell", coordinate: "A1" });
    expect(container.textContent).toBe("");
  });

  it("renders a tool card from the payload it was handed", () => {
    show({
      kind: "tool",
      id: "call-1",
      title: "Breakdown of heating demand",
      card: "kpis",
      data: { groups: [] },
    });
    expect(screen.getByText("Breakdown of heating demand")).toBeTruthy();
    expect(screen.getByText("No contributor table for this KPI.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Close the panel" })).toBeTruthy();
  });
});

describe("railLabel", () => {
  it("keeps the exact name the smoke suite matches on for a cell", () => {
    // Not translated, and deliberately so: it never was, and renaming it here
    // would leave `getByLabel("Cell inspector: …")` green until it wasn't.
    expect(railLabel({ kind: "cell", coordinate: "Heating!Q78" })).toBe(
      "Cell inspector: Heating!Q78",
    );
  });

  it("names a tool panel by what it is showing", () => {
    expect(
      railLabel({ kind: "tool", id: "c", title: "Recalculation", card: "recalc", data: {} }),
    ).toBe("Recalculation");
  });
});
