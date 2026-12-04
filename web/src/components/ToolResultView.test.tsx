/**
 * The U5 re-key: `ToolResultView` dispatches on the CARD the producer declared,
 * not on the tool's NAME.
 *
 * These tests exist because the re-key is the one change in this wave that can
 * delete working views silently. Re-keying against a backend where no spec
 * declares a `presentation_meta` yields `undefined` for every card and routes
 * all five payloads into the raw-JSON fallback — a change that typechecks, that
 * every existing test passes, and that a reader would only notice by expanding a
 * tool card in a browser. So the five are pinned one by one, by a sentinel
 * string only that view can produce.
 *
 * The five card→view pairs are not invented here. Measured 2026-08-31 against
 * the backend in this worktree, from `ai-svc/`:
 *
 *     ./.venv/Scripts/python.exe -c "import app.tool_specs; from app import \
 *       tool_spec; r = tool_spec.REGISTRY; print('specs:', len(r)); \
 *       [print(n, r.get(n).presentation_meta({}, {'x': 1})) for n in \
 *        sorted(r.names()) if r.get(n).presentation_meta]"
 *
 *     specs: 27
 *     change_plan -> {'card': 'recalc'}
 *     kpi_breakdown -> {'card': 'kpis'}
 *     list_component_options -> {'card': 'options'}
 *     read_result -> {'card': 'text'}
 *     trace_impact -> {'card': 'graph'}
 *
 * Five declarations, five views, a bijection — which is what made the re-key
 * safe, and is what these tests hold it to.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, within } from "@testing-library/react";
import { I18nProvider } from "@/lib/i18n";
import { hasCardView, ToolResultView } from "./ToolResultView";
import { ALL_CARD_KINDS, type CardKind } from "@/lib/types";
import limitFixture from "@/lib/fixtures/material-publication-limits.json";

beforeEach(() => {
  // Every assertion below reads an English string out of the dictionary, and
  // `I18nProvider` resolves the locale through `detectLocale()`, which reads
  // this key first. The app's default is Spanish.
  localStorage.setItem("platform-locale", "en");
});

function mount(card: unknown, data: unknown, onCoordinateClick?: (c: string) => void) {
  return render(
    <I18nProvider>
      <ToolResultView card={card} data={data} onCoordinateClick={onCoordinateClick} />
    </I18nProvider>,
  );
}

// ── the five cards that have a view ───────────────────────────────────────────
//
// Each case uses the EMPTIEST payload its view accepts, and asserts a sentence
// only that view renders. An empty payload is the honest fixture here: it proves
// the dispatch reached the component, without the assertion depending on any
// field shape the backend is free to change. A richer fixture would test the
// component; this file tests the key.

describe("the card keys the backend declares reach the views that existed", () => {
  it("kpis → KpiBreakdownView (declared by kpi_breakdown)", () => {
    mount("kpis", { groups: [] });
    expect(screen.getByText("No contributor table for this KPI.")).toBeTruthy();
  });

  // `recalc` CHANGED HANDS, and this pair is the record of why. It reached
  // `ChangePlanView` for three waves — a compromise `tool_specs/change_eval.py`
  // recorded at the time: of the seven kinds then defined, it was the only key
  // that could reach that view, while `events.py` glosses it as "a measured
  // before/after from a real recalculation", which a plan of steps is not.
  //
  // The cost fell on `evaluate_change` and `sweep_changes`, which ARE that and
  // so could declare nothing at all — the two tools this product exists to run,
  // arriving as `JSON.stringify(data).slice(0, 2000)`. `plan` is the eighth kind
  // and it exists to let `recalc` mean what it says.
  it("recalc → RecalcView (declared by evaluate_change and sweep_changes)", () => {
    mount("recalc", { baseline_outputs: {}, exact_outputs: {}, deltas: {} });
    expect(screen.getByText("The recalculation returned no KPI values.")).toBeTruthy();
  });

  it("plan → ChangePlanView (declared by change_plan)", () => {
    mount("plan", { steps: [], blocked: [] });
    expect(screen.getByText("No plan steps returned.")).toBeTruthy();
  });

  it("options → ComponentOptionsView (declared by list_component_options)", () => {
    mount("options", { options: [], usable_count: 0, option_count: 0 });
    expect(screen.getByText("0 of 0 usable")).toBeTruthy();
  });

  it("graph → TraceImpactView (declared by trace_impact)", () => {
    mount("graph", { affected_kpis: [] });
    expect(
      screen.getByText(
        "No Passive House KPI is reachable through formula edges from this cell.",
      ),
    ).toBeTruthy();
  });

  it("text → ReadResultView (declared by read_result)", () => {
    mount("text", { locator: "turn-1/call-2", chars: 0, offset: 0, shown_chars: 0 });
    expect(screen.getByText("re-read · no new ids")).toBeTruthy();
  });
});

// ── the fallback: the frozen contract's one unambiguously right clause ─────────
//
// "An unrecognised or malformed card falls back to `generic` rather than
// throwing." `generic` on this side of the boundary means "no structured view" —
// `ToolResultView` renders nothing and `ToolActivity` shows the raw payload
// instead (pinned in ToolActivity.test.tsx, which is where the <pre> lives).

describe("an unrecognised or malformed card falls back rather than throwing", () => {
  const notCards: [string, unknown][] = [
    ["undefined — the tool declared no presentation_meta, which is 22 of 27", undefined],
    ["null", null],
    ["a card kind with no view: generic", "generic"],
    // `compliance` USED TO SIT HERE, pinned with the note "the day a spec
    // declares it, this test is the one that says the view is still missing".
    // That is exactly what happened: `ComplianceView` was written, then
    // `check_compliance` declared `{"card": "compliance"}` — the view first, so
    // the declaration never named a panel nobody could open. This test did its
    // job by failing, and the entry moved down to the pinned pairs.
    ["a card kind that does not exist", "sankey"],
    ["a tool NAME — the key domain this re-key replaced", "kpi_breakdown"],
    ["the empty string", ""],
    ["a number", 42],
    ["an object", { card: "kpis" }],
    ["an array", ["kpis"]],
    ["a boolean", true],
    // Own-property lookup, not `in` and not a bare index: these three resolve on
    // `Object.prototype` and the first two would hand React a non-component.
    ["Object.prototype.toString", "toString"],
    ["Object.prototype.constructor", "constructor"],
    ["Object.prototype.hasOwnProperty", "hasOwnProperty"],
  ];

  it.each(notCards)("renders nothing for %s", (_label, card) => {
    const { container } = mount(card, { groups: [] });
    expect(container.innerHTML).toBe("");
  });

  it.each(notCards)("hasCardView is false for %s", (_label, card) => {
    expect(hasCardView(card)).toBe(false);
  });

  it("every CardKind but `generic` has a view — DERIVED from the type, not listed", () => {
    // THIS TEST USED TO HARD-CODE EIGHT KINDS while the vocabulary was twelve, so
    // `cells`, `passages`, `findings` and `run` sat outside the guard entirely —
    // and a THIRTEENTH kind with no view would have passed too. The backend half
    // of the same invariant had been updated (`CARD_KINDS == 12` in
    // test_tool_specs_change_eval.py), so the two halves disagreed about the size
    // of the vocabulary, and the CLIENT half is the one that decides whether a
    // payload renders. Nothing was broken — all four new kinds do have views —
    // which is exactly why an enumerated guard is the wrong shape: it fails
    // silently and late.
    //
    // `ALL_CARD_KINDS` is exported from `@/lib/types` and is the same literal the
    // `CardKind` union is built from, so adding a kind to the type adds it here.
    // The exhaustiveness check below is what ties the two together at compile
    // time: if the array and the union ever diverge, `tsc` fails, not this test.
    const _exhaustive: readonly CardKind[] = ALL_CARD_KINDS;
    // Thirteen since `submission` (F5.8). The count is asserted rather than
    // inferred so that ADDING a kind is a decision somebody takes here, in the
    // same edit as the view — which is the whole mechanism that made the four
    // silent kinds above impossible to repeat.
    expect(ALL_CARD_KINDS.length).toBe(14);

    const withoutView = ALL_CARD_KINDS.filter((k) => !hasCardView(k));
    // `generic` is not a missing view. It IS the fallback — "no declared view,
    // render the payload plainly" — so registering one would be registering a
    // component for the absence of a component. It is the ONLY one allowed here.
    expect(withoutView).toEqual(["generic"]);
  });
});

// ── the payload guard, which the re-key did not touch ─────────────────────────

describe("a non-object payload renders nothing, whatever the card says", () => {
  it.each([
    ["null", null],
    ["undefined", undefined],
    ["a string", "heating 80.99"],
    ["a number", 80.99],
  ])("%s", (_label, data) => {
    const { container } = mount("kpis", data);
    expect(container.innerHTML).toBe("");
  });
});

// ── the props shape, which must NOT have changed ──────────────────────────────
//
// R3's warrant for the registry was 1,204 render comparisons at 0 differences,
// and `onCoordinateClick` threads from this one dispatch to every view and out
// to the Cell Inspector — one of the platform's four surfaces. The SELECTOR
// changed from `name` to `card`; what the dispatch hands the view did not, and
// this is the test that says so.

describe("onCoordinateClick still threads from the dispatch to the view", () => {
  it("a coordinate button in KpiBreakdownView calls it with the coordinate", async () => {
    const onCoordinateClick = vi.fn();
    mount(
      "kpis",
      { target: { coordinate: "Heating!O21", label: "Heating demand", value: 80.99, unit: "kWh/(m²a)" }, groups: [] },
      onCoordinateClick,
    );
    screen.getByRole("button", { name: /Heating!O21/ }).click();
    expect(onCoordinateClick).toHaveBeenCalledWith("Heating!O21");
  });

  it("omitting it renders the coordinate as plain text rather than throwing", () => {
    mount("kpis", { target: { coordinate: "Heating!O21" }, groups: [] });
    expect(screen.getByText("Heating!O21")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Heating!O21/ })).toBeNull();
  });
});

// ── the compliance card, which is where the product says pass or fail ─────────
//
// `check_compliance` rendered as a raw JSON blob in a small scrolling box until
// this view existed — the verdict, the binding criterion and the disclaimer all
// as escaped text among sixteen other keys. These assertions are about the four
// things the payload carries that a dump destroys, not about layout.

describe("the compliance card", () => {
  const payload = {
    standard: "enerphit",
    selected_standard: { label: "EnerPHit" },
    verdict: "fail",
    limits_source: "file",
    limits_note: "read from the workbook's own Verification sheet",
    note: "Component method, climate zone 5.",
    binding_criterion: {
      criterion: "heating_demand", value: 34.2, limit: 25,
      coordinate: "Verification!I36", status: "fail", margin: -9.2,
    },
    criteria: [
      { criterion: "heating_demand", label: "Heating demand", unit: "kWh/(m2a)",
        value: 34.2, limit: 25, verdict: "fail", coordinate: "Verification!I36" },
      { criterion: "n50", label: "Airtightness", unit: "h-1",
        value: 0.4, limit: 1.0, verdict: "pass", coordinate: "Verification!I40" },
    ],
    unknowns: ["cooling_demand"],
    disclaimer: "A design-stage figure from the uploaded model, not a certification.",
  };

  beforeEach(() => localStorage.setItem("platform-locale", "en"));

  it("leads with the verdict and the standard it is a verdict against", () => {
    mount("compliance", payload);
    expect(screen.getByText(/Does not pass/i)).toBeTruthy();
    expect(screen.getByText("EnerPHit")).toBeTruthy();
  });

  it("says which brain the limits came from", () => {
    // A limit read out of the workbook and a limit read out of the BODYE corpus are
    // different claims, and the platform's first rule is that the reader sees
    // which one is being made.
    mount("compliance", payload);
    expect(screen.getByText(/limits from file/i)).toBeTruthy();
  });

  it("lifts the criterion that decides it out of the table", () => {
    mount("compliance", payload);
    expect(screen.getByText(/Decided by/i)).toBeTruthy();
    expect(screen.getAllByText(/heating_demand|Heating demand/).length).toBeGreaterThan(1);
  });

  it("renders an unreadable criterion as a gap, not as a failure", () => {
    // The `incomplete` verdict exists to carry exactly this distinction, and a
    // card that painted unknowns red would collapse it.
    mount("compliance", payload);
    const gap = screen.getByText(/could not be read/i);
    expect(gap).toBeTruthy();
    expect(gap.textContent).toMatch(/not a failure against the standard/i);
  });

  it("always renders the disclaimer", () => {
    mount("compliance", payload);
    expect(screen.getByText(/not a certification/i)).toBeTruthy();
  });

  it("renders with no criteria at all rather than throwing", () => {
    const { container } = mount("compliance", { verdict: "incomplete", criteria: [] });
    expect(container.innerHTML).not.toBe("");
    expect(screen.getByText(/No criteria were evaluated/i)).toBeTruthy();
  });
});

// ── a limit the workbook did not state ────────────────────────────────────────
//
// `standard="file"` rows each carry `limit_source`: `workbook` when column K held
// a limit, `bodye_constant` when the platform fell back to a Passive House Classic
// constant (`toolkit._check_compliance_file`). The card printed both as
// "limit 10", so the one row whose limit is NOT the file's read like all the
// others. The limits and units are the publisher's own refs for the same two
// criteria (`fixtures/material-publication-limits.json`); `binding_criterion` is
// the row itself, as `min(rows, key=margin)` returns it.

describe("the compliance card — a BODYE-constant limit", () => {
  const [bodyERef, workbookRef] = limitFixture.ledger;
  const bodyERow = {
    criterion: "peak_heating_load", value: 9.6, limit: bodyERef.value, unit: bodyERef.unit,
    group: "heating", status: "pass", margin: 0.4, coordinate: "Verification!I37",
    limit_cell: null, limit_exactness: bodyERef.limit_exactness, limit_source: bodyERef.limit_source,
  };
  const workbookRow = {
    criterion: "per_demand", value: 61.2, limit: workbookRef.value, unit: workbookRef.unit,
    group: "per", status: "pass", margin: 13.8, coordinate: "Verification!I55",
    limit_cell: workbookRef.coordinate, limit_exactness: workbookRef.limit_exactness,
    limit_source: workbookRef.limit_source,
  };
  const payload = {
    standard: "file", verdict: "pass", criteria: [workbookRow, bodyERow],
    binding_criterion: bodyERow, unknowns: [],
    disclaimer: "A design-stage figure from the uploaded model, not a certification.",
  };
  const SENTENCE = "Passive House constant applied by this platform — not from this workbook, "
    + "and not a citation of the standard";

  beforeEach(() => localStorage.setItem("platform-locale", "en"));

  it("marks the BODYE-constant row's limit, and only that row's", () => {
    mount("compliance", payload);
    const rows = screen.getAllByRole("row");
    const bodye = rows.find((r) => r.textContent?.includes("peak_heating_load"))!;
    const own = rows.find((r) => r.textContent?.includes("per_demand"))!;
    expect(within(bodye).getByLabelText(`PH constant: ${SENTENCE}`)).toBeTruthy();
    expect(within(own).queryByText("PH constant")).toBeNull();
  });

  it("marks the binding criterion's limit when it is the constant", () => {
    mount("compliance", payload);
    // One in the "Decided by" strip, one in its table row.
    expect(screen.getAllByText("PH constant")).toHaveLength(2);
  });
});

// ── the recalc card: the four things it must not lose ─────────────────────────
//
// Each of these is a guardrail with a case behind it, not a preference. A card
// that renders the numbers and drops any one of them is the same failure as the
// raw JSON dump it replaced, with better typography.

describe("the recalc card", () => {
  beforeEach(() => localStorage.setItem("platform-locale", "en"));

  const single = {
    applied: ["glazing_component"],
    not_writable: [],
    baseline_outputs: { heating: 80.99, per: 119.42 },
    exact_outputs: { heating: 71.91, per: 107.44 },
    deltas: { heating: -9.08, per: -11.98 },
    effect: "Heating falls by 9.08 kWh/(m2a).",
    verification: { status: "verified" },
    disclaimer: "A design-stage figure from the uploaded model, not a certification.",
  };

  it("shows before, after and the change for every KPI", () => {
    // `fmtVal` goes through `Intl.NumberFormat` with the RUNTIME's locale, so the
    // decimal mark is not ours to assume — asserting the literal "80.99" pins the
    // test to whichever machine wrote it. Match the digits and let the separator
    // be whatever the environment chooses.
    const { container } = mount("recalc", single);
    const text = container.textContent ?? "";
    for (const digits of ["80", "99", "71", "91", "9", "08"]) {
      expect(text).toContain(digits);
    }
    expect(text).toMatch(/80[.,]99/);
    expect(text).toMatch(/71[.,]91/);
    expect(text).toMatch(/-9[.,]08/);
  });

  it("leads with the verification status, and does not call an unverified recalc verified", () => {
    // CLAUDE.md's `ventilation_hr_efficiency` case: a write that reported
    // `applied`, `not_writable: []` and a verified recalc, and returned an
    // impossible number as an exact one. The chip is the reader's only defence.
    //
    // Asserted on the TONE as well as the words. This test used to pin the raw
    // backend token, which was the other half of the defect: the chip printed
    // `broken_by_change` at a reader in whichever language they had chosen.
    mount("recalc", single);
    expect(screen.getByTitle(/reproduced its own cached values/)).toBeTruthy();

    const { container } = mount("recalc", { ...single, verification: { status: "broken_by_change" } });
    const chip = container.querySelector("[title]") as HTMLElement;
    expect(chip.getAttribute("title")).toMatch(/broke the workbook/);
    expect(chip.className).toContain("status-fail");
    expect(chip.className).not.toContain("status-pass");
    expect(container.textContent).not.toContain("broken_by_change");
  });

  it("knows the SWEEP's vocabulary too — `exact` is a success", () => {
    // TWO VOCABULARIES REACH ONE CHIP. `evaluate_change` sends
    // `verification.status` (`verified`); every sweep ROW sends `recalc_status`
    // straight off `phpp_graph_eval`, whose success value is `exact`. The test
    // was `status === "verified"`, so every successfully measured variant — the
    // numbers a sweep exists to produce — was painted warn and captioned "Not
    // verified. Read these numbers as indicative, not exact."
    const { container } = mount("recalc", { ...single, verification: { status: "exact" } });
    const chip = container.querySelector("[title]") as HTMLElement;
    expect(chip.className).toContain("status-pass");
    expect(chip.getAttribute("title")).toMatch(/exact/);
  });

  it("treats a status it has never heard of as weaker, not stronger", () => {
    // The safe-direction rule. Guessing reassuringly is the one mistake this
    // chip must not make, and an explicit table is only safe if its default is.
    const { container } = mount("recalc", { ...single, verification: { status: "probably_fine" } });
    const chip = container.querySelector("[title]") as HTMLElement;
    expect(chip.className).not.toContain("status-pass");
    // The raw token, because there is nothing honest to translate.
    expect(container.textContent).toContain("probably_fine");
    expect(chip.getAttribute("title")).toMatch(/Unrecognised/);
  });

  it("shows what did not take, beside the numbers rather than below them", () => {
    // The `Variants!G614` slot broke the model for any frame and the artefact
    // reached three real answers.
    mount("recalc", { ...single, not_writable: ["window_uw"] });
    expect(screen.getByText(/Not written: window_uw/)).toBeTruthy();
    expect(screen.getByText(/do not include them/)).toBeTruthy();
  });

  it("says when only some write slots took", () => {
    mount("recalc", { ...single, partial_write: { slot: "Variants!G614" } });
    expect(screen.getByText(/did not take/)).toBeTruthy();
  });

  it("always renders the disclaimer", () => {
    mount("recalc", single);
    expect(screen.getByText(/not a certification/)).toBeTruthy();
  });

  it("renders a sweep as ranked variants rather than one table", () => {
    mount("recalc", {
      variant_count: 2, ranked_by: "heating",
      results: [
        { changes: { wall_u: 0.15 }, deltas: { heating: -6.2 }, recalc_status: "verified" },
        { changes: { roof_u: 0.1 }, deltas: { heating: -2.1 }, recalc_status: "verified" },
      ],
      note: "Two variants.", disclaimer: "Design-stage, not a certification.",
    });
    expect(screen.getByText("2 variants recalculated")).toBeTruthy();
    expect(screen.getByText(/ranked by heating/)).toBeTruthy();
    expect(screen.getByText("wall_u = 0.15")).toBeTruthy();
  });

  it("does not render an undiagnosed dead end as a proven one", () => {
    // The diagnosis budget is spent once per lever, so the SECOND variant on a
    // lever is always the undiagnosed one — and CLAUDE.md's own case is a real
    // -22.3 kWh/(m2a) hiding behind a broken slot.
    const { container } = mount("recalc", {
      results: [
        { changes: { a: 1 }, deltas: {}, dead_end: { kind: "breaks_model" } },
        { changes: { b: 2 }, deltas: {}, dead_end_unproven: { kind: "breaks_model_undiagnosed" } },
      ],
    });
    expect(container.textContent).toContain("every write slot was tried");
    expect(container.textContent).toContain("no slot diagnosis was run");
    expect(container.textContent).toContain("Re-run it alone");
  });
});

// ── the three cards added 2026-09-01 ──────────────────────────────────────────
//
// Same discipline as the five above — the emptiest payload each view accepts,
// asserting a sentence only that view renders — plus, for these three, the ONE
// thing each was built to make visible. That second half is not decoration: each
// of the three exists because something true about the result was unreachable in
// the raw JSON, and a test that only proved the dispatch would let that reason
// rot while staying green.

describe("cells, passages and findings reach their views", () => {
  it("cells → CellsView (declared by five tools)", () => {
    mount("cells", { nodes: [] });
    expect(screen.getByText("No cells returned.")).toBeTruthy();
  });

  it("passages → PassagesView (declared by search_knowledge)", () => {
    mount("passages", { passages: [] });
    expect(screen.getByText("No passages.")).toBeTruthy();
  });

  it("findings → FindingsView (declared by audit_file)", () => {
    mount("findings", { rule_findings: [] });
    expect(screen.getByText("No rule findings.")).toBeTruthy();
  });
});

describe("what each of the three was built to make visible", () => {
  // `get_node_neighbors` emits `reached` and `truncated` as its FIFTH and SIXTH
  // scalars, so `brain._summarise`'s four slots never reach them, and they sit
  // past ToolActivity's 2,000-character slice, which prints no notice that it cut
  // anything. The tool's own statement that its answer is PARTIAL was invisible
  // at both levels. The footer is the guardrail; the table is the garnish.
  it("says a cell list is partial when the producer could not", () => {
    mount("cells", {
      nodes: [{ coordinate: "Verification!I36", value: 15.2 }],
      returned: 1,
      truncated: true,
    });
    expect(screen.getByText("cut short")).toBeTruthy();
  });

  // `locate_concept` has NO truncation flag at all, and its `hit_count` is
  // `len(rows)` — the count of what you are looking at, wearing the name of a
  // count of what exists. Relabelled rather than repeated.
  it("relabels a shown count that is masquerading as a found count", () => {
    mount("cells", { results: [{ coordinate: "Data!B5" }], hit_count: 1 });
    expect(
      screen.getByText("1 shown — this tool does not report how many exist"),
    ).toBeTruthy();
  });

  // A cell table cannot draw topology, and `get_node_neighbors.edges[]` is the
  // only top-level edge list in the registry. The loss is STATED, not silent.
  it("states the edges it cannot draw", () => {
    mount("cells", {
      nodes: [{ coordinate: "A1" }],
      edges: [["A1", "B1"], ["B1", "C1"]],
    });
    expect(
      screen.getByText(
        "2 links between these cells — this table lists the cells, not the topology",
      ),
    ).toBeTruthy();
  });

  // A coordinate is a BUTTON, and that is the whole reason a cell list earns a
  // card rather than a `<pre>`: `page.tsx` wires `onCoordinateClick` to the Cell
  // Inspector, so this is the entry point from a conversation into the workbook.
  it("makes a coordinate an entry point into the Cell Inspector", () => {
    const clicked: string[] = [];
    mount("cells", { nodes: [{ coordinate: "Verification!I36" }] }, (c) => clicked.push(c));
    screen.getByRole("button", { name: "Verification!I36" }).click();
    expect(clicked).toEqual(["Verification!I36"]);
  });

  // `grounding` is a DICT, so `brain._summarise` cannot reach `grounding.level`:
  // the collapsed line reads `query=…; hit_count=6` identically whether the
  // corpus answered the question or missed it entirely.
  it("distinguishes a grounded answer from a weak one", () => {
    mount("passages", { passages: [], grounding: { level: "weak", top_score: 0.2 } });
    expect(screen.getByText("weakly grounded")).toBeTruthy();
  });

  // `licence` and `source` are REQUIRED on every passage.
  // `data/knowledge/SOURCES.md` governs how licensed material may be SURFACED,
  // and 57% of the corpus is licence-internal. Attribution here is contractual.
  it("renders the attribution SOURCES.md commits the platform to", () => {
    mount("passages", {
      passages: [
        {
          source: "BODYE Criteria v10b",
          section: "2.3",
          text: "…",
          licence: "bodye-licensed-internal",
          score: 3.686,
        },
      ],
    });
    expect(screen.getByText("BODYE Criteria v10b")).toBeTruthy();
    expect(screen.getByText("Licence: bodye-licensed-internal")).toBeTruthy();
  });

  // `audit_file.verdict` is the LAST of eleven top-level keys, so it is the fifth
  // scalar and the collapsed line never reaches it; at ~156 KB roughly 1% of the
  // payload clears the client's slice. Unreachable at BOTH levels.
  it("surfaces the audit verdict that was unreachable at both levels", () => {
    mount("findings", { verdict: "problems found", rule_findings: [] });
    expect(screen.getByText("problems found")).toBeTruthy();
  });

  // The line under the verdict is load-bearing, not a courtesy. This kind is
  // deliberately NOT `compliance`: badging a spreadsheet-integrity defect with
  // the building's verdict chip would tell a Passive House consultant that their
  // BUILDING fails a standard when what failed is their FILE.
  it("says the findings are about the file and not about the building", () => {
    mount("findings", { verdict: "sound", rule_findings: [] });
    expect(
      screen.getByText(
        "These are defects in the workbook itself. No standard is involved and none of this says the building fails.",
      ),
    ).toBeTruthy();
  });

  // The `rule_findings` carry a severity and a `fix_suggestion`, and the fix is
  // the thing a reader acts on. Severity-ordered, so the worst is first.
  //
  // THE SEVERITIES HERE ARE UPPERCASE BECAUSE THAT IS WHAT THE PRODUCER EMITS.
  // This test used to supply `"low"` / `"high"`, which `error_scanner.py` never
  // produces — it emits `"LOW"` / `"HIGH"` — so it passed against a rank table
  // keyed in lowercase while EVERY REAL FINDING hit the `?? 3` fallback and the
  // sort was a no-op in production. A fixture that supplies an input production
  // never supplies is how a green test describes a broken screen.
  it("orders findings by severity, in the case the backend actually emits", () => {
    mount("findings", {
      verdict: "problems found",
      rule_findings: [
        { id: "b", severity: "LOW", description: "a minor thing", fix_suggestion: "later" },
        { id: "a", severity: "HIGH", description: "a serious thing", fix_suggestion: "do this" },
      ],
    });
    const rendered = screen.getAllByText(/thing$/).map((n) => n.textContent);
    // The chip is part of the line, and that is the second half of the fix: a
    // correct sort the reader cannot SEE still leaves three visually identical
    // findings in a meaningful order nobody can perceive.
    expect(rendered).toEqual(["HIGHa serious thing", "LOWa minor thing"]);
    expect(screen.getByText("do this", { exact: false })).toBeTruthy();
  });

  it("ranks the lowercase spelling too, rather than dropping it to the floor", () => {
    // Defensive, not aspirational: `file_reading.py` ranks `HIGH/MEDIUM/LOW` and
    // this client had `high/medium/low`. Whichever way a producer spells it, the
    // rank has to be the same one — that is what `severityRank` upper-casing is
    // for, and it is asserted rather than assumed.
    mount("findings", {
      verdict: "problems found",
      rule_findings: [
        { id: "b", severity: "low", description: "a minor thing" },
        { id: "a", severity: "High", description: "a serious thing" },
      ],
    });
    expect(screen.getAllByText(/thing$/).map((n) => n.textContent)).toEqual([
      "HIGHa serious thing",
      "LOWa minor thing",
    ]);
  });
});

// ── five required fields that no view drew ────────────────────────────────────
//
// Each had ZERO hits in `web/src` before 2026-09-01, and each is a field the
// payload was already required to carry. The two that matter most are the ones
// about a write slot that BREAKS the workbook: CLAUDE.md records `Variants!G614`
// making PER "improve" by -99.06, and that number reached three real answers
// before anyone noticed. The platform measured it per file and per value the
// whole time — and told nobody.

describe("required fields the payload carried and no view drew", () => {
  it("names the write slot that breaks this workbook, in the options list", () => {
    // ROWS OF OBJECTS — the shape the schema declares. The first fixture used
    // bare strings, which is why the `[object Object]` defect passed its own test:
    // a fixture that is not the payload tests the fixture.
    mount("options", {
      options: ["a", "b"],
      breaking_slots: [{ coord: "Variants!G614", breaks_with: ["x"], note: "n" }],
    });
    expect(
      screen.getByText(
        "Write slot Variants!G614 is known to break this workbook. A component written there returns numbers that are not this building.",
      ),
    ).toBeTruthy();
  });

  it("names it again beside the numbers, on a recalculation", () => {
    // `slot_diagnosis.breaking`, which is what a recalc payload actually carries.
    // The first version of this test asserted `breaking_slots` — a key no recalc
    // payload has — so it passed over a branch that could never fire.
    mount("recalc", {
      baseline_outputs: {},
      exact_outputs: {},
      deltas: {},
      slot_diagnosis: { lever: "window_frame_component", breaking: ["Variants!G614"] },
    });
    expect(
      screen.getByText(
        "Write slot Variants!G614 breaks this workbook and was left unchanged. The numbers below were measured without it.",
      ),
    ).toBeTruthy();
  });

  it("shows the ranking the model was given and the reader was not", () => {
    mount("options", {
      options: ["quad krypton"],
      // Distinct values per column on purpose: the first fixture used 0.5 twice
      // and the assertion could not tell which cell it had found.
      ranked_by_u: [{ value: "quad krypton", ug: 0.53, g: 0.47 }],
    });
    expect(
      screen.getByText(
        "Ranked by U-value — the order the model was given, and until now the only one it had.",
      ),
    ).toBeTruthy();
    expect(screen.getByText("0.53", { selector: "td" })).toBeTruthy();
    expect(screen.getByText("0.47", { selector: "td" })).toBeTruthy();
  });

  it("draws only the columns this kind of component has", () => {
    // A glazing has Uf/Ug/g; a ventilation unit has HR efficiency. A fixed column
    // list would draw a column of em-dashes over whichever one this lever is not.
    mount("options", {
      options: ["a unit"],
      ranked_by_u: [{ value: "a unit", hr_efficiency: 0.85 }],
    });
    expect(screen.queryByText("Ug")).toBeNull();
    expect(screen.getByText("HR eff.")).toBeTruthy();
  });

  it("shows the standard's real name, not the enum it fell through to", () => {
    // The object is `additionalProperties: false` with `standard_name` required
    // and NO `label`, so the old expression always fell through: the reader saw
    // "enerphit" while the payload carried the workbook selector's own string.
    mount("compliance", {
      verdict: "pass",
      standard: "bodye_low_energy_building",
      selected_standard: { standard_name: "30-BODYE Low Energy Building" },
      criteria: [],
    });
    expect(screen.getByText("30-BODYE Low Energy Building")).toBeTruthy();
  });
});

// ── `run`: work that has started, which is not an answer ──────────────────────
//
// `search_design` is the first tool in the registry that does not answer. One
// exact recalculation is 30-56 s and a search needs six to twelve of them, so it
// starts a job and returns a handle. Its `started` and `running` payloads have no
// numbers in them at all — which is precisely why raw JSON was the wrong answer
// for it: nothing about `{state, job_id, will_measure: [...]}` reads as progress.

describe("run reaches its view and tells the three states apart", () => {
  it("run → RunView (declared by search_design)", () => {
    mount("run", { state: "started" });
    expect(screen.getByText("started")).toBeTruthy();
  });

  it("says a search is already under way rather than looking finished", () => {
    mount("run", { state: "running", job_id: "j1" });
    expect(screen.getByText("running")).toBeTruthy();
  });

  it("shows the target it is working to", () => {
    mount("run", {
      state: "started",
      asked: { kpi: "specific_heating_demand", limit: 15 },
    });
    expect(screen.getByText("specific_heating_demand under 15")).toBeTruthy();
  });

  it("shows what it will measure, so the reader knows what is being spent", () => {
    mount("run", {
      state: "started",
      will_measure: ["wall_insulation_thickness_mm", "n50"],
    });
    expect(
      screen.getByText("Will measure 2 levers, one exact recalculation each:"),
    ).toBeTruthy();
  });

  it("SHOWS what it refused to consider, and why", () => {
    // Not hidden. Two of the excluded levers change WHICH STANDARD the building
    // is judged against, and a consultant wants to see — without asking — that
    // the platform did not consider relabelling their building to meet a target.
    mount("run", {
      state: "started",
      excluded: {
        certification_standard: "writes Verification!T11 — changing it is not meeting it.",
      },
    });
    expect(screen.getByText("Not considered, and why:")).toBeTruthy();
    expect(screen.getByText(/writes Verification!T11/)).toBeTruthy();
  });

  it("renders the finished result", () => {
    mount("run", { state: "done", result: "wall +50 mm reaches 14.2" });
    expect(screen.getByText("finished")).toBeTruthy();
    expect(screen.getByText("wall +50 mm reaches 14.2")).toBeTruthy();
  });
});

// ── a malformed payload must not take down the bubble ─────────────────────────
//
// FOUND BY FUZZING, not by reading. Eleven views read an array out of the payload
// and eight of them did it as `(data.x as T[] | undefined) ?? []` — which admits
// an object or a string, and then `.map is not a function` throws through
// `AssistantBubble` and blanks the whole answer.
//
// `card` and `data` arrive from `JSON.parse` of a network stream and nothing
// between the socket and these components validates them. The three views added
// on 2026-09-01 guarded this from the start; the eight older ones did not, and
// three of them were caught by a fuzz that only covered three cards. The other
// five were the same bomb with nobody standing on it.

describe("no card crashes on a payload whose array is not an array", () => {
  const MALFORMED: unknown[] = [
    {}, [], "a string", 42, null,
    { steps: "not an array" },
    { options: { a: 1 } },
    { criteria: "pass" },
    { groups: 7 },
    { affected_kpis: "none" },
    { unknowns: {} },
    { not_writable: "n50" },
    { applied: 1 },
    { blocked: "nothing" },
    { write_targets: {} },
    { nodes: "Verification!I36" },
    { passages: { source: "x" } },
    { rule_findings: "none" },
    { will_measure: "n50" },
  ];

  const CARDS = ["kpis", "recalc", "plan", "options", "graph", "text",
                 "compliance", "cells", "passages", "findings", "run"];

  for (const card of CARDS) {
    for (const [i, data] of MALFORMED.entries()) {
      it(`${card} survives malformed payload #${i}`, () => {
        expect(() => mount(card, data)).not.toThrow();
      });
    }
  }
});


// ── what the second adversarial review found these cards were hiding ──────────
//
// Each of these is a field the producer emits, the reader needs, and the card
// dropped — in two cases fields that WERE visible in the raw JSON dump the card
// replaced. A view that shows less than the dump is a regression however much
// better it looks.

describe("the fields these cards were losing", () => {
  it("shows the `authority` warning on an platform-generated passage", () => {
    // Emitted ONLY when it is a warning, so its presence is the whole signal:
    // this passage is Platform prose ABOUT the standard, not the standard. The
    // producer's comment records why it exists — one generated summary of the
    // certification criteria was ranking second for EnerPHit queries, above the
    // real 131-page PDF. It sat at offset 566-1466 of the 2,000-character raw
    // dump, i.e. visible, until this card removed it.
    mount("passages", {
      passages: [
        {
          source: "Platform summary",
          text: "a paraphrase",
          licence: "platform-generated-summary",
          authority: "platform-generated — NOT the standard; prefer a passage carrying a *-licensed-internal licence for any threshold",
        },
      ],
    });
    expect(screen.getByText(/NOT the standard/)).toBeTruthy();
  });

  it("does not invent a warning where the producer emitted none", () => {
    mount("passages", {
      passages: [{ source: "BODYE", text: "the real thing", licence: "bodye-licensed-internal" }],
    });
    expect(screen.queryByText(/NOT the standard/)).toBeNull();
  });

  it("names the crashed cells, not only how many", () => {
    // "4 crashed cells" is a number a consultant cannot act on; `Ventilation!L32`
    // is. Both lists are REQUIRED fields of `audit_file`'s payload and the
    // backend's own model-facing render prints them.
    mount("findings", {
      verdict: "problems found",
      crashed: 2,
      crashed_cells: ["Ventilation!L32", "Annual!M20"],
      unresolved: 1,
      unresolved_names: ["Some_Name"],
      rule_findings: [],
    });
    expect(screen.getByText("Ventilation!L32")).toBeTruthy();
    expect(screen.getByText("Annual!M20")).toBeTruthy();
    expect(screen.getByText(/Some_Name/)).toBeTruthy();
  });

  it("shows `switched_off_by`, the field the dormant note tells the reader to check", () => {
    // The card rendered `dormant_note` verbatim — "Check `switched_off_by` before
    // judging which" — directly above a table whose columns did not include it.
    mount("cells", {
      cells: [
        { coordinate: "Heating!O45", value: 0, switched_off_by: "Verification!T11" },
      ],
    });
    expect(screen.getByText("Verification!T11")).toBeTruthy();
  });

  it("renders the disclaimer on a `run` card, which had it on no branch that reports numbers", () => {
    // The only branch that carried it was `started`, which reports nothing.
    // CLAUDE.md's hard guardrail is "everywhere it appears"; two sibling views in
    // this file carry a comment calling it a guardrail rather than a footer.
    mount("run", {
      state: "done",
      result: "{}",
      disclaimer: "Design-stage estimate from the uploaded workbook",
    });
    expect(screen.getByText(/Design-stage estimate/)).toBeTruthy();
  });
});


describe("one card's failure is one card's failure", () => {
  it("falls back to the raw payload instead of taking the conversation down", () => {
    // There was no error boundary anywhere in this app. A single throwing tool
    // view took the whole conversation with it — every other card, the answer,
    // the composer. Four new views landed over payload shapes this client does
    // not control, every one of them reading fields off `JSON.parse` of a
    // network stream, so this stopped being theoretical.
    //
    // The failure is forced through a getter that throws while the view reads
    // it, which is the real shape: a producer changed a field, a view read it
    // without a guard.
    const exploding: Record<string, unknown> = {};
    Object.defineProperty(exploding, "passages", {
      enumerable: true,
      get() {
        throw new Error("a producer changed this shape");
      },
    });

    const err = vi.spyOn(console, "error").mockImplementation(() => {});
    try {
      render(
        <I18nProvider>
          <ToolResultView card="passages" data={exploding} />
        </I18nProvider>,
      );
      // The fallback is the RAW PAYLOAD, which is exactly what these cards
      // replaced — a reader whose card cannot render still gets the data.
      expect(screen.getByText(/could not be drawn as a card/)).toBeTruthy();
      // And the throw is logged rather than swallowed: a card that throws is a
      // defect in this repository and the console is where it is found.
      expect(err).toHaveBeenCalled();
    } finally {
      err.mockRestore();
    }
  });

  it("renders normally when nothing throws", () => {
    render(
      <I18nProvider>
        <ToolResultView card="passages" data={{ passages: [{ source: "BODYE", text: "hello" }] }} />
      </I18nProvider>,
    );
    expect(screen.getByText("hello")).toBeTruthy();
    expect(screen.queryByText(/could not be drawn as a card/)).toBeNull();
  });
});


// ── round 3: what the adversarial review found in the round-2 fixes ──────────

describe("the fields the round-2 fixes still got wrong", () => {
  it("renders switched_off_by as coordinates, in the shape the producer emits", () => {
    // `derivation.py` builds this as a LIST OF DICTS and the output schema
    // REQUIRES that object shape. The generic cell renderer ended in `String(v)`,
    // so the real payload drew `[object Object]`. The test written beside the
    // fix passed because it supplied a bare string — an input no producer sends.
    mount("cells", {
      cells: [
        {
          coordinate: "Heating!O45",
          value: 0,
          switched_off_by: [
            {
              coordinate: "Cooling!D12",
              value: null,
              label: "Cooling system installed",
              named_range: "Kuehlung_Vorhanden",
              is_input: true,
            },
          ],
        },
      ],
    });
    expect(screen.getByText("Cooling!D12")).toBeTruthy();
    expect(screen.queryByText(/\[object Object\]/)).toBeNull();
  });

  it("does not add a switched_off_by column when every row's list is empty", () => {
    mount("cells", { cells: [{ coordinate: "Heating!O45", switched_off_by: [] }] });
    expect(screen.queryByText("Switched off by")).toBeNull();
  });

  it("says when the crashed-cell list is a SAMPLE of a larger count", () => {
    // The backend caps at 25 while the counts line prints the uncapped total, so
    // "400 crashed cells" over 25 coordinates reads as the whole set.
    mount("findings", {
      verdict: "problems found",
      crashed: 400,
      crashed_cells: ["Ventilation!L32", "Annual!M20"],
      rule_findings: [],
    });
    expect(screen.getByText(/showing 2 of 400/)).toBeTruthy();
  });

  it("shows no sample notice when the list IS the whole set", () => {
    mount("findings", {
      verdict: "problems found",
      crashed: 2,
      crashed_cells: ["Ventilation!L32", "Annual!M20"],
      rule_findings: [],
    });
    expect(screen.queryByText(/showing/)).toBeNull();
  });

  it("marks a search that DID NOT FINISH as its own state, not as done", () => {
    // It used to arrive as `done` with an empty `result`: a green "finished" chip
    // over a blank panel, which is the strongest "this worked" signal on screen
    // for a run that produced nothing.
    mount("run", { state: "failed", note: "the job failed", disclaimer: "d" });
    expect(screen.getByText("did not finish")).toBeTruthy();
  });
});

describe("the card boundary forgets", () => {
  it("recovers when the payload changes after a throw", () => {
    // Measured before the reset existed: rerendering the SAME position with a
    // healthy payload left `stillFallback = true`. Reachable in production —
    // `ToolActivity` keeps one instance per tool-call id while its `result` goes
    // from undefined to complete.
    const bad: Record<string, unknown> = {};
    Object.defineProperty(bad, "passages", {
      enumerable: true,
      get() {
        throw new Error("a producer changed this shape");
      },
    });
    const err = vi.spyOn(console, "error").mockImplementation(() => {});
    try {
      const view = render(
        <I18nProvider>
          <ToolResultView card="passages" data={bad} />
        </I18nProvider>,
      );
      expect(screen.getByText(/could not be drawn as a card/)).toBeTruthy();

      view.rerender(
        <I18nProvider>
          <ToolResultView card="passages" data={{ passages: [{ source: "BODYE", text: "hello" }] }} />
        </I18nProvider>,
      );
      expect(screen.getByText("hello")).toBeTruthy();
      expect(screen.queryByText(/could not be drawn as a card/)).toBeNull();
    } finally {
      err.mockRestore();
    }
  });
});

// ── submission: would a certifier accept this evidence? (F5.8) ───────────────
//
// `review_certification_submission` reached the reader as raw JSON, clipped at
// 2,000 characters. It was not a theoretical cost: `cert_review.review_submission`
// had begun ORDERING ITS OWN RETURN DICT around that clip, with a comment saying
// "the client slices the first 2,000 characters" and that with `requirements`
// first "the counts a reader needs to see (how many evidenced, how many missing)
// sat past the cut". A producer arranging its payload around a consumer's
// DEBUGGING FALLBACK is that fallback doing a job it was never meant to do.

const SUBMISSION = {
  summary: { evidenced: 6, defaulted: 1, missing: 3,
             not_evaluable_by_platform: 1, total: 11 },
  criteria_version: "BODYE Criteria v10c (20 Jan 2023, valid with PHPP 10)",
  certification_class_claimed: "Classic",
  requirements: [
    {
      id: "tfa",
      title: "Treated floor area (TFA / EBF) derivation",
      criterion_source: "v10c — TFA definition (PHPP Areas sheet)",
      status: "evidenced",
      detail: "TFA = 156.4 m2, derived by PHPP's standard room-by-room method.",
      evidence: [{ coordinate: "Areas!G10", value: 156.4, label: "TFA" }],
    },
    {
      id: "psi",
      title: "Thermal bridges",
      criterion_source: "ISO 10211",
      status: "not_evaluable_by_platform",
      detail: "Psi values require a 2D/3D solver.",
      evidence: [],
    },
    {
      id: "n50",
      title: "Airtightness test result",
      status: "missing",
      detail: "No blower-door result is recorded.",
      evidence: [],
    },
  ],
  disclaimer: "A design-stage figure from the uploaded model, not a certification.",
};

describe("the submission card", () => {
  it("leads with the four counts, before eleven requirements", () => {
    const { container } = mount("submission", SUBMISSION);
    const text = container.textContent ?? "";
    for (const n of ["6", "1", "3"]) expect(text).toContain(n);
    expect(text).toContain("evidenced");
    expect(text).toContain("missing");
  });

  it("keeps `not evaluable here` apart from `missing`", () => {
    // THE ONE GUARDRAIL. There is no certifier-accepted psi solver embeddable
    // here, so rendering that requirement beside the missing ones would promise
    // work nobody can do. The tones differ and the sentence is said out loud.
    mount("submission", SUBMISSION);
    expect(screen.getByText(/not a gap this platform can close/i)).toBeTruthy();
  });

  it("makes each piece of evidence a cell the reader can open", () => {
    // "evidenced" as a fact rather than as a word.
    const clicks: string[] = [];
    mount("submission", SUBMISSION, (c) => clicks.push(c));
    const cell = screen.getByRole("button", { name: "Areas!G10" });
    cell.click();
    expect(clicks).toEqual(["Areas!G10"]);
  });

  it("names the criteria version and renders the disclaimer", () => {
    // A gap list judged against an unnamed version of the criteria is not a gap
    // list. Both are guardrails, not footers.
    const { container } = mount("submission", SUBMISSION);
    expect(container.textContent).toContain("v10c");
    expect(screen.getByText(/not a certification/)).toBeTruthy();
  });

  it("does not print a count the server did not state", () => {
    // ANTI-VACUITY, and the same rule `integrityFlags` states: an absent key is
    // not a zero. `summary` carries all four today, so a view that read a
    // missing one as 0 would look right until the day one is dropped.
    const { container } = mount("submission", { ...SUBMISSION, summary: { evidenced: 2 } });
    const text = container.textContent ?? "";
    expect(text).toContain("2 evidenced");
    expect(text).not.toContain("0 missing");
  });

  it("says so rather than rendering an empty list", () => {
    const { container } = mount("submission", { summary: {}, requirements: [] });
    expect(container.textContent).toContain("No requirement was evaluated");
  });
});
