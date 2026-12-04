/**
 * A Passive House constant the platform applies is not BODYE knowledge.
 *
 * When a workbook states no limit for a criterion, `read_file` and
 * `check_compliance` apply a Passive House Classic constant and mint it as a
 * `record` ref in the `reference_data` lane, carrying
 * `limit_source: "bodye_constant"` and `limit_exactness: "not_from_workbook"`.
 * The lane is right: it is neither the workbook's arithmetic nor the corpus. But
 * the three surfaces that route on the lane alone presented it as BODYE knowledge:
 * the chip got the corpus "§" and "BODYE knowledge source: …", the evidence table
 * filed it under "BODYE knowledge", and the lane summary said "From BODYE knowledge
 * base" and "1 BODYE data". Only the corpus can cite the standard (CLAUDE.md), and a
 * constant this platform chose is not the file's figure either.
 *
 * Every ref here is the publisher's real output
 * (`fixtures/material-publication-limits.json`, rebuilt and held to
 * `material_claims` by `ai-svc/tests/test_web_limit_publication_fixture.py`),
 * rendered through the paths production uses: `replayTurns` → `AssistantBubble`
 * for a reloaded thread, and a `done` event into `Conversation` for a live one.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { I18nProvider, translate } from "@/lib/i18n";
import { renderAnswerHtml } from "@/lib/export-answer";
import type { ConversationDetail, EvidenceRef, StreamEvent } from "@/lib/types";
import limitFixture from "@/lib/fixtures/material-publication-limits.json";
import { CitationChip } from "./CitationChip";
import { AssistantBubble } from "./AssistantBubble";
import { laneCountsFromLedger, replayTurns } from "./replay";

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

const ledger = limitFixture.ledger as EvidenceRef[];
const [bodyEConstant, workbookLimit] = ledger;
const { rendered_text: answer } = limitFixture.publication;

/** The words are the contract, so they are written out rather than read back
 *  through `translate` — a missing key renders as the key on both sides. */
const SENTENCE = "Passive House constant applied by this platform — not from this workbook, "
  + "and not a citation of the standard";
const SENTENCE_ES = "Constante Passivhaus aplicada por la plataforma — no procede de este libro "
  + "ni es una cita de la norma";

/** What `lookup_reference_data` mints for a BODYE dataset row: the same lane and
 *  kind, and no `limit_source`. It is BODYE data, and must still say so. */
const datasetRecord: EvidenceRef = {
  ref_id: "r0a1b2c3d4e", kind: "record", lane: "reference_data",
  label: "Window Uw (BODYE certified component)", dataset: "BODYE certified components",
  record_id: "window-0042", value: 0.72, unit: "W/(m²K)",
};

/** What `read_file` saved from 9569135 (2026-09-18) until #197: the same
 *  fallback record with NO `limit_source` / `limit_exactness`, labelled in
 *  read_file's words (`f"{label} fallback limit (not from workbook)"`). A saved
 *  ledger is replayed as stored, so every thread from those twelve days has one. */
const legacyConstant: EvidenceRef = (() => {
  const r = { ...bodyEConstant, label: "Peak Heating Load fallback limit (not from workbook)" } as
    EvidenceRef & { material_binding?: unknown };
  delete r.limit_source;
  delete r.limit_exactness;
  delete r.material_binding;
  return r;
})();

function replayedTurn(refs: EvidenceRef[] = ledger, content = answer) {
  const conv = {
    messages: [{ id: 1, role: "assistant", content, ledger: refs, usage: {}, tool_calls: [],
      reasoning: "", tokens: {}, cost_usd: 0, created_at: 0 }],
  } as unknown as ConversationDetail;
  return replayTurns(conv)[0];
}

function replayed(refs: EvidenceRef[] = ledger, content = answer) {
  return render(
    <I18nProvider>
      <AssistantBubble turn={replayedTurn(refs, content)} onCoordinateClick={() => {}} onRetry={() => {}} />
    </I18nProvider>,
  );
}

function openEvidence() {
  fireEvent.click(screen.getByRole("button", { name: /^(Evidence|Evidencia) \(\d+\)/ }));
}

beforeEach(() => localStorage.setItem("platform-locale", "en"));

describe("the fixture is what the chip is being asked about", () => {
  it("is a reference_data record carrying bodye_constant — the lane itself is unchanged", () => {
    expect(bodyEConstant).toMatchObject({
      kind: "record", lane: "reference_data",
      limit_source: "bodye_constant", limit_exactness: "not_from_workbook",
    });
    expect(workbookLimit).toMatchObject({ kind: "cell", lane: "file_graph", limit_source: "workbook" });
  });
});

describe("the citation chip", () => {
  const chip = (ref_: EvidenceRef) => render(
    <I18nProvider><CitationChip ref_={ref_} index={1} onCoordinateClick={() => {}} /></I18nProvider>,
  );

  it("names a BODYE constant as the platform's, not as a BODYE knowledge source", () => {
    chip(bodyEConstant);
    expect(screen.queryByLabelText(/BODYE knowledge/i)).toBeNull();
    const el = screen.getByLabelText(`${SENTENCE}: ${bodyEConstant.label}`);
    expect(el.getAttribute("title")).toContain(SENTENCE);
    expect(el.getAttribute("title")).not.toMatch(/BODYE knowledge/i);
    // The "§" is the corpus citation's shape marker; a constant cites nothing.
    expect(el.textContent).not.toContain("§");
    expect(el.textContent).toContain("PH constant");
    // Nor is it a workbook cell to open.
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("says so in Spanish too", () => {
    localStorage.setItem("platform-locale", "es");
    chip(bodyEConstant);
    const el = screen.getByLabelText(`${SENTENCE_ES}: ${bodyEConstant.label}`);
    expect(el.textContent).toContain("constante PH");
  });

  it("leaves a workbook limit a coordinate chip that opens the cell", () => {
    chip(workbookLimit);
    expect(screen.getByRole("button", { name: `Inspect ${workbookLimit.coordinate}` })).toBeTruthy();
  });

  it("leaves a real BODYE dataset record a BODYE knowledge source", () => {
    chip(datasetRecord);
    expect(screen.getByLabelText(`BODYE knowledge source: ${datasetRecord.label}`)).toBeTruthy();
    expect(screen.queryByText("PH constant")).toBeNull();
  });
});

describe("the evidence table", () => {
  it("files a BODYE constant under its own heading, with the sentence, never under BODYE knowledge", () => {
    replayed();
    openEvidence();
    expect(screen.queryByLabelText("BODYE knowledge evidence")).toBeNull();
    const section = screen.getByRole("table", { name: "Passive House constants evidence sources" });
    expect(within(section).getByText(bodyEConstant.label)).toBeTruthy();
    expect(within(section).queryByText("BODYE data")).toBeNull();
    expect(within(section).getByText("PH constant")).toBeTruthy();
    expect(screen.getByText(SENTENCE)).toBeTruthy();
    // Both workbook limits stay the file's.
    const file = screen.getByRole("table", { name: "Your file evidence sources" });
    expect(within(file).getByText(workbookLimit.label)).toBeTruthy();
    expect(within(file).queryByText(bodyEConstant.label)).toBeNull();
  });

  it("keeps a real BODYE dataset record under BODYE knowledge beside it", () => {
    replayed([...ledger, datasetRecord], `${answer} [${datasetRecord.ref_id}]`);
    openEvidence();
    const bodye = screen.getByRole("table", { name: "BODYE knowledge evidence sources" });
    expect(within(bodye).getByText(datasetRecord.label)).toBeTruthy();
    expect(within(bodye).queryByText(bodyEConstant.label)).toBeNull();
    const constants = screen.getByRole("table", { name: "Passive House constants evidence sources" });
    expect(within(constants).queryByText(datasetRecord.label)).toBeNull();
  });

  it("uses the Spanish heading and sentence", () => {
    localStorage.setItem("platform-locale", "es");
    replayed();
    openEvidence();
    expect(screen.getByRole("table", { name: "Constantes Passivhaus evidence sources" })).toBeTruthy();
    expect(screen.getByText(SENTENCE_ES)).toBeTruthy();
    expect(screen.queryByLabelText("Conocimiento BODYE evidence")).toBeNull();
  });
});

describe("the lane summary", () => {
  it("does not count a BODYE constant as BODYE knowledge on a reloaded turn", () => {
    replayed();
    expect(screen.queryByLabelText("From BODYE knowledge base")).toBeNull();
    expect(screen.queryByLabelText("Source: 1 BODYE data")).toBeNull();
    expect(screen.getByLabelText(SENTENCE)).toBeTruthy();
    expect(screen.getByText("1 PH constant")).toBeTruthy();
    expect(screen.getByLabelText("Source: 2 file · cached")).toBeTruthy();
  });

  it("splits a BODYE constant from a real BODYE dataset record in the same lane", () => {
    replayed([...ledger, datasetRecord], `${answer} [${datasetRecord.ref_id}]`);
    expect(screen.getByLabelText("From BODYE knowledge base")).toBeTruthy();
    expect(screen.getByLabelText("Source: 1 BODYE data")).toBeTruthy();
    expect(screen.getByText("1 PH constant")).toBeTruthy();
  });

  it("reads the live done event the same way brain.py counts it", async () => {
    let emit: ((event: StreamEvent) => void) | undefined;
    vi.mocked(ask).mockImplementation(async (opts) => {
      emit = opts.onEvent;
      await new Promise<void>(() => {});
      return "c1";
    });
    render(<I18nProvider><Conversation onCoordinateClick={() => {}}
      initialQuestion={{ text: "Which limits apply?", id: 1 }} /></I18nProvider>);
    await waitFor(() => expect(emit).toBeTypeOf("function"));
    await act(async () => {
      emit!({ type: "text", text: answer });
      // `done.lanes` is `lanes[ref.lane] += 1` over the final ledger (brain.py),
      // which is exactly what `laneCountsFromLedger` reproduces on reload.
      emit!({ type: "done", ledger, lanes: laneCountsFromLedger(ledger), usage: {},
        disclaimer: "", publication: limitFixture.publication } as unknown as StreamEvent);
    });
    expect(screen.queryByLabelText("From BODYE knowledge base")).toBeNull();
    expect(screen.queryByLabelText("Source: 1 BODYE data")).toBeNull();
    expect(screen.getByText("1 PH constant")).toBeTruthy();
  });
});

describe("a constant saved before limit_source existed", () => {
  const cites = `The peak heating load limit is 10 W/m² [${legacyConstant.ref_id}]; `
    + `PER is read from the workbook [${workbookLimit.ref_id}].`;

  it("is the shape the old read_file minted: a fallback record with no limit_source", () => {
    expect(legacyConstant).toMatchObject({ kind: "record", lane: "reference_data",
      dataset: "platform BODYE Classic fallback limits" });
    expect(legacyConstant).not.toHaveProperty("limit_source");
  });

  it("is still named the platform's constant on the chip", () => {
    render(<I18nProvider><CitationChip ref_={legacyConstant} onCoordinateClick={() => {}} /></I18nProvider>);
    expect(screen.queryByLabelText(/BODYE knowledge/i)).toBeNull();
    expect(screen.getByLabelText(`${SENTENCE}: ${legacyConstant.label}`)).toBeTruthy();
  });

  it("is filed and counted as a constant on a reloaded thread", () => {
    replayed([legacyConstant, workbookLimit], cites);
    expect(screen.queryByLabelText("From BODYE knowledge base")).toBeNull();
    expect(screen.getByText("1 PH constant")).toBeTruthy();
    openEvidence();
    const section = screen.getByRole("table", { name: "Passive House constants evidence sources" });
    expect(within(section).getByText(legacyConstant.label)).toBeTruthy();
    expect(within(section).getByText("PH constant")).toBeTruthy();
    expect(within(section).queryByText("BODYE data")).toBeNull();
  });
});

describe("the saved answer", () => {
  const exported = (refs: EvidenceRef[], content: string) =>
    new DOMParser().parseFromString(renderAnswerHtml(replayedTurn(refs, content), {
      conversationTitle: "Limits", conversationId: "c1", turnId: "server-turn",
      turnIdIsServerSide: true, exportedAt: "2026-09-30T12:00:00Z", locale: "en",
      t: (key, vars) => translate("en", key, vars),
    }), "text/html");
  const disclaimer = (doc: Document) => doc.querySelector(".disclaimer")!.textContent!;

  it("does not call a turn that cites only a carried constant corpus-sourced", () => {
    // A follow-up turn: the constant was carried from the turn that read the
    // workbook, and it is the only ref cited here.
    const doc = exported([bodyEConstant], `The peak heating load limit is 10 W/m² [${bodyEConstant.ref_id}].`);
    expect(disclaimer(doc)).not.toMatch(/knowledge corpus|no workbook was opened/i);
    expect(disclaimer(doc)).toContain("Passive House constant applied by this platform");
    expect(doc.querySelector(".meta")!.textContent).toContain("bodye_constant");
    expect(doc.querySelector(".meta")!.textContent).not.toContain("reference_data");
  });

  it("names the constant in its evidence row and keeps the workbook disclaimer for a workbook answer", () => {
    const doc = exported(ledger, answer);
    const row = Array.from(doc.querySelectorAll("tbody tr"))
      .find((r) => r.textContent?.includes(bodyEConstant.ref_id))!;
    expect(row.textContent).toContain("reference_data · PH constant");
    expect(disclaimer(doc)).toBe(translate("en", "export.disclaimer"));
  });
});
