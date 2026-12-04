"""What the spill path actually costs and buys, read from `turn_events` (A3.10).

WHY A SCRIPT AND NOT A TEST
---------------------------
The question is empirical and about production, not about code: **when a tool result
is too big for the payload budget, the render is stored and replaced by a locator —
does anything ever read it back?** A test can only answer that about a fixture.

Reads `turn_events`, which the platform already writes, so this costs ZERO tokens and
runs against a copy of the live database without touching a model.

WHAT TO DO WITH THE ANSWER
--------------------------
* **Spills happen and `read_result` follows them.** The tool is earning its place;
  tune its budget.
* **Spills happen and nothing reads them back.** The model is not missing what was
  cut, so the thing to tune is the COMPACTION KEEP-SET — what survives into the next
  round — not the spill tool. Storing a render nobody reads is work and disk for
  nothing.
* **Spills never happen.** The payload budget is never the binding constraint on this
  workload, and the whole path is untested in production. That is worth knowing
  before anyone optimises it.

Usage:
    PLATFORM_DB_PATH=<a copy> ai-svc/.venv/Scripts/python.exe ai-svc/scripts/measure_spill.py
    ai-svc/.venv/Scripts/python.exe ai-svc/scripts/measure_spill.py --db path/to/arx.sqlite3
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import sqlite3
import sys
from pathlib import Path

#: Substrings that mark a stored render in a `tool/result` row. `SPILL_KEY` is the
#: payload key the model is handed instead of the render; `LOCATOR_PREFIX` is what
#: `read_result` is given back. Read from the modules rather than typed here, so a
#: rename cannot make this script quietly report zero.
def _markers() -> tuple[str, str]:
    repo = Path(__file__).resolve().parents[2]
    if str(repo / "ai-svc") not in sys.path:
        sys.path.insert(0, str(repo / "ai-svc"))
    try:
        from app import spill
        from app.brain import SPILL_KEY
        return SPILL_KEY, spill.LOCATOR_PREFIX
    except Exception as exc:  # noqa: BLE001 — the script still runs standalone
        print(f"(could not import the app to read the markers: {exc}; "
              "falling back to literals)", file=sys.stderr)
        return "stored_result", "spill:"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default=os.environ.get("PLATFORM_DB_PATH")
                    or str(Path(__file__).resolve().parents[2] / "data" / "arx.sqlite3"))
    args = ap.parse_args(argv)

    db = Path(args.db)
    if not db.exists():
        print(f"no database at {db}")
        return 1

    spill_key, locator_prefix = _markers()
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row

    try:
        cols = [r[1] for r in con.execute("PRAGMA table_info(turn_events)")]
    except sqlite3.Error:
        print("this database has no turn_events table")
        return 1
    if not cols:
        print("this database has no turn_events table")
        return 1

    turns = con.execute("SELECT COUNT(DISTINCT turn_id) c FROM turn_events").fetchone()["c"]
    results = con.execute(
        "SELECT COUNT(*) c FROM turn_events WHERE type='tool/result'").fetchone()["c"]

    by_tool: collections.Counter = collections.Counter()
    spilled: collections.Counter = collections.Counter()
    reads = 0
    spill_turns: set[str] = set()
    read_turns: set[str] = set()

    for r in con.execute("SELECT * FROM turn_events WHERE type IN ('tool/call','tool/result')"):
        name = r["name"] or "?"
        if r["type"] == "tool/result":
            by_tool[name] += 1
        blob = " ".join(str(r[c] or "") for c in ("meta_json", "refs_json", "card")
                        if c in cols)
        if spill_key in blob or locator_prefix in blob:
            spilled[name] += 1
            spill_turns.add(r["turn_id"])
        if name == "read_result":
            reads += 1
            read_turns.add(r["turn_id"])

    print(f"database            {db}")
    print(f"turns               {turns}")
    print(f"tool results        {results}")
    print()
    print("tool results by name")
    for name, n in by_tool.most_common():
        mark = f"   ({spilled[name]} spilled)" if spilled[name] else ""
        print(f"  {n:5d}  {name}{mark}")
    print()
    total_spills = sum(spilled.values())
    print(f"results whose render was stored   {total_spills}")
    print(f"read_result calls                 {reads}")
    print(f"turns with a spill                {len(spill_turns)}")
    print(f"turns that read one back          {len(read_turns & spill_turns)}")
    print()

    if total_spills == 0:
        print("VERDICT: the spill path was never taken in this history. The payload")
        print("budget is not the binding constraint on this workload, so the tool is")
        print("untested in practice -- worth knowing before anyone tunes it.")
    elif reads == 0:
        print("VERDICT: renders are stored and NOTHING reads them back. The model is")
        print("not missing what was cut, so tune the compaction keep-set rather than")
        print("the spill tool -- storing a render nobody reads is work for nothing.")
    else:
        ratio = reads / total_spills
        print(f"VERDICT: {reads} reads against {total_spills} spills ({ratio:.0%}).")
        print("The tool is earning its place; its budget is the thing to tune.")

    if turns < 100:
        print()
        print(f"CAVEAT: {turns} turns is a small sample, and a developer's database is")
        print("not production traffic. Re-run this against a production backup before")
        print("acting on the verdict.")
    con.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
