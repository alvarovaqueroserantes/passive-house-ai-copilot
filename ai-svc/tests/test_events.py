"""``app/events.py`` — the wire, and the three properties an additive field must have.

This module tests the NDJSON constructors directly. It exists because Wave 3 puts
a ``card`` on ``tool_result`` and the whole argument for doing that additively —
zero migration, zero rollback — rests on properties nobody was checking:

1. **Omission is byte-identical.** Not "the dict is missing a key": the SERIALISED
   line is the same string it was before the parameter existed. That is what makes
   an old client safe against a new server, so the assertions below compare
   ``events.dumps(...)`` against a literal, key order included, rather than
   comparing dicts.
2. **An unknown card never reaches the wire.** The frozen contract requires the
   client to fall back to ``generic`` on an unrecognised card, and the cheapest way
   to honour that is to make it unreachable from this side. Same discipline
   ``code`` already has with ``ok=True``.
3. **The eight live in one place.** ``events.CARD_KINDS`` is derived from
   ``events.CardKind``, so a vocabulary change is one edit; the test below fails if
   anyone re-spells the list a second time and the two drift.

Wave 4 puts a ``review`` on ``done`` and the argument is the same one, so the three
properties are re-proved against THAT constructor rather than assumed to carry
over — they are properties of a function, and ``done`` is not the function they
were established on. Three claims are additionally specific to it and are asserted
here because nothing else in the tree can: that ``review`` is a top-level key which
leaves ``usage`` untouched (a pending decision is not a cost, and the sanctioned
shape of a ``usage`` key is a counter ``/ops/turns`` aggregates); that the
vocabulary carries no DECISION word, because the field says what the turn is
waiting on and never what the reader chose; and that ``Stage`` did not grow a fifth
member, which is the change this field exists to avoid.

The other constructors are covered where their features are: ``code`` on a failed
``tool_result`` in ``test_wave1_codes.py`` (which owns the failure taxonomy and
pins its call sites byte for byte), the durable ``turn_events`` row in
``test_turn_events.py``. What is here is the wire format itself.

Everything is in-process: no workbook, no LibreOffice, no network, no database.
"""
from __future__ import annotations

import inspect
import json
import logging
import typing

import pytest

from app import events


# The seven, spelled out ONCE more — here, on purpose. This is the only place in
# the tree that repeats them, and it is a test, so a change to the vocabulary has
# to be typed twice and reviewed once rather than sliding in as a one-word diff.
# EIGHT SINCE `plan` JOINED, and the rename is the point: this constant is the
# vocabulary written down a second time, on purpose, so a change to
# `events.CardKind` cannot pass unnoticed. It did not — the test below failed and
# somebody had to type the new member, which is the whole design.
#
# `plan` exists so `recalc` can mean what its own gloss says. It reached
# `ChangePlanView` for three waves as a recorded compromise, while the two tools
# that DO produce "a measured before/after from a real recalculation" —
# `evaluate_change` and `sweep_changes` — declared nothing and rendered as raw
# JSON.
#: The vocabulary, spelled out here so a change has to be typed twice and
#: reviewed once. ELEVEN since 2026-09-01: `cells`, `passages` and `findings`
#: took 7 of the 19 tools that reached the reader as a raw-JSON `<pre>`.
#: The name says ELEVEN and not "the current set" on purpose — a constant called
#: `THE_KINDS` could absorb a silent addition, which is the whole failure this
#: duplication exists to catch.
#: TWELVE since the design search landed. `run` is the first payload that is
#: not an answer at all — work STARTED, with a job id and no numbers yet.
#: THIRTEEN since `submission`, and that one was added because a PRODUCER had
#: started working around the client: `cert_review.review_submission` orders its
#: return dict so `summary` survives "the client slices the first 2,000
#: characters".
THE_THIRTEEN = {"kpis", "recalc", "options", "graph", "text", "compliance", "plan",
                "cells", "passages", "findings", "run", "submission", "web", "generic"}


# ── the vocabulary ────────────────────────────────────────────────────────────

def test_card_kinds_is_exactly_the_thirteen():
    assert events.CARD_KINDS == THE_THIRTEEN


def test_card_kinds_is_derived_from_the_literal_so_there_is_one_source():
    """One place, not two. ``CardKind`` is the declaration; ``CARD_KINDS`` is a
    view of it. A second hand-written list is the failure mode this asserts away:
    the plan's own six and the shipped registry disagreed for two days precisely
    because the vocabulary was written down somewhere it could not be checked."""
    assert events.CARD_KINDS == frozenset(typing.get_args(events.CardKind))
    assert isinstance(events.CARD_KINDS, frozenset), (
        "a mutable set would let any importer edit the vocabulary in place")


def test_generic_is_itself_a_legal_card():
    """The client's fallback name must be a value the server may also send, or
    'no card' and 'generic card' would render as two different things while
    meaning one."""
    assert "generic" in events.CARD_KINDS


def test_cell_is_not_a_card_and_kpis_and_text_are():
    """The amendment, pinned with its reason.

    The superseded DSH-CORDIS integration plan froze six keys including
    ``cell``. Measured 2026-08-30: ``sorted(toolkit.EXECUTORS)`` is 27 names and
    ``read_cell`` is not among them, so ``cell`` names nothing; and keying
    ``kpi_breakdown`` and ``read_result`` to ``generic`` would delete two views
    that render today. Seven, not six."""
    assert "cell" not in events.CARD_KINDS
    assert {"kpis", "text"} <= events.CARD_KINDS


# ── property 1: omission is byte-identical ────────────────────────────────────

# The exact line a caller that knows nothing about cards produces. Pinned as a
# string, not a dict, because "byte-identical" is a claim about the bytes.
NO_CARD_LINE = ('{"type": "tool_result", "id": "c1", "name": "kpi_breakdown", '
                '"ok": true, "summary": "heating 80.99", '
                '"data": {"heating": 80.99}, "evidence": []}\n')


def _minimal(**kw) -> dict:
    return events.tool_result("c1", "kpi_breakdown", ok=True,
                              data={"heating": 80.99}, summary="heating 80.99",
                              **kw)


def test_a_caller_that_passes_no_card_emits_the_line_it_always_did():
    assert events.dumps(_minimal()) == NO_CARD_LINE


def test_card_none_is_omitted_not_emitted_as_null():
    """``null`` on the wire would be a third state — 'declared nothing' — that a
    client would have to distinguish from absence. There are two states."""
    assert events.dumps(_minimal(card=None)) == NO_CARD_LINE
    assert "card" not in _minimal(card=None)


def test_every_other_constructor_is_untouched_by_this_wave():
    """The card is a ``tool_result`` field. Nothing else on the wire grew one, and
    the eight types are still eight."""
    assert events.dumps(events.tool_call("c1", "read_file", {"path": "x"})) == (
        '{"type": "tool_call", "id": "c1", "name": "read_file", '
        '"args": {"path": "x"}}\n')
    assert len(typing.get_args(events.EventType)) == 8


# ── property 2: only the seven reach the wire ─────────────────────────────────

@pytest.mark.parametrize("kind", sorted(THE_THIRTEEN))
def test_each_of_the_seven_is_emitted_verbatim(kind):
    ev = _minimal(card=kind)
    assert ev["card"] == kind
    # and it survives serialisation, which is the only form the client sees
    assert json.loads(events.dumps(ev))["card"] == kind


def test_the_card_is_the_last_key_so_the_prefix_is_unchanged():
    """A new key appended cannot move an existing one. This is the same claim as
    the byte-identical test, from the other side: the with-card line is the
    without-card line with one key inserted before the closing brace."""
    with_card = events.dumps(_minimal(card="kpis"))
    assert with_card == NO_CARD_LINE[:-2] + ', "card": "kpis"}\n'


@pytest.mark.parametrize("bad", ["cell", "Recalc", "recalc ", "", "terminal",
                                 "diff", "search", "read"])
def test_a_card_outside_the_seven_is_dropped(bad):
    """Including the five keys the plan quotes from ``dsh``'s own tagged union
    (``generic|terminal|diff|search|read|web``) — that is a different product's
    vocabulary, and an unrecognised key on this wire is worse than no key: the
    client must fall back either way, and only absence needs no client change to
    be correct."""
    assert "card" not in _minimal(card=bad)


@pytest.mark.parametrize("bad", [17, 1.5, True, ["recalc"], {"kind": "recalc"},
                                 {"recalc"}, object()])
def test_a_non_string_card_is_dropped_rather_than_raising(bad):
    """``presentation_meta`` returns a dict a spec author wrote, so ``meta["card"]``
    can be anything at all — including an unhashable value, which a bare
    ``card in CARD_KINDS`` would turn into a ``TypeError`` on the answer path. A
    garnish must not be able to cost a measurement."""
    ev = _minimal(card=bad)
    assert "card" not in ev
    assert ev["data"] == {"heating": 80.99}, "the payload survived the bad card"


def test_dropping_a_card_is_logged_so_a_typo_is_visible():
    """A spec that declares ``"recalcs"`` degrades to the generic view and renders
    something plausible. Without this line, nothing anywhere would say why."""
    logger = logging.getLogger("app.events")
    records: list[logging.LogRecord] = []

    class _Catch(logging.Handler):
        def emit(self, record):  # noqa: D102
            records.append(record)

    handler = _Catch(level=logging.WARNING)
    logger.addHandler(handler)
    try:
        _minimal(card="recalcs")
        _minimal(card="recalc")   # legal — must not log
        _minimal()                # absent — must not log
    finally:
        logger.removeHandler(handler)

    assert len(records) == 1, [r.getMessage() for r in records]
    message = records[0].getMessage()
    assert "recalcs" in message and "kpi_breakdown" in message


# ── property 3: a failure has no view, because it has no payload ──────────────

def test_a_failed_result_drops_the_card_with_the_data_and_the_evidence():
    """``tool_result`` already scrubs ``data`` and ``evidence`` on a failure. The
    card names the view for a payload; a failure has none, so it is scrubbed by
    the same rule. ``card`` present therefore means: there is something to render.

    No producer is expected to reach this — ``presentation_meta(args, value)``
    needs a value a failed call never returned — but the rule is pinned so a later
    caller that computes the card before it knows the outcome cannot make the key
    mean two things."""
    ev = events.tool_result("c1", "evaluate_change", ok=False,
                            data={"heating": 80.99},
                            evidence_refs=[{"ref_id": "r1"}],
                            error_message="LibreOffice did not return",
                            guidance="Try one lever at a time.",
                            code="RECALC_FAILED", card="recalc")
    assert "card" not in ev
    assert ev["data"] is None and ev["evidence"] == []
    # the failure's own keys are unaffected by the card's arrival
    assert ev["error"] == "LibreOffice did not return"
    assert ev["guidance"] == "Try one lever at a time."
    assert ev["code"] == "RECALC_FAILED"


def test_a_failed_result_with_no_card_is_the_line_it_always_was():
    assert events.dumps(events.tool_result("c1", "read_file", ok=False,
                                           error_message="boom")) == (
        '{"type": "tool_result", "id": "c1", "name": "read_file", "ok": false, '
        '"summary": "", "data": null, "evidence": [], "error": "boom"}\n')


# ── the signature ─────────────────────────────────────────────────────────────

def test_card_is_keyword_only_and_defaults_to_none():
    """Keyword-only, like everything after ``name``: a positional card would pin
    the parameter ORDER of a function five waves have appended to."""
    param = inspect.signature(events.tool_result).parameters["card"]
    assert param.kind is inspect.Parameter.KEYWORD_ONLY
    assert param.default is None


def test_no_existing_parameter_became_required():
    """The additive rule, mechanically: every parameter but the two positional
    ones and ``ok`` still has a default, so no call site anywhere is obliged to
    change."""
    sig = inspect.signature(events.tool_result)
    required = [n for n, p in sig.parameters.items()
                if p.default is inspect.Parameter.empty]
    assert required == ["call_id", "name", "ok"]


# ══ Wave 4 (A5) — the review channel on ``done`` ══════════════════════════════
#
# A turn that ends AWAITING THE READER'S DECISION and a turn that ends with an
# answer were the same event. Everything below is the same three properties as
# above, re-proved against ``done``, plus the four claims only this field makes.

#: The vocabulary, spelled out ONCE more for the same reason ``THE_THIRTEEN`` is:
#: a change has to be typed twice and reviewed once.
THE_REVIEWS = {"plan"}

#: What the NEXT MESSAGE can be, per A5 — approve, reject-with-feedback, or a
#: takeover. Named here only to assert it is NOT this field's vocabulary: `review`
#: says what the turn is waiting on; the decision is the user's next message and
#: never travels on this wire at all.
THE_DECISIONS = ["approve", "Approve", "reject", "takeover", "feedback"]


# ── the vocabulary ────────────────────────────────────────────────────────────

def test_review_kinds_is_exactly_the_vocabulary():
    assert events.REVIEW_KINDS == THE_REVIEWS


def test_review_kinds_is_derived_from_the_literal_so_there_is_one_source():
    """Same claim as ``CARD_KINDS``', and it matters more here: with one member
    the temptation to hand-write ``{"plan"}`` beside the ``Literal`` is at its
    strongest, and that is exactly how two lists start disagreeing."""
    assert events.REVIEW_KINDS == frozenset(typing.get_args(events.ReviewKind))
    assert isinstance(events.REVIEW_KINDS, frozenset), (
        "a mutable set would let any importer edit the vocabulary in place")


def test_no_decision_word_is_a_review_kind():
    """The field names what the turn AWAITS, not what the reader answered. A
    decision arrives as the next user message — there is no event that carries
    one, and putting ``approve`` in this vocabulary would imply there is."""
    for word in THE_DECISIONS:
        assert word not in events.REVIEW_KINDS


# ── the two frozen vocabularies this field exists to leave alone ──────────────

def test_the_eight_types_are_still_eight_after_this_wave():
    """The ruling A5 is written under, asserted rather than quoted."""
    assert len(typing.get_args(events.EventType)) == 8
    assert "review" not in typing.get_args(events.EventType)


def test_stage_is_still_the_four_and_review_is_not_one_of_them():
    """``Stage`` is mirrored by hand in ``web/src/lib/types.ts`` and ITERATED by
    ``PhaseStrip``'s ``STAGE_ORDER``, which draws one box per member — so a fifth
    is not an additive field but a new column in two languages. It is also the
    wrong shape: the four are things the agent is DOING, and a review is the agent
    having stopped."""
    assert typing.get_args(events.Stage) == (
        "reading", "thinking", "working", "answering")
    assert events.REVIEW_KINDS.isdisjoint(typing.get_args(events.Stage))


# ── property 1: omission is byte-identical ────────────────────────────────────

# The exact line a caller that knows nothing about the review channel produces.
# A string, not a dict: "byte-identical" is a claim about the bytes.
NO_REVIEW_LINE = ('{"type": "done", "ledger": [], "lanes": {}, "usage": {}, '
                  '"disclaimer": ""}\n')


def _done(**kw) -> dict:
    return events.done(**kw)


def test_a_caller_that_passes_no_review_emits_the_line_it_always_did():
    assert events.dumps(_done()) == NO_REVIEW_LINE


def test_review_none_is_omitted_not_emitted_as_null():
    """``null`` would be a third state — 'the producer considered it and declined'
    — that a client would have to tell apart from absence. There are two."""
    assert events.dumps(_done(review=None)) == NO_REVIEW_LINE
    assert "review" not in _done(review=None)


def test_the_review_is_the_last_key_so_the_prefix_is_unchanged():
    """The byte-identical claim from the other side: the with-review line is the
    without-review line with one key inserted before the closing brace."""
    assert events.dumps(_done(review="plan")) == (
        NO_REVIEW_LINE[:-2] + ', "review": "plan"}\n')


def test_the_review_lands_after_header_so_neither_optional_field_moves_the_other():
    """``header`` was Wave 0's append and is still last-but-one. Two optional
    fields appended in different waves must not reorder each other, or a client
    that pinned the earlier line breaks on a turn that carries both."""
    with_both = events.dumps(_done(header={"turn_id": "t1"}, review="plan"))
    assert with_both == (
        '{"type": "done", "ledger": [], "lanes": {}, "usage": {}, '
        '"disclaimer": "", "header": {"turn_id": "t1"}, "review": "plan"}\n')
    # and the header-only line is untouched by this wave
    assert events.dumps(_done(header={"turn_id": "t1"})) == (
        NO_REVIEW_LINE[:-2] + ', "header": {"turn_id": "t1"}}\n')


def test_the_other_constructors_did_not_grow_a_review():
    """``review`` is a ``done`` field. ``status`` in particular did not grow one:
    it is the constructor A5's brief points at, its ``detail`` is free-form prose,
    and it is the wrong home for a machine-readable ending because a status is
    ephemeral — clients collapse consecutive ones into a single replaceable line."""
    assert events.dumps(events.status("answering", "presenting the plan")) == (
        '{"type": "status", "stage": "answering", '
        '"detail": "presenting the plan"}\n')
    assert "review" not in inspect.signature(events.status).parameters
    assert "review" not in inspect.signature(events.tool_result).parameters


# ── property 2: only the vocabulary reaches the wire ──────────────────────────

@pytest.mark.parametrize("kind", sorted(THE_REVIEWS))
def test_each_review_kind_is_emitted_verbatim(kind):
    ev = _done(review=kind)
    assert ev["review"] == kind
    # and it survives serialisation, which is the only form the client sees
    assert json.loads(events.dumps(ev))["review"] == kind


@pytest.mark.parametrize("bad", THE_DECISIONS + [
    "Plan", "plan ", "", "presented", "plan_mode", "confirm", "generic"])
def test_a_review_outside_the_vocabulary_is_dropped(bad):
    """Including every decision word, and including ``generic`` — the card
    channel's fallback name, which means nothing here. An unrecognised key is
    worse than no key: the client must ignore it either way, and only absence
    needs no client change to be correct."""
    assert "review" not in _done(review=bad)


@pytest.mark.parametrize("bad", [17, 1.5, True, ["plan"], {"kind": "plan"},
                                 {"plan"}, object()])
def test_a_non_string_review_is_dropped_rather_than_raising(bad):
    """``True`` is in this list on purpose: ``awaiting_review: true`` is the shape
    somebody will reach for, and ``True in {"plan"}`` is ``False`` without error,
    so it drops — but a set literal is unhashable and a bare ``in`` would raise a
    ``TypeError`` on the answer path. The terminal event must not be losable to a
    presentation key."""
    ev = _done(review=bad, ledger=[{"ref_id": "r1"}], disclaimer="d")
    assert "review" not in ev
    assert ev["ledger"] == [{"ref_id": "r1"}] and ev["disclaimer"] == "d", (
        "the turn's evidence and disclaimer survived the bad review")


def test_dropping_a_review_is_logged_so_a_typo_is_visible():
    """A producer that sends ``"plans"`` ends the turn looking ordinary. Without
    this line, nothing anywhere would say why the badge never appeared."""
    logger = logging.getLogger("app.events")
    records: list[logging.LogRecord] = []

    class _Catch(logging.Handler):
        def emit(self, record):  # noqa: D102
            records.append(record)

    handler = _Catch(level=logging.WARNING)
    logger.addHandler(handler)
    try:
        _done(review="plans")
        _done(review="plan")   # legal — must not log
        _done()                # absent — must not log
    finally:
        logger.removeHandler(handler)

    assert len(records) == 1, [r.getMessage() for r in records]
    assert "plans" in records[0].getMessage()


# ── property 4, and it is only this field's: it is not a cost ─────────────────

def test_the_review_is_top_level_and_never_touches_usage():
    """``usage`` is the turn's account of what it COST and how it went; a pending
    decision is neither, and CLAUDE.md records ``/ops/turns`` going silently blind
    over the ``usage_json`` key domain once already. So the channel is a top-level
    key, and a supplied ``usage`` comes back exactly as it went in."""
    supplied = {"rounds_used": 3, "tool_calls": 2, "answer_source": "model"}
    ev = _done(usage=dict(supplied), review="plan")
    assert ev["review"] == "plan"
    assert ev["usage"] == supplied
    assert not any("review" in k for k in ev["usage"])


def test_a_reviewed_turn_is_not_a_cut_turn():
    """The distinction that makes this field load-bearing rather than cosmetic.
    ``turn_cut`` means a LIMIT ended the turn and ``answer_source`` names who wrote
    the text; a turn that presented a plan and stopped on purpose was cut by
    nothing and its answer was the model's, so it is indistinguishable from an
    ordinary answer in both.

    Measured 2026-08-31, the client's "Continue" affordance is
    ``(turn_cut && answer_source !== "model") || pending_calls > 0 ||
    background_tasks > 0`` (``Conversation.tsx:174`` and ``:383``) — four keys, and
    the usage dict below is false on all four, which is correct: offering Continue
    here would invite the reader to spend a turn re-deciding what the platform
    stopped to ask them. ``review`` is the only thing separating the two endings.
    """
    ev = _done(usage={"turn_cut": False, "answer_source": "model",
                      "pending_calls": 0, "background_tasks": 0}, review="plan")
    assert ev["usage"]["turn_cut"] is False
    assert ev["usage"]["answer_source"] == "model"
    assert ev["usage"]["pending_calls"] == 0
    assert ev["usage"]["background_tasks"] == 0
    assert ev["review"] == "plan", (
        "the only field that distinguishes this ending from an ordinary one")


def test_the_rest_of_the_terminal_event_is_unaffected():
    ev = _done(ledger=[{"ref_id": "r1"}], lanes={"corpus": 2},
               usage={"rounds_used": 3}, disclaimer="design-stage estimate",
               header={"turn_id": "t1"}, review="plan")
    assert ev["ledger"] == [{"ref_id": "r1"}]
    assert ev["lanes"] == {"corpus": 2}
    assert ev["disclaimer"] == "design-stage estimate"
    assert ev["header"] == {"turn_id": "t1"}


# ── the signature ─────────────────────────────────────────────────────────────

def test_review_is_keyword_only_and_defaults_to_none():
    param = inspect.signature(events.done).parameters["review"]
    assert param.kind is inspect.Parameter.KEYWORD_ONLY
    assert param.default is None


def test_done_has_no_required_parameter_at_all():
    """``done`` is called on every turn including the ones that gathered nothing,
    so every parameter has a default and this wave did not change that."""
    sig = inspect.signature(events.done)
    required = [n for n, p in sig.parameters.items()
                if p.default is inspect.Parameter.empty]
    assert required == []
