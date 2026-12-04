/**
 * Source-lane badge: renders the provenance class of every cited number.
 *
 * Driven by EvidenceRef.lane (exact_recalc | file_graph | derived | corpus | reference_data).
 * Never uses colour alone — each badge carries a text label (WCAG 2.1 SC 1.4.1).
 *
 * The lane's word is not always the ref's. A Passive House constant the platform
 * applied is minted in `reference_data`, whose word is "BODYE data" — a BODYE
 * dataset's own figure, which it is not. `limitSource` lets the caller say so;
 * the colour stays the lane's, because the lane has not changed.
 */
"use client";
import type { EvidenceRef, Lane } from "@/lib/types";
import { cn } from "@/lib/cn";
import { Badge } from "@/components/ui";
import { useI18n } from "@/lib/i18n";

interface SourceBadgeProps {
  lane: Lane;
  /** Optional override label */
  label?: string;
  /** The ref's `limit_source`. `"bodye_constant"` replaces the lane's word. */
  limitSource?: EvidenceRef["limit_source"];
  className?: string;
}

const LANE_META: Record<Lane, { css: string; label: string }> = {
  exact_recalc:   { css: "lane-exact",     label: "file · exact" },
  file_graph:     { css: "lane-graph",     label: "file · cached" },
  derived:        { css: "lane-computed",  label: "computed" },
  corpus:         { css: "lane-corpus",    label: "BODYE ref" },
  reference_data: { css: "lane-reference", label: "BODYE data" },
  supplied_doc:   { css: "lane-supplied",  label: "supplied doc" },
  web:            { css: "lane-web",       label: "web source" },
  // "estimate" and not "causal": the label is the thing a reader must not misread as
  // a measurement (`DOC 07 §7`).
  causal_analysis: { css: "lane-causal",   label: "estimate" },
  project_context: { css: "lane-context", label: "project context" },
};

export function SourceBadge({ lane, label, limitSource, className = "" }: SourceBadgeProps) {
  const { t } = useI18n();
  const meta = LANE_META[lane] ?? { css: "lane-graph", label: lane };
  const bodyEConstant = limitSource === "bodye_constant";
  const text = label ?? (bodyEConstant ? t("evidence.bodyEConstant.badge") : meta.label);
  const sentence = bodyEConstant ? t("publication.limit.bodye_constant") : undefined;
  return (
    // The `.lane-*` class carries the colour pair, exactly as before — those
    // tokens are muted and deliberately NOT semantic: a lane says where a number
    // came from, and must never read as pass or fail. The Badge primitive
    // supplies the shape (radius, padding, size) that ten hand-rolled tone maps
    // each guessed at separately.
    <Badge
      variant="tag"
      size="sm"
      className={cn(meta.css, "tabular border-current/40 tracking-wide", className)}
      aria-label={sentence ? `${text}: ${sentence}` : `Source: ${text}`}
      title={sentence}
    >
      {text}
    </Badge>
  );
}

/**
 * The tag beside a printed limit whose row says `limit_source: "bodye_constant"` —
 * the compliance card's rows and the briefing's KPI rows. Nothing for any other
 * source: a limit with no tag is the workbook's, which is what both tables are
 * about. Those rows carry no lane; a BODYE-constant limit is only ever minted as a
 * `reference_data` record (`evidence.record_ref`), so that is its colour.
 */
export function BodyEConstantLimitTag({ limitSource, className }: {
  limitSource: unknown;
  className?: string;
}) {
  if (limitSource !== "bodye_constant") return null;
  return <SourceBadge lane="reference_data" limitSource="bodye_constant" className={className} />;
}
