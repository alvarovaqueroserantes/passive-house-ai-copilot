"""The caller that makes Brain C more than a schema: memory-block history.

`app/memory.py` writes `ON CONFLICT(scope, label) DO UPDATE SET value = excluded.value`
on a table whose labels include `decisions_log` and `assumptions`. That is
`DOC 02 §1`'s incorrect representation — *a store that keeps only the latest value
loses critical context* — sitting in the one place whose content is literally decisions.

These tests are about the write still being the write, and the history being new.

Offline: no key, no workbook, no network.
"""
from __future__ import annotations

import time

import pytest

from app import memory
from app.cognition import project_history as H
from app.cognition import temporal as T

SCOPE = "proj-casa-madrid"
OWNER = "alvaro@example.com"
OTHER = "other@example.com"


@pytest.fixture(autouse=True)
def _stores():
    memory.init_db()
    T.init_db()
    return H


def _write(text: str, *, label: str = "decisions_log", owner: str = OWNER) -> dict:
    return memory.upsert_block(SCOPE, label, text, owner=owner)


# ── the block is unchanged ───────────────────────────────────────────────────

def test_the_block_is_still_the_current_value_and_still_capped():
    """Brain C does not replace the block (`DOC 02 §4`). It stays pinned, small and
    read by the answer path exactly as before."""
    _write("n50 target 0.60 1/h")
    _write("n50 target 0.45 1/h")
    assert memory.get_blocks(SCOPE)["decisions_log"] == "n50 target 0.45 1/h"

    long = "x" * (memory.BLOCK_CAP + 500)
    stored = _write(long)
    assert len(stored["value"]) == memory.BLOCK_CAP


def test_a_write_with_no_owner_keeps_no_history_and_still_writes():
    """`upsert_block`'s owner is optional because the store predates identity being
    available everywhere. A history row scoped to nobody would be worse than none:
    `temporal` refuses an unscoped fact outright."""
    memory.upsert_block("anonymous-scope", "project", "written without identity")
    assert memory.get_blocks("anonymous-scope")["project"] == "written without identity"
    assert H.block_history(scope="anonymous-scope", label="project", owner=OWNER) == ()


def test_the_history_cannot_cost_a_memory_write(monkeypatch):
    """Same rule as `turn_tasks`: losing a history row is a gap in an audit trail,
    losing the note a user asked to keep is a defect."""
    def explode(*a, **k):
        raise RuntimeError("the temporal store is having a day")

    monkeypatch.setattr(T, "ingest_episode", explode)
    stored = _write("this must survive")
    assert stored["value"] == "this must survive"
    assert memory.get_blocks(SCOPE)["decisions_log"] == "this must survive"


# ── the history is the new part ──────────────────────────────────────────────

def test_the_value_the_overwrite_used_to_destroy_is_still_there():
    """`DOC 02`'s own motivating question, on a project's airtightness target."""
    _write("n50 target 0.60 1/h, as first agreed")
    time.sleep(0.01)
    _write("n50 target 0.45 1/h, tightened after the blower door")

    rows = H.block_history(scope=SCOPE, label="decisions_log", owner=OWNER)
    assert [r["value"] for r in rows] == [
        "n50 target 0.60 1/h, as first agreed",
        "n50 target 0.45 1/h, tightened after the blower door"]
    assert rows[0]["current"] is False and rows[0]["valid_to"] is not None
    assert rows[1]["current"] is True and rows[1]["valid_to"] is None


def test_exactly_one_value_is_current_however_often_it_is_restated():
    for _ in range(3):
        _write("n50 target 0.45 1/h")
        time.sleep(0.01)
    rows = H.block_history(scope=SCOPE, label="decisions_log", owner=OWNER)
    assert [r["current"] for r in rows] == [True]


def test_every_history_row_carries_a_followable_source():
    _write("n50 target 0.45 1/h")
    row = H.block_history(scope=SCOPE, label="decisions_log", owner=OWNER)[0]
    assert row["source"]["source_uri"] == f"arx://memory/{SCOPE}/decisions_log"
    assert row["source"]["content_hash"]


def test_a_project_note_is_the_weakest_authority_and_never_outranks_a_datasheet():
    """It is a statement, not a published specification. `DOC 06 §5` has no class for
    *our own project record*, so the nearest honest one is the weakest — and the
    consequence is that `prefers` can never rank it above a manufacturer."""
    _write("lambda is 0.030 for the insulation we chose")
    row = H.block_history(scope=SCOPE, label="decisions_log", owner=OWNER)[0]
    assert row["source"]["source_class"] == "forum_community"
    assert T.prefers("forum_community", "manufacturer_primary",
                     claim_kind="product_specification") == "manufacturer_primary"


def test_another_owner_sees_no_history():
    _write("n50 target 0.45 1/h")
    assert H.block_history(scope=SCOPE, label="decisions_log", owner=OTHER) == ()


def test_a_coined_label_does_not_mint_a_predicate():
    """`memory.upsert_block` keeps a label the model invents. `DOC 02 §2.2` permits a
    learned vocabulary layer only after curation, so an invented label must not become
    schema — it travels in the episode metadata instead, readable without being a type.
    """
    assert H._predicate_for("decisions_log") == "RECORDS_DECISIONS_LOG"
    assert H._predicate_for("cliente_prefiere_triple") == "RECORDS_NOTE"

    _write("triple glazing everywhere", label="cliente_prefiere_triple")
    rows = H.block_history(scope=SCOPE, label="cliente_prefiere_triple", owner=OWNER)
    assert [r["value"] for r in rows] == ["triple glazing everywhere"]


def test_two_labels_have_separate_timelines():
    _write("n50 target 0.45", label="decisions_log")
    _write("assuming 2.8 m floor height", label="assumptions")
    time.sleep(0.01)
    _write("assuming 3.0 m floor height", label="assumptions")

    decisions = H.block_history(scope=SCOPE, label="decisions_log", owner=OWNER)
    assumptions = H.block_history(scope=SCOPE, label="assumptions", owner=OWNER)
    assert len(decisions) == 1
    assert [r["value"] for r in assumptions] == [
        "assuming 2.8 m floor height", "assuming 3.0 m floor height"]


def test_an_empty_or_unlabelled_write_records_nothing():
    assert H.record_block(scope=SCOPE, label="", value="x", owner=OWNER) is None
    assert H.record_block(scope=SCOPE, label="a", value="   ", owner=OWNER) is None
    assert H.record_block(scope="", label="a", value="x", owner=OWNER) is None
    assert H.record_block(scope=SCOPE, label="a", value="x", owner="") is None


def test_the_memory_scope_is_the_only_isolation_key():
    """Deriving a second key from the turn's `ctx["project_id"]` would have given one
    block two different visibilities depending on which call site wrote it, and
    `temporal._visible()` reads that column. Both call sites pass the scope and nothing
    else."""
    import ast
    import inspect

    source = inspect.getsource(H.record_block)
    assert "project_id=scope" in source

    # The docstring explains the trap by naming it, so a plain substring search finds
    # the explanation and calls it the defect. Strip the prose and read the code.
    fn = ast.parse(source.lstrip()).body[0]
    if (fn.body and isinstance(fn.body[0], ast.Expr)
            and isinstance(fn.body[0].value, ast.Constant)):
        fn.body = fn.body[1:]
    code = "\n".join(ast.unparse(node) for node in fn.body)
    assert "ctx[" not in code and "project_id=project_id" not in code
