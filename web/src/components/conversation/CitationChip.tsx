/**
 * The inline chip for one resolved citation.
 *
 * Brain A, Brain B and Brain C are told apart by shape, never by colour alone:
 * workbook coordinates use monospace, BODYE sources use a "§" prefix, and project
 * context carries its own provenance-bearing style (WCAG 1.4.1). A Passive House
 * constant the platform applied is in a Brain B lane but is neither: it carries
 * its own word instead of the "§", because it cites nothing.
 *
 * Moved verbatim out of components/Conversation.tsx (R3/W2).
 */
"use client";
import type { EvidenceRef } from "@/lib/types";
import { useI18n } from "@/lib/i18n";
import { isRefHovered, useRefHover } from "../ref-hover";
// Aliased so the local `isBrainB` below — and its six uses — stay verbatim.
import { isBrainB as laneIsBrainB, isBodyEConstantLimit, isProjectContext, licenceBadge } from "@/lib/lanes";

// Inline chip for a resolved citation. Clicking opens the cell inspector when there
// is a coordinate; otherwise the chip is static and shows the label on hover.
//
// Brain A (file_graph, exact_recalc, derived): monospace coordinate label, dotted underline.
// Brain B (corpus, reference_data): prose label, dashed underline, "§" prefix so the
// distinction is never colour-alone (WCAG 1.4.1).
export function CitationChip({
  ref_,
  index,
  onCoordinateClick,
}: {
  ref_: EvidenceRef;
  index?: number;
  onCoordinateClick: (c: string) => void;
}) {
  const { t } = useI18n();
  const { hoveredRef, setHoveredRef } = useRefHover();
  const isBrainB = laneIsBrainB(ref_.lane);
  const isProjectContextLane = isProjectContext(ref_.lane);
  const label = isBrainB
    ? ref_.label
    : (isProjectContextLane ? ref_.label : (ref_.coordinate ?? ref_.label));
  const isClickable = Boolean(ref_.coordinate) && !isBrainB && !isProjectContextLane;
  const hovered = isRefHovered(hoveredRef, ref_.ref_id);
  // Licensed material is marked ON THE CHIP, not only in the tooltip. A reader who
  // copies a quotation out of an answer carries the text and nothing else, and
  // "this came from a book Platform licenses" is exactly the part that must travel with
  // it. `SOURCES.md` states the obligation; the backend enforces the length half in
  // `rag._allocate_snippets`, and this is the half a person can see.
  const licence = licenceBadge(ref_.licence);

  // Cross-highlight with the evidence table: hovering/focusing one side lights
  // up the other (P2). The chip is the prose side; EvidenceRow is the table side.
  const chipEvents = {
    onMouseEnter: () => setHoveredRef(ref_.ref_id),
    onMouseLeave: () => setHoveredRef(null),
    onFocus: () => setHoveredRef(ref_.ref_id),
    onBlur: () => setHoveredRef(null),
  };

  const baseStyle: React.CSSProperties = {
    display: "inline-flex",
    alignItems: "center",
    padding: "1px 5px",
    borderRadius: "var(--radius-sm)",
    fontSize: "var(--fs-2xs)",
    fontWeight: 500,
    fontFamily: isBrainB || isProjectContextLane ? "inherit" : "var(--font-mono)",
    border: "1px solid var(--border-subtle)",
    verticalAlign: "middle",
    // Widened, and the truncation moved INSIDE. `text-overflow: ellipsis` does
    // nothing on a flex container — it needs a block formatting context — so the
    // old rule clipped the label mid-word with no ellipsis at all: a workbook
    // citation rendered as "Verificatio", which is not a coordinate and cannot
    // be looked up. A coordinate that has been truncated has lost the only thing
    // the chip is for, so the budget is generous and the ellipsis is real.
    maxWidth: isBrainB || isProjectContextLane ? "34ch" : "22ch",
    overflow: "hidden",
    whiteSpace: "nowrap",
    gap: "2px",
    ...(hovered ? { boxShadow: "0 0 0 2px var(--accent-border)" } : {}),
  };

  /** The label, truncating in its own block box so the ellipsis actually renders. */
  const labelNode = (
    <span className="min-w-0 truncate">{label}</span>
  );

  // Stable per-answer number linking prose → evidence table row ([n]).
  const superscript = index != null ? (
    <span
      aria-hidden
      className="mr-px align-super text-[0.6rem] font-bold leading-none opacity-85"
    >
      [{index}]
    </span>
  ) : null;

  if (isBodyEConstantLimit(ref_)) {
    // A Passive House constant the platform applied because the workbook states
    // no limit. Its lane is `reference_data`, so it used to take the branch below
    // and read "BODYE knowledge source: …" behind a "§" — a citation of the
    // standard, which only the corpus can make. Nor is it a cell to open. So:
    // prose style like Brain B, no underline because there is nothing to follow,
    // and a WORD where the "§" would be — the same WCAG 1.4.1 reasoning.
    const sentence = t("publication.limit.bodye_constant");
    return (
      <span
        {...chipEvents}
        style={{
          ...baseStyle,
          background: "var(--lane-reference-bg)",
          color: "var(--lane-reference)",
          textDecoration: "none",
          cursor: "default",
        }}
        title={`${ref_.label} — ${sentence}`}
        aria-label={`${sentence}: ${ref_.label}`}
      >
        {superscript}
        {/* Full opacity: this word is the one thing carrying the distinction
            without colour, and at 0.6rem any fade drops it below AA contrast.
            NOT aria-hidden either — a reader that ignores `aria-label` on a
            bare span still hears it before the label. */}
        <span
          className="shrink-0 rounded-sm px-1 text-[0.6rem] font-semibold uppercase leading-none"
          style={{ border: "1px solid currentColor" }}
        >
          {t("evidence.bodyEConstant.badge")}
        </span>
        {labelNode}
      </span>
    );
  }

  if (isBrainB) {
    // Brain B: BODYE knowledge — prose style, dashed underline, § prefix
    return (
      <span
        {...chipEvents}
        style={{
          ...baseStyle,
          background: "var(--lane-corpus-bg)",
          color: "var(--lane-corpus)",
          textDecoration: "underline dashed",
          cursor: "default",
        }}
        title={`BODYE knowledge: ${ref_.label}${ref_.document ? ` (${ref_.document}${ref_.section ? ` § ${ref_.section}` : ""})` : ""}${licence ? ` — licensed ${licence} material, quoted in extract` : ""}`}
        aria-label={
          licence
            ? `BODYE knowledge source, licensed ${licence} material: ${ref_.label}`
            : `BODYE knowledge source: ${ref_.label}`
        }
      >
        {superscript}
        {/* The "§" is Brain B's SHAPE marker — the platform distinguishes a
            corpus citation from a workbook one by form, never by colour alone,
            so this glyph is load-bearing typography rather than an icon. */}
        <span aria-hidden className="text-2xs opacity-70">§</span>
        {labelNode}
        {/* Text, not a colour or an icon: the same WCAG 1.4.1 reasoning as the
            "§" above. `aria-hidden` because the licence is already spelled out in
            the aria-label, and a screen reader should hear it once. */}
        {licence ? (
          <span
            aria-hidden
            className="ml-px shrink-0 rounded-sm px-1 text-[0.6rem] font-semibold uppercase leading-none opacity-70"
            style={{ border: "1px solid currentColor" }}
          >
            {licence}
          </span>
        ) : null}
      </span>
    );
  }

  if (isProjectContextLane) {
    const provenance = [
      ref_.author ? `author ${ref_.author}` : null,
      ref_.project_id ? `project ${ref_.project_id}` : null,
      ref_.valid_from ? `valid from ${ref_.valid_from}` : null,
      ref_.valid_to ? `valid to ${ref_.valid_to}` : null,
      ref_.approval_state ? `status ${ref_.approval_state}` : null,
      ref_.recorded_at ? `recorded ${ref_.recorded_at}` : null,
    ].filter(Boolean).join(" · ");
    return (
      <span
        {...chipEvents}
        style={{
          ...baseStyle,
          background: "var(--lane-context-bg)",
          color: "var(--lane-context)",
          textDecoration: "underline dotted",
          cursor: "default",
        }}
        title={`Recorded project context${provenance ? ` — ${provenance}` : ""}: ${ref_.label}`}
        aria-label={`Brain C project context: ${ref_.label}${provenance ? `; ${provenance}` : ""}`}
      >
        {superscript}
        <span aria-hidden className="text-2xs font-semibold opacity-75">C·</span>
        {labelNode}
      </span>
    );
  }

  // Brain A: file-derived — monospace coordinate
  if (isClickable) {
    return (
      <button
        {...chipEvents}
        onClick={() => onCoordinateClick(ref_.coordinate!)}
        style={{
          ...baseStyle,
          background: hovered ? "var(--accent-subtle)" : "transparent",
          color: "var(--accent)",
          textDecoration: "underline dotted",
          cursor: "pointer",
        }}
        title={ref_.label}
        aria-label={`Inspect ${ref_.coordinate}`}
      >
        {superscript}
        {labelNode}
      </button>
    );
  }
  return (
    <span
      {...chipEvents}
      style={{
        ...baseStyle,
        background: hovered ? "var(--accent-subtle)" : "var(--surface-sunken)",
        color: "var(--text-muted)",
        textDecoration: "none",
        cursor: "default",
      }}
      title={ref_.label}
      aria-label={`Source: ${ref_.label}`}
    >
      {superscript}
      {labelNode}
    </span>
  );
}
