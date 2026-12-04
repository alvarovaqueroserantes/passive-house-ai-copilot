/**
 * One answer, as a self-contained HTML document the reader can keep.
 *
 * WHAT THIS REPLACES
 * ==================
 *
 * `export_answer` is a registered tool the model can call, and it has failed
 * 100% of its calls since the rebuild. Measured 2026-09-01:
 *
 *     export_answer({}, {})                                   -> "Nothing to export."
 *     export_answer({"kpis": {"specific_heating_demand": …}})  -> "Report generation
 *                                                                 failed: 'specific_
 *                                                                 heating_demand_kwh_m2'"
 *
 * Two independent causes, and neither is rot. `ctx["last_exact_outputs"]` is
 * written by NOTHING — the only other mention in the tree is a test that supplies
 * it as a fixture, so the test proves the mechanism works by providing the one
 * input production never provides. And `app/report.py` is a CORRECT renderer with
 * a live caller (`main.py` calls it on `app/engine.py`'s output, which does carry
 * `specific_heating_demand_kwh_m2` and `certification{…}`); the defect is that
 * `export_answer` pipes a PHPP tool payload into the ISO-52016 engine's renderer.
 * A producer mismatch, not a decayed renderer.
 *
 * WHY THIS IS CLIENT-SIDE, AND WHY THAT IS NOT A SHORTCUT
 * ------------------------------------------------------
 *
 * The server cannot reconstruct what the screen numbered. `main.py:2500` persists
 * `tool_calls`, `reasoning`, `tokens` and `ledger` — never `tool_result` — so the
 * first half of `evidenceForTurn`'s input does not exist on the server at all. A
 * server-side renderer would build its index from the ledger alone and produce a
 * document whose `[3]` was a different ref from the screen's `[3]`, silently.
 *
 * So: no new route in v1. The document is rendered from the exact `Turn` object
 * the screen holds, through the same `evidenceForTurn` the bubble uses and the
 * same `classifyCitation` the inline chips use. If a v2 ever stores these, the
 * client posts the bytes it already rendered and the server re-serves them — one
 * renderer, always.
 *
 * WHAT THE DOCUMENT SAYS, AND WHY EACH PART IS THERE
 * -------------------------------------------------
 *
 * A provenance header (which brains answered, and when), the prose with every
 * bracket resolved exactly as on screen, the evidence table with a fifth column
 * the screen does not show — the `ref_id` itself, so a number in a document that
 * has left the building can still be traced — and the disclaimer.
 */
import type { EvidenceRef, MaterialClaim } from "./types";
import type { Locale } from "./i18n";
import {
  claimAuthorityLabel, claimLimitExactness, claimProvenance, publicationText, publicationView,
  type PublicationView,
} from "./material-publication";
import { materialLiteral, materialSegments } from "./material-markdown";
import type { Turn } from "@/components/conversation/turn-model";
import { evidenceForTurn } from "@/components/conversation/evidence-order";
import { isBodyEConstantLimit } from "./lanes";
import { formatEvidenceValue } from "@/components/EvidenceTable";
import {
  CITATION_TOKEN_RE,
  classifyCitation,
} from "@/components/conversation/citation-parse";

export interface ExportMeta {
  conversationTitle: string;
  conversationId: string;
  turnId: string;
  /** Whether `turnId` is the id the SERVER minted (`Turn.serverTurnId`) or the
   *  client-side UUID that stands in before `done` arrives. A document that
   *  presents the second as provenance is presenting a number that resolves to
   *  nothing — not `/ops/turns`, not a log line, not a support request. */
  turnIdIsServerSide?: boolean;
  exportedAt: string;
  locale: string;
  /** Every visible string, so the document speaks the reader's language. */
  t: (key: string, vars?: Record<string, string | number>) => string;
}

/** HTML-escape. Applied to EVERY interpolation without exception.
 *
 *  The answer text is model output and the evidence labels come from a workbook a
 *  customer uploaded — a sheet named `<script>` is a legal sheet name. This
 *  document is opened in a browser, so an unescaped interpolation here is a
 *  scripting hole in a file the reader was told was a record. */
function esc(v: unknown): string {
  return String(v ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

/** The prose, with every bracket resolved exactly as the screen resolved it.
 *
 *  Same tokenizer, same classifier, same precedence — imported, never
 *  reimplemented. A second implementation would agree on the easy cases and
 *  disagree on the one that matters: `scrub` is checked before the ledger, so a
 *  fabricated citation stays visibly fabricated in the saved file. A document
 *  that quietly upgraded `[!]` to a verified chip would be the worst artefact
 *  this platform could produce. */
function renderProse(text: string, refIndex: Map<string, number>,
                     ledger: Map<string, EvidenceRef> | undefined, material = false): string {
  const segments = material ? materialSegments(text)
    : text.split(CITATION_TOKEN_RE).map((part) => ({ text: part, citation: true }));
  return segments
    .map(({ text: part, citation }) => {
      if (material && !citation) return esc(materialLiteral(part));
      if (!part.startsWith("[") || !part.endsWith("]")) return esc(part);
      const inner = part.slice(1, -1);
      const c = classifyCitation(inner, ledger);
      switch (c.kind) {
        case "scrub":
          return '<span class="fab" title="Fabricated citation">[!]</span>';
        case "ref": {
          const n = refIndex.get(c.ref!.ref_id);
          return `<span class="cite">[${n ?? "?"}]</span>`;
        }
        case "unknown":
          return '<span class="unk">[?]</span>';
        case "coord":
          return `<span class="coord">[${esc((c.coords ?? []).join(", "))}]</span>`;
        default:
          return esc(part);
      }
    })
    .join("");
}

function renderEvidence(
  refs: EvidenceRef[],
  t: ExportMeta["t"],
  locale: Locale,
): string {
  if (refs.length === 0) return "";
  const rows = refs
    .map((r, i) => {
      // The SCREEN's formatter, imported. `String(r.value)` printed
      // `[object Object]` for every structured ref — `element_u`,
      // `diff_workbooks` — in the one place the number has to survive
      // leaving the building.
      // `meta.locale`, so a SAVED answer prints its numbers the way the screen
      // did. A document whose figures are formatted differently from the page
      // it was exported from is a document that invites a second opinion about
      // which one is right.
      const value = r.value == null ? "" : formatEvidenceValue(r.value, locale);
      // WHERE this ref points, by kind. `EvidenceRef` is a discriminated union
      // in all but name — a `cell` carries `coordinate`, a `passage` carries
      // `document`/`section`, a `record` carries `dataset`/`record_id` — so this
      // reads the declared optional fields in that order rather than casting the
      // ref to a bag of strings. The cast was the first draft and TypeScript
      // rejected it, correctly: the union has no index signature precisely so a
      // field that does not exist cannot be read by accident.
      const where = r.coordinate
        ?? [r.document, r.section].filter(Boolean).join(" § ");
      // The lane token, and for a Passive House constant the word the screen
      // shows beside it: `reference_data` alone reads as a BODYE dataset's figure.
      const lane = isBodyEConstantLimit(r) ? `${r.lane} · ${t("evidence.bodyEConstant.badge")}` : r.lane;
      return `<tr><td class="n">${i + 1}</td><td>${esc(lane)}</td>` +
        `<td>${esc(r.label ?? "")}</td>` +
        `<td>${esc(value)}</td><td>${esc(where)}</td>` +
        `<td class="mono">${esc(r.ref_id)}</td></tr>`;
    })
    .join("");
  return `<h2>${esc(t("export.evidence"))}</h2>
<table>
  <thead><tr>
    <th class="n">#</th><th>${esc(t("export.col.lane"))}</th>
    <th>${esc(t("export.col.label"))}</th><th>${esc(t("export.col.value"))}</th>
    <th>${esc(t("export.col.where"))}</th><th>${esc(t("export.col.refId"))}</th>
  </tr></thead>
  <tbody>${rows}</tbody>
</table>`;
}

function renderPublication(view: PublicationView, t: ExportMeta["t"]): string {
  if (view.kind === "pending") return "";
  const p = view.publication;
  const limitExactness = (c: MaterialClaim) => {
    const exactness = claimLimitExactness(c);
    return exactness
      ? `<p>${esc(t("publication.limit.exactness"))}: <span class="mono">${esc(exactness)}</span></p>` : "";
  };
  let html = `<section class="publication"><h2>${esc(t(`publication.${view.kind}`))}</h2>`;
  if (p) {
    html += `<p>${esc(t("publication.scope"))}</p>`;
    html += p.limitations.map((l) => `<p>${esc(l)}</p>`).join("");
    html += `<details><summary>${esc(t("publication.details"))}</summary>`;
    html += `<p>${esc(t("publication.historical"))}</p>`;
    html += `<p class="mono">${esc(t("publication.hash"))}: ${esc(p.content_hash)}</p><ul>`;
    html += p.claims.map((c) => `<li>${esc(c.subject.label)} · ${esc(claimAuthorityLabel(c, t))}` +
      `<p class="mono">${esc(c.claim_id)}</p>` +
      limitExactness(c) +
      claimProvenance(c).map(([key, value]) => `<p>${esc(t(`publication.context.${key}`))}: <span class="mono">${esc(value)}</span></p>`).join("") +
      c.evidence.map((e) => `<p class="mono">${esc(e.ref_id)}: ${esc(e.snapshot_hash)}</p>`).join("") +
      (c.derivation ? `<p>${esc(t("publication.derivation"))}: <code>${esc(JSON.stringify(c.derivation))}</code></p>` : "") +
      c.assumptions.map((a) => `<p>${esc(a)}</p>`).join("") + "</li>").join("");
    html += p.unresolved.map((u) => `<li>${esc(t("publication.unresolved"))}: <code>${esc(u.code)}</code></li>`).join("");
    html += "</ul></details>";
    // Machine-readable original, not regenerated claims. Escaping '<' prevents
    // source-controlled text from closing this inert JSON script element.
    html += `<script type="application/json" id="platform-publication">${JSON.stringify(p).replace(/</g, "\\u003c")}</script>`;
  }
  return html + "</section>";
}

/** The whole document. Styles inlined; no external reference of any kind, so it
 *  reads the same on a machine that has never heard of this platform. */
export function renderAnswerHtml(turn: Turn, meta: ExportMeta): string {
  const { t } = meta;
  const publication = publicationView(turn);
  const safeTurn = publication.kind === "invalid" ? { ...turn, ledger: new Map(), toolResults: [] } : turn;
  const { refs, refIndex } = evidenceForTurn(safeTurn);
  // A constant is named by its `limit_source` token rather than its lane, for
  // the reason the evidence rows give. The lane rule below is unaffected: a
  // constant is in no workbook lane either way.
  const lanes = Array.from(new Set(refs.map((r) => (isBodyEConstantLimit(r) ? "bodye_constant" : r.lane))))
    .filter(Boolean);
  // THE SAME RULE THE SERVER APPLIES, and applying a different one was a false
  // provenance claim in the artefact whose whole purpose is provenance.
  //
  // `brain.py` appends the design-stage disclaimer only when the turn's lanes
  // touch `file_graph`, `exact_recalc` or `derived` — so a corpus-only answer
  // deliberately carries none, because nothing in it came from the reader's
  // workbook. This document printed "Design-stage estimate from the uploaded
  // workbook" on EVERY answer, including ones where the screen showed no such
  // line and no workbook was ever opened.
  //
  // A non-workbook answer gets a lane-aware statement: corpus citations and
  // recorded project history have different provenance and must not be collapsed.
  // Nor may a Passive House constant the platform applied: a follow-up turn that
  // cites only a carried constant used to export "Answered from the Passive
  // House knowledge corpus — no workbook was opened", which is wrong twice.
  const fileGrounded = lanes.some(
    (l) => l === "file_graph" || l === "exact_recalc" || l === "derived");
  const projectContextGrounded = lanes.includes("project_context");
  const disclaimerKey = fileGrounded
    ? "export.disclaimer"
    : projectContextGrounded
      ? "export.disclaimerProjectContext"
      : lanes.includes("bodye_constant")
        ? "export.disclaimerBodyEConstant"
        : "export.disclaimerCorpus";

  return `<!doctype html>
<html lang="${esc(meta.locale)}">
<meta charset="utf-8">
<title>${esc(meta.conversationTitle)}</title>
<style>
  :root { color-scheme: light; }
  body { margin: 0 auto; padding: 2.5rem 1.5rem 4rem; max-width: 46rem;
         font: 15px/1.65 -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
         color: #16191c; background: #fff; }
  h1 { font-size: 1.35rem; margin: 0 0 .3rem; }
  h2 { font-size: 1rem; margin: 2rem 0 .6rem; }
  .meta { font-size: .75rem; color: #5c6a6e; margin: 0 0 1.5rem;
          font-family: ui-monospace, Menlo, Consolas, monospace; }
  .meta span { margin-right: 1rem; white-space: nowrap; }
  .answer { white-space: pre-wrap; }
  .publication { margin-bottom: 1.5rem; font-size: .8rem; overflow-wrap: anywhere; }
  .publication h2 { margin-top: 0; }
  .publication p { margin: .3rem 0; }
  table { border-collapse: collapse; width: 100%; font-size: .8rem; }
  th, td { text-align: left; padding: 5px 10px 5px 0; vertical-align: top;
           border-bottom: 1px solid #e2e7e5; }
  th { font-size: .68rem; text-transform: uppercase; letter-spacing: .08em;
       color: #5c6a6e; }
  td.n, th.n { text-align: right; width: 2rem; font-variant-numeric: tabular-nums; }
  .mono { font-family: ui-monospace, Menlo, Consolas, monospace; font-size: .72rem; }
  .cite { color: #0e7c66; font-weight: 600; }
  .coord { color: #0e7c66; font-family: ui-monospace, Menlo, Consolas, monospace; }
  .unk { color: #8a9491; }
  .fab { color: #93302e; font-weight: 700; }
  .disclaimer { margin-top: 2.5rem; padding-top: 1rem; border-top: 1px solid #e2e7e5;
                font-size: .75rem; color: #5c6a6e; }
</style>
<h1>${esc(meta.conversationTitle)}</h1>
<p class="meta">
  <span>${esc(meta.exportedAt)}</span>
  <span>${esc(t(meta.turnIdIsServerSide === false ? "export.turnLocal" : "export.turn"))} ${esc(meta.turnId)}</span>
  ${meta.conversationId ? `<span>${esc(t("export.thread"))} ${esc(meta.conversationId)}</span>` : ""}
  ${lanes.length ? `<span>${esc(t("export.lanes"))} ${esc(lanes.join(" · "))}</span>` : ""}
</p>
${renderPublication(publication, t)}
<div class="answer">${renderProse(publicationText(turn, publication, t), refIndex, safeTurn.ledger, Boolean(publication.publication))}</div>
${renderEvidence(refs, t, meta.locale === "es" ? "es" : "en")}
<p class="disclaimer">${esc(t(disclaimerKey))}</p>
</html>`;
}

/** Hand the document to the browser as a file.
 *
 *  A blob URL and a synthetic click, revoked on the next frame. This is the only
 *  part of the export that is not pure, and it is kept in this module rather than
 *  in the component so the component has nothing to test but the click. */
export function downloadAnswerHtml(turn: Turn, meta: ExportMeta): void {
  const html = renderAnswerHtml(turn, meta);
  const blob = new Blob([html], { type: "text/html;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `${slug(meta.conversationTitle)}-${meta.turnId.slice(0, 8)}.html`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 0);
}

function slug(s: string): string {
  return (s || "platform-answer")
    .toLowerCase()
    .normalize("NFD")
    .replace(/[̀-ͯ]/g, "")
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 60) || "platform-answer";
}
