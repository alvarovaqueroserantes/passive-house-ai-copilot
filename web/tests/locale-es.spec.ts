/**
 * The Spanish path — the one 100% of default readers take, and the one nothing
 * in this repository ever ran.
 *
 * `DEFAULT_LOCALE` in `web/src/lib/i18n.tsx` is `"es"`, and `detectLocale()`
 * only leaves it for a browser whose language does not start with "es". But
 * `playwright.config.ts` drives `devices["Desktop Chrome"]`, whose locale is
 * `en-US` — so every assertion in `smoke.spec.ts` is on the English strings.
 * Green there said nothing about Spanish.
 *
 * This spec is deliberately short and needs NO workbook: it runs against the
 * knowledge-only landing state, so it costs seconds rather than the minutes a
 * compile costs, and it can run any time the frontend is up. What it proves is
 * the thing that was unproven — that the default locale renders real strings
 * (not raw keys), and that the controls a reader needs are reachable BY THEIR
 * SPANISH NAMES.
 *
 * Its sharpest assertion is the negative one. Before F0, `page.tsx` read `t`
 * outside the provider it mounted, and the three navigation buttons rendered as
 * the literal strings "nav.briefing", "nav.conversation" and "nav.graph" — in
 * both locales, on screen, for weeks. A test that only checks a Spanish word is
 * present would not have caught it; a test that checks NO key-shaped string
 * reaches the DOM would have.
 */
import { test, expect } from "@playwright/test";

test.describe("the Spanish default", () => {
  test.beforeEach(async ({ page }) => {
    // The locale is detected from the browser, then persisted. Clear the
    // persisted value so the projection's own `locale: "es-ES"` decides.
    await page.addInitScript(() => {
      try {
        window.localStorage.removeItem("platform-locale");
      } catch {
        /* private mode — detection still applies */
      }
    });
    await page.goto("/");
  });

  test("renders translated strings, and never a raw dictionary key", async ({ page }) => {
    // The surface switcher, by its Spanish accessible names.
    await expect(page.getByRole("button", { name: "Conversación", exact: true })).toBeVisible();
    await expect(page.getByRole("button", { name: "Informe", exact: true })).toBeVisible();
    await expect(page.getByRole("button", { name: "Vista de grafo" })).toBeVisible();

    // No `section.key`-shaped string anywhere in the rendered text. This is the
    // guard for the whole class of "the provider was mounted below its
    // consumer" bug, not just for the three buttons above.
    const body = (await page.locator("body").innerText()).replace(/\s+/g, " ");
    expect(body).not.toMatch(/\b(nav|conv|sidebar|upload|briefing|graph|plan|tool|inspector|cmd|shell|common|table|welcome|footer|theme)\.[a-zA-Z]/);
  });

  test("the two file-gated surfaces are disabled with no workbook, and Conversation is not", async ({ page }) => {
    await expect(page.getByRole("button", { name: "Informe", exact: true })).toBeDisabled();
    await expect(page.getByRole("button", { name: "Vista de grafo" })).toBeDisabled();
    await expect(page.getByRole("button", { name: "Conversación", exact: true })).toBeEnabled();
  });

  // The two interaction tests below RETRY the interaction, not just the
  // assertion, and that is deliberate.
  //
  // Playwright resolves `goto` on `load`, which is before React has attached.
  // Until it has: a value typed into the controlled textarea is discarded when
  // hydration replaces the DOM value with React's own empty state, and the ⌘K
  // listener — registered in an effect — does not exist to hear the key. Both
  // failed exactly that way on the first run of this file.
  //
  // There is no honest DOM marker to wait on. `<html lang="es">` looks like
  // one but is emitted by the server, so waiting for it is a no-op — that was
  // the first fix attempted here and it changed nothing. `expect.poll` retries
  // the ACT as well as the assert, which is the only thing that actually
  // closes the window.
  test("the composer is operable, and named in Spanish", async ({ page }) => {
    const input = page.getByRole("textbox", { name: "Entrada de mensaje" });
    await expect(input).toBeVisible();
    const send = page.getByRole("button", { name: "Enviar mensaje" });

    await expect
      .poll(async () => {
        await input.fill("¿Qué es EnerPHit?");
        return await send.isEnabled();
      }, { timeout: 15_000 })
      .toBe(true);

    // Not sent: this spec must not spend an LLM turn or write to the live
    // database. Reachability is what is under test.
    await expect(input).toHaveValue("¿Qué es EnerPHit?");
  });

  test("the upload drop target reads in Spanish", async ({ page }) => {
    await expect(page.getByText("Suelta aquí tu workbook PHPP")).toBeVisible();
    // The input the English suite drives with setInputFiles is still there.
    await expect(page.locator('input[type="file"]')).toHaveCount(1);
  });

  test("the command palette opens on Ctrl+K and lists the surfaces in Spanish", async ({ page }) => {
    const palette = page.getByRole("dialog", { name: "Buscar y comandos" });
    await expect
      .poll(async () => {
        await page.keyboard.press("Control+k");
        return await palette.count();
      }, { timeout: 15_000 })
      .toBeGreaterThan(0);
    await expect(palette).toBeVisible();
    // By ROLE and exact name. `getByText("Conversación")` matches by substring,
    // so it also caught "Nueva conversación" — two nodes, strict-mode violation.
    // cmdk rows are `role="option"`, which is what they are.
    await expect(palette.getByRole("option", { name: "Conversación", exact: true })).toBeVisible();
    await expect(palette.getByRole("option", { name: "Nueva conversación" })).toBeVisible();
    // The list itself is named in Spanish — cmdk's default is English.
    await expect(palette.getByRole("listbox", { name: "Resultados" })).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(palette).toBeHidden();
  });

  test("<html lang> follows the detected locale, so assistive tech reads it correctly", async ({ page }) => {
    await expect(page.locator("html")).toHaveAttribute("lang", "es");
  });
});
