"""Measure the peak container memory of a compile + LibreOffice recalc.

Answers the one open sizing question left by the hand-off notes: after the graph
compaction (1,752 MB -> 273 MB) and the reranker arena cap (3.6 GiB -> 1.8 GiB),
what is the peak a single session actually reaches when it compiles a real
workbook and drives a headless recalc?

Method: run compile_graph() then recalc_workbook() against the real project
workbook, and read the container's cgroup v2 memory.peak — which captures the
soffice subprocess spike that a per-process RSS reading cannot (soffice is a
separate process inside the same cgroup).
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

# Inside the image the app is at /srv/ai-svc; on a host it is this file's repo.
sys.path.insert(0, "/srv/ai-svc")


def cgroup_mb(what: str) -> float:
    try:
        with open(f"/sys/fs/cgroup/memory.{what}") as f:
            return int(f.read().strip()) / (1024 ** 2)
    except OSError:
        return -1.0


def rss_mb() -> float:
    with open("/proc/self/status") as f:
        for line in f:
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) / 1024.0
    return -1.0


def main() -> int:
    wb = "/srv/testdata/phpp/PHPP_EN_V10.6_Variants_AKTUELL.xlsx"
    if not Path(wb).exists():
        raise SystemExit(f"workbook absent: {wb}")

    print(f"baseline:              cgroup={cgroup_mb('current'):.1f} MB  RSS={rss_mb():.1f} MB", flush=True)

    from app import phpp_bridge

    print(f"after import:          cgroup={cgroup_mb('current'):.1f} MB  RSS={rss_mb():.1f} MB", flush=True)

    t = time.time()
    graph = phpp_bridge.compile_graph(wb)
    print(f"graph compiled {time.time()-t:.1f}s:  cgroup={cgroup_mb('current'):.1f} MB  RSS={rss_mb():.1f} MB", flush=True)
    del graph

    t = time.time()
    out = phpp_bridge.recalc_workbook(wb)
    print(f"recalc done {time.time()-t:.1f}s -> {Path(out).name}", flush=True)
    print(f"after recalc:          cgroup={cgroup_mb('current'):.1f} MB  RSS={rss_mb():.1f} MB", flush=True)
    print(f"PEAK (whole run):      cgroup={cgroup_mb('peak'):.1f} MB", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
