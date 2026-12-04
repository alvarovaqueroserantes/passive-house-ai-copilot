"""A signed quantity stated as a magnitude plus a direction word is not a mismatch.

THE CASE, MEASURED LIVE (agent eval v2, 2026-09-30): "44.42 above the limit"
cited against a margin ref of −44.42 (limit minus value). The sentence is right —
the value IS 44.42 above the limit — and ``brain._value_mismatches`` counted it,
which withholds the whole answer at the publication boundary.

THE RULE, AND HOW NARROW IT IS
------------------------------
Only a MARGIN ref (`brain.SIGNED_BY_WORD_METHODS`) whose value is NEGATIVE may be
matched by an UNSIGNED figure of the same magnitude, and only when a whole
direction word (EN/ES/DE) sits in the figure's own clause — after the last
clause break, citation or figure before it, or right after its citation.
Everything else is exactly as before: a bare magnitude is still a sign error, an
explicit "+" is still a contradiction, a wrong magnitude is still wrong, and a
what-if delta is never exempt. The rule does not judge WHICH direction the word
names — a margin's sign means "above" for a ≤ criterion and "below" for a ≥ one,
and this checker does not know the comparator.

The refusal cases below the review of #197 measured passing through the first
version of this rule: prefix matches ("overheating", "Überprüfung"), a direction
word borrowed from the next clause, and a what-if delta read against its sign.
"""
from __future__ import annotations

import pytest

from app import brain

MARGIN = {"ref_id": "c848e3f24da", "kind": "computed", "lane": "derived",
          "method": "compliance_margin",
          "label": "per_demand file margin (limit minus value)",
          "value": -44.42171659336289, "unit": "kWh/(m2a)"}
POSITIVE = {"ref_id": "c0000000001", "kind": "computed", "lane": "derived",
            "method": "compliance_margin",
            "label": "airtightness_n50 file margin (limit minus value)",
            "value": 0.4, "unit": "1/h"}
OVERHEATING = {"ref_id": "c0000000002", "kind": "computed", "lane": "derived",
               "method": "compliance_margin",
               "label": "overheating_frequency file margin (limit minus value)",
               "value": -2.0, "unit": "%"}
#: A what-if delta ("after minus before") — negative when the KPI FELL.
DELTA = {"ref_id": "c0000000003", "kind": "computed", "lane": "derived",
         "method": "phpp_recalc_delta_scalar",
         "label": "heating_demand change (after minus before)",
         "value": -5.2, "unit": "kWh/(m2a)"}
#: read_file's own margin method is exempt too.
READ_FILE_MARGIN = {"ref_id": "c0000000004", "kind": "computed", "lane": "derived",
                    "method": "kpi_limit_minus_value",
                    "label": "Primary Energy Renewable (PER) margin (limit minus value)",
                    "value": -44.42171659336289, "unit": "kWh/(m2a)"}
LEDGER = [MARGIN, POSITIVE, OVERHEATING, DELTA, READ_FILE_MARGIN]


#: Sentences the margin sign rule ACCEPTS: an unsigned magnitude of a negative
#: margin with a direction word in its own clause. Module-level so the
#: every-number check (`tests/test_number_proof.py`) is held to the same list.
ACCEPTED = [
    # EN — the live shape, and the other places a direction word sits
    "PER demand is 44.42 kWh/(m2a) [c848e3f24da] above the workbook limit.",
    "It exceeds the limit by 44.42 kWh/(m2a) [c848e3f24da].",
    "The building is over the limit by 44.42 kWh/(m2a) [c848e3f24da].",
    "PER misses the limit by 44.4 kWh/(m2a) [c848e3f24da].",
    # ES
    "La demanda PER supera el límite en 44,42 kWh/(m²a) [c848e3f24da].",
    "Queda 44,42 kWh/(m²a) [c848e3f24da] por encima del límite.",
    # DE
    "Der PER-Bedarf überschreitet den Grenzwert um 44,42 kWh/(m²a) [c848e3f24da].",
    "Er liegt 44,42 kWh/(m²a) [c848e3f24da] über dem Grenzwert.",
]

#: Sentences it REFUSES on a negative margin. `tests/test_number_proof.py` asserts
#: that the every-number check never calls one of these backed by `sign` either.
REFUSED = [
    # No direction word: the sign is simply lost — still a mismatch.
    "The PER margin is 44.42 kWh/(m2a) [c848e3f24da].",
    # An explicit plus contradicts the ref even beside a direction word.
    "It exceeds the limit by +44.42 kWh/(m2a) [c848e3f24da].",
    # The right direction word does not rescue the wrong magnitude.
    "It exceeds the limit by 59.42 kWh/(m2a) [c848e3f24da].",
    # A direction word in ANOTHER clause is not this figure's.
    "Heating is above target. Separately, the margin is 44.42 kWh/(m2a) [c848e3f24da].",
    "The PER margin is 44.42 kWh/(m2a) [c848e3f24da], while cooling stays under its limit.",
    "PER is 119 kWh/(m2a) above 75, so its margin is 44.42 kWh/(m2a) [c848e3f24da].",
    # A word that merely STARTS like a direction word is not one.
    "Overall, the PER margin is 44.42 kWh/(m2a) [c848e3f24da].",
    "Die Überprüfung ergibt eine Reserve von 44,42 kWh/(m²a) [c848e3f24da].",
    "Der Unterschied beträgt 44,42 kWh/(m²a) [c848e3f24da].",
    "The overheating frequency margin is 2 % [c0000000002].",
    # A direction word after a conjunction, an aside or another figure belongs to
    # that clause (re-review of #197: all five passed on 9b3c2d7).
    "The PER margin is 44.42 kWh/(m2a) [c848e3f24da] and n50 is 0.4 1/h [c0000000001] under its limit.",
    "The PER margin is 44.42 kWh/(m2a) [c848e3f24da] and cooling is under its limit.",
    "The PER margin is 44.42 kWh/(m2a) [c848e3f24da] while cooling stays under its limit.",
    "PER margin 44.42 kWh/(m2a) [c848e3f24da] (heating is over target).",
    "Margins: PER 44.42 kWh/(m2a) [c848e3f24da] and heating 5 kWh/(m2a) over.",
    "El margen PER es 44,42 kWh/(m²a) [c848e3f24da] y la refrigeración queda por debajo.",
    "Die PER-Reserve beträgt 44,42 kWh/(m²a) [c848e3f24da] und die Kühlung liegt darunter.",
    "Overheating is above target and the PER margin is 44.42 kWh/(m2a) [c848e3f24da].",
    # Conservative on purpose: "75" ends the window before "exceeds" — the
    # `beyond_limit` twin is the ref for this sentence.
    "PER exceeds the 75 kWh/(m2a) limit by 44.42 kWh/(m2a) [c848e3f24da].",
]


@pytest.mark.parametrize("text", ACCEPTED)
def test_a_magnitude_with_a_direction_word_matches_a_negative_margin(text):
    assert brain._value_mismatches(text, LEDGER) == []


@pytest.mark.parametrize("text", REFUSED)
def test_everything_else_about_a_negative_margin_is_unchanged(text):
    assert len(brain._value_mismatches(text, LEDGER)) == 1


def test_a_what_if_delta_is_never_read_through_a_direction_word():
    """d = −5.2: the demand FELL. "5.2 above the baseline" is the opposite claim,
    and a rule that does not know which direction its word names must not judge it
    — so it stays off deltas entirely, and even the correct third phrasing is
    counted exactly as it is on dev: cite the signed delta, or the after-value."""
    for text in ("Heating demand is 5.2 kWh/(m2a) [c0000000003] above the baseline.",
                 "Heating demand ends 5.2 kWh/(m2a) [c0000000003] higher than the baseline.",
                 "Heating demand falls by 5.2 kWh/(m2a) [c0000000003] below the baseline."):
        assert len(brain._value_mismatches(text, LEDGER)) == 1, text


def test_read_file_margins_are_margins_too():
    text = "PER is 44.42 kWh/(m2a) [c0000000004] above the workbook limit."
    assert brain._value_mismatches(text, LEDGER) == []


def test_a_positive_ref_never_accepts_a_negated_figure():
    """The exemption runs one way only: a negative ref, an unsigned figure."""
    text = "n50 is -0.4 1/h [c0000000001] below the limit."
    assert len(brain._value_mismatches(text, LEDGER)) == 1


def test_the_signed_figure_still_matches_directly():
    text = "The PER margin is -44.42 kWh/(m2a) [c848e3f24da]."
    assert brain._value_mismatches(text, LEDGER) == []
