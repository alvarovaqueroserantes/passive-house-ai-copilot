"""The design search: its arithmetic, and the refusals that keep it honest.

WHY THESE RUN WITHOUT LIBREOFFICE, AND WHY THAT IS NOT A SHORTCUT.

`search()` takes its evaluator as an argument. In production that is
`phpp_graph_eval.evaluate_designs`; here it is a deterministic stub. That single
choice is what puts the search's arithmetic — which lever it picks, when it stops,
what it refuses — in the FAST suite, where it is run on every change, instead of
only in the 80-minute gate behind a real recalculation.

The stub is a linear building on purpose. A real workbook is not linear, and the
search knows it is not: every candidate is verified exactly before it is reported,
and `model_error_pct` on each attempt says how wrong the first-order model was.
`test_the_model_error_is_reported_per_attempt` pins that, using a stub that is
DELIBERATELY non-additive — because a test where the model is always right would
prove nothing about the case the design exists to handle.
"""
from __future__ import annotations

import pytest

from app import design_search as ds


BASELINE = {"specific_heating_demand": 80.0, "peak_heating_load": 30.0}


#: What this stub workbook currently holds, so a probe is `current + delta` and
#: never a bare absolute. The numbers are a plausible real building: a 175 mm
#: wall, a 200 mm roof, an n50 of 1.0.
CURRENT = {
    "wall_insulation_thickness_mm": 175.0,
    "roof_insulation_thickness_mm": 200.0,
    "floor_insulation_thickness_mm": 120.0,
    "n50": 1.0,
    "overhang_depth_m": 0.5,
}


def current_of(lever: str):
    return CURRENT.get(lever)


def linear_evaluator(effects: dict[str, float], *, kpi="specific_heating_demand",
                     baseline=None, additive=True, fail: set[str] | None = None,
                     unwritable: set[str] | None = None,
                     status="exact", partial=None):
    """A building whose KPI responds linearly to each lever, per unit of CHANGE.

    THE ROW SHAPE IS `evaluate_designs`', AND THE FIRST VERSION'S WAS NOT.

    A real row is `{changes, writes, exact_outputs, baseline_outputs, deltas,
    recalc, applied, not_writable, source}`. The first stub emitted `error`,
    `write_details` and `verification` — three keys that exist one layer UP, in
    `toolkit`, which the job does not call. So `search()` read four fields that are
    never there and every test passed, because the stub was inventing exactly the
    inputs production does not supply.

    That is the failure mode this repository has a name for, and this module
    committed it twice in one batch. The stub now returns the production shape,
    and `status` / `partial` let a test reach the two states that must never
    produce a winner.
    """
    # `additive=False` makes two levers together deliver 70% of their sum, which
    # is what a real envelope does: the second layer of insulation buys less than
    # the first, because the first already reduced the loss it acts on.
    base = dict(baseline or BASELINE)
    fail = fail or set()
    unwritable = unwritable or set()

    def _evaluate(variants):
        rows = []
        for changes in variants:
            if any(l in fail for l in changes):
                # A FAILED recalculation, in the shape the evaluator reports one:
                # `recalc.status`, not a top-level `error` key.
                rows.append({
                    "changes": dict(changes), "writes": {},
                    "exact_outputs": {}, "baseline_outputs": dict(base),
                    "deltas": {}, "applied": [], "not_writable": [],
                    "recalc": {"status": "failed",
                               "reason": "recalculation did not complete"},
                    "source": "x.xlsx",
                })
                continue
            applied = [l for l in changes if l not in unwritable]
            not_writable = [{"lever": l, "action": "this workbook has no such cell"}
                            for l in changes if l in unwritable]
            # The effect is per unit of CHANGE, not per unit of value. That is
            # what a building does — adding 50 mm to a 175 mm wall buys something,
            # and "having a 225 mm wall" is not a quantity that buys anything —
            # and it is what the search's own first-order model assumes.
            #
            # The first version of this stub multiplied the effect by the absolute
            # VALUE, which passed while probes were bare deltas and stopped making
            # sense the moment they became `current + delta`.
            total = sum(effects.get(l, 0.0) * (float(v) - CURRENT.get(l, 0.0))
                        for l, v in changes.items()
                        if l in applied and isinstance(v, (int, float)))
            # A non-numeric value (a component name) contributes its flat effect.
            total += sum(effects.get(l, 0.0) for l, v in changes.items()
                         if l in applied and not isinstance(v, (int, float)))
            if not additive and len(applied) > 1:
                total *= 0.7
            after = dict(base)
            # A baseline that does not carry the KPI is a real state and the stub
            # must reproduce it rather than raising: `search` refusing on it is the
            # behaviour under test, and a stub that crashed first would test the stub.
            if kpi in base:
                after[kpi] = base[kpi] + total
            # `status` and `partial` may be CALLABLES of the change set, so a
            # probe can come back clean while the combination it is used in does
            # not. That is the real shape: a single lever recalculates fine and
            # two together break the workbook, which is exactly the case the
            # winner gate exists for and the case a uniform stub cannot reach.
            st = status(changes) if callable(status) else status
            pt = partial(changes) if callable(partial) else partial
            recalc: dict = {"status": st, "values_read": len(after),
                            "verified_against": "the workbook's own cached values"}
            if pt:
                recalc["partial_write"] = dict(pt)
            rows.append({
                "changes": dict(changes),
                # `writes`, keyed by lever, each carrying a `detail` — which is
                # where `write_details` really comes from.
                "writes": {l: {"detail": f"{l} written"} for l in applied},
                "exact_outputs": after,
                "baseline_outputs": dict(base),
                "deltas": {k: after[k] - base[k] for k in after},
                "recalc": recalc,
                "applied": applied,
                "not_writable": not_writable,
                "source": "x.xlsx",
            })
        return rows

    return _evaluate


# ── the refusals ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("lever", sorted(ds.EXCLUDED))
def test_a_lever_that_is_not_a_design_change_is_refused_by_name(lever):
    """Two of these would let a search 'solve' any brief without building anything.

    `certification_standard` writes the cell that decides WHICH standard the
    workbook is judged against, and `new_build_or_retrofit` is a
    certification-pathway claim that already needs `confirm_relabel: true`. An
    optimiser that found either would relabel the building and report success.

    The refusal names the lever and carries the reason, because a search that
    silently ignored a lever the caller asked for would be answering a different
    question than the one it was given.
    """
    with pytest.raises(ds.SearchError) as exc:
        ds.search(source_path="x.xlsx", current_for=current_of, kpi="specific_heating_demand", limit=15.0,
                  evaluate=linear_evaluator({}), levers=(lever,))
    assert lever in str(exc.value)
    assert ds.EXCLUDED[lever][:30] in str(exc.value)


def test_none_of_the_excluded_levers_is_in_the_search_vocabulary():
    assert set(ds.SEARCH_LEVERS) & set(ds.EXCLUDED) == set()


def test_the_search_vocabulary_is_all_real_levers():
    """A step for a lever that does not exist would measure nothing, forever."""
    from app.lever_spec import LEVER_SPECS
    for lever in ds.SEARCH_LEVERS:
        assert lever in LEVER_SPECS, lever
    for lever in ds.EXCLUDED:
        assert lever in LEVER_SPECS, lever


def test_a_missing_baseline_kpi_is_a_refusal_and_not_a_zero():
    """Arithmetic on an absence is how a platform invents a number."""
    ev = linear_evaluator({"n50": 5.0}, baseline={"peak_heating_load": 30.0})
    with pytest.raises(ds.SearchError) as exc:
        ds.search(source_path="x.xlsx", current_for=current_of, kpi="specific_heating_demand", limit=15.0,
                  evaluate=ev, levers=("n50",))
    assert "nothing to search towards" in str(exc.value)


# ── the arithmetic ───────────────────────────────────────────────────────────

def test_a_target_already_met_changes_nothing():
    """The honest answer to "how do I get under 15" when you are at 12."""
    ev = linear_evaluator({}, baseline={"specific_heating_demand": 12.0})
    r = ds.search(source_path="x.xlsx", current_for=current_of, kpi="specific_heating_demand", limit=15.0,
                  evaluate=ev, levers=("n50",))
    assert r.winner == {"changes": {}, "outputs": {"specific_heating_demand": 12.0},
                        "already_met": True}
    assert r.attempts == []


def test_one_lever_is_preferred_when_one_is_enough():
    """"Smallest change set" is the objective, and it is measured as FEWEST LEVERS
    before magnitude. A search that returned three levers where one sufficed would
    be technically correct and commercially useless."""
    # 50 mm of wall insulation buys 70 kWh here, which alone closes the gap.
    ev = linear_evaluator({"wall_insulation_thickness_mm": -1.4, "n50": 20.0})
    r = ds.search(source_path="x.xlsx", current_for=current_of, kpi="specific_heating_demand", limit=15.0,
                  evaluate=ev,
                  levers=("wall_insulation_thickness_mm", "n50"))
    assert r.winner is not None
    assert list(r.winner["changes"]) == ["wall_insulation_thickness_mm"]


def test_it_widens_only_when_the_measurement_says_it_must():
    """Each widening costs a real recalculation, so it happens on evidence."""
    # Each lever buys 25 (50 mm x 0.5, 50 mm x 0.5, -0.1 x -250), so one gives
    # 55 and two give 30 — both above the 15 limit — and three give 5.
    # The first version of this test had each buying 20 against a gap of 65 and
    # asserted a win that could not happen: three levers reach 20, not 15.
    ev = linear_evaluator({"wall_insulation_thickness_mm": -0.5,
                           "roof_insulation_thickness_mm": -0.5,
                           "n50": 250.0})
    r = ds.search(source_path="x.xlsx", current_for=current_of, kpi="specific_heating_demand", limit=15.0,
                  evaluate=ev,
                  levers=("wall_insulation_thickness_mm",
                          "roof_insulation_thickness_mm", "n50"))
    assert r.winner is not None
    assert len(r.winner["changes"]) == 3
    # …and it TRIED one, then two, then three — the record is the proof.
    assert [len(a["changes"]) for a in r.attempts] == [1, 2, 3]


def test_the_strongest_measured_lever_is_tried_first():
    ev = linear_evaluator({"wall_insulation_thickness_mm": -0.1,
                           "roof_insulation_thickness_mm": -0.9})
    r = ds.search(source_path="x.xlsx", current_for=current_of, kpi="specific_heating_demand", limit=15.0,
                  evaluate=ev, max_levers=1,
                  levers=("wall_insulation_thickness_mm",
                          "roof_insulation_thickness_mm"))
    assert list(r.attempts[0]["changes"]) == ["roof_insulation_thickness_mm"]


# ── what it says when it is wrong ────────────────────────────────────────────

def test_the_model_error_is_reported_per_attempt():
    """THE HONESTY THE WHOLE DESIGN RESTS ON.

    The first-order model assumes the levers add up. A real envelope does not:
    the second layer of insulation buys less than the first, because the first
    already reduced the loss it acts on. So every attempt carries what the model
    predicted AND what the workbook measured, and the gap between them is on the
    record rather than in a caveat.
    """
    ev = linear_evaluator({"wall_insulation_thickness_mm": -0.5,
                           "roof_insulation_thickness_mm": -0.5},
                          additive=False)
    r = ds.search(source_path="x.xlsx", current_for=current_of, kpi="specific_heating_demand", limit=15.0,
                  evaluate=ev, max_levers=2,
                  levers=("wall_insulation_thickness_mm",
                          "roof_insulation_thickness_mm"))
    two = [a for a in r.attempts if len(a["changes"]) == 2]
    assert two, "the search should have widened to two"
    assert two[0]["model_error_pct"] == pytest.approx(30.0, abs=0.1)


def test_every_reported_number_came_from_an_exact_recalculation():
    """No surrogate number reaches the result. The model only chooses what to try.

    Asserted structurally: every value in `winner["outputs"]` and in each
    attempt's outputs must be one the evaluator returned, never a sum the search
    computed. `predicted_delta` is the only modelled figure and it is labelled.
    """
    seen: list[dict] = []
    inner = linear_evaluator({"n50": 100.0})

    def recording(variants):
        rows = inner(variants)
        seen.extend(rows)
        return rows

    r = ds.search(source_path="x.xlsx", current_for=current_of, kpi="specific_heating_demand", limit=15.0,
                  evaluate=recording, levers=("n50",))
    measured = {tuple(sorted(row.get("exact_outputs", {}).items())) for row in seen}
    for attempt in r.attempts:
        assert tuple(sorted(attempt["outputs"].items())) in measured
    assert r.winner is None or tuple(sorted(r.winner["outputs"].items())) in measured


def test_a_lever_that_did_not_move_the_kpi_is_pruned_with_its_measurement():
    ev = linear_evaluator({"n50": 0.0, "wall_insulation_thickness_mm": -2.0})
    r = ds.search(source_path="x.xlsx", current_for=current_of, kpi="specific_heating_demand", limit=15.0,
                  evaluate=ev, levers=("n50", "wall_insulation_thickness_mm"))
    assert "n50" in r.pruned
    assert "wrong direction" in r.pruned["n50"]
    assert "measured on this file" in r.pruned["n50"]


def test_a_lever_whose_write_did_not_take_is_pruned_with_the_reason():
    ev = linear_evaluator({"n50": -50.0, "overhang_depth_m": -50.0},
                          unwritable={"overhang_depth_m"})
    r = ds.search(source_path="x.xlsx", current_for=current_of, kpi="specific_heating_demand", limit=15.0,
                  evaluate=ev, levers=("n50", "overhang_depth_m"))
    assert "overhang_depth_m" in r.pruned
    assert "no such cell" in r.pruned["overhang_depth_m"]


def test_a_failed_measurement_is_distinguished_from_a_useless_lever():
    """Two different facts, and only one of them is a reason to look at the file."""
    ev = linear_evaluator({"n50": -50.0, "roof_insulation_thickness_mm": -50.0},
                          fail={"roof_insulation_thickness_mm"})
    r = ds.search(source_path="x.xlsx", current_for=current_of, kpi="specific_heating_demand", limit=15.0,
                  evaluate=ev,
                  levers=("n50", "roof_insulation_thickness_mm"))
    assert "the measurement failed" in r.pruned["roof_insulation_thickness_mm"]


def test_no_lever_moving_it_is_a_measurement_and_says_so():
    ev = linear_evaluator({})
    r = ds.search(source_path="x.xlsx", current_for=current_of, kpi="specific_heating_demand", limit=15.0,
                  evaluate=ev, levers=("n50", "wall_insulation_thickness_mm"))
    assert r.winner is None
    assert any("not a failure to try" in n for n in r.notes)


# ── the ceilings ─────────────────────────────────────────────────────────────

def test_the_recalculation_ceiling_is_honoured_and_reported():
    """A job may run for minutes. It may not run for hours.

    At 30-56 s per variant and three per call, the ceiling is what keeps a search
    inside a coffee break. Being SILENTLY capped is the failure — a truncated
    search that reported nothing about being truncated would read as "nothing
    works".
    """
    calls = {"n": 0}
    inner = linear_evaluator({l: -0.01 for l in ds.PROBE_STEPS})

    def counting(variants):
        calls["n"] += 1
        return inner(variants)

    r = ds.search(source_path="x.xlsx", current_for=current_of, kpi="specific_heating_demand", limit=15.0,
                  evaluate=counting, max_exact_calls=2,
                  levers=tuple(ds.PROBE_STEPS))
    assert calls["n"] <= 2
    assert any("ceiling" in n for n in r.notes)


def test_progress_is_reported_while_it_runs():
    """A ten-minute job that says nothing is indistinguishable from a hung one."""
    said: list[str] = []
    ev = linear_evaluator({"n50": -100.0})
    ds.search(source_path="x.xlsx", current_for=current_of, kpi="specific_heating_demand", limit=15.0,
              evaluate=ev, levers=("n50",), on_progress=said.append)
    assert said
    assert any("measuring" in s for s in said)


def test_a_component_lever_needs_the_workbooks_own_options():
    """It is not stepped: the workbook's certified list is the vocabulary.

    With no options the lever is pruned and SAYS so, rather than being silently
    absent — "this workbook offers no certified glazings" is a fact about the
    file that a reader wants.
    """
    ev = linear_evaluator({"glazing_component": -100.0})
    r = ds.search(source_path="x.xlsx", current_for=current_of, kpi="specific_heating_demand", limit=15.0,
                  evaluate=ev, levers=("glazing_component",),
                  options_for=lambda _l: [])
    assert "glazing_component" in r.pruned
    assert "no certified options" in r.pruned["glazing_component"]


def test_a_component_lever_measures_the_workbooks_first_ranked_option():
    ev = linear_evaluator({"glazing_component": -100.0})
    r = ds.search(source_path="x.xlsx", current_for=current_of, kpi="specific_heating_demand", limit=15.0,
                  evaluate=ev, levers=("glazing_component",),
                  options_for=lambda _l: ["95ud-Quadruple low-E", "other"])
    assert r.winner is not None
    assert r.winner["changes"] == {"glazing_component": "95ud-Quadruple low-E"}


def test_the_payload_says_where_its_numbers_came_from():
    """In the payload, not only in a docstring: a reader of the JSON must be able
    to tell that the model chose what to measure and measured nothing itself."""
    ev = linear_evaluator({"n50": -100.0})
    r = ds.search(source_path="x.xlsx", current_for=current_of, kpi="specific_heating_demand", limit=15.0,
                  evaluate=ev, levers=("n50",))
    method = r.as_dict()["method"]
    assert "exact recalculation" in method
    assert "choose what to try next" in method


# ── the probe is a DELTA, and the baseline is read rather than guessed ────────
#
# THE FIRST VERSION OF THIS MODULE PROBED BARE ABSOLUTES AND IT WAS WRONG IN THE
# WAY THIS PLATFORM EXISTS TO REFUSE.
#
# Every one of these levers takes an absolute value — `lever_spec` says "Set the
# pressure-test air change rate (n50)" and "Set the wall insulation layer's
# thickness in mm — add insulation of the SAME material (e.g. 175 -> 300 mm)". So
# a table of `{"n50": -0.1, "wall_insulation_thickness_mm": 50.0}` would have
# written a NEGATIVE air change rate, and REMOVED 125 mm from a 175 mm wall — then
# reported the exact recalculation of whatever came back.
#
# A true number on a false cause. The same family as the `wall_u: 0.022` defect
# CLAUDE.md records, where the engine solved 175 -> 600 mm of mineral wool while
# three answers said the change was a material swap.

class TestTheProbeIsRelativeToWhatIsThere:

    def test_the_probe_value_is_current_plus_the_delta(self):
        seen: list[dict] = []
        inner = linear_evaluator({"wall_insulation_thickness_mm": -0.5})

        def recording(variants):
            seen.extend(variants)
            return inner(variants)

        ds.search(source_path="x.xlsx", current_for=current_of,
                  kpi="specific_heating_demand", limit=15.0,
                  evaluate=recording, levers=("wall_insulation_thickness_mm",))
        # 175 mm is what the file has; the delta is +50; the probe is 225.
        assert seen[0] == {"wall_insulation_thickness_mm": 225.0}
        assert ds.PROBE_DELTAS["wall_insulation_thickness_mm"] == 50.0

    def test_a_lever_whose_current_value_cannot_be_read_is_PRUNED(self):
        """Never probed from a guess.

        A guessed baseline turns a search into a measurement of a building nobody
        asked about — which is exactly what the absolute-value version did, and it
        would have reported the result as an exact recalculation, because it was
        one.
        """
        r = ds.search(source_path="x.xlsx", current_for=lambda _l: None,
                      kpi="specific_heating_demand", limit=15.0,
                      evaluate=linear_evaluator({"n50": -100.0}), levers=("n50",))
        assert "n50" in r.pruned
        # The DANGER is the invariant, not the wording: whatever the reader could
        # not tell us, the search must not invent a baseline. The first half of the
        # sentence now comes from the reader (`Baseline.reason`) because the fixed
        # sentence that used to be here was measurably FALSE for `overhang_depth_m`
        # on the reference workbook — it was read, and it was blank.
        assert "guessed baseline" in r.pruned["n50"]
        assert "no current value" in r.pruned["n50"]
        assert "guessed baseline" in r.pruned["n50"]
        assert r.attempts == []

    def test_no_reader_at_all_prunes_everything_rather_than_guessing(self):
        r = ds.search(source_path="x.xlsx", kpi="specific_heating_demand",
                      limit=15.0, evaluate=linear_evaluator({"n50": -100.0}),
                      levers=("n50",))
        assert "n50" in r.pruned
        assert r.winner is None

    def test_a_delta_that_would_leave_the_buildable_is_clamped_and_said(self):
        """A negative air change rate is not a design, it is a number.

        `n50` is the ONLY lever this can happen to, and the two failed attempts at
        writing this test are why that is stated rather than parametrised:

        * the three thickness levers have a POSITIVE delta, so they add material
          and can never cross their floor;
        * `window_area_scale`'s baseline is the implicit 1.0 — the workbook's own
          dimensions — so it always probes 0.95, whatever a reader returns;
        * `overhang_depth_m`'s floor is 0.0 and its delta is positive.

        So the floor table is live defence for exactly one lever today and
        unreachable defence for the rest. Saying which is which is the difference
        between a guard someone trusts and a guard someone deletes.
        """
        seen: list[dict] = []
        inner = linear_evaluator({"n50": -1.0})

        def recording(variants):
            seen.extend(variants)
            return inner(variants)

        r = ds.search(source_path="x.xlsx", current_for=lambda _l: 0.08,
                      kpi="specific_heating_demand", limit=15.0,
                      evaluate=recording, levers=("n50",))
        # 0.08 - 0.1 is negative; the floor is 0.05.
        assert seen and seen[0] == {"n50": 0.05}
        assert any("clamped" in n for n in r.notes)

    def test_a_positive_delta_is_never_clamped(self):
        """The three thickness levers add material, so their floor cannot fire.

        Stated rather than left implicit: a reader finding a floor that no test
        exercises should be told it is defence against a future negative delta,
        not a live path they have failed to cover.
        """
        for lever in ("wall_insulation_thickness_mm", "roof_insulation_thickness_mm",
                      "floor_insulation_thickness_mm"):
            assert ds.PROBE_DELTAS[lever] > 0

    def test_no_probe_is_ever_negative_for_any_lever(self):
        """The property, over the whole vocabulary, from a plausible building.

        Not "the two I thought of": a delta table and a floor table that disagreed
        would let one lever through, and it would be the one nobody wrote a case
        for.
        """
        seen: list[dict] = []

        def recording(variants):
            seen.extend(variants)
            return linear_evaluator({})(variants)

        ds.search(source_path="x.xlsx", current_for=current_of,
                  kpi="specific_heating_demand", limit=15.0,
                  evaluate=recording, levers=tuple(ds.PROBE_DELTAS))
        assert seen, "nothing was probed"
        for spec in seen:
            for lever, value in spec.items():
                assert value > 0, f"{lever} probed at {value}"

    def test_window_area_scale_is_a_scale_and_its_baseline_is_one(self):
        """It has no cell to read a "current" from: the workbook's own dimensions
        ARE the baseline, so 1.0 is the definition rather than a guess."""
        seen: list[dict] = []
        inner = linear_evaluator({"window_area_scale": -10.0})

        def recording(variants):
            seen.extend(variants)
            return inner(variants)

        ds.search(source_path="x.xlsx", current_for=lambda _l: None,
                  kpi="specific_heating_demand", limit=15.0,
                  evaluate=recording, levers=("window_area_scale",))
        assert seen and seen[0] == {"window_area_scale": 0.95}

    def test_every_delta_has_a_floor(self):
        """Two tables that can disagree are two tables that will."""
        assert set(ds.PROBE_DELTAS) == set(ds.PROBE_FLOOR)


# ── the TOOL, not the library underneath it ──────────────────────────────────
#
# `test_toolkit_wrappers.py::test_every_registered_tool_is_called_by_some_test`
# went RED when `search_design` shipped, and its docstring says exactly why:
# "calling the library it delegates to does not count". Everything above this
# line calls `app.design_search`; the executor's own argument parsing, refusals,
# evidence minting and payload shaping had no caller at all.
#
# It was missed because the commit reported "946 passed" from a hand-picked list
# of modules that did not include the guard — a green checkmark that was never
# asked the question, which is the failure CLAUDE.md opens by naming.

from app import toolkit  # noqa: E402


class TestTheToolNotTheLibrary:

    def test_no_kpi_is_a_refusal_that_names_what_to_pass(self):
        out = toolkit.search_design({}, {})
        assert out["error"] == "No KPI to search towards."
        assert "check_compliance" in out["guidance"]

    def test_no_limit_is_a_refusal_that_says_why_one_is_needed(self):
        out = toolkit.search_design({"kpi": "specific_heating_demand"}, {})
        assert out["error"] == "No limit to search towards."
        assert "smallest change" in out["guidance"]

    @pytest.mark.parametrize("bad", ["fifteen", None, {}, [], float("nan")])
    def test_a_limit_that_is_not_a_number_is_refused_rather_than_coerced(self, bad):
        out = toolkit.search_design(
            {"kpi": "specific_heating_demand", "limit": bad}, {})
        assert out.get("error"), f"{bad!r} was accepted as a limit"

    @pytest.mark.parametrize("lever", sorted(ds.EXCLUDED))
    def test_the_tool_refuses_a_non_design_lever_by_name(self, lever):
        """The refusal is in the TOOL as well as in the search, deliberately.

        A model that asks for `certification_standard` must be told why, in the
        turn it asked — not have the lever quietly dropped and receive an answer
        to a different question.
        """
        out = toolkit.search_design(
            {"kpi": "specific_heating_demand", "limit": 15.0, "levers": [lever]}, {})
        assert out["error"] == "Those are not design levers."
        assert lever in out["guidance"]

    def test_no_workbook_is_a_refusal_that_offers_the_other_brain(self):
        out = toolkit.search_design(
            {"kpi": "specific_heating_demand", "limit": 15.0}, {"owner": "o"})
        assert out["error"] == "No workbook to search on."
        assert "corpus" in out["guidance"]

    def test_it_starts_a_job_and_returns_a_handle_rather_than_an_answer(self, monkeypatch):
        """THE HAPPY PATH, which nothing reached.

        The tool must not block: one exact recalculation is 30-56 s and a search
        needs six to twelve of them, against a 600 s turn deadline. So the
        contract is a handle plus a sentence telling the model to finish the turn.
        """
        from app import conversations, jobs_runner

        monkeypatch.setattr(conversations, "list_jobs", lambda *a, **k: [])
        monkeypatch.setattr(jobs_runner, "content_key", lambda *a, **k: "key1")
        started: dict = {}

        def fake_submit(path, **kw):
            started.update({"path": str(path), **kw})
            return {"id": "job-1"}

        monkeypatch.setattr(jobs_runner, "submit_design_search", fake_submit)
        out = toolkit.search_design(
            {"kpi": "specific_heating_demand", "limit": 15.0},
            {"file_path": "x.xlsx", "owner": "o@example", "conversation_id": "c1"})

        assert out.get("error") is None, out.get("error")
        data = out["data"]
        assert data["state"] == "started"
        assert data["job_id"] == "job-1"
        assert data["will_measure"] == list(ds.SEARCH_LEVERS)
        assert set(data["excluded"]) == set(ds.EXCLUDED)
        assert "rather than waiting here" in data["note"]
        assert data["disclaimer"]
        # …and it cites NOTHING, because it has measured nothing.
        #
        # This line used to read "it minted evidence for the handle, like every
        # other tool" and assert a `computed` ref. That ref named one input, a
        # `cell_ref("workbook", …)` built inside its own `inputs=` list and
        # therefore never published — an id that resolved to nothing on every
        # call. A job id is not a derived number and "like every other tool" was
        # never the rule: `remember` and `read_result` cite nothing either.
        assert out["evidence"] == []
        # …and it passed the owner and conversation through to the job.
        assert started["owner"] == "o@example"
        assert started["conversation_id"] == "c1"

    def test_a_search_already_under_way_is_reported_rather_than_duplicated(self, monkeypatch):
        """Two searches of one workbook contend for the single session slot and
        measure the same building twice."""
        from app import conversations, jobs_runner

        monkeypatch.setattr(jobs_runner, "content_key", lambda *a, **k: "key1")
        monkeypatch.setattr(conversations, "list_jobs", lambda *a, **k: [{
            "id": "job-9", "name": jobs_runner.JOB_DESIGN_SEARCH,
            "status": conversations.JOB_RUNNING,
            "args": {"content_key": "key1", "kpi": "specific_heating_demand",
                     "limit": 15.0},
        }])
        out = toolkit.search_design(
            {"kpi": "specific_heating_demand", "limit": 15.0},
            {"file_path": "x.xlsx", "owner": "o@example"})
        assert out["data"]["state"] == "running"
        assert out["data"]["job_id"] == "job-9"
        assert "do not wait here" in out["data"]["note"]

    def test_a_scheduler_that_cannot_start_it_is_a_refusal_and_not_a_crash(self, monkeypatch):
        from app import conversations, jobs_runner

        monkeypatch.setattr(conversations, "list_jobs", lambda *a, **k: [])
        monkeypatch.setattr(jobs_runner, "content_key", lambda *a, **k: "key1")
        monkeypatch.setattr(jobs_runner, "submit_design_search", lambda *a, **k: None)
        out = toolkit.search_design(
            {"kpi": "specific_heating_demand", "limit": 15.0},
            {"file_path": "x.xlsx", "owner": "o@example"})
        assert out["error"] == "The search could not be scheduled."
        assert "platform fault" in out["guidance"]


# ── a winner is VERIFIED, or it is not a winner ──────────────────────────────
#
# `as_dict()["method"]` tells the reader "Every number reported here is an exact
# recalculation of your own file, verified against its own cached values." The
# first version never looked at `recalc.status`, so an `unverified` recalculation
# was reported under that exact sentence — the platform's core guarantee, broken
# one layer up from where it is enforced.

class TestAWinnerIsVerified:

    def test_an_unverified_recalculation_never_becomes_a_design(self):
        """A target met on a number the workbook could not confirm is not met.

        `verified_baseline` refuses to report a KPI when the UNMODIFIED book does
        not reproduce its own cached values. A search that named a design on such
        a recalculation would be doing exactly what that gate exists to prevent,
        with a sentence claiming otherwise attached.
        """
        # The PROBE is clean and the ATTEMPT is not, which is the real shape: a
        # lever recalculates fine on its own and the combination it lands in does
        # not. A uniformly-unverified stub would prune the lever at the probe and
        # never reach the gate under test, so the stub counts calls.
        calls = {"n": 0}

        def status(_changes):
            calls["n"] += 1
            return "exact" if calls["n"] == 1 else "unverified"

        ev = linear_evaluator({"n50": 700.0}, status=status)
        r = ds.search(source_path="x.xlsx", current_for=current_of,
                      kpi="specific_heating_demand", limit=15.0,
                      evaluate=ev, levers=("n50",))
        assert r.attempts, "the probe should have survived and an attempt been made"
        assert r.winner is None
        assert any("not verified" in n or "unverified" in n for n in r.notes)

    def test_a_failed_recalculation_prunes_the_lever_with_its_reason(self):
        ev = linear_evaluator({"n50": 700.0}, fail={"n50"})
        r = ds.search(source_path="x.xlsx", current_for=current_of,
                      kpi="specific_heating_demand", limit=15.0,
                      evaluate=ev, levers=("n50",))
        assert "n50" in r.pruned
        assert "did not complete" in r.pruned["n50"]

    def test_a_partial_write_never_becomes_a_design(self):
        """The `Variants!G614` class, and the reason it is not a winner.

        A component write that had to leave a slot alone produces a REAL number —
        the number for the slots that took. It is not the design that was asked
        for, and reporting it as one is how an artefact of a broken slot reached
        three real answers before.
        """
        calls = {"n": 0}

        def partial(_changes):
            calls["n"] += 1
            return ({} if calls["n"] == 1
                    else {"Variants!G614": {"note": "slot left unchanged"}})

        ev = linear_evaluator({"glazing_component": -100.0}, partial=partial)
        r = ds.search(source_path="x.xlsx", current_for=current_of,
                      kpi="specific_heating_demand", limit=15.0,
                      evaluate=ev, levers=("glazing_component",),
                      options_for=lambda _l: ["quad low-E"])
        assert r.winner is None
        assert any("partial" in n for n in r.notes)
        assert any("Variants!G614" in n for n in r.notes)

    def test_the_attempt_records_the_status_it_was_judged_on(self):
        """So a reader can see WHY a near-miss was not reported.

        A uniformly-unverified stub prunes at the PROBE — correctly, since a
        lever whose own measurement the workbook could not confirm is not a lever
        to build on — and never reaches an attempt. The counter makes the probe
        clean and the attempt not.
        """
        calls = {"n": 0}

        def status(_changes):
            calls["n"] += 1
            return "exact" if calls["n"] == 1 else "unverified"

        ev = linear_evaluator({"n50": 700.0}, status=status)
        r = ds.search(source_path="x.xlsx", current_for=current_of,
                      kpi="specific_heating_demand", limit=15.0,
                      evaluate=ev, levers=("n50",))
        assert r.attempts and r.attempts[0]["recalc_status"] == "unverified"

    def test_write_details_come_from_the_rows_own_writes(self):
        """`write_details` is built from `writes[lever].detail`, not from a key the
        row does not have. It was always `{}`, so a winner could not say which
        cell it changed, from what, to what — which is the whole of `write_details`."""
        ev = linear_evaluator({"n50": 700.0})
        r = ds.search(source_path="x.xlsx", current_for=current_of,
                      kpi="specific_heating_demand", limit=15.0,
                      evaluate=ev, levers=("n50",))
        assert r.winner is not None
        assert r.winner["write_details"] == {"n50": "n50 written"}


def test_the_stub_emits_no_key_the_real_evaluator_does_not():
    """The guard against the failure this module committed twice.

    A stub richer than production is a test that proves nothing. The real row is
    built at `phpp_graph_eval.py:3181`; this asserts the fixture cannot drift
    above it.
    """
    rows = linear_evaluator({"n50": -1.0})([{"n50": 0.9}])
    REAL = {"changes", "writes", "exact_outputs", "baseline_outputs", "deltas",
            "recalc", "applied", "not_writable", "source", "partial_outputs"}
    extra = set(rows[0]) - REAL
    assert extra == set(), (
        f"the stub invents {sorted(extra)}, which `evaluate_designs` never emits")


# ===========================================================================
# The second adversarial review, S2-S6. Each of these is a defect that was
# MEASURED on the real workbook and shipped green three times before it was
# found.
# ===========================================================================


class TestABaselineIsAValueOrAReason:
    """S2/S3 - `current_for` returned a bare float and the prune text was a lie.

    Both halves were measured on the real EN V10.6 workbook and both were
    invisible there for the same accidental reason: its two wall assemblies are
    BOTH 175 mm.
    """

    def test_a_workbook_whose_assemblies_disagree_is_pruned_not_averaged(self):
        """The one that would have thinned a wall and reported it exactly.

        `_write_insulation_thickness` writes ONE absolute into every assembly row.
        With a 300 mm ground-floor wall and a 175 mm upper wall, a probe advertised
        as "+50 mm" read 175, wrote 225 to both, and REMOVED 75 mm from the 300 mm
        assembly - then reported the exact recalculation of it. There is no single
        absolute that means "+50 mm" to two different assemblies, so the honest
        answer is to say so and let the reader decide.
        """
        base = ds.Baseline(
            None, "this workbook has 2 different values for it "
                  "(U-values!R78=175, Variants!G373=300) and the lever writes ONE "
                  "absolute into all of them")
        r = ds.search(source_path="x.xlsx", current_for=lambda _l: base,
                      kpi="specific_heating_demand", limit=15.0,
                      evaluate=linear_evaluator(
                          {"wall_insulation_thickness_mm": -0.1}),
                      levers=("wall_insulation_thickness_mm",))
        why = r.pruned["wall_insulation_thickness_mm"]
        assert "2 different values" in why
        assert "175" in why and "300" in why

    def test_a_bare_float_is_still_accepted(self):
        """The contract widened; it did not move. A test may still inject a number."""
        assert ds.Baseline.of(175.0) == ds.Baseline(175.0)
        assert ds.Baseline.of(None).value is None
        assert ds.Baseline.of(None).reason
        # `True` is an `int` in Python and a thickness of `True` is not 1 mm.
        assert ds.Baseline.of(True).value is None

    def test_the_prune_reason_comes_from_the_reader(self):
        """The layer that KNOWS why is the one that says why.

        The fixed sentence this replaced - "could not be read" - was false on the
        reference workbook for `overhang_depth_m`, which is one of the two cheapest
        real Passive House moves and was therefore never measured.
        """
        r = ds.search(source_path="x.xlsx",
                      current_for=lambda _l: ds.Baseline(None, "IT IS EMPTY"),
                      kpi="specific_heating_demand", limit=15.0,
                      evaluate=linear_evaluator({"n50": -100.0}), levers=("n50",))
        assert r.pruned["n50"].startswith("IT IS EMPTY")


class TestOneValidator:
    """S4 - there were two, and every real request went through the weak one."""

    @pytest.mark.parametrize("bad", [float("nan"), float("inf"), -float("inf")])
    def test_a_non_finite_limit_is_refused_by_the_shared_validator(self, bad):
        """And refused for the RIGHT reason.

        The previous test for this passed while the tool was answering "No workbook
        to search on." - a refusal, but not this one. Validation now happens before
        the path check, so a NaN limit is named as a NaN limit whether or not a
        workbook is attached.
        """
        from app import jobs_runner
        with pytest.raises(jobs_runner.DesignSearchRequest) as e:
            jobs_runner.validate_design_search(kpi="x", limit=bad)
        assert "finite" in str(e.value)
        out = toolkit.search_design(
            {"kpi": "specific_heating_demand", "limit": bad}, {})
        assert out["error"] == "No limit to search towards."
        assert "finite" in out["guidance"]

    @pytest.mark.parametrize("asked,want", [(-4, 1), (0, 1), (1, 1), (3, 3),
                                            (5, 5), (99, 5), (None, 3)])
    def test_max_levers_is_clamped_on_every_path(self, asked, want):
        """`-4` and `0` were accepted by the tool and empty tier 2's range.

        `range(1, min(max_levers, len(useful)) + 1)` is empty for either, so the
        search paid EVERY probe recalculation - 30-56 s each - and came back with
        zero attempts and nothing reported as wrong.
        """
        from app import jobs_runner
        _, _, n, _ = jobs_runner.validate_design_search(
            kpi="x", limit=1.0, max_levers=asked)
        assert n == want

    def test_an_unknown_lever_is_named_rather_than_dropped(self):
        from app import jobs_runner
        with pytest.raises(jobs_runner.DesignSearchRequest) as e:
            jobs_runner.validate_design_search(
                kpi="x", limit=1.0,
                levers=["wall_insulation_thickness_mm", "vibes"])
        assert "vibes" in str(e.value)

    def test_the_submitter_refuses_a_bad_request_without_raising(self, tmp_path):
        """The safety property, at the layer that cannot be forgotten.

        `submit_design_search`'s contract is that it never raises - a search that
        cannot be scheduled must not take down the turn that asked for it. So it
        returns `None`, and a caller nobody has written yet still cannot start a
        search on a NaN limit.
        """
        from app import jobs_runner
        f = tmp_path / "b.xlsx"
        f.write_bytes(b"x")
        assert jobs_runner.submit_design_search(
            f, kpi="specific_heating_demand", limit=float("nan")) is None


class TestLeversReachTheSearch:
    """S5 - validated at the tool boundary, thrown away, absent from the schema."""

    def test_the_schema_declares_the_parameter_the_tool_enforces(self):
        from app import tool_schemas
        sd = [t for t in tool_schemas.TOOLS
              if t["function"]["name"] == "search_design"][0]
        props = sd["function"]["parameters"]["properties"]
        assert "levers" in props, (
            "the executor refuses an excluded lever named here; a parameter that "
            "is enforced and not offered can only fire on a key the model invented")
        assert props["max_levers"]["minimum"] == 1
        assert props["max_levers"]["maximum"] == 5

    def test_a_named_subset_reaches_the_search_and_the_payload(self, monkeypatch):
        """It used to be validated, dropped, and silently widened to all nine.

        A two-lever request was accepted and charged as nine recalculations, and
        `will_measure` reported all nine - so the payload was consistent with the
        wrong behaviour, which is why nothing downstream could see it.
        """
        from app import jobs_runner
        seen = {}

        def _fake(path, **kw):
            seen.update(kw)
            return {"id": "j1"}

        monkeypatch.setattr(jobs_runner, "submit_design_search", _fake)
        out = toolkit.search_design(
            {"kpi": "specific_heating_demand", "limit": 15.0,
             "levers": ["n50", "wall_insulation_thickness_mm"]},
            {"file_path": "x.xlsx", "owner": "o"})
        assert seen["levers"] == ("n50", "wall_insulation_thickness_mm")
        assert out["data"]["will_measure"] == [
            "n50", "wall_insulation_thickness_mm"], (
            "will_measure claiming nine levers while the job runs two is the "
            "payload lying about its own work")


class TestTheIdReportedIsTheFileThatWasOpened:
    """S6 - `evaluate_change` reported the TURN's file id for a recalculation run
    on a DIFFERENT workbook.

    `fs_policy.resolve_workbook_arg`'s allowlist is deliberately every entry of
    `ctx["project_files"]`, so naming the second workbook of a project is a
    PERMITTED call - and on that call `_file_path` and `ctx["file_id"]` diverge.
    Measured: naming the other file opened `bbbb...` and returned `file_id:
    aaaa...` with `error: None`. Nothing downstream could tell.

    `SaveWorkbook` reads exactly this field and POSTs it to
    `/files/{id}/artefact`, so the reader would have been handed the PRIMARY
    workbook rewritten with a change set measured on a DIFFERENT building: a real
    recalculation, an exact number, and the wrong file under it. That is the
    `wall_u: 0.022` shape - a true number on a false cause - at the file level.
    """

    def test_the_id_comes_from_the_path_that_was_opened(self):
        from app.toolkit import _file_id_of
        a = "a" * 32
        b = "b" * 32
        ctx = {"file_id": a, "file_path": f"/up/{a}_primary.xlsx"}
        assert _file_id_of(f"/up/{a}_primary.xlsx", ctx) == a
        assert _file_id_of(f"/up/{b}_other.xlsx", ctx) == b, (
            "the id must follow the file that was actually opened")

    def test_a_path_with_no_id_in_it_reports_none_rather_than_the_turns(self):
        """A missing id disables the download button; a WRONG id builds the wrong
        file. Those are not equally bad, so the unknown case answers None."""
        from app.toolkit import _file_id_of
        a = "a" * 32
        ctx = {"file_id": a, "file_path": f"/up/{a}_primary.xlsx"}
        assert _file_id_of("/tmp/somewhere/plain.xlsx", ctx) is None

    def test_the_primary_is_still_claimed_when_the_path_IS_the_primary(self):
        """A fixture path with no id in its name is the loaded file often enough
        that dropping the id there would break the download on every test book."""
        from app.toolkit import _file_id_of
        ctx = {"file_id": "z" * 32, "file_path": "/fixtures/ref.xlsx"}
        assert _file_id_of("/fixtures/ref.xlsx", ctx) == "z" * 32


# ===========================================================================
# Round 3. The adversarial review of the round-2 fixes found that the two
# functions this batch actually WROTE — `_current` and `_fit_output` — had zero
# coverage: every baseline test injects a lambda, so it exercises the CONSUMER
# and never the producer. These call the producers with the row shapes
# `pge.writable_levers` really emits.
# ===========================================================================


def _current_over(rows, node_values, lever):
    """Drive the real `_current` closure over a hand-built catalogue.

    `_current` is defined inside `submit_design_search._run`, so it is reached the
    way production reaches it: build the job, then call the closure the search
    would have been handed. The graph and the catalogue are stubbed because what
    is under test is the ARITHMETIC of "one value, several values, or none" —
    which is where the defects were.
    """
    from app import design_search, jobs_runner

    class _Graph:
        nodes = node_values

    class _Session:
        graph = _Graph()

    captured = {}

    def _fake_search(**kw):
        captured["current_for"] = kw["current_for"]
        raise RuntimeError("stop here — the closure is what we want")

    import app.phpp_brain as pb
    import app.phpp_graph_eval as pge
    real_search = design_search.search
    real_session = pb.get_session
    real_levers = pge.writable_levers
    try:
        design_search.search = _fake_search
        pb.get_session = lambda *a, **k: _Session()
        pge.writable_levers = lambda session: rows
        jobs_runner.submit_design_search(
            "x.xlsx", kpi="specific_heating_demand", limit=15.0, owner="o")
        # `submit` runs the body on a worker thread; the closure is captured the
        # moment `search` is reached.
        import time
        for _ in range(300):
            if "current_for" in captured:
                break
            time.sleep(0.01)
        assert "current_for" in captured, "the search was never reached"
        # CALLED INSIDE THE PATCHED REGION. Calling it after the `finally` ran it
        # against the real `get_session`, which opened "x.xlsx", failed, and gave
        # every case the same "could not be read" answer — a test that would have
        # passed for four different reasons, none of them the one under test.
        return captured["current_for"](lever)
    finally:
        design_search.search = real_search
        pb.get_session = real_session
        pge.writable_levers = real_levers


class TestTheBaselineProducer:
    """`_current` itself — not a lambda standing in for it."""

    def test_one_assembly_gives_its_value(self):
        b = _current_over(
            rows=[{"lever": "wall_insulation_thickness_mm", "kind": "insulation_thickness",
                   "coordinate": "U-values!R78", "cells": ["U-values!R78"]}],
            node_values={"U-values!R78": {"value": 175}},
            lever="wall_insulation_thickness_mm")
        assert b.value == 175.0
        assert b.reason == ""

    def test_two_assemblies_that_disagree_are_pruned_and_named(self):
        """The defect this class exists for: the writer puts ONE absolute into
        every row, so a 175/300 pair has no single number meaning "+50 mm"."""
        b = _current_over(
            rows=[{"lever": "wall_insulation_thickness_mm", "kind": "insulation_thickness",
                   "coordinate": "U-values!R78",
                   "cells": ["U-values!R78", "Variants!G373"]}],
            node_values={"U-values!R78": {"value": 175},
                         "Variants!G373": {"value": 300}},
            lever="wall_insulation_thickness_mm")
        assert b.value is None
        assert "2 different values" in b.reason
        assert "175" in b.reason and "300" in b.reason

    def test_an_all_blank_column_is_pruned_rather_than_read_as_zero(self):
        """MEASURED on the real workbook: `Shading!AF23:AF174` has 0 populated
        cells of 152 while the file has 23 windows, and a column lever writes the
        POPULATED rows — so `0.0` here made the probe put 300 mm of overhang on
        ONE window and call it the overhang change."""
        b = _current_over(
            rows=[{"lever": "overhang_depth_m", "kind": "column",
                   "coordinate": "Shading!AF23",
                   "cells": ["Shading!AF23", "Shading!AF24", "Shading!AF25"]}],
            node_values={"Shading!AF23": {"value": None},
                         "Shading!AF24": {"value": ""},
                         "Shading!AF25": {}},
            lever="overhang_depth_m")
        assert b.value is None, (
            "an empty column must not become 0.0 — the writer would apply the "
            "lever to a single row and the search would report it as the change")
        assert "empty" in b.reason and "populated" in b.reason.lower()

    def test_a_lever_with_no_write_target_says_so(self):
        b = _current_over(rows=[], node_values={}, lever="n50")
        assert b.value is None
        assert "no write target" in b.reason

    def test_text_and_booleans_are_not_values(self):
        """A `scalar` lever whose named range resolves to TEXT is the
        silent-corruption shape CLAUDE.md records; `True` is an `int` in Python
        and a thickness of `True` is not 1 mm."""
        b = _current_over(
            rows=[{"lever": "n50", "kind": "scalar", "coordinate": "A1",
                   "cells": ["A1", "A2"]}],
            node_values={"A1": {"value": "1-Inside thermal envelope"},
                         "A2": {"value": True}},
            lever="n50")
        assert b.value is None


class TestTheEchoFits:
    """`_fit_output` — the other function this batch wrote and nothing called."""

    def test_a_short_payload_is_returned_untouched(self):
        from app.jobs_runner import _fit_output
        assert _fit_output('{"a":1}', 4000, "j.json") == '{"a":1}'

    def test_an_over_budget_object_stays_parseable_and_keeps_the_honest_fields(self):
        """The old form was `text[:budget]`, which cuts MID-OBJECT: the model got
        invalid JSON and lost `pruned`, `notes` and `method` — the three fields
        that carry the search's honesty."""
        import json
        from app.jobs_runner import _fit_output
        big = {"method": "every number here is an exact recalculation",
               "pruned": {"n50": "x" * 60},
               "notes": ["clamped"],
               "attempts": [{"i": i, "pad": "p" * 80} for i in range(60)],
               "probes": [{"i": i, "pad": "q" * 80} for i in range(60)]}
        out = _fit_output(json.dumps(big, separators=(",", ":")), 1200, "j.json")
        o = json.loads(out)          # parseable — the whole point
        assert o["method"]
        assert o["pruned"]
        assert o["notes"] == ["clamped"], (
            "`notes` is small and honest; it must not be dropped as bulk")
        assert o["_dropped"]["arrays"]

    def test_a_non_json_payload_falls_back_and_says_the_slice_is_not_json(self):
        from app.jobs_runner import _fit_output
        out = _fit_output("z" * 500, 100, "run.log")
        assert out.startswith("z" * 100)
        assert "not parseable" in out

    def test_the_pointer_does_not_send_the_model_to_a_tool_that_refuses_it(self):
        """`read_result` validates its locator as `sp_` + 32 hex BEFORE touching
        the filesystem, and a job output is named `{job_id}.json` — so telling the
        model to read it with `read_result` was an instruction that cannot work."""
        import json
        from app.jobs_runner import _fit_output
        big = {"method": "m", "rows": [{"pad": "p" * 90} for _ in range(40)]}
        out = _fit_output(json.dumps(big, separators=(",", ":")), 600, "abc.json")
        where = json.loads(out)["_dropped"]["where"]
        assert "read_result" not in where, where


# ===========================================================================
# The three branches of `search_design`, and the one line that broke two of
# them. The batch added a whole terminal branch and a disclaimer to three
# branches, and nothing exercised any of it.
# ===========================================================================


class TestTheThreeBranchesAreReachable:
    """`search_design` starts work on ONE branch and reports on the others.

    A single cost class cannot describe that, and for one release it did: pricing
    the tool `sweep` to borrow the recalc payload cap also made it "expensive",
    which made the loop RECORD the `started` call as settled and REFUSE the
    identical retrieval on the next turn. A finished search became permanently
    unreachable — the exact opposite of the contract in its own schema, which
    tells the model to call it and ask again later.
    """

    def test_the_price_is_the_measured_one_and_not_a_borrowed_class(self):
        from app import brain, tool_schemas
        assert tool_schemas.cost_class("search_design") == "cheap", (
            "this tool SCHEDULES the work; measured 0.0004 s/call on a job row")
        assert brain.tool_cost_s("search_design") < brain.EXPENSIVE_TOOL_S, (
            "above the expensive threshold the loop remembers the `started` call "
            "as settled and refuses the retrieval that follows it")

    def test_the_payload_budget_comes_from_the_table_that_only_answers_that(self):
        from app import brain
        assert brain._payload_cap("search_design") == brain.MAX_TOOL_PAYLOAD_CHARS_RECALC
        assert brain.writes_workbook("search_design") is False, (
            "asked per NAME before dispatch, so a True here gates the RETRIEVAL "
            "too — with 'it writes cells into the workbook', of a call that "
            "opens a JSON file")

    def test_the_loop_does_not_record_a_started_search_as_settled(self):
        """The blocker, at its root. `_settled_from_result` keeps a call only when
        the tool is expensive; a handle is not a measurement."""
        from app import brain
        payload = {"state": "started", "job_id": "j1",
                   "asked": {"kpi": "specific_heating_demand", "limit": 15.0}}
        refs = [{"ref_id": "design_search_started", "kind": "computed",
                 "label": "a search is under way", "value": "j1"}]
        assert brain._settled_from_result(
            "search_design", "a" * 32,
            {"kpi": "specific_heating_demand", "limit": 15.0},
            {"data": payload, "evidence": refs}) == [], (
            "a started search must not be remembered as a finished measurement")


class TestThePlanGateSitsInTheBranchThatStartsWork:
    """Gating by NAME refused the retrieval; gating by BRANCH does not."""

    def test_starting_a_search_is_refused_while_plan_mode_is_on(self, monkeypatch):
        from app import jobs_runner
        monkeypatch.setattr(jobs_runner, "submit_design_search",
                            lambda *a, **k: pytest.fail("a search was started"))
        out = toolkit.search_design(
            {"kpi": "specific_heating_demand", "limit": 15.0},
            {"file_path": "x.xlsx", "owner": "o", "plan_mode_on": True})
        assert "plan mode is on" in out["error"]
        assert "exit_plan_mode" in out["guidance"]

    def test_the_refusal_says_that_reading_a_result_is_NOT_gated(self):
        out = toolkit.search_design(
            {"kpi": "specific_heating_demand", "limit": 15.0},
            {"file_path": "x.xlsx", "owner": "o", "plan_mode_on": True})
        assert "already running or finished is NOT gated" in out["guidance"]

    def test_reporting_a_RUNNING_search_is_not_gated(self, monkeypatch):
        """The half that was broken. Plan mode must not refuse a call that reads."""
        from app import conversations, jobs_runner
        monkeypatch.setattr(jobs_runner, "content_key", lambda p: "k1")
        monkeypatch.setattr(conversations, "list_jobs", lambda owner, limit=200: [
            {"id": "j1", "name": jobs_runner.JOB_DESIGN_SEARCH,
             "status": conversations.JOB_RUNNING,
             "args": {"content_key": "k1", "kpi": "specific_heating_demand",
                      "limit": 15.0}}])
        out = toolkit.search_design(
            {"kpi": "specific_heating_demand", "limit": 15.0},
            {"file_path": "x.xlsx", "owner": "o", "plan_mode_on": True})
        assert out["data"]["state"] == "running", out
        assert "disclaimer" in out["data"]


class TestAFailedSearchIsNotADoneOne:
    """It shipped as `state: "done"` with an empty `result` — which the card maps
    to a green pass chip and the model's own instruction reads as "report the
    outcome". There is no outcome."""

    @pytest.fixture()
    def _failed(self, monkeypatch):
        from app import conversations, jobs_runner
        monkeypatch.setattr(jobs_runner, "content_key", lambda p: "k1")
        monkeypatch.setattr(conversations, "list_jobs", lambda owner, limit=200: [
            {"id": "j9", "name": jobs_runner.JOB_DESIGN_SEARCH,
             "status": conversations.JOB_FAILED,
             "exit_detail": "LibreOffice did not answer",
             "args": {"content_key": "k1", "kpi": "specific_heating_demand",
                      "limit": 15.0}}])
        return toolkit.search_design(
            {"kpi": "specific_heating_demand", "limit": 15.0},
            {"file_path": "x.xlsx", "owner": "o"})

    def test_it_reports_its_own_state(self, _failed):
        assert _failed["data"]["state"] == "failed", _failed["data"]

    def test_it_carries_the_disclaimer_like_every_other_branch(self, _failed):
        assert _failed["data"]["disclaimer"]

    def test_it_names_why_and_carries_no_result_field_to_be_mistaken_for_one(self, _failed):
        assert "LibreOffice did not answer" in _failed["data"]["note"]
        assert not _failed["data"].get("result")

    def test_what_the_model_reads_says_the_search_did_not_finish(self, _failed):
        """The render is the only part of this the model ever sees. As `done` with
        an empty result it read "design search finished —" with nothing after the
        dash: a finished search reporting nothing, which invites a guess."""
        from app.tool_specs.change_eval import _render_search_design
        line = _render_search_design(
            {"kpi": "specific_heating_demand", "limit": 15.0}, _failed["data"])
        assert "DID NOT FINISH" in line
        assert "report no figure" in line


class TestTheIdIsUsedWhereItMatters:
    """The helper was tested; the CALL SITES were not.

    A pure-function test proves the arithmetic and nothing about whether anyone
    does the arithmetic — which is this repository's own most common defect shape,
    the mechanism finished on both sides that nothing calls. These drive the real
    executor with two allowlisted project files and assert the id that comes back.
    """

    @pytest.fixture()
    def _two_books(self, tmp_path, monkeypatch):
        from app import fs_policy, phpp_bridge, phpp_graph_eval as pge

        # LIBREOFFICE IS STUBBED, and that is the point of the test rather than a
        # convenience. `evaluate_change` refuses before dispatch when soffice is
        # absent — correctly, since this platform will not show an approximated
        # KPI in place of an exact one — so without this the test measured whether
        # the machine has LibreOffice installed. It passed on a dev box and in the
        # container, and failed on CI, where `*.xlsx` and soffice are both absent
        # by design. What is under test is which FILE ID a measurement reports,
        # and that is decided long before any recalculation runs.
        monkeypatch.setattr(phpp_bridge, "soffice_available", lambda: True)
        a, b = "a" * 32, "b" * 32
        up = tmp_path / "up"
        up.mkdir()
        primary = up / f"{a}_primary.xlsx"
        other = up / f"{b}_other.xlsx"
        for p in (primary, other):
            p.write_bytes(b"PK\x03\x04x")
        # The fence's allowlist is every `project_files` entry, so naming the
        # second workbook is a PERMITTED call — which is exactly when the turn's
        # id and the opened file diverge.
        monkeypatch.setattr(fs_policy, "resolve_workbook_arg",
                            lambda args, ctx: str(args.get("file_path")
                                                  or ctx.get("file_path")))
        monkeypatch.setattr(
            pge, "evaluate_design",
            lambda path, changes, **kw: {
                "recalc": {"status": "exact"}, "applied": list(changes),
                "exact_outputs": {"specific_heating_demand": 20.0},
                "baseline_outputs": {"specific_heating_demand": 21.0},
                "deltas": {"specific_heating_demand": -1.0},
                "writes": {}, "not_writable": [], "verification": {"status": "verified"}})
        ctx = {"file_id": a, "file_path": str(primary),
               "project_files": [str(primary), str(other)], "owner": "o"}
        return ctx, str(other), a, b

    def test_evaluate_change_reports_the_file_it_OPENED(self, _two_books):
        """Measured before the fix: naming the second workbook opened `bbbb…` and
        returned `file_id: aaaa…` with `error: None`. `SaveWorkbook` POSTs that id
        to `/files/{id}/artefact`, so the reader would have been handed the PRIMARY
        workbook rewritten with a change set measured on a DIFFERENT building."""
        ctx, other, a, b = _two_books
        out = toolkit.evaluate_change(
            {"changes": {"n50": 0.4}, "file_path": other}, dict(ctx))
        assert not out.get("error"), out
        assert out["data"]["file_id"] == b, (
            "the id must follow the workbook the recalculation actually ran on")

    def test_it_still_reports_the_primary_when_that_is_what_was_opened(self, _two_books):
        ctx, _other, a, _b = _two_books
        out = toolkit.evaluate_change({"changes": {"n50": 0.4}}, dict(ctx))
        assert out["data"]["file_id"] == a

    def test_the_id_is_at_the_END_of_the_payload(self):
        """`brain._summarise` builds the collapsed activity line from the first
        four qualifying scalars in INSERTION ORDER. A 32-hex id qualifies, so
        first-position put a raw upload id where the effect belongs."""
        import inspect
        src = inspect.getsource(toolkit.evaluate_change)
        body = src[src.index("result_payload = {"):]
        assert body.index('"exact_outputs"') < body.index('"file_id"'), (
            "the measurement comes first; the id is bookkeeping")


# ===========================================================================
# O3 at the tool boundary: a `computed` ref's inputs must be OPENABLE in the
# result that publishes it.
#
# All four branches of `search_design` minted a computed ref whose single input
# was `cell_ref("workbook", label="source workbook")` — constructed inside the
# `inputs=` list and never published, so the id named nothing and could never
# be resolved by `evidence.unresolved_computed_inputs`, by `/ops/turns`, or by a
# reviewer opening `ledger_json` a week later.
#
# It fired on EVERY call, and that is what made it worth fixing first: the
# boundary counter in `main._check_citation_invariant` cannot distinguish a real
# fabrication from ordinary operation while ordinary operation trips it.
# ===========================================================================


class TestNoBranchClaimsProvenanceItCannotPublish:
    """Every branch here reports on WORK, not on a measurement.

    Three carried a job id and the fourth carried the KPI's *name* as the
    "value" of a derived number. None is a figure about the building, so none
    has anything to cite — and `evidence.result(data, ())` is a first-class
    shape in the toolkit (`remember`, `read_result`), not a degraded one.
    """

    @staticmethod
    def _faults(out: dict) -> list[dict]:
        """The documented check, run on exactly what the tool published."""
        from app.evidence import unresolved_computed_inputs
        return unresolved_computed_inputs(out["evidence"])

    @pytest.fixture()
    def _jobs(self, monkeypatch):
        from app import conversations, jobs_runner
        monkeypatch.setattr(jobs_runner, "content_key", lambda p: "k1")

        def _with(rows):
            monkeypatch.setattr(conversations, "list_jobs",
                                lambda owner, limit=200: rows)
        return _with

    def _row(self, status, **extra):
        from app import jobs_runner
        return {"id": "j1", "name": jobs_runner.JOB_DESIGN_SEARCH, "status": status,
                "args": {"content_key": "k1", "kpi": "specific_heating_demand",
                         "limit": 15.0}, **extra}

    def _call(self):
        return toolkit.search_design(
            {"kpi": "specific_heating_demand", "limit": 15.0},
            {"file_path": "x.xlsx", "owner": "o"})

    def test_a_running_search_cites_nothing_that_cannot_be_opened(self, _jobs):
        from app import conversations
        _jobs([self._row(conversations.JOB_RUNNING)])

        out = self._call()

        assert out["data"]["state"] == "running"
        assert self._faults(out) == [], (
            "a handle on work in progress is not a derived number")
        # The fact itself is not lost — it moved to where it can be read.
        assert out["data"]["job_id"] == "j1"

    def test_a_failed_search_cites_nothing_that_cannot_be_opened(self, _jobs):
        from app import conversations
        _jobs([self._row(conversations.JOB_FAILED,
                         exit_detail="LibreOffice did not answer")])

        out = self._call()

        assert out["data"]["state"] == "failed"
        assert self._faults(out) == []
        assert "LibreOffice did not answer" in out["data"]["note"]

    def test_a_finished_search_cites_nothing_that_cannot_be_opened(self, _jobs,
                                                                   monkeypatch):
        """The branch that carries real numbers, and still mints no ref.

        The recalculations happened INSIDE the job. Minting a `computed` ref
        here would be this layer vouching for numbers it did not produce, and
        the ref it used to mint carried `value=kpi` — the KPI's name, not a
        figure — so an answer citing it beside a number was citing a string.
        """
        from app import conversations, jobs_runner
        _jobs([self._row(conversations.JOB_DONE)])
        monkeypatch.setattr(jobs_runner, "job_output",
                            lambda jid, owner=None: {"winner": {"n50": 0.4}})

        out = self._call()

        assert out["data"]["state"] == "done"
        assert self._faults(out) == []
        assert out["data"]["result"] == {"winner": {"n50": 0.4}}
        assert "evaluate_change" in out["data"]["note"], (
            "the model has to be told where a citable id for these figures comes "
            "from, or it will quote them uncited")

    def test_a_started_search_cites_nothing_that_cannot_be_opened(self, _jobs,
                                                                  monkeypatch):
        from app import jobs_runner
        _jobs([])
        monkeypatch.setattr(jobs_runner, "submit_design_search",
                            lambda *a, **k: {"id": "j7"})

        out = self._call()

        assert out["data"]["state"] == "started"
        assert self._faults(out) == []
        assert out["data"]["job_id"] == "j7"
