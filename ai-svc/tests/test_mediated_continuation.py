"""U3 — ``toolkit._mediated_continuation``: the tables it exists to name, and what it
stopped paying to learn them.

``explain_number`` answers *"where does this number come from"*, which on this
platform is not a nicety — it is the product.  When its backward walk runs out of
formula edges the payload carries a second, explicitly weaker block,
``beyond_the_formula_edges``: the collapsed tables the derivation ran into, so the
model can go on with ``trace_impact`` / ``find_levers`` instead of believing the
chain was the whole story.

TWO DEFECTS, BOTH MEASURED ON THE REAL COMPILED REFERENCE WORKBOOK
(``ai-svc/phpp-graph/build/compiled_graph.json.gz``, 589,838 nodes / 1,415,930
edges; 2026-08-30, this machine).

**1. It could not reach the tables it exists to reach.**  Its only seeds were
``chain["inputs"]``, and ``derivation._describe`` sets ``is_input = not formula and
not _is_range(coord)`` — so a collapsed range is excluded from ``inputs`` BY
CONSTRUCTION and could never be a seed, however central it was to the number.
Measured at depth 6, per KPI, before this unit::

    KPI            target             is_table nodes IN the chain      block named
    heating        Verification!I36   Areas!BJ34:BJ141, Areas!Z34:Z141  Areas!K8:N27
    load           Verification!I37   Climate!I242:I1473, + those two   8 rows, none of the 3
    overheating    Verification!I40   Areas!BJ34:BJ141, Areas!Z34:Z141  Areas!K8:N27
    PER            Verification!I55   (none)                            (block absent)

``Areas!BJ34:BJ141`` and ``Areas!Z34:Z141`` are the two halves of ``Areas!L8 =
SUMIF(BJ$34:BJ$141,N8,Z$34:Z$141)`` — the join through which the heating demand
reaches the envelope at all.  ``Areas!K8:N27`` is the range that happens to enclose
the leaf ``Areas!N8``.  The block was naming a bystander and omitting the load
path.  ``Verification!I37``'s eight rows were ``Climate!DR242:DR1473``,
``Areas!K8:N27``, ``Climate!DO242:DO1473`` and then FIVE near-identical ranges off
the single leaf ``Climate!N955`` (``N244:N1473``, ``…N955``, ``…N956``, ``…N957``,
``…N958``) — one cell's fan-out taking 5 of the 8 rows while all three of the
chain's own tables went unnamed.  After this unit, heating names
``Areas!BJ34:BJ141``, ``Areas!Z34:Z141``, ``Areas!K8:N27`` (3 rows) and load leads
with ``Climate!I242:I1473``, ``Areas!BJ34:BJ141``, ``Areas!Z34:Z141``.

**2. It paid ~72,000x for one field.**  It called
``phpp_graph_eval.collapsed_table_impact`` — a membership-aware FORWARD cone rolled
up to KPIs — and read ``enclosing_ranges`` off the result, discarding every KPI row
it had just spent that time computing.  ``enclosing_ranges`` is a one-line wrapper
over ``phpp_bridge.membership_ranges``, so the two are the same list; measured
identical on all **295** coordinates of the four KPI chains (0 mismatches).  Cost of
the one field, warm, on ``Areas!N8``: ``collapsed_table_impact`` **211.3 ms** against
``membership_ranges`` **2.9 us** (median of 1,000) — **72,859x**.

End to end, ``toolkit.explain_number`` on the real graph — ten fresh processes, the
two arms alternating, the OLD arm being HEAD's function body verbatim so that only
the function under test differs.  ``I36`` is the FIRST call in each process, which
is the cost a real user pays: the membership-aware forward cone is what builds the
index, and ``_mediated_continuation`` was where a session first paid for it.  The
remaining three are warm.  Median of 5, seconds:

    KPI                OLD      NEW      rows OLD -> NEW
    Verification!I36   5.7579   0.0285   1 -> 3   (202x)
    Verification!I37   0.4798   0.0041   8 -> 8   (117x)
    Verification!I40   0.2050   0.0033   1 -> 3   (62x)
    Verification!I55   0.0019   0.0019   0 -> 0   (no tables, no leaves — absent)

The rows are the second half of the point: ``I36`` went from naming one bystander
to naming both halves of the SUMIF and then the bystander, and ``I37``'s eight rows
went from naming none of its three tables to leading with all three.

``collapsed_table_impact`` itself is NOT changed: ``toolkit.trace_impact`` is its
other caller and reads exactly the KPI rows this one never looked at.  That is
pinned below by source hash, not by assertion in a report.

Everything here runs on a hand-built graph.  The ``FakeGraph``/``FakeKnowledge``
harness is imported from ``tests.test_derivation`` rather than copied: a second copy
could drift from what ``derivation.derive`` actually consumes, and then these tests
would be measuring a fake the producer never sees.  ``phpp.analysis.membership_index``
reads ``model.graph.nodes`` off a plain ``nx.DiGraph``, so the REAL membership
lookup runs against the miniature — nothing about the range routing is stubbed.
"""
from __future__ import annotations

import hashlib
import inspect
import re

import pytest

from app import derivation, phpp_bridge, phpp_graph_eval, tool_spec, toolkit
from app.tool_specs import file_reading
from tests.test_derivation import FakeGraph, FakeKnowledge


# ── the miniature: the reference workbook's SUMIF into the Areas table ─────────

#: The two collapsed halves of ``Areas!L8``, spelled as the real workbook spells
#: them.  Both are 1-D column ranges, so they land in the membership index's
#: ``col`` bucket exactly as they do on the real file.
TABLE_CONSTRUCTIONS = "Areas!BJ34:BJ141"
TABLE_AREAS = "Areas!Z34:Z141"
#: The 2-D range that encloses the leaf ``Areas!N8`` — the ONLY range the old
#: seeding could name, and a bystander to the number.
LEAF_RANGE = "Areas!K8:N27"


def _areas_graph(rows: int = 4) -> FakeGraph:
    """``Verification!I36`` reaching the envelope through one SUMIF.

    ``Areas!L8 = SUMIF(BJ$34:BJ$141,N8,Z$34:Z$141)``: the filter column and the
    values column are both collapsed range nodes with no predecessors of their own,
    and the per-element constructions and quantities live on the far side of them.
    ``Areas!K8:N27`` is present but referenced by nothing, which is its real
    relationship to this chain: it encloses a leaf, it does not feed the number.
    """
    nodes: dict[str, dict] = {
        "Verification!I36": {"value": 80.98774080038167, "deps": ["Verification!I35"],
                             "formula": '=IF(ISNUMBER(Heating!Q78),Heating!Q78,"")'},
        "Verification!I35": {"value": 88.7, "deps": ["Areas!L8"], "formula": "=Areas!L8"},
        "Areas!L8": {"value": 88.7,
                     "deps": ["Areas!N8", TABLE_CONSTRUCTIONS, TABLE_AREAS],
                     "formula": "=SUMIF(BJ$34:BJ$141,N8,Z$34:Z$141)"},
        "Areas!N8": {"value": 1, "formula": None, "taxonomy": "LEAF_INPUT"},
        TABLE_CONSTRUCTIONS: {"value": None, "formula": None},
        TABLE_AREAS: {"value": None, "formula": None},
        LEAF_RANGE: {"value": None, "formula": None},
    }
    for i, row in enumerate(range(34, 34 + rows)):
        nodes[f"Areas!M{row}"] = {"value": "8-External Wall - Ambient",
                                  "formula": None, "taxonomy": "LEAF_INPUT"}
        nodes[f"Areas!N{row}"] = {"value": 1, "formula": None, "taxonomy": "LEAF_INPUT"}
        nodes[f"Areas!BJ{row}"] = {"value": 8, "deps": [f"Areas!M{row}"],
                                   "formula": f'=IF(ISNUMBER(M{row}),M{row},"")'}
        nodes[f"Areas!Z{row}"] = {"value": 20.0 + i, "deps": [f"Areas!N{row}"],
                                  "formula": f'=IF(ISNUMBER(N{row}),N{row}*P{row},"")'}
    return FakeGraph(nodes)


class _Session:
    """What ``_mediated_continuation`` reads off a ``BrainSession``: ``graph``."""

    def __init__(self, graph):
        self.graph = graph


@pytest.fixture()
def areas():
    graph = _areas_graph()
    chain = derivation.derive(graph, FakeKnowledge(), "Verification!I36")
    return graph, chain


def _ranges(block: dict) -> list[str]:
    return [r["collapsed_range"] for r in block["beyond_the_formula_edges"]]


def _chain_tables(chain: dict) -> list[str]:
    return [n["coordinate"] for n in chain["nodes"] if n.get("is_table")]


# ── 1. the tables the chain STANDS ON ─────────────────────────────────────────

def test_the_block_names_the_collapsed_tables_the_chain_stands_on(areas):
    """THE HEADLINE.  Both halves of the SUMIF are named, not the bystander alone.

    On the real workbook these two are ``Areas!BJ34:BJ141`` and ``Areas!Z34:Z141``,
    and before this unit the block named neither — see the module docstring's table.
    """
    graph, chain = areas
    block = toolkit._mediated_continuation(_Session(graph), chain)

    assert TABLE_CONSTRUCTIONS in _ranges(block)
    assert TABLE_AREAS in _ranges(block)


def test_every_collapsed_table_in_the_chain_is_named(areas):
    """Not just the two this miniature happens to hold — all of them, under the cap."""
    graph, chain = areas
    block = toolkit._mediated_continuation(_Session(graph), chain)

    tables = _chain_tables(chain)
    assert tables, "the miniature must reach a collapsed range or it proves nothing"
    assert set(tables) <= set(_ranges(block))


def test_a_range_node_can_never_arrive_through_chain_inputs(areas):
    """WHY the old seeding was blind, pinned on the producer rather than described.

    ``derivation._describe`` sets ``is_input = not formula and not _is_range(coord)``.
    A chain seeded from ``inputs`` alone therefore cannot see a table no matter how
    many seeds it is given — which is why this unit adds a second seed class instead
    of raising ``_MEDIATED_SEEDS``.
    """
    _graph, chain = areas
    inputs = {n["coordinate"] for n in chain["inputs"]}

    assert inputs, "the miniature must reach a leaf input or this proves nothing"
    assert not (inputs & set(_chain_tables(chain)))
    assert all(n["is_table"] is False for n in chain["inputs"])


def test_the_old_seeding_would_still_name_only_the_bystander(areas):
    """The defect, reconstructed from the producer rather than from deleted code.

    Seeding from ``inputs`` alone — exactly what the function did until this unit —
    yields ``Areas!K8:N27``, a range that encloses the leaf ``Areas!N8`` and feeds
    the number through nothing.  It yields neither half of the SUMIF.
    """
    graph, chain = areas
    old = []
    for leaf in [n["coordinate"] for n in chain["inputs"]][:toolkit._MEDIATED_SEEDS]:
        old += phpp_bridge.membership_ranges(graph, leaf)

    assert LEAF_RANGE in old
    assert TABLE_CONSTRUCTIONS not in old
    assert TABLE_AREAS not in old


def test_a_table_row_names_the_table_in_both_fields(areas):
    """The honest encoding in a row of two strings: the chain's leaf IS the table.

    ``file_reading`` renders the pair as ``X  sits inside  X``.  Saying it better on
    the page needs a third field on a schema owned by another unit — the hand-off at
    the foot of this file.  What must never happen is the alternative that reads
    well and is false: naming the cell that REFERENCES the range as sitting inside
    it.  ``Areas!L8`` does not sit inside ``Areas!Z34:Z141``.
    """
    graph, chain = areas
    rows = toolkit._mediated_continuation(_Session(graph), chain)["beyond_the_formula_edges"]
    tables = set(_chain_tables(chain))

    table_rows = [r for r in rows if r["collapsed_range"] in tables]
    assert table_rows
    for row in table_rows:
        assert row["leaf"] == row["collapsed_range"]
    assert "Areas!L8" not in {r["leaf"] for r in rows}


def test_the_tables_are_listed_before_any_leaf_range(areas):
    """Order is a claim-strength order, not an accident.

    A range node in the chain was reached by a REAL formula edge — a collapsed range
    is a predecessor in the compiled DAG.  A leaf's enclosing range is one membership
    hop further out, and the walk never traversed it.  Under an 8-row cap the
    stronger claim goes first.
    """
    graph, chain = areas
    rows = _ranges(toolkit._mediated_continuation(_Session(graph), chain))
    tables = set(_chain_tables(chain))

    positions = [i for i, r in enumerate(rows) if r in tables]
    assert positions == list(range(len(positions)))
    assert LEAF_RANGE in rows and rows.index(LEAF_RANGE) > max(positions)


def test_the_row_cap_cannot_evict_a_chain_table():
    """A leaf sitting in many ranges must not push the chain's own tables off.

    Measured motive: on the real ``Verification!I37`` the single leaf
    ``Climate!N955`` resolves to five near-identical ranges (``Climate!N244:N1473``,
    ``…N955``, ``…N956``, ``…N957``, ``…N958``), which filled 5 of the 8 rows with
    one cell's fan-out.
    """
    graph = _areas_graph()
    # Nine ranges enclosing the leaf Areas!N8, each a distinct 2-D block.
    for last in range(20, 29):
        graph.nodes[f"Areas!K8:N{last}"] = {"value": None, "formula": None}
        graph.graph.add_node(f"Areas!K8:N{last}")
    chain = derivation.derive(graph, FakeKnowledge(), "Verification!I36")

    rows = _ranges(toolkit._mediated_continuation(_Session(graph), chain))
    assert len(rows) == toolkit._MEDIATED_ROWS
    assert set(_chain_tables(chain)) <= set(rows)


def test_a_table_already_named_is_not_repeated_by_a_leaf():
    """One range, one row — across BOTH seed classes, not within each.

    ``Areas!Z34:Z141`` is a chain table AND encloses the mediated leaf ``Areas!Z35``
    that ``derive`` admitted from it, so the two seed classes collide here.
    """
    graph = _areas_graph()
    chain = derivation.derive(graph, FakeKnowledge(), "Verification!I36")
    # Force the collision: a leaf that really does sit inside a chain table.
    chain["inputs"] = [{"coordinate": "Areas!Z35"}] + list(chain["inputs"])

    rows = _ranges(toolkit._mediated_continuation(_Session(graph), chain))
    assert TABLE_AREAS in phpp_bridge.membership_ranges(graph, "Areas!Z35")
    assert rows.count(TABLE_AREAS) == 1


def test_duplicate_table_nodes_are_named_once(areas):
    """``chain["nodes"]`` is deduplicated by ``derive`` — this pins it anyway.

    A range reached at two depths must not print twice; the dedup is on the RANGE,
    which is what the row is about.
    """
    graph, chain = areas
    chain["nodes"] = list(chain["nodes"]) + [n for n in chain["nodes"] if n.get("is_table")]

    rows = _ranges(toolkit._mediated_continuation(_Session(graph), chain))
    assert len(rows) == len(set(rows))


def test_the_leaf_seed_cap_still_bounds_the_leaves_probed(monkeypatch):
    """``_MEDIATED_SEEDS`` still caps the LEAVES, and only the leaves.

    It stopped being a cost cap when the 211 ms call went away; it is now a
    payload-shape cap, and the chain's own tables are not counted against it.
    """
    graph = _areas_graph()
    chain = derivation.derive(graph, FakeKnowledge(), "Verification!I36")
    chain["inputs"] = [{"coordinate": f"Areas!N{i}"} for i in range(9, 40)]
    asked: list[str] = []

    real = phpp_bridge.membership_ranges
    monkeypatch.setattr(phpp_bridge, "membership_ranges",
                        lambda g, c: (asked.append(c), real(g, c))[1])
    toolkit._mediated_continuation(_Session(graph), chain)

    assert len(asked) <= toolkit._MEDIATED_SEEDS


def test_nothing_to_say_returns_an_absent_block():
    """No tables and no leaves -> the KEY is absent, not an empty list.

    Measured on the real workbook: ``Verification!I55`` (PER) reaches no collapsed
    table and no leaf input at depth 6, and its payload carries no block at all.
    """
    graph = _areas_graph()
    assert toolkit._mediated_continuation(
        _Session(graph), {"nodes": [], "inputs": []}) == {}
    assert toolkit._mediated_continuation(_Session(graph), {}) == {}


def test_the_chain_tables_survive_without_a_graph():
    """A session with no compiled graph still names the chain's own tables.

    They are read off the chain, not computed, so the block degrades to its stronger
    half instead of vanishing.  Before this unit a missing graph meant no block.
    """
    chain = {"nodes": [{"coordinate": TABLE_AREAS, "is_table": True}],
             "inputs": [{"coordinate": "Areas!N8"}]}

    block = toolkit._mediated_continuation(_Session(None), chain)
    assert _ranges(block) == [TABLE_AREAS]


def test_a_membership_failure_is_silence_not_an_error(areas, monkeypatch):
    """A routing failure costs the leaf rows, never the answer."""
    graph, chain = areas

    def boom(_g, _c):
        raise RuntimeError("no brain")

    monkeypatch.setattr(phpp_bridge, "membership_ranges", boom)
    block = toolkit._mediated_continuation(_Session(graph), chain)

    assert set(_ranges(block)) == set(_chain_tables(chain))


# ── 2. the cost: which function is called, and which is left exactly alone ─────

def test_the_continuation_no_longer_calls_collapsed_table_impact(areas, monkeypatch):
    """The 211 ms call is gone from this path — asserted, not timed.

    A wall-clock assertion would be flaky on a shared machine; the measured seconds
    are in the module docstring with their command.  What is deterministic is that
    the expensive function is not reached at all, so this is what the suite pins.
    """
    graph, chain = areas
    called: list[str] = []
    monkeypatch.setattr(phpp_graph_eval, "collapsed_table_impact",
                        lambda *a, **k: called.append(a) or {"enclosing_ranges": []})

    block = toolkit._mediated_continuation(_Session(graph), chain)

    assert called == []
    assert _ranges(block), "and it still answers"


def test_the_continuation_asks_the_graph_once_per_leaf(areas, monkeypatch):
    """One 2.9 us lookup per leaf, and nothing else — the shape behind the timing."""
    graph, chain = areas
    asked: list[str] = []
    real = phpp_bridge.membership_ranges
    monkeypatch.setattr(phpp_bridge, "membership_ranges",
                        lambda g, c: (asked.append(c), real(g, c))[1])

    toolkit._mediated_continuation(_Session(graph), chain)

    leaves = [n["coordinate"] for n in chain["inputs"]][:toolkit._MEDIATED_SEEDS]
    assert asked == leaves


def test_enclosing_ranges_is_membership_ranges_verbatim(areas):
    """The equivalence the swap rests on, exercised rather than asserted in prose.

    ``phpp_graph_eval.enclosing_ranges`` returns
    ``phpp_bridge.membership_ranges(graph, coordinate)`` and nothing else, and
    ``collapsed_table_impact`` puts that same list under ``enclosing_ranges``.
    Measured on the real workbook: identical on all 295 coordinates of the four KPI
    chains, 0 mismatches.
    """
    graph, chain = areas
    session = _Session(graph)
    coords = sorted({n["coordinate"] for n in chain["nodes"]}
                    | {n["coordinate"] for n in chain["inputs"]})

    for coord in coords:
        assert (phpp_graph_eval.collapsed_table_impact(session, coord).get("enclosing_ranges")
                == phpp_bridge.membership_ranges(graph, coord)), coord
    assert LEAF_RANGE in phpp_bridge.membership_ranges(graph, "Areas!N8"), \
        "the miniature must exercise a non-empty membership or this proves nothing"


#: ``inspect.getsource`` of the two functions this unit deliberately did NOT touch,
#: sha256 of the newline-normalised text.  ``collapsed_table_impact`` is a shipped
#: tool path reached by ``toolkit.trace_impact``, which reads the KPI rows
#: ``_mediated_continuation`` never looked at.  Re-measure the 295-coordinate
#: equivalence above before re-pinning either of these.
_UNTOUCHED = {
    "collapsed_table_impact":
        "71f06e64e3f317d4c58e38c9508fd37f237d69072601ee910655a2f8c09377a7",
    "enclosing_ranges":
        "0324d0ed06350213f313ca3de33dd23a26c00a9afecb14c580fe84cd7ec4e14a",
}


@pytest.mark.parametrize("name", sorted(_UNTOUCHED))
def test_the_function_this_unit_stopped_calling_is_byte_identical(name):
    src = inspect.getsource(getattr(phpp_graph_eval, name))
    assert hashlib.sha256(src.encode()).hexdigest() == _UNTOUCHED[name], (
        f"phpp_graph_eval.{name} changed. U3 swapped `_mediated_continuation` off "
        f"`collapsed_table_impact` on the measured grounds that `enclosing_ranges` "
        f"IS `membership_ranges`; if that is no longer true the swap is no longer "
        f"sound. Re-run the equivalence, then update the hash.")


def test_trace_impact_is_the_one_remaining_caller():
    """Deny-by-enumeration is how routes came to be unguarded — so enumerate.

    Exactly one call site of ``collapsed_table_impact`` is left under ``app/``, and
    it is inside ``toolkit.trace_impact``.  A second one appearing is either a
    re-introduction of the cost this unit removed or a new caller that has to make
    its own case.
    """
    src = inspect.getsource(toolkit)
    call_lines = [ln.strip() for ln in src.splitlines()
                  if re.search(r"(?<!def )collapsed_table_impact\s*\(", ln)]

    assert call_lines == ["esc = phpp_graph_eval.collapsed_table_impact(session, seed)"]
    assert call_lines[0] in inspect.getsource(toolkit.trace_impact)


def test_trace_impact_still_reads_the_kpi_rows_this_one_never_did():
    """The reason ``collapsed_table_impact`` must keep computing them.

    ``_mediated_continuation`` read one field off that result and threw the KPI
    rollup away.  ``trace_impact`` is the caller the rollup exists for, so it is the
    caller that keeps it.
    """
    src = inspect.getsource(toolkit.trace_impact)

    assert 'esc.get("kpis")' in src
    assert '"reached_via": row.get("reached_via")' in src
    # And this one calls nothing of the sort — the docstring names it, the code
    # does not, so the check is on call syntax rather than on the word.
    assert not re.search(r"collapsed_table_impact\s*\(",
                         inspect.getsource(toolkit._mediated_continuation))


# ── 3. the declared contract, and the one thing it cannot yet say ─────────────

def _payload(block: dict) -> dict:
    """A minimal conforming ``explain_number`` payload carrying ``block``."""
    return {"target": "Verification!I36", "value": 80.9877408, "label": None,
            "formula": None, "chain": [], "inputs": [],
            "stats": {"node_count": 1, "edge_count": 0, "depth_reached": 0,
                      "input_count": 0, "depth_limit": 6},
            "truncated": [], **block}


def test_the_block_conforms_to_the_declared_output_schema(areas):
    """The row shape is the one ``explain_number`` advertises, on real rows.

    Validation is log-only in production, so a violation here would be a warning on
    every mediated call rather than a failure — invisible unless a test looks.
    """
    graph, chain = areas
    tool_spec.load_specs()
    block = toolkit._mediated_continuation(_Session(graph), chain)

    assert tool_spec.validate(tool_spec.get("explain_number"), _payload(block)) == []


def test_the_render_puts_the_chain_table_on_the_page(areas):
    """A payload field the render drops is a field the model never sees."""
    graph, chain = areas
    tool_spec.load_specs()
    block = toolkit._mediated_continuation(_Session(graph), chain)

    page = tool_spec.get("explain_number").render({"coordinate": "Verification!I36"},
                                                  _payload(block))
    assert TABLE_CONSTRUCTIONS in page
    assert TABLE_AREAS in page
    assert "beyond the formula edges" in page


def test_the_note_survives_the_render_cap(areas):
    """``file_reading`` clips ``beyond_note`` at ``_NOTE_CHARS``; a clipped note is
    a sentence that stops mid-word, and this one explains the ``X sits inside X``
    row shape — the half most likely to be cut is the half that needs saying."""
    graph, chain = areas
    note = toolkit._mediated_continuation(_Session(graph), chain)["beyond_note"]

    assert len(note) <= file_reading._NOTE_CHARS
    assert note.rstrip().endswith(".")


def test_the_row_cannot_yet_say_which_of_the_two_classes_it_is():
    """HAND-OFF.  ``X  sits inside  X`` is tautological on the page.

    The row is ``{leaf, collapsed_range}`` under ``additionalProperties: False`` in
    ``app/tool_specs/file_reading.py``, which belongs to another unit.  The fix is
    one property plus one branch in the render::

        "in_chain": {"type": "boolean"},   # deliberately NOT required: absence
                                           # means the leaf-membership class, which
                                           # is what every row meant before U3

    and a render that prints ``is the chain's own collapsed table`` for a row with
    ``in_chain: true`` instead of repeating the coordinate.  This test asserts the
    DEFECT and is INVERTED — not deleted — when the schema is widened.
    """
    item = file_reading._EXPLAIN_NUMBER_SCHEMA["properties"][
        "beyond_the_formula_edges"]["items"]
    tool_spec.load_specs()

    assert item["additionalProperties"] is False
    assert set(item["properties"]) == {"leaf", "collapsed_range"}, \
        "the row shape was widened — invert this test and drop the hand-off"
    assert tool_spec.validate(
        tool_spec.get("explain_number"),
        _payload({"beyond_the_formula_edges": [
            {"leaf": TABLE_AREAS, "collapsed_range": TABLE_AREAS, "in_chain": True}],
            "beyond_note": "x"})) == [
        "$.beyond_the_formula_edges[0].in_chain: property is not permitted "
        "(additionalProperties is false)",
    ]
