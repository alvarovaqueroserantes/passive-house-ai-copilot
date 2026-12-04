/**
 * The download link, and the one thing that made it not work.
 *
 * FOUND BY AN ADVERSARIAL REVIEW, before anyone clicked it. `SaveWorkbook`
 * renders a real `<a href>` rather than fetching, and the server returns
 * `/files/{id}/download` — a RELATIVE path. A relative href resolves against the
 * PAGE's origin, and in dev the page is :3001 while the API is :8011, so the
 * single most important new control in this batch would have 404'd.
 *
 * That is this repository's dominant failure mode — a mechanism built end to end
 * and unreachable — and it is the fifth time in one batch that checking instead
 * of assuming is what caught it.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import { I18nProvider } from "@/lib/i18n";
import { SaveWorkbook } from "./SaveWorkbook";

vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return {
    ...actual,
    buildWorkbookArtefact: vi.fn(async () => ({
      file_id: "derived1",
      filename: "book_copilot.xlsx",
      bytes: 7_200_000,
      content_sha: "abc",
      written: [],
      refused: [],
      parts_copied: 547,
      parts_total: 551,
      full_calc_on_load: true,
      note: "",
      download_url: "/files/derived1/download",
    })),
  };
});

beforeEach(() => {
  localStorage.setItem("platform-locale", "en");
});

function mount(over: Partial<Parameters<typeof SaveWorkbook>[0]> = {}) {
  return render(
    <I18nProvider>
      <SaveWorkbook fileId="f1" changes={{ n50: 0.4 }} verified {...over} />
    </I18nProvider>,
  );
}

describe("it appears only where a file is a defensible claim", () => {
  it("is absent when the recalculation was not verified", () => {
    // A change measured against a baseline the platform could not reproduce gets
    // no KPI on screen. A FILE is a stronger claim than a number.
    mount({ verified: false });
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("is absent with no change set — there is nothing to apply", () => {
    mount({ changes: {} });
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("is absent with no workbook", () => {
    mount({ fileId: undefined });
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("is offered on a verified change", () => {
    mount();
    expect(screen.getByRole("button", { name: "Download this workbook" })).toBeTruthy();
  });
});

describe("the link", () => {
  it("is ABSOLUTE against the API, not relative to the page", async () => {
    // The whole point. `/files/…` against a :3001 page is a 404; every other call
    // in this client goes through `apiUrl`, and an `<a href>` has to as well.
    mount();
    screen.getByRole("button", { name: "Download this workbook" }).click();
    const link = await screen.findByRole("link");
    const href = link.getAttribute("href") || "";
    expect(href.endsWith("/files/derived1/download")).toBe(true);
    expect(href.startsWith("/files/")).toBe(false);
  });

  it("states the measured part count, which is why the file is worth having", async () => {
    mount();
    screen.getByRole("button", { name: "Download this workbook" }).click();
    await waitFor(() =>
      expect(
        screen.getByText(/547 of 551 parts are byte-identical/),
      ).toBeTruthy(),
    );
  });
});

describe("what it promises about recalculation", () => {
  it("says which application recalculates and which must be told", async () => {
    // MEASURED, and this repository already knew: `phpp-graph/phpp/recalc.py`
    // records that "LibreOffice defaults to 'never recalculate' when loading an
    // OOXML file: it trusts Excel's cached values". The platform's own recalcs
    // work only because they force `OOXMLRecalcMode` through a throwaway profile
    // the customer does not have.
    //
    // Three strings used to promise "the workbook recalculates its own formulas
    // when you open it". For a PHPP consultant on LibreOffice that is false, and
    // the file they open states the PRE-change heating demand as its current
    // value — 80.9877 on the reference workbook, measured.
    mount();
    screen.getByRole("button", { name: "Download this workbook" }).click();
    await waitFor(() => expect(screen.getByRole("link")).toBeTruthy());
    const text = document.body.textContent || "";
    expect(text).toContain("Excel does it when the file opens");
    expect(text).toContain("LibreOffice does NOT");
    expect(text).toContain("Ctrl+Shift+F9");
  });
});
