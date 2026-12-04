/**
 * Resuming an interrupted chunked upload.
 *
 * A PHPP workbook is ~10 MB and goes up in chunks. Before this, a chunk that
 * failed threw, and the whole transfer restarted from byte zero — on the exact
 * connection that had just proved it was unreliable. The backend has published
 * `GET /files/chunked-upload/{sid}/missing` the whole time, with a docstring
 * that says "use this to resume an interrupted upload", and no caller.
 *
 * What these tests pin is the part that is easy to get subtly wrong: after a
 * failure the client must NOT re-send what it *believes* it already sent. A
 * chunk can be in flight when the socket drops — accepted by the server, lost
 * on the way back — so the register's answer is the fact and the client's
 * bookkeeping is a guess. The assertions below are about which chunks go over
 * the wire the second time.
 *
 * House style: `fireEvent`/plain vitest matchers, no jest-dom.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { uploadFile } from "./api";

/** Over the 8 MB threshold, so `uploadFile` takes the chunked path. */
function bigFile(bytes = 9 * 1024 * 1024): File {
  const f = new File(["x"], "workbook.xlsx", {
    type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  });
  // A real 9 MB Blob would be slow and pointless: only `size` is read, and
  // `slice` on a File returns a Blob at any offset regardless of content.
  Object.defineProperty(f, "size", { value: bytes });
  return f;
}

const CHUNK = 3 * 1024 * 1024; // 3 chunks for a 9 MB file

function ok(body: unknown) {
  return { ok: true, status: 200, json: async () => body, text: async () => "" };
}

/** Chunk index from a `…/chunk?chunk_index=N` URL. */
function chunkIndexOf(url: string): number | null {
  const m = /chunk_index=(\d+)/.exec(url);
  return m ? Number(m[1]) : null;
}

interface Wiring {
  /** Indices whose FIRST attempt should fail, once each. */
  failOnce?: number[];
  /** What `/missing` reports when asked. */
  missing?: number[];
  /** Make the `/missing` probe itself fail. */
  missingUnavailable?: boolean;
}

/** Records every chunk index that reached the server, in order. */
function wire({ failOnce = [], missing = [], missingUnavailable = false }: Wiring) {
  const sent: number[] = [];
  const failed = new Set(failOnce);
  const calls: string[] = [];

  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    calls.push(url);

    if (url.includes("/chunked-upload/init")) {
      return ok({ session_id: "sess-1", chunk_size: CHUNK });
    }
    if (url.includes("/missing")) {
      if (missingUnavailable) throw new TypeError("network down");
      return ok({
        session_id: "sess-1",
        file_name: "workbook.xlsx",
        total_chunks: 3,
        received_count: 3 - missing.length,
        missing_count: missing.length,
        missing_chunks: missing,
        percentage: 0,
      });
    }
    if (url.includes("/complete")) {
      return ok({ file_id: "f1", original_name: "workbook.xlsx" });
    }
    const index = chunkIndexOf(url);
    if (index !== null) {
      if (failed.has(index)) {
        failed.delete(index); // fails once, then behaves
        throw new TypeError("Failed to fetch");
      }
      sent.push(index);
      return ok({});
    }
    throw new Error(`unexpected request: ${url}`);
  });

  vi.stubGlobal("fetch", fetchMock);
  return { sent, calls, fetchMock };
}

beforeEach(() => {
  vi.useFakeTimers();
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

/** Drives the promise and the backoff timers together. */
async function run<T>(p: Promise<T>): Promise<T> {
  const settled = p.then(
    (v) => ({ ok: true as const, v }),
    (e) => ({ ok: false as const, e }),
  );
  // Each pass lets pending microtasks run, then releases any backoff timer.
  for (let i = 0; i < 40; i++) {
    await Promise.resolve();
    await vi.advanceTimersByTimeAsync(2000);
  }
  const r = await settled;
  if (!r.ok) throw r.e;
  return r.v;
}

describe("chunked upload — resume", () => {
  it("sends each chunk once when nothing goes wrong", async () => {
    const { sent } = wire({});
    const pct: number[] = [];
    await run(uploadFile(bigFile(), (p) => pct.push(p)));
    expect(sent).toEqual([0, 1, 2]);
    // 90 % is the transfer ceiling; `complete` owns the last 10 %.
    expect(pct[pct.length - 1]).toBe(100);
    expect(Math.max(...pct.filter((p) => p < 100))).toBe(90);
  });

  it("re-sends ONLY what the server says is missing, not what it guessed", async () => {
    // Chunk 1 fails. The client stopped after 0, so its guess is "1 and 2 are
    // outstanding" — but the server says chunk 1 actually landed before the
    // socket dropped. Re-sending it would push 3 MB for nothing.
    const { sent } = wire({ failOnce: [1], missing: [2] });
    await run(uploadFile(bigFile()));
    expect(sent).toEqual([0, 2]);
  });

  it("asks the server before re-sending anything at all", async () => {
    const { calls } = wire({ failOnce: [1], missing: [1, 2] });
    await run(uploadFile(bigFile()));
    const probe = calls.findIndex((c) => c.includes("/missing"));
    const resent = calls.findIndex((c, i) => i > probe && chunkIndexOf(c) === 1);
    expect(probe).toBeGreaterThan(-1);
    expect(resent).toBeGreaterThan(probe);
  });

  it("completes when the probe reveals everything already arrived", async () => {
    // The failure was the response, not the upload: all three chunks are on the
    // server. Restarting the transfer here would be pure waste.
    const { sent } = wire({ failOnce: [2], missing: [] });
    const result = await run(uploadFile(bigFile()));
    expect(sent).toEqual([0, 1]);
    expect(result.file_id).toBe("f1");
  });

  it("surfaces the transfer failure, not the probe's, when the session is gone", async () => {
    // An expired session cannot be resumed. The honest error is the one that
    // broke the upload — the probe failing is a consequence of it.
    const { sent } = wire({ failOnce: [1], missingUnavailable: true });
    await expect(run(uploadFile(bigFile()))).rejects.toThrow("Failed to fetch");
    expect(sent).toEqual([0]);
  });

  it("gives up rather than retrying forever on a connection that stays down", async () => {
    const sent: number[] = [];
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/chunked-upload/init")) {
        return ok({ session_id: "sess-1", chunk_size: CHUNK });
      }
      if (url.includes("/missing")) {
        return ok({
          session_id: "sess-1", file_name: "w.xlsx", total_chunks: 3,
          received_count: 0, missing_count: 3, missing_chunks: [0, 1, 2], percentage: 0,
        });
      }
      throw new TypeError("Failed to fetch");
    });
    vi.stubGlobal("fetch", fetchMock);
    await expect(run(uploadFile(bigFile()))).rejects.toThrow("Failed to fetch");
    // Bounded: the initial pass plus CHUNK_RESUME_ATTEMPTS more, no more.
    const attempts = fetchMock.mock.calls.filter(
      (c) => chunkIndexOf(String(c[0])) !== null,
    ).length;
    expect(attempts).toBeLessThanOrEqual(4);
    expect(sent).toEqual([]);
  });
});
