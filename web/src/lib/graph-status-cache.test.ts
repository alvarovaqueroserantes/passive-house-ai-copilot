/**
 * The memo in front of `/files/graph-status`.
 *
 * WHY THIS EXISTS, measured rather than assumed. `page.tsx` and `Briefing.tsx`
 * each poll graph status on their own 3 s timer, and both are mounted during a
 * compile — so one tab compiling a workbook made 40 requests a minute. The
 * backend allows 90 per minute per client IP, and on production that limit is
 * exact rather than approximate: `--workers 1` and no Redis, so the in-memory
 * sliding window IS the limiter. One user spent 44 % of the bucket; two behind
 * one office NAT spent 89 %; the third saw HTTP 429. A compile runs ~88 s.
 *
 * What is asserted here is the REQUEST COUNT, because that is the thing that was
 * wrong. The tests drive `fetch` directly rather than a component, so they fail
 * for the reason they are named after and not because a timer moved.
 *
 * House style: plain vitest matchers, no jest-dom.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { GRAPH_STATUS_TTL_MS, clearGraphStatusCache, getGraphStatus } from "./api";

/** Resolves only when the test says so, so two callers can genuinely overlap. */
function deferred<T>() {
  let resolve!: (v: T) => void;
  let reject!: (e: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

function ok(body: unknown) {
  return {
    ok: true,
    status: 200,
    json: async () => body,
    text: async () => JSON.stringify(body),
  } as unknown as Response;
}

let fetchMock: ReturnType<typeof vi.fn>;

beforeEach(() => {
  clearGraphStatusCache();
  vi.useFakeTimers();
  vi.setSystemTime(new Date("2026-09-04T12:00:00Z"));
  fetchMock = vi.fn(async () => ok({ status: "building", node_count: 1 }));
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  clearGraphStatusCache();
});

describe("getGraphStatus — two pollers, one request", () => {
  it("serves the second caller from the memo within the window", async () => {
    // THE DEFECT. Both loops tick at 3 s and both were reaching the network.
    const first = await getGraphStatus("file-a");
    const second = await getGraphStatus("file-a");
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(second).toEqual(first);
  });

  it("halves a minute of polling rather than shortening it", async () => {
    // Two loops, 3 s apart, offset by 1.2 s — the real shape. Twenty ticks each.
    let clock = Date.now();
    for (let i = 0; i < 20; i += 1) {
      vi.setSystemTime(clock);
      await getGraphStatus("file-a");
      vi.setSystemTime(clock + 1200);
      await getGraphStatus("file-a");
      clock += 3000;
    }
    // 40 asks in, one request per 3 s tick out.
    expect(fetchMock).toHaveBeenCalledTimes(20);
  });

  it("asks again once the window has passed", async () => {
    const start = Date.now();
    await getGraphStatus("file-a");
    vi.setSystemTime(start + GRAPH_STATUS_TTL_MS + 1);
    await getGraphStatus("file-a");
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("shares one in-flight request between simultaneous callers", async () => {
    // The staggered case is the TTL's; this is the overlapping one. A compile
    // status can take a while to come back on a busy box, and during that time
    // the other poller must not open a second connection.
    const gate = deferred<Response>();
    fetchMock.mockReturnValueOnce(gate.promise);

    const a = getGraphStatus("file-a");
    const b = getGraphStatus("file-a");
    expect(fetchMock).toHaveBeenCalledTimes(1);

    gate.resolve(ok({ status: "ready", node_count: 7 }));
    expect(await a).toEqual(await b);
  });

  it("does NOT memoise a failure", async () => {
    // A poller waiting out a backend restart must be free to ask on the next
    // tick. Remembering the error would turn one blip into a dead screen.
    fetchMock.mockRejectedValueOnce(new Error("network down"));
    await expect(getGraphStatus("file-a")).rejects.toThrow("network down");
    await getGraphStatus("file-a");
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("never serves one workbook's status for another", async () => {
    // The whole platform grounds on which workbook is attached. A memo that
    // crossed files would report B's compile as A's.
    fetchMock.mockResolvedValueOnce(ok({ status: "ready", node_count: 11 }));
    const a = await getGraphStatus("file-a");
    fetchMock.mockResolvedValueOnce(ok({ status: "building", node_count: 22 }));
    const b = await getGraphStatus("file-b");
    expect(a.node_count).toBe(11);
    expect(b.node_count).toBe(22);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("keeps only the workbook being asked about", async () => {
    // One workbook is attached at a time, so an entry for any other is a reader
    // who has moved on. Bounded by construction rather than by an eviction pass.
    await getGraphStatus("file-a");
    await getGraphStatus("file-b");
    await getGraphStatus("file-a");
    // A's entry was dropped when B's arrived, so A is a real request again.
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });

  it("re-asks after the cache is cleared", async () => {
    await getGraphStatus("file-a");
    clearGraphStatusCache();
    await getGraphStatus("file-a");
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});
