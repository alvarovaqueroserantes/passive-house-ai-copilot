"""X7.3 — where the graph compile's 73 seconds actually go, and what a cache costs.

TWO QUESTIONS, both of which the plan asks to answer with numbers before anyone
proposes a rewrite.

**1. Reading the formulas.** `phpp.build` opens the workbook with
``openpyxl.load_workbook(data_only=False)`` and then walks every formula through
`openpyxl.formula.Tokenizer`. Those are two different costs and they have been
quoted as one. Only one of them is what a calamine/PyO3 shim would replace:
calamine reads FORMULA STRINGS, it does not parse them, so if the Tokenizer is
the larger half then a faster reader buys the smaller half.

**2. Caching the compiled graph.** The store writes gzipped JSON — measured
elsewhere at 13.5 MB and 3.3 s to load, 273 MB resident. `numpy.savez` and Arrow
IPC are the two obvious alternatives. What matters is not only size and time but
whether `node_ids()` comes back in the SAME ORDER, because the graph's edges are
indices into it: a format that reorders is not a faster cache, it is a corrupt
one.

    python ai-svc/scripts/spike_graph_load.py --workbook testdata/phpp/<file>.xlsx

Nothing here is production code and nothing is changed by running it. It prints
numbers and a verdict.
"""
from __future__ import annotations

import argparse
import gzip
import json
import statistics
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "ai-svc"))
sys.path.insert(0, str(REPO / "ai-svc" / "phpp-graph"))


def _rss_mb() -> float:
    try:
        import psutil  # type: ignore
        return round(psutil.Process().memory_info().rss / 1e6, 1)
    except Exception:  # noqa: BLE001
        return -1.0


def time_reading(book: Path) -> dict:
    """openpyxl's read, and the Tokenizer pass, timed APART."""
    import openpyxl
    from openpyxl.formula import Tokenizer

    before = _rss_mb()
    started = time.perf_counter()
    wb = openpyxl.load_workbook(book, data_only=False, read_only=False)
    load_s = time.perf_counter() - started
    after_load = _rss_mb()

    # Collect the formula strings without parsing them — this is the part a
    # calamine reader would do.
    started = time.perf_counter()
    formulas: list[str] = []
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                v = cell.value
                if isinstance(v, str) and v.startswith("="):
                    formulas.append(v)
    walk_s = time.perf_counter() - started

    # And this is the part it would NOT: turning each string into tokens.
    started = time.perf_counter()
    tokens, unparseable = 0, 0
    for f in formulas:
        try:
            tokens += len(Tokenizer(f).items)
        except Exception:  # noqa: BLE001
            # A REAL PROPERTY OF REAL WORKBOOKS, and worth counting rather than
            # crashing on. This file contains e.g. `=hk' + 0.003 * (J30% - Jkm ))`,
            # which Excel stores and openpyxl refuses. The production reader has
            # to survive them, so a timing probe that dies on the first one is
            # measuring a workbook nobody has.
            unparseable += 1
    tokenize_s = time.perf_counter() - started

    return {
        "openpyxl_load_s": round(load_s, 2),
        "cell_walk_s": round(walk_s, 2),
        "tokenizer_s": round(tokenize_s, 2),
        "formulas": len(formulas),
        "tokens": tokens,
        "unparseable_formulas": unparseable,
        "rss_before_mb": before,
        "rss_after_load_mb": after_load,
        "rss_after_tokenize_mb": _rss_mb(),
    }


def _sample_columns(n: int) -> dict:
    """Columnar data shaped like a compiled graph: ids, sheets, formulas, edges."""
    import numpy as np
    rng = np.random.default_rng(7)
    node_ids = [f"Sheet{i % 40}!{chr(65 + i % 26)}{i}" for i in range(n)]
    sheets = [f"Sheet{i % 40}" for i in range(n)]
    formulas = [f"=A{i}*B{i}+SUM(C{i}:D{i})" for i in range(n)]
    src = rng.integers(0, n, size=n * 3)
    dst = rng.integers(0, n, size=n * 3)
    return {"node_ids": node_ids, "sheets": sheets, "formulas": formulas,
            "edge_src": src, "edge_dst": dst}


def time_formats(n: int, runs: int) -> dict:
    import numpy as np
    cols = _sample_columns(n)
    root = Path(tempfile.mkdtemp(prefix="x73_"))
    out: dict = {"nodes": n, "edges": len(cols["edge_src"])}

    # --- gzipped JSON, which is what the store writes today ------------------
    gz = root / "graph.json.gz"
    started = time.perf_counter()
    payload = {k: (v.tolist() if isinstance(v, np.ndarray) else v)
               for k, v in cols.items()}
    with gzip.open(gz, "wt", encoding="utf-8") as fh:
        json.dump(payload, fh)
    out["json_gz_write_s"] = round(time.perf_counter() - started, 2)
    out["json_gz_mb"] = round(gz.stat().st_size / 1e6, 2)

    reads = []
    for _ in range(runs):
        started = time.perf_counter()
        with gzip.open(gz, "rt", encoding="utf-8") as fh:
            back = json.load(fh)
        reads.append(time.perf_counter() - started)
    out["json_gz_read_s"] = round(statistics.median(reads), 2)
    out["json_gz_order_preserved"] = back["node_ids"] == cols["node_ids"]

    # --- numpy .npz ----------------------------------------------------------
    npz = root / "graph.npz"
    started = time.perf_counter()
    np.savez_compressed(
        npz,
        node_ids=np.array(cols["node_ids"], dtype=object),
        sheets=np.array(cols["sheets"], dtype=object),
        formulas=np.array(cols["formulas"], dtype=object),
        edge_src=cols["edge_src"], edge_dst=cols["edge_dst"])
    out["npz_write_s"] = round(time.perf_counter() - started, 2)
    out["npz_mb"] = round(npz.stat().st_size / 1e6, 2)

    reads = []
    for _ in range(runs):
        started = time.perf_counter()
        with np.load(npz, allow_pickle=True) as z:
            ids = z["node_ids"].tolist()
            _ = z["edge_src"]
        reads.append(time.perf_counter() - started)
    out["npz_read_s"] = round(statistics.median(reads), 2)
    out["npz_order_preserved"] = ids == cols["node_ids"]

    # --- Arrow IPC, if pyarrow is here --------------------------------------
    try:
        import pyarrow as pa  # type: ignore
        import pyarrow.ipc as ipc  # type: ignore
    except ImportError:
        out["arrow"] = "pyarrow not installed — not a dependency of this project"
        return out

    arrow = root / "graph.arrow"
    started = time.perf_counter()
    nodes_tbl = pa.table({"node_ids": pa.array(cols["node_ids"]),
                          "sheets": pa.array(cols["sheets"]),
                          "formulas": pa.array(cols["formulas"])})
    with ipc.new_file(arrow, nodes_tbl.schema) as writer:
        writer.write_table(nodes_tbl)
    out["arrow_write_s"] = round(time.perf_counter() - started, 2)
    out["arrow_mb"] = round(arrow.stat().st_size / 1e6, 2)

    reads = []
    for _ in range(runs):
        started = time.perf_counter()
        with ipc.open_file(arrow) as reader:
            tbl = reader.read_all()
            ids = tbl.column("node_ids").to_pylist()
        reads.append(time.perf_counter() - started)
    out["arrow_read_s"] = round(statistics.median(reads), 2)
    out["arrow_order_preserved"] = ids == cols["node_ids"]
    return out


def time_cold_compile(book: Path) -> dict:
    """The five compile stages, with BOTH caches cold.

    `phpp_brain` has instrumented these since Wave 4 and the numbers were never
    put beside the plan's premise. Warm and cold are different runs and only one
    of them is the question: with the on-disk graph cache present, `graph` reads
    a file and the whole shape misleads.
    """
    import tempfile as _tf
    from app import phpp_brain as B
    B._CACHE_DIR = Path(_tf.mkdtemp(prefix="x73_gcache_"))
    B._sessions.clear()
    started = time.perf_counter()
    session = B.get_session(str(book))
    total = time.perf_counter() - started
    stages = B.compile_timings(str(book))
    return {"total_s": round(total, 2),
            "stages_s": {k: round(v, 2) for k, v in stages.items()},
            "nodes": getattr(getattr(session, "graph", None), "node_count", None)}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--workbook", default="",
                    help="the PHPP workbook to read; skipped when absent")
    ap.add_argument("--nodes", type=int, default=300_000,
                    help="node count for the format comparison (the reference "
                         "workbook compiles to ~300k)")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--cold-compile", action="store_true",
                    help="also compile the workbook with both caches cold and "
                         "report the five stage timings (~2.5 minutes)")
    args = ap.parse_args()

    report: dict = {}

    book = Path(args.workbook) if args.workbook else None
    if book is None:
        found = sorted((REPO / "testdata" / "phpp").glob("*.xlsx"))
        book = found[0] if found else None
    if book and book.exists():
        report["workbook"] = book.name
        report["workbook_mb"] = round(book.stat().st_size / 1e6, 2)
        report["reading"] = time_reading(book)
        r = report["reading"]
        total = r["openpyxl_load_s"] + r["cell_walk_s"] + r["tokenizer_s"]
        replaceable = r["openpyxl_load_s"] + r["cell_walk_s"]
        report["reading"]["share_a_faster_reader_could_touch"] = (
            f"{100.0 * replaceable / total:.1f} %" if total else "n/a")
    else:
        report["workbook"] = "NOT FOUND — pass --workbook"

    if args.cold_compile and book and book.exists():
        report["cold_compile"] = time_cold_compile(book)

    report["formats"] = time_formats(args.nodes, args.runs)
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
