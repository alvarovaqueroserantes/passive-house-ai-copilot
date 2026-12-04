"""Parity between the compact graph and the NetworkX one it replaces.

A compiled workbook stopped being 592,804 dicts and an ``nx.DiGraph`` (1,752 MB
resident, measured 2026-08-24 on the real EN V10.6 cache) and became columns plus
four int32 CSR arrays (273 MB). Nothing else was allowed to change, so what is
pinned here is EQUIVALENCE, not behaviour of its own: same nodes, same edges,
same neighbours **in the same order**, same degrees, same DAG verdict, same node
rows — against a NetworkX graph built from the very same payload.

Order is tested as strictly as membership on purpose. NetworkX iterates adjacency
in insertion order and ``analysis.forward_cone_membership`` lets the FIRST
predecessor to reach a node win the ``reached_via`` chain a citation reports, so a
re-ordered adjacency would move a real answer while every count still matched.

The heavy half runs against the real compiled graph and is marked ``slow``: that
is the gate for this change, because a 40-node synthetic DAG cannot exercise
16,719 collapsed range nodes, a 44-sheet interning table, or the 1,422,635-edge
CSR.
"""
from __future__ import annotations

import gzip
import json
import random
from array import array
import os
from pathlib import Path

import networkx as nx
import pytest

from app import phpp_bridge

pytest.importorskip("phpp.compact_graph")

from phpp import compact_graph as CG           # noqa: E402
from phpp.graph_engine import GraphModel       # noqa: E402

# ── the real workbook: resolved by tests/workbooks.py, overridable by env ────
# ``PLATFORM_PHPP_GRAPHS_DIR`` below is a different question — a compiled cache, not a
# workbook — and keeps its own variable and its own default.
from tests.workbooks import (REPO_ROOT as REPO,  # noqa: E402
                             PROJECT_WORKBOOK as WORKBOOK)

# Read-only, and deliberately so: these tests measure against the REAL compiled
# cache because a synthetic graph would not reproduce the shapes that made the
# compact representation worth building (592,804 nodes, 1,422,635 edges). It is
# the one place the suite touches production state, it never writes, and
# `PLATFORM_PHPP_GRAPHS_DIR` repoints it for anyone who wants it hermetic.
GRAPH_CACHE_DIR = Path(os.environ.get("PLATFORM_PHPP_GRAPHS_DIR")
                       or REPO / "data" / "phpp_graphs")


# ── synthetic fixtures ────────────────────────────────────────────────────────

def _node(coord: str, **over) -> dict:
    sheet, cell = coord.split("!", 1)
    row = {"id": coord, "sheet": sheet, "cell": cell, "value": None,
           "formula": None, "taxonomy": "LEAF_INPUT", "category": "CATEGORY_A",
           "in_degree": 0, "out_degree": 0, "named_range": None}
    row.update(over)
    return row


def _random_dag(seed: int = 7, n: int = 400, extra_edges: int = 900):
    """A seeded DAG with the shapes the real graph has: several sheets, values,
    formulas, named ranges, collapsed range nodes and isolated cells."""
    rng = random.Random(seed)
    sheets = ["Verification", "Areas", "U-values", "Climate", "Variants"]
    coords = []
    for i in range(n):
        sheet = sheets[i % len(sheets)]
        coords.append(f"{sheet}!{chr(65 + i % 26)}{i}")
    coords.append("U-values!R55:AB120")          # a collapsed range node
    coords.append("Components!MJ13:OL512")

    nodes = {}
    for i, coord in enumerate(coords):
        over = {}
        if i % 3 == 0:
            over["value"] = float(i) / 7
        elif i % 3 == 1:
            over["value"] = "shared label" if i % 9 else f"unique {i}"
        if i % 5 == 0:
            over["formula"] = f"=SUM(Areas!A{i}:A{i + 3})"
            over["taxonomy"] = "INTERMEDIATE"
            over["category"] = "CATEGORY_C"
        if i % 97 == 0:
            over["named_range"] = f"Output_thing_{i}"
        nodes[coord] = _node(coord, **over)

    edges = []
    seen = set()
    for _ in range(extra_edges):
        a, b = rng.randrange(len(coords)), rng.randrange(len(coords))
        if a >= b:
            continue                              # keep it acyclic: low -> high
        pair = (coords[a], coords[b])
        if pair in seen:
            continue
        seen.add(pair)
        edges.append(pair)
    return nodes, edges


def _reference(nodes: dict, edges: list) -> nx.DiGraph:
    """The graph the old code would have built, in the same insertion order."""
    g = nx.DiGraph()
    for coord in nodes:
        g.add_node(coord)
    for u, v in edges:
        g.add_edge(u, v)
    return g


def _model(nodes: dict, edges: list) -> GraphModel:
    """A GraphModel built the way ``compile_workbook`` builds one, then frozen."""
    model = GraphModel()
    for coord, row in nodes.items():
        model.nodes[coord] = dict(row)
        model.graph.add_node(coord)
    for u, v in edges:
        model.graph.add_edge(u, v)
    for coord, row in model.nodes.items():
        row["in_degree"] = model.graph.in_degree(coord)
        row["out_degree"] = model.graph.out_degree(coord)
    model.sheets = {s: {"nodes": 1} for s in
                    dict.fromkeys(c.split("!", 1)[0] for c in nodes)}
    model.named_ranges = {row["named_range"]: coord
                          for coord, row in nodes.items() if row["named_range"]}
    return model.freeze()


@pytest.fixture
def synthetic():
    """Function-scoped on purpose: several tests below write through a row, and a
    shared model would carry that into the next test's comparison."""
    nodes, edges = _random_dag()
    return nodes, edges, _reference(nodes, edges), _model(nodes, edges)


# ── the NetworkX surface ──────────────────────────────────────────────────────

def test_counts_and_node_order_match_networkx(synthetic):
    nodes, edges, ref, model = synthetic

    assert model.graph.number_of_nodes() == ref.number_of_nodes()
    assert model.graph.number_of_edges() == ref.number_of_edges()
    assert list(model.graph.nodes) == list(ref.nodes)
    assert len(model.graph) == len(ref)


def test_every_neighbour_list_matches_networkx_in_order(synthetic):
    """Order, not just membership — see the module docstring."""
    nodes, edges, ref, model = synthetic

    for coord in ref.nodes:
        assert list(model.graph.successors(coord)) == list(ref.successors(coord)), coord
        assert list(model.graph.predecessors(coord)) == list(ref.predecessors(coord)), coord
        assert model.graph.out_degree(coord) == ref.out_degree(coord), coord
        assert model.graph.in_degree(coord) == ref.in_degree(coord), coord


def test_edge_iteration_matches_networkx_in_order(synthetic):
    nodes, edges, ref, model = synthetic

    assert list(model.graph.edges()) == list(ref.edges())
    assert len(model.graph.edges) == len(ref.edges)


def test_degree_views_iterate_like_networkx(synthetic):
    """``topological_generations`` consumes ``G.in_degree()`` as (node, degree)."""
    nodes, edges, ref, model = synthetic

    assert list(model.graph.in_degree()) == list(ref.in_degree())
    assert list(model.graph.out_degree()) == list(ref.out_degree())
    assert model.graph.in_degree["Verification!A0"] == ref.in_degree["Verification!A0"]


def test_membership_and_lookup_match_networkx(synthetic):
    nodes, edges, ref, model = synthetic
    known = next(iter(nodes))

    assert known in model.graph and model.graph.has_node(known)
    assert "Nowhere!Z9" not in model.graph
    assert not model.graph.has_node("Nowhere!Z9")
    assert model.graph.has_edge(*edges[0]) is True
    assert model.graph.has_edge(edges[0][1], edges[0][0]) is ref.has_edge(
        edges[0][1], edges[0][0])
    with pytest.raises(nx.NetworkXError):
        model.graph.successors("Nowhere!Z9")
    with pytest.raises(nx.NetworkXError):
        model.graph.predecessors("Nowhere!Z9")


def test_adjacency_views_carry_the_networkx_shape(synthetic):
    """``nx.find_cycle`` reaches ``G._adj``/``G.edges(node)``, not just our methods."""
    nodes, edges, ref, model = synthetic
    u, v = edges[0]

    assert v in model.graph[u]
    assert model.graph[u][v] == {}
    assert set(model.graph.adj[u]) == set(ref.adj[u])
    assert list(model.graph.edges(u)) == list(ref.edges(u))
    assert list(model.graph.neighbors(u)) == list(ref.neighbors(u))


def test_the_generic_networkx_algorithms_still_run(synthetic):
    """The two the platform actually calls, through the same entry point it uses."""
    nodes, edges, ref, model = synthetic

    assert nx.is_directed_acyclic_graph(model.graph) is True
    assert nx.is_directed_acyclic_graph(ref) is True
    assert list(nx.topological_sort(model.graph)) == list(nx.topological_sort(ref))
    assert phpp_bridge.detect_cycles(model) == []


def test_a_cycle_is_found_the_same_way_it_used_to_be():
    nodes = {c: _node(c) for c in ("S!A1", "S!A2", "S!A3")}
    edges = [("S!A1", "S!A2"), ("S!A2", "S!A3"), ("S!A3", "S!A1")]
    model = _model(nodes, edges)
    ref = _reference(nodes, edges)

    assert nx.is_directed_acyclic_graph(model.graph) is False
    assert (list(nx.find_cycle(model.graph, orientation="original"))
            == list(nx.find_cycle(ref, orientation="original")))
    found = phpp_bridge.detect_cycles(model)
    assert found and found[0]["cells"] and found[0]["length"] == 3


def test_the_compact_graph_refuses_to_be_mutated(synthetic):
    """A compiled workbook is immutable; a silent no-op would be worse."""
    nodes, edges, ref, model = synthetic

    for call in (lambda: model.graph.add_node("S!Z1"),
                 lambda: model.graph.add_edge("S!Z1", "S!Z2"),
                 lambda: model.graph.remove_node(next(iter(nodes))),
                 lambda: model.graph.clear()):
        with pytest.raises(NotImplementedError):
            call()


# ── the node store ────────────────────────────────────────────────────────────

def test_a_row_equals_the_dict_it_replaced(synthetic):
    nodes, edges, ref, model = synthetic

    for coord, expected in nodes.items():
        row = model.nodes[coord]
        want = dict(expected)
        want["in_degree"] = ref.in_degree(coord)
        want["out_degree"] = ref.out_degree(coord)
        assert row == want, coord
        assert dict(row) == want, coord


def test_a_row_is_a_real_dict_for_every_caller(synthetic):
    """Callers ``json.dumps`` these, compare them, and test them for truth."""
    nodes, edges, ref, model = synthetic
    coord = "Verification!A0"
    row = model.nodes[coord]

    assert isinstance(row, dict)
    assert row["id"] == coord
    assert row.get("sheet") == "Verification"
    assert row.get("nope") is None and row.get("nope", 3) == 3
    assert "formula" in row and "nope" not in row
    assert bool(row) is True
    assert len(row) == 10
    assert sorted(row.keys()) == sorted(CG.NODE_FIELDS)
    assert dict(row.items()) == dict(row)
    assert json.loads(json.dumps(row)) == row
    assert row.copy() == row and type(row.copy()) is dict


def test_the_store_behaves_like_the_dict_it_replaced(synthetic):
    nodes, edges, ref, model = synthetic
    store = model.nodes

    assert len(store) == len(nodes)
    assert list(store) == list(nodes)
    assert list(store.keys()) == list(nodes)
    assert [c for c, _ in store.items()] == list(nodes)
    assert len(list(store.values())) == len(nodes)
    # The views a dict hands out, not generators standing in for them.
    assert len(store.keys()) == len(nodes) and len(store.items()) == len(nodes)
    assert set(store.keys()) == set(nodes)
    assert next(iter(nodes)) in store.keys()
    assert next(iter(nodes)) in store
    assert "Nowhere!Z9" not in store
    assert store.get("Nowhere!Z9") is None
    assert store.get("Nowhere!Z9", "fallback") == "fallback"
    assert bool(store) is True
    assert (store or {}) is store
    with pytest.raises(KeyError):
        store["Nowhere!Z9"]


def test_writing_a_value_back_survives_in_the_model(synthetic):
    """``recalc.recalc_and_merge`` merges exact values by ``node["value"] = v``."""
    nodes, edges, ref, model = synthetic
    coord = "Areas!B1"
    before = model.nodes[coord]["value"]

    model.nodes[coord]["value"] = 12.75
    assert model.nodes[coord]["value"] == 12.75
    assert model.nodes.get(coord)["value"] == 12.75
    assert dict(model.nodes[coord])["value"] == 12.75

    model.nodes[coord]["value"] = before
    assert model.nodes[coord]["value"] == before


def test_every_column_writes_through_and_a_stray_key_survives(synthetic):
    """``phpp/api.py`` decorates a row with ``["label"]``; that used to persist."""
    nodes, edges, ref, model = synthetic
    coord = "Climate!D3"
    original = dict(model.nodes[coord])

    row = model.nodes[coord]
    row["formula"] = "=1+1"
    row["taxonomy"] = "TARGET_KPI"
    row["category"] = "CATEGORY_C"
    row["named_range"] = "Output_test"
    row["label"] = "Climate zone"
    row.setdefault("label", "ignored")
    row.update({"value": 3.5})

    fresh = model.nodes[coord]
    assert fresh["formula"] == "=1+1"
    assert fresh["taxonomy"] == "TARGET_KPI"
    assert fresh["category"] == "CATEGORY_C"
    assert fresh["named_range"] == "Output_test"
    assert fresh["label"] == "Climate zone"
    assert fresh["value"] == 3.5

    for key, value in original.items():
        model.nodes[coord][key] = value
    assert model.nodes[coord]["named_range"] == original["named_range"]


def test_moving_a_row_to_another_sheet_leaves_its_cell_alone(synthetic):
    """``cell`` is derived from ``sheet``; assigning to a dict never moved it."""
    nodes, edges, ref, model = synthetic
    coord = "Areas!B1"

    model.nodes[coord]["sheet"] = "Renamed"

    assert model.nodes[coord]["sheet"] == "Renamed"
    assert model.nodes[coord]["cell"] == "B1"
    assert model.nodes[coord]["id"] == coord


def test_a_detached_copy_does_not_write_back(synthetic):
    nodes, edges, ref, model = synthetic
    coord = "Areas!G6"
    detached = model.nodes[coord].copy()

    detached["value"] = "not this"

    assert model.nodes[coord]["value"] != "not this"


# ── round-trip ────────────────────────────────────────────────────────────────

def test_save_and_load_reproduce_the_same_model(tmp_path, synthetic):
    nodes, edges, ref, model = synthetic
    path = tmp_path / "graph.json.gz"
    model.save(path)

    reloaded = GraphModel.load(path)

    assert reloaded.is_compact
    assert list(reloaded.graph.nodes) == list(model.graph.nodes)
    assert list(reloaded.graph.edges()) == list(model.graph.edges())
    assert list(reloaded.nodes.items()) == list(model.nodes.items())
    assert reloaded.sheets == model.sheets
    assert reloaded.named_ranges == model.named_ranges
    assert reloaded.to_payload() == model.to_payload()


def test_a_second_save_is_byte_identical(tmp_path, synthetic):
    """Old caches keep working because the format did not move."""
    nodes, edges, ref, model = synthetic
    first, second = tmp_path / "a.json.gz", tmp_path / "b.json.gz"
    model.save(first)

    GraphModel.load(first).save(second)

    with gzip.open(first, "rt", encoding="utf-8") as f:
        a = f.read()
    with gzip.open(second, "rt", encoding="utf-8") as f:
        b = f.read()
    assert a == b


def test_a_payload_the_window_reader_cannot_stream_still_loads(tmp_path, synthetic):
    """The streaming reader is an optimisation, never a stricter cache format."""
    nodes, edges, ref, model = synthetic
    payload = model.to_payload()
    reordered = {"named_ranges": payload["named_ranges"],
                 "edges": payload["edges"],          # before "nodes" — unstreamable
                 "sheets": payload["sheets"],
                 "validation": payload["validation"],
                 "nodes": payload["nodes"]}
    path = tmp_path / "reordered.json.gz"
    with gzip.open(path, "wt", encoding="utf-8") as f:
        json.dump(reordered, f)

    reloaded = GraphModel.load(path)

    assert list(reloaded.nodes.items()) == list(model.nodes.items())
    assert list(reloaded.graph.edges()) == list(model.graph.edges())


def test_a_payload_with_pretty_printing_still_loads(tmp_path, synthetic):
    """Whitespace between values is the window reader's other edge case."""
    nodes, edges, ref, model = synthetic
    path = tmp_path / "indented.json.gz"
    with gzip.open(path, "wt", encoding="utf-8") as f:
        json.dump(model.to_payload(), f, indent=2)

    reloaded = GraphModel.load(path)

    assert list(reloaded.nodes.items()) == list(model.nodes.items())
    assert list(reloaded.graph.edges()) == list(model.graph.edges())


def test_the_window_reader_splits_values_at_every_offset(tmp_path, synthetic,
                                                        monkeypatch):
    """A one-byte window forces a refill inside every value the reader decodes.

    This is the failure mode a normal-sized window would hide: a number or a
    string that happens to end exactly at the buffer's edge is indistinguishable
    from one that continues in the next chunk.
    """
    nodes, edges, ref, model = synthetic
    from phpp import graph_engine

    path = tmp_path / "tiny.json.gz"
    model.save(path)

    class _OneByteWindow(graph_engine._PayloadWindow):
        def __init__(self, fh, chunk=1 << 20):
            super().__init__(fh, chunk=1)

    monkeypatch.setattr(graph_engine, "_PayloadWindow", _OneByteWindow)
    reloaded = GraphModel.load(path)

    assert list(reloaded.nodes.items()) == list(model.nodes.items())
    assert list(reloaded.graph.edges()) == list(model.graph.edges())
    assert reloaded.sheets == model.sheets


# ── the real compiled graph ───────────────────────────────────────────────────

def _real_payload_path() -> Path:
    if GRAPH_CACHE_DIR.is_dir():
        caches = sorted((p for p in GRAPH_CACHE_DIR.glob("*.json.gz")
                         if not p.name.endswith(".knowledge.json.gz")),
                        key=lambda p: p.stat().st_size, reverse=True)
        if caches:
            return caches[0]
    pytest.skip("no compiled PHPP graph cache present")


def _networkx_from_payload(path: Path) -> tuple[nx.DiGraph, dict]:
    """Rebuild exactly what ``GraphModel.load`` produced before the compaction."""
    with gzip.open(path, "rt", encoding="utf-8") as f:
        payload = json.load(f)
    graph = nx.DiGraph()
    rows: dict[str, dict] = {}
    for node in payload["nodes"]:
        coord = node["id"]
        rows[coord] = node
        graph.add_node(coord)
    for u, v in payload["edges"]:
        graph.add_edge(u, v)
    return graph, rows


@pytest.mark.slow
def test_the_real_graph_is_identical_to_the_networkx_one_it_replaces():
    """The gate. 592,804 nodes and 1,422,635 edges, both ways, same answers."""
    path = _real_payload_path()
    model = GraphModel.load(path)
    reference, rows = _networkx_from_payload(path)

    assert model.graph.number_of_nodes() == reference.number_of_nodes()
    assert model.graph.number_of_edges() == reference.number_of_edges()
    assert list(model.graph.nodes) == list(reference.nodes)
    assert len(model.nodes) == len(rows)
    assert list(model.nodes) == list(rows)

    # Every edge, in order — streamed rather than listed, so the comparison does
    # not cost another 200 MB.
    count = 0
    for mine, theirs in zip(model.graph.edges(), reference.edges(), strict=True):
        assert mine == theirs, mine
        count += 1
    assert count == reference.number_of_edges()

    # Every degree, all 592,804 of them.
    for coord in reference.nodes:
        assert model.graph.in_degree(coord) == reference.in_degree(coord), coord
        assert model.graph.out_degree(coord) == reference.out_degree(coord), coord

    rng = random.Random(20260824)
    sample = rng.sample(list(reference.nodes), 4000)
    for coord in sample:
        assert (list(model.graph.successors(coord))
                == list(reference.successors(coord))), coord
        assert (list(model.graph.predecessors(coord))
                == list(reference.predecessors(coord))), coord
        assert model.nodes[coord] == rows[coord], coord

    assert (nx.is_directed_acyclic_graph(model.graph)
            is nx.is_directed_acyclic_graph(reference))
    assert phpp_bridge.detect_cycles(model) == (
        [] if nx.is_directed_acyclic_graph(reference) else phpp_bridge.detect_cycles(model))


@pytest.mark.slow
def test_the_real_graph_re_saves_byte_for_byte(tmp_path):
    """A cache written from the compact form must reload into the same bytes.

    Compared against a re-save rather than against the file on disk, because the
    caches on this machine predate ``named_ranges`` in the payload: the old code
    re-saved them with that key added too, and that difference is the *format's*
    history, not this change's. What must hold is that the compact form is a
    fixed point of save/load — 198 MB of JSON, character for character.
    """
    path = _real_payload_path()
    first, second = tmp_path / "a.json.gz", tmp_path / "b.json.gz"

    GraphModel.load(path).save(first)
    GraphModel.load(first).save(second)

    with gzip.open(first, "rt", encoding="utf-8") as f:
        a = f.read()
    with gzip.open(second, "rt", encoding="utf-8") as f:
        b = f.read()
    assert a == b
    assert '"nodes": [{"id": ' in a[:64]


@pytest.mark.slow
def test_the_real_graph_costs_a_fraction_of_what_it_did():
    """The claim this whole change rests on, asserted rather than remembered.

    Measured on 2026-08-24: 953 MB retained before, 179 MB after (tracemalloc, so
    the allocator's fragmentation is out of it). The bound below is deliberately
    loose — this is a regression guard, not a re-measurement.
    """
    import gc
    import tracemalloc

    path = _real_payload_path()
    gc.collect()
    tracemalloc.start()
    base, _ = tracemalloc.get_traced_memory()
    try:
        model = GraphModel.load(path)
        gc.collect()
        current, _ = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    retained_mb = (current - base) / 1e6
    assert model.graph.number_of_nodes() > 100_000
    assert retained_mb < 400, f"{retained_mb:.0f} MB retained — the columns grew"


@pytest.mark.slow
def test_compiling_the_real_workbook_returns_a_frozen_model():
    """``compile_workbook`` must hand back the compact form, not the build form."""
    if not WORKBOOK.exists():
        pytest.skip("PHPP AKTUELL workbook not present")

    model = phpp_bridge.compile_graph(str(WORKBOOK))

    assert model.is_compact
    assert isinstance(model.graph, CG.CompactGraph)
    assert isinstance(model.nodes, CG.NodeStore)
    assert model.graph.number_of_nodes() == len(model.nodes)
    assert model.named_ranges
    kpi = "Verification!I36"
    assert model.nodes[kpi]["taxonomy"] == "TARGET_KPI"
    assert model.nodes[kpi]["formula"]
    assert list(model.graph.predecessors(kpi)) == ["Heating!Q78"]


# ── the CSR primitives ────────────────────────────────────────────────────────

def test_the_counting_sort_is_stable():
    """Stability is what reproduces NetworkX's insertion order; assert it alone."""
    src = array("i", [2, 0, 2, 1, 0, 2])
    dst = array("i", [50, 10, 51, 30, 11, 52])

    indptr, indices = CG.build_csr(3, src, dst)

    assert list(indptr) == [0, 2, 3, 6]
    assert list(indices[0:2]) == [10, 11]
    assert list(indices[2:3]) == [30]
    assert list(indices[3:6]) == [50, 51, 52]


def test_a_duplicated_edge_is_collapsed_like_add_edge_would():
    """``add_edge(u, v)`` twice is one edge; a hand-written payload must agree."""
    nodes = {"S!A1": _node("S!A1", out_degree=2),
             "S!A2": _node("S!A2", in_degree=1),
             "S!A3": _node("S!A3", in_degree=1)}
    edges = [("S!A1", "S!A2"), ("S!A1", "S!A3"), ("S!A1", "S!A2")]

    graph, store = CG.build_compact(list(nodes.items()), edges)

    assert graph.number_of_edges() == 2
    assert list(graph.successors("S!A1")) == ["S!A2", "S!A3"]
    assert list(graph.predecessors("S!A2")) == ["S!A1"]
    assert store["S!A1"]["out_degree"] == 2


def test_an_edge_endpoint_with_no_row_is_a_graph_node_only():
    """What ``add_edge`` on an unknown coordinate always did: graph yes, nodes no."""
    nodes = {"S!A1": _node("S!A1")}
    edges = [("S!A1", "S!B9")]

    graph, store = CG.build_compact(list(nodes.items()), edges)

    assert "S!B9" in graph
    assert "S!B9" not in store
    assert store.get("S!B9") is None
    assert list(graph.successors("S!A1")) == ["S!B9"]
    assert len(store) == 1 and graph.number_of_nodes() == 2


def test_a_payload_that_disagrees_with_the_graph_keeps_its_own_numbers():
    """A derived field is verified, not assumed: a stale cache is not rewritten."""
    nodes = {"S!A1": _node("S!A1", in_degree=99, out_degree=99, cell="WRONG"),
             "S!A2": _node("S!A2")}

    graph, store = CG.build_compact(list(nodes.items()), [("S!A1", "S!A2")])

    row = store["S!A1"]
    assert row["in_degree"] == 99 and row["out_degree"] == 99
    assert row["cell"] == "WRONG"
    assert graph.in_degree("S!A1") == 0 and graph.out_degree("S!A1") == 1


# ── the single-column fast path (GRAPH-1) ─────────────────────────────────────
#
# ``model.nodes[c]["sheet"]`` builds the ten-key row to read one key of it, and
# the row is the expensive part: indexing one went 0.34 us in the dict form to
# 1.6 us in this one. Callers that read ONE field of MANY rows paid it per row —
# ``sheet_meta_graph`` over 1.42 M edges went 0.36 s -> 2.32 s, and it is
# recomputed on almost every ``read_file``. ``field``/``column``/``FieldView``
# read the columns and build nothing, so what has to be pinned here is that they
# return EXACTLY what the row returns, including the awkward cases: a stray key,
# a derived field the payload disagreed with, a graph node with no row, and a
# model whose ``nodes`` is still a plain dict.

def _unfrozen(nodes: dict, edges: list) -> GraphModel:
    """A GraphModel left in its build form — plain dict rows, plain DiGraph.

    ``compile_workbook`` works on one of these before ``freeze()``, and every
    hand-built model in the wider suite is one, so both branches of every caller
    below are live code.
    """
    model = GraphModel()
    for coord, row in nodes.items():
        model.nodes[coord] = dict(row)
        model.graph.add_node(coord)
    for u, v in edges:
        model.graph.add_edge(u, v)
    for coord, row in model.nodes.items():
        row["in_degree"] = model.graph.in_degree(coord)
        row["out_degree"] = model.graph.out_degree(coord)
    return model


def test_the_fast_path_returns_what_the_row_returns(synthetic):
    """Every field of every node, both ways. This is the whole contract."""
    nodes, edges, ref, model = synthetic
    store = model.nodes
    view = CG.fields_of(store)

    for coord in store:
        row = store[coord]
        for key in row:
            assert store.field(coord, key) == row[key], (coord, key)
            assert view[coord].get(key) == row[key], (coord, key)
            assert view[coord][key] == row[key], (coord, key)
            assert CG.node_field(store, coord, key) == row[key], (coord, key)


def test_the_fast_path_says_absent_the_way_the_old_expression_did(synthetic):
    """``(nodes.get(c) or {}).get(k, d)`` is the expression being replaced."""
    nodes, edges, ref, model = synthetic
    store = model.nodes

    assert store.field("S!NOPE", "value") is None
    assert store.field("S!NOPE", "value", "fallback") == "fallback"
    assert store.field(("unhashable",), "value", "fallback") == "fallback"
    assert store.index_of("S!NOPE") is None
    assert CG.fields_of(store).get("S!NOPE") is None
    assert CG.node_field(store, "S!NOPE", "sheet", "-") == "-"

    coord = next(iter(store))
    assert store.field(coord, "no_such_key") is None
    assert store.field(coord, "no_such_key", 7) == 7
    assert "no_such_key" not in CG.fields_of(store)[coord]

    # ``default`` means "no such row, or no such key" — never "the field is
    # empty". A row that has the key and holds None reads None, whatever the
    # default is, because that is what ``row.get(key, default)`` returns.
    empty = next(c for c in store if store[c]["named_range"] is None)
    assert store[empty].get("named_range", "X") is None
    assert store.field(empty, "named_range", "X") is None
    assert CG.fields_of(store)[empty].get("named_range", "X") is None
    sentinel = object()
    column = store.column("named_range", sentinel)
    assert column[store.index_of(empty)] is None
    assert sentinel not in column                      # every node here has a row


def test_the_fast_path_sees_what_a_write_through_wrote(synthetic):
    """Extras shadow the columns in ``_row``; they must shadow them here too."""
    nodes, edges, ref, model = synthetic
    store = model.nodes
    coord = "Climate!D3"

    row = store[coord]
    row["value"] = 3.5
    row["label"] = "Climate zone"          # no column — lands in _extras
    row["sheet"] = "Renamed"               # pins the old `cell` in _extras

    assert store.field(coord, "value") == 3.5
    assert store.field(coord, "label") == "Climate zone"
    assert store.field(coord, "sheet") == "Renamed"
    assert store.field(coord, "cell") == store[coord]["cell"] == "D3"
    assert CG.fields_of(store)[coord]["label"] == "Climate zone"
    assert "label" in CG.fields_of(store)[coord]


def test_a_stale_derived_field_is_read_the_same_way_by_both(synthetic):
    """The payload-disagrees case: ``_extras`` wins in ``_row``, so it wins here."""
    nodes = {"S!A1": _node("S!A1", in_degree=99, out_degree=99, cell="WRONG"),
             "S!A2": _node("S!A2")}
    graph, store = CG.build_compact(list(nodes.items()), [("S!A1", "S!A2")])

    for key in ("in_degree", "out_degree", "cell"):
        assert store.field("S!A1", key) == store["S!A1"][key]
    assert store.field("S!A1", "cell") == "WRONG"
    assert store.column("cell")[0] == "WRONG"


def test_a_field_row_is_read_only(synthetic):
    """The write-through path is ``NodeRow``; a second one would let them drift."""
    nodes, edges, ref, model = synthetic
    coord = next(iter(model.nodes))
    row = CG.fields_of(model.nodes)[coord]

    with pytest.raises(TypeError):
        row["value"] = 1
    assert row.get("value") == model.nodes[coord]["value"]
    assert bool(row) is True
    assert row.as_dict() == model.nodes[coord]
    with pytest.raises(KeyError):
        row["no_such_key"]


def test_a_column_is_the_field_of_every_row_in_node_order(synthetic):
    """A column is indexed by node POSITION, so its alignment is the contract."""
    nodes, edges, ref, model = synthetic
    store = model.nodes
    ids = store.node_ids()

    assert ids is model.graph.node_ids()          # the identity callers test
    for key in CG.NODE_FIELDS:
        column = store.column(key)
        assert len(column) == len(ids)
        for i, coord in enumerate(ids):
            assert column[i] == store[coord][key], (coord, key)


def test_a_column_marks_a_graph_node_that_has_no_row(synthetic):
    """An edge endpoint the payload never listed is a graph node with no row."""
    nodes = {"S!A1": _node("S!A1")}
    graph, store = CG.build_compact(list(nodes.items()), [("S!A1", "S!B9")])
    absent = object()

    column = store.column("sheet", absent)

    assert len(column) == graph.number_of_nodes() == 2
    assert column[0] == "S"
    assert column[1] is absent
    assert store.node_ids() is graph.node_ids()


def test_the_fields_view_is_a_no_op_on_a_plain_dict(synthetic):
    """Callers must not have to ask which form ``model.nodes`` is in."""
    nodes, edges, ref, model = synthetic
    plain = {c: dict(r) for c, r in nodes.items()}

    assert CG.fields_of(plain) is plain
    coord = next(iter(plain))
    assert CG.node_field(plain, coord, "sheet") == plain[coord]["sheet"]
    assert CG.node_field(plain, "S!NOPE", "sheet", "-") == "-"


def test_the_sheet_graph_is_the_same_through_the_columns_and_the_rows(synthetic):
    """``sheet_meta_graph`` has two paths now; they must not be able to differ."""
    from phpp import analysis

    nodes, edges, ref, model = synthetic
    build_form = _unfrozen(nodes, edges)

    assert model.nodes.node_ids() is model.graph.node_ids()   # the fast path ran
    assert not hasattr(build_form.nodes, "column")            # the slow one ran
    assert analysis.sheet_meta_graph(model) == analysis.sheet_meta_graph(build_form)
    assert analysis.sheet_meta_graph(model)["edges"]          # not vacuously equal


def test_the_sheet_subgraph_is_the_same_through_the_columns_and_the_rows(synthetic):
    """``subgraph_for_sheet`` reads one field of every row for its seed set."""
    from phpp.graph_engine import subgraph_for_sheet

    nodes, edges, ref, model = synthetic
    build_form = _unfrozen(nodes, edges)

    for sheet in ("Areas", "Climate", "NoSuchSheet"):
        mine = subgraph_for_sheet(model, sheet, depth=1)
        theirs = subgraph_for_sheet(build_form, sheet, depth=1)
        assert mine["total_nodes"] == theirs["total_nodes"], sheet
        assert sorted(n["id"] for n in mine["nodes"]) == sorted(
            n["id"] for n in theirs["nodes"]), sheet
        assert sorted(map(tuple, mine["edges"])) == sorted(
            map(tuple, theirs["edges"])), sheet
    assert subgraph_for_sheet(model, "Areas", depth=1)["total_nodes"] > 0


@pytest.mark.slow
def test_the_sheet_graph_does_not_build_a_row_per_edge_endpoint():
    """A timing guard on the real cache, because this runs on almost every turn.

    Measured 2026-08-24 on this machine, 3 reps: 2.32 s when every endpoint built
    its ten-key row, 0.57 s through ``field()``, 0.106 s through the columns —
    against 0.357 s for the dict form this graph replaced. The bound is loose on
    purpose; it fails only if the per-row build comes back.
    """
    from phpp import analysis

    model = GraphModel.load(_real_payload_path())
    analysis.sheet_meta_graph(model)                      # warm the interpreter
    best = min(_timed(lambda: analysis.sheet_meta_graph(model)) for _ in range(3))

    assert best < 1.0, f"{best:.2f} s — the per-row build is back"


def _timed(fn):
    import time
    start = time.perf_counter()
    fn()
    return time.perf_counter() - start


# ── one shared attribute dict, handed out read-only (GRAPH-2) ─────────────────

def test_a_node_attribute_write_raises_instead_of_poisoning_every_node(synthetic):
    """``G.nodes[a] is G.nodes[b]`` is True here — so the dict must not be one.

    Proven on the real graph before the fix: ``g.nodes[a]["poison"] = 1`` became
    visible on all 592,804 nodes and on every edge, and read as data. Nothing
    writes a node attribute today; this is what makes the first caller that tries
    find out.
    """
    nodes, edges, ref, model = synthetic
    g = model.graph
    a, b = list(g)[0], list(g)[1]
    u, v = edges[0]

    assert g.nodes[a] is g.nodes[b]
    assert g[u][v] is g.nodes[a]

    with pytest.raises(TypeError):
        g.nodes[a]["poison"] = 1
    with pytest.raises(TypeError):
        g[u][v]["poison"] = 1
    with pytest.raises(AttributeError):
        g.nodes[a].update({"poison": 1})

    assert dict(g.nodes[b]) == {}
    assert dict(g[u][v]) == {}
    assert g.nodes[a] == {}          # still equal to the empty dict it replaced
    assert len(g.nodes[a]) == 0


# ── what the generics can and cannot do (GRAPH-3) ─────────────────────────────

def test_the_class_is_constructible_with_no_arguments():
    """``G.__class__()`` is the first thing every NetworkX generic calls."""
    empty = CG.CompactGraph()

    assert empty.number_of_nodes() == 0
    assert empty.number_of_edges() == 0
    assert list(empty) == [] and list(empty.edges()) == []
    assert nx.is_directed_acyclic_graph(empty) is True


def test_the_rebuilding_generics_refuse_rather_than_report_an_empty_graph(synthetic):
    """The docstring used to claim "every generic NetworkX algorithm" works.

    It does not, and the way it failed was the dangerous way:
    ``g.reverse(copy=False)`` builds a bare graph of this class and filters its
    ``_node``/``_adj``, but the fast methods answer from the CSR arrays, which on
    that object are empty — so it returned a graph reporting 0 nodes and raised
    nothing at all.
    """
    nodes, edges, ref, model = synthetic
    g = model.graph

    for call in (lambda: g.subgraph(list(g)[:3]),
                 lambda: g.edge_subgraph(edges[:3]),
                 lambda: g.reverse(copy=False),
                 lambda: g.reverse(copy=True),
                 lambda: g.to_undirected(),
                 lambda: g.to_directed()):
        with pytest.raises(NotImplementedError):
            call()

    # copy() is the way out, and it is a real, mutable, generic-friendly graph.
    plain = g.copy()
    assert type(plain) is nx.DiGraph
    assert list(plain) == list(ref) and list(plain.edges()) == list(ref.edges())
    assert list(plain.reverse(copy=True).edges()) == list(ref.reverse(copy=True).edges())
    assert list(nx.topological_sort(plain.subgraph(list(plain)[:5]))) == list(
        nx.topological_sort(ref.subgraph(list(ref)[:5])))


# ── bulk iteration and the bulk field accessors (GRAPH-1, repair round) ───────
#
# The first pass at GRAPH-1 fixed ``sheet_meta_graph`` and left the whole-graph
# scan alone: ``for coord, row in model.nodes.items()`` builds 592,804 ten-key
# rows through ``Mapping.items``, and eight of ten keys are thrown away by every
# caller in the repo.
#
# Measured on the real EN V10.6 cache, two independent passes of 3 reps each,
# medians (the spread is the machine, not the change — every sha below is
# identical before and after):
#
#                                   before        after       dict form replaced
#     nodes.items() full scan ..... 0.50-0.53 s   0.33 s      0.023 s
#     nodes.values() full scan .... 0.49 s        0.32 s      —
#     {c: r["value"] for ...} ..... 0.57-0.60 s   0.40-0.42 s 0.049-0.060 s
#     .. via field_map ............   —           0.039-0.043 s
#     one field of every row ...... 0.54-0.56 s   0.34 s      0.034 s
#     .. via iter_fields ..........   —           0.035 s
#
# So the bare scan stays ~14x the dict form, and that gap is the trade this
# module makes rather than a defect left lying: materialised beside the compact
# store, those rows cost +222 MB of RSS on this machine (twice measured, 283 ->
# 506 MB). The two shapes callers actually use land where the dict form was —
# ``field_map`` below it, ``iter_fields`` level with it — at no memory. What is
# pinned below is that none of it changed an answer, and that
# ``items()``/``values()`` are still real views rather than generators.

def _abc_items(store):
    """``Mapping.items`` — literally the implementation this replaced."""
    from collections.abc import ItemsView
    return ItemsView(store)


def test_bulk_iteration_yields_exactly_the_rows_the_row_path_yields(synthetic):
    nodes, edges, ref, model = synthetic
    store = model.nodes

    fast = list(store.items())
    slow = list(_abc_items(store))

    assert [c for c, _ in fast] == [c for c, _ in slow] == list(store)
    assert [dict(r) for _, r in fast] == [dict(r) for _, r in slow]
    assert [dict(r) for r in store.values()] == [dict(r) for _, r in slow]
    for coord, row in fast:
        assert dict(row) == dict(store[coord]), coord


def test_items_and_values_are_still_views_not_generators(synthetic):
    nodes, edges, ref, model = synthetic
    store = model.nodes
    coord = next(iter(store))
    row = dict(store[coord])

    items, values = store.items(), store.values()

    # A generator would have none of this, and callers of a dict had all of it.
    assert len(items) == len(store) and len(values) == len(store)
    assert (coord, row) in items
    assert (coord, {"not": "the row"}) not in items
    assert ("S!NOPE", row) not in items
    assert row in values
    assert {"not": "the row"} not in values
    # Set algebra: available on the ABC, and unusable here for the same reason it
    # was unusable on the dict of dicts this replaced — a row is not hashable.
    # What must hold is that it is the SAME operation, not that it works.
    from collections.abc import ItemsView, ValuesView
    assert isinstance(items, ItemsView) and isinstance(values, ValuesView)
    assert type(items).__and__ is ItemsView.__and__
    with pytest.raises(TypeError):
        items & {(coord, row)}
    assert list(items) == list(store.items())           # re-iterable, not spent


def test_a_row_from_the_bulk_path_still_writes_through(synthetic):
    """The bulk loop builds ``NodeRow`` by hand; the write-back must survive it."""
    nodes, edges, ref, model = synthetic
    store = model.nodes
    coord, row = next(iter(store.items()))

    row["value"] = "written in bulk"
    row["brand_new"] = 42

    assert store[coord]["value"] == "written in bulk"
    assert store[coord]["brand_new"] == 42
    assert store.field(coord, "value") == "written in bulk"
    assert isinstance(row, dict) and json.dumps(dict(row))


def test_the_bulk_path_carries_extras_exactly_as_the_row_path_does():
    """A stray key, a stale derived field, and a shadowed column."""
    rows = {"S!A1": _node("S!A1", in_degree=99, cell="WRONG", value=1),
            "S!A2": _node("S!A2", value=2)}
    rows["S!A1"]["label"] = "a key no column has"

    graph, store = CG.build_compact(list(rows.items()), [("S!A1", "S!A2")])

    fast = dict(store.items())
    slow = {c: dict(r) for c, r in _abc_items(store)}
    assert {c: dict(r) for c, r in fast.items()} == slow
    assert fast["S!A1"]["in_degree"] == 99
    assert fast["S!A1"]["cell"] == "WRONG"
    assert fast["S!A1"]["label"] == "a key no column has"


def test_iter_fields_is_the_items_scan_with_the_row_left_out(synthetic):
    nodes, edges, ref, model = synthetic
    store = model.nodes

    for keys in (("sheet",), ("formula", "value"), ("id", "cell", "named_range")):
        want = [(c, *(r[k] for k in keys)) for c, r in _abc_items(store)]
        assert list(store.iter_fields(*keys)) == want
        assert list(CG.iter_fields(store, *keys)) == want
        assert list(CG.iter_fields(CG.fields_of(store), *keys)) == want


def test_iter_fields_and_field_map_agree_with_the_plain_dict_form(synthetic):
    """The same call on an unfrozen model must give the same answer."""
    nodes, edges, ref, model = synthetic
    plain = _unfrozen(nodes, edges)

    assert (list(CG.iter_fields(plain.nodes, "sheet", "value"))
            == list(CG.iter_fields(model.nodes, "sheet", "value")))
    assert CG.field_map(plain.nodes, "value") == CG.field_map(model.nodes, "value")


def test_a_key_no_column_has_reads_the_default_in_bulk(synthetic):
    nodes, edges, ref, model = synthetic
    store = model.nodes

    assert all(v is None for _c, v in store.iter_fields("no_such_key"))
    assert all(v == "-" for _c, v in store.iter_fields("no_such_key", default="-"))
    assert set(store.field_map("no_such_key", "-").values()) == {"-"}


def test_the_bulk_accessors_never_invent_a_row_for_a_graph_only_node():
    """``dict(zip(node_ids(), column(k)))`` would; ``field_map`` must not."""
    rows = {"S!A1": _node("S!A1", value=1)}
    graph, store = CG.build_compact(list(rows.items()), [("S!A1", "S!B9")])

    assert "S!B9" in graph and "S!B9" not in store
    assert store.field_map("value") == {"S!A1": 1}
    assert [c for c, _v in store.iter_fields("value")] == ["S!A1"]
    assert len(store.column("value")) == graph.number_of_nodes()   # the trap


def test_value_at_is_the_expression_formula_eval_spells_out(synthetic):
    """``(nodes.get(c) or {}).get("value")`` — including where it is ambiguous."""
    nodes, edges, ref, model = synthetic
    store = model.nodes
    view = CG.fields_of(store)

    for coord in store:
        want = (store.get(coord) or {}).get("value")
        assert store.value_at(coord) == want, coord
        assert view.value_at(coord) == want, coord
        assert CG.value_reader(store)(coord) == want, coord
        assert CG.value_reader(view)(coord) == want, coord

    assert store.value_at("S!NOPE") is None
    assert store.value_at(("unhashable",)) is None
    assert view.value_at("S!NOPE") is None


def test_value_at_reads_a_write_through_and_a_shadowing_extra(synthetic):
    nodes, edges, ref, model = synthetic
    store = model.nodes
    coord = next(iter(store))

    store[coord]["value"] = "after the write"
    assert store.value_at(coord) == "after the write"

    store._extras.setdefault(coord, {})["value"] = "shadowed"
    assert store.value_at(coord) == "shadowed" == store[coord]["value"]


def test_value_reader_on_a_plain_dict_is_the_closure_it_replaces(synthetic):
    nodes, edges, ref, model = synthetic
    plain = _unfrozen(nodes, edges).nodes
    read = CG.value_reader(plain)

    for coord, row in plain.items():
        assert read(coord) == row["value"], coord
    assert read("S!NOPE") is None


def test_the_field_view_reads_a_field_the_way_the_store_does(synthetic):
    """``analysis._field_reader`` dispatches on ``field``; a view must have one."""
    nodes, edges, ref, model = synthetic
    store = model.nodes
    view = CG.fields_of(store)

    for coord in list(store)[:50]:
        for key in ("sheet", "value", "formula", "named_range", "no_such_key"):
            assert view.field(coord, key) == store.field(coord, key), (coord, key)
    assert view.field("S!NOPE", "value", "-") == "-"


def test_a_field_row_is_truthy_without_a_bool_method(synthetic):
    """It lost ``__bool__`` for speed; it must not have lost its truth value."""
    nodes, edges, ref, model = synthetic
    view = CG.fields_of(model.nodes)
    coord = next(iter(model.nodes))

    row = view[coord]
    assert bool(row) is True
    assert (row or {}) is row
    assert "__bool__" not in vars(CG.FieldRow)
    # A ``__len__`` would silently make an empty row falsy — the reason the
    # method was removed rather than replaced.
    assert "__len__" not in vars(CG.FieldRow)


@pytest.mark.slow
@pytest.mark.serial_perf
def test_the_whole_graph_scan_does_not_build_ten_keys_to_read_one():
    """A timing guard on the real cache for the accessors the callers should use.

    Measured 2026-08-24 on this machine, two passes of 3 reps, medians: the
    ``items()`` scan 0.50-0.53 s -> 0.33 s, and ``field_map("value")``
    0.039-0.043 s where the same answer through ``items()`` was 0.57-0.60 s. The
    bounds are loose on purpose; they fail only if a bulk accessor starts
    building rows again. Keep this wall-clock probe out of the parallel full
    gate: a 2026-09-26 run measured 0.2003 s against the 0.20 s ceiling while
    LibreOffice workers were recalculating; the isolated repeat passed.
    """
    model = GraphModel.load(_real_payload_path())
    store = model.nodes

    by_row = {c: (r or {}).get("value") for c, r in store.items()}
    best_map = min(_timed(lambda: store.field_map("value")) for _ in range(3))
    best_iter = min(_timed(lambda: list(store.iter_fields("sheet")))
                    for _ in range(3))

    assert store.field_map("value") == by_row
    assert best_map < 0.20, f"{best_map:.3f} s — field_map is building rows"
    assert best_iter < 0.20, f"{best_iter:.3f} s — iter_fields is building rows"
