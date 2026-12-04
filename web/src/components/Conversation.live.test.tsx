/**
 * What `Conversation` tells the shell about the turn in flight (P6).
 *
 * This is a wiring test, and wiring is where this feature can fail silently:
 * `onLiveTurn` is optional, so a component that accepts it and never calls it
 * compiles, renders, and passes every other test in the suite — which is
 * exactly how the rail's own prop reached `AssistantBubble` and stopped.
 *
 * The three claims:
 *
 *   1. It reports the stage the AGENT sent, not one the client picked.
 *   2. It stops reporting when the turn ends — a chip that outlives its turn is
 *      a permanent spinner over a working application.
 *   3. It stops reporting when it UNMOUNTS mid-stream. The component is keyed on
 *      the conversation id, so switching threads while a turn runs destroys it
 *      without ever running the turn's own `finally` in a mounted tree.
 *
 * House style: `fireEvent`/plain vitest matchers, no jest-dom.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { I18nProvider } from "@/lib/i18n";
import type { StreamEvent } from "@/lib/types";
import type { LiveTurnState } from "./LiveTurn";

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

import { ask, getConversation } from "@/lib/api";
import { Conversation } from "./Conversation";

let emit: ((e: StreamEvent) => void) | undefined;
/** Resolves the held-open `ask`, which runs the component's own `finally`. */
let finish: (() => void) | undefined;

beforeEach(() => {
  emit = undefined;
  finish = undefined;
  localStorage.setItem("platform-locale", "en");
  // `mock.calls` ACCUMULATES across the tests in a file — vitest is not
  // configured with `clearMocks`, and `mockImplementation` alone does not reset
  // the record. Without this line `calls[0]` below is the controller from an
  // earlier test in this same file: long dead, never aborted, and the assertion
  // reads as a broken feature. Caught exactly that way while writing it.
  vi.mocked(ask).mockReset();
  vi.mocked(ask).mockImplementation(async (opts) => {
    emit = opts.onEvent;
    await new Promise<void>((resolve) => {
      finish = resolve;
    });
    return "conv-test";
  });
});

async function startTurn(onLiveTurn: (l: LiveTurnState | null) => void) {
  const view = render(
    <I18nProvider>
      <Conversation
        onCoordinateClick={() => {}}
        onLiveTurn={onLiveTurn}
        initialQuestion={{ text: "What is the heating demand?", id: 1 }}
      />
    </I18nProvider>,
  );
  await waitFor(() => expect(typeof emit).toBe("function"));
  return view;
}

async function stream(...events: StreamEvent[]) {
  await act(async () => {
    for (const e of events) emit!(e);
  });
}

/** The most recent non-null report, or undefined if there has never been one. */
function lastLive(fn: ReturnType<typeof vi.fn>): LiveTurnState | undefined {
  for (let i = fn.mock.calls.length - 1; i >= 0; i--) {
    if (fn.mock.calls[i][0]) return fn.mock.calls[i][0] as LiveTurnState;
  }
  return undefined;
}

// ── the uploader's one seat ───────────────────────────────────────────────────
//
// This exists because moving the drop target off the sidebar took the count to
// ZERO for one commit: the welcome screen that was going to hold it lives on
// the Briefing surface, which is nav-disabled until a file exists, so it was
// unreachable. The smoke suite would have caught it, but only with two servers
// up and a compiled workbook. This catches it in a second.

describe("the drop target has exactly one seat", () => {
  function mount(props: Partial<React.ComponentProps<typeof Conversation>> = {}) {
    render(
      <I18nProvider>
        <Conversation
          onCoordinateClick={() => {}}
          uploader={<input type="file" aria-label="probe" />}
          {...props}
        />
      </I18nProvider>,
    );
  }

  it("offers it on an empty thread with no workbook — the surface a new reader lands on", () => {
    mount();
    expect(document.querySelectorAll('input[type="file"]').length).toBe(1);
  });

  it("withholds it once a workbook is attached — the sidebar owns the row then", () => {
    // Two `<input type="file">` in the tree is a strict-locator failure in the
    // smoke suite, and an ambiguous target for a reader.
    mount({ fileId: "f1" });
    expect(document.querySelectorAll('input[type="file"]').length).toBe(0);
  });

  it("withholds it once the thread has turns — an empty state that is not empty", () => {
    mount({ initialQuestion: { text: "hola", id: 1 } });
    return waitFor(() =>
      expect(document.querySelectorAll('input[type="file"]').length).toBe(0),
    );
  });
});

describe("a thread the server no longer has", () => {
  it("resolves the plan switch instead of leaving it disabled forever", async () => {
    // `planMode` starts at `null` — "the stored value has not come back yet" —
    // and `null` renders the switch DISABLED. The replay's catch dropped the id
    // from the URL and never resolved it, so on any stale `?conversation=` the
    // switch stayed greyed out for the whole session on what is now a fresh
    // thread.
    // React's StrictMode mounts effects twice in the test environment. A
    // stale conversation should fail consistently on either probe, rather
    // than leaving the second recovery attempt pending.
    vi.mocked(getConversation).mockRejectedValue(new Error("404"));
    const onConversationId = vi.fn();
    render(
      <I18nProvider>
        <Conversation
          onCoordinateClick={() => {}}
          // `planVisible` is `Boolean(fileId || projectId)` — the switch does
          // not render at all without one, so the disabled state this pins is
          // only reachable with a workbook attached.
          fileId="f1"
          initialConversationId="gone"
          onConversationId={onConversationId}
        />
      </I18nProvider>,
    );
    await waitFor(() => expect(onConversationId).toHaveBeenCalledWith(null));
    const sw = await screen.findByRole("switch", { name: "Show me the change first" });
    await waitFor(() => expect(sw.getAttribute("aria-disabled")).not.toBe("true"));
    expect((sw as HTMLButtonElement).disabled).toBe(false);
  });
});

describe("the in-flight turn, reported to the shell", () => {
  it("reports a turn as soon as it starts", async () => {
    const onLiveTurn = vi.fn();
    await startTurn(onLiveTurn);
    await waitFor(() => expect(lastLive(onLiveTurn)).toBeTruthy());
    expect(typeof lastLive(onLiveTurn)!.stop).toBe("function");
  });

  it("carries no stage until the agent has claimed one", async () => {
    const onLiveTurn = vi.fn();
    await startTurn(onLiveTurn);
    await waitFor(() => expect(lastLive(onLiveTurn)).toBeTruthy());
    // A turn's first frames arrive before any `status` event.
    expect(lastLive(onLiveTurn)!.stage).toBeUndefined();
  });

  it("passes the agent's own stage through, and keeps up with it", async () => {
    const onLiveTurn = vi.fn();
    await startTurn(onLiveTurn);
    await stream({ type: "status", stage: "reading", detail: "the workbook" } as StreamEvent);
    await waitFor(() => expect(lastLive(onLiveTurn)?.stage).toBe("reading"));
    await stream({ type: "status", stage: "answering", detail: "" } as StreamEvent);
    await waitFor(() => expect(lastLive(onLiveTurn)?.stage).toBe("answering"));
  });

  it("stops reporting when the turn ends", async () => {
    const onLiveTurn = vi.fn();
    await startTurn(onLiveTurn);
    await waitFor(() => expect(lastLive(onLiveTurn)).toBeTruthy());
    await act(async () => {
      finish!();
      await Promise.resolve();
    });
    // A chip that outlives its turn is a permanent spinner over a working app.
    await waitFor(() =>
      expect(onLiveTurn.mock.calls[onLiveTurn.mock.calls.length - 1][0]).toBeNull(),
    );
  });

  it("stops reporting when it unmounts mid-stream", async () => {
    // Switching threads destroys this component (it is keyed on the id) without
    // ever running the turn's own `finally` in a mounted tree.
    const onLiveTurn = vi.fn();
    const view = await startTurn(onLiveTurn);
    await waitFor(() => expect(lastLive(onLiveTurn)).toBeTruthy());
    act(() => view.unmount());
    expect(onLiveTurn.mock.calls[onLiveTurn.mock.calls.length - 1][0]).toBeNull();
  });

  it("the reported stop is the stream's own abort", async () => {
    const onLiveTurn = vi.fn();
    await startTurn(onLiveTurn);
    await waitFor(() => expect(lastLive(onLiveTurn)).toBeTruthy());
    // `ask` is handed the controller's signal; aborting through the reported
    // handle is what fires it.
    const calls = vi.mocked(ask).mock.calls;
    // Exactly one request per question, and this test's own.
    expect(calls.length).toBe(1);
    const signal = calls[0][0].signal as AbortSignal;
    expect(signal.aborted).toBe(false);
    act(() => lastLive(onLiveTurn)!.stop());
    expect(signal.aborted).toBe(true);
  });
});

describe("the request controls", () => {
  it("sends the web mode selected immediately before the first question", async () => {
    render(
      <I18nProvider>
        <Conversation onCoordinateClick={() => {}} fileId="f1" />
      </I18nProvider>,
    );

    fireEvent.click(screen.getByRole("switch", { name: "Web search" }));
    fireEvent.change(screen.getByRole("textbox", { name: "Message input" }), {
      target: { value: "Read the workbook and search for relevant sources." },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));

    await waitFor(() => expect(vi.mocked(ask)).toHaveBeenCalledTimes(1));
    expect(vi.mocked(ask).mock.calls[0][0]).toMatchObject({
      fileId: "f1",
      webMode: "search",
      reasoningEffort: "high",
    });
  });
});
