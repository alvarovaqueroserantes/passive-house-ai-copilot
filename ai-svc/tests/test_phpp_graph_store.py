"""phpp_graph_store — cross-turn persistence round-trip (SQLite + gzip).

These tests exercise the real serialize path: a tiny synthetic workbook (one formula
cell + two named ranges) is compiled via ``phpp_bridge.compile_graph`` / ``build_knowledge``,
saved to the store, rehydrated from disk, and compared field-by-field — no mocking of the
``GraphModel`` serialize/deserialize logic.

Slow, real-workbook proofs (raw-XML validation extraction, dropdown-option resolution,
content-hash dedup on the actual PHPP file) live in ``test_phpp_graph_store_real.py``.
"""
import importlib

import pytest


@pytest.fixture()
def store(tmp_path, monkeypatch):
    from app import settings as s

    monkeypatch.setattr(s.settings, "DB_PATH", str(tmp_path / "phpp.sqlite3"))
    import app.phpp_graph_store as st

    importlib.reload(st)
    st._conn = None
    st.init_db()
    return st


def _tiny_workbook(tmp_path, name: str = "tiny.xlsx") -> str:
    """A 2-cell workbook: one leaf input, one formula, two named ranges."""
    import openpyxl
    from openpyxl.workbook.defined_name import DefinedName

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Data"
    ws["A1"] = 2
    ws["A2"] = "=A1*2"
    wb.defined_names.add(DefinedName("Fenster_U_Wert", attr_text="Data!$A$1"))
    wb.defined_names.add(DefinedName("Output_Result", attr_text="Data!$A$2"))
    path = tmp_path / name
    wb.save(str(path))
    wb.close()
    return str(path)


def _compile(path: str):
    from app import phpp_bridge

    graph = phpp_bridge.compile_graph(path)
    knowledge = phpp_bridge.build_knowledge(graph, path)
    return graph, knowledge


def test_save_load_roundtrip(store, tmp_path):
    xlsx = _tiny_workbook(tmp_path)
    graph, knowledge = _compile(xlsx)
    meta = {
        "source_file": "tiny.xlsx",
        "template_type": "standard",
        "phpp_version": "PHPP 10",
        "language": "en",
        "exact_outputs": {"Output_Result": 4.0},
    }

    store.save("fid-roundtrip", graph, knowledge, meta)

    assert store.has("fid-roundtrip") is True
    got = store.load("fid-roundtrip")
    assert got is not None

    # Graph rehydrated from gzip JSON with the same topology.
    g = got["graph"]
    assert g.node_count == graph.node_count
    assert g.edge_count == graph.edge_count

    # Named ranges reconstructed field-by-field (coord is the single-cell canonical id).
    for name, nr in knowledge.named_ranges.items():
        recon = got["knowledge"][name]
        assert recon["sheet"] == nr["sheet"]
        assert recon["cells"] == nr["cells"]
        assert recon["domain"] == nr["domain"]
        assert recon["size"] == nr["size"]
        assert recon["coord"] == (nr["cells"][0] if len(nr["cells"]) == 1 else None)

    # Meta round-trips through meta_json.
    assert got["meta"]["template_type"] == "standard"
    assert got["meta"]["phpp_version"] == "PHPP 10"
    assert got["meta"]["exact_outputs"] == {"Output_Result": 4.0}


def test_metadata_lookup_does_not_read_artifacts(store, tmp_path, monkeypatch):
    graph, knowledge = _compile(_tiny_workbook(tmp_path))
    store.save("meta-only", graph, knowledge, {"phpp_version": "10.6"})

    def forbidden(*args):
        pytest.fail("metadata must not deserialize graph/knowledge artifacts")

    monkeypatch.setattr(store, "_load_graph", forbidden)
    monkeypatch.setattr(store, "_read_gzip_json", forbidden)
    assert store.load_metadata("meta-only")["phpp_version"] == "10.6"
    assert store.load_metadata("missing") is None
    monkeypatch.setattr(store, "_compiler_matches", lambda meta: False)
    assert store.load_metadata("meta-only") is None


def test_full_knowledge_sidecar_roundtrips(store, tmp_path):
    """U2: labels/validations/cell_names/domains/sheets survive save -> load, not just named_ranges."""
    xlsx = _tiny_workbook(tmp_path)
    graph, knowledge = _compile(xlsx)

    store.save("fid-full-knowledge", graph, knowledge, {"source_file": "tiny.xlsx"})

    got = store.load("fid-full-knowledge")
    assert got is not None
    fk = got["full_knowledge"]
    assert fk is not None, "knowledge sidecar must be persisted, not silently dropped"
    for field in ("labels", "validations", "cell_names", "domains", "sheets"):
        assert field in fk
    # cell_names/domains are derived from the same two named ranges as knowledge.named_ranges.
    assert set(fk["domains"].get("U-values", [])) | set(fk["domains"].get("Other", [])) or fk["domains"]


def test_source_path_extracts_raw_xml_validations(store, tmp_path):
    """A named-range-backed dropdown resolves to real option strings via raw XML, not openpyxl."""
    import openpyxl
    from openpyxl.workbook.defined_name import DefinedName
    from openpyxl.worksheet.datavalidation import DataValidation

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Data"
    ws["D1"] = "Option A"
    ws["D2"] = "Option B"
    ws["D3"] = "Option C"
    ws["A1"] = "Option A"  # the dropdown cell's current value
    wb.defined_names.add(DefinedName("Choice_List", attr_text="Data!$D$1:$D$3"))
    dv = DataValidation(type="list", formula1="Choice_List", allow_blank=True)
    ws.add_data_validation(dv)
    dv.add("A1")
    path = tmp_path / "dropdown.xlsx"
    wb.save(str(path))
    wb.close()

    graph, knowledge = _compile(str(path))
    store.save("fid-dropdown", graph, knowledge, {"source_file": "dropdown.xlsx"},
               source_path=str(path))

    got = store.load("fid-dropdown")
    validations = got["full_knowledge"]["validations"]
    assert validations, "raw-XML extraction found no validations at all"
    named = [v for v in validations if v.get("named_range") == "Choice_List"]
    assert named, "the named-range-backed dropdown was not resolved"
    assert named[0]["options"] == ["Option A", "Option B", "Option C"]
    assert named[0]["resolved_sheet"] == "Data"


def test_resave_is_idempotent(store, tmp_path):
    xlsx = _tiny_workbook(tmp_path)
    graph, knowledge = _compile(xlsx)
    store.save("fid-resave", graph, knowledge, {"source_file": "a.xlsx"})
    # Re-save with a different meta; the row is replaced, not duplicated.
    store.save("fid-resave", graph, knowledge, {"source_file": "b.xlsx"})

    got = store.load("fid-resave")
    assert got is not None
    assert got["meta"]["source_file"] == "b.xlsx"
    # Named ranges were re-inserted exactly once (no accumulation).
    assert len(got["knowledge"]) == len(knowledge.named_ranges)


def test_content_hash_dedups_across_file_ids(store, tmp_path):
    """Two different file_ids for byte-identical content share one on-disk artifact pair."""
    xlsx = _tiny_workbook(tmp_path)
    graph, knowledge = _compile(xlsx)
    content_hash = "deadbeef" * 8

    store.save("upload-1", graph, knowledge, {"source_file": "a.xlsx", "content_sha256": content_hash})
    store.save("upload-2", graph, knowledge, {"source_file": "b.xlsx", "content_sha256": content_hash})

    row1 = store.load("upload-1")
    row2 = store.load("upload-2")
    assert row1["graph"].node_count == row2["graph"].node_count

    # Only one physical artifact pair was written for the shared content hash.
    graph_files = list(store.GRAPHS_DIR.glob(f"{content_hash}.json.gz"))
    knowledge_files = list(store.GRAPHS_DIR.glob(f"{content_hash}.knowledge.json.gz"))
    assert len(graph_files) == 1
    assert len(knowledge_files) == 1

    # Deleting one file_id must not remove the artifact the other still references.
    store.delete("upload-1")
    assert graph_files[0].exists()
    assert store.has("upload-2") is True
    assert store.load("upload-2") is not None

    # Deleting the last reference does remove it.
    store.delete("upload-2")
    assert not graph_files[0].exists()
    assert not knowledge_files[0].exists()


def test_delete_removes_row_and_artifact(store, tmp_path):
    xlsx = _tiny_workbook(tmp_path)
    graph, knowledge = _compile(xlsx)
    store.save("fid-del", graph, knowledge)
    gzip_path = store.GRAPHS_DIR / "fid-del.json.gz"
    knowledge_path = store.GRAPHS_DIR / "fid-del.knowledge.json.gz"
    assert gzip_path.exists()
    assert knowledge_path.exists()

    store.delete("fid-del")

    assert store.has("fid-del") is False
    assert store.load("fid-del") is None
    assert not gzip_path.exists()
    assert not knowledge_path.exists()


def test_missing_returns_none(store):
    assert store.has("does-not-exist") is False
    assert store.load("does-not-exist") is None


def test_missing_knowledge_sidecar_is_reported_not_hidden(store, tmp_path):
    """A row whose knowledge_path is unset degrades to full_knowledge=None, not {}."""
    xlsx = _tiny_workbook(tmp_path)
    graph, knowledge = _compile(xlsx)
    store.save("fid-no-sidecar", graph, knowledge)

    # Simulate an artifact that went missing on disk (e.g. a partial write, or an
    # older DB row from before the sidecar existed) without touching the DB row.
    from pathlib import Path

    conn = store._connect()
    row = conn.execute("SELECT knowledge_path FROM phpp_imports WHERE file_id=?",
                        ("fid-no-sidecar",)).fetchone()
    Path(row["knowledge_path"]).unlink()

    got = store.load("fid-no-sidecar")
    assert got["full_knowledge"] is None


# ══ bounded growth: data/phpp_graphs/ had no bound of any kind ════════════════
#
# Artifacts are removed only by `delete()`, which is reached only from
# `DELETE /files/{id}` — a route with no caller in `web/src`. So in practice
# nothing had ever removed one: every distinct workbook anybody uploaded was
# still on the disk the database and the backups share.

def test_an_artifact_no_row_names_is_collected(store, tmp_path):
    """An orphan is unreachable by construction, so removing it costs nothing.

    It is the residue of a `delete()` whose row removal committed and whose
    unlink then failed — the safe direction, deliberately, and the reason the
    leak is recoverable rather than permanent.
    """
    store.GRAPHS_DIR.mkdir(parents=True, exist_ok=True)
    orphan = store.GRAPHS_DIR / "deadbeefdeadbeef.json.gz"
    orphan.write_bytes(b"not referenced by any row")
    assert orphan.exists(), "the fixture planted nothing, so this asserts nothing"

    report = store.sweep_artifacts()

    assert report["swept"] is True
    assert report["orphans"] >= 1, f"the orphan survived: {report}"
    assert not orphan.exists()


def test_an_artifact_a_row_still_names_is_kept(store, tmp_path):
    """The refcount rule `delete()` documents, preserved by the sweep.

    Artifacts are content-hash keyed, so several `file_id` rows can name one
    file. A sweep that removed a referenced artifact would cost the next request
    the 88 s recompile for nothing.
    """
    store.GRAPHS_DIR.mkdir(parents=True, exist_ok=True)
    live = store.GRAPHS_DIR / "referenced.json.gz"
    live.write_bytes(b"a graph a row names")
    conn = store._connect()
    conn.execute(
        "INSERT INTO phpp_imports (file_id, graph_path, knowledge_path, "
        "created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
        ("fid-live", str(live), "", 0.0, 0.0))
    conn.commit()

    report = store.sweep_artifacts()

    assert live.exists(), f"a referenced artifact was collected: {report}"
    assert report["kept"] >= 1


def test_the_lru_half_can_be_switched_off_and_the_orphan_half_cannot(store):
    """The two halves have different costs, so they have different switches.

    Removing an orphan is free. Removing an artifact over the cap costs the next
    request for that workbook 88 seconds — correct behaviour (`load()` treats a
    missing file as a miss) but slow — so that half is the one an operator can
    turn off, and `keep=0` must not turn off the other.
    """
    store.GRAPHS_DIR.mkdir(parents=True, exist_ok=True)
    orphan = store.GRAPHS_DIR / "aaaaaaaaaaaa.json.gz"
    orphan.write_bytes(b"x")

    report = store.sweep_artifacts(keep=0)

    assert report["orphans"] >= 1, (
        f"keep=0 disabled the orphan collector too: {report}")
    assert report["lru"] == 0, "keep=0 must not evict anything by age"
    assert not orphan.exists()


def test_the_cap_evicts_the_oldest_first(store):
    """Newest kept, oldest gone — a cache, not a coin toss."""
    import os
    import time

    store.GRAPHS_DIR.mkdir(parents=True, exist_ok=True)
    conn = store._connect()
    made = []
    for i in range(5):
        path = store.GRAPHS_DIR / f"g{i}.json.gz"
        path.write_bytes(b"x" * (i + 1))
        conn.execute(
            "INSERT INTO phpp_imports (file_id, graph_path, knowledge_path, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
            (f"fid-{i}", str(path), "", 0.0, 0.0))
        stamp = time.time() - (100 - i)      # g0 oldest … g4 newest
        os.utime(path, (stamp, stamp))
        made.append(path)
    conn.commit()

    report = store.sweep_artifacts(keep=2)

    assert report["lru"] == 3, f"expected three evictions, got {report}"
    assert [p.exists() for p in made] == [False, False, False, True, True], (
        "the cap did not evict oldest-first")


def test_housekeeping_sweeps_the_graph_artifacts():
    """A collector nothing calls is the state this replaced.

    `_drain_blob_gc` ran once at startup and never again; this sweep goes on the
    same schedule, so the wiring is asserted rather than assumed.
    """
    import ast
    import inspect
    import textwrap

    from app import main as main_module

    tree = ast.parse(textwrap.dedent(
        inspect.getsource(main_module._housekeeping_scheduler)))
    calls = {n.func.attr for n in ast.walk(tree)
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)}
    assert "sweep_artifacts" in calls, (
        "the housekeeping sweep does not collect compiled-graph artifacts, so "
        "data/phpp_graphs/ is unbounded again.")
