/**
 * Surface 4 — Graph view.
 *
 * Three view modes:
 *  1. Derivation path (10–60 nodes) — input → KPI, layered with dagre
 *  2. Ego view (selected cell + k-hop neighbours)
 *  3. Sankey energy balance (gains vs losses vs demand)
 *
 * Client ceiling is ~300 nodes by design (§6.1). No WebGL.
 * Dark canvas scoped ONLY to this surface.
 *
 * The graph_view payload comes from GET /files/{id}/cell which returns
 * exactly the {nodes, edges} shape React Flow needs.
 */
"use client";
import { useEffect, useState } from "react";
import { getBriefing, getCell } from "@/lib/api";
import { X } from "lucide-react";
import { cn } from "@/lib/cn";
import { Spinner } from "@/components/ui";
import { detectLocale, translate, useI18n } from "@/lib/i18n";
import type { CellData } from "@/lib/types";

// React Flow is loaded lazily to avoid SSR issues with the DOM-dependent library
import dynamic from "next/dynamic";

const ReactFlowGraph = dynamic(() => import("./ReactFlowGraph"), {
  ssr: false,
  // The fallback renders BEFORE the lazy module — and therefore before any
  // component inside it that could call `useI18n` — so it genuinely cannot be
  // translated in place. `translate()` is the dictionary's own lookup without
  // the React context, and `detectLocale()` is the same detection the provider
  // uses. It was a hardcoded English sentence on a product whose default is
  // Spanish.
  loading: () => (
    <div className="flex h-full items-center justify-center gap-2 bg-(--graph-bg) text-base text-(--graph-muted)">
      <Spinner size="sm" className="border-(--graph-border) border-t-(--graph-accent)" />
      {translate(detectLocale(), "graph.loadingRenderer")}
    </div>
  ),
});

const SankeyDiagram = dynamic(() => import("./SankeyDiagram"), {
  ssr: false,
  loading: () => (
    <div className="flex h-full items-center justify-center gap-2 bg-surface-sunken text-base text-text-muted">
      <Spinner size="sm" />
      {translate(detectLocale(), "graph.loadingSankey")}
    </div>
  ),
});

type ViewMode = "dag" | "sankey";

interface GraphViewProps {
  fileId: string;
  cellData?: CellData | null;
  onCoordinateClick?: (coordinate: string) => void;
  onClose?: () => void;
}

export function GraphView({
  fileId,
  cellData,
  onCoordinateClick,
  onClose,
}: GraphViewProps) {
  const { t } = useI18n();
  const [mode, setMode] = useState<ViewMode>("dag");
  // Default derivation, fetched when the user lands here directly from the nav
  // with no cell selected: the briefing already knows the primary KPI's
  // coordinate, so "Graph view" always opens on something real, never an empty
  // canvas that tells the user to go elsewhere first (audit finding A5).
  const [seed, setSeed] = useState<CellData | null>(null);
  const [seedLoading, setSeedLoading] = useState(false);
  const [seedError, setSeedError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setSeedError(null);
    if (cellData?.graph_view?.nodes?.length) {
      setSeed(null);
      return;
    }
    setSeedLoading(true);
    (async () => {
      try {
        const b = await getBriefing(fileId);
        const coord = (b.data.kpis ?? []).find((k) => k.coordinate)?.coordinate;
        if (!coord) {
          if (!cancelled) setSeedError(t("graph.noSeed"));
          return;
        }
        const c = await getCell(fileId, coord);
        if (!cancelled) setSeed(c.data);
      } catch (e) {
        if (!cancelled) {
          setSeedError(e instanceof Error ? e.message : t("graph.seedFailed"));
        }
      } finally {
        if (!cancelled) setSeedLoading(false);
      }
    })();
    return () => { cancelled = true; };
  }, [fileId, cellData?.graph_view?.nodes?.length]);

  const graphData = cellData ?? seed;
  const hasGraph = !!(graphData?.graph_view?.nodes?.length);

  return (
    <div
      className="h-full flex flex-col bg-(--graph-bg) text-(--graph-text)"
    >
      {/* Graph toolbar */}
      <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-(--graph-border) bg-(--graph-node) px-3 py-2">
        <span className="text-xs font-bold uppercase tracking-widest text-(--graph-muted)">
          {t("graph.title")}
        </span>
        {cellData?.target && (
          <span className="mono text-(--graph-accent)">{cellData.target}</span>
        )}

        <div className="ml-auto flex items-center gap-1">
          <ModeButton active={mode === "dag"} onClick={() => setMode("dag")}>
            {t("graph.dag")}
          </ModeButton>
          <ModeButton active={mode === "sankey"} onClick={() => setMode("sankey")}>
            {t("graph.sankey")}
          </ModeButton>
          {onClose && (
            <button
              onClick={onClose}
              className="flex size-9 shrink-0 cursor-pointer items-center justify-center rounded-md border-0 bg-transparent text-(--graph-muted) outline-none hover:bg-(--graph-border) hover:text-(--graph-text) focus-visible:ring-2 focus-visible:ring-(--graph-accent)"
              aria-label={t("graph.close")}
            >
              <X size={17} strokeWidth={1.75} aria-hidden />
            </button>
          )}
        </div>
      </div>

      {/* Graph content */}
      <div className="flex-1 overflow-hidden relative">
        {mode === "dag" && hasGraph && (
          <ReactFlowGraph
            nodes={graphData!.graph_view!.nodes}
            edges={graphData!.graph_view!.edges}
            onCoordinateClick={onCoordinateClick}
          />
        )}
        {mode === "dag" && !hasGraph && !seedLoading && !seedError && (
          <EmptyGraphState message={t("graph.empty")} />
        )}
        {mode === "dag" && !hasGraph && seedLoading && (
          <div className="flex h-full items-center justify-center gap-2 text-base text-(--graph-muted)">
            {/* Was the fourth from-scratch spinner in the app, at the fourth
                distinct size. */}
            <Spinner size="xs" className="border-(--graph-border) border-t-(--graph-accent)" />
            {t("graph.loadingDefault")}
          </div>
        )}
        {mode === "dag" && !hasGraph && seedError && (
          <EmptyGraphState message={seedError} />
        )}
        {mode === "sankey" && (
          <SankeyDiagram fileId={fileId} onCoordinateClick={onCoordinateClick} />
        )}
      </div>

      {/* Node count legend */}
      {hasGraph && mode === "dag" && (
        <div className="tabular flex shrink-0 flex-wrap gap-4 border-t border-(--graph-border) px-2.5 py-1 text-2xs text-(--graph-muted)">
          <span>{t("graph.nodes", { n: graphData!.graph_view!.nodes.length })}</span>
          <span>{t("graph.edges", { n: graphData!.graph_view!.edges.length })}</span>
          <span className="ml-auto">{t("graph.ceiling")}</span>
        </div>
      )}
    </div>
  );
}

function ModeButton({
  active,
  onClick,
  children,
}: {
  active: boolean;
  onClick: () => void;
  children: React.ReactNode;
}) {
  return (
    <button
      onClick={onClick}
      // `aria-current`, matching the surface switcher: this is a choice among
      // siblings, not a tablist.
      aria-current={active ? "true" : undefined}
      className={cn(
        "min-h-9 cursor-pointer rounded-md border px-3 text-xs font-semibold",
        "transition-colors duration-(--motion-fast) ease-(--ease-out)",
        "outline-none focus-visible:ring-2 focus-visible:ring-(--graph-accent)",
        active
          ? "border-(--graph-accent) bg-(--graph-accent) text-(--graph-bg)"
          : "border-(--graph-border) bg-transparent text-(--graph-muted) hover:text-(--graph-text)",
      )}
    >
      {children}
    </button>
  );
}

function EmptyGraphState({ message }: { message: string }) {
  return (
    <div className="flex h-full items-center justify-center p-8 text-center text-base text-(--graph-muted)">
      {message}
    </div>
  );
}
