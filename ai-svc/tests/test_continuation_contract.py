"""The continuation contract, and the gate that holds every spec to it.

**What a continuation is for.** ``brain._fit_text`` cuts a render that overruns its
cap. The pre-build survey measured both ways of footnoting that from inside the
render, and both fail: a tail footer is cut away (lost in 20 of 20 truncating
cases) and a head footer survives and then LIES — on ``sweep_changes`` the render
is 81 lines and 30 are delivered, so a surviving "Showing 81" is wrong by 51. The
producer knows the total; only the cutter knows the delivery; and no static string
authored before the cutter runs can state both. So the fact travels as a
descriptor beside the render — ``ToolSpec.continuation``, validated by
:data:`~app.tool_spec.CONTINUATION_SCHEMA`.

**What this module is.** Two halves.

The first is ordinary unit coverage of the contract itself: the dataclass field,
the descriptor schema, :func:`~app.tool_spec.check_continuation`'s cross-field
rules, :func:`~app.tool_spec.continuation_for`'s log-and-drop policy, and the
purity harness.

The second is **the gate**, and it is a loop over the whole registry rather than a
per-module test. It harvests every golden ``(args, value)`` pair the five
``tests/test_tool_specs_*.py`` modules exercise — by recording the calls those
modules make into the golden harness, so a new golden anywhere is picked up with no
list to maintain — and runs every registered continuation against every one of
them. Six properties, in descending order of how much they have already cost:

1. **A descriptor claiming ``complete`` describes a page that is missing rows.**
   The gate's first version did not check this, and the defect it missed is the
   one that failed the wave's review. ``trace_cell`` at its advertised default
   ``max_nodes=60``, 60 production-shaped rows: the descriptor read
   ``{"shown": 61, "total": 61, "basis": "complete", "next_arg": null}`` while the
   page carried 27 node rows and its own "… 33 more node rows not shown" trailer.
   The cause was two definitions of ``shown`` in one contract — the graph tools
   counted what the producer handed the render, ``tool_specs/file_reading``
   counted what the render emitted — and ``complete`` is the one word that cannot
   be walked back. Checked two independent ways below, one reading the page's own
   admission and one reading the payload and needing no prose at all.
2. ``next_arg.name`` is a key of that tool's ADVERTISED
   ``parameters.properties``. This one assertion is why the gate is a loop over
   the registry and not a per-tool test somebody could forget to write.
3. ``basis == "early_stopped"`` implies ``total is None`` and a ``scanned`` count.
   A producer that stopped walking at 20,000 of 592,804 nodes did not count the
   rest; ``harness/graph_tools.py:323`` already ships the other version of this,
   emitting ``"total": len(hits)`` for a ``hits`` the loop caps.
4. The descriptor validates against its own schema.
5. The continuation is PURE — three calls byte-identical in-process, and identical
   again under three different ``PYTHONHASHSEED`` values, which is the only way to
   catch a descriptor built by iterating a ``set``.
6. Every registered spec is actually covered by a harvested payload.

**It no longer passes vacuously.** Measured on this worktree: 27 registered specs,
23 declaring a continuation, 97 distinct golden triples, and the ``complete``
assertions run over 39 top-level payload lists. What must never happen is for it
to become vacuous again, so the harvest is guarded on both sides — the payload set
must be non-empty, and every registered spec must appear in it — and each new
assertion carries its own floor, asserting that it examined something.
"""
from __future__ import annotations

import copy
import dataclasses
import json
import logging
import os
import pickle
import subprocess
import sys
from pathlib import Path

import pytest

from app import tool_spec
from app.tool_spec import (CONTINUATION_BASES, CONTINUATION_MAX_VALUE_DEPTH,
                           CONTINUATION_SCHEMA, ToolSpec, ToolSpecError,
                           assert_pure_continuation, check_continuation,
                           check_schema, continuation_for, validate_against)

#: ``ai-svc/`` — the pytest rootdir, and the cwd the harvest child needs.
ROOT = Path(__file__).resolve().parents[1]

#: The modules that own the golden payloads. A glob, not a list: a sixth group
#: module joins the gate by existing.
GOLDEN_MODULE_GLOB = "test_tool_specs_*.py"


def _spec(name: str) -> ToolSpec:
    tool_spec.load_specs()
    spec = tool_spec.get(name)
    assert spec is not None, f"{name} has no registered spec"
    return spec


def _tiny_spec(**kw) -> ToolSpec:
    """A throwaway spec — never registered, so the live registry is untouched."""
    base = dict(
        name="tiny",
        parameters={"type": "object",
                    "properties": {"limit": {"type": "integer"},
                                   "sheet": {"type": "string"}}},
        output_schema={"type": "object", "additionalProperties": True},
        render=lambda args, value: "tiny",
    )
    base.update(kw)
    return ToolSpec(**base)


# ══════════════════════════════════════════════════════════════════════════════
# 1. the dataclass field
# ══════════════════════════════════════════════════════════════════════════════

def test_the_26_existing_specs_construct_without_a_continuation():
    """The field is optional and defaults to ``None``, so T1's specs are untouched.

    Not "all 26 are None" — that assertion would go red the day the first tool
    declares one, which is the day this contract starts working. And not "there are
    exactly 26" either: a 27th tool arriving WITH a golden payload is ordinary
    growth, and the thing that must stay true of it is checked by
    :func:`test_every_registered_spec_has_at_least_one_golden_payload`, derived from
    the registry rather than typed. (26 is what the registry holds today, measured
    by ``len(tool_spec.specs())``.)

    What has to hold forever is that omitting the argument is legal and means "no
    continuation".
    """
    tool_spec.load_specs()
    registered = tool_spec.specs()
    assert registered, "the registry is empty; nothing was imported"
    for name, spec in sorted(registered.items()):
        assert hasattr(spec, "continuation"), f"{name}: no continuation attribute"
    assert _tiny_spec().continuation is None


def test_the_spec_is_still_frozen_with_the_new_field():
    spec = _tiny_spec(continuation=lambda args, value: None)
    with pytest.raises(dataclasses.FrozenInstanceError):
        spec.continuation = None                      # type: ignore[misc]


def test_a_non_callable_continuation_is_refused_at_construction():
    """Import time, not payload time — red in the fast suite, never silent live."""
    with pytest.raises(ToolSpecError) as excinfo:
        _tiny_spec(continuation={"shown": 1})
    assert "continuation must be callable or None" in str(excinfo.value)


def test_the_continuation_is_the_last_field_so_positional_construction_survives():
    """A spec built positionally before this field existed still builds the same.

    The field was appended rather than inserted; this is the assertion that says
    so, because "appended" is a property of the source that a reader cannot check
    by looking at the class body alone.
    """
    positional = ToolSpec("tiny", {"type": "object", "properties": {}},
                          {"type": "object", "additionalProperties": True},
                          lambda args, value: "x")
    assert positional.presentation_meta is None
    assert positional.timeout_s is None
    assert positional.continuation is None


# ══════════════════════════════════════════════════════════════════════════════
# 2. the descriptor schema
# ══════════════════════════════════════════════════════════════════════════════

def test_the_descriptor_schema_is_inside_the_validators_own_subset():
    """The load-bearing one for this whole section.

    ``check_schema`` non-empty would mean the validator cannot read the schema it
    is checking descriptors against — so every descriptor would be reported clean
    while being unchecked. That is the exact failure mode T1's validator was
    written to make impossible, and it applies to this schema like any other.
    """
    assert check_schema(CONTINUATION_SCHEMA) == []


def test_the_schema_names_the_four_bases_and_nothing_else():
    """``render_capped`` is the fourth, and it is not a shade of ``capped_by_limit``.

    The distinction is the remedy. ``capped_by_limit`` is answered by raising the
    tool's ``limit``; a render already shedding rows answers a raised ``limit``
    with more rows to shed and the same page. Collapsing them would also mean the
    honest label for a page whose RENDER cut it is a claim that its PRODUCER cut
    it — a second false statement replacing the first.
    """
    assert CONTINUATION_BASES == ("complete", "capped_by_limit", "early_stopped",
                                  "render_capped")
    assert (CONTINUATION_SCHEMA["properties"]["basis"]["enum"]
            == list(CONTINUATION_BASES))


def test_shown_is_defined_as_what_the_render_emitted():
    """The wording that was wrong, corrected where a spec author will read it.

    The frozen contract said ``shown`` was "how many items the producer put into
    the render", which made a descriptor counting the payload literally compliant
    while the page it described was missing rows. Reproduced on ``trace_cell`` at
    its advertised default ``max_nodes=60`` over 60 production-shaped rows:
    ``{"shown": 61, "total": 61, "basis": "complete"}`` beside a page carrying 27
    node rows and its own "… 33 more node rows not shown" trailer. The schema
    description is the one place every future spec author looks, so the correction
    has to be there and not only in a docstring.
    """
    described = CONTINUATION_SCHEMA["properties"]["shown"]["description"]
    assert "RENDER EMITTED" in described, described
    assert "never how many the producer handed it" in described, described


def test_total_is_required_and_nullable_because_none_is_not_zero_and_not_absent():
    """``total: None`` is the explicit "nobody measured this".

    Omitting the key and writing ``0`` both read as "there are none", and one of
    those is a lie about a number this platform exists to be trusted on.
    """
    assert "total" in CONTINUATION_SCHEMA["required"]
    assert CONTINUATION_SCHEMA["properties"]["total"]["type"] == ["integer", "null"]
    missing = {"shown": 3, "basis": "capped_by_limit"}
    assert any("total" in v and "missing" in v
               for v in validate_against(CONTINUATION_SCHEMA, missing))


def test_a_well_formed_descriptor_has_no_violations():
    spec = _spec("search_nodes")
    good = {"shown": 20, "total": None, "basis": "early_stopped", "scanned": 20000,
            "next_arg": {"name": "limit", "value": 200}}
    assert check_continuation(spec, good) == []


@pytest.mark.parametrize("descriptor,fragment", [
    ({"shown": 12, "total": 47, "basis": "early_stopped", "scanned": 900},
     "must write null"),
    ({"shown": 12, "total": None, "basis": "early_stopped"},
     "without 'after how much'"),
    ({"shown": 12, "total": 47, "basis": "capped_by_limit", "scanned": 99},
     "belongs to 'early_stopped' only"),
    ({"shown": 12, "total": 5, "basis": "capped_by_limit"},
     "cannot be smaller than what is already on the page"),
    ({"shown": 12, "total": 47, "basis": "complete"},
     "total must equal shown"),
    ({"shown": -1, "total": None, "basis": "capped_by_limit"},
     "is negative"),
    ({"shown": 12, "total": 12, "basis": "complete",
      "next_arg": {"name": "limit", "value": 20}},
     "nothing to continue to"),
    ({"shown": 12, "total": 47, "basis": "paged"},
     "not one of the 4 permitted values"),
    ({"shown": 12, "total": 12, "basis": "render_capped"},
     "that is 'complete' with the wrong label"),
    ({"shown": 12, "total": 47, "basis": "render_capped", "scanned": 99},
     "belongs to 'early_stopped' only"),
    ({"shown": True, "total": 47, "basis": "capped_by_limit"},
     "expected integer, got boolean"),
    ({"shown": 12, "total": 47, "basis": "capped_by_limit", "page": 2},
     "additionalProperties is false"),
    ({"shown": 12, "total": 47, "basis": "capped_by_limit",
      "next_arg": {"name": "limit"}},
     "required property is missing"),
    ("not a descriptor at all", "expected object, got string"),
    (12, "expected object, got integer"),
])
def test_each_malformed_descriptor_is_refused_with_a_reason(descriptor, fragment):
    problems = check_continuation(_spec("search_nodes"), descriptor)
    assert problems, f"{descriptor!r} was accepted"
    assert any(fragment in p for p in problems), problems


def test_capped_by_limit_may_leave_the_total_unknown_on_purpose():
    """Stated as a test so nobody "fixes" it into a required number.

    A producer can know it cut without having counted the remainder. Forcing a
    figure into ``total`` there is precisely how a guess gets written down as a
    measurement.
    """
    assert check_continuation(
        _spec("search_nodes"),
        {"shown": 12, "total": None, "basis": "capped_by_limit"}) == []


def test_render_capped_may_leave_the_total_unknown_too():
    """The render can know it cut without the producer having counted what it cut.

    ``total: None`` stays legal on ``render_capped`` for the same reason it is
    legal on ``capped_by_limit``: the alternative is a number nobody measured.
    What is refused is ``total == shown``, which says the render dropped rows and
    that none were dropped in the same breath.
    """
    spec = _spec("search_nodes")
    assert check_continuation(
        spec, {"shown": 12, "total": None, "basis": "render_capped"}) == []
    assert check_continuation(
        spec, {"shown": 12, "total": 47, "basis": "render_capped"}) == []


def test_render_capped_may_still_name_a_next_arg():
    """Not every continuation of a shed page is "ask for more".

    An argument that NARROWS — ``depth=1``, a sheet filter — shows more of the
    remaining rows on a page whose budget is the binding constraint, which is
    exactly what the graph tools' own trailers advise in prose. Forbidding
    ``next_arg`` here would delete the useful half of that advice, so it is
    permitted and only the ADVERTISED-name rule applies.
    """
    assert check_continuation(
        _spec("search_nodes"),
        {"shown": 12, "total": 47, "basis": "render_capped",
         "next_arg": {"name": "limit", "value": 20}}) == []


def test_next_arg_value_may_nest_as_deep_as_the_deepest_advertised_argument():
    """``sweep_changes.variants`` is an array of ``{lever: value}`` objects.

    Three levels is what that shape needs, and it is where the schema stops: the
    subset has no ``$ref``, so an unbounded "any JSON value" cannot be written in
    it, and a node that constrains nothing reports every payload clean.
    """
    assert CONTINUATION_MAX_VALUE_DEPTH == 3
    spec = _spec("sweep_changes")
    ok = {"shown": 1, "total": 3, "basis": "capped_by_limit",
          "next_arg": {"name": "variants", "value": [{"n50": 0.4}, {"wall_u": 0.15}]}}
    assert check_continuation(spec, ok) == []
    too_deep = copy.deepcopy(ok)
    too_deep["next_arg"]["value"] = [{"a": {"b": 1}}]
    assert any("next_arg.value" in p for p in check_continuation(spec, too_deep))


# ══════════════════════════════════════════════════════════════════════════════
# 3. next_arg may only name an advertised argument
# ══════════════════════════════════════════════════════════════════════════════

def test_a_next_arg_is_accepted_exactly_when_its_tool_advertises_that_argument():
    """The RULE, per tool, derived from each tool's own advertised properties.

    **This test used to assert a census and the census expired.** It read "no
    advertised input schema in the registry has an ``offset``", which was true of
    the 26 tools that existed when it was written and false the moment a 27th
    arrived: ``read_result`` pages by offset and genuinely advertises one, so the
    test went red for a premise change rather than for a defect. Measured now with
    ``len(tool_spec.specs())`` and a scan of ``parameters.properties``: **27
    registered specs, 1 of which advertises ``offset``**.

    The rule the contract actually holds is not "nobody takes an offset" — it is
    "a ``next_arg`` may only name an argument its own tool takes". That rule was
    true at 26 tools, is true at 27, and stays true however the fleet grows. So it
    is tested here in both directions against every registered spec, and the
    ``offset`` case falls out of it: refused on the 26 that do not advertise one,
    accepted on the one that does.

    Both directions matter. Refusal alone would pass for a checker that refuses
    everything; acceptance alone would pass for one that refuses nothing.

    ``read_result`` is deliberately NOT written down as an exception. An exclusion
    list converts a rule into an enumeration, and a rule that is enumerated stops
    covering whatever is added next — the deny-by-enumeration failure that left 19
    routes unguarded in ``main.py`` and is recorded in CLAUDE.md.
    """
    tool_spec.load_specs()
    registered = tool_spec.specs()
    assert registered, "the registry is empty; nothing was imported"

    refused_where_unadvertised = accepted_where_advertised = 0
    failures = []
    for name, spec in sorted(registered.items()):
        advertised = (spec.parameters or {}).get("properties") or {}

        # A name no tool can be advertising, derived rather than assumed: extend
        # it until it collides with nothing this spec takes.
        absent = "offset"
        while absent in advertised:
            absent += "_"
        problems = check_continuation(
            spec, {"shown": 12, "total": 47, "basis": "capped_by_limit",
                   "next_arg": {"name": absent, "value": 13}})
        if any(f"does not advertise an argument named {absent!r}" in p
               for p in problems):
            refused_where_unadvertised += 1
        else:
            failures.append(f"{name}: accepted a next_arg naming {absent!r}, which "
                            f"is not among its advertised {sorted(advertised)}")

        # …and the converse, on an argument the tool really does take. Without
        # this half, a checker that refused every next_arg would pass above.
        for arg_name in sorted(advertised):
            problems = check_continuation(
                spec, {"shown": 12, "total": 47, "basis": "capped_by_limit",
                       "next_arg": {"name": arg_name, "value": 13}})
            if any("does not advertise" in p for p in problems):
                failures.append(f"{name}: refused a next_arg naming {arg_name!r}, "
                                "which it does advertise")
            else:
                accepted_where_advertised += 1

    assert not failures, "\n".join(failures)
    assert refused_where_unadvertised == len(registered), (
        f"only {refused_where_unadvertised} of {len(registered)} specs refused an "
        "unadvertised next_arg")
    assert accepted_where_advertised > 0, (
        "no spec advertises any argument, so the acceptance half of this rule "
        "checked nothing")


def test_offset_specifically_follows_that_rule_and_the_fleet_may_change():
    """``offset`` is the concrete case, kept because it is the one that shipped.

    Its docstring used to carry a fleet-wide census; this asserts the rule against
    whatever the fleet is today, and REPORTS the census in the failure message
    rather than asserting it. A tool gaining or losing an ``offset`` is ordinary
    growth and must not turn this red.
    """
    tool_spec.load_specs()
    registry = tool_spec.specs()
    advertises = {name for name, spec in registry.items()
                  if "offset" in ((spec.parameters or {}).get("properties") or {})}
    descriptor = {"shown": 12, "total": 47, "basis": "capped_by_limit",
                  "next_arg": {"name": "offset", "value": 13}}
    for name, spec in sorted(registry.items()):
        problems = check_continuation(spec, descriptor)
        refused = any("does not advertise an argument named 'offset'" in p
                      for p in problems)
        assert refused is (name not in advertises), (
            f"{name}: offset continuation refused={refused} while the tool "
            f"advertises offset={name in advertises}. Of {len(registry)} registered "
            f"specs, {len(advertises)} advertise one: {sorted(advertises)}")


def test_an_advertised_argument_is_accepted_by_name():
    spec = _spec("search_nodes")
    advertised = sorted((spec.parameters or {}).get("properties") or {})
    assert "limit" in advertised, advertised
    assert check_continuation(
        spec, {"shown": 12, "total": 47, "basis": "capped_by_limit",
               "next_arg": {"name": "limit", "value": 60}}) == []


def test_a_tool_that_advertises_no_properties_can_advertise_no_next_arg():
    spec = _tiny_spec(parameters={"type": "object", "properties": {}})
    problems = check_continuation(
        spec, {"shown": 1, "total": 2, "basis": "capped_by_limit",
               "next_arg": {"name": "limit", "value": 2}})
    assert any("advertised: none" in p for p in problems), problems


# ══════════════════════════════════════════════════════════════════════════════
# 3b. reading the page's own admission that it withheld rows
# ══════════════════════════════════════════════════════════════════════════════
#
# Every literal below was produced by rendering a harvested golden payload and
# reading the line the detector matched — not composed here. The command was
# `spec.render(args, value)` over the 97 distinct triples the gate harvests, with
# every matched line printed for inspection.

#: The five shed dialects that exist in this tree, one real line each, with the
#: count each states. Sourced by rendering all 97 golden payloads and reading the
#: matched lines; the module each comes from is named so a change to that module's
#: wording can be traced back here.
_REAL_SHED_LINES = [
    # tool_specs/graph_and_compare — _Lines.rows
    ("  … 44 more names not shown — raise `limit` rather than guessing one", 44),
    # tool_specs/file_reading — _values_line
    ("cells (10): Ventilation!D8, Ventilation!D9, Ventilation!D15 (+2 more)", 2),
    # tool_specs/change_eval
    ("  passive_house: a 1.0 vs 2.0 -> pass (+17 row(s) not shown — call "
     "check_compliance for this standard's full table)", 17),
    # tool_specs/compliance — _omitted_line
    ("(9 of 18 component rows shown; 9 omitted to keep the figures above whole "
     "— failing and unjudged rows go first)", 9),
    # tool_specs/file_reading — the cone walk
    ("walk truncated: depth 2  showed 24 of 61  (37 omitted)", 37),
]

#: Lines the detector must NOT read as a withheld ROW, and every one of them is a
#: measured false positive of a looser detector that was tried first. The first
#: sheds a FIELD of a row that is on the page; matching a bare "omitted" refused
#: ``complete`` on three otherwise honest goldens because of it. The last is
#: ordinary prose of the kind a workbook label can contain, and this platform does
#: not control workbook labels.
_NOT_A_ROW_SHED = [
    "Verification!I37 = 31.491265162 (TARGET_KPI) (formula omitted, 328 chars)",
    "(centre row omitted)",
    "(note omitted)",
    "[omitted: 4210 chars — request this field specifically]",
    "the wall has 3 more layers than the roof",
    "criterion_11 12.0 vs 2.0 -> pass; criterion_12 13.0 vs 2.0 -> pass",
]


@pytest.mark.parametrize("line,count", _REAL_SHED_LINES)
def test_the_detector_reads_every_shed_dialect_that_exists_in_this_tree(line, count):
    assert tool_spec.page_shed_count(line) == count


@pytest.mark.parametrize("line", _NOT_A_ROW_SHED)
def test_the_detector_does_not_call_a_field_omission_a_withheld_row(line):
    """Each of these is a measured false positive of a looser detector.

    Reported as a count, a withheld field would refuse ``complete`` on a page that
    shows every row — which costs the model a true descriptor to protect it from
    nothing.
    """
    assert tool_spec.page_shed_count(line) == 0


def test_two_notes_on_two_lines_are_two_lists_and_are_summed():
    """``list_component_options`` sheds names on one line and attribute rows on the
    next; those are different lists and both are withheld."""
    page = ("  … 44 more names not shown — raise `limit` rather than guessing one\n"
            "  … 84 more attribute rows not shown")
    assert tool_spec.page_shed_count(page) == 128


def test_two_patterns_matching_one_note_do_not_double_count_it():
    """Measured: ``"(+22 more cone row(s) not shown; …)"`` matches two of the four
    patterns, and one note states one count."""
    line = ("  (+22 more cone row(s) not shown; none of them is writable by this "
            "platform)")
    assert tool_spec.page_shed_count(line) == 22


def test_a_page_that_is_not_a_string_admits_to_nothing():
    """0, never ``None``: the detector is only ever read as a lower bound, and 0 is
    the reading that grants nothing."""
    for page in (None, "", 12, [], {}):
        assert tool_spec.page_shed_count(page) == 0


def test_complete_is_refused_over_a_page_that_states_it_withheld_rows():
    """**The B1 rule.** Reproduced with the real ``trace_cell`` trailer.

    The descriptor is exactly the one the tool produced for 60 production-shaped
    rows; the page line is exactly the one its render emitted underneath it.
    """
    spec = _spec("trace_cell")
    descriptor = {"shown": 61, "total": 61, "basis": "complete", "next_arg": None}
    assert check_continuation(spec, descriptor) == [], (
        "without the page there is nothing to contradict — which is why a caller "
        "holding the page must pass it")
    problems = check_continuation(
        spec, descriptor,
        page="trace_cell Verification!D100\n… 33 more node rows not shown — use "
             "depth=1 and one direction to continue")
    assert any("withheld 33 item(s)" in p for p in problems), problems
    assert any("render_capped" in p for p in problems), problems


def test_the_page_rule_never_quotes_the_page_because_a_page_quotes_the_workbook():
    """A render carries workbook cells, and this repository's own worked example of
    a leak is ``"CLIENT NAME: Jane Doe, 12 Privet Drive"`` read out of one. The
    violation message states its count and nothing else."""
    spec = _spec("trace_cell")
    page = ("CLIENT NAME: Jane Doe, 12 Privet Drive\n"
            "… 33 more node rows not shown — use depth=1")
    problems = check_continuation(
        spec, {"shown": 61, "total": 61, "basis": "complete", "next_arg": None},
        page=page)
    assert problems
    joined = " ".join(problems)
    for fragment in ("Jane Doe", "Privet", "node rows", "depth=1"):
        assert fragment not in joined, f"the violation message quoted {fragment!r}"


def test_the_page_rule_is_one_directional_and_grants_nothing():
    """A silent page is not evidence of a whole one.

    ``render_capped`` over a page whose wording the detector cannot read must NOT
    be refused: measured, ``"(centre row omitted)"`` sheds a row and states no
    count, so refusing on the detector's silence would drop honest descriptors for
    a dialect nobody taught it.
    """
    spec = _spec("trace_cell")
    assert check_continuation(
        spec, {"shown": 1, "total": 60, "basis": "render_capped", "next_arg": None},
        page="trace_cell Verification!D100\n(centre row omitted)") == []


def test_a_complete_descriptor_over_a_shed_page_is_dropped_not_repaired(caplog):
    """Production loses the note rather than publishing a false one, and says so.

    Subtracting the page's shed count from ``shown`` would produce a plausible
    descriptor and hide the defect that produced the wrong one. The page's own
    trailer survives either way and is true, so dropping leaves the model with a
    true claim and no false one.
    """
    spec = _tiny_spec(
        render=lambda args, value: "row A\n… 4 more rows not shown",
        continuation=lambda args, value: {"shown": 5, "total": 5,
                                          "basis": "complete", "next_arg": None})
    page = spec.render({}, {})
    with caplog.at_level(logging.ERROR, logger="arx.tool_spec"):
        assert continuation_for(spec, {}, {}, page=page) is None
    assert "malformed" in caplog.text and "withheld 4" in caplog.text
    # …and WITHOUT the page it is dropped too, because the page is derived here
    # rather than skipped.
    #
    # This assertion is inverted from what it said an hour ago, and the inversion
    # is the fix. It used to read "without the page the same descriptor still goes
    # out, which is exactly why a caller holding the page must pass it" — a hole
    # documented as a discipline. The sole production caller
    # (`brain._continuation_or_none`) did not pass it, so the rule ran in this
    # file and nowhere else, and the model was handed a machine-readable
    # `complete` over a page stating it withheld items. A rule enforced by
    # remembering is the failure mode this repository has paid for four times.
    caplog.clear()
    with caplog.at_level(logging.ERROR, logger="arx.tool_spec"):
        assert continuation_for(spec, {}, {}) is None
    assert "withheld 4" in caplog.text


# ══════════════════════════════════════════════════════════════════════════════
# 4. continuation_for — log and drop, never lose the result
# ══════════════════════════════════════════════════════════════════════════════

def test_no_continuation_declared_is_none_and_not_an_error():
    assert continuation_for(_tiny_spec(), {}, {"rows": []}) is None


def test_a_complete_result_returns_none():
    spec = _tiny_spec(continuation=lambda args, value: None)
    assert continuation_for(spec, {}, {"rows": []}) is None


def test_a_well_formed_descriptor_comes_back():
    spec = _tiny_spec(continuation=lambda args, value: {
        "shown": 2, "total": 9, "basis": "capped_by_limit",
        "next_arg": {"name": "limit", "value": 9}})
    assert continuation_for(spec, {}, {}) == {
        "shown": 2, "total": 9, "basis": "capped_by_limit",
        "next_arg": {"name": "limit", "value": 9}}


def test_a_raising_continuation_costs_the_note_and_never_the_result(caplog):
    """A 55-second recalculation must not be destroyed by a bug in its footnote."""
    def boom(args, value):
        raise RuntimeError("no")

    spec = _tiny_spec(continuation=boom)
    with caplog.at_level(logging.ERROR, logger="arx.tool_spec"):
        assert continuation_for(spec, {}, {"heating": 80.9877408}) is None
    assert "continuation raised" in caplog.text


@pytest.mark.parametrize("returned", [
    "shown 2 of 9",
    ["shown", 2],
    {"shown": 2, "total": 1, "basis": "capped_by_limit"},
    {"shown": 2, "total": 9, "basis": "capped_by_limit",
     "next_arg": {"name": "offset", "value": 3}},
])
def test_a_malformed_descriptor_is_dropped_with_a_log_and_the_result_stands(
        returned, caplog):
    spec = _tiny_spec(continuation=lambda args, value: returned)
    with caplog.at_level(logging.ERROR, logger="arx.tool_spec"):
        assert continuation_for(spec, {}, {}) is None
    assert "continuation is malformed" in caplog.text
    assert "was dropped" in caplog.text


def test_the_descriptor_is_copied_so_a_caller_cannot_poison_the_next_call():
    """A callable returning a module-level constant is a reasonable thing to write."""
    constant = {"shown": 2, "total": 9, "basis": "capped_by_limit", "next_arg": None}
    spec = _tiny_spec(continuation=lambda args, value: constant)
    first = continuation_for(spec, {}, {})
    first["shown"] = 999
    first["next_arg"] = {"name": "limit", "value": 1}
    assert continuation_for(spec, {}, {}) == {
        "shown": 2, "total": 9, "basis": "capped_by_limit", "next_arg": None}
    assert constant["shown"] == 2


def test_continuation_for_never_reads_the_payload_into_the_log(caplog):
    """Violations are logged, and a tool payload carries client data.

    The 2026-08-24 cross-tenant read was proven by reading a client's name and
    address out of a workbook. A malformed continuation is a defect in the tool,
    and its log line has to be locatable without echoing what the tool was holding.
    """
    secret = "CLIENT NAME: Jane Doe, 12 Privet Drive"
    spec = _tiny_spec(continuation=lambda args, value: {
        "shown": 1, "total": 2, "basis": "capped_by_limit",
        "next_arg": {"name": "limit", "value": secret}, "note": secret})
    with caplog.at_level(logging.ERROR, logger="arx.tool_spec"):
        assert continuation_for(spec, {"q": secret}, {"rows": [secret]}) is None
    assert secret not in caplog.text
    assert "$.note: property is not permitted" in caplog.text


# ══════════════════════════════════════════════════════════════════════════════
# 5. the purity harness
# ══════════════════════════════════════════════════════════════════════════════

def test_the_harness_passes_a_pure_continuation_and_returns_the_descriptor():
    spec = _tiny_spec(continuation=lambda args, value: {
        "shown": len(value["rows"]), "total": value["found"],
        "basis": "capped_by_limit", "next_arg": {"name": "limit", "value": 40}})
    got = assert_pure_continuation(spec, {}, {"rows": [1, 2], "found": 40})
    assert got == {"shown": 2, "total": 40, "basis": "capped_by_limit",
                   "next_arg": {"name": "limit", "value": 40}}


def test_the_harness_returns_none_when_the_spec_declares_no_continuation():
    assert assert_pure_continuation(_tiny_spec(), {}, {}) is None


def test_the_harness_catches_a_nondeterministic_continuation():
    counter = {"n": 0}

    def counting(args, value):
        counter["n"] += 1
        return {"shown": counter["n"], "total": None, "basis": "capped_by_limit"}

    with pytest.raises(AssertionError) as excinfo:
        assert_pure_continuation(_tiny_spec(continuation=counting), {}, {})
    assert "not deterministic" in str(excinfo.value)


def test_the_harness_catches_a_continuation_keyed_on_object_identity():
    """The check two calls on the same object cannot make.

    The memo is stable per object, so calls one and two agree and only the third —
    on an equal but independently built value — disagrees. A cache keyed on
    ``id(value)`` is the realistic way to write this bug, and it is invisible to
    any harness that only calls twice on the same argument.
    """
    memo: dict[int, int] = {}

    def memoised(args, value):
        memo.setdefault(id(value), len(memo) + 1)
        return {"shown": memo[id(value)], "total": None, "basis": "capped_by_limit"}

    with pytest.raises(AssertionError) as excinfo:
        assert_pure_continuation(_tiny_spec(continuation=memoised), {}, {"a": 1})
    assert "object identity" in str(excinfo.value)


def test_the_harness_catches_a_continuation_that_mutates_the_value():
    def mutating(args, value):
        value["touched"] = True
        return None

    with pytest.raises(AssertionError) as excinfo:
        assert_pure_continuation(_tiny_spec(continuation=mutating), {}, {"a": 1})
    assert "MUTATED its input" in str(excinfo.value)


def test_the_harness_catches_a_continuation_that_returns_the_wrong_type():
    with pytest.raises(AssertionError) as excinfo:
        assert_pure_continuation(_tiny_spec(continuation=lambda a, v: "12 of 47"),
                                 {}, {})
    assert "not a dict or None" in str(excinfo.value)


def test_the_harness_refuses_a_pure_but_invalid_descriptor():
    """Pure and wrong is still wrong — and in a test it raises rather than logs."""
    spec = _tiny_spec(continuation=lambda a, v: {
        "shown": 12, "total": 47, "basis": "early_stopped", "scanned": 99})
    with pytest.raises(AssertionError) as excinfo:
        assert_pure_continuation(spec, {}, {})
    assert "violates its own contract" in str(excinfo.value)
    assert "must write null" in str(excinfo.value)


# ══════════════════════════════════════════════════════════════════════════════
# 5b. the payload-side probe — 'complete' checked without reading any prose
# ══════════════════════════════════════════════════════════════════════════════
#
# `page_shed_count` reads the page's own admission and is a lower bound: it cannot
# see a shed the render did not narrate. This one reads the PAYLOAD, needs no
# narration at all, and is therefore exact in the direction that matters — a
# `complete` page must carry the last element of every list the payload holds.


def _shedding_spec(rows: int, emit: int, **kw) -> ToolSpec:
    """A spec whose render emits ``emit`` of ``rows`` and claims ``complete``.

    The shape of the defect, reduced: a producer with every row, a render with a
    budget, and a continuation that counted the producer.
    """
    base = dict(
        name="shedder",
        parameters={"type": "object", "properties": {"limit": {"type": "integer"}}},
        output_schema={"type": "object", "additionalProperties": True},
        render=lambda args, value: "\n".join(
            r["label"] for r in value["items"][:emit]),
        continuation=lambda args, value: {"shown": len(value["items"]),
                                          "total": len(value["items"]),
                                          "basis": "complete", "next_arg": None},
    )
    base.update(kw)
    return ToolSpec(**base)


def _row_payload(rows: int) -> dict:
    return {"items": [{"label": f"row number {i}"} for i in range(rows)]}


def test_the_probe_catches_a_complete_claim_over_a_render_that_shed_rows():
    """The B1 shape, with no prose anywhere: the render narrates nothing at all.

    This is what ``page_shed_count`` structurally cannot catch, and it is the
    reason the gate carries two independent checks rather than one.
    """
    spec = _shedding_spec(rows=60, emit=27)
    value = _row_payload(60)
    assert tool_spec.page_shed_count(spec.render({}, value)) == 0, (
        "this render narrates no shed, which is the point of this test")
    with pytest.raises(AssertionError) as excinfo:
        tool_spec.assert_complete_page_shows_every_row(
            spec, {}, value, spec.continuation({}, value))
    assert "LAST element of $.items" in str(excinfo.value)
    assert "render_capped" in str(excinfo.value)


def test_the_probe_passes_a_render_that_emitted_every_row():
    spec = _shedding_spec(rows=12, emit=12)
    value = _row_payload(12)
    assert tool_spec.assert_complete_page_shows_every_row(
        spec, {}, value, spec.continuation({}, value)) == 1


def test_the_probe_says_nothing_about_a_descriptor_that_never_claimed_complete():
    """``capped_by_limit`` already tells the model rows are missing; the probe is
    only ever an audit of the word that says none are."""
    spec = _shedding_spec(
        rows=60, emit=27,
        continuation=lambda args, value: {"shown": 27, "total": 60,
                                          "basis": "render_capped",
                                          "next_arg": None})
    value = _row_payload(60)
    assert tool_spec.assert_complete_page_shows_every_row(
        spec, {}, value, spec.continuation({}, value)) == 0


def test_the_probe_reports_how_many_lists_it_examined():
    """Coverage is returned rather than assumed. A probe that examined nothing and
    a probe that found nothing wrong are the same green, and only one of them is
    a result."""
    spec = _shedding_spec(rows=3, emit=3)
    assert tool_spec.assert_complete_page_shows_every_row(
        spec, {}, {"items": []}, {"shown": 0, "total": 0, "basis": "complete"}) == 0
    assert tool_spec.assert_complete_page_shows_every_row(
        spec, {}, _row_payload(3), {"shown": 3, "total": 3, "basis": "complete"}) == 1


def test_a_value_every_row_shares_is_not_evidence_that_the_last_row_is_shown():
    """Bought with a measurement, and stated so nobody loosens it back.

    The probe's first version accepted ANY string leaf of the last row as evidence
    it was on the page. A mutated ``sweep_changes`` whose render silently dropped
    15 of its 21 lines PASSED that version, because the dropped row's leaves
    included the five-character enum ``"exact"`` that every other row also carries
    — still on the page, and evidence about the list rather than about one member
    of it. Only text the row does NOT share with an earlier sibling counts now.
    """
    spec = _shedding_spec(
        rows=3, emit=1,
        render=lambda args, value: "shared-marker",
        continuation=lambda args, value: {"shown": 3, "total": 3,
                                          "basis": "complete", "next_arg": None})
    every_row_shares_it = {"items": [{"label": "shared-marker", "id": f"row-{i}"}
                                     for i in range(3)]}
    with pytest.raises(AssertionError) as excinfo:
        tool_spec.assert_complete_page_shows_every_row(
            spec, {}, every_row_shares_it,
            {"shown": 3, "total": 3, "basis": "complete"})
    assert "1 distinctive text field(s)" in str(excinfo.value), str(excinfo.value)


def test_a_row_that_shares_all_its_text_is_skipped_rather_than_accused():
    """The other side of the same rule: with no text of its own, the probe has no
    evidence either way and says nothing rather than guessing."""
    spec = _shedding_spec(rows=2, emit=1, render=lambda args, value: "same")
    identical = {"items": [{"label": "same"}, {"label": "same"}]}
    assert tool_spec.assert_complete_page_shows_every_row(
        spec, {}, identical, {"shown": 2, "total": 2, "basis": "complete"}) == 0


def test_the_probe_skips_a_row_with_no_text_and_does_not_count_it():
    """A numeric-only row cannot be looked for literally: ``number_text``
    reformats an engine figure for the page (``1e-05`` renders as ``0.00001``), so
    accusing a row of being absent because its own number was respelled would be a
    false accusation. Skipped, and not counted as covered."""
    spec = _shedding_spec(rows=3, emit=0)
    value = {"items": [{"n": 1}, {"n": 2}, {"n": 3}]}
    assert tool_spec.assert_complete_page_shows_every_row(
        spec, {}, value, {"shown": 3, "total": 3, "basis": "complete"}) == 0


# ══════════════════════════════════════════════════════════════════════════════
# 6. THE GATE — every registered continuation, every golden payload
# ══════════════════════════════════════════════════════════════════════════════
#
# The golden payloads are not re-declared here. They are RECORDED from the five
# group modules as they run, by wrapping the three functions every golden test
# funnels through (`assert_render_matches`, `assert_pure_render`,
# `assert_conforms`). Only the two that carry real `args` are kept: `assert_conforms`
# takes a value alone, and pairing it with an invented `{}` would manufacture a
# call nobody makes and could fail a continuation that reads its arguments.
#
# Recording beats reading the modules' constants, and the difference is measurable:
# `tests/test_tool_specs_graph_and_compare.py` builds six of its seven goldens by
# running the real executors over a fake graph inside test functions, so a harvest
# of module-level names finds 19 of 26 tools and silently misses exactly the group
# holding `search_nodes` — the one tool measured to early-stop.

_HARVEST_DRIVER = '''
"""Runs the golden modules under a recorder and pickles what it saw."""
import copy, os, pickle, sys
import pytest

_OUT = os.environ["PLATFORM_CONTINUATION_HARVEST_OUT"]
_records = []
# `assert_conforms` is deliberately absent: it carries no args. See the note above.
_WITH_ARGS = ("assert_render_matches", "assert_pure_render")


def _wrap(orig):
    def recording(spec, *rest, **kw):
        args = rest[0] if len(rest) > 0 else kw.get("args")
        value = rest[1] if len(rest) > 1 else kw.get("value")
        try:
            _records.append((spec.name, copy.deepcopy(args), copy.deepcopy(value)))
        except Exception as exc:  # a payload nobody can copy is a payload nobody can replay
            _records.append(("!UNCOPYABLE", spec.name, repr(exc)))
        return orig(spec, *rest, **kw)
    return recording


class _Recorder:
    def pytest_configure(self, config):
        # Before collection, so a test module's `from app.tool_spec import ...`
        # binds the wrapper rather than the original.
        from app import tool_spec as ts
        for fname in _WITH_ARGS:
            setattr(ts, fname, _wrap(getattr(ts, fname)))

    def pytest_sessionfinish(self, session, exitstatus):
        with open(_OUT, "wb") as fh:
            pickle.dump({"records": _records, "exitstatus": int(exitstatus)},
                        fh, protocol=4)


sys.exit(pytest.main(sys.argv[1:], plugins=[_Recorder()]))
'''

#: Computes every declared continuation over the harvested payloads and writes the
#: descriptors as JSON. Run once per ``PYTHONHASHSEED``; the seeds must agree.
_SEED_DRIVER = '''
import json, os, pickle, sys
sys.path.insert(0, os.environ["PLATFORM_CONTINUATION_ROOT"])
from app import tool_spec as ts

ts.load_specs()
with open(os.environ["PLATFORM_CONTINUATION_PAYLOADS"], "rb") as fh:
    payloads = pickle.load(fh)

out = []
for index, (name, args, value) in enumerate(payloads):
    spec = ts.get(name)
    if spec is None or spec.continuation is None:
        continue
    try:
        descriptor = spec.continuation(args, value)
    except Exception as exc:
        descriptor = {"!raised": type(exc).__name__}
    # sort_keys stays FALSE: key order is part of the bytes, and a descriptor
    # assembled by iterating a set is exactly what this run is looking for.
    out.append([index, name, json.dumps(descriptor, default=str)])

with open(os.environ["PLATFORM_CONTINUATION_SEED_OUT"], "w", encoding="utf-8") as fh:
    json.dump(out, fh)
print("seed %s produced %d descriptors" % (os.environ.get("PYTHONHASHSEED"), len(out)))
'''


def _run(argv: list[str], env: dict, what: str) -> subprocess.CompletedProcess:
    proc = subprocess.run(argv, cwd=str(ROOT), env=env, capture_output=True,
                          text=True, timeout=900)
    if proc.returncode != 0:
        raise AssertionError(
            f"{what} exited {proc.returncode}\n"
            f"--- stdout ---\n{proc.stdout[-4000:]}\n"
            f"--- stderr ---\n{proc.stderr[-4000:]}")
    return proc


@pytest.fixture(scope="session")
def golden_payloads(tmp_path_factory) -> tuple[tuple[str, dict, object], ...]:
    """Every ``(tool, args, value)`` the golden modules exercise, deduplicated.

    Measured on this worktree by running the driver below exactly as this fixture
    runs it (``python harvest_driver.py -q -p no:cacheprovider -m ""
    tests/test_tool_specs_{change_eval,compliance,file_reading,graph_and_compare,
    knowledge}.py`` from ``ai-svc/``): **117 recorded calls, 63 distinct triples,
    26 of 26 registered tools covered, child exit 0, 3.16 s wall**.

    ``-m ""`` on purpose: the harvest must not depend on whether the parent run was
    the fast loop or the full gate. A golden hidden behind a marker in one mode and
    not the other would make this gate's coverage a function of how it was invoked.

    A child process, because the recorder has to be installed before those modules
    import their harness names, and by then the parent has already imported them.
    """
    workdir = tmp_path_factory.mktemp("continuation-harvest")
    driver = workdir / "harvest_driver.py"
    driver.write_text(_HARVEST_DRIVER, encoding="utf-8")
    out = workdir / "records.pkl"

    modules = sorted(str(p.relative_to(ROOT)).replace("\\", "/")
                     for p in (ROOT / "tests").glob(GOLDEN_MODULE_GLOB))
    assert modules, (
        f"no {GOLDEN_MODULE_GLOB} under {ROOT / 'tests'} — the golden modules are "
        "the only source of payloads this gate has, and without them it checks "
        "nothing while reporting green")

    env = dict(os.environ)
    env["PLATFORM_CONTINUATION_HARVEST_OUT"] = str(out)
    _run([sys.executable, str(driver), "-q", "-p", "no:cacheprovider", "-m", "",
          *modules], env, "the golden-payload harvest")

    assert out.exists(), f"the harvest wrote no records to {out}"
    with out.open("rb") as fh:
        harvested = pickle.load(fh)
    assert harvested["exitstatus"] == 0, (
        f"the golden modules exited {harvested['exitstatus']}; their payloads "
        "cannot be trusted until they are green")

    uncopyable = [r for r in harvested["records"] if r[0] == "!UNCOPYABLE"]
    assert not uncopyable, (
        "a golden payload could not be deep-copied, so it cannot be replayed "
        f"here: {uncopyable}")

    seen: set[tuple] = set()
    unique: list[tuple[str, dict, object]] = []
    for name, args, value in harvested["records"]:
        key = (name, json.dumps(args, sort_keys=True, default=str),
               json.dumps(value, sort_keys=True, default=str))
        if key not in seen:
            seen.add(key)
            unique.append((name, args, value))
    return tuple(unique)


def _specs_with_a_continuation() -> dict[str, ToolSpec]:
    tool_spec.load_specs()
    return {name: spec for name, spec in tool_spec.specs().items()
            if spec.continuation is not None}


# ── the two anti-vacuity guards ───────────────────────────────────────────────

def test_the_gate_found_golden_payloads_to_run_against(golden_payloads):
    """This gate's floor, and the reason it cannot quietly stop checking.

    Every assertion below iterates the harvest. An empty harvest turns all of them
    green while testing nothing, and that state is indistinguishable from success
    unless something says so out loud. This is that something.
    """
    assert golden_payloads, (
        "the harvest returned no golden payloads. Every continuation assertion in "
        "this module iterates them, so an empty harvest is a silent pass. Check "
        f"that tests/{GOLDEN_MODULE_GLOB} still route their goldens through "
        "assert_render_matches / assert_pure_render — the recorder wraps those two "
        "names and nothing else.")


def test_every_registered_spec_has_at_least_one_golden_payload(golden_payloads):
    """Derived from the registry, never typed out.

    A hand-kept list of covered tools is a list that fails to grow — the reason
    ``SpecRegistry.missing`` exists at all. A spec with no golden payload is a
    contract this gate cannot exercise, so it is a gap, and it is reported as one
    rather than skipped.
    """
    tool_spec.load_specs()
    registered = set(tool_spec.specs())
    assert registered, "the registry is empty; nothing was imported"
    covered = {name for name, _args, _value in golden_payloads}
    missing = sorted(registered - covered)
    assert not missing, (
        f"{len(missing)} registered spec(s) have no golden payload, so no "
        f"continuation of theirs can be exercised here: {missing}. Add a golden to "
        f"tests/{GOLDEN_MODULE_GLOB} — do not narrow this assertion.")
    stray = sorted(covered - registered)
    assert not stray, f"a golden payload names a tool with no registered spec: {stray}"


# ── the four properties ───────────────────────────────────────────────────────

def _pairs(golden_payloads):
    """``(name, spec, args, value)`` for every payload whose tool has a continuation.

    A **deep copy per call**, and that is load-bearing rather than tidy. The fixture
    is session-scoped, so every assertion below shares one set of objects; handing
    those objects to a continuation lets an impure one poison the rest of the
    module. Measured while building this gate: a continuation doing
    ``value["_touched"] = True`` and returning ``None`` was caught when it ran
    alone and NOT caught in the module, because an earlier assertion had already
    called it on the shared payload — so by the time the purity check took its
    "before" snapshot, the payload was already touched and setting the key again
    changed nothing. Copying here means no spec callable ever sees the fixture's
    own objects.
    """
    declared = _specs_with_a_continuation()
    return [(name, declared[name], copy.deepcopy(args), copy.deepcopy(value))
            for name, args, value in golden_payloads if name in declared]


def _raw_descriptors(golden_payloads):
    """``(name, spec, descriptor)`` from the RAW callable, complete ones dropped.

    The raw callable, never :func:`continuation_for` — and this is not a detail.
    ``continuation_for`` drops a malformed descriptor and returns ``None``, which
    is right in production and fatal in a gate: every assertion below skips a
    ``None``, so routing through it would make this module blind to precisely the
    descriptors it exists to refuse. A gate must see what the tool produced, not
    what the guard let through.
    """
    out = []
    for name, spec, args, value in _pairs(golden_payloads):
        descriptor = spec.continuation(args, value)
        if descriptor is not None:
            out.append((name, spec, descriptor))
    return out


def test_the_gate_never_hands_a_spec_callable_the_fixtures_own_objects(
        golden_payloads, monkeypatch):
    """The regression for a hole this gate had while it was being built.

    A continuation that mutates its payload was caught in isolation and missed in
    the module, because an earlier assertion had already run it over the shared
    session-scoped payload: the mutation had happened before the purity check took
    its "before" snapshot, and re-applying it changed nothing. The copy in
    :func:`_pairs` closes that. This asserts the property directly, because the
    behaviour it protects is only visible in a run with more than one assertion in
    it.
    """
    assert golden_payloads, "no payloads — see test_the_gate_found_golden_payloads"
    name, args, value = golden_payloads[0]
    spec = _spec(name)
    monkeypatch.setattr(sys.modules[__name__], "_specs_with_a_continuation",
                        lambda: {name: spec})
    handed = _pairs([(name, args, value)])
    assert len(handed) == 1
    _n, _s, got_args, got_value = handed[0]
    assert got_args is not args and got_value is not value, (
        "_pairs handed a spec callable the fixture's own objects; an impure "
        "continuation would then poison every later assertion in this module")
    assert got_args == args and got_value == value


def test_no_descriptor_claims_complete_over_a_page_that_admits_withholding_rows(
        golden_payloads):
    """**The assertion the gate was missing, and the one that failed the review.**

    The gate's first version looped over every spec and every golden payload and
    caught the ``offset`` defect — and missed this class entirely, because nothing
    in it ever looked at the rendered page. ``complete`` asserts that nothing was
    left out; here the page itself states how much it withheld, and the two cannot
    both be true.

    Read through ``page_shed_count`` rather than through
    :func:`~app.tool_spec.check_continuation`, deliberately and for the reason the
    ``next_arg`` assertion below gives: a gate that delegates its central check to
    the thing it guards goes green the moment that thing is loosened.

    This is a LOWER bound — the detector cannot read a dialect nobody taught it —
    so it is paired with
    :func:`test_no_complete_page_is_missing_the_last_row_of_a_payload_list`, which
    reads the payload and needs no prose at all. Two independent checks on one
    claim, because the claim is the one that cannot be walked back.
    """
    failures = []
    examined = 0
    for name, spec, args, value in _pairs(golden_payloads):
        descriptor = spec.continuation(args, value)
        if not isinstance(descriptor, dict) or descriptor.get("basis") != "complete":
            continue
        examined += 1
        withheld = tool_spec.page_shed_count(spec.render(args, value))
        if withheld:
            failures.append(
                f"{name}: descriptor claims basis 'complete' (shown="
                f"{descriptor.get('shown')!r}, total={descriptor.get('total')!r}) "
                f"while its own rendered page states it withheld {withheld} "
                "item(s). 'shown' is counting what the producer handed the render, "
                "not what the render emitted.")
    assert not failures, "\n".join(failures)
    assert examined or not _specs_with_a_continuation(), (
        "no golden payload produced a 'complete' descriptor, so this assertion "
        "examined nothing. The fix is a golden that completes — not a smaller "
        "assertion.")


def test_no_complete_page_is_missing_the_last_row_of_a_payload_list(golden_payloads):
    """The same claim, checked against the PAYLOAD and reading no prose at all.

    ``complete`` says nothing was left out, so the last element of every top-level
    list the payload carries must have put something of itself on the page. This
    catches a render that sheds SILENTLY, which the page-reading check above
    structurally cannot: a render that drops rows without narrating it produces a
    page that admits nothing.

    Measured while this was written, over the 97 harvested triples (33 of which
    produce a ``complete`` descriptor): **39 top-level lists examined, 1 finding** —
    ``list_component_options``, ``$.options[83]``
    (``"7ud-Certified glazing variant 83"``), on a page carrying "… 44 more names
    not shown" against a descriptor reading
    ``{"shown": 84, "total": 84, "basis": "complete"}``. Zero false positives at
    that measurement. That payload's own ``window_warning`` says only names shown
    in THAT list are safe to pass to the workbook, which is what makes a
    machine-readable "complete" over it the most expensive form of this defect.
    """
    failures = []
    examined = 0
    for name, spec, args, value in _pairs(golden_payloads):
        descriptor = spec.continuation(args, value)
        try:
            examined += tool_spec.assert_complete_page_shows_every_row(
                spec, args, value, descriptor)
        except AssertionError as exc:
            failures.append(str(exc))
    assert not failures, "\n".join(failures)
    assert examined, (
        "not one top-level payload list was examined on a 'complete' page, so this "
        "assertion checked nothing. Measured at 39 when it was written; a drop to "
        "0 means the goldens stopped producing 'complete' descriptors or stopped "
        "carrying lists.")


def test_no_continuation_names_an_argument_its_tool_does_not_advertise(
        golden_payloads):
    """**The assertion this whole module exists for.**

    ``next_arg.name`` is read straight out of the tool's advertised
    ``parameters.properties`` here rather than through ``check_continuation`` —
    deliberately. ``check_continuation`` is code under test; a gate that delegates
    its central assertion to the thing it guards goes green the moment that thing
    is loosened.
    """
    failures = []
    for name, spec, descriptor in _raw_descriptors(golden_payloads):
        if not isinstance(descriptor, dict):
            failures.append(f"{name}: continuation returned "
                            f"{type(descriptor).__name__}, not a dict or None")
            continue
        next_arg = descriptor.get("next_arg")
        if next_arg is None:
            continue
        if not isinstance(next_arg, dict):
            failures.append(f"{name}: next_arg is {type(next_arg).__name__}, "
                            "not an object or null")
            continue
        advertised = (spec.parameters or {}).get("properties") or {}
        if next_arg.get("name") not in advertised:
            failures.append(
                f"{name}: next_arg names {next_arg.get('name')!r}, which is not one "
                f"of its advertised arguments {sorted(advertised)}")
    assert not failures, "\n".join(failures)


def test_a_continuation_that_early_stopped_never_states_a_total(golden_payloads):
    """``early_stopped`` means nobody counted the rest, so nobody may print it.

    ``harness/graph_tools.py:323`` already ships the opposite: ``"total":
    len(hits)`` where ``hits`` is capped by the loop's own ``limit``, so the
    "total" can never exceed the shown count. That defect is out of this unit's
    scope to fix; this makes it unshippable through a continuation.
    """
    failures = []
    descriptors = _raw_descriptors(golden_payloads)
    for name, _spec_, descriptor in descriptors:
        if not isinstance(descriptor, dict):
            failures.append(f"{name}: continuation returned "
                            f"{type(descriptor).__name__}, not a dict or None")
            continue
        if descriptor.get("basis") != "early_stopped":
            continue
        if descriptor.get("total") is not None:
            failures.append(f"{name}: early_stopped with total="
                            f"{descriptor.get('total')!r} — nobody counted that")
        if descriptor.get("scanned") is None:
            failures.append(f"{name}: early_stopped with no scanned count")
    assert not failures, "\n".join(failures)
    if _specs_with_a_continuation():
        assert descriptors, (
            "specs declare continuations but not one of them produced a descriptor "
            "for any golden payload, so nothing here is being checked. The fix is a "
            "golden payload big enough to truncate — not a smaller assertion.")


def test_every_continuation_descriptor_validates_against_its_own_schema(
        golden_payloads):
    """``continuation_for`` drops a malformed descriptor and logs; here it raises.

    Production must never lose a result over a bad footnote. A test that shrugged
    the same way would report green for a contract nothing satisfies, so the raw
    callable is validated directly.
    """
    failures = []
    for name, spec, descriptor in _raw_descriptors(golden_payloads):
        problems = check_continuation(spec, descriptor)
        if problems:
            failures.append(f"{name}: " + "; ".join(problems))
    assert not failures, "\n".join(failures)


def test_every_continuation_is_pure_within_the_process(golden_payloads):
    """Three calls, one of them on an equal-but-distinct value, plus no mutation."""
    failures = []
    for name, spec, args, value in _pairs(golden_payloads):
        try:
            assert_pure_continuation(spec, args, value)
        except AssertionError as exc:
            failures.append(str(exc))
    assert not failures, "\n".join(failures)


def test_a_continuation_does_not_change_with_the_hash_seed(golden_payloads,
                                                           tmp_path_factory):
    """The one impurity three in-process calls cannot see.

    ``PYTHONHASHSEED`` is fixed for the life of a process, so a descriptor built by
    iterating a ``set`` — a lever name list, a sheet name list — is perfectly
    reproducible in-process and different on the next run. Three child processes,
    three seeds, byte-compared.

    Costs nothing while no spec declares a continuation: with none declared there
    are no descriptors to compare, and the assertion below says so rather than
    letting the emptiness pass unremarked.
    """
    declared = _specs_with_a_continuation()
    if not declared:
        assert golden_payloads, "no continuations AND no payloads — see the guards above"
        return

    workdir = tmp_path_factory.mktemp("continuation-seeds")
    driver = workdir / "seed_driver.py"
    driver.write_text(_SEED_DRIVER, encoding="utf-8")
    payloads = workdir / "payloads.pkl"
    with payloads.open("wb") as fh:
        pickle.dump(list(golden_payloads), fh, protocol=4)

    runs: dict[str, list] = {}
    for seed in ("0", "1", "524287"):
        out = workdir / f"seed-{seed}.json"
        env = dict(os.environ)
        env["PYTHONHASHSEED"] = seed
        env["PLATFORM_CONTINUATION_ROOT"] = str(ROOT)
        env["PLATFORM_CONTINUATION_PAYLOADS"] = str(payloads)
        env["PLATFORM_CONTINUATION_SEED_OUT"] = str(out)
        _run([sys.executable, str(driver)], env, f"the PYTHONHASHSEED={seed} run")
        runs[seed] = json.loads(out.read_text(encoding="utf-8"))

    reference_seed, reference = next(iter(runs.items()))
    assert reference, (
        f"{len(declared)} spec(s) declare a continuation but no descriptor was "
        "produced for any golden payload — this comparison has nothing to compare")
    failures = []
    for seed, produced in runs.items():
        if seed == reference_seed:
            continue
        if len(produced) != len(reference):
            failures.append(f"seed {seed} produced {len(produced)} descriptors, "
                            f"seed {reference_seed} produced {len(reference)}")
            continue
        for (i, name, text), (_j, _n, want) in zip(produced, reference):
            if text != want:
                failures.append(
                    f"{name} (payload {i}) differs between PYTHONHASHSEED="
                    f"{reference_seed} and {seed}:\n  {reference_seed}: {want}\n"
                    f"  {seed}: {text}")
    assert not failures, "\n".join(failures)
