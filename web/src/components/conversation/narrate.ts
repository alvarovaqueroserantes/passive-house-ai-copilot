/**
 * Tool narration — real nouns out of the real args, never a generic "Analyzing…".
 *
 * Moved verbatim out of components/Conversation.tsx (R3/W1).
 *
 * TWO backend gates read THIS FILE AS SOURCE TEXT rather than executing it —
 * ai-svc/tests/test_wiring_invariants.py checks every arg the narration reads
 * against the tool schema, and ai-svc/tests/test_wave2_wiring.py checks that
 * every switch label names a real executor. Both find the narration by
 * searching for its declaration, and the second one slices between the two
 * declarations below. So: do not restate those declaration lines anywhere in
 * this file, comments included — a doc comment that quotes one IS the first
 * match, and both gates then read the comment instead of the code. (Measured:
 * they did, on the first draft of this header.)
 */
"use client";
import type { ToolResultEvent } from "@/lib/types";

// ── Tool narration ────────────────────────────────────────────────────────────

/** The translator `useI18n()` hands out, taken as a parameter so that
 *  `narrateToolCall` stays a plain function (it is called from a component and
 *  is unit-readable as source, which `tests/test_wave2_wiring.py` relies on). */
type Translate = (key: string, vars?: Record<string, string | number>) => string;

/** `sp_` + 32 hex is 35 characters and carries no meaning to a reader. `sp_`
 *  plus the first 8 hex digits is 11 characters and is enough to tell two
 *  locators apart within one turn, which is all this card needs it for — the
 *  full value is kept in the element's `title`. Anything that is NOT a locator
 *  is passed through unchanged, so a malformed argument stays visible rather
 *  than being silently prettified into something that looks valid. */
function shortLocator(raw: unknown): string {
  const s = String(raw ?? "");
  return /^sp_[0-9a-f]{32}$/.test(s) ? `${s.slice(0, 11)}…` : s;
}

export function narrateToolCall(
  name: string,
  args: Record<string, unknown>,
  t: Translate,
): string {
  // Use real nouns from the actual args — never generic "Analyzing…"
  //
  // THE MIXED STATE IS GONE (F5.4). Fifteen of these arms predated `useI18n`
  // and were English literals in both locales — on strings that the rail turned
  // into PANEL TITLES and accessible names, so English is what a Spanish
  // reader's screen reader announced. Every arm goes through `t` now, and the
  // English dictionary values are byte-identical to the literals they replaced,
  // which is why `narrate.test.ts` — one assertion per arm, against the real
  // translator — passes unchanged and is the proof of it.
  /** The arguments, never undefined. See the note on the twelve cases below. */
  const a: Record<string, unknown> = args ?? {};

  switch (name) {
    // Only narrate args the tool's schema can actually deliver. These once read
    // args.sheet / args.named_range / args.mode / args.standard — none of which
    // exist on any schema, so every one of them silently fell through to the
    // generic branch and the specificity was decorative.
    case "read_file":
      return t("conv.narrateReadFile");
    case "explain_number":
      return args.depth
        ? t("conv.narrateExplainNumberDepth", {
            coord: String(a.coordinate ?? t("conv.narrateExplainNumberCell")),
            depth: String(args.depth),
          })
        : t("conv.narrateExplainNumber", {
            coord: String(a.coordinate ?? t("conv.narrateExplainNumberCell")),
          });
    case "find_levers":
      return t("conv.narrateFindLevers", { kpi: String(args.kpi ?? t("conv.narrateFindLeversBare")) });
    case "audit_file":
      return t("conv.narrateAuditFile");
    case "evaluate_change": {
      const levers = Object.keys((args.changes as Record<string, unknown>) ?? {});
      return levers.length
        ? t("conv.narrateEvaluateChange", { levers: levers.join(", ") })
        : t("conv.narrateEvaluateChangeBare");
    }
    case "check_compliance":
      return t("conv.narrateCheckCompliance");
    case "sweep_changes": {
      const n = Array.isArray(args.variants) ? args.variants.length : 0;
      if (n === 0) return t("conv.narrateSweepSeveral");
      return n === 1 ? t("conv.narrateSweepOne") : t("conv.narrateSweepMany", { n });
    }
    case "find_cells": {
      const f = [args.sheet, args.taxonomy, args.label_contains].filter(Boolean).join(" · ");
      return f ? t("conv.narrateFindCells", { filter: f }) : t("conv.narrateFindCellsBare");
    }
    case "locate_concept":
      return t("conv.narrateLocateConcept", { query: String(args.query ?? "").slice(0, 40) });
    case "review_certification_submission":
      return t("conv.narrateReviewCertification");
    case "compare_files":
      return t("conv.narrateCompareFiles");
    case "search_knowledge":
      return args.query
        ? t("conv.narrateSearchKnowledge", { query: String(args.query).slice(0, 60) })
        : t("conv.narrateSearchKnowledgeBare");
    case "lookup_reference_data":
      return args.query
        ? t("conv.narrateLookupReferenceQuery", {
            dataset: String(args.dataset ?? t("conv.narrateLookupReferenceBare")),
            query: String(args.query).slice(0, 40),
          })
        : t("conv.narrateLookupReference", {
            dataset: String(args.dataset ?? t("conv.narrateLookupReferenceBare")),
          });
    case "export_answer":
      return t("conv.narrateExportAnswer");
    case "remember":
      return t("conv.narrateRemember");
    // The 27th tool (Wave 2 / T3). It is the only one on this surface that
    // measures nothing: it re-opens the stored text of an EARLIER result that
    // was too big to fit in its payload. The card says "re-read", not "read",
    // because a reader who sees a second `read_file`-shaped line assumes a
    // second measurement — and a re-read mints no new citable id, so there is
    // no second measurement to assume.
    case "read_result": {
      const offset = typeof args.offset === "number" ? args.offset : 0;
      const locator = shortLocator(args.locator);
      return offset > 0
        ? t("conv.narrateReadResultFrom", { locator, offset })
        : t("conv.narrateReadResult", { locator });
    }

    // ── The twelve that used to fall through ───────────────────────────────────
    //
    // Every one of these printed `name · {"kpi":"specific_heating_demand",…}`
    // — the raw argument object, sliced at 80 characters — to a reader looking
    // at a certified number. Twelve of the catalogue's twenty-eight tools.
    //
    // It became worth fixing when the rail landed: the same string is now a
    // PANEL TITLE and the panel's accessible name, so a JSON blob is what a
    // screen reader announces when the artefact opens.
    //
    // All of these go through `t`, en and es, per the rule above.
    //
    // Each reads through `a`, not `args`. `narrate.test.ts` pins that `args`
    // can arrive `undefined` — the wire types the persisted form as `unknown[]`
    // and the default arm's own `args ?` guard is the code admitting it — and
    // the first draft of these cases dereferenced it directly, which is a
    // TypeError in a render path. The default arm keeps reading `args` so its
    // "no args at all" behaviour stays byte-identical.
    case "kpi_breakdown": {
      const what = a.kpi ?? a.coordinate;
      return what
        ? t("conv.narrateKpiBreakdown", { kpi: short(what) })
        : t("conv.narrateKpiBreakdownBare");
    }
    case "trace_impact": {
      const what = a.lever ?? a.named_range ?? a.coordinate;
      return what
        ? t("conv.narrateTraceImpact", { target: short(what) })
        : t("conv.narrateTraceImpactBare");
    }
    case "change_plan":
      return t("conv.narrateChangePlan", { intent: short(a.intent, 60) });
    case "list_component_options": {
      const what = a.lever ?? a.coordinate;
      return what
        ? t("conv.narrateComponentOptions", { lever: short(what) })
        : t("conv.narrateComponentOptionsBare");
    }
    case "anchor_quantity":
      return t("conv.narrateAnchorQuantity", { quantity: short(a.quantity, 50) });
    case "search_design":
      return t("conv.narrateSearchDesign", { kpi: short(a.kpi) });
    case "get_node_neighbors":
      return t("conv.narrateNodeNeighbors", { node: short(a.node_id) });
    case "query_passivhaus_metric":
      return t("conv.narratePhMetric", { metric: short(a.metric ?? "heat loss") });
    case "get_thermal_bridge_data":
      return t("conv.narrateThermalBridge", { junction: short(a.junction_id) });
    case "search_nodes":
      return t("conv.narrateSearchNodes", { query: short(a.query, 50) });
    case "trace_cell":
      return t("conv.narrateTraceCell", { coord: short(a.coord) });
    case "propose_change":
      return t("conv.narrateProposeChange", {
        action: short(a.action, 20),
        target: short(a.target),
      });

    default:
      return `${name}${args ? ` · ${JSON.stringify(args).slice(0, 80)}` : ""}`;
  }
}

/** One argument, as a short readable noun. Never `[object Object]`. */
function short(v: unknown, max = 40): string {
  if (v == null) return "";
  const s = typeof v === "string" ? v : typeof v === "object" ? JSON.stringify(v) : String(v);
  return s.length > max ? `${s.slice(0, max - 1)}…` : s;
}

export function narrateToolResult(
  name: string,
  result: ToolResultEvent,
  t: Translate,
): string {
  if (!result.ok) {
    return t("conv.narrateResultFailed",
             { name, error: result.error ?? t("conv.narrateResultUnknownError") });
  }
  const summary = result.summary;
  if (summary) return summary;
  // Fallback: use data keys for a real description
  if (result.data && typeof result.data === "object") {
    const keys = Object.keys(result.data as object).slice(0, 3).join(", ");
    return t("conv.narrateResultKeys", { name, keys });
  }
  return t("conv.narrateResultDone", { name });
}
