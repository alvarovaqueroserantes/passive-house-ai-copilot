"""Why joined_consumers drops the joins it drops.

joined_consumers counts `resolved` and silently `continue`s on every failure, so
the failure rate has never been measured. Every dropped join is an invisible
route of exactly the kind the reverse cone exists to restore.

The honest denominator is NOT every successor of a 2-D range: a VLOOKUP or a
COUNT consumer was never an INDEX join, and refusing it is correct. This splits
the consumers into families first, then asks how many of the real INDEX joins
resolve, and classifies each refusal by which gate stopped it.

Read-only. Loads a cached compiled graph; no LibreOffice, no recalc.
"""
import re
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent / "phpp-graph"))

from app import phpp_bridge  # noqa: E402
from phpp.analysis import (  # noqa: E402
    _RANGE_ID, _as_call, _col_index, _col_letters, _eval_arith, _parse_range,
    _reproduces, _split_ref, _unwrap_guards, resolve_index_lookup,
)

CACHE = Path(__file__).resolve().parent / "data" / "graph_cache"


def classify(model, coord: str, canonical: str) -> str:
    """Which gate inside resolve_index_lookup refused this consumer."""
    node = model.nodes.get(coord)
    if not node:
        return "no node"
    formula = node.get("formula")
    if not isinstance(formula, str) or not formula.startswith("="):
        return "no formula"
    body = _unwrap_guards(formula[1:].strip())
    call = _as_call(body)
    if not call:
        return "not a single call after unwrap_guards"
    if call[0] != "INDEX":
        return f"top-level call is {call[0]}, not INDEX"
    args = call[1]
    if len(args) not in (2, 3):
        return f"INDEX arity {len(args)}"
    sheet, _ = _split_ref(coord, "")
    table = _parse_range(args[0], sheet)
    if table is None:
        return "first arg is not a parseable range"
    t_sheet, r1, r2, c1, c2 = table
    nodes = model.nodes
    selectors: dict = {}
    if len(args) == 3:
        row_sel = _eval_arith(args[1], sheet, nodes, selectors)
        col_sel = _eval_arith(args[2], sheet, nodes, selectors)
        if row_sel is None:
            return "row selector did not evaluate"
        if col_sel is None:
            return "col selector did not evaluate"
        if row_sel != int(row_sel) or col_sel != int(col_sel):
            return "selector not an integer"
        row_off, col_off = int(row_sel), int(col_sel)
        if not (1 <= row_off <= r2 - r1 + 1) or not (1 <= col_off <= c2 - c1 + 1):
            return "selector out of range"
        target_row, target_col = r1 + row_off - 1, c1 + col_off - 1
    else:
        sel = _eval_arith(args[1], sheet, nodes, selectors)
        if sel is None:
            return "single selector did not evaluate"
        if sel != int(sel):
            return "selector not an integer"
        off = int(sel)
        if r1 == r2:
            target_row, target_col = r1, c1 + off - 1
        elif c1 == c2:
            target_row, target_col = r1 + off - 1, c1
        else:
            return "2-D block with a single selector (ambiguous)"
        if not (r1 <= target_row <= r2) or not (c1 <= target_col <= c2):
            return "selector out of range"
    target = f"{t_sheet}!{_col_letters(target_col)}{target_row}"
    if not _reproduces((nodes.get(target) or {}).get("value"), node.get("value")):
        return "VALUE VERIFICATION failed"
    return "resolved"


def main() -> None:
    caches = sorted(CACHE.glob("*.json.gz"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not caches:
        print("no cached graph")
        return
    target_file = caches[0]
    print(f"loading {target_file.name} ({target_file.stat().st_size / 1e6:.1f} MB)", flush=True)
    t0 = time.time()
    model = phpp_bridge.load_graph(target_file)
    g = model.graph
    print(f"loaded in {time.time() - t0:.1f}s — {g.number_of_nodes():,} nodes, "
          f"{g.number_of_edges():,} edges", flush=True)
    with_formula = sum(1 for n in model.nodes.values()
                       if isinstance(n, dict) and isinstance(n.get("formula"), str))
    with_value = sum(1 for n in model.nodes.values()
                     if isinstance(n, dict) and n.get("value") is not None)
    print(f"nodes carrying a formula: {with_formula:,} | carrying a value: {with_value:,}")

    families: Counter = Counter()
    resolved = 0
    index_candidates = 0
    refusals: Counter = Counter()
    samples: dict[str, list[str]] = {}

    t0 = time.time()
    twod = 0
    for node in list(g.nodes):
        if ":" not in node:
            continue
        m = _RANGE_ID.match(node)
        if m is None:
            continue
        s, c1, r1, c2, r2 = m.group(1), m.group(2), int(m.group(3)), m.group(4), int(m.group(5))
        if r1 == r2 or _col_index(c1) == _col_index(c2):
            continue
        twod += 1
        canonical = (f"{s}!{_col_letters(_col_index(c1))}{r1}:"
                     f"{_col_letters(_col_index(c2))}{r2}")
        for succ in g.successors(node):
            n = model.nodes.get(succ) or {}
            f = n.get("formula") if isinstance(n, dict) else None
            if not isinstance(f, str):
                families["no formula"] += 1
                continue
            up = f.upper()
            has_index = "INDEX(" in up
            has_vlookup = "VLOOKUP(" in up or "HLOOKUP(" in up
            if has_index:
                families["contains INDEX (candidate join)"] += 1
                index_candidates += 1
                why = classify(model, succ, canonical)
                if why == "resolved":
                    res = resolve_index_lookup(model, succ)
                    if res and res.get("target") and \
                            res["table"].replace("$", "") == canonical:
                        resolved += 1
                    else:
                        why = "resolved but against another table"
                if why != "resolved":
                    refusals[why] += 1
                    samples.setdefault(why, [])
                    if len(samples[why]) < 3:
                        samples[why].append(f"{succ}  {f[:160]}")
            elif has_vlookup:
                families["VLOOKUP/HLOOKUP (join family NOT supported)"] += 1
            else:
                families["neither (COUNT/SUM/etc — correctly refused)"] += 1

    dt = time.time() - t0
    print(f"\nscanned {twod:,} 2-D range nodes in {dt:.1f}s\n")
    print("consumer families:")
    total = sum(families.values())
    for fam, n in families.most_common():
        print(f"  {n:>7,}  ({100 * n / max(1, total):>5.1f}%)  {fam}")

    print(f"\nINDEX candidates : {index_candidates:,}")
    print(f"  resolved       : {resolved:,}  ({100 * resolved / max(1, index_candidates):.1f}%)")
    print(f"  refused        : {index_candidates - resolved:,}  "
          f"({100 * (index_candidates - resolved) / max(1, index_candidates):.1f}%)")

    print("\nwhy the INDEX candidates were refused:")
    for why, n in refusals.most_common(20):
        print(f"  {n:>7,}  {why}")

    print("\nsamples per refusal class:")
    for why, rows in list(samples.items())[:8]:
        print(f"\n  [{why}]")
        for r in rows:
            print(f"    {r}")


if __name__ == "__main__":
    main()
