"""Graph reasoning: derivation chains, lever discovery, dormant-term detection.

Everything here runs on a hand-built graph rather than a real workbook: the
reference PHPP file takes minutes to compile and several more to recalculate, and
none of that is needed to pin the reasoning down.
"""
from __future__ import annotations

import networkx as nx
import pytest

from app import derivation


class FakeGraph:
    """The attributes ``derivation`` actually consumes from a GraphModel.

    ``named_ranges`` is optional and defaults to ``{}`` — the same shape
    ``phpp.analysis.active_catalogue_row`` reads through
    ``getattr(model, "named_ranges", None) or {}``.  It exists so a catalogue can
    be reproduced here without a real workbook; every pre-existing caller
    constructs ``FakeGraph(nodes)`` and is unaffected.
    """

    def __init__(self, nodes: dict[str, dict],
                 named_ranges: dict[str, str] | None = None):
        self.nodes = nodes
        self.named_ranges = named_ranges or {}
        self.graph = nx.DiGraph()
        for coord, node in nodes.items():
            self.graph.add_node(coord)
            node.setdefault("id", coord)
            sheet, _, cell = coord.partition("!")
            node.setdefault("sheet", sheet)
            node.setdefault("cell", cell)
        for coord, node in nodes.items():
            for dep in node.get("deps", ()):
                self.graph.add_edge(dep, coord)
        for coord in nodes:
            nodes[coord].setdefault("in_degree", self.graph.in_degree(coord))
            nodes[coord].setdefault("out_degree", self.graph.out_degree(coord))


class FakeKnowledge:
    def __init__(self, labels: dict[str, str] | None = None,
                 named_ranges: dict[str, str] | None = None):
        self.labels = labels or {}
        self.named_ranges = named_ranges or {}


# ── guard parsing ──────────────────────────────────────────────────────────────

def test_guard_of_extracts_outermost_condition():
    f = '=IF(OR($M$8=0,M19=0,M23=0,$M$22=0),"",$M$22/$M$8*M23*M19/(1+M20/M19))'
    assert derivation._guard_of(f) == "OR($M$8=0,M19=0,M23=0,$M$22=0)"


def test_guard_of_ignores_commas_inside_strings_and_nested_calls():
    assert derivation._guard_of('=IF(AND(A1>0,B1>0),SUM(C1,D1),"")') == "AND(A1>0,B1>0)"
    assert derivation._guard_of('=IF(A1="a,b",1,2)') == 'A1="a,b"'


def test_guard_of_returns_none_for_non_if_formulas():
    assert derivation._guard_of("=A1*2") is None
    assert derivation._guard_of("") is None
    assert derivation._guard_of(None) is None


def test_cells_in_resolves_sheet_prefixes_and_absolute_refs():
    guard = "OR($M$8=0,easyPH!Q168=0,'Annual heating'!G25=0)"
    assert derivation._cells_in(guard, "Ventilation") == [
        "Ventilation!M8", "easyPH!Q168", "Annual heating!G25",
    ]


def test_cells_in_ignores_cell_like_text_inside_strings():
    assert derivation._cells_in('A1="B2"', "S") == ["S!A1"]


def test_cells_in_keeps_multi_letter_columns_whole():
    """A bare AF250 is column AF, not sheet "A" cell F250."""
    assert derivation._cells_in("AND(ISNUMBER(AF250),AB11>0)", "Cooling units") == [
        "Cooling units!AF250", "Cooling units!AB11",
    ]


@pytest.mark.parametrize("value,expected", [
    (0, True), (0.0, True), (None, True), ("", True),
    (0.5, False), (False, False), (True, False), ("x", False),
])
def test_is_off_treats_blank_and_zero_as_switched_off(value, expected):
    assert derivation._is_off(value) is expected


# ── dormant terms ──────────────────────────────────────────────────────────────

def _ventilation_graph():
    """The reference workbook's infiltration block, reduced to what matters.

    ``M22`` (net air volume) is 0, so ``M27``'s guard fires and the infiltration
    term is blank — even though ``M23`` (n50) holds a perfectly good 0.6.
    """
    return FakeGraph({
        "easyPH!Q167": {"value": None, "formula": None, "taxonomy": "LEAF_INPUT"},
        "easyPH!Q168": {"value": 0.6, "formula": None, "taxonomy": "LEAF_INPUT"},
        "Ventilation!M8": {"value": 0, "formula": None, "taxonomy": "LEAF_INPUT"},
        "Ventilation!M19": {"value": 1.0, "formula": None, "taxonomy": "LEAF_INPUT"},
        "Ventilation!M22": {
            "value": 0, "deps": ["easyPH!Q167", "Ventilation!M8"],
            "formula": '=IF(easyPH!Q167="",M8,easyPH!Q167)',
            "named_range": "Vn50",
        },
        "Ventilation!M23": {
            "value": 0.6, "deps": ["easyPH!Q168"],
            "formula": '=IF(easyPH!Q168="","",easyPH!Q168)',
            "named_range": "n50",
        },
        "Ventilation!M27": {
            "value": None,
            "deps": ["Ventilation!M8", "Ventilation!M19", "Ventilation!M22",
                     "Ventilation!M23"],
            "formula": '=IF(OR($M$8=0,M19=0,M23=0,$M$22=0),"",$M$22/$M$8*M23*M19)',
        },
        "Verification!I36": {"value": 57.5, "deps": ["Ventilation!M27"],
                             "formula": "=Ventilation!M27*2"},
    })


def test_dormant_terms_finds_the_switched_off_infiltration_term():
    g = _ventilation_graph()
    k = FakeKnowledge({"Ventilation!M27": "nV,Rest", "Ventilation!M22": "Vn50"})

    terms = derivation.dormant_terms(g, k, ["Verification!I36"])

    assert [t["coordinate"] for t in terms] == ["Ventilation!M27"]
    term = terms[0]
    assert term["label"] == "nV,Rest"
    assert term["condition"] == "OR($M$8=0,M19=0,M23=0,$M$22=0)"
    culprits = {c["coordinate"]: c for c in term["switched_off_by"]}
    assert set(culprits) == {"Ventilation!M8", "Ventilation!M22"}
    assert culprits["Ventilation!M22"]["label"] == "Vn50"
    assert term["feeds"] == ["Verification!I36"]
    assert term["distance_to_kpi"] == 1


def test_dormant_terms_puts_a_blank_named_field_above_a_nearer_unnamed_flag():
    """A named field left empty is a data-entry finding; an unnamed flag is not."""
    nodes = {
        "S!F1": {"value": 0, "formula": None, "named_range": "SomeField"},
        "S!Z1": {"value": None, "formula": None},
        "S!FAR": {"value": None, "deps": ["S!F1"], "formula": '=IF(F1=0,"",F1)'},
        "S!NEAR": {"value": None, "deps": ["S!Z1"], "formula": '=IF(Z1="","",Z1)'},
        "S!MID": {"value": 1.0, "deps": ["S!FAR"], "formula": "=FAR"},
        "S!T1": {"value": 1.0, "deps": ["S!NEAR", "S!MID"], "formula": "=NEAR+MID"},
    }
    terms = derivation.dormant_terms(FakeGraph(nodes), FakeKnowledge(), ["S!T1"])
    assert [t["coordinate"] for t in terms] == ["S!FAR", "S!NEAR"]
    assert [t["blocks_named_input"] for t in terms] == [True, False]


def test_dormant_terms_does_not_blame_a_healthy_guard_operand():
    """n50 is 0.6 and must not be reported as the cause of anything."""
    terms = derivation.dormant_terms(_ventilation_graph(), FakeKnowledge(),
                                     ["Verification!I36"])
    blamed = {c["coordinate"] for t in terms for c in t["switched_off_by"]}
    assert "Ventilation!M23" not in blamed


def test_dormant_terms_ignores_blank_cells_that_are_not_guarded():
    g = FakeGraph({
        "S!A1": {"value": None, "formula": None, "taxonomy": "LEAF_INPUT"},
        "S!B1": {"value": None, "deps": ["S!A1"], "formula": "=A1*2"},
        "S!C1": {"value": 1.0, "deps": ["S!B1"], "formula": "=B1+1"},
    })
    assert derivation.dormant_terms(g, FakeKnowledge(), ["S!C1"]) == []


def test_dormant_terms_ignores_terms_outside_the_kpi_cone():
    g = _ventilation_graph()
    assert derivation.dormant_terms(g, FakeKnowledge(), ["easyPH!Q168"]) == []


def test_dormant_terms_is_empty_without_a_graph_or_targets():
    assert derivation.dormant_terms(None, None, ["S!A1"]) == []
    assert derivation.dormant_terms(_ventilation_graph(), None, []) == []


def test_dormant_terms_breaks_distance_ties_by_reach_and_honours_the_limit():
    # One term per sheet, so none of them collapse into a family.
    nodes = {"S!T1": {"value": 1.0, "formula": "=1", "deps": []}}
    for i in range(4):
        nodes[f"S{i}!G1"] = {"value": 0, "formula": None, "taxonomy": "LEAF_INPUT"}
        nodes[f"S{i}!D1"] = {"value": None, "deps": [f"S{i}!G1"],
                             "formula": '=IF(G1=0,"",G1*2)'}
        # each dormant cell feeds a different number of sinks -> different reach
        for j in range(i + 1):
            nodes[f"S!X{i}_{j}"] = {"value": None, "deps": [f"S{i}!D1"], "formula": "=1"}
            nodes["S!T1"]["deps"].append(f"S!X{i}_{j}")

    terms = derivation.dormant_terms(FakeGraph(nodes), FakeKnowledge(), ["S!T1"], limit=2)
    assert [t["coordinate"] for t in terms] == ["S3!D1", "S2!D1"]


def test_dormant_terms_puts_the_nearest_kpi_term_first():
    """A popular cell far upstream must not outrank one wired into the KPI."""
    nodes = {
        "S!G1": {"value": 0, "formula": None, "taxonomy": "LEAF_INPUT"},
        "Far!F1": {"value": None, "deps": ["S!G1"], "formula": '=IF(S!G1=0,"",S!G1)'},
        "Near!N1": {"value": None, "deps": ["S!G1"], "formula": '=IF(S!G1=0,"",S!G1*2)'},
        "S!M1": {"value": 1.0, "deps": ["Far!F1"], "formula": "=Far!F1+1"},
        "S!T1": {"value": 1.0, "deps": ["Near!N1", "S!M1"], "formula": "=Near!N1+M1"},
    }
    for i in range(5):  # give the distant term a much larger out-degree
        nodes[f"S!W{i}"] = {"value": 1.0, "deps": ["Far!F1"], "formula": "=Far!F1"}

    terms = derivation.dormant_terms(FakeGraph(nodes), FakeKnowledge(), ["S!T1"])
    assert [t["coordinate"] for t in terms] == ["Near!N1", "Far!F1"]


def test_dormant_terms_collapses_a_repeated_row_family():
    """A tabulated block must not crowd out the one distinct term behind it."""
    nodes = {"S!T1": {"value": 1.0, "formula": "=1", "deps": []}}
    for row in range(20, 26):  # six identical rows of an unused PER-style block
        nodes[f"S!G{row}"] = {"value": None, "formula": None, "taxonomy": "LEAF_INPUT"}
        nodes[f"S!X{row}"] = {"value": None, "deps": [f"S!G{row}"],
                              "formula": f'=IF(G{row}="","",G{row}*2)'}
        nodes["S!T1"]["deps"].append(f"S!X{row}")
    nodes["S!Z9"] = {"value": 0, "formula": None, "taxonomy": "LEAF_INPUT"}
    nodes["S!Y9"] = {"value": None, "deps": ["S!Z9"], "formula": '=IF(Z9=0,"",Z9)'}
    nodes["S!T1"]["deps"].append("S!Y9")

    terms = derivation.dormant_terms(FakeGraph(nodes), FakeKnowledge(), ["S!T1"])

    assert [t["coordinate"] for t in terms] == ["S!X20", "S!Y9"]
    # Reported in full — truncating for readability is the caller's job.
    assert terms[0]["similar_terms"] == [f"S!X{r}" for r in range(21, 26)]
    assert terms[1]["similar_terms"] == []


def test_dormant_terms_collapses_a_row_disabled_by_one_shared_switch():
    """One blank switch disabling a whole row is a single finding, not eight."""
    nodes = {"S!SW1": {"value": None, "formula": None, "named_range": "Design"},
             "S!T1": {"value": 1.0, "formula": "=1", "deps": []}}
    for col in "JKLMN":
        nodes[f"S!{col}52"] = {"value": None, "deps": ["S!SW1"],
                               "formula": '=IF(SW1="","",SW1)'}
        nodes["S!T1"]["deps"].append(f"S!{col}52")

    terms = derivation.dormant_terms(FakeGraph(nodes), FakeKnowledge(), ["S!T1"])
    assert len(terms) == 1
    assert terms[0]["similar_terms"] == ["S!K52", "S!L52", "S!M52", "S!N52"]


# ── inert levers ───────────────────────────────────────────────────────────────

def test_blocked_by_dormant_proves_n50_cannot_move_the_kpi():
    """Every route from n50 to I36 runs through the dormant infiltration term."""
    g = _ventilation_graph()
    blocked = derivation.blocked_by_dormant(g, "Verification!I36", ["Ventilation!M27"])
    assert {"Ventilation!M23", "easyPH!Q168"} <= blocked


def test_blocked_by_dormant_spares_cells_with_a_live_route():
    """M8 also feeds M22 directly, so it is not blocked by M27 alone."""
    g = _ventilation_graph()
    g.graph.add_edge("Ventilation!M8", "Verification!I36")
    blocked = derivation.blocked_by_dormant(g, "Verification!I36", ["Ventilation!M27"])
    assert "Ventilation!M8" not in blocked


def test_blocked_by_dormant_claims_nothing_without_dormant_terms():
    g = _ventilation_graph()
    assert derivation.blocked_by_dormant(g, "Verification!I36", []) == set()
    assert derivation.blocked_by_dormant(g, "S!ZZ99", ["Ventilation!M27"]) == set()


# ── derivation chains ──────────────────────────────────────────────────────────

def test_derive_layers_the_chain_by_causal_distance():
    g = _ventilation_graph()
    chain = derivation.derive(g, FakeKnowledge(), "Verification!I36", max_depth=3)

    assert chain["found"] is True
    assert [n["coordinate"] for n in chain["layers"][0]] == ["Verification!I36"]
    assert [n["coordinate"] for n in chain["layers"][1]] == ["Ventilation!M27"]
    assert chain["stats"]["depth_reached"] == 3


def test_derive_reports_a_missing_target_instead_of_guessing():
    chain = derivation.derive(_ventilation_graph(), FakeKnowledge(), "S!ZZ99")
    assert chain["found"] is False
    assert "not in graph" in chain["reason"]


def test_narrate_marks_inputs_and_keeps_causal_order():
    g = _ventilation_graph()
    lines = derivation.narrate(derivation.derive(g, FakeKnowledge(), "Verification!I36"))
    assert lines[0].startswith("Verification!I36")
    assert any("[input]" in ln for ln in lines)


# ── levers ─────────────────────────────────────────────────────────────────────

def test_levers_for_reports_named_fields_even_when_they_hold_formulas():
    """PHPP mirrors its entry sheet, so a named input often carries a formula."""
    levers = derivation.levers_for(_ventilation_graph(), FakeKnowledge(),
                                   "Verification!I36")
    by_coord = {lv["coordinate"]: lv for lv in levers}
    assert by_coord["Ventilation!M23"]["kind"] == "field"
    assert by_coord["Ventilation!M23"]["distance"] == 2


def test_levers_for_ranks_by_causal_proximity_not_popularity():
    levers = derivation.levers_for(_ventilation_graph(), FakeKnowledge(),
                                   "Verification!I36")
    distances = [lv["distance"] for lv in levers]
    assert distances == sorted(distances)


def test_levers_for_returns_nothing_for_an_unknown_target():
    assert derivation.levers_for(_ventilation_graph(), FakeKnowledge(), "S!ZZ99") == []


# ── collapsed ranges: the walk opens them, and labels every step it inferred ───
#
# THE DEFECT THIS SECTION KEEPS FIXED.  Until 2026-08-30 ``derive`` discarded every
# range node ("a table node is a leaf by construction"), and range nodes have ZERO
# predecessors in the compiled DAG — the compiler collapses any reference wider
# than 40 cells into one.  So the walk dead-ended at the table boundary, which is
# where the envelope inputs live, and ``explain_number`` answered *"why is the
# heating demand 80.99 kWh/(m²a)?"* with a heat-capacity constant, a stray
# multiplier and the treated floor area.  The figure was exact and engine-derived;
# the sentence about where it came from was false, which is the more expensive of
# the two errors because an engineer acts on it.
#
# Measured on the real compiled reference workbook
# (``ai-svc/phpp-graph/build/compiled_graph.json.gz``, 589,838 nodes / 1,415,930
# edges, 2026-08-30, this machine) — the numbers the miniature below encodes:
#
#     Verification!I36 is fed through  Areas!L8 = SUMIF(BJ$34:BJ$141,N8,Z$34:Z$141)
#     Areas!BJ34:BJ141   108 cells, 107 in the graph, catalogue_prune -> None
#     Areas!Z34:Z141     108 cells, 107 in the graph, catalogue_prune -> None
#     Climate!I242:I1473 1,232 cells,                 catalogue_prune -> ["Climate!I955"]
#
#     KPI          depth   before                  after
#     heating  I36   6     45 nodes,  3 inputs     57 nodes,  3 inputs, 12 mediated cells
#     heating  I36   7     93 nodes,  3 inputs     93 nodes, 15 inputs, 12 mediated INPUTS
#     load     I37   6     74 nodes,  2 inputs     88 nodes,  7 inputs,  5 mediated inputs
#     overheat I40   6     84 nodes, 20 inputs    108 nodes, 32 inputs, 12 mediated inputs
#     PER      I55   6     82 nodes,  0 inputs     82 nodes — unchanged, reaches no table
#
# The mediated inputs on ``Verification!I36`` are ``Areas!M100`` ("Roof_060_H" ->
# "10-Roof/Ceiling - Ambient", the construction assigned to that element) and
# ``Areas!N100`` (its quantity) — envelope inputs, which is the claim this unit
# exists to make true.  They sit at depth 7 on the real file because the collapsed
# ranges sit at depth 6 (``analysis.reverse_cone`` + ``_cone_depths``, uncapped),
# and the miniature below is shallower so that the SHAPE, not the file's arm
# length, is what these assertions depend on.

def _areas_graph(rows: int = 4, *, sheet_rows=None) -> FakeGraph:
    """The reference workbook's SUMIF into the Areas table, reduced to what matters.

    ``Areas!L8`` sums the areas column ``Z34:Z141`` filtered by the construction
    column ``BJ34:BJ141``; both are collapsed range nodes with no predecessors, and
    the per-element areas and constructions are on the far side of them.
    """
    span = sheet_rows if sheet_rows is not None else range(34, 34 + rows)
    nodes: dict[str, dict] = {
        "Verification!I36": {"value": 80.98774080038167, "deps": ["Verification!I35"],
                             "formula": '=IF(ISNUMBER(Heating!Q78),Heating!Q78,"")'},
        "Verification!I35": {"value": 88.7, "deps": ["Areas!L8"], "formula": "=Areas!L8"},
        "Areas!L8": {"value": 88.7,
                     "deps": ["Areas!N8", "Areas!BJ34:BJ141", "Areas!Z34:Z141"],
                     "formula": "=SUMIF(BJ$34:BJ$141,N8,Z$34:Z$141)"},
        "Areas!N8": {"value": 1, "formula": None, "taxonomy": "LEAF_INPUT"},
        "Areas!BJ34:BJ141": {"value": None, "formula": None},
        "Areas!Z34:Z141": {"value": None, "formula": None},
    }
    for i, row in enumerate(span):
        nodes[f"Areas!M{row}"] = {"value": "8-External Wall - Ambient",
                                  "formula": None, "taxonomy": "LEAF_INPUT"}
        nodes[f"Areas!N{row}"] = {"value": 1, "formula": None, "taxonomy": "LEAF_INPUT"}
        nodes[f"Areas!BJ{row}"] = {"value": 8, "deps": [f"Areas!M{row}"],
                                   "formula": f'=IF(ISNUMBER(M{row}),M{row},"")'}
        nodes[f"Areas!Z{row}"] = {"value": 20.0 + i, "deps": [f"Areas!N{row}"],
                                  "formula": f'=IF(ISNUMBER(N{row}),N{row}*P{row},"")'}
    return FakeGraph(nodes)


def _mediated(chain: dict) -> list[dict]:
    return [n for n in chain["nodes"] if n.get("via") == "table"]


def test_derive_walks_into_a_collapsed_range_instead_of_dead_ending_on_it():
    """The headline: an envelope input is reachable at all.

    Before this unit the same call returned the target, ``I35``, ``L8``, the two
    range nodes and ``Areas!N8`` — and not one cell of the table the number is a
    sum of.
    """
    chain = derivation.derive(_areas_graph(), FakeKnowledge(), "Verification!I36")

    reached = {n["coordinate"] for n in chain["nodes"]}
    assert "Areas!Z34" in reached and "Areas!BJ34" in reached
    inputs = {n["coordinate"] for n in chain["inputs"]}
    assert "Areas!N34" in inputs, "the per-element area never reached the inputs"
    assert "Areas!M34" in inputs, "the per-element construction never reached them"


def test_the_old_walk_reaches_none_of_that_and_this_is_what_changed():
    """``table_layer_cap=0`` is the pre-2026-08-30 walk, kept callable so the
    before/after is an assertion rather than a claim in a commit message."""
    old = derivation.derive(_areas_graph(), FakeKnowledge(), "Verification!I36",
                            table_layer_cap=0)

    assert {n["coordinate"] for n in old["inputs"]} == {"Areas!N8"}
    assert old["ranges_opened"] == []
    assert not _mediated(old)


def test_every_node_admitted_through_a_table_is_tagged_and_names_its_table():
    """THE POINT OF THE UNIT. Materialising the 6,109,910 membership edges was
    rejected because it would make an inference indistinguishable from a formula
    edge; admitting a member untagged would reintroduce exactly that."""
    chain = derivation.derive(_areas_graph(), FakeKnowledge(), "Verification!I36")

    tagged = {n["coordinate"]: n for n in _mediated(chain)}
    assert tagged, "nothing was admitted through a table at all"
    for coord, node in tagged.items():
        assert node["via"] == "table", coord
        assert node["via_range"] in {"Areas!BJ34:BJ141", "Areas!Z34:Z141"}, coord
    assert tagged["Areas!Z34"]["via_range"] == "Areas!Z34:Z141"
    assert tagged["Areas!BJ34"]["via_range"] == "Areas!BJ34:BJ141"


def test_a_cell_reached_from_a_member_inherits_the_tag():
    """``Areas!N34`` is reached by a REAL formula edge — from ``Areas!Z34``, which is
    in this chain only because a membership hop put it there. Its presence still
    rests on the inference, so the tag travels, exactly as
    ``analysis.reverse_cone_membership`` carries its ``reached_via`` chain."""
    chain = derivation.derive(_areas_graph(), FakeKnowledge(), "Verification!I36")

    by_coord = {n["coordinate"]: n for n in chain["nodes"]}
    assert by_coord["Areas!N34"]["via"] == "table"
    assert by_coord["Areas!N34"]["via_range"] == "Areas!Z34:Z141"


def test_untagged_means_reached_by_formula_edges_and_the_target_is_untagged():
    """The absence of ``via`` is a default, not a silence: it is what every node in
    this payload meant before the mediation existed."""
    chain = derivation.derive(_areas_graph(), FakeKnowledge(), "Verification!I36")

    by_coord = {n["coordinate"]: n for n in chain["nodes"]}
    for coord in ("Verification!I36", "Verification!I35", "Areas!L8", "Areas!N8"):
        assert "via" not in by_coord[coord], coord
        assert "via_range" not in by_coord[coord], coord


def test_a_cell_reachable_by_a_formula_edge_is_never_downgraded_to_mediated():
    """``exact`` is computed first and never downgraded — the rule
    ``reverse_cone_membership`` states, applied here.  ``Areas!Z34`` is both a member
    of the collapsed range AND a direct predecessor in the chain, so it must come
    back as a formula-edge node."""
    graph = _areas_graph()
    graph.graph.add_edge("Areas!Z34", "Verification!I35")

    chain = derivation.derive(graph, FakeKnowledge(), "Verification!I36")

    by_coord = {n["coordinate"]: n for n in chain["nodes"]}
    assert "via" not in by_coord["Areas!Z34"]
    assert by_coord["Areas!BJ34"]["via"] == "table"   # this one really is mediated


def test_no_mediated_edge_is_invented_in_the_graph_the_ui_draws():
    """A membership hop HAS no edge in the compiled DAG. Inventing one in ``edges``
    is precisely what the 6.1-million-edge materialisation was rejected for, and
    ``edge_count`` must stay a count of real formula edges."""
    chain = derivation.derive(_areas_graph(), FakeKnowledge(), "Verification!I36")

    pairs = {(e["from"], e["to"]) for e in chain["edges"]}
    for member in ("Areas!Z34", "Areas!BJ34"):
        assert (member, "Areas!Z34:Z141") not in pairs
        assert (member, "Areas!BJ34:BJ141") not in pairs
    assert pairs <= set(_areas_graph().graph.edges()), \
        "an edge appeared that the workbook's graph does not have"
    assert chain["stats"]["edge_count"] == len(pairs)


def test_the_walk_reports_which_tables_it_opened_and_how_much_of_each_it_showed():
    chain = derivation.derive(_areas_graph(), FakeKnowledge(), "Verification!I36")

    opened = {r["range"]: r for r in chain["ranges_opened"]}
    assert set(opened) == {"Areas!BJ34:BJ141", "Areas!Z34:Z141"}
    for row in opened.values():
        assert row["members"] == 4          # the graph carries 4 rows of each
        assert row["admitted"] == 4
    assert chain["ranges_not_expanded"] == []


# ── the two budgets, and why they are two ─────────────────────────────────────

def _crowding_graph(exact_preds: int, members: int) -> FakeGraph:
    """One consumer fed by many ordinary cells AND by one wide collapsed range.

    The reference workbook's shape at ``Verification!I36`` depth 6, in miniature:
    31 formula candidates and 214 table members offered into the same layer, for a
    budget of 24.
    """
    nodes: dict[str, dict] = {
        "S!T1": {"value": 1.0, "formula": f"=SUM(A1:A{members})+X0",
                 "deps": ([f"S!X{i}" for i in range(exact_preds)]
                          + [f"S!A1:A{members}"])},
        f"S!A1:A{members}": {"value": None, "formula": None},
    }
    for i in range(exact_preds):
        # Descending reach, so "the top 24 by importance" is a checkable claim.
        nodes[f"S!X{i}"] = {"value": float(i), "formula": "=1",
                            "out_degree": exact_preds - i, "in_degree": 0}
    for r in range(1, members + 1):
        nodes[f"S!A{r}"] = {"value": float(r), "formula": "=1"}
    return FakeGraph(nodes)


def test_the_mediated_budget_cannot_take_a_slot_from_the_exact_chain():
    """A weaker claim must never evict a stronger one. The exact layer is still
    exactly ``_LAYER_CAP`` cells, and still the ``_LAYER_CAP`` best-connected."""
    chain = derivation.derive(_crowding_graph(31, 216), FakeKnowledge(), "S!T1",
                              max_depth=1)

    exact = [n["coordinate"] for n in chain["layers"][1] if not n.get("via")]
    assert len(exact) == derivation._LAYER_CAP
    assert exact == [f"S!X{i}" for i in range(derivation._LAYER_CAP)]


def test_the_exact_chain_cannot_take_a_slot_from_the_mediated_one():
    """THE MEASURED FAILURE OF THE OBVIOUS DESIGN. With one shared ``_LAYER_CAP`` of
    24 over 31 formula candidates and 214 members, **0 of 214** members were
    admitted and the change did nothing at all on the real workbook."""
    graph = _crowding_graph(31, 216)
    chain = derivation.derive(graph, FakeKnowledge(), "S!T1", max_depth=1)

    assert len(_mediated(chain)) == derivation._TABLE_LAYER_CAP
    # The premise: a shared budget really would have had nothing left over.
    offered_exact = len(list(graph.graph.predecessors("S!T1"))) - 1
    assert offered_exact > derivation._LAYER_CAP


def test_the_node_cap_bounds_the_two_budgets_together():
    """``_LAYER_CAP + _TABLE_LAYER_CAP`` over 12 layers is 432. The chain the UI
    draws and the model reads is 300 cells, and that is what must hold."""
    chain = derivation.derive(_crowding_graph(31, 216), FakeKnowledge(), "S!T1",
                              max_depth=12, node_cap=30)

    assert chain["stats"]["node_count"] <= 30
    assert len(chain["nodes"]) == chain["stats"]["node_count"]


def test_truncation_counts_both_classes_of_candidate():
    """A budgeting decision reported as anything less than what it dropped is the
    same falsehood one level down."""
    chain = derivation.derive(_crowding_graph(31, 216), FakeKnowledge(), "S!T1",
                              max_depth=1)

    cut, = chain["truncated"]
    assert cut["depth"] == 1
    assert cut["shown"] == derivation._LAYER_CAP + derivation._TABLE_LAYER_CAP
    # 31 ordinary predecessors + the collapsed range node itself (a real formula
    # edge, and a candidate like any other) + its 216 members.
    assert cut["total"] == 31 + 1 + 216
    assert cut["omitted"] == cut["total"] - cut["shown"]


def test_the_mediated_budget_is_shared_round_robin_between_the_tables_opened():
    """Measured on the reference workbook: ranked by degree alone, ``BJ34:BJ141``
    took **all 12** mediated slots — every BJ cell feeds the Z cell beside it and so
    outranks it — and the answer named the construction of twelve elements and the
    area of none."""
    graph = _areas_graph(sheet_rows=range(34, 74))     # 40 rows in each table
    chain = derivation.derive(graph, FakeKnowledge(), "Verification!I36", max_depth=3)

    per_range: dict[str, int] = {}
    for node in _mediated(chain):
        per_range[node["via_range"]] = per_range.get(node["via_range"], 0) + 1
    assert per_range == {"Areas!BJ34:BJ141": 6, "Areas!Z34:Z141": 6}


def test_a_member_that_contributes_nothing_sorts_below_one_that_does():
    """An empty or zero row of the Areas table is a cell a user could type into —
    which is why ``levers_for`` keeps it — but it explains nothing about the number
    in hand.  ``_is_off``: the same predicate that decides a term is switched off."""
    graph = _areas_graph(rows=3)
    graph.nodes["Areas!Z34"]["value"] = 0          # zero area
    graph.nodes["Areas!Z35"]["value"] = None       # empty row
    graph.nodes["Areas!Z36"]["value"] = 41.5

    chain = derivation.derive(graph, FakeKnowledge(), "Verification!I36",
                              max_depth=3, table_layer_cap=2)

    admitted = [n["coordinate"] for n in _mediated(chain)
                if n["via_range"] == "Areas!Z34:Z141"]
    assert admitted == ["Areas!Z36"]


# ── the gate, the prune, and the order they run in ────────────────────────────

def _members_gate() -> int:
    return getattr(derivation._analysis(), "MEMBERSHIP_MAX_MEMBERS_PER_RANGE", 600)


def test_a_range_wider_than_the_gate_is_reported_rather_than_flattened():
    """Above the gate a collapsed range is a reference CATALOGUE, not an input
    table: opening ``Components!MJ13:OL512`` (27,500 cells) buries the answer under
    the certified-component list.  Refused — and NAMED, so the caller learns the
    table feeds this number and can drill in with ``collapsed_table_impact``."""
    over = _members_gate() + 1
    nodes = {
        "S!T1": {"value": 1.0, "deps": [f"S!A1:A{over}"],
                 "formula": f"=SUM(A1:A{over})"},
        f"S!A1:A{over}": {"value": None, "formula": None},
        "S!A1": {"value": 1.0, "formula": "=1"},
    }
    chain = derivation.derive(FakeGraph(nodes), FakeKnowledge(), "S!T1")

    assert _mediated(chain) == []
    assert chain["ranges_opened"] == []
    assert chain["ranges_not_expanded"] == [
        {"range": f"S!A1:A{over}", "members": over,
         "reason": "larger than max_members_per_range"}]


def test_a_resolved_catalogue_is_pruned_to_its_live_row_before_the_gate_applies():
    """THE ORDER IS THE POINT, and it is copied from ``reverse_cone_membership``
    deliberately.  A climate column is 1,232 members — over the gate — so gate-first
    would refuse it and the building's OWN climate row would be unreachable while
    the table was still reported as feeding the number.  Pruned first it is one
    member, and it opens.

    The row is the real one: ``catalogue_prune(model, "Climate!I242:I1473")`` returns
    ``["Climate!I955"]`` on the reference workbook, measured 2026-08-30.
    """
    nodes: dict[str, dict] = {
        "S!T1": {"value": 1.0, "deps": ["Climate!I242:I1473"],
                 "formula": "=INDEX(Climate!I242:I1473,714)"},
        "Climate!I242:I1473": {"value": None, "formula": None},
        "Climate!D13": {"value": "DE-Berlin", "formula": None, "taxonomy": "LEAF_INPUT"},
    }
    for row in (954, 955, 956):
        nodes[f"Climate!E{row}"] = {"value": "DE-Elsewhere", "formula": None}
        nodes[f"Climate!I{row}"] = {"value": float(row), "formula": "=1"}
    nodes["Climate!E955"]["value"] = "DE-Berlin"
    graph = FakeGraph(nodes, named_ranges={"Klima_Standort": "Climate!$D$13"})

    chain = derivation.derive(graph, FakeKnowledge(), "S!T1")

    assert [n["coordinate"] for n in _mediated(chain)] == ["Climate!I955"]
    assert chain["ranges_opened"] == [
        {"range": "Climate!I242:I1473", "members": 1, "admitted": 1}]
    assert chain["ranges_not_expanded"] == []


def test_an_empty_cell_inside_a_table_is_not_admitted_as_an_input():
    """``analysis._range_members`` deliberately returns members that are not graph
    nodes — "which cell could I type into" must include the empty ones.  A
    DERIVATION is the other question: an empty cell explains nothing, and admitting
    it would put a valueless row into ``inputs`` wearing the same shape as a
    measured one."""
    graph = _areas_graph(rows=2)
    del graph.nodes["Areas!Z35"]                 # a row of the table that is not a node
    graph.graph.remove_node("Areas!Z35")

    chain = derivation.derive(graph, FakeKnowledge(), "Verification!I36")

    reached = {n["coordinate"] for n in chain["nodes"]}
    assert "Areas!Z35" not in reached
    assert "Areas!Z34" in reached


def test_the_local_member_enumeration_agrees_with_the_graph_brains():
    """``_open_range`` uses ``analysis._range_members`` when the brain is importable
    and falls back to its own arithmetic when it is not.  Two enumerations that can
    disagree are two enumerations, so the fallback is pinned against the real one
    rather than trusted."""
    an = derivation._analysis()
    assert an is not None, "this checkout has no phpp-graph; the pin cannot be made"
    graph = _areas_graph(sheet_rows=range(34, 40))
    column = derivation._col_index("Z")

    theirs = an._range_members(graph.graph, "Areas", 34, 39, column, column,
                               require_node=True)
    mine = [f"Areas!{derivation._col_letters(column)}{r}" for r in range(34, 40)]
    assert theirs == [c for c in mine if c in graph.nodes]


@pytest.mark.parametrize("coord,parsed,size", [
    ("Areas!Z34:Z141", ("Areas", 34, 141, 26, 26), 108),
    ("Climate!I242:I1473", ("Climate", 242, 1473, 9, 9), 1232),
    ("Components!MJ13:OL512", ("Components", 13, 512, 348, 402), 27500),
    ("Areas!Z34", None, None),
    ("not a coordinate", None, None),
])
def test_a_range_id_is_parsed_once_for_both_its_span_and_its_members(coord, parsed, size):
    assert derivation._parse_range(coord) == parsed
    assert derivation._range_size(coord) == size


# ── determinism: the same question must not have three answers ────────────────

def test_the_walk_does_not_depend_on_dictionary_insertion_order():
    """``sorted`` over a SET of equal keys fell back to set-iteration order, which
    for strings varies with the process hash seed.  Measured on the reference
    workbook at HEAD (``5a40ad7``), three fresh processes with ``PYTHONHASHSEED``
    0 / 1 / 12345 returned ``Verification!I40`` at 84 / 84 / 85 nodes and
    ``Verification!I55`` at 88 / 87 / 81 edges — the same question, three answers.
    The coordinate tiebreak makes the order total."""
    forwards = _crowding_graph(31, 216)
    backwards = FakeGraph(dict(reversed(list(forwards.nodes.items()))))

    a = derivation.derive(forwards, FakeKnowledge(), "S!T1", max_depth=2)
    b = derivation.derive(backwards, FakeKnowledge(), "S!T1", max_depth=2)

    assert [n["coordinate"] for n in a["nodes"]] == [n["coordinate"] for n in b["nodes"]]
    assert a["edges"] == b["edges"]
    assert a["stats"] == b["stats"]


# ── narrate: the chain text a model reads ─────────────────────────────────────

def test_narrate_marks_a_mediated_node_next_to_its_coordinate():
    """Immediately after the coordinate, not at the end of the line: the render
    clips a chain line, and on ``Verification!I36`` the ``Areas!BJ…`` rows carry a
    ~150-character PHPP formula that pushed a trailing marker off the end.  The one
    thing that must never be clipped off a mediated row is that it IS mediated."""
    chain = derivation.derive(_areas_graph(), FakeKnowledge(), "Verification!I36")

    line, = [ln for ln in derivation.narrate(chain)
             if ln.strip().startswith("Areas!Z34 ")]
    assert line.strip().startswith("Areas!Z34 [via table Areas!Z34:Z141] ")


def test_a_mediated_line_never_ends_in_the_boundary_marker():
    """``tool_specs/file_reading._boundary_tables`` reads the collapsed-table
    boundary off a line ENDING in ``"[table]"``.  A member cell is the opposite of a
    boundary — it is what lies inside one — so a mediated line that ended that way
    would be read back as a boundary that does not exist."""
    chain = derivation.derive(_areas_graph(), FakeKnowledge(), "Verification!I36")

    for line in derivation.narrate(chain):
        if "[via table " in line:
            assert not line.rstrip().endswith("[table]")


def test_a_table_the_walk_went_through_is_not_marked_as_one_it_stopped_at():
    """``"[table]"`` is read downstream as *"the walk STOPPED here"*.  Printing it
    over a table this walk opened would be a false statement about a named range —
    the exact class of error this unit exists to remove."""
    chain = derivation.derive(_areas_graph(), FakeKnowledge(), "Verification!I36")

    opened, = [ln for ln in derivation.narrate(chain)
               if ln.strip().startswith("Areas!Z34:Z141")]
    assert opened.strip() == "Areas!Z34:Z141 [table opened: 4 of 4 cells]"
    assert not opened.rstrip().endswith("[table]")


def test_a_table_the_walk_really_did_stop_at_keeps_the_boundary_marker():
    """Over the gate, or with mediation off, a range IS a dead end and must still be
    reported as one — otherwise closing half the hole would hide the other half."""
    chain = derivation.derive(_areas_graph(), FakeKnowledge(), "Verification!I36",
                              table_layer_cap=0)

    lines = [ln.strip() for ln in derivation.narrate(chain)]
    assert "Areas!Z34:Z141 [table]" in lines
    assert "Areas!BJ34:BJ141 [table]" in lines


def test_narrate_slices_the_two_claims_separately():
    """One shared per-layer limit of 12 would drop EVERY mediated node of any layer
    carrying 12 exact ones — which on ``Verification!I36`` is the layer the whole
    mediation exists to reach.  A cap that can silently erase one entire class of
    claim is the failure ``_boundary_tables`` was written around, one level down."""
    chain = derivation.derive(_crowding_graph(31, 216), FakeKnowledge(), "S!T1",
                              max_depth=1)
    assert len([n for n in chain["layers"][1] if not n.get("via")]) > 12   # the premise

    lines = derivation.narrate(chain, limit=12, table_limit=6)

    assert len([ln for ln in lines if "[via table " in ln]) == 6
    assert len([ln for ln in lines if "[via table " not in ln]) == 1 + 12


def test_a_chain_that_opened_nothing_is_byte_identical_to_the_old_walk():
    """PER (``Verification!I55``) at depth 6 reaches no collapsed range at all and
    came back identical either way — sha ``f56fca94ffd54592`` over its node set,
    measured both ways in one process.  A workbook with no table in reach must not
    pay a single character for this unit."""
    graph = _ventilation_graph()
    chain = derivation.derive(graph, FakeKnowledge(), "Verification!I36")
    old = derivation.derive(graph, FakeKnowledge(), "Verification!I36",
                            table_layer_cap=0)

    assert derivation.narrate(chain) == derivation.narrate(old)
    assert chain["nodes"] == old["nodes"]
    assert chain["edges"] == old["edges"]
    assert chain["stats"] == old["stats"]


# ── the contract this producer outgrew, and the hand-off that closed it ───────
#
# ``derive`` emits two keys ``explain_number``'s declared output contract did not
# permit, and ``app/tool_specs/file_reading.py`` belongs to another unit. Rather
# than leave that as a sentence in a report, both gaps were pinned here as tests
# that asserted the DEFECT and carried an instruction to INVERT — not delete —
# themselves once the schema and the render prose were widened.
#
# BOTH WERE WIDENED (2026-08-30) AND BOTH ARE NOW INVERTED, per that instruction.
# They are kept rather than deleted because a hand-off deleted on completion leaves
# no way to tell "this was fixed" from "this was never checked": the pair below now
# asserts the repaired behaviour and goes red if either half is reverted.

def test_the_chain_node_contract_permits_the_mediation_tag():
    """HAND-OFF 1, INVERTED 2026-08-30 — ``file_reading._CHAIN_NODE`` now declares
    ``via`` and ``via_range``.

    It stayed ``additionalProperties: False``, which is the half worth asserting:
    the fix was to name the two keys, not to stop checking. Neither is in
    ``required``, because absence means "reached by formula edges" — what every node
    meant before the mediation existed, and what ``derive`` still emits for a node
    it did not mediate.

    What this used to assert, and the number is worth keeping: measured on the
    reference workbook at depth 6, ``Verification!I37`` produced 10 contract
    violations and ``Verification!I40`` 21, all of them these two keys under
    ``$.inputs[*]``, on the one tool whose subject is provenance. ``I36`` and
    ``I55`` produced none, because neither carries a mediated LEAF at that depth —
    so a suite that only ever exercised those two would have seen a clean validator
    forever.
    """
    from app import tool_spec
    from app.tool_specs import file_reading

    assert file_reading._CHAIN_NODE["additionalProperties"] is False, \
        "the schema was widened by dropping the check rather than by naming the keys"
    assert "via" in file_reading._CHAIN_NODE["properties"]
    assert "via_range" in file_reading._CHAIN_NODE["properties"]
    assert "via" not in file_reading._CHAIN_NODE.get("required", [])
    assert "via_range" not in file_reading._CHAIN_NODE.get("required", [])

    tool_spec.load_specs()
    node = {"coordinate": "Areas!Z34", "sheet": "Areas", "cell": "Z34", "value": 20.0,
            "formula": "=1", "label": None, "named_range": None, "taxonomy": None,
            "depth": 3, "is_input": False, "is_table": False,
            "via": "table", "via_range": "Areas!Z34:Z141"}
    payload = {"target": "Verification!I36", "value": 80.9, "label": None,
               "formula": None, "chain": [], "inputs": [node],
               "stats": {"node_count": 1, "edge_count": 0, "depth_reached": 0,
                         "input_count": 1, "depth_limit": 6},
               "truncated": []}
    assert tool_spec.validate(tool_spec.get("explain_number"), payload) == []

    # The check still bites: a key nobody declared is still refused, so this was a
    # widening and not a hole.
    typo = {**payload, "inputs": [{**node, "via_rnage": "Areas!Z34:Z141"}]}
    assert tool_spec.validate(tool_spec.get("explain_number"), typo) == [
        "$.inputs[0].via_rnage: property is not permitted "
        "(additionalProperties is false)",
    ]


def test_the_explain_number_scope_line_says_the_walk_enters_a_table():
    """HAND-OFF 2, INVERTED 2026-08-30 — the render's scope sentence describes the
    walk that exists.

    It used to read *"this lists what the compiled graph reaches from this number
    through FORMULA EDGES alone. The walk stops AT a collapsed table and never
    enters it"*, four lines below a chain block printing
    ``[table opened: 6 of 107 cells]``. It was not merely stale: ``inputs`` holds
    MEDIATED leaves while that heading claimed formula edges for all of them —
    measured, ``Verification!I36`` at depth 7 returns 15 inputs of which 12 carry
    ``via: "table"``, and ``Verification!I37`` at the tool's own default depth
    returns 7 of which 5 do, two of them cells with zero edges of any kind in the
    whole graph.

    Both halves are asserted: the retired claim is gone, and the sentence that
    replaced it names the mechanism the payload distinguishes. This is the
    producer-side check that the prose and the walk still describe one another;
    the render's own properties are pinned in
    ``tests/test_tool_specs_file_reading.py``.

    CORRECTED 2026-08-30, and the correction is the same lesson one heading up. The
    sentence pinned here was the FIRST replacement, *"A `via table` row was reached
    by OPENING a collapsed range ... the range's members are resolved
    geometrically"* — which asserts that every tagged row is a MEMBER of the range
    it names. ``derivation.derive`` propagates the tag along real formula edges out
    of an admitted member, so a tagged row may be a member or merely reachable from
    one, and review measured the claim false of 11 of 13 rows on
    ``Verification!I37``. The live sentence names the two cases apart, so what is
    asserted below is that BOTH are named and that neither is offered as proof —
    the property — rather than the wording, which has now moved twice.
    """
    from app.tool_specs import file_reading

    head = file_reading._EXPLAIN_SCOPE_HEAD
    # v1's claim: the walk stopped at a table.
    assert "never enters it" not in head and "FORMULA EDGES alone" not in head, \
        "the retired claim is back in the scope line"
    # v2's claim: every tagged row is a member of the range it names.
    assert "A `via table` row was reached by OPENING a collapsed range" not in head, \
        "the retired membership claim is back in the scope line"
    # What the payload distinguishes, the sentence has to distinguish too.
    assert "`in table X`" in head and "`downstream of X`" in head
    assert "sits inside X" in head and "reached it from a cell that does" in head
    assert "inferences, not proven edges" in head and "Neither is a proof" in head

    # The heading over the mediated rows carries the same fact, so a reader who sees
    # only one of the two is not told two different stories — and
    # `brain._fit_text_parts` keeps a prefix and drops the tail, so which of the two
    # survives a cut is decided by the cutter and not by this render.
    text = file_reading._render_explain_number(
        {"coordinate": "Verification!I36"},
        {"target": "Verification!I36", "value": 1, "label": None, "formula": None,
         "chain": [], "truncated": [],
         "stats": {"node_count": 1, "edge_count": 0, "depth_reached": 1,
                   "input_count": 1, "depth_limit": 6},
         "inputs": [{"coordinate": "Areas!Z34", "sheet": "Areas", "cell": "Z34",
                     "value": 20.0, "formula": None, "label": None,
                     "named_range": None, "taxonomy": "LEAF_INPUT", "depth": 1,
                     "is_input": True, "is_table": False, "via": "table",
                     "via_range": "Areas!Z34:Z141"}]})
    assert "an inference, not a proven edge" in text
    # The row names the range that admitted it. WHICH of the two relationships it
    # claims is a separate assertion, and it lives in
    # `tests/test_open_render_defects.py::test_the_in_table_label_is_reachable_at_all`
    # because `_via_label` cannot currently emit `in table` for any input at all —
    # `Areas!Z34` is a member of `Areas!Z34:Z141` and is labelled `downstream of`.
    assert "Areas!Z34:Z141" in text.split("an inference, not a proven edge:")[1]
