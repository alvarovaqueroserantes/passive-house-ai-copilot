/**
 * Conversation-level tests for the streaming citation ledger (D1).
 *
 * `citation-parse.test.tsx` covers what `parseCitations` does when it is HANDED
 * a ledger. This file covers who hands it one, which is where D1 actually
 * lived: `case "evidence"` was an empty `break` whose comment claimed refs
 * "are accumulated here", so `turn.ledger` stayed `undefined` for the whole
 * answering phase and every real citation rendered greyed and
 * `aria-label="Unverified citation"` until `done` landed.
 *
 * These drive the component through the real `onEvent` callback with real-shaped
 * events, so they fail if the accumulation is removed, if it is rebuilt instead
 * of merged, or if `done` stops replacing.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import { renderToStaticMarkup } from "react-dom/server";
import { parseCitations } from "./conversation/citation-parse";
import { I18nProvider } from "@/lib/i18n";
import type { EvidenceRef, StreamEvent } from "@/lib/types";

// `Conversation` reaches the network through exactly these three. `ask` is the
// one under test — the other two are background work the component starts on
// its own (a conversation-id poll, and reload restore) and neither is what
// these tests are about, so they are promises that never settle: no timers, no
// state updates after the test, nothing to leak into the next one.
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
import { Conversation } from "./Conversation";

// ── fixtures ──────────────────────────────────────────────────────────────────

const A = "c9f3a1b2c7d"; // ref_id shape: one lowercase letter + 10 hex
const B = "d1234567890";

const cellRef = (ref_id: string, coordinate = "Heating!O21"): EvidenceRef => ({
  ref_id,
  kind: "cell",
  lane: "file_graph",
  label: coordinate,
  coordinate,
});

// ── driving one turn ──────────────────────────────────────────────────────────

let emit: ((e: StreamEvent) => void) | undefined;

beforeEach(() => {
  emit = undefined;
  // The chips' accessible names come from the dictionary, so the assertions
  // below have to know which dictionary. `I18nProvider` resolves the locale via
  // detectLocale(), which reads this key first.
  localStorage.setItem("platform-locale", "en");
  vi.mocked(ask).mockImplementation(async (opts) => {
    emit = opts.onEvent;
    // Hold the stream open forever: every assertion in this file is about what
    // the reader sees WHILE the answer is arriving, and a resolved `ask` would
    // run the component's `finally` and end the turn.
    await new Promise<void>(() => {});
    return "conv-test";
  });
});

/** Mount the component and let it auto-send its question, exactly as the
 *  Briefing surface does — that is the real path into `send()`. */
async function startTurn() {
  render(
    <I18nProvider>
      <Conversation
        onCoordinateClick={() => {}}
        initialQuestion={{ text: "What is the heating demand?", id: 1 }}
      />
    </I18nProvider>,
  );
  await waitFor(() => expect(typeof emit).toBe("function"));
}

async function stream(...events: StreamEvent[]) {
  await act(async () => {
    for (const e of events) emit!(e);
  });
}

/** The answer card only — the evidence table renders the same coordinates, and
 *  the claim under test is about the PROSE. */
function answer(): HTMLElement {
  const el = document.querySelector(".md-answer");
  if (!el) throw new Error("no answer card rendered");
  return el as HTMLElement;
}

const chip = (coordinate = "Heating!O21") =>
  within(answer()).queryByRole("button", { name: `Inspect ${coordinate}` });

// ── the fix ───────────────────────────────────────────────────────────────────

describe("streaming citations — the ledger the evidence event builds", () => {
  it("a citation of a ref the `evidence` event delivered is a CHIP mid-stream", async () => {
    await startTurn();
    await stream(
      { type: "text", text: "Heating demand is 80.9 kWh/(m²a) " },
      { type: "evidence", refs: [cellRef(A)] },
      { type: "text", text: `[${A}] on the reference workbook.` },
    );

    // No `done` has been sent — the turn is still streaming.
    expect(screen.getByText("What is the heating demand?")).toBeTruthy();
    expect(chip()).toBeTruthy();
    // …and the screen reader is NOT told this verified citation is unverified.
    expect(screen.queryByLabelText("Unverified citation")).toBeNull();
    expect(within(answer()).queryByText("[?]")).toBeNull();
  });

  it("the ref may arrive BEFORE the prose that cites it, or after — same chip", async () => {
    await startTurn();
    await stream(
      { type: "evidence", refs: [cellRef(A)] },
      { type: "text", text: `Heating demand is 80.9 kWh/(m²a) [${A}].` },
    );
    expect(chip()).toBeTruthy();
    expect(screen.queryByLabelText("Unverified citation")).toBeNull();
  });

  it("a citation of an id NO evidence event delivered still renders unverified", async () => {
    // The honest half of the same behaviour: the client resolves against the
    // backend's ledger and nothing else, so an id that never became citable is
    // still marked — the fix widens what resolves, it does not weaken the check.
    await startTurn();
    await stream(
      { type: "evidence", refs: [cellRef(A)] },
      { type: "text", text: `Load is 31.5 W/m² [${B}].` },
    );
    expect(screen.getByLabelText("Unverified citation")).toBeTruthy();
    expect(within(answer()).getByText("[?]").getAttribute("title")).toBe(
      `Unverified citation: ${B}`,
    );
  });
});

describe("streaming citations — evidence MERGES, done REPLACES", () => {
  it("a second evidence event does not un-resolve the first event's refs", async () => {
    // brain.py:4459 emits the DELTA (`fresh`), not the cumulative set, despite
    // the docstring in events.py:158. Rebuilding `turn.ledger` from
    // `event.refs` alone would pass every test above and still drop the first
    // tool's citations the moment a second tool returned. This is that test.
    await startTurn();
    await stream(
      { type: "evidence", refs: [cellRef(A)] },
      { type: "text", text: `Heating is 80.9 [${A}] and PER is 119.4 [${B}].` },
      { type: "evidence", refs: [cellRef(B, "Verification!I36")] },
    );
    expect(chip("Heating!O21")).toBeTruthy();
    expect(chip("Verification!I36")).toBeTruthy();
    expect(screen.queryByLabelText("Unverified citation")).toBeNull();
  });

  it("`done` REPLACES: a ref that streamed but is absent from done.ledger goes back to unverified", async () => {
    // `done.ledger` is the authoritative final set and may be SMALLER than what
    // streamed. If `case "done"` were ever changed to merge, the mid-stream
    // claim would become permanent and this would fail.
    await startTurn();
    await stream(
      { type: "evidence", refs: [cellRef(A)] },
      { type: "text", text: `Heating demand is 80.9 kWh/(m²a) [${A}].` },
    );
    expect(chip()).toBeTruthy();

    await stream({
      type: "done",
      ledger: [], // the ref stopped being citable
      lanes: {},
      usage: {},
      disclaimer: "",
    });
    expect(chip()).toBeNull();
    expect(screen.getByLabelText("Unverified citation")).toBeTruthy();
  });

  it("`done` still resolves everything it does carry", async () => {
    await startTurn();
    await stream(
      { type: "text", text: `Heating demand is 80.9 kWh/(m²a) [${A}].` },
      {
        type: "done",
        ledger: [cellRef(A)],
        lanes: { file_graph: 1 },
        usage: {},
        disclaimer: "",
      },
    );
    expect(chip()).toBeTruthy();
    expect(screen.queryByLabelText("Unverified citation")).toBeNull();
  });
});

describe("a turn that never reaches `done` keeps no verified citation", () => {
  // Found by review, 3,248 render cases: the first version of this fix changed
  // TWO states, not one. `ai-svc/app/main.py` assigns `ledger` only inside
  // `elif kind == "done"` and persists NULL otherwise, so a turn that ends on
  // `error` or Stop is replayed from an empty Map. Before this, such a turn
  // showed a verified chip on screen and "Unverified citation" after a reload —
  // D1 with a different trigger, and Stop is a button in the composer.
  //
  // The rule is the one `case "done"` already states: the streaming ledger is a
  // running best guess, `done`'s is the record. No `done`, no record.

  it("an `error` after an evidence event leaves no chip behind", async () => {
    await startTurn();
    await stream(
      { type: "evidence", refs: [cellRef(A)] },
      { type: "text", text: `Heating demand is 80.9 kWh/(m²a) [${A}].` },
    );
    expect(chip()).toBeTruthy();          // …verified while it was still live

    await stream({ type: "error", message: "the recalculation timed out" });

    expect(chip()).toBeNull();
    expect(screen.getByLabelText("Unverified citation")).toBeTruthy();
  });

  it("the error's guidance reaches the screen (F5.1)", async () => {
    // THE WIRE HALF. `events.error` carries an optional `guidance` and three
    // producers in `brain.py` fill it; the client read `event.message` and threw
    // the rest away, so the card was a dead end with a Retry button on it.
    await startTurn();
    await stream({
      type: "error",
      message: "The 'deepseek' provider is not usable.",
      guidance: "Set DEEPSEEK_API_KEY in ai-svc/.env and restart the backend.",
    });
    expect(screen.getByText(/Set DEEPSEEK_API_KEY/)).toBeTruthy();
  });

  it("an error with no guidance still renders, and adds nothing", async () => {
    // The generic 500 path sends none. An empty element there reads as a
    // sentence that failed to load.
    await startTurn();
    await stream({ type: "error", message: "the recalculation timed out" });
    expect(screen.getByText(/recalculation timed out/)).toBeTruthy();
    expect(screen.queryByText(/DEEPSEEK_API_KEY/)).toBeNull();
  });

  it("the partial ANSWER survives the error — only the verification claim drops", async () => {
    await startTurn();
    await stream(
      { type: "evidence", refs: [cellRef(A)] },
      { type: "text", text: `Heating demand is 80.9 kWh/(m²a) [${A}].` },
      { type: "error", message: "the recalculation timed out" },
    );
    // The prose the user already read must not vanish; this test exists so a
    // future "just clear the turn on error" cannot pass.
    expect(within(answer()).getByText(/80\.9/)).toBeTruthy();
  });

  it("what the screen shows and what a reload would show now agree", async () => {
    await startTurn();
    await stream(
      { type: "evidence", refs: [cellRef(A)] },
      { type: "text", text: `Heating demand is 80.9 kWh/(m²a) [${A}].` },
      { type: "error", message: "the recalculation timed out" },
    );
    const live = answer().innerHTML;

    // The reload path rebuilds from the stored row, and the server stores no
    // ledger for a turn that never reached `done` — `new Map([])`.
    expect(live).toContain("[?]");
    expect(live).not.toContain("Inspect Heating!O21");
  });
});

describe("what the fix does NOT do", () => {
  it("a CARRIED ref is announced, so a follow-up question cites it as a chip", async () => {
    // INVERTED 2026-08-30, and the inversion is the point.
    //
    // This test was named `RESIDUAL D1` and asserted that a carried ref stays
    // "Unverified citation" for the whole stream, because "a carried ref is never
    // in an `evidence` event, only in `done`". The backend now ANNOUNCES carried
    // refs (`_announce_carried`), so that sentence is false — and the test stayed
    // GREEN because it hand-writes the old event stream. A passing test telling
    // the next reader something untrue is the exact failure the `events.py`
    // docstring rewrite exists to prevent, one file over.
    //
    // House rule: a test that asserts a defect is inverted when the defect is
    // fixed, never deleted. What follows is the same scenario asserting the
    // behaviour that now holds.
    //
    // The original note, kept because the mechanism is still worth reading
    // (ai-svc/app/brain.py):
    //   ledger  = {}                       (3743 — this turn's refs only)
    //   carried = carried_refs(scope)      (3814 — refs from EARLIER turns)
    //   fresh   = refs not in `ledger`     (4456 — what `evidence` carries)
    //   final_ledger = list(ledger.values()) + cited_carried   (4717)
    // `_CitationScrub._known` accepts a carried id, so the bracket reaches the
    // client as a REAL id. It used to arrive ONLY in `done`, so a follow-up
    // question citing what the previous turn measured rendered greyed and
    // labelled "Unverified citation" for its whole answering phase.
    //
    // `_announce_carried` now emits those refs as an `evidence` event at the
    // start of the turn, so the chip is there from the first token. Driven
    // against the shipped backend by a reviewer:
    //   evidence  [('d1234567890', True)]
    //   text      'The PER limit is 60 kWh/(m2a) [d1234567890]. …'
    //   done      ledger=['d1234567890']  carried_citations=1
    await startTurn();
    await stream(
      { type: "evidence", refs: [cellRef(B, "Verification!I36")] },
      { type: "text", text: `PER is 119.4 kWh/(m²a) [${B}].` },
    );

    // Mid-stream, before any `done`: a chip, not an accusation.
    expect(chip("Verification!I36")).toBeTruthy();
    expect(screen.queryByLabelText("Unverified citation")).toBeNull();

    await stream({
      type: "done",
      ledger: [cellRef(B, "Verification!I36")],
      lanes: { file_graph: 1 },
      usage: {},
      disclaimer: "",
    });
    expect(chip("Verification!I36")).toBeTruthy();
  });

  it("an id embedded in a LONGER token is not resolved out of the middle of it", () => {
    // False verification, closed. `parseCitations`' embedded resolver was
    // unanchored, so it pulled a real id out of any surrounding run of hex-ish
    // characters. Review measured a VERIFIED chip for a coordinate the model
    // never cited — the id with ONE EXTRA character still matched:
    //
    //     [ref c9f3a1b2c7dd]        -> chip "Heating!O21"
    //     [c9f3a1b2c7dd of Heating] -> chip "Heating!O21"
    //     [see c9f3a1b2c7d1 below]  -> chip "Heating!O21"
    //
    // The first two reach the reader untouched by the server, because a space
    // breaks its bracket window. Over-claiming provenance is the one thing this
    // product cannot do, so this asserts the id must be a WHOLE token.
    const ledger = new Map([[A, cellRef(A)]]);
    for (const inner of [
      `${A}d`,                 // one extra hex character
      `x${A}`,                 // one extra leading character
      `${A}0 of Heating`,
      `see ${A}1 below`,
    ]) {
      const out = parseCitations(`Heating is 80.9 [${inner}].`, ledger,
                                 () => {}, undefined, (k: string) => k);
      const html = renderToStaticMarkup(<>{out}</>);
      expect(html).not.toContain("Inspect Heating!O21");
    }
    // …and the legitimate wrapped form still resolves, because the id is whole.
    const good = parseCitations(`Heating is 80.9 [ref ${A}].`, ledger,
                                () => {}, undefined, (k: string) => k);
    expect(renderToStaticMarkup(<>{good}</>)).toContain("Inspect Heating!O21");
  });

  it("the lane summary still waits for `done` — the evidence event must not set lanes", async () => {
    // `laneCountsFromLedger` would make this one line, and it would put a lane
    // summary under a half-written answer. Deliberately not done: that is a
    // visible behaviour change beyond the defect.
    await startTurn();
    await stream(
      { type: "evidence", refs: [cellRef(A)] },
      { type: "text", text: `Heating demand is 80.9 kWh/(m²a) [${A}].` },
    );
    expect(chip()).toBeTruthy();
    expect(screen.queryByLabelText("Answer sources")).toBeNull();

    // …and it appears when `done` supplies the counts, as it always has.
    await stream({
      type: "done",
      ledger: [cellRef(A)],
      lanes: { file_graph: 1 },
      usage: {},
      disclaimer: "",
    });
    expect(screen.getByLabelText("Answer sources")).toBeTruthy();
  });
});
