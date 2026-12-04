/**
 * The right rail, generalised.
 *
 * It was the cell inspector and only the cell inspector: a 360px column that
 * could show one thing, opened by one gesture (clicking a coordinate). Every
 * other artefact this platform produces — a KPI breakdown, a recalculation, a
 * compliance table, a passage list — could only ever be read inside the
 * conversation, in a 30rem scroll box, in the middle of the thread, competing
 * with the answer it belongs to.
 *
 * That is the wrong shape for what these are. A recalculated KPI table is not a
 * message; it is a document the reader wants BESIDE the answer while they read
 * it, and still there when they scroll on. So the rail now takes any of them.
 *
 * What it deliberately does NOT do:
 *
 *   - It does not become a second conversation. One item at a time, replaced by
 *     the next. A stack of pinned artefacts is a different product.
 *   - It does not re-fetch. A tool card in the rail renders the SAME `card` and
 *     `data` the turn already received. Re-running a tool to fill a panel would
 *     be a second, unbudgeted call whose result could differ from the answer
 *     the reader is looking at — which is the one thing this platform must
 *     never do.
 *
 * The cell branch keeps the exact `Cell inspector: {coord}` accessible name the
 * smoke suite matches on.
 */
"use client";
import { X } from "lucide-react";
import type { CellData } from "@/lib/types";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/cn";
import { CellInspector } from "@/components/CellInspector";
import { ToolResultView } from "@/components/ToolResultView";

export type RailItem =
  /** A workbook cell, opened by clicking a coordinate anywhere in the app. */
  | { kind: "cell"; coordinate: string }
  /**
   * A tool result, opened from its card in the conversation.
   *
   * `card` and `data` are carried by value, exactly as the turn received them.
   * `id` identifies the originating call so re-opening the same one is a no-op
   * rather than a flicker.
   */
  | { kind: "tool"; id: string; title: string; card: unknown; data: unknown };

export interface RailProps {
  item: RailItem;
  /** Needed only by the cell branch; a tool card renders from what it carries. */
  fileId?: string;
  onClose: () => void;
  onCoordinateClick: (coordinate: string) => void;
  onOpenGraph: (cellData: CellData) => void;
}

export function Rail({ item, fileId, onClose, onCoordinateClick, onOpenGraph }: RailProps) {
  const { t } = useI18n();

  if (item.kind === "cell") {
    // `CellInspector` owns its own header and close button; the wrapper adds
    // nothing so the panel does not grow two of each.
    if (!fileId) return null;
    return (
      <CellInspector
        fileId={fileId}
        coordinate={item.coordinate}
        onClose={onClose}
        onCoordinateClick={onCoordinateClick}
        onOpenGraph={onOpenGraph}
      />
    );
  }

  return (
    <div className="flex h-full flex-col">
      <header className="flex shrink-0 items-center gap-2 border-b border-border px-3 py-2.5">
        <h2 className="m-0 min-w-0 flex-1 truncate text-sm font-semibold text-foreground">
          {item.title}
        </h2>
        <button
          type="button"
          onClick={onClose}
          aria-label={t("rail.close")}
          className={cn(
            "grid size-8 shrink-0 place-items-center rounded-md text-text-muted",
            "hover:bg-surface-sunken hover:text-foreground",
            "focus-ring",
          )}
        >
          <X size={16} strokeWidth={1.5} aria-hidden />
        </button>
      </header>
      <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-3 py-3">
        <ToolResultView
          card={item.card}
          data={item.data}
          onCoordinateClick={onCoordinateClick}
        />
      </div>
    </div>
  );
}

/** The rail's accessible name, per kind. */
export function railLabel(item: RailItem): string {
  // The cell branch's wording is a contract with the smoke suite, which matches
  // `Cell inspector: {coord}` exactly. It is intentionally not translated —
  // it never was, and changing it here would break the locator silently.
  return item.kind === "cell"
    ? `Cell inspector: ${item.coordinate}`
    : item.title;
}
