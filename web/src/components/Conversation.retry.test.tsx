/**
 * Retry, after the CONNECTION failed rather than the turn (F5.13).
 *
 * WHAT THE SERVER DOES WHEN THE CLIENT GOES AWAY, measured on `ai-svc/app/main.py`:
 * nothing. `POST /ask` has no `is_disconnected` check and no `CancelledError`
 * handling; the turn runs to completion and its `finally` PERSISTS it. The
 * contract is stated out loud at `_inflight_turns`: "a turn abandoned by its
 * client deliberately keeps running (the honest-cut contract)".
 *
 * So the failure a reader sees when their wifi drops is a failure of the STREAM,
 * not of the work. The error card offered Retry, and pressing it asked the same
 * question again: a second full turn, its own tool runs against the same
 * workbook, its own LLM bill — for an answer that was finishing, or had already
 * finished and was sitting in the database.
 *
 * These tests drive the real component through the real button. They are about
 * one decision: `ask` called a second time, or not.
 *
 * House style: `fireEvent` and plain vitest matchers, no jest-dom.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { I18nProvider } from "@/lib/i18n";
import type { ConversationDetail, StoredMessage } from "@/lib/types";

vi.mock("@/lib/api", () => ({
  ask: vi.fn(),
  startAgentJob: undefined,
  listJobs: undefined,
  getJob: undefined,
  requestJobCancel: undefined,
  findConversationId: vi.fn(() => new Promise(() => {})),
  getConversation: vi.fn(),
  getKnowledgeSaveIntents: vi.fn(async () => []),
}));

import { ask, getConversation } from "@/lib/api";
import { Conversation } from "./Conversation";

const CID = "conv-1";
const QUESTION = "What is the heating demand?";
const ANSWER = "The heating demand is 15.2 kWh/(m²a).";

function message(role: "user" | "assistant", content: string): StoredMessage {
  return {
    id: role === "user" ? 1 : 2,
    role,
    content,
    tool_calls: [],
    reasoning: "",
    tokens: 0,
    cost_usd: 0,
    created_at: 1,
    usage: {},
    ledger: [],
  };
}

function thread(...messages: StoredMessage[]): ConversationDetail {
  return {
    id: CID,
    title: QUESTION,
    created_at: 1,
    updated_at: 2,
    design_context: {},
    message_count: messages.length,
    total_tokens: 0,
    total_cost_usd: 0,
    messages,
  };
}

beforeEach(() => {
  localStorage.setItem("platform-locale", "en");
  vi.mocked(ask).mockReset();
  vi.mocked(getConversation).mockReset();
  // The stream dies the way a dropped connection dies: a rejected fetch, no
  // `error` event, no `done`. That is the state that renders the Retry button.
  vi.mocked(ask).mockRejectedValue(new Error("Failed to fetch"));
});

/**
 * Mount on an existing thread, let the question auto-send, and let it fail.
 *
 * `initialConversationId` is what a reader reloading — or arriving from the
 * sidebar — actually has, and it is what puts a conversation id in the
 * component's hands. Without one there is nothing to look the answer up in, and
 * that case is its own test below.
 */
async function failedTurn(withId = true) {
  render(
    <I18nProvider>
      <Conversation
        onCoordinateClick={() => {}}
        initialConversationId={withId ? CID : undefined}
        initialQuestion={{ text: QUESTION, id: 1 }}
      />
    </I18nProvider>,
  );
  await waitFor(() => expect(screen.getByRole("button", { name: /retry/i })).toBeTruthy());
}

async function clickRetry() {
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name: /retry/i }));
  });
}

describe("the answer finished while the client was gone", () => {
  it("shows it instead of buying a second turn", async () => {
    // The mount replay and the retry read the SAME endpoint, so they are
    // sequenced: the first call is the thread as it was before the drop, the
    // second is the thread with the honest cut's persisted answer in it.
    vi.mocked(getConversation)
      .mockResolvedValueOnce(thread())
      .mockResolvedValue(thread(message("user", QUESTION), message("assistant", ANSWER)));

    await failedTurn();
    expect(vi.mocked(ask)).toHaveBeenCalledTimes(1);

    await clickRetry();

    await waitFor(() => expect(screen.getByText(ANSWER)).toBeTruthy());
    expect(vi.mocked(ask)).toHaveBeenCalledTimes(1);
  });

  it("replaces the failed turn rather than stacking the answer under it", async () => {
    // ANTI-VACUITY, and a real defect if it were wrong: the local turns hold an
    // assistant turn the server never had. Splicing the answer in beside it
    // would leave the error card sitting above the answer to the same question.
    vi.mocked(getConversation)
      .mockResolvedValueOnce(thread())
      .mockResolvedValue(thread(message("user", QUESTION), message("assistant", ANSWER)));

    await failedTurn();
    expect(screen.queryByRole("button", { name: /retry/i })).toBeTruthy();

    await clickRetry();

    await waitFor(() => expect(screen.getByText(ANSWER)).toBeTruthy());
    expect(screen.queryByRole("button", { name: /retry/i })).toBeNull();
  });
});

describe("the answer is not there", () => {
  it("re-asks when the thread still ends on the reader's own message", async () => {
    // `POST /ask` appends the user row BEFORE the stream opens (`main.py:2472`),
    // so a thread ending on it means the turn has not finished. This is the case
    // the client CANNOT resolve — a turn still running and one whose process
    // died look identical from here — and re-asking is what the button always
    // did.
    vi.mocked(getConversation).mockResolvedValue(thread(message("user", QUESTION)));

    await failedTurn();
    expect(vi.mocked(ask)).toHaveBeenCalledTimes(1);

    await clickRetry();

    await waitFor(() => expect(vi.mocked(ask)).toHaveBeenCalledTimes(2));
  });

  it("re-asks when the thread cannot be read at all", async () => {
    // On a dropped connection this is the likeliest outcome of the lookup
    // itself, so the fallback is not an edge case — it is the common path.
    vi.mocked(getConversation).mockRejectedValue(new Error("Failed to fetch"));

    await failedTurn();
    await clickRetry();

    await waitFor(() => expect(vi.mocked(ask)).toHaveBeenCalledTimes(2));
  });

  it("re-asks when there is no thread to look in", async () => {
    // The very first question of a brand-new conversation: the id arrives when
    // `ask` RESOLVES, and this one never did.
    vi.mocked(getConversation).mockResolvedValue(thread());

    await failedTurn(false);
    await clickRetry();

    await waitFor(() => expect(vi.mocked(ask)).toHaveBeenCalledTimes(2));
    expect(vi.mocked(getConversation)).not.toHaveBeenCalled();
  });
});
