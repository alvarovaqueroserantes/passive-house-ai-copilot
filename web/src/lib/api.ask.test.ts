/**
 * `ask` — the NDJSON stream reader, and what it does when things go wrong (F5.10).
 *
 * This function is the whole client side of the answer path, and it had no test
 * of its own: every suite that exercises it mocks it. So the parts that only
 * matter when something breaks — an aborted turn, a truncated line, a `type` the
 * client has never heard of — were carried by nothing at all.
 *
 * ABORT IS THE ONE THAT MATTERS MOST, because two callers branch on it.
 * `Conversation.send` distinguishes `AbortError` from every other rejection and
 * renders a muted "stopped" note instead of an error card; the composer's Stop
 * button is the same `AbortController`. A rejection that lost its `name` would
 * turn a deliberate stop into a failure the reader is asked to retry.
 *
 * House style: plain vitest matchers, no jest-dom.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { StreamEvent } from "@/lib/types";
import { ask } from "./api";

const enc = new TextEncoder();

/** A `Response` whose body streams `chunks` in order, then ends. */
function streaming(chunks: string[], init: { status?: number; cid?: string } = {}) {
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const c of chunks) controller.enqueue(enc.encode(c));
      controller.close();
    },
  });
  const headers = new Headers();
  headers.set("Content-Type", "application/x-ndjson");
  if (init.cid) headers.set("X-Conversation-Id", init.cid);
  return new Response(body, { status: init.status ?? 200, headers });
}

/** One NDJSON line, the way `events.dumps` builds it — newline included. */
function line(event: Record<string, unknown>): string {
  return JSON.stringify(event) + "\n";
}

let events: StreamEvent[];
const collect = (e: StreamEvent) => { events.push(e); };

beforeEach(() => {
  events = [];
});
afterEach(() => {
  vi.unstubAllGlobals();
});

describe("a turn the reader stopped", () => {
  it("rejects with an AbortError, which is what the caller branches on", async () => {
    // `Conversation.send` reads `(e as Error).name === "AbortError"` and renders
    // a muted note rather than an error card. A rejection that arrived as a
    // plain `Error` would turn Stop into a failure with a Retry button.
    const ac = new AbortController();
    vi.stubGlobal("fetch", vi.fn(async (_url: string, init: RequestInit) => {
      init.signal?.throwIfAborted();
      throw new Error("unreachable");
    }));
    ac.abort();

    await expect(
      ask({ message: "hi", onEvent: collect, signal: ac.signal }),
    ).rejects.toMatchObject({ name: "AbortError" });
  });

  it("passes the signal through to fetch rather than holding it", async () => {
    // ANTI-VACUITY for the test above: `ask` could reject with an AbortError of
    // its own making and never give `fetch` the signal, in which case the
    // request would keep running on the server's side of the wire.
    const ac = new AbortController();
    // Typed with the parameters it receives: `vi.fn(async () => …)` gives
    // `mock.calls` an empty-tuple type, and `calls[0][1]` then does not compile.
    const fetchMock = vi.fn(async (_url: string, _init: RequestInit) =>
      streaming([line({ type: "text", text: "x" }),
                 line({ type: "done", usage: {}, lanes: {}, ledger: [] })]));
    vi.stubGlobal("fetch", fetchMock);

    await ask({ message: "hi", onEvent: collect, signal: ac.signal });

    expect(fetchMock.mock.calls[0][1].signal).toBe(ac.signal);
  });

  it("rejects rather than resolving when the stream is cut mid-answer", async () => {
    // A dropped connection, not a stop: the reader errors instead of closing.
    // `Conversation` shows an error card here, and `retryAfterError` looks for
    // the answer before spending a second turn on it.
    // PULL, not `start`. Enqueuing and then erroring in `start` discards the
    // queued chunk before anything reads it — the fixture would then be testing
    // a stream that delivered nothing, which is not what a mid-answer drop is.
    // This one hands over one chunk, waits to be asked for the next, and fails.
    let served = false;
    const body = new ReadableStream<Uint8Array>({
      pull(controller) {
        if (!served) {
          served = true;
          controller.enqueue(enc.encode(line({ type: "text", text: "half" })));
          return;
        }
        controller.error(new Error("network error"));
      },
    });
    vi.stubGlobal("fetch", vi.fn(async () => new Response(body, {
      status: 200,
      headers: { "Content-Type": "application/x-ndjson" },
    })));

    await expect(ask({ message: "hi", onEvent: collect })).rejects.toThrow(/network/);
    // …and everything that DID arrive was delivered before the failure.
    expect(events).toEqual([{ type: "text", text: "half" }]);
  });
});

describe("a response that is not a stream", () => {
  it("throws with the status and the body, not a generic failure", async () => {
    vi.stubGlobal("fetch", vi.fn(async () =>
      new Response("no workbook attached", { status: 422 })));

    await expect(ask({ message: "hi", onEvent: collect }))
      .rejects.toThrow(/422.*no workbook attached/);
  });

  it("does not lose the status when the body cannot be read", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => ({
      ok: false,
      status: 503,
      text: async () => { throw new Error("gone"); },
    })));

    await expect(ask({ message: "hi", onEvent: collect })).rejects.toThrow(/503/);
  });

  it("rejects an HTTP 200 response that contains no NDJSON events", async () => {
    // A proxy or upstream restart can close a successful response before the
    // first byte. Treating that as a completed turn left the user with an empty
    // assistant bubble and no actionable failure.
    vi.stubGlobal("fetch", vi.fn(async () => streaming([])));

    await expect(ask({ message: "hi", onEvent: collect }))
      .rejects.toThrow(/ended before any event/i);
  });

  it("rejects an HTTP 200 response with a non-NDJSON media type", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("<html>login</html>", {
      status: 200,
      headers: { "Content-Type": "text/html; note=application/x-ndjson" },
    })));

    await expect(ask({ message: "hi", onEvent: collect }))
      .rejects.toThrow(/text\/html/i);
  });
});

describe("what the reader gets out of a well-formed stream", () => {
  it("delivers every event in order and returns the conversation id", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => streaming([
      line({ type: "status", stage: "reading", detail: "" }),
      line({ type: "text", text: "The " }),
      line({ type: "text", text: "answer." }),
      line({ type: "done", usage: {}, lanes: {}, ledger: [] }),
    ], { cid: "conv-9" })));

    const seen: string[] = [];
    const cid = await ask({
      message: "hi",
      onEvent: collect,
      onConversationId: (id) => seen.push(id),
    });

    expect(cid).toBe("conv-9");
    expect(seen).toEqual(["conv-9"]);
    expect(events.map((e) => e.type)).toEqual(["status", "text", "text", "done"]);
  });

  it("reassembles a line split across two chunks", async () => {
    // The defect this guards is invisible in a fast local test and constant over
    // a real network: TCP does not respect line boundaries, so a `done` event
    // carrying a whole ledger arrives in pieces more often than not.
    const whole = line({ type: "text", text: "unbroken" });
    const cut = Math.floor(whole.length / 2);
    vi.stubGlobal("fetch", vi.fn(async () =>
      streaming([whole.slice(0, cut), whole.slice(cut),
                 line({ type: "done", usage: {}, lanes: {}, ledger: [] })])));

    await ask({ message: "hi", onEvent: collect });

    expect(events).toEqual([
      { type: "text", text: "unbroken" },
      { type: "done", usage: {}, lanes: {}, ledger: [] },
    ]);
  });

  it("drops a trailing partial line, which the wire format says cannot exist", async () => {
    // `events.dumps` is "one NDJSON line, newline included" — every line the
    // server writes ends with `\n` by construction. So a buffer left over at the
    // end is a TRUNCATED line, and parsing it would be inventing an event out of
    // half of one.
    vi.stubGlobal("fetch", vi.fn(async () => streaming([
      line({ type: "text", text: "complete" }),
      '{"type":"text","text":"cut off mid',
    ])));

    await expect(ask({ message: "hi", onEvent: collect }))
      .rejects.toThrow(/incomplete NDJSON/i);

    expect(events).toEqual([{ type: "text", text: "complete" }]);
  });
});

describe("a line the client cannot trust", () => {
  it("surfaces malformed JSON as an error event instead of dropping it", async () => {
    // Silently skipping it is the failure: the answer would be missing a
    // sentence and nothing on screen would say so.
    vi.stubGlobal("fetch", vi.fn(async () => streaming([
      "{not json at all}\n",
      line({ type: "text", text: "after" }),
      line({ type: "done", usage: {}, lanes: {}, ledger: [] }),
    ])));

    await ask({ message: "hi", onEvent: collect });

    expect(events[0].type).toBe("error");
    expect((events[0] as { message: string }).message).toContain("Malformed stream line");
    // …and the stream carries on, because one bad line is not a dead turn.
    expect(events[1]).toEqual({ type: "text", text: "after" });
  });

  it("surfaces an unknown event type rather than tolerating it", async () => {
    // `events.py`: "an unknown `type` is a bug, not a feature to tolerate".
    vi.stubGlobal("fetch", vi.fn(async () => streaming([
      line({ type: "telepathy", text: "?" }),
      line({ type: "text", text: "after" }),
      line({ type: "done", usage: {}, lanes: {}, ledger: [] }),
    ])));

    await ask({ message: "hi", onEvent: collect });

    expect(events[0].type).toBe("error");
    expect((events[0] as { message: string }).message).toContain("telepathy");
    expect(events[1]).toEqual({ type: "text", text: "after" });
  });

  it("ignores blank lines, which are not events and not errors", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => streaming([
      "\n   \n",
      line({ type: "text", text: "only" }),
      line({ type: "done", usage: {}, lanes: {}, ledger: [] }),
    ])));

    await ask({ message: "hi", onEvent: collect });

    expect(events).toEqual([
      { type: "text", text: "only" },
      { type: "done", usage: {}, lanes: {}, ledger: [] },
    ]);
  });

  it("rejects a stream that reports an error but never reaches done", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => streaming([
      line({ type: "error", message: "provider unavailable" }),
    ])));

    await expect(ask({ message: "hi", onEvent: collect }))
      .rejects.toThrow(/before its done event/i);
    expect(events).toEqual([{ type: "error", message: "provider unavailable" }]);
  });
});

describe("what goes on the wire", () => {
  it("sends plan_mode when it is false, and omits it when it is null", async () => {
    // `false` is the instruction that turns plan mode OFF; a truthiness guard
    // would drop it and the switch could be turned on and never off. `null` is
    // "the thread's value has not come back yet" and must not travel.
    const fetchMock = vi.fn(async (_url: string, _init: RequestInit) => streaming([
      line({ type: "done", usage: {}, lanes: {}, ledger: [] }),
    ]));
    vi.stubGlobal("fetch", fetchMock);

    await ask({ message: "hi", onEvent: collect, planMode: false });
    expect(JSON.parse(String(fetchMock.mock.calls[0][1].body)).plan_mode).toBe(false);

    await ask({ message: "hi", onEvent: collect, planMode: null });
    expect(JSON.parse(String(fetchMock.mock.calls[1][1].body))).not.toHaveProperty("plan_mode");
  });
});
