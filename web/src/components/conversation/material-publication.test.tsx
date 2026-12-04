import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import { I18nProvider, translate } from "@/lib/i18n";
import { renderAnswerHtml } from "@/lib/export-answer";
import type { ConversationDetail, EvidenceRef, StreamEvent } from "@/lib/types";
import { replayTurns } from "./replay";
import { newTurn, type Turn } from "./turn-model";
import { AssistantBubble } from "./AssistantBubble";
import { readPublication } from "@/lib/material-publication";
import engineFixture from "@/lib/fixtures/material-publication.json";
import limitFixture from "@/lib/fixtures/material-publication-limits.json";
import { classifyCitation } from "./citation-parse";
import { materialSegments, prepareMaterialMarkdown } from "@/lib/material-markdown";

vi.mock("@/lib/api", () => ({
  ask: vi.fn(),
  startAgentJob: undefined,
  listJobs: undefined,
  getJob: undefined,
  requestJobCancel: undefined,
  findConversationId: vi.fn(() => new Promise(() => {})),
  getConversation: vi.fn(() => new Promise(() => {})),
  getKnowledgeSaveIntents: vi.fn(async () => []),
}));
import { ask } from "@/lib/api";
import { Conversation } from "../Conversation";

const ref: EvidenceRef = {
  ref_id: "c123456789abc", kind: "cell", lane: "file_graph",
  label: "Heating demand", coordinate: "Heating!A1", value: 15, unit: "kWh/m²a",
};
const text = "Heating demand: 15 kWh/m²a [c123456789abc].";
const publication = () => ({
  version: 1, status: "validated", rendered_text: text,
  claims: [{
    claim_id: "mc_" + "1".repeat(32), authority: "workbook_cached",
    subject: { key: "Heating!A1", label: "Heating demand" },
    value: "15", unit: "kWh/m²a",
    evidence: [{ ref_id: ref.ref_id, snapshot_hash: "a".repeat(64) }],
    context: { file_id: "file-a", workbook_hash: "b".repeat(64), scenario_id: "baseline" },
    assumptions: [],
  }],
  unresolved: [], limitations: ["Cached workbook value; not certification."],
  content_hash: "c".repeat(64),
});

function replay(value: unknown = publication(), content = text, refs = [ref]): Turn {
  const conv = {
    messages: [{ id: 1, role: "assistant", content, ledger: refs, usage: {}, tool_calls: [],
      reasoning: "", tokens: {}, cost_usd: 0, created_at: 0, publication: value }],
  } as unknown as ConversationDetail;
  return replayTurns(conv)[0];
}
function mount(turn: Turn) {
  return render(<I18nProvider><AssistantBubble turn={turn} onCoordinateClick={() => {}} onRetry={() => {}} /></I18nProvider>);
}
function exported(turn: Turn) {
  const doc = new DOMParser().parseFromString(renderAnswerHtml(turn, {
    conversationTitle: "T3", conversationId: "c1", turnId: "server-turn",
    turnIdIsServerSide: true, exportedAt: "2026-09-19T12:00:00Z", locale: "en",
    t: (key, vars) => translate("en", key, vars),
  }), "text/html");
  return doc;
}

let emit: ((event: StreamEvent) => void) | undefined;
beforeEach(() => {
  localStorage.setItem("platform-locale", "en");
  emit = undefined;
  vi.mocked(ask).mockImplementation(async (opts) => {
    emit = opts.onEvent;
    await new Promise<void>(() => {});
    return "c1";
  });
});

describe("T3 material publication — one result across live, replay and export", () => {
  it("consumes the production done field, exposes its limited scope and exact provenance", async () => {
    render(<I18nProvider><Conversation onCoordinateClick={() => {}}
      initialQuestion={{ text: "Read heating demand", id: 1 }} /></I18nProvider>);
    await waitFor(() => expect(emit).toBeTypeOf("function"));
    await act(async () => {
      emit!({ type: "text", text });
      emit!({ type: "done", ledger: [ref], lanes: { file_graph: 1 }, usage: {}, disclaimer: "",
        publication: publication() } as unknown as StreamEvent);
    });
    expect(screen.getByText("Material claims checked")).toBeTruthy();
    expect(screen.getByText(/does not certify the building/)).toBeTruthy();
    expect(screen.getByText("Cached workbook value; not certification.")).toBeTruthy();
    expect(screen.getByText("file-a")).toBeTruthy();
  });

  it("retains the exact publication on reload and the same scope in the saved answer", () => {
    const turn = replay();
    expect((turn as Turn & { publication?: unknown }).publication).toEqual(publication());
    mount(turn);
    const html = exported(turn);
    expect(screen.getByText("Material claims checked")).toBeTruthy();
    expect(html.body.textContent).toContain("Material claims checked");
    expect(html.body.textContent).toContain("Cached workbook value; not certification.");
    expect(html.body.textContent).toContain("file-a");
    expect(html.body.textContent).toContain("b".repeat(64));
    expect(html.querySelector(".answer")?.textContent).toBe("Heating demand: 15 kWh/m²a [1].");
    expect(document.querySelector(".md-answer")?.textContent).toContain("Heating demand: 15 kWh/m²a");
    expect(JSON.parse(html.querySelector("#platform-publication")!.textContent!)).toEqual(publication());
  });

  it.each([
    ["changed text", () => publication(), "Malicious value 999"],
    ["unknown evidence", () => ({ ...publication(), claims: [{ ...publication().claims[0], evidence: [{ ref_id: "c999999999999", snapshot_hash: "a".repeat(64) }] }] }), text],
    ["invalid hash", () => ({ ...publication(), content_hash: "not-a-hash" }), text],
    ["unknown status", () => ({ ...publication(), status: "certified" }), text],
    ["missing claims", () => ({ ...publication(), claims: [] }), text],
  ])("withholds %s instead of laundering it as a validated result", (_name, value, content) => {
    const turn = replay(value(), content);
    mount(turn);
    const html = exported(turn);
    expect(screen.getByText("Publication integrity check failed")).toBeTruthy();
    expect(screen.queryByText("Material claims checked")).toBeNull();
    expect(document.querySelector(".md-answer")?.textContent).not.toContain(content.split("[")[0].trim());
    expect(html.body.textContent).toContain("Publication integrity check failed");
    expect(html.querySelector(".answer")?.textContent).not.toContain(content.split("[")[0].trim());
  });

  it("labels legacy answers without inventing validation from a cited ledger", () => {
    const turn = { ...newTurn("assistant"), streaming: false, text, ledger: new Map([[ref.ref_id, ref]]) };
    mount(turn);
    expect(screen.getByText("No material-claim validation recorded")).toBeTruthy();
    expect(exported(turn).body.textContent).toContain("No material-claim validation recorded");
    expect(screen.queryByText("Material claims checked")).toBeNull();
  });

  it("keeps partial and supplied inputs distinct from checked material claims", () => {
    const value = publication();
    const turn = replay({ ...value, status: "partial", unresolved: [{ code: "analysis_unverified" }],
      claims: [{ ...value.claims[0], authority: "supplied_input", evidence: [], quote: "15 kWh/m²a" }] });
    mount(turn);
    expect(screen.getByText("Partially checked")).toBeTruthy();
    expect(screen.getByText("User-supplied input")).toBeTruthy();
    expect(exported(turn).body.textContent).toContain("analysis_unverified");
  });

  it("renders the Brain C recorded-project-statement authority with its own word", () => {
    const value = publication();
    const turn = replay({
      ...value, claims: [{ ...value.claims[0], authority: "recorded_project_statement",
        value: undefined, unit: undefined, quote: "Handover is due end of Q2." }],
    });
    mount(turn);
    expect(screen.getByText("Recorded project statement")).toBeTruthy();
    expect(exported(turn).body.textContent).toContain("Recorded project statement");
  });

  it("uses the Spanish word for the recorded-project-statement authority", () => {
    localStorage.setItem("platform-locale", "es");
    const value = publication();
    mount(replay({
      ...value, claims: [{ ...value.claims[0], authority: "recorded_project_statement",
        value: undefined, unit: undefined, quote: "Handover is due end of Q2." }],
    }));
    expect(screen.getByText("Declaración registrada del proyecto")).toBeTruthy();
  });

  it("uses Spanish for the validation scope without translating published facts", () => {
    localStorage.setItem("platform-locale", "es");
    mount(replay());
    expect(screen.getByText("Afirmaciones materiales comprobadas")).toBeTruthy();
    expect(document.querySelector(".md-answer")?.textContent).toContain("Heating demand: 15");
  });

  it("does not downgrade a server-reported corrupt stored record into a legacy answer", () => {
    const turn = replay(null, "Server safely withheld this record.");
    turn.publicationError = "invalid_stored_publication";
    mount(turn);
    expect(screen.getByText("Publication integrity check failed")).toBeTruthy();
    expect(screen.queryByText("No material-claim validation recorded")).toBeNull();
    expect(exported(turn).body.textContent).toContain("Publication integrity check failed");
  });

  it("withholds a live done whose publication disagrees with the streamed text", async () => {
    render(<I18nProvider><Conversation onCoordinateClick={() => {}}
      initialQuestion={{ text: "Read heating demand", id: 2 }} /></I18nProvider>);
    await waitFor(() => expect(emit).toBeTypeOf("function"));
    await act(async () => {
      emit!({ type: "text", text: "UNTRUSTED 999" });
      emit!({ type: "done", ledger: [ref], lanes: {}, usage: {}, disclaimer: "",
        publication: publication() } as unknown as StreamEvent);
    });
    expect(screen.getByText("Publication integrity check failed")).toBeTruthy();
    expect(screen.queryByText("UNTRUSTED 999")).toBeNull();
  });

  it("numbers typed publications from the final ledger in both live export and replay", () => {
    const other = { ...ref, ref_id: "cabcdef123456", coordinate: "Heating!B1" };
    const turn = replay();
    turn.toolResults = [{ type: "tool_result", id: "old", name: "read_cell", ok: true, summary: "Read cell",
      evidence: [other, ref], data: {} }];
    expect(exported(turn).querySelector(".answer")?.textContent).toBe(
      exported(replay()).querySelector(".answer")?.textContent);
    expect(exported(turn).querySelector("table")?.textContent).not.toContain(other.ref_id);
  });

  it("escapes source-controlled provenance in HTML and the embedded JSON record", () => {
    const value = publication();
    value.limitations = ["</script><script>attack()</script>"];
    value.claims[0].subject.label = "<img src=x onerror=attack()>";
    const html = exported(replay(value));
    expect(html.querySelectorAll("script")).toHaveLength(1);
    expect(html.querySelectorAll("img")).toHaveLength(0);
    expect(html.querySelector("script")?.getAttribute("type")).toBe("application/json");
    expect(JSON.parse(html.querySelector("#platform-publication")!.textContent!)).toEqual(value);
  });

  it("does not turn escaped source brackets into active citations after Markdown parsing", () => {
    const source: EvidenceRef = { ref_id: "p123456789abc", kind: "passage", lane: "corpus",
      label: "Source [c123456789abc]", text: "Quote [c123456789abc] and [Heating!A1]." };
    const rendered = "- Attributed source quotation — Source \\[c123456789abc\\]: “Quote \\[c123456789abc\\] and \\[Heating\\!A1\\].” [p123456789abc]";
    const value = { ...publication(), rendered_text: rendered, claims: [{
      ...publication().claims[0], authority: "source_quotation", value: undefined, unit: undefined,
      subject: { key: source.label, label: source.label }, quote: source.text,
      evidence: [{ ref_id: source.ref_id, snapshot_hash: "a".repeat(64) }], context: {},
    }] };
    const turn = replay(value, rendered, [source, ref]);
    mount(turn);
    expect(document.querySelectorAll(".md-answer button[aria-label='Inspect Heating!A1']")).toHaveLength(0);
    expect(document.querySelector(".md-answer")?.textContent).toContain("Quote [c123456789abc] and [Heating!A1]");
    const html = exported(turn);
    expect(html.querySelectorAll(".answer .cite")).toHaveLength(1);
    expect(html.querySelectorAll(".answer .coord")).toHaveLength(0);
    expect(html.querySelector(".answer")?.textContent).toContain("Quote [c123456789abc] and [Heating!A1]");
  });
});

describe("browser contract consistency guard (server performs cryptographic validation)", () => {
  const ledger = new Map([[ref.ref_id, ref]]);
  it.each([
    ["unsupported version", { version: 2 }],
    ["duplicate claim IDs", { claims: [publication().claims[0], publication().claims[0]] }],
    ["nonfinite value", { claims: [{ ...publication().claims[0], value: "NaN" }] }],
    ["unresolved but validated", { unresolved: [{ code: "missing_input" }] }],
    ["unverified with checked claims", { status: "unverified" }],
    ["invalid subject", { claims: [{ ...publication().claims[0], subject: { key: "", label: "x" } }] }],
    ["oversized context", { claims: [{ ...publication().claims[0], context: { x: "x".repeat(262145) } }] }],
  ])("rejects %s", (_name, over) => {
    expect(readPublication({ ...publication(), ...over }, text, ledger)).toBeUndefined();
  });

  it("treats the content hash as a server-verified identifier, not a browser-generated proof", () => {
    const value = { ...publication(), content_hash: "d".repeat(64) };
    expect(readPublication(value, text, ledger)).toEqual(value);
  });

  it("accepts and exports an actual material_claims.finalize_answer result unchanged", () => {
    // Generated by the Python publisher from a synthetic evidence.cell_ref and
    // explicit test-owner/workbook binding, not handwritten frontend facts.
    const { publication: value, ledger: rows } = engineFixture;
    const turn = replay(value, value.rendered_text, rows as EvidenceRef[]);
    const parsed = readPublication(value, value.rendered_text, turn.ledger);
    expect(parsed).toEqual(value);
    mount(turn);
    expect(screen.getByText("Material claims checked")).toBeTruthy();
    expect(document.querySelector(".md-answer")?.textContent).toContain("Heating demand: 20.5 kWh/(m2a)");
    const html = exported(turn);
    expect(JSON.parse(html.querySelector("#platform-publication")!.textContent!)).toEqual(value);
    expect(html.querySelector(".answer")?.textContent).toContain("Heating demand: 20.5 kWh/(m2a)");
  });

  it.each([8, 10, 12, 15])("marks unresolved %i-hex IDs as unknown rather than normal prose", (width) => {
    expect(classifyCitation("c" + "1".repeat(width), new Map()).kind).toBe("unknown");
  });

  it("honors paired backslashes and does not let source text collide with citation markers", () => {
    const source = "PlatformMATERIALCITATION0X0END \\[c123456789abc\\] \\\\[c123456789abc]";
    const parts = materialSegments(source);
    expect(parts.filter((p) => p.citation)).toEqual([{ text: "[c123456789abc]", citation: true }]);
    const prepared = prepareMaterialMarkdown(source);
    expect(prepared.citations).toEqual(["[c123456789abc]"]);
    expect(prepared.markdown).toContain("PlatformMATERIALCITATION1X0END");
  });
});

// A compliance LIMIT says where it came from, and the words are chosen from that,
// never from `authority` alone. A BODYE constant the platform applies because the
// workbook states no limit is published as `structured_reference` (the allowlist is
// unchanged), and labelling it by authority read "Structured reference data" — a
// BODYE dataset's own figure. The fixture is `material_claims.finalize_answer`'s real
// output (one BODYE constant, one exact and one selector-dependent workbook limit);
// `ai-svc/tests/test_web_limit_publication_fixture.py` regenerates it and fails if
// it drifts from the publisher.
describe("compliance limit provenance — a BODYE constant is never labelled by authority alone", () => {
  const BODYE = "Passive House constant applied by this platform — not from this workbook, and not a citation of the standard";
  const WORKBOOK = "Cached workbook value · Limit read from this workbook's own criteria cell";
  const limitTurn = () => {
    const { publication: value, ledger: rows } = limitFixture;
    return replay(value, value.rendered_text, rows as EvidenceRef[]);
  };
  const claimsOf = (value: typeof limitFixture.publication) => value.claims;
  const panel = () => within(screen.getByRole("region", { name: "Material-claim publication" }));

  it("accepts the publisher's limit claims unchanged, limit block included", () => {
    const turn = limitTurn();
    const parsed = readPublication(limitFixture.publication, limitFixture.publication.rendered_text, turn.ledger);
    expect(parsed).toEqual(limitFixture.publication);
    expect(parsed?.claims.map((c) => c.limit?.source)).toEqual(["bodye_constant", "workbook", "workbook"]);
  });

  it("labels each limit by its source in the claim-details panel, with a non-exact exactness", () => {
    mount(limitTurn());
    expect(panel().getByText("Material claims checked")).toBeTruthy();
    expect(panel().getByText(BODYE)).toBeTruthy();
    expect(panel().queryByText("Structured reference data")).toBeNull();
    expect(panel().getAllByText(WORKBOOK)).toHaveLength(2);
    // `exact` says nothing a reader needs; every other word is shown as the payload spells it.
    expect(panel().getAllByText("Limit exactness:")).toHaveLength(2);
    expect(panel().getByText("not_from_workbook")).toBeTruthy();
    expect(panel().getByText("selector_dependent")).toBeTruthy();
    expect(panel().queryByText("exact")).toBeNull();
  });

  it("carries the same labels into the saved answer", () => {
    const html = exported(limitTurn());
    const items = Array.from(html.querySelectorAll("section.publication li")).map((li) => li.textContent ?? "");
    expect(items).toHaveLength(3);
    expect(items[0]).toContain(BODYE);
    expect(items[0]).toContain("Limit exactness: not_from_workbook");
    expect(items[1]).toContain(WORKBOOK);
    expect(items[1]).not.toContain("Limit exactness");
    expect(items[2]).toContain(WORKBOOK);
    expect(items[2]).toContain("Limit exactness: selector_dependent");
    expect(items.join("\n")).not.toContain("Structured reference data");
  });

  it("uses the Spanish words for a limit's source and exactness", () => {
    localStorage.setItem("platform-locale", "es");
    mount(limitTurn());
    const es = within(screen.getByRole("region", { name: "Publicación de afirmaciones materiales" }));
    expect(es.getByText("Constante Passivhaus aplicada por la plataforma — no procede de este libro ni es una cita de la norma")).toBeTruthy();
    expect(es.getAllByText("Valor almacenado del libro · Límite leído de la celda de criterios del propio libro")).toHaveLength(2);
    expect(es.getAllByText("Exactitud del límite:")).toHaveLength(2);
    expect(es.queryByText("Datos de referencia estructurados")).toBeNull();
  });

  it("still labels a claim without a limit block by its authority", () => {
    const value = structuredClone(limitFixture.publication);
    const legacy = { ...claimsOf(value)[0] } as Record<string, unknown>;
    delete legacy.limit;
    value.claims = [legacy as (typeof value.claims)[number]];
    const turn = replay(value, value.rendered_text, limitFixture.ledger as EvidenceRef[]);
    mount(turn);
    expect(panel().getByText("Structured reference data")).toBeTruthy();
    expect(panel().queryByText("Limit exactness:")).toBeNull();
  });

  // Each case replaces ONE claim IN PLACE: splicing a copy elsewhere would repeat a
  // claim id and be refused for that, which is how four of these first passed on
  // the code they were written to fail against.
  const BODYE_AT = 0, WORKBOOK_AT = 2;
  const bodye = () => claimsOf(limitFixture.publication)[BODYE_AT];
  const workbook = () => claimsOf(limitFixture.publication)[WORKBOOK_AT];
  it.each([
    ["a limit that is not an object", BODYE_AT, () => ({ ...bodye(), limit: "bodye_constant" })],
    ["a null limit", BODYE_AT, () => ({ ...bodye(), limit: null })],
    ["an unknown limit source", BODYE_AT, () => ({ ...bodye(), limit: { source: "standard", exactness: "not_from_workbook" } })],
    ["a limit with no exactness", BODYE_AT, () => ({ ...bodye(), limit: { source: "bodye_constant" } })],
    ["an empty exactness", WORKBOOK_AT, () => ({ ...workbook(), limit: { source: "workbook", exactness: "" } })],
    ["a non-string exactness", WORKBOOK_AT, () => ({ ...workbook(), limit: { source: "workbook", exactness: 1 } })],
    ["an unbounded exactness", WORKBOOK_AT, () => ({ ...workbook(), limit: { source: "workbook", exactness: "x".repeat(65) } })],
    ["a BODYE constant claiming the workbook's authority", BODYE_AT, () => ({ ...bodye(), authority: "workbook_cached" })],
    ["a BODYE constant with a derived authority", BODYE_AT, () => ({ ...bodye(), authority: "derived" })],
    ["a BODYE constant claiming to be exact", BODYE_AT, () => ({ ...bodye(), limit: { source: "bodye_constant", exactness: "exact" } })],
    ["a workbook limit with reference authority", WORKBOOK_AT, () => ({ ...workbook(), authority: "structured_reference" })],
    ["a workbook limit with a derived authority", WORKBOOK_AT, () => ({ ...workbook(), authority: "derived" })],
    ["a workbook limit that says it is not from the workbook", WORKBOOK_AT, () => ({ ...workbook(), limit: { source: "workbook", exactness: "not_from_workbook" } })],
  ])("withholds %s rather than choosing a label from it", (_name, at, claim) => {
    const claims: unknown[] = [...claimsOf(limitFixture.publication)];
    claims[at] = claim();
    const value = { ...limitFixture.publication, claims };
    const turn = limitTurn();
    expect(readPublication(limitFixture.publication, value.rendered_text, turn.ledger)).toBeDefined();
    expect(readPublication(value, value.rendered_text, turn.ledger)).toBeUndefined();
  });
});
