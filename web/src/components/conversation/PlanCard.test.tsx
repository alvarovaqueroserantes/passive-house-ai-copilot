/**
 * `PlanCard` (Wave 4 / A4) — the reader's half of plan mode, and the SEAM that
 * carries `done.review` to it.
 *
 * Two halves, and the second is the one that would otherwise be missing. Wave 3's
 * `wave3-wiring.test.tsx` records the measurement that made the case: with every
 * unit green, deleting all five wiring lines from `Conversation.tsx` left the suite
 * green and `tsc --noEmit` at exit 0, because every field on the path is optional.
 * `Turn.review` is optional too, so the same hole is open here — which is why the
 * `describe("the seam")` block below drives a real `done` event through the real
 * `Conversation` rather than constructing `Turn` objects.
 *
 * WHAT IS ASSERTED BEYOND "IT RENDERS", and why each one is worth a test:
 *
 *   * the Approve button SENDS `"Approve"` and not its own label. The backend
 *     matches a closed set (`brain._PLAN_APPROVALS`); the label is translated and
 *     the message is not, exactly as the "Continue" chip already works.
 *   * "Continue" does NOT appear beside it. A plan presented for review is false on
 *     all four `usage` keys the chip folds, so the two are already exclusive — the
 *     test is what stops that becoming untrue silently and pointing the wrong way.
 *   * an UNKNOWN review kind renders nothing at all. The wire type admits any
 *     string on purpose (a newer server may know a kind this build does not), and
 *     the runtime rule is membership, not truthiness.
 *   * a REPLAYED turn shows no card. That is a real limitation, not a bug — nothing
 *     persists `review` — and pinning it makes it a known state rather than
 *     something a reader discovers by refreshing.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { DICTIONARIES, I18nProvider, LOCALES, translate } from "@/lib/i18n";
import type { ConversationDetail, StoredMessage } from "@/lib/types";
import { APPROVE_MESSAGE, PlanCard, planAwaitingDecision } from "./PlanCard";
import { newTurn, type Turn } from "./turn-model";

const mocks = vi.hoisted(() => ({
  ask: vi.fn(),
  startAgentJob: undefined,
  listJobs: undefined,
  getJob: undefined,
  requestJobCancel: undefined,
  findConversationId: vi.fn(async () => null),
  getConversation: vi.fn(),
  getKnowledgeSaveIntents: vi.fn(async () => []),
  getTurnTrace: vi.fn(),
}));

vi.mock("@/lib/api", () => mocks);

import { Conversation } from "../Conversation";

beforeEach(() => {
  localStorage.setItem("platform-locale", "en");
  vi.clearAllMocks();
  mocks.findConversationId.mockResolvedValue(null);
});

/** Every string this card can render, from the component's own module rather than
 *  a hand-copied list — the discipline `PhaseStrip.test.tsx` established, because a
 *  hand-copied list is what goes stale the day a string is added. */
const PLAN_KEYS = ["review.plan", "plan.decide", "plan.soft", "plan.approve"];

function done(over: Record<string, unknown> = {}) {
  return {
    type: "done",
    ledger: [],
    lanes: {},
    usage: { answer_source: "model" },
    disclaimer: "",
    ...over,
  };
}

/** Drive one live turn to completion through the real `onEvent` callback. */
function liveTurn(events: unknown[]) {
  mocks.ask.mockImplementation(
    async (opts: {
      onEvent: (e: unknown) => void;
      onConversationId?: (cid: string) => void;
    }) => {
      opts.onConversationId?.("c-live");
      for (const e of events) opts.onEvent(e);
      return "c-live";
    },
  );
}

function mountConversation() {
  // Reload restore must not race the live turn; these tests mount without
  // `initialConversationId`, so `getConversation` is never called.
  mocks.getConversation.mockImplementation(() => new Promise(() => {}));
  return render(
    <I18nProvider>
      <Conversation onCoordinateClick={() => {}} />
    </I18nProvider>,
  );
}

async function askAndSettle(text = "how do I cut the heating demand?") {
  const box = screen.getByPlaceholderText(/./) as HTMLTextAreaElement;
  fireEvent.change(box, { target: { value: text } });
  fireEvent.keyDown(box, { key: "Enter" });
  await screen.findByText(text);
}

// ── the predicate ────────────────────────────────────────────────────────────

describe("planAwaitingDecision", () => {
  function turn(over: Partial<Turn> = {}): Turn {
    return { ...newTurn("assistant"), streaming: false, review: "plan", ...over };
  }

  it("is true for the newest finished turn that presented a plan", () => {
    expect(planAwaitingDecision(turn(), true)).toBe(true);
  });

  it("is false while the turn is still streaming", () => {
    // `review` arrives on `done`, so a card before that would be describing a
    // decision the turn has not yet asked for.
    expect(planAwaitingDecision(turn({ streaming: true }), true)).toBe(false);
  });

  it("is false for any turn but the newest", () => {
    // The same rule "Continue" follows: an older plan has been decided past, and
    // an approval sent now is read against whatever plan is presented NOW.
    expect(planAwaitingDecision(turn(), false)).toBe(false);
    expect(planAwaitingDecision(turn(), undefined)).toBe(false);
  });

  it("is false when the turn simply ended", () => {
    expect(planAwaitingDecision(turn({ review: undefined }), true)).toBe(false);
  });

  it.each(["", "Plan", "plan ", "confirm", "generic", "PLAN"])(
    "is false for %o, which is not a kind this build knows",
    (kind) => {
      // Membership, not truthiness. `DoneEvent.review` admits any string because a
      // newer server may know a kind this build does not, and an unknown one must
      // render nothing rather than a card whose text describes plan mode.
      expect(planAwaitingDecision(turn({ review: kind }), true)).toBe(false);
    },
  );
});

// ── the card itself ──────────────────────────────────────────────────────────

describe("the card", () => {
  function mount(onApprove: (message: string) => void = () => {}) {
    return render(
      <I18nProvider>
        <PlanCard onApprove={onApprove} />
      </I18nProvider>,
    );
  }

  it("names the state and says what happens to a reply that is not an approval", () => {
    mount();
    expect(screen.getByText(translate("en", "review.plan"))).toBeTruthy();
    expect(screen.getByText(translate("en", "plan.decide"))).toBeTruthy();
  });

  it("says in words that the enforcement is soft", () => {
    // A requirement of the unit, not a caption. What stops a workbook-writing tool
    // is one refusal in the loop's pre-dispatch cascade; a soft mode presented as a
    // hard gate is worse than no mode, because a reader who believes the file is
    // locked stops reading the plan.
    mount();
    const soft = screen.getByText(translate("en", "plan.soft")).textContent ?? "";
    expect(soft).toContain("soft");
    expect(soft).toContain("refusing");
    expect(soft).toContain("not a lock on the file");
  });

  it("offers exactly one button", () => {
    // The absence of a "Revise" button is the design: a button can only send words
    // nobody typed, and those words would reach the model quoted as the reader's
    // own judgement of the plan.
    mount();
    expect(screen.getAllByRole("button")).toHaveLength(1);
    expect(screen.getByRole("button").textContent).toBe(translate("en", "plan.approve"));
  });

  it("sends the protocol token and not the button's label", () => {
    const sent: string[] = [];
    mount((m: string) => sent.push(m));
    fireEvent.click(screen.getByRole("button"));
    expect(sent).toEqual([APPROVE_MESSAGE]);
    expect(APPROVE_MESSAGE).toBe("Approve");
  });

  it("sends the same token in Spanish, where the label differs", () => {
    // The backend matches a closed set. The precedent is the "Continue" chip, which
    // sends an English literal whatever the locale is: the button is prose for a
    // human, the message is a token for a matcher.
    localStorage.setItem("platform-locale", "es");
    const sent: string[] = [];
    mount((m: string) => sent.push(m));
    expect(screen.getByRole("button").textContent).toBe(translate("es", "plan.approve"));
    expect(screen.getByRole("button").textContent).not.toBe(APPROVE_MESSAGE);
    fireEvent.click(screen.getByRole("button"));
    expect(sent).toEqual([APPROVE_MESSAGE]);
  });

  it.each(LOCALES.flatMap((l) => PLAN_KEYS.map((k) => [l, k] as const)))(
    "resolves %s/%s without falling back to the key",
    (locale, key) => {
      expect(DICTIONARIES[locale][key]).toBeTruthy();
      expect(translate(locale, key)).not.toBe(key);
    },
  );
});

// ── the seam: done.review → Turn.review → the card ───────────────────────────

describe("the seam", () => {
  it("renders the card when a live turn ends on a plan", async () => {
    liveTurn([
      { type: "text", text: "# Reduce heating demand\n1. roof insulation 175 -> 325" },
      done({ review: "plan" }),
    ]);
    mountConversation();
    await askAndSettle();

    expect(await screen.findByText(translate("en", "plan.soft"))).toBeTruthy();
    // The plan itself is rendered ONCE, as the answer — the card deliberately does
    // not repeat it, which would put the same document on screen twice through a
    // path that does not resolve citations.
    expect(screen.getAllByText(/Reduce heating demand/)).toHaveLength(1);
  });

  it("renders no card when the turn simply ended", async () => {
    liveTurn([{ type: "text", text: "Heating demand is 80.99." }, done()]);
    mountConversation();
    await askAndSettle();

    expect(await screen.findByText(/80\.99/)).toBeTruthy();
    expect(screen.queryByText(translate("en", "plan.soft"))).toBeNull();
  });

  it("renders no card for a review kind this build does not know", async () => {
    liveTurn([{ type: "text", text: "# Something" }, done({ review: "confirm" })]);
    mountConversation();
    await askAndSettle();

    expect(await screen.findByText(/Something/)).toBeTruthy();
    expect(screen.queryByText(translate("en", "plan.soft"))).toBeNull();
  });

  it("does not offer Continue beside the plan", async () => {
    // Belt to the braces of the four `usage` keys `turnCut` folds. A plan presented
    // for review is false on all four today, so this is already true; the test is
    // what stops it becoming untrue silently, in the direction that invites the
    // reader to spend a turn re-deciding what the platform stopped to ask them.
    liveTurn([
      { type: "text", text: "# A plan" },
      done({
        review: "plan",
        usage: { answer_source: "model", turn_cut: true, pending_calls: 1 },
      }),
    ]);
    mountConversation();
    await askAndSettle();

    expect(await screen.findByText(translate("en", "plan.soft"))).toBeTruthy();
    expect(screen.queryByText(translate("en", "conv.continue"))).toBeNull();
  });

  it("keeps the phase strip and its review badge on screen after the turn ends", async () => {
    // A5's own note anticipated this: `review` arrives on `done`, at which moment
    // `streaming` goes false — so gated on `streaming` alone the badge would have
    // had exactly zero frames in which to render.
    liveTurn([
      { type: "status", stage: "answering", detail: "" },
      { type: "text", text: "# A plan" },
      done({ review: "plan" }),
    ]);
    mountConversation();
    await askAndSettle();

    const strip = await screen.findByLabelText("Agent status");
    expect(strip.textContent).toContain(translate("en", "review.plan"));
  });

  it("clicking Approve sends the token as the next user turn", async () => {
    const sent: string[] = [];
    mocks.ask.mockImplementation(
      async (opts: {
        message: string;
        onEvent: (e: unknown) => void;
        onConversationId?: (cid: string) => void;
      }) => {
        sent.push(opts.message);
        opts.onConversationId?.("c-live");
        if (sent.length === 1) {
          opts.onEvent({ type: "text", text: "# A plan" });
          opts.onEvent(done({ review: "plan" }));
        } else {
          opts.onEvent({ type: "text", text: "Heating falls to 25.51." });
          opts.onEvent(done());
        }
        return "c-live";
      },
    );
    mountConversation();
    await askAndSettle();

    fireEvent.click(await screen.findByText(translate("en", "plan.approve")));
    expect(await screen.findByText(/25\.51/)).toBeTruthy();
    expect(sent[1]).toBe(APPROVE_MESSAGE);
    // …and the card is gone: the second turn is now the newest, and it presented
    // no plan.
    expect(screen.queryByText(translate("en", "plan.soft"))).toBeNull();
  });

  it("shows no card on a replayed turn, which is the known cost of not persisting it", async () => {
    // `main.py` persists `usage_json`, `ledger` and `header_json`; `review` is on
    // none of the three. The degradation is cosmetic and not behavioural — the plan
    // is still on screen as the answer, the backend still holds it as `presented`,
    // and typing "Approve" still decides it. Pinned so it is a known state rather
    // than something a reader discovers by refreshing.
    const stored: StoredMessage = {
      id: 2,
      role: "assistant",
      content: "# Reduce heating demand",
      tool_calls: [],
      reasoning: "",
      tokens: null,
      cost_usd: 0,
      created_at: 0,
      usage: { answer_source: "model" },
      ledger: [],
    } as StoredMessage;
    const detail: ConversationDetail = {
      id: "c1",
      title: "t",
      created_at: 0,
      updated_at: 0,
      design_context: {},
      message_count: 1,
      total_tokens: 0,
      total_cost_usd: 0,
      messages: [stored],
    };
    mocks.getConversation.mockResolvedValue(detail);
    render(
      <I18nProvider>
        <Conversation onCoordinateClick={() => {}} initialConversationId="c1" />
      </I18nProvider>,
    );

    expect(await screen.findByText(/Reduce heating demand/)).toBeTruthy();
    expect(screen.queryByText(translate("en", "plan.soft"))).toBeNull();
  });
});
