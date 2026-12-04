/**
 * The compile verdict the server has been sending since Wave 4, and nobody read.
 *
 * `GET /files/graph-status` attaches `compile: {status, job_id, detail, …}` from
 * the job register (`main.py`, `jobs_runner.graph_compile_state`). `GraphStatus`
 * declared three fields, the server sent four, and `grep -rn "\.compile" web/src`
 * returned nothing — the fourth read/write asymmetry this rebuild has found.
 *
 * The cost was not cosmetic. A compile the backend had already recorded as
 * FAILED was polled for the full ceiling — 200 polls × 3 s = ten minutes — and
 * then reported to the user as *"Graph compile did not finish within 600 s. The
 * workbook may be unusually large, or something went wrong."* That message
 * blames the file for something the server knew in the first three seconds, and
 * the real reason sat unread in `detail` the whole time.
 *
 * The other half is `queued`. This deployment's workbook lane is ONE worker, so
 * `queued` means somebody else's book is compiling and yours has not started —
 * and a progress display with an elapsed counter ticking beside it reads as
 * *your* compile being slow. These tests hold both.
 */
import { describe, expect, it, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";

import { I18nProvider, DICTIONARIES, LOCALES } from "@/lib/i18n";

/** Assert that some rendering of `key` is present, without naming a language.
 *
 * The locale arrives in an EFFECT now — `I18nProvider` starts at DEFAULT_LOCALE
 * and switches after mount — so under fake timers the flush ordering is not
 * something a test about compile verdicts should be pinning. It got worse than
 * that: the heading re-renders with the new locale while `state.message` holds a
 * string translated when the error was SET, so the alert can legitimately be
 * mixed. Neither fact is what these tests are about.
 *
 * So: the assertion is that the reader was told the right THING, in whichever
 * language the component settled on. */
function expectSaid(text: string, key: string) {
  const rendered = LOCALES.map((l) => DICTIONARIES[l][key].split("{")[0].trim());
  expect(rendered.some((r) => r.length > 0 && text.includes(r)),
    `none of ${JSON.stringify(rendered)} appears in ${JSON.stringify(text)}`).toBe(true);
}
import type { GraphStatus } from "@/lib/types";

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, getGraphStatus: vi.fn(), getBriefing: vi.fn(async () => ({})),
           startJob: vi.fn(async () => ({ id: "j9", name: "graph_compile",
             status: "queued", conversation_id: null, started_at: 1,
             ended_at: null, exit_detail: null })) };
});

import { ApiError, getBriefing, getGraphStatus, startJob } from "@/lib/api";
import { Briefing } from "./Briefing";

const mockStatus = vi.mocked(getGraphStatus);

function renderBriefing() {
  return render(
    <I18nProvider>
      <Briefing
        fileId="f1"
        fileName="Client.xlsx"
        onAskQuestion={() => {}}
        onCoordinateClick={() => {}}
        onOpenGraph={() => {}}
        onFileNotFound={() => {}}
      />
    </I18nProvider>,
  );
}

/** jsdom's `visibilityState` is a getter, so it is replaced rather than set. */
function setVisibility(state: "visible" | "hidden") {
  Object.defineProperty(document, "visibilityState", {
    configurable: true,
    get: () => state,
  });
  document.dispatchEvent(new Event("visibilitychange"));
}

const compiling: GraphStatus = { ready: false, node_count: 1200 };

beforeEach(() => {
  // `I18nProvider` resolves the locale through detectLocale(), which reads this
  // key first. DEFAULT_LOCALE is "es", so without this the assertions below
  // would be reading the Spanish dictionary while claiming to test the English
  // strings — see Conversation.test.tsx, which pins the same thing.
  localStorage.setItem("platform-locale", "en");
  vi.useFakeTimers({ shouldAdvanceTime: true });
  mockStatus.mockReset();
  // `mockClear`, not `mockReset`: these two are declared WITH an implementation
  // in the module factory above, and resetting them would strip it — leaving
  // `startJob` returning `undefined` for the retry test to await. Clearing is
  // still required, or a "does not queue" assertion below would be reading the
  // calls a previous test made.
  vi.mocked(startJob).mockClear();
  vi.mocked(getBriefing).mockClear();
});
afterEach(() => {
  vi.useRealTimers();
  setVisibility("visible");
});

describe("a compile the server has given up on", () => {
  it("stops at once and shows the register's own reason", async () => {
    mockStatus
      .mockResolvedValueOnce(compiling)
      .mockResolvedValue({
        ready: false,
        node_count: 1200,
        compile: {
          status: "failed",
          job_id: "j1",
          detail: "MemoryError: the worker was OOM-killed compiling this workbook",
          started_at: 1, ended_at: 2,
        },
      });

    renderBriefing();
    await vi.advanceTimersByTimeAsync(3500);

    // ASSERTED WITHOUT NAMING A LANGUAGE. `I18nProvider` applies the detected
    // locale in an effect now, so first paint is the default (`es`) and the
    // switch lands later; under fake timers that ordering is not something a
    // test should be pinning. It does not need to: what this test is ABOUT is
    // that the poll stopped and the register's own reason reached the reader,
    // and `detail` is data that no dictionary touches.
    await waitFor(() => expect(screen.getByRole("alert")).toBeTruthy());
    const text = screen.getByRole("alert").textContent ?? "";
    expect(text).toContain("OOM-killed");
    expectSaid(text, "briefing.compile.failed");
    // …and NOT the ten-minute message that used to be the only way out.
    expect(text).not.toContain("600 s");
    expect(text).not.toContain("unusually large");
    expect(text).not.toContain("inusualmente grande");
  });

  it("says so for a cancelled compile too, and does not invent a detail", async () => {
    mockStatus
      .mockResolvedValueOnce(compiling)
      .mockResolvedValue({
        ready: false, node_count: null,
        compile: { status: "cancelled", job_id: "j2", detail: null,
                   started_at: 1, ended_at: 2 },
      });

    renderBriefing();
    await vi.advanceTimersByTimeAsync(3500);

    await waitFor(() => expect(screen.getByRole("alert")).toBeTruthy());
    const text = screen.getByRole("alert").textContent ?? "";
    expectSaid(text, "briefing.compile.cancelled.bare");
    expect(text).not.toContain("null");
    expect(text).not.toContain("undefined");
  });

  it("keeps polling while the register says it is still going", async () => {
    // ANTI-VACUITY. The three assertions above would all pass over a component
    // that gave up on every poll. This is the control: a `running` verdict must
    // not be treated as a verdict at all.
    mockStatus.mockResolvedValue({
      ready: false, node_count: 900,
      compile: { status: "running", job_id: "j3", detail: null,
                 started_at: 1, ended_at: null },
    });

    renderBriefing();
    await vi.advanceTimersByTimeAsync(9500);

    expect(screen.queryByRole("alert")).toBeNull();
    expect(mockStatus.mock.calls.length).toBeGreaterThan(1);
  });
});

describe("waiting is not working", () => {
  it("says the wait is somebody else's while the job is queued", async () => {
    mockStatus.mockResolvedValue({
      ready: false, node_count: null,
      compile: { status: "queued", job_id: "j4", detail: null,
                 started_at: 1, ended_at: null },
    });

    renderBriefing();
    await waitFor(() =>
      expect(screen.getByText(/Waiting to compile/i)).toBeTruthy());
    expect(screen.getByText(/one at a time/i)).toBeTruthy();
    expect(screen.queryByText(/nodes indexed so far/i)).toBeNull();
  });

  it("shows the compiling display once the job is actually running", async () => {
    mockStatus.mockResolvedValue({
      ready: false, node_count: 1200,
      compile: { status: "running", job_id: "j5", detail: null,
                 started_at: 1, ended_at: null },
    });

    renderBriefing();
    await waitFor(() =>
      expect(screen.getByText(/Compiling formula graph/i)).toBeTruthy());
    expect(screen.queryByText(/Waiting to compile/i)).toBeNull();
  });
});

describe("retrying a dead compile", () => {
  it("queues a job instead of compiling inside a request thread", async () => {
    // `GET /briefing` IS the lazy-compile trigger, so the old retry compiled
    // inline — 70.20 s measured cold, holding one of the box's few request
    // handlers, outside the lane and invisible to the register that exists to
    // serialise exactly this.
    mockStatus
      .mockResolvedValueOnce({ ready: false, node_count: 10 })
      .mockResolvedValue({
        ready: false, node_count: 10,
        compile: { status: "failed", job_id: "j1", detail: "boom",
                   started_at: 1, ended_at: 2 },
      });

    renderBriefing();
    await vi.advanceTimersByTimeAsync(3500);
    await waitFor(() => expect(screen.getByRole("alert")).toBeTruthy());

    const retry = screen.getByRole("button", { name: /retry/i });
    retry.click();
    await waitFor(() =>
      expect(vi.mocked(startJob)).toHaveBeenCalledWith("graph_compile",
                                                       { file_id: "f1" }));
  });
});

describe("the FIRST compile goes in the lane too (F5.12)", () => {
  /** `ready: false`, and the register has never heard of this workbook. */
  const nothingQueued: GraphStatus = { ready: false, node_count: null };

  it("queues one when nothing has", async () => {
    // The case: a workbook uploaded in an earlier session and evicted from the
    // caches since. `GET /files/graph-status` starts nothing — it only watches —
    // and the upload warm that would have started one ran days ago.
    mockStatus.mockResolvedValue(nothingQueued);

    renderBriefing();
    await waitFor(() =>
      expect(vi.mocked(startJob)).toHaveBeenCalledWith("graph_compile",
                                                       { file_id: "f1" }));
  });

  it("does not compile down a request thread any more", async () => {
    // THE DEFECT ITSELF. `load()` used to fire `getBriefing(fileId).catch(() => {})`
    // here as a "belt and braces" trigger — and `GET /briefing` IS the lazy
    // compile, measured at 70.20 s cold, holding a FastAPI worker thread for
    // over a minute outside the lane, outside the session gate, with no job row
    // to show progress against or cancel, and its failure swallowed.
    //
    // The assertion is the ABSENCE, which is why the test above exists: together
    // they say the compile still starts, by the other route.
    mockStatus.mockResolvedValue(nothingQueued);

    renderBriefing();
    await vi.advanceTimersByTimeAsync(9500);

    expect(vi.mocked(getBriefing)).not.toHaveBeenCalled();
  });

  it("queues one when a finished compile has been evicted", async () => {
    // `done` beside `ready: false` is not a contradiction: `graph_compile_state`
    // keys the row by CONTENT, so a compile that really did finish for these
    // exact bytes can be reported long after the graph it produced was dropped
    // from the cache. Polling that would wait out the ceiling.
    mockStatus.mockResolvedValue({
      ready: false, node_count: 1200,
      compile: { status: "done", job_id: "j6", detail: null,
                 started_at: 1, ended_at: 2 },
    });

    renderBriefing();
    await waitFor(() => expect(vi.mocked(startJob)).toHaveBeenCalled());
  });

  for (const status of ["queued", "running"] as const) {
    it(`does not queue a second one while the register says ${status}`, async () => {
      // The lane is ONE worker. A second compile of the same workbook is two
      // minutes during which every other upload waits, and `POST /jobs` would
      // refuse it with a 409 anyway — asking is still the wrong thing to do.
      mockStatus.mockResolvedValue({
        ready: false, node_count: 900,
        compile: { status, job_id: "j7", detail: null,
                   started_at: 1, ended_at: null },
      });

      renderBriefing();
      await vi.advanceTimersByTimeAsync(9500);

      expect(vi.mocked(startJob)).not.toHaveBeenCalled();
      // …and the poll really did run, so this is not passing on a dead render.
      expect(mockStatus.mock.calls.length).toBeGreaterThan(1);
    });
  }

  for (const status of ["failed", "cancelled"] as const) {
    it(`does not silently re-run a ${status} compile`, async () => {
      // DELIBERATE. Auto-requeueing here would spend the lane re-running a
      // compile that just died AND hide the register's reason behind a fresh
      // progress card — the reader would watch it fail again with no idea why.
      // The poll surfaces `detail` and offers Retry; pressing it is theirs.
      mockStatus.mockResolvedValue({
        ready: false, node_count: 10,
        compile: { status, job_id: "j8", detail: "boom",
                   started_at: 1, ended_at: 2 },
      });

      renderBriefing();
      await vi.advanceTimersByTimeAsync(3500);
      await waitFor(() => expect(screen.getByRole("alert")).toBeTruthy());

      expect(vi.mocked(startJob)).not.toHaveBeenCalled();
      expect(screen.getByRole("alert").textContent ?? "").toContain("boom");
    });
  }

  it("a 409 is not an error to show — it is the answer", async () => {
    // `POST /jobs` refuses a duplicate for this workbook with 409 (`main.py`).
    // Two tabs open on the same file is the ordinary way to reach it, and the
    // second one asked for a compile and got told there already is one.
    //
    // Rejected PERSISTENTLY rather than once, because that is what the server
    // does: the duplicate stays a duplicate for as long as the other job is
    // queued or running, so every attempt this component makes gets the same
    // answer. (`mockRejectedValueOnce` catches the same mutation today — this is
    // the faithful stub, not a stronger one.)
    mockStatus.mockResolvedValue(nothingQueued);
    vi.mocked(startJob).mockRejectedValue(
      new ApiError(409, "a graph_compile job for this workbook is already queued"));

    renderBriefing();
    await waitFor(() => expect(vi.mocked(startJob)).toHaveBeenCalled());
    await vi.advanceTimersByTimeAsync(6500);

    expect(screen.queryByRole("alert")).toBeNull();
    // The poll carried on, so this is not passing on a component that stopped.
    expect(mockStatus.mock.calls.length).toBeGreaterThan(1);
  });
});

describe("polling stops when nobody is looking (F5.3)", () => {
  it("does not keep asking while the tab is in the background", async () => {
    // TEN MINUTES OF A BACKGROUNDED TAB used to be 200 requests from this
    // component and 200 more from `page.tsx`'s sidebar chip, each of them
    // reading up to 200 job rows out of SQLite on the machine that is at that
    // moment compiling a workbook.
    mockStatus.mockResolvedValue({
      ready: false, node_count: 900,
      compile: { status: "running", job_id: "j9", detail: null,
                 started_at: 1, ended_at: null },
    });

    renderBriefing();
    await waitFor(() => expect(mockStatus.mock.calls.length).toBe(1));
    setVisibility("hidden");
    await vi.advanceTimersByTimeAsync(600_000);

    // At most the one already-scheduled wait can land; nothing after it.
    expect(mockStatus.mock.calls.length).toBeLessThanOrEqual(2);
  });

  it("asks again the moment the reader comes back", async () => {
    // ANTI-VACUITY, and the other half of the feature: a component that simply
    // stopped polling would pass the test above and be broken. What the reader
    // must not get is a number that stopped ten minutes ago with no sign of it.
    mockStatus.mockResolvedValue({
      ready: false, node_count: 900,
      compile: { status: "running", job_id: "j9", detail: null,
                 started_at: 1, ended_at: null },
    });

    renderBriefing();
    await waitFor(() => expect(mockStatus.mock.calls.length).toBe(1));
    setVisibility("hidden");
    await vi.advanceTimersByTimeAsync(600_000);
    const whileHidden = mockStatus.mock.calls.length;

    setVisibility("visible");
    await waitFor(() =>
      expect(mockStatus.mock.calls.length).toBeGreaterThan(whileHidden));
  });

  it("keeps polling a visible tab, which is the control", async () => {
    mockStatus.mockResolvedValue({
      ready: false, node_count: 900,
      compile: { status: "running", job_id: "j9", detail: null,
                 started_at: 1, ended_at: null },
    });

    renderBriefing();
    await vi.advanceTimersByTimeAsync(9500);
    expect(mockStatus.mock.calls.length).toBeGreaterThan(2);
  });
});

describe("a compile nothing will end (P6.8)", () => {
  /** `jobs_runner.stuck_for` turns a `running` row older than
   *  `settings.JOB_MAX_RUN_S` into this verdict. The ROW still says `running` —
   *  the register reports, it never kills — so the client is the only thing that
   *  can stop treating it as progress. */
  const stuck = {
    ready: false, node_count: 900,
    compile: { status: "stuck" as const, job_id: "jS", detail: null,
               started_at: 1, ended_at: null, stuck_for_s: 420.4 },
  };

  it("stops at once and says what is holding the lane", async () => {
    // Before this branch a `stuck` verdict polled to the 10-minute ceiling and
    // ended on "the workbook may be unusually large" — the same failure the
    // `failed` branch was written for, one status along.
    mockStatus.mockResolvedValueOnce(compiling).mockResolvedValue(stuck);

    renderBriefing();
    await vi.advanceTimersByTimeAsync(3500);

    await waitFor(() => expect(screen.getByRole("alert")).toBeTruthy());
    const text = screen.getByRole("alert").textContent ?? "";
    expect(text).toContain("420");
    expect(text).toMatch(/workbook lane|carril del workbook/);
    expect(text).not.toContain("unusually large");
    expect(text).not.toContain("inusualmente grande");
  });

  it("offers Retry, because a restart is what clears it", async () => {
    mockStatus.mockResolvedValueOnce(compiling).mockResolvedValue(stuck);
    renderBriefing();
    await vi.advanceTimersByTimeAsync(3500);
    await waitFor(() =>
      expect(screen.getByRole("button", { name: /retry/i })).toBeTruthy());
  });

  it("does NOT queue a second compile behind it", async () => {
    // The point of not putting `stuck` in `needsCompile`: the body still holds
    // the single workbook lane, so a new job would queue behind something
    // nothing can end.
    mockStatus.mockResolvedValue(stuck);
    renderBriefing();
    await vi.advanceTimersByTimeAsync(9500);
    expect(vi.mocked(startJob)).not.toHaveBeenCalled();
  });

  it("does not report a healthy running compile as stuck", async () => {
    // ANTI-VACUITY. The three above would all pass over a component that treated
    // every `running` compile as stuck, which would put an error card over every
    // working compile in the product.
    mockStatus.mockResolvedValue({
      ready: false, node_count: 900,
      compile: { status: "running", job_id: "jR", detail: null,
                 started_at: 1, ended_at: null },
    });
    renderBriefing();
    await vi.advanceTimersByTimeAsync(9500);
    expect(screen.queryByRole("alert")).toBeNull();
  });
});

describe("the strings exist in both dictionaries", () => {
  it("has no key that falls back to English for a Spanish reader", () => {
    // DEFAULT_LOCALE is "es", and the fallback chain serves the English string
    // for a missing key silently — so a missing translation is invisible in
    // exactly the locale most users get.
    const keys = ["briefing.queued", "briefing.queuedDesc",
                  "briefing.compile.stuck", "briefing.compile.stuck.bare",
                  "briefing.compile.failed", "briefing.compile.failed.bare",
                  "briefing.compile.cancelled", "briefing.compile.cancelled.bare"];
    for (const locale of LOCALES) {
      for (const key of keys) {
        expect(DICTIONARIES[locale][key], `${locale}:${key}`).toBeTruthy();
      }
    }
    for (const key of keys) {
      expect(DICTIONARIES.es[key]).not.toBe(DICTIONARIES.en[key]);
    }
  });
});
