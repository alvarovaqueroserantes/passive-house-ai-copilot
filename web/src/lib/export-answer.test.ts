/**
 * The saved answer, and the one property that makes it worth saving.
 *
 * A document that leaves the building carries numbers a reader will act on, and
 * the platform's whole claim is that every number traces to something. So the
 * assertions here are about PROVENANCE, not about markup: that the `[3]` in the
 * file is the same ref as the `[3]` on the screen, that a fabricated citation
 * stays visibly fabricated, and that a sheet named `<script>` cannot execute in a
 * file the reader was told was a record.
 */
import { describe, expect, it } from "vitest";
import { renderAnswerHtml } from "./export-answer";
import { evidenceForTurn } from "@/components/conversation/evidence-order";
import type { EvidenceRef } from "./types";
import type { Turn } from "@/components/conversation/turn-model";
import type { ToolResultEvent } from "./types";

/** A tool result carrying evidence and nothing else this module reads.
 *
 *  Typed rather than cast: `evidenceForTurn` reads `r.evidence` and the rest of
 *  `ToolResultEvent` is irrelevant here, but a bare object literal would let a
 *  future field rename pass this file silently while breaking the derivation. */
function toolResult(evidence: EvidenceRef[]): ToolResultEvent {
  return { type: "tool_result", id: "call-1", name: "read_file", ok: true,
           data: {}, evidence } as ToolResultEvent;
}

const t = (key: string) => key;

function ref(over: Partial<EvidenceRef> = {}): EvidenceRef {
  return {
    ref_id: "a1b2c3d4e5f",
    kind: "cell",
    lane: "file_graph",
    label: "heating demand",
    coordinate: "Verification!I36",
    value: 80.99,
    ...over,
  } as EvidenceRef;
}

function turnOf(over: Partial<Turn> = {}): Turn {
  return {
    id: "turn-0123456789",
    role: "assistant",
    text: "",
    streaming: false,
    toolResults: [],
    ledger: undefined,
    ...over,
  } as unknown as Turn;
}

const meta = {
  conversationTitle: "A thread",
  conversationId: "c1",
  turnId: "turn-0123456789",
  exportedAt: "2026-09-01T12:00:00.000Z",
  locale: "en",
  t,
};

describe("the numbering is the screen's numbering", () => {
  it("uses the same index the bubble derives, from the same function", () => {
    // Not "the exporter numbers them 1..n" — that would pass over a second
    // implementation that happened to agree today. The assertion is that both
    // callers read ONE derivation, so they cannot drift.
    const a = ref({ ref_id: "aaa11111111", label: "first" });
    const b = ref({ ref_id: "bbb22222222", label: "second" });
    // BOTH in the ledger, because that is what actually happens: `brain.py`
    // inserts every fresh ref into the ledger in lockstep with passing the same
    // list to the tool result, and the final ledger is `list(ledger.values()) +
    // cited_carried`. So the ledger is a SUPERSET of every ref that ever reached
    // a `tool_result`.
    //
    // The first version of this fixture put one ref only in `toolResults` and the
    // assertion failed — correctly. `classifyCitation` resolves against the
    // ledger, exactly as the inline chips on screen do, so a ref present nowhere
    // but a tool result renders as an unresolved `[?]` in BOTH places. The
    // exporter agreeing with the screen is the property under test; the fixture
    // was the thing that was wrong.
    const turn = turnOf({
      text: "one [aaa11111111] and two [bbb22222222]",
      toolResults: [toolResult([a])],
      ledger: new Map([[a.ref_id, a], [b.ref_id, b]]),
    });
    const { refIndex } = evidenceForTurn(turn);
    expect(refIndex.get("aaa11111111")).toBe(1);
    expect(refIndex.get("bbb22222222")).toBe(2);

    const html = renderAnswerHtml(turn, meta);
    expect(html).toContain('<span class="cite">[1]</span>');
    expect(html).toContain('<span class="cite">[2]</span>');
  });

  it("keeps the number a ref had while the answer was streaming", () => {
    // A ref that appears in BOTH a tool result and the ledger is one row, and
    // `Map` keeps the first insertion's position. If the ledger half won, a ref
    // cited early would be renumbered by the time the turn finished — and the
    // saved file would disagree with the screen the reader was looking at.
    const r = ref({ ref_id: "ccc33333333" });
    const other = ref({ ref_id: "ddd44444444" });
    const turn = turnOf({
      text: "[ccc33333333]",
      toolResults: [toolResult([r])],
      ledger: new Map([
        [other.ref_id, other],
        [r.ref_id, r],
      ]),
    });
    expect(evidenceForTurn(turn).refIndex.get("ccc33333333")).toBe(1);
    expect(renderAnswerHtml(turn, meta)).toContain('<span class="cite">[1]</span>');
  });
});

describe("what the document must never soften", () => {
  it("keeps a fabricated citation visibly fabricated", () => {
    // `_CitationScrub` destroyed the id on purpose before the text left the
    // server, so nothing can ever resolve this bracket. A document that quietly
    // upgraded it to a verified number would be the worst artefact this platform
    // could produce — and it is exactly what a second, "simplified"
    // classification would do, because `scrub` is checked BEFORE the ledger.
    const html = renderAnswerHtml(turnOf({ text: "heating is 15 [?]" }), meta);
    expect(html).toContain('<span class="fab"');
    expect(html).toContain("[!]");
  });

  it("marks an id the ledger cannot resolve, rather than dropping it", () => {
    const html = renderAnswerHtml(turnOf({ text: "see [z9f8e7d6c5b]" }), meta);
    expect(html).toContain('<span class="unk">[?]</span>');
  });

  it("carries the disclaimer even on an answer with no evidence at all", () => {
    // A corpus-only answer carries no refs, and the disclaimer is exactly as
    // necessary there. Reading it off the turn would have lost it in that case.
    const html = renderAnswerHtml(turnOf({ text: "prose only" }), meta);
    expect(html).toContain("export.disclaimer");
    expect(html).not.toContain("export.evidence");
  });

  it("carries every ref's id, which the screen does not show", () => {
    // The fifth column. On screen a reader can hover a chip; in a file that has
    // left the building the id is the only way back to the source.
    const html = renderAnswerHtml(
      turnOf({ text: "x", ledger: new Map([["eee55555555", ref({ ref_id: "eee55555555" })]]) }),
      meta,
    );
    expect(html).toContain("eee55555555");
    expect(html).toContain("export.col.refId");
  });
});

describe("it is a document, not a script host", () => {
  it("escapes model prose", () => {
    const html = renderAnswerHtml(turnOf({ text: "<script>alert(1)</script>" }), meta);
    expect(html).not.toContain("<script>alert(1)</script>");
    expect(html).toContain("&lt;script&gt;");
  });

  it("escapes evidence labels, which come from a customer's workbook", () => {
    // A sheet named `<script>` is a legal sheet name. The label is not our text.
    const bad = ref({ ref_id: "fff66666666", label: '<img src=x onerror="alert(1)">' });
    const html = renderAnswerHtml(
      turnOf({ text: "x", ledger: new Map([[bad.ref_id, bad]]) }),
      meta,
    );
    expect(html).not.toContain("onerror=\"alert(1)\"");
    expect(html).toContain("&lt;img");
  });

  it("has no external reference of any kind", () => {
    // It must read the same on a machine that has never heard of this platform,
    // and it must not phone home from a client's laptop.
    const html = renderAnswerHtml(turnOf({ text: "x" }), meta);
    expect(html).not.toMatch(/<link\b/);
    expect(html).not.toMatch(/https?:\/\//);
    expect(html).not.toMatch(/<script\b/i);
  });
});

describe("the provenance header", () => {
  it("says which brains answered", () => {
    const a = ref({ ref_id: "ggg77777777", lane: "file_graph" });
    const b = ref({ ref_id: "hhh88888888", lane: "corpus" });
    const html = renderAnswerHtml(
      turnOf({ text: "x", ledger: new Map([[a.ref_id, a], [b.ref_id, b]]) }),
      meta,
    );
    expect(html).toContain("file_graph · corpus");
  });

  it("stamps the turn id and the time it was saved", () => {
    const html = renderAnswerHtml(turnOf({ text: "x" }), meta);
    expect(html).toContain("turn-0123456789");
    expect(html).toContain("2026-09-01T12:00:00.000Z");
  });
});

describe("the document does not claim a workbook it never opened", () => {
  it("says the corpus answered when only the corpus did", () => {
    // `brain.py` appends the design-stage disclaimer ONLY when the turn's lanes
    // touch file_graph, exact_recalc or derived — so a corpus-only answer
    // deliberately shows none on screen. This document printed "from the uploaded
    // workbook" on every answer, which is a false provenance claim in the artefact
    // whose whole purpose is provenance.
    const r = ref({ ref_id: "iii99999999", lane: "corpus", coordinate: undefined });
    const html = renderAnswerHtml(
      turnOf({ text: "the limit is 15 [iii99999999]", ledger: new Map([[r.ref_id, r]]) }),
      meta,
    );
    expect(html).toContain("export.disclaimerCorpus");
    expect(html).not.toContain(">export.disclaimer<");
  });

  it("labels recorded project context without claiming a workbook source", () => {
    const r = ref({
      ref_id: "kkk00000000", lane: "project_context", coordinate: undefined,
      author: "alice", project_id: "house-1",
      valid_from: "2026-01-01T00:00:00Z", recorded_at: "2026-01-02T00:00:00Z",
    });
    const html = renderAnswerHtml(
      turnOf({ text: "decision [kkk00000000]", ledger: new Map([[r.ref_id, r]]) }),
      meta,
    );
    expect(html).toContain("export.disclaimerProjectContext");
    expect(html).not.toContain(">export.disclaimer<");
  });

  it("claims the workbook when the workbook was actually read", () => {
    const r = ref({ ref_id: "jjj00000000", lane: "exact_recalc" });
    const html = renderAnswerHtml(
      turnOf({ text: "heating is 80.99 [jjj00000000]", ledger: new Map([[r.ref_id, r]]) }),
      meta,
    );
    expect(html).toContain("export.disclaimer<");
  });

  it("does not claim a workbook on an answer with no evidence at all", () => {
    const html = renderAnswerHtml(turnOf({ text: "prose only" }), meta);
    expect(html).toContain("export.disclaimerCorpus");
  });
});

describe("a structured value survives leaving the building", () => {
  it("prints the numbers, not [object Object]", () => {
    // The evidence table is what the document is FOR — the fifth column exists
    // "so a number in a document that has left the building can still be traced".
    // `String(r.value)` on an `element_u` or `diff_workbooks` ref printed
    // `[object Object]` in the file while the screen printed the numbers, because
    // the screen has `formatEvidenceValue` and the exporter had its own rule.
    const r = ref({
      ref_id: "kkk11111111",
      value: { before: 0.2877, after: 0.1366, unit: "W/(m²K)" },
    });
    const html = renderAnswerHtml(
      turnOf({ text: "x", ledger: new Map([[r.ref_id, r]]) }),
      meta,
    );
    expect(html).not.toContain("[object Object]");
    expect(html).toContain("before=0.2877");
    expect(html).toContain("after=0.1366");
  });
});
