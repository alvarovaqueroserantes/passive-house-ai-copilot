/**
 * The suite's workbook fixture — discovered, not hardcoded.
 *
 * WHY THIS EXISTS
 * ---------------
 * `smoke.spec.ts` used to name one workbook by id, by filename, by absolute path
 * and by six of its measured values. All four were true on one laptop. Measured
 * on this machine, 2026-09-04:
 *
 *   GET /files/e66651f1…/graph-status  ->  404 "not found — upload it first"
 *   WORKBOOK_PATH                      ->  /path/to/… (a macOS
 *                                          path; this repository moved to
 *                                          Windows on 2026-08-25)
 *
 * So the suite could not pass anywhere but on the machine it was written on, and
 * a run that failed said "element not found" rather than "your fixture is
 * missing" — the twelve specs failed for a reason none of them named.
 *
 * WHAT REPLACES IT
 * ----------------
 * The workbook is discovered from the running backend, and its expected values
 * are READ FROM THE BACKEND at test time rather than transcribed into this file.
 *
 * That is not a weaker assertion. The contract these specs exist to hold is
 * "the client renders what the server published, and invents nothing" — and
 * comparing the DOM against a number this file fetched over HTTP tests exactly
 * that, on any machine, for any workbook. A number transcribed from another
 * laptop tests that plus "you have my laptop", and only ever fails for the
 * second reason.
 *
 * Both halves stay overridable, so a run CAN be pinned to one workbook:
 *   PLATFORM_E2E_FILE_ID        a compiled file id to use instead of discovery
 *   PLATFORM_E2E_WORKBOOK_PATH  the .xlsx for the chunked-upload spec
 */
import fs from "node:fs";
import path from "node:path";
import type { APIRequestContext } from "@playwright/test";

export const API_BASE = "http://127.0.0.1:8011";

export interface Kpi {
  kpi: string;
  label: string;
  coordinate: string;
  value: number | null;
  unit?: string;
  limit?: number | null;
  verdict?: string;
}

export interface Fixture {
  fileId: string;
  fileName: string;
  /** `/?file=…&name=…` — the shortcut that skips a cold compile. */
  url: string;
  kpis: Kpi[];
  /** The heating-demand KPI, which several specs assert on by name. */
  headlineKpi: Kpi;
  /** A local .xlsx over 8 MB for the chunked-upload path, or null. */
  workbookPath: string | null;
}

let cached: Fixture | null = null;

/** The uploads the backend already holds. Gitignored, machine-local, and the
 *  only place a real >8 MB PHPP workbook is guaranteed to exist on a machine
 *  that has ever run this app. */
function findLocalWorkbook(): string | null {
  const fromEnv = process.env.PLATFORM_E2E_WORKBOOK_PATH;
  if (fromEnv) return fs.existsSync(fromEnv) ? fromEnv : null;
  const dir = path.resolve(__dirname, "../../ai-svc/data/uploads");
  if (!fs.existsSync(dir)) return null;
  const candidates = fs
    .readdirSync(dir)
    .filter((f) => f.toLowerCase().endsWith(".xlsx"))
    .map((f) => path.join(dir, f))
    .filter((f) => {
      try {
        // >8 MB is what selects the chunked path in `uploadFile`, and that path
        // is the whole point of the spec that uses this.
        return fs.statSync(f).size > 8 * 1024 * 1024;
      } catch {
        return false;
      }
    });
  return candidates[0] ?? null;
}

async function graphReady(request: APIRequestContext, fileId: string): Promise<boolean> {
  try {
    const res = await request.get(`${API_BASE}/files/graph-status?file_id=${fileId}`);
    if (!res.ok()) return false;
    return Boolean((await res.json()).ready);
  } catch {
    return false;
  }
}

/** Resolve once per run and cache. */
export async function resolveFixture(request: APIRequestContext): Promise<Fixture> {
  if (cached) return cached;

  const pinned = process.env.PLATFORM_E2E_FILE_ID;
  let fileId = "";
  let fileName = "";

  if (pinned) {
    if (!(await graphReady(request, pinned))) {
      throw new Error(
        `PLATFORM_E2E_FILE_ID=${pinned} has no compiled graph on ${API_BASE}. ` +
          "Upload it and let the compile finish, or unset the variable to let the suite discover one.",
      );
    }
    fileId = pinned;
    fileName = pinned;
  } else {
    const res = await request.get(`${API_BASE}/phpp-projects`);
    const projects: { name: string; files: { file_id: string; filename: string }[] }[] =
      res.ok() ? await res.json() : [];
    for (const p of projects) {
      for (const f of p.files ?? []) {
        if (await graphReady(request, f.file_id)) {
          fileId = f.file_id;
          fileName = f.filename;
          break;
        }
      }
      if (fileId) break;
    }
  }

  if (!fileId) {
    // Loud, and it names the fix. The old failure mode was twelve specs each
    // reporting "element not found".
    throw new Error(
      `No compiled workbook found on ${API_BASE}. The smoke suite needs one: upload a PHPP ` +
        "workbook through the app and wait for the graph compile, or set PLATFORM_E2E_FILE_ID to a " +
        "file id that already has one.",
    );
  }

  // The FIRST briefing of a run pays for loading the compiled graph into a cold
  // process, and these graphs are large: the reference workbook is 589,838
  // nodes. Measured 2026-09-04 against a backend restarted seconds earlier —
  // this call exceeded Playwright's 60 s default and took the whole suite down
  // in `beforeAll` ("11 did not run"); the same call against the same file on
  // the warm process returned 200 in 1.1 s.
  //
  // `graph-status` cannot cover for it: `ready: true` means the graph is
  // COMPILED, which is a fact about the disk, not about this process having it
  // in memory. So the budget is explicit here rather than inherited, and it is
  // sized for a cold load rather than for the warm case everyone sees.
  const briefing = await request.get(`${API_BASE}/files/${fileId}/briefing`, {
    timeout: 180_000,
  });
  if (!briefing.ok()) {
    throw new Error(`GET /files/${fileId}/briefing → ${briefing.status()}`);
  }
  const payload = await briefing.json();
  const data = payload.data ?? payload;
  const kpis: Kpi[] = data.kpis ?? [];
  if (fileName === fileId && data.file) fileName = data.file;

  const headlineKpi =
    kpis.find((k) => k.kpi === "specific_heating_demand") ??
    kpis.find((k) => k.value != null);
  if (!headlineKpi) {
    throw new Error(`Workbook ${fileId} published no KPI with a value; nothing to assert on.`);
  }

  cached = {
    fileId,
    fileName,
    url: `/?file=${fileId}&name=${encodeURIComponent(fileName)}`,
    kpis,
    headlineKpi,
    workbookPath: findLocalWorkbook(),
  };
  return cached;
}

/** The fixture, after `resolveFixture` has run in `beforeAll`. */
export function fixture(): Fixture {
  if (!cached) throw new Error("resolveFixture() has not run — call it in beforeAll.");
  return cached;
}

/** One cell, straight from the backend, for the inspector spec. */
export async function cell(request: APIRequestContext, fileId: string, coordinate: string) {
  const res = await request.get(
    `${API_BASE}/files/${fileId}/cell?coordinate=${encodeURIComponent(coordinate)}`,
  );
  if (!res.ok()) throw new Error(`GET /files/${fileId}/cell?coordinate=${coordinate} → ${res.status()}`);
  const payload = await res.json();
  return (payload.data ?? payload) as { value?: unknown; formula?: string };
}

/**
 * How the briefing prints a KPI value, so a spec can look for the same string
 * the reader sees.
 *
 * The expression is `formatValue` in `web/src/components/Briefing.tsx`,
 * character for character — including the magnitude split (two fraction digits
 * under 10, one at or above it), which exists because this workbook's
 * quantities span several orders of magnitude.
 *
 * The locale is PINNED to "en-US" rather than left as `undefined`. In the app
 * `undefined` means the reader's locale; here it would mean Node's, which is
 * not necessarily the browser's — and the English Playwright project pins the
 * browser to en-US. Two different defaults would make this string disagree with
 * the DOM for a reason that has nothing to do with the code under test.
 *
 * A mirror is still a second copy and could drift, which is why the specs assert
 * the ROUNDED string in the table and the RAW value in the cell inspector, over
 * two different code paths. If this drifts, one of the two goes red.
 */
export function briefingValue(v: number): string {
  return v.toLocaleString("en-US", { maximumFractionDigits: v < 10 ? 2 : 1 });
}
