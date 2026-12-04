"""The compiled-graph cache knows which compiler built it (W4.1, 2026-09-08).

THE DEFECT THIS CLOSES
----------------------
The on-disk graph cache and the cross-turn store are content-addressed by the
workbook's sha256. That answers "is this the same file?" correctly and
mis-answers "was this built by the same compiler?" silently.

A deploy that changes how a formula is parsed, how the taxonomy is assigned, or
what a node carries produces a DIFFERENT graph from the same bytes. Every
workbook already in the cache keeps serving the old one. There is no crash and
no warning: `explain_number` traces an edge the current parser would not draw,
`find_levers` misses a lever the new code would find, and the only symptom is an
answer that is quietly out of date — for as long as the artifact survives, which
is until the LRU reaches it.

WHAT IS ASSERTED
----------------
Not that the tag has a particular value. That a change to the compiler's source
changes the key, that a stale row is a miss in BOTH `load()` and `has()` (the
second is what `graph_status` reports readiness from), and that a row written
before this field existed is NOT a miss — because failing those would recompile
every workbook in the store on the deploy that introduced the check.
"""
from __future__ import annotations

import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from app import phpp_bridge, phpp_brain

REPO = Path(__file__).resolve().parents[2]


# -- the tag itself -----------------------------------------------------------

def test_the_tag_is_derived_from_the_compilers_source():
    """Hashed, not hand-maintained. A constant somebody remembers to bump is a
    constant somebody forgets to bump, and the forgetting has no symptom."""
    assert phpp_bridge.COMPILER_TAG == phpp_bridge._compiler_tag()
    assert len(phpp_bridge.COMPILER_TAG) == 40, phpp_bridge.COMPILER_TAG
    assert phpp_bridge.COMPILER_TAG != "unknown"


def test_every_named_compiler_source_exists():
    """A path that stops resolving degrades the tag to `unknown` for everyone,
    silently returning the platform to content-addressing alone."""
    missing = [str(p) for p in phpp_bridge._COMPILER_SOURCES if not p.exists()]
    assert not missing, f"the tag no longer hashes: {missing}"
    assert len(phpp_bridge._COMPILER_SOURCES) >= 5


def test_touching_a_compiler_source_changes_the_tag(tmp_path, monkeypatch):
    """THE POINT OF THE WHOLE UNIT, driven rather than asserted about."""
    stand_in = tmp_path / "graph_engine.py"
    stand_in.write_text("# v1\n", encoding="utf-8")
    monkeypatch.setattr(phpp_bridge, "_COMPILER_SOURCES", (stand_in,))
    before = phpp_bridge._compiler_tag()
    stand_in.write_text("# v2 — one comment changed\n", encoding="utf-8")
    after = phpp_bridge._compiler_tag()
    assert before != after


def test_an_unreadable_source_degrades_to_one_stable_value(tmp_path, monkeypatch):
    """`unknown` must be STABLE. A random fallback would make every worker
    disagree about the key and recompile every workbook on every request — an
    outage manufactured by a safety measure."""
    monkeypatch.setattr(phpp_bridge, "_COMPILER_SOURCES", (tmp_path / "gone.py",))
    assert phpp_bridge._compiler_tag() == "unknown"
    assert phpp_bridge._compiler_tag() == phpp_bridge._compiler_tag()


# -- the key ------------------------------------------------------------------

def test_the_key_carries_the_workbook_and_the_compiler(tmp_path):
    book = tmp_path / "w.xlsx"
    book.write_bytes(b"not really a workbook")
    key = phpp_brain._content_key(str(book))
    sha, _, tag = key.rpartition("-")
    assert sha == phpp_brain._content_sha(str(book))
    assert tag == phpp_bridge.COMPILER_TAG[:8]


def test_two_different_workbooks_still_get_different_keys(tmp_path):
    """Anti-vacuity: a key that ignored the content would also pass every test
    above."""
    a, b = tmp_path / "a.xlsx", tmp_path / "b.xlsx"
    a.write_bytes(b"one")
    b.write_bytes(b"two")
    assert phpp_brain._content_key(str(a)) != phpp_brain._content_key(str(b))


def test_the_same_workbook_gets_a_stable_key(tmp_path):
    """Dedup is the reason content-addressing exists; the suffix must not break
    it."""
    book = tmp_path / "w.xlsx"
    book.write_bytes(b"same bytes")
    assert phpp_brain._content_key(str(book)) == phpp_brain._content_key(str(book))


def test_a_compiler_change_changes_the_key(tmp_path, monkeypatch):
    book = tmp_path / "w.xlsx"
    book.write_bytes(b"same bytes")
    before = phpp_brain._content_key(str(book))
    monkeypatch.setattr(phpp_bridge, "COMPILER_TAG", "f" * 40)
    after = phpp_brain._content_key(str(book))
    assert before != after, "the on-disk cache would serve a graph built by old code"


# -- the store ----------------------------------------------------------------

@pytest.fixture
def store(tmp_path, monkeypatch):
    """A private store, so nothing here touches the real graph artifacts."""
    from app import phpp_graph_store as gs
    from app.settings import settings as s

    monkeypatch.setattr(s, "DB_PATH", str(tmp_path / "store.sqlite3"))
    monkeypatch.setattr(gs, "GRAPHS_DIR", tmp_path / "graphs")
    previous, gs._conn = getattr(gs, "_conn", None), None
    gs.init_db()
    yield gs
    if getattr(gs, "_conn", None) is not None:
        gs._conn.close()
    gs._conn = previous


def _row(store, file_id: str, meta: dict) -> None:
    """Write a row directly, so the test controls the stored meta exactly."""
    with store._lock:
        conn = store._connect()
        conn.execute(
            "INSERT OR REPLACE INTO phpp_imports"
            " (file_id, source_name, content_sha256, graph_path, meta_json,"
            "  created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (file_id, "w.xlsx", meta.get("content_sha256"),
             str(store.GRAPHS_DIR / f"{file_id}.json.gz"), json.dumps(meta),
             0.0, 0.0))
        conn.commit()


def test_a_row_from_this_compiler_is_a_hit(store):
    _row(store, "f1", {"compiler": phpp_bridge.COMPILER_TAG})
    assert store.has("f1") is True


def test_a_row_from_another_compiler_is_a_miss_for_has(store):
    """`graph_status` reports readiness from `has`. A stale row answering True
    tells the upload flow the graph is ready and the next query recompiles
    anyway — the user is told 'ready' about work that has not happened."""
    _row(store, "f1", {"compiler": "0" * 40})
    assert store.has("f1") is False


def test_a_row_from_another_compiler_is_a_miss_for_load(store, monkeypatch):
    """Both doors, because `has` and `load` are reached from different callers.
    A miss in one and a hit in the other is a graph rehydrated from code that no
    longer exists.

    THE ARTIFACT IS FAKED ON PURPOSE, and the first version of this test did not
    do that and was vacuous: `load()` also returns None when the graph file is
    missing, so it passed with the compiler check deleted. Standing a graph in
    makes the compiler check the ONLY thing that can produce None.
    """
    monkeypatch.setattr(store, "_load_graph", lambda path: object())
    _row(store, "same", {"compiler": phpp_bridge.COMPILER_TAG})
    assert store.load("same") is not None, (
        "the fixture cannot load even a matching row — this test proves nothing")
    _row(store, "f1", {"compiler": "0" * 40})
    assert store.load("f1") is None


def test_a_row_written_before_the_field_existed_is_NOT_a_miss(store):
    """Deliberate, and the opposite of what a strict check would do.

    Every artifact in the store predates this field. Failing them would recompile
    every workbook on the deploy that introduced the check — 88 s each, on the
    single production slot, all at once. They age out through the LRU instead,
    and the next save records the tag.
    """
    _row(store, "f1", {"source_file": "w.xlsx"})
    assert store.has("f1") is True


def test_a_corrupt_meta_blob_is_not_a_miss_either(store):
    """Same reasoning, and it must not raise: the store is a best-effort cache."""
    with store._lock:
        conn = store._connect()
        conn.execute(
            "INSERT OR REPLACE INTO phpp_imports (file_id, source_name, graph_path,"
            " meta_json, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            ("f1", "w.xlsx", str(store.GRAPHS_DIR / "f1.json.gz"), "{not json",
             0.0, 0.0))
        conn.commit()
    assert store.has("f1") is True


# -- the end-to-end claim -----------------------------------------------------

def test_bumping_the_tag_makes_a_saved_graph_unreachable(tmp_path):
    """The plan's gate: save under tag A, bump the tag, and both the store and
    `graph_status` must report the graph as absent.

    Run in a SUBPROCESS. `phpp_brain` and `phpp_graph_store` hold module-level
    state and an open connection, and monkeypatching a tag that other tests read
    at import time poisons them in an order-dependent way — the failure mode a
    `importlib.reload` in `test_brain.py` already produced once on this branch.
    """
    script = textwrap.dedent(f'''
        import json, sys
        sys.path.insert(0, {str(REPO / "ai-svc")!r})
        import os
        os.environ["PLATFORM_DB_PATH"] = {str(tmp_path / "s.sqlite3")!r}
        from pathlib import Path
        from app import phpp_bridge, phpp_graph_store as gs
        from app.settings import settings as s
        s.DB_PATH = {str(tmp_path / "s.sqlite3")!r}
        gs.GRAPHS_DIR = Path({str(tmp_path / "graphs")!r})
        gs.GRAPHS_DIR.mkdir(parents=True, exist_ok=True)
        gs.init_db()

        meta = {{"content_sha256": "abc", "compiler": phpp_bridge.COMPILER_TAG}}
        conn = gs._connect()
        conn.execute("INSERT INTO phpp_imports (file_id, source_name, graph_path,"
                     " meta_json, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                     ("f1", "w.xlsx", str(gs.GRAPHS_DIR / "f1.json.gz"),
                      json.dumps(meta), 0.0, 0.0))
        conn.commit()
        before = gs.has("f1")

        phpp_bridge.COMPILER_TAG = "d" * 40      # the deploy
        after = gs.has("f1")
        print(json.dumps({{"before": before, "after": after}}))
    ''')
    out = subprocess.run([sys.executable, "-c", script], capture_output=True,
                         text=True, cwd=str(REPO / "ai-svc"))
    assert out.returncode == 0, out.stderr
    result = json.loads(out.stdout.strip().splitlines()[-1])
    assert result["before"] is True, "the row was not reachable before the bump"
    assert result["after"] is False, (
        "a compiler bump left the old graph reachable — the cache would serve a "
        "graph the current parser would not produce")
