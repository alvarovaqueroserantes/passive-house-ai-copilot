"""W3 — the one-call contributor table (``app/kpi_breakdown``).

Two tiers, same split as ``test_resolve_input``:

* The **fast** tests are CI-real.  They run against hand-built node maps
  transcribed from the real ``Heating`` sheet — formula text and cached value both
  — so a failure means the *derivation rule* changed, not that a fixture drifted.
  ``.gitignore`` excludes ``*.xlsx``, so a committed workbook is not an option.
* The ``slow`` tests re-run the same assertions against the real PHPP_EN_V10.6
  workbooks and are the manual proof of the numbers quoted in the module
  docstring.  The default run skips them.

The fixture below is the measured chain from ``Verification!I36`` down to
``Heating!SUM(O14:O25)``, with the empty element rows kept in, because "the table
has holes in it" is a property the rule has to survive.
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import kpi_breakdown as KB


# ── fixtures ──────────────────────────────────────────────────────────────────

def _node(coord, value=None, formula=None):
    sheet, cell = coord.split("!", 1)
    return {"id": coord, "sheet": sheet, "cell": cell, "value": value,
            "formula": formula}


def _graph(nodes: dict, edges=()):
    """A graph-shaped object: ``.nodes`` for values, ``.graph`` for predecessors."""
    import networkx as nx

    g = nx.DiGraph()
    g.add_nodes_from(nodes)
    g.add_edges_from(edges)
    return SimpleNamespace(nodes=nodes, graph=g)


def _element_row(row: int, label, area, u_value, value, *, factor=1.0, kkh=85.85):
    """One ``G*I*K*M`` transmission row, exactly as the Heating sheet writes it."""
    return {
        f"Heating!G{row}": _node(f"Heating!G{row}", area),
        f"Heating!I{row}": _node(f"Heating!I{row}", u_value),
        f"Heating!K{row}": _node(f"Heating!K{row}", factor),
        f"Heating!M{row}": _node(f"Heating!M{row}", kkh),
        f"Heating!O{row}": _node(
            f"Heating!O{row}", value,
            f'=IF(AND(G{row}<>"",M{row}<>""),G{row}*I{row}*K{row}*M{row},"")'),
    }, {
        f"Heating!G{row}": {"label": label, "unit": "m²"},
        f"Heating!I{row}": {"label": label, "unit": "W/(m²K)"},
        f"Heating!K{row}": {"label": label, "column_header": "factor"},
        f"Heating!M{row}": {"label": label, "column_header": "kKh/a"},
        f"Heating!O{row}": {"row_label": label, "label": label, "unit": "kWh/a"},
    }


#: (row, label, area, U, value) — the seven populated rows of the real file.
_ELEMENTS = [
    (14, "External wall - ambient", 166.2, 0.1937, 2763.6536839192872),
    (16, "Roof / ceiling - ambient", 67.07, 0.2877, 1656.4284951354327),
    (17, "Floor slab / basement ceiling", 67.07, 0.2044, 861.2550632263851),
    (21, "Windows", 41.60997988724457, 1.4009660431446376, 5004.341717605536),
    (23, "Thermal bridges ambient (length/m)", 36.73, 0.01, 31.53136494191332),
    (24, "Perimeter thermal bridges (length/m)", 74.0, 0.04, 185.93850111833387),
    (25, "Thermal bridges ground (length/m)", 1.0, 0.49, 30.78035998242689),
]
_QT = 10533.929185929315
_QV = 889.0652917967699


def _heating_fixture():
    nodes: dict = {}
    ctx: dict = {}
    for row, label, area, u_value, value in _ELEMENTS:
        n, c = _element_row(row, label, area, u_value, value)
        nodes.update(n)
        ctx.update(c)
    # The empty element rows are real and are kept: the rule must skip them.
    for row in (15, 18, 19, 20, 22):
        nodes[f"Heating!O{row}"] = _node(
            f"Heating!O{row}", None,
            f'=IF(AND(G{row}<>"",M{row}<>""),G{row}*I{row}*K{row}*M{row},"")')

    nodes.update({
        "Verification!I36": _node("Verification!I36", 80.98774080038167,
                                  '=IF(ISNUMBER(Heating!Q78),Heating!Q78,"")'),
        "Heating!Q78": _node("Heating!Q78", 80.98774080038167,
                             '=IF(AND(ISNUMBER(O10),ISNUMBER(O78),O9>0),O78/O9,"")'),
        "Heating!O9": _node("Heating!O9", 88.7, "='Annual heating'!O8"),
        "Heating!O10": _node("Heating!O10", 132.0),
        "Heating!O78": _node("Heating!O78", 7183.612608993854,
                             '=IF(ISNUMBER(O45),O45-O74,"")'),
        "Heating!O45": _node("Heating!O45", 11422.994477726084, "=(I45+K45)*M45"),
        "Heating!I45": _node("Heating!I45", _QT, "=O27"),
        "Heating!K45": _node("Heating!K45", _QV, "=O43"),
        "Heating!M45": _node("Heating!M45", 1),
        "Heating!O27": _node("Heating!O27", _QT,
                             '=IF(ISNUMBER(AG97),SUM(O14:O25),"")'),
        "Heating!O43": _node("Heating!O43", _QV, "=SUM(O40:O41)"),
        "Heating!O40": _node("Heating!O40", _QV, '=IF(G40="","",G40*I40*K40*M40)'),
        "Heating!O41": _node("Heating!O41", 0.0, '=IF(G41="","",G41*I41*K41*M41)'),
        "Heating!G40": _node("Heating!G40", 221.75),
        "Heating!I40": _node("Heating!I40", 0.1415),
        "Heating!K40": _node("Heating!K40", 0.33),
        "Heating!M40": _node("Heating!M40", 85.85),
        "Heating!O74": _node("Heating!O74", 4239.38186873223, "=O72*O69"),
        "Heating!O72": _node("Heating!O72", 0.9442113452184814),
        "Heating!O69": _node("Heating!O69", 4489.865420703326, "=O61+O65"),
        "Heating!O61": _node("Heating!O61", 2771.7099807033255, "=SUM(O54:O56)"),
        "Heating!O65": _node("Heating!O65", 1718.1554400000002, "=G65*I65*K65*M65"),
        "Heating!O54": _node("Heating!O54", 371.3576),
        "Heating!O55": _node("Heating!O55", 190.7078),
        "Heating!O56": _node("Heating!O56", 1170.1388),
    })
    ctx.update({
        "Verification!I36": {"label": "Heating demand", "row_label": "Heating demand"},
        "Heating!O27": {"row_label": "Total transmission heat losses QT",
                        "label": "Total transmission heat losses QT"},
        "Heating!O43": {"row_label": "Total ventilation heat losses QV",
                        "label": "Total ventilation heat losses QV"},
        "Heating!O61": {"row_label": "Total available solar heat gains QS",
                        "label": "Total available solar heat gains QS"},
        "Heating!O9": {"row_label": "Treated floor area ATFA:",
                       "label": "Treated floor area ATFA:"},
        "Heating!O40": {"row_label": "Ventilation losses ambient QV",
                        "label": "Ventilation losses ambient QV", "unit": "kWh/a"},
        "Heating!O41": {"row_label": "Ventilation losses ground QV,e",
                        "label": "Ventilation losses ground QV,e", "unit": "kWh/a"},
        "Heating!G40": {"unit": "m³"}, "Heating!I40": {"unit": "1/h"},
        "Heating!O54": {"row_label": "North", "label": "North", "unit": "kWh/a"},
        "Heating!O55": {"row_label": "East", "label": "East", "unit": "kWh/a"},
        "Heating!O56": {"row_label": "South", "label": "South", "unit": "kWh/a"},
    })
    return _graph(nodes), SimpleNamespace(cell_context=ctx, labels={})


@pytest.fixture
def heating():
    return _heating_fixture()


# ── the two chains an empty answer is made of ─────────────────────────────────
#
# Both are transcribed cell by cell out of the compiled reference graph
# (`ai-svc/phpp-graph/build/compiled_graph.json.gz`, 589,838 nodes) — formula text,
# cached value and label — the same discipline `_heating_fixture` follows and for
# the same reason: `.gitignore` excludes `*.xlsx`, so the workbook cannot be
# committed, and a fixture invented to fit the code proves only that the code
# agrees with itself. The `slow` tests at the foot of this module re-run these
# assertions against the workbook itself.
#
# They are the two OPPOSITE ways `groups: []` arises, which is the whole point:
# one is a limit of this module, the other is a fact about the workbook.

def _overheating_fixture():
    """``Verification!I40`` — 7 cells, blocked by a SUMPRODUCT.

    ``Summer!F159:T159`` and ``Summer!F95:T95`` are deliberately NOT nodes: the
    compiled graph has no node for either (measured — ``nodes.get()`` returns
    ``None`` for both), which is the same fact CLAUDE.md records as the collapsed
    range having no membership edges. The walk still counts them, so ``visited``
    is 7 here exactly as it is on the real graph.
    """
    nodes = {
        "Verification!I40": _node(
            "Verification!I40", 0.273972602739726,
            '=IF(AB30,"-",IF(ISNUMBER(Summer!I62),Summer!I62*100,""))'),
        "Verification!AB30": _node("Verification!AB30", False, '=N30="x"'),
        "Verification!N30": _node("Verification!N30", None),
        "Summer!I62": _node(
            "Summer!I62", 0.0027397260273972603,
            '=IF(AND(O6>0,ISNUMBER(D9),ISNUMBER(V159)),V159,"")'),
        "Summer!V159": _node("Summer!V159", 0.0027397260273972603,
                             "=SUMPRODUCT(F159:T159,F95:T95)/SUM(F95:T95)"),
    }
    labels = {
        "Verification!I40": "Frequency of overheating (> 25 °C)",
        "Verification!AB30": "User-defined",
        "Verification!N30": "Mechanical cooling:",
        "Summer!I62": "Frequency of overheating hJ ³ Jmax",
        "Summer!V159": "Endergebnis: Übertemperaturhäufigkeit",
    }
    return _graph(nodes), SimpleNamespace(labels=labels)


def _n50_fixture():
    """``Verification!I43`` — 7 cells, a pass-through to one typed variant cell.

    The counter-example that keeps the reason honest. ``Variants!E839`` reads a
    100-cell range, and it is NOT an aggregation: ``INDEX`` picks the column of the
    active variant. Reporting it as an unread aggregation would assert that the
    airtightness result has a contributor table, for a number somebody typed once.
    """
    nodes = {
        "Verification!I43": _node(
            "Verification!I43", 0.6,
            '=IF(ISNUMBER(Ventilation!M23),Ventilation!M23,"")'),
        "Ventilation!M23": _node("Ventilation!M23", 0.6, "=D23"),
        "Ventilation!D23": _node("Ventilation!D23", 0.6, "=Variants!E839"),
        "Variants!E839": _node(
            "Variants!E839", 0.6,
            '=IF(INDEX(F839:DA839,$E$9+1)="","",INDEX(F839:DA839,$E$9+1))'),
        "Variants!F839:DA839": _node("Variants!F839:DA839", None),
        "Variants!E9": _node("Variants!E9", 1,
                             '=IF(E8<>"",VALUE(LEFT(E8,FIND("-",E8)-1)),"")'),
        "Variants!E8": _node("Variants!E8", "1-Baseline"),
    }
    labels = {
        "Verification!I43": "Pressurisation test result n50",
        "Ventilation!M23": "n50",
        "Ventilation!D23": "Air change rate from pressurisation test (n50)",
        "Variants!E839": "Air change rate at pressurisation test (n50)",
        "Variants!E9": "Units",
        "Variants!E8": "Select the active variant here  >>>>>>>",
    }
    return _graph(nodes), SimpleNamespace(labels=labels)


@pytest.fixture
def overheating():
    return _overheating_fixture()


@pytest.fixture
def n50():
    return _n50_fixture()


def _group(result, coordinate):
    for grp in result["groups"]:
        if grp["coordinate"] == coordinate:
            return grp
    raise AssertionError(f"{coordinate} not in "
                         f"{[g['coordinate'] for g in result['groups']]}")


# ── the shape of the answer ───────────────────────────────────────────────────

def test_one_call_returns_the_whole_transmission_table_with_labels(heating):
    """Test 1's ten ``explain_number`` calls, collapsed into one result."""
    graph, knowledge = heating

    out = KB.kpi_breakdown(graph, coordinate="Verification!I36", knowledge=knowledge)

    qt = _group(out, "Heating!O27")
    assert qt["label"] == "Total transmission heat losses QT"
    assert qt["total"] == pytest.approx(_QT)
    assert qt["row_count"] == 7, "the five empty element rows must not become rows"
    assert [c["label"] for c in qt["contributors"]] == [
        "Windows",
        "External wall - ambient",
        "Roof / ceiling - ambient",
        "Floor slab / basement ceiling",
        "Perimeter thermal bridges (length/m)",
        "Thermal bridges ambient (length/m)",
        "Thermal bridges ground (length/m)",
    ]


def test_every_row_carries_coordinate_value_unit_and_share(heating):
    graph, knowledge = heating

    out = KB.kpi_breakdown(graph, coordinate="Verification!I36", knowledge=knowledge)

    windows = _group(out, "Heating!O27")["contributors"][0]
    assert windows["coordinate"] == "Heating!O21"
    assert windows["value"] == pytest.approx(5004.341717605536)
    assert windows["unit"] == "kWh/a"
    assert windows["share"] == pytest.approx(5004.341717605536 / _QT)
    assert windows["share"] == pytest.approx(0.475, abs=0.001)


def test_the_area_and_the_u_value_come_back_with_the_row(heating):
    """The six extra calls Test 1 spent fetching one number at a time."""
    graph, knowledge = heating

    out = KB.kpi_breakdown(graph, coordinate="Verification!I36", knowledge=knowledge)

    windows = _group(out, "Heating!O27")["contributors"][0]
    by_coord = {i["coordinate"]: i for i in windows["inputs"]}
    assert by_coord["Heating!G21"]["value"] == pytest.approx(41.60997988724457)
    assert by_coord["Heating!G21"]["unit"] == "m²"
    assert by_coord["Heating!I21"]["value"] == pytest.approx(1.4009660431446376)
    assert by_coord["Heating!I21"]["unit"] == "W/(m²K)"
    assert all(i["source"] == "input" for i in windows["inputs"])


def test_the_normalizer_is_named_so_kwh_per_a_can_be_converted(heating):
    graph, knowledge = heating

    out = KB.kpi_breakdown(graph, coordinate="Verification!I36", knowledge=knowledge)

    assert out["normalizer"]["coordinate"] == "Heating!O9"
    assert out["normalizer"]["value"] == pytest.approx(88.7)
    assert out["normalizer"]["label"] == "Treated floor area ATFA:"


def test_ventilation_and_solar_tables_come_in_the_same_call(heating):
    graph, knowledge = heating

    out = KB.kpi_breakdown(graph, coordinate="Verification!I36", knowledge=knowledge)

    assert _group(out, "Heating!O43")["total"] == pytest.approx(_QV)
    assert _group(out, "Heating!O61")["total"] == pytest.approx(2771.7099807033255)


def test_a_zero_row_is_kept_and_gets_a_zero_share(heating):
    graph, knowledge = heating

    out = KB.kpi_breakdown(graph, coordinate="Verification!I36", knowledge=knowledge)

    ground = _group(out, "Heating!O43")["contributors"][-1]
    assert ground["coordinate"] == "Heating!O41"
    assert ground["value"] == 0.0
    assert ground["share"] == 0.0


# ── the derivation rules ──────────────────────────────────────────────────────

def test_roll_up_aggregations_are_dropped_in_favour_of_the_table_beneath(heating):
    """``O69 = O61+O65`` would double-count the solar table that is ``O61``."""
    graph, knowledge = heating

    out = KB.kpi_breakdown(graph, coordinate="Verification!I36", knowledge=knowledge)

    assert "Heating!O69" not in [g["coordinate"] for g in out["groups"]]
    assert any("Heating!O69" in note for note in out["notes"])


def test_a_dropped_roll_up_still_appears_in_the_path_so_the_chain_stays_openable(heating):
    graph, knowledge = heating

    out = KB.kpi_breakdown(graph, coordinate="Verification!I36", knowledge=knowledge)

    path = [p["coordinate"] for p in _group(out, "Heating!O61")["path"]]
    assert path[0] == "Verification!I36"
    assert "Heating!O69" in path


def test_a_product_of_two_subtotals_is_not_a_contributor_table(heating):
    """``Heating!O45 = (I45+K45)*M45`` — its ``+`` is not top-level."""
    graph, knowledge = heating

    out = KB.kpi_breakdown(graph, coordinate="Verification!I36", knowledge=knowledge)

    assert "Heating!O45" not in [g["coordinate"] for g in out["groups"]]


@pytest.mark.parametrize("formula,payload", [
    ('=IF(AND(G14<>"",M14<>""),G14*I14*K14*M14,"")', "G14*I14*K14*M14"),
    ('=IF(G40="","",G40*I40*K40*M40)', "G40*I40*K40*M40"),
    ('=IF(ISNUMBER(AG97),SUM(O14:O25),"")', "SUM(O14:O25)"),
    ("=O61+O65", "O61+O65"),
])
def test_display_guards_are_stripped_in_both_argument_orders(formula, payload):
    assert KB._strip_guard(KB._body(formula)) == payload


def test_a_plus_chain_is_a_table_but_a_bracketed_one_is_not():
    assert KB._plus_terms("O61+O65", "Heating") == ["Heating!O61", "Heating!O65"]
    assert KB._plus_terms("(I45+K45)*M45", "Heating") == []
    assert KB._plus_terms("O78-O74", "Heating") == []


def test_a_repeated_label_is_a_series_and_never_outranks_a_real_table():
    """``SUM(T117:V117)`` is twelve months of one quantity, not three contributors."""
    nodes = {
        "Heating!AG117": _node("Heating!AG117", 6.0, "=SUM(T117:V117)"),
        "Heating!T117": _node("Heating!T117", 1.0),
        "Heating!U117": _node("Heating!U117", 2.0),
        "Heating!V117": _node("Heating!V117", 3.0),
    }
    ctx = {c: {"label": "Heizwärme", "row_label": "Heizwärme"}
           for c in ("Heating!T117", "Heating!U117", "Heating!V117")}
    graph = _graph(nodes)
    knowledge = SimpleNamespace(cell_context=ctx, labels={})

    out = KB.kpi_breakdown(graph, coordinate="Heating!AG117", knowledge=knowledge)

    assert _group(out, "Heating!AG117")["series"] is True


def test_distinct_labels_make_a_real_contributor_table(heating):
    graph, knowledge = heating

    out = KB.kpi_breakdown(graph, coordinate="Verification!I36", knowledge=knowledge)

    assert _group(out, "Heating!O27")["series"] is False


# ── honest degradation ────────────────────────────────────────────────────────

def test_an_unpopulated_table_returns_no_rows_and_says_so_rather_than_crashing():
    """The template workbook's case: the chain exists, the numbers do not."""
    nodes = {
        "Verification!I36": _node("Verification!I36", None,
                                  '=IF(ISNUMBER(Heating!Q78),Heating!Q78,"")'),
        "Heating!Q78": _node("Heating!Q78", None,
                             '=IF(ISNUMBER(O27),O27/O9,"")'),
        "Heating!O9": _node("Heating!O9", 0),
        "Heating!O27": _node("Heating!O27", None, "=SUM(O14:O16)"),
        "Heating!O14": _node("Heating!O14", None, '=IF(G14<>"",G14*I14,"")'),
        "Heating!O15": _node("Heating!O15", None, '=IF(G15<>"",G15*I15,"")'),
        "Heating!O16": _node("Heating!O16", None, '=IF(G16<>"",G16*I16,"")'),
    }

    out = KB.kpi_breakdown(_graph(nodes), coordinate="Verification!I36")

    assert out["groups"] == []
    assert any("no populated contributor table" in n for n in out["notes"])


def test_a_zero_normalizer_never_produces_a_division(heating):
    """A template has ATFA 0; a share must be absent, not an exception."""
    graph, _knowledge = heating
    graph.nodes["Heating!O27"] = _node("Heating!O27", 0.0,
                                       '=IF(ISNUMBER(AG97),SUM(O14:O25),"")')
    for row, *_rest in _ELEMENTS:
        graph.nodes[f"Heating!O{row}"] = _node(
            f"Heating!O{row}", 0.0,
            f'=IF(AND(G{row}<>"",M{row}<>""),G{row}*I{row}*K{row}*M{row},"")')

    out = KB.kpi_breakdown(graph, coordinate="Verification!I36")

    qt = _group(out, "Heating!O27")
    assert qt["total"] == 0.0
    assert all(c["share"] is None for c in qt["contributors"])


def test_a_target_with_no_formula_has_nothing_to_decompose():
    nodes = {"Heating!G21": _node("Heating!G21", 41.6)}

    out = KB.kpi_breakdown(_graph(nodes), coordinate="Heating!G21")

    assert out["groups"] == []
    assert any("no formula" in n for n in out["notes"])


def test_no_coordinate_and_no_kpi_is_an_error_not_a_guess():
    assert "error" in KB.kpi_breakdown(_graph({}))
    assert "error" in KB.kpi_breakdown(_graph({}), kpi="not_a_kpi")


def test_missing_cell_context_degrades_to_coordinates_rather_than_wrong_labels(heating):
    graph, _knowledge = heating

    out = KB.kpi_breakdown(graph, coordinate="Verification!I36")

    qt = _group(out, "Heating!O27")
    assert qt["row_count"] == 7
    assert all(c["label"] is None for c in qt["contributors"])
    assert any("no cell_context" in n for n in out["notes"])


def test_rows_are_capped_and_the_remainder_is_declared(heating):
    graph, knowledge = heating

    out = KB.kpi_breakdown(graph, coordinate="Verification!I36",
                           knowledge=knowledge, max_rows=3)

    qt = _group(out, "Heating!O27")
    assert qt["shown"] == 3 and qt["truncated"] is True
    assert qt["row_count"] == 7
    assert qt["omitted_total"] == pytest.approx(
        _QT - sum(c["value"] for c in qt["contributors"]))


def test_the_walk_is_bounded_and_says_when_it_stopped(heating):
    graph, knowledge = heating

    out = KB.kpi_breakdown(graph, coordinate="Verification!I36",
                           knowledge=knowledge, node_cap=3)

    assert out["visited"] <= 3
    assert any("node cap" in n for n in out["notes"])


def test_shares_are_declared_as_the_only_derived_number(heating):
    graph, knowledge = heating

    out = KB.kpi_breakdown(graph, coordinate="Verification!I36", knowledge=knowledge)

    assert out["evidence"]["lane"] == "file_graph"
    assert out["evidence"]["derived"] == ["share"]


# ── an empty result must say WHY it is empty ──────────────────────────────────
#
# `groups: []` reads as "there are no contributors". For the overheating frequency
# that is FALSE, and the note that used to accompany it asserted the falsehood out
# loud: "the workbook's chain to this KPI carries no aggregation with two or more
# filled summands". The chain aggregates at `Summer!V159`, over 30 cells. What is
# true is that this module cannot read a SUMPRODUCT — a limit of the tool, not a
# finding about the building — and those are opposite statements to an engineer
# deciding whether overheating has drivers worth touching.

def test_overheating_frequency_names_the_shape_it_could_not_decompose(overheating):
    """The defect this unit exists for: a reason, not a silent empty list."""
    graph, knowledge = overheating

    out = KB.kpi_breakdown(graph, coordinate="Verification!I40", knowledge=knowledge)

    assert out["groups"] == []
    reason = out["undecomposed"]
    assert reason["reason"] == "unrecognised_aggregation"
    assert reason["blocked_count"] == 1
    site = reason["blocked_at"][0]
    assert site["coordinate"] == "Summer!V159"
    assert site["payload"] == "SUMPRODUCT(F159:T159,F95:T95)/SUM(F95:T95)"
    assert site["functions"] == ["SUMPRODUCT", "SUM"]
    assert site["ranges"] == ["Summer!F159:T159", "Summer!F95:T95"]
    # 15 + 15 cells: F..T on rows 159 and 95. The aggregation exists and is big.
    assert site["cells"] == 30
    assert site["value"] == pytest.approx(0.0027397260273972603)
    assert site["label"] == "Endergebnis: Übertemperaturhäufigkeit"


def test_the_empty_result_states_the_boundary_rather_than_leaving_it_to_be_inferred(
        overheating):
    graph, knowledge = overheating

    out = KB.kpi_breakdown(graph, coordinate="Verification!I40", knowledge=knowledge)

    assert out["undecomposed"]["recognises"] == list(KB.RECOGNISED_SHAPES)
    assert "SUM(<range>)" in out["undecomposed"]["recognises"]


def test_the_reason_is_machine_readable_AND_reaches_a_notes_only_caller(overheating):
    """``toolkit.kpi_breakdown`` forwards ``notes`` and nothing else it does not know.

    The field is the machine-readable half; the message is the half that survives a
    caller written before the field existed. Both have to carry the same sentence
    or the two surfaces can disagree about why an answer is empty.
    """
    graph, knowledge = overheating

    out = KB.kpi_breakdown(graph, coordinate="Verification!I40", knowledge=knowledge)

    assert out["undecomposed"]["message"] in out["notes"]
    assert "Summer!V159" in out["undecomposed"]["message"]
    assert "SUMPRODUCT" in out["undecomposed"]["message"]


def test_the_message_says_this_is_a_tool_limit_not_a_finding_about_the_building(
        overheating):
    graph, knowledge = overheating

    out = KB.kpi_breakdown(graph, coordinate="Verification!I40", knowledge=knowledge)

    assert "not a finding that the KPI has no drivers" in out["undecomposed"]["message"]


def test_the_search_it_did_is_reported_so_the_reason_can_be_checked(overheating):
    graph, knowledge = overheating

    out = KB.kpi_breakdown(graph, coordinate="Verification!I40", knowledge=knowledge)

    searched = out["undecomposed"]["searched"]
    assert searched == {"visited": 7, "max_depth": 8, "node_cap_hit": False,
                        "cut_at_max_depth": 0}
    assert out["visited"] == 7


# ── the counter-example: a lookup is not an aggregation ───────────────────────

def test_a_lookup_over_a_range_is_never_reported_as_an_unread_aggregation(n50):
    """``INDEX(F839:DA839,$E$9+1)`` picks one variant column out of 100.

    The permissive reading — "it touches 100 cells, so it must be a table I could
    not read" — would invent a contributor table for a number the user typed once.
    That is the same false-dependency class that makes materialising
    cell->collapsed-range membership edges the wrong fix for the graph.
    """
    graph, knowledge = n50

    out = KB.kpi_breakdown(graph, coordinate="Verification!I43", knowledge=knowledge)

    assert out["groups"] == []
    reason = out["undecomposed"]
    assert reason["reason"] == "no_aggregation_in_chain"
    site = reason["blocked_at"][0]
    assert site["reason"] == "range_is_a_selection"
    assert site["coordinate"] == "Variants!E839"
    assert site["functions"] == ["INDEX"]
    assert site["cells"] == 100
    assert "selects one cell rather than summing many" in reason["message"]


def test_the_two_empty_answers_do_not_read_alike(overheating, n50):
    """The whole unit in one assertion: same empty list, different reason."""
    over = KB.kpi_breakdown(overheating[0], coordinate="Verification!I40",
                            knowledge=overheating[1])
    tight = KB.kpi_breakdown(n50[0], coordinate="Verification!I43",
                             knowledge=n50[1])

    assert over["groups"] == tight["groups"] == []
    assert over["undecomposed"]["reason"] != tight["undecomposed"]["reason"]
    assert over["undecomposed"]["message"] != tight["undecomposed"]["message"]


# ── the other two ways an answer comes back empty ─────────────────────────────

def test_an_unfilled_table_is_reported_as_unfilled_not_as_unreadable():
    """The template workbook: the chain exists, the numbers do not.

    Distinct from the overheating case on purpose. Here the empty answer IS
    complete — there is a table and this workbook has not filled it — so the
    reason must not suggest the module failed to read anything.
    """
    nodes = {
        "Verification!I36": _node("Verification!I36", None,
                                  '=IF(ISNUMBER(Heating!Q78),Heating!Q78,"")'),
        "Heating!Q78": _node("Heating!Q78", None, '=IF(ISNUMBER(O27),O27/O9,"")'),
        "Heating!O9": _node("Heating!O9", 0),
        "Heating!O27": _node("Heating!O27", None, "=SUM(O14:O16)"),
        "Heating!O14": _node("Heating!O14", None, '=IF(G14<>"",G14*I14,"")'),
        "Heating!O15": _node("Heating!O15", None, '=IF(G15<>"",G15*I15,"")'),
        "Heating!O16": _node("Heating!O16", None, '=IF(G16<>"",G16*I16,"")'),
    }

    out = KB.kpi_breakdown(_graph(nodes), coordinate="Verification!I36")

    reason = out["undecomposed"]
    assert reason["reason"] == "aggregation_not_populated"
    site = reason["blocked_at"][0]
    assert site["coordinate"] == "Heating!O27"
    assert (site["kind"], site["summands"], site["populated"]) == ("sum", 3, 0)
    assert "unrecognised" not in reason["message"]


def test_a_target_with_no_formula_carries_the_reason_in_the_field_too():
    nodes = {"Heating!G21": _node("Heating!G21", 41.6)}

    out = KB.kpi_breakdown(_graph(nodes), coordinate="Heating!G21")

    assert out["undecomposed"]["reason"] == "target_has_no_formula"
    assert out["undecomposed"]["blocked_at"] == []
    assert out["undecomposed"]["message"] in out["notes"]


def test_a_walk_stopped_by_its_node_cap_says_the_search_was_incomplete(heating):
    """A reason derived from a truncated search must not read as a conclusion."""
    graph, knowledge = heating

    out = KB.kpi_breakdown(graph, coordinate="Verification!I36",
                           knowledge=knowledge, node_cap=3)

    assert out["groups"] == []
    assert out["undecomposed"]["searched"]["node_cap_hit"] is True
    assert "not a complete search" in out["undecomposed"]["message"]


def test_a_walk_stopped_by_its_depth_ceiling_says_so_in_the_sentence(heating):
    """The other ceiling. ``cut_at_max_depth`` counts what was never examined."""
    graph, knowledge = heating

    out = KB.kpi_breakdown(graph, coordinate="Verification!I36",
                           knowledge=knowledge, max_depth=1)

    assert out["groups"] == []
    assert out["undecomposed"]["searched"]["cut_at_max_depth"] == 1
    assert "left unexamined at the 1-hop ceiling" in out["undecomposed"]["message"]
    assert "not a complete search" in out["undecomposed"]["message"]


def test_a_cap_that_suppressed_every_table_says_that_and_not_that_none_was_found(
        heating):
    """``max_groups=0`` found three tables. "No contributor table was reached" would
    be the wrong sentence, and it is the one the caller would otherwise get."""
    graph, knowledge = heating

    out = KB.kpi_breakdown(graph, coordinate="Verification!I36",
                           knowledge=knowledge, max_groups=0)

    reason = out["undecomposed"]
    assert reason["reason"] == "groups_capped_out"
    assert "3 contributor table(s) were found" in reason["message"]
    assert "no populated contributor table was reached" not in reason["message"]


# ── the working path must not move ────────────────────────────────────────────

#: sha256 of ``json.dumps(out, sort_keys=True, default=str, ensure_ascii=False)``
#: for the transmission-loss result, measured on this fixture BEFORE ``undecomposed``
#: existed and required to be unchanged after it.  Reproduce with::
#:
#:     from tests.test_kpi_breakdown import _heating_fixture
#:     g, k = _heating_fixture()
#:     out = KB.kpi_breakdown(g, coordinate="Verification!I36", knowledge=k)
#:
#: A value that moves here is a changed number in a payload whose entire premise is
#: that its numbers came out of the workbook, so this is pinned rather than
#: recomputed: a recomputed expectation cannot fail.
_HEATING_DIGEST = ("778a0fd6ce540220e5e49d47334a74fb"
                   "20c00be4ea87cbae7a4dcb8012f459b1")


def test_the_transmission_loss_result_is_byte_for_byte_what_it_was(heating):
    graph, knowledge = heating

    out = KB.kpi_breakdown(graph, coordinate="Verification!I36", knowledge=knowledge)

    blob = json.dumps(out, sort_keys=True, default=str, ensure_ascii=False)
    assert hashlib.sha256(blob.encode("utf-8")).hexdigest() == _HEATING_DIGEST


def test_a_populated_result_gains_no_key_and_keeps_its_key_order(heating):
    """``undecomposed`` is present exactly when there is nothing to decompose."""
    graph, knowledge = heating

    out = KB.kpi_breakdown(graph, coordinate="Verification!I36", knowledge=knowledge)

    assert "undecomposed" not in out
    assert list(out) == ["target", "normalizer", "groups", "evidence", "notes",
                         "visited"]


def test_an_empty_result_always_carries_the_field_and_a_populated_one_never_does(
        heating, overheating, n50):
    cases = [(heating, "Verification!I36"), (overheating, "Verification!I40"),
             (n50, "Verification!I43")]
    for (graph, knowledge), coordinate in cases:
        out = KB.kpi_breakdown(graph, coordinate=coordinate, knowledge=knowledge)
        assert ("undecomposed" in out) is (not out["groups"]), coordinate


# ── the rule underneath: which function is combining the range ────────────────

def test_the_function_wrapping_a_range_is_read_off_the_nesting_not_the_text():
    """``Cooling!AI82`` of the reference workbook wraps ONE range in two functions.

    ``MATCH(MAX(T84:AE84),T84:AE84,0)`` — the first occurrence combines the range,
    the second selects from it. A substring test would have to answer "which one"
    and cannot; the tokenizer's own nesting can.
    """
    out = KB._range_consumers("MATCH(MAX(T84:AE84),T84:AE84,0)", "Cooling")

    assert [(c["function"], c["range"]) for c in out] == [
        ("MAX", "Cooling!T84:AE84"), ("MATCH", "Cooling!T84:AE84")]
    assert all(c["cells"] == 12 for c in out)


@pytest.mark.parametrize("payload,sheet,expected", [
    # Measured on the six KPI chains of the reference workbook: SUMIF 56, SUM 43,
    # INDEX 8, MATCH 4, SUMPRODUCT 2, MAX 1 are the ONLY functions that consume a
    # multi-cell range there.
    ("SUM(O14:O25)", "Heating", [("SUM", 12)]),
    ("SUMIF($T$118:$AE$118,TRUE,T113:AE113)", "Heating",
     [("SUMIF", 12), ("SUMIF", 12)]),
    ("SUMPRODUCT(F159:T159,F95:T95)/SUM(F95:T95)", "Summer",
     [("SUMPRODUCT", 15), ("SUMPRODUCT", 15), ("SUM", 15)]),
    ("INDEX(F839:DA839,$E$9+1)", "Variants", [("INDEX", 100)]),
    # No range at all: a single cell is not one, and neither is a defined name.
    ("G21*I21*K21*M21", "Heating", []),
    ("Lueftung_Waermebereitstellungsgrad*2", "Ventilation", []),
])
def test_range_consumers_reports_every_range_with_its_extent(payload, sheet, expected):
    out = KB._range_consumers(payload, sheet)

    assert [(c["function"], c["cells"]) for c in out] == expected


def test_a_selector_is_classified_apart_from_an_aggregator():
    """The one judgement in this module, kept where it can be read and argued with."""
    assert "INDEX" in KB.SELECTOR_FUNCTIONS
    assert "MATCH" in KB.SELECTOR_FUNCTIONS
    assert not {"SUM", "SUMIF", "SUMPRODUCT", "MAX"} & KB.SELECTOR_FUNCTIONS


# ── the real workbooks (manual, one-machine) ──────────────────────────────────

# ── the real workbooks: resolved by tests/workbooks.py, overridable by env ────
from tests.workbooks import (TESTDATA_DIR as _RAW,
                             PROJECT_WORKBOOK as _PROJECT,
                             TEMPLATE_WORKBOOK as _TEMPLATE,
                             require_optional)


_REAL_CACHE: dict[str, SimpleNamespace] = {}


def _real_session(path: Path):
    """Compile the workbook directly rather than through ``phpp_brain.get_session``.

    Deliberate: ``phpp_graph_store`` does not persist ``cell_context`` (its
    ``_FULL_KNOWLEDGE_FIELDS`` lists labels/validations/cell_names/domains/sheets
    only), so a session restored from the cross-turn cache would be testing the
    cache's contents rather than this module's rule, and an artifact written before
    the label fix landed makes the assertion depend on cache age.  Compiling here
    pins the assertion to the workbook.
    """
    from app import phpp_bridge

    if path == _TEMPLATE:
        require_optional(path)
    elif not path.exists():
        pytest.skip(f"{path.name} not present")
    key = str(path)
    if key not in _REAL_CACHE:
        graph = phpp_bridge.compile_graph(path)
        _REAL_CACHE[key] = SimpleNamespace(
            graph=graph, knowledge=phpp_bridge.build_knowledge(graph, path))
    return _REAL_CACHE[key]


@pytest.mark.slow
@pytest.mark.serial_perf
def test_real_file_reproduces_the_seven_transmission_rows():
    session = _real_session(_PROJECT)

    started = time.perf_counter()
    out = KB.kpi_breakdown(session.graph, kpi="specific_heating_demand",
                           knowledge=session.knowledge)
    elapsed_ms = (time.perf_counter() - started) * 1000

    # Keep this wall-clock guard in `serial_perf`: concurrent workbook work can
    # distort it. The 2 s ceiling retains platform headroom while catching a gross
    # regression from the 500 ms serial measurement.
    assert elapsed_ms < 2000, f"one call took {elapsed_ms:.0f} ms"
    assert out["target"]["value"] == pytest.approx(80.98774080038167)
    qt = _group(out, "Heating!O27")
    assert qt["total"] == pytest.approx(10533.929185929315)
    measured = {c["coordinate"]: (c["label"], round(c["value"], 4))
                for c in qt["contributors"]}
    assert measured["Heating!O21"] == ("Windows", 5004.3417)
    assert measured["Heating!O14"] == ("External wall - ambient", 2763.6537)
    assert measured["Heating!O16"] == ("Roof / ceiling - ambient", 1656.4285)
    assert measured["Heating!O17"] == ("Floor slab / basement ceiling", 861.2551)
    assert measured["Heating!O24"] == ("Perimeter thermal bridges (length/m)", 185.9385)
    assert measured["Heating!O23"] == ("Thermal bridges ambient (length/m)", 31.5314)
    assert measured["Heating!O25"] == ("Thermal bridges ground (length/m)", 30.7804)
    assert len(measured) == 7


# Each worker has a process-local _REAL_CACHE. Keep these direct PHPP compiles
# together, or loadgroup can compile the same large licensed workbook in several
# workers at once and exhaust the gate's 12 GiB container.
@pytest.mark.xdist_group("kpi_real_workbooks")
@pytest.mark.slow
def test_real_file_carries_the_window_area_and_u_value_in_the_same_call():
    session = _real_session(_PROJECT)

    out = KB.kpi_breakdown(session.graph, kpi="specific_heating_demand",
                           knowledge=session.knowledge)

    windows = _group(out, "Heating!O27")["contributors"][0]
    by_coord = {i["coordinate"]: i for i in windows["inputs"]}
    assert by_coord["Heating!G21"]["value"] == pytest.approx(41.60997988724457)
    assert by_coord["Heating!I21"]["value"] == pytest.approx(1.4009660431446376)
    assert out["normalizer"]["coordinate"] == "Heating!O9"
    assert out["normalizer"]["value"] == pytest.approx(88.7)


@pytest.mark.xdist_group("kpi_real_workbooks")
@pytest.mark.slow
def test_real_file_overheating_names_the_sumproduct_it_cannot_read():
    """The fast fixture above, against the workbook it was transcribed from."""
    session = _real_session(_PROJECT)

    out = KB.kpi_breakdown(session.graph, kpi="overheating_frequency",
                           knowledge=session.knowledge)

    assert out["target"]["value"] == pytest.approx(0.273972602739726)
    assert out["groups"] == []
    reason = out["undecomposed"]
    assert reason["reason"] == "unrecognised_aggregation"
    site = reason["blocked_at"][0]
    assert site["coordinate"] == "Summer!V159"
    assert site["payload"] == "SUMPRODUCT(F159:T159,F95:T95)/SUM(F95:T95)"
    assert site["ranges"] == ["Summer!F159:T159", "Summer!F95:T95"]
    assert site["cells"] == 30
    assert out["visited"] == 7


@pytest.mark.xdist_group("kpi_real_workbooks")
@pytest.mark.slow
def test_real_file_airtightness_is_a_selection_and_says_so():
    session = _real_session(_PROJECT)

    out = KB.kpi_breakdown(session.graph, kpi="airtightness_n50",
                           knowledge=session.knowledge)

    assert out["groups"] == []
    reason = out["undecomposed"]
    assert reason["reason"] == "no_aggregation_in_chain"
    site = reason["blocked_at"][0]
    assert site["coordinate"] == "Variants!E839"
    assert site["functions"] == ["INDEX"]
    assert site["cells"] == 100


@pytest.mark.xdist_group("kpi_real_workbooks")
@pytest.mark.slow
@pytest.mark.parametrize("kpi", ["specific_heating_demand", "peak_heating_load",
                                 "cooling_demand", "overheating_frequency",
                                 "airtightness_n50", "per_demand"])
def test_no_binding_of_the_real_file_answers_with_a_bare_empty_list(kpi):
    """Every KPI either has a breakdown or says why it has none. No third state."""
    session = _real_session(_PROJECT)

    out = KB.kpi_breakdown(session.graph, kpi=kpi, knowledge=session.knowledge)

    assert bool(out["groups"]) != ("undecomposed" in out), kpi
    if "undecomposed" in out:
        assert out["undecomposed"]["message"] in out["notes"]


@pytest.mark.xdist_group("kpi_real_workbooks")
@pytest.mark.slow
def test_template_workbook_returns_an_empty_table_rather_than_crashing():
    session = _real_session(_TEMPLATE)

    out = KB.kpi_breakdown(session.graph, kpi="specific_heating_demand",
                           knowledge=session.knowledge)

    assert out["target"]["value"] in (None, "")
    assert "Heating!O27" not in [g["coordinate"] for g in out["groups"]]
    for grp in out["groups"]:
        assert all(c["share"] is None or c["value"] == 0
                   for c in grp["contributors"])
