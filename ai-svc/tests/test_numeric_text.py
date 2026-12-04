import pytest

from app import brain
from app.numeric_text import normalise_number


@pytest.mark.parametrize("raw,value", [
    ("80,9877408", 80.9877408), ("31,4913", 31.4913),
    ("0,10", 0.10), ("0,273", 0.273), ("11,422.99", 11422.99),
    ("11.422,99", 11422.99), ("−9,08", -9.08), ("10,500", 10500),
    ("+0.4", 0.4),
    ("10 533.93", 10533.93), ("5\u00a0004.34", 5004.34), ("2\u202f763,65", 2763.65),
])
def test_locale_numbers_are_not_silently_rescaled(raw, value):
    assert float(normalise_number(raw)) == pytest.approx(value)
    ref = {"ref_id": "c1234567890", "label": "measured", "value": value, "unit": "kWh/a"}
    text = f"Measured {raw} kWh/a [c1234567890]."
    assert brain._value_mismatches(text, [ref]) == []
    assert brain._value_mismatches(text, [{**ref, "value": value * 2 + 1}])


def test_repair_candidates_respect_decimal_commas_and_units():
    refs = [{"ref_id": "c1234567890", "label": "demand after", "value": 69.2667603,
             "unit": "kWh/(m2a)"}]
    candidates = brain._citation_repair_candidates("Después: 69,27 kWh/(m²a) [?]", refs)
    assert candidates[0]["allowed"][0]["ref_id"] == refs[0]["ref_id"]
    assert brain._citation_repair_candidates("Después: 6927 kWh/(m²a) [?]", refs) == []


def test_eval_does_not_read_the_tail_of_an_english_thousands_number():
    from tests.test_agent_eval import numbers_in

    assert numbers_in("11,422.99 kWh/a and 11.422,99 kWh/a") == [
        ("11,422.99", 11422.99), ("11.422,99", 11422.99)]


def test_spaced_thousands_are_one_quantity_not_two_claims():
    from tests.test_agent_eval import numbers_in
    assert numbers_in("10 533.93 kWh/a and 5\u00a0004.34 kWh/a") == [
        ("10 533.93", 10533.93), ("5\u00a0004.34", 5004.34)]
    assert numbers_in("Step 2 and step 3") == [("2", 2.0), ("3", 3.0)]


def test_explicit_positive_sign_does_not_turn_the_unit_into_a_number():
    ref = {"ref_id": "c1234567890", "label": "n50 margin", "value": 0.4, "unit": "1/h"}
    assert brain._value_mismatches("Margin **+0.4 1/h** [c1234567890]", [ref]) == []
    assert brain._value_mismatches("Margin **+1.4 1/h** [c1234567890]", [ref])


def test_direction_labels_are_not_invented_units():
    ref = {"ref_id": "c1234567890", "label": "North", "value": 1.4922, "unit": None}
    assert brain._value_mismatches("1.4922 North [c1234567890]", [ref]) == []
    assert brain._value_mismatches("2.4922 North [c1234567890]", [ref])
    assert brain._value_mismatches("1.4922 banana [c1234567890]", [ref])


# ── a lone comma with three digits, read in the language of the text ──────────
#
# Agent eval v2 (k=3, 2026-09-30), C2-es and C2-de attempt 1: a correct overheating
# margin of 9.726027 %, written "9,726 %" in Spanish and in German, was read as 9726
# and the answer withheld as `integrity_fallback`. The citation was right.

_MARGIN = {"ref_id": "c76588e7dde", "label": "Overheating Frequency margin (limit minus value)",
           "value": 9.726027397260275, "unit": "%"}


@pytest.mark.parametrize("lang,raw,value", [
    ("es", "9,726", 9.726), ("de", "9,726", 9.726), ("es", "10,500", 10.5),
    ("de", "−9,726", -9.726), ("es", "0,273", 0.273),
    # Two commas can only be grouping, and mixed separators are unambiguous.
    ("es", "1,234,567", 1234567), ("de", "11,422.99", 11422.99), ("de", "11.422,99", 11422.99),
    # English, Chinese and an undetected language keep the grouping reading.
    ("en", "9,726", 9726), (None, "9,726", 9726), ("zh", "10,500", 10500),
])
def test_a_lone_comma_is_read_in_the_language_of_the_text(lang, raw, value):
    assert float(normalise_number(raw, lang=lang)) == pytest.approx(value)


@pytest.mark.parametrize("lang,text", [
    ("es", "Margen de frecuencia de sobrecalentamiento: 9,726 % [c76588e7dde]."),
    ("de", "Marge der Überhitzungshäufigkeit: 9,726 % [c76588e7dde]."),
])
def test_a_decimal_comma_margin_is_not_a_mismatch_in_spanish_or_german(lang, text):
    assert brain._value_mismatches(text, [_MARGIN], lang=lang) == []


@pytest.mark.parametrize("lang", ["es", "de"])
@pytest.mark.parametrize("figure,stated", [
    # The three-decimal shape this change reads differently is COMPARED, not
    # skipped: skipping it would let a wrong "9,126 %" through.
    ("9,126", 9.126), ("12,500", 12.5),
    # An ordinary decimal comma outside the 2 % / 0.05 tolerance.
    ("9,5", 9.5),
])
def test_a_wrong_decimal_comma_figure_still_mismatches(lang, figure, stated):
    found = brain._value_mismatches(f"Margen: {figure} % [c76588e7dde].", [_MARGIN], lang=lang)
    assert [m["figure"] for m in found] == [pytest.approx(stated)]


@pytest.mark.parametrize("lang", ["es", "de", "en", None])
def test_a_decimal_comma_inside_the_tolerance_is_a_rounding_in_every_language(lang):
    # "9,9 %" against 9.726 is 0.174 away, inside max(2 % of 9.726, 0.05) = 0.195:
    # the same rounding "9.9 %" is. The language changes the reading, not the window.
    assert brain._value_mismatches("Margen: 9,9 % [c76588e7dde].", [_MARGIN], lang=lang) == []
    assert brain._value_mismatches("Margin: 9.9 % [c76588e7dde].", [_MARGIN], lang=lang) == []


def test_english_still_reads_the_lone_comma_as_grouping():
    text = "The overheating margin is 9,726 % [c76588e7dde]."
    assert brain._value_mismatches(text, [_MARGIN], lang="en")[0]["figure"] == 9726.0
    assert brain._value_mismatches(text, [_MARGIN])[0]["figure"] == 9726.0
    ref = {**_MARGIN, "value": 10500.0, "unit": "kWh/a"}
    assert brain._value_mismatches("Demand 10,500 kWh/a [c76588e7dde].", [ref], lang="en") == []


def test_the_answer_is_read_in_its_own_language_before_the_question_s():
    assert brain._answer_lang("El margen es 9,726 %.", "What is the margin?") == "es"
    assert brain._answer_lang("9,726 %", "¿Cuál es el margen de sobrecalentamiento?") == "es"
    assert brain._answer_lang("9,726 %", "9,726 %") is None


def test_repair_reads_the_marker_context_in_the_answer_language():
    candidates = brain._citation_repair_candidates("Margen: 9,726 % [?]", [_MARGIN], lang="es")
    assert candidates[0]["allowed"][0]["ref_id"] == _MARGIN["ref_id"]
    assert brain._citation_repair_candidates("Margin: 9,726 % [?]", [_MARGIN], lang="en") == []


def test_eval_reads_a_decimal_comma_in_the_row_language():
    from tests.test_agent_eval import numbers_in, unbacked_numbers

    answer = "El margen de sobrecalentamiento es 9,726 % [c76588e7dde]."
    for lang in ("es", "de"):
        assert unbacked_numbers(answer, [_MARGIN["value"]], lang=lang) == []
        wrong = answer.replace("9,726", "9,126")
        assert unbacked_numbers(wrong, [_MARGIN["value"]], lang=lang) == [pytest.approx(9.126)]
    assert unbacked_numbers(answer, [_MARGIN["value"]], lang="en") == [9726.0]
    assert numbers_in("10,500 kWh/a") == [("10,500", 10500.0)]


@pytest.mark.parametrize("row_lang,problem", [("es", None), ("de", None), ("en", "9726.0")])
def test_the_live_eval_row_is_scored_in_its_declared_language(monkeypatch, row_lang, problem):
    """The `lang=row.lang` at the call site, exercised through the row body itself."""
    from tests import test_agent_eval as evaluation
    from tests.agent_gold import GoldTurn

    row = GoldTurn("decimal-comma", "margen?", needs_workbook=False, lang=row_lang)
    monkeypatch.setattr(evaluation, "_record", lambda *args: None)

    async def stream(history, ctx):
        yield {"type": "text", "text": "El margen es 9,726 % [c76588e7dde]."}
        yield {"type": "done", "usage": dict(evaluation.UNIVERSAL_USAGE_EXPECTS),
               "ledger": [_MARGIN]}
    monkeypatch.setattr(brain, "stream_reply", stream)
    if problem is None:
        evaluation.test_gold_turn(row, None)
    else:
        with pytest.raises(AssertionError, match=rf"no ledger entry: \[{problem}\]"):
            evaluation.test_gold_turn(row, None)


#: check_compliance's margin (limit minus value) for a failing PER row, as minted
#: by `toolkit._margin_refs` — the shape `test_value_mismatch_direction` pins.
_NEGATIVE_MARGIN = {"ref_id": "c848e3f24da", "kind": "computed", "lane": "derived",
                    "method": "compliance_margin",
                    "label": "per_demand file margin (limit minus value)",
                    "value": -44.42171659336289, "unit": "kWh/(m2a)"}


@pytest.mark.parametrize("lang,text", [
    ("es", "La demanda PER supera el límite en 44,422 kWh/(m²a) [c848e3f24da]."),
    ("de", "Der PER-Bedarf überschreitet den Grenzwert um 44,422 kWh/(m²a) [c848e3f24da]."),
])
def test_the_language_reading_composes_with_the_margin_sign_rule(lang, text):
    """The figure is read in the answer's language FIRST (this rule), and only then
    may a direction word carry a negative margin's sign (`_signed_by_direction`,
    #197). "44,422" is 44.422 in es/de, so the sentence is right; read the English
    way it is 44422, a wrong magnitude no direction word may rescue."""
    assert brain._value_mismatches(text, [_NEGATIVE_MARGIN], lang=lang) == []
    assert brain._value_mismatches(text, [_NEGATIVE_MARGIN])[0]["figure"] == 44422.0
    assert brain._value_mismatches(text, [_NEGATIVE_MARGIN], lang="en")[0]["figure"] == 44422.0
