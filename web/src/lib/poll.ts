/**
 * The wait between two polls — which does not run while nobody is looking (F5.3).
 *
 * WHAT WAS MEASURED. Two loops poll `GET /files/graph-status` for the SAME file
 * at the same 3 s cadence: `Briefing.tsx` for the compile card and `page.tsx`
 * for the sidebar readiness chip. That is 40 requests a minute per open
 * workbook, and each one is not cheap on the server — `graph_compile_state`
 * reads up to 200 job rows out of SQLite and filters them in Python, on the box
 * that is at that moment compiling a workbook.
 *
 * Neither loop stopped when the tab went to the background. A compile is
 * measured at 70.20 s cold; a reader who starts one, switches to their mail and
 * comes back in ten minutes paid the full 200 polls in each loop for a screen
 * nobody was looking at — and the browser kept the connection warm to do it.
 *
 * WHAT THIS DOES, and it is deliberately the smaller of the two designs.
 * `document.hidden` is not "the user went away"; it is "this document is not
 * being rendered", which is exactly the condition under which a fresh number
 * cannot be seen. So: wait the interval, and then, if the page is hidden, keep
 * waiting until it is shown again — at which point the poll fires IMMEDIATELY
 * rather than after another interval, because someone who has just come back is
 * looking at a number that may be ten minutes old.
 *
 * At most one poll is therefore in flight per hidden loop, and the first thing a
 * returning reader sees is a fresh read.
 *
 * WHAT IT DOES NOT DO: it does not long-poll. `GET /jobs/{id}/output?timeout_ms`
 * exists and blocks until the job is TERMINAL — so a client that waited on it
 * would learn nothing about `stage` (`reading` → `graph` → `knowledge` →
 * `validations` → `saving`, which `WorkbookStatus` renders) or about `queued`
 * for up to 30 s at a time. Trading a live progress display for a lower request
 * count is not a trade this screen should make, and there is no long-poll form
 * of `graph-status` to use instead.
 */
"use client";

/** True when the document is hidden, in an environment that has one. */
function hidden(): boolean {
  return typeof document !== "undefined" && document.visibilityState === "hidden";
}

/**
 * Resolve after `ms`, and then not until the page is visible.
 *
 * Rejects with the signal's reason if `signal` aborts — so a caller's `await`
 * simply does not continue, and the visibility listener is removed either way. A
 * poller that is torn down mid-wait must not leave a listener on `document`
 * holding its closure alive for the life of the page.
 */
export function sleepVisible(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(signal.reason ?? new Error("aborted"));
      return;
    }

    let timer: ReturnType<typeof setTimeout> | null = null;

    const cleanup = () => {
      if (timer !== null) clearTimeout(timer);
      timer = null;
      if (typeof document !== "undefined") {
        document.removeEventListener("visibilitychange", onVisibility);
      }
      signal?.removeEventListener("abort", onAbort);
    };

    const finish = () => {
      cleanup();
      resolve();
    };

    const onAbort = () => {
      cleanup();
      reject(signal?.reason ?? new Error("aborted"));
    };

    // The interval has elapsed. Either the page is being rendered, in which case
    // poll now, or it is not, in which case park until it is.
    const elapsed = () => {
      timer = null;
      if (!hidden()) {
        finish();
        return;
      }
      if (typeof document !== "undefined") {
        document.addEventListener("visibilitychange", onVisibility);
      }
    };

    function onVisibility() {
      if (!hidden()) finish();
    }

    signal?.addEventListener("abort", onAbort, { once: true });
    timer = setTimeout(elapsed, ms);
  });
}
