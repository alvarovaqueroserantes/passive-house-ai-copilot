"""`rebuild_source.splice_normalized` — adding one source without `build_corpus.run()`.

`build_corpus.run()` reads the WHOLE `normalized/` directory and replaces the
corpus with it. In a working checkout that directory held two files against a
corpus of ten sources, so a full rebuild to add the redacted client extract would
have deleted eight of them (the shrink guard would have refused, but only because
the result happened to be small enough). This splices one source in place and
copies every other source's bytes through untouched.

These tests run against a temporary knowledge directory by patching the module
attributes `rebuild_source` reads at CALL time — not by reloading, which in this
repository has cost 25 failures and 220 errors when tried on `app.settings`.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from data.rag import build_corpus, common, rebuild_source  # noqa: E402

LABEL = "A redacted extract used only by these tests"


@pytest.fixture
def knowledge(tmp_path, monkeypatch):
    """A throwaway corpus of two existing sources, plus a normalized/ dir."""
    (tmp_path / "normalized").mkdir()
    chunks = tmp_path / "chunks.jsonl"
    existing = [
        {"chunk_id": "a1", "doc_id": "a", "source": "Existing A",
         "text": "alpha " * 40, "licence": "public"},
        {"chunk_id": "b1", "doc_id": "b", "source": "Existing B",
         "text": "bravo " * 40, "licence": "public"},
    ]
    chunks.write_text("".join(json.dumps(r) + "\n" for r in existing),
                      encoding="utf-8")
    monkeypatch.setattr(common, "KNOWLEDGE", tmp_path)
    monkeypatch.setattr(common, "CHUNKS", chunks)
    monkeypatch.setattr(rebuild_source, "_BACKED_UP", None)
    return tmp_path


def _write_normalized(knowledge, name, docs):
    path = knowledge / "normalized" / f"{name}.jsonl"
    path.write_text("".join(json.dumps(d) + "\n" for d in docs),
                    encoding="utf-8")
    return path


def _doc(doc_id, text, source=LABEL):
    return {"doc_id": doc_id, "title": "T", "source": source,
            "licence": "internal",
            "text": f"# {doc_id}\n\n" + (text + " ") * 60}


def _sources(knowledge):
    out = {}
    for line in (knowledge / "chunks.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            s = json.loads(line)["source"]
            out[s] = out.get(s, 0) + 1
    return out


def test_it_adds_one_source_and_leaves_every_other_source_intact(knowledge):
    _write_normalized(knowledge, "extract", [
        _doc("d1", "Glazing Ug 0.50 W/(m2K) triple unit"),
        _doc("d2", "Slab insulation 300 mm with lambda 0.035"),
    ])
    before = _sources(knowledge)

    n = rebuild_source.splice_normalized("extract")

    after = _sources(knowledge)
    assert n > 0 and after[LABEL] == n
    # The whole point: the other sources are copied through, not rebuilt.
    assert after["Existing A"] == before["Existing A"]
    assert after["Existing B"] == before["Existing B"]


def test_a_dry_run_writes_nothing(knowledge):
    _write_normalized(knowledge, "extract", [_doc("d1", "Ug 0.50 glazing")])
    raw_before = (knowledge / "chunks.jsonl").read_bytes()
    rebuild_source.splice_normalized("extract", dry_run=True)
    assert (knowledge / "chunks.jsonl").read_bytes() == raw_before


def test_running_it_twice_replaces_rather_than_duplicates(knowledge):
    """A splice, not an append: re-running after the extract changes must not
    leave two copies of the source competing for the same top-6."""
    _write_normalized(knowledge, "extract", [_doc("d1", "Ug 0.50 glazing")])
    first = rebuild_source.splice_normalized("extract")
    rebuild_source._BACKED_UP = None  # a second invocation backs up afresh
    second = rebuild_source.splice_normalized("extract")
    assert _sources(knowledge)[LABEL] == second == first


def test_it_refuses_a_file_carrying_more_than_one_source(knowledge):
    _write_normalized(knowledge, "mixed", [
        _doc("d1", "one", source=LABEL),
        _doc("d2", "two", source="Some Other Label"),
    ])
    with pytest.raises(SystemExit, match="refuses to guess"):
        rebuild_source.splice_normalized("mixed")


def test_it_refuses_a_label_the_project_scope_guard_refuses_outright(knowledge):
    """Every chunk would be refused; the answer is the redacted extract."""
    scoped = next(iter(build_corpus.PROJECT_SCOPED_SOURCES))
    _write_normalized(knowledge, "raw_client", [_doc("d1", "x", source=scoped)])
    with pytest.raises(SystemExit, match="PROJECT_SCOPED_SOURCES"):
        rebuild_source.splice_normalized("raw_client")


def test_it_refuses_when_every_chunk_is_refused(knowledge):
    """Splicing nothing is a silent no-op for a new label and a DELETION for an
    existing one. Neither is what the person running it meant."""
    identity = ("Client: Johanna Meijer, Dorpsstraat 14, mail "
                "someone@example.com. ")
    _write_normalized(knowledge, "dirty", [_doc("d1", identity)])
    before = (knowledge / "chunks.jsonl").read_bytes()
    with pytest.raises(SystemExit, match="no admitted chunks"):
        rebuild_source.splice_normalized("dirty")
    assert (knowledge / "chunks.jsonl").read_bytes() == before


def test_a_missing_normalized_file_is_an_error_not_a_no_op(knowledge):
    with pytest.raises(SystemExit, match="no "):
        rebuild_source.splice_normalized("does_not_exist")
