"""The tool output contract: the validator, the registry, and the purity harness.

What is pinned here is one claim in three parts.

**The validator is honest about its own subset.** It accepts a conforming value,
names every violation of a non-conforming one by path, and — the part that
matters most — REFUSES to pass a schema construct it cannot read. A validator
that silently ignores ``oneOf`` reports "no violations" for a payload it never
looked at, which is the shape of gate this repository has already paid for three
times (CLAUDE.md: the RAG job with ``continue-on-error: true``; the "required"
full gate that inherited ``-m "not slow"``; the CI branch filter).

**The gap is derived, never hand-typed.** ``missing_specs`` answers "which
dispatchable tools have no output contract" from ``toolkit.EXECUTORS`` and the
spec registry, the same discipline R1 landed for executor test coverage.

**A render is a function.** ``assert_pure_render`` is the harness every group's
golden test uses; the tests below prove it actually catches the four ways a
render stops being one — nondeterminism, identity dependence, mutation of the
value, and mutation of the args. A harness that cannot fail proves nothing about
the renders that pass it.
"""
from __future__ import annotations

import copy
import dataclasses
import importlib
import json
import sys
from pathlib import Path

import pytest

from app import tool_spec
from app.tool_spec import (REGISTRY, SpecRegistry, ToolSpec, ToolSpecError,
                           assert_conforms, assert_pure_render,
                           assert_render_matches, check_schema, number_text,
                           presentation_meta_for, render_output, validate,
                           validate_against)


# ── a realistic spec: evaluate_change, the tool this whole wave exists for ────
#
# The shape is the one CLAUDE.md records for the certified-glazing swap on the EN
# V10.6 reference workbook: an `applied` list, a verified recalc, three KPI rows,
# per-cell write details, and the 84-name certified-glazing option list that must
# NOT survive into the model's view. The `before` figures are the recorded
# LibreOffice outputs (80.9877408 / 31.491265162 / 119.421716593) and the deltas
# are the recorded ones (-9.08 / -1.36 / -11.98); `after` is fixture arithmetic
# written out by hand, not an engine output, and nothing here depends on it being
# one.

_KPI = {
    "type": "object",
    "additionalProperties": False,
    "required": ["before", "after", "delta", "unit"],
    "properties": {
        "before": {"type": "number"},
        "after": {"type": "number"},
        "delta": {"type": "number"},
        "unit": {"type": "string"},
    },
}

EVALUATE_CHANGE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["applied", "recalc", "results"],
    "properties": {
        "applied": {"type": "array", "items": {"type": "string"}},
        "recalc": {"type": "string", "enum": ["verified", "unverified", "broken"]},
        "results": {
            "type": "object",
            "additionalProperties": False,
            "required": ["specific_heating_demand", "heating_load", "per"],
            "properties": {"specific_heating_demand": _KPI, "heating_load": _KPI,
                           "per": _KPI},
        },
        "write_details": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["cell", "before", "after"],
                "properties": {
                    "cell": {"type": "string"},
                    "before": {"type": ["number", "string", "null"]},
                    "after": {"type": ["number", "string", "null"]},
                },
            },
        },
        "options": {"type": "array", "items": {"type": "string"}},
        "partial_write": {"type": ["string", "null"]},
    },
}

GOLDEN_VALUE = {
    "applied": ["glazing_component"],
    "recalc": "verified",
    "results": {
        "specific_heating_demand": {"before": 80.9877408, "after": 71.9077408,
                                    "delta": -9.08, "unit": "kWh/(m²a)"},
        "heating_load": {"before": 31.491265162, "after": 30.131265162,
                         "delta": -1.36, "unit": "W/m²"},
        "per": {"before": 119.421716593, "after": 107.441716593,
                "delta": -11.98, "unit": "kWh/(m²a)"},
    },
    "write_details": [
        {"cell": "Variants!G605", "before": "88ud-Triple low-E", "after":
         "95ud-Quadruple low-E glazing 12mm Krypton"},
        {"cell": "Variants!G614", "before": "88ud-Triple low-E", "after":
         "95ud-Quadruple low-E glazing 12mm Krypton"},
    ],
    # The list the 2026-08-23 finding says must not survive: 84 certified glazing
    # names is what filled the keep budget and evicted the numbers behind it.
    "options": [f"glazing option {i}" for i in range(84)],
    "partial_write": None,
}

GOLDEN_ARGS = {"glazing_component": "95ud-Quadruple low-E glazing 12mm Krypton"}

GOLDEN_TEXT = (
    "recalc: verified\n"
    "heating: 71.9077408 kWh/(m²a) (was 80.9877408, -9.08)\n"
    "load: 30.131265162 W/m² (was 31.491265162, -1.36)\n"
    "PER: 107.441716593 kWh/(m²a) (was 119.421716593, -11.98)\n"
    "applied: glazing_component"
)

_ROWS = (("specific_heating_demand", "heating"), ("heating_load", "load"),
         ("per", "PER"))


def _render_evaluate_change(args: dict, value) -> str:
    """The thesis of Wave 2 in eight lines: the tool decides what survives.

    Every after-value is kept and every figure goes through ``number_text``; the
    84-name option list is dropped by the tool that knows it is spendable, not by
    a byte counter that does not.
    """
    lines = [f"recalc: {value['recalc']}"]
    for key, label in _ROWS:
        row = value["results"][key]
        lines.append(f"{label}: {number_text(row['after'])} {row['unit']} "
                     f"(was {number_text(row['before'])}, {number_text(row['delta'])})")
    if value.get("partial_write"):
        lines.append(f"partial_write: {value['partial_write']}")
    lines.append("applied: " + ", ".join(value["applied"]))
    return "\n".join(lines)


def _spec(**kw) -> ToolSpec:
    base = dict(name="evaluate_change", parameters={"type": "object", "properties": {}},
                output_schema=EVALUATE_CHANGE_SCHEMA, render=_render_evaluate_change)
    base.update(kw)
    return ToolSpec(**base)


SPEC = _spec()


# ── the validator accepts what conforms ──────────────────────────────────────

def test_a_conforming_payload_has_no_violations():
    assert validate(SPEC, GOLDEN_VALUE) == []


def test_the_whole_schema_is_inside_the_subset():
    """If this fails the payload above was never really checked."""
    assert check_schema(EVALUATE_CHANGE_SCHEMA) == []


def test_a_nullable_field_accepts_both_a_value_and_null():
    schema = {"type": "object", "properties": {"slot": {"type": ["string", "null"]}},
              "required": ["slot"]}
    assert validate_against(schema, {"slot": "Variants!G614"}) == []
    assert validate_against(schema, {"slot": None}) == []
    assert validate_against(schema, {"slot": 3}) != []


def test_an_integer_satisfies_number_but_a_float_never_satisfies_integer():
    """The one widening in the subset, and the one that is refused.

    ``3`` where a demand belongs is fine; ``3.0`` where a row COUNT belongs is a
    payload built by something that lost track of what it was counting.
    """
    assert validate_against({"type": "number"}, 3) == []
    assert validate_against({"type": "integer"}, 3.0) == [
        "$: expected integer, got number"]


def test_a_boolean_is_never_a_number():
    """Python's ``bool`` is an ``int`` subclass, so this is a real hazard.

    ``True`` arriving where a heating demand belongs would serialise as ``true``
    and read as a measurement.
    """
    assert validate_against({"type": "number"}, True) == ["$: expected number, got boolean"]
    assert validate_against({"type": "integer"}, False) == [
        "$: expected integer, got boolean"]
    assert validate_against({"type": "boolean"}, 1) == ["$: expected boolean, got integer"]


# ── the validator names each violation ───────────────────────────────────────

def test_each_violation_is_named_by_its_own_path():
    broken = copy.deepcopy(GOLDEN_VALUE)
    del broken["results"]["per"]                              # missing required
    broken["results"]["heating_load"]["after"] = "30.13"      # wrong type
    broken["recalc"] = "probably"                             # outside the enum
    broken["write_details"][1]["cell"] = 614                  # wrong type, in an array
    broken["surprise"] = 1                                    # additionalProperties: false

    violations = validate(SPEC, broken)

    assert "$.results.per: required property is missing" in violations
    assert "$.results.heating_load.after: expected number, got string (length 5)" in violations
    assert "$.write_details[1].cell: expected string, got integer" in violations
    assert ("$.surprise: property is not permitted (additionalProperties is false)"
            in violations)
    assert any(v.startswith("$.recalc: not one of the 3 permitted values") for v in violations)
    assert len(violations) == 5, violations


def test_a_violation_names_the_type_and_the_size_but_never_the_value():
    """Violations are LOGGED. A tool payload can carry client data.

    The 2026-08-24 cross-tenant read was proven by reading ``"CLIENT NAME: Jane
    Doe, 12 Privet Drive"`` out of another owner's workbook; a validator that
    echoes the offending value would put exactly that string into the service log
    on the way to reporting a type error. The path and the type locate the defect;
    the content adds nothing.
    """
    secret = "CLIENT NAME: Jane Doe, 12 Privet Drive"

    mismatch = validate_against({"type": "object", "properties": {"kpi": {"type": "number"}}},
                                {"kpi": secret})
    assert mismatch == [f"$.kpi: expected number, got string (length {len(secret)})"]

    enum_miss = validate_against({"type": "string", "enum": ["verified", "unverified"]},
                                 secret)
    assert enum_miss == [
        f"$: not one of the 2 permitted values ['verified', 'unverified'], "
        f"got string (length {len(secret)})"]

    for message in (*mismatch, *enum_miss):
        assert "Jane" not in message and "Privet" not in message


def test_a_non_finite_number_is_a_violation_because_it_is_not_json():
    """``json.dumps`` writes ``NaN``, which no strict parser on the wire accepts."""
    assert validate_against({"type": "number"}, float("nan")) == [
        "$: nan is not valid JSON"]
    assert validate_against({"type": "number"}, float("inf")) == [
        "$: infinity is not valid JSON"]
    with pytest.raises(ValueError):
        json.dumps(float("nan"), allow_nan=False)


def test_a_non_string_object_key_is_a_violation():
    schema = {"type": "object", "additionalProperties": {"type": "number"}}
    assert validate_against(schema, {7: 1.0}) == [
        "$: object key integer is not a string — it cannot be serialised as JSON"]


def test_a_free_form_map_is_validated_through_additional_properties():
    schema = {"type": "object", "additionalProperties": {"type": "number"}}
    assert validate_against(schema, {"Verification!I36": 80.9877408}) == []
    assert validate_against(schema, {"Verification!I36": "80.9877408"}) == [
        "$['Verification!I36']: expected number, got string (length 10)"]


def test_violations_are_capped_and_the_count_survives_the_cap():
    """A wildly wrong payload must not put two thousand lines in one log record."""
    schema = {"type": "array", "items": {"type": "string"}}
    violations = validate_against(schema, list(range(tool_spec.MAX_VIOLATIONS + 10)))

    assert len(violations) == tool_spec.MAX_VIOLATIONS + 1
    assert violations[0] == "$[0]: expected string, got integer"
    assert violations[-1] == (f"… (+10 more violations; reporting is capped at "
                              f"{tool_spec.MAX_VIOLATIONS})")


# ── the validator refuses what it cannot read ────────────────────────────────

UNSUPPORTED = [
    pytest.param({"oneOf": [{"type": "string"}, {"type": "number"}]}, "oneOf", id="oneOf"),
    pytest.param({"anyOf": [{"type": "string"}]}, "anyOf", id="anyOf"),
    pytest.param({"allOf": [{"type": "string"}]}, "allOf", id="allOf"),
    pytest.param({"$ref": "#/definitions/kpi"}, "$ref", id="ref"),
    pytest.param({"type": "string", "nullable": True}, "nullable", id="nullable"),
    pytest.param({"type": "string", "pattern": "^A"}, "pattern", id="pattern"),
    pytest.param({"type": "number", "minimum": 0}, "minimum", id="minimum"),
    pytest.param({"type": "string", "const": "verified"}, "const", id="const"),
    pytest.param({"type": "string", "format": "date-time"}, "format", id="format"),
]


@pytest.mark.parametrize("schema,construct", UNSUPPORTED)
def test_an_unsupported_construct_is_reported_by_name(schema, construct):
    problems = check_schema(schema)
    assert problems, f"{construct} was accepted silently"
    assert any(f"{construct!r} is unsupported by this validator" in p for p in problems)


@pytest.mark.parametrize("schema,construct", UNSUPPORTED)
def test_a_value_is_never_passed_under_a_schema_the_validator_cannot_read(schema, construct):
    """The whole point. ``"verified"`` satisfies every one of these schemas if the
    unsupported key is ignored — and being told "no violations" for a field nobody
    checked is worse than being told nothing.
    """
    assert validate_against(schema, "verified") != []


def test_the_unsupported_message_says_what_to_write_instead():
    """``nullable: true`` is the construct an author is most likely to reach for."""
    problem = check_schema({"type": "string", "nullable": True})[0]
    assert '"type": ["number", "null"]' in problem


REFUSED_SCHEMAS = [
    pytest.param({}, "neither 'type' nor 'enum'", id="unconstrained"),
    pytest.param({"description": "a KPI"}, "neither 'type' nor 'enum'", id="annotation-only"),
    pytest.param({"type": "array"}, "an array must declare 'items'", id="array-no-items"),
    pytest.param({"type": "object"}, "must declare 'properties'", id="object-no-properties"),
    pytest.param({"type": "map"}, "unsupported type name(s) 'map'", id="bad-type-name"),
    pytest.param({"type": []}, "must be a name or a non-empty list", id="empty-type-list"),
    pytest.param({"type": None, "enum": ["verified"]},
                 "must be a name or a non-empty list", id="null-type"),
    pytest.param({"type": "string", "items": {"type": "string"}},
                 "'items' with no 'array'", id="items-without-array"),
    pytest.param({"type": "array", "items": {"type": "string"},
                  "properties": {"x": {"type": "string"}}},
                 "'properties' with no 'object'", id="properties-without-object"),
    pytest.param({"type": "object", "properties": {"a": {"type": "string"}},
                  "required": ["b"]}, "'required' names 'b'", id="required-undescribed"),
    pytest.param({"type": "string", "enum": []}, "'enum' must be a non-empty list",
                 id="empty-enum"),
    pytest.param({"type": "number", "enum": ["verified"]},
                 "cannot satisfy 'type'", id="enum-contradicts-type"),
    pytest.param({"type": "object", "additionalProperties": "yes"},
                 "'additionalProperties' must be true, false or a schema",
                 id="bad-additional-properties"),
    pytest.param({"type": "object", "properties": {"a": {"type": "nope"}}},
                 "unsupported type name(s) 'nope'", id="nested"),
]


@pytest.mark.parametrize("schema,fragment", REFUSED_SCHEMAS)
def test_a_schema_the_subset_cannot_express_is_refused_with_a_reason(schema, fragment):
    problems = check_schema(schema)
    assert problems, f"accepted silently: {schema}"
    assert any(fragment in p for p in problems), problems


def test_an_opaque_object_has_to_be_typed_out_loud():
    """``additionalProperties: true`` is how a spec says "opaque here, deliberately".

    It is allowed — some payloads are genuinely keyed by cell coordinate — but it
    cannot be reached by omission, because an object that forgot its properties
    and an object that meant to be open look identical afterwards.
    """
    assert check_schema({"type": "object"}) != []
    assert check_schema({"type": "object", "additionalProperties": True}) == []
    assert validate_against({"type": "object", "additionalProperties": True},
                            {"anything": object()}) == []


def test_a_schema_error_deep_in_the_tree_names_its_path():
    schema = {"type": "object", "properties": {
        "results": {"type": "array", "items": {"type": "object", "properties": {
            "kpi": {"type": "number", "minimum": 0}}}}}}
    assert any(p.startswith("schema $.results[].kpi:") for p in check_schema(schema)), \
        check_schema(schema)


# ── the ToolSpec itself ──────────────────────────────────────────────────────

def test_a_toolspec_is_frozen():
    with pytest.raises(dataclasses.FrozenInstanceError):
        SPEC.name = "something_else"          # type: ignore[misc]


@pytest.mark.parametrize("kw,fragment", [
    ({"name": ""}, "non-empty string"),
    ({"parameters": []}, "parameters must be a dict"),
    ({"output_schema": "{}"}, "output_schema must be a dict"),
    ({"render": "not callable"}, "render must be callable"),
    ({"presentation_meta": 3}, "presentation_meta must be callable"),
    ({"timeout_s": 0}, "finite and positive"),
    ({"timeout_s": -1.0}, "finite and positive"),
    ({"timeout_s": float("inf")}, "finite and positive"),
    ({"timeout_s": True}, "must be a number or None"),
])
def test_a_malformed_spec_is_refused_at_construction(kw, fragment):
    with pytest.raises(ToolSpecError) as exc:
        _spec(**kw)
    assert fragment in str(exc.value)


def test_timeout_is_declared_here_and_consumed_later():
    """Wave 4 reads it. Wave 2 only has to carry it without losing it."""
    assert _spec(timeout_s=55.0).timeout_s == 55.0
    assert SPEC.timeout_s is None


# ── the registry, and the gap it makes discoverable ──────────────────────────

def test_register_returns_the_spec_so_a_module_can_bind_it():
    reg = SpecRegistry("test")
    assert reg.register(SPEC) is SPEC
    assert reg.get("evaluate_change") is SPEC
    assert "evaluate_change" in reg and len(reg) == 1


def test_two_different_specs_for_one_tool_are_refused():
    """Two contracts for one tool, with import order picking the winner."""
    reg = SpecRegistry("test")
    reg.register(SPEC)
    with pytest.raises(ToolSpecError, match="two different specs"):
        reg.register(_spec())


def test_registering_the_same_object_twice_is_a_no_op():
    """A module imported under two names must not be a hard failure."""
    reg = SpecRegistry("test")
    reg.register(SPEC)
    reg.register(SPEC)
    assert len(reg) == 1


def test_a_schema_outside_the_subset_cannot_be_registered_at_all():
    """The strongest guarantee in this module: anything IN the registry is
    checkable, so ``validate`` returning ``[]`` for a registered tool means the
    payload was really looked at.
    """
    reg = SpecRegistry("test")
    with pytest.raises(ToolSpecError) as exc:
        reg.register(_spec(output_schema={"oneOf": [{"type": "string"}]}))
    assert "cannot read" in str(exc.value) and "oneOf" in str(exc.value)


def test_the_gap_is_derived_from_the_two_registries():
    """A tool with no spec is discoverable, not silently unvalidated.

    Derived exactly as R1's executor-coverage gate is, so it cannot drift: the
    only way to satisfy it is to register a spec.
    """
    reg = SpecRegistry("test")
    reg.register(SPEC)
    advertised = {"evaluate_change", "sweep_changes", "read_file"}

    assert reg.missing(advertised) == ["read_file", "sweep_changes"]
    assert reg.unexpected(advertised) == []
    assert reg.unexpected({"read_file"}) == ["evaluate_change"]


def test_missing_specs_asks_the_executor_registry_and_loads_the_package_first():
    """The no-argument form is derived from the two live registries, never typed.

    It is NOT asserted empty HERE — ``tests/test_wave2_wiring.py`` owns that gate,
    at the boundary where a missing spec actually costs something, and one gate
    beats two places to correct. What is pinned now is that the answer is
    *computed*: every name it reports is a real dispatchable tool, and the
    argument form answers about the names it was handed.

    The argument form used to be pinned as ``missing_specs(["read_file"]) ==
    ["read_file"]``. That held for exactly as long as ``read_file`` had no spec
    and became false the moment a group agent registered one — so it measured a
    moment in the wave rather than the function, and it went red on a change that
    was the wave *working*. Both sides are derived from the live registry now:
    registering a spec, or removing one, cannot make this test lie in either
    direction.
    """
    from app import toolkit

    gap = tool_spec.missing_specs()
    assert set(gap) <= set(toolkit.EXECUTORS)
    assert gap == sorted(gap)
    assert tool_spec.unexpected_specs() == [], (
        "a spec is registered for a tool nothing can dispatch")

    # And it is genuinely computed against what it is given, not memoised. The
    # registered side is READ from the registry rather than named, so it stays a
    # statement about the function; the unregistered side is a name no executor
    # advertises and no spec can claim, so it cannot be registered out from under
    # this test the way ``read_file`` was.
    registered = sorted(tool_spec.registered_names())
    assert registered, "the package registered nothing — every claim below is vacuous"
    unregistered = "a_tool_that_does_not_exist"
    assert unregistered not in registered and unregistered not in toolkit.EXECUTORS

    assert tool_spec.missing_specs([unregistered]) == [unregistered]
    assert tool_spec.missing_specs([registered[0]]) == []
    assert tool_spec.missing_specs([registered[0], unregistered]) == [unregistered]
    assert tool_spec.missing_specs([]) == []

    # The mirror direction, derived the same way and asserted here for the first
    # time: a spec nothing advertises is drift, and an empty advertisement makes
    # every registered name drift. The whole sorted set, because "some names came
    # back" would pass for a function that returned one.
    assert tool_spec.unexpected_specs([]) == registered
    assert tool_spec.unexpected_specs([unregistered]) == registered
    assert tool_spec.unexpected_specs(registered) == []


def test_load_specs_imports_the_package_and_counts_the_live_registry():
    assert tool_spec.load_specs() == len(REGISTRY)


# ── the purity harness has to be able to fail ────────────────────────────────

def test_a_pure_render_passes_and_returns_its_output():
    assert assert_pure_render(SPEC, GOLDEN_ARGS, GOLDEN_VALUE) == GOLDEN_TEXT


def test_the_harness_catches_a_nondeterministic_render():
    counter = {"n": 0}

    def render(args, value):
        counter["n"] += 1
        return f"call {counter['n']}"

    with pytest.raises(AssertionError, match="not deterministic"):
        assert_pure_render(_spec(render=render), GOLDEN_ARGS, GOLDEN_VALUE)


def test_the_harness_catches_a_render_keyed_on_object_identity():
    """The check two calls on the same object cannot make.

    A memo keyed on ``id(value)`` is deterministic per object and wrong across
    objects — and every turn hands the render a freshly built payload.
    """
    memo: dict[int, str] = {}

    def render(args, value):
        # Stable for one object — the two same-object calls agree — and different
        # for the next equal one, which is the only call that can catch it.
        return memo.setdefault(id(value), f"render #{len(memo)}")

    with pytest.raises(AssertionError, match="depends on object identity"):
        assert_pure_render(_spec(render=render), GOLDEN_ARGS, GOLDEN_VALUE)


def test_the_harness_catches_a_render_that_mutates_the_value():
    def render(args, value):
        value["results"]["per"]["after"] = 0.0     # the exact forbidden move
        return "ok"

    with pytest.raises(AssertionError, match=r"MUTATED its input — value\.results\.per\.after"):
        assert_pure_render(_spec(render=render), GOLDEN_ARGS, copy.deepcopy(GOLDEN_VALUE))


def test_the_harness_catches_a_reordering_of_the_value():
    """Re-ordering is mutation: compaction, the ledger and the persisted copy all
    read the same dict afterwards.
    """
    def render(args, value):
        rows = value["results"]
        for key in reversed(list(rows)):     # move each to the end: reverses them
            rows[key] = rows.pop(key)
        return "ok"

    with pytest.raises(AssertionError, match="keys changed"):
        assert_pure_render(_spec(render=render), GOLDEN_ARGS, copy.deepcopy(GOLDEN_VALUE))


def test_the_harness_catches_a_render_that_mutates_its_args():
    def render(args, value):
        args["glazing_component"] = "something else"
        return "ok"

    with pytest.raises(AssertionError, match=r"MUTATED its input — args"):
        assert_pure_render(_spec(render=render), dict(GOLDEN_ARGS), GOLDEN_VALUE)


def test_the_harness_catches_a_render_that_does_not_return_a_string():
    with pytest.raises(AssertionError, match="not a str"):
        assert_pure_render(_spec(render=lambda a, v: {"text": "ok"}),
                           GOLDEN_ARGS, GOLDEN_VALUE)


def test_the_harness_holds_presentation_meta_to_the_same_rule():
    counter = {"n": 0}

    def meta(args, value):
        counter["n"] += 1
        return {"call": counter["n"]}

    with pytest.raises(AssertionError, match="presentation_meta is not deterministic"):
        assert_pure_render(_spec(presentation_meta=meta), GOLDEN_ARGS, GOLDEN_VALUE)

    ok = _spec(presentation_meta=lambda a, v: {"kpi": "specific_heating_demand"})
    assert assert_pure_render(ok, GOLDEN_ARGS, GOLDEN_VALUE) == GOLDEN_TEXT


def test_a_nan_in_the_payload_does_not_defeat_the_mutation_check():
    """``nan != nan``, so a naive comparison reports a mutation that never happened."""
    value = {"kpi": float("nan")}
    assert assert_pure_render(_spec(render=lambda a, v: "ok"), {}, value) == "ok"


# ── the golden assertion the five group units will use ───────────────────────

def test_assert_render_matches_is_the_golden_assertion():
    assert assert_render_matches(SPEC, GOLDEN_ARGS, GOLDEN_VALUE, GOLDEN_TEXT) == GOLDEN_TEXT


def test_assert_render_matches_reports_the_first_differing_byte():
    with pytest.raises(AssertionError, match="first difference at byte"):
        assert_render_matches(SPEC, GOLDEN_ARGS, GOLDEN_VALUE,
                              GOLDEN_TEXT.replace("verified", "unverified"))


def test_a_golden_payload_that_violates_its_own_schema_is_refused():
    """A golden test built on a payload the contract forbids proves nothing."""
    broken = copy.deepcopy(GOLDEN_VALUE)
    broken["recalc"] = "probably"
    with pytest.raises(AssertionError, match="violates its own output_schema"):
        assert_render_matches(SPEC, GOLDEN_ARGS, broken, GOLDEN_TEXT)
    with pytest.raises(AssertionError):
        assert_conforms(SPEC, broken)


# ── the thesis: the tool decides what survives, not a byte counter ───────────

def test_the_render_keeps_every_after_value_and_drops_the_option_list():
    """This is the failure the wave exists to end, in one assertion.

    CLAUDE.md records it three times: ``citable_evidence`` (33 refs, 7,044 chars)
    evicting ``results`` from a 6,000-char cap; ``ranked_by_u`` dropped because 60
    option names filled the keep budget; a 9,009-char write-details block eating
    the raised 9,000-char recalc cap and evicting ``results`` again. Here the tool
    keeps the three after-values and spends the 84-name list — and the render is
    an order of magnitude smaller than the dump a byte counter would have had to
    shred.
    """
    text = assert_render_matches(SPEC, GOLDEN_ARGS, GOLDEN_VALUE, GOLDEN_TEXT)

    for key, _ in _ROWS:
        assert number_text(GOLDEN_VALUE["results"][key]["after"]) in text
    assert "glazing option 0" not in text
    assert len(text) < len(json.dumps(GOLDEN_VALUE, ensure_ascii=False)) / 10


# ── numbers ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("value", [
    80.9877408,          # heating, LibreOffice 26.2.4.2 and 25.2.3.2 alike (CLAUDE.md)
    31.491265162,        # heating load, same measurement
    119.421716593,       # PER, same measurement
    0.1 + 0.2,
    -0.0,
    1e-17,
    2.5e300,
])
def test_number_text_round_trips_exactly(value):
    """A render may re-order and omit; it may never reformat a figure."""
    assert float(number_text(value)) == value


def test_number_text_does_not_round():
    assert number_text(80.9877408) == "80.9877408"
    assert number_text(0.1 + 0.2) == "0.30000000000000004"
    assert number_text(7) == "7"
    assert number_text(-9.08) == "-9.08"


def test_number_text_reports_a_broken_figure_rather_than_destroying_the_measurement():
    """A raise here would surface inside ``dispatch`` and turn a completed 55 s
    recalculation into an error. The payload is already flagged by ``validate``.
    """
    assert number_text(float("nan")) == "nan"
    assert number_text(float("-inf")) == "-inf"


def test_number_text_refuses_a_bool():
    with pytest.raises(ToolSpecError):
        number_text(True)


# ── log-only: a contract bug never costs the payload ─────────────────────────

def test_a_violating_payload_is_still_delivered(caplog):
    """LOG-ONLY this wave. The flip to raising is a separate change."""
    broken = copy.deepcopy(GOLDEN_VALUE)
    broken["recalc"] = "probably"

    with caplog.at_level("WARNING", logger="arx.tool_spec"):
        out = render_output(SPEC, GOLDEN_ARGS, broken)

    assert out.text.startswith("recalc: probably")
    assert out.render_failed is False
    assert out.violations and "permitted values" in out.violations[0]
    assert "violates its own schema" in caplog.text


def test_a_render_that_raises_falls_back_to_the_payload_instead_of_losing_it(caplog):
    """The most expensive bug available here is a 55 s recalculation destroyed on
    the way to being displayed. A broken render costs the formatting, never the
    numbers.
    """
    def render(args, value):
        raise ZeroDivisionError("a bug in a render")

    with caplog.at_level("ERROR", logger="arx.tool_spec"):
        out = render_output(_spec(render=render), GOLDEN_ARGS, GOLDEN_VALUE)

    assert out.render_failed is True
    assert json.loads(out.text)["results"]["per"]["after"] == 107.441716593
    assert "falling back to a plain dump" in caplog.text


def test_a_render_that_returns_a_non_string_takes_the_same_path():
    out = render_output(_spec(render=lambda a, v: 42), GOLDEN_ARGS, GOLDEN_VALUE)
    assert out.render_failed is True
    assert json.loads(out.text)["recalc"] == "verified"


def test_the_fallback_dump_survives_a_value_json_cannot_serialise():
    """``default=str`` — the same serialisation ``brain._dump`` uses."""
    out = render_output(_spec(render=lambda a, v: 1 / 0), {}, {"when": object()})
    assert out.render_failed is True and "object object at" in out.text


def test_presentation_meta_for_is_log_only_too():
    assert presentation_meta_for(SPEC, GOLDEN_ARGS, GOLDEN_VALUE) == {}

    def raising(args, value):
        raise RuntimeError("boom")

    assert presentation_meta_for(_spec(presentation_meta=raising), {}, {}) == {}
    assert presentation_meta_for(_spec(presentation_meta=lambda a, v: ["x"]), {}, {}) == {}
    assert presentation_meta_for(_spec(presentation_meta=lambda a, v: {"k": 1}),
                                 {}, {}) == {"k": 1}


def test_nothing_in_this_wave_raises_tool_output_error():
    """The flip is a separate change after one release; this pins that it has not
    happened by accident. ``ToolOutputError`` exists only so the later change has
    a name to raise and callers a name to catch.
    """
    source = (Path(tool_spec.__file__)).read_text(encoding="utf-8")
    assert "raise ToolOutputError" not in source
    assert issubclass(tool_spec.ToolOutputError, Exception)


# ── the package registers its groups without a shared file to edit ───────────

def test_a_group_module_is_discovered_without_editing_a_shared_file(tmp_path, monkeypatch):
    """Five agents write into ``app/tool_specs/`` in the same cycle.

    The property under test is that adding ``<group>.py`` is the whole change: no
    import line in ``__init__``, which would be a file all five have to edit, and
    which a sixth could forget — leaving a spec that exists, is never registered,
    and is reported as a gap for a reason unrelated to the tool.
    """
    pkg = tmp_path / "fake_tool_specs"
    pkg.mkdir()
    (pkg / "__init__.py").write_text(
        "from app.tool_specs import load_group_modules\n"
        "GROUPS = load_group_modules(__path__, __name__)\n", encoding="utf-8")
    (pkg / "beta.py").write_text("LOADED = 'beta'\n", encoding="utf-8")
    (pkg / "alpha.py").write_text("LOADED = 'alpha'\n", encoding="utf-8")
    (pkg / "_helper.py").write_text("raise AssertionError('underscored: not a group')\n",
                                    encoding="utf-8")

    monkeypatch.syspath_prepend(str(tmp_path))
    for name in [m for m in sys.modules if m.startswith("fake_tool_specs")]:
        del sys.modules[name]
    try:
        mod = importlib.import_module("fake_tool_specs")
        assert mod.GROUPS == ("alpha", "beta"), "sorted, so collisions fail identically"
        assert sys.modules["fake_tool_specs.alpha"].LOADED == "alpha"
    finally:
        for name in [m for m in sys.modules if m.startswith("fake_tool_specs")]:
            del sys.modules[name]


def test_a_group_module_that_does_not_import_is_loud(tmp_path, monkeypatch):
    """A broken spec module must go red, not start the service with a quiet hole."""
    pkg = tmp_path / "broken_tool_specs"
    pkg.mkdir()
    (pkg / "__init__.py").write_text(
        "from app.tool_specs import load_group_modules\n"
        "GROUPS = load_group_modules(__path__, __name__)\n", encoding="utf-8")
    (pkg / "gamma.py").write_text("import a_module_that_does_not_exist\n", encoding="utf-8")

    monkeypatch.syspath_prepend(str(tmp_path))
    try:
        with pytest.raises(ModuleNotFoundError):
            importlib.import_module("broken_tool_specs")
    finally:
        for name in [m for m in sys.modules if m.startswith("broken_tool_specs")]:
            del sys.modules[name]


def test_the_live_package_imports_and_its_groups_are_sorted():
    from app import tool_specs

    assert tool_specs.GROUPS == tuple(sorted(tool_specs.GROUPS))
