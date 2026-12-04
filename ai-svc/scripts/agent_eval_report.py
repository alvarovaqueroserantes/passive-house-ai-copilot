#!/usr/bin/env python3
"""Read agent-evaluation run records: pass^k with exact intervals, and paired runs.

    python ai-svc/scripts/agent_eval_report.py run_a.json
    python ai-svc/scripts/agent_eval_report.py run_a.json run_b.json
    python ai-svc/scripts/agent_eval_report.py run_a.json run_b.json --attempt 1
    python ai-svc/scripts/agent_eval_report.py run_a.json --json

One record: pass^k (every one of k fresh attempts passed), pass@1 and any-of-k, each
with an exact Clopper-Pearson 95 % interval and the Wilson interval beside it; failing
attempts and rows per scoring dimension; pass^k by category and by language; and each
paraphrase family's result per language. Two records: the same for each, plus a paired
comparison over the rows both measured — exact McNemar on the discordant rows, which
are named. See `ai-svc/tests/agent_eval_stats.py` for why Clopper-Pearson leads.

Reads only the JSON records and the gold set's metadata (`tests/agent_gold.py`, which
imports nothing from `app`). It spends nothing and touches no database, so it is safe
beside a running backend or a live evaluation. Output is ASCII: a Windows console is
cp1252, and a report that dies printing its own result reads as a failed run.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tests.agent_eval_stats import (  # noqa: E402 — the path above makes these importable
    compare, format_comparison, format_summary, load_record, summarise)
from tests.agent_gold import EVAL_SET  # noqa: E402


def gold_meta() -> dict[str, dict]:
    """lang / family / category per row id, for records that do not carry them (v1)."""
    return {r.id: {"lang": r.lang, "family": r.family, "category": r.category}
            for r in EVAL_SET}


def _ascii(text: str) -> str:
    return text.encode("ascii", "replace").decode("ascii")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Summarise one agent-evaluation run record, or compare two.")
    parser.add_argument("records", nargs="+", type=Path, help="one or two run records")
    parser.add_argument("--k", type=int, default=None,
                        help="score pass^k at this k instead of the record's own repeats")
    parser.add_argument("--attempt", type=int, default=None,
                        help="compare one attempt number instead of pass^k")
    parser.add_argument("--json", action="store_true", help="print machine-readable JSON")
    args = parser.parse_args(argv)
    if len(args.records) > 2:
        parser.error("pass one record, or two to compare")
    if args.k is not None and args.k < 1:
        parser.error("--k must be at least 1")
    if args.attempt is not None and args.attempt < 1:
        parser.error("--attempt must be at least 1")

    meta = gold_meta()
    records = []
    for path in args.records:
        try:
            records.append(load_record(path))
        except (OSError, json.JSONDecodeError) as exc:
            print(_ascii(f"cannot read {path}: {exc}"), file=sys.stderr)
            return 2

    summaries = [summarise(r, meta=meta, k=args.k) for r in records]
    comparison = (compare(records[0], records[1], meta=meta, attempt=args.attempt)
                  if len(records) == 2 else None)

    if args.json:
        print(json.dumps({"summaries": summaries, "comparison": comparison},
                         indent=2, ensure_ascii=True))
        return 0

    blocks = [format_summary(s, title=str(path)) for s, path in zip(summaries, args.records)]
    if comparison is not None:
        blocks.append(format_comparison(
            comparison, names=(args.records[0].name, args.records[1].name)))
    print(_ascii("\n\n".join(blocks)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
