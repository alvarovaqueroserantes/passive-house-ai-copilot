/**
 * The briefing's KPI table says which limit is not the workbook's.
 *
 * `read_file` — which is what `GET /files/{id}/briefing` returns — reads each
 * KPI's limit from the workbook's own column K and, where the file states none,
 * falls back to a Passive House Classic constant. Every row carries which one
 * (`limit_source` / `limit_exactness`, toolkit.py). The table printed both as a
 * bare number in one "Limit" column, so the one limit this platform chose read as
 * the file's own.
 *
 * The limits and units are the publisher's own refs for these two criteria
 * (`fixtures/material-publication-limits.json`); the coordinates are
 * `phpp/config.py`'s `KPI_MAP`.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, within } from "@testing-library/react";
import { I18nProvider } from "@/lib/i18n";
import type { BriefingResponse, KPI } from "@/lib/types";
import limitFixture from "@/lib/fixtures/material-publication-limits.json";

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, getGraphStatus: vi.fn(async () => ({ ready: true, node_count: 10 })),
           getBriefing: vi.fn(), startJob: vi.fn(), getCell: vi.fn() };
});
import { getBriefing } from "@/lib/api";
import { Briefing } from "./Briefing";

const [bodyERef, workbookRef] = limitFixture.ledger;
const SENTENCE = "Passive House constant applied by this platform — not from this workbook, "
  + "and not a citation of the standard";

const kpis: KPI[] = [
  { kpi: "peak_heating_load", label: "Peak Heating Load", coordinate: "Verification!I37",
    value: 9.6, sheet: "Verification", unit: bodyERef.unit, limit: bodyERef.value,
    limit_source: "bodye_constant", limit_exactness: bodyERef.limit_exactness,
    verdict: "pass", margin: 0.4 },
  { kpi: "per_demand", label: "Primary Energy Renewable (PER)", coordinate: "Verification!I55",
    value: 61.2, sheet: "Verification", unit: workbookRef.unit, limit: workbookRef.value,
    limit_source: "workbook", limit_exactness: workbookRef.limit_exactness,
    verdict: "pass", margin: 13.8 },
];
const response: BriefingResponse = {
  data: { file: "Client.xlsx", kpis, sheets: null,
          integrity: { cycles: 0, crashed: 0, unresolved: 0 },
          graph: { cells: 10, named_ranges: 0 } },
  evidence: [],
};

beforeEach(() => {
  localStorage.setItem("platform-locale", "en");
  vi.mocked(getBriefing).mockResolvedValue(response);
});

describe("the briefing KPI table", () => {
  it("is built from a BODYE-constant ref and a workbook-limit ref", () => {
    expect(bodyERef).toMatchObject({ limit_source: "bodye_constant", limit_exactness: "not_from_workbook" });
    expect(workbookRef).toMatchObject({ limit_source: "workbook", coordinate: "Verification!K55" });
  });

  it("marks the limit the platform applied, and only that one", async () => {
    render(
      <I18nProvider>
        <Briefing fileId="f1" fileName="Client.xlsx" onAskQuestion={() => {}}
          onCoordinateClick={() => {}} onOpenGraph={() => {}} onFileNotFound={() => {}} />
      </I18nProvider>,
    );
    const table = await screen.findByRole("table", { name: /KPI/i });
    const rows = within(table).getAllByRole("row");
    const bodye = rows.find((r) => r.textContent?.includes("Peak Heating Load"))!;
    const own = rows.find((r) => r.textContent?.includes("Primary Energy Renewable"))!;
    expect(within(bodye).getByLabelText(`PH constant: ${SENTENCE}`)).toBeTruthy();
    expect(within(own).queryByText("PH constant")).toBeNull();
  });
});
