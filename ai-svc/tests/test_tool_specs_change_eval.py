"""Golden payloads for the change-and-eval group — the tools Wave 2 exists for.

Every payload below is shaped on something this repository RAN. The figures in
the ``evaluate_change`` golden are CLAUDE.md's recorded certified-glazing swap on
the EN V10.6 reference workbook (baselines 80.9877408 / 31.491265162 /
119.421716593; deltas −9.08 / −1.36 / −11.98 / +0.51 pp); the partial-write
golden is the recorded ``Variants!G614`` frame case, where a slot that breaks the
model hid a real −22.3 kWh/(m²a) for three tests; the sweep golden is the two-row
shape ``toolkit.sweep_changes`` returns, one measured variant and one that was
never written. ``after`` values that are not themselves on record are fixture
arithmetic written out by hand, and nothing here depends on them being engine
output — what is asserted is that the render carries them through UNCHANGED.

What each test proves, and why it is worth a test:

* **the render is pure and byte-stable** — ``assert_render_matches`` renders three
  times, on the same objects and on independently-built equal ones, and checks
  neither ``args`` nor ``value`` was mutated (key order included);
* **the payload satisfies the tool's own schema** — a golden that violates the
  contract it demonstrates proves nothing;
* **no figure is rounded, reformatted or computed** — every engine number in the
  payload appears in the render exactly as ``number_text`` writes it, and the
  rounded forms do not appear at all;
* **the irreplaceable material is at the FRONT** — so that when a byte budget
  trims from the tail it loses the option list and not the after-values. That is
  the whole thesis of this wave, and it is measured here against
  ``settings.BRAIN_TOOL_PAYLOAD_CHARS_RECALC``.
"""
from __future__ import annotations

import copy
import json
import pathlib
import re

import pytest

from app import events, tool_spec
from app.settings import settings
from app.tool_spec import (assert_conforms, assert_pure_continuation,
                           assert_pure_render,
                           assert_render_matches, check_continuation, check_schema,
                           continuation_for, number_text, presentation_meta_for,
                           render_output, validate)
from app.tool_specs import change_eval

# The package import is what registers the specs; every test below asks the live
# registry, so a spec that stops being registered fails here rather than silently
# leaving its tool uncontracted.
tool_spec.load_specs()


def _spec(name: str):
    spec = tool_spec.get(name)
    assert spec is not None, f"{name} has no registered ToolSpec"
    return spec


GLAZING = "95ud-Quadruple low-E glazing 12mm Krypton"
DISCLAIMER = ("Design-stage estimate from the uploaded workbook — not a Passive "
              "House certification.")
METHOD = "LibreOffice recalculation of the user's own PHPP workbook"

#: ``toolkit.LIMITS_SOURCE``, spelled out for the same reason ``DISCLAIMER`` is:
#: the sentence that stops a workbook cell being cited as the ORIGIN of a BODYE
#: criterion is load-bearing, so an edit to it fails a golden rather than
#: passing silently through a reference.
LIMITS_SOURCE = (
    "`limit_source: bodye_constant` rows use a Passive House Classic figure this "
    "platform applies only because the workbook states none for that KPI — that "
    "figure is NOT from the user's workbook. `limit_source: workbook` rows ARE "
    "read from THIS file's own criteria tables (Verification!AL:BT, PHPP's copy "
    "of the BODYE matrix; see check_compliance's `standard` argument) — real cells, "
    "but still not the origin of the standard's TEXT. Either way, call "
    "search_knowledge to learn what a limit means or why — only that lane can "
    "cite the standard.")


# ── evaluate_change: the recorded certified-glazing swap ─────────────────────

EVAL_ARGS = {"changes": {"glazing_component": GLAZING}}

EVAL_VALUE = {
    "exact_outputs": {
        "specific_heating_demand_kwh_m2": 71.9077408,
        "heating_load_w_m2": 30.131265162,
        "per_demand_kwh_m2a": 107.441716593,
        "overheating_frequency_pct": 2.11,
        "treated_floor_area": 189.42,
    },
    "baseline_outputs": {
        "specific_heating_demand_kwh_m2": 80.9877408,
        "heating_load_w_m2": 31.491265162,
        "per_demand_kwh_m2a": 119.421716593,
        "overheating_frequency_pct": 1.6,
        "treated_floor_area": 189.42,
    },
    # `evaluate_designs` records a delta only for a KPI that MOVED, so the floor
    # area legitimately has none — and the render must not report that as
    # "unchanged", which is a different claim.
    "deltas": {
        "specific_heating_demand_kwh_m2": -9.08,
        "heating_load_w_m2": -1.36,
        "per_demand_kwh_m2a": -11.98,
        "overheating_frequency_pct": 0.51,
    },
    "applied": ["glazing_component"],
    "partial_write": {},
    "write_details": {
        "glazing_component": (
            "4 cell(s) set to '95ud-Quadruple low-E glazing 12mm Krypton' "
            "(validated against Windows!Glasliste): Variants!G605, Variants!G614, "
            "Variants!G623, Variants!G632"),
    },
    "rescued": None,
    "slot_diagnosis": None,
    "not_writable": [],
    "effect": None,
    "verdicts": {
        "file": {"standard": "30-BODYE Low Energy Building",
                 "criteria": [
                     {"criterion": "specific_heating_demand", "value": 71.9077408,
                      "limit": 30, "verdict": "fail"},
                     {"criterion": "airtightness_n50", "value": 0.6, "limit": 1,
                      "verdict": "pass"},
                     {"criterion": "per_demand", "value": 107.441716593, "limit": 75,
                      "verdict": "fail"}]},
        "passive_house": {"criteria": [
            {"criterion": "specific_heating_demand", "value": 71.9077408, "limit": 15,
             "verdict": "fail", "alt_limit": 10, "alt_verdict": "fail"},
            {"criterion": "overheating_frequency", "value": 2.11, "limit": 10,
             "verdict": "pass"}]},
        "enerphit": {"criteria": [
            {"criterion": "specific_heating_demand", "value": 71.9077408, "limit": 25,
             "verdict": "fail"}]},
        "enerphit_component": {
            "criteria": [{"criterion": "per_demand", "value": 107.441716593,
                          "limit": 75, "verdict": "fail",
                          "limit_exactness": "rounded"}],
            # PHPP's own "-" marker: no criterion applies under this method.
            "component": [{"criterion": "windows_uw_installed_vertical",
                           "value": 1.401, "limit": 0.85, "verdict": "fail"},
                          {"criterion": "roof_u", "value": "-", "limit": "-",
                           "verdict": "-"}]},
    },
    "element_u": {
        "windows": {
            "unit": "W/(m²K)",
            "levers": ["glazing_component"],
            "applied": ["glazing_component"],
            "cell": "Verification!I72",
            "before": 1.401,
            "after": 1.106,
            "planes": [{"plane": "vertical", "named_range": "Output_Uw_vertikal",
                        "cell": "Verification!I72",
                        "label": "Windows/Entrance doors (UW/D,installed)",
                        "before": 1.401, "after": 1.106}],
            "note": ('PHPP\'s own mean installed Uw for the vertical window plane '
                     '(Output_Uw_vertikal); this workbook labels that row '
                     '"Windows/Entrance doors (UW/D,installed)" — read the label '
                     'literally, it names the population the mean covers'),
        },
    },
    "verification": {"status": "verified", "kpis_checked": 6,
                     "means": "recalculating the unmodified workbook reproduces the "
                              "values Excel cached in it"},
    "method": METHOD,
    "disclaimer": DISCLAIMER,
}

EVAL_TEXT = "\n".join([
    'Design-stage estimate from the uploaded workbook — not a Passive House certification.',
    "recalc: verified (6 baseline KPI(s) checked) — LibreOffice recalculation of the user's own PHPP workbook",
    'KPIs after the change, read from the recalculated copy:',
    '  specific_heating_demand_kwh_m2 = 71.9077408  [baseline 80.9877408, delta -9.08]',
    '  heating_load_w_m2 = 30.131265162  [baseline 31.491265162, delta -1.36]',
    '  per_demand_kwh_m2a = 107.441716593  [baseline 119.421716593, delta -11.98]',
    '  overheating_frequency_pct = 2.11  [baseline 1.6, delta 0.51]',
    '  treated_floor_area = 189.42  [baseline 189.42, no delta reported]',
    'Cite each before, after and delta using its own scalar evidence ref. An after-value ref does not support a delta. Do not invent percentages.',
    'applied: glazing_component=95ud-Quadruple low-E glazing 12mm Krypton',
    'write details — what each lever physically wrote:',
    "  glazing_component: 4 cell(s) set to '95ud-Quadruple low-E glazing 12mm Krypton' (validated against Windows!Glasliste): Variants!G605, Variants!G614, Variants!G623, Variants!G632",
    "verdicts, from this recalculated copy's own criteria cells (not a certification):",
    '  file [30-BODYE Low Energy Building]: specific_heating_demand 71.9077408 vs 30 -> fail; airtightness_n50 0.6 vs 1 -> pass; per_demand 107.441716593 vs 75 -> fail',
    '  passive_house: specific_heating_demand 71.9077408 vs 15 -> fail |alt 10 -> fail; overheating_frequency 2.11 vs 10 -> pass',
    '  enerphit: specific_heating_demand 71.9077408 vs 25 -> fail',
    '  enerphit_component: per_demand 107.441716593 vs 75 (rounded) -> fail',
    '  enerphit_component [component method]: windows_uw_installed_vertical 1.401 vs 0.85 -> fail; roof_u - vs - -> -',
    'element U-values, from the recalculated copy:',
    '  windows: Verification!I72 1.401 -> 1.106 W/(m²K) — applied: glazing_component',
    '    note: PHPP\'s own mean installed Uw for the vertical window plane (Output_Uw_vertikal); this workbook labels that row "Windows/Entrance doors (UW/D,installed)" — read the label literally, it names the population the mean covers',
])


# ── evaluate_change: nothing was written, the honest terminal state ──────────

NO_CHANGE_ARGS = {"changes": {"window_uw": 0.7}}

NO_CHANGE_VALUE = {
    "applied": [],
    "not_writable": [{"lever": "window_uw",
                      "action": "PHPP derives Uw from the certified glazing and frame "
                                "chosen per window type; use glazing_component."}],
    "levers_available": [
        {"lever": "glazing_component", "writable": True, "kind": "component",
         "value_type": "component_name",
         "action": "pick a certified glazing from this workbook's own list",
         "option_list": "Glasliste", "get_values_from": "list_component_options"},
        {"lever": "n50", "writable": True, "kind": "scalar", "value_type": "number",
         "action": "set the pressurisation test result"},
        {"lever": "window_uw", "writable": False, "kind": "not_an_input",
         "value_type": "number", "action": "derived by PHPP, not a cell anyone writes",
         "instead": "glazing_component"},
        # `writable: null` is "the graph-derived catalogue was unavailable" —
        # cannot judge, which must never be printed as "no".
        {"lever": "climate_dataset", "writable": None, "kind": "climate",
         "value_type": "number", "action": "pick a station"},
    ],
    "exact_outputs": {},
    "baseline_outputs": {},
    "deltas": {},
    "effect": ("No changes were written into the workbook, so nothing was recalculated "
               "and no KPI values are reported. Not writable: window_uw: PHPP derives "
               "Uw from the certified glazing and frame chosen per window type; use "
               "glazing_component."),
    "verification": {"status": "no_changes_applied"},
    "method": METHOD + " — not performed, because no given lever could be written",
    "disclaimer": DISCLAIMER,
}


# ── evaluate_change: the recorded G614 partial write and its rescue ──────────

PARTIAL_ARGS = {"changes": {"window_frame_component": "09ud-Enersign"}}

PARTIAL_VALUE = {
    "exact_outputs": {"specific_heating_demand_kwh_m2": 58.6877408},
    "baseline_outputs": {"specific_heating_demand_kwh_m2": 80.9877408},
    "deltas": {"specific_heating_demand_kwh_m2": -22.3},
    "applied": ["window_frame_component"],
    "partial_write": {"window_frame_component": {
        "written": ["Variants!G605", "Variants!G623", "Variants!G632"],
        "skipped": [{"coord": "Variants!G614", "current": "F",
                     "why": "writing this slot breaks the model — proven on this "
                            "workbook"}],
        "note": ("window_frame_component written to 3 of 4 slot(s); the skipped "
                 "slot(s) keep their current component — the measurement covers the "
                 "written slots only")}},
    "write_details": {"window_frame_component": "3 cell(s) set to '09ud-Enersign'"},
    "rescued": ("the first write broke the model; Variants!G614 was proven to be the "
                "slot that does it and was left unchanged — this is the measurement of "
                "the change on the remaining slots"),
    "slot_diagnosis": {
        "lever": "window_frame_component",
        "breaking": ["Variants!G614"],
        "per_slot": {
            "Variants!G605": {"status": "exact", "current": "01ud-Flora",
                              "deltas": {"specific_heating_demand_kwh_m2": -18.757}},
            "Variants!G614": {"status": "broken", "current": "F",
                              "broken_kpis": ["specific_heating_demand_kwh_m2"]},
        }},
    "not_writable": [],
    "effect": None,
    "element_u": {},
    "verification": {"status": "verified", "kpis_checked": 6,
                     "means": "recalculating the unmodified workbook reproduces the "
                              "values Excel cached in it"},
    "method": METHOD,
    "disclaimer": DISCLAIMER,
}


# ── sweep_changes: one measured variant, one that was never written ──────────

SWEEP_ARGS = {"variants": [{"roof_insulation_thickness_mm": 500}, {"n50": 0.4}]}

SWEEP_VALUE = {
    "variant_count": 2,
    "results": [
        {"changes": {"roof_insulation_thickness_mm": 500},
         "applied": ["roof_insulation_thickness_mm"],
         "not_writable": [],
         "recalc_status": "exact",
         # CLAUDE.md: +150 mm of roof insulation measures −9.5 kWh/(m²a) on the
         # reference workbook.
         "deltas": {"specific_heating_demand_kwh_m2": -9.5,
                    "heating_load_w_m2": -1.98},
         "after": {"specific_heating_demand_kwh_m2": 71.4877408,
                   "heating_load_w_m2": 29.511265162},
         "write_details": {"roof_insulation_thickness_mm":
                           "Roof TBC (Variants!G377): 350 → 500 mm"},
         "effect": None,
         "verdicts": {
             "passive_house": {"criteria": [
                 {"criterion": "specific_heating_demand", "value": 71.4877408,
                  "limit": 15, "verdict": "fail"},
                 {"criterion": "overheating_frequency", "value": 1.6, "limit": 10,
                  "verdict": "pass"}]}},
         "element_u": {"roof": {"cell": "U-values!R109", "before": 0.2877,
                                "after": 0.1366, "unit": "W/(m²K)",
                                "levers": ["roof_insulation_thickness_mm"],
                                "applied": ["roof_insulation_thickness_mm"],
                                "assemblies": [],
                                "before_source": "the recalculated baseline"}}},
        # `applied: []` — the file itself refutes this lever (the net air volume
        # is 0, so the infiltration term is switched off). A row with no effect
        # is a result, not an absence, and its reason has to travel with it.
        {"changes": {"n50": 0.4},
         "applied": [],
         "not_writable": [{"lever": "n50",
                           "action": "the net air volume is 0 in this workbook, so the "
                                     "infiltration term is switched off"}],
         "recalc_status": "exact",
         "deltas": {},
         "after": {},
         "write_details": {},
         "effect": ("no KPI changed: the written cells do not reach any KPI in this "
                    "workbook's formulas")},
    ],
    "ranked_by": "absolute change in specific heating demand",
    "note": ("Every row is an EXACT recalculation against one verification gate — "
             "these are measured numbers, not estimates. Each row's `after` holds the "
             "KPI values of the recalculated copy and they are citable (`... after "
             "variant N` refs): report the design after a change from them, never by "
             "adding a delta to the baseline yourself. A row with `applied: []` was "
             "not written at all; read its `not_writable` before reporting it as "
             "having no effect."),
    "disclaimer": DISCLAIMER,
}

SWEEP_TEXT = "\n".join([
    'Design-stage estimate from the uploaded workbook — not a Passive House certification.',
    'sweep_changes: 2 variant(s) measured, ranked by absolute change in specific heating demand',
    "Every row is an EXACT recalculation against one verification gate — these are measured numbers, not estimates. Each row's `after` holds the KPI values of the recalculated copy and they are citable (`... after variant N` refs): report the design after a change from them, never by adding a delta to the baseline yourself. A row with `applied: []` was not written at all; read its `not_writable` before reporting it as having no effect.",
    'variant 1: roof_insulation_thickness_mm=500',
    '  recalc: exact',
    '  KPIs after this variant, from its own recalculated copy:',
    '    specific_heating_demand_kwh_m2 = 71.4877408  [delta -9.5]',
    '    heating_load_w_m2 = 29.511265162  [delta -1.98]',
    '  applied: roof_insulation_thickness_mm',
    '  write details — what each lever physically wrote:',
    '    roof_insulation_thickness_mm: Roof TBC (Variants!G377): 350 → 500 mm',
    "  verdicts: 1 failing criterion/criteria of 2 — call evaluate_change with this variant's own changes for the full table",
    '    passive_house specific_heating_demand 71.4877408 vs 15 -> fail',
    '  element U-values:',
    '    roof: U-values!R109 0.2877 -> 0.1366 W/(m²K) — applied: roof_insulation_thickness_mm',
    'variant 2: n50=0.4',
    '  recalc: exact',
    "  effect: no KPI changed: the written cells do not reach any KPI in this workbook's formulas",
    '  applied: nothing',
    '  not written:',
    '    n50: the net air volume is 0 in this workbook, so the infiltration term is switched off',
])


# ── change_plan ──────────────────────────────────────────────────────────────

PLAN_ARGS = {"intent": "better glazing"}

PLAN_VALUE = {
    "note": ("A PHPP U-value is computed, not written. Steps carrying a `lever` can be "
             "executed here: pass that lever to evaluate_change for the recalculated "
             "number."),
    "intent": "better glazing",
    "direction": "decrease",
    "lever": "glazing_component",
    "step_count": 2,
    "executable_levers": ["glazing_component"],
    "levers_available": [],
    "notes": ["this lever is a component selection"],
    "steps": [
        {"action": "pick a better certified glazing for window type 1",
         "write_at": "Variants!G605", "writable": True,
         "mechanism": "component_selection", "quantity": "glazing",
         "verb": "replace", "current_value": "88ud-Triple low-E",
         "shown_at": "Windows!P23", "lever": "glazing_component",
         "write_via": "evaluate_change",
         "options": {"option_count": 84, "usable_count": 61,
                     "some_values": ["88ud-Triple low-E", GLAZING,
                                     "07ud-Double low-E", "11ud-Triple krypton",
                                     "12ud-Triple argon"],
                     "all_values_from": "list_component_options",
                     "source": "Windows!Glasliste"},
         "context": {"assembly": "W-1"},
         "editable": "input", "protection": "enforced"},
        {"action": "raise the frame quality", "write_at": "Variants!G614",
         "writable": True, "mechanism": "component_selection", "quantity": "frame",
         "lever": "window_frame_component", "write_via": "evaluate_change",
         "current_value": "01ud-Flora"},
    ],
    "blocked": [
        {"action": "lower the displayed window U-value", "writable": False,
         "quantity": "u_value", "mechanism": "formula",
         "refusal": "Windows!R23 holds a formula — PHPP computes Uw from the glazing "
                    "and frame records",
         "driven_by": ["Windows!P23", "Windows!Q23"],
         "change_instead": [
             {"coordinate": "Variants!G605", "label": "glazing pick",
              "value": "88ud-Triple low-E",
              "why": "the certified glazing this window type uses"}],
         "editable": "locked", "protection": "declared_only"},
    ],
}

PLAN_TEXT = "\n".join([
    'A PHPP U-value is computed, not written. Steps carrying a `lever` can be executed here: pass that lever to evaluate_change for the recalculated number.',
    'intent: better glazing — direction decrease — matched lever: glazing_component',
    'steps: 2; executable here: glazing_component',
    'change_plan writes nothing and recalculates nothing — no KPI effect may be claimed from it.',
    '  note: this lever is a component selection',
    'steps:',
    '  pick a better certified glazing for window type 1',
    '    write at Variants!G605 (shown at Windows!P23), currently 88ud-Triple low-E',
    '    lever: glazing_component (pass it to evaluate_change)',
    '    mechanism: component_selection',
    '    legal values: 61 usable of 84 — e.g. 88ud-Triple low-E; 95ud-Quadruple low-E glazing 12mm Krypton; 07ud-Double low-E; 11ud-Triple krypton (all of them: list_component_options)',
    '  raise the frame quality',
    '    write at Variants!G614, currently 01ud-Flora',
    '    lever: window_frame_component (pass it to evaluate_change)',
    '    mechanism: component_selection',
    'blocked (not directly writable — read `change instead`):',
    '  lower the displayed window U-value',
    '    mechanism: formula',
    '    REFUSED: Windows!R23 holds a formula — PHPP computes Uw from the glazing and frame records',
    '    change instead: Variants!G605 (glazing pick) = 88ud-Triple low-E — the certified glazing this window type uses',
    '    driven by: Windows!P23, Windows!Q23',
])


# ── find_levers ──────────────────────────────────────────────────────────────

def test_sweep_operational_codes_are_part_of_the_output_contract():
    value = copy.deepcopy(SWEEP_VALUE)
    for row in value["results"]:
        row["recalc_code"] = "RECALC_PROCESS_FAILED"
        row["recalc_reason"] = "worker process exited"
    assert validate(_spec("sweep_changes"), value) == []


LEVERS_ARGS = {"kpi": "specific_heating_demand"}

LEVERS_VALUE = {
    "note": ("`levers` are the changes this platform can WRITE and recalculate on this "
             "workbook — use `evaluate_change` with one of these names. `also_in_cone` "
             "influences the KPI but cannot be written here. 1 lever(s) carry "
             "`reaches_kpi: false` (wall_u): no route to this KPI is visible THROUGH "
             "FORMULA EDGES in this workbook's compiled graph. Only evaluate_change "
             "can settle it."),
    "blocked_by_dormant_terms": [
        {"coordinate": "Ventilation!M23", "label": "net air volume",
         "condition": "IF(Ventilation!M23=0,\"\",...)",
         "switched_off_by": ["Ventilation!M23"]},
    ],
    "target": "Verification!I36",
    "kpi": "specific_heating_demand",
    "lever_count": 3,
    "levers": [
        {"lever": "n50", "coordinate": "Verification!I43", "cell_count": 1,
         "kind": "scalar", "writable_by_platform": "n50", "reaches_kpi": False,
         "reached_via": "blocked_by_dormant_term",
         "takes": "a number (e.g. n50 in 1/h)", "value": 0.6},
        # The u_value rows carry a POINTER, not a number: the raw first cell is a
        # thickness (wall_u = 100 on the reference workbook), and printing it as
        # a U-value is exactly the trap `toolkit` removed.
        {"lever": "wall_u", "coordinate": "U-values!R55", "cell_count": 6,
         "kind": "u_value", "writable_by_platform": "wall_u", "reaches_kpi": False,
         "reached_via": "collapsed_table_impact",
         "takes": "a TARGET U-value in W/(m²K), e.g. 0.15 — the insulation thickness "
                  "is solved and written to reach it (λ unchanged) and the write "
                  "reports the mm; NOT a λ (0.022 here would model ~1.5 m of "
                  "insulation)",
         "current": "see change_plan — names the insulation layer and its current λ"},
        {"lever": "glazing_component", "coordinate": "Variants!G605", "cell_count": 4,
         "kind": "component", "writable_by_platform": "glazing_component",
         "reaches_kpi": True, "reached_via": "collapsed_table_impact",
         "takes": "a component NAME taken verbatim from list_component_options",
         "value": "88ud-Triple low-E"},
    ],
    "also_in_cone": [
        {"coordinate": "Verification!I35", "label": "Energy Reference Floor Area",
         "named_range": "Output_EBF", "value": 189.42, "kind": "output",
         "distance": 1},
        {"coordinate": "Areas!AC35", "label": "wall area", "value": 240.5,
         "distance": 3, "reaches_kpi": False},
    ],
    "also_in_cone_note": ("Influences this KPI but the platform cannot write it. Cells "
                          "outside this list are not in the KPI's dependency cone and "
                          "therefore cannot change it."),
}

LEVERS_TEXT = "\n".join([
    'levers for specific_heating_demand (Verification!I36): 3 writable on this workbook',
    "`levers` are the changes this platform can WRITE and recalculate on this workbook — use `evaluate_change` with one of these names. `also_in_cone` influences the KPI but cannot be written here. 1 lever(s) carry `reaches_kpi: false` (wall_u): no route to this KPI is visible THROUGH FORMULA EDGES in this workbook's compiled graph. Only evaluate_change can settle it.",
    'levers this platform can WRITE here (pass one to evaluate_change):',
    '  n50 [scalar] — reaches_kpi: false (blocked_by_dormant_term), at Verification!I43, currently 0.6',
    '  wall_u [u_value] — reaches_kpi: false (collapsed_table_impact), at U-values!R55, 6 cell(s), current: see change_plan — names the insulation layer and its current λ',
    '  glazing_component [component] — reaches this KPI, at Variants!G605, 4 cell(s), currently 88ud-Triple low-E',
    'what each kind takes as its evaluate_change value:',
    '  scalar: a number (e.g. n50 in 1/h)',
    '  u_value: a TARGET U-value in W/(m²K), e.g. 0.15 — the insulation thickness is solved and written to reach it (λ unchanged) and the write reports the mm; NOT a λ (0.022 here would model ~1.5 m of insulation)',
    '  component: a component NAME taken verbatim from list_component_options',
    'terms this workbook has switched off (every route through them is dead — recommending them would be advice the file refutes):',
    '  Ventilation!M23 (net air volume): IF(Ventilation!M23=0,"",...) — switched off by Ventilation!M23',
    "also in the KPI's dependency cone, NOT writable here:",
    "  Influences this KPI but the platform cannot write it. Cells outside this list are not in the KPI's dependency cone and therefore cannot change it.",
    '  Verification!I35 (Energy Reference Floor Area) = 189.42',
    '  Areas!AC35 (wall area) = 240.5 — reaches_kpi: false',
])


# ── propose_change: a verified recalculation that does NOT pass ──────────────
#
# CAPTURED FROM THE EXECUTOR, not composed here. The payload below is what
# `app.harness.eval_runner.propose_change` returned on 2026-09-17 with only
# LibreOffice faked — the real `toolkit.evaluate_change`, the real
# `RecalcWriter`, and the reference EN V10.6 workbook's own criteria cells
# (`tests/test_criteria_standards._base_values`) as the recalculated copy's
# `extra.after`, with `Verification!I36` patched to 12.0. So the verdict rows,
# their `limit`s and their provenance are `toolkit._verdicts_from_after`'s own,
# down to the `"-"` in the heating-LOAD row that PHPP applies no criterion to.
#
# It is the FAILING case on purpose. PER reads 119.42171659336289 against this
# file's own `AV55` = 60, and until this wave that outcome — a recalculation
# that verified, produced exact KPIs, and did not clear a criterion — came back
# as `evidence.error` with `data: None` and zero refs. The golden is now the
# shape that repair produces.

PROPOSE_ARGS = {"action": "SET_LEVER", "target": "wall_u", "value": 0.15,
                "expect_old": 0.8}

PROPOSE_VALUE = {
    "disclaimer": DISCLAIMER,
    "ok": False,
    "rule_verdict": "fail",
    "feedback": ("MEASURED, DOES NOT PASS (1 failing: passive_house:per_demand) "
                 "— applied and verified: peak_heating_load=8.0, "
                 "per_demand=119.42171659336289, specific_heating_demand=12.0."),
    "patch": {"action": "SET_LEVER", "target": "wall_u", "attr": "value",
              "value": 0.15, "expect_old": 0.8,
              "reason": "the wall is the biggest single loss term"},
    "metrics": {"specific_heating_demand": 12.0, "peak_heating_load": 8.0,
                "per_demand": 119.42171659336289},
    "verdicts": [
        {"standard": "passive_house", "rule": "specific_heating_demand",
         "verdict": "pass", "value": 12.0, "limit": 15,
         "limit_source": "workbook", "limit_exactness": "exact"},
        # PHPP applies NO criterion on this row's criterion column (`AM37` is
        # "-"); the load is Passive House's ALTERNATIVE (`AN37` = 10). Reading
        # the criterion column alone calls a passing building a failure.
        {"standard": "passive_house", "rule": "peak_heating_load",
         "verdict": "no_criterion", "value": 8.0, "limit": "-",
         "limit_source": "workbook", "limit_exactness": "exact",
         "alt_limit": 10, "alt_verdict": "pass"},
        {"standard": "passive_house", "rule": "overheating_frequency",
         "verdict": "pass", "value": 0.273972602739726, "limit": 10,
         "limit_source": "workbook", "limit_exactness": "exact"},
        {"standard": "passive_house", "rule": "humidity_frequency",
         "verdict": "pass", "value": 0.273972602739726, "limit": 20,
         "limit_source": "workbook", "limit_exactness": "exact"},
        {"standard": "passive_house", "rule": "airtightness_n50",
         "verdict": "pass", "value": 0.6, "limit": 0.6,
         "limit_source": "workbook", "limit_exactness": "exact"},
        {"standard": "passive_house", "rule": "per_demand", "verdict": "fail",
         "value": 119.42171659336289, "limit": 60,
         "limit_source": "workbook", "limit_exactness": "exact",
         "alt_limit": 75, "alt_verdict": "fail"},
    ],
    "limits_source": LIMITS_SOURCE,
    "steps": 3,
}

PROPOSE_TEXT = "\n".join([
    DISCLAIMER,
    'propose_change: ok=false, 3 step(s) of validate -> calculate -> rule-check',
    'rule check: FAIL — the recalculation VERIFIED and the metrics below are exact; at least one criterion row of the recalculated design does not meet its limit. Claim no compliance. Read the rows before calling the design non-compliant: Passive House\'s heating demand-OR-load path is two rows and this headline does not fold it.',
    'patch: SET_LEVER wall_u = 0.15 (anchored on old value 0.8)',
    'verified metrics after the patch:',
    '  specific_heating_demand = 12.0',
    '  peak_heating_load = 8.0',
    '  per_demand = 119.42171659336289',
    "rule check, from the recalculated copy's own criteria cells (not a certification):",
    '  [passive_house] specific_heating_demand: pass — 12.0 vs limit 15; limit workbook/exact',
    '  [passive_house] peak_heating_load: no_criterion — 8.0 vs limit -; limit workbook/exact; alternative limit 10 -> pass',
    '  [passive_house] overheating_frequency: pass — 0.273972602739726 vs limit 10; limit workbook/exact',
    '  [passive_house] humidity_frequency: pass — 0.273972602739726 vs limit 20; limit workbook/exact',
    '  [passive_house] airtightness_n50: pass — 0.6 vs limit 0.6; limit workbook/exact',
    '  [passive_house] per_demand: fail — 119.42171659336289 vs limit 60; limit workbook/exact; alternative limit 75 -> fail',
    LIMITS_SOURCE,
    'feedback: MEASURED, DOES NOT PASS (1 failing: passive_house:per_demand) — applied and verified: peak_heating_load=8.0, per_demand=119.42171659336289, specific_heating_demand=12.0.',
    "stated reason (the model's, not the engine's): the wall is the biggest single loss term",
])


GOLDENS = [
    ("evaluate_change", EVAL_ARGS, EVAL_VALUE, "EVAL_TEXT"),
    ("sweep_changes", SWEEP_ARGS, SWEEP_VALUE, "SWEEP_TEXT"),
    ("change_plan", PLAN_ARGS, PLAN_VALUE, "PLAN_TEXT"),
    ("find_levers", LEVERS_ARGS, LEVERS_VALUE, "LEVERS_TEXT"),
    ("propose_change", PROPOSE_ARGS, PROPOSE_VALUE, "PROPOSE_TEXT"),
]


# ── one golden-payload test per tool ─────────────────────────────────────────

@pytest.mark.parametrize("name,args,value,expected_name", GOLDENS,
                         ids=[g[0] for g in GOLDENS])
def test_golden_payload_renders_byte_for_byte(name, args, value, expected_name):
    """Conforming, pure, and byte-identical to the recorded expectation.

    ``assert_render_matches`` does the three things that make a render reviewable:
    it validates the payload against the tool's own schema, renders three times
    (twice on the same objects, once on independently-built equal ones) and proves
    neither ``args`` nor ``value`` was mutated, key order included.
    """
    assert_render_matches(_spec(name), args, value, globals()[expected_name])


@pytest.mark.parametrize("name", [g[0] for g in GOLDENS])
def test_every_output_schema_is_inside_the_validators_subset(name):
    """If this fails the golden payloads were never really checked.

    ``register`` already refuses a schema outside the subset at import time; this
    says so where a reader of the tests can see it, because a validator that
    silently ignores what it cannot read reports "no violations" for a payload it
    never looked at.
    """
    assert check_schema(_spec(name).output_schema) == []


# ── the numbers survive, unrounded and unreformatted ─────────────────────────

def _engine_numbers(value: dict, *fields: str) -> dict[str, float]:
    out = {}
    for field in fields:
        for key, val in (value.get(field) or {}).items():
            out[f"{field}.{key}"] = val
    return out


def test_every_recalculated_figure_reaches_the_model_unrounded():
    """The house rule, checked rather than asserted in prose.

    A render may re-order and omit; it may never round. The failure this guards
    is invisible in review — a rounded number still looks right — so the check is
    mechanical: every value in ``exact_outputs`` / ``baseline_outputs`` /
    ``deltas`` appears in the render exactly as ``number_text`` writes it, and its
    2-decimal form does not appear anywhere.
    """
    spec = _spec("evaluate_change")
    text = spec.render(EVAL_ARGS, EVAL_VALUE)
    figures = _engine_numbers(EVAL_VALUE, "exact_outputs", "baseline_outputs", "deltas")
    # Whole tokens, not substrings: "30.13" is a substring of the honest
    # "30.131265162", and a substring test would call the truth a lie.
    printed = set(re.findall(r"-?\d+(?:\.\d+)?", text))

    for where, val in figures.items():
        assert number_text(val) in printed, f"{where} ({val!r}) did not reach the render"
        rounded = repr(round(val, 2))
        if rounded != number_text(val):
            assert rounded not in printed, (
                f"{where} appears ROUNDED as {rounded} — a render that changes a "
                "figure the engine produced is the platform starting to lie")

    # The full-precision LibreOffice outputs CLAUDE.md records, spelled out, so a
    # future edit that starts formatting them fails on the exact strings.
    assert "80.9877408" in text and "31.491265162" in text and "119.421716593" in text


def test_a_kpi_with_no_delta_is_not_reported_as_unchanged():
    """``evaluate_designs`` records a delta only for a KPI that moved.

    "no delta reported" and "unchanged" are different claims, and only the first
    one is the engine's. The treated floor area is the case: same value on both
    sides, and no delta row.
    """
    text = _spec("evaluate_change").render(EVAL_ARGS, EVAL_VALUE)
    assert "treated_floor_area = 189.42  [baseline 189.42, no delta reported]" in text
    assert "unchanged" not in text


def test_the_render_never_subtracts_the_baseline_itself():
    """A delta comes from ``deltas`` or it is not printed.

    Test 6 (2026-08-21) did the subtraction by hand, correctly, and CLAUDE.md
    keeps the lesson: a hand sum is one slip from a wrong table. Here the engine's
    delta and the arithmetic difference disagree by construction, and the render
    must print the engine's.
    """
    value = copy.deepcopy(EVAL_VALUE)
    value["deltas"] = {"specific_heating_demand_kwh_m2": -9.08}
    value["baseline_outputs"] = {"specific_heating_demand_kwh_m2": 80.9877408}
    value["exact_outputs"] = {"specific_heating_demand_kwh_m2": 71.9077408}

    text = assert_pure_render(_spec("evaluate_change"), EVAL_ARGS, value)

    assert "delta -9.08" in text
    # 80.9877408 - 71.9077408 == 9.08 exactly in decimal but not in binary; the
    # arithmetic result is what a render that computed would print.
    assert repr(71.9077408 - 80.9877408) not in text


# ── the irreplaceable material survives, and goes first ──────────────────────

def test_the_after_values_and_the_write_details_lead_the_payload():
    """The wave's thesis, measured against the cap that evicted them twice.

    ``brain._payload_cap`` gives a recalculation
    ``settings.BRAIN_TOOL_PAYLOAD_CHARS_RECALC`` and the citable-ids block takes
    a share of it first, so the data budget in the measured worst case was about
    a third of the cap. What this asserts is the property that makes any such
    budget safe: truncating the rendered text at a third of the recalc cap still
    leaves every recalculated KPI, the verdicts and the write details intact —
    a tail trim loses the option list, never the numbers.
    """
    text = _spec("evaluate_change").render(EVAL_ARGS, EVAL_VALUE)
    head = text[:settings.BRAIN_TOOL_PAYLOAD_CHARS_RECALC // 3]

    for key, val in EVAL_VALUE["exact_outputs"].items():
        assert f"{key} = {number_text(val)}" in head
    assert "write details" in head
    assert "verdicts" in head
    assert "recalc: verified" in head


def test_a_partial_write_and_its_rescue_are_never_summarised_away():
    """A component write that left a slot alone must say which slot.

    CLAUDE.md's ``Variants!G614``: the slot breaks the model, a real
    −22.3 kWh/(m²a) hid behind it for three tests, and the measurement that is
    reported is the measurement of the OTHER three slots. A render that dropped
    ``partial_write`` would describe a partial write as a whole one.
    """
    text = assert_pure_render(_spec("evaluate_change"), PARTIAL_ARGS, PARTIAL_VALUE)

    assert validate(_spec("evaluate_change"), PARTIAL_VALUE) == []
    assert "PARTIAL WRITE" in text
    assert "NOT written: Variants!G614" in text
    assert "written: Variants!G605, Variants!G623, Variants!G632" in text
    assert "RESCUED:" in text
    assert "delta -22.3" in text
    # The per-slot control that proves it was that slot, and only that slot.
    assert "breaking Variants!G614" in text


def test_nothing_written_reports_no_kpi_and_carries_the_vocabulary():
    """The honest terminal state: no numbers, and the words for the next call.

    A refusal that does not carry the write vocabulary invites the next guess —
    the loop that spent a whole turn on ``window_u`` / ``roof_u`` / ``wall_u``.
    The catalogue survives as NAMES; the ~40 rows of ``action`` prose do not, and
    the one the caller actually asked for is in ``not_writable`` regardless.
    """
    spec = _spec("evaluate_change")
    assert validate(spec, NO_CHANGE_VALUE) == []
    text = assert_pure_render(spec, NO_CHANGE_ARGS, NO_CHANGE_VALUE)

    assert "recalc: no_changes_applied" in text
    assert "applied: nothing" in text
    assert "levers writable on THIS workbook: glazing_component, n50" in text
    assert "levers this platform knows but cannot write here: window_uw" in text
    # `writable: null` is "cannot judge", which must never be printed as "no".
    assert "could not be judged (catalogue unavailable): climate_dataset" in text
    assert "use glazing_component." in text
    # No KPI is reported, because a recalculated one would be a guess about
    # nothing. No "=" KPI line may appear.
    assert "KPIs after the change" not in text


def test_the_disclaimer_survives_a_cap_that_actually_fires():
    """It is never conditional, and it is the FIRST line — not the last.

    This test used to be called ``..._is_the_last_line_of_every_recalc_render``
    and it asserted exactly that. The name was the defect. ``brain._fit_text``
    truncates from the END, and these are the two tools that return
    recalculated KPIs, so the tail is the one place a certification disclaimer
    must not be: measured at the production 9,000-char recalc cap, the sweep
    render came out 8,982 chars with the disclaimer GONE, and gone again at
    6,000 / 4,000 / 3,000. It sat at 97.4% and 97.8% of the two renders; the
    other four spec groups put it first, and ``tool_specs/compliance.py`` had
    written down the reason — the failure mode is truncation, and truncation
    eats tails.

    So the invariant is not a position, it is survival, and the position is how
    it is bought. Both are asserted here, against the real ``_fit_text`` and at
    a cap that genuinely bites.
    """
    from app import brain

    cases = [(_spec("evaluate_change"), EVAL_ARGS, EVAL_VALUE),
             (_spec("evaluate_change"), NO_CHANGE_ARGS, NO_CHANGE_VALUE),
             (_spec("evaluate_change"), PARTIAL_ARGS, PARTIAL_VALUE),
             (_spec("sweep_changes"), SWEEP_ARGS, SWEEP_VALUE)]
    for spec, args, value in cases:
        text = spec.render(args, value)
        assert text.startswith(DISCLAIMER), spec.name
        fired = 0
        for cap in (9000, 6000, 4000, 3000, 1200, 600, 256, len(DISCLAIMER) + 1):
            # A cap above the render's length truncates nothing and would make
            # this loop pass without testing anything -- the exact way the first
            # two attempts at verifying this fix came back green in a vacuum.
            if len(text) <= cap:
                continue
            fired += 1
            cut = brain._fit_text(text, cap)
            assert len(cut) <= cap, (spec.name, cap)
            if DISCLAIMER in cut:
                continue
            # The one legitimate way out: below the width of a single line
            # `_fit_text` keeps nothing at all and returns its own notice. That
            # is not a disclaimer-less number, it is no number -- which is the
            # invariant this test actually defends. Prove the payload is gone.
            assert cut.startswith(brain.UNCUTTABLE_RENDER_NOTE[:20]), (spec.name, cap, cut[:120])
            for figure in ("71.9077408", "30.131265162", "107.441716593", "71.4877408"):
                assert figure not in cut, (spec.name, cap, figure)
        assert fired >= 2, (spec.name, "no cap in this list truncates -- the loop proved nothing")


def test_a_relabelled_building_is_the_first_thing_the_model_reads():
    """``new_build_or_retrofit`` is a certification-PATHWAY claim, not a design
    change, and the answer has to say it happened. It leads the render, before
    the recalc line, because it changes what every number under it means."""
    value = copy.deepcopy(EVAL_VALUE)
    value["relabelled"] = ("This measurement re-labelled the building as a retrofit "
                           "(Verification!T9) — a certification-pathway change, not a "
                           "design change; say so in the answer.")
    text = assert_pure_render(_spec("evaluate_change"), EVAL_ARGS, value)
    lines = text.splitlines()
    # Exactly one line precedes it, and it is the disclaimer — see
    # ``test_the_disclaimer_survives_a_cap_that_actually_fires`` for why that
    # one moved to the head. What this test pins is unchanged: the relabel
    # comes before the recalc line and before every number under it.
    assert lines[0] == DISCLAIMER
    assert lines[1].startswith("RELABELLED: This measurement re-labelled the building")
    assert lines[1].split("RELABELLED")[0] == ""
    recalc = next(i for i, l in enumerate(lines) if l.startswith("recalc:"))
    first_kpi = next(i for i, l in enumerate(lines) if "specific_heating_demand" in l)
    assert 1 < recalc < first_kpi


# ── what is compressible, and is compressed ──────────────────────────────────

def test_the_lever_kind_legend_is_printed_once_not_once_per_row():
    """``_LEVER_TAKES["u_value"]`` is ~250 characters and several levers share a
    kind. Repeating it per row is what a generic budgeter would have to pay for;
    the tool knows the prose is per KIND and prints it once."""
    value = copy.deepcopy(LEVERS_VALUE)
    second = copy.deepcopy(value["levers"][1])
    second["lever"] = "roof_u"
    second["writable_by_platform"] = "roof_u"
    value["levers"].append(second)

    text = assert_pure_render(_spec("find_levers"), LEVERS_ARGS, value)

    assert text.count("a TARGET U-value in W/(m²K)") == 1
    # Both rows are still there, each naming the kind the legend explains.
    assert "wall_u [u_value]" in text and "roof_u [u_value]" in text


def test_the_cone_is_capped_but_its_completeness_claim_is_not_hidden():
    """``also_in_cone`` rows cannot be written by this platform, so they are the
    most compressible thing in the payload. The list is also a completeness claim
    ("cells outside this list cannot change it"), and a silently shortened
    completeness claim is a false one — so the count is printed."""
    value = copy.deepcopy(LEVERS_VALUE)
    value["also_in_cone"] = [{"coordinate": f"Areas!A{i}", "label": f"row {i}"}
                             for i in range(30)]

    text = assert_pure_render(_spec("find_levers"), LEVERS_ARGS, value)

    assert "(+22 more cone row(s) not shown" in text
    assert "Cells outside this list are not in the KPI's dependency cone" in text


def test_a_plan_step_previews_the_option_list_and_names_where_the_rest_lives():
    """84 certified glazings is the list that filled a keep budget in 2026-08-23.
    The plan shows enough to recognise the catalogue and names the cheap call that
    returns all of it — bounded by the tool that knows the list is spendable."""
    text = _spec("change_plan").render(PLAN_ARGS, PLAN_VALUE)

    assert "legal values: 61 usable of 84" in text
    assert "all of them: list_component_options" in text
    # Four previewed of the five the payload carries: a preview, not an inventory.
    assert "12ud-Triple argon" not in text
    assert GLAZING in text


def test_change_plan_says_out_loud_that_it_claims_no_kpi_effect():
    """It writes nothing and recalculates nothing. Only ``evaluate_change``
    produces a new number, and the plan is read by a model that must not claim
    one from it."""
    text = _spec("change_plan").render(PLAN_ARGS, PLAN_VALUE)
    assert "no KPI effect may be claimed from it" in text
    assert "lever: glazing_component (pass it to evaluate_change)" in text
    # A refused formula cell carries its reason and the input to change instead.
    assert "REFUSED: Windows!R23 holds a formula" in text
    assert "change instead: Variants!G605" in text


def test_a_sweep_variant_that_was_never_written_keeps_its_reason():
    """"This lever did nothing" and "this lever was never written" are different
    findings. The row sorts last rather than being dropped, and its
    ``not_writable`` reason travels with it."""
    text = _spec("sweep_changes").render(SWEEP_ARGS, SWEEP_VALUE)

    assert "variant 2: n50=0.4" in text
    assert "applied: nothing" in text
    assert "the net air volume is 0 in this workbook" in text


def test_a_sweep_reports_failing_criteria_and_points_at_the_full_table():
    """``sweep_changes``' own verdicts ref already says the full
    criterion-by-criterion table is only guaranteed by calling
    ``evaluate_change`` with that variant's changes (measured: with a stacked
    sweep exactly one row's ``verdicts`` survived the cap). The render says the
    same thing rather than printing four full tables per variant."""
    text = _spec("sweep_changes").render(SWEEP_ARGS, SWEEP_VALUE)

    assert "1 failing criterion/criteria of 2" in text
    assert "call evaluate_change with this variant's own changes" in text
    assert "passive_house specific_heating_demand 71.4877408 vs 15 -> fail" in text


def test_a_component_name_is_never_abbreviated_in_a_sweep_header():
    """``toolkit._changes_brief`` abbreviates values because it builds a bounded
    ref LABEL. A render is not a label: the model passes these strings back into
    the next write, and a shortened certified-component name is a name that does
    not exist."""
    value = copy.deepcopy(SWEEP_VALUE)
    value["results"][0]["changes"] = {"glazing_component": GLAZING}
    value["results"][0]["applied"] = ["glazing_component"]

    text = assert_pure_render(_spec("sweep_changes"), SWEEP_ARGS, value)

    assert f"variant 1: glazing_component={GLAZING}" in text
    assert "…" not in text


def _stacked_sweep() -> dict:
    """The recorded worst case: 3 variants x 5 levers, each with its own verdicts
    and element U-values.

    This is test 7's iteration 3 (2026-08-21) — the shape whose 33 refs serialised
    to 7,044 chars and whose ``results`` field ``brain._fit`` then dropped
    entirely, leaving the model ids with no numbers behind them. Every variant
    here carries the full 50-row criteria set (8 + 8 + 8 + 8 + 18) and the real
    ~175-character write-detail string.
    """
    changes = {
        "glazing_component": GLAZING,
        "window_frame_component": "09ud-Enersign",
        "roof_insulation_thickness_mm": 500,
        "wall_insulation_thickness_mm": 400,
        "floor_insulation_thickness_mm": 250,
    }
    detail = ("4 cell(s) set to '95ud-Quadruple low-E glazing 12mm Krypton' "
              "(validated against Windows!Glasliste): Variants!G605, Variants!G614, "
              "Variants!G623, Variants!G632")

    def criteria(n, count, verdict):
        return [{"criterion": f"criterion_{i}", "value": 25.5 + n + i / 10,
                 "limit": 15 + i, "verdict": verdict} for i in range(count)]

    def row(n):
        return {
            "changes": changes,
            "applied": list(changes),
            "not_writable": [],
            "recalc_status": "exact",
            "deltas": {"specific_heating_demand_kwh_m2": -55.49 + n,
                       "heating_load_w_m2": -17.0, "per_demand_kwh_m2a": -72.0},
            "after": {"specific_heating_demand_kwh_m2": 25.5 + n,
                      "heating_load_w_m2": 14.0 + n, "per_demand_kwh_m2a": 46.0 + n,
                      "treated_floor_area": 189.42},
            "write_details": {k: detail for k in changes},
            "effect": None,
            "verdicts": {
                "file": {"standard": "30-BODYE Low Energy Building",
                         "criteria": criteria(n, 8, "fail")},
                "passive_house": {"criteria": criteria(n, 8, "fail")},
                "enerphit": {"criteria": criteria(n, 8, "pass")},
                "enerphit_component": {"criteria": criteria(n, 8, "pass"),
                                       "component": criteria(n, 18, "pass")}},
            "element_u": {
                role: {"cell": f"U-values!R{100 + i}", "before": 0.2877,
                       "after": 0.14 - n / 100, "unit": "W/(m²K)",
                       "levers": [f"{role}_insulation_thickness_mm"],
                       "applied": [f"{role}_insulation_thickness_mm"],
                       "assemblies": [],
                       "before_source": "the recalculated baseline"}
                for i, role in enumerate(("roof", "wall", "floor"))},
        }

    return {"variant_count": 3, "results": [row(n) for n in range(3)],
            "ranked_by": "absolute change in specific heating demand",
            "note": SWEEP_VALUE["note"], "disclaimer": DISCLAIMER}


def test_the_stacked_sweep_that_lost_its_results_now_fits_the_recalc_cap():
    """Measured on this machine, 2026-08-28: 7,643 rendered characters against a
    20,285-character payload dump — 62% smaller, and inside the 9,000-character
    recalc cap ``brain._payload_cap`` applies to a sweep.

    The point is not the ratio. It is that every one of the three variants' KPI
    after-values, write details and failing criteria are in those 7,643
    characters, and the material that is NOT there is the passing rows of four
    criteria tables, which the render says how to get. That is the trade a byte
    counter could not make: it dropped ``results``.
    """
    spec = _spec("sweep_changes")
    value = _stacked_sweep()
    args = {"variants": [r["changes"] for r in value["results"]]}

    # Purity, not a byte-for-byte golden: the expected string would be 7,643
    # characters of fixture in this file, and comparing a render against its own
    # output would assert nothing at all.
    assert validate(spec, value) == []
    text = assert_pure_render(spec, args, value)
    dumped = json.dumps(value, ensure_ascii=False, default=str)

    assert len(text) <= settings.BRAIN_TOOL_PAYLOAD_CHARS_RECALC, (
        f"{len(text)} chars against a {settings.BRAIN_TOOL_PAYLOAD_CHARS_RECALC} cap")
    assert len(text) < len(dumped) * 0.7

    # Every variant kept every after-value and its write details — the two things
    # the 2026-08-23 finding lost.
    for n, row in enumerate(value["results"], 1):
        assert f"variant {n}:" in text
        for key, val in row["after"].items():
            assert f"{key} = {number_text(val)}" in text
        for lever in row["write_details"]:
            assert f"    {lever}: 4 cell(s) set to" in text


def test_verdict_rows_are_capped_per_standard_with_the_failures_kept():
    """The reference workbook produces 50 verdict rows across four standards and
    the cap prints all of them. On a larger criteria table the failures — the
    rows a "why does it still fail" answer states — are what survives, the same
    policy ``toolkit._verdict_refs`` applies to the citable refs."""
    value = copy.deepcopy(EVAL_VALUE)
    rows = [{"criterion": f"pass_row_{i}", "value": 1.0, "limit": 2.0,
             "verdict": "pass"} for i in range(40)]
    rows.append({"criterion": "the_one_that_fails", "value": 9.0, "limit": 2.0,
                 "verdict": "fail"})
    value["verdicts"]["passive_house"] = {"criteria": rows}

    text = assert_pure_render(_spec("evaluate_change"), EVAL_ARGS, value)

    assert "the_one_that_fails 9.0 vs 2.0 -> fail" in text
    assert "(+17 row(s) not shown" in text
    assert "call check_compliance" in text


# ── the render is a function, and it never costs the measurement ─────────────

@pytest.mark.parametrize("name,args,value,_expected", GOLDENS,
                         ids=[g[0] for g in GOLDENS])
def test_the_render_is_smaller_than_the_payload_it_replaces(name, args, value, _expected):
    """Every render costs fewer characters than the JSON dump it stands in for.

    This is not a style claim. The dump is what ``brain._tool_message`` sent
    before this wave and what the byte counter was budgeting; a render that cost
    more would have made the eviction it exists to prevent more likely, not less.
    """
    text = _spec(name).render(args, value)
    dumped = json.dumps(value, ensure_ascii=False, default=str)
    assert len(text) < len(dumped), (
        f"{name}: render {len(text)} chars vs payload dump {len(dumped)}")


@pytest.mark.parametrize("name,args,value,_expected", GOLDENS,
                         ids=[g[0] for g in GOLDENS])
def test_render_output_validates_logs_only_and_never_loses_the_payload(
        name, args, value, _expected):
    """The wave's policy, exercised through the one function that owns it.

    Validation is LOG-ONLY here: a violating payload is still delivered. A 55 s
    recalculation must not be destroyed by a contract bug in its own description.
    """
    spec = _spec(name)
    clean = render_output(spec, args, value)
    assert clean.violations == () and not clean.render_failed

    broken = copy.deepcopy(value)
    broken["a_field_no_executor_produces"] = "surprise"
    result = render_output(spec, args, broken)
    assert result.violations, "an unknown top-level key should be reported"
    assert result.text and not result.render_failed, (
        "the payload must still go out — validation is log-only in this wave")


@pytest.mark.parametrize("name", [g[0] for g in GOLDENS])
@pytest.mark.parametrize("hostile", [None, [], "", 0, {"unexpected": ["shape"]}],
                         ids=["null", "list", "empty-string", "zero", "wrong-shape"])
def test_a_render_never_raises_on_a_payload_it_did_not_expect(name, hostile):
    """A render bug must not be able to cost a completed recalculation.

    ``render_output`` catches and falls back to a plain dump, but a render that
    reaches that fallback has already lost its ordering — so these renders handle
    a malformed value themselves and return a string either way.
    """
    text = _spec(name).render({}, hostile)
    assert isinstance(text, str)


def test_the_specs_carry_the_advertised_input_schema_by_reference():
    """``parameters`` is read out of ``tool_schemas.TOOLS`` and never copied.

    Two copies would be two contracts and the loser would be decided by which
    file someone edited last. Identity is the assertion: the spec holds the same
    object the model is served.
    """
    from app import tool_schemas

    advertised = {(t.get("function") or {}).get("name"): (t.get("function") or {}).get("parameters")
                  for t in tool_schemas.TOOLS}
    for name, _args, _value, _expected in GOLDENS:
        assert _spec(name).parameters is advertised[name]


# ══════════════════════════════════════════════════════════════════════════════
# the continuation — how much of a measurement the model is NOT seeing
# ══════════════════════════════════════════════════════════════════════════════
#
# A render is composed before `brain._fit_text` cuts it, so no string it produces
# can state both how many rows the producer had and how many survived. The fact
# travels as its own payload key instead. What is asserted below is the PRODUCER's
# half — the only half a pure `continuation(args, value)` can know; the cutter's
# half (`delivered_lines` / `render_lines`) is written in afterwards by
# `brain._tool_message` and is that module's to pin.
#
# The load-bearing test in this section is the one that reads the render's OWN
# "(+N …)" notes back out and asserts they sum to `total - shown`. Every counter in
# `app/tool_specs/change_eval.py` is a hand-written mirror of the renderer beside
# it, and a mirror can drift. Pinning the count to the render's own text is what
# stops the descriptor quietly becoming a second, disagreeing account of the same
# page — which is the head-footer lie in a new costume.

#: Every "(+N …)" note the renderers in this group can print:
#: `(+17 row(s) not shown — call check_compliance …)`, `(+5 more)`,
#: `(+3 more slot(s))`, `(+10 more failing row(s))`. Deliberately loose — a note
#: added later is caught by these tests rather than silently uncounted.
_WITHHELD_NOTE = re.compile(r"\(\+(\d+) ")


def _withheld_in(text: str) -> int:
    """How many rows the render itself says it did not print."""
    return sum(int(n) for n in _WITHHELD_NOTE.findall(text))


def _continuation(name, args, value):
    """The descriptor, proven pure and lawful before it is read.

    ``assert_pure_continuation`` calls it three times — twice on the same objects,
    once on independently-built equal ones — checks neither input was mutated, and
    then runs ``check_continuation``, so a golden that violates the contract it
    demonstrates fails here rather than being asserted against.
    """
    return assert_pure_continuation(_spec(name), args, value)


@pytest.mark.parametrize("name,args,value,_expected", GOLDENS,
                         ids=[g[0] for g in GOLDENS])
def test_every_goldens_continuation_is_pure_and_lawful(name, args, value, _expected):
    """The harness, over every payload this file already renders byte-for-byte.

    ``None`` is a legal answer and two of the five give it — this asserts that
    whatever comes back is a function of ``(args, value)`` alone and satisfies
    ``CONTINUATION_SCHEMA`` plus the rules a JSON Schema in that subset cannot
    express.
    """
    descriptor = _continuation(name, args, value)
    assert descriptor is None or check_continuation(_spec(name), descriptor) == []


def test_the_recorded_glazing_swap_reports_its_verdict_table_whole():
    """CLAUDE.md's certified-glazing swap, and nothing is held back from it.

    The golden carries 9 rows across its criteria lists and every one is printed:
    ``_VERDICT_ROWS_PER_STANDARD`` is 24 and this workbook's largest list is far
    under it. ``complete`` is the strong claim and here it is the true one.
    """
    assert _continuation("evaluate_change", EVAL_ARGS, EVAL_VALUE) == {
        "shown": 9, "total": 9, "basis": "complete", "next_arg": None}


def test_a_call_that_wrote_nothing_holds_nothing_back():
    """No verdicts, no element U-values, no slot diagnosis — 0 of 0, and complete.

    Not a defect and not an empty descriptor: this payload has no bounded list at
    all, so "nothing was held back" is exactly what there is to say about it. The
    KPI block, the refusals and the lever catalogue this render DOES print go out
    in full on every call and are in neither half of the count.
    """
    assert _continuation("evaluate_change", NO_CHANGE_ARGS, NO_CHANGE_VALUE) == {
        "shown": 0, "total": 0, "basis": "complete", "next_arg": None}


def _capped_evaluate_change() -> dict:
    """One payload in which all three of ``evaluate_change``'s caps bite at once.

    41 criteria rows against the 24-row cap (+17), a wall split across 11
    assemblies with no readable mean against the 6-row cap (+5), and 11 write slots
    against the 8-row cap (+3). 25 rows held back in total, and the render says so
    three times in its own words.
    """
    value = copy.deepcopy(EVAL_VALUE)
    rows = [{"criterion": f"criterion_{i}", "value": 1.0 + i, "limit": 2.0,
             "verdict": "pass" if i else "fail"} for i in range(41)]
    value["verdicts"] = {"passive_house": {"criteria": rows}}
    value["element_u"] = {"wall": {
        "cell": None, "before": None, "after": None, "unit": "W/(m²K)",
        "applied": ["wall_insulation_thickness_mm"],
        "assemblies": [{"assembly": f"EW-{i}", "cell": f"U-values!R{100 + i}",
                        "before": 0.28, "after": 0.14} for i in range(11)],
        "note": "the areas are not all readable exactly, so no mean is reported"}}
    value["slot_diagnosis"] = {
        "lever": "window_frame_component",
        "breaking": ["Variants!G614"],
        "per_slot": {f"Variants!G{600 + i}": {"status": "ok", "current": "01ud-Flora"}
                     for i in range(11)}}
    return value


def test_evaluate_change_holds_back_exactly_what_its_render_says_it_holds_back():
    """The anti-drift gate: the count is read back out of the render itself.

    ``_verdict_row_counts``, ``_element_u_counts`` and ``_slot_counts`` are
    hand-written mirrors of the three renderers, and a mirror can drift. So this
    does not re-assert the constants — it renders the payload, sums the render's
    own ``(+N …)`` notes, and requires that sum to equal ``total - shown``. If a
    cap moves and only one of the two moves with it, this fails.
    """
    value = _capped_evaluate_change()
    spec = _spec("evaluate_change")
    assert validate(spec, value) == []

    text = assert_pure_render(spec, EVAL_ARGS, value)
    descriptor = _continuation("evaluate_change", EVAL_ARGS, value)

    # 24 + 6 + 8 printed of 41 + 11 + 11 held. Written out because the first
    # version of this test asserted 34 of 59 — a hand sum, off by four in both
    # halves, whose DIFFERENCE was still 25 and so still agreed with the render.
    # The drift assertion below cannot catch an error that moves both figures
    # equally; only the absolute pair can, which is why both are here.
    assert _withheld_in(text) == 25, text
    assert descriptor == {"shown": 38, "total": 63, "basis": "capped_by_limit",
                          "next_arg": None}
    assert descriptor["total"] - descriptor["shown"] == _withheld_in(text)


def test_one_withheld_row_is_enough_to_lose_the_completeness_claim():
    """``complete`` means *nothing* was left out, so it survives no exception.

    Built from the payload above with two of its three caps relieved: the criteria
    table drops to 24 rows and the slot list to 8, leaving only five element-U
    sub-rows held back. A descriptor that counted verdict rows alone would call
    this complete while the render three lines away printed "(+5 more)".
    """
    value = _capped_evaluate_change()
    value["verdicts"]["passive_house"]["criteria"] = \
        value["verdicts"]["passive_house"]["criteria"][:24]
    value["slot_diagnosis"]["per_slot"] = dict(
        list(value["slot_diagnosis"]["per_slot"].items())[:8])

    text = assert_pure_render(_spec("evaluate_change"), EVAL_ARGS, value)
    descriptor = _continuation("evaluate_change", EVAL_ARGS, value)

    assert _withheld_in(text) == 5
    assert descriptor["basis"] == "capped_by_limit"
    assert descriptor["total"] - descriptor["shown"] == 5


def test_a_role_that_reports_one_u_value_withholds_nothing_by_reporting_it():
    """Its assemblies are superseded, not held back — and the difference matters.

    ``_element_u_lines`` prints the single figure PHPP computed for the whole role
    and no sub-rows at all. Counting those unprinted assemblies as withheld would
    report a complete answer as a partial one, on the exact tool whose after-values
    this wave exists to protect. Measured against the render: it emits no "(+N)"
    note for this payload.
    """
    value = copy.deepcopy(EVAL_VALUE)
    value["verdicts"] = {}
    value["element_u"] = {"roof": {
        "cell": "U-values!R109", "before": 0.2877, "after": 0.1366, "unit": "W/(m²K)",
        "applied": ["roof_insulation_thickness_mm"],
        "assemblies": [{"assembly": f"R-{i}", "cell": f"U-values!R{109 + i}",
                        "before": 0.28, "after": 0.13} for i in range(9)]}}

    text = assert_pure_render(_spec("evaluate_change"), EVAL_ARGS, value)
    assert _withheld_in(text) == 0
    assert _continuation("evaluate_change", EVAL_ARGS, value) == {
        "shown": 0, "total": 0, "basis": "complete", "next_arg": None}


# ── sweep_changes: the descriptor this wave was written for ──────────────────

def test_the_stacked_sweep_says_how_much_of_itself_it_is_withholding():
    """The measurement that justifies this whole unit.

    Measured on this worktree, 2026-08-28, by rendering ``_stacked_sweep()`` and
    passing it through the real ``brain._tool_message`` with 40 fat refs: the
    render is **7,514 characters over 81 lines and 30 of those lines are
    delivered** — 3,182 characters, 42.3%. More than half of three LibreOffice
    recalculations, at ~55 s each, stopped at a byte counter, and nothing said so.
    It does not level off: the same row repeated 6, 10 and 20 times renders 14,327
    / 23,473 / 46,343 characters and still delivers ~3,183.

    The producer's half of that fact is asserted here. Three variants ran of three
    asked for, and each holds back 10 of its 16 failing criteria against
    ``_SWEEP_VERDICT_ROWS``: 21 rows on the page of 51 that exist.
    """
    value = _stacked_sweep()
    args = {"variants": [r["changes"] for r in value["results"]]}

    text = assert_pure_render(_spec("sweep_changes"), args, value)
    descriptor = _continuation("sweep_changes", args, value)

    assert descriptor == {"shown": 21, "total": 51, "basis": "capped_by_limit",
                          "next_arg": None}
    assert descriptor["total"] - descriptor["shown"] == _withheld_in(text) == 30


def test_the_two_variant_golden_ran_every_change_set_it_was_given():
    """Nothing dropped, nothing capped — so ``complete``, and no pointer.

    Two variants asked for, two measured, one failing criterion shown of the one
    that exists. ``check_continuation`` refuses a ``next_arg`` beside a ``complete``
    basis, which is the contract saying the same thing: there is nothing to
    continue to.
    """
    assert _continuation("sweep_changes", SWEEP_ARGS, SWEEP_VALUE) == {
        "shown": 3, "total": 3, "basis": "complete", "next_arg": None}


def test_the_un_run_change_sets_come_back_as_the_argument_that_runs_them():
    """``next_arg`` is the pointer, and it is the literal value of a second call.

    ``toolkit.sweep_changes`` slices at ``settings.BRAIN_SWEEP_MAX_VARIANTS`` and
    the change-sets beyond it are never recalculated — they exist only in ``args``,
    which is why a pure ``continuation(args, value)`` can name them and a render
    reading ``value`` alone never could. ``variants`` is a key of this tool's own
    advertised ``parameters.properties``, which ``check_continuation`` enforces: a
    descriptor may not name an argument the model cannot send.
    """
    value = _stacked_sweep()
    dropped = [{"n50": 0.4}, {"wall_insulation_lambda": 0.022}]
    args = {"variants": [r["changes"] for r in value["results"]] + dropped}

    descriptor = _continuation("sweep_changes", args, value)

    assert descriptor["basis"] == "capped_by_limit"
    assert descriptor["next_arg"] == {"name": "variants", "value": dropped}
    assert descriptor["next_arg"]["name"] in _spec("sweep_changes").parameters["properties"]
    # Two more change-sets exist than the three that ran, on top of the 30 verdict
    # rows the render holds back.
    assert descriptor["total"] - descriptor["shown"] == 32


def test_the_pointer_is_never_a_reference_into_the_callers_own_arguments():
    """A consumer that annotates the descriptor must not be able to reach ``args``.

    ``tool_spec.continuation_for`` deep-copies what it returns for this reason, but
    the callable is used directly by tests and by whatever reads it next, so the
    copy is made in the producer too rather than relied on one layer up.
    """
    value = _stacked_sweep()
    dropped = [{"n50": 0.4}]
    args = {"variants": [r["changes"] for r in value["results"]] + dropped}

    descriptor = _continuation("sweep_changes", args, value)
    carried = descriptor["next_arg"]["value"]

    assert carried == dropped
    assert carried[0] is not dropped[0]
    carried[0]["n50"] = 999
    assert dropped == [{"n50": 0.4}]


def test_a_change_set_too_deep_to_carry_costs_the_pointer_and_not_the_arithmetic():
    """``next_arg.value`` is bounded in depth, and a malformed descriptor is dropped
    WHOLE by ``tool_spec.continuation_for``.

    ``variants`` is model-supplied JSON advertised only as an array of objects, so a
    nested value can arrive. Carrying it would fail ``CONTINUATION_SCHEMA`` at
    ``CONTINUATION_MAX_VALUE_DEPTH`` and cost the model the counts as well as the
    pointer. So the pointer is dropped and the counts — the part that says how much
    of a 55-second measurement is missing — go out regardless.
    """
    value = _stacked_sweep()
    args = {"variants": [r["changes"] for r in value["results"]]
            + [{"nested": {"deeper": {"deepest": 1}}}]}

    descriptor = _continuation("sweep_changes", args, value)

    assert descriptor["next_arg"] is None
    assert descriptor["shown"] == 21 and descriptor["total"] == 52
    assert continuation_for(_spec("sweep_changes"), args, value) == descriptor


def test_a_pointer_is_withheld_when_the_dropped_tail_cannot_be_identified():
    """Fewer rows than the executor's own cap predicts means the tail is not known.

    ``evaluate_designs`` documents one row per variant, in order, so
    ``runnable[shown:]`` is the un-run tail — but only while that holds. With three
    change-sets and one row, ``runnable[1:]`` might name a variant that already cost
    a recalculation, and telling the model to re-run it would spend ~55 s to learn
    nothing. The counts are still true and still go out.
    """
    value = _stacked_sweep()
    value["results"] = value["results"][:1]
    value["variant_count"] = 1
    args = {"variants": [{"n50": 0.4}, {"wall_u": 0.15}, {"roof_u": 0.1}]}

    descriptor = _continuation("sweep_changes", args, value)

    assert descriptor["next_arg"] is None
    assert (descriptor["shown"], descriptor["total"]) == (7, 19)


@pytest.mark.parametrize("args", [
    pytest.param({}, id="no variants at all"),
    pytest.param({"variants": "roof_u"}, id="variants is not a list"),
    pytest.param({"variants": [{"n50": 0.4}]}, id="more rows than change-sets"),
])
def test_a_sweep_whose_two_halves_disagree_describes_nothing(args):
    """No descriptor beats an invented one.

    ``total`` would have to be guessed in each of these, and the contract keeps
    ``None`` for "nobody measured this" rather than for "the inputs did not make
    sense". A statement about a result whose arguments cannot be read is not a
    weaker statement; it is some other result's statement.
    """
    assert _continuation("sweep_changes", args, _stacked_sweep()) is None


def test_an_empty_change_set_is_not_a_variant_the_model_can_be_told_to_re_run():
    """``toolkit.sweep_changes`` drops non-dict and empty entries before the cap.

    ``clean = [v for v in variants if isinstance(v, dict) and v]`` — so an empty
    object was never runnable, and counting it would report a variant as missing
    that nothing was ever going to measure.
    """
    args = {"variants": [{"roof_insulation_thickness_mm": 500}, {"n50": 0.4},
                         {}, "not-an-object", None]}
    assert _continuation("sweep_changes", args, SWEEP_VALUE) == {
        "shown": 3, "total": 3, "basis": "complete", "next_arg": None}


# ── change_plan: the survivor count that stops being called a total ──────────

def test_change_plan_never_states_a_total_because_nobody_counted_one():
    """The Class-C defect, closed at the only place it can be closed.

    ``toolkit.change_plan`` (``toolkit.py:1811-1814``) slices ``out["steps"]`` and
    ``out["blocked"]`` at ``_PLAN_STEPS`` and then reports ``step_count:
    len(steps)`` — the SURVIVORS. The pre-slice length is in neither the payload nor
    the arguments, so no pure function of the two can recover it. ``total: None`` is
    the contract's explicit "this was not measured": not ``0``, not an omitted key,
    and not ``step_count`` wearing a different name.
    """
    value = copy.deepcopy(PLAN_VALUE)
    value["steps"] = [copy.deepcopy(value["steps"][0]) for _ in range(8)]
    value["blocked"] = [copy.deepcopy(value["blocked"][0]) for _ in range(8)]
    value["step_count"] = len(value["steps"])

    descriptor = _continuation("change_plan", PLAN_ARGS, value)

    assert descriptor["total"] is None
    assert descriptor["total"] != value["step_count"]
    assert descriptor == {"shown": 16, "total": None, "basis": "capped_by_limit",
                          "next_arg": None}


def test_change_plan_counts_the_blocked_rows_it_prints():
    """A blocked row is a plan row: the cell considered and refused, with the reason.

    Both lists are sliced at the same constant and both are rendered, so a count
    that ignored ``blocked`` would under-report the page exactly when the blocked
    list is the one that got cut. The golden is 2 steps and 1 blocked.
    """
    assert _continuation("change_plan", PLAN_ARGS, PLAN_VALUE) == {
        "shown": 3, "total": None, "basis": "capped_by_limit", "next_arg": None}


def test_change_plan_does_not_point_at_the_argument_that_cannot_help():
    """``limit`` is advertised, and naming it would still be false.

    It bounds what is considered UPSTREAM — ``app/change_plan.py`` slices
    ``assemblies[:limit]`` (line 409), ``cells[:limit]`` (510) and
    ``results[:limit]`` (531) — and the executor caps it at 5 before passing it on.
    The ``[:8]`` step slice runs afterwards and is a constant, so a higher ``limit``
    produces more candidates and the same eight steps. ``next_arg`` exists to name
    an argument that lifts the cut, not one that merely exists.
    """
    assert "limit" in _spec("change_plan").parameters["properties"]
    assert _continuation("change_plan", {"intent": "better glazing", "limit": 5},
                         PLAN_VALUE)["next_arg"] is None


# ── propose_change: Class D, and the premise is checked rather than asserted ─

def test_propose_change_declares_no_continuation_because_it_bounds_no_list():
    """The Class-D justification, measured against the render instead of trusted.

    Every metric and every rule verdict the payload holds is on the page, so
    ``shown`` would equal ``total`` on every call this tool can make and the
    descriptor could only ever read ``0 of 0, complete``. This asserts the PREMISE —
    with four times the golden's rows the render still prints all of them and emits
    no "(+N)" note — and not only the conclusion. If a cap is ever added to this
    render, this fails and the tool needs a descriptor.
    """
    value = copy.deepcopy(PROPOSE_VALUE)
    value["metrics"] = {f"kpi_{i}": 25.5 + i for i in range(8)}
    value["verdicts"] = [
        {"standard": "passive_house", "rule": f"rule_{i}", "verdict": "pass",
         "value": 1.0 + i, "limit": 9.0, "limit_source": "workbook",
         "limit_exactness": "exact"}
        for i in range(12)]

    text = assert_pure_render(_spec("propose_change"), PROPOSE_ARGS, value)

    assert _spec("propose_change").continuation is None
    assert _withheld_in(text) == 0
    for key, val in value["metrics"].items():
        assert f"  {key} = {number_text(val)}" in text
    for row in value["verdicts"]:
        assert f"  [{row['standard']}] {row['rule']}: {row['verdict']}" in text


# ── propose_change: the limit's provenance, and a failing verdict as an answer ─

def test_a_bodye_constant_limit_never_renders_like_a_workbook_one():
    """THE DECISIVE Defect-2 render test — the two provenances must LOOK apart.

    CLAUDE.md: "Where the workbook states no limit, ``toolkit._PH_CRITERIA``
    supplies a Passive House constant and the row says so — ``limit_source:
    "bodye_constant"`` and ``limit_exactness: "not_from_workbook"``. An answer must
    carry that distinction, never flatten it."

    The row shape this tool published until now was ``{rule, verdict, detail}``,
    which has nowhere to put either field. So this drives one row of each
    provenance against the SAME limit value and asserts the rendered lines
    differ: a render that dropped the fields would print two identical lines for
    two different claims, and the answer built from it would present a BODYE
    constant as the customer's own criterion.
    """
    value = copy.deepcopy(PROPOSE_VALUE)
    value["verdicts"] = [
        {"standard": "passive_house", "rule": "overheating_frequency",
         "verdict": "fail", "value": 12.0, "limit": 10.0,
         "limit_source": "workbook", "limit_exactness": "exact"},
        {"standard": "passive_house", "rule": "cooling_demand",
         "verdict": "fail", "value": 12.0, "limit": 10.0,
         "limit_source": "bodye_constant", "limit_exactness": "not_from_workbook"},
    ]

    text = assert_pure_render(_spec("propose_change"), PROPOSE_ARGS, value)

    from_workbook = next(ln for ln in text.splitlines()
                         if "overheating_frequency" in ln)
    from_bodye = next(ln for ln in text.splitlines() if "cooling_demand" in ln)
    assert "limit workbook/exact" in from_workbook
    assert "limit bodye_constant/not_from_workbook" in from_bodye
    # The same number, the same verdict, two different origins — so the only
    # thing that can tell them apart is the provenance phrase.
    assert (from_workbook.replace("overheating_frequency", "X")
            != from_bodye.replace("cooling_demand", "X")), (
        "a BODYE constant and a workbook-read limit render identically; the "
        "distinction reached the payload and died in the render")
    # And the legend that says what those words mean travels with them.
    assert LIMITS_SOURCE in text


def test_a_rule_row_that_states_a_limit_states_where_the_limit_came_from():
    """The conditional invariant the schema subset cannot express.

    ``_RULE_ROW``'s ``required`` is ``rule``/``verdict`` only, because the two
    DIAGNOSTIC rows this tool can publish — an unrecognised criteria layout and a
    crash inside the rule step — carry no limit, and requiring provenance from
    them logged a violation on a payload production really produces (measured:
    ``$.verdicts[0].limit_source: required property is missing``). What is
    actually forbidden is a row that puts a LIMIT in front of the reader without
    saying whose it is, and that is an ``if``/``then`` the restricted subset has
    no keyword for. So it lives here.

    Both directions are driven: the golden's six real criteria rows, and a
    payload mixing one diagnostic row (legitimately bare) with one criteria row
    stripped of its provenance (which must fail).
    """
    def offenders(rows):
        return [r for r in rows
                if "limit" in r and not (r.get("limit_source")
                                         and r.get("limit_exactness"))]

    assert offenders(PROPOSE_VALUE["verdicts"]) == []

    mixed = copy.deepcopy(PROPOSE_VALUE)
    mixed["verdicts"] = [
        {"standard": "passive_house", "rule": "criteria_layout",
         "verdict": "error", "detail": "Verification!T10 is empty or errored"},
        {"standard": "passive_house", "rule": "per_demand", "verdict": "fail",
         "value": 119.42171659336289, "limit": 60},
    ]
    # The diagnostic row is fine bare; the criteria row is not.
    assert [r["rule"] for r in offenders(mixed["verdicts"])] == ["per_demand"]
    # …and "fine" means the contract agrees, which is the whole reason the pair
    # is not in `required`: the earlier version logged a violation here.
    assert validate(_spec("propose_change"), mixed) == []
    # And the render is honest about the one that is missing it rather than
    # printing the limit as though its origin were known.
    text = assert_pure_render(_spec("propose_change"), PROPOSE_ARGS, mixed)
    assert "vs limit 60" in text
    assert "limit workbook" not in text
    assert "criteria_layout: error — Verification!T10 is empty or errored" in text


def test_the_rule_check_headline_is_declared_for_every_verdict_the_schema_allows():
    """A word the schema permits and the render has no line for is a silent gap.

    ``rule_verdict`` is the one field that tells the model whether exact numbers
    beside ``ok=false`` mean the measurement failed or the building did. A fifth
    word added to the enum with no headline would render nothing at all and the
    render would go quiet on exactly that question.
    """
    allowed = set(change_eval.PROPOSE_CHANGE_OUTPUT["properties"]
                  ["rule_verdict"]["enum"])
    assert allowed == set(change_eval._RULE_VERDICT_HEADLINES)
    for word in sorted(allowed):
        value = copy.deepcopy(PROPOSE_VALUE)
        value["rule_verdict"] = word
        text = assert_pure_render(_spec("propose_change"), PROPOSE_ARGS, value)
        assert change_eval._RULE_VERDICT_HEADLINES[word] in text


def test_a_failing_rule_check_keeps_every_recalculated_metric_on_the_page():
    """Defect 3 at the render: the numbers are the answer, not the error.

    A verified recalculation whose criteria do not clear used to reach the model
    as ``evidence.error`` — ``data: None``, zero refs, the KPI figures alive only
    inside a ~200-char string. The golden IS that case now, so what is asserted
    here is that nothing about ``ok=false`` costs the page a figure, and that the
    render says out loud which half failed.
    """
    text = _spec("propose_change").render(PROPOSE_ARGS, PROPOSE_VALUE)

    assert "ok=false" in text
    assert "rule check: FAIL" in text
    for key, val in PROPOSE_VALUE["metrics"].items():
        assert f"  {key} = {number_text(val)}" in text
    # The failing row keeps its own value AND the limit it missed, unrounded.
    assert ("per_demand: fail — 119.42171659336289 vs limit 60" in text)
    # The disclaimer leads, because `brain._fit_text` cuts from the end and this
    # payload now reports criteria verdicts off a recalculated copy.
    assert text.startswith(DISCLAIMER)


# ── and it survives to the model, beside the render rather than inside it ────

def test_the_descriptor_reaches_the_model_when_the_render_is_the_thing_being_cut():
    """End to end, through the real budgeter, on the shape that motivated it.

    ``brain._tool_message`` allocates the continuation between ``citable_evidence``
    and the render, so the note saying the render was shrunk is not itself the thing
    that gets shrunk. Measured here rather than only in a docstring: the stacked
    sweep behind 40 fat refs delivers fewer lines than it rendered, the
    9,000-character recalc cap is held, and the descriptor arrives with the cutter's
    two figures written into it.

    The exact delivered-line count is ``brain``'s to pin — it moves with that
    module's own budget arithmetic and with the size of this descriptor — so what is
    asserted here is the property this unit is responsible for: the arithmetic
    arrives, and it arrives with a ``next_arg`` the model can act on.
    """
    from app import brain

    value = _stacked_sweep()
    dropped = [{"n50": 0.4}]
    args = {"variants": [r["changes"] for r in value["results"]] + dropped}
    refs = [{"ref": f"r{i:03d}", "coordinate": f"Sheet{i}!AB{i}",
             "label": ("specific heating demand after variant %d "
                       "(roof_insulation_thickness_mm=500) — Roof TBC "
                       "(Variants!G377): 350 -> 500 mm" % i),
             "value": 71.4877408 + i, "unit": "kWh/(m²a)", "exact": True}
            for i in range(40)]

    message = brain._tool_message({"data": copy.deepcopy(value)}, refs,
                                  "sweep_changes", copy.deepcopy(args))
    descriptor = json.loads(message)["continuation"]

    # The MESSAGE, not a re-serialisation of it: `brain._dump` writes
    # `ensure_ascii=False` and the cap is a promise about the bytes it produced.
    # Re-dumping through `json.dumps`' default escapes every ² and — in this
    # payload and reads 9,447 against the same 8,992-character string, which would
    # fail this assertion while nothing was over cap: a measurement of this test's
    # own serialiser, not of the budgeter. The first version of this test made
    # exactly that mistake.
    assert len(message) <= settings.BRAIN_TOOL_PAYLOAD_CHARS_RECALC
    assert descriptor["shown"] == 21 and descriptor["total"] == 52
    assert descriptor["next_arg"] == {"name": "variants", "value": dropped}
    assert descriptor["delivered_lines"] < descriptor["render_lines"] == 81
    # The producer's counts are ROWS and the cutter's are LINES; a reader must not
    # be able to divide one pair by the other and get a number that means anything.
    assert descriptor["shown"] != descriptor["delivered_lines"]


def _complete_sweep(variants: int, failing_rows: int) -> dict:
    """A sweep with nothing held back: every change-set ran, no list is capped.

    ``failing_rows`` stays at or below ``_SWEEP_VERDICT_ROWS`` and every role
    reports a single U-value, so ``basis`` is ``complete`` by construction — the
    case the model meets on an ordinary two- or three-variant what-if.
    """
    detail = ("4 cell(s) set to '95ud-Quadruple low-E glazing 12mm Krypton' "
              "(validated against Windows!Glasliste): Variants!G605, Variants!G614, "
              "Variants!G623, Variants!G632")
    changes = {"glazing_component": GLAZING,
               "window_frame_component": "09ud-Enersign",
               "roof_insulation_thickness_mm": 500,
               "wall_insulation_thickness_mm": 400,
               "floor_insulation_thickness_mm": 250}

    def row(n):
        criteria = (
            [{"criterion": f"fail_{i}", "value": 25.5 + i, "limit": 15,
              "verdict": "fail"} for i in range(failing_rows)]
            + [{"criterion": f"pass_{i}", "value": 1.0, "limit": 15,
                "verdict": "pass"} for i in range(8)])
        return {
            "changes": changes, "applied": list(changes), "not_writable": [],
            "recalc_status": "exact",
            "deltas": {"specific_heating_demand_kwh_m2": -55.49 + n,
                       "heating_load_w_m2": -17.0, "per_demand_kwh_m2a": -72.0},
            "after": {"specific_heating_demand_kwh_m2": 25.5 + n,
                      "heating_load_w_m2": 14.0 + n, "per_demand_kwh_m2a": 46.0 + n,
                      "treated_floor_area": 189.42},
            "write_details": {k: detail for k in changes}, "effect": None,
            "verdicts": {"file": {"standard": "30-BODYE Low Energy Building",
                                  "criteria": criteria}},
            "element_u": {role: {"cell": f"U-values!R{100 + i}", "before": 0.2877,
                                 "after": 0.14 - n / 100, "unit": "W/(m²K)",
                                 "levers": [f"{role}_insulation_thickness_mm"],
                                 "applied": [f"{role}_insulation_thickness_mm"],
                                 "assemblies": [],
                                 "before_source": "the recalculated baseline"}
                          for i, role in enumerate(("roof", "wall", "floor"))}}

    return {"variant_count": variants, "results": [row(n) for n in range(variants)],
            "ranked_by": "absolute change in specific heating demand",
            "note": SWEEP_VALUE["note"], "disclaimer": DISCLAIMER}


@pytest.mark.parametrize("variants,failing_rows,render_lines", [
    pytest.param(3, 6, 78, id="3 variants, 6 failing rows each"),
    pytest.param(3, 0, 60, id="3 variants, nothing failing"),
    pytest.param(2, 6, 53, id="2 variants, 6 failing rows each"),
])
def test_a_complete_sweep_is_cut_too_which_is_why_it_still_gets_a_descriptor(
        variants, failing_rows, render_lines):
    """``basis: "complete"`` is a statement about the PRODUCER, not about delivery.

    It is tempting to return ``None`` when nothing was held back — the contract
    permits it, and it would save ~120 characters on the common call. Measured on
    this worktree (2026-08-28) that would re-open the defect this wave exists to
    close. Behind 40 fat refs, on sweeps where the producer held back nothing at
    all:

    ======================================  =========  ===========  ==========
    shape                                   rendered   delivered    lines lost
    ======================================  =========  ===========  ==========
    3 variants, 6 failing rows each         78 lines   36 lines     42
    3 variants, nothing failing             60 lines   32 lines     28
    2 variants, 6 failing rows each         53 lines   36 lines     17
    1 variant,  6 failing rows              28 lines   28 lines     0
    ======================================  =========  ===========  ==========

    So on an ordinary two-variant what-if a third of the LibreOffice-measured
    after-values does not reach the model, and the descriptor is the ONLY carrier
    of that fact: ``brain._tool_message`` writes ``delivered_lines`` and
    ``render_lines`` into the descriptor and nowhere else, so returning ``None``
    here buys 120 characters and spends the measurement.

    A ``complete`` descriptor is therefore returned on every readable sweep, and
    this test exists so that nobody restores the ``None`` as a tidy-up.
    """
    from app import brain

    value = _complete_sweep(variants, failing_rows)
    args = {"variants": [r["changes"] for r in value["results"]]}
    spec = _spec("sweep_changes")
    assert validate(spec, value) == []

    text = assert_pure_render(spec, args, value)
    assert len(text.splitlines()) == render_lines
    assert _withheld_in(text) == 0

    descriptor = _continuation("sweep_changes", args, value)
    assert descriptor["basis"] == "complete"
    assert descriptor["shown"] == descriptor["total"]
    assert descriptor["next_arg"] is None

    refs = [{"ref": f"r{i:03d}", "coordinate": f"Sheet{i}!AB{i}",
             "label": ("specific heating demand after variant %d "
                       "(roof_insulation_thickness_mm=500) — Roof TBC "
                       "(Variants!G377): 350 -> 500 mm" % i),
             "value": 71.4877408 + i, "unit": "kWh/(m²a)", "exact": True}
            for i in range(40)]
    delivered = json.loads(brain._tool_message({"data": copy.deepcopy(value)}, refs,
                                               "sweep_changes", copy.deepcopy(args)))

    assert delivered["continuation"]["basis"] == "complete"
    assert delivered["continuation"]["render_lines"] == render_lines
    assert delivered["continuation"]["delivered_lines"] < render_lines, (
        "this shape stopped being cut, so the argument above needs re-measuring "
        "before the descriptor is dropped on it")


#: The tools in this group that declare a continuation, derived from the live
#: registry rather than typed, so the sweep below narrows or widens by itself when
#: one is added or removed. Asserted non-empty because a parametrize over an empty
#: list is a green test that checks nothing.
_WITH_A_CONTINUATION = [name for name in [g[0] for g in GOLDENS]
                        if _spec(name).continuation is not None]
assert _WITH_A_CONTINUATION, "no tool in this group declares a continuation"


#: Argument dicts no executor would ever pass. Swept INSIDE the test rather than
#: as a third parametrize axis: the cross-product with the payloads is the
#: property, but 84 ids for one "never raises" claim reads as padding.
_HOSTILE_ARGS = (None, {}, {"variants": 7}, "not-a-dict", {"changes": "roof_u"})


@pytest.mark.parametrize("name", _WITH_A_CONTINUATION)
@pytest.mark.parametrize("hostile", [None, [], "", 0, {"unexpected": ["shape"]},
                                     {"results": "not-a-list"},
                                     {"steps": 3, "blocked": None}],
                         ids=["null", "list", "empty-string", "zero", "wrong-shape",
                              "results-not-a-list", "steps-not-a-list"])
def test_a_continuation_never_raises_on_a_payload_it_did_not_expect(name, hostile):
    """A bug in the note must never cost the result the note is about.

    ``tool_spec.continuation_for`` already logs and drops on an exception, so this
    is belt and braces — but the belt is what the model is left holding when the
    braces are what broke. Every callable here is reached with a payload and an
    argument dict no executor produces, and each must return ``None`` or a lawful
    descriptor rather than raise.

    ``args`` is swept as well because ``sweep_changes`` reads it: its ``total``
    comes from ``args["variants"]``, which is model-supplied JSON echoed straight
    back out of the call.
    """
    spec = _spec(name)
    for hostile_args in _HOSTILE_ARGS:
        descriptor = spec.continuation(hostile_args, hostile)
        assert descriptor is None or check_continuation(spec, descriptor) == [], (
            f"{name} with args={hostile_args!r}")


def test_a_continuation_never_costs_the_result_even_when_the_payload_is_odd():
    """The same policy as ``render_output``'s, at the one function that owns it.

    ``continuation_for`` is the single call site every consumer resolves through,
    so "what is a valid continuation" is answered in ``tool_spec`` and not
    re-decided here. A payload carrying a key no executor produces is still
    described by whatever the counters can read of it, and never by raising.
    """
    value = copy.deepcopy(SWEEP_VALUE)
    value["a_field_no_executor_produces"] = "surprise"
    assert continuation_for(_spec("sweep_changes"), SWEEP_ARGS, value) == {
        "shown": 3, "total": 3, "basis": "complete", "next_arg": None}


# ── the card: which view this group's payloads belong in ─────────────────────
#
# `ToolSpec.presentation_meta` was added by Wave 2 and had zero production call
# sites; this group declares exactly one, `change_plan` -> `recalc`. The tests
# below prove the four properties a declaration has to have — pure, one of the
# seven, harmless when it fails, and pointing at a view that EXISTS — and the
# fourth is the one that matters, because a card naming a view the client does
# not have is the defect `ToolResultView.tsx`'s own docstring records: a name in
# the Set but missing from the switch put an empty expanded box in front of a
# user over a completed measurement.

#: The client's registry of structured views, read out of the file that owns it.
#: Parsed rather than restated: a list retyped here would be a second contract,
#: and the loser would be decided by which file someone edited. A Python test
#: cannot import TSX, and shelling out to the frontend's own tooling would make
#: this backend gate depend on ``node_modules`` being installed — so it reads the
#: source, and asserts the read rather than assuming it.
_TOOL_VIEWS_BLOCK = re.compile(r"const\s+TOOL_VIEWS\s*:[^=]*=\s*\{(.*?)\n\};", re.S)
_TOOL_VIEWS_ENTRY = re.compile(r"^\s*([A-Za-z_]\w*)\s*:\s*([A-Za-z_]\w*)\s*,\s*$", re.M)

_TOOL_RESULT_VIEW = (pathlib.Path(__file__).resolve().parents[2]
                     / "web" / "src" / "components" / "ToolResultView.tsx")


def _declared_card(spec) -> str | None:
    """The card this spec declares, or ``None`` -- the key the client is keyed on.

    `TOOL_VIEWS` moved from the tool-name domain to the card domain in the same
    wave that added these gates. Reading `spec.name` against it compares a name to
    a card and reports every correctly-wired tool as broken.
    """
    if spec.presentation_meta is None:
        return None
    try:
        meta = spec.presentation_meta({}, {})
    except Exception:
        return None
    card = meta.get("card") if isinstance(meta, dict) else None
    return card if isinstance(card, str) else None


def _tool_views() -> dict[str, str]:
    """``TOOL_VIEWS`` from ``ToolResultView.tsx``, as ``{tool name: component}``.

    Raises rather than returning an empty mapping when the file or the literal
    cannot be found, and that is the whole point of writing it as a function: a
    regex over source that quietly matches nothing turns every assertion
    downstream into a tautology over an empty dict — a gate that cannot fail,
    which is the shape CLAUDE.md records the old CI RAG job having
    (``continue-on-error: true``, green while failing). If W3.2 replaces this
    registry with a card-keyed one, this raises, loudly and correctly: the rule
    below then has to be re-pointed at the new registry by hand, which is a
    decision rather than a silent pass.

    Measured 2026-08-30 on this worktree: five entries — ``kpi_breakdown``,
    ``change_plan``, ``list_component_options``, ``trace_impact``,
    ``read_result``.
    """
    if not _TOOL_RESULT_VIEW.exists():
        raise AssertionError(
            f"{_TOOL_RESULT_VIEW} is missing. A card declared here names a view "
            "in that file; with the file gone the declaration points at nothing, "
            "which is the state this test exists to refuse.")
    source = _TOOL_RESULT_VIEW.read_text(encoding="utf-8")
    block = _TOOL_VIEWS_BLOCK.search(source)
    if block is None:
        raise AssertionError(
            f"no `const TOOL_VIEWS ... = {{...}};` literal in {_TOOL_RESULT_VIEW}. "
            "The client's view registry moved or changed shape; this test must be "
            "re-pointed at wherever it now lives rather than left passing on air.")
    entries = dict(_TOOL_VIEWS_ENTRY.findall(block.group(1)))
    if not entries:
        raise AssertionError(
            f"parsed 0 entries out of TOOL_VIEWS in {_TOOL_RESULT_VIEW} — the "
            "literal matched but its rows did not, so every assertion downstream "
            "would be vacuously true.")
    return entries


def _specs_in_this_module() -> list:
    """Every ToolSpec ``change_eval`` exports, skipping the one that may be ``None``.

    ``PROPOSE_CHANGE`` is registered only when ``propose_change`` is advertised
    (``change_eval.py``'s ``_is_advertised`` guard), so the list is built from the
    module rather than typed out — a hard-coded roster would drift the first time
    a tool joins or leaves this group, which is the same failure the rule below is
    about.
    """
    specs = [getattr(change_eval, attr) for attr in change_eval.__all__]
    live = [spec for spec in specs if spec is not None]
    assert live, "change_eval exports no ToolSpec at all"
    return live


def _throwaway(name: str, meta):
    """A spec built here, never registered, to exercise the wrapper's failure paths."""
    live = _spec("change_plan")
    return tool_spec.ToolSpec(name=name, parameters=live.parameters,
                              output_schema=live.output_schema,
                              render=lambda a, v: "", presentation_meta=meta)


def test_change_plan_declares_the_card_whose_view_exists():
    """The declaration itself: ``{"card": "plan"}``, pure, and one of the eight.

    IT SAID ``recalc`` UNTIL THE EIGHTH KIND EXISTED, and its own docstring in
    ``app/tool_specs/change_eval.py`` recorded that as a compromise: of the seven
    kinds then defined, ``recalc`` was the only key that could reach
    ``ChangePlanView``, while ``events.py`` glosses it as "a measured
    before/after from a real recalculation" — which a plan of steps is not. The
    cost fell on ``evaluate_change`` and ``sweep_changes``, which are exactly that
    and so could declare nothing at all.

    ``assert_pure_render`` is the harness, reused rather than reimplemented, and
    it holds ``presentation_meta`` to the render's own rules — a dict, unmutated
    inputs, and two calls that agree.

    The two calls after it are this test's own and they are not padding.
    Measured at ``tool_spec.py:1304-1313``, the harness's meta leg calls
    ``presentation_meta`` **twice, both times on the same objects**; the
    equal-but-distinct third call that catches a memo keyed on ``id(value)`` is
    made for ``render`` and not for the meta. So the third call is made here, on
    independently-constructed deep copies, and it goes through
    ``presentation_meta_for`` — the wrapper production uses — so the path under
    test is the shipped one. Closing that gap inside the harness belongs to
    ``tool_spec.py``, which this unit does not write.
    """
    spec = _spec("change_plan")
    assert_pure_render(spec, PLAN_ARGS, PLAN_VALUE)

    same = presentation_meta_for(spec, PLAN_ARGS, PLAN_VALUE)
    distinct = presentation_meta_for(spec, copy.deepcopy(PLAN_ARGS),
                                     copy.deepcopy(PLAN_VALUE))
    assert same == distinct == {"card": "plan"}
    assert "plan" in events.CARD_KINDS
    # ELEVEN since 2026-09-01. `cells`, `passages` and `findings` took 7 of the
    # 19 tools that reached the reader as raw JSON; the arguments for each live
    # beside the Literal in `events.py`. This number is pinned deliberately — a
    # vocabulary that grows without anyone noticing is how a card ends up
    # declared with no view, which is the defect the biconditional below exists
    # to catch.
    # TWELVE since `search_design` — the first tool that does not answer, and
    # whose payload is a job handle rather than a result.
    # THIRTEEN since `submission`, and that one was triggered by a producer
    # working around the client rather than by a new payload shape:
    # `cert_review.review_submission` had begun ordering its own return dict so
    # `summary` survives "the client slices the first 2,000 characters".
    assert len(events.CARD_KINDS) == 14, sorted(events.CARD_KINDS)


def test_the_declared_card_survives_the_emitter_that_polices_the_vocabulary():
    """End to end: the spec's card reaches the wire, unchanged and un-dropped.

    ``events.tool_result`` drops a card outside :data:`events.CARD_KINDS` and logs
    it, so "the value is in the frozenset" and "the value survives the emitter"
    are two claims, and only the second is what a client sees. Asserting the
    frozenset alone would pass for a card the emitter silently discards.
    """
    meta = presentation_meta_for(_spec("change_plan"), PLAN_ARGS, PLAN_VALUE)
    event = events.tool_result("call-1", "change_plan", ok=True, data=PLAN_VALUE,
                               summary="a plan", card=meta.get("card"))
    assert event["card"] == "plan"


def test_a_card_is_declared_exactly_where_the_client_has_a_view():
    """The rule, and the reason this unit declares one card and not five.

    Not "``change_plan`` is in ``TOOL_VIEWS``" — that would be a fact about today
    that permits tomorrow's defect. The rule is a **biconditional**, per spec in
    this module: *a card is declared if and only if the client has a view for that
    tool.* Both directions catch a real failure.

    Card with NO view is the "in the Set, missing from the switch" defect
    ``ToolResultView.tsx`` records in its own docstring: the client committed a
    bordered panel and rendered ``null`` into it, so the user opened an empty box.
    That is the live half here. ``evaluate_change`` is the tool this whole wave was
    written for — a 55-second LibreOffice recalculation — and giving it ``recalc``
    today would route its payload into ``ChangePlanView``, which reads
    ``data.steps`` and ``data.blocked`` and would print "no plan" over it.

    View with NO card is the other half: nothing breaks today, because the client
    still dispatches on the tool NAME, but the payload's producer has stopped
    saying where it belongs — which is the entire point of moving the decision onto
    the wire. So the day a ``SweepChangesView`` is added, this line goes red and
    whoever added it decides about the card in the same edit.

    Measured 2026-08-30: five entries in ``TOOL_VIEWS``, and ``change_plan`` is the
    only member of this group in it — which is why ``evaluate_change``,
    ``sweep_changes``, ``find_levers`` and ``propose_change`` declare nothing and
    take the contract's ``generic`` fallback, the correct card for a payload with
    no view rather than a gap.

    The last assertion follows the entry to its component. A registry key naming a
    function that is not declared in the file is the recorded defect's actual
    shape — a name resolving to nothing — and TypeScript catches it only while the
    identifier is still spelled the same way.
    """
    views = _tool_views()
    declared = {}
    for spec in _specs_in_this_module():
        assert (spec.presentation_meta is not None) == (_declared_card(spec) in views), (
            f"{spec.name}: presentation_meta declared="
            f"{spec.presentation_meta is not None} but a client view exists="
            f"{_declared_card(spec) in views} (TOOL_VIEWS: {sorted(views)}). A card naming a "
            "view the client does not have is an empty expanded box over a "
            "completed measurement; a view whose tool declares no card is a "
            "producer that has stopped saying where its payload belongs.")
        if spec.presentation_meta is not None:
            declared[spec.name] = presentation_meta_for(
                spec, PLAN_ARGS, PLAN_VALUE).get("card")

    assert declared, "this module declares no presentation_meta at all"
    source = _TOOL_RESULT_VIEW.read_text(encoding="utf-8")
    for name, card in declared.items():
        assert card in events.CARD_KINDS, (
            f"{name} declares {card!r}, which is not one of the seven "
            f"{sorted(events.CARD_KINDS)} — the emitter would drop it and the "
            "client would render generic")
        # RE-POINTED: the wave re-keyed TOOL_VIEWS from tool name to CARD KIND -- that re-key IS the wave's deliverable -- and these gates kept looking up a name.
        # `trace_impact` DOES have a view -- under `graph`, on the very line the
        # old failure message printed. Five gates shouting about a defect that
        # does not exist, and they detonated a session fixture that turned 184
        # further tests into errors that never ran. **A red tick that is wrong is
        # the same disease as a green one nobody asked a question.**
        component = views[card]
        assert re.search(rf"^function {re.escape(component)}\b", source, re.M), (
            f"{name} -> {component} is registered in TOOL_VIEWS but {component} "
            f"is not declared in {_TOOL_RESULT_VIEW.name}")


def test_a_payload_the_render_could_not_read_gets_no_card_either():
    """Render and card degrade together, or the client prints "no plan" over a dump.

    ``_render_change_plan`` opens with ``if not isinstance(value, dict): return
    _dump(value)`` — it abandons its ordering and dumps. The card mirrors exactly
    that branch, because ``ChangePlanView`` reads ``data.steps`` and
    ``data.blocked``: over a payload that is not a plan it renders its empty-state
    string, and the thing that actually arrived is never shown. With no card the
    client falls back to the raw-JSON view, which does show it.

    The hostile values are the ones the sibling render and continuation tests
    already sweep, so all three degrade on the same inputs.
    """
    spec = _spec("change_plan")
    for hostile in (None, [], "", 0, "not-a-dict", ["steps"]):
        assert presentation_meta_for(spec, {}, hostile) == {}, repr(hostile)
        assert isinstance(spec.render({}, hostile), str)


def test_a_presentation_meta_never_raises_and_never_costs_the_result():
    """A garnish must not be able to lose a measurement — proved on both halves.

    First half: the real function, against argument dicts and payloads no executor
    produces. It must return a dict every time rather than raise, because
    ``presentation_meta_for``'s catch is the braces and the function is the belt.

    Second half: the catch itself, on specs built here whose meta fails the two
    ways a future edit to the real one could — raising on a payload key that is
    not there, and returning a bare string instead of a dict.
    ``presentation_meta_for`` answers ``{}`` to both and logs; the client then
    renders ``generic``, which is the contract's own required fallback and so a
    tested path rather than a hoped-for one.
    """
    spec = _spec("change_plan")
    for hostile_args in _HOSTILE_ARGS:
        for hostile in (None, {}, PLAN_VALUE, {"steps": 3, "blocked": None}):
            assert isinstance(spec.presentation_meta(hostile_args, hostile), dict)

    def raising(args: dict, value):
        return {"card": value["a_key_no_payload_has"]}

    assert presentation_meta_for(_throwaway("meta_that_raises", raising),
                                 PLAN_ARGS, PLAN_VALUE) == {}
    assert presentation_meta_for(_throwaway("meta_that_returns_a_string",
                                            lambda a, v: "recalc"),
                                 PLAN_ARGS, PLAN_VALUE) == {}


# ── search_design: the tool that does not answer ─────────────────────────────
#
# `test_continuation_contract.py` harvests goldens from THIS module by running it
# in a child process with a recorder installed, so a spec exercised here is a spec
# that gate can check. `search_design` landed without one and turned that gate red
# — correctly: a tool whose payload nothing renders in a test is a payload nothing
# has ever seen rendered.

SEARCH_STARTED_ARGS = {"kpi": "specific_heating_demand", "limit": 15.0}
SEARCH_STARTED_VALUE = {
    "state": "started",
    "job_id": "1f2e3d4c5b6a7988",
    "asked": {"kpi": "specific_heating_demand", "limit": 15.0, "standard": "file"},
    "will_measure": ["wall_insulation_thickness_mm", "n50", "glazing_component"],
    "excluded": {"certification_standard": "writes Verification!T11 — changing it "
                                           "is not meeting it."},
    "note": "Started. It measures each lever once on this workbook.",
    "disclaimer": DISCLAIMER,
}
SEARCH_RUNNING_VALUE = {
    "state": "running",
    "job_id": "1f2e3d4c5b6a7988",
    "asked": {"kpi": "specific_heating_demand", "limit": 15.0},
    "note": "A design search is already under way on this workbook.",
}
SEARCH_DONE_VALUE = {
    "state": "done",
    "job_id": "1f2e3d4c5b6a7988",
    "result": '{"kpi": "specific_heating_demand", "met": true}\n[status: done]',
    "note": "Every number here came from an exact recalculation of this workbook.",
}


@pytest.mark.parametrize("value", [
    SEARCH_STARTED_VALUE, SEARCH_RUNNING_VALUE, SEARCH_DONE_VALUE,
], ids=["started", "running", "done"])
def test_the_search_payload_conforms_in_every_state(value):
    """Three states, one schema, and `state` is the only universally required key.

    The three genuinely carry different things — a `started` payload has no result
    and a `done` one has no lever list — so a `required` list demanding `job_id`
    everywhere would describe a payload this tool cannot produce.
    """
    spec = _spec("search_design")
    assert_conforms(spec, value)
    assert_pure_render(spec, SEARCH_STARTED_ARGS, value)


def test_the_render_never_states_a_number_the_search_has_not_measured():
    """The one-line summary is what a model acts on when the call lands.

    On `started` and `running` there are no numbers at all, and the render must not
    invent one — a line reading "heating demand will fall to 14" from a search that
    has measured nothing is the invented number this platform exists to refuse.
    """
    spec = _spec("search_design")
    started = assert_pure_render(spec, SEARCH_STARTED_ARGS, SEARCH_STARTED_VALUE)
    assert "specific_heating_demand <= 15.0" in started
    assert "3 levers" in started
    assert "finish the turn" in started

    running = assert_pure_render(spec, SEARCH_STARTED_ARGS, SEARCH_RUNNING_VALUE)
    assert "already under way" in running

    done = assert_pure_render(spec, SEARCH_STARTED_ARGS, SEARCH_DONE_VALUE)
    assert "finished" in done


def test_the_search_declares_the_run_card():
    """`run`, and not `plan` or `recalc`.

    `plan` is an ordered set of proposed changes awaiting a decision — rendering a
    run as one would put an Approve button under work already running. `recalc`
    over a payload with no `exact_outputs` renders "The recalculation returned no
    KPI values.", a true sentence about the wrong thing.
    """
    spec = _spec("search_design")
    assert presentation_meta_for(spec, SEARCH_STARTED_ARGS, SEARCH_STARTED_VALUE) == {
        "card": "run"}
    assert "run" in events.CARD_KINDS
