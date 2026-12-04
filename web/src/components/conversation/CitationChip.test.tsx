/**
 * The licensed-material badge on a corpus citation (R2.6, 2026-09-07).
 *
 * `data/knowledge/SOURCES.md` has always said the PHPP manual and the MosArt course
 * material are licensed rather than owned, and may be surfaced "only as short,
 * attributed snippets with a link back". The backend enforces the LENGTH half of
 * that: `rag._allocate_snippets` clamps a licensed passage to a shorter ceiling and
 * bounds how much of one licensor an answer may show. This file covers the other
 * half — whether the reader is told.
 *
 * It matters because a quotation leaves the page. Someone copies two sentences out
 * of an answer into a specification or an email, and the only thing that can travel
 * with them is what the chip says.
 *
 * Rendered for real (jsdom + @testing-library/react), like `citation-parse.test.tsx`
 * beside it, because the claim under test is what a person sees.
 */
import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import { CitationChip } from "./CitationChip";
import type { EvidenceRef } from "@/lib/types";
import { isLicensed, licenceBadge } from "@/lib/lanes";

const passage = (licence?: string): EvidenceRef => ({
  ref_id: "p0123456789",
  kind: "passage",
  lane: "corpus",
  label: "Airtightness limit",
  document: "PHPP 10 manual (BODYE, licensed)",
  section: "7.3",
  licence,
});

const renderChip = (ref_: EvidenceRef) =>
  render(<CitationChip ref_={ref_} onCoordinateClick={vi.fn()} />);

describe("the licensed-material badge", () => {
  it("marks a PHPP manual passage as licensed BODYE material", () => {
    renderChip(passage("bodye-licensed-internal"));
    expect(screen.getByText("BODYE")).toBeTruthy();
    expect(
      screen.getByLabelText(/licensed BODYE material: Airtightness limit/i),
    ).toBeTruthy();
  });

  it("marks a course passage as licensed MosArt material", () => {
    renderChip(passage("mosart-licensed-internal"));
    expect(screen.getByText("MosArt")).toBeTruthy();
  });

  it.each(["public", "passipedia-free", "internal", undefined])(
    "leaves %s unmarked — a badge on unrestricted material is noise that teaches "
      + "the reader to ignore the badge",
    (licence) => {
      renderChip(passage(licence));
      expect(screen.queryByText("BODYE")).toBeNull();
      expect(screen.queryByText("MosArt")).toBeNull();
      expect(screen.getByLabelText(/^BODYE knowledge source: /)).toBeTruthy();
    },
  );

  it("says it in TEXT, not by colour or an icon", () => {
    // The same WCAG 1.4.1 reasoning as the "§" that marks a corpus citation: the
    // platform distinguishes by form, never by colour alone. A licence conveyed
    // only as a tint is not conveyed to a reader who cannot see the tint.
    const { container } = renderChip(passage("bodye-licensed-internal"));
    expect(container.textContent).toContain("BODYE");
  });

  it("still renders a citation minted before licences were carried", () => {
    // Every passage ref written before 2026-09-07 has no `licence` at all, and a
    // replayed conversation from last week must not throw on one.
    const { container } = renderChip(passage(undefined));
    expect(container.textContent).toContain("Airtightness limit");
  });

  it("marks a workbook citation with nothing — Brain A has no licence", () => {
    const cell: EvidenceRef = {
      ref_id: "c0123456789",
      kind: "cell",
      lane: "file_graph",
      label: "Airtightness",
      coordinate: "Verification!I36",
    };
    renderChip(cell);
    expect(screen.queryByText("BODYE")).toBeNull();
  });
});

describe("the licence helpers", () => {
  it("names exactly the two licensed classes", () => {
    expect(isLicensed("bodye-licensed-internal")).toBe(true);
    expect(isLicensed("mosart-licensed-internal")).toBe(true);
    for (const free of ["public", "passipedia-free", "internal", "", undefined]) {
      expect(isLicensed(free)).toBe(false);
    }
  });

  it("returns null rather than an empty badge for unrestricted material", () => {
    // So a caller cannot render an empty bordered box and call it a label.
    expect(licenceBadge("public")).toBeNull();
    expect(licenceBadge(undefined)).toBeNull();
    expect(licenceBadge("bodye-licensed-internal")).toBe("BODYE");
  });
});
