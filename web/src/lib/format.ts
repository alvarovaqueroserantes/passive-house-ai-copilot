/**
 * How this product prints a number — once, in the reader's language.
 *
 * THREE DEFECTS IN ONE PLACE, all measured.
 *
 * 1. EVERY `toLocaleString` PASSED `undefined`, which means the BROWSER's
 *    locale, not the app's. So the language switch changed the words and left
 *    the numbers: an English page on a Spanish machine printed `80,99` where
 *    the sentence around it said "80.99", and the reverse for a Spanish page on
 *    an English machine. Nothing in `web/src` passed a locale to any of them.
 *
 * 2. ONE ROW PRINTED THE SAME QUANTITY THREE WAYS. In the briefing, the value
 *    went through `toLocaleString`, the limit was interpolated raw, and the
 *    margin went through `toFixed` — three formats side by side in a table
 *    whose whole job is to let a reader compare them.
 *
 * 3. EVIDENCE TABLES PRINTED RAW FLOATS at up to 17 significant digits
 *    (`String(value)`), beside a KPI table showing the same number rounded. A
 *    reader seeing `80.98774080038167` and `80.99` has to decide which one the
 *    platform means.
 *
 * WHAT IS DELIBERATELY NOT HERE: rounding a number before it is compared to a
 * limit. These format for DISPLAY only. Every verdict, margin and comparison is
 * computed by the backend from the workbook's own cells, and a client that
 * rounded first and compared second would be inventing a pass.
 */
import type { Locale } from "./i18n";

/**
 * The BCP 47 tag for an app locale.
 *
 * Pinned to a region on purpose. A bare `"en"` resolves per-engine and the
 * Playwright suite compares strings — `web/tests/fixtures.ts` mirrors this with
 * `en-US`, and the `chromium` project pins `locale: "en-US"`, so the two must
 * agree or every value assertion becomes a coin toss.
 */
export function bcp47(locale: Locale): string {
  return locale === "es" ? "es-ES" : "en-US";
}

/**
 * A KPI-shaped number: generous below 10, tighter above.
 *
 * The rule is the briefing's own and is kept identical rather than improved —
 * `web/tests/fixtures.ts` mirrors it to build the string the smoke suite looks
 * for, and two copies that drift are worse than one that is imperfect.
 */
export function formatValue(n: number, locale: Locale): string {
  if (!Number.isFinite(n)) return "—";
  return n.toLocaleString(bcp47(locale), {
    maximumFractionDigits: n < 10 ? 2 : 1,
  });
}

/** A count: thousands separated, never a fraction. */
export function formatCount(n: number, locale: Locale): string {
  if (!Number.isFinite(n)) return "—";
  return Math.round(n).toLocaleString(bcp47(locale));
}

/**
 * A cell's value, for an inspector or an evidence row.
 *
 * `maximumSignificantDigits` rather than a fixed decimal count, because these
 * are workbook cells: a U-value of 0.108 and a heat demand of 7,183.6 are both
 * normal and a single decimal rule mangles one of them.
 *
 * SIX significant digits, matching the cell inspector's existing rule, so the
 * evidence table and the inspector stop disagreeing about the same cell.
 */
export function formatCellValue(value: unknown, locale: Locale): string {
  if (value === null || value === undefined) return "—";
  if (typeof value === "boolean") return String(value);
  if (typeof value !== "number") return String(value);
  if (!Number.isFinite(value)) return String(value);
  if (Number.isInteger(value)) return value.toLocaleString(bcp47(locale));
  return value.toLocaleString(bcp47(locale), { maximumSignificantDigits: 6 });
}

/**
 * A fixed number of decimals, in the reader's language.
 *
 * `toFixed` is the one that looks harmless and is not: it ALWAYS emits a `.`,
 * whatever the locale, so a Spanish page printed `η = 0.847` beside `80,99` —
 * two decimal separators in one sentence about the same model. Four sites did
 * this (a utilisation factor, a retrieval score, a share, a duration).
 */
export function formatFixed(n: number, locale: Locale, digits: number): string {
  if (!Number.isFinite(n)) return "—";
  return n.toLocaleString(bcp47(locale), {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

/**
 * A share already expressed as a fraction, printed as a percentage.
 *
 * The `%` sign is part of the format, not appended: `Intl` puts it where the
 * language puts it, which in French and Czech is after a space.
 */
export function formatPercent(fraction: number, locale: Locale,
                              digits = 1): string {
  if (!Number.isFinite(fraction)) return "—";
  return fraction.toLocaleString(bcp47(locale), {
    style: "percent",
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

/**
 * A cell value for a dense table: significant figures below one, units above.
 *
 * Lifted verbatim from `ToolResultView`'s own rule so nothing changes shape —
 * what changes is that it takes the APP's locale instead of `undefined`.
 */
export function formatCompact(v: number, locale: Locale): string {
  if (!Number.isFinite(v)) return "—";
  return Math.abs(v) < 1
    ? v.toLocaleString(bcp47(locale), { maximumSignificantDigits: 3 })
    : v.toLocaleString(bcp47(locale), { maximumFractionDigits: 2 });
}

/**
 * A date, in the reader's language.
 *
 * `toLocaleDateString()` with no argument is the browser's locale — the same
 * defect as every `toLocaleString(undefined, …)`, one type further along.
 */
export function formatDate(epochSeconds: number, locale: Locale): string {
  if (!Number.isFinite(epochSeconds)) return "—";
  return new Date(epochSeconds * 1000).toLocaleDateString(bcp47(locale));
}
