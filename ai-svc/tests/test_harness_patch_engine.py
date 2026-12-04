"""Tests for the deterministic patch engine — anchored mutations.

The three non-negotiable rules: unique target resolution, anchored writes
(expect_old), observed apply. Every refusal carries a stable code + remedy and
truncates to MAX_ERROR_CHARS when it reaches the model.

**And the writer is driven by the shape `toolkit.evaluate_change` really
returns.** Everything below the `arm_real_evaluate_change` banner runs the REAL
executor with only LibreOffice faked, because the defect this file failed to
catch for a whole wave was a fake: `RecalcWriter.apply` read `res["recalc"]`,
`res["applied"]` and `res["ok"]` off the TOP LEVEL of a return that has exactly
two top-level keys, and every test here handed it a flat dict carrying the keys
it expected. The tests encoded the wrong contract, so they were green on a shape
production has never produced.
"""
from __future__ import annotations

import pytest

from app.harness.patch_engine import (MAX_ERROR_CHARS, Patch, PatchAction,
                                      PatchError, PatchWriter, RecalcWriter,
                                      Resolution, apply_batch, apply_patch,
                                      validate_patch)


class _FakeGraph:
    def __init__(self, nodes, named_ranges=None):
        self.nodes = nodes
        self.named_ranges = named_ranges or {}

    def predecessors(self, n):
        return set()

    def successors(self, n):
        return set()

    def edges(self):
        return iter(())


class _FakeSession:
    def __init__(self, nodes=None, named_ranges=None):
        self.graph = _FakeGraph(nodes or {
            "Variants!G605": {"value": 0.8},
            "Variants!G606": {"value": 0.1},
            "Verification!I36": {"value": 15.2},
        }, named_ranges or {"wall_insulation_thickness": "Variants!G605"})


class _FakeWriter(PatchWriter):
    """The interface's other implementor — NOT a stand-in for `RecalcWriter`.

    Its keys are a subset of the real writer's, and
    `test_the_fake_writer_cannot_drift_from_the_real_writers_contract` holds
    that: a fake free to invent keys is exactly how the real writer's misreading
    of `evaluate_change` survived.
    """

    def __init__(self, verified=True):
        self.verified = verified
        self.calls = []

    def apply(self, resolution, ctx=None):
        self.calls.append(resolution)
        return {
            "write_details": {resolution.coordinate or "":
                              f"{resolution.current_value} -> {resolution.patch.value}"},
            "verified": self.verified,
            "exact_outputs": {"specific_heating_demand": 12.5},
            # No `verdicts` key, for the same reason the real writer omits it:
            # this fake measures none, and `{}` would say "nothing applies".
            "evidence": [],
        }


def _cell_patch(**kw):
    base = dict(action="UPDATE_NODE", target="Variants!G605", attr="value",
                value=0.2, expect_old=0.8)
    base.update(kw)
    return Patch(**base)


# ── resolution rules ───────────────────────────────────────────────────────

def test_single_cell_resolves_and_applies():
    session = _FakeSession()
    res = validate_patch(_cell_patch(), session, observed={"Variants!G605"})
    assert res.kind == "cell"
    assert res.coordinate == "Variants!G605"
    assert res.current_value == 0.8


def test_named_range_resolves_to_its_cell():
    session = _FakeSession()
    res = validate_patch(_cell_patch(target="wall_insulation_thickness"), session,
                         observed={"Variants!G605"})
    assert res.coordinate == "Variants!G605"


def test_ambiguous_range_is_a_typed_error():
    session = _FakeSession(named_ranges={"range_ab": "Variants!G605:G606"})
    with pytest.raises(PatchError) as ei:
        validate_patch(_cell_patch(target="range_ab"), session, observed={"Variants!G605", "Variants!G606"})
    assert ei.value.code == "AMBIGUOUS_TARGET"
    assert "2 cells" in ei.value.detail


def test_unknown_target():
    with pytest.raises(PatchError) as ei:
        validate_patch(_cell_patch(target="Verification!Z99"), _FakeSession(), observed=set())
    assert ei.value.code == "UNKNOWN_TARGET"


def test_observation_gate():
    with pytest.raises(PatchError) as ei:
        validate_patch(_cell_patch(), _FakeSession(), observed=set())
    assert ei.value.code == "NOT_OBSERVED"
    assert "read" in ei.value.remedy


def test_anchor_mismatch_checked_before_write():
    with pytest.raises(PatchError) as ei:
        validate_patch(_cell_patch(expect_old=0.99), _FakeSession(), observed={"Variants!G605"})
    assert ei.value.code == "ANCHOR_MISMATCH"


def test_unwritable_attr():
    with pytest.raises(PatchError) as ei:
        validate_patch(_cell_patch(attr="formula"), _FakeSession(), observed={"Variants!G605"})
    assert ei.value.code == "UNWRITABLE_ATTR"


def test_value_bounds():
    with pytest.raises(PatchError) as ei:
        validate_patch(_cell_patch(attr="thickness", value=5.0), _FakeSession(),
                       observed={"Variants!G605"})
    assert ei.value.code == "VALUE_INVALID"


# ── apply ──────────────────────────────────────────────────────────────────

def test_apply_patch_reports_before_after_verified():
    session = _FakeSession()
    res = apply_patch(_cell_patch(), session, writer=_FakeWriter(), observed={"Variants!G605"})
    assert "error" not in res
    data = res["data"]
    assert data["before"] == 0.8
    assert data["after"] == 0.2
    assert data["verified"] is True
    assert data["write_details"] == {"Variants!G605": "0.8 -> 0.2"}
    assert res["evidence"]


def test_apply_patch_writer_failure_is_structured():
    session = _FakeSession()
    with pytest.raises(PatchError) as ei:
        apply_patch(_cell_patch(), session, writer=_FakeWriter(verified=False),
                    observed={"Variants!G605"})
    assert ei.value.code == "UNSUPPORTED_PATH" or ei.value.code == "WRITE_FAILED"


def test_recalc_writer_refuses_raw_cell_writes():
    session = _FakeSession()
    with pytest.raises(PatchError) as ei:
        RecalcWriter().apply(
            validate_patch(_cell_patch(), session, observed={"Variants!G605"}), {})
    assert ei.value.code == "UNSUPPORTED_PATH"


def test_apply_batch_is_fail_fast():
    session = _FakeSession()
    writer = _FakeWriter()
    out = apply_batch(
        [_cell_patch(), _cell_patch(target="no_such"), _cell_patch()],
        session, writer=writer, observed={"Variants!G605"},
    )
    assert len(out.applied) == 1
    assert out.failed is not None
    assert out.failed["error"]["code"] == "UNKNOWN_TARGET"


# ── truncation ─────────────────────────────────────────────────────────────

def test_model_facing_feedback_is_truncated_to_200():
    exc = PatchError("WRITE_FAILED", "the LibreOffice recalc failed: " + "x" * 500)
    assert len(exc.feedback) <= MAX_ERROR_CHARS
    assert "truncated" in exc.feedback


def test_error_codes_are_stable_and_unique():
    from app.harness.patch_engine import ERROR_CODES

    assert len(set(ERROR_CODES)) == len(ERROR_CODES)
    assert "AMBIGUOUS_TARGET" in ERROR_CODES


# ══ THE REAL WRITE PATH ═══════════════════════════════════════════════════════
#
# MEASURED on this branch, 2026-09-17, before the fix — the real executor with
# only the LibreOffice engine call faked:
#
#   toolkit.evaluate_change({"changes": {"wall_u": 0.15}}, ctx)
#     top-level keys        -> ['data', 'evidence']
#     res.get('recalc')     -> None
#     res.get('applied')    -> None
#     res.get('ok')         -> None
#   RecalcWriter().apply(<a verified lever write>, ctx)
#     -> {"write_details": {}, "verified": false, "recalc": {}, "verdicts": []}
#
# `verified` was therefore False on every real call for the life of this class,
# `eval_runner._recalc_calc` raised NOT_VERIFIED on every one of them, and
# `propose_change` — a default-on recalc tool whose own schema tells the model to
# PREFER it over `evaluate_change` — could only ever refuse in production.
#
# So the tests below fake ONE thing and it is not the contract: they replace
# `phpp_graph_eval.evaluate_design` (LibreOffice: a 30-56 s recalculation of a
# real workbook, single-writer, not available in the offline gate) and let
# `toolkit.evaluate_change` assemble its OWN return around that row. The payload
# keys, the `verification` block, the exact_recalc cell refs and their
# coordinates are all production's, minted by production's code. A test that
# hand-builds that dict cannot fail on the day the dict changes, which is the
# whole history of this defect.


#: One recalculated variant exactly as `phpp_graph_eval.evaluate_design` reports
#: it (its own docstring's Returns block, plus the `writes` and `extra` keys
#: `evaluate_designs` adds). Overridable per test so a gate failure, a broken
#: model and an unwritable lever can each be driven from the same place.
def engine_row(**overrides) -> dict:
    row = {
        "writes": {"wall_u": {"detail": "Areas!M20 0.28 -> 0.15 (assembly 'Wall')"}},
        "exact_outputs": {"specific_heating_demand": 12.5, "peak_heating_load": 8.0,
                          "per_demand": 42.0},
        "baseline_outputs": {"specific_heating_demand": 15.2, "peak_heating_load": 9.4,
                             "per_demand": 44.0},
        "deltas": {"specific_heating_demand": -2.7, "peak_heating_load": -1.4,
                   "per_demand": -2.0},
        "recalc": {"status": "exact", "values_read": 3,
                   "verified_against": "the workbook's own cached values",
                   "baseline_checked": 9, "kpis_moved": 3},
        "applied": ["wall_u"],
        "not_writable": [],
        "element_u": {},
        "extra": {"after": {}, "before": {}},
    }
    row.update(overrides)
    return row


def arm_real_evaluate_change(monkeypatch, tmp_path, **overrides):
    """Make `toolkit.evaluate_change` REAL, with only the engine call faked.

    Returns ``(ctx, calls)`` — the turn context naming a workbook the filesystem
    policy admits, and the list every engine call appends its change-set to, so
    a test can prove a write never happened as well as that it did.
    """
    book = tmp_path / ("deadbeefdeadbeefdeadbeefdeadbeef_harness.xlsx")
    book.write_bytes(b"a placeholder: the engine below is what would open it")
    calls: list[dict] = []

    def fake_engine(source_path, changes, out_dir=None, *, extra_coords=None):
        calls.append(dict(changes))
        return dict(engine_row(**overrides), changes=dict(changes),
                    source=str(source_path))

    monkeypatch.setattr("app.phpp_graph_eval.evaluate_design", fake_engine)
    # LibreOffice is not installed in the gate; `evaluate_change` refuses before
    # any work when it is missing, which would test the refusal and nothing else.
    monkeypatch.setattr("app.phpp_bridge.soffice_available", lambda: True)
    # The compiled graph session is only used for the two pre-flight
    # short-circuits (writable levers, component catalogue); `None` is the
    # "no catalogue to check against" state those already handle.
    monkeypatch.setattr("app.toolkit._session", lambda args, ctx: None)
    ctx = {"file_path": str(book), "project_files": [str(book)],
           "owner": "harness-test"}
    return ctx, calls


def _lever_resolution(value=0.15, current=0.28):
    """What `validate_patch` hands the writer for a verified lever write."""
    return Resolution(
        patch=Patch(action="SET_LEVER", target="wall_u", attr="value", value=value),
        coordinate="Variants!G605", lever="wall_u", current_value=current,
        kind="lever",
    )


def test_the_writer_reads_the_shape_evaluate_change_actually_returns(monkeypatch, tmp_path):
    """The regression, end to end, on production's own return.

    Every assertion here was false before the fix, because every value came
    from a top-level `.get()` against `{"data": ..., "evidence": [...]}`.
    """
    ctx, calls = arm_real_evaluate_change(monkeypatch, tmp_path)

    out = RecalcWriter().apply(_lever_resolution(), ctx)

    assert calls == [{"wall_u": 0.15}], "the lever reached the engine"
    assert out["verified"] is True, (
        "a verified recalculation read as unverified — the writer is reading "
        f"keys that are not there: {out}")
    assert out["exact_outputs"] == {"specific_heating_demand": 12.5,
                                    "peak_heating_load": 8.0, "per_demand": 42.0}
    assert out["applied"] == ["wall_u"]
    assert out["write_details"] == {"wall_u": "Areas!M20 0.28 -> 0.15 (assembly 'Wall')"}
    assert out["verification"]["status"] == "verified"


def test_the_writer_forwards_the_exact_refs_the_recalculation_published(monkeypatch, tmp_path):
    """Point 2: the coordinates exist, and they used to be dropped here.

    `evaluate_change` mints an exact_recalc cell ref for the lever it wrote and
    the before/after readings of each KPI. The writer must forward both, without
    treating two states of the same coordinate as one measurement.
    """
    ctx, _ = arm_real_evaluate_change(monkeypatch, tmp_path)

    out = RecalcWriter().apply(_lever_resolution(), ctx)

    cells = [r for r in out["evidence"] if r["kind"] == "cell"]
    current = [r for r in cells if r.get("field") != "before"]
    assert [r["coordinate"] for r in current] == [
        "lever:wall_u", "Verification!I36", "Verification!I37", "Verification!I55"]
    assert all(r["lane"] == "exact_recalc" for r in cells)
    by_coord = {r["coordinate"]: r for r in current}
    assert by_coord["Verification!I36"]["value"] == 12.5
    assert by_coord["Verification!I36"]["unit"] == "kWh/(m2a)"
    before = [r for r in cells if r.get("field") == "before"]
    assert [r["coordinate"] for r in before] == [
        "Verification!I36", "Verification!I37", "Verification!I55"]
    assert before[0]["value"] == 15.2
    assert len({r["ref_id"] for r in cells}) == len(cells)
    from app import toolkit
    published = toolkit.evaluate_change({"changes": {"wall_u": 0.15}}, ctx)
    assert out["evidence"] == published["evidence"]


def test_every_key_the_writer_forwards_is_a_key_of_the_payload_it_read(monkeypatch, tmp_path):
    """THE DECISIVE ONE: a top-level read cannot survive this.

    `evaluate_change` returns `evidence.result(payload, refs)` — two top-level
    keys, `data` and `evidence`. Anything the writer republishes must therefore
    be a key of `data` (or the ref list itself), and `verified` is the single
    exception because it is the writer's own judgement rather than a forward.
    `recalc` — the key this class read for a year — is not on the payload at
    all, so reintroducing it fails here by name.
    """
    from app import toolkit

    ctx, _ = arm_real_evaluate_change(monkeypatch, tmp_path)
    published = toolkit.evaluate_change({"changes": {"wall_u": 0.15}}, ctx)
    assert set(published) == {"data", "evidence"}, (
        "the contract itself moved; the writer's reads must move with it")

    out = RecalcWriter().apply(_lever_resolution(), ctx)

    stray = {k for k in out
             if k not in ("verified", "evidence") and k not in published["data"]}
    assert stray == set(), (
        f"RecalcWriter republishes {sorted(stray)}, which evaluate_change's payload "
        f"does not carry — its keys are {sorted(published['data'])}. A key invented "
        "here is a top-level read returning None wearing a plausible name.")


def test_no_verdicts_measured_is_not_forwarded_as_no_verdicts_apply(monkeypatch, tmp_path):
    """The distinction the test above found on its first run.

    `evaluate_change` POPS `verdicts` rather than print `{}`, because an empty
    dict "would read as 'nothing applies' rather than 'not measured'" (its own
    comment). A `.get(...) or {}` on the way through puts that dict straight
    back, one layer further from where anybody would look for it.
    """
    from app import toolkit

    ctx, _ = arm_real_evaluate_change(monkeypatch, tmp_path)
    published = toolkit.evaluate_change({"changes": {"wall_u": 0.15}}, ctx)
    assert "verdicts" not in published["data"], "the premise: none were measured"

    out = RecalcWriter().apply(_lever_resolution(), ctx)

    assert "verdicts" not in out


def test_a_recalculation_that_did_not_verify_is_never_reported_as_verified(monkeypatch, tmp_path):
    """verified_baseline, held at this boundary too.

    The unmodified copy did not reproduce its own cached values, so
    `evaluate_change` reports NO KPI at all. A writer that called that verified
    would be far worse than the always-refuse this replaced.
    """
    ctx, _ = arm_real_evaluate_change(
        monkeypatch, tmp_path, exact_outputs={},
        # The shape `phpp_graph_eval._baseline` actually returns when the cache
        # was compared and did not reproduce: `checked` and `mismatches` too.
        recalc={"status": "unverified",
                "reason": "3 of 9 cached KPIs did not reproduce",
                "checked": 9,
                "mismatches": [{"kpi": "specific_heating_demand_kwh_m2",
                                "cached": 121.48, "recalculated": 80.99}]})

    with pytest.raises(PatchError) as ei:
        RecalcWriter().apply(_lever_resolution(), ctx)

    # `evaluate_change` classified the refusal; the writer keeps that code and the
    # gate's finding instead of rewrapping both as WRITE_FAILED.
    assert ei.value.code == "RECALC_UNVERIFIED"
    assert ei.value.verification["status"] == "unverified"
    assert "did not complete" in ei.value.detail


def test_a_lever_this_workbook_cannot_write_is_an_attribute_refusal(monkeypatch, tmp_path):
    """`_no_changes_applied` is a SUCCESS-shaped return with an empty `applied`.

    Reading it as "not verified" would tell the model the recalculation failed,
    when what happened is that it never ran and the lever name is wrong — two
    different next moves.
    """
    ctx, _ = arm_real_evaluate_change(
        monkeypatch, tmp_path, applied=[], exact_outputs={}, writes={},
        not_writable=[{"lever": "wall_u", "action": "no wall assembly in this file"}])

    with pytest.raises(PatchError) as ei:
        RecalcWriter().apply(_lever_resolution(), ctx)

    assert ei.value.code == "UNWRITABLE_ATTR"
    assert "no wall assembly in this file" in ei.value.detail


def test_apply_patch_publishes_the_recalculations_refs_beside_its_own(monkeypatch, tmp_path):
    """Refs belong in `evidence`, not splatted one level down inside `data`."""
    ctx, _ = arm_real_evaluate_change(monkeypatch, tmp_path)
    session = _FakeSession()

    res = apply_patch(
        Patch(action="SET_LEVER", target="wall_u", attr="value", value=0.15,
              expect_old=0.8),
        session, ctx=ctx, lever_index={"wall_u": "Variants!G605"},
        observed={"Variants!G605"},
    )

    assert "evidence" not in res["data"], "a ref list is not payload data"
    assert res["data"]["exact_outputs"]["specific_heating_demand"] == 12.5
    coords = [r.get("coordinate") for r in res["evidence"]]
    assert "lever:wall_u" in coords and "Verification!I36" in coords


def test_the_fake_writer_cannot_drift_from_the_real_writers_contract(monkeypatch, tmp_path):
    """A fake free to invent keys is what let this defect live a whole wave.

    `_FakeWriter` is a legitimate second implementor of `PatchWriter` — it is
    driven with raw-cell patches `RecalcWriter` refuses — but it may not offer a
    key the real writer does not, because everything downstream reads the union.
    """
    ctx, _ = arm_real_evaluate_change(monkeypatch, tmp_path)

    real = RecalcWriter().apply(_lever_resolution(), ctx)
    fake = _FakeWriter().apply(
        validate_patch(_cell_patch(), _FakeSession(), observed={"Variants!G605"}), {})

    assert set(fake) <= set(real), (
        f"_FakeWriter offers keys RecalcWriter does not: {sorted(set(fake) - set(real))}")
