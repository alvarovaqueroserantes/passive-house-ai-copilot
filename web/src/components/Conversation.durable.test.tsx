import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { I18nProvider } from "@/lib/i18n";
import type { ConversationDetail, StoredMessage } from "@/lib/types";

const { MockApiError } = vi.hoisted(() => {
  class MockApiError extends Error {
    status: number;
    constructor(status: number, message = "api error") {
      super(message);
      this.status = status;
    }
  }
  return { MockApiError };
});

vi.mock("@/lib/api", () => ({
  ApiError: MockApiError,
  ask: vi.fn(),
  startAgentJob: vi.fn(),
  listJobs: vi.fn(async () => ({ jobs: [] })),
  getJob: vi.fn(),
  requestJobCancel: vi.fn(),
  findConversationId: vi.fn(),
  getConversation: vi.fn(),
  getKnowledgeSaveIntents: vi.fn(async () => []),
}));

import {
  getConversation,
  getJob,
  startAgentJob,
} from "@/lib/api";
import { Conversation } from "./Conversation";

const CID = "conversation-durable";
const JOB_ID = "job-durable";

function stored(role: "user" | "assistant", content: string): StoredMessage {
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

function conversation(): ConversationDetail {
  return {
    id: CID,
    title: "Durable question",
    created_at: 1,
    updated_at: 2,
    design_context: {},
    message_count: 2,
    total_tokens: 0,
    total_cost_usd: 0,
    messages: [
      stored("user", "What is the heating demand?"),
      stored("assistant", "The durable answer is persisted."),
    ],
  };
}

beforeEach(() => {
  localStorage.setItem("platform-locale", "en");
  vi.mocked(startAgentJob).mockReset();
  vi.mocked(getJob).mockReset();
  vi.mocked(getConversation).mockReset();
});

describe("durable conversation transport", () => {
  it("acknowledges immediately, polls the job and replays the persisted answer", async () => {
    vi.mocked(startAgentJob).mockResolvedValue({
      conversation_id: CID,
      job: {
        id: JOB_ID,
        name: "agent_turn",
        status: "queued",
        conversation_id: CID,
        started_at: null,
        ended_at: null,
        exit_detail: null,
      },
    });
    vi.mocked(getJob).mockResolvedValue({
      id: JOB_ID,
      name: "agent_turn",
      status: "done",
      conversation_id: CID,
      started_at: 1,
      ended_at: 2,
      exit_detail: "finished",
      progress: { phase: "finished" },
    });
    vi.mocked(getConversation).mockResolvedValue(conversation());

    render(
      <I18nProvider>
        <Conversation onCoordinateClick={() => {}} fileId="file-1" />
      </I18nProvider>,
    );
    fireEvent.change(screen.getByRole("textbox", { name: "Message input" }), {
      target: { value: "What is the heating demand?" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));

    await waitFor(() => expect(startAgentJob).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(getJob).toHaveBeenCalledWith(JOB_ID));
    await waitFor(() => expect(
      screen.getByText("The durable answer is persisted."),
    ).toBeTruthy());
    expect(getConversation).toHaveBeenCalledWith(CID);
  });
});
