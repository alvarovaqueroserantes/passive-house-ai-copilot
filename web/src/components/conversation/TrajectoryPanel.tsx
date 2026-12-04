/**
 * The Trajectory panel (Wave 3 / U7) — what a turn actually DID, read back off
 * disk after the stream is gone.
 *
 * **It is a toggle inside `AssistantBubble`, not a fourth surface.** `page.tsx`
 * declares `type Surface = "briefing" | "conversation" | "graph"` and this adds
 * no fourth entry: a turn's shape belongs beside that turn, not in a nav item
 * the reader has to carry a turn id to.
 *
 * WHAT IT SHOWS THAT LIVE EVENTS CANNOT. `ToolActivity` already narrates every
 * `tool_call`/`tool_result` while a turn streams, and a replayed turn rebuilds
 * those cards from `StoredMessage.tool_calls` — a `{name, args}` log with no
 * outcome, no timing and nothing that never produced a tool result. The
 * `turn_events` table has three kinds of row the wire stream never gave the
 * client and the message log cannot hold:
 *
 *   * `round/start` — the loop's own round boundaries, including the SECOND
 *     `round/start` with the same `round` that a burned retry writes. That
 *     duplicate is the only way a burned round is visible at all, so this panel
 *     groups per `round/start` OCCURRENCE and renders two "Round 3" groups
 *     rather than merging them into one and erasing the retry.
 *   * `compaction/prune` — context the loop dropped between rounds, with
 *     `_compaction_card`'s one-line "est." summary. Nothing else in the product
 *     shows that the turn shrank its own memory.
 *   * a `tool/call` with no `tool/result` — a call the turn was cut in the
 *     middle of. Live, that is a spinner; after a reload it is this row.
 *
 * WHAT IT DELIBERATELY DOES NOT SHOW: a tool's payload. `turn_events` persists
 * `meta`/`refs`, never `data`, so no card can be rendered from a row and this
 * panel does not pretend one can. It prints the row's own `card` text — a
 * clipped summary, a refusal, an `answer_source`, an "est." line — which is
 * free text the server wrote, not a payload the client re-interprets.
 *
 * THREE WAYS A TURN HAS NO TRACE, kept apart on purpose. An explicit
 * `enabled: false` means the log is switched off (`trajectory.loggingOff`) —
 * `=== false`, never `!enabled`, because that sentence is a claim about the
 * deployment and only the server is entitled to make it. Anything else with no
 * rows says `trajectory.empty`, which claims no cause at all: retention may have
 * pruned the turn or it may never have been written, and NOTHING in the response
 * distinguishes those two. Guessing "expired" there would be a fabricated
 * diagnosis of exactly the kind the citation scrub exists to prevent — which is
 * why `trajectory.expired` and `trajectory.retentionPolicy` are minted in
 * i18n.tsx and deliberately used by nothing here: the first has no signal to key
 * on, and the second needs the `{turns}`/`{days}` numbers the trace envelope
 * does not carry. Printing the 100/90 defaults instead would be a claim about
 * somebody else's deployment, which that key's own comment forbids.
 */
"use client";
import { useEffect, useRef, useState } from "react";
import { getTurnTrace, type TurnTraceEvent, type TurnTraceResponse } from "@/lib/api";
import { ChevronRight, X } from "lucide-react";
import { cn } from "@/lib/cn";
import { useI18n } from "@/lib/i18n";
import { formatOwnDuration } from "./ToolActivity";
import { integrityFlags } from "./IntegrityChips";

// ── the pure fold: rows out of the log ────────────────────────────────────────

/** One line of the panel. A `tool/call` and its `tool/result` are ONE row, not
 *  two: they describe one call, and the pair carries a single duration between
 *  them (`t_start` on the call is `call_started`, `t_end` on the result is
 *  `finished_at`). Splitting them would double every round's apparent length. */
export interface TraceRow {
  key: string;
  /** The wire `type` this row currently represents. A merged pair becomes
   *  `"tool/result"`; a call that never resolved KEEPS `"tool/call"`, which is
   *  the whole signal that the turn was cut in the middle of it. */
  type: string;
  /** The tool's name on a `tool/*` row, `null` elsewhere. */
  name: string | null;
  ok: boolean | null;
  /** `evidence.ERROR_CODES`-vocabulary machine name, or a refusal kind. Present
   *  on every failure and absent on every success (`code=None if ok else …` at
   *  brain.py:4794), which makes it the readable failure signal this panel has —
   *  see the note on the ok/fail strings U8 did not mint. */
  code: string | null;
  card: string | null;
  /** This row's own wall clock in ms, or `null` when the row has no `t_end`.
   *  `null` is not zero: `turn/start` and `round/start` are written with no end
   *  at all, and an unresolved `tool/call` never got one. */
  ms: number | null;
  /** True when this row began life as a `tool/call` — what `TraceGroup.calls`
   *  counts, and what stays true after a `tool/result` merges into it. */
  isCall: boolean;
  /** The row's own epoch bounds, in **seconds**, exactly as the log wrote them,
   *  or `null` where the log wrote none. Kept so a GROUP can be measured: a
   *  round's extent is `min(tStart) → max(tEnd)` across its rows, which cannot
   *  be recovered from `ms` alone. Never rendered directly — `ms` is the
   *  displayable form and `rowDurationMs` is the one conversion. */
  tStart: number | null;
  tEnd: number | null;
}

/** One `round/start`-to-`round/start` span, or the turn-level rows either side
 *  of every round (`turn/start`, `turn/end`), which carry `round: null`. */
export interface TraceGroup {
  key: string;
  /** The loop's own round index, **0-based and rendered raw**. `brain.py`'s
   *  `round_i` starts at 0, `turn_events.round` stores it, `/ops/turns` reports
   *  it, and this panel exists to be checkable against those. A friendlier
   *  1-based label would make the first cross-check disagree with the database,
   *  which is a worse defect than an unfamiliar "Round 0". */
  round: number | null;
  /** `round/start`'s `meta.attempt` (= `rounds_used`), which separates a burned
   *  retry from the round it retried — both carry the same `round`. */
  attempt: number | null;
  rows: TraceRow[];
  /** How many of `rows` are tool calls. Not `rows.length`: a compaction row is
   *  not a call, and a round that pruned context but called nothing is honestly
   *  "0 calls". */
  calls: number;
  /**
   * How long this round's rows actually span, in ms, or `null`.
   *
   * **The extent, NOT the sum.** The loop dispatches a round's tool calls
   * concurrently, so their durations overlap; adding them up would report a
   * round of three 2 s calls as 6 s when it took 2. `max(tEnd) - min(tStart)`
   * across the rows is what the log can honestly support.
   *
   * It is also NOT a `round/start`→`round/end` measurement, because there is no
   * such pair: `round/start` is written with no `t_end` at all. So this is the
   * observed extent of the work filed under the round, which is a slightly
   * smaller claim than "how long the round took" and is the one the data makes.
   *
   * `null` when no row in the group carries both bounds — a round whose rows are
   * all unresolved calls has nothing to measure, and a `0` there would be a
   * number nobody took.
   */
  spanMs: number | null;
}

function meta(e: TurnTraceEvent): Record<string, unknown> {
  return e.meta && typeof e.meta === "object" && !Array.isArray(e.meta)
    ? (e.meta as Record<string, unknown>)
    : {};
}

function callIdOf(e: TurnTraceEvent): string | null {
  const v = meta(e).call_id;
  return typeof v === "string" && v ? v : null;
}

/** `(t_end - t_start)` in ms, or `null`.
 *
 *  The row carries epoch **seconds** (`time.time()`), unlike `ToolResultEvent.ms`
 *  which is already milliseconds — the two live one field apart on the same
 *  concept and the conversion is here so no caller has to remember which is
 *  which. `null` whenever either end is missing or unreadable, so the caller
 *  prints "duration not recorded" instead of a `0` nobody measured or a `NaN`
 *  nobody can read. */
export function rowDurationMs(e: TurnTraceEvent): number | null {
  const a = e.t_start;
  const b = e.t_end;
  if (typeof a !== "number" || !Number.isFinite(a)) return null;
  if (typeof b !== "number" || !Number.isFinite(b)) return null;
  return (b - a) * 1000;
}

/**
 * Group a turn's rows the way the loop produced them.
 *
 * The input arrives in `seq` order (`turn_events_for` orders by turn start, then
 * `seq`, then rowid) and this preserves it — it never re-sorts, because `seq` is
 * the ONLY correct order: tool futures complete out of order, so `t_start` would
 * shuffle a round's calls into a sequence that never happened.
 *
 * Pure and exported so the grouping is testable without a DOM, a server or a
 * fetch. Total: every input event lands in exactly one row, and a `tool/result`
 * whose `call_id` matches nothing becomes its own row rather than being dropped
 * — a log viewer that silently discards a row it did not expect is worse than no
 * log viewer.
 */
export function groupTrace(events: TurnTraceEvent[]): TraceGroup[] {
  const groups: TraceGroup[] = [];
  const calls = new Map<string, TraceRow>();
  let current: TraceGroup | null = null;

  events.forEach((e, i) => {
    const type = typeof e.type === "string" ? e.type : "";
    const round = typeof e.round === "number" && Number.isFinite(e.round) ? e.round : null;

    if (type === "round/start") {
      const attempt = meta(e).attempt;
      current = {
        key: `r${i}`,
        round,
        attempt:
          typeof attempt === "number" && Number.isFinite(attempt) ? attempt : null,
        rows: [],
        calls: 0,
        spanMs: null,
      };
      groups.push(current);
      // The `round/start` itself is the group's HEADER, not a row inside it.
      return;
    }

    if (type === "tool/result") {
      const cid = callIdOf(e);
      const row = cid === null ? undefined : calls.get(cid);
      if (row) {
        row.type = "tool/result";
        row.ok = e.ok ?? null;
        row.code = e.code ?? null;
        if (e.card !== null && e.card !== undefined) row.card = e.card;
        if (!row.name && typeof e.name === "string") row.name = e.name;
        row.ms = rowDurationMs(e);
        // The result carries the END of the pair; the call carried the start.
        row.tEnd = typeof e.t_end === "number" && Number.isFinite(e.t_end) ? e.t_end : null;
        return;
      }
      // falls through: an orphan result is rendered rather than dropped.
    }

    // A row joins the open group when they agree about the round; otherwise it
    // opens one. That is what puts `turn/start` in a headerless group before
    // round 0 and `turn/end` in another after the last round, and what keeps a
    // stray round-carrying row from being filed under the wrong round.
    if (current === null || current.round !== round) {
      current = { key: `g${i}`, round, attempt: null, rows: [], calls: 0, spanMs: null };
      groups.push(current);
    }

    const row: TraceRow = {
      key: typeof e.id === "string" && e.id ? e.id : `e${i}`,
      type,
      name: typeof e.name === "string" && e.name ? e.name : null,
      ok: e.ok ?? null,
      code: e.code ?? null,
      card: e.card ?? null,
      ms: rowDurationMs(e),
      isCall: type === "tool/call",
      tStart: typeof e.t_start === "number" && Number.isFinite(e.t_start) ? e.t_start : null,
      tEnd: typeof e.t_end === "number" && Number.isFinite(e.t_end) ? e.t_end : null,
    };
    current.rows.push(row);
    if (row.isCall) {
      current.calls += 1;
      const cid = callIdOf(e);
      if (cid !== null) calls.set(cid, row);
    }
  });

  for (const g of groups) g.spanMs = groupSpanMs(g.rows);
  return groups;
}

/** See `TraceGroup.spanMs`: the extent of the rows, never the sum of them. */
export function groupSpanMs(rows: TraceRow[]): number | null {
  let lo = Infinity;
  let hi = -Infinity;
  for (const r of rows) {
    if (r.tStart !== null && r.tStart < lo) lo = r.tStart;
    if (r.tEnd !== null && r.tEnd > hi) hi = r.tEnd;
  }
  if (!Number.isFinite(lo) || !Number.isFinite(hi) || hi < lo) return null;
  return (hi - lo) * 1000;
}

// ── the panel ─────────────────────────────────────────────────────────────────

type LoadState = "idle" | "loading" | "error" | "loaded";

export function TrajectoryPanel({
  conversationId,
  turnId,
  usage,
  load,
}: {
  conversationId: string;
  /** The BACKEND's turn id (`Turn.serverTurnId`). Required, never defaulted —
   *  the route's own default is "the latest turn", which for any turn but the
   *  newest would show one turn's trace under another turn's answer. */
  turnId: string;
  /** The turn's `done.usage`, used for one thing only: saying out loud that a
   *  turn carries no integrity flags. The flags themselves are chips in the
   *  bubble's footer; silence there is correct (a permanent "0 mismatches"
   *  badge trains the reader to ignore the place it appears) but silence cannot
   *  distinguish "clean" from "not looked at". Inside a panel the reader
   *  deliberately opened, it can be said. */
  usage?: Record<string, unknown>;
  /** Injected for tests; production passes nothing and gets `getTurnTrace`.
   *
   *  The fallback is resolved INSIDE the effect, not as a default parameter, and
   *  that is not style. A default parameter is evaluated on every render of this
   *  component, so it would touch the `@/lib/api` binding on every render of
   *  every assistant bubble — including in a test file whose `vi.mock` of that
   *  module does not list `getTurnTrace` (Conversation.test.tsx's factory
   *  returns three exports), where vitest makes reading a missing export throw.
   *  Resolved in the effect, the binding is touched only when a reader actually
   *  opens a panel.
   *
   *  Whatever is passed must be a STABLE reference: it is in the effect's
   *  dependency list, and an inline arrow would re-run the fetch every render. */
  load?: (cid: string, turnId: string) => Promise<TurnTraceResponse>;
}) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const [state, setState] = useState<LoadState>("idle");
  const [data, setData] = useState<TurnTraceResponse | null>(null);
  // The (conversation, turn) pair the current `data` describes. Guards against
  // re-fetching the same trace when the parent re-renders, and — because it is
  // cleared on failure — lets closing and re-opening retry a failed load.
  const loadedKey = useRef<string | null>(null);

  useEffect(() => {
    if (!open) return;
    const key = `${conversationId}\x00${turnId}`;
    if (loadedKey.current === key) return;
    loadedKey.current = key;
    let cancelled = false;
    setState("loading");
    (load ?? getTurnTrace)(conversationId, turnId)
      .then((res) => {
        if (cancelled) return;
        setData(res);
        setState("loaded");
      })
      .catch(() => {
        if (cancelled) return;
        // No message from the exception is shown. `ApiError` carries the
        // backend's own `detail`, and a 404 there is "conversation not found" —
        // rendering that under a turn the user is looking at would be a
        // statement about the wrong thing. One honest sentence instead.
        loadedKey.current = null;
        setData(null);
        setState("error");
      });
    return () => {
      cancelled = true;
    };
  }, [open, conversationId, turnId, load]);

  const groups = data ? groupTrace(data.events ?? []) : [];
  // The longest single row in the TURN, so every bar in the panel is drawn to
  // one scale. Per-round scaling would make a 200 ms call in a quiet round look
  // like the 30 s call in a busy one, which is the opposite of what a reader
  // opens this panel to see.
  const scaleMs = groups.reduce(
    (m, g) => g.rows.reduce((n2, r) => (r.ms !== null && r.ms > n2 ? r.ms : n2), m),
    0,
  );
  const clean = usage !== undefined && integrityFlags(usage).length === 0;
  // `=== false`, not `!data.enabled`. "Turn logging is switched off on this
  // server" is a CLAIM about the deployment, and the only thing entitled to make
  // it is the server saying so. An envelope that omits the field — an older
  // build, a proxy that rewrote the body, a future shape — would make the
  // truthiness form assert it on no evidence, and the reader has no way to tell
  // an asserted diagnosis from a reported one. Anything but an explicit `false`
  // falls through to `trajectory.empty`, which claims no cause at all.
  const loggingOff = data?.enabled === false;

  return (
    <div>
      <button
        onClick={() => {
          if (!open && state === "error") loadedKey.current = null;
          setOpen(!open);
        }}
        aria-expanded={open}
        aria-label={t("trajectory.toggleAria")}
        className={cn(
          "inline-flex min-h-9 items-center gap-1.5 rounded-md px-1",
          "border-0 bg-transparent text-xs font-semibold text-text-secondary",
          "cursor-pointer hover:text-foreground",
          "focus-ring",
        )}
      >
        <ChevronRight
          size={13}
          strokeWidth={2}
          aria-hidden
          className={cn(
            "shrink-0 transition-transform duration-(--motion-fast) ease-(--ease-out)",
            open && "rotate-90",
          )}
        />
        {open ? t("trajectory.hide") : t("trajectory.show")}
      </button>

      {open && (
        <section
          aria-label={t("trajectory.title")}
          className="mt-2 overflow-hidden rounded-lg border border-border bg-surface-sunken"
        >
          <div className="flex items-start gap-2 border-b border-border px-3 py-2">
            <div className="min-w-0 flex-1">
              <div className="text-sm font-semibold">{t("trajectory.title")}</div>
              <div className="mt-0.5 text-2xs text-text-muted">{t("trajectory.subtitle")}</div>
            </div>
            <button
              onClick={() => setOpen(false)}
              aria-label={t("trajectory.close")}
              className="flex size-8 shrink-0 cursor-pointer items-center justify-center rounded border-0 bg-transparent text-text-muted hover:bg-surface hover:text-foreground focus-ring"
            >
              <X size={14} strokeWidth={2} aria-hidden />
            </button>
          </div>

          <div className="px-3 py-2.5">
            {state === "loading" && (
              <p style={NOTE_STYLE}>{t("trajectory.loading")}</p>
            )}
            {state === "error" && (
              <p role="alert" style={{ ...NOTE_STYLE, color: "var(--col-fail)" }}>
                {t("trajectory.loadFailed")}
              </p>
            )}
            {state === "loaded" && loggingOff && (
              <p style={NOTE_STYLE}>{t("trajectory.loggingOff")}</p>
            )}
            {state === "loaded" && data && !loggingOff && groups.length === 0 && (
              <p style={NOTE_STYLE}>{t("trajectory.empty")}</p>
            )}
            {state === "loaded" && data && !loggingOff && groups.length > 0 && (
              <ol
                // See IntegrityChips: `list-style: none` costs the list role in
                // Safari, so both lists here declare it.
                role="list"
                className="m-0 flex list-none flex-col gap-2 p-0"
              >
                {groups.map((g) => (
                  <TraceGroupView key={g.key} group={g} scaleMs={scaleMs} />
                ))}
              </ol>
            )}

            {/* The one thing the silent footer chips cannot say. Rendered only
                for a turn that HAS a usage dict: absent usage means the turn
                made no such statement (still streaming, stopped, errored, or a
                pre-Wave-0 row), which is not the same fact as a clean turn. */}
            {state === "loaded" && clean && (
              <p style={{ ...NOTE_STYLE, marginTop: groups.length > 0 ? "0.6rem" : 0 }}>
                <span className="font-semibold">{t("integrity.title")}</span>
                {" — "}
                <span>{t("integrity.clean")}</span>
              </p>
            )}
          </div>
        </section>
      )}
    </div>
  );
}

// Kept as a style object rather than a class: it is spread with an override at
// two call sites (`{...NOTE_STYLE, color: fail}` and a conditional margin), and
// re-pointed at the scale so it agrees with the rest of the panel.
const NOTE_STYLE: React.CSSProperties = {
  margin: 0,
  fontSize: "var(--fs-xs)",
  lineHeight: 1.5,
  color: "var(--text-muted)",
};

/**
 * One round, as a disclosure.
 *
 * OPEN by default, and that is the deliberate half. A tree that starts collapsed
 * hides information the flat list already showed, which is a regression dressed
 * as a feature; a tree that starts open loses nothing and lets a reader fold
 * away the rounds they have finished with. A twenty-round turn is the case this
 * exists for, and it is also the case where nothing may be hidden by default.
 *
 * The turn-level rows (`turn/start`, `turn/end`) carry `round: null` and get no
 * header — there is no round to name and nothing to collapse them under.
 */
function TraceGroupView({ group, scaleMs }: { group: TraceGroup; scaleMs: number }) {
  const { t, locale } = useI18n();
  const [open, setOpen] = useState(true);
  const span = formatOwnDuration(group.spanMs, t, locale);

  const rows = (
    <ul role="list" className="m-0 list-none p-0">
      {group.rows.map((row) => (
        <TraceRowView key={row.key} row={row} scaleMs={scaleMs} />
      ))}
    </ul>
  );

  if (group.round === null) return <li>{rows}</li>;

  // A ROUND THAT DID NOTHING IS NOT A DISCLOSURE. `groupTrace` files a
  // `round/start` with no rows under it — a burned retry, or a round that only
  // pruned context — and the header was still rendered as a chevron button that
  // expands and collapses nothing. A control that visibly does nothing twice
  // teaches a reader the panel is broken, which is the same complaint the rail
  // strip earned. The round still SHOWS, because "round 3 ran and called
  // nothing" is a fact worth reading; it just is not a button.
  if (group.rows.length === 0) {
    return (
      <li className="flex min-h-8 items-center gap-1.5 px-1 pl-[1.375rem] text-2xs font-semibold text-text-secondary">
        {t("trajectory.round", { n: group.round })}
        <span className="font-normal text-text-muted">
          {" · "}
          {t("trajectory.roundManyCalls", { n: 0 })}
        </span>
        {span && (
          <span
            title={t("trajectory.roundSpanLabel")}
            className="tabular ml-auto shrink-0 font-normal text-text-muted"
          >
            {span}
          </span>
        )}
      </li>
    );
  }

  return (
    <li>
      <button
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        className={cn(
          "flex w-full min-h-8 items-center gap-1.5 rounded px-1 text-left",
          "border-0 bg-transparent text-2xs font-semibold text-text-secondary",
          "cursor-pointer hover:bg-surface focus-ring",
        )}
      >
        <ChevronRight
          size={12}
          strokeWidth={2}
          aria-hidden
          className={cn(
            "shrink-0 transition-transform duration-(--motion-fast) ease-(--ease-out)",
            open && "rotate-90",
          )}
        />
        {t("trajectory.round", { n: group.round })}
        {/* A TEXT separator, not a flex gap, and that is the point.
            P5 first replaced this with `gap-1.5`, which looks the same and
            leaves the button's accessible NAME as "Round 01 call1.1 s" — three
            facts run together with nothing between them. `textContent` is what
            a screen reader reads and what `smoke.spec.ts` parses, and neither
            can see a gap. */}
        <span className="font-normal text-text-muted">
          {" · "}
          {group.calls === 1
            ? t("trajectory.roundOneCall")
            : t("trajectory.roundManyCalls", { n: group.calls })}
        </span>
        {/* The round's EXTENT, and only when the log supports one. See
            `TraceGroup.spanMs`: it is not the sum of the rows, because the loop
            runs a round's calls concurrently. */}
        {span && (
          <span
            title={t("trajectory.roundSpanLabel")}
            className="tabular ml-auto shrink-0 font-normal text-text-muted"
          >
            {span}
          </span>
        )}
      </button>
      {open && rows}
    </li>
  );
}

function TraceRowView({ row, scaleMs }: { row: TraceRow; scaleMs: number }) {
  const { t, locale } = useI18n();
  // One formatter for both surfaces: `ToolActivity`'s own-duration string. The
  // units differ at the source (a wire `ms`, a row's two epoch seconds) and are
  // reconciled in `rowDurationMs` above, so the STRING can be identical — a
  // second copy here is how "1.0 s" and "1000 ms" end up on one screen.
  const duration = formatOwnDuration(row.ms, t, locale);
  const failed = row.ok === false;
  return (
    <li
      className="flex flex-wrap items-baseline gap-1.5 py-0.5 text-xs text-text-secondary"
    >
      {row.name && (
        <code
          style={{
            fontSize: "0.7rem",
            color: failed ? "var(--col-fail)" : "var(--col-text)",
          }}
        >
          {row.name}
        </code>
      )}
      {/* The wire `type`, shown only when it is NOT a resolved tool call —
          i.e. for `turn/*`, `compaction/*`, and for a `tool/call` that never
          got a result, which is exactly the anomaly worth naming. A machine
          vocabulary, printed as data (monospace) rather than translated as
          prose, the same way a tool's name is. */}
      {row.type !== "tool/result" && (
        <code className="text-2xs text-text-muted">
          {row.type}
        </code>
      )}
      <span
        title={t("trajectory.durationLabel")}
        className="text-text-muted tabular"
      >
        {duration ?? t("trajectory.durationUnknown")}
      </span>
      {/* The same measured number, drawn.
          A column of "1.9 s / 0.2 s / 31.4 s" makes a reader compare digits; a
          bar makes the slow call the thing your eye lands on, which is what
          somebody opens a trajectory to find. `aria-hidden` because the figure
          beside it already carries the fact — this is redundancy for the eye,
          not a second claim, and never the only signal (WCAG 1.4.1).
          Drawn only when there is a measurement AND a scale to draw it against:
          a full-width bar on the only timed row in a turn would say "this was
          the slow one" about a set of one. */}
      {row.ms !== null && scaleMs > 0 && (
        <span
          aria-hidden
          className="h-1 w-10 shrink-0 overflow-hidden rounded-full bg-surface"
        >
          <span
            className={cn(
              "block h-full rounded-full",
              failed ? "bg-(--status-fail)" : "bg-accent-solid",
            )}
            // `max(2%)` so a 3 ms row is a visible tick rather than nothing:
            // "too fast to draw" and "not measured" must not look alike, and
            // the row above already distinguishes them in words.
            style={{ width: `${Math.max(2, (row.ms / scaleMs) * 100)}%` }}
          />
        </span>
      )}
      {/* Present on every failure and on no success, so it carries the outcome
          for a reader who cannot see the colour. U8 minted no ok/failed string
          pair, and `common.pass`/`common.fail` are the Passive-House verdict
          ("Cumple"/"No cumple") — using those here would tell a Spanish reader
          that a tool call COMPLIES. Reported rather than mistranslated. */}
      {row.code && (
        <code className="text-2xs text-(--status-fail)">
          {row.code}
        </code>
      )}
      {row.card && (
        <span
          className="text-text-muted basis-full break-words"
        >
          {row.card}
        </span>
      )}
    </li>
  );
}
