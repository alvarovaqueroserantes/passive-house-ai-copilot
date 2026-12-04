/**
 * The parity gate `DICTIONARIES` was exported for.
 *
 * That export's own docstring says "the gate itself is another unit's to write;
 * this only unblocks it" — and nobody wrote it. Measured: the contract "every
 * new string goes through `useI18n` (en/es)" has been enforced by remembering
 * for the whole life of the file, which CLAUDE.md's own lesson says is not
 * enforced at all. Three separate waves added keys to this file since; each got
 * parity right by hand, and none could have been told if it had not.
 *
 * WHY THE GATE IS SET-BASED AND NOT VALUE-BASED, restated here because the
 * cheap version of this test is the wrong one and the next person will reach
 * for it: `translate("es", k) === translate("en", k)` does not mean "missing
 * from es". Ten keys hold the same string in both dictionaries ON PURPOSE
 * (`time.min`, `graph.dag`, `tool.kpi`, …), so a value-equality gate reports
 * ten defects on day one — and a gate that cries wolf ten times gets an
 * `expect.soft` within a week. The key SETS are the fact; the values are not.
 *
 * House style: plain vitest matchers, no jest-dom.
 */
import { describe, expect, it } from "vitest";
import { DICTIONARIES, LOCALES, DEFAULT_LOCALE } from "./i18n";

const en = Object.keys(DICTIONARIES.en);
const es = Object.keys(DICTIONARIES.es);

describe("the two dictionaries are one dictionary in two languages", () => {
  it("has no key in English that Spanish lacks", () => {
    // Named this way round so the failure message IS the fix: whatever it
    // prints is what has to be added to `es`.
    const missingFromSpanish = en.filter((k) => !(k in DICTIONARIES.es));
    expect(missingFromSpanish).toEqual([]);
  });

  it("has no key in Spanish that English lacks", () => {
    const missingFromEnglish = es.filter((k) => !(k in DICTIONARIES.en));
    expect(missingFromEnglish).toEqual([]);
  });

  it("counts the same on both sides", () => {
    // Belt to the two braces above: a key present twice in one literal is a
    // silent overwrite that leaves the SETS equal and the counts unequal.
    expect(en.length).toBe(es.length);
  });

  it("holds no blank string in either language", () => {
    // A blank renders as nothing while satisfying every set comparison above —
    // the one shape a parity gate can miss. `translate`'s fallback chain
    // (locale → en → the key) never fires for a present-but-empty value, so a
    // blank ships as a blank label rather than as the key.
    const blanks: string[] = [];
    for (const locale of LOCALES) {
      for (const [k, v] of Object.entries(DICTIONARIES[locale])) {
        if (v.trim() === "") blanks.push(`${locale}:${k}`);
      }
    }
    expect(blanks).toEqual([]);
  });

  it("interpolates the same placeholders in both languages", () => {
    // `{n}` in one language and `{count}` in the other is parity by key and a
    // literal "{count}" on screen for half the users. Caught here rather than
    // by a reader.
    const holders = (s: string) => [...s.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort();
    const mismatched = en
      .filter((k) => k in DICTIONARIES.es)
      .map((k) => ({
        key: k,
        en: holders(DICTIONARIES.en[k]),
        es: holders(DICTIONARIES.es[k]),
      }))
      .filter((r) => r.en.join(",") !== r.es.join(","))
      .map((r) => `${r.key}: en{${r.en}} es{${r.es}}`);
    expect(mismatched).toEqual([]);
  });

  it("covers exactly the locales the app offers", () => {
    // If a third locale is ever added, this test must be told rather than
    // silently checking two of three.
    expect(Object.keys(DICTIONARIES).sort()).toEqual([...LOCALES].sort());
    expect(LOCALES).toContain(DEFAULT_LOCALE);
  });
});
