"""O2 — the citation/value invariant, reconstructed at the boundary.

The platform's one promise is that a number is traceable to what it was read
from.  ``brain._value_mismatches`` and ``brain._CitationScrub`` already measure
how often that promise fails — but they measure it on the in-memory dict the turn
built, at the moment the ``done`` event is emitted.  CLAUDE.md records the result:
16 of 583 stored turns carry a citation/value mismatch, counted by the object
under suspicion.

``main._check_citation_invariant`` asks the same question one layer later, on the
value about to be written, re-deriving the citable set from what is being
PERSISTED.  These tests hold it to three things:

  * it counts the failures it exists to count, at a precision taken from the
    figure the answer wrote rather than from a constant somebody chose;
  * it reads the durable record, so a ref that lives only in process memory does
    not resolve;
  * it can never raise, never alter an answer, and never stop a turn being
    stored.  It is COUNTING ONLY this release — a `log.critical`, not a gate —
    and a test that lets a `raise` onto this path is a test that let the platform
    lose a turn to its own telemetry.
"""
from __future__ import annotations

import json
import logging

import pytest
from fastapi.testclient import TestClient

from app import brain, conversations, events, main
from app.settings import settings

# A ref id shaped exactly as the ledger mints them: a lane letter and ten hex
# digits (``evidence.EvidenceRef.ref_id``).  Fixtures elsewhere in this suite use
# short ids like "cx1" — those do not match the citation pattern at all, so a
# check run against them passes without ever having checked anything.
REF_A = "cd1f23a9a9d"
REF_B = "c93d8cf49c8"
REF_C = "p0a1b2c3d4e"


def cell(ref_id: str, value, *, label: str = "Heating demand", **extra) -> dict:
    """A persisted cell ref, in the shape ``EvidenceRef.to_dict`` produces."""
    out = {"ref_id": ref_id, "kind": "cell", "lane": "exact_recalc",
           "label": label, "coordinate": "Verification!I36", "value": value}
    out.update(extra)
    return out


def check(answer: str, *refs: dict) -> dict:
    """The pure half, over a citable set built from ``refs``."""
    return main._citation_invariant(answer, {r["ref_id"]: r for r in refs})


# ── (a) an id that does not resolve ────────────────────────────────────────────

def test_an_unresolvable_id_is_counted():
    """The failure `brain._CitationScrub` catches live, asked again at the store.

    On a real turn the scrub has already rewritten such a bracket to ``[?]`` in
    the text that reaches here, so an id still standing in the PERSISTED answer
    that this cannot resolve means the two halves disagree — which is the entire
    reason for reconstructing rather than trusting the counter.
    """
    report = check(f"Heating is 57.5 kWh/(m²a) [{REF_A}] and n50 is 0.6 [{REF_B}].",
                   cell(REF_A, 57.5))

    assert report["boundary_unresolved_citations"] == 1
    assert report["boundary_unresolved_citation_ids"] == [REF_B]
    # and the figure hanging off the unresolvable id is NOT also counted as a
    # value mismatch: one defect, one count.
    assert report["boundary_value_mismatches"] == 0


def test_an_id_repeated_is_one_unresolved_citation_not_three():
    report = check(f"[{REF_B}] again [{REF_B}] and again [{REF_B}]")
    assert report["boundary_unresolved_citations"] == 1


def test_the_scrub_marker_is_counted_separately_from_an_unresolved_id():
    """``[?]`` means the loop caught it; an unresolved id means the loop did not.

    Adding them together would make the two indistinguishable, and it is exactly
    their disagreement that this check exists to surface.
    """
    report = check(f"one figure [?] and another 57.5 [{REF_A}]", cell(REF_A, 57.5))

    assert report["boundary_scrubbed_markers"] == 1
    assert report["boundary_unresolved_citations"] == 0


# ── (b) a figure that contradicts the ref it cites ─────────────────────────────

def test_a_figure_that_disagrees_beyond_its_stated_precision_is_counted():
    """The measured failure: "n50 is 50.00 1/h" cited against a ref holding 0.6.

    The id resolved, so every check the platform had passed, and the answer was
    wrong in the one way it promises it cannot be.  ``1/h`` is also the unit that
    breaks the incumbent parser — its number token admits whitespace while its
    unit gap forbids digits, so it reads "50.00 1/h" as the number "00 1" and
    compares 1.0 against 0.6.  Here the figure is 50.0, which is what the answer
    actually said.
    """
    report = check(f"Your file's n50 is **50.00 1/h** [{REF_B}].",
                   cell(REF_B, 0.6, label="n50", unit="1/h"))

    assert report["boundary_value_mismatches"] == 1
    detail = report["boundary_value_mismatch_details"][0]
    assert detail["figure"] == 50.0 and detail["value"] == 0.6
    assert detail["ref"] == REF_B and detail["label"] == "n50"
    # the precision the ANSWER stated, carried with the finding so the verdict can
    # be re-derived by whoever audits it rather than taken on trust
    assert detail["resolution"] == pytest.approx(0.01)


def test_the_correct_figure_for_the_same_ref_is_not_counted():
    report = check(f"Airtightness n50 = **0.6 1/h** [{REF_B}].",
                   cell(REF_B, 0.6, label="n50", unit="1/h"))
    assert report["boundary_value_mismatches"] == 0
    assert report["boundary_figures_checked"] == 1, "it agreed; it was not skipped"


def test_a_wrong_number_behind_a_right_id_is_counted():
    report = check(f"Heating demand is **150.0 kWh/(m²a)** [{REF_A}].",
                   cell(REF_A, 57.5))
    assert report["boundary_value_mismatches"] == 1
    assert report["boundary_value_mismatch_details"][0]["figure"] == 150.0


def test_an_unknown_written_unit_is_counted_at_the_persistence_boundary():
    report = check(f"psi is 0.021 banana [{REF_A}]",
                   cell(REF_A, 0.021, label="psi", unit="W/(mK)"))

    assert report["boundary_value_mismatches"] == 1
    detail = report["boundary_value_mismatch_details"][0]
    assert detail["reason"] == "unit_unknown"
    assert detail["stated_unit"] == "banana"


def test_percentage_scaling_is_never_allowed_against_a_physical_psi_ref():
    report = check(f"psi is 2.1 % [{REF_A}]",
                   cell(REF_A, 0.021, label="psi", unit="W/(mK)"))

    assert report["boundary_value_mismatches"] == 1
    assert report["boundary_value_mismatch_details"][0]["reason"] == "unit_mismatch"


# ── (b′) mm / cm are first-class PHPP quantities at the PUBLICATION boundary ─────
#
# These exercise ``brain._value_mismatches`` DIRECTLY, not ``main._citation_invariant``
# through ``check()``, and that is the point. The brain function is the PUBLICATION
# boundary: a mismatch there WITHHOLDS the answer (``integrity_fallback``) before the
# reader ever sees it, whereas ``main``'s runs after the fact and only counts. ``mm``
# and ``cm`` were missing from ``brain._UNIT_ALIASES``, so ``_unit_key("mm")`` was
# None and a CORRECT "175 mm" citation was flagged ``unit_unknown`` and withheld
# before 175 was ever compared to the ref's 175.0 — insulation and slab thicknesses,
# glazing gaps and frame widths are all millimetres here.

def test_a_correct_millimetre_citation_is_compared_not_withheld():
    """"175 mm" against a ref holding 175.0 mm must pass — the value IS compared."""
    mismatches = brain._value_mismatches(
        f"Insulation is **175 mm** [{REF_A}].",
        [cell(REF_A, 175.0, label="Insulation thickness", unit="mm")])
    assert mismatches == []


def test_a_wrong_millimetre_value_still_mismatches_on_the_value():
    """The fix must not weaken the guard: a WRONG mm value is still a mismatch, and
    it is a VALUE mismatch (the number was compared) — never ``unit_unknown`` (the
    number was skipped). A blanket exemption for ``mm`` would let 175≠200 through."""
    mismatches = brain._value_mismatches(
        f"Insulation is **175 mm** [{REF_A}].",
        [cell(REF_A, 200.0, label="Insulation thickness", unit="mm")])
    assert len(mismatches) == 1
    assert mismatches[0]["figure"] == 175.0 and mismatches[0]["value"] == 200.0
    assert mismatches[0].get("reason") != "unit_unknown", \
        "the number was actually compared, not skipped as an unknown unit"


def test_centimetres_resolve_the_same_way_as_millimetres():
    assert brain._value_mismatches(
        f"Slab is **30 cm** [{REF_A}].",
        [cell(REF_A, 30.0, label="Slab thickness", unit="cm")]) == []
    assert len(brain._value_mismatches(
        f"Slab is **30 cm** [{REF_A}].",
        [cell(REF_A, 45.0, label="Slab thickness", unit="cm")])) == 1


# ── the shipping rule: precision comes from the ref and the figure, not a guess ──

@pytest.mark.parametrize("figure", ["about 81", "81.0", "80.99", "80.98", "80.9877408"])
def test_a_rounding_of_the_refs_value_is_never_a_mismatch(figure):
    """80.9877408 is the reference workbook's measured heating demand (CLAUDE.md,
    the LibreOffice 25.2.3.2 / 26.2.4.2 parity check).  An answer saying "about
    81" is CORRECT, and calling it a mismatch is the false positive that would
    make this metric worthless.

    ``80.98`` is in the list on purpose: it is a TRUNCATION, not a rounding, and a
    symmetric half-unit window would flag it.
    """
    report = check(f"Heating demand is {figure} kWh/(m²a) [{REF_A}].",
                   cell(REF_A, 80.9877408))

    assert report["boundary_figures_checked"] == 1, "the pair must actually be checked"
    assert report["boundary_value_mismatches"] == 0


def test_a_figure_outside_the_precision_it_states_is_still_caught():
    """The other side of the same rule: "81" claims units, and 80.0 is not 81 to
    the unit.  A window loose enough to accept this accepts anything."""
    report = check(f"Heating demand is 81 kWh/(m²a) [{REF_A}].",
                   cell(REF_A, 80.0))
    assert report["boundary_value_mismatches"] == 1


def test_trailing_zeros_state_a_coarser_precision():
    """"roughly 10,500 kWh/a" is a claim about hundreds, and 10,533.9 satisfies it.

    Demanding it match to the unit would be the checker inventing a precision the
    writer never claimed — the exact shape of guess this rule exists to avoid.
    """
    losses = 10533.929185929315
    assert check(f"losses are **10,533.9 kWh/a** [{REF_A}]",
                 cell(REF_A, losses))["boundary_value_mismatches"] == 0
    assert check(f"roughly 10,500 kWh/a [{REF_A}]",
                 cell(REF_A, losses))["boundary_value_mismatches"] == 0
    # ...but a coarse figure is not a licence: 12,000 is not 10,533.9 to thousands.
    assert check(f"roughly 12,000 kWh/a [{REF_A}]",
                 cell(REF_A, losses))["boundary_value_mismatches"] == 1


def test_the_unicode_minus_this_platform_prints_keeps_its_sign():
    """CLAUDE.md's own text writes "heating −9.08 kWh/(m²a)" with U+2212.  A parser
    that drops that sign turns every correct saving into a mismatch, and every
    reported saving on this platform is signed."""
    saving = cell(REF_A, -9.08, label="Heating delta")
    assert check(f"heating fell by −9.08 kWh/(m²a) [{REF_A}]",
                 saving)["boundary_value_mismatches"] == 0
    assert check(f"heating fell by -9.08 kWh/(m²a) [{REF_A}]",
                 saving)["boundary_value_mismatches"] == 0
    # and the sign is load-bearing: +9.08 against a ref of -9.08 is a real defect,
    # because it reverses what the change did.
    assert check(f"heating rose by 9.08 kWh/(m²a) [{REF_A}]",
                 saving)["boundary_value_mismatches"] == 1


def test_a_percentage_conversion_is_licensed_by_a_unit_not_attempted_blindly():
    """PHPP stores an overheating frequency as a fraction that reads naturally as a
    percentage, so 0.0027 written "0.27 %" is a real conversion.  The licence is
    the unit written down — trying x100 unconditionally is a hole, not generosity:
    it is what lets a mis-parsed figure land within 2 % of the wrong candidate and
    pass as correct.
    """
    frac = cell(REF_A, 0.0027, label="Overheating frequency")
    assert check(f"overheating 0.27 % [{REF_A}]", frac)["boundary_value_mismatches"] == 0
    assert check(f"overheating rose 0.51 pp [{REF_A}]",
                 cell(REF_A, 0.0051))["boundary_value_mismatches"] == 0
    # no percentage named anywhere: the scale change is not offered, and 0.27
    # against a ref of 0.0027 is then a mismatch.
    assert check(f"overheating 0.27 h [{REF_A}]", frac)["boundary_value_mismatches"] == 1
    # ...and "pp" is matched as a word, not as two letters. A licence granted by
    # accident widens what counts as agreement, so it hides real mismatches:
    # "Appliances" and "Supply air" both contain "pp".
    assert check(f"appliance load 0.27 kWh [{REF_A}]",
                 cell(REF_A, 0.0027, label="Appliances, electricity supply")
                 )["boundary_value_mismatches"] == 1


def test_a_ref_carrying_no_number_is_never_blamed():
    assert check(f"the term is switched off [{REF_A}] and 41.6 m² [{REF_B}]",
                 cell(REF_A, None), cell(REF_B, "—"))["boundary_value_mismatches"] == 0
    # A named range that resolves to TEXT is the silent-corruption case CLAUDE.md
    # records for `ventilation_hr_efficiency` — the ref exists, the value is a
    # sentence, and nothing about a figure beside it can be concluded.
    assert check(f"efficiency is 90 % [{REF_A}]",
                 cell(REF_A, "1-Inside thermal envelope"))["boundary_value_mismatches"] == 0


def test_a_stringified_ref_value_is_read_but_never_guessed_at():
    """``default=str`` is what the column applies to anything JSON cannot hold, so
    a number can arrive here as text.  It is read — and the SAME refusal applies as
    to the answer's own figures: a comma with no decimal point is ambiguous, and
    this check does not get to guess on one side of a comparison what it declines
    to guess on the other."""
    assert main._boundary_ref_value({"value": "57.5"}) == 57.5
    assert main._boundary_ref_value({"value": "10,533.9"}) == 10533.9   # unambiguous
    assert main._boundary_ref_value({"value": "0,6"}) is None           # ambiguous
    assert main._boundary_ref_value({"value": "1-Inside thermal envelope"}) is None


def test_a_boolean_is_not_a_number_for_this_purpose():
    """``True`` is 1.0 to ``float`` and to nothing else.  A verdict ref carrying
    ``True`` beside a figure of 1 is not a match; it is not a comparison at all."""
    report = check(f"the check passed, 1 of 1 [{REF_A}]",
                   cell(REF_A, True, label="Passes"))
    assert report["boundary_figures_checked"] == 0
    assert report["boundary_value_mismatches"] == 0


def test_an_ambiguous_decimal_comma_is_skipped_rather_than_guessed():
    """"0,6" is 0.6 in German and 0-then-6 in English.  Skipping costs a check;
    guessing costs a false accusation, and this is a metric nobody will believe
    twice."""
    report = check(f"der Wert ist 0,6 1/h [{REF_B}]", cell(REF_B, 0.6))
    assert report["boundary_figures_checked"] == 0
    assert report["boundary_value_mismatches"] == 0


def test_a_number_three_clauses_away_is_not_the_figure_being_cited():
    report = check(f"we ran 12 variants; the winner is documented [{REF_A}]",
                   cell(REF_A, 57.5))
    assert report["boundary_figures_checked"] == 0
    assert report["boundary_value_mismatches"] == 0


# ── what real answer prose does, measured on the recorded transcripts ──────────
#
# Every case below was found by running this parser and the incumbent over the
# 335 real citations of tests 5, 6 and 7 and hand-auditing
# all 30 attachments where they disagreed. They are here so a future edit to the
# expression has to answer for them.

def test_digits_that_end_an_identifier_are_not_a_figure():
    """"n50", "IV78", "V5001C", "09ud-Enersign" — this platform's vocabulary is
    full of identifiers ending in digits, and every one sits next to a citation.
    Test 5 is the measured case: "I have measured: glazing
    [c8037c0a390], n50 [c0c4dc826bb]." attaches 50 to the n50 ref."""
    report = check(f"I have measured: glazing [{REF_A}], n50 [{REF_B}].",
                   cell(REF_A, 0.52), cell(REF_B, 0.6))
    assert report["boundary_figures_checked"] == 0


def test_a_comma_ends_the_clause_the_figure_belonged_to():
    """Test 6 — "per_demand: 119.42, limit 60, fail [ref]". Which
    number is the ref offered for is not decidable, so none is."""
    assert check(f"- per_demand: 119.42, limit 60, fail [{REF_A}]",
                 cell(REF_A, 119.42))["boundary_figures_checked"] == 0
    assert check(f"overheating 1.50%, [{REF_B}] n50 0.6",
                 cell(REF_B, 0.6))["boundary_figures_checked"] == 0


def test_a_number_inside_a_quoted_component_name_is_not_a_figure():
    """Measured on tests 6 and 5: component
    names carry digits — "09ud-Enersign", "...Kr 90%)", "(Arbeitspunkt 172 m³/h)"
    — and a quantity the answer asserts is never inside the quotes of a catalogue
    name."""
    assert check(f'window_frame_component "09ud-Enersign" [{REF_A}]',
                 cell(REF_A, 0.64))["boundary_figures_checked"] == 0
    assert check(f'glazing "0412gl03-Guardian - ClimaGuard nrG (4:/12/4/12/:4 Kr 90%)" [{REF_A}]',
                 cell(REF_A, 0.33))["boundary_figures_checked"] == 0


def test_a_date_beside_a_citation_is_not_a_figure():
    """Test 7 — "certified since Jan 14 2022. [rc21b52d734]"
    attached the day of the month to a certification record."""
    assert check(f"certified since Jan 14 2022. [{REF_A}]",
                 cell(REF_A, 93.0))["boundary_figures_checked"] == 0


def test_a_ref_written_before_its_figure_is_not_given_the_previous_one():
    """The most expensive shape in the recorded transcripts, and it is common:

        "[ref1] heating 22.20, [ref2] load 14.71, [ref3] PER 46.21, ..."

    The figure follows its ref here, so "figure then cite" does not apply — and
    the incumbent parser attaches each item's number to the NEXT item's ref, five
    times on that one line of test 7. Every one of those five
    would be reported as a mismatch. Attaching nothing is the only honest reading
    of a shape this check does not cover.
    """
    report = check(f"absolute values: [{REF_A}] heating 22.20, [{REF_B}] load 14.71",
                   cell(REF_A, 22.20), cell(REF_B, 14.71))
    assert report["boundary_figures_checked"] == 0
    assert report["boundary_value_mismatches"] == 0


# ── (c) a computed ref must publish its inputs ─────────────────────────────────

def test_a_computed_ref_whose_input_is_absent_from_the_store_is_counted():
    """``evidence.computed_ref`` already refuses zero inputs — "a derived number
    with no provenance is a fabrication".  What it cannot check at construction
    time is that the inputs it names resolve, because it has no ledger then.  This
    is that check, against the ledger the number is actually published with."""
    derived = {"ref_id": REF_C, "kind": "computed", "lane": "derived",
               "label": "Specific heating demand", "method": "divide",
               "inputs": [REF_A, REF_B], "value": 57.5}

    report = check(f"Specific demand is 57.5 kWh/(m²a) [{REF_C}].",
                   derived, cell(REF_A, 5750.0))

    assert report["boundary_computed_input_gaps"] == 1
    assert report["boundary_computed_input_gap_details"] == [
        {"ref": REF_C, "missing": [REF_B]}]


def test_a_computed_ref_whose_inputs_all_resolve_is_clean():
    derived = {"ref_id": REF_C, "kind": "computed", "lane": "derived",
               "label": "Specific heating demand", "method": "divide",
               "inputs": [REF_A, REF_B], "value": 57.5}
    report = check(f"Specific demand is 57.5 [{REF_C}].",
                   derived, cell(REF_A, 5750.0), cell(REF_B, 100.0))
    assert report["boundary_computed_input_gaps"] == 0


def test_a_computed_ref_that_is_never_cited_is_not_examined():
    """The invariant is about what the ANSWER leans on.  A ref carried in the
    ledger and not cited makes no claim to the reader."""
    derived = {"ref_id": REF_C, "kind": "computed", "lane": "derived", "label": "x",
               "method": "divide", "inputs": [REF_B], "value": 1.0}
    assert check("no citations here", derived)["boundary_computed_input_gaps"] == 0


# ── the reconstruction reads the STORE, not the live object ────────────────────

@pytest.fixture()
def db(tmp_path, monkeypatch):
    """A private SQLite file, so a test turn never lands in the dev database."""
    monkeypatch.setattr(settings, "DB_PATH", str(tmp_path / "citation.sqlite3"))
    monkeypatch.setattr(conversations, "_conn", None)
    conversations.init_db()
    yield conversations
    if conversations._conn is not None:
        conversations._conn.close()
    conversations._conn = None


def test_the_citable_set_is_rebuilt_from_persisted_ledgers(db):
    """Turn 1's refs resolve for turn 2 because they were WRITTEN, not because a
    process remembers them.  This is the property the durable carry rests on, and
    reconstructing it here is what makes the two independent."""
    cid = db.create("t")["id"]
    db.append(cid, "assistant", "first answer", ledger=[cell(REF_A, 57.5)])

    citable = main._reconstruct_citable_set(cid, [cell(REF_B, 0.6)])

    assert set(citable) == {REF_A, REF_B}
    assert citable[REF_A]["value"] == 57.5      # read back out of ledger_json


def test_a_ref_that_lives_only_in_process_memory_does_not_resolve(db, monkeypatch):
    """THE POINT OF THE WHOLE UNIT.  ``brain._CARRY`` is the live object under
    suspicion; a ref it holds that no ``ledger_json`` carries is not evidence the
    stored answer can be checked against, however real it was inside the turn.

    This is not hypothetical: brain's own comment records the case — refs a
    BACKGROUND call lands after the ``done`` event reach the in-memory carry and
    no ``ledger_json`` at all, because the turn has already been written.
    """
    cid = db.create("t")["id"]
    monkeypatch.setitem(brain._CARRY, cid,
                        {"at": 0.0, "refs": {REF_B: cell(REF_B, 0.6)},
                         "pending": None, "dead_ends": [], "background": [],
                         "landed": []})

    citable = main._reconstruct_citable_set(cid, [])

    assert REF_B not in citable
    assert main._citation_invariant(f"n50 is 0.6 1/h [{REF_B}]",
                                    citable)["boundary_unresolved_citations"] == 1


def test_this_turns_ledger_is_read_through_the_serialiser_the_store_will_use(db):
    """Not a copy of the live list — the value that will actually be in the column.

    ``conversations.append`` writes ``json.dumps(..., default=str)``, so a value
    only Python understands lands in the database as a STRING.  Seeing it here as
    the store will see it is the difference between checking the record and
    checking the intention.  (Measured: a ``Decimal`` ref value round-trips to the
    string "57.5", which this check then reads back as a number rather than
    silently declining to compare.)
    """
    from decimal import Decimal
    cid = db.create("t")["id"]

    citable = main._reconstruct_citable_set(cid, [cell(REF_A, Decimal("57.5"))])

    assert citable[REF_A]["value"] == "57.5", "default=str, exactly as the column gets it"
    assert main._boundary_ref_value(citable[REF_A]) == 57.5
    assert main._citation_invariant(f"demand is 57.5 [{REF_A}]",
                                    citable)["boundary_value_mismatches"] == 0


def test_the_durable_carry_blob_is_read_and_holds_no_refs_today(db):
    """``carry_json`` is ``{pending, dead_ends, saved_at}`` in this tree — brain
    deliberately does not write refs through it ("that ledger IS the record").
    The reader exists anyway, because a named source nobody reads is how a source
    goes missing; it measures zero, and this test is what says so out loud.
    """
    cid = db.create("t")["id"]
    db.set_carry(cid, {"pending": None, "dead_ends": [], "saved_at": "now"})

    assert main._refs_in_carry(db.get_carry(cid)) == {}
    # ...and a shape that DID carry refs would be picked up rather than ignored.
    assert main._refs_in_carry({"refs": {REF_A: cell(REF_A, 1.0)}}) == {
        REF_A: cell(REF_A, 1.0)}
    assert main._refs_in_carry({"refs": [cell(REF_A, 1.0)]}) == {REF_A: cell(REF_A, 1.0)}
    assert main._refs_in_carry(None) == {}


# ── the endpoint: counting only, and never in the way ──────────────────────────

@pytest.fixture()
def client(db, tmp_path, monkeypatch):
    monkeypatch.setattr(main, "_UPLOAD_DIR", tmp_path / "uploads")
    return TestClient(main.app)


def _script(monkeypatch, stream):
    async def fake(history, ctx=None, *, request_id=None):
        for event in stream:
            yield event
    monkeypatch.setattr(brain, "stream_reply", fake)


def _stored_usage(cid: str) -> dict:
    row = conversations._connect().execute(
        "SELECT usage_json FROM messages WHERE conversation_id = ? AND role = 'assistant' "
        "ORDER BY id DESC LIMIT 1", (cid,)).fetchone()
    return json.loads(row["usage_json"])


def test_a_clean_turn_records_the_boundary_verdict_beside_its_own(client, monkeypatch):
    """A zero that was never written and a zero that was measured look identical
    from outside, which is how ``usage_json`` came to be blind to every turn since
    the last restart.  So the verdict is stored on a CLEAN turn too."""
    ref = cell(REF_A, 57.5)
    _script(monkeypatch, [
        events.text(f"Heating demand is 57.5 kWh/(m²a) [{REF_A}]."),
        events.done(ledger=[ref], usage={"prompt": 10, "completion": 2})])

    res = client.post("/ask", json={"message": "heating?"})
    usage = _stored_usage(res.headers["X-Conversation-Id"])

    assert usage["boundary_check"] == "ok"
    assert usage["boundary_value_mismatches"] == 0
    assert usage["boundary_unresolved_citations"] == 0
    assert usage["boundary_figures_checked"] == 1
    assert usage["boundary_citable_refs"] == 1
    # brain's own counters are untouched: two opinions, separately readable.
    assert usage["prompt"] == 10


def test_the_boundary_verdict_survives_to_ops_turns(client, monkeypatch):
    """A counter that reaches only a log file is a counter nobody will ever use to
    measure the false-positive rate this unit ships owing."""
    _script(monkeypatch, [
        events.text(f"n50 is **50.00 1/h** [{REF_B}]."),
        events.done(ledger=[cell(REF_B, 0.6, label="n50", unit="1/h")],
                    usage={"prompt": 1, "completion": 1})])
    cid = client.post("/ask", json={"message": "n50?"}).headers["X-Conversation-Id"]

    turns = client.get("/ops/turns").json()["turns"]
    mine = [t for t in turns if t["conversation_id"] == cid][0]

    assert mine["boundary_value_mismatches"] == 1
    assert mine["boundary_value_mismatch_details"][0]["figure"] == 50.0


def test_the_check_never_alters_the_answer_or_the_stream(client, monkeypatch):
    """It is an instrument.  A turn whose every figure contradicts its citation is
    still delivered verbatim and still stored — counting only, this release."""
    answer = f"n50 is **50.00 1/h** [{REF_B}]."
    _script(monkeypatch, [events.text(answer),
                          events.done(ledger=[cell(REF_B, 0.6)], usage={"prompt": 1})])

    res = client.post("/ask", json={"message": "n50?"})
    cid = res.headers["X-Conversation-Id"]

    assert res.status_code == 200
    assert answer in res.text
    assert conversations.messages(cid)[-1]["content"] == answer


def test_a_failure_of_the_check_can_never_break_an_append(client, monkeypatch):
    """The rule this whole path is built around.

    ``conversations.append`` already applies it one level down for a column its
    database may not have — "a turn is worth more than its telemetry".  Here the
    instrument itself explodes, and the turn is stored anyway, with its content,
    its ledger and its usage intact; the failure is recorded as a failure rather
    than as a clean bill of health.
    """
    def boom(*_a, **_k):
        raise RuntimeError("the store fell over mid-check")
    monkeypatch.setattr(main, "_reconstruct_citable_set", boom)
    before = main._boundary_check_errors

    _script(monkeypatch, [events.text(f"Heating is 57.5 [{REF_A}]."),
                          events.done(ledger=[cell(REF_A, 57.5)],
                                      usage={"prompt": 7, "completion": 3})])
    res = client.post("/ask", json={"message": "heating?"})
    cid = res.headers["X-Conversation-Id"]

    assert res.status_code == 200
    stored = conversations.messages(cid)[-1]
    assert stored["content"] == f"Heating is 57.5 [{REF_A}]."
    assert stored["ledger"][0]["ref_id"] == REF_A
    usage = _stored_usage(cid)
    assert usage["prompt"] == 7 and usage["completion"] == 3
    assert usage["boundary_check"] == "error"
    assert "boundary_value_mismatches" not in usage, \
        "a broken check must not report a clean count"
    assert main._boundary_check_errors == before + 1


def test_a_report_one_key_short_is_survived_too(client, monkeypatch):
    """The case that made the first version of this file pass while half-guarded.

    The test above patches ``_reconstruct_citable_set``, which sat INSIDE the
    original ``try`` — so it proved the guard over the two calls it already covered
    and nothing about the dozen subscripts after them. Review measured the gap by
    patching ``_citation_invariant`` to return a dict one key short: ``KeyError``
    escaped the tail, ``/ask`` propagated it, and the assistant message was never
    written — ``messages in db: ['user']``. The turn was lost by the instrument.

    So this one patches the OUTER function, which is the only placement that can
    fail if the guard narrows again. An instrument may not break its subject, and a
    test that cannot observe that is decoration.
    """
    monkeypatch.setattr(main, "_citation_invariant",
                        lambda *_a, **_k: {"boundary_citable_refs": 1})
    before = main._boundary_check_errors

    _script(monkeypatch, [events.text(f"Heating is 57.5 [{REF_A}]."),
                          events.done(ledger=[cell(REF_A, 57.5)],
                                      usage={"prompt": 7, "completion": 3})])
    res = client.post("/ask", json={"message": "heating?"})
    cid = res.headers["X-Conversation-Id"]

    assert res.status_code == 200
    stored = conversations.messages(cid)[-1]
    assert stored["content"] == f"Heating is 57.5 [{REF_A}]."
    assert _stored_usage(cid)["boundary_check"] == "error"
    assert main._boundary_check_errors == before + 1


def test_the_check_does_not_give_a_turn_a_usage_record_it_never_had(client, monkeypatch):
    """``usage_json`` NULL means "this turn recorded nothing", and that is a real
    distinction from an empty dict — the same distinction ``append`` keeps for
    ``header``.  An instrument that manufactures a record changes what the store
    means."""
    _script(monkeypatch, [events.text("no numbers here"), events.done()])
    cid = client.post("/ask", json={"message": "hello"}).headers["X-Conversation-Id"]

    row = conversations._connect().execute(
        "SELECT content, usage_json FROM messages WHERE conversation_id = ? "
        "AND role = 'assistant'", (cid,)).fetchone()
    assert row["content"] == "no numbers here"
    assert row["usage_json"] is None


def test_a_finding_is_logged_critical_and_carries_no_answer_text_or_label(client, monkeypatch, caplog):
    """CRITICAL, because the answer on its way to a user carries a number whose
    stated provenance does not hold up.  And ids and numbers ONLY: a cell label is
    workbook content, this repository has read "CLIENT NAME: Jane Doe, 12 Privet
    Drive" out of a real file, and a log aggregator is not owner-scoped.
    """
    _script(monkeypatch, [
        events.text(f"n50 for 12 Privet Drive is **50.00 1/h** [{REF_B}]."),
        events.done(ledger=[cell(REF_B, 0.6, label="CLIENT NAME: Jane Doe")],
                    usage={"prompt": 1})])

    with caplog.at_level(logging.CRITICAL, logger="app.main"):
        client.post("/ask", json={"message": "n50?"})

    critical = [r for r in caplog.records if r.levelno == logging.CRITICAL]
    assert critical, "a mismatch at the boundary is not a debug-level event"
    line = critical[0].getMessage()
    assert "CITATION INVARIANT" in line and "counting only" in line
    assert REF_B in line and "50.0" in line
    assert "Jane Doe" not in line and "Privet" not in line


def test_a_clean_turn_logs_nothing_critical(client, monkeypatch, caplog):
    _script(monkeypatch, [events.text(f"Heating is 57.5 [{REF_A}]."),
                          events.done(ledger=[cell(REF_A, 57.5)], usage={"prompt": 1})])

    with caplog.at_level(logging.CRITICAL, logger="app.main"):
        client.post("/ask", json={"message": "heating?"})

    assert [r for r in caplog.records if r.levelno == logging.CRITICAL] == []


def test_a_carried_citation_resolves_because_the_earlier_turn_was_stored(client, monkeypatch):
    """The honest half of the same coin.  A ref established in an earlier turn is
    citable in a later one — a ref is a real tool result whichever turn minted it
    — and here that holds because turn 1 was WRITTEN, not because a process
    remembers it."""
    _script(monkeypatch, [events.text(f"Heating is 57.5 [{REF_A}]."),
                          events.done(ledger=[cell(REF_A, 57.5)], usage={"prompt": 1})])
    cid = client.post("/ask", json={"message": "heating?"}).headers["X-Conversation-Id"]

    # turn 2 cites turn 1's ref and publishes no ledger of its own
    _script(monkeypatch, [events.text(f"As established, 57.5 kWh/(m²a) [{REF_A}]."),
                          events.done(usage={"prompt": 2})])
    client.post("/ask", json={"message": "again?", "conversation_id": cid})

    usage = _stored_usage(cid)
    assert usage["boundary_unresolved_citations"] == 0
    assert usage["boundary_citable_refs"] == 1
    assert usage["boundary_value_mismatches"] == 0


# ── the invariant may not be quietly disconnected ──────────────────────────────

def test_the_check_is_wired_into_the_persistence_path():
    """``usage_json`` was once written only by a startup migration, so the endpoint
    that reads it was blind to every turn since the last restart and looked
    healthy throughout.  The defence against a repeat is a test that fails when
    the call site goes away, not a docstring saying it is there."""
    import inspect
    source = inspect.getsource(main.ask)
    assert "_check_citation_invariant" in source
    # `rindex`, not `index`: this route appends TWICE — the user's message near the
    # top, the assistant's at the end — and it is the assistant write the invariant
    # has to precede.
    assert source.index("_check_citation_invariant") < source.rindex("conversations.append"), \
        "the invariant runs on the value about to leave, before it is written"
    # ...and the text to be persisted is fixed BEFORE the check runs, because the
    # check adds keys to `usage` and `_persisted_assistant_text` branches on
    # whether `usage` is empty. A turn that recorded nothing must keep reading as
    # a turn that recorded nothing.
    assert source.index("_persisted_assistant_text") < source.index("_check_citation_invariant")


# ── the scrub governs the project_context lane like every other ─────────────────


def _pc_ref(value="0.45"):
    """A persisted project_context ref, in ``EvidenceRef.to_dict`` shape."""
    from app import evidence
    return evidence.project_context_ref(
        "fact-1", label="decisions_log: n50 target", value=value,
        source_owner="alice", project_id="proj-a", author="alice",
        valid_from="2026-09-01", valid_to=None, recorded_at="2026-09-02",
        approval_state="candidate_external", source_episode="ep-1").to_dict()


def test_gc1_3_an_uncited_project_context_id_becomes_the_scrub_marker():
    """G-C1.3 — a project_context ref_id NOT in the ledger, cited in prose, becomes
    a visible ``[?]`` via ``brain._CitationScrub`` — never a silent dead id. The
    scrub is lane-agnostic, so Brain C is held to it exactly like Brain A/B.
    """
    pc = _pc_ref()
    rid = pc["ref_id"]
    # It is shaped like a real citation, or the scrub would never examine it.
    assert brain._CITATION_RE.fullmatch(f"[{rid}]")

    scrub = brain._CitationScrub({})
    out = scrub.feed(f"our airtightness target is 0.45 1/h [{rid}].") + scrub.flush()
    assert "[?]" in out and f"[{rid}]" not in out
    assert rid in scrub.unknown


def test_gc1_3_a_recorded_project_id_in_the_ledger_keeps_its_chip():
    """The honest half — a resolvable C ref is not scrubbed. Anti-vacuity for the
    test above: proves the marker fires on the unknown id, not on every id."""
    pc = _pc_ref()
    rid = pc["ref_id"]
    scrub = brain._CitationScrub({rid: pc})
    kept = scrub.feed(f"our recorded target is [{rid}].") + scrub.flush()
    assert f"[{rid}]" in kept and "[?]" not in kept
    assert not scrub.unknown


def test_a_lone_comma_in_a_spanish_or_german_answer_is_a_decimal_comma_and_skipped():
    """Agent eval v2 (2026-09-30), C2-es/C2-de: "9,726 %" is 9.726 in Spanish and
    German. Read as grouping it is a CRITICAL false accusation the moment brain
    publishes the answer; it is a decimal comma, which this check never reads."""
    margin = cell(REF_B, 9.726027397260275, label="Overheating Frequency margin", unit="%")
    for text in (f"El margen de sobrecalentamiento es 9,726 % [{REF_B}].",
                 f"Die Marge der Überhitzungshäufigkeit ist 9,726 % [{REF_B}]."):
        report = check(text, margin)
        assert report["boundary_value_mismatches"] == 0
        assert report["boundary_figures_checked"] == 0, "skipped like 0,6, not guessed"
    # English keeps the grouping reading, and the check that goes with it.
    report = check(f"The overheating margin is 9,726 % [{REF_B}].", margin)
    assert report["boundary_value_mismatches"] == 1
    assert report["boundary_value_mismatch_details"][0]["figure"] == 9726.0
    # A Spanish answer's unambiguous figures are still checked.
    report = check(f"La demanda de calefacción es **150.0 kWh/(m²a)** [{REF_A}].",
                   cell(REF_A, 57.5))
    assert report["boundary_value_mismatches"] == 1
