"""Tests for propose_change — the read->act->validate loop as a tool (F4).

The contract: one anchored patch in, one deterministic answer out. Success
carries the verified metrics + verdicts as citable refs; failure carries a
feedback line truncated to MAX_ERROR_CHARS (200) — never a traceback.

**Every test here drives the shape `toolkit.evaluate_change` really returns.**
It did not use to, and that is the whole reason this file was green while the
tool it covers could only refuse in production: `_fake_evaluate_change` returned
a flat `{"ok", "applied", "write_details", "recalc", "verdicts"}` dict, and
`RecalcWriter.apply` read exactly those keys off the top level of a return whose
top level is `{"data", "evidence"}`. The fake and the reader agreed with each
other and with nothing else. So the one thing faked below is LibreOffice —
`arm_real_evaluate_change` replaces `phpp_graph_eval.evaluate_design` and lets
`toolkit.evaluate_change` assemble its own payload, its own `verification`
block and its own exact_recalc cell refs around that row.
"""
from __future__ import annotations

import pytest

from app.evidence import unresolved_computed_inputs
from app.harness.eval_runner import MAX_ERROR_CHARS, propose_change
from app.harness.patch_engine import _writable_lever_index  # noqa: F401 (patched)
from tests.test_harness_patch_engine import arm_real_evaluate_change
# The reference EN V10.6 workbook's OWN criteria cells, the same dict
# `tests/test_toolkit.py` builds its compliance fixture from. Used here as the
# recalculated copy's `extra.after`, so the verdict rows below are the ones
# `toolkit._verdicts_from_after` really produces off a real criteria table
# rather than a shape invented in this file.
from tests.test_criteria_standards import _base_values
# A compiled fake graph over those same cells, so a `bodye_constant` verdict row
# can be taken from `toolkit.check_compliance` itself rather than written here.
from tests.test_toolkit import compliance_workbook  # noqa: F401 — a fixture, by name


class _FakeGraph:
    def __init__(self):
        self.nodes = {"Variants!G605": {"value": 0.28}}
        self.named_ranges = {}


class _FakeSession:
    def __init__(self):
        self.graph = _FakeGraph()


def _armed(monkeypatch, tmp_path, **overrides):
    """The real executor and the real write path, LibreOffice excepted.

    Returns ``(args, ctx, calls)``: the tool call, the turn context, and the
    list the faked engine appends each change-set to — so "the write never
    happened" is as checkable as "it did".
    """
    ctx, calls = arm_real_evaluate_change(monkeypatch, tmp_path, **overrides)
    ctx["_observed"] = {"Variants!G605"}
    monkeypatch.setattr("app.harness.patch_engine._writable_lever_index",
                        lambda session: {"wall_u": "Variants!G605"})
    monkeypatch.setattr("app.harness.eval_runner._session_from_ctx",
                        lambda ctx: _FakeSession())
    args = {"action": "SET_LEVER", "target": "wall_u", "value": 0.15,
            "expect_old": 0.28}
    return args, ctx, calls


def _after(**cells) -> dict:
    """The recalculated copy's criteria cells: the reference file's own, patched.

    `Verification!I36` is the heating-demand VALUE cell and `AM36` is Passive
    House's own limit for it (15 on this file), so overriding I36 is how the
    patched copy is made to disagree with the unpatched workbook on a verdict.
    """
    values = dict(_base_values())
    values.update(cells)
    return values


def _armed_with_criteria(monkeypatch, tmp_path, *, heating_demand: float,
                         **overrides):
    """`_armed`, plus a criteria table in the recalculated copy's `extra.after`.

    `extra_coords` is `evaluate_change`'s own hook
    (`criteria_standards.required_coords()`), and `extra.after` is what
    `toolkit._verdicts_from_after` reads. Both KPI cell and criteria cell carry
    the same heating demand, because in production they are two reads of ONE
    recalculated copy and a fixture where they disagree would be a fixture
    production cannot produce.
    """
    after = _after(**{"Verification!I36": heating_demand,
                      "Verification!I37": 8.0})
    overrides.setdefault("exact_outputs", {
        "specific_heating_demand": heating_demand,
        "peak_heating_load": 8.0,
        "per_demand": 119.42171659336289,
    })
    overrides["extra"] = {"after": after, "before": {}}
    return _armed(monkeypatch, tmp_path, **overrides)


def _row(res: dict, criterion: str) -> dict:
    rows = {r["rule"]: r for r in res["data"]["verdicts"]}
    assert criterion in rows, f"{criterion} is not among {sorted(rows)}"
    return rows[criterion]


# ── the loop ──────────────────────────────────────────────────────────────────

def test_propose_change_succeeds_against_the_real_evaluate_change_return(monkeypatch, tmp_path):
    """THE REGRESSION. This tool refused every real call for the life of F4.

    MEASURED before the fix, with this same harness:
    `RecalcWriter.apply` -> `{"write_details": {}, "verified": false,
    "recalc": {}, "verdicts": []}`, so `_recalc_calc` raised NOT_VERIFIED and
    the tool answered `REJECTED — NOT_VERIFIED: the recalc did not verify the
    write.` on a recalculation that verified perfectly well.
    """
    args, ctx, calls = _armed(monkeypatch, tmp_path)

    res = propose_change(args, ctx)

    assert res.get("error") is None, res
    assert calls == [{"wall_u": 0.15}]
    data = res["data"]
    assert data["ok"] is True
    assert data["feedback"].startswith("OK —")


def test_the_metrics_are_the_workbooks_own_kpi_keys(monkeypatch, tmp_path):
    """The second half of the same defect, and it would have survived the first.

    `_recalc_calc` copied four keys — heating_demand, heating_load, per,
    overheating — out of the container it misread. None of those is a name the
    engine uses: `phpp.config.KPI_MAP` spells them specific_heating_demand,
    peak_heating_load, per_demand, overheating_frequency. Repairing only the
    container would have produced a verified result with an empty metric set.
    """
    args, ctx, _ = _armed(monkeypatch, tmp_path)

    res = propose_change(args, ctx)

    assert res.get("error") is None, (
        "an allow-list that matches no KPI name reports a verified "
        f"recalculation as having measured nothing: {res['error']}")
    assert res["data"]["metrics"] == {"specific_heating_demand": 12.5,
                                      "peak_heating_load": 8.0,
                                      "per_demand": 42.0}


def test_propose_change_update_node_bare_target_routes_to_lever(monkeypatch, tmp_path):
    """The design-spec patch shape — {"action": "UPDATE_NODE", "target": "wall_insulation_01", ...} —
    works when the bare target is a lever name."""
    _, ctx, calls = _armed(monkeypatch, tmp_path)

    res = propose_change(
        {"action": "UPDATE_NODE", "target": "wall_u", "attr": "thickness",
         "value": 0.2}, ctx)

    assert res.get("error") is None, res
    assert calls == [{"wall_u": 0.2}]


def test_propose_change_anchor_mismatch_never_reaches_the_writer(monkeypatch, tmp_path):
    args, ctx, calls = _armed(monkeypatch, tmp_path)
    args["expect_old"] = 0.99

    res = propose_change(args, ctx)

    assert "error" in res
    assert "ANCHOR_MISMATCH" in res["error"]
    assert calls == []  # checked BEFORE any write


def test_propose_change_read_before_write_gate(monkeypatch, tmp_path):
    args, ctx, calls = _armed(monkeypatch, tmp_path)
    ctx.pop("_observed")  # nothing read this turn

    res = propose_change(args, ctx)

    assert "error" in res
    assert "NOT_OBSERVED" in res["error"]
    assert len(res["error"]) <= MAX_ERROR_CHARS
    assert calls == []


def test_a_recalculation_that_did_not_verify_reports_no_metric(monkeypatch, tmp_path):
    """verified_baseline reaches the model as a refusal, never as a number.

    The unmodified copy failed to reproduce its own cached values, so
    `evaluate_change` reports no KPI at all — and this tool must not turn that
    into "applied and verified" now that its `verified` flag finally moves.
    """
    args, ctx, _ = _armed(
        monkeypatch, tmp_path, exact_outputs={},
        # The shape `phpp_graph_eval._baseline` actually returns when the cache
        # was compared and did not reproduce: `checked` and `mismatches` too.
        recalc={"status": "unverified",
                "reason": "3 of 9 cached KPIs did not reproduce",
                "checked": 9,
                "mismatches": [{"kpi": "specific_heating_demand_kwh_m2",
                                "cached": 121.48, "recalculated": 80.99}]})

    res = propose_change(args, ctx)

    assert res.get("data") is None
    # The gate's own code, not the patch engine's rewrap of it: `WRITE_FAILED`
    # with no `info.code` is how this tool used to lose the one signal the turn
    # needs to withdraw the workbook's cached numbers (test_unverified_workbook).
    assert "RECALC_UNVERIFIED" in res["error"]
    assert res["info"]["code"] == "RECALC_UNVERIFIED"
    assert res["verification"]["status"] == "unverified"
    assert len(res["error"]) <= MAX_ERROR_CHARS


def test_propose_change_errors_are_truncated_to_200_chars(monkeypatch, tmp_path):
    monkeypatch.setattr("app.harness.patch_engine._writable_lever_index",
                        lambda session: {"wall_u": "Variants!G605"})
    res = propose_change(
        {"action": "SET_LEVER", "target": "wall_u", "value": 0.15},
        {"file_path": "no_such_file.xlsx", "_observed": {"Variants!G605"}},
    )
    # No real workbook: the engine refuses with a truncated, structured error.
    assert "error" in res
    assert len(res["error"]) <= MAX_ERROR_CHARS


def test_propose_change_rejects_unknown_action():
    res = propose_change({"action": "EXPLODE", "target": "x", "value": 1}, {})
    assert "error" in res
    assert "VALUE_INVALID" in res["error"]


# ── O3 at this tool's boundary ────────────────────────────────────────────────
#
# MEASURED on this branch, 2026-09-17, before W6.2 — the real executor, the
# fake write path the tests above used at the time:
#
#   propose_change({'action': 'SET_LEVER', 'target': 'wall_u', 'value': 0.15,
#                   'expect_old': 0.8}, ctx)
#     -> evidence: 2 refs, both kind=computed, both inputs=['wall_u']
#   evidence.unresolved_computed_inputs(that list)
#     -> [{'method': 'verified_recalc', 'missing': ['wall_u'], ...},
#         {'method': 'verified_recalc', 'missing': ['wall_u'], ...}]
#
# `wall_u` is the lever NAME. A ref id is the kind's initial plus ten hex
# characters, so this could never have resolved against any ledger, in this turn
# or a later one. W6.2 fixed it by publishing the write as its own exact cell
# ref and having the metrics name that.
#
# W6.3 goes one further, and it is the repair W6.2 could not make: the refs
# `evaluate_change` publishes — the lever as written in, each KPI as read back,
# with the workbook's own coordinate, value and unit — were being DROPPED at the
# writer boundary, which is why this layer had only a metric name to point at.
# They now arrive and are published verbatim, so the metrics are quoted by
# exact_recalc CELL refs and the ids are the same ids `evaluate_change` mints
# for the same change.


def test_a_verified_metric_names_an_input_that_can_be_opened(monkeypatch, tmp_path):
    """The regression: every `computed` ref resolves inside the result publishing it.

    `evidence.unresolved_computed_inputs` is the documented checker and it is
    handed exactly what the tool published — no hand-built ledger, because a
    hand-built one is how this defect survived a wave.
    """
    args, ctx, _ = _armed(monkeypatch, tmp_path)

    res = propose_change(args, ctx)

    assert res.get("error") is None, res
    faults = unresolved_computed_inputs(res["evidence"])
    assert faults == [], (
        "propose_change published a derived number whose inputs resolve to "
        f"nothing: {[f['missing'] for f in faults]}")

    by_id = {r["ref_id"] for r in res["evidence"]}
    derived = [r for r in res["evidence"] if r["kind"] == "computed"]
    assert derived, "the tool still makes its own derived claim"
    for ref in derived:
        assert ref["inputs"], "a derived number with no provenance is a fabrication"
        assert all(i in by_id for i in ref["inputs"])


def test_the_verified_metrics_are_quoted_by_exact_recalc_cell_refs(monkeypatch, tmp_path):
    """Point 2 arriving at the model: a coordinate, not a metric name.

    Every number in `data["metrics"]` has an after ref on the `exact_recalc` lane whose
    `coordinate` is the cell LibreOffice read it out of, and whose `value` is
    the same number — which is what `brain._value_mismatches` checks a quoted
    figure against.
    """
    args, ctx, _ = _armed(monkeypatch, tmp_path)

    res = propose_change(args, ctx)

    exact = {r["coordinate"]: r for r in res["evidence"]
             if r["kind"] == "cell" and r["lane"] == "exact_recalc"
             and r.get("field") != "before"}
    assert {"Verification!I36", "Verification!I37", "Verification!I55"} <= set(exact)
    assert exact["Verification!I36"]["value"] == res["data"]["metrics"]["specific_heating_demand"]
    assert exact["Verification!I36"]["unit"] == "kWh/(m2a)"
    before = next(r for r in res["evidence"]
                  if r.get("coordinate") == "Verification!I36"
                  and r.get("field") == "before")
    assert before["value"] == 15.2
    assert before["ref_id"] != exact["Verification!I36"]["ref_id"]


def test_the_published_write_is_the_lever_the_patch_actually_named(monkeypatch, tmp_path):
    """A ref that resolves but describes the wrong write is no better.

    `lever:<name>` is `toolkit.evaluate_change`'s own spelling for a lever
    write, and this result now carries THAT ref rather than a second one minted
    here — so the two tools' evidence for one change is one fact and dedupes.
    Asserted against the id `evaluate_change` mints for the same call rather
    than against a re-derivation, because a re-derivation can agree with a
    wrong answer.
    """
    from app import toolkit

    args, ctx, _ = _armed(monkeypatch, tmp_path)
    published = toolkit.evaluate_change({"changes": {"wall_u": 0.15}}, ctx)
    lever_ref = next(r for r in published["evidence"]
                     if r.get("coordinate") == "lever:wall_u")

    res = propose_change(args, ctx)

    cell = next(r for r in res["evidence"] if r.get("coordinate") == "lever:wall_u")
    assert cell["ref_id"] == lever_ref["ref_id"]
    assert cell["lane"] == "exact_recalc"
    assert cell["value"] == 0.15
    assert "wall_u set to 0.15" in cell["label"]
    assert "sheet" not in cell, "a lever has no sheet; inventing one would be a lie"
    # …and the derived claim rests on it.
    derived = next(r for r in res["evidence"] if r["kind"] == "computed"
                   and r["method"] == "verified_recalc")
    assert derived["inputs"] == [cell["ref_id"]]


def test_a_calculation_with_no_refs_still_names_the_write_it_made(monkeypatch, tmp_path):
    """The injected-calculator path, which has no refs of its own to forward.

    `EvalRunner(calc=...)` is a documented injection point and a calculator that
    returns a bare metrics dict publishes no evidence. The tool then mints the
    write ref itself — the W6.2 shape, unchanged — rather than leaving a derived
    number with nothing to point at.
    """
    import app.harness.eval_runner as runner

    monkeypatch.setattr("app.harness.patch_engine._writable_lever_index",
                        lambda session: {"wall_u": "Variants!G605"})
    monkeypatch.setattr("app.harness.eval_runner._session_from_ctx",
                        lambda ctx: _FakeSession())
    monkeypatch.setattr(runner, "_recalc_calc",
                        lambda proposal, session, ctx, writer: {"specific_heating_demand": 12.5})

    res = propose_change(
        {"action": "SET_LEVER", "target": "wall_u", "value": 0.15, "expect_old": 0.28},
        {"_observed": {"Variants!G605"}})

    assert res.get("error") is None, res
    assert unresolved_computed_inputs(res["evidence"]) == []
    cell = next(r for r in res["evidence"] if r["kind"] == "cell")
    assert cell["coordinate"] == "lever:wall_u"
    assert cell["lane"] == "exact_recalc"
    derived = next(r for r in res["evidence"] if r["kind"] == "computed")
    assert derived["inputs"] == [cell["ref_id"]]


def test_a_calculation_that_measured_nothing_is_one_line_not_a_traceback(monkeypatch, tmp_path):
    """Found by reverting the KPI-key fix and reading what went red.

    A calculation that verified and reported no KPI took `EvalRunner.run` into
    `failed[0]` on an empty list. The IndexError escaped the step whose entire
    contract is that the model sees one short line, and arrived as
    `propose_change failed: list index out of range` — a Python fault reported
    as a tool fault, with the real cause nowhere in it.
    """
    import app.harness.eval_runner as runner

    args, ctx, _ = _armed(monkeypatch, tmp_path)
    monkeypatch.setattr(runner, "_recalc_calc",
                        lambda proposal, session, ctx, writer: {})

    res = propose_change(args, ctx)

    assert res.get("data") is None
    assert "NO_METRICS" in res["error"]
    assert "index out of range" not in res["error"]
    assert len(res["error"]) <= MAX_ERROR_CHARS


# ══ THE VERDICTS DESCRIBE THE PATCHED STATE ══════════════════════════════════
#
# MEASURED on this branch, 2026-09-17, with the write path armed and
# `toolkit.dispatch` spied on:
#
#   dispatched: ('check_compliance', {'standard': 'passive_house'},
#                file_path=<the turn's own workbook>)
#
# `check_compliance` resolves its path from `args`/`ctx`; the patch had gone
# into a COPY inside `phpp_graph_eval` whose path `evaluate_change` never
# returns. So the verdicts described the design BEFORE the patch while the
# payload presented them as the verdict on the proposed change.
#
# AND the payload it read them off does not carry the keys it read: the step
# took `data["rows"] or data["verdicts"]`, and `check_compliance` publishes
# under `criteria`/`component_method` on both of its paths. So on a real turn
# the step produced ZERO rows. Both halves are covered below: the reported row
# is asserted by VALUE (a fail row would be the pre-patch state; no row at all
# would be the wrong-key state) and the dispatcher is asserted untouched.


def test_the_verdicts_are_read_from_the_patched_copy_not_the_turns_workbook(
        monkeypatch, tmp_path):
    """THE DECISIVE ONE. The two states disagree, and the reported one is named.

    The recalculated copy reads `Verification!I36 = 12.0`, which PASSES the
    Passive House limit this file's own `AM36` states (15). The turn's own
    unmodified workbook is made to report the same criterion as a FAIL through a
    spied `check_compliance` — the reference file's real 80.9877408. A verdict
    source that goes back to the workbook therefore reports `fail` where the
    patched copy says `pass`, and this test distinguishes the two rather than
    checking that a key exists.
    """
    from app import toolkit

    args, ctx, _ = _armed_with_criteria(monkeypatch, tmp_path, heating_demand=12.0)

    dispatched: list[tuple] = []
    real_dispatch = toolkit.dispatch

    def spy(name, call_args, call_ctx):
        dispatched.append((name, dict(call_args or {})))
        if name == "check_compliance":
            # What the UNMODIFIED workbook would say — the reference file's own
            # recorded heating demand against Passive House's 15.
            return {"data": {"standard": "passive_house", "criteria": [
                {"criterion": "specific_heating_demand", "value": 80.9877408,
                 "limit": 15, "verdict": "fail", "status": "fail",
                 "limit_source": "workbook", "limit_exactness": "exact"}]},
                "evidence": []}
        return real_dispatch(name, call_args, call_ctx)

    monkeypatch.setattr(toolkit, "dispatch", spy)

    res = propose_change(args, ctx)

    assert res.get("error") is None, res
    heating = _row(res, "specific_heating_demand")
    assert heating["verdict"] == "pass", (
        "the reported verdict is the UNPATCHED design's: this is the pre-patch "
        f"state presented as the verdict on the proposed change ({heating})")
    assert heating["value"] == 12.0, (
        "the value beside the verdict came from a workbook the patch never "
        f"reached: {heating['value']} instead of the recalculated 12.0")
    assert [name for name, _a in dispatched if name == "check_compliance"] == [], (
        "the rule step dispatched check_compliance again, which resolves its "
        "path from ctx and therefore reads the turn's own UNMODIFIED workbook: "
        f"{dispatched}")


def test_a_criterion_phpp_applies_no_requirement_to_is_not_a_failure(
        monkeypatch, tmp_path):
    """The flattening the loop's own failure rule used to do, on a real table.

    On this file's Passive House table `AM37` reads "-" — PHPP applies no
    heating-LOAD criterion on the criterion column, because the load is the
    ALTERNATIVE (`AN37` = 10). `criteria_standards` reports that row as
    `verdict: None` -> `no_criterion`, and the old rule (`verdict not in
    ("pass", "ok", "OK", "PASS")`) counted it as a failure — so one row PHPP
    judged nothing on refused every proposal on a workbook that passes.
    """
    args, ctx, _ = _armed_with_criteria(monkeypatch, tmp_path, heating_demand=12.0)

    res = propose_change(args, ctx)

    load = _row(res, "peak_heating_load")
    assert load["verdict"] == "no_criterion"
    assert load["alt_verdict"] == "pass", "the alternative column is the criterion"
    # `per_demand` legitimately fails on this file (119.42 vs 60), so the
    # headline is `fail` — but the failing set names per_demand and nothing
    # else. Asserted on the set rather than on the feedback STRING, which also
    # carries `peak_heating_load` as a metric name.
    from app.harness import eval_runner

    assert res["data"]["rule_verdict"] == "fail"
    assert eval_runner._failing_criteria(res["data"]["verdicts"]) == [
        "passive_house:per_demand"]


# ══ AND THEY CARRY THEIR LIMIT'S PROVENANCE ══════════════════════════════════
#
# CLAUDE.md: "Where the workbook states no limit, `toolkit._PH_CRITERIA`
# supplies a Passive House constant and the row says so — `limit_source:
# "bodye_constant"` and `limit_exactness: "not_from_workbook"`. An answer must
# carry that distinction, never flatten it."
#
# The old row shape was `{rule, verdict, detail}`, which has nowhere to put it.


def test_every_reported_rule_row_states_where_its_limit_CAME_FROM(
        monkeypatch, tmp_path):
    """Both fields, on every row, in `toolkit`'s own vocabulary.

    These rows are read from the recalculated copy's own criteria cells, so
    `workbook`/`exact` is the true answer for them — and it is an answer, not a
    silence. A row with no provenance is a row whose limit a reader must guess
    the origin of, and the guess this platform must never invite is "the
    workbook said so".
    """
    args, ctx, _ = _armed_with_criteria(monkeypatch, tmp_path, heating_demand=12.0)

    res = propose_change(args, ctx)

    rows = res["data"]["verdicts"]
    assert rows, "no criteria row reached the payload at all"
    for row in rows:
        assert row.get("limit_source") == "workbook", (
            "a criteria row reached the model with no statement of where its "
            f"limit came from, so a reader has to guess: {row}")
        assert row.get("limit_exactness") == "exact", row
        assert row.get("standard") == "passive_house", row


def test_a_limit_the_workbook_did_not_state_is_never_relabelled_as_one(
        compliance_workbook, monkeypatch, tmp_path):
    """The guardrail, on a `bodye_constant` row PRODUCTION really built.

    The row is not written here. `toolkit.check_compliance` is run against the
    reference workbook's own cells first, and on that file `Verification!K37`
    reads "-" — the workbook states no peak-heating-load limit — so
    `_check_compliance_file` falls back to `toolkit._PH_CRITERIA` and publishes
    `limit_source: bodye_constant`, `limit_exactness: not_from_workbook`. That
    exact row is then fed through the translator, because a hand-built row
    cannot fail on the day the real one changes shape.

    A `bodye_constant` limit reaches this step only from a forwarded row that
    states it — `_verdicts_from_after` reads nothing but the copy's own criteria
    cells — so what is checked is that the translator FORWARDS the claim instead
    of overwriting it with its source's default, and that both fields survive to
    the payload AND to the render. A field that reaches the payload but not the
    render is invisible to the answer.
    """
    from app import tool_spec, toolkit
    from app.harness import eval_runner

    published = toolkit.check_compliance({}, compliance_workbook.ctx)["data"]
    constant = next((r for r in published["criteria"]
                     if r.get("limit_source") == "bodye_constant"), None)
    assert constant is not None, (
        "the premise is gone: no row of this workbook's own compliance check "
        "falls back to a BODYE constant any more, so this test would prove "
        f"nothing. Rows: {[(r['criterion'], r.get('limit_source')) for r in published['criteria']]}")
    assert constant["limit_exactness"] == "not_from_workbook"

    args, ctx, _ = _armed(monkeypatch, tmp_path)
    monkeypatch.setattr(
        eval_runner, "_bodye_rules",
        lambda outcome, proposal, session, ctx: [eval_runner._rule_row(
            constant, standard=eval_runner.RULES_STANDARD)])

    res = propose_change(args, ctx)

    row = _row(res, constant["criterion"])
    assert row.get("limit_source") == "bodye_constant", (
        "a Passive House constant reached the model as "
        f"limit_source={row.get('limit_source')!r} — either relabelled as this "
        "workbook's own limit or dropped entirely, and both make a BODYE constant "
        f"indistinguishable from a criteria cell. Row: {row}")
    assert row.get("limit_exactness") == "not_from_workbook", row
    assert row["limit"] == constant["limit"], "the number travelled too"

    tool_spec.load_specs()
    spec = tool_spec.get("propose_change")
    text = spec.render(args, res["data"])
    assert "limit bodye_constant/not_from_workbook" in text, (
        "the provenance reached the payload and not the render, so no answer "
        f"built from this can carry it:\n{text}")
    assert tool_spec.validate(spec, res["data"]) == []


# ══ A FAILING VERDICT IS AN ANSWER, NOT AN ERROR ══════════════════════════════
#
# MEASURED on this branch, 2026-09-17, with one failing rule:
#
#   propose_change(...) -> {'data': None, 'evidence': [], 'error':
#       'heating_demand=12.5, heating_load=8.0 — rule failure: {...}'}
#
# `data: None`, ZERO refs, and the KPI figures surviving only inside a ~200-char
# string with nothing citable behind them. So the most useful outcome this tool
# can produce — "I recalculated your workbook exactly, here are the numbers, and
# it does not pass" — was the one it discarded.


def test_a_verified_recalculation_that_does_not_pass_returns_its_numbers(
        monkeypatch, tmp_path):
    """THE DECISIVE ONE for defect 3: metrics, verdicts AND refs survive.

    The recalculated copy fails Passive House on PER (119.42 against this file's
    own `AV55` = 60). Every assertion below was false before the fix, because
    the whole result was an `evidence.error`.
    """
    args, ctx, _ = _armed_with_criteria(monkeypatch, tmp_path, heating_demand=12.0)

    res = propose_change(args, ctx)

    assert res.get("error") is None, (
        "a verified recalculation with a failing criterion is still a refusal, "
        f"so its numbers and refs are gone: {res.get('error')}")
    data = res["data"]
    assert data["ok"] is False, "the rule check did not pass and must not say it did"
    assert data["rule_verdict"] == "fail"
    assert data["metrics"]["specific_heating_demand"] == 12.0
    assert data["metrics"]["per_demand"] == 119.42171659336289
    assert _row(res, "per_demand")["verdict"] == "fail"
    # The refs are the point: the figures above are citable, which is the whole
    # difference between an answer and a 200-char string.
    exact = {r["coordinate"]: r for r in res["evidence"]
             if r["kind"] == "cell" and r["lane"] == "exact_recalc"
             and r.get("field") != "before"}
    assert exact["Verification!I55"]["value"] == 119.42171659336289
    assert exact["lever:wall_u"]["value"] == 0.15
    assert unresolved_computed_inputs(res["evidence"]) == []
    # And the model is told not to read exact numbers as compliance.
    assert "DOES NOT PASS" in data["feedback"]


def test_the_same_failing_run_reaches_the_model_through_the_real_dispatcher(
        monkeypatch, tmp_path):
    """Through `toolkit.dispatch` and `brain._tool_message` — production's path.

    A payload the executor returns but the budgeter drops would be the same
    defect one layer on. What is asserted is that the failing verdict, the
    provenance and the recalculated KPI all arrive inside the cap.
    """
    from app import brain, toolkit

    args, ctx, _ = _armed_with_criteria(monkeypatch, tmp_path, heating_demand=12.0)

    res = toolkit.dispatch("propose_change", args, ctx)

    assert res.get("error") is None, res
    message = brain._tool_message(res, res["evidence"], "propose_change", args)
    assert len(message) <= brain._payload_cap("propose_change")
    assert "per_demand: fail" in message
    assert "limit workbook/exact" in message
    assert "119.42171659336289" in message


def test_a_run_that_measured_no_criteria_table_claims_neither_pass_nor_fail(
        monkeypatch, tmp_path):
    """`None` and `{}` are different facts, and the distinction survives to here.

    `toolkit.evaluate_change` POPS `verdicts` when it measured none rather than
    publish `{}`, because an empty dict "would read as 'nothing applies' rather
    than 'not measured'". With no criteria coordinates in `extra.after` — this
    module's other fixtures — that is exactly what happens, and the payload has
    to say so instead of reporting a silent pass.
    """
    from app import tool_spec

    args, ctx, _ = _armed(monkeypatch, tmp_path)

    res = propose_change(args, ctx)

    data = res["data"]
    assert data["verdicts"] == []
    assert data["rule_verdict"] == "not_measured"
    # `ok` is True — every step completed and nothing failed — so the "no pass
    # was checked" half has to be carried by the fields a reader actually reads,
    # or `ok=True` plus a bare "OK" is the sentence that becomes "it passes".
    assert data["ok"] is True
    assert "no pass was checked" in data["feedback"]
    tool_spec.load_specs()
    text = tool_spec.get("propose_change").render(args, data)
    assert "rule check: NOT MEASURED" in text


def test_a_crash_inside_the_rule_step_is_one_conforming_row_not_a_lost_result(
        monkeypatch, tmp_path):
    """The rule step is the last one, so its crash must not cost the measurement.

    `EvalRunner.run` catches it into a single `{"rule": "rules", "verdict":
    "error"}` row — a row with no limit, which is why the contract does not
    require provenance of every row (`tool_specs/change_eval._RULE_ROW`). The
    recalculation still happened, so the metrics and refs still travel, and the
    headline says INCOMPLETE rather than claiming either verdict.
    """
    from app import tool_spec
    from app.harness import eval_runner

    def boom(outcome, proposal, session, ctx):
        raise KeyError("criteria")

    args, ctx, _ = _armed_with_criteria(monkeypatch, tmp_path, heating_demand=12.0)
    monkeypatch.setattr(eval_runner, "_bodye_rules", boom)

    res = propose_change(args, ctx)

    assert res.get("error") is None, res
    data = res["data"]
    assert data["rule_verdict"] == "incomplete"
    assert data["metrics"]["specific_heating_demand"] == 12.0
    assert [r["verdict"] for r in data["verdicts"]] == ["error"]
    assert "KeyError" in data["verdicts"][0]["detail"]
    assert "Traceback" not in data["verdicts"][0]["detail"]
    tool_spec.load_specs()
    spec = tool_spec.get("propose_change")
    tool_spec.assert_conforms(spec, data)
    assert "rule check: INCOMPLETE" in spec.render(args, data)


def test_the_real_payload_conforms_to_the_registered_contract(monkeypatch, tmp_path):
    """The production shape against the spec that describes it, both ways round.

    A golden payload in `tests/test_tool_specs_change_eval.py` is a hand-written
    demonstration; this is the executor's own output. `assert_conforms` raises
    rather than logs, so a row this tool really publishes that the schema does
    not allow fails here instead of becoming a warning nobody reads.
    """
    from app import tool_spec

    args, ctx, _ = _armed_with_criteria(monkeypatch, tmp_path, heating_demand=12.0)

    res = propose_change(args, ctx)

    tool_spec.load_specs()
    spec = tool_spec.get("propose_change")
    tool_spec.assert_conforms(spec, res["data"])
    rendered = tool_spec.render_output(spec, args, res["data"])
    assert rendered.violations == () and not rendered.render_failed


def test_the_dispatcher_production_uses_publishes_the_same_clean_ledger(monkeypatch, tmp_path):
    """Through `toolkit.dispatch`, which is what the live loop calls.

    The executor is reachable two ways and only one of them is production's.
    Asserted here so the guard cannot be satisfied by a direct call alone.
    """
    from app import toolkit

    args, ctx, _ = _armed(monkeypatch, tmp_path)

    res = toolkit.dispatch("propose_change", args, ctx)

    assert res.get("error") is None, res
    assert unresolved_computed_inputs(res.get("evidence") or []) == []
    assert res["data"]["metrics"]["specific_heating_demand"] == 12.5
