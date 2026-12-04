/**
 * Nothing formats a number by hand (F5.5).
 *
 * WHY A SOURCE SCAN AND NOT A LINT RULE. The defect is not a syntax error; it is
 * a call that works perfectly and asks the WRONG QUESTION. `toLocaleString(…)`
 * with no locale and `new Intl.NumberFormat()` both format beautifully — in the
 * BROWSER's language, which on this product is the one language it is not
 * allowed to use. Eight sites did that while `lib/format.ts` sat beside them,
 * and every gate stayed green because every one of them produced a valid string.
 *
 * WHAT EACH BANNED FORM DID HERE, measured 2026-09-08:
 *
 *   `toLocaleString(undefined, …)`  the Sankey totals: an English page on a
 *                                   Spanish machine printed `1.234` for 1,234
 *   `new Intl.NumberFormat()`       the read-result byte counts, same defect
 *   `toFixed(n)`                    a utilisation factor, a retrieval score, a
 *                                   share and a duration — `toFixed` ALWAYS
 *                                   emits `.`, so a Spanish page showed
 *                                   `0.847` next to `80,99`
 *   `toLocaleDateString()`          the conversation list's dates
 *
 * `lib/format.ts` is exempt: it is where these calls are SUPPOSED to live, and
 * it passes `bcp47(locale)` to every one of them.
 *
 * House style: plain vitest matchers, no jest-dom.
 */
import { readFileSync, readdirSync, statSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";

import { describe, expect, it } from "vitest";

const SRC = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

/** Every `.ts`/`.tsx` under `src/`, excluding tests and `format.ts` itself. */
function sources(): string[] {
  const out: string[] = [];
  const walk = (dir: string) => {
    for (const entry of readdirSync(dir)) {
      const full = path.join(dir, entry);
      if (statSync(full).isDirectory()) {
        walk(full);
        continue;
      }
      if (!/\.tsx?$/.test(entry)) continue;
      if (/\.test\.tsx?$/.test(entry)) continue;
      if (full === path.join(SRC, "lib", "format.ts")) continue;
      out.push(full);
    }
  };
  walk(SRC);
  return out;
}

/**
 * Strip `//` and block comments, and JSDoc.
 *
 * Needed in both directions. Three files EXPLAIN these forms in prose — this
 * one, `format.ts`, and `Briefing.tsx`'s header — and a guard that trips on its
 * own explanation is a guard somebody deletes rather than fixes.
 */
function code(text: string): string {
  return text
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .replace(/^\s*\/\/.*$/gm, "");
}

const BANNED: { pattern: RegExp; instead: string }[] = [
  {
    pattern: /toLocaleString\(\s*undefined/,
    instead: "formatCount / formatValue / formatCellValue from @/lib/format",
  },
  {
    pattern: /new\s+Intl\.NumberFormat\(\s*(\)|undefined)/,
    instead: "formatCount / formatCompact from @/lib/format",
  },
  { pattern: /\.toFixed\(/, instead: "formatFixed / formatPercent from @/lib/format" },
  { pattern: /toLocaleDateString\(\s*\)/, instead: "formatDate from @/lib/format" },
];

describe("number formatting goes through lib/format.ts", () => {
  it("finds the files it is supposed to scan", () => {
    // Without this the whole suite passes on an empty list, which is how a moved
    // directory turns four guards green at once.
    const files = sources();
    expect(files.length).toBeGreaterThan(40);
    expect(files.some((f) => f.endsWith("ToolResultView.tsx"))).toBe(true);
  });

  for (const { pattern, instead } of BANNED) {
    it(`no source calls ${pattern.source}`, () => {
      const offenders = sources()
        .filter((f) => pattern.test(code(readFileSync(f, "utf8"))))
        .map((f) => path.relative(SRC, f));
      expect(offenders, `use ${instead}`).toEqual([]);
    });
  }

  it("the comment stripper keeps code and drops prose", () => {
    // The guard above is only as good as this, so it is checked directly rather
    // than trusted.
    const text = [
      "// explains toFixed( in prose",
      "/* and toLocaleDateString() in a block */",
      "const x = value.toFixed(2);",
    ].join("\n");
    const stripped = code(text);
    expect(stripped).toContain("value.toFixed(2)");
    expect(stripped).not.toContain("in prose");
    expect(stripped).not.toContain("in a block");
  });

  it("format.ts is the one place these calls are allowed", () => {
    // ANTI-VACUITY. If `format.ts` stopped calling `toLocaleString` the exclusion
    // above would be protecting nothing, and every assertion here would pass
    // because the product had stopped formatting numbers at all.
    const source = readFileSync(path.join(SRC, "lib", "format.ts"), "utf8");
    expect(source).toContain("toLocaleString(bcp47(locale)");
    expect(source).toContain("toLocaleDateString(bcp47(locale))");
  });
});
