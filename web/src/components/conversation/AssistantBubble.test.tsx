/**
 * `AssistantBubble`'s turn footer (U7 + U10) — when the integrity chips and the
 * trajectory toggle appear, and the two cases where the toggle must NOT.
 *
 * The assertions that earn their place here are the negative ones. A footer that
 * shows a toggle whenever it can is easy and wrong: `GET
 * /conversations/{cid}/trace` defaults to "the latest turn of this
 * conversation", so a toggle rendered without the BACKEND's own turn id would,
 * on every turn but the newest, print another turn's rounds and durations under
 * this turn's answer — a fabricated provenance dressed as an audit trail, which
 * is the single failure this panel exists to prevent. `traceable` is the rule,
 * and it is exported so it can be asserted without rendering the whole bubble;
 * the render tests below check that the JSX actually obeys it.
 *
 * `Turn.id` vs `Turn.serverTurnId` is the trap these tests are shaped around.
 * The first is `crypto.randomUUID()` minted in this repo's own `newTurn` and the
 * server has never seen it; only the second can key a `turn_events` read.
 */
import { beforeEach, describe, expect, it } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { I18nProvider } from "@/lib/i18n";
import {
  AssistantBubble,
  integrityRowVisible,
  traceable,
} from "./AssistantBubble";
import { newTurn, type Turn } from "./turn-model";

beforeEach(() => {
  localStorage.setItem("platform-locale", "en");
});

function assistantTurn(over: Partial<Turn> = {}): Turn {
  const t = newTurn("assistant");
  t.streaming = false;
  t.text = "Heating demand is 80.99 kWh/(m²a).";
  return { ...t, ...over };
}

function mount(turn: Turn, conversationId?: string, isLast = false) {
  return render(
    <I18nProvider>
      <AssistantBubble
        turn={turn}
        onCoordinateClick={() => {}}
        onRetry={() => {}}
        isLast={isLast}
        conversationId={conversationId}
      />
    </I18nProvider>,
  );
}

const TOGGLE = "Show or hide the turn trajectory";

// ── the answer comes first ────────────────────────────────────────────────────
//
// The turn used to render phase strip → reasoning → tool cards → answer, so a
// reader who came for a number scrolled past the working to reach it. The order
// is inverted once the turn is done: answer, then the working behind one line.
// While it streams the working leads, because it is the only thing there is.

describe("the working is disclosed, not prepended", () => {
  function withTools(over: Partial<Turn> = {}): Turn {
    const turn = assistantTurn(over);
    turn.toolCalls = [
      // Narrated as "Break down the KPI" — the row is located by its NAME, not
      // by the tool's identifier, because that is what a reader sees.
      { type: "tool_call", id: "c1", name: "kpi_breakdown", args: {}, round: 0 },
      { type: "tool_call", id: "c2", name: "read_cell", args: {}, round: 0 },
    ];
    return turn;
  }

  it("hides the tool calls behind a disclosure once the turn is done", () => {
    mount(withTools(), "c1");
    // The answer is present...
    expect(screen.getByText(/Heating demand is/)).toBeTruthy();
    // ...and the working is not, until asked for.
    expect(screen.queryByRole("button", { name: /Break down the KPI/ })).toBeNull();
  });

  it("names how much working there is, and opens it", () => {
    mount(withTools(), "c1");
    const toggle = screen.getByRole("button", {
      name: "How this was worked out — 2 tool calls",
    });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(toggle);
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    expect(screen.getByRole("button", { name: /Break down the KPI/ })).toBeTruthy();
  });

  it("shows the working IN PLACE while the turn is still streaming", () => {
    // Live, the process is the only thing to look at — there is no answer yet to
    // put first, and hiding it would leave a blank card for minutes.
    mount(withTools({ streaming: true, text: "" }), "c1");
    expect(screen.getByRole("button", { name: /Break down the KPI/ })).toBeTruthy();
    expect(
      screen.queryByRole("button", { name: /How this was worked out/ }),
    ).toBeNull();
  });

  it("renders no disclosure at all when there was no working", () => {
    // A corpus-only answer runs no tools and reasons in no visible channel; an
    // empty toggle under every one of those would be furniture.
    mount(assistantTurn(), "c1");
    expect(
      screen.queryByRole("button", { name: /How this was worked out/ }),
    ).toBeNull();
  });
});

describe("traceable — the rule, before any DOM", () => {
  it("is true only when BOTH ids are known", () => {
    expect(traceable(assistantTurn({ serverTurnId: "srv-1" }), "c1")).toBe(true);
  });

  it("is false without a conversation id — there is no route to call", () => {
    expect(traceable(assistantTurn({ serverTurnId: "srv-1" }), undefined)).toBe(
      false,
    );
  });

  it("is false without the backend's turn id, even with a conversation", () => {
    expect(traceable(assistantTurn(), "c1")).toBe(false);
  });

  it("does NOT accept the client-side Turn.id as a substitute", () => {
    // `newTurn` mints `id` with `crypto.randomUUID()`. It is a real, non-empty
    // string the server has never seen; passing it to the trace route would
    // return an empty turn at best and, if it were dropped in favour of the
    // route's default, another turn's trace at worst.
    const turn = assistantTurn();
    expect(turn.id).toBeTruthy();
    expect(turn.serverTurnId).toBeUndefined();
    expect(traceable(turn, "c1")).toBe(false);
  });
});

describe("integrityRowVisible — one source of truth with the chips", () => {
  it("is false for a turn that said nothing about itself", () => {
    expect(integrityRowVisible(assistantTurn())).toBe(false);
  });

  it("is false for a clean turn", () => {
    expect(
      integrityRowVisible(
        assistantTurn({ usage: { tool_failures: 0, refused_calls: 0 } }),
      ),
    ).toBe(false);
  });

  it("is true as soon as one counter has something to say", () => {
    expect(
      integrityRowVisible(assistantTurn({ usage: { refused_calls: 1 } })),
    ).toBe(true);
  });
});

describe("the turn footer, rendered", () => {
  it("offers the trajectory toggle when the turn can be named to the server", () => {
    mount(assistantTurn({ serverTurnId: "srv-1" }), "c1");
    expect(screen.getByRole("button", { name: TOGGLE })).toBeTruthy();
  });

  it("hides the toggle when the backend never named this turn", () => {
    // A pre-Wave-0 stored row: `messages.header_json` is NULL, so there is no
    // `turn_id`. Hidden, not guessed.
    mount(assistantTurn(), "c1");
    expect(screen.queryByRole("button", { name: TOGGLE })).toBeNull();
  });

  it("hides the toggle before the thread has an id", () => {
    mount(assistantTurn({ serverTurnId: "srv-1" }), undefined);
    expect(screen.queryByRole("button", { name: TOGGLE })).toBeNull();
  });

  it("shows nothing at all while the turn is still streaming", () => {
    // `usage` and the turn id both arrive with `done`; a footer built from
    // either mid-stream would be describing a turn that has not finished
    // happening.
    mount(
      assistantTurn({
        streaming: true,
        usage: { tool_failures: 3 },
        serverTurnId: "srv-1",
      }),
      "c1",
    );
    expect(screen.queryByRole("button", { name: TOGGLE })).toBeNull();
    expect(screen.queryByLabelText("Tool failures: 3")).toBeNull();
  });

  it("shows a chip for a flagged counter", () => {
    mount(assistantTurn({ usage: { citation_value_mismatches: 2 } }), "c1");
    expect(
      screen.getByLabelText("Citation value mismatches: 2"),
    ).toBeTruthy();
  });

  it("shows no chip — and no empty footer row — for a clean turn", () => {
    // The whole row is gated on the same predicate the chips use, so a clean
    // turn with no toggle leaves no 0.75rem gap under every answer.
    const { container } = mount(
      assistantTurn({
        usage: { citation_value_mismatches: 0, tool_failures: 0 },
      }),
      undefined,
    );
    expect(screen.queryByRole("listitem")).toBeNull();
    expect(container.textContent).not.toContain("Show trajectory");
  });

  it("leaves the Continue chip alone — the footer is additive", () => {
    // The honest-cut affordance that shipped before this wave is unchanged, and
    // all three render on the same turn. A regression here would be a feature
    // lost to a layout edit, which CLAUDE.md counts as a gate failure.
    mount(
      assistantTurn({
        turnCut: true,
        serverTurnId: "srv-1",
        usage: { refused_calls: 1 },
      }),
      "c1",
      true,
    );
    // The name lost its leading "▶" in F3: the glyph used to be baked into the
    // translated string itself, which made it part of the accessible name — a
    // screen reader announced "black right-pointing triangle Continue". Every
    // other decorative glyph in the app is wrapped in aria-hidden; this one
    // could not be, because it was inside the string. It is a Lucide icon now
    // and the string is words only. The assertion this test exists for is
    // unchanged: the chip is still there and still reachable BY NAME.
    expect(
      screen.getByRole("button", { name: "Continue — run what is pending" }),
    ).toBeTruthy();
    expect(screen.getByRole("button", { name: TOGGLE })).toBeTruthy();
    expect(screen.getByLabelText("Refused calls: 1")).toBeTruthy();
  });
});

// ── the error card's way out (F5.1) ──────────────────────────────────────────
//
// `events.error(message, guidance)` has three producers in `brain.py` — an
// unusable provider, a turn that raised, a turn that gathered evidence and never
// answered — and the card showed the message alone. The guidance is often the
// only thing that says whether Retry is even the right move: "set the key and
// restart the backend" is not a retry.

describe("the error card's guidance", () => {
  const GUIDANCE = "Set DEEPSEEK_API_KEY in ai-svc/.env and restart the backend.";

  it("is shown under the error detail", () => {
    mount(assistantTurn({
      errorMessage: "The 'deepseek' provider is not usable.",
      errorGuidance: GUIDANCE,
    }));
    expect(screen.getByText(GUIDANCE)).toBeTruthy();
    expect(screen.getByText(/provider is not usable/)).toBeTruthy();
  });

  it("comes BEFORE the Retry button", () => {
    // The guidance often says retrying is the wrong move. A reader who reaches
    // the control first has been answered by it.
    const { container } = mount(assistantTurn({
      errorMessage: "boom",
      errorGuidance: GUIDANCE,
      retryMessage: "ask again",
    }));
    const text = container.textContent ?? "";
    expect(text.indexOf(GUIDANCE)).toBeGreaterThan(-1);
    expect(text.indexOf("Retry")).toBeGreaterThan(-1);
    expect(text.indexOf(GUIDANCE)).toBeLessThan(text.indexOf("Retry"));
  });

  it("renders nothing extra when the producer sent no guidance", () => {
    // Two of the platform's error paths carry one and the generic 500 does not;
    // an empty element there reads as a sentence that failed to load.
    mount(assistantTurn({ errorMessage: "POST /ask → 500" }));
    expect(screen.getByText("POST /ask → 500")).toBeTruthy();
    expect(screen.queryByText(GUIDANCE)).toBeNull();
  });

  it("is not shown on a turn that did not error", () => {
    // `errorGuidance` without `errorMessage` is not a state the stream can
    // produce, and rendering advice beside a good answer reads as a warning.
    mount(assistantTurn({ errorGuidance: GUIDANCE }));
    expect(screen.queryByText(GUIDANCE)).toBeNull();
  });
});
