import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

type MockConversationProps = {
  initialConversationId?: string;
  onTurnComplete?: (summary?: { title?: string; conversationId?: string }) => void;
};

vi.mock("./Conversation", () => ({
  Conversation: ({ initialConversationId, onTurnComplete }: MockConversationProps) => (
    <div data-testid={`conversation-${initialConversationId ?? "draft"}`}>
      <button
        type="button"
        onClick={() =>
          onTurnComplete?.({
            title: initialConversationId ? `Question ${initialConversationId}` : "New question",
            conversationId: initialConversationId,
          })
        }
      >
        finish
      </button>
    </div>
  ),
}));

import { ConversationHost } from "./ConversationHost";

describe("ConversationHost", () => {
  it("keeps the previous conversation mounted when a new one becomes active", () => {
    const onTurnComplete = vi.fn();
    const { rerender } = render(
      <ConversationHost
        activeKey="session-a"
        activeConversationId="a"
        onCoordinateClick={vi.fn()}
        onTurnComplete={onTurnComplete}
      />,
    );

    rerender(
      <ConversationHost
        activeKey="session-b"
        activeConversationId="b"
        onCoordinateClick={vi.fn()}
        onTurnComplete={onTurnComplete}
      />,
    );

    const previous = screen.getByTestId("conversation-a");
    expect(previous.parentElement?.hasAttribute("hidden")).toBe(true);
    expect(screen.getByTestId("conversation-b").parentElement?.hasAttribute("hidden")).toBe(false);

    const finish = previous.querySelector("button");
    expect(finish).not.toBeNull();
    fireEvent.click(finish!);

    expect(onTurnComplete).toHaveBeenCalledWith(
      expect.objectContaining({
        key: "session-a",
        conversationId: "a",
        title: "Question a",
      }),
      expect.objectContaining({ conversationId: "a" }),
    );
  });
});
