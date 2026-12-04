import { defineConfig, devices } from "@playwright/test";

/**
 * Playwright smoke suite for the Passive House Copilot frontend.
 *
 * Tests run against:
 *  - Frontend: http://localhost:3001 (must be running: npm run dev)
 *  - Backend:  http://127.0.0.1:8011 (must be running separately)
 *
 * The suite asserts on REAL backend values. Known compiled workbook:
 *   file_id = e66651f1eb4f4d22b0672d54948df83a
 *   name    = 034_PHPP_EN_V10.6_easyPH_New2.2_FloraWindows.xlsx
 */
export default defineConfig({
  testDir: "./tests",
  // Graph compile + briefing round-trip can take 50 s; conversation streaming is capped
  // per-test via test.setTimeout() where needed.
  // 660s: the backend's own turn deadline is 600s (PLATFORM_COPILOT_DEADLINE_S) plus
  // BRAIN_RECOVERY_TIMEOUT_S=30, so a worst-case honest turn is 630s. A 90s test
  // timeout would fail a run that is working correctly.
  timeout: 660_000,
  // Zero retries: a smoke suite that auto-retries masks regressions.
  retries: 0,
  // One browser instance; backend is shared, order matters for cell-inspector test.
  workers: 1,
  reporter: [["line"], ["html", { open: "never" }]],
  use: {
    baseURL: "http://localhost:3001",
    trace: "on-first-retry",
    screenshot: "only-on-failure",
    actionTimeout: 60_000,
    navigationTimeout: 60_000,
  },
  projects: [
    {
      name: "chromium",
      // Every assertion in smoke.spec.ts is on an ENGLISH string, and nothing
      // was making the app render in English. Two separate reasons, both
      // measured here rather than assumed:
      //
      //   1. `devices["Desktop Chrome"]` sets no `locale` at all — printed the
      //      device descriptor to check — so the browser inherited the
      //      operating system's. On a Spanish machine that alone is enough.
      //
      //   2. `detectLocale()` could not detect ENGLISH: it returned "es" for a
      //      Spanish browser and fell through to DEFAULT_LOCALE — also "es" —
      //      for everything else. So pinning `locale: "en-US"` was necessary and
      //      still not sufficient: 12 failed, 0 passed, with the locale pinned.
      //      That was a product defect (an English reader was handed Spanish)
      //      and it is fixed in `web/src/lib/i18n.tsx`, with `i18n.test.tsx`
      //      holding the rule.
      //
      // The stored `platform-locale` below is now redundant with the fix and is kept
      // on purpose: it states the suite's language requirement in the suite
      // rather than depending on a detection rule living in another file, and it
      // is the same mechanism the unit tests use in their own `beforeEach`.
      use: {
        ...devices["Desktop Chrome"],
        locale: "en-US",
        storageState: {
          cookies: [],
          origins: [
            {
              origin: "http://localhost:3001",
              localStorage: [{ name: "platform-locale", value: "en" }],
            },
          ],
        },
      },
      testIgnore: /locale-es\.spec\.ts/,
    },
    {
      // The Spanish projection. `DEFAULT_LOCALE` is "es", so this is the path
      // 100% of default readers take — and until F6 nothing in the repository
      // ever ran it. Deliberately NOT a second copy of the whole suite: it is a
      // short spec that proves the Spanish path renders and is operable, at a
      // fraction of the wall time.
      name: "chromium-es",
      use: { ...devices["Desktop Chrome"], locale: "es-ES" },
      testMatch: /locale-es\.spec\.ts/,
    },
  ],
  // Servers are already running — do NOT start them here.
  // webServer: { command: "npm run dev", port: 3001 },
});
