/**
 * `format.ts` — how this product prints a number (F5.5).
 *
 * The module existed and eight sites went around it. Each of those was one of
 * three defects, and each is a test here:
 *
 *   * `toLocaleString(undefined, …)` and `new Intl.NumberFormat()` take the
 *     BROWSER's locale, so switching the app's language changed the words and
 *     left the numbers — an English page on a Spanish machine printed `1.234`
 *     for one thousand two hundred and thirty-four.
 *   * `toFixed` ALWAYS emits a `.`, whatever the language. A Spanish page showed
 *     `η = 0.847` beside `80,99`: two decimal separators in one sentence about
 *     the same model.
 *   * `toLocaleDateString()` with no argument is the same defect one type along.
 *
 * The separator assertions below are the point of the file, so they are written
 * against `es-ES` — the app's default locale — where a comma is the decimal mark
 * and a dot is the thousands mark. An `en-US` engine that quietly ignored the
 * tag would print the mirror image and every one of them would go red.
 */
import { describe, expect, it } from "vitest";
import {
  bcp47,
  formatCellValue,
  formatCompact,
  formatCount,
  formatDate,
  formatFixed,
  formatPercent,
  formatValue,
} from "./format";

describe("bcp47", () => {
  it("pins a region, because the smoke suite compares strings", () => {
    // `web/tests/fixtures.ts` mirrors these and the chromium project pins
    // `locale: "en-US"`; a bare "en" resolves per engine and every value
    // assertion becomes a coin toss.
    expect(bcp47("en")).toBe("en-US");
    expect(bcp47("es")).toBe("es-ES");
  });
});

describe("the locale is the APP's, not the machine's", () => {
  it("formatCount separates thousands the way the language does", () => {
    expect(formatCount(1234567, "en")).toBe("1,234,567");
    expect(formatCount(1234567, "es")).toBe("1.234.567");
  });

  it("formatValue puts the decimal mark where the language puts it", () => {
    expect(formatValue(80.98774, "en")).toBe("81");
    expect(formatValue(8.098774, "en")).toBe("8.1");
    expect(formatValue(8.098774, "es")).toBe("8,1");
  });

  it("formatFixed does what toFixed could not", () => {
    // THE ONE THAT LOOKED HARMLESS. `(0.847).toFixed(3)` is "0.847" in every
    // language there is.
    expect(formatFixed(0.847, "en", 3)).toBe("0.847");
    expect(formatFixed(0.847, "es", 3)).toBe("0,847");
  });

  it("formatDate asks the reader, not the browser", () => {
    const midday = Date.UTC(2026, 8, 8, 12) / 1000;
    expect(formatDate(midday, "en")).toContain("2026");
    expect(formatDate(midday, "en")).not.toBe(formatDate(midday, "es"));
  });
});

describe("formatFixed", () => {
  it("keeps trailing zeros, which is what a fixed format means", () => {
    // `maximumFractionDigits` alone would print "0.5" for a 3-decimal score and
    // break the column alignment the tabular class exists for.
    expect(formatFixed(0.5, "en", 3)).toBe("0.500");
    expect(formatFixed(2, "en", 1)).toBe("2.0");
  });

  it("returns an em dash for a non-number rather than NaN", () => {
    expect(formatFixed(Number.NaN, "en", 2)).toBe("—");
    expect(formatFixed(Number.POSITIVE_INFINITY, "en", 2)).toBe("—");
  });
});

describe("formatPercent", () => {
  it("takes a FRACTION, not a number already multiplied", () => {
    // The site it replaced did `(row.share * 100).toFixed(1) + "%"`. Passing the
    // multiplied value here would print 3,750 %.
    expect(formatPercent(0.375, "en")).toBe("37.5%");
  });

  it("lets the language place the sign", () => {
    // Spanish puts a space before it; hard-coding `${n}%` cannot.
    expect(formatPercent(0.375, "es")).toContain("37,5");
    expect(formatPercent(0.375, "es")).toContain("%");
  });

  it("is an em dash for a non-number", () => {
    expect(formatPercent(Number.NaN, "en")).toBe("—");
  });
});

describe("formatCompact", () => {
  it("keeps significant figures below one and units above", () => {
    // This workbook's quantities span six orders of magnitude: a psi-value at
    // 0.004 and an annual demand at 10,533.93. One fixed rule mangles one of
    // them — two decimals printed the psi as "0.00".
    expect(formatCompact(0.00412, "en")).toBe("0.00412");
    expect(formatCompact(10533.93, "en")).toBe("10,533.93");
  });

  it("uses the app's separators at both magnitudes", () => {
    expect(formatCompact(0.00412, "es")).toBe("0,00412");
    expect(formatCompact(10533.93, "es")).toBe("10.533,93");
  });
});

describe("formatCellValue", () => {
  it("shows six significant digits, matching the cell inspector", () => {
    // The evidence table printed `String(value)` at up to 17 digits beside a KPI
    // table showing 80.99. A reader had to decide which one the platform meant.
    expect(formatCellValue(80.98774080038167, "en")).toBe("80.9877");
  });

  it("passes non-numbers through rather than coercing them", () => {
    expect(formatCellValue("-", "en")).toBe("-");
    expect(formatCellValue(true, "en")).toBe("true");
    expect(formatCellValue(null, "en")).toBe("—");
    expect(formatCellValue(undefined, "en")).toBe("—");
  });
});

describe("what this module deliberately does NOT do", () => {
  it("never rounds before a comparison — these are display only", () => {
    // A client that rounded first and compared second would be inventing a pass.
    // Every verdict and margin is computed by the backend from the workbook's
    // own cells; the proof that this module cannot participate is that it
    // returns STRINGS.
    expect(typeof formatValue(15.004, "en")).toBe("string");
    expect(typeof formatFixed(15.004, "en", 2)).toBe("string");
  });
});
