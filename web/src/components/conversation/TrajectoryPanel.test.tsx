/**
 * `TrajectoryPanel` (U7) — the fold from `turn_events` rows to rounds, and the
 * three ways a turn honestly has no trace.
 *
 * Two properties this file exists to pin, because both are the kind that a
 * plausible-looking implementation quietly breaks:
 *
 *   1. **A burned round is two groups, not one.** `brain.py` re-enters the loop
 *      WITHOUT advancing `round_i` on a retry, writing a second `round/start`
 *      with the same `round` — its own comment says that is "precisely how a
 *      burned round is visible in the log at all". Grouping by round INDEX
 *      instead of by `round/start` occurrence would merge the two and delete the
 *      retry from the record while still rendering something that looks right.
 *   2. **The three empties stay three.** `enabled: false` is "logging is off";
 *      `enabled: true` with no rows is "no trace was recorded", claiming no
 *      cause, because nothing in the response distinguishes a pruned turn from
 *      one never written. Saying "expired" there would be a fabricated
 *      diagnosis — the failure the citation scrub exists to prevent, restated in
 *      the UI.
 *
 * `groupTrace` is tested as a pure function because it is one: no DOM, no
 * server, no fetch. The component tests then only have to cover the states.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { I18nProvider } from "@/lib/i18n";
import type { TurnTraceEvent, TurnTraceResponse } from "@/lib/api";
import { groupTrace, rowDurationMs, TrajectoryPanel } from "./TrajectoryPanel";

beforeEach(() => {
  localStorage.setItem("platform-locale", "en");
});

/** A `turn_events` row as `conversations._row_to_turn_event` builds one: every
 *  nullable column comes back as `null`, never omitted — the opposite convention
 *  to `events.py`, which drops an unsupplied optional field. A fixture that
 *  omits keys would be testing a shape the route cannot produce. */
let seq = 0;
function row(over: Partial<TurnTraceEvent> = {}): TurnTraceEvent {
  seq += 1;
  return {
    id: `ev${seq}`,
    conversation_id: "c1",
    message_id: null,
    turn_id: "t1",
    seq,
    round: null,
    type: "turn/start",
    name: null,
    t_start: 1000,
    t_end: null,
    ok: null,
    code: null,
    card: null,
    meta: {},
    refs: [],
    ...over,
  };
}

function envelope(over: Partial<TurnTraceResponse> = {}): TurnTraceResponse {
  return {
    conversation_id: "c1",
    scope: "turn",
    turn_id: "t1",
    turns: 1,
    truncated: false,
    enabled: true,
    events: [],
    ...over,
  };
}

// ── the round's own extent (P5) ───────────────────────────────────────────────
//
// The one property worth pinning here is that it is NOT a sum. The loop
// dispatches a round's tool calls CONCURRENTLY, so their durations overlap; an
// implementation that added them up would report a round of three overlapping
// 2 s calls as 6 s, look entirely plausible, and be wrong by 3x on exactly the
// rounds a reader opens this panel to understand.

describe("groupSpanMs — the extent of a round, never the sum of it", () => {
  it("measures overlapping calls once, not once each", () => {
    const rows = groupTrace([
      row({ type: "round/start", round: 0, t_start: 100 }),
      // Three calls, all dispatched at 100 and all finishing by 102.
      row({ type: "tool/call", round: 0, name: "a", t_start: 100, meta: { call_id: "a" } }),
      row({ type: "tool/result", round: 0, t_start: 100, t_end: 102, ok: true, meta: { call_id: "a" } }),
      row({ type: "tool/call", round: 0, name: "b", t_start: 100, meta: { call_id: "b" } }),
      row({ type: "tool/result", round: 0, t_start: 100, t_end: 102, ok: true, meta: { call_id: "b" } }),
      row({ type: "tool/call", round: 0, name: "c", t_start: 100, meta: { call_id: "c" } }),
      row({ type: "tool/result", round: 0, t_start: 100, t_end: 102, ok: true, meta: { call_id: "c" } }),
    ])[0];
    // The sum would be 6000. The round took two seconds.
    expect(rows.spanMs).toBe(2000);
  });

  it("spans from the earliest start to the latest end", () => {
    const g = groupTrace([
      row({ type: "round/start", round: 0, t_start: 10 }),
      row({ type: "tool/call", round: 0, name: "a", t_start: 12, meta: { call_id: "a" } }),
      row({ type: "tool/result", round: 0, t_start: 12, t_end: 13, ok: true, meta: { call_id: "a" } }),
      row({ type: "tool/call", round: 0, name: "b", t_start: 11, meta: { call_id: "b" } }),
      row({ type: "tool/result", round: 0, t_start: 11, t_end: 20, ok: true, meta: { call_id: "b" } }),
    ])[0];
    expect(g.spanMs).toBe(9000); // 11 → 20
  });

  it("is null when nothing in the round was measured", () => {
    // A round whose only row is an unresolved call has no end. `0` there would
    // be a number nobody took, and it would render as "0 ms".
    const g = groupTrace([
      row({ type: "round/start", round: 0, t_start: 5 }),
      row({ type: "tool/call", round: 0, name: "a", t_start: 5, t_end: null, meta: { call_id: "a" } }),
    ])[0];
    expect(g.spanMs).toBeNull();
  });

  it("keeps the row's own epoch bounds so a group can be measured at all", () => {
    const g = groupTrace([
      row({ type: "round/start", round: 0, t_start: 1 }),
      row({ type: "tool/call", round: 0, name: "a", t_start: 2, meta: { call_id: "a" } }),
      row({ type: "tool/result", round: 0, t_start: 2, t_end: 4, ok: true, meta: { call_id: "a" } }),
    ])[0];
    // The merged pair keeps the CALL's start and the RESULT's end.
    expect(g.rows[0].tStart).toBe(2);
    expect(g.rows[0].tEnd).toBe(4);
    expect(g.rows[0].ms).toBe(2000);
  });
});

// ── rowDurationMs ─────────────────────────────────────────────────────────────

describe("rowDurationMs — seconds on the row, milliseconds on the screen", () => {
  it("converts the row's two epoch seconds into milliseconds", () => {
    // `t_start`/`t_end` are `time.time()` floats — seconds. `ToolResultEvent.ms`
    // one field away is already milliseconds; this is where that is reconciled
    // so no caller has to remember which is which.
    expect(rowDurationMs(row({ t_start: 100, t_end: 100.25 }))).toBeCloseTo(250, 6);
  });

  it("returns null — not zero — for a row that has no end", () => {
    // `turn/start` and `round/start` are written with no `t_end` at all. Zero
    // would state a measurement nobody made.
    expect(rowDurationMs(row({ t_start: 100, t_end: null }))).toBeNull();
  });

  it("returns null for an unreadable end rather than NaN", () => {
    expect(
      rowDurationMs(row({ t_start: 100, t_end: Number.NaN })),
    ).toBeNull();
  });
});

// ── groupTrace ────────────────────────────────────────────────────────────────

describe("groupTrace — the shape of a turn", () => {
  it("returns nothing for no events", () => {
    expect(groupTrace([])).toEqual([]);
  });

  it("puts a turn-level row in a group with no round header", () => {
    const groups = groupTrace([row({ type: "turn/start" })]);
    expect(groups).toHaveLength(1);
    expect(groups[0].round).toBeNull();
    expect(groups[0].rows.map((r) => r.type)).toEqual(["turn/start"]);
  });

  it("makes a call and its result ONE row, with the pair's own duration", () => {
    const groups = groupTrace([
      row({ type: "round/start", round: 0, t_start: 10, meta: { attempt: 1 } }),
      row({
        type: "tool/call",
        round: 0,
        name: "read_file",
        t_start: 10,
        meta: { call_id: "c-1", args: {} },
      }),
      row({
        type: "tool/result",
        round: 0,
        name: "read_file",
        t_start: 10,
        t_end: 12.5,
        ok: true,
        card: "read 3 sheets",
        meta: { call_id: "c-1", refs: 3 },
      }),
    ]);
    expect(groups).toHaveLength(1);
    expect(groups[0].rows).toHaveLength(1);
    const [r] = groups[0].rows;
    expect(r.type).toBe("tool/result");
    expect(r.name).toBe("read_file");
    expect(r.ok).toBe(true);
    expect(r.card).toBe("read 3 sheets");
    expect(r.ms).toBeCloseTo(2500, 6);
    expect(r.isCall).toBe(true);
    expect(groups[0].calls).toBe(1);
  });

  it("keeps `tool/call` on a call the turn never resolved, with no duration", () => {
    // A turn cut mid-call. Live this is a spinner; after a reload it is this
    // row, and the un-merged type is the only thing that says so.
    const groups = groupTrace([
      row({ type: "round/start", round: 3 }),
      row({
        type: "tool/call",
        round: 3,
        name: "sweep_changes",
        meta: { call_id: "c-9" },
      }),
    ]);
    expect(groups[0].rows[0].type).toBe("tool/call");
    expect(groups[0].rows[0].ms).toBeNull();
    expect(groups[0].calls).toBe(1);
  });

  it("renders a burned round as TWO groups carrying the same index", () => {
    const groups = groupTrace([
      row({ type: "round/start", round: 3, meta: { attempt: 4 } }),
      row({ type: "tool/call", round: 3, name: "a", meta: { call_id: "x" } }),
      row({ type: "round/start", round: 3, meta: { attempt: 5 } }),
      row({ type: "tool/call", round: 3, name: "b", meta: { call_id: "y" } }),
    ]);
    expect(groups.map((g) => [g.round, g.attempt])).toEqual([
      [3, 4],
      [3, 5],
    ]);
    expect(groups.map((g) => g.rows.map((r) => r.name))).toEqual([["a"], ["b"]]);
  });

  it("counts calls, not rows — a compaction is not a call", () => {
    const groups = groupTrace([
      row({ type: "round/start", round: 1 }),
      row({
        type: "compaction/prune",
        round: 1,
        t_start: 1,
        t_end: 1.01,
        ok: true,
        card: "pruned round 0 · est. 1,877 tokens",
      }),
    ]);
    expect(groups[0].calls).toBe(0);
    expect(groups[0].rows).toHaveLength(1);
    expect(groups[0].rows[0].card).toBe("pruned round 0 · est. 1,877 tokens");
  });

  it("opens a fresh headerless group for `turn/end` after the last round", () => {
    const groups = groupTrace([
      row({ type: "turn/start" }),
      row({ type: "round/start", round: 0 }),
      row({ type: "tool/call", round: 0, name: "a", meta: { call_id: "x" } }),
      row({ type: "turn/end", ok: true, card: "model", t_start: 1, t_end: 60 }),
    ]);
    expect(groups.map((g) => g.round)).toEqual([null, 0, null]);
    expect(groups[2].rows[0].card).toBe("model");
  });

  it("renders an orphan result rather than dropping it", () => {
    // A log viewer that silently discards a row it did not expect is worse than
    // no log viewer: the reader cannot tell "nothing happened" from "I hid it".
    const groups = groupTrace([
      row({ type: "round/start", round: 0 }),
      row({
        type: "tool/result",
        round: 0,
        name: "orphan",
        ok: false,
        code: "tool_error",
        t_start: 1,
        t_end: 2,
        meta: { call_id: "never-announced" },
      }),
    ]);
    expect(groups[0].rows).toHaveLength(1);
    expect(groups[0].rows[0].name).toBe("orphan");
    expect(groups[0].rows[0].code).toBe("tool_error");
    expect(groups[0].rows[0].isCall).toBe(false);
    expect(groups[0].calls).toBe(0);
  });

  it("preserves `seq` order and never re-sorts by time", () => {
    // Tool futures complete out of order, so `t_start` is NOT turn order —
    // `turn_events_for` orders by `seq` for exactly that reason and this keeps
    // what it was given.
    const groups = groupTrace([
      row({ type: "round/start", round: 0 }),
      row({ type: "tool/call", round: 0, name: "slow", t_start: 500, meta: { call_id: "a" } }),
      row({ type: "tool/call", round: 0, name: "fast", t_start: 100, meta: { call_id: "b" } }),
    ]);
    expect(groups[0].rows.map((r) => r.name)).toEqual(["slow", "fast"]);
  });

  it("survives a meta that is not an object, and a non-numeric round", () => {
    // These arrive from `JSON.parse` of a SQLite column that nothing on the way
    // here validates. A log viewer that throws on a malformed row takes the
    // whole panel down with it.
    const groups = groupTrace([
      row({ type: "tool/call", round: null, meta: null as never, name: "x" }),
      row({ type: "tool/result", round: "2" as never, meta: [] as never }),
    ]);
    expect(groups.every((g) => Array.isArray(g.rows))).toBe(true);
    expect(groups.flatMap((g) => g.rows)).toHaveLength(2);
  });

  it("files every input event into exactly one row (minus merged results and round headers)", () => {
    const events = [
      row({ type: "turn/start" }),
      row({ type: "round/start", round: 0 }),
      row({ type: "tool/call", round: 0, name: "a", meta: { call_id: "x" } }),
      row({ type: "tool/result", round: 0, name: "a", meta: { call_id: "x" }, ok: true }),
      row({ type: "compaction/prune", round: 0, ok: true }),
      row({ type: "turn/end", ok: true }),
    ];
    const rows = groupTrace(events).flatMap((g) => g.rows);
    // 6 events → 4 rows: one `round/start` becomes a header, one `tool/result`
    // merges into its call.
    expect(rows).toHaveLength(4);
  });
});

// ── the panel ─────────────────────────────────────────────────────────────────

function mount(over: {
  load?: (cid: string, turnId: string) => Promise<TurnTraceResponse>;
  usage?: Record<string, unknown>;
} = {}) {
  const load =
    over.load ?? vi.fn(async () => envelope({ events: [row({ type: "turn/start" })] }));
  const utils = render(
    <I18nProvider>
      <TrajectoryPanel
        conversationId="c1"
        turnId="t1"
        usage={over.usage}
        load={load}
      />
    </I18nProvider>,
  );
  return { ...utils, load };
}

function toggle() {
  return screen.getByRole("button", { name: "Show or hide the turn trajectory" });
}

describe("TrajectoryPanel — a toggle, not a fourth surface", () => {
  it("fetches nothing until the reader opens it", () => {
    const { load } = mount();
    expect(load).not.toHaveBeenCalled();
    expect(screen.getByText("Show trajectory")).toBeTruthy();
    expect(toggle().getAttribute("aria-expanded")).toBe("false");
  });

  it("asks for THIS turn by id, never for the route's default", async () => {
    // The route defaults to "the latest turn of this conversation". Under any
    // turn but the newest that would caption another turn's rounds as this
    // one's, so the id is always passed.
    const { load } = mount();
    fireEvent.click(toggle());
    await waitFor(() => expect(load).toHaveBeenCalledWith("c1", "t1"));
  });

  it("does not re-fetch when the reader closes and re-opens it", async () => {
    const { load } = mount();
    fireEvent.click(toggle());
    await screen.findByText("Hide trajectory");
    fireEvent.click(toggle());
    fireEvent.click(toggle());
    await waitFor(() => expect(load).toHaveBeenCalledTimes(1));
  });

  it("says the log is off — and does not call that an error", async () => {
    const load = vi.fn(async () => envelope({ enabled: false, events: [] }));
    mount({ load });
    fireEvent.click(toggle());
    expect(
      await screen.findByText(
        "Turn logging is switched off on this server, so no trace was saved for this turn. The answer and its evidence are unaffected.",
      ),
    ).toBeTruthy();
  });

  it("claims NO CAUSE when the log is on and this turn has no rows", async () => {
    // Retention pruned it, or it was never written, and nothing in the response
    // tells the two apart. "Expired" here would be a diagnosis nobody measured.
    const load = vi.fn(async () => envelope({ enabled: true, events: [] }));
    mount({ load });
    fireEvent.click(toggle());
    expect(
      await screen.findByText("No trace was recorded for this turn."),
    ).toBeTruthy();
    expect(screen.queryByText(/no longer stored/)).toBeNull();
  });

  it("does NOT claim the log is off when the envelope simply omits `enabled`", async () => {
    // "Turn logging is switched off on this server" is a claim about the
    // deployment, and only the server is entitled to make it. An older build, a
    // proxy that rewrote the body, or a future envelope shape would make the
    // truthiness form (`!data.enabled`) assert it on no evidence; the explicit
    // `=== false` falls through to the no-cause sentence instead.
    const load = vi.fn(async () => {
      const env = envelope({ events: [] }) as Partial<TurnTraceResponse>;
      delete env.enabled;
      return env as TurnTraceResponse;
    });
    mount({ load });
    fireEvent.click(toggle());
    expect(
      await screen.findByText("No trace was recorded for this turn."),
    ).toBeTruthy();
    expect(screen.queryByText(/switched off/)).toBeNull();
  });

  it("reports a failed load as a failed load, not as an empty turn", async () => {
    const load = vi.fn(async () => {
      throw new Error("conversation not found");
    });
    mount({ load });
    fireEvent.click(toggle());
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe("Could not load the trace for this turn.");
    // And it does not leak the backend's own `detail`, which for a 404 is about
    // the CONVERSATION and would be a statement about the wrong thing.
    expect(screen.queryByText(/conversation not found/)).toBeNull();
  });

  it("retries a failed load when the reader closes and opens it again", async () => {
    const load = vi
      .fn<(cid: string, turnId: string) => Promise<TurnTraceResponse>>()
      .mockRejectedValueOnce(new Error("boom"))
      .mockResolvedValueOnce(envelope({ events: [row({ type: "turn/start" })] }));
    mount({ load });
    fireEvent.click(toggle());
    await screen.findByRole("alert");
    fireEvent.click(toggle()); // close
    fireEvent.click(toggle()); // open again
    await waitFor(() => expect(load).toHaveBeenCalledTimes(2));
    expect(screen.queryByRole("alert")).toBeNull();
  });

  // The middle dot is TEXT, deliberately. P5 briefly made it a flex gap, which
  // looks identical and leaves the round button's accessible name as
  // "Round 01 call1.1 s" — and `smoke.spec.ts` parses the same `textContent`.
  it("renders the round header with its 0-based index and its call count", async () => {
    // Raw index, deliberately: `brain.py`'s `round_i`, `turn_events.round` and
    // `/ops/turns` are all 0-based, and this panel exists to be checkable
    // against them.
    const load = vi.fn(async () =>
      envelope({
        events: [
          row({ type: "round/start", round: 0, meta: { attempt: 1 } }),
          row({ type: "tool/call", round: 0, name: "read_file", meta: { call_id: "a" } }),
          row({
            type: "tool/result",
            round: 0,
            name: "read_file",
            ok: true,
            t_start: 1,
            t_end: 3.5,
            meta: { call_id: "a" },
          }),
        ],
      }),
    );
    mount({ load });
    fireEvent.click(toggle());
    expect(await screen.findByText("Round 0")).toBeTruthy();
    expect(screen.getByText("· 1 call")).toBeTruthy();
    expect(screen.getByText("read_file")).toBeTruthy();
    expect(screen.getByText("2.5 s")).toBeTruthy();
  });

  it("pluralises the call count through the dictionary, not in code", async () => {
    const load = vi.fn(async () =>
      envelope({
        events: [
          row({ type: "round/start", round: 1 }),
          row({ type: "tool/call", round: 1, name: "a", meta: { call_id: "1" } }),
          row({ type: "tool/call", round: 1, name: "b", meta: { call_id: "2" } }),
        ],
      }),
    );
    mount({ load });
    fireEvent.click(toggle());
    expect(await screen.findByText("· 2 calls")).toBeTruthy();
  });

  it("says a duration was not recorded rather than printing a zero nobody measured", async () => {
    const load = vi.fn(async () =>
      envelope({
        events: [
          row({ type: "round/start", round: 0 }),
          row({ type: "tool/call", round: 0, name: "stuck", meta: { call_id: "z" } }),
        ],
      }),
    );
    mount({ load });
    fireEvent.click(toggle());
    expect(await screen.findByText("duration not recorded")).toBeTruthy();
    expect(screen.queryByText("0 ms")).toBeNull();
    // The un-merged wire type is what says the call never came back.
    expect(screen.getByText("tool/call")).toBeTruthy();
  });

  it("prints a failure's machine code, which is the outcome a colour cannot carry", async () => {
    const load = vi.fn(async () =>
      envelope({
        events: [
          row({ type: "round/start", round: 0 }),
          row({ type: "tool/call", round: 0, name: "evaluate_change", meta: { call_id: "q" } }),
          row({
            type: "tool/result",
            round: 0,
            name: "evaluate_change",
            ok: false,
            code: "refused",
            card: "no such lever: window_uw",
            t_start: 5,
            t_end: 5.002,
            meta: { call_id: "q", refused: true },
          }),
        ],
      }),
    );
    mount({ load });
    fireEvent.click(toggle());
    expect(await screen.findByText("refused")).toBeTruthy();
    expect(screen.getByText("no such lever: window_uw")).toBeTruthy();
    expect(screen.getByText("2 ms")).toBeTruthy();
  });

  it("shows the compaction rows the wire stream never carried", async () => {
    const load = vi.fn(async () =>
      envelope({
        events: [
          row({ type: "round/start", round: 2 }),
          row({
            type: "compaction/prune",
            round: 2,
            ok: true,
            t_start: 1,
            t_end: 1.004,
            card: "compacted round 1 · est. 2,603 tokens saved",
          }),
        ],
      }),
    );
    mount({ load });
    fireEvent.click(toggle());
    expect(
      await screen.findByText("compacted round 1 · est. 2,603 tokens saved"),
    ).toBeTruthy();
    expect(screen.getByText("compaction/prune")).toBeTruthy();
    // A compaction is not a call.
    expect(screen.getByText("· 0 calls")).toBeTruthy();
  });

  it("says a turn carries no integrity flags — the one thing silent chips cannot say", async () => {
    mount({ usage: { tool_failures: 0, rounds_used: 3 } });
    fireEvent.click(toggle());
    expect(
      await screen.findByText("No integrity flags on this turn."),
    ).toBeTruthy();
  });

  it("stays quiet about integrity when the turn has flags — the chips said it already", async () => {
    mount({ usage: { tool_failures: 2 } });
    fireEvent.click(toggle());
    await screen.findByText("Hide trajectory");
    expect(screen.queryByText("No integrity flags on this turn.")).toBeNull();
  });

  it("stays quiet about integrity when the turn made no statement at all", async () => {
    // No `usage` means "still streaming, stopped, errored, or a pre-Wave-0 row"
    // — none of which is a turn that was checked and found clean.
    mount({ usage: undefined });
    fireEvent.click(toggle());
    await screen.findByText("Hide trajectory");
    expect(screen.queryByText("No integrity flags on this turn.")).toBeNull();
  });

  it("closes from the panel's own control as well as the toggle", async () => {
    mount();
    fireEvent.click(toggle());
    await screen.findByText("Hide trajectory");
    fireEvent.click(screen.getByRole("button", { name: "Close trajectory panel" }));
    expect(screen.getByText("Show trajectory")).toBeTruthy();
    expect(toggle().getAttribute("aria-expanded")).toBe("false");
  });

  it("translates — the panel is Spanish under the es dictionary", async () => {
    localStorage.setItem("platform-locale", "es");
    const load = vi.fn(async () =>
      envelope({
        events: [
          row({ type: "round/start", round: 0 }),
          row({ type: "tool/call", round: 0, name: "read_file", meta: { call_id: "a" } }),
        ],
      }),
    );
    mount({ load });
    fireEvent.click(
      screen.getByRole("button", { name: "Mostrar u ocultar la trayectoria del turno" }),
    );
    expect(await screen.findByText("Ronda 0")).toBeTruthy();
    expect(screen.getByText("· 1 llamada")).toBeTruthy();
    expect(screen.getByText("duración no registrada")).toBeTruthy();
  });
});


// ── P5: the round is navigable, and the bar is the number ─────────────────────

describe("a round is a disclosure, open by default", () => {
  /** Two rounds, each with one timed call, at very different speeds. */
  function twoRounds() {
    return envelope({
      events: [
        row({ type: "round/start", round: 0, t_start: 100 }),
        row({ type: "tool/call", round: 0, name: "read_file", t_start: 100, meta: { call_id: "a" } }),
        row({ type: "tool/result", round: 0, t_start: 100, t_end: 100.2, ok: true, meta: { call_id: "a" } }),
        row({ type: "round/start", round: 1, t_start: 101 }),
        row({ type: "tool/call", round: 1, name: "sweep_changes", t_start: 101, meta: { call_id: "b" } }),
        row({ type: "tool/result", round: 1, t_start: 101, t_end: 121, ok: true, meta: { call_id: "b" } }),
      ],
    });
  }

  function roundToggle(n: number) {
    return screen.getByRole("button", { name: new RegExp(`Round ${n}`) });
  }

  it("hides nothing on first render", async () => {
    // A tree that starts COLLAPSED hides what the flat list already showed,
    // which is a regression dressed as a feature.
    mount({ load: vi.fn(async () => twoRounds()) });
    fireEvent.click(toggle());
    expect(await screen.findByText("read_file")).toBeTruthy();
    expect(screen.getByText("sweep_changes")).toBeTruthy();
    expect(roundToggle(0).getAttribute("aria-expanded")).toBe("true");
  });

  it("folds one round away without touching the others", async () => {
    mount({ load: vi.fn(async () => twoRounds()) });
    fireEvent.click(toggle());
    await screen.findByText("read_file");
    fireEvent.click(roundToggle(0));
    expect(roundToggle(0).getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByText("read_file")).toBeNull();
    // The other round is untouched — this is a per-round control, not a mode.
    expect(screen.getByText("sweep_changes")).toBeTruthy();
  });

  it("names the round's own extent in the header", async () => {
    mount({ load: vi.fn(async () => twoRounds()) });
    fireEvent.click(toggle());
    await screen.findByText("read_file");
    // Round 1 spans 101 → 121. Its header carries that, so a reader can find
    // the slow round without expanding every one of them.
    expect(roundToggle(1).textContent).toContain("20.0 s");
  });

  it("draws every bar to ONE scale, across rounds", async () => {
    // Per-round scaling would draw the 0.2 s call in round 0 the same length as
    // the 20 s call in round 1 — the opposite of what this panel is opened for.
    const { container } = mount({ load: vi.fn(async () => twoRounds()) });
    fireEvent.click(toggle());
    await screen.findByText("read_file");
    const widths = [...container.querySelectorAll("li span[aria-hidden] > span")]
      .map((el) => parseFloat((el as HTMLElement).style.width));
    expect(widths.length).toBe(2);
    // 200 ms against a 20 000 ms scale is 1%, floored to the 2% visible tick.
    expect(widths[0]).toBe(2);
    expect(widths[1]).toBe(100);
  });

  it("draws no bar for a row nobody measured", async () => {
    // "Too fast to draw" and "not measured" must not look alike. The row says
    // "duration not recorded" in words; drawing a zero-width bar beside it
    // would add a second, wordless claim that it took no time.
    const { container } = mount({
      load: vi.fn(async () =>
        envelope({
          events: [
            row({ type: "round/start", round: 0, t_start: 1 }),
            row({ type: "tool/call", round: 0, name: "stuck", t_start: 1, meta: { call_id: "z" } }),
          ],
        }),
      ),
    });
    fireEvent.click(toggle());
    expect(await screen.findByText("duration not recorded")).toBeTruthy();
    expect(container.querySelectorAll("li span[aria-hidden] > span").length).toBe(0);
  });

  it("does not make a disclosure of a round that has nothing to disclose", async () => {
    // `groupTrace` files a `round/start` with no rows under it — a burned
    // retry, or a round that only pruned context. The header used to render as
    // a chevron button that expanded and collapsed nothing.
    mount({
      load: vi.fn(async () =>
        envelope({
          events: [
            row({ type: "round/start", round: 0, t_start: 1 }),
            row({ type: "round/start", round: 1, t_start: 2 }),
            row({ type: "tool/call", round: 1, name: "read_file", t_start: 2, meta: { call_id: "a" } }),
            row({ type: "tool/result", round: 1, t_start: 2, t_end: 3, ok: true, meta: { call_id: "a" } }),
          ],
        }),
      ),
    });
    fireEvent.click(toggle());
    await screen.findByText("read_file");
    // Round 0 is still SHOWN — "it ran and called nothing" is worth reading —
    // but it is not a control.
    expect(screen.getByText(/Round 0/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Round 0/ })).toBeNull();
    // Round 1 has rows, so it keeps its disclosure.
    expect(screen.getByRole("button", { name: /Round 1/ })).toBeTruthy();
  });

  it("gives the turn-level rows no round header to fold them under", async () => {
    // `turn/start` and `turn/end` carry `round: null`: there is no round to
    // name, and a disclosure with no label is furniture.
    mount({ load: vi.fn(async () => envelope({ events: [row({ type: "turn/start" })] })) });
    fireEvent.click(toggle());
    expect(await screen.findByText("turn/start")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Round/ })).toBeNull();
  });
});
