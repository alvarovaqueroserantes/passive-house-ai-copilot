/**
 * Streaming an answer must not cost more because the thread is long (F5.7).
 *
 * WHAT WAS MEASURED, and it is the reason this file exists rather than a
 * `memo()` added on principle. `Conversation.patch` maps over every turn on
 * every `text` event — `prev.map((t) => t.id === live ? { ...t, ...updates } :
 * t)` — which is correct, and hands every turn that did NOT change the same
 * object identity it had. Nothing was reading that identity, so React re-rendered
 * the whole thread once per token.
 *
 * 200 `text` events into a replayed thread, jsdom, 2026-09-09:
 *
 *     prior turns      1      5     20     50
 *     before          7ms   10ms   20ms   45ms
 *     after           5ms    5ms    4ms    5ms
 *
 * Linear before, flat after, and every millisecond of that slope was turns the
 * reader could not see change. jsdom does no layout or paint, so a browser pays
 * more than these numbers, not less.
 *
 * THE ASSERTION IS A RATIO, NOT A DURATION. A wall-clock bound on a shared
 * runner is a flake; "a long thread costs about what a short one costs" is the
 * actual claim, and it survives a slow machine. The bound is 3x against a
 * measured 6.4x before the fix, which leaves room for jitter and would still
 * have gone red.
 *
 * WHY IT IS COMMITTED. `memo` is worth something only because the props are
 * stable during a stream — `onCoordinateClick`, `onOpenInRail`, `onRetry` and
 * `onRetryAfterError` are `useCallback`s whose deps do not move per token. The
 * day one of them becomes an inline arrow the comparison stops matching, the
 * cost comes back, and nothing else in this repository would say so.
 *
 * House style: plain vitest matchers, no jest-dom.
 */
import { describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { I18nProvider } from "@/lib/i18n";
import type { ConversationDetail, StoredMessage, StreamEvent } from "@/lib/types";

let emit: ((e: StreamEvent) => void) | undefined;

vi.mock("@/lib/api", () => ({
  ask: vi.fn(async (opts: { onEvent: (e: StreamEvent) => void }) => {
    emit = opts.onEvent;
    // Held open: this file measures what happens WHILE an answer arrives.
    await new Promise<void>(() => {});
    return "c1";
  }),
  startAgentJob: undefined,
  listJobs: undefined,
  getJob: undefined,
  requestJobCancel: undefined,
  findConversationId: vi.fn(() => new Promise(() => {})),
  getConversation: vi.fn(),
  getKnowledgeSaveIntents: vi.fn(async () => []),
}));

import { getConversation } from "@/lib/api";
import { Conversation } from "./Conversation";

function msg(id: number, role: "user" | "assistant", content: string): StoredMessage {
  return { id, role, content, tool_calls: [], reasoning: "", tokens: 0,
           cost_usd: 0, created_at: 1, usage: {}, ledger: [] };
}

/** A thread of `turns` question/answer pairs, each answer marked with one `«`. */
function thread(turns: number): ConversationDetail {
  const messages: StoredMessage[] = [];
  for (let i = 0; i < turns; i += 1) {
    messages.push(msg(i * 2, "user", `question ${i}`));
    messages.push(msg(i * 2 + 1, "assistant", `«${i}» ` + "filler ".repeat(40)));
  }
  return { id: "c1", title: "t", created_at: 1, updated_at: 2, design_context: {},
           message_count: messages.length, total_tokens: 0, total_cost_usd: 0, messages };
}

async function measure(turns: number, tokens: number) {
  emit = undefined;
  vi.mocked(getConversation).mockResolvedValue(thread(turns));
  // NO `initialQuestion`. `setTurns((prev) => prev.length > 0 ? prev : replayed)`
  // DISCARDS the replay when a question has already pushed two turns, so a probe
  // that mounts with one measures an empty thread whatever it asked for — the
  // first version of this file did, and reported the same 1,430 characters for a
  // 1-turn thread and a 50-turn one. The question goes in through the composer,
  // after the replay has landed.
  const { container } = render(
    <I18nProvider>
      <Conversation onCoordinateClick={() => {}} initialConversationId="c1" />
    </I18nProvider>,
  );
  // One `«` per assistant message. Counting a word that repeats inside each
  // message reported 200 for a 5-turn thread; this counts turns.
  await waitFor(() =>
    expect((container.textContent ?? "").split("«").length - 1).toBe(turns));

  fireEvent.change(screen.getByRole("textbox"), { target: { value: "profile me" } });
  fireEvent.click(screen.getByRole("button", { name: /send/i }));
  await waitFor(() => expect(typeof emit).toBe("function"));

  const started = performance.now();
  await act(async () => {
    for (let i = 0; i < tokens; i += 1) emit!({ type: "text", text: `tok${i} ` });
  });
  const ms = performance.now() - started;
  cleanup();
  return ms;
}

describe("the cost of a streaming answer", () => {
  it("does not grow with the length of the thread", async () => {
    const short = await measure(1, 200);
    const long = await measure(50, 200);
    // Reported either way: a ratio that passes tells nobody what the numbers
    // were, and these are the numbers the header quotes.
    console.log(`streaming 200 events — 1 turn: ${short.toFixed(0)} ms, ` +
                `50 turns: ${long.toFixed(0)} ms`);
    // `+ 5` absorbs the case where both are near zero on a fast machine, where a
    // bare ratio is noise rather than a measurement.
    expect(long).toBeLessThan(short * 3 + 5);
  }, 300_000);

  it("renders the whole thread — the measurement above is not of an empty page", async () => {
    // ANTI-VACUITY. A probe measuring nothing is fast and flat, which is exactly
    // what a passing result looks like. This is the check that the 50-turn case
    // really has 50 answers on screen.
    vi.mocked(getConversation).mockResolvedValue(thread(50));
    const { container } = render(
      <I18nProvider>
        <Conversation onCoordinateClick={() => {}} initialConversationId="c1" />
      </I18nProvider>,
    );
    await waitFor(() =>
      expect((container.textContent ?? "").split("«").length - 1).toBe(50));
    expect((container.textContent ?? "").length).toBeGreaterThan(10_000);
  }, 120_000);
});
