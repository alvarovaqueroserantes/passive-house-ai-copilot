/**
 * "Answer sources" — how much of this answer rests on the user's own workbook
 * and how much on the BODYE corpus, kept visibly apart.
 *
 * Moved verbatim out of components/Conversation.tsx (R3/W2).
 */
"use client";
import { useI18n } from "@/lib/i18n";
import type { EvidenceRef, Lane } from "@/lib/types";
import { SourceBadge } from "../SourceBadge";
import { isBrainA, isBrainB, isBodyEConstantLimit, isProjectContext, LANE_LABELS } from "@/lib/lanes";

// ── Lane summary ──────────────────────────────────────────────────────────────

/**
 * `lanes` is a count per lane and nothing else, so a Passive House constant the
 * platform applied — minted in `reference_data` — was counted as "BODYE data" under
 * "From BODYE knowledge base". `ledger` is the list those counts were built from
 * (`brain.py` counts `final_ledger`, `laneCountsFromLedger` the persisted one), so
 * the constants it holds are taken out of their lane's count and shown on their
 * own. Without a ledger the counts render as before.
 */
export function LaneSummary({
  lanes,
  ledger = [],
}: {
  lanes: Record<string, number>;
  ledger?: EvidenceRef[];
}) {
  const { t } = useI18n();
  const constantsIn: Record<string, number> = {};
  for (const ref of ledger) {
    if (!isBodyEConstantLimit(ref)) continue;
    const lane = ref.lane || "unknown";
    constantsIn[lane] = (constantsIn[lane] ?? 0) + 1;
  }
  // Never more constants than the lane count says: the count is the record.
  const bodyEConstants = Object.entries(constantsIn)
    .map(([lane, n]): [string, number] => [lane, Math.min(n, lanes[lane] ?? 0)])
    .filter(([, v]) => v > 0);
  const entries = Object.entries(lanes)
    .map(([lane, n]): [string, number] => [lane, n - Math.min(n, constantsIn[lane] ?? 0)])
    .filter(([, v]) => v > 0);
  if (entries.length === 0 && bodyEConstants.length === 0) return null;

  const brainA = entries.filter(([lane]) => isBrainA(lane));
  const brainB = entries.filter(([lane]) => isBrainB(lane));
  const projectContext = entries.filter(([lane]) => isProjectContext(lane));

  // The divider separates the workbook from what is not the workbook.
  const hasBoth = brainA.length > 0 && (brainB.length > 0 || bodyEConstants.length > 0);

  return (
    <div
      className="mt-3 pt-2 border-t border-border-subtle flex items-center gap-2 flex-wrap"
      aria-label={t("conv.answersources")}
    >
      {brainA.length > 0 && (
        <span
          style={{
            display: "inline-flex",
            alignItems: "center",
            gap: "4px",
            padding: "3px 8px 3px 6px",
            borderRadius: "4px",
            background: "var(--lane-file-exact-bg)",
            border: "1px solid var(--col-accent-border)",
          }}
          aria-label={t("conv.fromFile")}
        >
          <span
            style={{
              fontSize: "0.65rem",
              fontWeight: 700,
              color: "var(--lane-file-graph)",
              letterSpacing: "0.06em",
              textTransform: "uppercase",
              marginRight: "2px",
            }}
          >
            {t("conv.yourFile")}
          </span>
          {brainA.map(([lane, count]) => (
            <SourceBadge
              key={lane}
              lane={lane as import("@/lib/types").Lane}
              label={`${count} ${LANE_LABELS[lane] ?? lane}`}
            />
          ))}
        </span>
      )}

      {hasBoth && (
        <span
          aria-hidden
          style={{
            color: "var(--col-border-strong)",
            fontSize: "0.9rem",
            lineHeight: 1,
          }}
        >
          |
        </span>
      )}

      {brainB.length > 0 && (
        <span
          style={{
            display: "inline-flex",
            alignItems: "center",
            gap: "4px",
            padding: "3px 8px 3px 6px",
            borderRadius: "4px",
            background: "var(--lane-corpus-bg)",
            border: "1px solid var(--lane-corpus-border)",
          }}
          aria-label={t("conv.fromPhi")}
        >
          <span
            style={{
              fontSize: "0.65rem",
              fontWeight: 700,
              color: "var(--lane-corpus)",
              letterSpacing: "0.06em",
              textTransform: "uppercase",
              marginRight: "2px",
            }}
          >
            {t("conv.bodyEKnowledge")}
          </span>
          {brainB.map(([lane, count]) => (
            <SourceBadge
              key={lane}
              lane={lane as import("@/lib/types").Lane}
              label={`${count} ${LANE_LABELS[lane] ?? lane}`}
            />
          ))}
        </span>
      )}

      {bodyEConstants.length > 0 && (
        <span
          style={{
            display: "inline-flex",
            alignItems: "center",
            gap: "4px",
            padding: "3px 8px 3px 6px",
            borderRadius: "4px",
            background: "var(--lane-reference-bg)",
            border: "1px solid var(--lane-reference)",
          }}
          aria-label={t("publication.limit.bodye_constant")}
          title={t("publication.limit.bodye_constant")}
        >
          <span
            style={{
              fontSize: "0.65rem",
              fontWeight: 700,
              color: "var(--lane-reference)",
              letterSpacing: "0.06em",
              textTransform: "uppercase",
              marginRight: "2px",
            }}
          >
            {t("evidence.bodyEConstant.group")}
          </span>
          {bodyEConstants.map(([lane, count]) => (
            <SourceBadge
              key={lane}
              lane={lane as Lane}
              limitSource="bodye_constant"
              label={`${count} ${t("evidence.bodyEConstant.badge")}`}
            />
          ))}
        </span>
      )}

      {projectContext.length > 0 && (
        <span
          style={{
            display: "inline-flex",
            alignItems: "center",
            gap: "4px",
            padding: "3px 8px 3px 6px",
            borderRadius: "4px",
            background: "var(--lane-context-bg)",
            border: "1px solid var(--lane-context)",
          }}
          aria-label={t("conv.fromProjectContext")}
        >
          <span
            style={{
              fontSize: "0.65rem",
              fontWeight: 700,
              color: "var(--lane-context)",
              letterSpacing: "0.06em",
              textTransform: "uppercase",
              marginRight: "2px",
            }}
          >
            {t("conv.projectContext")}
          </span>
          {projectContext.map(([lane, count]) => (
            <SourceBadge
              key={lane}
              lane={lane as import("@/lib/types").Lane}
              label={`${count} ${LANE_LABELS[lane] ?? lane}`}
            />
          ))}
        </span>
      )}
    </div>
  );
}
