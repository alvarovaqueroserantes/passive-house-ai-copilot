"""The agent-evaluation statistics and the report CLI, against known answers.

Every interval and p-value below is checked against a value that does not come from
this code: a closed form (Clopper-Pearson at x=0 and x=n is 1-(alpha/2)^(1/n)), a
textbook table (5/10 is 18.7-81.3 %), or the external review's own figure (4/12 is
13.8-60.9 % Wilson). An interval function that only agreed with itself would be the
mirror `test_agent_eval.py` warns about.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from tests import agent_eval_stats as stats

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


# ── intervals ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("x,n,lo,hi", [
    (4, 12, 0.099246, 0.651124),
    (5, 10, 0.187086, 0.812914),
    (20, 57, 0.229146, 0.488687),
    (45, 57, 0.661130, 0.886210),
])
def test_clopper_pearson_matches_known_intervals(x, n, lo, hi):
    got = stats.clopper_pearson(x, n)
    assert got == pytest.approx((lo, hi), abs=1e-6), got


@pytest.mark.parametrize("n", [1, 10, 57])
def test_clopper_pearson_edges_are_the_closed_form(n):
    edge = 0.025 ** (1 / n)
    assert stats.clopper_pearson(0, n) == pytest.approx((0.0, 1 - edge), abs=1e-9)
    assert stats.clopper_pearson(n, n) == pytest.approx((edge, 1.0), abs=1e-9)


def test_wilson_matches_the_external_reviews_figure():
    """The 2026-09-29 review's "4/12 has a 95 % interval of ~14-61 %"."""
    assert stats.wilson(4, 12) == pytest.approx((0.138120, 0.609378), abs=1e-6)
    assert stats.wilson(0, 10) == pytest.approx((0.0, 0.277533), abs=1e-6)


def test_clopper_pearson_is_wider_than_wilson_for_interior_counts():
    """Why it leads: conservative at small n, where this evaluation lives.

    INTERIOR counts only, and that restriction is a measurement: the first version
    of this test included 57/57 and failed, because at x=n Clopper-Pearson's lower
    bound is (alpha/2)^(1/n) = 93.7 % while Wilson's is 93.7 % minus a little — the
    exact interval is the NARROWER one at the edge. What it guarantees there is
    coverage, not width.
    """
    for x, n in [(4, 12), (1, 10), (5, 10), (20, 57), (56, 57)]:
        (clo, chi), (wlo, whi) = stats.clopper_pearson(x, n), stats.wilson(x, n)
        assert chi - clo >= whi - wlo, (x, n)
    (clo, _), (wlo, _) = stats.clopper_pearson(57, 57), stats.wilson(57, 57)
    assert clo > wlo, "at x=n the exact lower bound is the tighter one"


def test_intervals_refuse_impossible_counts():
    for x, n in [(-1, 5), (6, 5), (1.5, 3)]:
        with pytest.raises(ValueError):
            stats.clopper_pearson(x, n)


# ── the paired test ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("b,c,p", [
    (1, 9, 0.021484375),   # 2 * (1 + 10) / 1024
    (0, 6, 0.03125),       # 2 / 64
    (5, 0, 0.0625),        # 2 / 32
    (2, 8, 0.109375),
    (3, 3, 1.0),
    (0, 0, 1.0),
])
def test_exact_mcnemar_matches_the_binomial_tail(b, c, p):
    assert stats.mcnemar_exact(b, c) == pytest.approx(p, abs=1e-12)
    assert stats.mcnemar_exact(c, b) == pytest.approx(p, abs=1e-12), "two-sided: symmetric"


# ── pass^k over a record ──────────────────────────────────────────────────────

def _attempt(n: int, passed: bool, dims=()) -> dict:
    return {"attempt": n, "passed": passed, "seconds": 10.0, "cost_usd": 0.01,
            "served_models": ["deepseek-v4-flash"],
            "dims": {d: ("FAIL" if d in dims else "ok") for d in stats.DIMENSIONS},
            "problems": [f"[{d}] x" for d in dims]}


def _record(rows: dict[str, list[dict]], *, k: int = 3, **row_meta) -> dict:
    return {"schema": 2, "repeats": k, "measured_on": "2026-09-30",
            "turns": {rid: {"run_id": "r", **row_meta.get(rid, {}), "attempts": a}
                      for rid, a in rows.items()}}


def test_pass_hat_k_counts_only_rows_that_passed_every_attempt():
    """tau-bench's point: pass@1 can look fine while pass^k collapses."""
    record = _record({
        "A": [_attempt(1, True), _attempt(2, True), _attempt(3, True)],
        "B": [_attempt(1, True), _attempt(2, False, ["kpi"]), _attempt(3, True)],
        "C": [_attempt(1, True), _attempt(2, True), _attempt(3, False, ["numbers"])],
        "D": [_attempt(1, False, ["tools"]), _attempt(2, False, ["tools"]), _attempt(3, False, ["tools"])],
    })
    s = stats.summarise(record)
    assert (s["pass_k"]["x"], s["pass_k"]["n"]) == (1, 4), "only A passed all three"
    assert (s["pass_at_1"]["x"], s["pass_at_1"]["n"]) == (3, 4)
    assert (s["pass_any_k"]["x"], s["pass_any_k"]["n"]) == (3, 4)
    assert s["attempt_pass_rate"] == pytest.approx(7 / 12)
    assert s["dimensions"]["tools"] == {"attempts": 3, "rows": 1}
    assert s["dimensions"]["kpi"] == {"attempts": 1, "rows": 1}


def test_a_row_measured_fewer_than_k_times_is_excluded_and_named():
    record = _record({
        "A": [_attempt(1, True), _attempt(2, True), _attempt(3, True)],
        "B": [_attempt(1, True)],
    })
    s = stats.summarise(record)
    assert (s["pass_k"]["x"], s["pass_k"]["n"]) == (1, 1)
    assert s["incomplete_rows"] == ["B"]
    assert (s["pass_at_1"]["x"], s["pass_at_1"]["n"]) == (2, 2), "pass@1 still counts B"


def test_a_v1_record_is_one_attempt_per_row_with_prefixed_dimensions():
    """The committed 2026-09-29 record's shape, including its unprefixed problems."""
    v1 = {"measured_on": "2026-09-29", "turns": {
        "K1": {"problems": ["[numbers] numbers with no ledger entry: [1.2]"],
               "usage": {"by_model": {"deepseek-v4-flash": {}}}, "seconds": 50.7},
        "C1": {"problems": ["citation_value_mismatches=4 (wanted 0)"], "usage": {}},
        "C2": {"problems": [], "usage": {"by_model": {"deepseek-v4-pro": {}}}},
    }}
    s = stats.summarise(v1, meta={"K1": {"lang": "en", "category": "knowledge"}})
    assert s["k"] == 1 and (s["pass_k"]["x"], s["pass_k"]["n"]) == (1, 3)
    assert s["dimensions"]["numbers"]["attempts"] == 1
    assert s["dimensions"]["unclassified"]["attempts"] == 1
    assert s["served_models"] == ["deepseek-v4-flash", "deepseek-v4-pro"]
    assert s["by_category"]["knowledge"]["n"] == 1


def test_families_and_languages_are_broken_down():
    rows = {rid: [_attempt(1, ok), _attempt(2, ok), _attempt(3, ok)]
            for rid, ok in (("W1", True), ("W1-es", True), ("W1-de", False))}
    meta = {"W1": {"lang": "en", "family": "heating_demand_read", "category": "kpi_read"},
            "W1-es": {"lang": "es", "family": "heating_demand_read", "category": "kpi_read"},
            "W1-de": {"lang": "de", "family": "heating_demand_read", "category": "kpi_read"}}
    s = stats.summarise(_record(rows), meta=meta)
    family = s["families"]["heating_demand_read"]
    assert family["de"]["pass_k"] is False and family["es"]["pass_k"] is True
    assert s["by_language"]["de"]["x"] == 0 and s["by_language"]["en"]["x"] == 1


def test_the_paired_comparison_counts_only_discordant_rows():
    a = _record({r: [_attempt(1, True)] for r in "ABCDEFGHIJ"}, k=1)
    b_rows = {r: [_attempt(1, r == "A")] for r in "ABCDEFGHIJ"}
    b = _record(b_rows, k=1)
    result = stats.compare(a, b)
    assert result["common_rows"] == 10
    assert result["passed_only_in_a"] == list("BCDEFGHIJ") and result["passed_only_in_b"] == []
    assert result["mcnemar_p"] == pytest.approx(2 / 512)  # b=9, c=0
    same = stats.compare(a, a)
    assert same["mcnemar_p"] == 1.0 and same["both_pass"] == 10


def test_a_comparison_names_rows_only_one_record_measured():
    a = _record({"A": [_attempt(1, True)], "B": [_attempt(1, True)]}, k=1)
    b = _record({"A": [_attempt(1, False)], "C": [_attempt(1, True)]}, k=1)
    result = stats.compare(a, b)
    assert result["common_rows"] == 1 and result["unpaired_rows"] == ["B", "C"]


# ── the CLI ───────────────────────────────────────────────────────────────────

def _cli():
    sys.path.insert(0, str(SCRIPTS))
    try:
        import agent_eval_report
    finally:
        sys.path.remove(str(SCRIPTS))
    return agent_eval_report


def test_the_report_prints_ascii_figures_for_one_and_two_records(tmp_path, capsys):
    a = tmp_path / "a.json"
    b = tmp_path / "b.json"
    a.write_text(json.dumps(_record({
        "W1": [_attempt(1, True), _attempt(2, True), _attempt(3, True)],
        "W1-es": [_attempt(1, True), _attempt(2, False, ["numbers"]), _attempt(3, True)],
    })), encoding="utf-8")
    b.write_text(json.dumps(_record({
        "W1": [_attempt(1, False, ["kpi"]), _attempt(2, True), _attempt(3, True)],
        "W1-es": [_attempt(1, True), _attempt(2, True), _attempt(3, True)],
    })), encoding="utf-8")
    assert _cli().main([str(a)]) == 0
    one = capsys.readouterr().out
    assert one.isascii(), [c for c in one if not c.isascii()]
    assert "pass^3      1/2 = 50.0% [95% CP 1.3%-98.7%" in one
    assert "heating_demand_read" in one and "es:2/3" in one

    assert _cli().main([str(a), str(b)]) == 0
    two = capsys.readouterr().out
    assert two.isascii()
    assert "exact McNemar p = 1.0000" in two
    assert "passed only in a.json: W1" in two and "passed only in b.json: W1-es" in two


def test_the_report_json_mode_and_bad_input(tmp_path, capsys):
    a = tmp_path / "a.json"
    a.write_text(json.dumps(_record({"K1": [_attempt(1, True)]}, k=1)), encoding="utf-8")
    assert _cli().main([str(a), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["summaries"][0]["pass_k"]["x"] == 1 and payload["comparison"] is None
    assert _cli().main([str(tmp_path / "missing.json")]) == 2
    with pytest.raises(SystemExit):
        _cli().main([str(a), str(a), str(a)])
