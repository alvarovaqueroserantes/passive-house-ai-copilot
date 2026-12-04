"""CiteFix, deterministic: a mis-cited figure re-pointed at the one ref that holds it.

Measured 2026-09-30 (live agent eval v2, k=3, 171 attempts): 33 attempts ended
`integrity_fallback`, the whole answer withheld over one figure. Mined from the
record's `citation_value_mismatch_details`, the shapes a swap can fix:

  * C1-es: an after-change value cited against the BEFORE ref — "28.16 W/m2" against
    `heating_load_w_m2 before the change` = 31.49, while `... after the change` =
    28.1638 sits in the same ledger;
  * W4: a margin (0.4) cited against the workbook limit (1.0);
  * P1: "44.42 above" cited against a margin of −44.42, while read_file publishes
    `excess above limit (value minus limit)` = +44.42 beside it.

And the rule is narrow on purpose: one candidate or nothing. Zero or two candidates
keep today's behaviour — the answer is withheld.

Also here: the canonical unit table (`brain._UNIT_ALIASES`), whose gaps withheld
three CORRECT answers in the same run (2793.28 W, 221.75 m³/h, 85.85 kKh/a), and the
loop wiring of `app.number_proof` as telemetry.
"""
from __future__ import annotations

import pytest

from app import brain, evidence, main
from app.settings import settings
from tests.test_brain import (  # noqa: F401 -- pytest fixtures are deliberately imported
    _chunk, _clean_carry, _tc, ask as scripted_ask, store,
)


def _row(ref):
    return ref.to_dict()


BEFORE = evidence.cell_ref("Verification!M39", label="heating_load_w_m2 before the change",
                           value=31.4912651618034, unit="W/m2", exact=True, field="before")
AFTER = evidence.cell_ref("Verification!M39", label="heating_load_w_m2 after variant",
                          value=28.16378211, unit="W/m2", exact=True)
LIMIT = evidence.cell_ref("Verification!R41", label="Pressurization Airtightness (n50) workbook limit",
                          value=1.0, unit="1/h")
N50 = evidence.cell_ref("Verification!M41", label="Pressurization Airtightness (n50)",
                        value=0.6, unit="1/h")
N50_MARGIN = evidence.computed_ref(
    "kpi_limit_minus_value", label="Pressurization Airtightness (n50) margin (limit minus value)",
    inputs=[LIMIT, N50], value=0.4, unit="1/h")
PER = evidence.cell_ref("Verification!M40", label="Primary Energy Renewable (PER)",
                        value=119.42171659336289, unit="kWh/(m2a)")
PER_LIMIT = evidence.cell_ref("Verification!R40", label="Primary Energy Renewable (PER) workbook limit",
                              value=75.0, unit="kWh/(m2a)")
PER_MARGIN = evidence.computed_ref(
    "kpi_limit_minus_value", label="Primary Energy Renewable (PER) margin (limit minus value)",
    inputs=[PER_LIMIT, PER], value=-44.42171659336289, unit="kWh/(m2a)")
PER_EXCESS = evidence.computed_ref(
    "kpi_value_above_limit", label="Primary Energy Renewable (PER) excess above limit (value minus limit)",
    inputs=[PER, PER_LIMIT], value=44.42171659336289, unit="kWh/(m2a)")

LEDGER = [_row(r) for r in (BEFORE, AFTER, LIMIT, N50, N50_MARGIN,
                            PER, PER_LIMIT, PER_MARGIN, PER_EXCESS)]


def _swap(answer, ledger=LEDGER):
    return brain._swap_miscitations(answer, ledger)


# ── the swap ──────────────────────────────────────────────────────────────────

def test_an_after_value_cited_against_the_before_ref_is_repointed():
    """C1-es, attempt 1: the after-change heating load cited against the before ref."""
    answer = f"The heating load drops: the new value is 28.16 W/m2 [{BEFORE.ref_id}]."
    assert len(brain._value_mismatches(answer, LEDGER)) == 1
    fixed, swaps, skipped = _swap(answer)
    assert fixed == f"The heating load drops: the new value is 28.16 W/m2 [{AFTER.ref_id}]."
    assert brain._value_mismatches(fixed, LEDGER) == []
    assert skipped == {"ambiguous": 0, "unmatched": 0}
    (swap,) = swaps
    assert {k: swap[k] for k in ("figure", "from", "to", "from_label", "to_label")} == {
        "figure": 28.16, "from": BEFORE.ref_id, "to": AFTER.ref_id,
        "from_label": BEFORE.label, "to_label": AFTER.label}
    # The clause travels with the proposal, so a withheld draft can be adjudicated.
    assert "the new value is 28.16 W/m2" in swap["context"]


def test_a_margin_cited_against_the_limit_is_repointed():
    """W4, attempts 1 and 2: 0.4 (the margin) cited against the limit 1.0."""
    fixed, swaps, _ = _swap(f"n50 has a headroom of 0.4 1/h [{LIMIT.ref_id}].")
    assert f"[{N50_MARGIN.ref_id}]" in fixed and len(swaps) == 1


def test_p1_with_a_direction_word_in_its_clause_passes_the_margin_sign_rule_unswapped():
    """P1, attempt 3, as written: "exceeds the limit by 44.42 above [margin −44.42]".

    Since #197 the boundary's margin sign rule (`brain._signed_by_direction`) accepts
    an unsigned magnitude of a NEGATIVE MARGIN with a whole direction word in the
    figure's own clause — "exceeds" here. The sentence is right and cites the signed
    ref, so there is no mismatch left for a swap to repair, and none is proposed.
    """
    answer = f"PER exceeds the limit by 44.42 above [{PER_MARGIN.ref_id}]."
    assert brain._value_mismatches(answer, LEDGER) == []
    assert _swap(answer) == (answer, [], {"ambiguous": 0, "unmatched": 0})


def test_a_direction_word_is_not_a_unit_and_the_excess_ref_is_found():
    """P1's shape with the direction word ONLY between figure and citation.

    'above' is not a unit — no more than 'limit' or 'baseline' are — so the figure
    is compared as a value. The margin sign rule reads the figure's clause OUTSIDE
    the figure-and-citation pair (`brain._direction_windows`) and finds no word
    there, so the unsigned 44.42 disagrees with −44.42, and the one ref holding
    +44.42 is the swap target.
    """
    answer = f"PER is 44.42 above [{PER_MARGIN.ref_id}]."
    (mismatch,) = brain._value_mismatches(answer, LEDGER)
    assert mismatch.get("reason") != "unit_unknown"
    fixed, swaps, _ = _swap(answer)
    assert f"[{PER_EXCESS.ref_id}]" in fixed and brain._value_mismatches(fixed, LEDGER) == []


def test_two_candidates_keep_todays_behaviour():
    # Two after-values of the same quantity holding the same number: either could be meant.
    twin = _row(evidence.cell_ref("Heating!M39", label="heating_load_w_m2 after variant",
                                  value=28.16378211, unit="W/m2", exact=True))
    answer = f"The heating load drops: the new value is 28.16 W/m2 [{BEFORE.ref_id}]."
    fixed, swaps, skipped = _swap(answer, LEDGER + [twin])
    assert (fixed, swaps, skipped) == (answer, [], {"ambiguous": 1, "unmatched": 0})


def test_zero_candidates_keep_todays_behaviour():
    """C5, attempt 3: the 10 W/m² LIMIT cited against a value — no limit ref exists."""
    answer = f"The limit is 10 W/m2 [{BEFORE.ref_id}]."
    fixed, swaps, skipped = _swap(answer)
    assert (fixed, swaps, skipped) == (answer, [], {"ambiguous": 0, "unmatched": 1})


@pytest.mark.parametrize("written", ["0.4 1/h", "0.4"])
def test_a_candidate_must_share_the_subject_unit(written):
    """Same number, wrong quantity: 0.4 m is not n50's 0.4 1/h.

    With no unit written the subject is the CITED ref's unit — the boundary's
    re-check compares the bare number only, so this filter is what refuses it.
    """
    same_subject_other_unit = evidence.cell_ref(
        "Areas!B2", label="Pressurization Airtightness (n50) margin (limit minus value)",
        value=0.4, unit="m")
    ledger = [_row(LIMIT), _row(same_subject_other_unit)]
    answer = f"n50 has a headroom of {written} [{LIMIT.ref_id}]."
    assert _swap(answer, ledger) == (answer, [], {"ambiguous": 0, "unmatched": 1})


# ── a right number behind a wrong id, never a wrong number behind a right id ─
#
# Review, 2026-09-30: matching on value alone cannot tell the two apart, and the
# second is a wrong claim the old boundary withheld. Each case below was published
# with 0 mismatches by the first version of the swap.

def test_transposed_before_and_after_figures_are_never_swapped():
    """"rises from 28.16 to 31.49" with correct ids is a WRONG claim: it falls."""
    answer = (f"The heating load rises from 28.16 W/m2 [{BEFORE.ref_id}] "
              f"to 31.49 W/m2 [{AFTER.ref_id}].")
    fixed, swaps, skipped = _swap(answer)
    assert (fixed, swaps) == (answer, []) and skipped["unmatched"] == 2


def test_a_limit_stated_as_the_value_is_never_swapped_onto_the_limit():
    hd = evidence.cell_ref("Verification!I36", label="Specific Space Heating Demand",
                           value=14.2, unit="kWh/(m2a)")
    limit = evidence.cell_ref("Verification!R36",
                              label="Specific Space Heating Demand workbook limit",
                              value=15.0, unit="kWh/(m2a)")
    answer = f"The heating demand is 15 kWh/(m2a) [{hd.ref_id}], so it passes."
    assert brain._value_mismatches(answer, [_row(hd)]), "the draft must actually mismatch"
    assert _swap(answer, [_row(hd), _row(limit)])[1] == []


def test_a_value_stated_as_the_headroom_is_never_swapped_onto_the_value():
    """n50 = 0.4, limit 1.0, margin 0.6: "headroom of 0.4" is wrong, not mis-cited."""
    n50 = evidence.cell_ref("Verification!M41", label="Pressurization Airtightness (n50)",
                            value=0.4, unit="1/h")
    margin = evidence.computed_ref(
        "kpi_limit_minus_value",
        label="Pressurization Airtightness (n50) margin (limit minus value)",
        inputs=[LIMIT, n50], value=0.6, unit="1/h")
    answer = f"n50 has a headroom of 0.4 1/h [{LIMIT.ref_id}]."
    assert brain._value_mismatches(answer, [_row(LIMIT)]), "the draft must actually mismatch"
    assert _swap(answer, [_row(LIMIT), _row(n50), _row(margin)])[1] == []


def test_a_different_quantity_with_the_same_unit_and_value_is_never_a_candidate():
    # Same unit, same value, same READING (after the change): only the subject differs.
    gains = evidence.cell_ref("Heating!M60", label="Internal heat gains after the change",
                              value=28.16378211, unit="W/m2", exact=True, field="after")
    answer = f"The heating load drops: the new value is 28.16 W/m2 [{BEFORE.ref_id}]."
    assert brain._value_mismatches(answer, [_row(BEFORE)]), "the draft must actually mismatch"
    assert _swap(answer, [_row(BEFORE), _row(gains)])[1] == []


def test_the_value_of_another_wall_is_a_different_subject():
    ew2_before = evidence.cell_ref(
        "U-values!R80", label="wall (Ground Floor External Walls EW-2) U-value before the change",
        value=0.1996, unit="W/(m²K)", exact=True, field="before")
    ew1_after = evidence.cell_ref(
        "U-values!R78", label="wall (First Floor External Walls EW-1) U-value after the change",
        value=0.1008, unit="W/(m²K)", exact=True, field="after")
    ew2_after = evidence.cell_ref(
        "U-values!R80", label="wall (Ground Floor External Walls EW-2) U-value after the change",
        value=0.1037, unit="W/(m²K)", exact=True, field="after")
    answer = f"EW-1 before: 0.1996 W/(m²K) [{ew1_after.ref_id}]."
    ledger = [_row(ew2_before), _row(ew1_after), _row(ew2_after)]
    assert brain._value_mismatches(answer, ledger), "the draft must actually mismatch"
    assert _swap(answer, ledger)[1] == []


def test_two_figures_trading_ids_are_a_transposition():
    """Which half is wrong — the numbers or the ids — is not something to guess."""
    a = evidence.cell_ref("Verification!I36", label="heating demand variant A",
                          value=10.0, unit="kWh/(m2a)")
    b = evidence.cell_ref("Verification!I37", label="heating demand variant B",
                          value=20.0, unit="kWh/(m2a)")
    answer = (f"Variant A needs 20 kWh/(m2a) [{a.ref_id}] and variant B needs "
              f"10 kWh/(m2a) [{b.ref_id}].")
    fixed, swaps, skipped = _swap(answer, [_row(a), _row(b)])
    assert (fixed, swaps) == (answer, []) and skipped["unmatched"] == 2


def test_a_figure_whose_reading_the_prose_leaves_open_is_not_swapped():
    """"margin: 44.42 above" announces the margin (the cited reading) AND the excess."""
    answer = f"PER margin: 44.42 above [{PER_MARGIN.ref_id}]."
    assert brain._value_mismatches(answer, LEDGER), "the draft must actually mismatch"
    assert _swap(answer)[1] == []


# Review, round two: each of these was re-pointed by the second version of the
# rules into a published falsehood. Labels are the toolkit's real shapes.
HD = evidence.cell_ref("Verification!I36", label="Specific Space Heating Demand",
                       value=15.0, unit="kWh/(m2a)")
HD_AFTER = evidence.cell_ref("Verification!I36", label="specific_heating_demand_kwh_m2 after the change",
                             value=14.2, unit="kWh/(m2a)", exact=True, field="after")
HD_BEFORE = evidence.cell_ref("Verification!I36",
                              label="specific_heating_demand_kwh_m2 before the change",
                              value=15.0, unit="kWh/(m2a)", exact=True, field="before")
HD_142 = evidence.cell_ref("Verification!I36", label="Specific Space Heating Demand",
                           value=14.2, unit="kWh/(m2a)")
HD_LIMIT = evidence.cell_ref("Verification!R36", label="Specific Space Heating Demand workbook limit",
                             value=15.0, unit="kWh/(m2a)")
HD_LIMIT_142 = evidence.cell_ref("Verification!R36",
                                 label="Specific Space Heating Demand workbook limit",
                                 value=14.2, unit="kWh/(m2a)")
N50_06 = evidence.cell_ref("Verification!M41", label="Pressurization Airtightness (n50)",
                           value=0.6, unit="1/h")
EW1_AFTER = evidence.cell_ref("U-values!R78", label="wall (External Walls EW-1) U-value after the change",
                              value=0.12, unit="W/(m²K)", exact=True, field="after")
EW2_BEFORE = evidence.cell_ref("U-values!R80", label="wall (External Walls EW-2) U-value before the change",
                               value=0.25, unit="W/(m²K)", exact=True, field="before")
SWEEP_BEFORE = evidence.cell_ref("Verification!I36",
                                 label="specific_heating_demand_kwh_m2 before the change",
                                 value=15.0, unit="kWh/(m2a)", exact=True, field="before")
SWEEP_V2 = evidence.cell_ref("Verification!I36",
                             label="specific_heating_demand_kwh_m2 after variant 2",
                             value=13.1, unit="kWh/(m2a)", exact=True)
FILE1 = evidence.cell_ref("Verification!M38", label="v1.xlsx: Heating demand", value=20.0,
                          unit="kWh/(m2a)")
FILE2 = evidence.cell_ref("Verification!M38", label="v2.xlsx: Heating demand", value=13.1,
                          unit="kWh/(m2a)")

ROUND_TWO = [
    ("n50 is well below the limit at 0.4 1/h [{c}].", N50_06, [LIMIT, N50_06, N50_MARGIN]),
    ("PER is above the limit at 44.42 kWh/(m2a) [{c}].", PER, [PER, PER_LIMIT, PER_MARGIN, PER_EXCESS]),
    ("The heating demand meets the criterion with 15 kWh/(m2a) [{c}].", HD_142, [HD_142, HD_LIMIT]),
    ("According to the workbook the heating demand is 14.2 kWh/(m2a) [{c}].", HD, [HD, HD_AFTER]),
    ("Due to the insulation the heating demand is 14.2 kWh/(m2a) [{c}].", HD, [HD, HD_AFTER]),
    ("Auf die EBF bezogen beträgt der Heizwärmebedarf 14,2 kWh/(m2a) [{c}].", HD, [HD, HD_AFTER]),
    ("Hasta hoy la demanda es 14,2 kWh/(m2a) [{c}].", HD, [HD, HD_AFTER]),
    ("Der Heizwärmebedarf von 15 kWh/(m2a) [{c}].", HD_AFTER, [HD_AFTER, HD_BEFORE]),
    ("The heating demand target is 14.2 kWh/(m2a) [{c}].", HD_LIMIT, [HD_LIMIT, HD_142]),
    ("BODYE caps heating demand at 14.2 kWh/(m2a) [{c}].", HD_LIMIT, [HD_LIMIT, HD_142]),
    ("The EW-1 wall improves from 0.25 W/(m²K) [{c}].", EW1_AFTER, [EW1_AFTER, EW2_BEFORE]),
    ("Variant 1 brings it to 13.1 kWh/(m2a) [{c}].", SWEEP_BEFORE, [SWEEP_BEFORE, SWEEP_V2]),
    ("The first file needs 13.1 kWh/(m2a) [{c}].", FILE1, [FILE1, FILE2]),
    ("Der Heizwärmebedarf von 15 kWh/(m2a) [{c}].", HD_AFTER, [HD_AFTER, HD]),
]


@pytest.mark.parametrize("template,cited,ledger", ROUND_TWO,
                         ids=[t[0][:40] for t in ROUND_TWO])
def test_a_wrong_number_behind_a_right_id_is_never_swapped(template, cited, ledger):
    answer = template.format(c=cited.ref_id)
    assert brain._value_mismatches(answer, [_row(r) for r in ledger]), "not a mismatch"
    assert _swap(answer, [_row(r) for r in ledger])[1] == []


def test_a_role_word_rules_out_a_plain_value():
    """"the limit of 15" is not the heating demand, however many refs hold 15."""
    other_read = evidence.cell_ref("Verification!I36", label="specific_heating_demand",
                                   value=15.0, unit="kWh/(m2a)")
    answer = f"The limit of 15 kWh/(m2a) [{HD_142.ref_id}] applies here."
    ledger = [_row(HD_142), _row(other_read)]
    assert brain._value_mismatches(answer, ledger), "the draft must actually mismatch"
    assert _swap(answer, ledger)[1] == []


def test_a_short_preposition_announces_nothing():
    """"falls to" may well be a right number behind a wrong id — but "to" also opens
    "according to" and "due to", so it is not evidence of anything."""
    answer = f"The heating load falls to 28.16 W/m2 [{BEFORE.ref_id}]."
    assert brain._value_mismatches(answer, LEDGER), "the draft must actually mismatch"
    assert _swap(answer)[1] == []


def test_identifiers_alone_tell_two_walls_apart():
    """Labels identical but for EW-1 / EW-2 — only the identifier refuses."""
    ew2_after = evidence.cell_ref("U-values!R80", label="wall (External Walls EW-2) U-value after the change",
                                  value=0.12, unit="W/(m²K)", exact=True, field="after")
    ew1_before = evidence.cell_ref("U-values!R78", label="wall (External Walls EW-1) U-value before the change",
                                   value=0.2, unit="W/(m²K)", exact=True, field="before")
    answer = f"EW-2 before: 0.25 W/(m²K) [{ew2_after.ref_id}]."
    assert _swap(answer, [_row(ew2_after), _row(ew1_before), _row(EW2_BEFORE)])[1] != []
    assert _swap(answer, [_row(ew2_after), _row(ew1_before)])[1] == []


def test_a_numeric_ref_without_an_id_cannot_cost_the_answer():
    answer = f"The heating load drops: the new value is 28.16 W/m2 [{BEFORE.ref_id}]."
    stray = {"label": "heating_load_w_m2 after variant", "value": 28.16378211, "unit": "W/m2"}
    fixed, swaps, _ = _swap(answer, LEDGER + [stray])
    assert f"[{AFTER.ref_id}]" in fixed and len(swaps) == 1


def test_a_candidate_must_hold_the_figure_at_its_written_precision():
    """Within 2 % is not "holds the figure": 28.16 is not a writing of 28.4."""
    near = _row(evidence.cell_ref("Verification!M39", label="heating_load_w_m2 after variant",
                                  value=28.4, unit="W/m2", exact=True))
    answer = f"The heating load drops: the new value is 28.16 W/m2 [{BEFORE.ref_id}]."
    assert brain._value_mismatches(answer, [_row(BEFORE)]), "the draft must actually mismatch"
    assert _swap(answer, [_row(BEFORE), near])[1] == []


def test_an_unknown_written_unit_is_never_swapped():
    """0.4 is held by the n50 margin, but "hours" is not a unit anything can confirm."""
    answer = f"n50 has a headroom of 0.4 hours [{LIMIT.ref_id}]."
    fixed, swaps, skipped = _swap(answer)
    assert (fixed, swaps) == (answer, []) and skipped["unmatched"] == 1


# ── a decimal comma is a decimal in the answer's own language ──────────────────
#
# Measured 2026-09-30 (live eval, swap on): two German answers were withheld ONLY
# because the boundary read a three-decimal comma as grouping — "−11,721" as
# −11721 against a change of −11.72, "32,193" as 32193 against 32.19. The
# baseline had the same shape ("9,726 %").
#
# COMPOSED WITH #200 (merge of fix/j01-decimal-comma-mismatch): the figure is read
# ONCE, in the answer's language (`brain._answer_lang` → `lang=`), never on "either
# reading". Either-reading also accepted English "9,726 %" against 9.726 and
# "1.234" against 1234 — a factor-of-1000 error behind a right id — which #200 pins
# as still withheld. The two German answers are released by the language rule.

@pytest.mark.parametrize("written,value,unit,lang", [
    ("sinkt um −11,721 kWh/(m2a)", -11.720980502632997, "kWh/(m2a)", "de"),   # C1-de try2
    ("beträgt 32,193 W/K", 32.193024310033515, "W/K", "de"),                    # P1-de try3
    ("es 9,726 %", 9.726027397260275, "%", "es"),                               # C2-es baseline
    ("is 11,721 kWh/a", 11721.0, "kWh/a", "en"),                                # English grouping
    ("is 11,721 kWh/a", 11721.0, "kWh/a", None),                                # undetected: English
])
def test_an_ambiguous_group_is_read_in_the_answers_language(written, value, unit, lang):
    ref = _row(evidence.cell_ref("Heating!A1", label="x", value=value, unit=unit))
    assert brain._value_mismatches(f"Der Wert {written} [{ref['ref_id']}].", [ref],
                                   lang=lang) == []


@pytest.mark.parametrize("written,value,lang", [
    ("−11,721", -11.720980502632997, "en"),    # English reads −11721: not −11.72
    ("−11,721", -11.720980502632997, None),    # nor does an undetected language
    ("9,726", 9.726027397260275, "en"),        # #200's own control: 9726 ≠ 9.726
    ("11,721", 11721.0, "de"),                 # German reads 11.721: not 11721
])
def test_the_other_languages_reading_never_rescues_a_figure(written, value, lang):
    """The mutation this pins: accepting a figure when EITHER reading agrees (8c42f03)."""
    ref = _row(evidence.cell_ref("Heating!A1", label="x", value=value, unit="kWh/(m2a)"))
    assert len(brain._value_mismatches(f"Es sind {written} kWh/(m2a) [{ref['ref_id']}].", [ref],
                                       lang=lang)) == 1


@pytest.mark.parametrize("written,value,lang",
                         [("−11,721", -13.5, "de"), ("11,721", 5000.0, "en"),
                          ("11,721", 5000.0, "de")])
def test_a_wrong_figure_still_mismatches_in_every_language(written, value, lang):
    ref = _row(evidence.cell_ref("Heating!A1", label="x", value=value, unit="kWh/(m2a)"))
    assert len(brain._value_mismatches(f"Es sind {written} kWh/(m2a) [{ref['ref_id']}].", [ref],
                                       lang=lang)) == 1


def test_the_swap_and_the_boundary_read_a_decimal_comma_the_same_way():
    """"9,726 %" holds 9.726 in Spanish for `number_proof.holds` AND for the boundary,
    so the swap may re-point it — the re-check has the last word and agrees. In an
    undetected language both read 9726, so neither the boundary nor the swap moves it."""
    freq = _row(evidence.cell_ref("Verification!I40", label="Frequency of overheating after the change",
                                  value=9.726027397260275, unit="%", exact=True))
    wrong = _row(evidence.cell_ref("Verification!I40", label="Frequency of overheating before the change",
                                   value=2.0, unit="%", exact=True, field="before"))
    answer = f"La frecuencia nueva es 9,726 % [{wrong['ref_id']}]."
    assert brain._value_mismatches(answer, [wrong], lang="es"), "the draft must actually mismatch"
    fixed, swaps, _ = brain._swap_miscitations(answer, [freq, wrong], lang="es")
    assert [s["to"] for s in swaps] == [freq["ref_id"]]
    assert brain._value_mismatches(fixed, [freq, wrong], lang="es") == []
    # No language: 9726 is held by neither ref, so there is nothing to re-point.
    assert brain._swap_miscitations(answer, [freq, wrong])[1] == []


def test_a_figure_that_already_agrees_is_left_alone():
    answer = f"The heating load drops: the new value is 28.16 W/m2 [{AFTER.ref_id}]."
    assert _swap(answer) == (answer, [], {"ambiguous": 0, "unmatched": 0})


# ── the canonical unit table ──────────────────────────────────────────────────

@pytest.mark.parametrize("written,value,unit,label", [
    ("2793.2752 W", 2793.27521985196, None, "Heating load PH [Heating load!Q90]"),   # W3-es
    ("221.75 m³/h", 221.75, None, "Vn50"),                                            # W4-de
    ("85.85 kKh/a", 85.84635159791267, None, "kKh/a of Ventilation losses"),         # E1
    ("0.6 h-1", 0.6, "1/h", "n50"),     # h-1 and 1/h are ONE unit, not a unit mismatch
    ("0.6 /h", 0.6, "1/h", "n50"),
    ("15 kWh/m²a", 15.0, "kWh/(m2a)", "heating demand"),
])
def test_a_correct_figure_in_a_standard_unit_is_compared_not_withheld(written, value, unit, label):
    ref = _row(evidence.cell_ref("Heating!A1", label=label, value=value, unit=unit))
    assert brain._value_mismatches(f"It is {written} [{ref['ref_id']}].", [ref]) == []


def test_a_wrong_figure_in_a_newly_known_unit_still_mismatches_on_the_value():
    ref = _row(evidence.cell_ref("Heating!A1", label="Heating load PH", value=2793.275))
    (mismatch,) = brain._value_mismatches(f"It is 3100 W [{ref['ref_id']}].", [ref])
    assert mismatch.get("reason") is None and mismatch["figure"] == 3100.0


def test_the_persistence_boundary_knows_every_unit_the_publication_boundary_does():
    """Twins: `main._BOUNDARY_UNITS` counts what `brain._UNIT_ALIASES` withholds.

    #190 fixed mm/cm in main a day after #185 fixed them in brain. A canonical unit
    brain compares and main does not know is a correct citation logged as a
    defect at the persistence boundary.
    """
    missing = set(brain._UNIT_ALIASES.values()) - set(main._BOUNDARY_UNITS)
    assert missing == set(), missing


@pytest.mark.parametrize("spelling", sorted(brain._UNIT_ALIASES))
def test_every_spelling_resolves_to_the_same_unit_at_both_boundaries(spelling):
    """Not the table: the BEHAVIOUR. Review found "0.6 h-1" against a 1/h ref still
    logged as `unit_mismatch` at persistence while the publication boundary passed it."""
    assert main._boundary_unit_key(spelling) == brain._unit_key(spelling)


@pytest.mark.parametrize("written,value,unit", [
    ("0.6 h-1", 0.6, "1/h"), ("0.6 /h", 0.6, "1/h"), ("15 kWh/m²a", 15.0, "kWh/(m2a)"),
    ("2793.2752 W", 2793.27521985196, None), ("44.42 above", 44.42171659336289, "kWh/(m2a)"),
])
def test_what_publication_passes_persistence_does_not_log_as_a_defect(written, value, unit):
    ref = _row(evidence.cell_ref("Heating!A1", label="x", value=value, unit=unit))
    answer = f"It is {written} [{ref['ref_id']}]."
    assert brain._value_mismatches(answer, [ref]) == []
    report = main._citation_invariant(answer, {ref["ref_id"]: ref})
    assert report["boundary_value_mismatches"] == 0, report["boundary_value_mismatch_details"]


# ── the loop ──────────────────────────────────────────────────────────────────

@pytest.fixture
def ask(scripted_ask, store):
    def run(rounds, *, ctx=None, **kwargs):
        context = {"file_path": __file__} if ctx is None else dict(ctx)
        context.setdefault("conversation_id", store.create("Swap", owner="test-owner")["id"])
        return scripted_ask(rounds, ctx=context, **kwargs)
    return run


def _dispatch(*args, **kwargs):
    return evidence.result({"variant": "after"}, [BEFORE, AFTER])


def _published(events):
    return "".join(e["text"] for e in events if e["type"] == "text")


MISCITED = f"The heating load drops: the new value is 28.16 W/m2 [{BEFORE.ref_id}]."


def test_by_default_the_swap_is_proposed_and_logged_never_applied(ask):
    """SHADOW: two review rounds built sentences the rules turned into a published
    falsehood, so nothing is re-pointed until recorded proposals are adjudicated."""
    _, events = ask([
        [_chunk(tool_calls=[_tc(0, "e", "read_file", "{}")])],
        [_chunk(content=MISCITED)],
    ], dispatch=_dispatch)
    usage = events[-1]["usage"]
    assert usage["citation_swap"] == "shadow"
    assert usage["answer_source"] == "integrity_fallback"
    assert (usage["citation_swaps"], usage["citation_swap_proposed"]) == (0, 1)
    (proposal,) = usage["citation_swap_details"]
    assert proposal["applied"] is False and proposal["to"] == AFTER.ref_id
    assert "28.16 W/m2" in proposal["context"]


def test_a_mis_cited_figure_is_published_with_the_right_citation(ask, monkeypatch):
    monkeypatch.setattr(settings, "BRAIN_CITATION_SWAP", "on")
    llm, events = ask([
        [_chunk(tool_calls=[_tc(0, "e", "read_file", "{}")])],
        [_chunk(content=MISCITED)],
    ], dispatch=_dispatch)
    usage = events[-1]["usage"]
    assert usage["answer_source"] == "model" and usage["answer_publication_blocked"] is False
    assert f"[{AFTER.ref_id}]" in _published(events)
    assert f"[{BEFORE.ref_id}]" not in _published(events)
    assert usage["citation_swaps"] == 1 and usage["citation_swap"] == "on"
    assert usage["citation_swap_details"][0]["to"] == AFTER.ref_id
    assert usage["citation_swap_details"][0]["applied"] is True
    assert usage["citation_value_mismatches"] == 0
    assert len(llm.calls) == 2, "the swap is deterministic: no extra model call"


def test_the_swap_switch_restores_todays_behaviour(ask, monkeypatch):
    """With the swap off, the same draft is withheld and nothing is proposed."""
    monkeypatch.setattr(settings, "BRAIN_CITATION_SWAP", "off")
    _, events = ask([
        [_chunk(tool_calls=[_tc(0, "e", "read_file", "{}")])],
        [_chunk(content=MISCITED)],
    ], dispatch=_dispatch)
    usage = events[-1]["usage"]
    assert usage["answer_source"] == "integrity_fallback"
    assert (usage["citation_swaps"], usage["citation_swap_proposed"]) == (0, 0)
    assert usage["citation_value_mismatches"] == 1


@pytest.mark.parametrize("typo", ["yes please", "ON!", ""])
def test_an_unknown_swap_setting_never_applies(ask, monkeypatch, typo):
    monkeypatch.setattr(settings, "BRAIN_CITATION_SWAP", typo)
    _, events = ask([
        [_chunk(tool_calls=[_tc(0, "e", "read_file", "{}")])],
        [_chunk(content=MISCITED)],
    ], dispatch=_dispatch)
    assert events[-1]["usage"]["citation_swap"] == "shadow"
    assert events[-1]["usage"]["citation_swaps"] == 0


def test_the_number_check_is_telemetry_and_never_changes_the_answer(ask):
    text = (f"The heating load falls to 28.16 W/m2 [{AFTER.ref_id}]; "
            "the insulation is 175 mm.")
    _, events = ask([
        [_chunk(tool_calls=[_tc(0, "e", "read_file", "{}")])],
        [_chunk(content=text)],
    ], dispatch=_dispatch)
    usage = events[-1]["usage"]
    assert _published(events) == text
    assert usage["number_check"] == "telemetry"
    assert usage["numbers_checked"] == 2 and usage["unbacked_numbers"] == 1
    assert usage["published_unbacked_numbers"] == 1
    assert usage["unbacked_number_details"][0]["figure"] == "175"
    assert usage["number_rules"] == {"rounded": 1}


def test_mark_mode_acts_per_number_never_on_the_whole_answer(ask, monkeypatch):
    monkeypatch.setattr(settings, "BRAIN_NUMBER_CHECK", "mark")
    _, events = ask([
        [_chunk(tool_calls=[_tc(0, "e", "read_file", "{}")])],
        [_chunk(content=f"The heating load falls to 28.16 W/m2 [{AFTER.ref_id}]; "
                        "the insulation is 175 mm.")],
    ], dispatch=_dispatch)
    published = _published(events)
    assert "175 mm (unverified)" in published and "28.16 W/m2" in published
    assert events[-1]["usage"]["answer_source"] == "model"
    assert events[-1]["usage"]["unbacked_numbers_acted"] == 1


def test_strip_never_touches_a_cited_figure(ask, monkeypatch):
    """15.2 against 15.0 passes the boundary's tolerance; stripping it would leave
    the citation pointing at nothing. The action is for UNCITED numbers only."""
    monkeypatch.setattr(settings, "BRAIN_NUMBER_CHECK", "strip")
    text = f"The heating load is 28.4 W/m2 [{AFTER.ref_id}]; the insulation is 175 mm."
    _, events = ask([
        [_chunk(tool_calls=[_tc(0, "e", "read_file", "{}")])],
        [_chunk(content=text)],
    ], dispatch=_dispatch)
    published = _published(events)
    assert f"28.4 W/m2 [{AFTER.ref_id}]" in published
    assert "175 mm" not in published and "(value withheld: no evidence)" in published


def test_a_withheld_answer_is_never_acted_on(ask, monkeypatch):
    """The platform's own limitation text is not the model's claim to mark."""
    monkeypatch.setattr(settings, "BRAIN_NUMBER_CHECK", "mark")
    # `unverified=` is #198's: the fallback says why when a withdrawn value was quoted.
    monkeypatch.setattr(brain, "_publication_fallback",
                        lambda question, **_kw: "I withheld 1 draft of 175 mm claims.")
    _, events = ask([
        [_chunk(tool_calls=[_tc(0, "e", "read_file", "{}")])],
        [_chunk(content=f"The heating load is 50.0 W/m2 [{AFTER.ref_id}].")],
    ], dispatch=_dispatch)
    assert events[-1]["usage"]["answer_source"] == "integrity_fallback"
    assert "(unverified)" not in _published(events)


def test_text_rendered_from_typed_claims_is_not_number_checked(ask, monkeypatch):
    """A typed claim may render a derived result (a difference) that no single ref
    holds; the claim boundary checked it. Review: `strip` removed exactly that."""
    from app import material_claims

    rendered = "- Heating demand: 3.33 kWh/(m2a) — derived from two measured refs"
    real = material_claims.finalize_answer

    def typed(text, refs, context, question, lang, *, control_kind=None):
        out = real(text, refs, context, question, lang, control_kind=control_kind)
        return {**out, "status": "partial", "rendered_text": rendered,
                "claims": [{"value": "3.33"}]}

    monkeypatch.setattr(material_claims, "finalize_answer", typed)
    monkeypatch.setattr(settings, "BRAIN_NUMBER_CHECK", "strip")
    _, events = ask([
        [_chunk(tool_calls=[_tc(0, "e", "read_file", "{}")])],
        [_chunk(content=f"The heating load is 28.16 W/m2 [{AFTER.ref_id}].")],
    ], dispatch=_dispatch)
    assert _published(events) == rendered
    assert events[-1]["usage"]["published_unbacked_numbers"] == 0


def test_a_structured_candidate_is_not_number_checked(ask):
    _, events = ask([
        [_chunk(tool_calls=[_tc(0, "e", "read_file", "{}")])],
        [_chunk(content='{"claims": [{"value": 175, "unit": "mm"}]}')],
    ], dispatch=_dispatch)
    usage = events[-1]["usage"]
    assert usage["number_check"] == "skipped_structured"
    assert usage.get("unbacked_numbers") is None


def test_an_unknown_mode_never_enforces(ask, monkeypatch):
    monkeypatch.setattr(settings, "BRAIN_NUMBER_CHECK", "strcit")
    text = f"The heating load is 28.16 W/m2 [{AFTER.ref_id}]; the insulation is 175 mm."
    _, events = ask([
        [_chunk(tool_calls=[_tc(0, "e", "read_file", "{}")])],
        [_chunk(content=text)],
    ], dispatch=_dispatch)
    assert _published(events) == text
    assert events[-1]["usage"]["number_check"] == "telemetry"


# ── the loop reads every figure in the answer's language (#200 × #201) ─────────
#
# Merged with #200: the publication boundary reads a lone "d,ddd" in the answer's
# language (`brain._answer_lang`). The swap and the every-number check run on the
# same candidate and must read the same figure the same way, or telemetry counts a
# correct Spanish "9,726 %" as unbacked while the boundary publishes it, and a swap
# the boundary would accept is never proposed.

FREQ_AFTER = evidence.cell_ref("Verification!I40", label="Frequency of overheating after the change",
                               value=9.726027397260275, unit="%", exact=True)
FREQ_BEFORE = evidence.cell_ref("Verification!I40", label="Frequency of overheating before the change",
                                value=2.0, unit="%", exact=True, field="before")


def _freq_dispatch(*args, **kwargs):
    return evidence.result({"variant": "after"}, [FREQ_BEFORE, FREQ_AFTER])


def _asked(text):
    return [{"role": "user", "content": text}]


@pytest.mark.parametrize("question,answer,unbacked", [
    ("¿Cuál es la frecuencia de sobrecalentamiento después del cambio?",
     "La frecuencia de sobrecalentamiento después del cambio es de 9,726 %, "
     "por debajo del límite.", 0),
    ("Wie hoch ist die Überhitzungshäufigkeit nach der Änderung?",
     "Die Überhitzungshäufigkeit nach der Änderung beträgt 9,726 % und liegt "
     "damit unter dem Grenzwert.", 0),
    # English reads 9726: no ref holds it, so it is unbacked — the same reading
    # under which the boundary would withhold it if it were cited.
    ("What is the overheating frequency after the change?",
     "The overheating frequency after the change is 9,726 %, which is below the limit.", 1),
])
def test_the_every_number_check_reads_the_answer_in_its_own_language(ask, question, answer,
                                                                     unbacked):
    _, events = ask([
        [_chunk(tool_calls=[_tc(0, "e", "read_file", "{}")])],
        [_chunk(content=answer)],
    ], dispatch=_freq_dispatch, history=_asked(question))
    usage = events[-1]["usage"]
    assert usage["number_check"] == "telemetry"
    assert usage["unbacked_numbers"] == unbacked, usage["unbacked_number_details"]
    assert usage["published_unbacked_numbers"] == unbacked


def test_the_swap_reads_a_decimal_comma_in_the_answers_language(ask):
    """"9,726 %" cited against the BEFORE ref: in Spanish it holds the after-value,
    so the one proposal is FREQ_AFTER (shadow: logged, not applied)."""
    answer = f"La frecuencia nueva es 9,726 % [{FREQ_BEFORE.ref_id}]."
    _, events = ask([
        [_chunk(tool_calls=[_tc(0, "e", "read_file", "{}")])],
        [_chunk(content=answer)],
    ], dispatch=_freq_dispatch,
        history=_asked("¿Cuál es la nueva frecuencia de sobrecalentamiento?"))
    usage = events[-1]["usage"]
    assert usage["answer_source"] == "integrity_fallback"     # shadow: still withheld
    assert usage["citation_swap_proposed"] == 1, usage["citation_swap_skipped"]
    assert usage["citation_swap_details"][0]["to"] == FREQ_AFTER.ref_id
