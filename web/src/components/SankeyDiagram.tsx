/**
 * Energy-balance Sankey — the annual heating balance of the loaded workbook.
 *
 * Every flow is a cell in the user's file, fetched from GET /files/{id}/energy-balance;
 * the one derived quantity (unusable gains) arrives with a computed ref naming its
 * inputs. If the backend cannot find the balance in this workbook, this renders the
 * reason — a Sankey of plausible-looking invented flows is indistinguishable from a
 * real one, which makes it the most dangerous chart in the product to fake.
 */
"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { getEnergyBalance } from "@/lib/api";
import type { EnergyBalanceData, EvidenceRef } from "@/lib/types";
import { useI18n } from "@/lib/i18n";
import { SourceBadge } from "./SourceBadge";
import { formatCount, formatFixed } from "@/lib/format";

interface SankeyDiagramProps {
  fileId: string;
  onCoordinateClick?: (coordinate: string) => void;
}

interface LaidOutNode {
  key: string;
  label: string;
  value: number;
  coordinate: string | null;
  ref?: EvidenceRef;
  x0: number; x1: number; y0: number; y1: number;
}

interface LaidOutLink {
  path: string;
  width: number;
  value: number;
  color: string;
}

const NODE_WIDTH = 16;
const NODE_PADDING = 14;

// Node keys are the backend's own stable vocabulary (ai-svc/app/energy_balance.py
// TERMS/LABELS): anything with "losses" is a loss path, anything with "gains" is a
// gain path, "heating_demand" is the delivered heat. Classifying on those exact
// substrings is deterministic, not a guess about the workbook's content.
type FlowClass = "loss" | "gain" | "delivered" | "other";

function classifyNodeKey(key: string): FlowClass {
  if (/losses/.test(key)) return "loss";
  if (/gains/.test(key)) return "gain";
  if (key === "heating_demand") return "delivered";
  return "other";
}

/** Link colour by the flow it carries: gains green, losses red, delivered heat
 *  accent — the same semantic trio as the KPI table, on the graph canvas. */
function linkColor(sourceKey: string | undefined, targetKey: string | undefined): string {
  const t = classifyNodeKey(targetKey ?? "");
  const s = classifyNodeKey(sourceKey ?? "");
  if (t === "loss") return "var(--col-graph-fail)";
  if (s === "gain") return "var(--col-graph-pass)";
  return "var(--col-graph-accent)";
}

export default function SankeyDiagram({ fileId, onCoordinateClick }: SankeyDiagramProps) {
  const { t, locale } = useI18n();
  const [balance, setBalance] = useState<EnergyBalanceData | null>(null);
  const [refs, setRefs] = useState<Record<string, EvidenceRef>>({});
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [size, setSize] = useState({ w: 720, h: 420 });
  const [nodes, setNodes] = useState<LaidOutNode[]>([]);
  const [links, setLinks] = useState<LaidOutLink[]>([]);
  const [focusedKey, setFocusedKey] = useState<string | null>(null);
  const wrapRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    getEnergyBalance(fileId)
      .then((res) => {
        if (cancelled) return;
        setBalance(res.data);
        setRefs(Object.fromEntries(res.evidence.map((r) => [r.ref_id, r])));
      })
      .catch((e: Error) => !cancelled && setError(e.message))
      .finally(() => !cancelled && setLoading(false));
    return () => { cancelled = true; };
  }, [fileId]);

  useEffect(() => {
    const el = wrapRef.current;
    if (!el) return;
    const ro = new ResizeObserver(([entry]) => {
      const { width, height } = entry.contentRect;
      if (width > 0 && height > 0) setSize({ w: width, h: Math.max(320, height) });
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const layout = useCallback(async () => {
    if (!balance) return;
    const { sankey, sankeyLinkHorizontal, sankeyJustify } = await import("d3-sankey");

    type N = { key: string; label: string; coordinate: string | null; ref_id: string };
    type L = { source: number; target: number; value: number };

    const index = new Map(balance.nodes.map((n, i) => [n.key, i]));
    const graph = {
      nodes: balance.nodes.map((n) => ({
        key: n.key, label: n.label, coordinate: n.coordinate, ref_id: n.ref_id,
      })),
      links: balance.links
        .filter((l) => l.value > 0)
        .map((l) => ({
          source: index.get(l.source) ?? 0,
          target: index.get(l.target) ?? 0,
          value: l.value,
        })),
    };

    const generator = sankey<N, L>()
      .nodeWidth(NODE_WIDTH)
      .nodePadding(NODE_PADDING)
      .nodeAlign(sankeyJustify)
      .extent([[8, 8], [size.w - 8, size.h - 8]]);

    const laid = generator({
      nodes: graph.nodes.map((n) => ({ ...n })),
      links: graph.links.map((l) => ({ ...l })),
    });

    const pathOf = sankeyLinkHorizontal();
    setNodes(
      laid.nodes.map((n) => {
        const src = balance.nodes.find((b) => b.key === n.key);
        return {
          key: n.key,
          label: n.label,
          value: src?.value ?? 0,
          coordinate: n.coordinate,
          ref: refs[n.ref_id],
          x0: n.x0 ?? 0, x1: n.x1 ?? 0, y0: n.y0 ?? 0, y1: n.y1 ?? 0,
        };
      }),
    );
    setLinks(
      laid.links.map((l) => ({
        path: pathOf(l) ?? "",
        width: Math.max(1, l.width ?? 1),
        value: l.value,
        // d3-sankey hands back node objects on each link after layout.
        color: linkColor(
          (l.source as { key?: string } | undefined)?.key,
          (l.target as { key?: string } | undefined)?.key,
        ),
      })),
    );
  }, [balance, size.w, size.h, refs]);

  useEffect(() => { void layout(); }, [layout]);

  // `formatCount`, not a local rule: `undefined` here meant the BROWSER's
  // locale, so an English page on a Spanish machine printed `1.234` for a
  // thousand while the sentence around it said 1,234.
  const fmt = (v: number) => formatCount(v, locale);

  return (
    <div
      ref={wrapRef}
      className="h-full p-4 bg-(--graph-bg) overflow-auto"
    >
      <p className="mt-0 mx-0 mb-1 text-xs text-(--graph-muted) uppercase tracking-widest">
        {t("sankey.title")}
      </p>

      {loading && (
        <p className="text-sm text-(--graph-muted)">
          {t("sankey.loading")}
        </p>
      )}

      {error && (
        <p role="alert" className="text-sm text-(--status-fail) max-w-[48ch]">
          {error}
        </p>
      )}

      {balance && (
        <>
          <p className="mt-0 mx-0 mb-3 text-xs text-(--graph-muted) tabular">
            {t("sankey.losses", { n: fmt(balance.totals.losses), unit: balance.unit })} ·{" "}
            {t("sankey.usableGains", { n: fmt(balance.totals.usable_gains) })} +{" "}
            {t("sankey.delivered", { n: fmt(balance.totals.heating_demand) })} · η ={" "}
            {formatFixed(balance.totals.utilisation_factor, locale, 3)} · TFA{" "}
            {balance.totals.treated_floor_area} m² · {balance.basis}
          </p>

          <svg
            width={size.w}
            height={size.h}
            role="img"
            aria-label={t("graph.sankeyAria")}
            className="block"
          >
            <g>
              {links.map((l, i) => (
                <path
                  key={i}
                  d={l.path}
                  fill="none"
                  stroke={l.color}
                  strokeOpacity={0.4}
                  strokeWidth={l.width}
                >
                  <title>{`${fmt(l.value)} ${balance.unit}`}</title>
                </path>
              ))}
            </g>
            <g>
              {nodes.map((n) => {
                const rightSide = n.x0 > size.w / 2;
                return (
                  <g
                    key={n.key}
                    onClick={() => n.coordinate && onCoordinateClick?.(n.coordinate)}
                    onKeyDown={(e) => {
                      if (n.coordinate && (e.key === "Enter" || e.key === " ")) {
                        e.preventDefault();
                        onCoordinateClick?.(n.coordinate);
                      }
                    }}
                    onFocus={() => setFocusedKey(n.key)}
                    onBlur={() => setFocusedKey((k) => (k === n.key ? null : k))}
                    style={{ cursor: n.coordinate ? "pointer" : "default", outline: "none" }}
                    tabIndex={n.coordinate ? 0 : -1}
                    role={n.coordinate ? "button" : undefined}
                    aria-label={n.coordinate
                      ? `${n.label}, ${fmt(n.value)} ${balance.unit}, open ${n.coordinate}`
                      : `${n.label}, ${fmt(n.value)} ${balance.unit}`}
                  >
                    <rect
                      x={n.x0} y={n.y0}
                      width={n.x1 - n.x0} height={Math.max(1, n.y1 - n.y0)}
                      rx={2}
                      fill="var(--col-graph-node)"
                      stroke={focusedKey === n.key ? "var(--col-graph-accent)" : "none"}
                      strokeWidth={1.5}
                    />
                    <text
                      x={rightSide ? n.x0 - 8 : n.x1 + 8}
                      y={(n.y0 + n.y1) / 2}
                      dy="0.35em"
                      textAnchor={rightSide ? "end" : "start"}
                      fill="var(--col-graph-text)"
                      fontSize={11}
                      className="tabular"
                    >
                      {n.label} {fmt(n.value)}
                      <tspan fill="var(--col-graph-muted)"> {balance.unit}</tspan>
                    </text>
                  </g>
                );
              })}
            </g>
          </svg>

          <ul className="list-none p-0 mt-3 mx-0 mb-0 flex flex-wrap gap-2">
            {nodes.filter((n) => n.ref).map((n) => (
              <li key={n.key} className="text-2xs text-(--graph-muted)">
                <SourceBadge lane={n.ref!.lane} />{" "}
                {n.coordinate ?? n.ref!.method}
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  );
}
