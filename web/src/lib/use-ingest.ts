/**
 * Workbook ingestion, as one state machine owned by the shell.
 *
 * It used to live inside `FileUpload`, which is mounted in the sidebar — and
 * below 900px the sidebar is an off-canvas drawer. So the upload's own progress
 * belonged to a component the reader had to open a drawer to see, and a drop
 * was only possible on the ~240px target inside it.
 *
 * Lifting it here does three things the old shape could not:
 *
 *   1. **Anywhere can start one.** The window-wide drop target, a paste into
 *      the composer and the sidebar's own picker all call the same `accept`.
 *   2. **The progress outlives the view.** The hook lives in the shell, so the
 *      transfer is not interrupted by navigating, opening a thread, or closing
 *      the drawer it started in.
 *   3. **One writer.** Two concurrent uploads would race `onUploaded` and leave
 *      the shell pointing at whichever finished last, which is not necessarily
 *      the one the reader dropped last. A second file while one is in flight is
 *      refused, out loud.
 *
 * The machine ends at `uploaded`, not at `ready`: what follows is the graph
 * compile, which is the server's job and is polled from `GET
 * /files/graph-status`. Conflating the two would let this hook claim a workbook
 * was usable while its graph was still being built.
 */
"use client";
import { useCallback, useRef, useState } from "react";
import { uploadFile } from "@/lib/api";
import type { UploadResult } from "@/lib/types";
import { useI18n } from "@/lib/i18n";

/** The extensions the backend's importer accepts. */
export const WORKBOOK_EXTENSIONS = ["xlsx", "xlsm", "xls"] as const;

/** Is this a file the importer will even look at? Checked before any network. */
export function isWorkbook(file: File): boolean {
  // `split(".").pop()` on a name with NO dot returns the whole name, so a file
  // called literally `xlsx` used to pass the check and be sent to an importer
  // that would reject it. The dot has to be there.
  const dot = file.name.lastIndexOf(".");
  if (dot <= 0) return false;
  const ext = file.name.slice(dot + 1).toLowerCase();
  return (WORKBOOK_EXTENSIONS as readonly string[]).includes(ext);
}

/**
 * Does this drag carry files at all?
 *
 * A drag of selected text, a link, or an image from another tab also fires
 * `dragenter` on the window. Blanking the whole application behind a drop
 * overlay for a dragged word would be a worse bug than the one this fixes, so
 * the overlay is gated on the platform's own answer rather than on optimism.
 *
 * `DataTransfer.types` is the only thing readable during a drag — the file list
 * is deliberately empty until `drop`, so the extension cannot be checked yet.
 */
export function dragHasFiles(dt: DataTransfer | null): boolean {
  if (!dt) return false;
  // `types` is a DOMStringList in older engines: not an array, has `contains`.
  const types = dt.types as unknown as string[] & { contains?: (s: string) => boolean };
  if (typeof types?.contains === "function") return types.contains("Files");
  return Array.from(types ?? []).includes("Files");
}

export type IngestState =
  | { phase: "idle" }
  | {
      phase: "uploading";
      name: string;
      size: number;
      /** Percent transferred, or `null` when the transport cannot say.
       *
       *  `fetch` reports no upload-side progress — there is no
       *  upload `ProgressEvent` — so the simple path under the 8 MB threshold
       *  genuinely does not know. `null` is that fact; the view draws an
       *  indeterminate state rather than a `0` that looks stuck for the whole
       *  transfer, or a number nobody measured. */
      pct: number | null;
    }
  | { phase: "failed"; name: string; reason: string };

export interface Ingest {
  state: IngestState;
  /** True while a transfer holds the single writer slot. */
  busy: boolean;
  /** Start an upload. Safe to call from any surface. */
  accept: (file: File) => void;
  /** Clear a failure without starting anything. */
  dismiss: () => void;
}

export function useIngest(
  onUploaded: (result: UploadResult) => void,
  opts: { disabled?: boolean } = {},
): Ingest {
  const { t } = useI18n();
  const { disabled } = opts;
  const [state, setState] = useState<IngestState>({ phase: "idle" });

  // A ref, not the state value: `accept` must see the CURRENT phase without
  // being re-created on every progress tick, or every drop target in the tree
  // re-renders 100 times per upload.
  const busyRef = useRef(false);
  const busy = state.phase === "uploading";

  const accept = useCallback(
    (file: File) => {
      if (disabled) return;
      if (busyRef.current) {
        setState({
          phase: "failed",
          name: file.name,
          reason: t("ingest.oneAtATime"),
        });
        return;
      }
      if (!isWorkbook(file)) {
        setState({ phase: "failed", name: file.name, reason: t("upload.onlySupported") });
        return;
      }

      busyRef.current = true;
      setState({ phase: "uploading", name: file.name, size: file.size, pct: null });

      uploadFile(file, (pct) =>
        setState((s) => (s.phase === "uploading" ? { ...s, pct } : s)),
      )
        .then((result) => {
          setState({ phase: "idle" });
          onUploaded(result);
        })
        .catch((e: unknown) => {
          setState({
            phase: "failed",
            name: file.name,
            reason: e instanceof Error ? e.message : t("ingest.failed"),
          });
        })
        .finally(() => {
          busyRef.current = false;
        });
    },
    [disabled, onUploaded, t],
  );

  const dismiss = useCallback(() => {
    setState((s) => (s.phase === "failed" ? { phase: "idle" } : s));
  }, []);

  return { state, busy, accept, dismiss };
}
