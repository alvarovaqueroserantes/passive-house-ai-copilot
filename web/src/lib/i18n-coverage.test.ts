/**
 * Nothing user-visible is a literal, and no key is translated in only one
 * direction (F5.4).
 *
 * WHY A SOURCE SCAN RATHER THAN A LINT RULE — the same argument
 * `format-discipline.test.ts` makes for numbers, one type along. The defect is
 * not a syntax error; it is a string that renders perfectly, in the one language
 * the reader told the product not to use. Every gate stayed green while:
 *
 *   * `aria-label="Loading"` on both spinners, and `aria-label="PHPP KPIs"` on
 *     the briefing's own KPI table — INSIDE a `TableScroll` whose region label
 *     already went through `t()`, so a Spanish screen reader heard a Spanish
 *     region wrapping an English table;
 *   * `aria-label="KPIs reached by this change"`, twice, on the what-if result;
 *   * fifteen of `narrateToolCall`'s arms — which the rail turned into PANEL
 *     TITLES and accessible names, so English is what a Spanish reader's screen
 *     reader announced when an artefact opened;
 *   * the four example questions and the eight suggested ones, which are the
 *     worst of them: a reader clicked one and ASKED THE MODEL a question in a
 *     language they had told the product not to use;
 *   * `newLabel = "Nueva conversación"` and `"Todavía no hay ninguna."`, hardcoded
 *     Spanish on a component every other label of which goes through `t`;
 *   * six error fallbacks and the compile-timeout sentence.
 *
 * WHAT IS DELIBERATELY NOT COVERED. `app/layout.tsx`'s `metadata` — the browser
 * tab title and the description crawlers read — is generated on the SERVER, and
 * the reader's locale lives in `localStorage`, which the server cannot see.
 * Localising it means moving the locale into a cookie, which is a different
 * unit's decision; it is one string pair and it is named here rather than left
 * to be rediscovered.
 *
 * House style: plain vitest matchers, no jest-dom.
 */
import { readFileSync, readdirSync, statSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";

import { describe, expect, it } from "vitest";
import { DICTIONARIES, LOCALES } from "./i18n";

const SRC = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const I18N = path.join(SRC, "lib", "i18n.tsx");

/** Every `.tsx` under `src/`, excluding tests and the dictionary itself. */
function components(): string[] {
  const out: string[] = [];
  const walk = (dir: string) => {
    for (const entry of readdirSync(dir)) {
      const full = path.join(dir, entry);
      if (statSync(full).isDirectory()) {
        walk(full);
        continue;
      }
      if (!entry.endsWith(".tsx")) continue;
      if (entry.endsWith(".test.tsx")) continue;
      if (full === I18N) continue;
      out.push(full);
    }
  };
  walk(SRC);
  return out;
}

/**
 * Strip `//` and block comments.
 *
 * Required in both directions, exactly as in `format-discipline.test.ts`: the
 * files that EXPLAIN these attributes in prose — this one, and the header
 * comments on the sites that were fixed — must not trip the guard that fixed
 * them. A guard that trips on its own explanation is one somebody deletes.
 */
function code(text: string): string {
  return text
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .replace(/^\s*\/\/.*$/gm, "");
}

/** Attributes whose value a person reads, or a screen reader speaks. */
const SPOKEN = [
  "aria-label",
  "aria-description",
  "aria-roledescription",
  "aria-placeholder",
  "title",
  "placeholder",
  "alt",
  // `label` is a PROP, not an attribute, and it is on this list because two of
  // the offenders were exactly that: `TableScroll label="…"` and cmdk's `label`,
  // both of which end up as an `aria-label` on the element.
  "label",
] as const;

const LITERAL = new RegExp(
  String.raw`\b(${SPOKEN.map((a) => a.replace("-", "\\-")).join("|")})=\s*(?:"([^"]+)"|\{\s*"([^"]+)"\s*\})`,
);

describe("what a screen reader speaks comes from the dictionary", () => {
  it("finds the files it is supposed to scan", () => {
    // Without this the assertion below passes on an empty list, which is how a
    // moved directory turns a guard green while the defect spreads.
    const files = components();
    expect(files.length).toBeGreaterThan(30);
    expect(files.some((f) => f.endsWith("Briefing.tsx"))).toBe(true);
    expect(files.some((f) => f.endsWith("ToolResultView.tsx"))).toBe(true);
  });

  it("no component hardcodes one", () => {
    const offenders: string[] = [];
    for (const file of components()) {
      const src = code(readFileSync(file, "utf8"));
      for (const line of src.split("\n")) {
        const m = LITERAL.exec(line);
        if (m) offenders.push(`${path.relative(SRC, file)}: ${m[1]}="${m[2] ?? m[3]}"`);
      }
    }
    expect(offenders, "use t('…') from @/lib/i18n").toEqual([]);
  });

  it("the comment stripper keeps code and drops prose", () => {
    // The guard above is only as good as this, so it is checked rather than
    // trusted — this file's own header names `aria-label="Loading"` four times.
    const text = [
      '// explains aria-label="Loading" in prose',
      '/* and title="Borrar" in a block */',
      '<div aria-label="Loading" />',
    ].join("\n");
    const stripped = code(text);
    expect(LITERAL.test(stripped)).toBe(true);
    expect(stripped).not.toContain("in prose");
    expect(stripped).not.toContain("in a block");
  });
});

// ── the dictionaries themselves ───────────────────────────────────────────────

/**
 * Keys whose two values are IDENTICAL on purpose, measured 2026-09-08.
 *
 * Units, symbols and brand names are not English — `Uf` is `Uf` in both — and a
 * guard that demanded a difference would force a translation of "KPI" into
 * something no PHPP user says. Everything else that matches is a key somebody
 * copied from `en` into `es` and did not translate, which is invisible: the
 * fallback chain serves the English string for a MISSING key silently, and an
 * untranslated one does not even reach the fallback.
 */
const DELIBERATELY_IDENTICAL = new Set([
  "time.min", "time.hour", "time.day", "time.date",
  "graph.dag", "graph.sankey",
  "tool.kpi", "tool.recalc.kpi",
  "trajectory.durationMs", "trajectory.durationS",
  "integrity.chipAria",
  "tool.options.col.uf", "tool.options.col.ug", "tool.options.col.g",
  "tool.options.col.electric_w_per_m3h",
]);

describe("the two dictionaries say the same things", () => {
  it("has no key present in one and missing from the other", () => {
    const [en, es] = [DICTIONARIES.en, DICTIONARIES.es];
    expect(Object.keys(en).filter((k) => !(k in es)), "missing from es").toEqual([]);
    expect(Object.keys(es).filter((k) => !(k in en)), "missing from en").toEqual([]);
  });

  it("has both locales, and enough keys that an empty one cannot pass", () => {
    expect(LOCALES.length).toBe(2);
    expect(Object.keys(DICTIONARIES.en).length).toBeGreaterThan(400);
  });

  it("translates every key that is not a unit or a brand name", () => {
    const { en, es } = DICTIONARIES;
    const identical = Object.keys(en).filter((k) => es[k] === en[k]);
    expect(identical.filter((k) => !DELIBERATELY_IDENTICAL.has(k)),
      "an es value copied from en is an untranslated string, and it is invisible").toEqual([]);
  });

  it("the allow-list is not carrying entries that no longer match", () => {
    // ANTI-VACUITY the other way. An allow-list that outgrows the facts is how a
    // guard quietly stops guarding: every entry must still BE identical, or it
    // is permission for something that is not happening.
    const { en, es } = DICTIONARIES;
    const stale = [...DELIBERATELY_IDENTICAL].filter((k) => en[k] !== es[k]);
    expect(stale, "remove these from DELIBERATELY_IDENTICAL").toEqual([]);
  });
});
