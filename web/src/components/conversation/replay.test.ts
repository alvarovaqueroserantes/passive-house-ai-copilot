/**
 * Unit tests for components/conversation/replay.ts and turn-model.ts.
 *
 * `replay` is the one W1 module Playwright already reaches (smoke.spec.ts:390),
 * but only through its happy path on real data. What it cannot reach is the
 * defensive half: `toolCallsFromPersisted` exists to survive a malformed or
 * pre-test-7 row, and no browser test can produce one.
 */
import { describe, expect, it } from "vitest";
import { FILE_DISCLAIMER, laneCountsFromLedger, toolCallsFromPersisted } from "./replay";
import { newTurn } from "./turn-model";
import type { EvidenceRef } from "@/lib/types";

const ref = (ref_id: string, lane: string): EvidenceRef =>
  ({ ref_id, kind: "cell", lane, label: ref_id }) as EvidenceRef;

describe("laneCountsFromLedger", () => {
  it("an empty ledger counts nothing", () => {
    expect(laneCountsFromLedger([])).toEqual({});
  });

  it("counts one bucket per lane, keyed exactly as brain.py keys done.lanes", () => {
    expect(
      laneCountsFromLedger([
        ref("a", "file_graph"),
        ref("b", "file_graph"),
        ref("c", "corpus"),
        ref("d", "exact_recalc"),
      ]),
    ).toEqual({ file_graph: 2, corpus: 1, exact_recalc: 1 });
  });

  it('a missing lane becomes "unknown", matching brain.py\'s `or "unknown"`', () => {
    expect(laneCountsFromLedger([{ ref_id: "a", kind: "cell", label: "x" } as EvidenceRef]))
      .toEqual({ unknown: 1 });
  });

  it('an empty-string lane also becomes "unknown" — || not ??', () => {
    expect(laneCountsFromLedger([ref("a", "")])).toEqual({ unknown: 1 });
  });

  it("counts refs, not distinct ref_ids — a ref repeated in the ledger counts twice", () => {
    expect(laneCountsFromLedger([ref("a", "corpus"), ref("a", "corpus")])).toEqual({ corpus: 2 });
  });

  it("does not mutate the ledger it was given", () => {
    const ledger = [ref("a", "corpus")];
    const snapshot = JSON.stringify(ledger);
    laneCountsFromLedger(ledger);
    expect(JSON.stringify(ledger)).toBe(snapshot);
  });
});

describe("FILE_DISCLAIMER", () => {
  it("still says design-stage estimate, and still says not a certification", () => {
    // The one client-side copy of ai-svc/app/toolkit.py's DISCLAIMER. A backend
    // test compares them; this one is the client's own tripwire.
    expect(FILE_DISCLAIMER).toContain("Design-stage estimate");
    expect(FILE_DISCLAIMER.toLowerCase()).toContain("not a passive house certification");
  });
});

describe("toolCallsFromPersisted", () => {
  it("rebuilds a well-formed row", () => {
    expect(toolCallsFromPersisted([{ name: "read_file", args: { file_id: "x" } }])).toEqual([
      { type: "tool_call", id: "replay-0", name: "read_file", args: { file_id: "x" } },
    ]);
  });

  it("an empty array yields no cards", () => {
    expect(toolCallsFromPersisted([])).toEqual([]);
  });

  it("skips every malformed entry rather than crashing the replay", () => {
    const out = toolCallsFromPersisted([
      null,
      undefined,
      "read_file",
      42,
      {},
      { args: { a: 1 } },
      { name: 7 },
      [],
      { name: "audit_file" },
    ]);
    expect(out.length).toBe(1);
    expect(out[0].name).toBe("audit_file");
  });

  it("a missing, null, scalar or array args degrades to an empty object", () => {
    for (const args of [undefined, null, "x", 3, [1, 2]]) {
      expect(toolCallsFromPersisted([{ name: "read_file", args }])[0].args).toEqual({});
    }
  });

  it("ids are unique across a mixed row so React keys never collide", () => {
    const out = toolCallsFromPersisted([
      null,
      { name: "read_file" },
      "junk",
      { name: "audit_file" },
    ]);
    expect(out.map((c) => c.id)).toEqual(["replay-1", "replay-3"]);
    expect(new Set(out.map((c) => c.id)).size).toBe(out.length);
  });

  it("every rebuilt call is typed tool_call and carries no result fields", () => {
    const [call] = toolCallsFromPersisted([{ name: "read_file", args: {} }]);
    expect(call.type).toBe("tool_call");
    // main.py persists only {name, args}: inventing ok/summary/data here would
    // be inventing an outcome that never happened.
    expect(Object.keys(call).sort()).toEqual(["args", "id", "name", "type"]);
  });
});

describe("newTurn", () => {
  it("a user turn is not streaming and has no clock", () => {
    const t = newTurn("user", "how much heating?");
    expect(t.role).toBe("user");
    expect(t.message).toBe("how much heating?");
    expect(t.streaming).toBe(false);
    expect(t.startedAt).toBeUndefined();
  });

  it("an assistant turn streams and starts its elapsed clock", () => {
    const before = Date.now();
    const t = newTurn("assistant");
    expect(t.streaming).toBe(true);
    expect(t.startedAt).toBeGreaterThanOrEqual(before);
    expect(t.startedAt).toBeLessThanOrEqual(Date.now());
  });

  it("both roles start with empty, non-shared tool arrays", () => {
    const a = newTurn("assistant");
    const b = newTurn("assistant");
    expect(a.toolCalls).toEqual([]);
    expect(a.toolResults).toEqual([]);
    a.toolCalls.push({ type: "tool_call", id: "x", name: "read_file", args: {} });
    expect(b.toolCalls).toEqual([]);
  });

  it("ids are unique — the list key must not collide across turns", () => {
    const ids = new Set(Array.from({ length: 200 }, () => newTurn("user").id));
    expect(ids.size).toBe(200);
  });

  it("a fresh turn carries no answer, ledger, lanes or disclaimer", () => {
    const t = newTurn("assistant");
    expect(t.text).toBeUndefined();
    expect(t.ledger).toBeUndefined();
    expect(t.lanes).toBeUndefined();
    expect(t.disclaimer).toBeUndefined();
    expect(t.replayed).toBeUndefined();
  });
});
