"""J1 — the value-mediated join (INDEX/MATCH over 2-D lookup tables).

Fast tests on hand-built node maps.  No workbook is opened: the real-file
assertions live in ``TestMargeritaWorkbook`` (``test_phpp_bridge.py``, marked
``slow``), because ``*.xlsx``/``*.xlsm`` is gitignored and must not become a
fast dependency.

The join this pins: PHPP selects an assembly's U-value out of the Components
table with ``INDEX(table, MATCH(designation), col)``.  The parser folds the table
into one range node, so a U-value published into it reaches a dead end instead of
the ``Areas`` row that consumes it.  ``resolve_index_lookup`` resolves that
INDEX/MATCH *at current values* — requiring EXACTLY one designation hit AND the
selected cell's cached value to reproduce the consumer's — and the forward walk
takes the resulting ``precision: joined`` hop during traversal, without adding an
edge to the compiled DAG.
"""
from __future__ import annotations

import pytest

from app import phpp_bridge

pytestmark = pytest.mark.skipif(
    not phpp_bridge._PHPP_AVAILABLE, reason="phpp-graph extraction brain not importable"
)

analysis = phpp_bridge._analysis
HEATING = "Verification!I36"


def _node(value, formula=None):
    return {"value": value, "formula": formula}


def _model(nodes: dict[str, dict], edges: list[tuple[str, str]]):
    """A minimal GraphModel: ``{coord: {value, formula}}`` + edges."""
    model = analysis.GraphModel()
    for coord, meta in nodes.items():
        sheet, cell = coord.split("!", 1)
        model.nodes[coord] = {
            "id": coord, "sheet": sheet, "cell": cell,
            "value": meta.get("value"), "formula": meta.get("formula"),
            "taxonomy": "LEAF_INPUT", "category": "CATEGORY_A",
            "in_degree": 0, "out_degree": 0, "named_range": None,
        }
        model.graph.add_node(coord)
    for u, v in edges:
        model.graph.add_edge(u, v)
    return model


def _components_join_model(*, k_value=0.2, ac_value=0.2, g_keys=("01ud",),
                           gw_key=None, iw_value=1, add_kpi_edge=True):
    """The Components -> Areas INDEX/MATCH join in miniature.

    ``Components!K13`` mirrors the U-value, ``Areas!AC41`` selects it by
    designation via ``IW41 = MATCH(GW41, Components!G13:G512, 0)`` and the column
    ``(IX41-1)*4+2+3`` (= 5 -> column K).  Both cached values reproduce, so the
    join resolves to ``Components!K13 -> Areas!AC41``.
    """
    nodes = {
        "U-values!R25": _node(k_value),
        "Components!K13": _node(k_value, "=IF(ISNUMBER('U-values'!R25),'U-values'!R25,\"\")"),
        "Components!G13:CJ512": _node(None),
        "Areas!GW41": _node(gw_key if gw_key is not None else g_keys[0]),
        "Areas!IW41": _node(iw_value, "=IF($GW41<>\"\",MATCH($GW41,Components!$G$13:$G$512,0),\"\")"),
        "Areas!IX41": _node(1),
        "Areas!AC41": _node(ac_value,
                            "=INDEX(Components!$G$13:$CJ$512,IW41,(IX41-1)*4+2+3)"),
        HEATING: _node(15.0),
    }
    for i, key in enumerate(g_keys):
        nodes[f"Components!G{13 + i}"] = _node(key)
    edges = [
        ("U-values!R25", "Components!K13"),       # the mirror (already an edge)
        ("Components!G13:CJ512", "Areas!AC41"),   # INDEX reads the folded table
        ("Areas!IW41", "Areas!AC41"),
        ("Areas!IX41", "Areas!AC41"),
    ]
    if add_kpi_edge:
        edges.append(("Areas!AC41", HEATING))     # exact, so precision stays "joined"
    return _model(nodes, edges)


# ── the resolver ──────────────────────────────────────────────────────────────

class TestResolveIndexLookup:

    def test_resolves_to_the_value_verified_cell(self):
        model = _components_join_model()
        res = analysis.resolve_index_lookup(model, "Areas!AC41")
        assert res is not None
        assert res["target"] == "Components!K13"
        assert res["designation"] == "01ud"
        assert res["selectors"]["Areas!GW41"] == "01ud"

    def test_refuses_an_ambiguous_designation(self):
        """Two rows share the designation — a refusal, never a guess."""
        model = _components_join_model(g_keys=("01ud", "01ud"), iw_value=1)
        assert analysis.resolve_index_lookup(model, "Areas!AC41") is None

    def test_refuses_an_absent_designation(self):
        """The designation is not in the lookup column."""
        model = _components_join_model(g_keys=("99ud",), gw_key="01ud", iw_value=1)
        assert analysis.resolve_index_lookup(model, "Areas!AC41") is None

    def test_refuses_a_value_mismatch(self):
        """The selected cell must reproduce the consumer's cached value."""
        model = _components_join_model(k_value=0.2, ac_value=0.5)
        assert analysis.resolve_index_lookup(model, "Areas!AC41") is None

    def test_a_non_index_formula_is_not_a_join(self):
        model = _model(
            {"Sheet1!A1": _node(1, "=Sheet1!B1*2"), "Sheet1!B1": _node(0.5)},
            [("Sheet1!B1", "Sheet1!A1")],
        )
        assert analysis.resolve_index_lookup(model, "Sheet1!A1") is None


# ── the forward walk ──────────────────────────────────────────────────────────

class TestJoinedForwardCone:

    def test_the_join_reaches_the_kpi_with_joined_precision(self):
        model = _components_join_model()
        before = model.graph.number_of_edges()
        result = phpp_bridge.reachable_kpis(model, ["U-values!R25"])
        assert result["kpi_count"] == 1
        row = result["kpis"][0]
        assert row["coordinate"] == HEATING
        assert row["precision"] == "joined"
        assert "Components!K13→Areas!AC41" in row["reached_via"]
        assert row["resolved_under"].get("designation") == "01ud"
        assert model.graph.number_of_edges() == before  # nothing materialised

    def test_a_pure_membership_route_is_still_table(self):
        """The join must not relabel U3a's membership routes."""
        model = _components_join_model()
        # G13 is a designation key reached only by the MATCH/INDEX — but it is not
        # a value-verified join target, so a seed that only hops membership stays table.
        r = phpp_bridge.reachable_kpis(model, ["Areas!GW41"])
        assert r["kpi_count"] == 0  # GW41 feeds IW41, not AC41's value

    def test_the_components_mirror_is_reached_then_joined(self):
        """Seeding the U-value itself, the mirror is exact and the join carries it on."""
        model = _components_join_model()
        result = phpp_bridge.reachable_kpis(model, ["U-values!R25"])
        row = {r["coordinate"]: r for r in result["kpis"]}[HEATING]
        # the mirror U-values!R25 -> Components!K13 is a formula edge (exact); the
        # join is Components!K13 -> Areas!AC41, which the row names.
        assert row["hops"] == 1  # one join hop, no membership hop

    def test_a_severed_designation_keeps_the_kpi_unreached(self):
        """Ambiguity must not manufacture a route."""
        model = _components_join_model(g_keys=("01ud", "01ud"))
        result = phpp_bridge.reachable_kpis(model, ["U-values!R25"])
        assert result["kpi_count"] == 0


# ── 2-D range expansion (the U-values block seed) ─────────────────────────────

class TestTwoDimensionalExpansion:

    def _block_model(self):
        """``U-values!L8:R1265`` contains ``R25`` (mirrored into Components)."""
        nodes = {
            "U-values!L8:R1265": _node(None),
            "U-values!R25": _node(0.2),
            "Components!K13": _node(0.2, "=IF(ISNUMBER('U-values'!R25),'U-values'!R25,\"\")"),
            "Components!G13": _node("01ud"),
            "Components!G13:CJ512": _node(None),
            "Areas!GW41": _node("01ud"),
            "Areas!IW41": _node(1, "=IF($GW41<>\"\",MATCH($GW41,Components!$G$13:$G$512,0),\"\")"),
            "Areas!IX41": _node(1),
            "Areas!AC41": _node(0.2, "=INDEX(Components!$G$13:$CJ$512,IW41,(IX41-1)*4+2+3)"),
            HEATING: _node(15.0),
        }
        edges = [
            ("U-values!R25", "Components!K13"),
            ("Components!G13:CJ512", "Areas!AC41"),
            ("Areas!IW41", "Areas!AC41"),
            ("Areas!IX41", "Areas!AC41"),
            ("Areas!AC41", HEATING),
        ]
        return _model(nodes, edges)

    def test_seeding_the_block_reaches_the_kpi(self):
        model = self._block_model()
        result = phpp_bridge.reachable_kpis(model, ["U-values!L8:R1265"])
        assert result["kpi_count"] == 1
        row = result["kpis"][0]
        assert row["precision"] == "joined"
        assert "U-values!L8:R1265" in row["reached_via"]  # the expand marker

    def test_a_one_dimensional_range_is_not_expanded(self):
        """Expanding the designation labels would manufacture the string-selection path."""
        nodes = {
            "Areas!AA41:AA141": _node(None),
            "Areas!AA41": _node("01ud-Ground Floor Slab"),
            "Areas!GW41": _node("01ud", "=IF($AA41=\"\",\"\",LEFT($AA41,4))"),
            "Areas!IW41": _node(1, "=MATCH($GW41,Components!$G$13:$G$512,0)"),
            "Areas!AC41": _node(0.2, "=INDEX(Components!$G$13:$CJ$512,IW41,5)"),
            "Components!G13": _node("01ud"),
            "Components!K13": _node(0.2),
            "Components!G13:CJ512": _node(None),
            HEATING: _node(15.0),
        }
        edges = [
            ("Areas!AA41", "Areas!GW41"),
            ("Areas!GW41", "Areas!IW41"),
            ("Areas!IW41", "Areas!AC41"),
            ("Components!G13:CJ512", "Areas!AC41"),
            ("Areas!AC41", HEATING),
        ]
        model = _model(nodes, edges)
        assert phpp_bridge.reachable_kpis(model, ["Areas!AA41:AA141"])["kpi_count"] == 0


def test_a_precomputed_selector_hides_its_ambiguity_and_is_followed_anyway():
    """PHPP rarely inlines the MATCH, which is what kept the evaluator out.

    The dominant shape is INDEX(Components!$G$13:$CJ$512, IW41, ...), where the
    row selector is a PRECOMPUTED cell. Evaluating the consumer reads IW41's
    cached VALUE, so the ambiguity deciding whether the hop identifies a row
    lives one cell away and was invisible. The evaluator now follows that hop.
    """
    from phpp import analysis as A

    def _flag(keys):
        model = _components_join_model(g_keys=keys)
        for _t, entries in A.joined_consumers(model).items():
            for _c, meta in entries:
                if meta.get("verified_by") == "value_reproduction":
                    return meta.get("ambiguous_key")
        return None

    assert _flag(("01ud", "01ud")) is True, "a duplicated designation went unnoticed"
    assert _flag(("01ud", "02ud")) is False, "a unique key was called ambiguous"


def test_a_reloaded_model_keeps_the_names_its_formulas_reference():
    """GraphModel.named_ranges was populated at compile and serialized nowhere.

    The names themselves ARE persisted — relationally, in phpp_named_ranges,
    which is why KnowledgeModel's copy survives with all 2,212. The GraphModel's
    second copy did not, so every model returning from the store or the gzip
    cache had 0, and anything resolving a table BY NAME —
    INDEX(Komponenten_User_Waermerueckgewinnungsgeraet, ...) — was silently
    unresolvable from the moment a file was cached.

    Measured note: on the reference workbook the join count is identical either
    way (5,317). This closes a class of silent failure rather than moving a
    number, and that is the honest claim.
    """
    from types import SimpleNamespace

    from app import phpp_brain

    graph = SimpleNamespace(named_ranges={})
    knowledge = SimpleNamespace(named_ranges={"Klima_Standort": "Climate!D12"})
    phpp_brain._rehydrate_graph_names(graph, knowledge)
    assert graph.named_ranges == {"Klima_Standort": "Climate!D12"}

    # An already-populated graph is never overwritten by the sidecar.
    graph2 = SimpleNamespace(named_ranges={"A": "S!A1"})
    phpp_brain._rehydrate_graph_names(graph2, knowledge)
    assert graph2.named_ranges == {"A": "S!A1"}
