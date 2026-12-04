"""Statistics for agent-evaluation run records: intervals, pass^k, paired tests.

WHY THIS EXISTS (J-01, 2026-09-30)
----------------------------------
The v1 evaluation reported "4/12" and nothing else. At n=12 the 95 % interval around
that is roughly 10-65 %, so two runs could differ by three rows and still say nothing
about each other — and there was no way to see that from the record. This module is
what turns a run record into a number with its uncertainty attached.

WHICH INTERVAL, AND WHY
-----------------------
**Clopper-Pearson** is the headline: the exact binomial interval, whose coverage is
guaranteed to be at least the nominal 95 % for every true rate and every n. For the
interior counts this evaluation produces it is wider than Wilson (measured in
`tests/test_agent_eval_report.py`; at x=0 or x=n it is not, and what it keeps there
is the coverage guarantee), and wider is the right side to err on: the question this
interval answers is "may we claim the agent got better?", and Wilson's coverage dips
below nominal for some true rates at small n — which is where this evaluation lives.
**Wilson** is printed beside it because it is what the 2026-09-29 external review used
(its "4/12 is 14-61 %" is Wilson), so the two reports can be read against each other.

PAIRED COMPARISON
-----------------
Two runs over the same rows are paired data, and an unpaired test throws that away.
The exact McNemar test uses only the DISCORDANT rows — passed in one run, failed in
the other — and asks whether they split more unevenly than a fair coin would. Rows
that passed or failed in both carry no information about a difference.

Pure Python, no scipy: the gate image does not need a statistics stack to read a
record, and every function here is small enough to check by hand against the
closed forms in `tests/test_agent_eval_report.py`.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from statistics import NormalDist
from typing import Any, Iterable, Optional

#: The scoring dimensions, in report order — `test_agent_eval.SCORE_DIMENSIONS`,
#: restated so the report does not import a module that parametrizes a paid test.
#: `test_agent_eval.py` pins the two together.
DIMENSIONS: tuple[str, ...] = ("tools", "guarantees", "row_usage", "numbers", "lanes",
                               "kpi", "provenance", "direction", "verification")


# ── binomial arithmetic ───────────────────────────────────────────────────────

def _log_pmf(k: int, n: int, p: float) -> float:
    if p <= 0.0:
        return 0.0 if k == 0 else -math.inf
    if p >= 1.0:
        return 0.0 if k == n else -math.inf
    return (math.lgamma(n + 1) - math.lgamma(k + 1) - math.lgamma(n - k + 1)
            + k * math.log(p) + (n - k) * math.log1p(-p))


def binom_cdf(k: int, n: int, p: float) -> float:
    """P(X <= k) for X ~ Binomial(n, p)."""
    if k < 0:
        return 0.0
    if k >= n:
        return 1.0
    return min(1.0, sum(math.exp(_log_pmf(i, n, p)) for i in range(k + 1)))


def _bisect(f, target: float, *, increasing: bool) -> float:
    """The p in [0, 1] where the monotone ``f(p)`` crosses ``target``."""
    lo, hi = 0.0, 1.0
    for _ in range(200):
        mid = (lo + hi) / 2
        above = f(mid) > target
        if above == increasing:
            hi = mid
        else:
            lo = mid
        if hi - lo < 1e-15:
            break
    return (lo + hi) / 2


def _check(x: int, n: int) -> None:
    if not (isinstance(x, int) and isinstance(n, int)) or n < 0 or not 0 <= x <= n:
        raise ValueError(f"need integers 0 <= x <= n, got x={x!r}, n={n!r}")


def clopper_pearson(x: int, n: int, confidence: float = 0.95) -> tuple[float, float]:
    """The exact (Clopper-Pearson) interval for x successes in n trials.

    The lower bound is the p at which seeing x OR MORE successes has probability
    alpha/2; the upper, the p at which seeing x OR FEWER has probability alpha/2.
    Closed forms at the edges: x=0 gives (0, 1-(alpha/2)^(1/n)), x=n the mirror.
    """
    _check(x, n)
    if n == 0:
        return 0.0, 1.0
    alpha = 1.0 - confidence
    lower = 0.0 if x == 0 else _bisect(
        lambda p: 1.0 - binom_cdf(x - 1, n, p), alpha / 2, increasing=True)
    upper = 1.0 if x == n else _bisect(
        lambda p: binom_cdf(x, n, p), alpha / 2, increasing=False)
    return lower, upper


def wilson(x: int, n: int, confidence: float = 0.95) -> tuple[float, float]:
    """The Wilson score interval — for comparison with reports that used it."""
    _check(x, n)
    if n == 0:
        return 0.0, 1.0
    z = NormalDist().inv_cdf(1.0 - (1.0 - confidence) / 2)
    p = x / n
    denominator = 1.0 + z * z / n
    centre = (p + z * z / (2 * n)) / denominator
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denominator
    return max(0.0, centre - half), min(1.0, centre + half)


def mcnemar_exact(b: int, c: int) -> float:
    """Two-sided exact McNemar p-value from the two discordant counts.

    ``b`` rows passed only in run A, ``c`` only in run B. Under "no difference"
    each discordant row is a fair coin, so the p-value is twice the binomial tail
    at min(b, c), capped at 1.
    """
    if b < 0 or c < 0:
        raise ValueError(f"discordant counts must be non-negative, got {b}, {c}")
    n = b + c
    if n == 0:
        return 1.0
    return min(1.0, 2.0 * binom_cdf(min(b, c), n, 0.5))


# ── run records ───────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Attempt:
    """One scored attempt of one row, whichever record version it came from."""

    row_id: str
    attempt: int
    passed: bool
    failed_dims: tuple[str, ...]
    lang: str
    family: Optional[str]
    category: str
    seconds: float
    cost_usd: float
    models: tuple[str, ...]
    echoed_numbers: int = 0


def load_record(path: Path | str) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _dims_from_problems(problems: Iterable[str]) -> tuple[str, ...]:
    """The failing dimensions a v1 record names in its "[dim] ..." prefixes.

    The oldest records carry problems with no prefix at all; they are counted as
    `unclassified` rather than guessed into a dimension.
    """
    dims = []
    for problem in problems:
        text = str(problem)
        dim = text[1:text.index("]")] if text.startswith("[") and "]" in text else "unclassified"
        if dim not in dims:
            dims.append(dim)
    return tuple(dims)


def _models(usage: Any) -> tuple[str, ...]:
    by_model = (usage or {}).get("by_model") if isinstance(usage, dict) else None
    return tuple(sorted(by_model)) if isinstance(by_model, dict) else ()


def attempts(record: dict, meta: Optional[dict[str, dict]] = None) -> dict[str, list[Attempt]]:
    """``{row id: [Attempt, ...]}`` sorted by attempt number, for v1 and v2 records.

    ``meta`` supplies lang / family / category for rows whose record does not carry
    them (every v1 record); the record's own values win when present.
    """
    meta = meta or {}
    out: dict[str, list[Attempt]] = {}
    for row_id, turn in (record.get("turns") or {}).items():
        if not isinstance(turn, dict):
            continue
        info = {**(meta.get(row_id) or {}),
                **{k: turn[k] for k in ("lang", "family", "category") if turn.get(k)}}
        raw = turn.get("attempts")
        if not isinstance(raw, list):  # v1: the turn IS its only attempt
            raw = [{**turn, "attempt": 1}]
        rows = []
        for item in raw:
            problems = list(item.get("problems") or [])
            dims_map = item.get("dims")
            failed = (tuple(d for d, state in dims_map.items() if state == "FAIL")
                      if isinstance(dims_map, dict) else _dims_from_problems(problems))
            passed = item.get("passed")
            setup = item.get("setup") if isinstance(item.get("setup"), dict) else {}
            rows.append(Attempt(
                row_id=row_id,
                attempt=int(item.get("attempt") or 1),
                passed=bool(passed) if passed is not None else not problems,
                failed_dims=failed,
                lang=str(info.get("lang") or "en"),
                family=info.get("family"),
                category=str(info.get("category") or "uncategorised"),
                seconds=float(item.get("seconds") or 0.0) + float(setup.get("seconds") or 0.0),
                cost_usd=float(item.get("cost_usd") or 0.0) + float(setup.get("cost_usd") or 0.0),
                models=tuple(sorted(set(item.get("served_models") or _models(item.get("usage")))
                                    | set(setup.get("served_models") or ()))),
                echoed_numbers=len(item.get("echoed_numbers") or ()),
            ))
        out[row_id] = sorted(rows, key=lambda a: a.attempt)
    return out


def declared_repeats(record: dict, by_row: dict[str, list[Attempt]]) -> int:
    """The k a record was run at: its own `repeats`, else the most attempts any row has."""
    k = record.get("repeats")
    if isinstance(k, int) and k >= 1:
        return k
    return max((len(a) for a in by_row.values()), default=1) or 1


def pass_hat_k(by_row: dict[str, list[Attempt]], k: int) -> tuple[int, int, list[str]]:
    """``(rows passing ALL of their first k attempts, complete rows, incomplete ids)``.

    pass^k, not pass@k: a row counts only if every one of k fresh attempts passed.
    A row with fewer than k attempts is not a failure and not a pass — it was not
    measured k times — so it is excluded and named.
    """
    complete = {rid: a[:k] for rid, a in by_row.items() if len(a) >= k}
    incomplete = sorted(rid for rid, a in by_row.items() if len(a) < k)
    passed = sum(1 for a in complete.values() if all(x.passed for x in a))
    return passed, len(complete), incomplete


def _rate(x: int, n: int) -> dict:
    lo, hi = clopper_pearson(x, n)
    wlo, whi = wilson(x, n)
    return {"x": x, "n": n, "rate": (x / n) if n else None,
            "clopper_pearson": [lo, hi], "wilson": [wlo, whi]}


def summarise(record: dict, *, meta: Optional[dict[str, dict]] = None,
              k: Optional[int] = None) -> dict:
    """Everything the report prints about one record, as plain data."""
    by_row = attempts(record, meta)
    k = k or declared_repeats(record, by_row)
    passing, n, incomplete = pass_hat_k(by_row, k)
    complete = {rid: a[:k] for rid, a in by_row.items() if len(a) >= k}
    first = [a[0] for a in by_row.values() if a and a[0].attempt == 1]
    every = [one for a in by_row.values() for one in a]

    dims: dict[str, dict[str, int]] = {}
    for dim in (*DIMENSIONS, "unclassified"):
        failing_attempts = sum(1 for a in every if dim in a.failed_dims)
        failing_rows = sum(1 for a in by_row.values() if any(dim in x.failed_dims for x in a))
        if failing_attempts or dim in DIMENSIONS:
            dims[dim] = {"attempts": failing_attempts, "rows": failing_rows}

    def grouped(key) -> dict[str, dict]:
        groups: dict[str, list[list[Attempt]]] = {}
        for a in complete.values():
            groups.setdefault(str(key(a[0])), []).append(a)
        return {g: _rate(sum(1 for a in rows if all(x.passed for x in a)), len(rows))
                for g, rows in sorted(groups.items())}

    families: dict[str, dict[str, dict]] = {}
    for a in complete.values():
        if a[0].family:
            families.setdefault(a[0].family, {})[a[0].lang] = {
                "row": a[0].row_id, "passed": sum(1 for x in a if x.passed), "of": len(a),
                "pass_k": all(x.passed for x in a)}

    return {
        "measured_on": record.get("measured_on"),
        "run_ids": sorted({str(t.get("run_id")) for t in (record.get("turns") or {}).values()
                           if isinstance(t, dict) and t.get("run_id")}),
        "k": k,
        "rows": len(by_row),
        "attempts": len(every),
        "pass_k": _rate(passing, n),
        "incomplete_rows": incomplete,
        "pass_at_1": _rate(sum(1 for a in first if a.passed), len(first)),
        "attempt_pass_rate": (sum(1 for a in every if a.passed) / len(every)) if every else None,
        "pass_any_k": _rate(sum(1 for a in complete.values() if any(x.passed for x in a)), n),
        "dimensions": dims,
        "by_category": grouped(lambda a: a.category),
        "by_language": grouped(lambda a: a.lang),
        "families": dict(sorted(families.items())),
        "served_models": sorted({m for a in every for m in a.models}
                                | set(record.get("served_models") or ())),
        "seconds": sum(a.seconds for a in every),
        "cost_usd": sum(a.cost_usd for a in every),
        "echoed_number_attempts": sum(1 for a in every if a.echoed_numbers),
    }


def row_outcomes(record: dict, *, meta: Optional[dict[str, dict]] = None,
                 attempt: Optional[int] = None) -> dict[str, bool]:
    """One pass/fail per row: pass^k by default, or one named attempt."""
    by_row = attempts(record, meta)
    if attempt is not None:
        return {rid: a[attempt - 1].passed for rid, a in by_row.items()
                if len(a) >= attempt and a[attempt - 1].attempt == attempt}
    k = declared_repeats(record, by_row)
    return {rid: all(x.passed for x in a[:k]) for rid, a in by_row.items() if len(a) >= k}


def compare(record_a: dict, record_b: dict, *, meta: Optional[dict[str, dict]] = None,
            attempt: Optional[int] = None) -> dict:
    """Paired comparison of two records over the rows both measured."""
    a = row_outcomes(record_a, meta=meta, attempt=attempt)
    b = row_outcomes(record_b, meta=meta, attempt=attempt)
    common = sorted(set(a) & set(b))
    only_a = sorted(r for r in common if a[r] and not b[r])
    only_b = sorted(r for r in common if b[r] and not a[r])
    both = sum(1 for r in common if a[r] and b[r])
    sa, sb = summarise(record_a, meta=meta), summarise(record_b, meta=meta)
    return {
        "outcome": f"attempt {attempt}" if attempt else "pass^k",
        "common_rows": len(common),
        "unpaired_rows": sorted(set(a) ^ set(b)),
        "a": _rate(sum(1 for r in common if a[r]), len(common)),
        "b": _rate(sum(1 for r in common if b[r]), len(common)),
        "both_pass": both,
        "both_fail": len(common) - both - len(only_a) - len(only_b),
        "passed_only_in_a": only_a,
        "passed_only_in_b": only_b,
        "mcnemar_p": mcnemar_exact(len(only_a), len(only_b)),
        "k": [sa["k"], sb["k"]],
        "served_models": [sa["served_models"], sb["served_models"]],
    }


# ── ASCII rendering (a Windows console is cp1252; see test_console_safe_output) ──

def _pct(value: Optional[float]) -> str:
    return "n/a" if value is None else f"{100 * value:.1f}%"


def format_rate(rate: dict) -> str:
    lo, hi = rate["clopper_pearson"]
    wlo, whi = rate["wilson"]
    return (f"{rate['x']}/{rate['n']} = {_pct(rate['rate'])} "
            f"[95% CP {_pct(lo)}-{_pct(hi)}; Wilson {_pct(wlo)}-{_pct(whi)}]")


def format_summary(summary: dict, *, title: str = "") -> str:
    k = summary["k"]
    lines = [f"== {title or 'run record'} ==",
             f"measured_on {summary['measured_on']}  k={k}  rows={summary['rows']}  "
             f"attempts={summary['attempts']}  run_ids={','.join(summary['run_ids']) or '-'}",
             f"served models: {', '.join(summary['served_models']) or 'unknown'}",
             f"time ~{summary['seconds'] / 60:.1f} min  cost ~${summary['cost_usd']:.4f}",
             f"pass^{k}      {format_rate(summary['pass_k'])}",
             f"pass@1      {format_rate(summary['pass_at_1'])}",
             f"any-of-{k}    {format_rate(summary['pass_any_k'])}",
             f"per-attempt {_pct(summary['attempt_pass_rate'])} (attempts of one row are "
             f"correlated: no interval is claimed for this line)"]
    if summary["incomplete_rows"]:
        lines.append(f"incomplete (fewer than {k} attempts, excluded from pass^{k}): "
                     f"{', '.join(summary['incomplete_rows'])}")
    if summary["echoed_number_attempts"]:
        lines.append(f"attempts where a number echoed from the question was exempted: "
                     f"{summary['echoed_number_attempts']}")
    lines.append("failing dimensions (attempts / rows):")
    for dim, counts in summary["dimensions"].items():
        lines.append(f"  {dim:<13}{counts['attempts']:>4} / {counts['rows']}")
    for heading, key in (("by category (pass^k)", "by_category"),
                         ("by language (pass^k)", "by_language")):
        lines.append(f"{heading}:")
        for group, rate in summary[key].items():
            lines.append(f"  {group:<15}{format_rate(rate)}")
    if summary["families"]:
        lines.append("paraphrase families (passed/attempts per language, * = pass^k):")
        for family, langs in summary["families"].items():
            cells = "  ".join(
                f"{lang}:{v['passed']}/{v['of']}{'*' if v['pass_k'] else ''}"
                for lang, v in sorted(langs.items()))
            lines.append(f"  {family:<27}{cells}")
    return "\n".join(lines)


def format_comparison(result: dict, *, names: tuple[str, str] = ("A", "B")) -> str:
    a, b = names
    lines = [f"== paired comparison ({result['outcome']}) over {result['common_rows']} "
             f"common rows ==",
             f"{a}: {format_rate(result['a'])}",
             f"{b}: {format_rate(result['b'])}",
             f"both pass {result['both_pass']}  both fail {result['both_fail']}  "
             f"only {a} {len(result['passed_only_in_a'])}  only {b} "
             f"{len(result['passed_only_in_b'])}",
             f"exact McNemar p = {result['mcnemar_p']:.4f} (two-sided, discordant rows only)"]
    if result["passed_only_in_a"]:
        lines.append(f"passed only in {a}: {', '.join(result['passed_only_in_a'])}")
    if result["passed_only_in_b"]:
        lines.append(f"passed only in {b}: {', '.join(result['passed_only_in_b'])}")
    if result["unpaired_rows"]:
        lines.append(f"not paired (measured in one record only): "
                     f"{', '.join(result['unpaired_rows'])}")
    if result["k"][0] != result["k"][1]:
        lines.append(f"WARNING: the records were run at different k ({result['k'][0]} vs "
                     f"{result['k'][1]}); pass^k outcomes are not like for like")
    if result["served_models"][0] != result["served_models"][1]:
        lines.append(f"NOTE: served models differ: {result['served_models'][0]} vs "
                     f"{result['served_models'][1]}")
    return "\n".join(lines)
