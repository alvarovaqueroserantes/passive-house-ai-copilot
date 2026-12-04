"""The membership walks answer one question with one answer, at any cap.

THE DEFECT. ``analysis.MEMBERSHIP_MAX_RANGES`` is a budget, and both membership
walks used to spend it in an order that ``PYTHONHASHSEED`` decided. Both seeded
their traversal state straight out of a ``set``::

    exact = reverse_cone(model, seeds)
    state = {n: (0, ()) for n in exact}
    level = list(state)               # <- set iteration order over strings

so *which* collapsed tables had been opened when the cap bit was a property of
the process, not of the workbook. Measured on the reference workbook
(589,838 nodes, ``phpp-graph/build/compiled_graph.json.gz``),
``reverse_cone_membership(["Verification!I36"], max_ranges=4000)`` in three fresh
processes returned three different cones — shas ``0a6e5713…``, ``f9b7309d…``,
``6124840…``, with 78, 73 and 73 ranges opened and 2, 0 and 1 catalogues
reported. Pinning ``PYTHONHASHSEED=0`` made all three agree, which identifies the
cause and is not a fix: production sets no hash seed. The forward walk carried
the same defect — at ``max_ranges=300`` from ``U-values!R55`` three fresh
processes returned 45,728 / 45,728 / 45,744 nodes under two different shas.

WHY THAT IS A DEFECT AND NOT AN INEFFICIENCY. These two functions are how the
platform answers *"where does this number come from"* and *"which cells can move
this KPI"*. On a platform whose first rule is that numbers come from the engine
and are never invented, a provenance answer that changes between processes is
the same class of failure as a number that does. And the old code announced the
cut with a bare ``truncated: True`` — a caller could not tell a workbook with
fewer dependencies from a budget that ran out inside one.

WHAT IS ASSERTED HERE. The synthetic cases run everywhere, including CI, and are
the gate: they reproduce the defect in miniature (verified against the pre-fix
code — five hash seeds gave five different cones and five different sets of
opened tables) and prove it is gone. The reference-workbook cases are marked
``slow`` and skip where the compiled cache is absent, per the rule
``phpp-graph/tests/test_platform.py`` already follows for this gitignored file;
they pin the real numbers, which no synthetic fixture can stand in for.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from phpp import analysis
from phpp.build import GRAPH_CACHE
from phpp.graph_engine import GraphModel

#: ``ai-svc/phpp-graph`` — what a child process needs on ``PYTHONPATH``.
PKG_ROOT = Path(analysis.__file__).resolve().parents[1]

HEATING = "Verification!I36"

#: The recorded reference-workbook baseline, measured 2026-08-30 on the
#: 589,838-node compiled cache::
#:
#:   reverse_cone_membership(["Verification!I36"], max_hops=4, max_ranges=200_000)
#:
#: 258,880 nodes; ``sha256("".join(sorted(cone)))`` = 2818e2f45e5b02a3…;
#: ``U-values!R55`` reached at hop 2; not truncated. This is the shape production
#: takes (``app/phpp_bridge.membership_reverse_cone`` passes ``max_ranges=200_000``),
#: and the fix must leave it byte-identical — a determinism fix that moved the
#: production answer would be a regression wearing a correctness costume.
REFERENCE_NODES = 258_880
REFERENCE_SHA = "2818e2f45e5b02a3"

_needs_graph = pytest.mark.skipif(
    not GRAPH_CACHE.exists(),
    reason=f"compiled graph cache absent ({GRAPH_CACHE}); "
           "build it with `python -m phpp.build` from ai-svc/phpp-graph")


# ── fixtures in miniature ────────────────────────────────────────────────────

def _add(model: GraphModel, coord: str) -> None:
    sheet, cell = coord.split("!", 1)
    model.nodes[coord] = {
        "id": coord, "sheet": sheet, "cell": cell, "value": None, "formula": None,
        "taxonomy": "LEAF_INPUT", "category": "CATEGORY_A",
        "in_degree": 0, "out_degree": 0, "named_range": None,
    }
    model.graph.add_node(coord)


def collapsed_table_model(reverse_insertion: bool = False) -> GraphModel:
    """Thirty collapsed 1-D tables, each aggregating into one KPI.

    ``Env07!A1:A20 -> Env07!C1 -> Verification!I36``, thirty times: the shape the
    reverse walk exists to open, because a collapsed range node has zero
    predecessors and the plain reverse cone stops at it.

    ``reverse_insertion`` builds the identical graph with every node and edge
    added in the opposite order, so a test can prove the answer depends on the
    graph and not on how it was assembled.
    """
    model = GraphModel()
    order = range(30, 0, -1) if reverse_insertion else range(1, 31)
    coords: list[str] = []
    for i in order:
        coords += [f"Env{i:02d}!A1:A20", f"Env{i:02d}!C1"]
    coords.append(HEATING)
    for coord in (reversed(coords) if reverse_insertion else coords):
        _add(model, coord)
    for i in order:
        model.graph.add_edge(f"Env{i:02d}!A1:A20", f"Env{i:02d}!C1")
        model.graph.add_edge(f"Env{i:02d}!C1", HEATING)
    return model


def membership_seed_model() -> GraphModel:
    """The same thirty tables, plus the member cell a user would type into.

    ``Env07!A1`` is a real cell with no edges of its own — it is inside the
    collapsed range, which is the whole reason membership routing exists — so the
    FORWARD walk reaches the KPI from it only by taking a membership hop, and
    that hop is what ``max_ranges`` budgets.
    """
    model = collapsed_table_model()
    for i in range(1, 31):
        _add(model, f"Env{i:02d}!A1")
    return model


MEMBER_SEEDS = [f"Env{i:02d}!A1" for i in range(1, 31)]
ALL_RANGES = {f"Env{i:02d}!A1:A20" for i in range(1, 31)}


def cone_sha(cone) -> str:
    return hashlib.sha256("".join(sorted(cone)).encode()).hexdigest()[:16]


# ── fresh processes: the property the whole unit is about ────────────────────

_CHILD = r'''
import hashlib, json, os, sys
sys.path.insert(0, os.environ["PKG_ROOT"])
sys.path.insert(0, os.environ["TEST_DIR"])
from test_membership_determinism import (
    collapsed_table_model, membership_seed_model, cone_sha, HEATING, MEMBER_SEEDS)
from phpp import analysis

which = os.environ["WALK"]
if which == "reverse":
    out = analysis.reverse_cone_membership(
        collapsed_table_model(), [HEATING], max_ranges=100)
else:
    out = analysis.forward_cone_membership(
        membership_seed_model(), MEMBER_SEEDS, max_ranges=5)
print(json.dumps({
    "nodes": len(out["cone"]),
    "sha": cone_sha(out["cone"]),
    "truncated": out["truncated"],
    "ranges_used": out["ranges_used"],
    # ``.get``, not ``[...]``: the child must run against a build with no
    # ``truncation`` key at all, so that what fails on the pre-fix code is the
    # determinism assertion itself and not a KeyError standing in for it. A test
    # that only detects the new schema does not detect the old bug.
    "truncation": out.get("truncation"),
}))
'''


def _in_fresh_processes(tmp_path: Path, walk: str, seeds=("1", "2", "3")) -> list[dict]:
    """Run the same walk in N fresh interpreters under DIFFERENT hash seeds.

    Explicit seeds rather than Python's own randomisation: a test that relies on
    three random seeds happening to differ is a test that can pass by luck. These
    three are known to have produced three different answers from the pre-fix
    code on this fixture.
    """
    child = tmp_path / "child.py"
    child.write_text(_CHILD, encoding="utf-8")
    results = []
    for seed in seeds:
        env = {
            **os.environ,
            "PYTHONHASHSEED": seed,
            "PKG_ROOT": str(PKG_ROOT),
            "TEST_DIR": str(Path(__file__).resolve().parent),
            "WALK": walk,
        }
        proc = subprocess.run([sys.executable, str(child)], env=env,
                              capture_output=True, text=True, timeout=300)
        assert proc.returncode == 0, f"child (seed {seed}) failed:\n{proc.stderr}"
        results.append(json.loads(proc.stdout.strip().splitlines()[-1]))
    return results


def test_a_capped_reverse_walk_gives_one_answer_across_hash_seeds(tmp_path):
    """THE headline. Three fresh processes, three hash seeds, one sha.

    Against the pre-fix code this same fixture returned five different cones for
    five seeds (``93f14fb3…``, ``5a43112…``, ``de625b4…``, ``0ec5582…``,
    ``4395108…``) and five different sets of opened tables. It is not a test that
    could have passed before.
    """
    runs = _in_fresh_processes(tmp_path, "reverse")

    assert all(r["truncated"] for r in runs), "the cap must actually bite"
    assert len({r["sha"] for r in runs}) == 1, (
        "one question, more than one answer: " + repr([r["sha"] for r in runs]))
    assert len({r["nodes"] for r in runs}) == 1
    assert len({tuple(r["ranges_used"]) for r in runs}) == 1, (
        "the cone agreed but the tables it was built from did not")
    assert len({json.dumps(r["truncation"], sort_keys=True) for r in runs}) == 1


def test_a_capped_forward_walk_gives_one_answer_across_hash_seeds(tmp_path):
    """The forward walk carries the same budget and had the same defect.

    Pre-fix, seeds 1/2/3 opened ``Env17,22,28,03,04`` / ``Env16,21,05,29,09`` /
    ``Env16,27,04,23,24`` — three different claims about which levers were even
    considered.
    """
    runs = _in_fresh_processes(tmp_path, "forward")

    assert all(r["truncated"] for r in runs)
    assert len({r["sha"] for r in runs}) == 1, repr([r["sha"] for r in runs])
    assert len({tuple(r["ranges_used"]) for r in runs}) == 1


# ── the same property, without paying for a subprocess ───────────────────────

def test_the_reverse_answer_does_not_depend_on_node_insertion_order():
    """Same graph, assembled backwards: same answer.

    A hash seed is one way an iteration order leaks in; the order the graph was
    built in is another, and it survives ``PYTHONHASHSEED=0``. The guarantee has
    to be a property of this function, not of the backend that happens to be
    loaded.
    """
    forwards = analysis.reverse_cone_membership(
        collapsed_table_model(), [HEATING], max_ranges=100)
    backwards = analysis.reverse_cone_membership(
        collapsed_table_model(reverse_insertion=True), [HEATING], max_ranges=100)

    assert forwards["cone"] == backwards["cone"]
    assert forwards["ranges_used"] == backwards["ranges_used"]
    assert forwards["truncation"] == backwards["truncation"]
    assert forwards["reached_via"] == backwards["reached_via"]


def test_the_forward_answer_does_not_depend_on_the_order_the_seeds_arrive_in():
    """A guard, and stated as one: reversing the seed list must not move the cut.

    Unlike its reverse counterpart this does NOT reproduce the original defect —
    within a single process the pre-fix code saw one hash order for both calls
    and agreed with itself. Hash-seed variance is the subprocess test above; this
    pins the caller-visible half, which is the one a future refactor is most
    likely to break by threading ``seeds`` order into the level.
    """
    a = analysis.forward_cone_membership(
        membership_seed_model(), MEMBER_SEEDS, max_ranges=5)
    b = analysis.forward_cone_membership(
        membership_seed_model(), list(reversed(MEMBER_SEEDS)), max_ranges=5)

    assert a["cone"] == b["cone"]
    assert a["ranges_used"] == b["ranges_used"]
    assert a["truncation"] == b["truncation"]


def test_the_budget_buys_the_tables_nearest_the_kpi_first():
    """Determinism is necessary; THIS is what makes the chosen order defensible.

    ``_cone_ordered`` walks BFS distance from the seeds and settles ties by name,
    so a cap that can only afford six of thirty tables buys six — not six drawn
    from wherever a hash seed pointed. On this fixture every table is one hop
    from the KPI, so the tie-break is the whole order and it is the names.
    """
    out = analysis.reverse_cone_membership(
        collapsed_table_model(), [HEATING], max_ranges=100)

    assert out["ranges_used"] == [f"Env{i:02d}!A1:A20" for i in range(1, 7)]


def test_the_ordered_cone_has_exactly_the_membership_of_the_set_cone():
    """The order changed; the answer did not.

    ``_cone_ordered`` replaced ``reverse_cone``/``forward_cone`` as the seed of
    the traversal state, so it has to agree with them on membership or every
    result above is measuring a different cone.
    """
    model = membership_seed_model()

    back = analysis._cone_ordered(model, [HEATING], reverse=True)
    assert set(back) == analysis.reverse_cone(model, [HEATING])
    assert len(back) == len(set(back)), "a node was ordered twice"
    assert back[0] == HEATING, "the seed is at distance 0"

    fwd = analysis._cone_ordered(model, ["Env07!C1"], reverse=False)
    assert set(fwd) == analysis.forward_cone(model, ["Env07!C1"])
    assert fwd == ["Env07!C1", HEATING], "distance order, seed first"


# ── a cap that bites says what it cost ───────────────────────────────────────

def test_a_reverse_cap_names_the_table_it_stopped_inside_and_the_ones_it_never_saw():
    """``truncated: True`` alone let a truncated cone pass for a small workbook.

    Six tables opened, the sixth only partially, twenty-four never examined at
    all — and those twenty-four appeared in NEITHER ``ranges_used`` NOR
    ``ranges_not_expanded``, so nothing in the old return value distinguished
    them from tables that do not exist.
    """
    out = analysis.reverse_cone_membership(
        collapsed_table_model(), [HEATING], max_ranges=100)
    tr = out["truncation"]

    assert out["truncated"] is True
    assert tr["reason"] == "max_members", "cells, not range nodes — the name lies"
    assert tr["limit"] == 100
    assert tr["members_added"] == 100
    assert tr["hop"] == 1
    assert tr["stopped_in_range"] == "Env06!A1:A20"
    assert tr["members_left_in_range"] == 20
    assert tr["ranges_unvisited_count"] == 24
    assert tr["ranges_unvisited"][0] == "Env07!A1:A20"

    # Nothing vanishes: every table is either used (the partial one included) or
    # named as unvisited.
    assert len(out["ranges_used"]) + tr["ranges_unvisited_count"] == len(ALL_RANGES)


def test_a_forward_cap_names_the_other_budget_and_the_hop_it_could_not_take():
    """The forward walk spends the SAME constant in a different currency.

    ``max_ranges`` caps range NODES on the membership hop and member CELLS on a
    2-D expansion, so a caller that only sees ``truncated: True`` cannot tell
    which number it would have to raise. ``reason`` is that number's name.
    """
    out = analysis.forward_cone_membership(
        membership_seed_model(), MEMBER_SEEDS, max_ranges=5)
    tr = out["truncation"]

    assert out["truncated"] is True
    assert tr["reason"] == "max_ranges"
    assert tr["limit"] == 5
    assert tr["hop"] == 1
    assert tr["stopped_at_cell"] == "Env06!A1"
    assert tr["range_not_taken"] == "Env06!A1:A20"
    # The unopened tables are NOT in the unvisited level — the level holds cells,
    # and each cell's ranges are what the hop would have taken. Reporting only
    # the range nodes in the tail said "nothing left out" while 25 of 30 were.
    assert tr["ranges_unvisited_count"] == 25
    assert set(tr["ranges_unvisited"]) <= ALL_RANGES


def test_the_unvisited_sample_never_stands_in_for_the_count():
    """The truncation report is itself bounded, and says so.

    A record that silently listed the first twenty of a hundred would be the
    original bug in a smaller box.
    """
    out = analysis.reverse_cone_membership(
        collapsed_table_model(), [HEATING], max_ranges=100)
    tr = out["truncation"]

    assert len(tr["ranges_unvisited"]) == analysis._TRUNCATION_SAMPLE
    assert tr["ranges_unvisited_count"] > len(tr["ranges_unvisited"])
    assert tr["ranges_unvisited"] == sorted(tr["ranges_unvisited"])


def test_an_uncapped_walk_reports_no_truncation_at_all():
    """``truncation`` is ``None``, not an empty dict: nothing was cut."""
    out = analysis.reverse_cone_membership(
        collapsed_table_model(), [HEATING], max_ranges=100_000)

    assert out["truncated"] is False
    assert out["truncation"] is None
    assert set(out["ranges_used"]) == ALL_RANGES


def test_a_truncated_cone_only_ever_loses_nodes():
    """A cap must subtract from the answer, never add to it.

    The capped cone has to be a subset of the uncapped one — otherwise the
    "deterministic prefix" claim is describing a different walk, not a shorter
    one.
    """
    model = collapsed_table_model()
    capped = analysis.reverse_cone_membership(model, [HEATING], max_ranges=100)
    full = analysis.reverse_cone_membership(model, [HEATING], max_ranges=100_000)

    assert capped["cone"] < full["cone"]
    assert set(capped["ranges_used"]) < set(full["ranges_used"])


def test_a_zero_budget_still_answers_with_the_plain_cone():
    """The degenerate cap is reported, not crashed through.

    ``tests/test_phpp_bridge.py`` already pins ``max_ranges=0`` on the forward
    walk; this is the reverse mirror, and it is the case where "returned a
    smaller cone" and "returned nothing" are easiest to confuse.
    """
    out = analysis.reverse_cone_membership(
        collapsed_table_model(), [HEATING], max_ranges=0)

    assert out["truncated"] is True
    assert out["truncation"]["members_added"] == 0
    assert out["truncation"]["ranges_unvisited_count"] == len(ALL_RANGES) - 1
    assert out["cone"] == analysis.reverse_cone(collapsed_table_model(), [HEATING])


# ── the reference workbook: the numbers a fixture cannot stand in for ────────

@pytest.fixture(scope="module")
def reference_graph():
    return GraphModel.load(GRAPH_CACHE)


@_needs_graph
@pytest.mark.slow
def test_the_production_shaped_reverse_walk_is_byte_identical_to_its_baseline(
        reference_graph):
    """The fix must not have moved the answer production actually takes.

    ``app/phpp_bridge.membership_reverse_cone`` passes ``max_ranges=200_000``, and
    at that cap the heating cone does not truncate — so the ordering change must
    be invisible in the result and visible only in the order it was built. Both
    are asserted: the cone by sha, and determinism by ``ranges_used``, which used
    to differ between processes even when the cone did not.
    """
    out = analysis.reverse_cone_membership(
        reference_graph, [HEATING], max_hops=4, max_ranges=200_000)

    assert len(out["cone"]) == REFERENCE_NODES
    assert cone_sha(out["cone"]) == REFERENCE_SHA
    assert out["truncated"] is False and out["truncation"] is None
    assert out["hops"]["U-values!R55"] == 2, (
        "the wall U-value is the cell this walk exists to reach")
    assert out["exact"] == analysis.reverse_cone(reference_graph, [HEATING])


@_needs_graph
@pytest.mark.slow
def test_the_real_workbook_at_the_library_default_truncates_and_says_so(
        reference_graph):
    """``MEMBERSHIP_MAX_RANGES = 4000`` does not fit this workbook, on purpose.

    Production overrides it to 200,000 and anything calling the library directly
    does not. That override is load-bearing, it lives in another package, and it
    used to be undocumented — so the library default is left where it is and made
    to state its own cost instead of being quietly raised, which would hide the
    same cliff behind a bigger workbook.

    Measured 2026-08-30 on the 589,838-node cache: 14,849 nodes, 41 tables opened,
    the budget spent on hop 1 inside ``Shading!AO23:AO175``, 150 tables never
    examined — the Climate columns among them — and ``U-values!R55`` absent.
    """
    out = analysis.reverse_cone_membership(
        reference_graph, [HEATING], max_hops=3, max_ranges=4000)
    tr = out["truncation"]

    assert out["truncated"] is True
    assert tr["reason"] == "max_members" and tr["limit"] == 4000
    assert tr["members_added"] == 4000 and tr["hop"] == 1
    assert tr["ranges_unvisited_count"] == 150
    assert "U-values!R55" not in out["cone"], (
        "if the default reaches the wall U-value, this test is measuring "
        "something else and the numbers above are stale")

    full = analysis.reverse_cone_membership(
        reference_graph, [HEATING], max_hops=3, max_ranges=200_000)
    assert out["cone"] < full["cone"], "a cap subtracts; it does not divert"


@_needs_graph
@pytest.mark.slow
def test_the_real_workbook_gives_one_capped_answer_across_fresh_processes(tmp_path):
    """The measurement that opened this file, inverted.

    Three fresh processes at ``max_ranges=4000`` used to return 14,856 / 14,852 /
    14,854 nodes under three different shas. They now return one.
    """
    child = tmp_path / "child_real.py"
    child.write_text(
        "import hashlib, json, os, sys\n"
        "sys.path.insert(0, os.environ['PKG_ROOT'])\n"
        "from phpp.build import GRAPH_CACHE\n"
        "from phpp.graph_engine import GraphModel\n"
        "from phpp import analysis\n"
        "out = analysis.reverse_cone_membership(\n"
        "    GraphModel.load(GRAPH_CACHE), ['Verification!I36'],\n"
        "    max_hops=3, max_ranges=4000)\n"
        "print(json.dumps({\n"
        "  'nodes': len(out['cone']),\n"
        "  'sha': hashlib.sha256(''.join(sorted(out['cone'])).encode()).hexdigest()[:16],\n"
        "  'ranges_used': out['ranges_used'],\n"
        "  'truncated': out['truncated'],\n"
        "}))\n",
        encoding="utf-8")

    seen = []
    for seed in ("1", "2", "3"):
        env = {**os.environ, "PYTHONHASHSEED": seed, "PKG_ROOT": str(PKG_ROOT)}
        proc = subprocess.run([sys.executable, str(child)], env=env,
                              capture_output=True, text=True, timeout=900)
        assert proc.returncode == 0, proc.stderr
        seen.append(json.loads(proc.stdout.strip().splitlines()[-1]))

    assert all(r["truncated"] for r in seen)
    assert len({r["sha"] for r in seen}) == 1, repr([r["sha"] for r in seen])
    assert len({r["nodes"] for r in seen}) == 1
    assert len({tuple(r["ranges_used"]) for r in seen}) == 1
