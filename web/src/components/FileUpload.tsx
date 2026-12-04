/**
 * The workbook's own row: pick, drop, and watch it arrive.
 *
 * The state machine moved out to `useIngest`, which the shell owns — so a
 * transfer is no longer tied to this component being mounted, and the same
 * `accept` is reached from the window-wide drop target and from a paste into
 * the composer. What is left here is the affordance and the row that reports
 * it, which is all this ever should have been.
 *
 * Two things are load-bearing and must survive any edit:
 *   - the `<input type="file">` stays in the tree in every state; the smoke
 *     suite drives it with `setInputFiles('input[type="file"]')`
 *   - `upload.aria` and `upload.replaceAria` are the accessible names the suite
 *     reaches with `getByLabel()`
 */
"use client";
import { useCallback, useRef } from "react";
import { FileSpreadsheet } from "lucide-react";
import { cn } from "@/lib/cn";
import { useI18n } from "@/lib/i18n";
import type { Ingest } from "@/lib/use-ingest";

interface FileUploadProps {
  /** The shell's ingestion machine. One per application. */
  ingest: Ingest;
  disabled?: boolean;
  /**
   * Collapse to a single row once a workbook is attached.
   *
   * The full drop target is 2.5rem of padding around a 48px disc and three
   * lines of copy — roughly 240px, and it was mounted unconditionally, so it
   * went on occupying the top third of the sidebar after the only thing it can
   * do had already been done.
   */
  compact?: boolean;
  /** Shown in the collapsed row so it says which workbook is attached. */
  attachedName?: string;
}

export function FileUpload({ ingest, disabled, compact, attachedName }: FileUploadProps) {
  const { t } = useI18n();
  const inputRef = useRef<HTMLInputElement>(null);
  const { accept, state } = ingest;
  const uploading = state.phase === "uploading";

  /**
   * The zone's own drop.
   *
   * `stopPropagation` is what keeps this from being counted twice: the window
   * listener in `DropOverlay` is watching the same drop, and both call the same
   * `accept`. The second call would be refused as a concurrent upload and would
   * report "one workbook at a time" for a single, correct drop.
   */
  const onDrop = useCallback(
    (e: React.DragEvent) => {
      e.preventDefault();
      e.stopPropagation();
      const file = e.dataTransfer.files[0];
      if (file) accept(file);
    },
    [accept],
  );

  const onInputChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (file) accept(file);
    // Cleared so choosing the SAME file twice still fires a change event.
    e.target.value = "";
  };

  const fileInput = (
    <input
      ref={inputRef}
      type="file"
      accept=".xlsx,.xlsm,.xls"
      className="hidden"
      onChange={onInputChange}
      disabled={disabled}
      aria-hidden
    />
  );

  // ── Uploading: the row reports its own progress, wherever it is mounted ────
  if (uploading) {
    return (
      <div
        className="rounded-md border border-border bg-surface-raised px-2.5 py-2"
        aria-label={
          state.pct === null
            ? t("ingest.uploadingUnknownAria", { name: state.name })
            : t("ingest.uploadingAria", { name: state.name, pct: state.pct })
        }
      >
        {fileInput}
        <div className="flex min-w-0 items-center gap-2">
          <FileSpreadsheet
            size={15}
            strokeWidth={1.5}
            aria-hidden
            className="shrink-0 text-accent"
          />
          <span className="min-w-0 flex-1 truncate text-xs text-foreground" title={state.name}>
            {state.name}
          </span>
          {state.pct !== null && (
            <span className="tabular shrink-0 text-2xs text-text-muted">{state.pct}%</span>
          )}
        </div>
        <div
          role="progressbar"
          // OMITTED, not zeroed, when the transport cannot say. ARIA reads a
          // progressbar with no `aria-valuenow` as INDETERMINATE, which is the
          // true statement; `0` would claim nothing has been sent for the whole
          // length of a transfer that is in fact running.
          aria-valuenow={state.pct ?? undefined}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-label={
            state.pct === null
              ? t("upload.progressUnknown", { name: state.name })
              : t("upload.progress", { pct: state.pct })
          }
          className="mt-2 h-1.5 overflow-hidden rounded-full bg-surface-sunken"
        >
          {state.pct === null ? (
            // An indeterminate sweep. `motion-reduce` drops it to a static
            // half-width bar rather than nothing: the reader still has to be
            // able to tell "running" from "finished".
            <div
              className={cn(
                "h-full w-1/3 rounded-full bg-accent-solid",
                "animate-[platform-indeterminate_1.4s_ease-in-out_infinite]",
                "motion-reduce:animate-none motion-reduce:w-1/2",
              )}
            />
          ) : (
            <div
              className="h-full rounded-full bg-accent-solid transition-[width] duration-(--motion-base) ease-(--ease-out)"
              style={{ width: `${state.pct}%` }}
            />
          )}
        </div>
        <p className="m-0 mt-2 text-2xs leading-relaxed text-text-muted">
          {t("upload.compileNote")}
        </p>
      </div>
    );
  }

  // ── Attached: one row that can still replace it ───────────────────────────
  if (compact) {
    return (
      <button
        type="button"
        disabled={disabled}
        aria-label={t("upload.replaceAria")}
        title={attachedName}
        onDragOver={(e) => e.preventDefault()}
        onDrop={onDrop}
        onClick={() => !disabled && inputRef.current?.click()}
        className={cn(
          "flex w-full min-h-(--tap-target) items-center gap-2 rounded-md px-2.5 text-left",
          "border border-dashed border-border-control bg-surface transition-colors",
          "duration-(--motion-fast) ease-(--ease-out) hover:bg-surface-sunken",
          "focus-ring",
          "disabled:cursor-not-allowed disabled:opacity-60",
        )}
      >
        {fileInput}
        <FileSpreadsheet
          size={15}
          strokeWidth={1.5}
          aria-hidden
          className="shrink-0 text-accent"
        />
        <span className="min-w-0 flex-1 truncate text-xs text-foreground">
          {attachedName ?? t("upload.drop")}
        </span>
        <span className="shrink-0 text-2xs text-text-muted">{t("upload.replace")}</span>
      </button>
    );
  }

  // ── Empty: the full invitation ────────────────────────────────────────────
  return (
    <div
      role="button"
      tabIndex={disabled ? -1 : 0}
      aria-label={t("upload.aria")}
      onDragOver={(e) => e.preventDefault()}
      onDrop={onDrop}
      onClick={() => !disabled && inputRef.current?.click()}
      onKeyDown={(e) => e.key === "Enter" && !disabled && inputRef.current?.click()}
      className={cn(
        "rounded-lg border-2 border-dashed border-border-control bg-surface-raised px-6 py-10",
        "text-center transition-[border-color,background-color] duration-(--motion-base)",
        "ease-(--ease-out) hover:border-accent",
        "focus-ring",
        disabled ? "cursor-not-allowed opacity-60" : "cursor-pointer",
      )}
    >
      {fileInput}
      <div
        aria-hidden
        className="mx-auto mb-4 flex size-12 items-center justify-center rounded-full bg-accent-subtle text-accent"
      >
        {/* Was a page emoji (U+1F4C4). A system emoji is a different drawing on
            every platform, cannot take a stroke weight, and is announced by
            some screen readers even inside aria-hidden. */}
        <FileSpreadsheet size={22} strokeWidth={1.5} aria-hidden />
      </div>
      <p className="m-0 mb-1 text-md font-semibold text-foreground">{t("upload.drop")}</p>
      <p className="m-0 text-base text-text-secondary">{t("upload.click")}</p>
      <p className="m-0 mt-3 text-xs leading-relaxed text-text-muted">{t("upload.privacy")}</p>
    </div>
  );
}
