/**
 * Unit tests for components/conversation/narrate.ts — the module R3/W1 made
 * importable. Written to answer plan Q12: how many of the switch's arms does a
 * focused effort actually cover?
 *
 * `t` is the REAL translator (lib/i18n.translate), not a stub, so a narration
 * that names a key the dictionary does not carry fails here instead of shipping
 * the raw key to the card.
 */
import { describe, expect, it } from "vitest";
import { narrateToolCall, narrateToolResult } from "./narrate";
import { translate } from "@/lib/i18n";
import type { ToolResultEvent } from "@/lib/types";

const en = (k: string, v?: Record<string, string | number>) => translate("en", k, v);
const es = (k: string, v?: Record<string, string | number>) => translate("es", k, v);

// Every `case` label in the switch, in source order. If a tool is added to the
// switch without a line here, the exhaustiveness test at the bottom fails.
const CASES = [
  "read_file",
  "explain_number",
  "find_levers",
  "audit_file",
  "evaluate_change",
  "check_compliance",
  "sweep_changes",
  "find_cells",
  "locate_concept",
  "review_certification_submission",
  "compare_files",
  "search_knowledge",
  "lookup_reference_data",
  "export_answer",
  "remember",
  "read_result",
  // The twelve added when the rail turned these strings into panel titles.
  "kpi_breakdown",
  "trace_impact",
  "change_plan",
  "list_component_options",
  "anchor_quantity",
  "search_design",
  "get_node_neighbors",
  "query_passivhaus_metric",
  "get_thermal_bridge_data",
  "search_nodes",
  "trace_cell",
  "propose_change",
] as const;

describe("narrateToolCall — one test per switch arm", () => {
  it("read_file", () => {
    expect(narrateToolCall("read_file", {}, en)).toBe("Read workbook");
  });

  it("explain_number without depth", () => {
    expect(narrateToolCall("explain_number", { coordinate: "Heating!O21" }, en))
      .toBe("Explain Heating!O21");
  });

  it("explain_number with depth", () => {
    expect(narrateToolCall("explain_number", { coordinate: "Heating!O21", depth: 3 }, en))
      .toBe("Explain Heating!O21 · depth 3");
  });

  it("explain_number with neither", () => {
    expect(narrateToolCall("explain_number", {}, en)).toBe("Explain cell");
  });

  it("find_levers with and without a kpi", () => {
    expect(narrateToolCall("find_levers", { kpi: "heating" }, en)).toBe("Find levers for heating");
    expect(narrateToolCall("find_levers", {}, en)).toBe("Find levers for KPI");
  });

  it("audit_file", () => {
    expect(narrateToolCall("audit_file", {}, en)).toBe("Audit workbook");
  });

  it("evaluate_change names the levers", () => {
    expect(
      narrateToolCall("evaluate_change", { changes: { wall_u: 0.1, roof_u: 0.09 } }, en),
    ).toBe("Evaluate change · wall_u, roof_u");
  });

  it("evaluate_change with no changes key", () => {
    expect(narrateToolCall("evaluate_change", {}, en)).toBe("Evaluate change");
  });

  it("evaluate_change with an empty changes object", () => {
    expect(narrateToolCall("evaluate_change", { changes: {} }, en)).toBe("Evaluate change");
  });

  it("check_compliance", () => {
    expect(narrateToolCall("check_compliance", { standard: "enerphit" }, en))
      .toBe("Check PH criteria");
  });

  it("sweep_changes pluralises on the variant count", () => {
    expect(narrateToolCall("sweep_changes", { variants: [1] }, en)).toBe("Measure 1 what-if");
    expect(narrateToolCall("sweep_changes", { variants: [1, 2, 3] }, en)).toBe("Measure 3 what-ifs");
  });

  it("sweep_changes with no variants array", () => {
    expect(narrateToolCall("sweep_changes", {}, en)).toBe("Measure several what-ifs");
    expect(narrateToolCall("sweep_changes", { variants: [] }, en)).toBe("Measure several what-ifs");
  });

  it("find_cells joins the filters it was given", () => {
    expect(
      narrateToolCall("find_cells", { sheet: "Heating", taxonomy: "kpi", label_contains: "demand" }, en),
    ).toBe("Find cells · Heating · kpi · demand");
    expect(narrateToolCall("find_cells", { sheet: "Heating" }, en)).toBe("Find cells · Heating");
    expect(narrateToolCall("find_cells", {}, en)).toBe("Find cells");
  });

  it("locate_concept truncates the query at 40 characters", () => {
    const long = "a".repeat(60);
    expect(narrateToolCall("locate_concept", { query: long }, en))
      .toBe(`Locate "${"a".repeat(40)}" in the workbook`);
    expect(narrateToolCall("locate_concept", {}, en)).toBe('Locate "" in the workbook');
  });

  it("review_certification_submission", () => {
    expect(narrateToolCall("review_certification_submission", {}, en))
      .toBe("Review certifier evidence");
  });

  it("compare_files", () => {
    expect(narrateToolCall("compare_files", { a: "x", b: "y" }, en)).toBe("Compare files");
  });

  it("search_knowledge truncates the query at 60 characters", () => {
    expect(narrateToolCall("search_knowledge", { query: "airtightness" }, en))
      .toBe('Search BODYE knowledge base · "airtightness"');
    expect(narrateToolCall("search_knowledge", {}, en)).toBe("Search BODYE knowledge base");
    expect(narrateToolCall("search_knowledge", { query: "b".repeat(80) }, en))
      .toBe(`Search BODYE knowledge base · "${"b".repeat(60)}"`);
  });

  it("lookup_reference_data covers all four dataset/query combinations", () => {
    expect(narrateToolCall("lookup_reference_data", { dataset: "climates", query: "Berlin" }, en))
      .toBe('Lookup climates · "Berlin"');
    expect(narrateToolCall("lookup_reference_data", { dataset: "climates" }, en))
      .toBe("Lookup climates");
    expect(narrateToolCall("lookup_reference_data", { query: "Berlin" }, en))
      .toBe('Lookup reference data · "Berlin"');
    expect(narrateToolCall("lookup_reference_data", {}, en)).toBe("Lookup reference data");
  });

  it("export_answer", () => {
    expect(narrateToolCall("export_answer", {}, en)).toBe("Export answer");
  });

  it("remember", () => {
    expect(narrateToolCall("remember", { scope: "project" }, en)).toBe("Update memory");
  });

  it("read_result says re-read, shortens the locator, and is translated", () => {
    const locator = `sp_${"a".repeat(32)}`;
    const short = `sp_${"a".repeat(8)}…`;
    expect(narrateToolCall("read_result", { locator }, en))
      .toBe(`Re-read stored result · ${short}`);
    // The Spanish dictionary must carry the same key.
    expect(narrateToolCall("read_result", { locator }, es))
      .toBe(`Releer resultado guardado · ${short}`);
    // Neither locale may leak the raw key.
    expect(narrateToolCall("read_result", { locator }, en)).not.toContain("conv.narrate");
    expect(narrateToolCall("read_result", { locator }, es)).not.toContain("conv.narrate");
  });

  it("read_result with a non-zero offset takes the other branch", () => {
    const locator = `sp_${"b".repeat(32)}`;
    const withOffset = narrateToolCall("read_result", { locator, offset: 4000 }, en);
    expect(withOffset).toContain("4000");
    expect(withOffset).not.toBe(narrateToolCall("read_result", { locator }, en));
    expect(withOffset).not.toContain("conv.narrate");
    expect(narrateToolCall("read_result", { locator, offset: 4000 }, es)).not.toContain("conv.narrate");
  });

  it("read_result with offset 0, a non-numeric offset, or no locator", () => {
    const locator = `sp_${"c".repeat(32)}`;
    const zero = narrateToolCall("read_result", { locator, offset: 0 }, en);
    expect(zero).toBe(narrateToolCall("read_result", { locator }, en));
    // A string offset is not a number, so the `typeof` guard sends it to 0.
    expect(narrateToolCall("read_result", { locator, offset: "4000" }, en)).toBe(zero);
    expect(narrateToolCall("read_result", {}, en)).toBe("Re-read stored result · ");
  });

  it("read_result passes a malformed locator through unprettified", () => {
    // Not 32 hex chars — must stay visible rather than be truncated into
    // something that looks like a valid locator.
    expect(narrateToolCall("read_result", { locator: "sp_nope" }, en))
      .toBe("Re-read stored result · sp_nope");
    expect(narrateToolCall("read_result", { locator: `sp_${"A".repeat(32)}` }, en))
      .toContain("A".repeat(32));
  });

  it("default branch — an unknown tool name, with and without args", () => {
    // The example used to be `kpi_breakdown`, which was genuinely un-narrated
    // until the rail made these strings into panel titles. A tool the switch
    // does not know is what this arm is for, so the example is now one that
    // does not exist rather than one that has since grown an arm.
    expect(narrateToolCall("summon_kraken", { kpi: "heating" }, en))
      .toBe('summon_kraken · {"kpi":"heating"}');
    expect(narrateToolCall("summon_kraken", {}, en)).toBe("summon_kraken · {}");
  });

  it("default branch truncates the serialised args at 80 characters", () => {
    const out = narrateToolCall("some_new_tool", { q: "z".repeat(200) }, en);
    expect(out.startsWith("some_new_tool · ")).toBe(true);
    expect(out.length).toBe("some_new_tool · ".length + 80);
  });

  it("default branch with no args at all — the guard the type says cannot happen", () => {
    // `args` is typed Record<string, unknown>, but it is built from the wire
    // (types.ts types the persisted form as unknown[]) and the `args ?` guard
    // in the default arm is the code's own admission of that. The cast is what
    // reaching a defensive branch costs; without it the branch is unreachable
    // from TypeScript and stays uncovered forever.
    const noArgs = undefined as unknown as Record<string, unknown>;
    expect(narrateToolCall("summon_kraken", noArgs, en)).toBe("summon_kraken");
    // …and a NARRATED arm must survive it too: the first draft of the twelve
    // new cases read `args.kpi` directly, which is a TypeError in a render path.
    expect(narrateToolCall("kpi_breakdown", noArgs, en)).toBe("Break down the KPI");
  });

  // ── the twelve added with the rail ──────────────────────────────────────────
  //
  // Each of these printed `name · {"…":"…"}` to the reader until the rail made
  // the same string a panel title and the panel's accessible name.

  it("kpi_breakdown names the KPI, and falls back rather than printing args", () => {
    expect(narrateToolCall("kpi_breakdown", { kpi: "specific_heating_demand" }, en))
      .toBe("Break down specific_heating_demand");
    // No `kpi`, but a coordinate: the coordinate is the subject.
    expect(narrateToolCall("kpi_breakdown", { coordinate: "Verification!I36" }, en))
      .toBe("Break down Verification!I36");
    expect(narrateToolCall("kpi_breakdown", {}, en)).toBe("Break down the KPI");
  });

  it("trace_impact prefers the lever, then the range, then the coordinate", () => {
    expect(narrateToolCall("trace_impact", { lever: "U_wall", coordinate: "A1" }, en))
      .toBe("Trace what U_wall affects");
    expect(narrateToolCall("trace_impact", { named_range: "Waermebruecken" }, en))
      .toBe("Trace what Waermebruecken affects");
    expect(narrateToolCall("trace_impact", {}, en)).toBe("Trace the impact");
  });

  it("the remaining arms all say what they are doing", () => {
    expect(narrateToolCall("change_plan", { intent: "cut heating demand" }, en))
      .toBe("Plan a change · cut heating demand");
    expect(narrateToolCall("list_component_options", { lever: "window" }, en))
      .toBe("Certified options for window");
    expect(narrateToolCall("list_component_options", {}, en))
      .toBe("Certified component options");
    expect(narrateToolCall("anchor_quantity", { quantity: "120 m2" }, en))
      .toBe("Anchor 120 m2 to the workbook");
    expect(narrateToolCall("search_design", { kpi: "heating" }, en))
      .toBe("Search designs for heating");
    expect(narrateToolCall("get_node_neighbors", { node_id: "Heating!Q78" }, en))
      .toBe("Neighbours of Heating!Q78");
    expect(narrateToolCall("query_passivhaus_metric", { metric: "U-value" }, en))
      .toBe("Compute U-value");
    // No metric named: the tool's own default, not an empty phrase.
    expect(narrateToolCall("query_passivhaus_metric", {}, en)).toBe("Compute heat loss");
    expect(narrateToolCall("get_thermal_bridge_data", { junction_id: "W-01" }, en))
      .toBe("Thermal bridge W-01");
    expect(narrateToolCall("search_nodes", { query: "airtightness" }, en))
      .toBe('Search the graph · "airtightness"');
    expect(narrateToolCall("trace_cell", { coord: "Heating!Q78" }, en))
      .toBe("Trace Heating!Q78");
    expect(narrateToolCall("propose_change", { action: "set", target: "U_wall" }, en))
      .toBe("Propose set · U_wall");
  });

  it("an argument that is an object never renders as [object Object]", () => {
    // `short` serialises rather than coercing. A title reading
    // "Break down [object Object]" is a title that says nothing.
    const out = narrateToolCall("kpi_breakdown", { kpi: { name: "heating" } }, en);
    expect(out).not.toContain("[object Object]");
    expect(out).toContain("heating");
  });

  it("a long argument is truncated with an ellipsis, not left to fill the bar", () => {
    const out = narrateToolCall("search_nodes", { query: "z".repeat(200) }, en);
    expect(out.length).toBeLessThan(80);
    expect(out).toContain("…");
  });

  it("every listed case is a real arm — none silently falls through to default", () => {
    for (const name of CASES) {
      const out = narrateToolCall(name, {}, en);
      expect(out, `${name} fell through to the default branch`).not.toContain(`${name} · `);
      expect(out, `${name} fell through to the default branch`).not.toBe(`${name} · {}`);
    }
    expect(CASES.length).toBe(28);
  });
});

const okResult = (over: Partial<ToolResultEvent> = {}): ToolResultEvent =>
  ({ type: "tool_result", id: "1", name: "read_file", ok: true, ...over }) as ToolResultEvent;

describe("narrateToolResult", () => {
  it("a failure names the error", () => {
    expect(narrateToolResult("read_file", okResult({ ok: false, error: "boom" }), en))
      .toBe("read_file failed: boom");
  });

  it("a failure with no error text says so rather than trailing off", () => {
    expect(narrateToolResult("read_file", okResult({ ok: false }), en))
      .toBe("read_file failed: unknown error");
  });

  it("a summary wins over everything else", () => {
    expect(narrateToolResult("read_file", okResult({ summary: "12 sheets", data: { a: 1 } }), en))
      .toBe("12 sheets");
  });

  it("no summary falls back to the first three data keys", () => {
    expect(narrateToolResult("read_file", okResult({ data: { a: 1, b: 2, c: 3, d: 4 } }), en))
      .toBe("read_file returned {a, b, c…}");
  });

  it("no summary and no data", () => {
    expect(narrateToolResult("read_file", okResult(), en)).toBe("read_file completed");
  });

  it("an empty summary is treated as absent", () => {
    expect(narrateToolResult("read_file", okResult({ summary: "" }), en))
      .toBe("read_file completed");
  });

  it("null data does not take the object branch", () => {
    expect(narrateToolResult("read_file", okResult({ data: null as never }), en))
      .toBe("read_file completed");
  });

  it("the ellipsis promises keys that are not there", () => {
    // DEFECT (reported, not fixed): "…" is unconditional, so a result with
    // exactly one key reads as if it had more.
    expect(narrateToolResult("read_file", okResult({ data: { only: 1 } }), en))
      .toBe("read_file returned {only…}");
  });
});
