/**
 * One place that says where the workbook is, from drop to usable.
 *
 * The old chip knew three things — compiling, ready, unavailable — and started
 * at the second of them: the ~90 s transfer of a 10 MB workbook happened inside
 * the sidebar, so the whole upload was invisible from every other surface and
 * from every phone. The reader dropped a file, the drawer closed, and the app
 * looked idle for a minute and a half.
 *
 * The journey it now reports, in order:
 *
 *   uploading   real percentage, from the chunked transfer
 *   compiling   elapsed, because the server gives no percentage and inventing
 *               one would be a number that is not measured
 *   ready       the workbook's name, and nothing else
 *   failed      the reason, and a way to try again
 *
 * The three `aria-label` values for the compile states are the ones the smoke
 * suite reaches with `getByLabel()`, unchanged.
 */
"use client";
import { useEffect, useState } from "react";
import { AlertTriangle, X } from "lucide-react";
import type { IngestState } from "@/lib/use-ingest";
import { COMPILE_STAGES } from "@/lib/types";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/cn";
import { Spinner } from "@/components/ui";

export interface WorkbookStatusProps {
  ingest: IngestState;
  file: { fileId: string; fileName: string } | null;
  /** `null` while the graph compile is still being polled. */
  fileReady: boolean | null;
  fileError: string | null;
  /** The compile is QUEUED, not running: the workbook lane is one worker and
   *  somebody else's book is in it. Saying "compiling" here would be a progress
   *  display for work that is not happening. */
  queued?: boolean;
  /** Which step `phpp_brain` is on, or `null`. A compile runs 88-120s, which is
   *  far past what a spinner is for; naming the step is what the server can
   *  honestly say, and it says a NAME rather than a percentage. */
  stage?: string | null;
  onDismissIngestError: () => void;
}

/**
 * Seconds spent waiting, ticking on its own 1 s interval.
 *
 * It measures how long THIS READER has been waiting, which is the honest thing
 * to show: the server reports no percentage for a compile, and the moment the
 * client started watching is the only instant the client actually knows.
 */
function useElapsed(active: boolean): number {
  const [since, setSince] = useState<number | null>(null);
  const [elapsed, setElapsed] = useState(0);

  useEffect(() => {
    if (!active) {
      setSince(null);
      setElapsed(0);
      return;
    }
    const start = Date.now();
    setSince(start);
    setElapsed(0);
    const id = setInterval(() => setElapsed(Math.round((Date.now() - start) / 1000)), 1000);
    return () => clearInterval(id);
  }, [active]);

  return since === null ? 0 : elapsed;
}

/** The compile's current step, in the reader's language.
 *
 *  An UNRECOGNISED stage falls back to the generic wording rather than printing
 *  the server's machine name at a reader: this client is one deploy behind its
 *  backend often enough that a new stage arriving before its translation does
 *  is the normal case, not the exceptional one. */
export function stageLabel(
  stage: string | null | undefined,
  t: (key: string, vars?: Record<string, string | number>) => string,
): string {
  if (!stage) return t("nav.compiling");
  const known = (COMPILE_STAGES as readonly string[]).includes(stage);
  return known ? t(`compile.${stage}`) : t("nav.compiling");
}

/** `m:ss` past a minute, plain seconds below it. */
export function formatElapsed(seconds: number): string {
  if (seconds < 60) return `${seconds}s`;
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return `${m}:${String(s).padStart(2, "0")}`;
}

export function WorkbookStatus({
  ingest,
  file,
  fileReady,
  fileError,
  queued,
  stage,
  onDismissIngestError,
}: WorkbookStatusProps) {
  const { t } = useI18n();
  const compiling = Boolean(file) && fileReady === null;
  const elapsed = useElapsed(compiling);

  if (ingest.phase === "uploading") {
    return (
      <div
        className="flex min-w-0 items-center gap-2"
        aria-label={
          ingest.pct === null
            ? t("ingest.uploadingUnknownAria", { name: ingest.name })
            : t("ingest.uploadingAria", { name: ingest.name, pct: ingest.pct })
        }
        title={ingest.name}
      >
        <Spinner size="xs" />
        <span className="min-w-0 truncate text-xs text-text-secondary">{ingest.name}</span>
        {/* The bar is the redundant, glanceable half of the same fact the
            percentage states in words — WCAG 1.4.1: never colour or shape
            alone. It is `aria-hidden` because the label above already carries
            the number. */}
        <span
          aria-hidden
          className="hidden h-1 w-16 shrink-0 overflow-hidden rounded-full bg-surface-sunken sm:block"
        >
          {ingest.pct === null ? (
            <span
              className={cn(
                "block h-full w-1/3 rounded-full bg-accent-solid",
                "animate-[platform-indeterminate_1.4s_ease-in-out_infinite]",
                "motion-reduce:animate-none motion-reduce:w-1/2",
              )}
            />
          ) : (
            <span
              className="block h-full rounded-full bg-accent-solid transition-[width] duration-(--motion-base) ease-(--ease-out)"
              style={{ width: `${ingest.pct}%` }}
            />
          )}
        </span>
        {ingest.pct !== null && (
          <span className="tabular shrink-0 text-2xs text-text-muted">{ingest.pct}%</span>
        )}
      </div>
    );
  }

  if (ingest.phase === "failed") {
    return (
      <div role="alert" className="flex min-w-0 items-center gap-2" title={ingest.reason}>
        <AlertTriangle
          size={14}
          strokeWidth={1.5}
          aria-hidden
          className="shrink-0 text-(--status-fail)"
        />
        <span className="min-w-0 truncate text-xs text-(--status-fail)">{ingest.reason}</span>
        <button
          type="button"
          onClick={onDismissIngestError}
          aria-label={t("ingest.dismiss")}
          className={cn(
            "grid size-6 shrink-0 place-items-center rounded-md text-text-muted",
            "hover:bg-surface-sunken hover:text-foreground",
            "focus-ring",
          )}
        >
          <X size={13} strokeWidth={1.5} aria-hidden />
        </button>
      </div>
    );
  }

  if (!file) {
    return <span className="truncate text-xs text-text-muted">{t("shell.noWorkbook")}</span>;
  }

  return (
    <div
      aria-label={
        fileReady === true
          ? t("nav.fileGraphReady")
          : fileReady === false
          ? t("nav.fileGraphUnavailable")
          : t("nav.fileGraphCompiling")
      }
      title={fileError ?? file.fileName}
      className="flex min-w-0 items-center gap-2"
    >
      {compiling ? (
        <Spinner size="xs" />
      ) : (
        <span
          aria-hidden
          className={cn(
            "size-2 shrink-0 rounded-full",
            fileReady ? "bg-(--status-pass)" : "bg-(--status-warn)",
          )}
        />
      )}
      <span className="min-w-0 truncate text-xs text-text-secondary">
        {compiling
          ? queued
            ? t("nav.queued")
            : stageLabel(stage, t)
          : fileReady === false
          ? (fileError ?? t("nav.statusUnavailable"))
          : file.fileName}
      </span>
      {compiling && elapsed > 0 && (
        <span className="tabular shrink-0 text-2xs text-text-muted">{formatElapsed(elapsed)}</span>
      )}
    </div>
  );
}
