/**
 * Accessibility, measured rather than asserted (F5.10).
 *
 * The unit tests in `src/` already hold the things a component OWNS — the rail
 * returning focus to the slot it came from, the chips' accessible names, the
 * `role="list"` Safari drops from a `list-style: none` `ul`. What none of them
 * can see is the ASSEMBLED page: contrast between a token and the surface it
 * lands on, a heading level skipped between two components, a landmark that
 * exists twice because two panels each declared one.
 *
 * That needs a real browser over a real page, which is what this suite is.
 *
 * WHAT IS CHECKED AND WHAT IS NOT. axe-core reports three kinds of thing:
 * violations, incomplete checks it could not decide, and passes. Only
 * VIOLATIONS fail here. An "incomplete" is axe saying it could not compute a
 * contrast ratio behind a gradient or a transform — treating that as a failure
 * would make the suite red for the browser's rendering rather than for the page.
 *
 * Scoped to `wcag2a`, `wcag2aa`, `wcag21a` and `wcag21aa`: the levels this
 * product commits to. `best-practice` rules are deliberately excluded — they
 * are advice, several of them contested, and a gate that mixes advice with
 * conformance teaches its readers to skim the failures.
 *
 * Preconditions are the smoke suite's: both servers already running, and a
 * compiled workbook the fixture resolver can find.
 */
import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { API_BASE, fixture, resolveFixture } from "./fixtures";

test.beforeAll(async ({ request }) => {
  const res = await request.get(`${API_BASE}/status`).catch(() => null);
  if (!res || !res.ok()) {
    throw new Error(
      `Backend is not reachable at ${API_BASE}. ` +
      "Start it with: cd ai-svc && .venv/Scripts/python -m uvicorn app.main:app --port 8011 --reload-dir app",
    );
  }
  await resolveFixture(request);
});

/** The four WCAG tag sets this product commits to. */
const WCAG = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"];

/**
 * Scan the current page and fail with the RULE and the ELEMENT, not a count.
 *
 * "3 accessibility violations" is a number somebody has to reproduce before they
 * can act on it. The message below names the rule, its help URL and the first
 * failing selector, which is what a person needs to open the file and fix it.
 */
async function scan(page: Page, label: string) {
  const results = await new AxeBuilder({ page }).withTags(WCAG).analyze();
  const detail = results.violations.map((v) => {
    const where = v.nodes.slice(0, 3).map((n) => n.target.join(" ")).join("\n      ");
    return `  [${v.impact}] ${v.id}: ${v.help}\n      ${where}\n      ${v.helpUrl}`;
  }).join("\n");
  expect(results.violations, `${label} has WCAG violations:\n${detail}`).toEqual([]);
}

test("the empty state is accessible", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await scan(page, "empty state");
});

test("the briefing is accessible", async ({ page }) => {
  // The densest surface in the product: a KPI table with verdicts, the integrity
  // chips, the suggested questions and the workbook status rail.
  //
  // Conversation is the home surface, so the Briefing is one click away — the
  // same navigation `smoke.spec.ts` makes, for the same reason.
  await page.goto(fixture().url);
  await page.getByRole("button", { name: "Briefing", exact: true }).click();
  await expect(page.getByRole("table", { name: "PHPP KPIs" })).toBeVisible({
    timeout: 120_000,
  });
  await scan(page, "briefing");
});

test("the conversation surface is accessible", async ({ page }) => {
  await page.goto(fixture().url);
  await page.getByRole("button", { name: /conversation/i }).first().click();
  await expect(page.getByRole("textbox")).toBeVisible();
  await scan(page, "conversation");
});

test("the cell inspector is accessible once it is open", async ({ page }) => {
  // A panel, in the rail, over the briefing — the case a component test cannot
  // reach, because the violation would be between the two.
  await page.goto(fixture().url);
  await page.getByRole("button", { name: "Briefing", exact: true }).click();
  await expect(page.getByRole("table", { name: "PHPP KPIs" })).toBeVisible({
    timeout: 120_000,
  });
  // A coordinate button — its accessible name is the coordinate itself, which is
  // the one thing on this page guaranteed to contain a `!`.
  const coord = page.getByRole("button", { name: /!/ }).first();
  await expect(coord).toBeVisible({ timeout: 120_000 });
  await coord.click();
  // NAMED, because the shell already has a `complementary` landmark (the
  // sidebar) and a bare role query is a strict-mode violation with two.
  await expect(page.getByRole("complementary", { name: /Cell inspector/ }))
    .toBeVisible();
  await scan(page, "cell inspector");
});

test("the scan can actually fail", async ({ page }) => {
  // ANTI-VACUITY, and this suite needs it more than most: a misconfigured
  // `AxeBuilder` — a tag set that matches no rule, a selector that resolves to
  // nothing — reports zero violations and looks exactly like a clean page. This
  // injects one known violation and requires the same scan to find it.
  await page.goto("/");
  await page.evaluate(() => {
    const img = document.createElement("img");
    img.src =
      "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7";
    img.id = "axe-canary";
    document.body.appendChild(img);
  });

  const results = await new AxeBuilder({ page }).withTags(WCAG).analyze();
  expect(results.violations.map((v) => v.id)).toContain("image-alt");

  await page.evaluate(() => document.getElementById("axe-canary")?.remove());
});
