"""Golden payloads for the SPILLED-RESULT group — ``read_result``.

The sixth ``test_tool_specs_*.py``. It exists because
``tests/test_continuation_contract.py`` says so in as many words —
*"a glob, not a list: a sixth group module joins the gate by existing"* — and its
``golden_payloads`` fixture harvests ``(tool, args, value)`` triples by wrapping
``assert_render_matches`` and ``assert_pure_render``. A registered spec with no
golden here is reported as a gap by
``test_every_registered_spec_has_at_least_one_golden_payload``, which is derived
from the registry and must not be narrowed.

**Byte-exact, and short on purpose.** ``expected`` is authored here so a render
change is a diff a reviewer reads rather than a property that still holds. The
texts are therefore small: the behaviour that needs a 38,356-character result —
that a page survives ``brain._tool_message`` whole and inside its cap — is
measured in ``tests/test_read_result.py``, where the assertion is a property and
not a wall of bytes.

**Every payload here is built by the real pager.** ``toolkit.read_result_page`` is
pure, so calling it is not a shortcut around the executor — it IS the code that
chooses what the model sees, and a hand-typed payload would be a shape the tool
cannot produce.
"""
from __future__ import annotations

import copy
import pathlib
import re

import pytest

from app import events, tool_spec, toolkit
from app.tool_spec import (ToolSpec, assert_pure_continuation, assert_pure_render,
                           assert_render_matches, check_continuation,
                           presentation_meta_for)
from app.tool_specs import spill

LOCATOR = "sp_" + "0123456789abcdef" * 2

#: The preamble every non-empty page carries. Quoted once here so a golden below
#: reads as the thing that changed rather than as 160 repeated characters.
PREAMBLE = ("Stored text below, exactly as the earlier tool produced it. It is a "
            "COPY of a result already in this conversation: cite the ids that "
            "result gave you, never this call.")

ROWS = "\n".join(f"row {i}: heating {80.9877408 - i:0.7f}" for i in range(6))

FRAMED = ('head\n<untrusted-content source="corpus">\nquoted\n'
          '</untrusted-content>')

#: The six ``(text, offset, limit)`` this module exercises — every shape
#: ``read_result`` can return: a whole small result, a first page, a tail reached
#: from an offset, an offset past the end, a page moved to keep a frame whole, and
#: an empty stored result.
#:
#: HOISTED out of the parametrize it used to be typed into, so the descriptor gate
#: at the bottom and the card gate below it iterate the SAME six rather than two
#: lists that agree today. A card asserted over a subset of the payload shapes
#: would be a card asserted over the shapes somebody remembered.
GOLDEN_PAGES = [
    ("Verification!I36 heating 80.9877408 kWh/(m2a)  verified", 0, 4000),
    (ROWS, 0, 60),
    (ROWS, 56, 4000),
    ("one\ntwo", 7, 4000),
    (FRAMED, 5, 20),
    ("", 0, 4000),
]


@pytest.fixture(scope="module")
def spec() -> ToolSpec:
    tool_spec.load_specs()
    found = tool_spec.get("read_result")
    assert found is not None, "read_result has no registered spec"
    return found


def _payload(text: str, offset: int, limit: int) -> dict:
    """One real payload, from the real pager, with the locator the executor adds."""
    return {"locator": LOCATOR, **toolkit.read_result_page(text, offset, limit)}


# ── 1. a result small enough to come back whole ───────────────────────────────

def test_a_whole_result_renders_its_range_and_then_itself(spec):
    """The ``complete`` case: offset zero, nothing left over.

    The header states the range and the totals; the page follows byte for byte.
    Nothing is re-wrapped and no frame is added — a spill is a render whose quoted
    material was already framed before it was composed.
    """
    text = "Verification!I36 heating 80.9877408 kWh/(m2a)  verified"
    args = {"locator": LOCATOR, "offset": 0}
    value = _payload(text, 0, 4000)

    assert_render_matches(spec, args, value, "\n".join([
        f"read_result {LOCATOR}: characters 0-54 of 55, lines 1-1 of 1.",
        PREAMBLE,
        text,
    ]))

    descriptor = assert_pure_continuation(spec, args, value)
    assert descriptor == {"shown": 55, "total": 55, "basis": "complete"}


# ── 2. the first page of something longer ─────────────────────────────────────

def test_a_first_page_says_where_the_next_one_starts(spec):
    """``next_arg`` names ``offset`` — the only tool on this surface that may.

    The survey measured 0 of 26 advertised input schemas carrying an ``offset``;
    this one advertises it, its executor clamps and uses it, and the payload
    carries the exact character the next page begins at, so the descriptor can
    name a value the model can actually send.
    """
    args = {"locator": LOCATOR, "offset": 0}
    value = _payload(ROWS, 0, 60)

    assert_render_matches(spec, args, value, "\n".join([
        f"read_result {LOCATOR}: characters 0-51 of 155, lines 1-2 of 6.",
        PREAMBLE,
        "row 0: heating 80.9877408",
        "row 1: heating 79.9877408",
        "",
    ]))

    descriptor = assert_pure_continuation(spec, args, value)
    assert descriptor == {"shown": 52, "total": 155, "basis": "capped_by_limit",
                          "next_arg": {"name": "offset", "value": 52}}
    assert descriptor["next_arg"]["name"] in spec.parameters["properties"]


# ── 3. the tail, reached from an offset ───────────────────────────────────────

def test_a_tail_page_is_not_complete_and_offers_nowhere_to_go(spec):
    """It reached the end of the text, and it is still not the whole result.

    ``complete`` would claim nothing was left out when the first 56 characters
    were — and ``check_continuation`` would then require ``total == shown``, which
    is false. So it is ``capped_by_limit`` with a true total and no ``next_arg``.
    """
    args = {"locator": LOCATOR, "offset": 56}
    value = _payload(ROWS, 56, 4000)

    assert_render_matches(spec, args, value, "\n".join([
        f"read_result {LOCATOR}: characters 56-154 of 155, lines 3-6 of 6.",
        PREAMBLE,
        "2: heating 78.9877408",
        "row 3: heating 77.9877408",
        "row 4: heating 76.9877408",
        "row 5: heating 75.9877408",
    ]))

    descriptor = assert_pure_continuation(spec, args, value)
    assert descriptor == {"shown": 99, "total": 155, "basis": "capped_by_limit"}
    assert "next_arg" not in descriptor


# ── 4. an offset past the end ─────────────────────────────────────────────────

def test_an_offset_past_the_end_says_so_and_introduces_nothing(spec):
    """A clamp, not an error — and the render does not announce a body it has not
    got. The earlier version emitted the "Stored text below" preamble followed by
    an empty line, which is a sentence about something that is not there.
    """
    args = {"locator": LOCATOR, "offset": 7}
    value = _payload("one\ntwo", 7, 4000)

    assert_render_matches(
        spec, args, value,
        f"read_result {LOCATOR}: nothing at character 7 — the stored result is "
        "7 characters long.")

    descriptor = assert_pure_continuation(spec, args, value)
    assert descriptor == {"shown": 0, "total": 7, "basis": "capped_by_limit"}


# ── 5. a page whose end was chosen to keep a quoted block whole ───────────────

def test_a_page_that_moved_to_keep_a_quote_whole_says_that_it_moved(spec):
    """The one case where a page may exceed the limit it was given.

    20 characters were asked for and 63 come back, because the frame is atomic:
    cutting it would leave the page empty at this offset, ``next_offset`` would
    not advance and the model would be handed a loop. The render says the page
    moved rather than letting the size look arbitrary — and it emits the frame
    exactly as it was stored, opening and closing tag included, so
    ``brain._frames_balanced`` is satisfied and the render is not replaced by a
    dump of the payload.
    """
    args = {"locator": LOCATOR, "offset": 5}
    value = _payload(FRAMED, 5, 20)

    assert value["frame_boundary"] is True
    assert_render_matches(spec, args, value, "\n".join([
        f"read_result {LOCATOR}: characters 5-67 of 68, lines 2-4 of 4.",
        PREAMBLE,
        "This page ends where it does to keep a quoted block whole, so it may be "
        "shorter or longer than the limit asked for.",
        '<untrusted-content source="corpus">',
        "quoted",
        "</untrusted-content>",
    ]))

    descriptor = assert_pure_continuation(spec, args, value)
    assert descriptor == {"shown": 63, "total": 68, "basis": "capped_by_limit"}


# ── the rules the descriptor must satisfy, over every golden above ────────────

@pytest.mark.parametrize("text,offset,limit", GOLDEN_PAGES)
def test_every_golden_descriptor_passes_the_contracts_own_checker(spec, text, offset,
                                                                  limit):
    """``check_continuation`` is where ``complete`` gains its meaning
    (``total == shown``, no ``next_arg``), where a total below ``shown`` is
    rejected, and where ``next_arg.name`` is matched against what the tool
    advertises. A golden that violated it would demonstrate nothing.
    """
    args = {"locator": LOCATOR, "offset": offset}
    value = _payload(text, offset, limit)

    descriptor = spec.continuation(args, value)

    assert check_continuation(spec, descriptor) == []
    assert descriptor["total"] == len(text)
    # No scan happens anywhere in this tool, so no page of it can honestly claim
    # to have stopped part-way through one.
    assert descriptor["basis"] != "early_stopped"
    assert "scanned" not in descriptor


# ══════════════════════════════════════════════════════════════════════════════
# the card — which view this payload belongs in
# ══════════════════════════════════════════════════════════════════════════════
#
# Wave 3 / U2. `ToolSpec.presentation_meta` has existed since Wave 2 and was
# declared by **0 of 27** specs before this wave — measured 2026-08-30 against the
# branch point, `git show HEAD:ai-svc/app/tool_specs/<m>.py | grep -c
# "presentation_meta="`, which is 0 for all six group modules. Nothing in `app/`
# calls `presentation_meta_for` yet either (`app/toolkit.py` says as much at its
# "NOT wired" note), so until the wiring unit lands THESE ASSERTIONS ARE THE WHOLE
# GATE on this declaration. They cover the four ways a card can be wrong: it can
# be a word the emitter does not recognise, it can differ between two identical
# calls, it can cost a call by raising, and — the one with a user on the other end
# — it can name a view that does not exist.

#: What this module declares, written out rather than read back off the spec.
#: A table derived from the thing under test agrees with it by construction and
#: would pass unchanged if `_card_read_result` started returning `"generic"`.
CARD = "text"


@pytest.mark.parametrize("text,offset,limit", GOLDEN_PAGES)
def test_read_result_declares_the_text_card_on_every_payload_shape(spec, text, offset,
                                                                   limit):
    """The declaration itself, through the production accessor, over all six.

    Parametrized rather than looped so a failure names the payload SHAPE that broke
    it — the six are not interchangeable, and "the card is wrong on the empty page"
    is a different defect report from "the card is wrong".

    `presentation_meta_for` (`tool_spec.py:793`) rather than
    `spec.presentation_meta`, because it is the path a consumer takes and it
    answers `{}` for a spec that declares nothing — so a declaration silently lost
    reads here as `{} != {'card': 'text'}` rather than as a card that quietly
    stopped being sent.
    """
    assert spec.presentation_meta is not None, (
        "read_result no longer declares a presentation_meta; the client would fall "
        "back to `generic` and show a JSON-escaped fraction of the page")
    args = {"locator": LOCATOR, "offset": offset}
    assert presentation_meta_for(spec, args,
                                 _payload(text, offset, limit)) == {"card": CARD}


def test_the_card_is_one_of_the_seven(spec):
    """Membership against `events.CARD_KINDS` — the same frozenset
    `events.tool_result` filters on before emitting, so this gate and the emitter
    cannot come to disagree about the vocabulary.

    Without it a typo is invisible in production: the emitter DROPS an unrecognised
    card with a WARNING, the client falls back to `generic`, and the answer is
    correct in every respect except that the panel the tool asked for never opens.
    """
    args = {"locator": LOCATOR, "offset": 0}
    card = spec.presentation_meta(args, _payload(ROWS, 0, 60))["card"]
    assert card == CARD
    assert card in events.CARD_KINDS, (
        f"read_result declares {card!r}, which is not one of "
        f"{sorted(events.CARD_KINDS)}; events.tool_result would drop it")


def test_the_declared_card_is_emitted_rather_than_dropped(spec):
    """Membership proved through the emitter, not only against its set.

    `tool_result` filters, and that filter is the only thing between a declaration
    and the wire. Asserting the key comes back out is the end-to-end form of the
    assertion above — and it pins that a SUCCEEDED result keeps the card, which is
    the branch (`events.py`'s `elif kind is not None`) this declaration rides on.
    """
    args = {"locator": LOCATOR, "offset": 0}
    value = _payload(ROWS, 0, 60)
    card = spec.presentation_meta(args, value)["card"]

    emitted = events.tool_result("call_1", spec.name, ok=True, data=value,
                                 summary="", card=card)
    assert emitted["card"] == CARD


def test_the_card_is_pure_and_deterministic_under_three_calls(spec):
    """`assert_pure_render` (`tool_spec.py:1304`) holds `presentation_meta` to a
    dict, to byte-identical output across two calls on the same objects, and to no
    mutation of either input. **Reused, not re-implemented** — a second purity
    harness beside the first is how this repository ended up with a Set and a
    switch that nothing related.

    The third call is here rather than in the harness because the harness does not
    make it: read at the line, it calls `render` three times (the third on
    independently-constructed EQUAL objects, which is what catches a memo keyed on
    `id(value)`) but `presentation_meta` only twice, both on the same objects. So
    the equal-but-distinct property is asserted here, on deep copies, and the three
    results are compared with each other rather than against a literal.
    """
    args = {"locator": LOCATOR, "offset": 5}
    value = _payload(FRAMED, 5, 20)

    assert_pure_render(spec, args, value)  # calls 1 and 2, plus the mutation check

    first = spec.presentation_meta(args, value)
    third = spec.presentation_meta(copy.deepcopy(args), copy.deepcopy(value))
    assert first == third == {"card": CARD}


def test_the_card_does_not_read_the_payload_it_labels(spec):
    """A card names the view a tool's output SHAPE belongs in, not a summary of one
    call — so `read_result` must not land in a structured panel on one turn and a
    raw-JSON `<pre>` on the next for a reason the user cannot see.

    The empty page is the case that could have argued otherwise, and it does not:
    `ReadResultView` has a branch for it (`tool.readResult.emptyPage`), and the
    locator, range and counts it still renders ARE what an empty page consists of.
    `assert_pure_render` cannot reach this — it proves the function is constant
    across EQUAL inputs; this proves it is constant across different ones,
    including inputs no executor produces.
    """
    expected = {"card": CARD}
    assert spec.presentation_meta({"locator": LOCATOR, "offset": 7},
                                  _payload("one\ntwo", 7, 4000)) == expected
    assert spec.presentation_meta({}, {}) == expected
    assert spec.presentation_meta({}, {"text": "", "shown_chars": 0}) == expected
    assert spec.presentation_meta({}, "not a dict at all") == expected
    assert spec.presentation_meta({}, None) == expected


def test_the_card_is_a_fresh_dict_so_one_caller_cannot_relabel_the_next(spec):
    """The returned dict is handed to code this module does not own and ends up on
    the wire. A module-level constant returned by reference would be one
    `meta["card"] = ...` away from re-labelling every later call in the process —
    and `assert_pure_render` compares two calls by CONTENT, so it would report the
    poisoned function as perfectly deterministic. This is the assertion that does
    not.
    """
    args = {"locator": LOCATOR, "offset": 0}
    value = _payload(ROWS, 0, 60)

    first = spec.presentation_meta(args, value)
    first["card"] = "generic"
    first["injected"] = True

    assert spec.presentation_meta(args, value) == {"card": CARD}


def test_a_raising_presentation_meta_costs_the_card_and_never_the_call():
    """The rule, proved on a spec built to break rather than on the real one.

    `presentation_meta_for` is the production path and returns `{}` on a raise or a
    non-dict. `_card_read_result` cannot raise — it reads neither argument and
    returns a literal — so the discipline is demonstrated with a spec carrying this
    group's real schema and real render and a deliberately hostile meta. A page
    recovered from a 38,356-character spill must never be lost to a garnish.

    Neither spec is registered: `register()` refuses two specs for one name, and
    these two are contracts for a tool that does not exist.
    """
    hostile = ToolSpec(name="read_result_raising_meta",
                       parameters=spill._parameters("read_result"),
                       output_schema=spill.READ_RESULT_SCHEMA,
                       render=spill._render_read_result,
                       presentation_meta=lambda a, v: (_ for _ in ()).throw(
                           RuntimeError("boom")))
    args = {"locator": LOCATOR, "offset": 0}
    value = _payload("one\ntwo", 0, 4000)

    assert presentation_meta_for(hostile, args, value) == {}
    # The render beside it is untouched: the call still delivers every byte it
    # would have delivered with no meta declared at all.
    assert hostile.render(args, value) == spill._render_read_result(args, value)

    not_a_dict = ToolSpec(name="read_result_listy_meta",
                          parameters=spill._parameters("read_result"),
                          output_schema=spill.READ_RESULT_SCHEMA,
                          render=spill._render_read_result,
                          presentation_meta=lambda a, v: [CARD])
    assert presentation_meta_for(not_a_dict, args, value) == {}


# ── the card reaches a view, or it reaches nobody ────────────────────────────

#: The client file that decides which component a tool result is rendered with.
CLIENT_VIEWS = (pathlib.Path(__file__).resolve().parents[2]
                / "web" / "src" / "components" / "ToolResultView.tsx")

#: `key: SomethingView,` inside the `TOOL_VIEWS` object literal.
_TOOL_VIEW_ENTRY = re.compile(
    r"^\s*([A-Za-z_]\w*)\s*:\s*([A-Za-z]\w*View)\s*,\s*$", re.MULTILINE)


def _client_tool_views() -> dict[str, str]:
    """`TOOL_VIEWS` from the client, as ``{tool name: component name}``.

    A regex over the source rather than a parser, because the alternative is a node
    toolchain inside a pytest run and the shape being read is a five-line object
    literal with one entry per line. The read is made honest by the callers below
    asserting the block was FOUND and non-empty: without that, renaming the
    constant would empty this map and every assertion over it would pass by having
    nothing left to check.

    A second reader of this file exists in `tests/test_tool_specs_compliance.py`
    and a third in `tests/test_tool_specs_graph_and_compare.py`, which is
    duplication and is worth naming rather than hiding. It is tolerated here rather
    than centralised into a module no unit of this wave owns, because it cannot
    produce a false PASS: the only ways this reader can be wrong about
    `read_result` are failing to find an entry that is there, which is red, and
    finding one that is not, which requires the literal text to be in the file.
    """
    source = CLIENT_VIEWS.read_text(encoding="utf-8")
    block = re.search(r"const TOOL_VIEWS[^=]*=\s*\{(.*?)\n\}", source, re.DOTALL)
    return dict(_TOOL_VIEW_ENTRY.findall(block.group(1))) if block else {}


def test_the_declared_card_has_a_view_in_the_client():
    """**The one that matters.** A card with no view is a key with no destination.

    The client's registry is keyed by TOOL NAME today — `TOOL_VIEWS`, five entries
    against 27 registered tools, measured 2026-08-30 — and re-keying it on `card`
    belongs to a frontend unit, not this one. So the checkable form of "the card
    has a view" is: the tool declaring it is one the client can already render
    structurally. That is the same fact under the key that exists, and `text` was
    minted into `events.CARD_KINDS` for precisely this entry — `app/events.py` says
    so, naming `read_result` as one of the two the plan's six had no key for.

    CORRECT this to a `card`-keyed lookup when the client grows one. Do not delete
    it: the invariant is unchanged, only the key it is expressed in.

    A missing file FAILS rather than skips. This relates two layers, and a
    cross-layer gate that stops checking when it cannot find one of them is exactly
    the failure mode it exists to prevent.
    """
    assert CLIENT_VIEWS.is_file(), (
        f"{CLIENT_VIEWS} is gone or moved — this gate relates two layers and "
        "cannot report on one of them")
    views = _client_tool_views()
    assert views, (
        "parsed no entries out of TOOL_VIEWS — the constant was renamed or "
        "reshaped, and an empty map makes every assertion here vacuous")
    # RE-POINTED: the wave re-keyed TOOL_VIEWS from tool name to CARD KIND -- that re-key IS the wave's deliverable -- and these gates kept looking up a name.
    # The docstring of this test told its successor to do exactly this: "CORRECT
    # this to a `card`-keyed lookup when the client grows one. Do not delete it."
    # The client grew one in the same wave; nobody re-pointed it, and it went red
    # on a correctly-wired tool.
    assert CARD in views, (
        f"read_result declares the {CARD!r} card but {CLIENT_VIEWS.name} registers "
        f"no view for it (it has {sorted(views)}). A declared card with nothing to "
        "render is the 'in the Set, missing from the switch' defect that put an "
        "empty expanded box in front of a user.")


def test_the_component_the_client_registers_is_one_it_actually_defines():
    """The other half of that defect, and the half a key-presence check misses.

    `TOOL_VIEWS` is a map, so `read_result` can be present and point at a name no
    `function` declares — which is `undefined` at the lookup, `hasStructuredView`
    still `true` in `Conversation.tsx`, and an already-committed bordered panel
    with nothing inside it. The client's own header says that is the defect the
    single registry was built to make inexpressible; this asserts it stayed so for
    the entry this module's card depends on.
    """
    # RE-POINTED with its sibling above: the registry is keyed by card now.
    component = _client_tool_views().get(CARD)
    assert component, f"TOOL_VIEWS has no {CARD!r} entry"
    source = CLIENT_VIEWS.read_text(encoding="utf-8")
    assert re.search(rf"^function {re.escape(component)}\b", source, re.MULTILINE), (
        f"TOOL_VIEWS maps read_result to {component}, which {CLIENT_VIEWS.name} "
        "does not define — the lookup would be `undefined` and the user would get "
        "an empty expanded box")
