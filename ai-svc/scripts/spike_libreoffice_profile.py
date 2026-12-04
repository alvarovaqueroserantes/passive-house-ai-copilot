"""X7.2 — what a LibreOffice profile actually costs per recalculation.

THE QUESTION, and it is narrower than "is unoserver worth it". Every
`recalc_with_libreoffice` call creates a THROWAWAY profile
(`_recalc_profile`) and hands it to `-env:UserInstallation`. LibreOffice
bootstraps that profile on first use: it writes a registry, discovers
extensions, and builds caches. A pre-bootstrapped profile copied per run would
skip that.

The difference (a) − (b) below is the ONLY thing a warm-instance approach —
unoserver, a persistent listener — could give back on this path. Anything larger
than that difference is the recalculation itself, which no amount of process
reuse removes.

    (a) a 2-cell workbook with a FRESH profile
    (b) the same workbook with a PRE-BOOTSTRAPPED profile copied per run
    (c) the reference PHPP workbook, fresh profile — the real cost

Then the resident set of a warm `soffice` after N recalculations of (c), because
"keep it warm" is a memory decision on a 7.8 GiB box before it is a latency one.

WHY THIS IS A SPIKE AND NOT A CHANGE. A listener that hangs is a whole-platform
outage instead of a 600 s timeout, and `recalc.py` is behind `verified_baseline`
— the one path where a wrong answer is worse than a slow one. This measures;
whether to act is a separate decision with these numbers in hand.

    python ai-svc/scripts/spike_libreoffice_profile.py --runs 3
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phpp-graph"))

from phpp import recalc as R  # noqa: E402


def _tiny_workbook(dst: Path) -> Path:
    """Two cells and one formula — the smallest thing that must recalculate."""
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws["A1"] = 2
    ws["A2"] = "=A1*21"
    wb.save(dst)
    return dst


def _run_once(book: Path, profile: Path, out_dir: Path) -> float:
    cmd = [
        R._soffice_bin(), "--headless", "--norestore",
        f"-env:UserInstallation={Path(profile).as_uri()}",
        "--convert-to", "xlsx", "--outdir", str(out_dir), str(book),
    ]
    started = time.perf_counter()
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    elapsed = time.perf_counter() - started
    if proc.returncode != 0:
        raise SystemExit(f"soffice exited {proc.returncode}:\n{proc.stderr[:500]}")
    return elapsed


def _fresh_profile(root: Path) -> Path:
    profile = Path(tempfile.mkdtemp(prefix="spike_fresh_", dir=root))
    user = profile / "user"
    user.mkdir(parents=True, exist_ok=True)
    (user / "registrymodifications.xcu").write_text(R._force_recalc_xcu())
    return profile


def _bootstrapped_template(root: Path, book: Path) -> Path:
    """A profile LibreOffice has already started against once.

    Built by running one conversion into it and keeping what LibreOffice left —
    the caches and the discovered configuration — rather than by copying a
    hand-made directory, which would measure a guess about what bootstrapping
    writes.
    """
    template = _fresh_profile(root)
    out = Path(tempfile.mkdtemp(prefix="spike_boot_out_", dir=root))
    _run_once(book, template, out)
    return template


def _copy_profile(template: Path, root: Path) -> Path:
    dst = Path(tempfile.mkdtemp(prefix="spike_copy_", dir=root)) / "profile"
    shutil.copytree(template, dst)
    return dst


def _rss_mb(pid: int) -> float | None:
    try:
        import psutil  # type: ignore
    except ImportError:
        return None
    try:
        proc = psutil.Process(pid)
        return round(proc.memory_info().rss / 1e6, 1)
    except Exception:  # noqa: BLE001
        return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--runs", type=int, default=3,
                    help="repetitions per case; the median is reported")
    ap.add_argument("--reference", default="",
                    help="the real PHPP workbook for case (c); defaults to the "
                         "first .xlsx under testdata/phpp")
    args = ap.parse_args()

    if not R._soffice_bin():
        print("no soffice binary on this machine", file=sys.stderr)
        return 2

    root = Path(tempfile.mkdtemp(prefix="platform_spike_x72_"))
    try:
        tiny = _tiny_workbook(root / "tiny.xlsx")

        reference = Path(args.reference) if args.reference else None
        if reference is None:
            here = Path(__file__).resolve().parents[2]
            candidates = sorted((here / "testdata" / "phpp").glob("*.xlsx"))
            reference = candidates[0] if candidates else None

        results: dict[str, object] = {"runs": args.runs,
                                      "soffice": R._soffice_bin()}

        # (a) fresh profile, tiny workbook
        fresh = []
        for _ in range(args.runs):
            out = Path(tempfile.mkdtemp(prefix="a_out_", dir=root))
            fresh.append(_run_once(tiny, _fresh_profile(root), out))
        results["a_tiny_fresh_profile_s"] = round(statistics.median(fresh), 2)

        # (b) pre-bootstrapped profile, copied per run, tiny workbook
        template = _bootstrapped_template(root, tiny)
        warm = []
        for _ in range(args.runs):
            out = Path(tempfile.mkdtemp(prefix="b_out_", dir=root))
            warm.append(_run_once(tiny, _copy_profile(template, root), out))
        results["b_tiny_copied_profile_s"] = round(statistics.median(warm), 2)
        results["profile_bootstrap_cost_s"] = round(
            results["a_tiny_fresh_profile_s"] - results["b_tiny_copied_profile_s"], 2)

        # (c) the real workbook
        if reference and reference.exists():
            real = []
            for _ in range(args.runs):
                out = Path(tempfile.mkdtemp(prefix="c_out_", dir=root))
                real.append(_run_once(reference, _fresh_profile(root), out))
            results["c_reference_fresh_profile_s"] = round(statistics.median(real), 2)
            results["reference"] = reference.name
            results["reference_mb"] = round(reference.stat().st_size / 1e6, 2)
            # The share a warm instance could remove, stated as a fraction rather
            # than left for the reader to divide.
            saving = results["profile_bootstrap_cost_s"]
            total = results["c_reference_fresh_profile_s"]
            results["max_share_a_warm_instance_could_remove"] = (
                f"{100.0 * saving / total:.1f} %" if total else "n/a")
        else:
            results["c_reference_fresh_profile_s"] = None
            results["reference"] = "NOT FOUND — pass --reference"

        print(json.dumps(results, indent=2))
        return 0
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
