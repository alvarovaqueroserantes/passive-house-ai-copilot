/**
 * The wait between two polls does not run while nobody is looking (F5.3).
 *
 * WHAT WAS MEASURED. `Briefing.tsx` and `page.tsx` poll `GET
 * /files/graph-status` for the SAME file at the same 3 s cadence — 40 requests a
 * minute per open workbook — and neither stopped when the tab went to the
 * background. Each of those calls reads up to 200 job rows out of SQLite and
 * filters them in Python, on the machine that is at that moment compiling a
 * workbook.
 *
 * `document.hidden` is not a guess about the user's attention; it is the
 * browser saying this document is not being rendered, which is exactly when a
 * fresh number cannot be seen by anybody.
 *
 * House style: plain vitest matchers, no jest-dom.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { sleepVisible } from "./poll";

/** jsdom's `visibilityState` is a getter, so it is replaced rather than set. */
function setVisibility(state: "visible" | "hidden") {
  Object.defineProperty(document, "visibilityState", {
    configurable: true,
    get: () => state,
  });
  document.dispatchEvent(new Event("visibilitychange"));
}

/** Has the promise settled? Resolved as a boolean, without awaiting it. */
function watch(p: Promise<void>): { done: () => boolean; failed: () => boolean } {
  let done = false;
  let failed = false;
  p.then(() => { done = true; }, () => { failed = true; });
  return { done: () => done, failed: () => failed };
}

beforeEach(() => {
  vi.useFakeTimers();
  setVisibility("visible");
});
afterEach(() => {
  vi.useRealTimers();
  setVisibility("visible");
});

describe("a visible page", () => {
  it("waits the interval and no longer", async () => {
    const w = watch(sleepVisible(3000));
    await vi.advanceTimersByTimeAsync(2999);
    expect(w.done()).toBe(false);
    await vi.advanceTimersByTimeAsync(1);
    expect(w.done()).toBe(true);
  });
});

describe("a hidden page", () => {
  it("does not poll when the interval elapses", async () => {
    setVisibility("hidden");
    const w = watch(sleepVisible(3000));
    // Ten minutes of a backgrounded tab: under the old `setTimeout` this was
    // 200 requests.
    await vi.advanceTimersByTimeAsync(600_000);
    expect(w.done()).toBe(false);
  });

  it("polls AT ONCE when the page comes back, not after another interval", async () => {
    // A reader returning to the tab is looking at a number that may be ten
    // minutes old. Making them wait one more interval for a fresh one is the
    // pause becoming a new defect.
    setVisibility("hidden");
    const w = watch(sleepVisible(3000));
    await vi.advanceTimersByTimeAsync(60_000);
    expect(w.done()).toBe(false);

    setVisibility("visible");
    await Promise.resolve();
    expect(w.done()).toBe(true);
  });

  it("still waits the interval when the page is hidden AFTER it started", async () => {
    // The ordinary case: the tab is visible when the poll is scheduled and the
    // reader switches away mid-interval. The timer runs out into a hidden page,
    // which is the same state as having been hidden all along.
    const w = watch(sleepVisible(3000));
    await vi.advanceTimersByTimeAsync(1500);
    setVisibility("hidden");
    await vi.advanceTimersByTimeAsync(10_000);
    expect(w.done()).toBe(false);

    setVisibility("visible");
    await Promise.resolve();
    expect(w.done()).toBe(true);
  });

  it("does not resolve on a visibilitychange that leaves it hidden", async () => {
    // ANTI-VACUITY for the two tests above: a listener that resolved on ANY
    // `visibilitychange` would pass both of them, because both end by making the
    // page visible. This one fires the event without that.
    setVisibility("hidden");
    const w = watch(sleepVisible(3000));
    await vi.advanceTimersByTimeAsync(5000);
    document.dispatchEvent(new Event("visibilitychange"));
    await Promise.resolve();
    expect(w.done()).toBe(false);
  });
});

describe("tearing a poller down", () => {
  it("rejects when the signal aborts mid-wait", async () => {
    const ac = new AbortController();
    const w = watch(sleepVisible(3000, ac.signal));
    ac.abort();
    await Promise.resolve();
    expect(w.failed()).toBe(true);
    expect(w.done()).toBe(false);
  });

  it("rejects immediately when the signal is already aborted", async () => {
    const ac = new AbortController();
    ac.abort();
    const w = watch(sleepVisible(3000, ac.signal));
    await Promise.resolve();
    expect(w.failed()).toBe(true);
  });

  it("leaves no listener on the document behind", async () => {
    // A wait parked on `visibilitychange` resolves on NO timer, so an aborted
    // one that kept its listener would hold its closure — and the component that
    // owns it — alive for the life of the page. One `Briefing` remount per
    // workbook opened is enough for that to accumulate.
    const add = vi.spyOn(document, "addEventListener");
    const remove = vi.spyOn(document, "removeEventListener");
    setVisibility("hidden");

    const ac = new AbortController();
    void sleepVisible(3000, ac.signal).catch(() => {});
    await vi.advanceTimersByTimeAsync(3000);
    expect(add.mock.calls.filter((c) => c[0] === "visibilitychange").length).toBe(1);

    ac.abort();
    await Promise.resolve();
    expect(remove.mock.calls.filter((c) => c[0] === "visibilitychange").length)
      .toBeGreaterThanOrEqual(1);
    add.mockRestore();
    remove.mockRestore();
  });

  it("clears its timer rather than letting it run out unwatched", async () => {
    // ASSERTED ON THE TIMER, not on the promise. The first version of this test
    // aborted and then checked the promise had not resolved — which it cannot,
    // because `reject` already settled it: the assertion passed with the
    // `clearTimeout` deleted, and was therefore not a test. What an uncleared
    // timer actually costs is a live callback holding this closure until it
    // fires, and `vi.getTimerCount()` is where that is visible.
    const before = vi.getTimerCount();
    const ac = new AbortController();
    void sleepVisible(3000, ac.signal).catch(() => {});
    expect(vi.getTimerCount()).toBe(before + 1);

    ac.abort();
    await Promise.resolve();
    expect(vi.getTimerCount()).toBe(before);
  });
});
