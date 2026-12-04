"""``graph_status`` reports which STEP a compile is on — and never a percentage.

A compile is measured at 88 s and can exceed 120 s on a shared VPS. That is well
past the 2-10 s a looped animation is for, so a bare spinner was the wrong
control, and until now the client had nothing else to show: ``graph_status``
returned ``{ready, node_count, error}`` and nothing about progress.

The assertions that earn their place here are the REFUSALS.

Reporting a percentage would be the obvious thing to add and it is the one thing
this module must not do: it does not know how many cells a workbook has until it
has parsed them, and the five steps are wildly unequal in cost. "Compiling the
dependency graph" is a fact. "43%" would be this platform inventing a number
about itself, which its own first guardrail forbids — and the frontend has
already been caught doing exactly that once, with an ``onProgress(10)`` fired
before a byte was sent.

The other refusal is the ABSENT case. A queued job has not started, and a status
that said "reading" for it would be describing work nobody has begun.
"""
from __future__ import annotations

import weakref

import pytest

from app import phpp_brain


@pytest.fixture(autouse=True)
def _clean_registers():
    """The registers are module-level, so a leaked key would leak between tests."""
    phpp_brain._compile_stage.clear()
    phpp_brain._compile_errors.clear()
    yield
    phpp_brain._compile_stage.clear()
    phpp_brain._compile_errors.clear()


def test_the_vocabulary_is_declared_in_the_order_the_compile_runs():
    # Exported so a client can render every step and mark the current one,
    # rather than discovering the vocabulary one compile at a time.
    assert phpp_brain.COMPILE_STAGES == (
        "reading",
        "graph",
        "knowledge",
        "validations",
        "saving",
    )


def test_every_stage_the_compile_sets_is_in_the_declared_vocabulary():
    # A stage set in `_compile_session` but missing from `COMPILE_STAGES` would
    # reach a client that has no wording for it — and the client owns the
    # wording, in two languages. Read from the source rather than re-typed,
    # because a hand-kept second list is what drifts.
    import inspect
    import re

    src = inspect.getsource(phpp_brain._compile_session)
    set_stages = set(re.findall(r'_set_stage\(key,\s*"([a-z]+)"\)', src))
    assert set_stages, "no _set_stage calls found — this test can no longer fail"
    assert set_stages <= set(phpp_brain.COMPILE_STAGES), set_stages


def test_no_stage_is_reported_when_nothing_is_compiling(tmp_path):
    # ABSENT, not "unknown" and not a zero. A queued job has not started.
    f = tmp_path / "book.xlsx"
    f.write_bytes(b"not really a workbook")
    status = phpp_brain.graph_status(str(f))
    assert status["ready"] is False
    assert "stage" not in status


def test_the_running_step_is_reported_by_name(tmp_path):
    f = tmp_path / "book.xlsx"
    f.write_bytes(b"not really a workbook")
    key = phpp_brain._content_key(str(f))
    phpp_brain._set_stage(key, "knowledge")

    status = phpp_brain.graph_status(str(f))
    assert status["stage"] == "knowledge"
    assert status["ready"] is False


def test_disk_graph_is_not_ready_while_knowledge_is_still_compiling(tmp_path, monkeypatch):
    f = tmp_path / "book.xlsx"
    f.write_bytes(b"compile in progress")
    key = phpp_brain._content_key(str(f))
    monkeypatch.setattr(phpp_brain, "_CACHE_DIR", tmp_path)
    (tmp_path / f"{key}.json.gz").write_bytes(b"graph already written")
    phpp_brain._set_stage(key, "knowledge")
    assert phpp_brain.graph_status(str(f)) == {
        "ready": False, "node_count": None, "stage": "knowledge"}


def test_the_status_carries_no_percentage_in_any_state(tmp_path):
    # The refusal, stated as a test so it cannot be "improved" into existence.
    # This module cannot honestly produce one: it does not know a workbook's
    # size until it has parsed it, and the five steps differ wildly in cost.
    f = tmp_path / "book.xlsx"
    f.write_bytes(b"not really a workbook")
    key = phpp_brain._content_key(str(f))

    seen = [phpp_brain.graph_status(str(f))]
    for stage in phpp_brain.COMPILE_STAGES:
        phpp_brain._set_stage(key, stage)
        seen.append(phpp_brain.graph_status(str(f)))
    phpp_brain._compile_errors[key] = "boom"
    seen.append(phpp_brain.graph_status(str(f)))

    for status in seen:
        for key_name, value in status.items():
            assert "percent" not in key_name and "pct" not in key_name, key_name
            # And no bare number that could be read as one.
            if key_name not in {"node_count"}:
                assert not isinstance(value, float), (key_name, value)


def test_a_failed_compile_reports_the_error_and_not_a_stale_step(tmp_path):
    # A failure that left "knowledge" behind would have the client reporting
    # work in progress forever, next to an error.
    f = tmp_path / "book.xlsx"
    f.write_bytes(b"not really a workbook")
    key = phpp_brain._content_key(str(f))
    phpp_brain._set_stage(key, "knowledge")
    phpp_brain._compile_errors[key] = "openpyxl said no"

    status = phpp_brain.graph_status(str(f))
    assert status["error"] == "openpyxl said no"
    assert "stage" not in status, "the error branch must win over a leftover stage"


def test_the_stage_register_is_keyed_by_CONTENT_not_by_path(tmp_path):
    # Two paths holding the same bytes are one compile — that is what the
    # content key is for — so a stage set through one is visible through the
    # other. If this ever stopped being true, two readers of the same workbook
    # would see different progress for the same work.
    a = tmp_path / "a.xlsx"
    b = tmp_path / "b.xlsx"
    a.write_bytes(b"identical bytes")
    b.write_bytes(b"identical bytes")

    phpp_brain._set_stage(phpp_brain._content_key(str(a)), "graph")
    assert phpp_brain.graph_status(str(b))["stage"] == "graph"


# ── the cycle census ─────────────────────────────────────────────────────────
#
# `detect_cycles` returned `nx.find_cycle`'s first cycle and stopped, while its
# docstring promised "a list of example cycles ... capped at a handful" — a
# function that was never written. Every consumer counting it counted to one.
#
# Measured on the reference workbook (589,838 cells, 1,415,930 edges): **19
# independent circular-reference clusters reported as the digit 1**, in a tile
# whose whole purpose is to say how broken the file is, and in `read_file`'s
# model-facing render, where a false number becomes prose.


def _cyclic_graph(edges):
    """The smallest thing `detect_cycles` accepts: an object with `.graph`."""
    import networkx as nx

    class _M:
        pass

    m = _M()
    g = nx.DiGraph()
    g.add_edges_from(edges)
    m.graph = g
    return m


def test_every_independent_cycle_is_counted_not_just_the_first():
    from app import phpp_bridge

    # Three disjoint rings. `nx.find_cycle` finds ONE of them.
    m = _cyclic_graph([
        ("A1", "A2"), ("A2", "A3"), ("A3", "A1"),
        ("B1", "B2"), ("B2", "B1"),
        ("C1", "C2"), ("C2", "C3"), ("C3", "C4"), ("C4", "C1"),
    ])
    found = phpp_bridge.detect_cycles(m)
    assert len(found) == 3, found


def test_the_biggest_cycle_comes_first_so_a_capped_render_shows_the_worst():
    from app import phpp_bridge

    m = _cyclic_graph([
        ("S1", "S2"), ("S2", "S1"),
        ("B1", "B2"), ("B2", "B3"), ("B3", "B4"), ("B4", "B1"),
    ])
    found = phpp_bridge.detect_cycles(m)
    assert [c["length"] for c in found] == [4, 2]


def test_a_self_reference_is_a_cycle():
    from app import phpp_bridge

    # A cell that refers to itself. `strongly_connected_components` reports it
    # as a singleton, which a bare `len(c) > 1` filter would drop.
    m = _cyclic_graph([("A1", "A1"), ("B1", "B2"), ("B2", "B1")])
    found = phpp_bridge.detect_cycles(m)
    assert len(found) == 2, found
    assert any(c["cells"] == ["A1"] for c in found), found


def test_cells_is_an_ordered_ring_a_reader_can_follow():
    from app import phpp_bridge

    # THE NAMES ARE CHOSEN SO SORTED ORDER IS NOT THE RING, and that is the
    # whole test. The first version used A1->A2->A3->A1, where alphabetical
    # order happens to BE the cycle — so replacing the walk with
    # `sorted(cluster)` passed it. A check that cannot reach the code it guards
    # is indistinguishable from one that passes.
    #
    # Here the ring is A1 -> C1 -> B1 -> A1 while sorted() gives A1, B1, C1.
    m = _cyclic_graph([("A1", "C1"), ("C1", "B1"), ("B1", "A1")])
    cells = phpp_bridge.detect_cycles(m)[0]["cells"]
    assert set(cells) == {"A1", "B1", "C1"}
    assert cells != sorted(cells), "sorted order must not be able to pass this"
    # Consecutive entries are real edges — a path, not a set dressed as one.
    ring = cells + [cells[0]]
    assert all((ring[i], ring[i + 1]) in m.graph.edges for i in range(len(cells))), cells


def test_an_acyclic_workbook_still_reports_a_real_zero():
    from app import phpp_bridge

    m = _cyclic_graph([("A1", "A2"), ("A2", "A3")])
    assert phpp_bridge.detect_cycles(m) == []


# ── the census is cached, because it runs on every turn ──────────────────────
#
# MEASURED on the reference workbook (589,838 nodes / 1,415,930 edges), wall
# clock: the old first-cycle probe cost 1.63 s and this census costs 5.51 s with
# a 238 MB allocation peak; cached, 100 calls take 0.6 ms. `read_file` is the
# prompted first tool of every workbook question and reaches this through
# `phpp_brain.query(session, "integrity")`, so correcting the count from 1 to 19
# put 3.9 s and 227 MB at the front of every question on a one-worker box. The
# graph is immutable for the life of a session, so the answer is a pure function
# of the object — and in steady state this is now cheaper than what it replaced.


def test_the_census_is_computed_once_per_graph(monkeypatch):
    from app import phpp_bridge
    import networkx as nx

    calls = {"n": 0}
    real = nx.strongly_connected_components

    def counted(g):
        calls["n"] += 1
        return real(g)

    monkeypatch.setattr(phpp_bridge.nx, "strongly_connected_components", counted)

    m = _cyclic_graph([("A1", "A2"), ("A2", "A1")])
    first = phpp_bridge.detect_cycles(m)
    second = phpp_bridge.detect_cycles(m)
    third = phpp_bridge.detect_cycles(m)

    assert first == second == third, (first, second, third)
    assert calls["n"] == 1, f"walked the graph {calls['n']} times, not once"


def test_an_acyclic_graph_is_cached_too():
    # The zero answer still costs a full `is_directed_acyclic_graph` pass — 1.25 s
    # on the reference workbook — so it is exactly as worth remembering as a
    # non-zero one. Caching only the interesting branch would leave every clean
    # workbook paying the whole bill on every turn.
    from app import phpp_bridge
    import networkx as nx

    m = _cyclic_graph([("A1", "A2"), ("A2", "A3")])
    assert phpp_bridge.detect_cycles(m) == []
    assert m in phpp_bridge._CYCLES_CACHE

    # And a later call does not re-walk it: break the graph and the answer holds.
    m.graph = nx.DiGraph()
    assert phpp_bridge.detect_cycles(m) == []


def test_a_caller_cannot_corrupt_the_next_reader_s_answer():
    # `error_scanner` iterates this list and `toolkit` renders it. Handing out
    # the stored object would make the second reader's answer depend on what the
    # first one did to it.
    from app import phpp_bridge

    m = _cyclic_graph([("A1", "A2"), ("A2", "A1")])
    first = phpp_bridge.detect_cycles(m)
    first.clear()
    first_again = phpp_bridge.detect_cycles(m)
    assert len(first_again) == 1, first_again

    first_again[0]["cells"].append("SPURIOUS")
    assert "SPURIOUS" not in phpp_bridge.detect_cycles(m)[0]["cells"]


def test_two_workbooks_do_not_share_one_answer():
    # The key is the graph object, so two open sessions each get their own.
    from app import phpp_bridge

    cyclic = _cyclic_graph([("A1", "A2"), ("A2", "A1")])
    clean = _cyclic_graph([("A1", "A2"), ("A2", "A3")])
    assert len(phpp_bridge.detect_cycles(cyclic)) == 1
    assert phpp_bridge.detect_cycles(clean) == []
    assert len(phpp_bridge.detect_cycles(cyclic)) == 1


def test_the_entry_dies_with_the_graph_rather_than_being_evicted_by_hand():
    # Keyed weakly, so a dropped session takes its census with it. A dict keyed
    # on a file id would grow for as long as the process lives.
    import gc

    from app import phpp_bridge

    m = _cyclic_graph([("A1", "A2"), ("A2", "A1")])
    phpp_bridge.detect_cycles(m)
    assert len(phpp_bridge._CYCLES_CACHE) >= 1
    ref = weakref.ref(m)
    del m
    gc.collect()
    assert ref() is None, "the graph outlived the test, so this proves nothing"


def test_a_graph_that_cannot_be_weak_referenced_still_gets_an_answer():
    # A test double or a slotted stub is not weak-referenceable. Refusing to
    # cache it is correct; refusing to ANSWER would turn an optimisation into a
    # new failure mode.
    import networkx as nx

    from app import phpp_bridge

    class _Slotted:
        __slots__ = ("graph",)

    m = _Slotted()
    g = nx.DiGraph()
    g.add_edges_from([("A1", "A2"), ("A2", "A1")])
    m.graph = g
    assert len(phpp_bridge.detect_cycles(m)) == 1
