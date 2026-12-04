/**
 * React Flow DAG renderer with dagre layered layout.
 *
 * The backend emits the derivation cone in its own vocabulary — nodes keyed by
 * `coordinate`, edges as `{from, to}` where `from` feeds `to`. React Flow wants
 * `{id, position, data}` and `{id, source, target}`. That translation happens here
 * and nowhere else, so the wire types stay a faithful mirror of the Python.
 *
 * Layout is top-down (`rankdir: TB`) because `from → to` is the direction of
 * calculation: inputs land at the top, the KPI at the bottom, and vertical position
 * means dependency depth. A force layout would destroy exactly that meaning.
 *
 * Dark canvas — scoped to the graph surface only. Node ceiling ~300 by design.
 */
"use client";
import { useEffect, useMemo } from "react";
import {
  Background,
  Controls,
  Handle,
  MiniMap,
  Position,
  ReactFlow,
  useEdgesState,
  useNodesState,
  type Edge,
  type Node,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import dagre from "dagre";
import type { GraphEdge, GraphNode } from "@/lib/types";
import { useI18n } from "@/lib/i18n";
import type { Locale } from "@/lib/i18n";
import { bcp47 } from "@/lib/format";

const NODE_WIDTH = 210;
const NODE_HEIGHT = 68;

/** §4.6 caps every client view; a larger cone is truncated rather than drawn. */
export const NODE_CEILING = 300;

interface PhppNodeData extends Record<string, unknown> {
  coordinate: string;
  label: string | null;
  value: unknown;
  formula: string | null;
  namedRange: string | null;
  isTarget: boolean;
  onCoordinateClick?: (c: string) => void;
}

type PhppFlowNode = Node<PhppNodeData, "phppNode">;

/** The APP's locale, not the browser's — see `lib/format`. */
function formatValue(value: unknown, locale: Locale): string | null {
  if (value == null || value === "") return null;
  if (typeof value === "number") {
    return Number.isInteger(value)
      ? value.toLocaleString(bcp47(locale))
      : value.toLocaleString(bcp47(locale), { maximumFractionDigits: 3 });
  }
  return String(value);
}

function toFlow(
  nodes: GraphNode[],
  edges: GraphEdge[],
  onCoordinateClick?: (c: string) => void,
): { nodes: PhppFlowNode[]; edges: Edge[] } {
  // Keep the shallowest nodes first: the cone is ordered target → inputs by
  // depth, so a raw slice(0, 300) would drop the most relevant deep inputs on a
  // large cone. Sorting by depth keeps the near-derivation intact under the cap.
  const kept = [...nodes].sort((a, b) => a.depth - b.depth).slice(0, NODE_CEILING);
  const ids = new Set(kept.map((n) => n.coordinate));

  const g = new dagre.graphlib.Graph();
  g.setDefaultEdgeLabel(() => ({}));
  g.setGraph({ rankdir: "TB", nodesep: 32, ranksep: 64 });
  for (const n of kept) g.setNode(n.coordinate, { width: NODE_WIDTH, height: NODE_HEIGHT });

  const liveEdges = edges.filter((e) => ids.has(e.from) && ids.has(e.to));
  for (const e of liveEdges) g.setEdge(e.from, e.to);
  dagre.layout(g);

  return {
    nodes: kept.map((n) => {
      const pos = g.node(n.coordinate);
      return {
        id: n.coordinate,
        type: "phppNode" as const,
        position: {
          x: (pos?.x ?? 0) - NODE_WIDTH / 2,
          y: (pos?.y ?? 0) - NODE_HEIGHT / 2,
        },
        data: {
          coordinate: n.coordinate,
          label: n.label,
          value: n.value,
          formula: n.formula,
          namedRange: n.named_range,
          isTarget: n.depth === 0,
          onCoordinateClick,
        },
      };
    }),
    edges: liveEdges.map((e) => ({
      id: `${e.from}->${e.to}`,
      source: e.from,
      target: e.to,
      style: { stroke: "var(--col-graph-border)", strokeWidth: 1.5 },
      animated: false,
    })),
  };
}

// ── Custom node ───────────────────────────────────────────────────────────────

function PhppNode({ data }: { data: PhppNodeData }) {
  const { locale } = useI18n();
  const shown = formatValue(data.value, locale);
  const clickable = Boolean(data.onCoordinateClick);
  const open = () => data.onCoordinateClick?.(data.coordinate);

  return (
    <>
      <Handle type="target" position={Position.Top} style={{ background: "var(--col-graph-border)" }} />
      <div
        style={{
          background: data.isTarget ? "var(--col-graph-accent)" : "var(--col-graph-node)",
          border: `1px solid ${data.isTarget ? "var(--col-graph-accent)" : "var(--col-graph-border)"}`,
          borderRadius: "6px",
          padding: "6px 10px",
          width: `${NODE_WIDTH}px`,
          cursor: clickable ? "pointer" : "default",
        }}
        onClick={open}
        onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") open(); }}
        role={clickable ? "button" : undefined}
        tabIndex={clickable ? 0 : undefined}
        aria-label={`Cell ${data.coordinate}${shown ? `, value ${shown}` : ""}`}
      >
        <div style={{
          fontFamily: "var(--font-mono)", fontSize: "0.72rem", fontWeight: 700,
          color: data.isTarget ? "var(--col-text-inverse)" : "var(--col-graph-accent)",
          overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap",
        }}>
          {data.coordinate}
        </div>
        {(data.label ?? data.namedRange) && (
          <div style={{
            fontSize: "0.68rem",
            color: data.isTarget ? "var(--col-text-inverse)" : "var(--col-graph-muted)",
            opacity: data.isTarget ? 0.85 : 1,
            overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap",
          }}>
            {data.label ?? data.namedRange}
          </div>
        )}
        {shown && (
          <div style={{
            fontSize: "0.78rem", fontWeight: 600,
            color: data.isTarget ? "var(--col-text-inverse)" : "var(--col-graph-text)",
            fontVariantNumeric: "tabular-nums",
          }}>
            {shown}
          </div>
        )}
      </div>
      <Handle type="source" position={Position.Bottom} style={{ background: "var(--col-graph-border)" }} />
    </>
  );
}

const nodeTypes = { phppNode: PhppNode };

// ── Main component ─────────────────────────────────────────────────────────────

interface ReactFlowGraphProps {
  nodes: GraphNode[];
  edges: GraphEdge[];
  onCoordinateClick?: (coordinate: string) => void;
}

export default function ReactFlowGraph({
  nodes: rawNodes,
  edges: rawEdges,
  onCoordinateClick,
}: ReactFlowGraphProps) {
  // This file did not import the dictionary at all until F5; its two
  // reader-facing strings were English on a product whose default is Spanish.
  const { t } = useI18n();
  const laid = useMemo(
    () => toFlow(rawNodes, rawEdges, onCoordinateClick),
    [rawNodes, rawEdges, onCoordinateClick],
  );

  const [nodes, setNodes, onNodesChange] = useNodesState<PhppFlowNode>(laid.nodes);
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>(laid.edges);

  // useNodesState seeds once; without this the canvas keeps the first cell's cone
  // when the user inspects a different number.
  useEffect(() => {
    setNodes(laid.nodes);
    setEdges(laid.edges);
  }, [laid, setNodes, setEdges]);

  const truncated = rawNodes.length > NODE_CEILING;

  return (
    <div className="relative h-full w-full bg-(--graph-bg)">
      {truncated && (
        // This file did not import `useI18n` at all, so its two reader-facing
        // strings — this notice and the graph's own aria-label — were permanently
        // English regardless of locale.
        <p className="absolute left-2 top-2 z-(--z-sidebar) m-0 rounded-md bg-(--graph-node)/90 px-2 py-1 text-2xs text-(--graph-muted)">
          {t("graph.truncatedNotice", { shown: NODE_CEILING, total: rawNodes.length })}
        </p>
      )}
      <ReactFlow
        nodes={nodes}
        edges={edges}
        onNodesChange={onNodesChange}
        onEdgesChange={onEdgesChange}
        nodeTypes={nodeTypes}
        fitView
        fitViewOptions={{ padding: 0.2 }}
        minZoom={0.2}
        maxZoom={3}
        proOptions={{ hideAttribution: true }}
        style={{ background: "var(--graph-bg)" }}
        aria-label={t("graph.derivationAria")}
      >
        <Background color="var(--graph-border)" gap={24} size={1} style={{ opacity: 0.3 }} />
        <Controls style={{ background: "var(--graph-node)", border: "1px solid var(--graph-border)" }} />
        <MiniMap
          style={{ background: "var(--graph-node)" }}
          nodeColor="var(--graph-accent)"
          // Was `rgba(0,0,0,0.5)` — the one raw colour literal in the whole app,
          // bypassing the token system the design doc says every colour goes
          // through. `--scrim` is the token that already means "a wash over
          // content", and it follows the theme.
          maskColor="var(--scrim)"
        />
      </ReactFlow>
    </div>
  );
}
