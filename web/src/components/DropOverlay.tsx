/**
 * Drop a workbook anywhere in the window.
 *
 * Before this, the only drop target was a ~240px dashed box inside the sidebar
 * — which on a phone is an off-canvas drawer, and on a desktop is the one part
 * of the screen a reader is not looking at while they read an answer. Dropping
 * a workbook on the conversation did nothing at all, or worse: with no handler
 * at the window, the browser's default action for a dropped file is to NAVIGATE
 * TO IT, which replaces the application, discards an unsent question and loses
 * the thread's scroll position. So the window-level `dragover` preventDefault
 * below is not decoration — it is what stops a misplaced drop from throwing the
 * page away.
 */
"use client";
import { useEffect, useRef, useState } from "react";
import { FileSpreadsheet } from "lucide-react";
import { dragHasFiles, isWorkbook } from "@/lib/use-ingest";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/cn";

/**
 * Watch the whole window for a file drag, and hand the dropped file over.
 *
 * Returns whether a file is currently being dragged over the window.
 *
 * `dragenter`/`dragleave` fire for every element the cursor crosses, so a naive
 * boolean flickers off the moment the pointer moves from one child to the next.
 * The counter is the standard fix: enters and leaves pair up, and only a return
 * to zero means the cursor has actually left.
 */
export function useWindowFileDrop(
  onFile: (file: File) => void,
  enabled = true,
): boolean {
  const [over, setOver] = useState(false);
  const depth = useRef(0);
  // The handler is read from a ref so the listeners are attached exactly once
  // and are not torn down and re-added on every render of the shell.
  const handler = useRef(onFile);
  handler.current = onFile;

  useEffect(() => {
    if (!enabled) return;

    const reset = () => {
      depth.current = 0;
      setOver(false);
    };
    const onEnter = (e: DragEvent) => {
      if (!dragHasFiles(e.dataTransfer)) return;
      depth.current += 1;
      setOver(true);
    };
    const onLeave = (e: DragEvent) => {
      if (!dragHasFiles(e.dataTransfer)) return;
      depth.current = Math.max(0, depth.current - 1);
      if (depth.current === 0) setOver(false);
    };
    const onOver = (e: DragEvent) => {
      if (!dragHasFiles(e.dataTransfer)) return;
      // Without this the drop is the browser's, not ours: it navigates away.
      e.preventDefault();
      if (e.dataTransfer) e.dataTransfer.dropEffect = "copy";
    };
    const onDrop = (e: DragEvent) => {
      if (!dragHasFiles(e.dataTransfer)) return;
      e.preventDefault();
      reset();
      const file = e.dataTransfer?.files?.[0];
      if (file) handler.current(file);
    };

    window.addEventListener("dragenter", onEnter);
    window.addEventListener("dragleave", onLeave);
    window.addEventListener("dragover", onOver);
    window.addEventListener("drop", onDrop);
    // A drag that ends outside the window (Escape, or dropped on another app)
    // fires neither `drop` nor a final `dragleave` in every engine, and the
    // overlay would stay up over a working application.
    window.addEventListener("dragend", reset);
    return () => {
      window.removeEventListener("dragenter", onEnter);
      window.removeEventListener("dragleave", onLeave);
      window.removeEventListener("dragover", onOver);
      window.removeEventListener("drop", onDrop);
      window.removeEventListener("dragend", reset);
    };
  }, [enabled]);

  return over;
}

/**
 * Paste a workbook from the clipboard, anywhere in the application.
 *
 * At the window rather than on the composer's textarea, which is where the plan
 * put it: threading a handler down three components to serve one input is worse
 * than one listener that works on every surface, including the ones with no
 * text field at all.
 *
 * A paste is only intercepted when the clipboard actually holds a workbook. A
 * pasted screenshot, or pasted text, is left entirely alone — `preventDefault`
 * is called only on the branch that acts, so pasting into a field the reader
 * was typing in still does what they meant.
 */
export function useWindowFilePaste(onFile: (file: File) => void, enabled = true): void {
  const handler = useRef(onFile);
  handler.current = onFile;

  useEffect(() => {
    if (!enabled) return;
    const onPaste = (e: ClipboardEvent) => {
      const file = Array.from(e.clipboardData?.files ?? []).find(isWorkbook);
      if (!file) return;
      e.preventDefault();
      handler.current(file);
    };
    window.addEventListener("paste", onPaste);
    return () => window.removeEventListener("paste", onPaste);
  }, [enabled]);
}

/** The full-window affordance shown while a file is dragged over the app. */
export function DropOverlay({ visible }: { visible: boolean }) {
  const { t } = useI18n();
  if (!visible) return null;
  return (
    <div
      // Presentational only: it appears in response to a drag the reader is
      // already performing, and every pointer event on it belongs to that drag.
      // Announcing it would interrupt nothing useful, and it is not reachable
      // by keyboard because a drag is not a keyboard gesture.
      aria-hidden
      data-testid="drop-overlay"
      className={cn(
        // Transparent to the pointer on purpose: the drop lands on whatever is
        // underneath. A drop on the sidebar's own target is handled there and
        // stops bubbling; anywhere else reaches the window listener. Exactly
        // one of the two runs, and neither is shadowed by this scrim.
        "pointer-events-none fixed inset-0 z-(--z-modal) flex items-center justify-center p-6",
        // Fades rather than appearing: covering the whole application in one
        // frame reads as a crash, not as an invitation to drop. The token and
        // its keyframes live together in `@theme`.
        "bg-(--scrim) backdrop-blur-[2px] animate-scrim-in",
      )}
    >
      <div
        className={cn(
          "flex max-w-sm flex-col items-center gap-3 rounded-xl",
          "border-2 border-dashed border-accent bg-surface-raised px-8 py-10 text-center",
          "shadow-(--shadow-lg)",
        )}
      >
        <span className="flex size-12 items-center justify-center rounded-full bg-accent-subtle text-accent">
          <FileSpreadsheet size={22} strokeWidth={1.5} aria-hidden />
        </span>
        <p className="m-0 text-md font-semibold text-foreground">{t("ingest.dropAnywhere")}</p>
        <p className="m-0 text-xs text-text-muted">{t("upload.click")}</p>
      </div>
    </div>
  );
}
