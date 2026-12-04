/**
 * The upload receipt.
 *
 * `sheetNames` is tested as a pure function because the shape it parses is the
 * SERVER's and arrives through `JSON.parse` — a `.xls` returns a `warning`
 * branch with no `sheets` at all, and nothing between the socket and this
 * function validates anything. The assertions that earn their place are the
 * malformed ones.
 *
 * House style: `fireEvent` and plain vitest matchers, no jest-dom.
 */
import { beforeEach, describe, expect, it } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { I18nProvider } from "@/lib/i18n";
import { WorkbookSheets, previewForFile, sheetNames, sheetTotal } from "./WorkbookSheets";

beforeEach(() => {
  localStorage.setItem("platform-locale", "en");
});

describe("sheetNames — a server shape, parsed defensively", () => {
  it("reads the sheets openpyxl found", () => {
    expect(sheetNames({ type: "spreadsheet", sheets: ["Verification", "Heating"] })).toEqual([
      "Verification",
      "Heating",
    ]);
  });

  it("is empty for the warning branch a .xls returns", () => {
    // `_preview_xlsx` returns `{type, warning}` with no `sheets` key at all
    // when openpyxl cannot open the bytes.
    expect(sheetNames({ type: "spreadsheet", warning: "openpyxl extraction failed" })).toEqual([]);
  });

  it.each([
    ["null", null],
    ["undefined", undefined],
    ["a string", "spreadsheet"],
    ["a number", 7],
    ["an array", []],
  ])("survives %s rather than throwing", (_label, input) => {
    expect(sheetNames(input)).toEqual([]);
  });

  it("drops entries that are not usable names", () => {
    // A blank tab name is not something a reader can type into a question.
    expect(sheetNames({ sheets: ["Heating", "", "   ", 42, null, "Areas"] })).toEqual([
      "Heating",
      "Areas",
    ]);
  });
});

describe("previewForFile — a receipt may only describe the file beside it", () => {
  const held = { fileId: "abc123", data: { sheets: ["Verification"], sheet_count: 42 } };

  it("shows the preview when it describes the attached workbook", () => {
    expect(previewForFile(held, "abc123")).toBe(held.data);
  });

  it("REFUSES a preview that describes a different workbook", () => {
    // THE DEFECT THIS EXISTS FOR. The shell attaches a workbook from six places
    // and only one of them is an upload; the preview state used to be written by
    // the upload alone. Opening another project put workbook A's tab names and
    // A's "42 sheets read" under workbook B's filename, above the words "name any
    // of these in a question to point at it".
    expect(previewForFile(held, "different")).toBeNull();
  });

  it("shows nothing when no workbook is attached", () => {
    expect(previewForFile(held, undefined)).toBeNull();
    expect(previewForFile(held, null)).toBeNull();
    expect(previewForFile(held, "")).toBeNull();
  });

  it("shows nothing when nothing is held yet", () => {
    // The window between attaching a workbook and its preview arriving. Silence
    // is correct here; the previous file's receipt is not.
    expect(previewForFile(null, "abc123")).toBeNull();
    expect(previewForFile(undefined, "abc123")).toBeNull();
  });

  it("passes a null payload through rather than inventing one", () => {
    // A file whose preview the server could not produce holds `data: null`. That
    // is a real answer about THIS file and must not be confused with "not loaded".
    expect(previewForFile({ fileId: "abc123", data: null }, "abc123")).toBeNull();
  });
});

describe("sheetTotal — the count is the workbook's, not the sample's", () => {
  it("uses the server's real total, not the length of the capped list", () => {
    // THE DEFECT THIS EXISTS FOR. `_preview_xlsx` caps `sheets` at 20. The
    // reference workbook has 42, and this component printed "20 sheets read" —
    // a false statement about somebody's file, from a platform whose first rule
    // is that numbers come from tools.
    const sample = Array.from({ length: 20 }, (_, i) => `S${i}`);
    expect(sheetTotal({ sheets: sample, sheet_count: 42 }, sample)).toBe(42);
  });

  it("falls back to the sample when the server is older than this build", () => {
    // "At least this many" is the honest floor. A backend that predates
    // `sheet_count` sends none, and inventing one would be the same defect.
    expect(sheetTotal({ sheets: ["A", "B"] }, ["A", "B"])).toBe(2);
  });

  it("refuses a total smaller than what it was actually sent", () => {
    // A count below the sample cannot be true of the same workbook.
    expect(sheetTotal({ sheet_count: 1 }, ["A", "B", "C"])).toBe(3);
  });

  it("refuses a total that is not a number", () => {
    expect(sheetTotal({ sheet_count: "many" }, ["A"])).toBe(1);
    expect(sheetTotal(null, ["A"])).toBe(1);
  });
});

describe("WorkbookSheets", () => {
  const preview = { type: "spreadsheet", sheets: ["Verification", "Heating", "Windows"] };

  function show(p: unknown) {
    render(
      <I18nProvider>
        <WorkbookSheets preview={p} />
      </I18nProvider>,
    );
  }

  it("counts what it read, collapsed", () => {
    show(preview);
    expect(screen.getByRole("button", { name: "3 sheets read" })).toBeTruthy();
    // Collapsed: the names are a detail, the count is the receipt.
    expect(screen.queryByText("Verification")).toBeNull();
  });

  it("names them on request, so they can be typed into a question", () => {
    show(preview);
    fireEvent.click(screen.getByRole("button", { name: "3 sheets read" }));
    expect(screen.getByText("Verification")).toBeTruthy();
    expect(screen.getByText("Windows")).toBeTruthy();
    expect(screen.getByText("Name any of these in a question to point at it.")).toBeTruthy();
  });

  it("counts the workbook's sheets, and says the list is only a sample", () => {
    const sample = Array.from({ length: 20 }, (_, i) => `Sheet${i}`);
    render(
      <I18nProvider>
        <WorkbookSheets preview={{ sheets: sample, sheet_count: 42 }} />
      </I18nProvider>,
    );
    // 42, not 20 — and the disclosure says which 20 it is showing.
    fireEvent.click(screen.getByRole("button", { name: "42 sheets read" }));
    expect(screen.getByText("Showing the first 20 of 42.")).toBeTruthy();
  });

  it("says nothing about a sample when it was sent all of them", () => {
    show(preview);
    fireEvent.click(screen.getByRole("button", { name: "3 sheets read" }));
    expect(screen.queryByText(/Showing the first/)).toBeNull();
  });

  it("pluralises through the dictionary, not in code", () => {
    show({ sheets: ["Only"] });
    expect(screen.getByRole("button", { name: "1 sheet read" })).toBeTruthy();
  });

  it("says the names were unreadable rather than staying silent", () => {
    // The file uploaded fine and its tabs could not be read. Silence would
    // leave the reader unable to tell that from "no sheets".
    const { container } = render(
      <I18nProvider>
        <WorkbookSheets preview={{ type: "spreadsheet", warning: "needs xlrd" }} />
      </I18nProvider>,
    );
    expect(
      screen.getByText("The sheet names could not be read from this file."),
    ).toBeTruthy();
    // …and it does NOT leak the server's own exception text at the reader.
    expect(container.textContent).not.toContain("xlrd");
  });

  it("renders nothing at all when there is no preview", () => {
    // Before any upload. An empty box in the sidebar would be furniture.
    const { container } = render(
      <I18nProvider>
        <WorkbookSheets preview={null} />
      </I18nProvider>,
    );
    expect(container.textContent).toBe("");
  });
});
