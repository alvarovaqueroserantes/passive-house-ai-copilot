/**
 * Surface 1 — Briefing.
 *
 * Auto-generated from GET /files/{id}/briefing (no LLM, direct graph read).
 * Shows KPI table, integrity panel, data-completeness, and 4–6 suggested questions
 * derived from the file's actual KPI failures / gaps.
 *
 * Disclaimer text is rendered verbatim from the backend response.
 */
"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, getBriefing, getCell, getGraphStatus, startJob } from "@/lib/api";
import { sleepVisible } from "@/lib/poll";
import type { BriefingResponse, CellData, GraphStatus, KPI } from "@/lib/types";
import { Check, HelpCircle, Minus, RotateCcw, Share2, X } from "lucide-react";
import { cn } from "@/lib/cn";
import { formatValue as fmtValue, formatCount as fmtCount } from "@/lib/format";
import type { Locale } from "@/lib/i18n";
import {
  Badge,
  Button,
  Skeleton,
  SkeletonRows,
  Table,
  TableScroll,
  TBody,
  TD,
  TH,
  THead,
  TR,
} from "@/components/ui";
import { EvidenceTable } from "./EvidenceTable";
import { BodyEConstantLimitTag } from "./SourceBadge";
import { useI18n } from "@/lib/i18n";

// The label, unit, limit and verdict all arrive with the KPI, and the backend is
// their one owner — a copy here could disagree with the answer the copilot gives
// for the same number. The limit is the workbook's own where it states one and a
// BODYE constant where it does not; `limit_source` says which.

type KpiStatus = "pass" | "fail" | "no-limit" | "missing";

/** Absence of a verdict has two very different causes, and conflating them would
 *  read as "this criterion does not apply" for a criterion the file simply skipped. */
function kpiStatus(kpi: KPI): KpiStatus {
  if (kpi.verdict) return kpi.verdict;
  return kpi.limit == null ? "no-limit" : "missing";
}

/** PHPP writes "-" into KPI cells the workbook does not compute.
 *
 *  Takes the APP's locale, not the browser's. `toLocaleString(undefined, …)`
 *  reads the browser's, so the language switch changed the words and left the
 *  numbers: an English page on a Spanish machine printed `80,99` in a sentence
 *  that said "80.99". See `lib/format`. */
function formatValue(kpi: KPI, locale: Locale): string | null {
  if (kpi.value == null || kpi.value === "-" || kpi.value === "") return null;
  const n = typeof kpi.value === "number" ? kpi.value : parseFloat(String(kpi.value));
  if (Number.isNaN(n)) return String(kpi.value);
  return fmtValue(n, locale);
}

/** The criteria table stores units ASCII-safe; typeset them for display. */
function formatUnit(unit: string | null): string {
  return (unit ?? "").replace(/m2/g, "m²").replace(/m3/g, "m³");
}

/** Derive suggested questions from actual file failures. Never generic hardcoded. */
function suggestedQuestions(
  briefing: BriefingResponse,
  locale: Locale,
  // These are questions the reader SENDS, so they were the worst of the English
  // literals: a Spanish reader clicked one and asked the model a question in a
  // language they had told the product not to use.
  t: (key: string, vars?: Record<string, string | number>) => string,
): string[] {
  const { data } = briefing;
  const qs: string[] = [];
  // From KPI failures
  for (const kpi of data.kpis ?? []) {
    if (kpi.verdict !== "fail") continue;
    const value = formatValue(kpi, locale);
    const val = value ? `${value} ${kpi.unit ?? ""}`.trim() : t("briefing.q.unknownValue");
    qs.push(t("briefing.q.kpiFail",
              { label: kpi.label, value: val, limit: kpi.limit ?? "" }));
    qs.push(t("briefing.q.kpiFix", { label: kpi.label }));
  }
  // From integrity issues
  if (data.integrity?.unresolved > 0) {
    qs.push(t("briefing.q.unresolved", { n: data.integrity.unresolved }));
  }
  if (data.integrity?.cycles > 0) {
    qs.push(t("briefing.q.cycles", { n: data.integrity.cycles }));
  }
  if (data.integrity?.crashed > 0) {
    qs.push(t("briefing.q.crashed", { n: data.integrity.crashed }));
  }
  // Compliance summary
  if (qs.length === 0) {
    qs.push(t("briefing.q.compliant"));
  }
  qs.push(t("briefing.q.audit"));
  qs.push(t("briefing.q.derivation"));
  // Cap at 6
  return qs.slice(0, 6);
}

interface BriefingProps {
  fileId: string;
  fileName: string;
  onAskQuestion: (question: string) => void;
  onCoordinateClick: (coordinate: string) => void;
  /** Open the graph surface on a cell's derivation (P4 — direct entry from the KPI table). */
  onOpenGraph?: (cellData: CellData) => void;
  /** Called when the file behind fileId no longer exists on the backend (404).
   *  Lets the parent clear the stale ?file= link and return to the upload screen. */
  onFileNotFound?: () => void;
}

type BriefingState =
  | { phase: "compiling"; nodeCount: number | null; startedAt: number;
      queued?: boolean }
  | { phase: "loading" }
  | { phase: "ready"; briefing: BriefingResponse }
  | { phase: "error"; message: string; notFound?: boolean;
      /** The job register said the compile failed or was cancelled, so the
       *  retry is "queue another compile", not "ask for the briefing again". */
      retryCompile?: boolean };

// The graph-status endpoint only watches compilation in progress — polling
// forever on a stale/bad file_id looked exactly like a real compile ("fake
// infinite compile"). Give it a hard ceiling instead.
const POLL_INTERVAL_MS = 3000;
// A compile is measured at 88 s and can exceed 120 s on a shared VPS, so the
// ceiling is 10 min — long enough for any valid workbook, but still a hard cap
// so a bad file can never look like an infinite compile.
//
// WALL CLOCK, NOT A COUNT OF POLLS. It was `MAX_POLLS = 200` and the message
// said "did not finish within 600 s", which was only ever true because the
// interval never paused. It pauses now (`sleepVisible`), so a reader who
// backgrounds the tab for an hour would have hit "200 polls" after a few
// minutes of actually looking and been told 600 seconds had passed. The
// deadline is what the sentence claims, so it is what is measured.
const COMPILE_DEADLINE_MS = 600_000;

export function Briefing({
  fileId,
  fileName,
  onAskQuestion,
  onCoordinateClick,
  onOpenGraph,
  onFileNotFound,
}: BriefingProps) {
  const { t, locale } = useI18n();
  const [state, setState] = useState<BriefingState>({ phase: "loading" });
  // Guards against a stale poll loop (from a previous fileId) writing into state
  // after the effect has re-run for a new fileId.
  const activeRef = useRef(0);
  /** Aborts the poll loop's WAIT, which may be parked on `visibilitychange`.
   *  `activeRef` alone stops the loop advancing but cannot remove that listener,
   *  and a hidden tab's wait resolves on no timer at all. */
  const pollAbort = useRef<AbortController | null>(null);

  const loadBriefing = useCallback(async () => {
    setState({ phase: "loading" });
    try {
      const briefing = await getBriefing(fileId);
      setState({ phase: "ready", briefing });
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) {
        setState({ phase: "error", message: e.message, notFound: true });
        return;
      }
      setState({
        phase: "error",
        message: e instanceof Error ? e.message : t("briefing.loadFailed"),
      });
    }
  }, [fileId]);

  /** Fetch one KPI's cell data and open the graph surface on it (P4). */
  const openGraphFor = useCallback(
    async (coordinate: string) => {
      if (!onOpenGraph) return;
      try {
        const resp = await getCell(fileId, coordinate);
        onOpenGraph(resp.data);
      } catch {
        // The coordinate link in the same row still opens the inspector; a
        // failed graph fetch must not turn the row into a dead control.
      }
    },
    [fileId, onOpenGraph],
  );

  const load = useCallback(async () => {
    const token = ++activeRef.current;
    const stillActive = () => activeRef.current === token;

    let status: GraphStatus | null = null;
    try {
      status = await getGraphStatus(fileId);
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) {
        if (stillActive()) setState({ phase: "error", message: e.message, notFound: true });
        return;
      }
      // Transient (network / 5xx) — fall through and poll defensively.
    }

    if (status?.ready) {
      await loadBriefing();
      return;
    }

    // THE FIRST COMPILE GOES IN THE LANE, NOT DOWN A REQUEST THREAD (F5.12).
    //
    // `retryCompile` below already says why, with the number: `GET /briefing` is
    // the LAZY COMPILE TRIGGER, and one measured 70.20 s cold on the real
    // workbook. This function was firing exactly that, fire-and-forget, on every
    // load where the graph was not ready — the identical defect the retry path
    // was fixed for, on the path that runs first and runs for everyone.
    //
    // What it cost, all of it invisible from the client:
    //
    //   * a FastAPI worker thread held for over a minute, outside the workbook
    //     lane and outside the session gate that exists to serialise this;
    //   * no job row — so `graph-status` reported `compile: absent` for the whole
    //     compile, the progress card said "queued" of a job nobody could see, and
    //     `POST /jobs/{id}/cancel` had nothing to cancel;
    //   * a failure swallowed by `.catch(() => {})`, after which the poll ran its
    //     full 200 x 3 s ceiling and blamed the workbook for being large.
    //
    // `POST /jobs` is the same call the retry makes. A 409 is not an error here
    // either: it means a compile for this workbook is already queued or running,
    // which is the state we were asking for.
    const compileStatus = status?.compile?.status;
    // `queued` and `running` need nothing; the poll is already the right answer.
    // `done` beside `ready: false` is a graph that was compiled and has since
    // been evicted, so it needs a new one. `failed` and `cancelled` deliberately
    // do NOT auto-requeue: the poll's first tick surfaces the register's own
    // reason and offers Retry, and quietly re-running a compile that just died
    // would hide that reason and spend the lane doing it.
    // `stuck` is NOT in this set, and that is the whole point of it: the row is
    // still `running` and its body still holds the single workbook lane, so a
    // second compile would queue behind a job nothing can end. The poll reports
    // it instead.
    const needsCompile = !compileStatus || compileStatus === "absent" || compileStatus === "done";
    let queued = compileStatus === "queued";
    if (needsCompile) {
      try {
        await startJob("graph_compile", { file_id: fileId });
        queued = true;
      } catch {
        // Swallowed on purpose, INCLUDING the 409. Whatever the server said, the
        // poll below reads the register directly and is the honest report of
        // what is happening — a queue failure that matters shows up there as
        // `failed`, and one that does not is a compile someone else started.
      }
      if (!stillActive()) return;
    }

    if (!stillActive()) return;

    const startedAt = Date.now();
    setState({ phase: "compiling", nodeCount: status?.node_count ?? null, startedAt, queued });

    // Torn down with the component (and superseded by the next `load`), so a
    // wait parked on `visibilitychange` cannot outlive the screen it belongs to.
    pollAbort.current?.abort();
    const abort = new AbortController();
    pollAbort.current = abort;
    /** Wait, then poll — but not while the tab is hidden. */
    const again = () => { void sleepVisible(POLL_INTERVAL_MS, abort.signal).then(poll, () => {}); };
    const expired = () => Date.now() - startedAt >= COMPILE_DEADLINE_MS;

    const poll = async () => {
      if (!stillActive()) return;
      try {
        const s = await getGraphStatus(fileId);
        if (!stillActive()) return;
        if (s.ready) {
          await loadBriefing();
          return;
        }
        if (s.error) {
          setState({ phase: "error", message: s.error ?? "Graph compile failed." });
          return;
        }
        // A COMPILE THE SERVER HAS ALREADY GIVEN UP ON MUST NOT BE POLLED FOR
        // TEN MORE MINUTES AND THEN BLAMED ON THE WORKBOOK.
        //
        // `GET /files/graph-status` has carried the job register's verdict since
        // Wave 4 and nothing read it, so a `failed` or `cancelled` compile ran
        // the full 200 x 3 s ceiling and ended at the message below — "the
        // workbook may be unusually large, or something went wrong" — about a
        // job that had died in the first three seconds, with its real reason
        // sitting unread in `detail` the whole time.
        const verdict = s.compile?.status;
        // A JOB NOTHING WILL END. `jobs_runner.stuck_for` turns a `running` row
        // older than `JOB_MAX_RUN_S` into this verdict — the register reports,
        // it never kills — so polling it to the ceiling and then blaming the
        // workbook for being large is exactly the failure the `failed` branch
        // below was written for, one status along. Retry is offered because a
        // restart is what clears it and the reader may well have had one.
        if (verdict === "stuck") {
          const over = Math.round(s.compile?.stuck_for_s ?? 0);
          setState({
            phase: "error",
            retryCompile: true,
            message: s.compile?.detail
              ? t("briefing.compile.stuck", { s: over, detail: s.compile.detail })
              : t("briefing.compile.stuck.bare", { s: over }),
          });
          return;
        }
        if (verdict === "failed" || verdict === "cancelled") {
          setState({
            phase: "error",
            retryCompile: true,
            message: s.compile?.detail
              ? t(`briefing.compile.${verdict}`, { detail: s.compile.detail })
              : t(`briefing.compile.${verdict}.bare`),
          });
          return;
        }
        if (expired()) {
          setState({
            phase: "error",
            message: t("briefing.compileTimeout",
                       { s: Math.round(COMPILE_DEADLINE_MS / 1000) }),
          });
          return;
        }
        setState({ phase: "compiling", nodeCount: s.node_count, startedAt,
                   queued: s.compile?.status === "queued" });
        again();
      } catch (e) {
        if (!stillActive()) return;
        if (e instanceof ApiError && e.status === 404) {
          setState({ phase: "error", message: e.message, notFound: true });
          return;
        }
        if (expired()) {
          setState({
            phase: "error",
            message: e instanceof Error ? e.message : t("briefing.compileFailed"),
          });
          return;
        }
        again();
      }
    };
    again();
  }, [fileId, loadBriefing]);

  /** Retry a compile the way the platform is built to run one.
   *
   * The existing retry calls `loadBriefing`, and `GET /briefing` is the LAZY
   * COMPILE TRIGGER — so a failed compile was retried by compiling inline, in a
   * request thread, for a job measured at 70.20 s cold on the real workbook. On
   * a 4-vCPU box with one FastAPI worker that is a request handler held for over
   * a minute, outside the lane, outside the session gate, and invisible to the
   * job register that exists to serialise exactly this.
   *
   * `POST /jobs` puts it back in the lane. A 409 means one is already queued or
   * running for this workbook, which is not an error to show — it is the answer
   * the user wanted, so fall through to polling either way.
   */
  const retryCompile = useCallback(async () => {
    try {
      await startJob("graph_compile", { file_id: fileId });
    } catch (e) {
      if (!(e instanceof ApiError && e.status === 409)) {
        setState({ phase: "error", retryCompile: true,
                   message: e instanceof Error ? e.message : t("briefing.queueFailed") });
        return;
      }
    }
    void load();
  }, [fileId, load]);

  useEffect(() => {
    load();
    return () => pollAbort.current?.abort();
  }, [load]);

  if (state.phase === "compiling") {
    return (
      <CompileProgress
        nodeCount={state.nodeCount}
        fileName={fileName}
        startedAt={state.startedAt}
        queued={state.queued}
      />
    );
  }
  if (state.phase === "loading") {
    return (
      // A skeleton shaped like the briefing, not the bare sentence "Cargando el
      // informe…". The briefing is the lazy-compile trigger, and a compile is
      // measured at 88 s and can exceed 120 s — two minutes of one unchanging
      // line reads as a hung page. `aria-busy` plus a live status line is what
      // a screen reader gets; the boxes are aria-hidden, since a run of empty
      // rectangles is not content.
      <div className="mx-auto w-full max-w-(--lane-max) p-6" aria-busy="true">
        <p role="status" className="m-0 mb-5 text-base text-text-secondary">
          {t("briefing.loading")}
        </p>
        <Skeleton className="mb-5 h-7 w-64" />
        <div className="mb-6 rounded-lg border border-border p-4">
          <SkeletonRows rows={5} />
        </div>
        <div className="grid gap-3 @min-[40rem]/platform-lane:grid-cols-3">
          <Skeleton className="h-20" />
          <Skeleton className="h-20" />
          <Skeleton className="h-20" />
        </div>
      </div>
    );
  }
  if (state.phase === "error") {
    return (
      <div
        role="alert"
        className="m-4 max-w-(--measure) rounded-lg border border-(--status-fail-border) bg-(--status-fail-bg) p-6 text-base text-(--status-fail)"
      >
        <strong>{state.notFound ? t("briefing.fileNotFound") : t("briefing.briefingFailed")}</strong> {state.message}
        <div className="mt-3 flex flex-wrap gap-2">
          {!state.notFound && (
            <Button
              size="sm"
              variant="secondary"
              className="border-(--status-fail-border) text-(--status-fail) hover:bg-(--status-fail-bg)"
              onClick={state.retryCompile ? retryCompile : loadBriefing}
            >
              <RotateCcw aria-hidden />
              {t("common.retry")}
            </Button>
          )}
          {state.notFound && onFileNotFound && (
            <button
              onClick={onFileNotFound}
              className="min-h-(--tap-target) cursor-pointer rounded-md border-0 bg-accent-solid px-4 text-base font-medium text-on-accent hover:bg-(--accent-solid-hover) focus-ring"
            >
              {t("briefing.uploadWorkbook")}
            </button>
          )}
        </div>
      </div>
    );
  }

  const { briefing } = state;
  const { data } = briefing;
  const questions = suggestedQuestions(briefing, locale, t);
  const failedKpis = (data.kpis ?? []).filter(k => k.verdict === "fail");

  return (
    <div className="mx-auto w-full max-w-(--lane-max) p-6">
      {/* File header */}
      <div className="mb-6">
        <h1
          className="m-0 mb-1 text-xl font-bold text-foreground"
        >
          {data.file || fileName}
        </h1>
        <p className="m-0 text-base text-text-muted">
          {data.graph?.cells != null ? fmtCount(data.graph.cells, locale) : "?"} cells
          {data.graph?.named_ranges ? ` · ${fmtCount(data.graph.named_ranges, locale)} named ranges` : ""}
          {data.sheets?.length ? ` · ${data.sheets.length} sheets` : ""}
        </p>
      </div>

      {/* KPI table */}
      <section aria-labelledby="kpi-heading">
        <h2 id="kpi-heading" style={SECTION_HEADING}>
          {t("briefing.kpis")}
        </h2>
        <KpiTable
          kpis={data.kpis ?? []}
          onCoordinateClick={onCoordinateClick}
          onOpenGraph={openGraphFor}
        />
      </section>

      {/* Integrity */}
      <section aria-labelledby="integrity-heading" className="mt-6">
        <h2 id="integrity-heading" style={SECTION_HEADING}>
          {t("briefing.integrity")}
        </h2>
        <IntegrityPanel integrity={data.integrity} />
      </section>

      {/* Suggested questions — derived from actual failures */}
      {questions.length > 0 && (
        <section aria-labelledby="questions-heading" className="mt-6">
          <h2 id="questions-heading" style={SECTION_HEADING}>
            {t("briefing.questions")}
            {failedKpis.length > 0 && (
              <span
                className="ml-2 text-xs font-normal text-text-muted"
              >
                {t("briefing.derivedFrom", {
                  n: failedKpis.length,
                  s: failedKpis.length !== 1 ? "s" : "",
                })}
              </span>
            )}
          </h2>
          <div className="flex flex-col gap-2">
            {questions.map((q, i) => (
              // Second of the two mouse-only hovers in the app: four
              // `e.currentTarget.style` mutations with no onFocus/onBlur pair,
              // so a keyboard user got no highlight at all. As CSS it covers
              // both inputs.
              <button
                key={i}
                onClick={() => onAskQuestion(q)}
                className={cn(
                  "min-h-(--tap-target) rounded-lg border border-border bg-surface-raised px-3.5 py-2.5",
                  "cursor-pointer text-left text-base text-foreground",
                  "transition-[border-color,background-color] duration-(--motion-fast) ease-(--ease-out)",
                  "hover:border-accent hover:bg-accent-subtle",
                  "focus-ring",
                )}
              >
                {q}
              </button>
            ))}
          </div>
        </section>
      )}

      {/* Evidence */}
      {briefing.evidence?.length > 0 && (
        <section className="mt-6">
          <EvidenceTable refs={briefing.evidence} onCoordinateClick={onCoordinateClick} />
        </section>
      )}

      {/* Disclaimer — verbatim from backend */}
      {data.disclaimer && (
        <p className="mb-0 mt-8 border-t border-border-subtle pt-3 text-xs italic text-text-muted">
          {data.disclaimer}
        </p>
      )}
    </div>
  );
}

// ── Sub-components ────────────────────────────────────────────────────────────

function CompileProgress({
  nodeCount,
  fileName,
  startedAt,
  queued,
}: {
  nodeCount: number | null;
  fileName: string;
  startedAt: number;
  /** The job register says this compile has not started: the workbook lane is
   *  ONE worker and somebody else's book is in it. Without this the user sees a
   *  progress display for work that is not happening, and the elapsed counter
   *  ticking beside it reads as their own compile being slow. */
  queued?: boolean;
}) {
  const { t, locale } = useI18n();
  // Ticks on its own 1 s interval — independent of the poll cadence — so the
  // elapsed counter keeps moving even when the node count is frozen between
  // polls, and a long compile still visibly reads as "alive" rather than stuck.
  const [elapsed, setElapsed] = useState(() => Math.round((Date.now() - startedAt) / 1000));
  useEffect(() => {
    const id = setInterval(
      () => setElapsed(Math.round((Date.now() - startedAt) / 1000)),
      1000,
    );
    return () => clearInterval(id);
  }, [startedAt]);

  return (
    <div className="mx-auto w-full max-w-(--measure) p-8">
      <h2 className="m-0 mb-2 text-lg font-semibold text-foreground">
        {t(queued ? "briefing.queued" : "briefing.compiling", { name: fileName })}
      </h2>
      <p className="m-0 mb-4 text-base leading-relaxed text-text-secondary">
        {t(queued ? "briefing.queuedDesc" : "briefing.compileDesc")}
        {!queued && nodeCount != null &&
          ` ${t("briefing.nodesSoFar", { n: fmtCount(nodeCount, locale) })}`}
      </p>
      <div className="flex items-center gap-2">
        <Spinner />
        <span className="tabular text-base text-text-muted">
          {t("briefing.elapsed", { n: elapsed })}
        </span>
      </div>
    </div>
  );
}

function Spinner() {
  const { t } = useI18n();
  return (
    <div
      role="status"
      aria-label={t("a11y.loading")}
      style={{
        width: "16px",
        height: "16px",
        border: "2px solid var(--col-border)",
        borderTopColor: "var(--col-accent)",
        borderRadius: "50%",
        animation: "spin 0.8s linear infinite",
      }}
    />
  );
}

function KpiTable({
  kpis,
  onCoordinateClick,
  onOpenGraph,
}: {
  kpis: KPI[];
  onCoordinateClick: (coord: string) => void;
  onOpenGraph?: (coordinate: string) => void;
}) {
  const { t, locale } = useI18n();
  if (kpis.length === 0) {
    return (
      <p className="text-base text-text-muted">{t("briefing.noKpis")}</p>
    );
  }

  return (
    // `TableScroll`, not `overflow: "hidden"`.
    //
    // This wrapper used to be `overflow: hidden` around a six-column table with
    // no per-column minimum. On a narrow viewport that does not scroll — it
    // CLIPS, so Status and Source simply ceased to exist, which is the only one
    // of the three postures in this codebase that loses information. Five other
    // tables here already used `overflowX: "auto"` and three had no wrapper at
    // all; this is the one posture, in one place.
    <TableScroll label={t("briefing.kpiTableAria")} className="border border-border">
      <Table aria-label={t("a11y.kpiTable")} className="text-base">
        <THead>
          <TR>
            <TH>{t("table.criterion")}</TH>
            <TH className="text-right">{t("table.yourValue")}</TH>
            <TH className="text-right">{t("table.limit")}</TH>
            <TH className="text-right">{t("table.margin")}</TH>
            <TH>{t("table.status")}</TH>
            {/* THE "SOURCE" COLUMN IS GONE, and its removal is the honest fix.
                It rendered `<SourceBadge lane="file_graph" />` — a hardcoded
                literal — on EVERY row, so it carried no information at all: a
                column whose every cell says the same thing distinguishes
                nothing. Worse, it sat beside the LIMIT column and a reader read
                it as covering the row, when the payload of the day carried no
                `limit_source` — so it asserted a provenance the data could not
                support, about the one distinction CLAUDE.md says must never be
                flattened: whether a limit came from the workbook or from a BODYE
                constant.
                The payload carries it now: `read_file` reads column K first and
                sends `limit_source` / `limit_exactness` on every row (toolkit.py).
                So the provenance is on the LIMIT itself — a BODYE constant is
                tagged in its cell — and the column stays gone: every KPI value
                is still a file_graph read, and a lane column would still say
                one thing on every row. */}
          </TR>
        </THead>
        <TBody>
          {kpis.map((kpi, i) => {
            const status = kpiStatus(kpi);
            const value = formatValue(kpi, locale);
            const unit = formatUnit(kpi.unit);
            const limit = kpi.limit;
            const v = parseFloat(String(kpi.value));
            // The backend computes the margin — its own comment calls it "the
            // only arithmetic this payload trusts" — so render it verbatim and
            // only derive locally as a fallback for older backends.
            const margin =
              kpi.margin !== undefined
                ? kpi.margin
                : limit != null && !isNaN(v)
                ? limit - v
                : null;

            return (
              <TR
                key={i}
                className={cn(status === "fail" && "bg-(--status-fail-bg)")}
              >
                <TD>
                  <span className="font-medium">{kpi.label}</span>
                  <br />
                  <button
                    onClick={() => onCoordinateClick(kpi.coordinate)}
                    className="mono cursor-pointer border-0 bg-transparent p-0 text-accent underline decoration-dotted underline-offset-2 hover:text-(--accent-hover) focus-ring"
                    title={t("inspector.inspect", { coord: kpi.coordinate })}
                  >
                    {kpi.coordinate}
                  </button>
                  {onOpenGraph && (
                    <button
                      onClick={() => onOpenGraph(kpi.coordinate)}
                      // size-6 (24px), not the icon's own 13px. WCAG 2.5.8 AA
                      // sets 24x24 as the floor for a pointer target, and its
                      // exception covers targets INLINE IN A SENTENCE — which a
                      // coordinate link is and an icon button beside it is not.
                      // Measured at 13x13 before this line.
                      className="ml-1 inline-flex size-6 shrink-0 cursor-pointer items-center justify-center rounded border-0 bg-transparent align-middle text-accent hover:bg-accent-subtle hover:text-(--accent-hover) focus-ring"
                      title={t("briefing.graphAria", { coord: kpi.coordinate })}
                      aria-label={t("briefing.graphAria", { coord: kpi.coordinate })}
                    >
                      {/* Was the glyph "▤". */}
                      <Share2 size={13} strokeWidth={1.75} aria-hidden />
                    </button>
                  )}
                </TD>
                <TD numeric className="tabular">
                  {value != null ? (
                    <>
                      {/* The KPI's own number. The smoke suite reads it back as
                          `getByRole("strong")` filtered on "57.5", so it stays a
                          literal <strong>. */}
                      <strong>{value}</strong>
                      {unit && <span className="unit"> {unit}</span>}
                    </>
                  ) : (
                    <span className="text-text-muted">—</span>
                  )}
                </TD>
                <TD numeric className="tabular text-text-secondary">
                  {limit != null ? (
                    <>
                      {/* THE SAME FORMATTER AS THE VALUE. This printed the raw
                          number while the value beside it went through
                          `toLocaleString` and the margin through `toFixed` —
                          three formats in one row of a table whose whole job is
                          to let a reader compare them. */}
                      {fmtValue(limit, locale)}
                      {unit && <span className="unit"> {unit}</span>}
                      <BodyEConstantLimitTag limitSource={kpi.limit_source} className="ml-1.5" />
                    </>
                  ) : "—"}
                </TD>
                <TD
                  numeric
                  className={cn(
                    "tabular",
                    margin == null
                      ? "text-text-muted"
                      : margin >= 0
                      ? "text-(--status-pass)"
                      : "text-(--status-fail)",
                  )}
                >
                  {margin != null ? (
                    <>
                      {margin >= 0 ? "+" : ""}
                      {fmtValue(margin, locale)}
                      {unit && <span className="unit"> {unit}</span>}
                    </>
                  ) : "—"}
                </TD>
                <TD>
                  <StatusIndicator status={status} />
                </TD>

              </TR>
            );
          })}
        </TBody>
      </Table>
    </TableScroll>
  );
}

function StatusIndicator({ status }: { status: KpiStatus }) {
  const { t } = useI18n();
  const labels = { pass: t("common.pass"), fail: t("common.fail"),
                   "no-limit": t("common.noLimit"),
                   missing: t("common.notComputed") };
  const tone = status === "pass" ? "pass" : status === "fail" ? "fail" : "unknown";
  const Icon = status === "pass" ? Check : status === "fail" ? X : status === "no-limit" ? Minus : HelpCircle;
  return (
    // `role="img"` and the label are unchanged: the smoke suite reads this pill
    // as getByRole("img", { name: "Fail" }). This is the ONLY pass/fail badge in
    // the app now — there was a second, unreferenced one (StatusBadge.tsx) with
    // hardcoded English labels and its own, different threshold rule; it was
    // deleted rather than left for somebody to wire up by mistake.
    <Badge tone={tone} variant="tag" size="md" role="img" aria-label={labels[status]}>
      {/* Was "✓ / ✗ / – / ?" as text. The word beside it is what carries the
          meaning — colour is never the only signal (WCAG 1.4.1). */}
      <Icon size={12} strokeWidth={2.5} aria-hidden />
      {labels[status]}
    </Badge>
  );
}

function IntegrityPanel({
  integrity,
}: {
  integrity: { cycles: number; crashed: number; unresolved: number } | undefined;
}) {
  const { t } = useI18n();
  if (!integrity) return null;
  const items = [
    { label: t("briefing.cycles"),     count: integrity.cycles,    severity: integrity.cycles > 0 ? "warn" : "pass" },
    { label: t("briefing.crashed"),    count: integrity.crashed,   severity: integrity.crashed > 0 ? "fail" : "pass" },
    { label: t("briefing.unresolved"), count: integrity.unresolved, severity: integrity.unresolved > 0 ? "warn" : "pass" },
  ] as const;

  return (
    <div className="flex flex-wrap gap-3">
      {items.map(({ label, count, severity }) => (
        <div
          key={label}
          className={`status-${count === 0 ? "pass" : severity} flex min-w-32 flex-col items-center rounded-lg px-4 py-2.5`}
        >
          <span
            className="tabular text-xl font-bold leading-none"
          >
            {count}
          </span>
          <span className="mt-1 text-xs">{label}</span>
        </div>
      ))}
    </div>
  );
}

// ── Shared styles ─────────────────────────────────────────────────────────────

const SECTION_HEADING: React.CSSProperties = {
  fontSize: "0.82rem",
  fontWeight: 700,
  textTransform: "uppercase",
  letterSpacing: "0.05em",
  color: "var(--col-text-secondary)",
  margin: "0 0 0.75rem",
};

// The local `TH`/`TD` style objects that used to live here are gone: they are
// the `TH`/`TD` components from the primitive layer now. There were two such
// pairs in this codebase — one here and one in ToolResultView.tsx — with the
// same names, in two files, sharing nothing, and four more tables that styled
// their cells inline rather than reusing either.
