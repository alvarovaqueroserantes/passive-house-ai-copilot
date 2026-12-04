/**
 * The Wave 3 SEAM: `Conversation.tsx` → `Turn` → `AssistantBubble`'s footer.
 *
 * WHY THIS FILE EXISTS, measured (2026-08-31, this machine). With
 * `TrajectoryPanel`, `IntegrityChips`, `AssistantBubble` and `turn-model` all
 * green — `npx vitest run` → **259 passed** — deleting all five wiring lines
 * from `Conversation.tsx` (`t.usage`, `t.serverTurnId`, the two `done`-handler
 * fields and the `conversationId` prop) left the suite at **259 passed** and
 * `npx tsc --noEmit` at **exit 0**. Every unit was tested; the seam between them
 * was not, and because all five carry optional types the type checker had
 * nothing to say either.
 *
 * That is exactly the shape CLAUDE.md records twice about `usage_json` — a value
 * computed, sent, and read by nothing, where the instrument looks identical
 * whether or not it is connected. This file is the connection test, and it is
 * written against the RENDERED bubble rather than against `Turn` objects,
 * because "the field is set" and "the reader sees it" are different claims and
 * only the second is the product.
 *
 * WHY NOT IN `../Conversation.test.tsx`. That file exists, is committed (D1),
 * and has another writer this cycle; its `vi.mock("@/lib/api")` factory returns
 * exactly three exports and holds `ask` open forever, both of which are right
 * for what it tests and wrong for this. One writer per file, so this is a new
 * file rather than an edit to that one.
 *
 * BOTH PATHS, deliberately. A live turn takes its two fields off `done`; a
 * replayed turn takes them off `messages.header_json` and `usage_json`. The
 * failure mode being guarded is a turn that shows its trajectory until you
 * refresh the page.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import { I18nProvider } from "@/lib/i18n";
import type { ConversationDetail, StoredMessage } from "@/lib/types";

const mocks = vi.hoisted(() => ({
  ask: vi.fn(),
  startAgentJob: undefined,
  listJobs: undefined,
  getJob: undefined,
  requestJobCancel: undefined,
  findConversationId: vi.fn(async () => null),
  getConversation: vi.fn(),
  getKnowledgeSaveIntents: vi.fn(async () => []),
  // Listed so nothing can reach the network even if a panel were opened. These
  // tests never open one — a fetch escaping into jsdom is a silent unhandled
  // rejection, not a failure, which is the worst kind of green.
  getTurnTrace: vi.fn(),
}));

vi.mock("@/lib/api", () => mocks);

import { Conversation } from "../Conversation";

beforeEach(() => {
  localStorage.setItem("platform-locale", "en");
  vi.clearAllMocks();
  mocks.findConversationId.mockResolvedValue(null);
});

/** A stored assistant message.
 *
 *  `header` is attached through a cast on purpose: `_row_to_message` has
 *  returned it since Wave 0, but `StoredMessage` in types.ts does not declare it
 *  (another writer's file this cycle). A fixture that omitted it would be
 *  testing a row the backend cannot produce. */
function storedAssistant(over: {
  usage?: Record<string, unknown>;
  header?: Record<string, unknown>;
}): StoredMessage {
  return {
    id: 2,
    role: "assistant",
    content: "Heating demand is 80.99 kWh/(m2a).",
    tool_calls: [],
    reasoning: "",
    tokens: null,
    cost_usd: 0,
    created_at: 0,
    usage: over.usage ?? {},
    ledger: [],
    ...(over.header ? { header: over.header } : {}),
  } as StoredMessage;
}

function conversation(messages: StoredMessage[]): ConversationDetail {
  return {
    id: "c1",
    title: "t",
    created_at: 0,
    updated_at: 0,
    design_context: {},
    message_count: messages.length,
    total_tokens: 0,
    total_cost_usd: 0,
    messages,
  };
}

function mount(props: Partial<React.ComponentProps<typeof Conversation>> = {}) {
  return render(
    <I18nProvider>
      <Conversation onCoordinateClick={() => {}} {...props} />
    </I18nProvider>,
  );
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

const TOGGLE = "Show or hide the turn trajectory";

describe("a replayed turn keeps what the backend said about it", () => {
  it("carries usage to a chip and header.turn_id to the toggle", async () => {
    mocks.getConversation.mockResolvedValue(
      conversation([
        storedAssistant({
          usage: { refused_calls: 2, tool_failures: 0 },
          header: { turn_id: "srv-9", loop_model: "deepseek-v4-flash" },
        }),
      ]),
    );
    mount({ initialConversationId: "c1" });

    expect(await screen.findByLabelText("Refused calls: 2")).toBeTruthy();
    expect(screen.getByRole("button", { name: TOGGLE })).toBeTruthy();
  });

  it("hides the toggle for a row written before the header column existed", async () => {
    // `header_json` NULL reads back as `{}`. The chip still renders — `usage`
    // came from a different column and is real — but the turn cannot be NAMED to
    // the trace route, so no toggle is offered. This pair is what stops a later
    // edit from substituting `Turn.id` or leaning on the route's "latest turn"
    // default, either of which would caption another turn's rounds as this one's.
    mocks.getConversation.mockResolvedValue(
      conversation([storedAssistant({ usage: { refused_calls: 2 }, header: {} })]),
    );
    mount({ initialConversationId: "c1" });

    expect(await screen.findByLabelText("Refused calls: 2")).toBeTruthy();
    expect(screen.queryByRole("button", { name: TOGGLE })).toBeNull();
  });

  it("shows no chip for a turn whose usage column was never written", async () => {
    // `usage_json` NULL → `{}` → `usageOrUndefined` → undefined. Not "clean":
    // the turn made no statement, and nothing claims one on its behalf.
    mocks.getConversation.mockResolvedValue(
      conversation([storedAssistant({ usage: {}, header: { turn_id: "srv-9" } })]),
    );
    mount({ initialConversationId: "c1" });

    await screen.findByRole("button", { name: TOGGLE });
    expect(screen.queryByRole("listitem")).toBeNull();
  });
});

describe("a live turn keeps the same two fields, off `done`", () => {
  beforeEach(() => {
    // Reload restore must not race the live turn; this file's live tests mount
    // without `initialConversationId`, so `getConversation` is never called.
    mocks.getConversation.mockImplementation(() => new Promise(() => {}));
  });

  it("reads usage and header.turn_id straight off the done event", async () => {
    liveTurn([
      { type: "text", text: "80.99 kWh/(m2a)." },
      {
        type: "done",
        ledger: [],
        lanes: {},
        usage: { citation_value_mismatches: 1 },
        disclaimer: "",
        header: { turn_id: "srv-live" },
      },
    ]);

    mount({ initialQuestion: { text: "what is the heating demand?", id: 1 } });

    expect(
      await screen.findByLabelText("Citation value mismatches: 1"),
    ).toBeTruthy();
    expect(screen.getByRole("button", { name: TOGGLE })).toBeTruthy();
  });

  it("hides the toggle when the loop sent no header at all", async () => {
    // `events.done` OMITS `header` when the producer supplied none — it never
    // sends null — so this is a shape an older server really produces.
    liveTurn([
      { type: "text", text: "80.99 kWh/(m2a)." },
      {
        type: "done",
        ledger: [],
        lanes: {},
        usage: { tool_failures: 3 },
        disclaimer: "",
      },
    ]);

    mount({ initialQuestion: { text: "q", id: 1 } });

    expect(await screen.findByLabelText("Tool failures: 3")).toBeTruthy();
    expect(screen.queryByRole("button", { name: TOGGLE })).toBeNull();
  });

  it("shows the toggle and no chip for a clean live turn", async () => {
    liveTurn([
      { type: "text", text: "80.99 kWh/(m2a)." },
      {
        type: "done",
        ledger: [],
        lanes: {},
        usage: {
          citation_value_mismatches: 0,
          unresolved_citations: 0,
          tool_failures: 0,
          refused_calls: 0,
          rounds_used: 3,
        },
        disclaimer: "",
        header: { turn_id: "srv-clean" },
      },
    ]);

    mount({ initialQuestion: { text: "q", id: 1 } });

    expect(await screen.findByRole("button", { name: TOGGLE })).toBeTruthy();
    expect(screen.queryByRole("listitem")).toBeNull();
  });
});
