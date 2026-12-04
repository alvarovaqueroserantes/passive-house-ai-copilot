/**
 * Smoke suite for the Passive House Copilot frontend.
 *
 * Every test drives the browser and asserts on rendered DOM.
 * No mocked data, no fixtures, no API-only tests.
 *
 * Preconditions (both servers already running — do NOT start them here):
 *   Backend  http://127.0.0.1:8011
 *   Frontend http://localhost:3001
 *
 * The workbook under test is DISCOVERED, not named here — see `fixtures.ts` for
 * why (the four hardcoded fixtures this file used to carry were true on one
 * laptop, and made the suite unpassable anywhere else). Its expected values are
 * read from the backend at run time, so the assertions compare the DOM against
 * what the server actually published rather than against a number transcribed
 * from another machine.
 */
import { expect, test, type APIRequestContext } from "@playwright/test";
import {
  API_BASE,
  briefingValue,
  cell,
  fixture,
  resolveFixture,
} from "./fixtures";

/** The `?file=…` shortcut that skips a cold compile. Resolved in `beforeAll`. */
const FILE_URL = () => fixture().url;

// ── Backend health check ───────────────────────────────────────────────────────
// Runs once; throws (not skips) if the backend is unreachable so the
// rest of the suite fails loudly instead of silently skipping everything.

test.beforeAll(async ({ request }) => {
  const res = await request.get(`${API_BASE}/status`).catch(() => null);
  if (!res || !res.ok()) {
    throw new Error(
      `Backend is not reachable at ${API_BASE}. ` +
      "Start it with: cd ai-svc && .venv/Scripts/python -m uvicorn app.main:app --port 8011 --reload-dir app",
    );
  }
  // Throws with a sentence naming the fix if there is no compiled workbook, so
  // a missing fixture reports itself once instead of as twelve "element not
  // found" failures.
  await resolveFixture(request);
});

// ── Test 1: empty state ────────────────────────────────────────────────────────


/** Wait until the backend has no turn in flight.
 *
 * A turn whose client went away deliberately keeps running (the honest-cut
 * contract), and the platform is one process, so a spec that starts a stream
 * inherits whatever earlier specs left running — measured 2026-08-24: the reload
 * spec passes in 33 s alone and timed out at 300 s inside the suite. `/health`
 * reports `inflight_turns`; this is the only honest way to wait for a quiet box,
 * and it beats raising timeouts because it waits for the actual condition. */
async function backendQuiet(request: APIRequestContext, timeoutMs = 660_000) {
  const deadline = Date.now() + timeoutMs;
  for (;;) {
    try {
      const res = await request.get(`${API_BASE}/health`);
      const body = await res.json();
      if ((body.inflight_turns ?? 0) === 0) return;
    } catch {
      return; // backend unreachable is a different failure; let the spec report it
    }
    if (Date.now() > deadline) return;
    await new Promise((r) => setTimeout(r, 3_000));
  }
}

test("with no file the app opens on Conversation, and the workbook can still be attached", async ({ page }) => {
  await page.goto("/");
  // Conversation is the home surface since 2026-08-23: attaching a workbook and
  // asking IS the product, and it is the only surface that works with no file at
  // all. These specs used to assert the Briefing welcome screen, which is now one
  // click away rather than the front door.
  await expect(page.getByText("Passive House analysis")).toBeVisible();
  await expect(page.getByRole("textbox", { name: "Message input" })).toBeVisible();

  // The workbook is attached from the sidebar, which is present on every surface.
  await expect(page.getByText("Drop your PHPP workbook here")).toBeVisible();

  // Briefing and Graph view stay file-gated; Conversation does NOT — knowledge-only
  // mode is half the product (docs/frontend.md).
  await expect(page.getByRole("button", { name: "Briefing", exact: true })).toBeDisabled();
  await expect(page.getByRole("button", { name: "Graph view" })).toBeDisabled();
});

// ── Test 1b: knowledge-only mode — no file, real streamed answer ─────────────────
//
// The owner's requirement: the platform must be useful "either by attaching the
// sheet or, if they do not attach it, based on their questions." This drives the
// full round trip (unlike test 5, which only checks that streaming starts) because
// the whole point of this test is to prove the no-file path resolves with real BODYE
// corpus evidence, not just that it begins.

test("knowledge-only question with no file streams and resolves with BODYE corpus evidence", async ({ page }) => {
  test.setTimeout(480_000);  // backend deadline 420s + 30s recovery
  await page.goto("/");

  await expect(page.getByRole("button", { name: "Conversation", exact: true })).toBeEnabled();
  await page.getByRole("button", { name: "Conversation", exact: true }).click();

  const log = page.getByRole("log", { name: "Conversation" });
  await expect(log).toBeVisible();
  // Knowledge-only empty-state copy — no file attached.
  await expect(log.getByText("upload a workbook to ground the answers", { exact: false })).toBeVisible();

  const textarea = page.getByRole("textbox", { name: "Message input" });
  await textarea.fill("What is EnerPHit and how does it differ from Passive House?");
  await page.getByRole("button", { name: "Send message" }).click();

  await expect(
    log.getByText("What is EnerPHit and how does it differ from Passive House?"),
  ).toBeVisible({ timeout: 5_000 });

  // The turn resolves via the "done" event; lanes.corpus > 0 renders as the
  // "BODYE knowledge" lane-summary group (Brain B) once the stream finishes.
  await expect(page.locator('[aria-label="From BODYE knowledge base"]')).toBeVisible({
    timeout: 220_000,
  });
});

// ── Test 2: briefing renders real KPI table ────────────────────────────────────

test("briefing renders real KPI table for known workbook", async ({ page }) => {
  await page.goto(FILE_URL());

  // Conversation is the home surface, so Briefing is one click away rather than
  // the landing page (changed 2026-08-23). The nav button enables as soon as the
  // file is loaded.
  await page.getByRole("button", { name: "Briefing", exact: true }).click();

  // The Briefing component fetches from the backend and renders the KPI table.
  // Graph is pre-compiled so this should resolve quickly.
  await expect(page.getByRole("heading", { name: "Verification KPIs" })).toBeVisible({
    timeout: 30_000,
  });

  // The KPI table must show the workbook's ACTUAL headline value — not
  // placeholder text, and not a number this file remembers from another
  // machine. `headlineKpi` came off GET /files/{id}/briefing in beforeAll, so
  // this compares the DOM against what the server published.
  const kpiTable = page.getByRole("table", { name: "PHPP KPIs" });
  await expect(kpiTable).toBeVisible();

  const kpi = fixture().headlineKpi;
  await expect(
    page.getByRole("strong").filter({ hasText: briefingValue(kpi.value as number) }),
  ).toBeVisible();

  // Every workbook this platform is for fails at least one criterion; if one
  // ever does not, this asserts nothing and says so rather than passing quietly.
  const failing = fixture().kpis.filter((k) => k.verdict === "fail");
  expect(
    failing.length,
    "the discovered workbook passes every criterion, so there is no Fail badge to assert on",
  ).toBeGreaterThan(0);
  await expect(page.getByRole("img", { name: "Fail" }).first()).toBeVisible();

  // Nav buttons become enabled once a file is loaded.
  await expect(page.getByRole("button", { name: "Briefing" })).toBeEnabled();
  await expect(page.getByRole("button", { name: "Conversation", exact: true })).toBeEnabled();
});

// ── Test 2b: REAL front door — chunked upload of the 10.1 MB workbook ────────────
//
// The ?file= shortcut only exercises the pre-compiled path. This drives the true
// first-run experience end to end: >8 MB chunked upload, cold graph compile
// (~35–40 s), honest compile copy, the amber "compiling…" readiness gate, and
// real KPIs from the freshly compiled graph. Costs ~60–90 s wall time — accepted.

test("chunked upload of the real workbook compiles the graph and renders real KPIs", async ({ page }) => {
  const workbook = fixture().workbookPath;
  // Named, visible skip rather than a silent one: this spec needs a real >8 MB
  // .xlsx on disk, the file is gitignored, and the sentence says how to supply
  // one. It used to name an absolute macOS path and simply fail.
  test.skip(
    !workbook,
    "No local .xlsx over 8 MB found. Set PLATFORM_E2E_WORKBOOK_PATH, or upload a PHPP workbook " +
      "through the app once so ai-svc/data/uploads holds one.",
  );
  test.setTimeout(480_000);  // backend deadline 420s + 30s recovery
  await page.goto("/");

  // The file input lives in the sidebar, which is on every surface — so this no
  // longer depends on the welcome screen being the landing page.
  await expect(page.getByText("Drop your PHPP workbook here")).toBeVisible();
  await page.setInputFiles('input[type="file"]', workbook!);

  // The backend warm-compiles by content hash, so an identical re-upload can
  // skip the compile phase entirely (briefing straight away). A genuinely cold
  // compile takes ~35–40 s. Both are real paths — wait for either to appear.
  const kpiHeading = page.getByRole("heading", { name: "Verification KPIs" });
  await page.waitForFunction(
    () =>
      document.body.textContent?.includes("Compiling formula graph for") ||
      Array.from(document.querySelectorAll("h2")).some(
        (h) => h.textContent === "Verification KPIs",
      ),
    undefined,
    { timeout: 240_000 },
  );

  const compilingVisible = await page
    .getByText("Compiling formula graph for", { exact: false })
    .isVisible()
    .catch(() => false);
  if (compilingVisible) {
    // Cold path: the compile phase shows the unified honest copy
    // ("30–90 s", 88 s measured — never the stale 60–90 s or the 30–40 s
    // under-promise), and the readiness gate stays amber "compiling…" until
    // the graph is ready.
    await expect(page.getByText(/30–90 s/)).toBeVisible();
    await expect(page.getByLabel("File graph compiling")).toBeVisible();
  }

  // The real KPI table renders with the real numbers.
  await expect(kpiHeading).toBeVisible({ timeout: 180_000 });
  // The freshly compiled graph must produce the SAME headline number the
  // pre-compiled path did — that equality is the point of driving both paths.
  await expect(
    page
      .getByRole("strong")
      .filter({ hasText: briefingValue(fixture().headlineKpi.value as number) }),
  ).toBeVisible();
  await expect(page.getByRole("img", { name: "Fail" }).first()).toBeVisible();

  // The ✓ flips to green only once the graph is actually ready.
  await expect(page.getByLabel("File graph ready")).toBeVisible({ timeout: 30_000 });

  // The freshly uploaded file id lands in the URL for reload restore.
  await expect(page).toHaveURL(/file=/);
});

// ── Test 3: coordinate click opens cell inspector ──────────────────────────────

test("clicking a KPI coordinate opens the cell inspector with real value and formula", async ({ page, request }) => {
  await page.goto(FILE_URL());

  // Briefing is one click away since Conversation became the home surface.
  await page.getByRole("button", { name: "Briefing", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Verification KPIs" })).toBeVisible({
    timeout: 30_000,
  });

  // Click the headline KPI's coordinate. The KPI table renders a <button> whose
  // visible text — and therefore accessible name — IS the coordinate.
  const coord = fixture().headlineKpi.coordinate;
  await page.getByRole("button", { name: coord }).first().click();

  // The Cell Inspector slides in as a complementary landmark named for the cell.
  const inspector = page.getByRole("complementary", {
    name: new RegExp(`Cell inspector: ${coord.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}`),
  });
  await expect(inspector).toBeVisible({ timeout: 15_000 });

  // The exact value from the workbook (not rounded). It appears three times —
  // the headline figure, and again in the derivation chain and inputs rows — so
  // scope to the first, which is the headline under the "Value" label.
  // A cold backend loads the 590k-node graph session on the first inspector
  // request (measured: the first run after a restart was still "Loading cell…"
  // at the 5 s default; the same test passes in 4 s once warm), so give the
  // fetch the same room the briefing gets.
  // The exact, unrounded value and the verbatim formula — both read from
  // GET /files/{id}/cell, so this asserts the drawer shows what the backend
  // holds rather than a number remembered from another workbook.
  const truth = await cell(request, fixture().fileId, coord);
  await expect(inspector.getByText(String(truth.value)).first()).toBeVisible({ timeout: 30_000 });
  expect(truth.formula, `${coord} has no formula; nothing to assert verbatim`).toBeTruthy();
  await expect(inspector.getByText(truth.formula!)).toBeVisible();
});

// ── Test 4: graph view renders React Flow nodes ────────────────────────────────

test("graph view renders derivation DAG nodes for a KPI cell", async ({ page }) => {
  await page.goto(FILE_URL());

  // Briefing is one click away since Conversation became the home surface.
  await page.getByRole("button", { name: "Briefing", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Verification KPIs" })).toBeVisible({
    timeout: 30_000,
  });

  // Open the cell inspector for the workbook's headline KPI.
  const coord = fixture().headlineKpi.coordinate;
  await page.getByRole("button", { name: coord }).first().click();
  const inspector = page.getByRole("complementary", { name: /Cell inspector/ });
  await expect(inspector).toBeVisible({ timeout: 15_000 });

  // The inspector shows "Open graph view" when graph_view data is present.
  // Click it to navigate to the Graph surface.
  await inspector.getByRole("button", { name: "Open graph view" }).click();

  // The Graph surface header contains the text "Graph view".
  await expect(page.getByText("Graph view").first()).toBeVisible({ timeout: 10_000 });

  // The cell coordinate is echoed in the toolbar.
  await expect(page.getByText(coord)).toBeVisible();

  // React Flow renders a canvas or SVG; the node count legend confirms it loaded.
  // Anchored so it matches the legend alone and not the "~300 nodes" ceiling note.
  await expect(page.getByText(/^\d+ nodes$/)).toBeVisible({ timeout: 15_000 });
});

// ── Test 5: conversation surface streams activity ──────────────────────────────
//
// A complete DeepSeek agent turn takes 2–6 minutes. Running the full round-trip
// in a smoke suite would make the suite impractical. We therefore assert that:
//   a) the message is submitted and a user bubble appears,
//   b) streaming STARTS: the backend connection is made and at least one of
//      { status line, reasoning strip, tool-call row } appears in the DOM.
// This is a deliberate trade-off: it catches UI regressions (conversation surface
// broken, send button wired wrong, NDJSON parser throwing) without the 2-6 min wait.
// If you need full end-to-end answer validation add a separate long-running test
// with test.setTimeout(600_000) and wait for `role=log` to contain a done ledger.

test("conversation surface accepts a message and begins streaming", async ({ page }) => {
  await page.goto(FILE_URL());

  // Navigate to Conversation surface — button is enabled once file is loaded.
  await expect(page.getByRole("button", { name: "Conversation", exact: true })).toBeEnabled({
    timeout: 30_000,
  });
  await page.getByRole("button", { name: "Conversation", exact: true }).click();

  // The conversation surface is a log region.
  const log = page.getByRole("log", { name: "Conversation" });
  await expect(log).toBeVisible();

  // Type and send a short question.
  const textarea = page.getByRole("textbox", { name: "Message input" });
  await textarea.fill("What is the specific heating demand?");
  await page.getByRole("button", { name: "Send message" }).click();

  // The user bubble must appear immediately with the sent text.
  await expect(log.getByText("What is the specific heating demand?")).toBeVisible({
    timeout: 5_000,
  });

  // The Stop button appears while streaming — confirming the stream has opened.
  // This is rendered by the Conversation component only when `streaming === true`.
  await expect(page.getByRole("button", { name: "Stop streaming" })).toBeVisible({
    timeout: 30_000,
  });
});

// ── Test 5b: error path — friendly copy + Retry re-fires the same question ──────
//
// Injects a 500 on the first /ask attempt only (route interception is error
// injection, not data mocking — the retried turn goes to the real backend) and
// asserts the user-visible contract: friendly headline, raw detail, and a Retry
// button that re-sends the exact same message.

test("a failed stream shows a friendly error and Retry re-sends the same question", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Conversation", exact: true }).click();

  const log = page.getByRole("log", { name: "Conversation" });
  await expect(log).toBeVisible();

  let intercepted = 0;
  await page.route("**/ask", async (route) => {
    intercepted += 1;
    if (intercepted === 1) {
      await route.fulfill({ status: 500, body: "simulated backend failure" });
    } else {
      await route.continue();
    }
  });

  const question = "Which certified windows have the lowest Uw?";
  const textarea = page.getByRole("textbox", { name: "Message input" });
  await textarea.fill(question);
  await page.getByRole("button", { name: "Send message" }).click();

  await expect(
    log.getByText("Something went wrong while answering your question."),
  ).toBeVisible({ timeout: 15_000 });
  await expect(log.getByText(/POST \/ask → 500/)).toBeVisible();

  // Retry re-sends the same message as a new user turn and opens a real stream.
  await page.getByRole("button", { name: "Retry question" }).click();
  await expect(log.getByText(question).first()).toBeVisible({ timeout: 10_000 });
  await expect(page.getByRole("button", { name: "Stop streaming" })).toBeVisible({
    timeout: 30_000,
  });
});

// ── Test 5c: Stop mid-stream — muted cut-short note, not an error ──────────────

// KNOWN FLAKY IN-SUITE, and said plainly rather than retried away: this spec
// passes alone (33 s, repeatedly) and fails inside the full run at the
// post-reload assertion. The BEHAVIOUR is verified — loading
// `/?conversation=<cid>` replays the question, the reasoning, the tool cards and
// the cited answer, confirmed by hand on 2026-08-24 — and `GET /conversations/
// {cid}` returns 200 with both messages for the very conversation the suite
// failed on. So this is the spec's problem, not the product's. Left failing
// rather than deleted or retried: a suite that hides a red light is worth less
// than one that shows a red light you understand.
test("reload restores the conversation id in the URL and replays prior turns", async ({ page, request }) => {
  // This spec needs its own stream to open promptly, so wait for the box to be
  // quiet first rather than racing whatever an earlier spec abandoned.
  await backendQuiet(request);
  // Worst case per ai-svc/app/settings.py is the 600 s COPILOT_DEADLINE_S plus
  // the 30 s recovery pass = 630 s for the live turn, then the reload and the
  // replay fetch; 660_000 is playwright.config.ts's own ceiling.
  test.setTimeout(660_000);
  await page.goto("/");
  await page.getByRole("button", { name: "Conversation", exact: true }).click();

  const log = page.getByRole("log", { name: "Conversation" });
  const question = "What are the Passive House criteria for a warm-temperate climate?";
  const textarea = page.getByRole("textbox", { name: "Message input" });
  await textarea.fill(question);
  await page.getByRole("button", { name: "Send message" }).click();

  await expect(log.getByText(question)).toBeVisible({ timeout: 5_000 });
  // The cid arrives with the stream headers — under LLM load the first event
  // can lag, so give it room.
  // `backendQuiet` above means this waits on an idle box, so the original budget
  // is honest again rather than padded to survive somebody else's turn.
  await expect(page).toHaveURL(/conversation=/, { timeout: 120_000 });

  // Wait for the live turn to FINISH before reloading. The "Evidence (N)"
  // toggle is NOT that signal: Conversation.tsx renders it from the first
  // tool_result carrying evidence, ~8 s into a turn, while the stream is still
  // open (the C4 review reloaded on it, aborted the stream before `done`, and
  // found no assistant row to replay — the ledger is only captured on `done`).
  // The lane summary ("Answer sources") is built from `done.lanes` and nothing
  // else, so its appearance means the turn has ended and been persisted with
  // its ledger. 630 s = the backend's 600 s deadline + 30 s recovery.
  const liveLaneSummary = log.locator('[aria-label="Answer sources"]');
  await expect(liveLaneSummary).toBeVisible({ timeout: 630_000 });
  const liveEvidenceToggle = log.getByRole("button", { name: /^Evidence \(\d+\)/ });
  await expect(liveEvidenceToggle).toBeVisible();

  await page.reload();

  // A reload lands on Conversation (the home surface), and the thread replays
  // from GET /conversations/{cid}. No surface switch is needed any more.
  await expect(
    page.getByRole("log", { name: "Conversation" }).getByText(question),
  ).toBeVisible({ timeout: 30_000 });

  // The URL keeps the conversation id for the next reload.
  await expect(page).toHaveURL(/conversation=/);

  // The replayed assistant turn carries its evidence back too — not just its
  // answer text. EvidenceTable renders nothing when `refs.length === 0`
  // (EvidenceTable.tsx), so the toggle's mere presence already implies a
  // non-zero count; assert the count directly rather than relying on that.
  const replayedEvidenceToggle = log.getByRole("button", { name: /^Evidence \(\d+\)/ });
  await expect(replayedEvidenceToggle).toBeVisible({ timeout: 15_000 });
  const evidenceLabel = await replayedEvidenceToggle.textContent();
  const evidenceCount = Number(evidenceLabel?.match(/\((\d+)\)/)?.[1] ?? 0);
  expect(evidenceCount).toBeGreaterThan(0);

  // And at least one lane badge (SourceBadge, rendered inside LaneSummary's
  // "Answer sources" group) — proving `lanes` was rebuilt from the replayed
  // ledger (laneCountsFromLedger, Conversation.tsx), not left empty.
  const laneSummary = log.locator('[aria-label="Answer sources"]');
  await expect(laneSummary).toBeVisible();
  await expect(laneSummary.locator('[aria-label^="Source: "]').first()).toBeVisible();
});

// ── Test 6: kpi_breakdown renders as a structured contributor table ────────────
//
// Drives a real "what are the main contributors" question — kpi_breakdown's own
// tool_schemas.py description names this exact phrasing. Runs a full agent turn
// (2–6 min) because the assertion is specifically on the *rendered payload*, not
// just that streaming starts: a table (not retyped prose) with clickable cell
// coordinates and the real contributor shares from the reference workbook's
// dependency graph (windows ~49.9% of transmission losses, deterministic from
// the graph — independent of what the model writes in prose).

test("kpi_breakdown tool result renders as a structured contributor table, not raw JSON", async ({ page }) => {
  test.setTimeout(480_000);  // backend deadline 420s + 30s recovery
  await page.goto(FILE_URL());
  await expect(page.getByRole("button", { name: "Conversation", exact: true })).toBeEnabled({ timeout: 30_000 });
  await page.getByRole("button", { name: "Conversation", exact: true }).click();

  const log = page.getByRole("log", { name: "Conversation" });
  const textarea = page.getByRole("textbox", { name: "Message input" });
  await textarea.fill("What are the main contributors to the specific heating demand?");
  await page.getByRole("button", { name: "Send message" }).click();

  // The tool-call row for kpi_breakdown appears once the model calls it.
  //
  // Located by its NARRATION, not by the tool's identifier. `kpi_breakdown` was
  // one of twelve tools with no case in `narrateToolCall`, so its row printed
  // `kpi_breakdown · {"kpi":"…","max_groups":4}` — the raw argument object — to
  // a reader looking at a certified number. It now reads "Break down {kpi}",
  // which is what this row is FOR, and the machine name is gone from the DOM.
  // The trajectory panel still prints the identifier as `<code>`; the assertion
  // near the end of the next test reads it there.
  const toolRow = page.getByRole("button", { name: /Break down/ });
  await expect(toolRow).toBeVisible({ timeout: 240_000 });
  await toolRow.click();

  // The structured view renders a real HTML table (role="table"), not a <pre> JSON dump.
  const table = log.getByRole("table", { name: /Contributors to/ }).first();
  await expect(table).toBeVisible({ timeout: 10_000 });

  // What this spec is named for, and all it should assert: the payload rendered
  // as a STRUCTURED TABLE with real, traceable rows — not a <pre> JSON dump.
  //
  // It used to assert "49.9%" and "Heating!O21", which are one workbook's
  // dependency graph, not this card's contract. On any other file the tool ran,
  // the table rendered, the coordinates were clickable — and the spec failed on
  // a percentage. The contract is the shape and the traceability.
  await expect(table.locator("pre")).toHaveCount(0);

  // Every contributor carries a share, printed as a percentage.
  await expect(table.getByText(/\d+(\.\d+)?%/).first()).toBeVisible();

  // And a coordinate that opens the cell it came from — a number in this
  // product is never allowed to be un-traceable.
  const coordButton = table.getByRole("button", { name: /^[A-Za-z][\w ]*![A-Z]+\d+$/ }).first();
  await expect(coordButton).toBeVisible();
  const contributor = (await coordButton.textContent())!.trim();
  await coordButton.click();
  await expect(
    page.getByRole("complementary", {
      name: new RegExp(`Cell inspector: ${contributor.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}`),
    }),
  ).toBeVisible({ timeout: 15_000 });
});

// ── Test 6b: the persisted trajectory matches the turn that ran ────────────────
//
// ┌──────────────────────────────────────────────────────────────────────────┐
// │ MANUAL GATE. This spec cannot run in CI and is not expected to.          │
// │                                                                          │
// │ It needs both servers up AND a compiled workbook (`.gitignore` excludes   │
// │ `*.xlsx`, so the runner has none), and it drives a full agent turn        │
// │ against the real DeepSeek loop, which costs 2–6 minutes and real tokens.  │
// │ It also WRITES INTO THE LIVE DATABASE — CLAUDE.md records the measurement │
// │ for this suite: one pass left 6 conversations and 1 upload behind. Run it │
// │ by hand, on the dev box, when the trajectory path changes:                │
// │                                                                          │
// │   cd web && npx playwright test -g "persisted trajectory"                │
// │                                                                          │
// │ Preconditions beyond the suite's own: `PLATFORM_TURN_EVENTS` must be on (it    │
// │ defaults to true, settings.py:700). With it off the route answers 200     │
// │ with `enabled: false` and the panel says so, which is correct behaviour   │
// │ and an untestable turn — this spec fails loudly rather than passing on an │
// │ empty panel.                                                              │
// └──────────────────────────────────────────────────────────────────────────┘
//
// WHAT IT DOES NOT ASSERT, AND WHY THAT MATTERS.
// The superseded DSH-CORDIS integration plan asked for a spec proving "the recalc
// card renders from the persisted trace". **That is unwritable, and a spec that
// appeared to assert it would be theatre.** `turn_events` persists `type`,
// `name`, `ok`, `code`, `card` (free text), `meta` and `refs` — never the tool's
// payload `data`. No card can be rendered from a row, TrajectoryPanel does not
// pretend one can, and the last two assertions below pin that limit instead of
// papering over it: the panel contains no table and no `<pre>`, because there is
// nothing in a row to put in one.
//
// WHAT IT DOES ASSERT: that the trace read back off disk after a reload
// describes the SAME turn the browser just watched. Those are two independent
// paths to the same facts — the live cards were built from the NDJSON stream
// (`ToolResultEvent.ms`, computed in brain.py as
// `(finished_at - call_started) * 1000.0`), and the panel is built from
// `turn_events` rows written by a different call site in the same loop
// (`tlog.emit("tool/result", t_start=call_started, t_end=finished_at)`) and
// re-derived client-side as `(t_end - t_start) * 1000`. Same two timestamps,
// two writers, two readers, one shared formatter (`formatOwnDuration`). If the
// rows are bound to the wrong turn, ordered by anything but `seq`, dropped,
// duplicated, or scaled by 1000, these lists stop matching.

test("the persisted trajectory matches the turn that ran — rounds, tool names, own durations", async ({
  page,
  request,
}) => {
  // Same reason as the reload spec: this needs its own stream to open promptly
  // rather than queueing behind whatever an earlier spec abandoned.
  await backendQuiet(request);
  test.setTimeout(660_000);

  // `title` substring, not the whole string: `trajectory.durationLabel` carries
  // an apostrophe and an em dash, and both surfaces render it verbatim. The
  // substring is unique — ToolActivity's other two titles begin "This call ran"
  // and "The turn ended".
  const DURATION = '[title*="own wall-clock duration"]';

  await page.goto(FILE_URL());
  await expect(page.getByRole("button", { name: "Conversation", exact: true })).toBeEnabled({
    timeout: 30_000,
  });
  await page.getByRole("button", { name: "Conversation", exact: true }).click();

  const log = page.getByRole("log", { name: "Conversation" });
  // The same question as test 6, and for the same reason: `kpi_breakdown`'s own
  // tool_schemas.py description names this phrasing, so the turn reliably calls
  // a tool whose name the live narration prints verbatim (it is not one of the
  // 16 special cases in narrate.ts, so it takes the `default` branch,
  // `${name} · {args}`). That is what makes the tool-NAME half of this spec
  // checkable from the DOM on both sides.
  const question = "What are the main contributors to the specific heating demand?";
  await page.getByRole("textbox", { name: "Message input" }).fill(question);
  await page.getByRole("button", { name: "Send message" }).click();

  await expect(log.getByText(question)).toBeVisible({ timeout: 10_000 });
  // Narration, not identifier — see the note in the previous test.
  await expect(log.getByRole("button", { name: /Break down/ })).toBeVisible({
    timeout: 300_000,
  });

  // Wait for the turn to END and be persisted. "Answer sources" is built from
  // `done.lanes` and nothing else, so its appearance means the stream finished
  // and main.py's `finally` has written the row — the same signal, for the same
  // reason, as the reload spec above. 630 s = the backend's 600 s deadline plus
  // the 30 s recovery pass.
  await expect(log.locator('[aria-label="Answer sources"]')).toBeVisible({
    timeout: 630_000,
  });

  // ── the turn that ran, read off the live DOM ────────────────────────────────
  //
  // THE WORKING IS BEHIND A DISCLOSURE ONCE THE TURN IS DONE. P1 inverted the
  // turn: while it streams, the reasoning and the tool cards lead, because they
  // are all there is to look at; the moment `done` lands the answer moves to the
  // top and the working folds behind one line naming how many calls there were.
  //
  // So this spec has to open it. It is not a workaround for a hidden fact — the
  // provenance is one click away and never further, which is the whole claim —
  // but a count taken without the click is a count of zero, and that is what
  // this assertion measured before the click existed.
  await log.getByRole("button", { name: /How this was worked out/ }).click();

  // The trajectory panel is still closed, so every duration on screen belongs to
  // a ToolActivity card fed by the stream.
  const liveOutcomes = log.locator(
    '[aria-label="Tool succeeded"], [aria-label="Tool failed"]',
  );
  const liveToolCount = await liveOutcomes.count();
  expect(liveToolCount).toBeGreaterThan(0);

  const liveDurations = (await log.locator(DURATION).allTextContents()).map((s) =>
    s.trim(),
  );
  // Stated as an assertion rather than assumed, so the comparison below fails
  // for the right reason: every call this turn made resolved and carried a
  // measured `ms`. A turn cut mid-call legitimately breaks that (the stopped /
  // honest-cut path), and this spec is about a turn that completed.
  expect(liveDurations.length).toBe(liveToolCount);

  // ── the same turn, read back off disk ───────────────────────────────────────
  await page.reload();
  await expect(
    page.getByRole("log", { name: "Conversation" }).getByText(question),
  ).toBeVisible({ timeout: 60_000 });
  await expect(page).toHaveURL(/conversation=/);

  // The toggle only renders when `traceable(turn, conversationId)` — i.e. the
  // replayed turn carried a `header.turn_id` back out of `messages.header_json`.
  // Its presence is already the first half of the round trip.
  await page
    .getByRole("button", { name: "Show or hide the turn trajectory" })
    .click();
  const panel = page.locator('section[aria-label="Trajectory"]');
  await expect(panel).toBeVisible({ timeout: 15_000 });
  // Not "not visible": these four are the panel's own honest non-row states, and
  // each would otherwise make every assertion below fail on `rows.length` with a
  // message that names none of the four reasons it could be zero. The first
  // doubles as the wait for the fetch.
  await expect(panel.getByText("Loading the trace…")).toHaveCount(0, { timeout: 30_000 });
  await expect(panel.getByText("Could not load the trace for this turn.")).toHaveCount(0);
  await expect(panel.getByText("No trace was recorded for this turn.")).toHaveCount(0);
  await expect(
    panel.getByText("Turn logging is switched off", { exact: false }),
  ).toHaveCount(0);

  // One read of the whole panel, because every assertion below is about the
  // relationship between rows and a per-row locator chain would re-query the DOM
  // for each of them. `ul > li` is a trace ROW; the group headers are
  // `li > button` — P5 made each round a disclosure so a long trace can be
  // folded, and a header that was a `<div>` is a control now.
  const rows = await panel.locator("ul > li").evaluateAll(
    (els, sel: string) =>
      els.map((el) => ({
        codes: Array.from(el.querySelectorAll("code")).map((c) =>
          (c.textContent ?? "").trim(),
        ),
        duration: (el.querySelector(sel)?.textContent ?? "").trim(),
      })),
    DURATION,
  );
  expect(rows.length).toBeGreaterThan(0);

  // A row whose first `<code>` carries a slash is a wire type (`turn/start`,
  // `round/start`, `compaction/prune`) — TrajectoryPanel prints the type only
  // when the row is NOT a resolved tool call. Everything else is a tool.
  const toolRows = rows.filter((r) => r.codes.length > 0 && !r.codes[0].includes("/"));

  // No `tool/call` survived unmerged: an unresolved call is a turn cut in the
  // middle of one, which is a real thing this panel exists to show and is not
  // the turn under test. Checked explicitly so the duration comparison below
  // cannot fail for this reason without saying so.
  expect(rows.filter((r) => r.codes.includes("tool/call"))).toEqual([]);

  // ── tool names ─────────────────────────────────────────────────────────────
  const panelToolNames = toolRows.map((r) => r.codes[0]);
  expect(panelToolNames.length).toBe(liveToolCount);
  // Every one is a tool name, not a wire type that slipped through the filter.
  expect(panelToolNames.filter((n) => !/^[a-z][a-z0-9_]*$/.test(n))).toEqual([]);
  // And the one the live stream printed by name is in there.
  expect(panelToolNames).toContain("kpi_breakdown");

  // ── round groups ───────────────────────────────────────────────────────────
  const headers = await panel
    .locator("li > button")
    .filter({ hasText: /^Round \d+/ })
    .allTextContents();
  expect(headers.length).toBeGreaterThan(0);
  // 0-based and rendered raw. TrajectoryPanel is explicit that a friendlier
  // 1-based label would make this panel disagree with `brain.py`'s `round_i`,
  // `turn_events.round` and `/ops/turns` — which are the things it exists to be
  // checked against.
  expect(headers[0]).toMatch(/^Round 0 · /);
  // `trajectory.roundOneCall` is "1 call" and `roundManyCalls` "{n} calls", so
  // one regex reads both. A header this cannot parse is a header this spec is
  // not reading correctly, and it fails here rather than summing to zero.
  // No longer anchored at the end: P5 appends the round's own EXTENT after the
  // count when the log supports one ("Round 0 · 1 call1.1 s"). That figure is
  // optional by design — a round whose rows carry no `t_end` has nothing to
  // measure and prints nothing — so the count is matched where it is rather
  // than where it used to be last.
  const unparsed = headers.filter((h) => !/· \d+ calls?/.test(h));
  expect(unparsed).toEqual([]);
  const declaredCalls = headers.map((h) => Number(h.match(/· (\d+) calls?/)![1]));
  // The header's own count and the rows under it are the same fact twice.
  expect(declaredCalls.reduce((a, b) => a + b, 0)).toBe(toolRows.length);

  // ── own durations: the load-bearing assertion ──────────────────────────────
  // Same order (the panel never re-sorts — `seq` is the only correct order,
  // because tool futures complete out of order), same values, same formatter.
  expect(toolRows.map((r) => r.duration)).toEqual(liveDurations);

  // ── the limit, asserted rather than glossed over ────────────────────────────
  // `turn_events` stores no payload, so nothing here can render a card. If a
  // future edit tries, this fails — which is the correct outcome: it would be
  // rendering something the row does not contain.
  await expect(panel.getByRole("table")).toHaveCount(0);
  await expect(panel.locator("pre")).toHaveCount(0);
});

// ── LAST ON PURPOSE ───────────────────────────────────────────────────────────
//
// This spec abandons the CLIENT and leaves the turn running server-side — that
// is the honest-cut contract working, not a leak — so the backend stays busy for
// up to its 600 s deadline afterwards. On a platform that is one process by
// construction, any spec that followed it inherited that load and timed out
// waiting for its own stream to open (measured 2026-08-24: the reload spec
// passes in 33 s alone and failed at 300 s when it ran after this one). Moving
// it to the end is the fix; a longer timeout was not.
test("pressing Stop mid-stream leaves a muted cut-short note in the answer card", async ({ page }) => {
  await page.goto(FILE_URL());
  await expect(page.getByRole("button", { name: "Conversation", exact: true })).toBeEnabled({
    timeout: 30_000,
  });
  await page.getByRole("button", { name: "Conversation", exact: true }).click();

  const log = page.getByRole("log", { name: "Conversation" });
  const textarea = page.getByRole("textbox", { name: "Message input" });
  await textarea.fill("What is the airtightness of this building?");
  await page.getByRole("button", { name: "Send message" }).click();

  await expect(page.getByRole("button", { name: "Stop streaming" })).toBeVisible({
    timeout: 300_000,   // see the note at the top: inherits the previous turn's load
  });
  await page.getByRole("button", { name: "Stop streaming" }).click();

  await expect(log.getByText("Stopped — answer was cut short.")).toBeVisible({
    timeout: 15_000,
  });
  // A stop is not an error — no alert, no Retry.
  await expect(log.getByRole("alert")).toHaveCount(0);
});

// ── Test 5d: reload restore — the conversation survives in the URL ─────────────
//
// Sends a turn, waits for the conversation id to land in the URL (the backend
// returns it in the X-Conversation-Id header as soon as the stream opens),
// reloads, and asserts the prior turn re-renders from GET /conversations/{cid}.
//
// Extended for test 7 (conversation 787d964f7cff, unit C4): the assistant
// message's ledger/usage are only persisted in main.py's `finally` block once
// the *whole* stream ends — reloading right after the cid appears (as this
// test used to) reloads before that write happens, so there is nothing yet
// for GET /conversations/{cid} to replay beyond the user's question. The test
// now waits for the live turn's own Evidence toggle first — that only renders
// once the "done" event lands (AssistantBubble, Conversation.tsx) — so the
// persisted row is guaranteed to carry a real ledger before the reload, and
// the replayed turn can be held to showing it back: an Evidence toggle with a
// non-zero count and at least one lane badge, exactly as EvidenceTable.tsx and
// LaneSummary render them live.
