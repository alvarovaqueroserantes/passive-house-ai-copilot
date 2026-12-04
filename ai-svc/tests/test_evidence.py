"""Tests for the Evidence Ledger.

The platform's one promise is that any number it shows can be opened. That is a
property of this module: ref ids are content-derived so identical facts converge,
failures never carry evidence, and a derived value that names no inputs is
refused outright.

And the one kind whose content the platform did not author — a quote lifted out
of a document the user supplied — may be shown and cited but may not feed a
derived number until a human confirms the reading.

The last section covers the other half of what this module is now responsible
for: a failure carries a groupable ``code`` beside its sentence, from one
vocabulary rather than three. The invariant that a derived number's inputs must
resolve lives next door, in ``tests/test_invariants_computed_ref.py``.
"""
from __future__ import annotations

import pytest

from app.evidence import (ERROR_CODES, REMEDIES, EvidenceRef, Ledger, cell_ref,
                          computed_ref, document_ref, dumps, error, passage_ref,
                          record_ref, result, web_ref)


# ── ref identity ──────────────────────────────────────────────────────────────

def test_the_same_fact_from_two_tools_gets_the_same_id():
    a = cell_ref("Verification!I36", label="Heating demand", value=15.2)
    b = cell_ref("Verification!I36", label="Heating demand", value=15.2, sheet="Verification")

    # The value and sheet are not part of the identity: the ref points at the
    # coordinate, so two tools reading one cell must converge on one ledger entry.
    assert a.ref_id == b.ref_id


def test_different_cells_never_collide():
    a = cell_ref("Verification!I36", label="Heating demand")
    b = cell_ref("Verification!I37", label="Heating load")

    assert a.ref_id != b.ref_id


def test_the_kind_is_legible_in_the_id():
    assert cell_ref("A1", label="x").ref_id.startswith("c")
    assert passage_ref("PHPP manual", label="x").ref_id.startswith("p")
    assert record_ref("components", "42", label="x").ref_id.startswith("r")
    assert computed_ref("sum", label="x", inputs=["c1"]).ref_id.startswith("c")


# ── the four kinds ────────────────────────────────────────────────────────────

def test_a_recalculated_cell_declares_a_different_lane_from_a_read_one():
    read = cell_ref("Verification!I36", label="Heating demand")
    recalculated = cell_ref("Verification!I36", label="Heating demand", exact=True)

    assert read.lane == "file_graph"
    assert recalculated.lane == "exact_recalc"
    # Same coordinate, different provenance — and the ledger must be able to hold
    # both, because "what the file says" and "what it recalculates to" can differ.
    assert read.ref_id != recalculated.ref_id


def test_a_derived_value_must_name_what_it_came_from():
    with pytest.raises(ValueError, match="fabrication"):
        computed_ref("margin", label="Margin to the 15 kWh limit", inputs=[])


def test_a_derived_value_accepts_refs_or_their_ids():
    source = cell_ref("Verification!I36", label="Heating demand", value=15.2)
    from_ref = computed_ref("margin", label="Margin", inputs=[source], value=-0.2)
    from_id = computed_ref("margin", label="Margin", inputs=[source.ref_id], value=-0.2)

    assert from_ref.inputs == from_id.inputs == (source.ref_id,)


def test_serialisation_drops_empties_but_never_the_id():
    d = passage_ref("PHPP manual", label="Criteria", section="3.1").to_dict()

    assert d["ref_id"] and d["document"] == "PHPP manual" and d["section"] == "3.1"
    assert "coordinate" not in d and "inputs" not in d


def test_web_ref_keeps_external_provenance_and_uses_web_lane():
    ref = web_ref(
        "https://example.com/window.pdf",
        label="Window installation detail",
        text="Psi = 0.04 W/(mK)",
        domain="example.com",
        source_type="manufacturer",
        terms_status="allowed",
        content_hash="abc123",
    )

    payload = ref.to_dict()
    assert ref.kind == "passage"
    assert ref.lane == "web"
    assert payload["url"] == "https://example.com/window.pdf"
    assert payload["domain"] == "example.com"
    assert payload["terms_status"] == "allowed"
    assert payload["content_hash"] == "abc123"


# ── the ledger ────────────────────────────────────────────────────────────────

def test_the_ledger_dedupes_and_keeps_the_first_sighting():
    ledger = Ledger()
    first = cell_ref("Verification!I36", label="Heating demand", value=15.2)
    again = cell_ref("Verification!I36", label="Heating demand", value=99.9)

    ids = ledger.add(first) + ledger.add(again)

    assert ids[0] == ids[1]
    assert len(ledger) == 1
    assert ledger.get(first.ref_id).value == 15.2


def test_the_ledger_ignores_nothing_gracefully():
    ledger = Ledger()

    assert ledger.add(None) == []
    assert len(ledger) == 0


def test_lane_counts_show_where_an_answer_rests():
    ledger = Ledger()
    ledger.extend([
        cell_ref("Verification!I36", label="Heating demand"),
        cell_ref("Verification!I37", label="Heating load", exact=True),
        passage_ref("PHPP manual", label="Criteria"),
        record_ref("components", "42", label="A certified window"),
    ])

    assert ledger.by_lane() == {"file_graph": 1, "exact_recalc": 1,
                                "corpus": 1, "reference_data": 1}


def test_membership_is_by_ref_id():
    ledger = Ledger()
    ref = cell_ref("A1", label="x")
    ledger.add(ref)

    assert ref.ref_id in ledger
    assert "nonexistent" not in ledger


# ── tool return shapes ────────────────────────────────────────────────────────

def test_a_result_carries_its_refs_as_plain_dicts():
    ref = cell_ref("Verification!I36", label="Heating demand", value=15.2)
    out = result({"kpi": 15.2}, [ref, None])

    assert out["data"] == {"kpi": 15.2}
    assert [r["ref_id"] for r in out["evidence"]] == [ref.ref_id]


def test_an_error_never_carries_evidence():
    out = error("File not found", guidance="Upload a workbook.")

    assert out["data"] is None and out["evidence"] == []
    assert out["error"] == "File not found"
    assert out["guidance"] == "Upload a workbook."


def test_refs_are_immutable_so_a_published_fact_cannot_be_rewritten():
    ref = cell_ref("Verification!I36", label="Heating demand", value=15.2)

    with pytest.raises(Exception):
        ref.value = 99.9  # type: ignore[misc]
    assert isinstance(ref, EvidenceRef)


# ── the untrusted kind ────────────────────────────────────────────────────────
#
# ``document`` is the only kind carrying content the platform did not author: it
# is whatever a text extractor guessed a supplier PDF said. Until this section it
# had no test at all, and it still has no caller in ``app/`` (grepped 2026-08-28:
# ``document_ref`` occurs once in the whole tree, at its own definition). So it is
# a forward contract, and these tests are the only thing holding it still until a
# surface renders it — which is exactly when a drift would become user-visible.


def test_a_supplied_document_declares_itself_untrusted_and_unconfirmed():
    ref = document_ref("glazing-datasheet.pdf", label="Ug from the datasheet",
                       text="Ug = 0.52 W/(m²K) (EN 673)", page=3, value=0.52,
                       unit="W/(m²K)")

    assert ref.kind == "document" and ref.lane == "supplied_doc"
    # The default is the safe one: nobody has yet agreed the extractor read this
    # right, so the ref may be shown and quoted but may not feed a number.
    assert ref.confirmed is False

    d = ref.to_dict()
    assert d["text"] == "Ug = 0.52 W/(m²K) (EN 673)" and d["page"] == 3
    # ``confirmed: False`` has to survive serialisation. ``to_dict`` drops empties,
    # and a flag missing from the wire reads as "no opinion" rather than "not yet".
    assert d["confirmed"] is False
    assert ref.ref_id.startswith("d")


def test_a_document_ref_without_its_quote_is_refused():
    for missing in ("", "   ", "\n\t "):
        with pytest.raises(ValueError) as exc:
            document_ref("supplier-quote.pdf", label="Uf", text=missing)
        # Named, not generic: the reader has to learn WHICH document arrived
        # without the sentence its number was read from.
        assert "supplier-quote.pdf" in str(exc.value)


def test_the_quote_is_not_optional_in_the_signature():
    # ``text`` is keyword-only with no default, so no caller can forget it
    # quietly. With zero callers today the signature is the whole guard against a
    # future one constructing a number nobody can check against the source.
    with pytest.raises(TypeError):
        document_ref("supplier-quote.pdf", label="Uf")  # type: ignore[call-arg]


def test_an_unconfirmed_reading_may_not_feed_a_derived_number():
    reading = document_ref("supplier-quote.pdf", label="Uf",
                           text="Uf = 0.95 W/(m²K)", page=2, value=0.95)

    with pytest.raises(ValueError) as exc:
        computed_ref("uw_from_components", label="Uw",
                     inputs=[cell_ref("Windows!L15", label="Frame area"), reading])

    # The refusal names the document, because the fix is to go and confirm that
    # one reading — not to guess which of several inputs was the untrusted one.
    assert "supplier-quote.pdf" in str(exc.value)


def test_a_confirmed_reading_may():
    area = cell_ref("Windows!L15", label="Frame area", value=1.2)
    reading = document_ref("supplier-quote.pdf", label="Uf", text="Uf = 0.95 W/(m²K)",
                           page=2, value=0.95, confirmed=True)

    derived = computed_ref("uw_from_components", label="Uw",
                           inputs=[area, reading], value=0.81)

    assert derived.lane == "derived"
    assert derived.inputs == (area.ref_id, reading.ref_id)


def test_confirming_a_reading_does_not_change_which_fact_it_is():
    before = document_ref("supplier-quote.pdf", label="Uf", text="Uf = 0.95", page=2)
    after = document_ref("supplier-quote.pdf", label="Uf", text="Uf = 0.95", page=2,
                         confirmed=True)

    # Confirmation is a state change on one fact, not the arrival of a second one.
    # A ref that renumbered on confirm would strand every citation already written
    # against the old id — the answer would cite a ref the ledger no longer holds.
    assert before.ref_id == after.ref_id


def test_the_document_and_the_page_are_part_of_the_identity():
    page3 = document_ref("datasheet.pdf", label="Ug", text="Ug = 0.52", page=3)
    page4 = document_ref("datasheet.pdf", label="Ug", text="Ug = 0.52", page=4)
    no_page = document_ref("datasheet.pdf", label="Ug", text="Ug = 0.52")
    other_doc = document_ref("other-datasheet.pdf", label="Ug", text="Ug = 0.52", page=3)

    # Four distinct sources, four ledger entries. ``page`` is appended to the seed
    # only when set (evidence.py:80-82), so "page 3" and "no page recorded" are
    # different facts rather than the same one.
    assert len({page3.ref_id, page4.ref_id, no_page.ref_id, other_doc.ref_id}) == 4


def test_two_readings_off_one_page_are_two_facts():
    """This test used to pin the opposite, and it was right to.

    When C6 first covered ``document_ref`` it MEASURED that ``text`` was absent from
    the id seed, so these two quotes both minted ``da076ecbe8c`` and ``Ledger.add``'s
    ``setdefault`` kept the first and dropped the second in silence. It pinned that
    faithfully rather than quietly fixing it, which is why the defect was visible
    enough to decide on.

    The decision: for a document ref the QUOTE is the fact. ``document_ref``'s own
    docstring says the text is mandatory because "a number lifted out of a PDF
    without the sentence it came from cannot be checked by the person it is shown
    to" — so two sentences are two facts, and collapsing them lost evidence with no
    error and no log line. It is fixed at the seed, appended for the document kind
    only and for exactly the reason ``page`` is appended: no other kind's id moves.
    Verified against ``dev``: cell, passage and record ids are byte-identical.

    Fixing it was cheap precisely because nothing calls ``document_ref`` yet. After
    Wave 3 renders this kind it would not have been.
    """
    first = document_ref("datasheet.pdf", label="Ug", text="Ug = 0.52 (current spec)",
                         page=3, value=0.52)
    second = document_ref("datasheet.pdf", label="Ug", text="Ug = 1.10 (superseded)",
                          page=3, value=1.10)

    assert first.ref_id != second.ref_id, "two quotes off one page are two facts"

    ledger = Ledger()
    ledger.add(first, second)

    assert len(ledger) == 2, "neither reading may be dropped in silence"
    assert ledger.get(first.ref_id).text == "Ug = 0.52 (current spec)"
    assert ledger.get(second.ref_id).text == "Ug = 1.10 (superseded)"


def test_one_quote_read_twice_is_still_one_fact():
    """The dedupe the kind DOES want: the same sentence, cited twice, is one entry."""
    a = document_ref("datasheet.pdf", label="Ug", text="Ug = 0.52", page=3, value=0.52)
    b = document_ref("datasheet.pdf", label="Ug", text="Ug = 0.52", page=3, value=0.52)

    assert a.ref_id == b.ref_id
    ledger = Ledger()
    ledger.add(a, b)
    assert len(ledger) == 1


def test_a_supplied_document_never_collides_with_a_corpus_passage_of_the_same_name():
    # A PHPP manual the user uploaded and the corpus's own PHPP manual are not the
    # same source, and only ``kind`` and ``lane`` separate them in the seed.
    supplied = document_ref("PHPP manual", label="Criteria", text="≤ 15 kWh/(m²a)")
    corpus = passage_ref("PHPP manual", label="Criteria")

    assert supplied.ref_id != corpus.ref_id
    assert supplied.ref_id.startswith("d") and corpus.ref_id.startswith("p")


def test_the_confirmation_guard_is_object_level_so_a_bare_ref_id_slips_past_it():
    reading = document_ref("supplier-quote.pdf", label="Uf", text="Uf = 0.95", page=2)

    # MEASURED: ``computed_ref`` inspects only inputs that are ``EvidenceRef``
    # instances, so a caller that has already reduced its inputs to ids — which is
    # exactly what ``Ledger.add`` hands back — gets no protection AT CONSTRUCTION.
    # This pin stays, because that half is not fixable where it was found: the
    # constructor has no ledger, so it cannot resolve an id to the ref behind it
    # and read ``confirmed`` off it.
    derived = computed_ref("uw_from_components", label="Uw", inputs=[reading.ref_id])

    assert derived.inputs == (reading.ref_id,)

    # O3 gave the check a ledger, which is the layer that CAN resolve it, and that
    # is where the hole closes: the ledger holds the reading, so the id is not
    # missing — it is unconfirmed, and the refusal says which of the two it is.
    # Asserted here so this pin states the guard's real reach in one place; the O3
    # behaviour itself is owned by tests/test_invariants_computed_ref.py.
    with pytest.raises(ValueError, match="unconfirmed"):
        Ledger().add(reading, derived)


def test_the_quote_is_kept_verbatim_and_nothing_here_makes_it_safe_to_render():
    nasty = '<script>alert("Uw")</script> & "0.52" — em dash'

    ref = document_ref("evil.pdf", label="Uw", text=nasty)

    # Verbatim is the point of the kind: the reader checks the quote against the
    # PDF, so escaping or truncating it HERE would destroy the only thing that
    # makes an extracted number checkable. 5,000 chars survive intact.
    assert ref.text == nasty and ref.to_dict()["text"] == nasty
    assert len(document_ref("long.pdf", label="x",
                            text="A" * 5_000).to_dict()["text"]) == 5_000

    # The consequence, asserted rather than assumed: ``dumps`` is JSON-safe and
    # nothing more — ``<script>`` reaches the client intact and no HTML entity is
    # produced anywhere. Escaping belongs to the renderer, and this is the kind
    # that makes it mandatory, because this text is the one the platform did not
    # write.
    wire = dumps(ref.to_dict())
    assert "<script>" in wire
    assert "&lt;" not in wire and "&amp;" not in wire


def test_a_supplied_document_is_counted_in_its_own_lane():
    ledger = Ledger()
    ledger.extend([
        cell_ref("Verification!I36", label="Heating demand"),
        passage_ref("PHPP manual", label="Criteria"),
        document_ref("glazing-datasheet.pdf", label="Ug", text="Ug = 0.52", page=3),
        document_ref("frame-datasheet.pdf", label="Uf", text="Uf = 0.95", page=1),
    ])

    # The lane counts are what the user reads as "where this answer rests". Two
    # supplier PDFs must show up as two supplied documents, not as file evidence.
    assert ledger.by_lane() == {"file_graph": 1, "corpus": 1, "supplied_doc": 2}


# ── the failure vocabulary (T4) ───────────────────────────────────────────────
#
# ``/ops/turns`` reports ``tool_failures`` as a bare count because a failure is a
# sentence and sentences do not group. The frozen contract for this wave: an
# OPTIONAL ``info: {"name": str, "code": str}`` alongside the human message, which
# does not change shape. ``brain.FailureLedger`` keeps deduping on the string —
# the dedupe key decides when the loop force-answers, which is measured, tuned
# behaviour, and moving it in the same wave that mints the codes would make any
# regression unattributable.


def test_an_error_without_a_code_is_byte_identical_to_what_it_always_was():
    plain = error("File not found")
    guided = error("File not found", guidance="Upload a workbook.")

    # 75 calls in app/ passed neither new argument on the day this landed
    # (2026-08-28). If this dict grew a key, T4 would be a migration rather than
    # an addition and every consumer of a tool failure would have to be re-read.
    assert plain == {"data": None, "evidence": [], "error": "File not found"}
    assert guided == {"data": None, "evidence": [], "error": "File not found",
                      "guidance": "Upload a workbook."}


def test_a_code_travels_beside_the_message_and_never_inside_it():
    out = error("Workbook graph is not compiled yet — retry in a moment.",
                code="GRAPH_NOT_COMPILED", name="read_file")

    assert out["info"] == {"name": "read_file", "code": "GRAPH_NOT_COMPILED"}
    # The message is untouched: it is what the model reads and what telemetry
    # groups today, and a code appended into prose would be a third spelling of
    # the same fact.
    assert out["error"] == "Workbook graph is not compiled yet — retry in a moment."
    assert "GRAPH_NOT_COMPILED" not in out["error"]
    assert out["data"] is None and out["evidence"] == []


def test_the_remedy_is_never_appended_here():
    out = error("Workbook graph is not compiled yet.", code="GRAPH_NOT_COMPILED")

    # T4's rule, from the harness's ``remediateFsError``: the stored message stays
    # machine-oriented and the remedy is applied AT THE MODEL BOUNDARY. Appending
    # it here would put the remedy into telemetry's grouping key, where it varies
    # with nothing and helps nobody.
    assert REMEDIES["GRAPH_NOT_COMPILED"] not in out["error"]
    assert "guidance" not in out


def test_the_tool_name_defaults_to_empty_because_the_dispatcher_is_what_knows_it():
    out = error("node_id is required.", code="VALUE_INVALID")

    # ``name`` is the FAILING TOOL's name — what ``brain._FailureLog`` already keys
    # attempts on and what ``/ops/turns`` has to group by. A tool usually does not
    # know its own registered name; the dispatcher does. The key is present either
    # way, so the shape is stable and stamping it later is a write, not a schema
    # change.
    assert out["info"] == {"name": "", "code": "VALUE_INVALID"}


def test_a_misspelled_code_is_refused():
    # A grouping key that can be misspelled silently is a grouping key that
    # quietly lies — the exact defect T4 exists to remove. This raises rather than
    # accepting the string because no existing call site passes ``code``, so
    # nothing can start raising by standing still.
    with pytest.raises(ValueError, match="unknown error code"):
        error("boom", code="GRAPH_NOT_COMPILEDD")
    with pytest.raises(ValueError):
        error("boom", code="graph_not_compiled")   # the vocabulary is upper case


def test_every_code_carries_a_remedy():
    assert set(REMEDIES) == set(ERROR_CODES)
    assert all(REMEDIES[c].strip() for c in ERROR_CODES)
    assert len(set(ERROR_CODES)) == len(ERROR_CODES), "one code, one entry"


def test_the_two_modules_that_already_mint_codes_are_inside_this_vocabulary():
    """One vocabulary, or the grouping is a fiction.

    ``patch_engine`` proved the shape on eight patch-path codes and ``fs_policy``
    minted two more before this table existed. ``evidence.ERROR_CODES`` is their
    union rather than a third list, and this test is what keeps it that way: a
    code added over there fails the gate HERE, at test time, instead of raising
    inside ``error`` on a production failure path — which is the one place a
    strict vocabulary could do harm.
    """
    from app import fs_policy
    from app.harness import patch_engine

    assert set(patch_engine.ERROR_CODES) <= set(ERROR_CODES)
    assert {fs_policy.OWNER_SCOPE, fs_policy.FS_SANDBOX_DENIED} <= set(ERROR_CODES)

    # And the remedies for the codes both tables name are the SAME sentence —
    # measured identical on all 7 shared keys, 2026-08-28. Scoped to the
    # intersection on purpose: either side may grow a code the other has no
    # opinion on, but a shared code whose advice drifts means the model is told
    # two different things about one failure depending on which layer refused.
    shared = set(patch_engine._DEFAULT_REMEDIES) & set(REMEDIES)
    assert len(shared) == 7
    assert all(patch_engine._DEFAULT_REMEDIES[c] == REMEDIES[c] for c in shared)


def test_a_patch_refusal_can_be_returned_as_a_tool_error_without_a_translation():
    from app.harness.patch_engine import PatchError

    # ``eval_runner`` already turns a ``PatchError`` into ``evidence.error(...)``.
    # For that call site to carry its code, the patch vocabulary has to be
    # accepted here verbatim — a mapping layer between the two would be the second
    # vocabulary this table exists to prevent.
    exc = PatchError("ANCHOR_MISMATCH", "expected 0.15, found 0.22")
    out = error(exc.feedback, guidance=exc.remedy, code=exc.code, name="apply_patch")

    assert out["info"] == {"name": "apply_patch", "code": "ANCHOR_MISMATCH"}
