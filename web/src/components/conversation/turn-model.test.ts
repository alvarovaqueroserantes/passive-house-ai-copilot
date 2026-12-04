/**
 * `turn-model` — the two derivations Wave 3 added, and `newTurn`'s contract that
 * they must not have changed.
 *
 * These two functions are the seam between the wire and `Turn`, and they are
 * called from BOTH paths: the live `done` handler and the reload-restore effect
 * in Conversation.tsx. That is the whole reason they live here rather than
 * inline at either call site — a turn must look identical before and after a
 * refresh, and two copies of "is this dict worth keeping" is precisely how the
 * live path and the replay path start disagreeing about the same turn.
 *
 * The distinction both are shaped around is "absent" vs "empty". A pre-Wave-0
 * message row has `usage_json` and `header_json` NULL, and
 * `conversations._row_to_message` reads both back as `{}` — so a turn from
 * before the instrument existed arrives looking exactly like a turn the
 * instrument checked and found clean. It is not, and the panel must not say so.
 */
import { describe, expect, it } from "vitest";
import { newTurn, serverTurnIdFrom, usageOrUndefined } from "./turn-model";

describe("usageOrUndefined — a dict that says nothing is not a clean turn", () => {
  it("keeps a dict that carries something", () => {
    const usage = { tool_failures: 2, rounds_used: 8 };
    expect(usageOrUndefined(usage)).toBe(usage);
  });

  it("keeps a dict whose only counters are zero — it was still measured", () => {
    // This is the case the trajectory panel calls "no integrity flags on this
    // turn". It has to survive, or the clean statement can never be made.
    const usage = { tool_failures: 0, refused_calls: 0 };
    expect(usageOrUndefined(usage)).toBe(usage);
  });

  it("drops an empty dict, which is what a pre-Wave-0 row reads back as", () => {
    expect(usageOrUndefined({})).toBeUndefined();
  });

  it.each([
    ["undefined", undefined],
    ["null", null],
    ["a string", "{}"],
    ["a number", 0],
  ])("drops %s", (_label, value) => {
    expect(usageOrUndefined(value)).toBeUndefined();
  });

  it("drops an array, which would otherwise pass as a dict with a key named 0", () => {
    // `typeof [] === "object"` and `Object.keys([1]).length === 1`, so the
    // obvious two-line version of this function accepts a list.
    expect(usageOrUndefined([1, 2])).toBeUndefined();
    expect(usageOrUndefined([])).toBeUndefined();
  });
});

describe("serverTurnIdFrom — one reader for the live and the replayed carrier", () => {
  it("reads the id off a `done` event's header", () => {
    expect(
      serverTurnIdFrom({ type: "done", header: { turn_id: "abc123", loop_model: "x" } }),
    ).toBe("abc123");
  });

  it("reads the id off a stored message's header, the same way", () => {
    // `main.py` persists the same object into `messages.header_json`, so the
    // two carriers cannot drift apart while one function reads both.
    expect(serverTurnIdFrom({ role: "assistant", header: { turn_id: "abc123" } })).toBe(
      "abc123",
    );
  });

  it("returns undefined for a header the producer omitted", () => {
    // `events.done` omits `header` entirely rather than sending null.
    expect(serverTurnIdFrom({ type: "done", usage: {} })).toBeUndefined();
  });

  it("returns undefined for the empty header a pre-Wave-0 row reads back as", () => {
    expect(serverTurnIdFrom({ header: {} })).toBeUndefined();
  });

  it.each([
    ["an empty string", ""],
    ["a number", 42],
    ["null", null],
    ["an object", { id: "x" }],
  ])("returns undefined for a turn_id that is %s", (_label, value) => {
    // Never a fallback id: the trace route defaults to "the latest turn of this
    // conversation", so anything substituted here would show one turn's rounds
    // and durations under another turn's answer.
    expect(serverTurnIdFrom({ header: { turn_id: value } })).toBeUndefined();
  });

  it.each([
    ["undefined", undefined],
    ["null", null],
    ["a string", "done"],
    ["a header that is an array", { header: ["turn_id"] }],
  ])("survives %s instead of a carrier", (_label, value) => {
    expect(serverTurnIdFrom(value)).toBeUndefined();
  });
});

describe("newTurn — unchanged by the two additive fields", () => {
  it("mints a client-side id that is NOT the server's turn id", () => {
    const t = newTurn("assistant");
    expect(t.id).toBeTruthy();
    expect(t.serverTurnId).toBeUndefined();
    expect(t.usage).toBeUndefined();
  });

  it("still starts an assistant turn streaming and a user turn not", () => {
    expect(newTurn("assistant").streaming).toBe(true);
    expect(newTurn("user", "hello").streaming).toBe(false);
    expect(newTurn("user", "hello").message).toBe("hello");
  });
});
