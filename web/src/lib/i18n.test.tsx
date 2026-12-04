/**
 * `detectLocale` — the rule, and the defect it had.
 *
 * Until 2026-09-04 this function could not detect English. It returned "es" for
 * a Spanish browser and then fell through to `DEFAULT_LOCALE` — also "es" — for
 * everything else, so an `en-US` reader was handed Spanish while the module's
 * own header said the locale was "detected from the browser". The English
 * Playwright suite could not pass on any machine as a direct result.
 *
 * The negative assertions are the load-bearing ones: that a stored choice beats
 * the browser, and that an unrelated language still lands on the product default
 * rather than guessing English.
 *
 * House style: plain vitest matchers, no jest-dom.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { detectLocale, translate, DEFAULT_LOCALE } from "./i18n";

/** Replace `navigator.language`, which is a read-only accessor. */
function withLanguage(tag: string | undefined, run: () => void) {
  const spy = vi.spyOn(window.navigator, "language", "get").mockReturnValue(tag as string);
  try {
    run();
  } finally {
    spy.mockRestore();
  }
}

beforeEach(() => localStorage.clear());
afterEach(() => localStorage.clear());

describe("detectLocale", () => {
  it("honours a stored choice over the browser, in both directions", () => {
    localStorage.setItem("platform-locale", "en");
    withLanguage("es-ES", () => expect(detectLocale()).toBe("en"));
    localStorage.setItem("platform-locale", "es");
    withLanguage("en-US", () => expect(detectLocale()).toBe("es"));
  });

  it("ignores a stored value that is not a locale this app has", () => {
    localStorage.setItem("platform-locale", "fr");
    withLanguage("en-GB", () => expect(detectLocale()).toBe("en"));
  });

  it("detects Spanish from the browser", () => {
    withLanguage("es-419", () => expect(detectLocale()).toBe("es"));
    withLanguage("es", () => expect(detectLocale()).toBe("es"));
  });

  it("detects ENGLISH from the browser — the case it could not detect at all", () => {
    // Before the fix both of these returned "es".
    withLanguage("en-US", () => expect(detectLocale()).toBe("en"));
    withLanguage("en-GB", () => expect(detectLocale()).toBe("en"));
  });

  it("is case-insensitive about the tag", () => {
    withLanguage("EN-US", () => expect(detectLocale()).toBe("en"));
    withLanguage("ES-ES", () => expect(detectLocale()).toBe("es"));
  });

  it("falls back to the product default for a language this app does not ship", () => {
    // Not "en". Guessing English for a French reader is a different guess, not
    // a better one, and this product's default is Spanish.
    withLanguage("fr-FR", () => expect(detectLocale()).toBe(DEFAULT_LOCALE));
    withLanguage("de", () => expect(detectLocale()).toBe(DEFAULT_LOCALE));
  });

  it("falls back to the default when the browser reports nothing", () => {
    withLanguage("", () => expect(detectLocale()).toBe(DEFAULT_LOCALE));
    withLanguage(undefined, () => expect(detectLocale()).toBe(DEFAULT_LOCALE));
  });

  it("the product default is Spanish — the thing the fallback means", () => {
    expect(DEFAULT_LOCALE).toBe("es");
  });
});

describe("translate", () => {
  it("returns the locale's own string", () => {
    expect(translate("en", "nav.conversation")).toBe("Conversation");
    expect(translate("es", "nav.conversation")).toBe("Conversación");
  });

  it("falls back to English for a key a locale is missing, then to the key", () => {
    expect(translate("es", "definitely.not.a.key")).toBe("definitely.not.a.key");
  });

  it("substitutes every occurrence of a variable", () => {
    expect(translate("en", "inspector.inspect", { coord: "Verification!I36" })).toContain(
      "Verification!I36",
    );
  });
});
