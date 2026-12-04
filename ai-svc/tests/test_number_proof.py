"""Proof-carrying numbers: every figure in an answer, against the Evidence Ledger.

Offline and deterministic — no provider, no key. The module under test is
`app.number_proof`; the loop wiring is in `tests/test_citation_swap.py`.

The measured gap these tests pin (2026-09-30, live agent eval v2, k=3): 40 attempts
across 22 rows published a figure no ledger entry backs — a 175 mm insulation
thickness copied out of a `read_file` render — because `brain._value_mismatches`
only looks at a figure standing next to a citation.
"""
from __future__ import annotations

import pytest

from app import evidence, number_proof as NP


def _cell(value, *, unit=None, label="KPI", coord="Verification!I36", exact=False, **kw):
    return evidence.cell_ref(coord, label=label, value=value, unit=unit, exact=exact,
                             **kw).to_dict()


def _delta(value, *, unit="kWh/(m2a)", key="specific_heating_demand_kwh_m2"):
    before = evidence.cell_ref("Verification!I36", label=f"{key} before the change",
                               value=80.0, unit=unit, exact=True, field="before")
    after = evidence.cell_ref("Verification!I36", label=key, value=80.0 + value,
                              unit=unit, exact=True)
    return evidence.computed_ref("phpp_recalc_delta_scalar",
                                 label=f"{key} change (after minus before)",
                                 value=value, unit=unit, inputs=[before, after]).to_dict()


def _margin(value, *, unit="kWh/(m2a)", label="Primary Energy Renewable (PER)"):
    limit = evidence.cell_ref("Verification!R40", label=f"{label} workbook limit",
                              value=75.0, unit=unit)
    kpi = evidence.cell_ref("Verification!M40", label=label, value=75.0 - value, unit=unit)
    return evidence.computed_ref("kpi_limit_minus_value",
                                 label=f"{label} margin (limit minus value)",
                                 value=value, unit=unit, inputs=[limit, kpi]).to_dict()


def _passage(text):
    return evidence.passage_ref("BODYE criteria", label="Passive House criteria", text=text).to_dict()


def _verdicts(answer, ledger, questions=()):
    return [(v.figure.raw, v.status, v.reason)
            for v in NP.check(answer, ledger, questions).verdicts]


def _only(answer, ledger, questions=()):
    rows = _verdicts(answer, ledger, questions)
    assert len(rows) == 1, rows
    return rows[0][1:]


# ── the measured gap ─────────────────────────────────────────────────────────

def test_an_uncited_figure_with_no_ledger_entry_is_unbacked():
    """The 175 mm the live run published from `read_file` payload text."""
    report = NP.check("The wall insulation is 175 mm thick.",
                      [_cell(80.9877408, unit="kWh/(m2a)")])
    assert [(v.figure.raw, v.status) for v in report.verdicts] == [("175", "unbacked")]
    summary = report.summary()
    assert summary["unbacked_numbers"] == 1 and summary["numbers_checked"] == 1
    assert summary["unbacked_number_details"] == [
        {"figure": "175", "unit": "mm", "reason": "no_ledger_entry", "cited": None, "at": 23}]


def test_the_same_figure_is_backed_the_moment_a_ref_publishes_it():
    assert _only("The wall insulation is 175 mm thick.",
                 [_cell(175.0, unit="mm", label="Insulation thickness")]) == ("backed", "exact")


# ── the typed rules ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("written,rule", [
    ("80.9877408", "exact"),
    ("80.99", "rounded"),       # rounded to the precision written
    ("80.9877", "rounded"),     # the 4-dp display `brain._compact_ref` shows
    ("80.98", "rounded"),       # a truncated decimal tail
    ("81", "rounded"),          # two significant digits: an honest rounding
])
def test_exact_and_rounded(written, rule):
    ledger = [_cell(80.9877408, unit="kWh/(m2a)")]
    assert _only(f"Heating demand is {written} kWh/(m2a).", ledger) == ("backed", rule)


@pytest.mark.parametrize("written,value", [
    ("81.00", 80.9877408),   # hundredths stated, and 80.99 is the hundredths
    ("80.5", 80.9877408),    # inside 2 % — but no qualifier licenses a tolerance
    ("15", 15.9),            # an integer is not a truncation
    ("1", 0.6),              # one significant digit is not a rounding of anything
])
def test_a_figure_that_is_not_the_value_at_its_written_precision_is_unbacked(written, value):
    assert _only(f"The value is {written} kWh/(m2a).",
                 [_cell(value, unit="kWh/(m2a)")]) == ("unbacked", "no_ledger_entry")


@pytest.mark.parametrize("qualifier", [
    "about", "approximately", "roughly", "≈", "~", "ca.", "etwa", "rund", "aprox.",
    "alrededor de", "ungefähr",
])
def test_a_tolerance_needs_a_qualifier_word(qualifier):
    ledger = [_cell(80.9877408, unit="kWh/(m2a)")]
    assert _only(f"Heating demand is {qualifier} 80.5 kWh/(m2a).", ledger) == (
        "backed", "tolerance")


def test_a_qualifier_does_not_stretch_past_the_platform_tolerance():
    ledger = [_cell(80.9877408, unit="kWh/(m2a)")]
    assert _only("Heating demand is about 70 kWh/(m2a).", ledger)[0] == "unbacked"


@pytest.mark.parametrize("answer,ref", [
    ("The layer is 0.175 m thick.", _cell(175.0, unit="mm", label="thickness")),
    ("The layer is 175 mm thick.", _cell(0.175, unit="m", label="thickness")),
    ("The layer is 17.5 cm thick.", _cell(175.0, unit="mm", label="thickness")),
    ("The heating load is 2.79 kW.", _cell(2793.27521985196, unit="W", label="load")),
    ("Overheating is 0.27 %.", _cell(0.00273972602739726, label="Frequency of overheating")),
])
def test_a_conversion_licensed_by_the_written_unit_is_a_unit_alias(answer, ref):
    assert _only(answer, [ref]) == ("backed", "unit_alias")


@pytest.mark.parametrize("answer,unit", [
    ("n50 is 0.6 h⁻¹.", "1/h"),
    ("n50 is 0.6 1/h.", "h-1"),
    ("n50 is 0.6 /h.", "1/h"),
    ("Heating demand is 15 kWh/m²a.", "kWh/(m2a)"),
    ("U is 0.15 W/m²K.", "W/(m²K)"),
])
def test_spelling_aliases_are_the_same_unit_not_a_conversion(answer, unit):
    value = float(answer.split(" is ")[1].split()[0])
    assert _only(answer, [_cell(value, unit=unit)]) == ("backed", "exact")


def test_the_unit_is_compared_when_both_sides_state_one():
    """15 kWh/(m²a) is not backed by a 15 W/m² ref."""
    assert _only("The limit is 15 kWh/(m2a).", [_cell(15.0, unit="W/m2")])[0] == "unbacked"


def test_a_ref_without_a_unit_cannot_contradict_a_written_one():
    assert _only("The heating load is 2793.28 W.",
                 [_cell(2793.27521985196, label="Heating load PH")]) == ("backed", "rounded")


# ── sign-aware, with direction words ──────────────────────────────────────────

@pytest.mark.parametrize("answer", [
    "The change reduces heating demand by 1.37 kWh/(m2a).",
    "La demanda de calefacción baja 1,37 kWh/(m2a).",
    "Der Heizwärmebedarf sinkt um 1,37 kWh/(m2a).",
])
def test_a_magnitude_with_an_agreeing_direction_word_is_backed_by_a_negative_delta(answer):
    assert _only(answer, [_delta(-1.366094868029407)]) == ("backed", "sign")


def test_a_direction_word_that_contradicts_the_declared_convention_is_a_conflict():
    """'rises by 1.37' against a change of -1.37 is the claim the rule exists to refuse."""
    assert _only("The change raises heating demand by 1.37 kWh/(m2a).",
                 [_delta(-1.366094868029407)]) == ("unbacked", "sign_conflict")
    assert _only("The change lowers heating demand by 2.1 kWh/(m2a).",
                 [_delta(2.1)]) == ("unbacked", "sign_conflict")


def test_a_dropped_sign_with_no_direction_word_is_unbacked():
    assert _only("The change is 1.37 kWh/(m2a).", [_delta(-1.366094868029407)]) == (
        "unbacked", "no_ledger_entry")


def test_an_explicit_sign_is_compared_as_written():
    assert _only("The change is −1.37 kWh/(m2a).", [_delta(-1.366094868029407)]) == (
        "backed", "rounded")
    assert _only("The change is +1.37 kWh/(m2a).", [_delta(-1.366094868029407)])[0] == "unbacked"
    # A written "+" is a claim about the sign; a direction word does not overrule it.
    assert _only("The change is a reduction of +1.37 kWh/(m2a).",
                 [_delta(-1.366094868029407)])[0] == "unbacked"


def test_a_margin_follows_its_limit_minus_value_convention():
    """P1, 2026-09-30: '44.42 above' against a margin of -44.42 (limit minus value)."""
    margin = [_margin(-44.42171659336289)]
    assert _only("PER is 44.42 kWh/(m2a) above the limit.", margin) == ("backed", "sign")
    assert _only("PER is 44.42 kWh/(m2a) below the limit.", margin) == (
        "unbacked", "sign_conflict")


# ── the sign rule, held to the publication boundary's margin sign rule (#197) ──
#
# Merged with #197's stack: `brain._signed_by_direction` accepts an unsigned
# magnitude of a NEGATIVE MARGIN only with a whole direction word in the figure's
# OWN clause — a conjunction, an aside, another figure or citation ends it — and
# the review of #197 measured every phrasing in `REFUSED` passing a looser window.
# The every-number check must not call "backed" what the boundary refuses: its
# `sign` licence reads the same window (`brain._direction_windows`), and needs a
# label that declares what the sign means. Before the merge it read a wider clause
# and licensed five of #197's refusals — "above 75, so its margin is", the aside,
# "and heating 5 … over", the word before "and", and "exceeds the 75 … limit by"
# (measured: the wide-clause mutation turns exactly those five red) — and any
# negative ref with no declared convention.

from tests import test_value_mismatch_direction as direction  # noqa: E402

_MARGIN_IDS = {r["ref_id"] for r in direction.LEDGER
               if r.get("method") in {"compliance_margin", "kpi_limit_minus_value"}}


@pytest.mark.parametrize("text", direction.REFUSED)
def test_a_sign_the_boundary_refuses_on_a_margin_is_never_backed_by_sign_here(text):
    assert direction.brain._value_mismatches(text, direction.LEDGER), "the boundary refuses it"
    signed = [(v.figure.raw, v.ref) for v in NP.check(text, direction.LEDGER).verdicts
              if v.reason == "sign" and v.ref in _MARGIN_IDS]
    assert signed == []


@pytest.mark.parametrize("text", direction.ACCEPTED)
def test_a_sign_the_boundary_accepts_is_backed_by_sign_here_too(text):
    """The positive twin: an own-clause window that never finds a word would pass
    the refusal test above for nothing. "misses" names no direction this module can
    polarise, so it is not licensed — stricter than the boundary, never looser."""
    assert direction.brain._value_mismatches(text, direction.LEDGER) == []
    (verdict,) = [v for v in NP.check(text, direction.LEDGER).verdicts
                  if v.figure.cited == "c848e3f24da"]
    expected = ("unbacked", "no_ledger_entry") if "misses" in text else ("backed", "sign")
    assert (verdict.status, verdict.reason) == expected


@pytest.mark.parametrize("answer", [
    "Heating is above the limit and PER is 44.42 kWh/(m2a).",
    "PER is 44.42 kWh/(m2a) (heating is over target).",
    "PER exceeds the 75 kWh/(m2a) limit by 44.42 kWh/(m2a).",
])
def test_an_uncited_margin_magnitude_needs_the_word_in_its_own_clause(answer):
    assert _only_figure(answer, "44.42", [_margin(-44.42171659336289)]) == (
        "unbacked", "no_ledger_entry")


def test_the_own_clause_reads_on_after_the_citation_as_the_boundary_does():
    ref = _margin(-44.42171659336289)
    text = f"PER is 44.42 kWh/(m2a) [{ref['ref_id']}] above the limit."
    assert direction.brain._value_mismatches(text, [ref]) == []
    assert _only_figure(text, "44.42", [ref]) == ("backed", "sign")


def test_a_negative_ref_that_declares_no_convention_is_never_licensed_by_a_word():
    """#197: a rule that cannot tell which direction a word names is not let near a
    sign. A ψ-value of −0.05 W/(mK) says nothing about "reduces"."""
    psi = _cell(-0.05, unit="W/(mK)", label="Psi value EW-1 junction",
                coord="Thermal bridges!P12")
    assert _only("The junction reduces losses by 0.05 W/(mK).", [psi]) == (
        "unbacked", "no_ledger_entry")
    assert _only("The junction's psi is −0.05 W/(mK).", [psi]) == ("backed", "exact")


def _only_figure(answer, raw, ledger):
    (verdict,) = [v for v in NP.check(answer, ledger).verdicts if v.figure.raw == raw]
    return verdict.status, verdict.reason


# ── quoted evidence, and what is never evidence ───────────────────────────────

def test_a_figure_quoted_in_a_passage_is_backed_by_the_passage():
    ledger = [_passage("The heating demand must not exceed 15 kWh/(m²a).")]
    assert _only("The criterion is 15 kWh/(m²a).", ledger) == ("backed", "quoted")


def test_a_number_in_a_label_is_never_evidence():
    """cf2a6de took quotable numbers out of labels so a label cannot serve as one."""
    ledger = [evidence.record_ref("memory", "n", label="n50 target 0.45 per hour").to_dict()]
    assert _only("The target is 0.45 1/h.", ledger)[0] == "unbacked"


def test_the_cited_ref_is_tried_first():
    ref = _cell(80.9877408, unit="kWh/(m2a)")
    other = _cell(80.9877408, unit="kWh/(m2a)", coord="Heating!A1", label="Other")
    report = NP.check(f"Heating demand is 80.99 kWh/(m2a) [{ref['ref_id']}].", [other, ref])
    (verdict,) = report.verdicts
    assert (verdict.status, verdict.ref, verdict.figure.cited) == (
        "backed", ref["ref_id"], ref["ref_id"])


# ── locale: read in the answer's language, as the boundary reads it (#200) ────
#
# Merged with #200: a number is read ONCE, in the answer's language (`lang=`, which
# the loop fills from `brain._answer_lang`), by `numeric_text.normalise_number` —
# the reading the publication boundary gives the same figure. Reading both ways
# let a figure wrong by a factor of 1000 in the reader's own convention count as
# backed ("9,726 %" in English against 9.726).

@pytest.mark.parametrize("answer,value,unit,lang,status", [
    ("La frecuencia de sobrecalentamiento es 9,726 %.", 9.726027397260275, "%", "es", "backed"),
    ("Die Überhitzungshäufigkeit beträgt 9,726 %.", 9.726027397260275, "%", "de", "backed"),
    ("The overheating frequency is 9,726 %.", 9.726027397260275, "%", "en", "unbacked"),
    ("The overheating frequency is 9,726 %.", 9.726027397260275, "%", None, "unbacked"),
    ("The floor area is 11,422 m².", 11422.0, "m2", "en", "backed"),
    ("La superficie es 11,422 m².", 11422.0, "m2", "es", "unbacked"),
])
def test_a_lone_comma_group_is_read_in_the_answers_language(answer, value, unit, lang, status):
    assert NP.check(answer, [_cell(value, unit=unit)], lang=lang).verdicts[0].status == status


@pytest.mark.parametrize("lang", ["en", "es", "de", None])
def test_a_lone_dot_group_is_a_decimal_in_every_language(lang):
    """#200's mirror case, unchanged and unmeasured there: "11.422" is 11.422 to the
    boundary in every language, so it does not back 11422 here either. A German area
    of 11 422 m² written "11.422 m²" is flagged — the stricter reading, left for the
    recorded false-flag adjudication rather than guessed."""
    assert NP.check("Die Fläche beträgt 11.422 m².", [_cell(11422.0, unit="m2")],
                    lang=lang).verdicts[0].status == "unbacked"
    assert NP.check("Die Fläche beträgt 11.422 m².", [_cell(11.422, unit="m2")],
                    lang=lang).verdicts[0].status == "backed"


def test_the_users_own_number_is_read_in_the_same_language():
    """The question exemption compares values, so the question is read like the answer."""
    report = NP.check("La frecuencia es 9,726 %.", [], ["¿Es 9,726 % aceptable?"], lang="es")
    assert [(v.status, v.reason) for v in report.verdicts] == [("exempt", "question")]


# ── exemptions ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("answer,reason", [
    ("Measured in 2026 on site.", "year"),
    ("The method is ISO 52016-1 throughout.", "standard"),
    ("Loads follow EN 12831 here.", "standard"),
    ("See DIN 4108-2 for this.", "standard"),
    ("This is PHPP 10.6 output.", "version"),
    ("The 2nd variant is cheaper.", "ordinal"),
    ("La 2.ª variante es mejor.", "ordinal"),
    ("Variante 3 ist günstiger.", "ordinal"),
    ("Go back to step 2 first.", "ordinal"),
    ("Véase la página 12 del manual.", "ordinal"),
    ("1. Heating demand first", "list_marker"),
    ("There are 3 variants.", "count"),
])
def test_what_is_not_a_claim_about_the_evidence_is_exempt(answer, reason):
    assert _only(answer, []) == ("exempt", reason)


def test_a_number_the_user_wrote_is_exempt():
    assert _only("With a U-value of 0.10 W/(m2K) the wall passes.", [],
                 ["What if the wall U-value were 0,10?"]) == ("exempt", "question")


@pytest.mark.parametrize("answer", [
    "Heating demand is 12.0 kWh/(m2a).",   # a decimal point is a measurement
    "The ratio is 3.0 here.",              # ... even with no unit and a small value
    "The load limit is 10 W/m2.",          # so is a unit
    "Consumption is 2000 kWh/a.",          # a year-shaped figure with a unit is not a year
])
def test_the_exemption_reads_the_written_form_never_the_value(answer):
    assert _only(answer, [])[0] == "unbacked"


@pytest.mark.parametrize("answer", [
    "See [c9f3a1b2c7d] and Heating!M40.",
    "Area in m2, n50 in h-1, dated 2026-09-30.",
    "Open `PLATFORM_BRAIN_MAX_ROUNDS=12` or https://example.org/page/15 for details.",
])
def test_ids_coordinates_units_dates_code_and_urls_are_not_figures(answer):
    assert [v for v in _verdicts(answer, []) if v[1] != "exempt"] == []


def test_the_unit_of_one_figure_is_not_read_as_the_next_figure():
    """'0.6 1/h' is one figure; the 1 of 1/h is its unit."""
    assert [row[0] for row in _verdicts("n50 is 0.6 1/h.", [_cell(0.6, unit="1/h")])] == ["0.6"]


def test_check_never_raises_on_garbage():
    assert NP.check("1.2.3 ,,, 30.09.2026 −− 1 000 00", [{"value": {"a": [1, "x"]}}, {}])


# ── the action: telemetry by default, per number when enabled ────────────────

def _unbacked_report(answer):
    return NP.check(answer, [_cell(80.9877408, unit="kWh/(m2a)")])


def test_telemetry_never_changes_the_answer():
    answer = "Heating demand is 80.99 kWh/(m2a); the insulation is 175 mm."
    assert NP.act(answer, _unbacked_report(answer), "telemetry") == (answer, 0)
    assert NP.act(answer, _unbacked_report(answer), "nonsense") == (answer, 0)


def test_mark_acts_on_the_unbacked_number_and_nothing_else():
    answer = "Heating demand is 80.99 kWh/(m2a); the insulation is 175 mm."
    out, n = NP.act(answer, _unbacked_report(answer), "mark", "en")
    assert n == 1
    assert out == "Heating demand is 80.99 kWh/(m2a); the insulation is 175 mm (unverified)."


def test_strip_removes_the_unbacked_number_and_its_unit_only():
    answer = "Heating demand is 80.99 kWh/(m2a); el aislamiento es de 175 mm."
    out, n = NP.act(answer, _unbacked_report(answer), "strip", "es")
    assert n == 1
    assert out == ("Heating demand is 80.99 kWh/(m2a); el aislamiento es de "
                   "(valor omitido: sin evidencia).")


# ── false flags adjudicated on the 2026-09-30 live run ────────────────────────

def test_an_explicit_sign_that_matches_is_never_a_conflict():
    """W1-es: "el margen (límite menos valor) es −51,0" — the written sign agrees with
    the ref; "menos" there is "minus", not a direction. A written sign wins."""
    assert _only("El margen (límite menos valor) es −51,0 kWh/(m²·a).",
                 [_margin(-50.98774080038167, label="Specific Space Heating Demand")]) == (
        "backed", "rounded")


@pytest.mark.parametrize("answer", [
    "The ventilation unit is 99ud-Compact, selected in the Compact sheet.",
    "Glazing is 01ud-Flora throughout.",
])
def test_digits_glued_to_a_name_are_an_identifier_not_a_figure(answer):
    assert _only(answer, []) == ("exempt", "identifier")


@pytest.mark.parametrize("answer", [
    "One evaluate_change call costs about 55 s of tool time.",
    "One sweep_changes call, ~415 s, three variants.",
    "Tarda unos 90 segundos.",
    "Das dauert etwa 2 Minuten.",
])
def test_a_tool_duration_is_not_a_claim_about_the_building(answer):
    assert _only(answer, []) == ("exempt", "duration")


def test_a_glued_unit_is_still_a_unit():
    assert _only("The layer is 175mm thick.", [_cell(175.0, unit="mm")]) == ("backed", "exact")


# ── what a ref is: the labels the toolkit actually writes ─────────────────────

@pytest.mark.parametrize("label,field,role", [
    ("heating_load_w_m2 before the change", "before", "before"),
    ("specific_heating_demand_kwh_m2 after the change", None, "after"),
    ("heating_load_w_m2 after variant 2", None, "after"),
    ("wall_u input before the applied change", "before", "before"),
    ("wall_u input after the applied change", "after", "after"),
    ("heating_load_w_m2 change (after minus before)", None, "delta"),
    ("specific_heating_demand_kwh_m2 delta variant 2 (after minus before)", None, "delta"),
    ("Primary Energy Renewable (PER) margin (limit minus value)", None, "margin"),
    ("Primary Energy Renewable (PER) excess above limit (value minus limit)", None, "excess"),
    ("Pressurization Airtightness (n50) workbook limit", None, "limit"),
    ("Peak Heating Load fallback limit (not from workbook)", None, "limit"),
    ("Specific Space Heating Demand", None, "value"),
])
def test_a_refs_reading_comes_from_the_label_the_toolkit_wrote(label, field, role):
    assert NP.ref_role({"label": label, "field": field}) == role


@pytest.mark.parametrize("a,b,same", [
    ("specific_heating_demand", "Specific Space Heating Demand workbook limit", True),
    ("heating_load_w_m2 before the change", "heating_load_w_m2 change (after minus before)", True),
    ("Specific Space Heating Demand", "specific_heating_demand_kwh_m2 before the change", True),
    ("wall (Ground Floor External Walls EW-2) U-value before the change",
     "wall (First Floor External Walls EW-1) U-value before the change", False),
    ("heating_load_w_m2 before the change", "Internal heat gains after the change", False),
    ("Heating load PH [Heating load!Q90]", "Specific Space Heating Demand", False),
])
def test_two_refs_name_the_same_quantity_only_when_their_labels_do(a, b, same):
    assert NP.same_subject({"label": a}, {"label": b}) is same


# ── one tolerance on the platform ─────────────────────────────────────────────

def test_the_publication_boundary_uses_this_modules_tolerance(monkeypatch):
    """`brain._value_mismatches` and the qualifier rule share ONE tolerance.

    Break it on purpose: collapse `within_tolerance` to exact equality and the
    publication boundary must start rejecting a figure it accepted by tolerance.
    """
    from app import brain

    ref = _cell(80.9877408, unit="kWh/(m2a)")
    answer = f"Heating demand is 80.5 kWh/(m2a) [{ref['ref_id']}]."
    assert brain._value_mismatches(answer, [ref]) == []
    monkeypatch.setattr(NP, "within_tolerance", lambda stated, target: stated == target)
    assert len(brain._value_mismatches(answer, [ref])) == 1
