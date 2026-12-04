"""Tests for the graph-recalc final evaluation (exact PHPP oracle).

The n50 round-trip is a ~second LibreOffice recalc; we run exactly ONE design
(no loops).  The unknown/non-writable lever test exercises the graceful
degradation path and needs no soffice.
"""
from __future__ import annotations

from pathlib import Path

import openpyxl
import pytest

from app import phpp_bridge, phpp_graph_eval
from app.phpp_graph_eval import evaluate_design

# ── the real workbook: resolved by tests/workbooks.py, overridable by env ────
from tests.workbooks import PROJECT_WORKBOOK as WORKBOOK  # noqa: E402

_HEATING_KPI = "specific_heating_demand_kwh_m2"


def _require_workbook():
    if not WORKBOOK.exists():
        pytest.skip("PHPP AKTUELL workbook not present")


def _cached_heating() -> float:
    """Read the cached (last-Excel-saved) heating demand, no recalc needed."""
    wb = openpyxl.load_workbook(WORKBOOK, data_only=True, keep_vba=False)
    try:
        return wb["Verification"]["I36"].value
    finally:
        wb.close()


def test_safe_set_records_structured_before_after_evidence():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Inputs"
    ws["B2"] = 350

    assert phpp_graph_eval._safe_set(wb, "Inputs", "B2", 341) is None
    assert getattr(wb, "_arx_write_log") == [{
        "coordinate": "Inputs!B2", "before": 350, "after": 341,
    }]


# Drives a real LibreOffice headless recalc of the workbook (~66 s). Its sibling
# below stubs soffice out and stays in the fast run.
@pytest.mark.slow
def test_n50_recalc_moves_heating_in_expected_direction():
    """Writing n50 0.6 -> 0.4 reduces infiltration and lowers heating demand."""
    _require_workbook()
    if not phpp_bridge.soffice_available():
        pytest.skip("LibreOffice (soffice) not available")

    baseline = _cached_heating()
    assert isinstance(baseline, (int, float)), "expected a cached heating value"

    result = evaluate_design(str(WORKBOOK), {"n50": 0.4})

    assert result["recalc"]["status"] == "exact"
    assert _HEATING_KPI in result["exact_outputs"]
    after = result["exact_outputs"][_HEATING_KPI]
    # Airtightness improves -> infiltration loss falls -> heating demand falls.
    assert after < baseline
    assert result["applied"] == ["n50"]
    assert result["not_writable"] == []


def test_unknown_and_nonwritable_levers_degrade_without_raising(monkeypatch):
    """An unknown lever and a component-selection lever both become not_writable."""
    _require_workbook()
    # Degradation happens before recalc, so this test stubs out BOTH slow steps and
    # asserts nothing about real KPI values.
    #
    # IT STUBBED THE WRONG FUNCTION. Until refactor unit D1 this patched
    # `read_exact_outputs`, which `evaluate_design` never calls — its only callers
    # in app/ are its own definition (`phpp_bridge.py:301`) and
    # `phpp_importer.py:2206`. The real path is
    # evaluate_design -> evaluate_designs -> _recalc_wave -> `read_recalculated`.
    # So on a machine without soffice the unstubbed call raised RecalcUnavailable,
    # `_recalc_wave` caught it, `recalc["status"]` became "failed" and the last
    # assertion below failed; where soffice DOES exist the test passed only by
    # paying a real ~60 s recalculation. A guardrail test that needs the
    # guarded-against dependency present in order to pass is not a guardrail.
    #
    # `verified_baseline` still needs its own stub: it compares a recalc against
    # EVERY cached Output_* value in the workbook, so a one-KPI stub reads as a
    # wall of mismatches and the gate returns "unverified". This test only ever
    # passed because the LibreOffice sibling above ran first and left a real
    # "verified" gate in its (path, mtime, size) LRU. Marking that sibling `slow`
    # removed it from the default run and exposed the coupling.
    recalc_calls: list[tuple] = []

    def _fake_read_recalculated(path, coords, scan_sheets, cells=None):
        """The 4-tuple `_recalc_wave` unpacks: KPIs, numeric scan, raw cells, path."""
        recalc_calls.append((str(path), tuple(sorted(coords)), scan_sheets))
        return {"specific_heating_demand_kwh_m2": 80.0}, frozenset(), {}, str(path)

    monkeypatch.setattr(phpp_bridge, "read_recalculated", _fake_read_recalculated)
    monkeypatch.setattr(
        phpp_graph_eval, "verified_baseline",
        lambda source_path, coords: {
            "status": "verified",
            "checked": 1,
            "values": {"specific_heating_demand_kwh_m2": 80.0},
        },
    )

    result = evaluate_design(str(WORKBOOK), {"bogus_lever": 1.0, "window_uw": 0.8})

    levers = {nw["lever"] for nw in result["not_writable"]}
    assert "bogus_lever" in levers          # unknown -> graceful degradation
    assert "window_uw" in levers            # component lookup, no scalar input
    assert result["applied"] == []
    assert result["recalc"]["status"] == "exact"  # stub returned without raising
    # D1 is a test-only change, so it carries its own proof that the stub is on the
    # path under test: if this is 0 the recalculation went somewhere else and the
    # assertion above is passing for a reason nobody chose.
    assert len(recalc_calls) == 1, f"read_recalculated called {len(recalc_calls)}x"


# ── the write address (U4) ─────────────────────────────────────────────────────
#
# ``_write_scalar`` used to stop one hop short of the real input cell: n50's named
# range resolves to a display cell whose chain runs through the ``Variants``
# active-variant mirror, and the old rule landed on that mirror — a locked formula
# cell — instead of the literal in the active variant's column.  These tests are
# CI-real: they build the chain in memory (``.gitignore`` excludes ``*.xlsx``, so a
# committed real-workbook fixture is not an option) and pin both halves of the fix.


def _n50_chain_workbooks():
    """``(formulas, values)`` for the measured n50 chain, as two in-memory workbooks.

    ``D23 = "=Variants!E839"`` -> ``E839`` is the ``INDEX($E$9+1)`` variant mirror
    -> ``G839`` holds the literal 0.6.  ``G839..L839`` all hold 0.6 so the selector
    has to be evaluated, not value-matched.  A defined name points at the display
    cell, exactly as the workbook's own ``Lueftung_…_Drucktestluftwechsel`` does.
    """
    from openpyxl import Workbook
    from openpyxl.workbook.defined_name import DefinedName

    formulas = Workbook()
    vent = formulas.active
    vent.title = "Ventilation"
    variants = formulas.create_sheet("Variants")
    vent["D23"] = "=Variants!E839"
    variants["E839"] = '=IF(INDEX(F839:DA839,$E$9+1)="","",INDEX(F839:DA839,$E$9+1))'
    variants["E8"] = "1-Baseline"
    variants["E9"] = '=IF(E8<>"",VALUE(LEFT(E8,FIND("-",E8)-1)),"")'
    for col in ("G", "H", "I", "J", "K", "L"):
        variants[f"{col}839"] = 0.6
    formulas.defined_names["n50_test"] = DefinedName("n50_test", attr_text="Ventilation!$D$23")

    values = Workbook()
    vvent = values.active
    vvent.title = "Ventilation"
    vvariants = values.create_sheet("Variants")
    vvent["D23"] = 0.6
    vvariants["E839"] = 0.6
    vvariants["E8"] = "1-Baseline"
    vvariants["E9"] = 1
    for col in ("G", "H", "I", "J", "K", "L"):
        vvariants[f"{col}839"] = 0.6
    return formulas, values


def test_write_scalar_lands_on_the_active_variant_slot_not_the_mirror():
    """The write must reach Variants!G839 and leave the E839 mirror formula intact."""
    wb, wb_cached = _n50_chain_workbooks()

    ok, detail = phpp_graph_eval._write_scalar(wb, wb_cached, ["n50_test"], 0.4)

    assert ok is True
    assert wb["Variants"]["G839"].value == 0.4
    assert wb["Variants"]["E839"].value.startswith("=IF(INDEX("), "the mirror was overwritten"
    assert wb["Ventilation"]["D23"].value == "=Variants!E839"
    assert "Variants!G839" in detail
    assert "Variants!E9" in detail, "the write must record the selectors it resolved under"


def test_write_scalar_refuses_rather_than_overwriting_a_formula():
    """D13 — a chain that cannot be resolved past a formula cell writes nothing."""
    wb, wb_cached = _n50_chain_workbooks()
    # Break the selector so the INDEX hop becomes ambiguous (six members hold 0.6).
    wb_cached["Variants"]["E9"] = None

    ok, detail = phpp_graph_eval._write_scalar(wb, wb_cached, ["n50_test"], 0.4)

    assert ok is False
    assert "ambiguous" in detail
    assert wb["Variants"]["E839"].value.startswith("=IF(INDEX(")
    assert wb["Variants"]["G839"].value == 0.6, "nothing may be written on a refusal"


def test_safe_set_never_writes_over_a_formula():
    wb, _values = _n50_chain_workbooks()

    refusal = phpp_graph_eval._safe_set(wb, "Variants", "E839", 0.4)
    accepted = phpp_graph_eval._safe_set(wb, "Variants", "G839", 0.4)

    assert refusal is not None and "D13" in refusal
    assert wb["Variants"]["E839"].value.startswith("=IF(INDEX(")
    assert accepted is None and wb["Variants"]["G839"].value == 0.4


@pytest.mark.slow
def test_no_numeric_lever_targets_a_cell_holding_text():
    """A scalar lever pointed at a text enum is silent corruption, not a bad input.

    ``ventilation_hr_efficiency`` was a scalar writing
    ``Lueftung_Effektiver_Waermebereitstellungsgrad_Geraet``, which in V10.6 holds
    ``"1-Inside thermal envelope"`` — where the unit sits, not its efficiency.
    Writing 0.90 there was accepted, reported ``not_writable: []`` and a recalc
    status of **verified**, and returned heating +25.5 kWh/(m²a) with PER -94.0.
    Every gate was green: the write landed, the baseline reproduced, nothing threw.
    Only the physics said otherwise.

    This is the class-wide guard. It needs the real workbook because the defect is
    the relationship between a spec and a specific file's contents — no fixture can
    stand in for it.
    """
    _require_workbook()
    from app import phpp_brain

    session = phpp_brain.get_session(str(WORKBOOK), None)
    nodes = session.graph.nodes or {}

    offenders = []
    for row in phpp_graph_eval.writable_levers(session):
        lever = row.get("lever")
        if not lever or row.get("kind") not in ("scalar", "column", "area_scale"):
            continue
        for cell in (row.get("cells") or [])[:4]:
            value = (nodes.get(cell) or {}).get("value")
            if isinstance(value, str) and value.strip():
                offenders.append(f"{lever} -> {cell} holds {value!r}")
                break

    assert not offenders, (
        "a numeric lever would write a number over a text cell: " + "; ".join(offenders))


@pytest.mark.slow
def test_the_reverse_cone_reaches_the_envelope_inputs_it_used_to_stop_short_of():
    """Collapsed range nodes have ZERO predecessors, so a plain reverse walk stops
    at every table boundary — and that is where the envelope inputs live.

    Measured before this: nx.has_path("U-values!R55", "Verification!I36") is False,
    and the heating KPI's reverse cone held 10,849 nodes with none of the wall,
    roof, floor, glazing, frame, window-area or overhang inputs among them. The
    membership walk restores the three routes (range membership, value-verified
    join, 2-D expansion) during traversal, adding no edge to the compiled DAG.
    """
    _require_workbook()
    from app import phpp_brain, phpp_bridge

    session = phpp_brain.get_session(str(WORKBOOK), None)
    target = "Verification!I36"

    plain = phpp_bridge.reverse_cone(session.graph, [target])
    mediated = phpp_bridge.membership_reverse_cone(session.graph, [target])["cone"]

    envelope = ["U-values!R55", "U-values!R13", "U-values!R97",
                "Windows!R23", "Shading!AF23", "Variants!G604"]
    assert not any(c in plain for c in envelope), (
        "the plain cone already reaches the envelope — this test no longer "
        "describes the defect it was written for")
    missing = [c for c in envelope if c not in mediated]
    assert not missing, f"membership walk still cannot reach {missing}"


@pytest.mark.slow
def test_the_reverse_cone_reports_reference_catalogues_instead_of_flattening_them():
    """Opening every collapsed range returned 489,013 of 589,670 nodes — 83% of the
    graph — which tells an agent that almost everything affects heating demand.

    The large ranges are reference catalogues (Components!MJ13:OL512 is 27,500
    cells of certified components), not input tables. They are reported so the
    caller knows they feed the KPI and can drill in with reachable_kpis, rather
    than being flattened into the answer or silently dropped.
    """
    _require_workbook()
    from app import phpp_brain, phpp_bridge

    session = phpp_brain.get_session(str(WORKBOOK), None)
    out = phpp_bridge.membership_reverse_cone(session.graph, ["Verification!I36"])

    assert out["ranges_not_expanded"], "no catalogue was reported"
    for entry in out["ranges_not_expanded"]:
        assert entry["members"] > 0 and entry["range"]
        assert "reason" in entry
    assert len(out["cone"]) < session.graph.graph.number_of_nodes() * 0.75, (
        f"cone is {len(out['cone']):,} nodes — the selective expansion is not holding")


@pytest.mark.slow
def test_the_active_climate_row_is_reachable_and_the_other_994_are_not():
    """PHPP embeds 1,232 BODYE weather stations and lives on exactly one.

    To a membership walk every catalogue column looks like an input table:
    3,246 collapsed single-column ranges over the same 1,232 rows, ~3.19M member
    coordinates of which 147 can matter. The size gate therefore refused them all,
    and the ACTIVE station's row was unreachable — reported as feeding the KPI and
    never opened. Resolved to one row a column is 1 member, so it opens safely.

    This is a correctness fix before it is a size one: the 994 unselected stations
    do not feed this building's KPIs, and a cone that lists them says something
    false.
    """
    _require_workbook()
    from app import phpp_brain, phpp_bridge
    from phpp import analysis

    session = phpp_brain.get_session(str(WORKBOOK), None)
    model = session.graph

    row = analysis.active_catalogue_row(model, "Climate")
    assert row is not None, "the workbook's own climate selection did not resolve"

    pruned = analysis.catalogue_prune(model, f"Climate!I242:I1473")
    assert pruned == [f"Climate!I{row}"], "a catalogue column opened to more than its live row"
    assert analysis.catalogue_prune(model, "U-values!L8:R1265") is None, (
        "a non-catalogue range was pruned as if it were one")

    cone = phpp_bridge.membership_reverse_cone(model, ["Verification!I36"])["cone"]
    live = [c for c in cone if c.startswith("Climate!") and c.endswith(str(row))]
    assert len(live) > 50, f"only {len(live)} cells of the live climate row are reachable"
    # A neighbouring station must NOT be in the cone.
    other = row + 1 if row + 1 <= 1473 else row - 1
    assert not [c for c in cone if c.startswith("Climate!") and c.endswith(str(other))], (
        "an unselected climate station is reported as feeding the KPI")


class TestEngineResilience:
    """A three-turn conversation ran against a dead LibreOffice — exit 134 on
    every attempt — while /status said ok because soffice was on PATH. ~5
    expensive calls were burned rediscovering the same corpse, and the leak
    behind the leading cause was measured at 615 profiles + 615 output dirs =
    12 GB of TMPDIR that nothing ever deleted."""

    def test_one_crash_opens_the_breaker_and_refusal_is_instant(self, monkeypatch):
        import time as _t

        from app import phpp_bridge as b

        br = b._EngineBreaker()
        br.record_failure("Abort trap: 6 (exit 134)")
        t0 = _t.monotonic()
        try:
            br.check()
            raise AssertionError("an open breaker let a call through")
        except b.RecalcUnavailable as exc:
            msg = str(exc)
        assert _t.monotonic() - t0 < 0.05, "the refusal itself must be instant"
        # The message must be honest about transience — a user reading it must
        # not conclude the workbook is broken or that numbers were written.
        assert "transient" in msg and "nothing was written" in msg
        assert br.snapshot()["state"] == "open"

    def test_the_cooldown_lets_one_probe_through_and_success_closes(self):
        import time as _t

        from app import phpp_bridge as b

        br = b._EngineBreaker()
        br.record_failure("exit 134")
        br.opened_at = _t.monotonic() - (b.ENGINE_COOLDOWN_S + 1)
        br.check()          # half-open: must NOT raise
        br.record_success()
        assert br.snapshot()["state"] == "closed"

    def test_the_reaper_removes_only_our_stale_dirs(self, tmp_path, monkeypatch):
        import tempfile as _tf
        import time as _t

        from phpp import recalc as r

        monkeypatch.setattr(_tf, "gettempdir", lambda: str(tmp_path))
        old = tmp_path / "lo_profile_old"; old.mkdir()
        new = tmp_path / "recalc_new"; new.mkdir()
        theirs = tmp_path / "somebody_elses_dir"; theirs.mkdir()
        stale = _t.time() - r._REAP_AGE_S - 60
        import os
        os.utime(old, (stale, stale))
        removed = r._reap_stale()
        assert removed == 1
        assert not old.exists(), "the stale profile survived"
        assert new.exists(), "a FRESH dir was reaped — that kills a running recalc"
        assert theirs.exists(), "the reaper touched a dir that is not ours"

    def test_profile_dirs_do_not_leak_from_a_recalc(self, tmp_path, monkeypatch):
        """The measured leak: every recalc left its throwaway profile behind."""
        import itertools
        import subprocess as _sp
        import tempfile as _tf

        from phpp import recalc as r

        monkeypatch.setattr(_tf, "gettempdir", lambda: str(tmp_path))

        # UNIQUE PER CALL, which is `mkdtemp`'s actual contract. The first
        # version of this stub returned `<prefix>x` every time and called
        # `mkdir()`, so a SECOND call with the same prefix raised
        # FileExistsError — and `_build_profile_template` legitimately takes two
        # output directories, because `--convert-to --outdir X` on a file already
        # in X makes LibreOffice exit 1. A stub that cannot be called twice fails
        # correct code and says nothing about the leak this test is named for.
        made = itertools.count()

        def _mkdtemp(prefix=""):
            path = tmp_path / f"{prefix}{next(made)}"
            path.mkdir()
            return str(path.absolute())

        monkeypatch.setattr(_tf, "mkdtemp", _mkdtemp)
        src = tmp_path / "wb.xlsx"; src.write_bytes(b"fake")

        def fake_run(cmd, **kw):
            out = [a for i, a in enumerate(cmd) if cmd[i - 1] == "--outdir"][0]
            (Path(out) / "wb.xlsx").write_bytes(b"fake-out")
            return _sp.CompletedProcess(cmd, 0, "", "")

        monkeypatch.setattr(_sp, "run", fake_run)
        from pathlib import Path
        r.recalc_with_libreoffice(src, out_dir=tmp_path / "out")
        leaked = [d for d in tmp_path.iterdir() if d.name.startswith("lo_profile_")]
        assert not leaked, f"profile dirs left behind: {leaked}"

    @pytest.mark.slow
    def test_the_canary_proves_arithmetic_not_just_a_binary_on_path(self):
        from app import phpp_bridge as b

        if not b.soffice_available():
            pytest.skip("LibreOffice not available")
        result = b.recalc_canary(force=True)
        assert result["ok"] is True, f"canary failed: {result['error']}"
        assert result["seconds"] < 60


@pytest.mark.slow
def test_parallel_writes_produce_the_serial_paths_results():
    """The one property parallel recalc must have: identical results.

    A concurrency bug here does not fail loudly — it returns an exact wrong
    number, the single thing this platform must never do. The write phase runs
    in spawned processes for n>=2; this pins the outcome against the physics the
    serial path established (n50 tightening helps a little, wall lambda a lot,
    roof refused as non-writable on this file).
    """
    _require_workbook()
    from app import phpp_graph_eval as pge

    rows = pge.evaluate_designs(str(WORKBOOK),
                                [{"n50": 0.4}, {"wall_u": 0.022}, {"roof_u": 0.022}])
    by = {tuple(r["changes"]): r for r in rows}
    n50 = by[("n50",)]
    wall = by[("wall_u",)]
    roof = by[("roof_u",)]
    assert n50["recalc"]["status"] == "exact" and n50["applied"] == ["n50"]
    assert wall["recalc"]["status"] == "exact" and wall["applied"] == ["wall_u"]
    d_n50 = n50["deltas"]["specific_heating_demand_kwh_m2"]
    d_wall = wall["deltas"]["specific_heating_demand_kwh_m2"]
    assert -1.5 < d_n50 < -0.3, f"n50 delta off the serial baseline: {d_n50}"
    # -18.1, not the -10.7 of tests 4-6: the wall has TWO external-wall
    # assemblies (EW-1, EW-2) and the old write reached only EW-1 — EW-2's
    # thickness cell is a formula into the Variants table and was refused
    # silently inside the per-assembly loop. Both resolve to their literal now,
    # and the write detail names both (test 6, 2026-08-21).
    assert -21 < d_wall < -15, f"wall delta off the serial baseline: {d_wall}"
    # roof_u now resolves through the Variants table (λ literal → thickness in the
    # row below, value-verified) instead of refusing at the =G99 formula.
    assert roof["applied"] == ["roof_u"], "roof_u no longer resolves on the Variants workbook"


# ── slots that break a workbook (test 5, 2026-08-21) ─────────────────────────

def test_unreadable_cells_are_diffed_per_sheet():
    """LibreOffice leaves no readable #DIV/0!; a broken cell is simply absent from
    the numeric set, so the diagnosis is the per-sheet difference."""
    base = frozenset({"Windows!W16", "Windows!W17", "Summer!C5", "Verification!I36", "PER!S19"})
    after = frozenset({"Windows!W17", "PER!S19"})
    d = phpp_graph_eval._unreadable_cells(base, after)
    assert d["count"] == 3
    assert d["by_sheet"] == {"Summer": 1, "Verification": 1, "Windows": 1}
    assert d["first_by_sheet"]["Windows"] == ["Windows!W16"]


def test_partial_write_names_the_slots_left_unchanged():
    writes = {"window_frame_component": {
        "targets": ["Variants!G605", "Variants!G614"], "written": ["Variants!G605"],
        "skipped": [{"coord": "Variants!G614", "current": "02ud-Flora - Wood Alu IV78 F",
                     "why": "writing this slot breaks the model — proven on this workbook"}]}}
    p = phpp_graph_eval._partial_write(writes)
    assert "window_frame_component" in p
    assert p["window_frame_component"]["skipped"][0]["coord"] == "Variants!G614"
    assert "1 of 2" in p["window_frame_component"]["note"]
    assert phpp_graph_eval._partial_write({"n50": {"targets": ["Ventilation!M23"],
                                                    "written": ["Ventilation!M23"],
                                                    "skipped": []}}) == {}


def test_breaking_slots_are_remembered_per_file_signature(tmp_path):
    f = tmp_path / "wb.xlsx"
    f.write_bytes(b"x")
    assert phpp_graph_eval.breaking_slots(f, "PHPP_Komponenten_Liste_Fensterrahmen") == {}
    phpp_graph_eval._remember_breaking(f, "PHPP_Komponenten_Liste_Fensterrahmen",
                                       {"Variants!G614": {"current": "F", "broken_kpis": ["x"]}})
    assert "Variants!G614" in phpp_graph_eval.breaking_slots(f, "PHPP_Komponenten_Liste_Fensterrahmen")
    # a different file (signature) knows nothing
    g = tmp_path / "other.xlsx"
    g.write_bytes(b"xy")
    assert phpp_graph_eval.breaking_slots(g, "PHPP_Komponenten_Liste_Fensterrahmen") == {}
    # a missing file never raises
    assert phpp_graph_eval.breaking_slots(tmp_path / "nope.xlsx", "L") == {}


@pytest.mark.slow
def test_a_frame_write_that_breaks_one_slot_is_rescued_and_measured():
    """The frame lever writes four slots; the type-2 slot (a fixed pane) breaks
    the model with 52ud-PH-RAHMEN. The platform must find that slot, leave it
    unchanged, and return the measurement of the other three — and the second
    call must skip the culprit up front."""
    if not WORKBOOK.exists():
        pytest.skip("PHPP AKTUELL workbook not present")
    wb = WORKBOOK
    out = phpp_graph_eval.evaluate_design(wb, {"window_frame_component": "52ud-PH-RAHMEN: gute therm. Qualität"})
    rc = out["recalc"]
    assert rc["status"] == "exact", rc
    assert "window_frame_component" in out["applied"]
    assert rc.get("rescued") and "Variants!G614" in rc["rescued"]
    pw = rc["partial_write"]["window_frame_component"]
    assert [x["coord"] for x in pw["skipped"]] == ["Variants!G614"]
    assert set(pw["written"]) == {"Variants!G605", "Variants!G623", "Variants!G632"}
    assert -26.0 < out["deltas"]["specific_heating_demand_kwh_m2"] < -19.0
    # The window U the swap produced, read back from the rescued recalculation —
    # the only LIVE path through a glazing/frame lever, so the windows half of the
    # element_u contract is pinned on the real workbook here and not only on the
    # in-memory fixture (review of that unit, 2026-08-23).
    win = out["element_u"]["windows"]
    assert set(out["element_u"]) == {"windows"}, "an insulation role was reported too"
    assert win["cell"] == "Verification!I72" and win["applied"] == ["window_frame_component"]
    assert win["before"] == pytest.approx(1.4009660431446378, rel=1e-6)
    assert win["after"] < win["before"], win
    assert "Windows/Entrance doors" in win["note"], win["note"]
    diag = rc["slot_diagnosis"]
    assert diag["breaking"] == ["Variants!G614"]
    assert diag["per_slot"]["Variants!G605"]["status"] == "exact"
    assert diag["per_slot"]["Variants!G614"]["unreadable_cells"]["by_sheet"].get("Summer", 0) > 100
    # cached: the culprit is skipped before anything is written
    out2 = phpp_graph_eval.evaluate_design(wb, {"window_frame_component": "52ud-PH-RAHMEN: gute therm. Qualität", "n50": 0.4})
    assert out2["recalc"]["status"] == "exact" and "rescued" not in out2["recalc"]
    assert "window_frame_component" in out2["recalc"]["partial_write"]


@pytest.mark.slow
def test_explicit_insulation_levers_write_the_variant_literals_and_recalculate():
    """Test 6's finding: wall_u wrote 175 → 600 mm while the answer said 'λ → 0.022'.
    Three levers per element now say what they write, and roof/floor — refused
    in every earlier test — resolve to the Variants literals and measure."""
    _require_workbook()
    import openpyxl, shutil, tempfile
    dst = Path(tempfile.mkdtemp()) / "p.xlsx"; shutil.copyfile(WORKBOOK, dst)
    cached = openpyxl.load_workbook(WORKBOOK, data_only=True, keep_vba=False)
    wb = openpyxl.load_workbook(dst, data_only=False, keep_vba=False)
    writes = {}
    applied, nw = phpp_graph_eval._apply_changes(
        wb, cached, {"roof_insulation_lambda": 0.022, "roof_insulation_thickness_mm": 250,
                     "floor_insulation_thickness_mm": 200, "roof_u": 0.15}, WORKBOOK, writes_out=writes)
    assert set(applied) == {"roof_insulation_lambda", "roof_insulation_thickness_mm",
                            "floor_insulation_thickness_mm", "roof_u"} and nw == []
    assert "Variants!G376" in writes["roof_insulation_lambda"]["detail"]
    assert "100 → 250 mm at Variants!G377" in writes["roof_insulation_thickness_mm"]["detail"]
    assert "Variants!G371" in writes["floor_insulation_thickness_mm"]["detail"]
    assert "to reach U 0.15" in writes["roof_u"]["detail"] and "λ 0.039" in writes["roof_u"]["detail"]
    # a λ passed to the U-target lever is caught by the range check, not modelled
    assert "out of range" in phpp_graph_eval._write_u_value(wb, cached, "wall", 0.005)[1]

    rows = phpp_graph_eval.evaluate_designs(WORKBOOK, [{"roof_insulation_thickness_mm": 250}])
    r = rows[0]
    assert r["recalc"]["status"] == "exact" and r["applied"] == ["roof_insulation_thickness_mm"]
    assert -11.0 < r["deltas"]["specific_heating_demand_kwh_m2"] < -8.0
    assert "Variants!G377" in r["writes"]["roof_insulation_thickness_mm"]["detail"]


# ── element U-values read back after the recalc (test 7, 2026-08-21) ──────────
#
# Test 7's conversation (787d964f7cff) asked for an EnerPHit component-method
# check after a package that wrote roof 360 mm / wall 300 mm / floor 250 mm.
# ``evaluate_change`` returned the KPI set and nothing else, so the model had no
# post-change U-values and wrote "wall 0.13, roof ~0.10, floor ~0.08 — solver
# outputs". The solver writes a thickness; the U that
# results is a cell in the U-values sheet, and nothing read it back.
#
# These are CI-real: ``.gitignore`` excludes ``*.xlsx``, so the block layout the
# derivation depends on is built in memory, exactly as the reference file lays it
# out (21-row pitch, description L..P + code in Q, layer table L..Q with the
# thickness in R, the U result in R on the row whose Q label says "U-value").


def _u_values_workbook():
    """Two U-value assembly blocks + the Areas rows that weight them, in memory.

    Mirrors PHPP EN V10.6: block 1 at rows 8-27, block 2 at rows 29-48, layer
    table five rows above the totals, ΔU supplement in the same column as the
    result — which is why the scan has to stop at the next block.
    """
    from openpyxl import Workbook
    from openpyxl.workbook.defined_name import DefinedName

    wb = Workbook()
    uv = wb.active
    uv.title = "U-values"

    def block(idx, first_row, name, code, u_value, layers):
        bez_row = first_row
        teil0, teil1 = first_row + 5, first_row + 12
        uv[f"L{bez_row}"] = name
        uv[f"Q{bez_row}"] = code
        uv[f"Q{first_row + 3}"] = "U-value supplement [W/(m²K)]"
        uv[f"R{first_row + 3}"] = 0
        uv[f"M{first_row + 4}"] = "l [W/(mK)]"
        uv[f"R{first_row + 4}"] = "Thickness [mm]"
        for n, (desc, lam, d) in enumerate(layers):
            uv[f"L{teil0 + n}"] = desc
            uv[f"M{teil0 + n}"] = lam
            uv[f"R{teil0 + n}"] = d
        if u_value is not None:
            uv[f"Q{teil1 + 5}"] = "U-value [W/(m²K)]:"
            uv[f"R{teil1 + 5}"] = u_value
        for suffix, ref in (("Bezeichnung", f"L{bez_row}:P{bez_row}"),
                            ("Teilflaechen", f"L{teil0}:Q{teil1}"),
                            ("Summe_Breite_Dicke", f"R{teil0}:R{teil1}"),
                            ("Delta_U", f"R{first_row + 3}")):
            wb.defined_names[f"U_Werte_Bauteil_{idx}_{suffix}"] = DefinedName(
                f"U_Werte_Bauteil_{idx}_{suffix}", attr_text=f"'U-values'!{ref}")

    block(1, 8, "Ground Floor Slab", "01ud", 0.20,
          [("PIR insulation", 0.026, 120), ("Concrete", 2.3, 200)])
    block(2, 29, "External Wall EW-1", "02ud", 0.19,
          [("Mineral wool", 0.035, 175), ("CLT", 0.13, 100)])
    block(3, 50, "External Wall EW-2", "03ud", 0.21,
          [("Mineral wool", 0.035, 150), ("CLT", 0.13, 100)])

    areas = wb.create_sheet("Areas")
    for n, (row, code, area) in enumerate(
            [(41, "01ud-Ground Floor Slab", 60.0),
             (42, "02ud-External Wall EW-1", 100.0),
             (43, "03ud-External Wall EW-2", 50.0),
             (44, "03ud-External Wall EW-2", 25.0)]):
        areas[f"AA{row}"] = code
        areas[f"Z{row}"] = area
    wb.defined_names["Flaechen_Flaecheneingabe_Bauteilaufbau"] = DefinedName(
        "Flaechen_Flaecheneingabe_Bauteilaufbau", attr_text="Areas!$AA$41:$AA$44")
    wb.defined_names["PHPP_Flaechen_Flaeche"] = DefinedName(
        "PHPP_Flaechen_Flaeche", attr_text="Areas!$Z$41:$Z$44")

    ver = wb.create_sheet("Verification")
    # Laid out as EN V10.6 lays it out: the label in G, the unit in H, the value
    # in I — which is why the label scan takes the LEFTMOST string and not the
    # nearest one ("W/(m²K)" would otherwise be quoted as the label).
    ver["G72"] = "Windows/Entrance doors (UW/D,installed)          '"
    ver["H72"] = "W/(m²K)"
    ver["I72"] = 1.40
    ver["I73"] = "-"
    for name, ref in (("Output_Uw_vertikal", "$I$72"), ("Output_Uw_geneigt", "$I$73")):
        wb.defined_names[name] = DefinedName(name, attr_text=f"Verification!{ref}")
    return wb


def test_the_u_result_cell_is_derived_from_the_block_never_hard_coded():
    """No named range holds the assembly's U — all 720 U_Werte_* names of the
    reference workbook were enumerated and none of them does — so it is derived:
    thickness column, row whose label one column left reads "U-value"."""
    wb = _u_values_workbook()
    resolve = lambda n: phpp_graph_eval._resolve(wb, n)  # noqa: E731
    value_at = phpp_graph_eval._workbook_value_at(wb)

    assert phpp_graph_eval._u_result_coord(resolve, value_at, 1) == "U-values!R25"
    assert phpp_graph_eval._u_result_coord(resolve, value_at, 2) == "U-values!R46"
    assert phpp_graph_eval._u_result_coord(resolve, value_at, 3) == "U-values!R67"


@pytest.mark.parametrize("lever, value, cells, unit", [
    ("wall_u", 0.15, ["U-values!R34", "U-values!R55"], "mm"),
    ("wall_insulation_thickness_mm", 250, ["U-values!R34", "U-values!R55"], "mm"),
    ("wall_insulation_lambda", 0.022, ["U-values!M34", "U-values!M55"], "W/(mK)"),
])
def test_each_journal_entry_carries_the_unit_of_the_cell_it_wrote(lever, value, cells, unit):
    """``wall_u`` takes a TARGET U-value and writes insulation THICKNESS cells. The
    journal used to carry one row-level unit per lever kind — W/(m²K) for
    ``wall_u`` — and ``_write_refs`` lent it to every cell, so live on 2026-09-30
    (agent eval v2, C1-de) Variants!G373 was published as 349.665 W/(m²K). The
    unit is now recorded where the cell is written, by the strategy that knows
    what it wrote, and the row carries none to be misread."""
    wb = _u_values_workbook()
    writes: dict = {}

    applied, not_writable = phpp_graph_eval._apply_changes(
        wb, wb, {lever: value}, None, writes_out=writes)

    assert applied == [lever] and not_writable == []
    journal = writes[lever]["writes"]
    assert [w["coordinate"] for w in journal] == cells
    assert [w.get("unit") for w in journal] == [unit] * len(cells), journal
    assert "unit" not in writes[lever], "a row-level unit names the lever, not the cell"


def test_a_block_with_no_result_row_never_reports_its_neighbours_delta_u():
    """The ΔU supplement label ("U-value supplement") sits in the SAME column as
    the result, one block down. Without the next-block bound, a block whose result
    row is missing would report a 0 W/(m²K) supplement as its U-value."""
    wb = _u_values_workbook()
    wb["U-values"]["Q25"] = None          # block 1 loses its result row
    resolve = lambda n: phpp_graph_eval._resolve(wb, n)  # noqa: E731

    coord = phpp_graph_eval._u_result_coord(
        resolve, phpp_graph_eval._workbook_value_at(wb), 1)

    assert coord is None, f"walked into the next block and returned {coord}"


def test_the_probe_map_resolves_every_role_its_areas_and_the_window_cell():
    m = phpp_graph_eval._element_u_map_from(_u_values_workbook())

    assert sorted(m["roles"]) == ["floor", "wall"]
    assert [e["u_cell"] for e in m["roles"]["wall"]] == ["U-values!R46", "U-values!R67"]
    # EW-2 is two area rows; the join is on the assembly CODE because the Areas
    # text is truncated on the real workbook ('03ud-Ground Floor External Walls').
    assert [len(e["area_cells"]) for e in m["roles"]["wall"]] == [1, 2]
    assert m["roles"]["floor"][0]["cached_u"] == 0.20
    populated = [w for w in m["windows"] if w["populated"]]
    assert [w["cell"] for w in populated] == ["Verification!I72"]
    # every probe is namespaced so it can ride the KPI read without joining it
    assert all(k.startswith(phpp_graph_eval._PROBE_PREFIX) for k in m["coords"])
    assert set(m["coords"].values()) >= {"U-values!R25", "U-values!R46",
                                         "U-values!R67", "Verification!I72"}


def test_a_probe_never_reaches_the_kpi_contract():
    """exact_outputs/deltas are the KPI contract; a U-value riding the same read
    must be split off before either is built."""
    kpis, probes = phpp_graph_eval._probe_split({
        "specific_heating_demand_kwh_m2": 80.0,
        phpp_graph_eval._PROBE_PREFIX + "U-values!R88": 0.19,
    })
    assert kpis == {"specific_heating_demand_kwh_m2": 80.0}
    assert probes == {"U-values!R88": 0.19}


def _report(changes, applied, after, wb=None):
    m = phpp_graph_eval._element_u_map_from(wb or _u_values_workbook())
    before = {"U-values!R25": 0.20, "U-values!R46": 0.19, "U-values!R67": 0.21,
              "Verification!I72": 1.40,
              "Areas!Z41": 60.0, "Areas!Z42": 100.0, "Areas!Z43": 50.0, "Areas!Z44": 25.0}
    return phpp_graph_eval._element_u_report(m, before, {**before, **after},
                                             changes, applied)


def test_a_single_assembly_role_carries_its_own_cell_and_both_values():
    out = _report({"floor_insulation_thickness_mm": 250}, ["floor_insulation_thickness_mm"],
                  {"U-values!R25": 0.11})

    floor = out["floor"]
    assert floor["cell"] == "U-values!R25"
    assert (floor["before"], floor["after"]) == (0.20, 0.11)
    assert floor["unit"] == "W/(m²K)"
    assert floor["applied"] == ["floor_insulation_thickness_mm"]
    assert [a["assembly"] for a in floor["assemblies"]] == ["Ground Floor Slab"]


def test_two_assemblies_are_reported_each_and_the_mean_is_area_weighted():
    """wall = EW-1 + EW-2. Each assembly's own before/after is listed; the mean is
    weighted with the workbook's OWN area rows (100 m² + 75 m²)."""
    out = _report({"wall_insulation_thickness_mm": 300}, ["wall_insulation_thickness_mm"],
                  {"U-values!R46": 0.12, "U-values!R67": 0.14})

    wall = out["wall"]
    assert [a["assembly"] for a in wall["assemblies"]] == ["External Wall EW-1",
                                                           "External Wall EW-2"]
    assert [a["after"] for a in wall["assemblies"]] == [0.12, 0.14]
    assert [a["area_m2"] for a in wall["assemblies"]] == [100.0, 75.0]
    assert wall["cell"] is None and wall["cells"] == ["U-values!R46", "U-values!R67"]
    assert wall["before"] == pytest.approx((0.19 * 100 + 0.21 * 75) / 175)
    assert wall["after"] == pytest.approx((0.12 * 100 + 0.14 * 75) / 175)
    assert "175.00 m²" in wall["mean_basis"]


def test_an_unweighable_role_omits_the_mean_and_says_so():
    """'Otherwise omit the mean and say so' — a partial weighting is an invented
    number wearing a measured one's clothes."""
    wb = _u_values_workbook()
    wb["Areas"]["Z43"] = None
    wb["Areas"]["Z44"] = None
    out = _report({"wall_insulation_thickness_mm": 300}, ["wall_insulation_thickness_mm"],
                  {"U-values!R46": 0.12, "U-values!R67": 0.14}, wb=wb)

    wall = out["wall"]
    assert wall["before"] is None and wall["after"] is None
    assert "no mean is reported" in wall["note"]
    assert [a["after"] for a in wall["assemblies"]] == [0.12, 0.14]


def test_a_window_component_lever_reads_the_workbooks_own_mean_uw():
    out = _report({"glazing_component": "95ud-Quadruple low-E"}, ["glazing_component"],
                  {"Verification!I72": 0.85})

    win = out["windows"]
    assert win["cell"] == "Verification!I72"
    assert (win["before"], win["after"]) == (1.40, 0.85)
    assert win["planes"][0]["named_range"] == "Output_Uw_vertikal"
    assert "vertical" in win["note"]
    assert "wall" not in out and "roof" not in out


def test_no_window_u_cell_means_a_note_not_an_invented_mean():
    wb = _u_values_workbook()
    wb["Verification"]["I72"] = "-"
    out = _report({"window_frame_component": "52ud-PH-RAHMEN"}, [],
                  {}, wb=wb)

    win = out["windows"]
    assert win["before"] is None and win["after"] is None and win["planes"] == []
    assert "publishes no mean installed window U-value" in win["note"]


def test_a_role_with_no_assembly_says_so_rather_than_reporting_nothing():
    out = _report({"roof_insulation_thickness_mm": 300}, [], {})
    assert out["roof"]["assemblies"] == []
    assert "no roof assembly" in out["roof"]["note"]
    assert out["roof"]["before"] is None and out["roof"]["after"] is None


# ── the row must enumerate what the WRITER writes (review, 2026-08-23) ─────────
#
# The first cut of this unit resolved the report's assemblies by a rule of its own
# and dropped whatever did not resolve. Both ways it could disagree with
# ``_find_assemblies(wb, role)`` — the rule the insulation levers actually write by
# — end in a real cell citing the wrong number, which is the defect class (see
# CLAUDE.md: ventilation_hr_efficiency, wall_u) this whole field exists to remove.


def test_a_role_the_writer_writes_in_full_is_never_reported_in_part():
    """Blank ONE of the two wall blocks' U-value cells: the writer still writes
    both walls, so a row shaped like the honest single-assembly case ("the wall
    U-value after the change", cited to a real cell) would be one of two walls
    served as the whole. It must refuse instead, and name what it could not read."""
    wb = _u_values_workbook()
    wb["U-values"]["R67"] = None                    # EW-2 loses its cached U

    assert [a["name"] for a in phpp_graph_eval._find_assemblies(wb, "wall")] == [
        "External Wall EW-1", "External Wall EW-2"], "the writer still writes both"

    m = phpp_graph_eval._element_u_map_from(wb)
    assert [e["assembly"] for e in m["roles"]["wall"]] == ["External Wall EW-1"]
    assert [u["assembly"] for u in m["unresolved"]["wall"]] == ["External Wall EW-2"]

    out = _report({"wall_insulation_thickness_mm": 300}, ["wall_insulation_thickness_mm"],
                  {"U-values!R46": 0.12}, wb=wb)
    wall = out["wall"]
    assert wall["cell"] is None and wall["before"] is None and wall["after"] is None
    assert wall["cells"] == ["U-values!R46"]
    assert "mean_basis" not in wall
    assert [u["assembly"] for u in wall["unresolved"]] == ["External Wall EW-2"]
    assert "External Wall EW-2" in wall["note"] and "could not be read back" in wall["note"]
    # and the one it did read is still there, whole
    assert [(a["cell"], a["after"]) for a in wall["assemblies"]] == [("U-values!R46", 0.12)]


def test_an_assembly_is_filed_under_every_role_that_writes_it():
    """'Kellerdecke' — a very common German name for a basement ceiling — matches
    the floor keyword 'kellerdecke' AND the roof keyword 'decke'. The writer takes
    every match; filing it under the first role only made the floor row refuse a U
    it had just changed."""
    wb = _u_values_workbook()
    wb["U-values"]["L8"] = "Kellerdecke"

    for role in ("floor", "roof"):
        assert [a["name"] for a in phpp_graph_eval._find_assemblies(wb, role)] == \
            ["Kellerdecke"], f"the writer writes it for {role}"

    m = phpp_graph_eval._element_u_map_from(wb)
    assert [e["assembly"] for e in m["roles"]["floor"]] == ["Kellerdecke"]
    assert [e["assembly"] for e in m["roles"]["roof"]] == ["Kellerdecke"]

    floor = _report({"floor_insulation_thickness_mm": 250},
                    ["floor_insulation_thickness_mm"],
                    {"U-values!R25": 0.11}, wb=wb)["floor"]
    assert (floor["cell"], floor["before"], floor["after"]) == ("U-values!R25", 0.20, 0.11)
    assert "no floor assembly" not in (floor["note"] or "")


def test_before_source_is_recorded_per_assembly_never_borrowed_by_a_sibling():
    """One assembly read from the recalculated baseline and its sibling from the
    workbook's Excel cache is the confound this field exists to expose. Labelling
    the whole role by whichever came last hides it — and a mean across the two
    would be half Excel, half LibreOffice."""
    m = phpp_graph_eval._element_u_map_from(_u_values_workbook())
    before = {"U-values!R46": 0.19,                  # EW-1 measured, EW-2 not
              "Areas!Z42": 100.0, "Areas!Z43": 50.0, "Areas!Z44": 25.0}
    after = {**before, "U-values!R46": 0.12, "U-values!R67": 0.14}

    wall = phpp_graph_eval._element_u_report(
        m, before, after, {"wall_insulation_thickness_mm": 300},
        ["wall_insulation_thickness_mm"])["wall"]

    assert [a["before_source"] for a in wall["assemblies"]] == [
        "the recalculated baseline", "the workbook's cached value"]
    assert wall["before_source"].startswith("mixed")
    assert wall["before"] is None and wall["after"] is None and "mean_basis" not in wall
    assert "Excel cache" in wall["note"]


def test_area_rows_that_do_not_span_the_same_rows_are_not_joined():
    """The value column is read at the assembly column's row numbers. A pair of
    ranges one row apart would weight every assembly with its neighbour's area and
    still be served as 'areas read from this workbook's own area rows'."""
    from openpyxl.workbook.defined_name import DefinedName
    wb = _u_values_workbook()
    wb.defined_names["PHPP_Flaechen_Flaeche"] = DefinedName(
        "PHPP_Flaechen_Flaeche", attr_text="Areas!$Z$42:$Z$45")   # off by one row

    m = phpp_graph_eval._element_u_map_from(wb)
    assert all(e["area_cells"] == [] for e in m["roles"]["wall"])
    assert "the same rows" in m["note"]

    wall = _report({"wall_insulation_thickness_mm": 300}, ["wall_insulation_thickness_mm"],
                   {"U-values!R46": 0.12, "U-values!R67": 0.14}, wb=wb)["wall"]
    assert wall["before"] is None and wall["after"] is None
    assert "the same rows" in wall["note"]


def test_the_window_note_quotes_the_workbooks_own_label_for_that_row():
    """EN V10.6 labels the cell behind Output_Uw_vertikal 'Windows/Entrance doors
    (UW/D,installed)': entrance doors are inside that mean, which is not the
    EnerPHit window population. The note is all the answer layer has to go on, so
    it quotes the label verbatim rather than the range name's suggestion."""
    win = _report({"glazing_component": "95ud-Quadruple low-E"}, ["glazing_component"],
                  {"Verification!I72": 0.85})["windows"]

    assert win["planes"][0]["label"] == "Windows/Entrance doors (UW/D,installed)"
    assert '"Windows/Entrance doors (UW/D,installed)"' in win["note"]
    assert "W/(m²K)" not in win["note"], "quoted the unit column, not the label"


def test_a_floor_row_says_it_is_the_element_u_not_the_ground_adjusted_one():
    """An EnerPHit component-method check is what reads this row. The U-values
    sheet computes the element U; PHPP's ground-coupled loss additionally applies
    the ISO 13370 reduction, and that is a different number on 'Ground'."""
    floor = _report({"floor_insulation_thickness_mm": 250},
                    ["floor_insulation_thickness_mm"], {"U-values!R25": 0.11})["floor"]

    assert "ISO 13370" in floor["note"] and "Ground" in floor["note"]
    assert floor["after"] == 0.11          # the caveat is a note, not a refusal


@pytest.mark.slow
def test_element_u_is_read_back_from_the_recalculated_workbook():
    """LIVE on the reference workbook, the two cases test 7 could not answer.

    roof +150 mm at λ 0.039 must move the roof's own U-value cell by the layer
    physics (1/U_after = 1/U_before + 0.150/0.039, ±10 %), and a wall change must
    report BOTH external-wall assemblies with the workbook's own area weighting —
    which is checked against a cell nothing here reads: Areas!P15, PHPP's own
    average U for the external-wall group (0.19371640220936806).
    """
    _require_workbook()
    if not phpp_bridge.soffice_available():
        pytest.skip("LibreOffice (soffice) not available")

    rows = phpp_graph_eval.evaluate_designs(
        str(WORKBOOK),
        [{"roof_insulation_thickness_mm": 250}, {"wall_insulation_thickness_mm": 300}])
    roof_row, wall_row = rows
    assert roof_row["recalc"]["status"] == "exact", roof_row["recalc"]
    assert wall_row["recalc"]["status"] == "exact", wall_row["recalc"]

    roof = roof_row["element_u"]["roof"]
    assert roof["cell"] == "U-values!R109"
    assert roof["before"] == pytest.approx(0.2876778008630334, rel=1e-6)
    assert roof["after"] < roof["before"]
    expected = 1.0 / (1.0 / roof["before"] + 0.150 / 0.039)
    assert roof["after"] == pytest.approx(expected, rel=0.10), (
        f"U {roof['after']} is not the layer physics ({expected}) within 10 %")
    assert roof["applied"] == ["roof_insulation_thickness_mm"]
    # the KPI contract is untouched: no U-value leaked into it
    assert not any(k.startswith(phpp_graph_eval._PROBE_PREFIX)
                   for k in set(roof_row["exact_outputs"]) | set(roof_row["deltas"]))

    wall = wall_row["element_u"]["wall"]
    names = [a["assembly"] for a in wall["assemblies"]]
    assert names == ["Ground Floor External Walls EW-2",
                     "First Floor External Walls EW-1"], names
    assert [a["cell"] for a in wall["assemblies"]] == ["U-values!R67", "U-values!R88"]
    assert all(a["after"] < a["before"] for a in wall["assemblies"])
    # the derivation, checked against PHPP's own area-weighted group average
    assert wall["before"] == pytest.approx(0.19371640220936806, rel=1e-6)
    assert sum(a["area_m2"] for a in wall["assemblies"]) == pytest.approx(166.1863628627554,
                                                                          rel=1e-9)
    assert "area-weighted over 2 assemblies" in wall["mean_basis"]
    # and the windows are not reported for an insulation change
    assert "windows" not in wall_row["element_u"]


def test_a_u_value_the_recalc_did_not_return_is_said_not_smuggled_into_a_mean():
    """An absent cell is the signature of one that broke (LibreOffice leaves no
    readable #DIV/0!), so it may not read as "unchanged" or vanish into a mean."""
    m = phpp_graph_eval._element_u_map_from(_u_values_workbook())
    before = {"U-values!R46": 0.19, "U-values!R67": 0.21,
              "Areas!Z42": 100.0, "Areas!Z43": 50.0, "Areas!Z44": 25.0}
    after = dict(before)
    del after["U-values!R67"]                      # EW-2 came back unreadable

    out = phpp_graph_eval._element_u_report(
        m, before, after, {"wall_insulation_thickness_mm": 300},
        ["wall_insulation_thickness_mm"])

    wall = out["wall"]
    assert [a["after"] for a in wall["assemblies"]] == [0.19, None]
    assert wall["before"] is None and wall["after"] is None
    assert "returned no U-value for U-values!R67" in wall["note"]
    assert "not all readable in the recalculated copy" in wall["note"]


# ── unit B2a: extra_coords, and the certification-standard selector ────────────
#
# Test 7 (2026-08-21, conversation 787d964f7cff) turn 3 asked for the file to be
# checked against EnerPHit instead of Classic. Two things were missing: nothing
# could ask the recalculated copy for a cell that is not an Output_* KPI (the
# limits live in Verification column K), and nothing could move the selector that
# decides which limits PHPP writes there. These tests pin both — the fast ones on
# synthetic workbooks, the slow ones on the real V10.6 file.


def _tiny_workbook(path: Path, *, heating: float = 80.0):
    """A minimal workbook with ONE Output_* named range, saved to ``path``.

    The coordinate validator only ever reads sheet names, and the row assembly
    only needs a gate that resolves — so this is enough to exercise both without a
    real PHPP file (``.gitignore`` excludes ``*.xlsx``, so a committed fixture is
    not an option).
    """
    from openpyxl import Workbook
    from openpyxl.workbook.defined_name import DefinedName

    wb = Workbook()
    ws = wb.active
    ws.title = "Verification"
    # A1 is written on every sheet on purpose: python-calamine hands back the
    # sheet's USED range, and ``phpp.recalc.read_values`` maps its first column to
    # A — so a sheet whose content starts further right would be read at the wrong
    # coordinates. Real PHPP sheets all start at A1; a fixture must too, and an
    # entirely empty sheet panics the reader outright.
    ws["A1"] = "PHPP fixture"
    ws["I36"] = heating
    ws["K36"] = 30
    ws["T11"] = "30-BODYE Low Energy Building"
    wb.create_sheet("Annual heating")["A1"] = "PHPP fixture"
    wb.defined_names["Output_Heizwaerme_Monatsverfahren"] = DefinedName(
        "Output_Heizwaerme_Monatsverfahren", attr_text="Verification!$I$36")
    wb.save(path)
    wb.close()
    return path


def test_a_broken_write_pool_returns_failed_variant_rows(tmp_path, monkeypatch):
    import concurrent.futures as cf

    from app import phpp_graph_eval as ge

    source = _tiny_workbook(tmp_path / "source.xlsx")

    class BrokenFuture:
        def result(self):
            raise cf.process.BrokenProcessPool("worker exited 134")

    class BrokenPool:
        max_workers = None

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def submit(self, *_args, **_kwargs):
            return BrokenFuture()

    def make_pool(**kwargs):
        pool = BrokenPool()
        pool.max_workers = kwargs["max_workers"]
        return pool

    pools = []
    monkeypatch.setattr(cf, "ProcessPoolExecutor",
                        lambda **kwargs: pools.append(make_pool(**kwargs)) or pools[-1])
    monkeypatch.setattr(ge, "_resolve_output_coords",
                        lambda _wb: {"heating": "Verification!I36"})
    monkeypatch.setattr(ge, "verified_baseline", lambda *_args: {
        "status": "verified", "values": {"heating": 80.0},
        "numeric_cells": frozenset(), "probes": {}, "recalc_path": ""})

    rows = ge.evaluate_designs(source, [{"n50": 0.4}, {"n50": 0.3}],
                               out_dir=tmp_path / "out")

    assert len(rows) == 2
    assert all(row["recalc"]["status"] == "failed" for row in rows)
    assert all("worker pool failed" in row["recalc"]["reason"] for row in rows)
    assert pools[0].max_workers == min(2, ge.RECALC_MAX_CONCURRENCY)


def test_extra_coords_are_normalised_to_the_workbooks_own_spelling(tmp_path):
    """``$`` anchors, a lowercase sheet and Excel's quoting for a name with a
    space all name real cells; the reader needs one spelling."""
    book = _tiny_workbook(tmp_path / "tiny.xlsx")

    coords = phpp_graph_eval._validate_extra_coords(
        book, ["verification!$K$36", "'Annual heating'!C19", "Verification!K36"])

    assert coords == ("Verification!K36", "Annual heating!C19")


@pytest.mark.parametrize("bad, says", [
    ("Nope!K36", "does not have"),
    ("Verification!K", "not an A1 cell reference"),
    ("Verification", "not a 'Sheet!A1' coordinate"),
    (17, "not a 'Sheet!A1' coordinate"),
    # The pattern bounds LENGTH; these are A1-SHAPED and still not cells of any
    # sheet. Left to the recalc they would come back absent — the signature this
    # module reserves for a cell the change broke (C2 review, test 7).
    ("Verification!ZZZ1", "past Excel's last column"),
    ("Verification!XFE1", "past Excel's last column"),
    ("Verification!A1048577", "outside Excel's rows"),
    ("Verification!A0", "outside Excel's rows"),
])
def test_a_bad_extra_coordinate_is_refused_before_a_recalc_is_spent(tmp_path, monkeypatch,
                                                                    bad, says):
    """A typo must cost a ValueError naming it, not 60 s of LibreOffice — and it
    must never arrive downstream as "unreadable", which is the signature this
    module reserves for a cell the change actually broke."""
    book = _tiny_workbook(tmp_path / "tiny.xlsx")
    monkeypatch.setattr(phpp_graph_eval.phpp_bridge, "read_recalculated",
                        lambda *a, **k: pytest.fail("no recalc may be spent"))

    with pytest.raises(ValueError) as exc:
        evaluate_design(book, {"n50": 0.4}, extra_coords=[bad])

    assert repr(bad) in str(exc.value) and says in str(exc.value)


def test_a_string_instead_of_a_list_of_coordinates_is_refused(tmp_path):
    """"Verification!K36" iterates into 18 single characters; a silent 18-cell
    read is worse than a refusal."""
    book = _tiny_workbook(tmp_path / "tiny.xlsx")

    with pytest.raises(ValueError, match="must be a list"):
        phpp_graph_eval._validate_extra_coords(book, "Verification!K36")


def test_the_last_cell_of_the_sheet_is_accepted_and_the_next_one_is_not(tmp_path):
    """XFD1048576 is a real cell; XFE1 and A1048577 are not. The bound is Excel's,
    stated once, so "absent after the recalc" keeps meaning only one thing."""
    book = _tiny_workbook(tmp_path / "tiny.xlsx")

    assert phpp_graph_eval._validate_extra_coords(
        book, ["Verification!XFD1048576"]) == ("Verification!XFD1048576",)
    assert phpp_graph_eval._a1_out_of_range("XFD1048576") is None
    assert "16384" in phpp_graph_eval._a1_out_of_range("XFE1")
    assert "1048576" in phpp_graph_eval._a1_out_of_range("A1048577")


def test_the_baseline_side_is_read_from_the_gates_own_recalculation(tmp_path):
    """``before`` comes from the very file the gate read the KPIs from, so a
    "before" and its KPI cannot disagree about which engine produced them."""
    source = _tiny_workbook(tmp_path / "source.xlsx")
    recalced = _tiny_workbook(tmp_path / "recalced.xlsx", heating=81.0)
    from openpyxl import load_workbook
    wb = load_workbook(recalced)
    wb["Verification"]["K36"] = 25          # the recalculation's own value
    wb.save(recalced)
    wb.close()

    values, source_label = phpp_graph_eval._extra_before(
        str(recalced), str(source), ("Verification!K36",))

    assert values == {"Verification!K36": 25}
    assert source_label == "the recalculated baseline"


def test_a_missing_baseline_recalc_falls_back_to_the_cache_and_says_so(tmp_path):
    """The recalc temp dir is reaped after 6 h. Falling back to Excel's cache is
    fine; doing it silently would mix two engines the way ``element_u`` refuses to."""
    source = _tiny_workbook(tmp_path / "source.xlsx")

    values, source_label = phpp_graph_eval._extra_before(
        str(tmp_path / "gone.xlsx"), str(source), ("Verification!K36",))

    assert values == {"Verification!K36": 30}
    assert "Excel cache" in source_label and "no longer on disk" in source_label


def _stub_gate_and_wave(monkeypatch, after: dict):
    """Gate verified, one variant recalculated, ``after`` its raw extra cells."""
    monkeypatch.setattr(phpp_graph_eval, "verified_baseline", lambda p, c: {
        "status": "verified", "checked": 1,
        "values": {"specific_heating_demand_kwh_m2": 80.0},
        "numeric_cells": frozenset(), "probes": {}, "recalc_path": ""})
    monkeypatch.setattr(phpp_graph_eval, "_recalc_wave",
                        lambda paths, coords, cells=(): {
                            0: ({"specific_heating_demand_kwh_m2": 78.0},
                                frozenset(), dict(after), None)})


def test_an_extra_cell_arrives_uncoerced_or_is_named_as_unreadable(tmp_path, monkeypatch):
    """PHPP writes ``"-"`` where a criterion does not apply and ``FALSE`` for a
    method flag. Coercing either would turn "no criterion" into a number. A cell
    the recalculation did not return is named, never substituted — and named in
    the list that says which of the two things happened to it (C2, test 7)."""
    book = _tiny_workbook(tmp_path / "tiny.xlsx")
    _stub_gate_and_wave(monkeypatch, {"Verification!K36": "-",
                                      "Verification!AA18": False,
                                      "Verification!T11": "21-EnerPHit (Component method)"})

    row = evaluate_design(book, {}, out_dir=tmp_path / "out",
                          extra_coords=["Verification!K36", "Verification!AA18",
                                        "Verification!T11", "Verification!I36",
                                        "Annual heating!C19"])

    assert row["extra"]["after"]["Verification!K36"] == "-"
    assert row["extra"]["after"]["Verification!AA18"] is False
    assert row["extra"]["before"] == {"Verification!K36": 30, "Verification!I36": 80.0,
                                      "Verification!T11": "30-BODYE Low Energy Building"}
    # I36 held 80.0 and came back absent: LibreOffice writes no readable #DIV/0!,
    # so absence is the only evidence the change broke it.
    assert row["extra_unreadable"] == ["Verification!I36"]
    # 'Annual heating'!C19 is empty in this workbook and was empty before — there
    # was never anything to lose, and calling that "unreadable" reads as breakage.
    assert row["extra_blank"] == ["Annual heating!C19"]
    # and the KPI contract is untouched by any of it
    assert row["exact_outputs"] == {"specific_heating_demand_kwh_m2": 78.0}


def test_a_blank_cell_and_a_lost_one_are_never_the_same_claim(tmp_path, monkeypatch):
    """The split is on evidence, not on formula presence: a formula that yields ""
    on this file (``Verification!W11``'s "EnerPHit is only possible for retrofits"
    guard) is BLANK, because nothing was ever there to lose. The evidence is the
    BEFORE side alone — the same engine ``after`` came from — never that side ORed
    with Excel's stale cache (C2 review)."""
    book = _tiny_workbook(tmp_path / "tiny.xlsx")
    from openpyxl import load_workbook
    wb = load_workbook(book)
    wb["Verification"]["W11"] = '=IF(T11="","","EnerPHit is only possible for retrofits")'
    wb.save(book)
    wb.close()
    _stub_gate_and_wave(monkeypatch, {})          # the recalc returned nothing at all

    row = evaluate_design(book, {}, out_dir=tmp_path / "out",
                          extra_coords=["Verification!W11", "Verification!K36"])

    assert row["extra_blank"] == ["Verification!W11"]
    assert row["extra_unreadable"] == ["Verification!K36"], "K36 held 30 and is gone"


def test_a_recalc_that_ran_and_returned_no_kpi_still_lists_the_cells_asked_for(
        tmp_path, monkeypatch):
    """``exact == {}`` is a recalculation that RAN and produced no KPI — a fully
    broken model, the run where the caller's cells matter most. B2a's
    ``if exact`` is falsy there, so the lists vanished exactly then."""
    book = _tiny_workbook(tmp_path / "tiny.xlsx")
    monkeypatch.setattr(phpp_graph_eval, "verified_baseline", lambda p, c: {
        "status": "verified", "checked": 1,
        "values": {"specific_heating_demand_kwh_m2": 80.0},
        "numeric_cells": frozenset(), "probes": {}, "recalc_path": ""})
    monkeypatch.setattr(phpp_graph_eval, "_recalc_wave",
                        lambda paths, coords, cells=(): {0: ({}, frozenset(), {}, None)})

    row = evaluate_design(book, {}, out_dir=tmp_path / "out",
                          extra_coords=["Verification!K36", "Annual heating!C19"])

    assert row["extra_unreadable"] == ["Verification!K36"]
    assert row["extra_blank"] == ["Annual heating!C19"]


def test_a_gate_that_never_ran_claims_nothing_about_any_cell(tmp_path, monkeypatch):
    """No recalculation, no evidence: ``recalc["status"]`` is the whole answer,
    and neither list may appear beside it."""
    book = _tiny_workbook(tmp_path / "tiny.xlsx")
    monkeypatch.setattr(phpp_graph_eval, "verified_baseline", lambda p, c: {
        "status": "failed", "reason": "LibreOffice (soffice) not found on PATH"})

    row = evaluate_design(book, {}, out_dir=tmp_path / "out",
                          extra_coords=["Verification!K36", "Annual heating!C19"])

    assert row["recalc"]["status"] == "failed"
    assert "extra_unreadable" not in row and "extra_blank" not in row
    assert row["extra"]["after"] == {}


def test_no_extra_coords_means_no_extra_key(tmp_path, monkeypatch):
    """The hook is opt-in: a caller that asked for nothing gets nothing added."""
    book = _tiny_workbook(tmp_path / "tiny.xlsx")
    _stub_gate_and_wave(monkeypatch, {})

    row = evaluate_design(book, {}, out_dir=tmp_path / "out")

    assert "extra" not in row and "extra_unreadable" not in row


def _selector_workbook(tmp_path):
    """The selector block of the reference file, in memory.

    Laid out exactly as V10.6 has it (measured 2026-08-23): the standard behind
    ``Nachweis_Zertifizierungstyp``, the new-build/retrofit switch behind
    ``Nachweis_Neubau_Modernisierung``, the decoder ``AC9 = VALUE(LEFT(T9,1))``
    between them, the two EnerPHit options as ``IF`` formulas that are blank while
    the file is a new building, and ``Data!C124`` — the cell whose text (``EnerPHit``,
    or ``EnerPHit+i`` on an interior-insulated file) those two concatenate. Plus a
    decoy cell sharing the same option list.
    """
    from openpyxl import Workbook
    from openpyxl.workbook.defined_name import DefinedName

    wb = Workbook()
    ws = wb.active
    ws.title = "Verification"
    ws["T9"] = "1-New building"
    ws["T11"] = "30-BODYE Low Energy Building"
    ws["AC9"] = "=VALUE(LEFT(T9,1))"
    data = wb.create_sheet("Data")
    data["A123"] = "10-Passive House"
    data["A124"] = '=IF(Verification!AC9=1,"","21-"&C124 &" (Component method)")'
    data["A125"] = '=IF(Verification!AC9=1,"","22-"&C124&" (Energy demand method)")'
    data["A126"] = "30-BODYE Low Energy Building"
    data["A127"] = "40-Other"
    data["C124"] = ('="EnerPHit"&IFERROR(IF(AND(Areas!FU39>=0.25,Climate!AA51<5),'
                    '"+i",""),"")')
    wb.defined_names["Nachweis_Zertifizierungstyp"] = DefinedName(
        "Nachweis_Zertifizierungstyp", attr_text="Verification!$T$11")
    wb.defined_names["Nachweis_Neubau_Modernisierung"] = DefinedName(
        "Nachweis_Neubau_Modernisierung", attr_text="Verification!$T$9")
    path = tmp_path / "selector.xlsx"
    wb.save(path)

    cached = Workbook()
    cws = cached.active
    cws.title = "Verification"
    cws["T9"] = "1-New building"
    cws["T11"] = "30-BODYE Low Energy Building"
    cws["AC9"] = 1
    cdata = cached.create_sheet("Data")
    cdata["A123"] = "10-Passive House"
    cdata["A126"] = "30-BODYE Low Energy Building"
    cdata["A127"] = "40-Other"          # A124/A125 blank: this file is a new build
    cdata["C124"] = "EnerPHit"
    return wb, cached, path


def _stub_component_select(monkeypatch, targets):
    """``component_cells``/``list_options`` without a validation extraction."""
    from app import component_select as cs

    monkeypatch.setattr(cs, "component_cells", lambda *a, **k: list(targets))
    monkeypatch.setattr(cs, "list_options", lambda source, coord: {
        "coordinate": coord, "kind": "categorical",
        "current": "30-BODYE Low Energy Building",
        "option_count": 3,
        "source": {"sheet": "Data", "ref": "A123:A127",
                   "named_range": "PHPP_Daten_Zertifizierungstyp",
                   "cited_as": "named range PHPP_Daten_Zertifizierungstyp → Data!A123:A127"},
        "options": [{"value": v, "index": i, "current": False, "placeholder": False}
                    for i, v in enumerate(["10-Passive House",
                                           "30-BODYE Low Energy Building", "40-Other"])],
    })
    return cs


def test_the_certification_selector_writes_only_the_cell_its_defined_name_names(
        tmp_path, monkeypatch):
    """The validation surface is how the option list is FOUND, never a licence to
    write every cell that happens to share it — the lever owns one cell, and it
    resolves it from the workbook's own defined_names (never a hard-coded T11)."""
    wb, cached, path = _selector_workbook(tmp_path)
    _stub_component_select(monkeypatch, ["Verification!T11", "Verification!ZZ99"])

    applied, not_writable = phpp_graph_eval._apply_changes(
        wb, cached, {"certification_standard": "10-Passive House"}, path)

    assert applied == ["certification_standard"] and not_writable == []
    assert wb["Verification"]["T11"].value == "10-Passive House"
    assert wb["Verification"]["ZZ99"].value is None, "a decoy slot was written"


def test_a_standard_this_file_does_not_offer_is_refused_with_its_own_guard(
        tmp_path, monkeypatch):
    """EnerPHit is absent from this file's list because ``Data!A125`` evaluates to
    "" while the project is a new building. A refusal that only said "not one of
    the 3 options" would send the caller hunting a spelling mistake that does not
    exist, so the guard formula is quoted — and the option string is never
    reconstructed from it."""
    wb, cached, path = _selector_workbook(tmp_path)
    _stub_component_select(monkeypatch, ["Verification!T11"])

    applied, not_writable = phpp_graph_eval._apply_changes(
        wb, cached, {"certification_standard": "22-EnerPHit (Energy demand method)"}, path)

    assert applied == []
    action = not_writable[0]["action"]
    assert "is not one of the 3 options" in action
    assert "10-Passive House" in action                   # the legal ones, from the file
    assert "Data!A125" in action and "IF(Verification!AC9=1" in action
    assert "BLANK on this file" in action
    assert wb["Verification"]["T11"].value == "30-BODYE Low Energy Building"


def test_a_selector_whose_defined_name_is_missing_refuses_instead_of_spraying(
        tmp_path, monkeypatch):
    """No defined name, no resolved cell: the lever must not fall back to writing
    whatever the validation surface happens to offer."""
    wb, cached, path = _selector_workbook(tmp_path)
    del wb.defined_names["Nachweis_Zertifizierungstyp"]
    _stub_component_select(monkeypatch, ["Verification!T11"])

    applied, not_writable = phpp_graph_eval._apply_changes(
        wb, cached, {"certification_standard": "10-Passive House"}, path)

    assert applied == []
    assert "no defined name Nachweis_Zertifizierungstyp" in not_writable[0]["action"]
    assert wb["Verification"]["T11"].value == "30-BODYE Low Energy Building"


def test_the_options_shown_name_the_one_cell_the_lever_writes(tmp_path, monkeypatch):
    """The refusal that teaches must not teach the wrong address. ``_lever_options``
    reported every cell validated against the catalogue; the writer writes the one
    the defined name resolves to, and a caller shown two would believe the lever
    edits both. Harmless on the reference file (``PHPP_Daten_Zertifizierungstyp``
    is validated at ``Verification!T11`` alone), wrong on any file with a second
    one — so it is pinned here where a second one exists."""
    _wb, _cached, path = _selector_workbook(tmp_path)
    _stub_component_select(monkeypatch, ["Verification!T11", "Verification!ZZ99"])

    options = phpp_graph_eval._lever_options(path, "certification_standard")

    assert options["write_targets"] == ["Verification!T11"]
    assert options["values"] == ["10-Passive House", "30-BODYE Low Energy Building",
                                 "40-Other"]


def test_options_for_a_lever_whose_name_names_no_validated_cell_say_so(
        tmp_path, monkeypatch):
    """The pin is not a filter that silently empties: when the defined name's cell
    carries no such list, that is the answer, not a shorter list."""
    _wb, _cached, path = _selector_workbook(tmp_path)
    _stub_component_select(monkeypatch, ["Verification!ZZ99"])

    options = phpp_graph_eval._lever_options(path, "certification_standard")

    assert options["write_targets"] == [] and options["values"] == []
    assert "Verification!ZZ99" in options["reason"]
    assert "Nachweis_Zertifizierungstyp" in options["reason"]


# ── one change-set, both cells: the option the file computes on the way ────────
#
# Test 7 turn 3 wanted EnerPHit on a NEW-BUILDING file. B2a refused and named
# ``new_build_or_retrofit`` as the step before it — a step nobody could take: a
# what-if cannot be chained onto another (openpyxl cannot re-open a
# LibreOffice-produced workbook), and the option string only exists after the
# retrofit copy has been recalculated. One change-set that writes both cells is
# the way through, and the option is EVALUATED from the workbook's own formula.


def _stub_selector_lists(monkeypatch):
    """``component_cells``/``list_options`` for BOTH selectors, per option list."""
    from app import component_select as cs

    cells = {"PHPP_Daten_Zertifizierungstyp": ["Verification!T11"],
             "PHPP_Daten_Neubau_Modernisierung": ["Verification!T9"]}
    lists = {
        "Verification!T11": (["10-Passive House", "30-BODYE Low Energy Building",
                              "40-Other"], "30-BODYE Low Energy Building",
                             "Data", "A123:A127", "PHPP_Daten_Zertifizierungstyp"),
        "Verification!T9": (["1-New building", "2-Retrofit", "3-Staged retrofit"],
                            "1-New building", "Data", "H123:H125",
                            "PHPP_Daten_Neubau_Modernisierung"),
    }
    monkeypatch.setattr(cs, "component_cells",
                        lambda source, option_list, **k: list(cells[option_list]))

    def _list_options(_source, coordinate):
        values, current, sheet, ref, name = lists[coordinate]
        return {
            "coordinate": coordinate, "kind": "categorical", "current": current,
            "option_count": len(values),
            "source": {"sheet": sheet, "ref": ref, "named_range": name,
                       "cited_as": f"named range {name} → {sheet}!{ref}"},
            "options": [{"value": v, "index": i, "current": v == current,
                         "placeholder": False} for i, v in enumerate(values)],
        }

    monkeypatch.setattr(cs, "list_options", _list_options)
    return cs


def test_one_change_set_that_makes_it_a_retrofit_may_select_enerphit(
        tmp_path, monkeypatch):
    """``Data!A125`` is ``=IF(Verification!AC9=1,"","22-"&C124&" (Energy demand
    method)")`` and ``AC9 = VALUE(LEFT(T9,1))``. Writing ``T9`` makes the guard
    false, so the option string this file WILL produce is derived from its own
    formula — the literal pieces plus ``Data!C124``'s cached text — and accepted."""
    wb, cached, path = _selector_workbook(tmp_path)
    _stub_selector_lists(monkeypatch)
    writes: dict = {}

    applied, not_writable = phpp_graph_eval._apply_changes(
        wb, cached, {"certification_standard": "22-EnerPHit (Energy demand method)",
                     "new_build_or_retrofit": "2-Retrofit"}, path, writes_out=writes)

    assert not_writable == []
    # the prerequisite is written FIRST, whatever order the caller's dict had
    assert applied == ["new_build_or_retrofit", "certification_standard"]
    assert wb["Verification"]["T9"].value == "2-Retrofit"
    assert wb["Verification"]["T11"].value == "22-EnerPHit (Energy demand method)"
    derived = writes["certification_standard"]["derived_option"]
    assert derived == {"value": "22-EnerPHit (Energy demand method)",
                       "cell": "Data!A125",
                       "formula": '=IF(Verification!AC9=1,"","22-"&C124&'
                                  '" (Energy demand method)")',
                       "unlocked_by": "Verification!T9",
                       "condition": "Verification!AC9=1"}
    # and the provenance says where a string the catalogue does not hold came from
    assert "Data!A125's own formula" in writes["certification_standard"]["detail"]


def test_the_component_method_option_comes_from_its_own_formula_too(
        tmp_path, monkeypatch):
    """``Data!C124`` is itself a formula (``EnerPHit+i`` with ≥25 % interior
    insulation in zones 1-4), so the string is read from the file, never typed."""
    wb, cached, path = _selector_workbook(tmp_path)
    cached["Data"]["C124"] = "EnerPHit+i"
    _stub_selector_lists(monkeypatch)

    applied, not_writable = phpp_graph_eval._apply_changes(
        wb, cached, {"new_build_or_retrofit": "2-Retrofit",
                     "certification_standard": "21-EnerPHit+i (Component method)"}, path)

    assert not_writable == [] and "certification_standard" in applied
    assert wb["Verification"]["T11"].value == "21-EnerPHit+i (Component method)"


def test_enerphit_without_the_retrofit_switch_still_refuses_and_names_the_lever(
        tmp_path, monkeypatch):
    """The derivation is not a licence to write EnerPHit onto a new building: it
    exists only because the SAME change-set moves the cell the guard reads."""
    wb, cached, path = _selector_workbook(tmp_path)
    _stub_selector_lists(monkeypatch)

    applied, not_writable = phpp_graph_eval._apply_changes(
        wb, cached, {"certification_standard": "22-EnerPHit (Energy demand method)"},
        path)

    assert applied == []
    action = not_writable[0]["action"]
    assert "BLANK on this file" in action
    assert "Verification!T9" in action and "'1-New building'" in action
    assert "'new_build_or_retrofit'" in action
    assert "EnerPHit standards only for retrofits" in action
    assert wb["Verification"]["T11"].value == "30-BODYE Low Energy Building"


def test_writing_the_value_the_file_already_holds_unlocks_nothing(
        tmp_path, monkeypatch):
    """The C2 review's blocking finding, pinned.

    The first cut gated the derivation on "this change-set wrote a cell the guard's
    condition reads" — so setting ``new_build_or_retrofit`` to ``"1-New building"``,
    the value the file ALREADY holds, passed it and put an EnerPHit string into
    ``Verification!T11`` of a new-building file. Nothing about the file had moved:
    ``AC9`` stays 1, ``Data!A124/A125`` stay blank, and the written string is in no
    list this workbook holds. Downstream that state is not merely untidy — PHPP's
    own ``W11`` says "EnerPHit is only possible for retrofits" while ``K36`` would
    report 25 as an exact EnerPHit limit: a true number on a false cause.

    So the guard is re-evaluated against the value being written, and a no-op write
    is not a switch.
    """
    wb, cached, path = _selector_workbook(tmp_path)
    _stub_selector_lists(monkeypatch)

    applied, not_writable = phpp_graph_eval._apply_changes(
        wb, cached, {"new_build_or_retrofit": "1-New building",
                     "certification_standard": "22-EnerPHit (Energy demand method)"},
        path)

    assert applied == ["new_build_or_retrofit"]        # the no-op write itself lands
    assert wb["Verification"]["T9"].value == "1-New building"
    assert wb["Verification"]["T11"].value == "30-BODYE Low Energy Building", \
        "an EnerPHit string was written onto a new-building file"
    assert [r["lever"] for r in not_writable] == ["certification_standard"]
    action = not_writable[0]["action"]
    assert "'new_build_or_retrofit'" in action
    # …and the refusal does not tell a caller who DID set the lever to set it: it
    # says why setting it to that value moved nothing.
    assert "the value the file already holds" in action
    assert "set it in the SAME change-set" not in action


def test_the_guard_is_re_evaluated_against_the_value_being_written(tmp_path):
    """``Verification!AC9 = VALUE(LEFT(T9,1))`` is followed, not assumed.

    Three states of one condition: the retrofit string turns the guard off, the
    new-building string leaves it on, and a condition this module cannot read
    answers ``None`` — which derives nothing, exactly as an unparseable guard does.
    """
    wb, cached, _path = _selector_workbook(tmp_path)
    condition = "Verification!AC9=1"

    assert phpp_graph_eval._eval_condition(
        wb, cached, condition, "Data", {"Verification!T9": "2-Retrofit"}) is False
    assert phpp_graph_eval._eval_condition(
        wb, cached, condition, "Data", {"Verification!T9": "1-New building"}) is True
    # a cell the change-set moves whose formula this module cannot evaluate is
    # UNKNOWN, never Excel's stale cache — the cache is not evidence about a cell
    # the change-set is moving
    wb["Verification"]["AC9"] = "=SUMPRODUCT(--(LEFT(T9,1)=\"1\"))"
    assert phpp_graph_eval._eval_condition(
        wb, cached, condition, "Data", {"Verification!T9": "2-Retrofit"}) is None
    # a cell it does NOT move keeps the cached value, so the guard still answers
    assert phpp_graph_eval._eval_condition(
        wb, cached, condition, "Data", {"Verification!ZZ99": "x"}) is True


def test_a_near_miss_is_refused_against_the_derived_list_exactly_as_hard(
        tmp_path, monkeypatch):
    """The derived list is a list like any other: membership is Excel's own
    trimmed, case-folded compare and nothing looser. A near-miss string is legal
    Excel and silently removes the selection, which is the whole reason
    ``check_option`` exists — so the SAME function judges both lists."""
    wb, cached, path = _selector_workbook(tmp_path)
    _stub_selector_lists(monkeypatch)

    applied, not_writable = phpp_graph_eval._apply_changes(
        wb, cached, {"new_build_or_retrofit": "2-Retrofit",
                     "certification_standard": "22-EnerPHit (energy method)"}, path)

    assert applied == ["new_build_or_retrofit"]
    assert not_writable[0]["lever"] == "certification_standard"
    assert wb["Verification"]["T11"].value == "30-BODYE Low Energy Building"
    # …while the same string in the workbook's own spelling, differently cased, is
    # accepted, because that is what Excel's list validation does.
    (tmp_path / "again").mkdir()
    wb2, cached2, path2 = _selector_workbook(tmp_path / "again")
    applied2, _nw = phpp_graph_eval._apply_changes(
        wb2, cached2, {"new_build_or_retrofit": "2-Retrofit",
                       "certification_standard": "22-ENERPHIT (ENERGY DEMAND METHOD)"},
        path2)
    assert "certification_standard" in applied2
    assert wb2["Verification"]["T11"].value == "22-EnerPHit (Energy demand method)"


def test_a_guard_this_module_cannot_read_derives_nothing(tmp_path, monkeypatch):
    """A blank option whose formula is not an ``IF`` over one empty branch, or whose
    pieces are not literals and readable cells, yields no option at all. Guessing
    at half a string would be inventing one."""
    wb, cached, path = _selector_workbook(tmp_path)
    wb["Data"]["A125"] = '=IF(Verification!AC9=1,"",CONCATENATE("22-",C124))'
    _stub_selector_lists(monkeypatch)

    applied, not_writable = phpp_graph_eval._apply_changes(
        wb, cached, {"new_build_or_retrofit": "2-Retrofit",
                     "certification_standard": "22-EnerPHit"}, path)

    assert applied == ["new_build_or_retrofit"]
    assert not_writable[0]["lever"] == "certification_standard"


def test_the_certification_lever_is_enumerable_and_says_what_it_changes():
    """It must be reachable the way every other categorical lever is — the agent
    finds its options through the same option_list machinery."""
    spec = phpp_graph_eval._LEVER_SPECS["certification_standard"]

    assert spec["kind"] == "component"
    assert spec["option_list"] == "PHPP_Daten_Zertifizierungstyp"
    assert spec["named_ranges"] == ["Nachweis_Zertifizierungstyp"]
    assert spec["description"] == ("the certification standard the file is checked "
                                  "against (PHPP picks the Verification limits from it)")
    # the prerequisite the workbook itself states must be a lever, or the refusal
    # above names a step the platform cannot take
    assert phpp_graph_eval._LEVER_SPECS["new_build_or_retrofit"]["kind"] == "component"


@pytest.mark.slow
def test_the_certification_standard_lever_refuses_what_this_file_does_not_offer(tmp_path):
    """The reference file is a NEW BUILDING, and PHPP computes its two EnerPHit
    options as blanks while that is true (``Data!A124/A125`` are
    ``=IF(Verification!AC9=1,"",…)``), so the selector genuinely does not offer
    them. The lever refuses — and the refusal carries this workbook's three real
    options AND the guard formula that explains the absence, because "not one of
    the 3 options" alone would send the caller hunting a spelling mistake that
    does not exist. No recalculation is spent on any of it.
    """
    _require_workbook()
    import shutil as _sh

    dst = tmp_path / "refuse.xlsx"
    _sh.copyfile(WORKBOOK, dst)
    wb = openpyxl.load_workbook(dst, data_only=False, keep_vba=False)
    cached = openpyxl.load_workbook(WORKBOOK, data_only=True, keep_vba=False)
    try:
        applied, not_writable = phpp_graph_eval._apply_changes(
            wb, cached, {"certification_standard": "22-EnerPHit (Energy demand method)"},
            WORKBOOK)
    finally:
        wb.close()
        cached.close()

    assert applied == []
    action = not_writable[0]["action"]
    assert "'10-Passive House'" in action and "'30-BODYE Low Energy Building'" in action
    assert "Data!A124" in action and "Data!A125" in action
    assert 'IF(Verification!AC9=1' in action
    assert "BLANK on this file" in action
    # and the option enumeration a caller would be shown says the same thing
    options = phpp_graph_eval._lever_options(WORKBOOK, "certification_standard")
    assert options["values"] == ["10-Passive House", "30-BODYE Low Energy Building",
                                 "40-Other"]
    assert options["write_targets"] == ["Verification!T11"]


@pytest.mark.slow
def test_switching_the_certification_selector_switches_the_limits_and_moves_no_kpi(tmp_path):
    """What the selector is worth, measured on the real workbook — test 7 turn 3.

    ``Verification`` column K holds whichever standard's limits the file selects:
    30/1 under BODYE Low Energy Building. Selected as EnerPHit by the energy-demand
    method it becomes BODYE's own cool-temperate 25; by the COMPONENT method ``K36``
    reads ``"-"``, because that method applies no heating-demand criterion at all,
    and the ``AA18`` flag goes TRUE. The heating demand itself does not move: the
    selector changes what the file is CHECKED against, never what it demands.

    Written here with openpyxl rather than through the lever: this is the
    workbook-level pin, and it is what proves the option strings the derivation
    computes are the strings PHPP itself produces (``Data!A125`` is read back from
    the recalculated retrofit copy below). The same two switches through the
    LEVER, in one change-set, are pinned by
    ``test_one_change_set_relabels_the_file_a_retrofit_and_selects_enerphit`` —
    which is the route a caller actually has, because openpyxl cannot RE-OPEN a
    LibreOffice-produced workbook (its chart XML fails
    ``openpyxl.reader.drawings``) and no what-if in this platform can therefore be
    chained onto another.
    """
    _require_workbook()
    if not phpp_bridge.soffice_available():
        pytest.skip("LibreOffice (soffice) not available")
    import shutil as _sh

    cells = ["Verification!T9", "Verification!T11", "Verification!K36",
             "Verification!K43", "Verification!AA18", "Verification!Z43",
             "Verification!I36", "Data!A125"]
    read = {}
    for tag, standard in (("m22", "22-EnerPHit (Energy demand method)"),
                          ("m21", "21-EnerPHit (Component method)")):
        dst = tmp_path / f"{tag}.xlsx"
        _sh.copyfile(WORKBOOK, dst)
        wb = openpyxl.load_workbook(dst, data_only=False, keep_vba=False)
        wb["Verification"]["T9"] = "2-Retrofit"      # W11: EnerPHit needs a retrofit
        wb["Verification"]["T11"] = standard
        wb.save(dst)
        wb.close()
        _o, _n, read[tag], _p = phpp_bridge.read_recalculated(
            dst, {}, phpp_graph_eval.BREAK_SCAN_SHEETS, cells)

    m22, m21 = read["m22"], read["m21"]
    # the strings PHPP writes back into its own option list once the file is a retrofit
    assert m22["Data!A125"] == "22-EnerPHit (Energy demand method)"
    assert m22["Verification!T11"] == "22-EnerPHit (Energy demand method)"
    assert m22["Verification!K36"] == 25          # BODYE cool-temperate EnerPHit limit
    assert m22["Verification!K43"] == 1
    assert m22["Verification!AA18"] is False      # "component method?" — no
    assert m21["Verification!AA18"] is True
    assert m21["Verification!K36"] == "-"         # no heating-demand criterion
    # …and the building is unchanged under either (baseline 80.9877 kWh/(m²a))
    assert m22["Verification!I36"] == pytest.approx(_cached_heating(), rel=1e-6)
    assert m21["Verification!I36"] == pytest.approx(_cached_heating(), rel=1e-6)


@pytest.mark.slow
def test_extra_coords_ride_a_real_design_change_without_a_second_recalc(tmp_path):
    """A plain insulation change, with two Verification cells asked for by
    coordinate: both come back as numbers out of the SAME pass as the KPIs."""
    _require_workbook()
    if not phpp_bridge.soffice_available():
        pytest.skip("LibreOffice (soffice) not available")

    row = evaluate_design(WORKBOOK, {"roof_insulation_thickness_mm": 400},
                          out_dir=tmp_path / "ins",
                          extra_coords=["Verification!I72", "Verification!Z72"])

    assert row["recalc"]["status"] == "exact"
    assert row["applied"] == ["roof_insulation_thickness_mm"]
    assert row.get("extra_unreadable") in (None, [])
    for side in ("before", "after"):
        for coord in ("Verification!I72", "Verification!Z72"):
            value = row["extra"][side][coord]
            assert isinstance(value, (int, float)) and not isinstance(value, bool), \
                f"{coord} {side} came back {value!r}"
    # the window U-value row of the Verification sheet is untouched by roof insulation
    assert row["extra"]["before"]["Verification!I72"] == \
        pytest.approx(row["extra"]["after"]["Verification!I72"], rel=1e-9)
    assert row["extra"]["before_source"] == "the recalculated baseline"


@pytest.mark.slow
def test_the_certification_selector_lever_measures_through_its_own_code_path(tmp_path):
    """The lever, end to end, on the real file — not openpyxl standing in for it.

    B2a's evidence for the selector wrote ``T9``/``T11`` with openpyxl and read the
    cells back, which proves what PHPP does and says nothing about ``_apply_changes``.
    This is the same claim through the code a caller reaches: one ``evaluate_design``
    with ``certification_standard`` and five coordinates. Passive House is the one
    standard the reference file offers without a relabel, so it needs no derivation.

    Measured 2026-08-23: ``K36`` 30 → 15, ``K43`` 1 → 0.6, ``K55`` 75 → 60, ``E2``
    "BODYE Low Energy Building-Verification" → "Passive House-Verification", and
    ``I36`` — the heating demand itself — does not move. ``deltas`` is empty: the
    selector changes what the file is CHECKED against, never what it demands, and an
    answer built on it has to say so.
    """
    _require_workbook()
    if not phpp_bridge.soffice_available():
        pytest.skip("LibreOffice (soffice) not available")

    row = evaluate_design(WORKBOOK, {"certification_standard": "10-Passive House"},
                          out_dir=tmp_path / "ph",
                          extra_coords=["Verification!K36", "Verification!K43",
                                        "Verification!K55", "Verification!I36",
                                        "Verification!E2"])

    assert row["applied"] == ["certification_standard"]
    assert row["not_writable"] == []
    assert row["recalc"]["status"] == "exact"
    before, after = row["extra"]["before"], row["extra"]["after"]
    assert row.get("extra_unreadable") in (None, [])
    assert row.get("extra_blank") in (None, [])
    assert before["Verification!K36"] == 30 and after["Verification!K36"] == 15
    assert before["Verification!K43"] == pytest.approx(1)
    assert after["Verification!K43"] == pytest.approx(0.6)
    assert before["Verification!K55"] == 75 and after["Verification!K55"] == 60
    assert before["Verification!E2"] == "BODYE Low Energy Building-Verification"
    assert after["Verification!E2"] == "Passive House-Verification"
    # the building is untouched: same heating demand, and no KPI moved at all
    assert after["Verification!I36"] == pytest.approx(before["Verification!I36"],
                                                      rel=1e-9)
    assert after["Verification!I36"] == pytest.approx(_cached_heating(), rel=1e-6)
    assert row["deltas"] == {}
    assert "no KPI changed" in row["recalc"]["effect"]


@pytest.mark.slow
def test_one_change_set_relabels_the_file_a_retrofit_and_selects_enerphit(tmp_path):
    """Test 7 turn 3, answerable at last — both cells in ONE change-set.

    On this new-building file ``Data!A124/A125`` are blank, so the EnerPHit strings
    are in no catalogue to match against, and a second what-if cannot be chained
    onto a recalculated retrofit copy. Writing ``T9`` first makes the guard false,
    and the option string is EVALUATED from ``Data!A125``'s own formula — the
    literals plus ``Data!C124``'s "EnerPHit" — never typed here.

    Measured 2026-08-23 through ``evaluate_designs`` (one gate, one wave of two):
    the energy-demand method puts BODYE's cool-temperate 25 in ``K36`` with ``AA18``
    FALSE; the component method reads ``"-"`` there — it applies no heating-demand
    criterion — with ``AA18`` TRUE. ``K43`` is 1 under both. ``T11`` reads back
    exactly the string the derivation produced, which is the proof it was the
    workbook's own.
    """
    _require_workbook()
    if not phpp_bridge.soffice_available():
        pytest.skip("LibreOffice (soffice) not available")

    m22, m21 = phpp_graph_eval.evaluate_designs(
        WORKBOOK,
        [{"certification_standard": "22-EnerPHit (Energy demand method)",
          "new_build_or_retrofit": "2-Retrofit"},
         {"certification_standard": "21-EnerPHit (Component method)",
          "new_build_or_retrofit": "2-Retrofit"}],
        out_dir=tmp_path / "ep",
        extra_coords=["Verification!T11", "Verification!K36",
                      "Verification!AA18", "Verification!K43"])

    for row in (m22, m21):
        assert row["not_writable"] == []
        # the prerequisite is written first whatever order the caller's dict had
        assert row["applied"] == ["new_build_or_retrofit", "certification_standard"]
        assert row["recalc"]["status"] == "exact"
        assert row["deltas"] == {}, "the selector moves no KPI"
        derived = row["writes"]["certification_standard"]["derived_option"]
        assert derived["unlocked_by"] == "Verification!T9"
        assert derived["cell"] in ("Data!A124", "Data!A125")

    assert m22["extra"]["after"]["Verification!T11"] == \
        "22-EnerPHit (Energy demand method)"
    assert m22["extra"]["after"]["Verification!K36"] == 25   # BODYE zone 3, method 22
    assert m22["extra"]["after"]["Verification!AA18"] is False
    assert m22["extra"]["after"]["Verification!K43"] == pytest.approx(1)

    assert m21["extra"]["after"]["Verification!T11"] == \
        "21-EnerPHit (Component method)"
    assert m21["extra"]["after"]["Verification!AA18"] is True
    assert m21["extra"]["after"]["Verification!K36"] == "-"
    assert m21["extra"]["after"]["Verification!K43"] == pytest.approx(1)
    # and the file said 30 / BODYE Low Energy Building before either of them
    assert m22["extra"]["before"]["Verification!K36"] == 30
    assert m22["extra"]["before"]["Verification!T11"] == "30-BODYE Low Energy Building"


def test_writable_levers_files_an_assembly_under_every_role_that_writes_it():
    """A3's reviewer, 2026-08-22: the catalogue filed each assembly under the FIRST
    matching role while ``_find_assemblies`` — the WRITER's rule — takes every
    match. A "Kellerdecke" (basement ceiling) matches the roof keyword ``decke``
    and the floor keyword ``kellerdecke``, so the catalogue said the floor had no
    lever while ``evaluate_design`` was busy writing it. A catalogue that
    contradicts the writer is worse than no catalogue.
    """
    from types import SimpleNamespace

    nodes = {
        "U-values!L8": {"value": "Kellerdecke", "formula": None},
        "U-values!S9": {"value": 175.0, "formula": None},
    }
    session = SimpleNamespace(
        graph=SimpleNamespace(nodes=nodes),
        knowledge={"named_ranges": {
            "U_Werte_Bauteil_1_Bezeichnung": {"cells": ["U-values!L8"]},
            "U_Werte_Bauteil_1_Summe_Breite_Dicke": {"cells": ["U-values!S9"]},
        }, "labels": {}},
        path="", sha256="")

    rows = phpp_graph_eval.writable_levers(session, limit=0)
    by_lever = {r["lever"] for r in rows}

    assert {"floor_u", "roof_u"} <= by_lever, "the writer writes it for both roles"
    assert {"floor_insulation_thickness_mm", "roof_insulation_thickness_mm"} <= by_lever
    assert all(r["assembly"] == "Kellerdecke" for r in rows if r.get("assembly"))


def test_breaking_slot_memory_is_per_value(tmp_path):
    """2026-08-23: the same package measured 25.51 in a fresh process and 26.03
    after a rescue had taught the cache that G614 broke with ANOTHER frame. A
    slot is skipped up front only for the value it is proven to break with."""
    from app import phpp_graph_eval as ge
    wb = tmp_path / "w.xlsx"
    wb.write_bytes(b"x")
    ge._BREAKING_SLOTS.clear()
    ge._remember_breaking(wb, "PHPP_Komponenten_Liste_Fensterrahmen",
                          {"Variants!G614": {"current": "02ud-F", "broken_kpis": ["heating"]}},
                          value="52ud-PH-RAHMEN")
    assert list(ge.breaking_slots(wb, "PHPP_Komponenten_Liste_Fensterrahmen", "52ud-PH-RAHMEN")) == ["Variants!G614"]
    assert ge.breaking_slots(wb, "PHPP_Komponenten_Liste_Fensterrahmen", "09ud-Enersign") == {}
    listing = ge.breaking_slots(wb, "PHPP_Komponenten_Liste_Fensterrahmen")
    assert listing["Variants!G614"]["values"] == ["52ud-PH-RAHMEN"]
    # a second value that breaks the same slot is added, not overwritten
    ge._remember_breaking(wb, "PHPP_Komponenten_Liste_Fensterrahmen",
                          {"Variants!G614": {"current": "02ud-F", "broken_kpis": ["heating"]}},
                          value="53ud-Other")
    assert sorted(ge.breaking_slots(wb, "PHPP_Komponenten_Liste_Fensterrahmen")["Variants!G614"]["values"]) == ["52ud-PH-RAHMEN", "53ud-Other"]
    ge._BREAKING_SLOTS.clear()


# ── U5: the slot memory's key, its reach, and what a broken variant may claim ──


def _child_breaking_report(source: str, snapshot: dict, option_list: str, value: str):
    """Run in a POOL WORKER: install ``snapshot``, then report what it knows.

    Module level and argument-only on purpose — a ``spawn`` child pickles this by
    module + qualname and rebuilds every argument, which is exactly the boundary
    the snapshot has to cross.
    """
    from app import phpp_graph_eval as g

    g.seed_breaking(source, snapshot)
    return sorted(g.breaking_slots(source, option_list, value))


_FRAME_LIST = "PHPP_Komponenten_Liste_Fensterrahmen"


def test_the_slot_memory_is_keyed_the_way_excel_matches_a_component_name(tmp_path):
    """The memory was WRITTEN with the catalogue's spelling and READ with the
    caller's, under ``str(value)`` equality. Measured before the fix: a lookup for
    ``'05ud-energsign'`` — how this very workbook spells it in ``Variants!I604``,
    against ``'05ud-Energsign'`` in ``Components!ACG17`` — returned ``[]`` against
    a slot already proven to destroy the model, so the write went into it.
    """
    from app import component_select
    from app import phpp_graph_eval as ge

    wb = tmp_path / "w.xlsx"
    wb.write_bytes(b"x")
    ge._BREAKING_SLOTS.clear()
    try:
        ge._remember_breaking(wb, _FRAME_LIST,
                              {"Variants!G614": {"current": "02ud-F",
                                                 "broken_kpis": ["heating"]}},
                              value="05ud-Energsign")

        for spelling in ("05ud-Energsign", "05ud-energsign", " 05ud-Energsign ",
                         "05UD-ENERGSIGN"):
            assert list(ge.breaking_slots(wb, _FRAME_LIST, spelling)) == ["Variants!G614"], \
                f"{spelling!r} is the same component and must hit the same verdict"
        # …and no looser than that: a different component is still measured, not skipped.
        assert ge.breaking_slots(wb, _FRAME_LIST, "09ud-Enersign") == {}

        # The identity is component_select._norm itself — the key check_option
        # resolves a caller's spelling to. Not "like" it: the same function, or a
        # value legal at one and split at the other reintroduces the bug.
        for probe in ("05ud-Energsign", " x ", "Ü-WERT", 0.15, None):
            assert ge._value_key(probe) == component_select._norm(probe)

        # What a listing shows stays a name the catalogue offers: `values` is
        # surfaced as `list_component_options`' `breaks_with`.
        ge._remember_breaking(wb, _FRAME_LIST, {"Variants!G614": {"current": "02ud-F"}},
                              value="05UD-ENERGSIGN")
        assert ge.breaking_slots(wb, _FRAME_LIST)["Variants!G614"]["values"] == \
            ["05ud-Energsign"], "a case variant is the same entry, not a second one"
    finally:
        ge._BREAKING_SLOTS.clear()


def test_a_snapshot_of_the_slot_memory_survives_a_process_boundary(tmp_path):
    """``_write_component`` skips a proven slot by reading a module global, and the
    variant writer runs in a ``ProcessPoolExecutor`` worker — a different process,
    whose globals are empty under ``spawn`` and inherited-at-pool-start under
    ``fork``. Measured before the fix on this machine (``spawn``): a parent holding
    one verdict handed its child a memory of size 0, so every parallel write went
    back into the culprit slot the rescue had just proven."""
    import concurrent.futures as cf

    from app import phpp_graph_eval as ge

    wb = tmp_path / "w.xlsx"
    wb.write_bytes(b"x")
    ge._BREAKING_SLOTS.clear()
    try:
        ge._remember_breaking(wb, _FRAME_LIST,
                              {"Variants!G614": {"current": "02ud-F",
                                                 "broken_kpis": ["heating"]}},
                              value="52ud-PH-RAHMEN")
        snap = ge.breaking_snapshot(wb)
        assert snap["lists"][_FRAME_LIST]["Variants!G614"]["values"] == ["52ud-PH-RAHMEN"]

        with cf.ProcessPoolExecutor(max_workers=1) as pool:
            blind = pool.submit(_child_breaking_report, str(wb), {}, _FRAME_LIST,
                                "52ud-PH-RAHMEN").result()
            seeded = pool.submit(_child_breaking_report, str(wb), snap, _FRAME_LIST,
                                 "52ud-PH-RAHMEN").result()
        assert blind == [], "a worker handed nothing must know nothing, on any platform"
        assert seeded == ["Variants!G614"]

        # The signature is the invalidation, and it survives the crossing: a
        # snapshot of a workbook that has since changed is void, not resurrected
        # under the new signature.
        wb.write_bytes(b"xyz")
        ge.seed_breaking(wb, snap)
        assert ge.breaking_slots(wb, _FRAME_LIST, "52ud-PH-RAHMEN") == {}
    finally:
        ge._BREAKING_SLOTS.clear()


def test_a_worker_told_nothing_keeps_the_memory_it_already_had(tmp_path, monkeypatch):
    """``None`` and ``{}`` are different instructions. The in-process callers
    (``evaluate_designs``' single-variant path, the rescue's second wave) pass
    ``None`` and must not have the real memory cleared under them; a pool worker is
    handed a dict and its memory becomes exactly that."""
    from app import phpp_graph_eval as ge

    src = _tiny_workbook(tmp_path / "src.xlsx")
    ge._BREAKING_SLOTS.clear()
    try:
        ge._remember_breaking(src, _FRAME_LIST, {"Variants!G614": {"current": "02ud-F"}},
                              value="52ud-PH-RAHMEN")
        seeded: list = []
        monkeypatch.setattr(ge, "seed_breaking", lambda s, snap: seeded.append(snap))

        ge._write_variant_worker(str(src), {}, str(tmp_path / "a.xlsx"))
        assert seeded == [], "None means: this process's memory is the real one"

        ge._write_variant_worker(str(src), {}, str(tmp_path / "b.xlsx"),
                                 None, None, {"signature": [1, 2], "lists": {}})
        assert seeded == [{"signature": [1, 2], "lists": {}}]
    finally:
        ge._BREAKING_SLOTS.clear()


def _stub_broken_sweep(monkeypatch, *, targets=("Variants!G605", "Variants!G614")):
    """Every variant writes one multi-slot component lever and comes back broken.

    Threads stand in for the process pool so the parent's monkeypatches are the
    ones that run; ``_write_variant_worker`` is replaced wholesale, so no workbook
    validation is needed to produce a component ``writes`` entry.
    """
    import concurrent.futures as cf

    from app import phpp_graph_eval as ge

    seen: dict = {"known_breaking": []}

    def fake_worker(source_path_str, changes, dst_str, skip_targets=None,
                    only_targets=None, known_breaking=None):
        import shutil
        shutil.copyfile(source_path_str, dst_str)
        seen["known_breaking"].append(known_breaking)
        return (["window_frame_component"], [],
                {_HEATING_KPI: "Verification!I36"},
                {"window_frame_component": {
                    "option_list": _FRAME_LIST, "targets": list(targets),
                    "written": list(targets), "skipped": [],
                    "value": changes["window_frame_component"]}})

    monkeypatch.setattr(ge, "_write_variant_worker", fake_worker)
    monkeypatch.setattr(cf, "ProcessPoolExecutor", cf.ThreadPoolExecutor)
    monkeypatch.setattr(ge, "verified_baseline", lambda p, c: {
        "status": "verified", "checked": 1,
        "values": {_HEATING_KPI: 80.0, "per_kwh_m2": 119.4},
        "numeric_cells": frozenset(), "probes": {}, "recalc_path": ""})
    # The heating KPI comes back absent — the signature of a broken model.
    monkeypatch.setattr(ge, "_recalc_wave", lambda paths, coords, cells=(): {
        i: ({"per_kwh_m2": 20.0}, frozenset(), {}, None) for i in range(len(paths))})
    return seen


def test_a_broken_variant_nobody_diagnosed_does_not_claim_nothing_improves(
        tmp_path, monkeypatch):
    """``diagnosed`` was minted once per LEVER per call, so a rescue ran at most
    once across every variant — and each later variant fell through to a
    hard-coded "nothing here is an improvement", the identical sentence whether a
    diagnosis had failed or had never been attempted.

    Measured before the fix, two variants of the same lever with DIFFERENT
    components: rescue attempts ``[(0, 'window_frame_component',
    '52ud-PH-RAHMEN')]``, and both reasons byte-identical.

    Two things are pinned here: the second component gets its own diagnosis (a
    culprit slot is proven per VALUE, so "already asked" is per value too), and a
    genuine repeat is labelled as undiagnosed IN THE PAYLOAD rather than given a
    verdict the engine never produced."""
    from app import phpp_graph_eval as ge

    src = _tiny_workbook(tmp_path / "src.xlsx")
    _stub_broken_sweep(monkeypatch)
    calls: list = []

    def fake_rescue(source_path, changes, lever, info, coords, baseline, baseline_scan,
                    out_dir, idx, cells=()):
        calls.append((idx, lever, info.get("value")))
        return {"recalc": {"status": "broken_by_change"},
                "slot_diagnosis": {"lever": lever, "targets": info["targets"],
                                   "per_slot": {}, "breaking": sorted(info["targets"])}}

    monkeypatch.setattr(ge, "_rescue_broken_variant", fake_rescue)
    ge._BREAKING_SLOTS.clear()
    try:
        rows = ge.evaluate_designs(
            src,
            [{"window_frame_component": "52ud-PH-RAHMEN"},
             {"window_frame_component": "09ud-Enersign"},
             {"window_frame_component": "52ud-ph-rahmen"}],   # the SAME component
            out_dir=tmp_path / "out")
    finally:
        ge._BREAKING_SLOTS.clear()

    assert calls == [(0, "window_frame_component", "52ud-PH-RAHMEN"),
                     (1, "window_frame_component", "09ud-Enersign")], \
        "a second COMPONENT is a second question; a case variant of the first is not"

    diagnosed = [r["recalc"]["diagnosed"] for r in rows]
    states = [r["recalc"]["diagnosis_state"] for r in rows]
    assert diagnosed == [True, True, False]
    assert states == ["every_slot_breaks", "every_slot_breaks", "already_diagnosed"]

    # …and the distinction is in the payload's own words, not only in a flag.
    measured, unmeasured = rows[0]["recalc"]["reason"], rows[2]["recalc"]["reason"]
    assert measured != unmeasured
    assert "written alone and every one breaks it too" in measured
    assert "UNMEASURED" in unmeasured and "was NOT diagnosed" in unmeasured
    assert "not that nothing here is an improvement" in unmeasured
    for row in rows:
        assert row["recalc"]["status"] == "broken_by_change"
        assert row["deltas"] == {} and row["exact_outputs"] == {}


def test_the_diagnosis_budget_is_named_when_it_is_what_stopped_the_measurement(
        tmp_path, monkeypatch):
    """The per-call ceiling exists so N variants cannot cost N × ~30 s of
    LibreOffice. When it is what stopped a diagnosis, the payload says THAT — a
    budget is a fact about this call, never a fact about the design."""
    from app import phpp_graph_eval as ge

    src = _tiny_workbook(tmp_path / "src.xlsx")
    _stub_broken_sweep(monkeypatch)
    monkeypatch.setattr(ge, "RESCUE_MAX_PER_CALL", 1)
    monkeypatch.setattr(ge, "_rescue_broken_variant",
                        lambda *a, **k: {"recalc": {"status": "broken_by_change"},
                                         "slot_diagnosis": {"lever": a[2],
                                                            "targets": ["x", "y"],
                                                            "per_slot": {},
                                                            "breaking": ["x", "y"]}})
    ge._BREAKING_SLOTS.clear()
    try:
        rows = ge.evaluate_designs(src, [{"window_frame_component": "52ud-PH-RAHMEN"},
                                         {"window_frame_component": "09ud-Enersign"}],
                                   out_dir=tmp_path / "out")
    finally:
        ge._BREAKING_SLOTS.clear()

    assert [r["recalc"]["diagnosis_state"] for r in rows] == \
        ["every_slot_breaks", "budget_spent"]
    assert "PLATFORM_RESCUE_MAX_PER_CALL" in rows[1]["recalc"]["reason"]


def test_an_undiagnosed_variant_still_reports_what_the_memory_already_proved(
        tmp_path, monkeypatch):
    """Not diagnosed is not the same as nothing known. If the slot memory already
    holds a culprit for this component, that is a measured fact and it travels with
    the refusal — together with what it now means, because a re-run skips a proven
    slot before writing (on the worker too, since the snapshot crosses)."""
    from app import phpp_graph_eval as ge

    src = _tiny_workbook(tmp_path / "src.xlsx")
    _stub_broken_sweep(monkeypatch)
    monkeypatch.setattr(ge, "RESCUE_MAX_PER_CALL", 0)     # nothing may be diagnosed
    ge._BREAKING_SLOTS.clear()
    try:
        ge._remember_breaking(src, _FRAME_LIST,
                              {"Variants!G614": {"current": "02ud-F",
                                                 "broken_kpis": [_HEATING_KPI]}},
                              value="52ud-PH-RAHMEN")
        # Two variants, because ONE takes the serial in-process write path and
        # the stub that produces a component `writes` entry replaces the worker.
        rows = ge.evaluate_designs(src, [{"window_frame_component": "52ud-PH-RAHMEN"},
                                         {"window_frame_component": "52ud-PH-RAHMEN"}],
                                   out_dir=tmp_path / "out")
    finally:
        ge._BREAKING_SLOTS.clear()

    rc = rows[0]["recalc"]
    assert rc["diagnosed"] is False and rc["diagnosis_state"] == "budget_spent"
    assert rc["known_breaking_slots"] == {"window_frame_component": ["Variants!G614"]}
    assert "Variants!G614" in rc["reason"] and "leaves those slot(s) unchanged" in rc["reason"]


def test_every_state_a_broken_variant_can_be_in_says_a_different_thing():
    """Four states, four claims, and none of them the design verdict the code
    cannot support. ``every_slot_breaks`` is the only one entitled to say the
    workbook has no readable measurement of the change; the undiagnosed one must
    say the opposite of a verdict."""
    from app import phpp_graph_eval as ge

    broken = [_HEATING_KPI]
    diag = {"lever": "window_frame_component",
            "targets": ["Variants!G605", "Variants!G614"], "per_slot": {}}

    all_break = ge._broken_recalc(broken, frozenset(), frozenset(), rescue={
        "recalc": {"status": "broken_by_change"},
        "slot_diagnosis": dict(diag, breaking=["Variants!G605", "Variants!G614"])})
    still = ge._broken_recalc(broken, frozenset(), frozenset(), rescue={
        "recalc": {"status": "broken_by_change"},
        "slot_diagnosis": dict(diag, breaking=["Variants!G614"])})
    none_alone = ge._broken_recalc(broken, frozenset(), frozenset(), rescue={
        "recalc": {"status": "broken_by_change"},
        "slot_diagnosis": dict(diag, breaking=[])})
    never = ge._broken_recalc(broken, frozenset(), frozenset(),
                              not_diagnosed="no_multi_slot_lever")
    every = (all_break, still, none_alone, never)

    assert [r["diagnosis_state"] for r in every] == \
        ["every_slot_breaks", "rescue_still_broken", "no_slot_reproduces_it",
         "no_multi_slot_lever"]
    assert [r["diagnosed"] for r in every] == [True, True, True, False]
    assert len({r["reason"] for r in every}) == 4

    for r in (all_break, still, none_alone):
        assert "no readable measurement" in r["reason"].lower()
        assert r["slot_diagnosis"]["lever"] == "window_frame_component"
    assert "no readable measurement" not in never["reason"].lower(), \
        "nobody measured it; that is not a finding about the change"
    assert "slot_diagnosis" not in never
    assert "no lever in this change-set landed on more than one slot" in never["reason"]

    # An unknown slug degrades to the honest generic rather than raising.
    odd = ge._broken_recalc(broken, frozenset(), frozenset(), not_diagnosed="wat")
    assert odd["diagnosis_state"] == "not_diagnosed" and odd["diagnosed"] is False

    # And a rescue that came back with no per-slot result says THAT, rather than
    # borrowing "no single slot reproduces it" — a finding nobody produced.
    empty = ge._broken_recalc(broken, frozenset(), frozenset(),
                              rescue={"recalc": {"status": "broken_by_change"}})
    assert empty["diagnosis_state"] == "diagnosis_incomplete"
    assert "nothing about which slot causes it was established" in empty["reason"]


def test_every_worker_in_a_parallel_sweep_is_handed_the_slot_memory(tmp_path, monkeypatch):
    """The snapshot is read ONCE, before the pool: a per-submit read would make
    which variants skip the culprit depend on how the rescues below were
    scheduled, and two runs of one sweep would not agree."""
    from app import phpp_graph_eval as ge

    src = _tiny_workbook(tmp_path / "src.xlsx")
    seen = _stub_broken_sweep(monkeypatch)
    monkeypatch.setattr(ge, "_rescue_broken_variant", lambda *a, **k: None)
    ge._BREAKING_SLOTS.clear()
    try:
        ge._remember_breaking(src, _FRAME_LIST, {"Variants!G614": {"current": "02ud-F"}},
                              value="52ud-PH-RAHMEN")
        ge.evaluate_designs(src, [{"window_frame_component": "52ud-PH-RAHMEN"},
                                  {"window_frame_component": "09ud-Enersign"}],
                            out_dir=tmp_path / "out")
    finally:
        ge._BREAKING_SLOTS.clear()

    assert len(seen["known_breaking"]) == 2
    for snap in seen["known_breaking"]:
        assert snap["lists"][_FRAME_LIST]["Variants!G614"]["values"] == ["52ud-PH-RAHMEN"]
    assert seen["known_breaking"][0] == seen["known_breaking"][1]
