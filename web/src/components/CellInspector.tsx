/**
 * Surface 3 — Cell inspector.
 *
 * Opens from any citation (coordinate click) in the briefing or conversation.
 * Shows: coordinate · exact value · formula · named range · derivation chain.
 * Backed by GET /files/{id}/cell?coordinate=...&depth=6.
 *
 * Also contains the link to Surface 4 (Graph view).
 */
"use client";
import { useCallback, useEffect, useState } from "react";
import { getCell } from "@/lib/api";
import type { CellData, CellResponse, GraphNode } from "@/lib/types";
import { useI18n } from "@/lib/i18n";
import { ChevronRight, RotateCcw, Share2, Target, X } from "lucide-react";
import { cn } from "@/lib/cn";
import { formatCellValue as fmtCell } from "@/lib/format";
import type { Locale } from "@/lib/i18n";
import {
  Badge,
  Button,
  Card,
  Eyebrow,
  IconButton,
  Select,
  Skeleton,
  SkeletonRows,
} from "@/components/ui";
import { SourceBadge } from "./SourceBadge";
import { EvidenceTable } from "./EvidenceTable";

interface CellInspectorProps {
  fileId: string;
  coordinate: string;
  onClose?: () => void;
  onCoordinateClick?: (coordinate: string) => void;
  onOpenGraph?: (cellData: CellData) => void;
}

type InspectorState =
  | { phase: "loading" }
  | { phase: "ready"; response: CellResponse }
  | { phase: "error"; message: string };

export function CellInspector({
  fileId,
  coordinate,
  onClose,
  onCoordinateClick,
  onOpenGraph,
}: CellInspectorProps) {
  const { t } = useI18n();
  const [state, setState] = useState<InspectorState>({ phase: "loading" });
  const [depth, setDepth] = useState(6);
  const [expandedHops, setExpandedHops] = useState<Set<number>>(new Set());

  const load = useCallback(async () => {
    setState({ phase: "loading" });
    try {
      const resp = await getCell(fileId, coordinate, depth);
      setState({ phase: "ready", response: resp });
    } catch (e) {
      setState({
        phase: "error",
        message: e instanceof Error ? e.message : t("cell.loadFailed"),
      });
    }
  }, [fileId, coordinate, depth]);

  useEffect(() => { load(); }, [load]);

  // Provenance of THIS cell, taken from the response's own evidence refs (the
  // first ref for the target coordinate carries the real lane) — never a
  // hardcoded badge. Falls back to "file_graph" (a graph read) when unknown.
  const targetLane: import("@/lib/types").Lane =
    state.phase === "ready"
      ? (state.response.data.lane ??
        state.response.evidence.find((r) => r.coordinate === coordinate)?.lane ??
        "file_graph")
      : "file_graph";

  const toggleHop = (i: number) => {
    setExpandedHops((prev) => {
      const next = new Set(prev);
      next.has(i) ? next.delete(i) : next.add(i);
      return next;
    });
  };

  return (
    <div
      className="flex h-full flex-col bg-surface"
    >
      {/* Header */}
      <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-border bg-surface-raised px-4 py-2.5">
        <span className="mono min-w-0 truncate text-md font-bold text-foreground">
          {coordinate}
        </span>
        <SourceBadge lane={targetLane} />
        <div className="ml-auto flex items-center gap-1">
          {onOpenGraph && state.phase === "ready" && state.response.data?.graph_view && (
            <Button
              size="sm"
              variant="secondary"
              className="border-accent-border bg-accent-subtle text-accent hover:bg-accent-muted"
              onClick={() => onOpenGraph(state.response.data)}
            >
              <Share2 aria-hidden />
              {t("inspector.openGraph")}
            </Button>
          )}
          {onClose && (
            <IconButton size="sm" aria-label={t("inspector.close")} onClick={onClose}>
              {/* Was a 22x22 "x" glyph — the drawer's only way out. */}
              <X size={17} strokeWidth={1.75} aria-hidden />
            </IconButton>
          )}
        </div>
      </div>

      {/* Content */}
      <div className="flex-1 overflow-y-auto overscroll-contain p-4">
        {state.phase === "loading" && (
          <div aria-busy="true">
            <p role="status" className="m-0 mb-3 text-base text-text-muted">
              {t("inspector.loading", { coord: coordinate })}
            </p>
            <Skeleton className="mb-3 h-12 w-40" />
            <SkeletonRows rows={4} />
          </div>
        )}

        {state.phase === "error" && (
          <Card role="alert" level="flat" tone="fail" padding="sm" className="text-base text-(--status-fail)">
            {state.message}
            <br />
            <Button
              size="sm"
              variant="secondary"
              className="mt-2.5 border-(--status-fail-border) text-(--status-fail) hover:bg-(--status-fail-bg)"
              onClick={load}
            >
              <RotateCcw aria-hidden />
              {t("common.retry")}
            </Button>
          </Card>
        )}

        {state.phase === "ready" && (
          <CellDetail
            data={state.response.data}
            evidence={state.response.evidence ?? []}
            depth={depth}
            expandedHops={expandedHops}
            onToggleHop={toggleHop}
            onDepthChange={(d) => { setDepth(d); }}
            onCoordinateClick={onCoordinateClick}
          />
        )}
      </div>
    </div>
  );
}

// ── Cell detail ────────────────────────────────────────────────────────────────

/** A headline number rounded to the precision the workbook's units imply — a
 *  14-decimal double is false precision, not honesty (audit finding A21). The
 *  raw value stays reachable via the element's title. */
/** The APP's locale, not the browser's — see `lib/format`. */
function formatCellValue(v: unknown, locale: Locale): string {
  return fmtCell(v, locale);
}

function CellDetail({
  data,
  evidence,
  depth,
  expandedHops,
  onToggleHop,
  onDepthChange,
  onCoordinateClick,
}: {
  data: CellData;
  evidence: import("@/lib/types").EvidenceRef[];
  depth: number;
  expandedHops: Set<number>;
  onToggleHop: (i: number) => void;
  onDepthChange: (d: number) => void;
  onCoordinateClick?: (c: string) => void;
}) {
  const { t, locale } = useI18n();
  // `chain` is prose the backend already rendered; the structured hops it narrates
  // are the cone's nodes, ordered by dependency depth — target first, inputs last.
  const hops = [...(data.graph_view?.nodes ?? [])].sort((a, b) => a.depth - b.depth);

  return (
    <div className="flex flex-col gap-5">
      {/* Primary value — the single largest number anywhere in the app, and it
          should be: it is the one the reader opened this drawer to see. */}
      <div>
        <Label>{t("inspector.value")}</Label>
        <div
          className="tabular text-2xl font-bold leading-tight text-foreground"
          title={data.value != null ? String(data.value) : undefined}
        >
          {data.value != null ? formatCellValue(data.value, locale) : "—"}
        </div>
        {data.label && (
          <p className="m-0 mt-1 text-base text-text-secondary">{data.label}</p>
        )}
      </div>

      {/* Formula */}
      {data.formula && (
        <div>
          <Label>{t("inspector.formula")}</Label>
          <code className="mono block break-all rounded-md border border-border-subtle bg-surface-sunken px-3 py-2 text-foreground">
            {data.formula}
          </code>
        </div>
      )}

      {/* Stats */}
      {data.stats && Object.keys(data.stats).length > 0 && (
        <div>
          <Label>{t("inspector.graphStats")}</Label>
          <div className="flex flex-wrap gap-2">
            {Object.entries(data.stats).map(([k, v]) => (
              <div
                key={k}
                className="rounded-md border border-border-subtle bg-surface-sunken px-2.5 py-1 text-xs"
              >
                <span className="text-text-muted">{k}: </span>
                <span className="tabular font-semibold">{String(v)}</span>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Derivation chain */}
      {hops.length > 0 && (
        <div>
          <div
            className="mb-2 flex flex-wrap items-center gap-3"
          >
            <Label className="m-0">{t("inspector.derivationChain")}</Label>
            <div className="flex items-center gap-1.5">
              <label htmlFor="depth-select" className="text-xs text-text-muted">
                {t("inspector.depth")}
              </label>
              <Select
                id="depth-select"
                value={depth}
                onChange={(e) => onDepthChange(Number(e.target.value))}
                className="w-auto"
              >
                {[2, 4, 6, 8, 10, 12].map((d) => (
                  <option key={d} value={d}>{d}</option>
                ))}
              </Select>
            </div>
            {/* `.length`, because `[]` is truthy — this badge used to fire on
                every chain the backend had NOT truncated. And the numbers are
                the backend's own, not a depth borrowed from elsewhere. */}
            {data.truncated && data.truncated.length > 0 && (
              <Badge tone="warn" variant="quiet" size="sm">
                {t("inspector.truncatedAt", {
                  depth: data.truncated[0].depth,
                  shown: data.truncated.reduce((s, x) => s + x.shown, 0),
                  total: data.truncated.reduce((s, x) => s + x.total, 0),
                })}
              </Badge>
            )}
          </div>

          <div className="overflow-hidden rounded-lg border border-border">
            {hops.map((hop, i) => (
              <ChainHopRow
                key={i}
                hop={hop}
                index={i}
                isFirst={i === 0}
                expanded={expandedHops.has(i)}
                onToggle={() => onToggleHop(i)}
                onCoordinateClick={onCoordinateClick}
              />
            ))}
          </div>
        </div>
      )}

      {/* Direct inputs */}
      {data.inputs && data.inputs.length > 0 && (
        <div>
          {/* THE CELL'S COUNT, NOT THE LIST'S. `data.inputs` is capped by the
              backend; `stats.input_count` is what the graph actually holds, and
              it was already on screen two lines above as a raw
              `input_count: 32` chip while this label said "(25)". A reader who
              counts the rows and gets a different number is right to distrust
              both. */}
          <Label>
            {t("inspector.directInputs", {
              n: data.stats?.input_count ?? data.inputs.length,
            })}
          </Label>
          {data.stats?.input_count != null &&
            data.stats.input_count > data.inputs.length && (
              <p className="m-0 mb-1 text-2xs text-text-muted">
                {t("inspector.inputsSample", {
                  shown: data.inputs.length,
                  total: data.stats.input_count,
                })}
              </p>
            )}
          <div className="flex flex-col gap-1">
            {data.inputs.map((inp, i) => (
              <InputRow
                key={i}
                inp={inp}
                onCoordinateClick={onCoordinateClick}
              />
            ))}
          </div>
        </div>
      )}

      {/* Evidence */}
      {evidence.length > 0 && (
        <EvidenceTable refs={evidence} onCoordinateClick={onCoordinateClick} />
      )}
    </div>
  );
}

function ChainHopRow({
  hop,
  index,
  isFirst,
  expanded,
  onToggle,
  onCoordinateClick,
}: {
  hop: GraphNode;
  index: number;
  isFirst: boolean;
  expanded: boolean;
  onToggle: () => void;
  onCoordinateClick?: (c: string) => void;
}) {
  const { t } = useI18n();
  return (
    <div
      className={cn(
        "px-3 py-2",
        !isFirst && "border-t border-border-subtle",
        index === 0 ? "bg-accent-subtle" : "bg-surface",
      )}
    >
      <div className="flex items-center gap-2">
        <span className="w-6 shrink-0 text-center text-2xs text-text-muted">
          {/* Was "▶" for the target and "↑{depth}" for each hop above it — two
              glyphs doing one job. The target keeps an icon; the hops keep the
              number, which is the part that carries information. */}
          {index === 0 ? (
            <Target size={12} strokeWidth={2} aria-hidden className="inline" />
          ) : (
            <span className="tabular">{hop.depth}</span>
          )}
        </span>

        {hop.coordinate && onCoordinateClick ? (
          <button
            onClick={() => onCoordinateClick(hop.coordinate)}
            className={cn(
              "mono shrink-0 cursor-pointer border-0 bg-transparent p-0 text-accent",
              "underline decoration-dotted underline-offset-2",
              "hover:text-(--accent-hover) focus-ring",
              index === 0 && "font-bold",
            )}
            title={t("inspector.inspect", { coord: hop.coordinate })}
          >
            {hop.coordinate}
          </button>
        ) : (
          <span className={cn("mono shrink-0", index === 0 && "font-bold")}>
            {hop.coordinate ?? "—"}
          </span>
        )}

        {hop.label && (
          <span className="min-w-0 flex-1 truncate text-sm text-text-secondary">{hop.label}</span>
        )}

        <span className="tabular ml-auto shrink-0 text-base font-semibold text-foreground">
          {hop.value != null ? String(hop.value) : "—"}
        </span>

        {hop.formula && (
          <button
            onClick={onToggle}
            className="flex size-7 shrink-0 cursor-pointer items-center justify-center rounded border-0 bg-transparent text-text-muted hover:bg-surface-sunken hover:text-foreground focus-ring"
            aria-expanded={expanded}
            aria-label={expanded ? t("conv.hideFormula") : t("conv.showFormula")}
          >
            <ChevronRight
              size={13}
              strokeWidth={2}
              aria-hidden
              className={cn(
                "transition-transform duration-(--motion-fast) ease-(--ease-out)",
                expanded && "rotate-90",
              )}
            />
          </button>
        )}
      </div>

      {expanded && hop.formula && (
        <code className="mono ml-8 mt-1.5 block break-all rounded-md bg-surface-sunken px-2 py-1.5 text-text-secondary">
          {hop.formula}
        </code>
      )}
    </div>
  );
}

function InputRow({
  inp,
  onCoordinateClick,
}: {
  inp: GraphNode;
  onCoordinateClick?: (c: string) => void;
}) {
  const { t } = useI18n();
  return (
    <div
      className="flex min-h-9 items-center gap-2 rounded-md border border-border-subtle bg-surface-raised px-2 py-1 text-sm"
    >
      {inp.coordinate && onCoordinateClick ? (
        <button
          onClick={() => onCoordinateClick(inp.coordinate)}
          className="mono shrink-0 cursor-pointer border-0 bg-transparent p-0 text-accent underline decoration-dotted underline-offset-2 hover:text-(--accent-hover) focus-ring"
          title={t("inspector.inspect", { coord: inp.coordinate })}
        >
          {inp.coordinate}
        </button>
      ) : (
        <span className="mono shrink-0">{inp.coordinate ?? "—"}</span>
      )}
      {inp.label && (
        <span className="min-w-0 flex-1 truncate text-text-secondary">{inp.label}</span>
      )}
      <span className="tabular ml-auto shrink-0 font-semibold text-foreground">
        {inp.value != null ? String(inp.value) : "—"}
      </span>
    </div>
  );
}

/** The section eyebrow. One of the 24 uppercase micro-labels the app had, each
 *  guessing its own size, weight and tracking; this one now defers to the
 *  primitive. */
function Label({
  children,
  className,
}: {
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <Eyebrow className={cn("mb-1.5", className)}>{children}</Eyebrow>
  );
}
