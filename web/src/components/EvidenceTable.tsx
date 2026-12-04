/**
 * Evidence table — renders a ledger of EvidenceRefs grouped by brain.
 *
 * Brain A (Your file):      exact_recalc | file_graph | derived
 * Brain B (BODYE knowledge):  corpus | reference_data
 * Brain C (Project context): explicitly recorded, owner-scoped project history
 *
 * Grouping makes it immediately legible which figures come from the user's
 * own workbook vs. which come from the BODYE documentation/dataset corpus.
 *
 * One group is not a brain. A Passive House constant the platform applied
 * (`limit_source: "bodye_constant"`) is in `reference_data`, and filing it under
 * "BODYE knowledge" presented the platform's fallback as the BODYE's own figure. It
 * gets its own heading and the sentence saying what it is not.
 */
"use client";
import { useState } from "react";
import type { EvidenceRef } from "@/lib/types";
import { useI18n } from "@/lib/i18n";
import { SourceBadge } from "./SourceBadge";
import { TableScroll } from "@/components/ui";
import { ChevronRight } from "lucide-react";
import { cn } from "@/lib/cn";
import { formatCellValue as fmtCell } from "@/lib/format";
import type { Locale } from "@/lib/i18n";
import { isRefHovered, useRefHover } from "./ref-hover";
import { isBrainA, isBrainB, isBodyEConstantLimit, isProjectContext } from "@/lib/lanes";

interface EvidenceTableProps {
  refs: EvidenceRef[];
  /** Stable 1-based numbering shared with the inline citation chips (P2). */
  refIndex?: Map<string, number>;
  onCoordinateClick?: (coordinate: string) => void;
}

export function EvidenceTable({ refs, refIndex, onCoordinateClick }: EvidenceTableProps) {
  const { t } = useI18n();
  const [expanded, setExpanded] = useState(false);

  if (refs.length === 0) return null;

  // Asked before the lane, so a constant is never also counted in its brain.
  const bodyEConstants = refs.filter(isBodyEConstantLimit);
  const rest = refs.filter((r) => !isBodyEConstantLimit(r));
  const brainA = rest.filter((r) => isBrainA(r.lane));
  const brainB = rest.filter((r) => isBrainB(r.lane));
  const projectContext = rest.filter((r) => isProjectContext(r.lane));
  const other  = rest.filter((r) => !isBrainA(r.lane) && !isBrainB(r.lane)
    && !isProjectContext(r.lane));

  return (
    <div className="mt-3">
      {/* The accessible name keeps the shape `Evidence (N)` — the smoke suite
          matches it with /^Evidence \(\d+\)/. */}
      <button
        onClick={() => setExpanded((x) => !x)}
        className={cn(
          "flex min-h-9 items-center gap-1.5 rounded-md px-1 text-xs text-text-secondary",
          "border-0 bg-transparent cursor-pointer hover:text-foreground",
          "focus-ring",
        )}
        aria-expanded={expanded}
      >
        <ChevronRight
          size={13}
          strokeWidth={2}
          aria-hidden
          className={cn(
            "shrink-0 transition-transform duration-(--motion-fast) ease-(--ease-out)",
            expanded && "rotate-90",
          )}
        />
        {t("conv.evidence", { n: refs.length })}
      </button>

      {expanded && (
        <div className="overflow-hidden rounded-lg border border-border">
          {brainA.length > 0 && (
            <BrainSection
              title={t("conv.yourFile")}
              titleColor="var(--lane-file-graph)"
              titleBg="var(--lane-file-exact-bg)"
              refs={brainA}
              refIndex={refIndex}
              onCoordinateClick={onCoordinateClick}
            />
          )}
          {brainB.length > 0 && (
            <BrainSection
              title={t("conv.bodyEKnowledge")}
              titleColor="var(--lane-corpus)"
              titleBg="var(--lane-corpus-bg)"
              refs={brainB}
              refIndex={refIndex}
              onCoordinateClick={onCoordinateClick}
              topBorder={brainA.length > 0}
            />
          )}
          {bodyEConstants.length > 0 && (
            <BrainSection
              title={t("evidence.bodyEConstant.section")}
              note={t("publication.limit.bodye_constant")}
              titleColor="var(--lane-reference)"
              titleBg="var(--lane-reference-bg)"
              refs={bodyEConstants}
              refIndex={refIndex}
              onCoordinateClick={onCoordinateClick}
              topBorder={brainA.length > 0 || brainB.length > 0}
            />
          )}
          {projectContext.length > 0 && (
            <BrainSection
              title={t("conv.projectContext")}
              titleColor="var(--lane-context)"
              titleBg="var(--lane-context-bg)"
              refs={projectContext}
              refIndex={refIndex}
              onCoordinateClick={onCoordinateClick}
              topBorder={brainA.length > 0 || brainB.length > 0 || bodyEConstants.length > 0}
            />
          )}
          {other.length > 0 && (
            <BrainSection
              title={t("evidence.other")}
              titleColor="var(--col-text-secondary)"
              titleBg="var(--col-surface-inset)"
              refs={other}
              refIndex={refIndex}
              onCoordinateClick={onCoordinateClick}
              topBorder={brainA.length > 0 || brainB.length > 0 || bodyEConstants.length > 0
                || projectContext.length > 0}
            />
          )}
        </div>
      )}
    </div>
  );
}

function BrainSection({
  title,
  note,
  titleColor,
  titleBg,
  refs,
  refIndex,
  onCoordinateClick,
  topBorder = false,
}: {
  title: string;
  /** A sentence under the heading, in sentence case — the heading is uppercase. */
  note?: string;
  titleColor: string;
  titleBg: string;
  refs: EvidenceRef[];
  refIndex?: Map<string, number>;
  onCoordinateClick?: (coordinate: string) => void;
  topBorder?: boolean;
}) {
  const { t } = useI18n();
  return (
    <div className={topBorder ? "border-t-2 border-border" : undefined}>
      <div
        style={{ background: titleBg, color: titleColor }}
        className="border-b border-border px-2.5 py-1 text-2xs font-bold uppercase tracking-widest"
        aria-label={`${title} evidence`}
      >
        {title}
      </div>
      {note && (
        <p className="m-0 border-b border-border px-2.5 py-1 text-xs text-text-secondary">
          {note}
        </p>
      )}
      {/* The third of the three tables in the app with no scroll wrapper. This
          one is the evidence ledger — four columns including a coordinate and a
          value — so on a phone it was the provenance itself that ran off the
          edge. */}
      <TableScroll label={`${title} evidence sources`}>
        <table
          className="w-full border-collapse text-xs"
          aria-label={`${title} evidence sources`}
        >
          <thead className="bg-surface-sunken">
            <tr>
              <th style={TH}>{t("table.lane")}</th>
              <th style={TH}>{t("table.label")}</th>
              <th style={TH}>{t("table.value")}</th>
              <th style={TH}>{t("table.location")}</th>
            </tr>
          </thead>
          <tbody>
            {refs.map((ref) => (
              <EvidenceRow
                key={ref.ref_id}
                ref_={ref}
                index={refIndex?.get(ref.ref_id)}
                onCoordinateClick={onCoordinateClick}
              />
            ))}
          </tbody>
        </table>
      </TableScroll>
    </div>
  );
}

/** Render a structured evidence value (dict/array) as readable `key=value` pairs
 *  rather than `[object Object]`. The engineer must be able to read the number.
 *
 *  EXPORTED since 2026-09-01, and the reason is the rule this repository keeps
 *  breaking. `lib/export-answer.ts` renders the same table into a file that leaves
 *  the building, and it used `String(r.value)` — so a `diff_workbooks` or
 *  `element_u` ref, whose value is a dict, printed `[object Object]` in the saved
 *  document while printing its numbers on screen. The evidence table is what the
 *  document is FOR. Two implementations of one rule is how they diverge; there is
 *  one now. */
export function formatEvidenceValue(value: unknown, locale: Locale): string {
  if (value == null) return "—";
  if (typeof value === "object") {
    if (Array.isArray(value)) {
      return value.map((v) => formatEvidenceLeaf(v, locale)).join(", ");
    }
    const entries = Object.entries(value as Record<string, unknown>);
    if (entries.length === 0) return "{}";
    return entries.map(([k, v]) => `${k}=${formatEvidenceLeaf(v, locale)}`).join(", ");
  }
  return formatEvidenceLeaf(value, locale);
}

/** Leaf formatting inside a structured value: nested objects/arrays compact-JSON,
 *  everything else its plain string form. */
/** One scalar inside an evidence value.
 *
 *  `String(value)` printed a float at up to 17 significant digits —
 *  `80.98774080038167` beside a KPI table showing `80.99` for the same cell,
 *  leaving a reader to decide which one the platform means. Six significant
 *  digits, the same rule the cell inspector uses, so the two stop disagreeing. */
function formatEvidenceLeaf(value: unknown, locale: Locale): string {
  if (value != null && typeof value === "object") return JSON.stringify(value);
  return fmtCell(value, locale);
}

function EvidenceRow({
  ref_,
  index,
  onCoordinateClick,
}: {
  ref_: EvidenceRef;
  index?: number;
  onCoordinateClick?: (coordinate: string) => void;
}) {
  const { t, locale } = useI18n();
  const { hoveredRef, setHoveredRef } = useRefHover();
  const hovered = isRefHovered(hoveredRef, ref_.ref_id);
  const location =
    ref_.coordinate
      ? ref_.coordinate
      : ref_.document
      ? `${ref_.document}${ref_.section ? ` § ${ref_.section}` : ""}`
      : ref_.dataset
      ? `${ref_.dataset}${ref_.record_id ? ` #${ref_.record_id}` : ""}`
      : "—";

  return (
    <tr
      onMouseEnter={() => setHoveredRef(ref_.ref_id)}
      onMouseLeave={() => setHoveredRef(null)}
      style={{
        borderTop: "1px solid var(--col-border)",
        background: hovered ? "var(--col-accent-subtle)" : undefined,
      }}
    >
      <td style={TD}>
        {/* Through the predicate, not `ref_.limit_source`: a saved pre-#197
            fallback record has no such field and is still a constant. */}
        <SourceBadge
          lane={ref_.lane}
          limitSource={isBodyEConstantLimit(ref_) ? "bodye_constant" : ref_.limit_source}
        />
      </td>
      <td style={TD}>
        {index != null && (
          <span
            aria-hidden
            className="text-2xs font-bold text-accent mr-1.5 tabular"
          >
            [{index}]
          </span>
        )}
        {ref_.label}
      </td>
      <td style={{ ...TD, fontVariantNumeric: "tabular-nums" }}>
        {formatEvidenceValue(ref_.value, locale)}
        {ref_.unit && (
          <span className="unit">{ref_.unit}</span>
        )}
      </td>
      <td style={TD}>
        {ref_.coordinate && onCoordinateClick ? (
          <button
            onClick={() => onCoordinateClick(ref_.coordinate!)}
            className={cn(
              "mono cursor-pointer border-0 bg-transparent p-0 text-accent",
              "underline decoration-dotted underline-offset-2",
              "hover:text-(--accent-hover) focus-ring",
            )}
            // Was the hardcoded English `Open cell inspector for ${…}`, while
            // the identical control in Briefing and CellInspector already used
            // this key. One control, one string.
            title={t("inspector.inspect", { coord: ref_.coordinate })}
          >
            {location}
          </button>
        ) : (
          <span
            className={ref_.coordinate ? "mono" : "text-sm"}
            title={ref_.lane === "project_context"
              ? [ref_.author, ref_.project_id, ref_.valid_from, ref_.valid_to,
                 ref_.approval_state, ref_.recorded_at]
                  .filter(Boolean).join(" · ")
              : undefined}
          >
            {location}
          </span>
        )}
      </td>
    </tr>
  );
}

const TH: React.CSSProperties = {
  textAlign: "left",
  padding: "6px 10px",
  fontWeight: 600,
  color: "var(--col-text-secondary)",
  fontSize: "0.72rem",
  textTransform: "uppercase",
  letterSpacing: "0.04em",
};

const TD: React.CSSProperties = {
  padding: "6px 10px",
  verticalAlign: "top",
  color: "var(--col-text)",
};
