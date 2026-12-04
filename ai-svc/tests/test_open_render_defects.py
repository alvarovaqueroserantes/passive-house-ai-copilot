"""Defects in ``app/tool_specs/file_reading.py``, asserted where they fail ALONE.

Every test in this file is written from the point of view of the CORRECT
behaviour, whether or not ``app/`` has it yet. Two of them were red when this file
was created on 2026-08-30, are green now, and are kept because they are the record
of what was wrong and of what fixed it. Two more are red today. Nothing here is
ever deleted or weakened: a test that goes green is INVERTED into the assertion it
was always making, and a test that is red names the defect in one line instead of
leaving it to the next round to re-derive.

Nothing here is a new opinion about how the render should read. Each test asserts a
property some OTHER test in this suite already asserts for every other tool, or one
``app/``'s own docstrings state, on the one payload shape that cannot currently be
given to it.

WHY THIS FILE EXISTS RATHER THAN THE ASSERTIONS LIVING BESIDE THEIR SUBJECTS.
``tests/test_continuation_contract.golden_payloads`` harvests every golden payload
by running ``tests/test_tool_specs_*.py`` in a child process and REQUIRING that
child to exit 0. Measured 2026-08-30 with one deliberately failing test in
``tests/test_tool_specs_file_reading.py``: **10 errors in
``test_continuation_contract.py`` and 161 in ``test_continuation_wiring.py``** —
171 tests taken out by one red. A red that hides 171 results is not a report, it is
a blackout, so the red is kept out of the harvest's reach. The file name is
deliberately outside ``GOLDEN_MODULE_GLOB`` (``test_tool_specs_*.py``).

STATE, 2026-08-30 (second pass):

===============================================  ======  ==================
defect                                           status  section
===============================================  ======  ==================
two input budgets, one overflow count            FIXED   1 — now inverted
``shown`` counted one budget for two lists       FIXED   1 — now inverted
``in table X`` is unreachable for any cell       OPEN    2
``undecomposed``'s types the schema refuses      OPEN    3
===============================================  ======  ==================
"""
from __future__ import annotations

import json
import re

import pytest

from app import kpi_breakdown as KB, tool_spec
from app.tool_specs import file_reading
from tests.test_kpi_breakdown import _overheating_fixture
from tests.test_tool_specs_file_reading import HEADLINE_KPIS


@pytest.fixture(autouse=True, scope="module")
def _specs_loaded():
    tool_spec.load_specs()


def _spec(name: str) -> tool_spec.ToolSpec:
    spec = tool_spec.get(name)
    assert spec is not None, f"{name} has no registered spec"
    return spec


# ── 1. explain_number: two input budgets, one overflow count — FIXED ──────────
#
# INVERTED 2026-08-30. When this file was written, `_render_explain_number` split
# the leaf inputs into `proven` and `opened` and gave EACH group the whole
# `_EXPLAIN_INPUTS` budget:
#
#     lines += _input_rows(proven, _EXPLAIN_INPUTS)
#     ...
#     lines += _input_rows(opened, _EXPLAIN_INPUTS)
#
# so up to 32 rows reached the page while the overflow line under them, and the
# continuation's `shown`, both measured ONE budget. Measured then on
# `Verification!I40`: 24 rows printed, "… (+9 more listed inputs)" when the truth
# was +1, and `shown` 60 against 68 rows on the page.
#
# The fix in `app/` was to spend one budget across both sections:
#
#     proven_rows = _input_rows(proven, _EXPLAIN_INPUTS)
#     opened_rows = _input_rows(opened, _EXPLAIN_INPUTS - len(proven_rows))
#
# Re-measured on the same payload: 16 rows printed of 25 carried, "(+9 more listed
# inputs)", `shown` 60 of 60. Both tests below now assert the property they were
# written to name, and they stay: "the overflow line is the rows withheld" is worth
# a standing assertion on the payload that broke it, not only until it was repaired.

def _explain_input_rows(text: str) -> list[str]:
    """The input rows the render actually put on the page, both groups.

    Bounded by the two headings and the scope line rather than by matching
    coordinates, because a chain line starts with a coordinate too.
    """
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines)
                 if line.startswith("inputs reached through formula edges"))
    end = next(i for i, line in enumerate(lines) if line.startswith("scope:"))
    return [line for line in lines[start:end]
            if line.startswith("  ")
            and not line.lstrip(" ").startswith("… (+")
            and not line.lstrip(" ").startswith("(none —")]


def test_the_input_overflow_line_counts_the_rows_the_split_render_withheld():
    """GREEN since 2026-08-30 — the fix landed. Kept as the standing assertion.

    `_overflow`'s own docstring calls these "structural counts only", which is
    exactly why they have to be right: nobody double-checks a row count. The
    number is derived here from the page and the payload, never typed, so it stays
    true when the budgets move.

    Measured on the re-captured `Verification!I40` payload (`OVERHEATING_KPI`, 25
    input rows carried of 32 found, 17 proven and 8 mediated): 16 rows printed,
    "… (+9 more listed inputs)". 17 proven rows exceed the 16-row budget on their
    own, so the mediated section wins no slot — and the nine it declares withheld
    are 1 proven and all 8 mediated.
    """
    payload = HEADLINE_KPIS["overheating"]
    text = _spec("explain_number").render({"coordinate": payload["target"]}, payload)

    printed = len(_explain_input_rows(text))
    withheld = len(payload["inputs"]) - printed
    assert printed and withheld, (
        "the fixture no longer withholds an input row, so it cannot exercise the "
        "overflow line at all; re-measure before trusting this test")

    stated = re.search(r"\(\+(\d+) more listed inputs\)", text)
    assert stated is not None, "the render withheld a row and said nothing"
    assert int(stated.group(1)) == withheld, (
        f"the render printed {printed} of {len(payload['inputs'])} input rows and "
        f"declared {stated.group(1)} withheld, not {withheld}")


def test_the_continuation_counts_the_input_rows_the_split_render_put_on_the_page():
    """GREEN since 2026-08-30 — the same fix, seen from the descriptor.

    `tests/test_tool_specs_file_reading.py` asserts this property for every golden
    in `ALL_CASES`
    (`test_shown_is_the_number_of_rows_the_render_actually_put_on_the_page`), and
    the module docstring of `app/tool_specs/file_reading.py` states the rule it
    tests: *"``shown`` is the number of ANSWER ROWS this module's renders actually
    emitted"*. The `explain_number` golden cannot carry a mediated input row today
    without changing what the harvest sees, so the property is asserted here on the
    real payload instead.

    Measured on `Verification!I40`: `shown` 60, rows on the page 60. It was 60
    against 68 while the two sections had a budget each.
    """
    payload = HEADLINE_KPIS["overheating"]
    args = {"coordinate": payload["target"]}
    text = _spec("explain_number").render(args, payload)
    descriptor = _spec("explain_number").continuation(args, payload)

    rows = sum(1 for line in text.splitlines()
               if line.startswith("  ")
               and not line.lstrip(" ").startswith("… (+")
               and not line.lstrip(" ").startswith("(none —"))
    assert rows, "no rows on the page; this comparison would be vacuous"
    assert descriptor["shown"] == rows, (
        f"the descriptor says {descriptor['shown']} rows were emitted and the "
        f"render emitted {rows}")


# ── 2. explain_number: `in table X` cannot be emitted for any cell — OPEN ─────
#
# Membership is computed below by a regex written independently of the one under
# test, character by character, so a shared typo cannot make this file agree with
# the module by accident. That independence is the whole point: the defect IS a
# typo in the module's pattern.

_RANGE = re.compile(r"^(?P<sheet>.*)!(?P<c1>[A-Z]+)(?P<r1>[0-9]+):"
                    r"(?P<c2>[A-Z]+)(?P<r2>[0-9]+)$")
_COORD = re.compile(r"^(?P<sheet>.*)!(?P<col>[A-Z]+)(?P<row>[0-9]+)$")


def _col(letters: str) -> int:
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n


def _is_member(coordinate: str, rng: str) -> bool:
    cell, box = _COORD.match(coordinate), _RANGE.match(rng)
    assert cell and box, f"unparsed pair {coordinate!r} / {rng!r}"
    if cell["sheet"] != box["sheet"]:
        return False
    return (_col(box["c1"]) <= _col(cell["col"]) <= _col(box["c2"])
            and int(box["r1"]) <= int(cell["row"]) <= int(box["r2"]))


def _mediated_rows() -> list[tuple[str, str, str]]:
    """``(kpi, coordinate, via_range)`` for every mediated leaf the four real
    headline payloads carry."""
    return [(kpi, node["coordinate"], node["via_range"])
            for kpi in sorted(HEADLINE_KPIS)
            for node in HEADLINE_KPIS[kpi]["inputs"] if node.get("via")]


def test_the_in_table_label_is_reachable_at_all():
    """RED — ``app/tool_specs/file_reading.py``, ``_RANGE_RE`` and ``_COORD_RE``.

    Both are written with a DOUBLED backslash inside a raw string, so the compiled
    pattern asks for a literal backslash followed by one or more ``d`` where it
    means to ask for digits, and neither pattern can match a spreadsheet
    coordinate. Measured::

        _RANGE_RE.pattern                        ->  '…(?P<r1>\\\\\\\\d+):…'
        _RANGE_RE.match("Climate!DR242:DR1473")  ->  None
        _COORD_RE.match("Climate!DR955")         ->  None

    ``_via_label`` returns on its first line when either match is ``None``, so
    **``in table X`` is dead code: no input, of any shape, can produce it.** The
    tool's provenance field is a constant function of nothing.

    Why that is a defect and not a cosmetic one. The render's own scope paragraph
    defines the two labels as a partition — *"``in table X`` means this cell sits
    inside X while ``downstream of X`` means the walk reached it from a cell that
    does"* — so ``downstream of X`` printed on a cell that IS inside X states
    something false about that row: that it was reached from some other member.
    ``_via_label``'s docstring says the same in its own words, "ONE ROW, ONE
    CLAIM", and gives the reason: the previous render printed one label for both
    cases and review measured that false of 11 of 13 rows.

    The falsification pass that cleared this render checked
    ``'in table X' rows NOT inside X`` and found none — true, and vacuous, because
    there are no ``in table X`` rows anywhere. The other direction is the one that
    fails, and it is measured by the test below.

    The fix is one backslash in each pattern, in ``app/``. Not repaired here.
    """
    assert file_reading._RANGE_RE.match("Climate!DR242:DR1473") is not None, (
        "_RANGE_RE matches no collapsed range; the pattern is "
        f"{file_reading._RANGE_RE.pattern!r}")
    assert file_reading._COORD_RE.match("Climate!DR955") is not None, (
        "_COORD_RE matches no cell; the pattern is "
        f"{file_reading._COORD_RE.pattern!r}")
    assert file_reading._via_label("Climate!DR955", "Climate!DR242:DR1473") == (
        "in table Climate!DR242:DR1473"), (
        "DR955 is column DR, row 955 of rows 242-1473 — a member of the range it "
        "names, and the render labels it as reached from one")


def test_no_mediated_row_claims_the_relationship_it_does_not_have():
    """RED — the same defect, measured over every real mediated row.

    Thirteen mediated leaf inputs across the four headline payloads. Eleven are NOT
    members of the range they name — ``derivation.derive`` propagates the ``via``
    tag along real formula edges out of an admitted member, so ``Areas!M100``
    naming ``Areas!BJ34:BJ141`` is a cell the BJ member feeds — and ``downstream
    of`` is right for all eleven. **Two are members and are labelled ``downstream
    of`` as well**: ``Climate!DR955`` in ``Climate!DR242:DR1473`` and
    ``Climate!DO955`` in ``Climate!DO242:DO1473``, both of them LOAD's, and both of
    them PRINTED — LOAD's five mediated rows all fit inside the input budget, so
    these two false claims reach the page.

    So the label is right by accident on the eleven and wrong on the two, and the
    module cannot currently tell them apart at all.
    """
    rows = _mediated_rows()
    assert len(rows) == 13, (
        f"the headline payloads no longer carry 13 mediated rows ({len(rows)}); "
        "re-measure the counts in this docstring before trusting it")
    members = [r for r in rows if _is_member(r[1], r[2])]
    assert len(members) == 2, (
        f"expected 2 member rows among the 13, measured {len(members)}: {members}")

    wrong = [(kpi, coordinate, rng, file_reading._via_label(coordinate, rng))
             for kpi, coordinate, rng in rows
             if file_reading._via_label(coordinate, rng)
             != ("in table " if _is_member(coordinate, rng) else "downstream of ") + rng]
    assert wrong == [], (
        "mediated rows whose label contradicts their geometry:\n  "
        + "\n  ".join(map(repr, wrong)))


# ── 3. kpi_breakdown: a payload key its own output schema still refuses — OPEN ─

def test_the_kpi_breakdown_schema_admits_the_undecomposed_record():
    """RED — ``app/tool_specs/file_reading.py``, ``_KPI_BREAKDOWN_SCHEMA``.

    ``toolkit.kpi_breakdown`` publishes an ``undecomposed`` record whenever
    ``groups`` is empty, and the reason it does is written in its own comment:
    ``groups: []`` reads as "there are no contributors" when the truth is "I could
    not recognise this aggregation", and those are opposite statements to an
    engineer deciding whether overheating has drivers worth touching.

    HALF-FIXED 2026-08-30, and the remaining half is a type error rather than an
    omission. The key was added to the schema — the violation used to be::

        $.undecomposed: property is not permitted (additionalProperties is false)

    and it is gone. But two of the six declared properties do not carry the
    producer's types, so the same payload still fails validation. Measured through
    ``tool_spec.validate`` on the record below::

        $.undecomposed.blocked_at: expected string or null, got array (1 items)
        $.undecomposed.searched:   expected integer or null, got object (4 keys)

    ``kpi_breakdown._undecomposed`` emits ``blocked_at`` as a LIST of blocked-node
    records (``{coordinate, label, value, depth, reason, payload, functions,
    ranges, cells}``) and ``searched`` as an OBJECT (``{visited, max_depth,
    node_cap_hit, cut_at_max_depth}``) — both pinned by the test below, which reads
    them off the producer rather than out of this docstring.

    Validation is log-only, which is the only reason this is not an outage, and
    being harmless is not the same as being right: a validator that cries on every
    correct payload is a validator nobody reads, on the two tools whose subject is
    where a number came from.
    """
    graph, knowledge = _overheating_fixture()
    out = KB.kpi_breakdown(graph, coordinate="Verification!I40", knowledge=knowledge)
    assert not out["groups"] and "undecomposed" in out, (
        "this fixture no longer produces an empty breakdown, so it cannot "
        "demonstrate the shape the schema is missing")

    # `toolkit.kpi_breakdown`'s payload, field for field, around the real record.
    payload = {
        "note": "This KPI's formula chain reaches no populated contributor table "
                "in this workbook, so there is no breakdown to report.",
        "undecomposed": out["undecomposed"],
        "target": {"coordinate": "Verification!I40",
                   "label": "Frequency of overheating (> 25 °C)",
                   "value": 0.273972602739726, "unit": "%"},
        "normalizer": None,
        "group_count": 0,
        "totals": [],
        "method": "the KPI's own formula chain, decomposed at each aggregation it "
                  "sums over",
        "notes": out.get("notes") or [],
        "groups": [],
    }
    assert tool_spec.validate(_spec("kpi_breakdown"), payload) == [], (
        "the executor's own empty-breakdown payload does not satisfy the schema "
        "the spec advertises for it")
    # And once it is admitted it must still be REQUIRED to be absent when there is
    # something to decompose — the executor already enforces that half
    # (`if not groups and isinstance(undecomposed, dict)`), so this is here to stop
    # the schema fix being written as "anything goes".
    assert file_reading._KPI_BREAKDOWN_SCHEMA["additionalProperties"] is False, (
        "widening the schema by dropping `additionalProperties` would admit "
        "`undecomposed` and every typo alongside it")


def test_the_undecomposed_record_the_schema_must_admit_is_the_producers_shape():
    """Anti-vacuity for the test above: the payload it validates is not a shape
    invented here, and the two types in dispute are read off the producer.

    If `kpi_breakdown._undecomposed` grows a field, this goes red and the schema
    fix is known to be incomplete — rather than the schema admitting a record that
    no longer matches it.
    """
    graph, knowledge = _overheating_fixture()
    out = KB.kpi_breakdown(graph, coordinate="Verification!I40", knowledge=knowledge)
    record = out["undecomposed"]

    assert set(record) == {"reason", "message", "recognises", "blocked_at",
                           "blocked_count", "searched"}
    assert record["reason"] == "unrecognised_aggregation"
    # The two the schema types wrongly today, stated as the producer's own shapes.
    assert isinstance(record["blocked_at"], list) and record["blocked_at"], (
        "`blocked_at` is a list of blocked-node records, not a coordinate string")
    assert {"coordinate", "reason"} <= set(record["blocked_at"][0])
    assert isinstance(record["searched"], dict), (
        "`searched` is a record of how far the walk got, not a count")
    assert set(record["searched"]) == {
        "visited", "max_depth", "node_cap_hit", "cut_at_max_depth"}
    # Serialisable, because the payload is JSON on the wire before any render runs.
    json.loads(json.dumps(record))
