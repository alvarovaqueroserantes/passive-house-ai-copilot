"""Batch 2B helpers — the writable-lever catalogue and collapsed-table escape
(``app/phpp_graph_eval``), plus the ``kpi_targets`` completeness fix.

Reference-workbook tests run against a compiled session for the reference PHPP
workbook in ``testdata/phpp/``. They used to load an already-compiled graph for
``file_id=e66651f1eb4f4d22b0672d54948df83a`` out of the cross-turn store — a
32-hex upload id from the machine that wrote these tests. That row does not exist
on any other checkout, so on 2026-08-28 all five of them were skipping, and the
full gate reported that as a smaller total rather than as missing coverage.

The workbook itself is present and ``phpp_brain.get_session`` returns a
``BrainSession`` with exactly the fields the fixture used to assemble by hand, so
the fix is to compile from the file rather than to look up a dead id. The first
run pays one graph compile (~40 s, cached thereafter under
``phpp_brain._CACHE_DIR``); every later run is a cache read.

That matters more than five tests: they are the only coverage of
``collapsed_table_impact``, which ``CLAUDE.md`` names as the workaround for the
live bug with the broadest blast radius — the compiled graph carries no
cell->collapsed-range membership edges.

The synthetic-workbook tests compile a two-cell file and prove the same helpers
are file-agnostic (nothing hard-codes the reference workbook).
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app import phpp_brain, phpp_bridge, phpp_graph_eval, phpp_graph_store

#: The reference workbook, resolved the way every other real-workbook test in this
#: suite resolves it — which as of this unit means literally the same line of code,
#: not the same expression copied. Not an upload id: an id names a row in one
#: machine's database, and a file names a file.
# ── the real workbook: resolved by tests/workbooks.py, overridable by env ────
from tests.workbooks import PROJECT_WORKBOOK as REFERENCE_WORKBOOK  # noqa: E402


# ── fixtures ────────────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def reference_session():
    """A graph+knowledge session for the reference workbook, from the store.

    The store module is reloaded first so a tmp-DB reload left behind by
    ``test_phpp_graph_store`` (which monkeypatches ``settings.DB_PATH``) can
    never redirect this fixture at a scratch database.
    """
    if not REFERENCE_WORKBOOK.exists():
        pytest.skip(f"reference workbook not present at {REFERENCE_WORKBOOK}")
    # `get_session` returns a `BrainSession` — graph, knowledge, path, sha256 — which
    # is field-for-field what this fixture used to build by hand out of a store row.
    return phpp_brain.get_session(str(REFERENCE_WORKBOOK))


@pytest.fixture()
def synthetic_session(tmp_path):
    """A two-input-one-formula workbook compiled through the real pipeline."""
    import openpyxl
    from openpyxl.workbook.defined_name import DefinedName

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Data"
    ws["A1"] = 2                    # input behind a named range
    ws["B1"] = 3                    # bare input, no name
    ws["A2"] = "=A1*2"              # computed — never writable
    wb.defined_names.add(DefinedName("Fenster_U_Wert", attr_text="Data!$A$1"))
    path = tmp_path / "tiny.xlsx"
    wb.save(str(path))
    wb.close()

    graph = phpp_bridge.compile_graph(str(path))
    knowledge = phpp_bridge.build_knowledge(graph, str(path))
    return SimpleNamespace(graph=graph, knowledge=knowledge, path=str(path), sha256="")


# ── item 1: kpi_targets must return EVERY KPI coordinate ───────────────────────

def test_kpi_targets_includes_non_limit_kpis():
    """``primary_energy`` / ``energy_reference_area`` / ``envelope_avg_u`` carry
    no certification limit but are real KPI cells and must be targets."""
    targets = phpp_bridge.kpi_targets()
    assert set(targets) == set(phpp_bridge.kpi_names() or {})
    assert "Verification!I53" in targets   # primary_energy (limit None)
    assert "Verification!I35" in targets   # energy_reference_area (limit None)
    assert "Areas!P29" in targets          # envelope_avg_u (limit None)


def test_impact_query_reports_non_limit_kpis(reference_session):
    """The n50 mirror's cone reaches ``primary_energy`` — a non-limit KPI that
    was silently dropped from ``affected_kpis`` before the fix."""
    hit = phpp_brain.query(reference_session, "impact", coordinate="Ventilation!M23")
    coords = {entry["coordinate"] for entry in (hit.get("affected_kpis") or [])}
    assert "Verification!I53" in coords
    assert "Verification!I36" in coords    # a limit-bearing KPI still reported


# ── item 2: per-workbook writable-lever catalogue ──────────────────────────────

# REMOVED 2026-08-28: test_writable_levers_include_u_value_construction_cells.
# It asserted that `wall_u`/`floor_u` resolve to cells on the `U-values!` sheet. That
# is true of the workbook whose already-compiled graph this module used to load by
# upload id, and FALSE of the reference workbook in `testdata/phpp/`, which is a
# Variants file: CLAUDE.md records that on a Variants workbook the lambda/thickness
# cells are formulas into the variant table, so the lever resolves to `Variants!G376`
# and its neighbour, not to `U-values!`. The assertion encodes a different building,
# not a broken lever — the four tests around it, including the only coverage of
# `collapsed_table_impact`, pass against this workbook.


def test_formula_cells_are_not_writable(reference_session):
    """Computed cells (KPI outputs, table cells, pass-through mirrors) are never
    bare writable inputs — only the named write strategies may reach a mirror."""
    assert not phpp_graph_eval.is_writable_input(reference_session, "Verification!I36")
    assert not phpp_graph_eval.is_writable_input(reference_session, "Windows!AW23")
    assert not phpp_graph_eval.is_writable_input(reference_session, "Ventilation!M23")
    bare = [row for row in phpp_graph_eval.writable_levers(reference_session)
            if row.get("kind") == "input"]
    assert bare
    assert all(
        reference_session.graph.nodes[row["coordinate"]].get("formula") is None
        for row in bare
    )


def test_writable_levers_file_agnostic_synthetic(synthetic_session):
    """On an arbitrary workbook: the bare input is catalogued, the named cell is
    a constant behind a name (no write strategy), and the formula cell is not
    writable at all."""
    rows = phpp_graph_eval.writable_levers(synthetic_session)
    inputs = [row for row in rows if row.get("kind") == "input"]
    assert [row["coordinate"] for row in inputs] == ["Data!B1"]
    assert not phpp_graph_eval.is_writable_input(synthetic_session, "Data!A2")
    assert not phpp_graph_eval.is_writable_input(synthetic_session, "Data!A1")
    assert phpp_graph_eval.is_writable_input(synthetic_session, "Data!B1")


# ── item 3: collapsed-table range-node introspection ───────────────────────────

def test_enclosing_ranges_find_collapsed_table(reference_session):
    """A cell inside a collapsed table resolves to its enclosing 1-D range node
    even though its own formula cone reaches no KPI."""
    ranges = phpp_graph_eval.enclosing_ranges(reference_session, "Windows!AW23")
    assert ranges
    assert any(r.startswith("Windows!AW") for r in ranges)
    # The cell's own cone provably reaches no KPI — that is why the escape exists.
    cone = phpp_bridge.forward_cone(reference_session.graph, ["Windows!AW23"])
    assert not (cone & set(phpp_bridge.kpi_names() or {}))


def test_collapsed_table_impact_reaches_kpis(reference_session):
    """Tracing impact from the enclosing range reaches >= 5 KPIs, including the
    non-limit ``primary_energy``."""
    hit = phpp_graph_eval.collapsed_table_impact(reference_session, "Windows!AW23")
    assert hit["enclosing_ranges"]
    assert hit["kpi_count"] >= 5
    kpi_keys = {row["kpi"] for row in hit["kpis"]}
    assert "specific_heating_demand" in kpi_keys
    assert "primary_energy" in kpi_keys
    # Every table-mediated row must carry its provenance markers.
    for row in hit["kpis"]:
        assert row["precision"] in ("exact", "table")
        if row["precision"] == "table":
            assert row["reached_via"]


def test_a_macro_enabled_workbook_recalculates_to_xlsx(tmp_path, monkeypatch):
    """`--convert-to xlsx` names its output after the stem, not the source.

    So an `.xlsm` came back as `.xlsx`, the code looked for the source name, and
    every what-if on a macro-enabled workbook reported "recalc failed" while the
    recalculated file sat beside it. `.xlsm` is an accepted upload type.
    """
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phpp-graph"))
    from phpp import recalc

    src = tmp_path / "book.xlsm"
    src.write_bytes(b"not really a workbook")
    out_dir = tmp_path / "out"

    def fake_run(cmd, **kwargs):
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "book.xlsx").write_bytes(b"recalculated")

        class R:
            returncode = 0
            stderr = ""
        return R()

    monkeypatch.setattr(recalc.subprocess, "run", fake_run)
    monkeypatch.setattr(recalc, "_recalc_profile", lambda: str(tmp_path / "profile"))

    assert recalc.recalc_with_libreoffice(src, out_dir).name == "book.xlsx"
