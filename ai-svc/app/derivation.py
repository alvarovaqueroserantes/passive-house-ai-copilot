"""Derivation chains — the flagship "why is this number what it is?" capability.

Given a coordinate in the user's workbook, walk the formula DAG *backwards* to
the input cells that ultimately produce it, and return the walk as a layered
graph.  Layering (rather than a flat set) is deliberate: the layers are the
causal order, which is what makes the chain readable and what the frontend
renders as a left-to-right Sugiyama diagram.

Three things keep this honest and bounded:

* **No value is invented.** Every node carries the workbook's own cached value
  and formula. Cells the graph does not know are simply absent.
* **Breadth is capped per layer, not globally**, so a wide SUM does not crowd
  out the deeper causal story. Truncation is reported, never silent.
* **Range nodes are opened, and the hop is LABELLED.** ``formula_parse`` collapses
  any reference wider than 40 cells into a synthetic ``Sheet!A1:Z99`` node, and
  those nodes have **zero predecessors** — they are pure sources in the compiled
  DAG.  Until 2026-08-30 the walk therefore discarded them ("a table node is a
  leaf by construction") and dead-ended at the table boundary, which is where
  every envelope input lives.  It now resolves a range to its member cells during
  the traversal and admits them under the graph brain's own gate, tagged
  ``via: "table"``.

Why the tag, and why the members are NOT materialised into the DAG
-----------------------------------------------------------------

Materialising cell -> collapsed-range membership edges was measured and rejected:
6,109,910 edges (1,415,930 -> 7,525,840), of which 94.3% are *true* aggregation
dependencies landing on reference catalogues — 97.97% on Climate and Components.
A true edge asserting "your heating demand depends on all 4,671,963 Climate cells"
is unfalsifiable and useless; the heating cone would go 10,849 -> 335,865 nodes, at
which point heating and peak load differ by 3 nodes of 335,868 and four different
questions get one answer.  **A dependency edge earns its place by DISCRIMINATING,
not by being true.**

So the mediation happens *during traversal* and is reported as an inference:

* a member admitted through a collapsed range carries ``via: "table"`` and
  ``via_range`` naming the range it came through;
* anything reached from such a member by real formula edges inherits the tag,
  because its presence in this chain still rests on the membership inference —
  the same rule ``phpp.analysis.reverse_cone_membership`` applies to its
  ``reached_via`` chain;
* a node reachable by real formula edges is **never** downgraded to a mediated
  one, mirroring that function's "``exact`` is computed first and never
  downgraded";
* and **no mediated edge is added to ``edges``**.  There is no such edge in the
  DAG, and inventing one here is precisely what the 6.1-million-edge
  materialisation was rejected for.  ``edge_count`` therefore stays a count of
  real formula edges.

The exact story and the mediated story also get **separate per-layer budgets**
(``_LAYER_CAP`` and ``_TABLE_LAYER_CAP``), so neither can crowd the other out.
Measured on the reference EN V10.6 workbook, ``Verification!I36`` at depth 6 offers
245 candidates in ONE layer — 31 formula-edge cells (two of them the collapsed
ranges themselves) and 214 members — for a budget of 24: under a single shared
budget the members lost every slot and the walk changed nothing at all.
"""
from __future__ import annotations

import re
from typing import Any, Optional


def _bridge():
    from . import phpp_bridge
    return phpp_bridge


def _analysis():
    """The graph brain's ``phpp.analysis``, reached through the bridge that owns it.

    ``app/phpp_bridge.py`` is the only module under ``app/`` that may import
    ``phpp.*`` (its own docstring says so), and it already holds the module under
    ``_analysis``.  Borrowing that handle keeps this module on the right side of
    that rule without needing a new public wrapper in a file this unit does not
    own.  ``None`` means the brain is absent, and every caller below degrades to
    the pre-2026-08-30 behaviour — a table stays a leaf — rather than raising.
    """
    try:
        return getattr(_bridge(), "_analysis", None)
    except Exception:  # noqa: BLE001 — no brain means no mediation, not a crash
        return None


# Per-layer breadth cap: enough to show a full envelope table, small enough to read.
_LAYER_CAP = 24
# The mediated story's OWN per-layer budget, deliberately smaller than the exact
# one and deliberately separate from it. Separate, because on the reference
# workbook `Verification!I36` reaches 31 formula candidates and 214 table members
# in the same layer: sharing `_LAYER_CAP` between them meant either the members
# never appeared (measured: 0 of 214 admitted) or they evicted the exact chain.
# Smaller, because a membership hop is a weaker claim than a formula edge and must
# not out-shout it.
_TABLE_LAYER_CAP = 12
# Hard ceiling on the whole chain — matches the frontend's ~300-node budget. It
# bounds BOTH budgets together: `_LAYER_CAP + _TABLE_LAYER_CAP` over 12 layers
# would be 432, and this is what stops that.
_NODE_CAP = 300
_DEFAULT_DEPTH = 6

#: Fallback for ``phpp.analysis.MEMBERSHIP_MAX_MEMBERS_PER_RANGE`` when the brain
#: is not importable. Only ever used to REFUSE a range, never to open a wider one
#: than the brain would.
_MEMBERS_GATE_FALLBACK = 600


def _is_range(coord: str) -> bool:
    return ":" in coord


_RANGE_ID = re.compile(r"^(.*)!([A-Z]+)(\d+):([A-Z]+)(\d+)$")


def _col_index(letters: str) -> int:
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n


def _col_letters(idx: int) -> str:
    out = ""
    while idx > 0:
        idx, r = divmod(idx - 1, 26)
        out = chr(ord("A") + r) + out
    return out


def _parse_range(coord: str) -> Optional[tuple[str, int, int, int, int]]:
    """``(sheet, row_lo, row_hi, col_lo, col_hi)`` for a collapsed range id."""
    m = _RANGE_ID.match(coord or "")
    if m is None:
        return None
    r1, r2 = int(m.group(3)), int(m.group(5))
    c1, c2 = _col_index(m.group(2)), _col_index(m.group(4))
    return (m.group(1), min(r1, r2), max(r1, r2), min(c1, c2), max(c1, c2))


def _admissible(graph: Any, coord: str) -> bool:
    """A member the walk may admit: known to the DAG **and** to the node store.

    Two conditions, and both are load-bearing.  Absent from the DAG and the next
    layer's ``g.predecessors(coord)`` raises.  Absent from the node store and
    ``_describe`` returns a row with no value, no formula and therefore
    ``is_input: True`` — a blank cell arriving in ``inputs`` wearing the same shape
    as a measured one, which is the failure this whole module is about.

    ``analysis._range_members(require_node=True)`` tests only the first, because
    the reverse cone has no node store to consult and wants the empty cells anyway.
    """
    g = getattr(graph, "graph", None)
    if g is not None and not g.has_node(coord):
        return False
    return coord in (graph.nodes or {})


def _open_range(graph: Any, coord: str) -> tuple[list[str], str]:
    """``(member cells that feed this collapsed range, why)``.

    Two refusals and one prune, in the order ``phpp.analysis`` uses them — and the
    ORDER is the load-bearing part, copied deliberately rather than reinvented:

    ``catalogue``          the sheet is a resolved reference catalogue, so the
                           range collapses to the ONE row the workbook has
                           selected.  This runs BEFORE the size gate for the
                           reason ``reverse_cone_membership`` gives: a climate
                           column is 1,232 members, the gate would refuse it, and
                           the building's own climate row would be unreachable
                           while the table was still reported as feeding the KPI.
    ``larger_than_gate``   above ``MEMBERSHIP_MAX_MEMBERS_PER_RANGE`` this is a
                           reference CATALOGUE, not an input table.  Refused, and
                           reported in ``ranges_not_expanded`` — never silently
                           dropped.
    ``opened``             the members, restricted to cells the graph actually
                           carries.  ``phpp.analysis._range_members`` deliberately
                           returns non-nodes too, because "which cell could I type
                           into" must include the empty ones; a DERIVATION is the
                           other question — an empty cell contributes nothing to
                           the number being explained, and admitting it would put
                           a valueless row into ``inputs``.

    Members come from ``analysis._range_members`` when the brain is importable, so
    there is ONE enumeration in the tree rather than two that can drift; the local
    fallback exists only for a checkout with no ``phpp-graph`` and is pinned
    against the real one by a test.
    """
    parsed = _parse_range(coord)
    if parsed is None:
        return [], "unparsed"
    sheet, r1, r2, c1, c2 = parsed
    an = _analysis()

    if an is not None:
        try:
            pruned = an.catalogue_prune(graph, coord)
        except Exception:  # noqa: BLE001 — an unresolvable catalogue is not a crash
            pruned = None
        if pruned is not None:
            return [c for c in pruned if _admissible(graph, c)], "catalogue"

    gate = getattr(an, "MEMBERSHIP_MAX_MEMBERS_PER_RANGE", _MEMBERS_GATE_FALLBACK)
    if (r2 - r1 + 1) * (c2 - c1 + 1) > gate:
        return [], "larger_than_gate"

    members = None
    if an is not None:
        enumerate_members = getattr(an, "_range_members", None)
        if enumerate_members is not None:
            try:
                members = enumerate_members(graph.graph, sheet, r1, r2, c1, c2,
                                            require_node=True)
            except Exception:  # noqa: BLE001
                members = None
    if members is None:
        members = [f"{sheet}!{_col_letters(c)}{r}"
                   for r in range(r1, r2 + 1) for c in range(c1, c2 + 1)]
    return [c for c in members if _admissible(graph, c)], "opened"


def _importance(graph: Any, coord: str) -> int:
    node = (graph.nodes or {}).get(coord) or {}
    return int(node.get("out_degree", 0)) + int(node.get("in_degree", 0))


def _describe(graph: Any, knowledge: Any, coord: str, depth: int) -> dict:
    node = (graph.nodes or {}).get(coord) or {}
    labels = (knowledge.labels or {}) if knowledge is not None else {}
    formula = node.get("formula")
    return {
        "coordinate": coord,
        "sheet": node.get("sheet"),
        "cell": node.get("cell"),
        "value": node.get("value"),
        "formula": formula,
        "label": labels.get(coord),
        "named_range": node.get("named_range"),
        "taxonomy": node.get("taxonomy"),
        "depth": depth,
        "is_input": not formula and not _is_range(coord),
        "is_table": _is_range(coord),
    }


def _rank_exact(graph: Any, coord: str) -> tuple:
    """Ranking key for a formula-edge candidate: reach first, then the coordinate.

    The coordinate tiebreak is not decoration.  ``sorted`` over a ``set`` of equal
    keys used to fall back to set-iteration order, which for strings varies with
    the process hash seed: three fresh processes on the same cache returned
    ``edge_count`` 100 / 101 / 102 for ``Verification!I37`` and ``node_count``
    84 / 83 / 82 for ``Verification!I40``.  A "why is this number what it is"
    answer that differs between two runs of the same question is not an answer.
    """
    return (-_importance(graph, coord), coord)


def _rank_mediated(graph: Any, coord: str) -> tuple:
    """Ranking key for a table member: a cell that CONTRIBUTES something, first.

    An empty row of the Areas table is a cell a user could type into — which is why
    ``levers_for`` and the membership cone keep it — but it contributes nothing to
    the number being explained here, so it sorts last rather than being dropped:
    the layer cap then sheds it, and the shedding is reported in ``truncated``.

    "Contributes nothing" is :func:`_is_off` — blank OR numerically zero — the same
    predicate this module already uses to decide that a term is switched off, and
    for the same reason.  Measured: 6 of the 12 mediated slots on
    ``Verification!I36`` were going to ``Areas!Z101``-``Z105``, envelope rows whose
    area is 0, while rows carrying real areas sat below them.
    """
    node = (graph.nodes or {}).get(coord) or {}
    return (_is_off(node.get("value")), -_importance(graph, coord), coord)


def _share_mediated_budget(graph: Any, candidates: dict[str, str],
                           budget: int) -> list[str]:
    """Spend ``budget`` slots round-robin over the tables that were opened.

    One table must not take the whole mediated budget.  Measured on the reference
    workbook, ``Verification!I36`` at depth 6 opens two Areas tables at once —
    ``BJ34:BJ141`` (which construction each element uses) and ``Z34:Z141`` (the
    areas themselves) — and a straight rank by degree gave **all 12 slots to
    BJ**, because every BJ cell feeds the Z cell beside it and so outranks it.
    The answer then named the assembly of twelve elements and the area of none.
    Round-robin costs nothing and makes every table the walk went through
    visible in the chain it produced.
    """
    if budget <= 0 or not candidates:
        return []
    by_range: dict[str, list[str]] = {}
    for coord, rng in candidates.items():
        by_range.setdefault(rng, []).append(coord)
    for rows in by_range.values():
        rows.sort(key=lambda c: _rank_mediated(graph, c))

    order = sorted(by_range)
    out: list[str] = []
    turn = 0
    while len(out) < budget and any(by_range[r] for r in order):
        rows = by_range[order[turn % len(order)]]
        if rows:
            out.append(rows.pop(0))
        turn += 1
    return out


def derive(graph: Any, knowledge: Any, target: str, *,
           max_depth: int = _DEFAULT_DEPTH,
           node_cap: int = _NODE_CAP,
           table_layer_cap: int = _TABLE_LAYER_CAP) -> dict:
    """Backward derivation chain for ``target``, layered by causal distance.

    Returns ``{"target", "found", "layers", "nodes", "edges", "inputs",
    "truncated", "stats", "ranges_opened", "ranges_not_expanded"}``.
    ``layers[0]`` is the target itself; ``layers[n]`` are the cells n steps
    upstream.  ``inputs`` lists the leaf cells the walk reached.

    A node admitted through a collapsed range — or reached from one — carries
    ``via: "table"`` and ``via_range``.  **Read the absence of ``via`` as "reached
    by formula edges", which is what every node in this payload meant before the
    mediation existed**; it is a default, not a silence.

    ``table_layer_cap=0`` restores the pre-2026-08-30 walk exactly: no range is
    opened, and every table stays a leaf by construction.
    """
    if graph is None:
        return {"target": target, "found": False, "reason": "no compiled graph"}
    nodes_map = graph.nodes or {}
    if target not in nodes_map:
        return {"target": target, "found": False, "reason": "coordinate not in graph"}

    g = graph.graph
    seen: set[str] = {target}
    layers: list[list[str]] = [[target]]
    edges: list[tuple[str, str]] = []
    truncated: list[dict] = []
    frontier = [target]
    # coord -> the collapsed range whose membership put it in this chain. Absent
    # means "reached by formula edges", and a coord is written here exactly once —
    # a node already admitted can never be re-tagged.
    mediated: dict[str, str] = {}
    opened_ranges: dict[str, dict] = {}
    not_expanded: list[dict] = []

    for depth in range(1, max_depth + 1):
        if not frontier or len(seen) >= node_cap:
            break
        exact_candidates: set[str] = set()
        table_candidates: dict[str, str] = {}
        # The subset of `table_candidates` that are MEMBERS of a range opened at
        # this layer, as opposed to cells that merely inherited the tag from one.
        # Only members count towards a table's "N of M cells shown".
        members_of: dict[str, str] = {}
        for coord in frontier:
            if _is_range(coord):
                # Its members were admitted when the range itself was, at the same
                # depth: uncollapsed, they would BE the predecessors standing here.
                continue
            origin = mediated.get(coord)
            for pred in g.predecessors(coord):
                edges.append((pred, coord))
                if pred not in seen:
                    if origin is None:
                        exact_candidates.add(pred)
                    else:
                        table_candidates.setdefault(pred, origin)
                if not (table_layer_cap and _is_range(pred)
                        and pred not in opened_ranges):
                    continue
                members, why = _open_range(graph, pred)
                opened_ranges[pred] = {"members": len(members), "admitted": 0}
                if why == "larger_than_gate":
                    not_expanded.append({
                        "range": pred,
                        "members": _range_size(pred),
                        "reason": "larger than max_members_per_range",
                    })
                for member in members:
                    if member not in seen:
                        table_candidates.setdefault(member, pred)
                        members_of.setdefault(member, pred)

        # A cell reachable by a real formula edge is never downgraded to a mediated
        # one — the same rule `analysis.reverse_cone_membership` states as "`exact`
        # is computed first and never downgraded".
        for coord in exact_candidates:
            table_candidates.pop(coord, None)
        if not exact_candidates and not table_candidates:
            break

        ranked = sorted(exact_candidates, key=lambda c: _rank_exact(graph, c))
        keep = ranked[:max(0, min(_LAYER_CAP, node_cap - len(seen)))]
        keep_mediated = _share_mediated_budget(
            graph, table_candidates,
            max(0, min(table_layer_cap, node_cap - len(seen) - len(keep))))

        offered = len(ranked) + len(table_candidates)
        kept_here = keep + keep_mediated
        if offered > len(kept_here):
            truncated.append({
                "depth": depth,
                "shown": len(kept_here),
                "total": offered,
                "omitted": offered - len(kept_here),
            })
        if not kept_here:
            break

        for coord in keep_mediated:
            mediated[coord] = table_candidates[coord]
            origin = members_of.get(coord)
            if origin is not None:
                opened_ranges[origin]["admitted"] += 1
        seen.update(kept_here)
        layers.append(kept_here)
        frontier = kept_here

    kept = seen
    # Only real formula edges. A membership hop has no edge in the compiled DAG,
    # and `graph_view` must not be the place one gets invented.
    edges = sorted({(u, v) for u, v in edges if u in kept and v in kept})

    described = {
        c: _describe(graph, knowledge, c, d)
        for d, layer in enumerate(layers)
        for c in layer
    }
    for coord, rng in mediated.items():
        row = described.get(coord)
        if row is not None:
            row["via"] = "table"
            row["via_range"] = rng
    inputs = [described[c] for c in kept if described[c]["is_input"]]
    inputs.sort(key=lambda n: (n["depth"], n["coordinate"]))

    return {
        "target": target,
        "found": True,
        "layers": [[described[c] for c in layer] for layer in layers],
        "nodes": list(described.values()),
        "edges": [{"from": u, "to": v} for u, v in edges],
        "inputs": inputs,
        "truncated": truncated,
        # The collapsed tables this walk went THROUGH, and the ones it refused.
        # A range in neither was never reached at all. `members` is what the range
        # resolved to, `admitted` what fitted in the mediated budget — reported as
        # two numbers because "opened" and "shown" are not the same claim.
        "ranges_opened": [{"range": r, **counts}
                          for r, counts in sorted(opened_ranges.items())
                          if counts["members"]],
        "ranges_not_expanded": not_expanded,
        "stats": {
            "node_count": len(kept),
            "edge_count": len(edges),
            "depth_reached": len(layers) - 1,
            "input_count": len(inputs),
            "depth_limit": max_depth,
        },
    }


#: The marker a mediated node's line ends with. Deliberately NOT ending in
#: ``"[table]"``: ``tool_specs/file_reading._boundary_tables`` reads the collapsed
#: -table boundary off exactly that suffix, and a member cell is the opposite of a
#: boundary — it is what lies INSIDE one.
_VIA_TABLE_MARK = "[via table {range}]"

#: What a collapsed range the walk went THROUGH is marked with, instead of
#: ``"[table]"``.  This is not cosmetic: ``_boundary_tables`` reads ``"[table]"``
#: as "the walk STOPPED here", and printing that under a table the walk opened
#: would be a false statement about a named cell range — the exact class of error
#: this whole unit exists to remove.  A range keeps the bare ``"[table]"`` when it
#: really was a dead end: refused by the members-per-range gate, or reached with
#: mediation switched off.
_TABLE_OPENED_MARK = "[table opened: {admitted} of {members} cells]"


def narrate(chain: dict, limit: int = 12, table_limit: int = 6) -> list[str]:
    """Compact, ordered text form of a chain — what the model reads as context.

    Deliberately lossy and small: the model needs the causal skeleton to reason
    about, not the full sub-graph. The full chain goes to the UI, not the prompt.

    The two claims are sliced **separately**.  A layer may hold up to
    ``_LAYER_CAP`` formula-edge nodes and ``_TABLE_LAYER_CAP`` mediated ones, and
    the mediated ones sort last; one shared ``limit`` of 12 would therefore have
    dropped every mediated node of every layer that carried 12 exact ones —
    which on ``Verification!I36`` is the layer the whole mediation exists to
    reach.  A cap that can silently erase one entire class of claim is the
    failure ``_boundary_tables`` was written around, one level down.
    """
    if not chain.get("found"):
        return []
    opened = {r["range"]: r for r in (chain.get("ranges_opened") or [])}
    out: list[str] = []
    for depth, layer in enumerate(chain.get("layers", [])):
        exact = [n for n in layer if not n.get("via")]
        mediated = [n for n in layer if n.get("via")]
        for n in exact[:limit] + mediated[:table_limit]:
            bits = [f"{n['coordinate']}"]
            # Immediately after the coordinate, NOT at the end of the line: the
            # render clips a chain line at `_CHAIN_LINE_CHARS`, and measured on
            # `Verification!I36` the `Areas!BJ…` rows carry a 150-character PHPP
            # formula that pushed a trailing marker off the end (`(+2 chars)`).
            # The one thing that must never be clipped off a mediated row is the
            # fact that it IS mediated.
            if n.get("via") == "table":
                bits.append(_VIA_TABLE_MARK.format(range=n.get("via_range")))
            if n.get("label"):
                bits.append(f"“{n['label']}”")
            if n.get("value") is not None:
                bits.append(f"= {n['value']}")
            if n.get("formula"):
                bits.append(f"[{n['formula']}]")
            elif n.get("is_input"):
                bits.append("[input]")
            elif n.get("is_table"):
                through = opened.get(n["coordinate"])
                bits.append(_TABLE_OPENED_MARK.format(**through) if through
                            else "[table]")
            out.append(("  " * depth) + " ".join(bits))
    return out


def levers_for(graph: Any, knowledge: Any, target: str, *,
               limit: int = 25, named_only: bool = False) -> list[dict]:
    """Cells that provably influence ``target``, ranked by causal proximity.

    This is the file-agnostic replacement for a hard-coded lever list: a cell can
    move a KPI only if it sits in that KPI's reverse cone. Cells outside the cone
    *provably cannot* — a proof, not an estimate.

    Three kinds of lever are reported, because a PHPP workbook expresses inputs
    in three different ways:

    ``field``  a cell carrying a defined name. The workbook author declared it an
               input, so it counts even when it holds a pass-through formula —
               PHPP routinely mirrors a field (``=IF(easyPH!Q168="","",…)``)
               rather than duplicating it. Requiring "no formula" here silently
               loses n50, HRV efficiency and most of the entry sheet.
    ``input``  a bare leaf cell with a value and no name.
    ``table``  an input *range* — ``formula_parse`` collapses tables above its
               cap into one node, so the Areas / Windows / Shading tables appear
               as ``Sheet!A1:Z99``. Reporting them as tables is what keeps the
               envelope inputs visible instead of vanishing at the cap.

    Uses the *uncapped* reverse cone rather than ``derive``: the layered walk is
    breadth-capped for readability, which is right for an explanation and wrong
    for an exhaustive lever search.
    """
    if graph is None or target not in (graph.nodes or {}):
        return []
    try:
        cone = _bridge().reverse_cone(graph, [target])
    except Exception:  # noqa: BLE001 — no cone means no lever claim, not a crash
        return []

    # Causal distance from the target, measured inside the cone. Ranking by graph
    # degree instead surfaces widely-referenced configuration cells (appliance
    # settings, occupancy defaults) ahead of the envelope inputs that actually
    # drive the KPI — popular is not the same as influential.
    depths = _cone_depths(graph, target, cone)
    nodes_map = graph.nodes or {}
    out: list[dict] = []

    for coord in cone:
        if coord == target:
            continue
        node = nodes_map.get(coord)
        if node is None:
            continue
        named = node.get("named_range")
        leaf = node.get("taxonomy") == "LEAF_INPUT"

        if _is_range(coord):
            if not leaf:
                continue
            kind = "table"
        elif named:
            kind = "field"
        elif leaf and node.get("value") not in (None, ""):
            kind = "input"
        else:
            continue

        if named_only and kind == "input":
            continue

        described = _describe(graph, knowledge, coord, depths.get(coord, 10**6))
        described["kind"] = kind
        described["distance"] = described.pop("depth")
        described["reach"] = _importance(graph, coord)
        if kind == "table":
            described["cell_count"] = _range_size(coord)
        out.append(described)

    out.sort(key=lambda n: (n["distance"], -n["reach"]))
    return out[:limit]


def _range_size(coord: str) -> Optional[int]:
    """Number of cells a collapsed range node stands for, when it can be parsed."""
    parsed = _parse_range(coord)
    if parsed is None:
        return None
    _sheet, r1, r2, c1, c2 = parsed
    return (r2 - r1 + 1) * (c2 - c1 + 1)


# ── dormant terms ─────────────────────────────────────────────────────────────
#
# A PHPP sheet guards most of its physics behind an IF: if a required quantity is
# missing, the term evaluates to "" rather than to a wrong number.  That is good
# engineering by the workbook's authors and a trap for anyone reading it, because
# a switched-off term looks exactly like an empty cell.
#
# The reference workbook shows why this matters.  ``Ventilation!M27`` (nV,Rest,
# the infiltration air change) is
#     =IF(OR($M$8=0,M19=0,M23=0,$M$22=0),"",  …)
# and ``Ventilation!M22`` (Vn50, the net air volume) is 0 because its own source
# is empty.  So the guard fires, infiltration is blank, and changing n50 from 0.6
# to 0.3 followed by a full recalculation moves nine display cells and leaves
# specific heating demand bit-identical.  Nothing is broken; a term is simply off.
# Reporting that is the difference between "your airtightness is fine" and "your
# file is not modelling airtightness at all".

_IF_RE = re.compile(r"^=\s*IF\s*\(", re.I)
# The sheet prefix must carry its "!": leaving it optional lets the sheet group
# eat the first letters of a multi-letter column, so a bare AF250 would be read
# as sheet "A", cell F250 — a coordinate that exists nowhere.
_CELL_RE = re.compile(
    r"(?:(?:'([^']+)'|([A-Za-z_][A-Za-z0-9_.]*))!)?\$?([A-Z]{1,3})\$?(\d+)")


def _guard_of(formula: str) -> Optional[str]:
    """The condition of an outermost ``IF`` — its first argument, or ``None``."""
    if not isinstance(formula, str) or not _IF_RE.match(formula):
        return None
    start = formula.index("(", formula.upper().index("IF")) + 1
    depth, in_str = 0, False
    for i in range(start, len(formula)):
        ch = formula[i]
        if ch == '"':
            in_str = not in_str
        elif in_str:
            continue
        elif ch == "(":
            depth += 1
        elif ch == ")":
            if depth == 0:
                return formula[start:i]
            depth -= 1
        elif ch == "," and depth == 0:
            return formula[start:i]
    return None


def _cells_in(expr: str, default_sheet: str) -> list[str]:
    """Canonical ``Sheet!A1`` ids referenced by an expression fragment."""
    body = re.sub(r'"(?:[^"]|"")*"', '""', expr or "")
    out: list[str] = []
    for m in _CELL_RE.finditer(body):
        sheet = (m.group(1) or m.group(2) or default_sheet).strip()
        coord = f"{sheet}!{m.group(3)}{m.group(4)}"
        if coord not in out:
            out.append(coord)
    return out


def _is_blank(value: Any) -> bool:
    return value is None or value == ""


def _is_off(value: Any) -> bool:
    """A guard operand that switches its term off: blank, or numerically zero."""
    if _is_blank(value):
        return True
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value == 0


def dormant_terms(graph: Any, knowledge: Any, targets: list[str], *,
                  limit: int = 15) -> list[dict]:
    """Calculation terms that feed ``targets`` but are currently switched off.

    A term qualifies when it is blank, its formula is an ``IF`` whose condition
    references cells, and at least one of those cells is itself blank or zero —
    i.e. the workbook deliberately declined to compute it.

    Ranked by whether a *named* field is what switched the term off, then by
    causal distance to the nearest KPI — not by degree, which just surfaces
    popular configuration cells.  Each term names the KPIs it feeds, because
    "this is switched off" is only actionable together with "and this is the
    number it was supposed to move".

    This is provable from the graph alone: no recalculation, no estimate.  What it
    does *not* prove is that a given input is therefore inert — a term can also be
    live and multiplied by zero, which only :func:`toolkit.evaluate_change` can
    settle.
    """
    if graph is None or not targets:
        return []
    try:
        cone = _bridge().reverse_cone(graph, list(targets))
    except Exception:  # noqa: BLE001 — no cone means no claim, not a crash
        return []

    nodes_map = graph.nodes or {}
    labels = (knowledge.labels or {}) if knowledge is not None else {}
    depths = {t: _cone_depths(graph, t, cone) for t in targets if t in nodes_map}
    found: list[dict] = []

    for coord in cone:
        if _is_range(coord):
            continue
        node = nodes_map.get(coord)
        if node is None or not _is_blank(node.get("value")):
            continue
        guard = _guard_of(node.get("formula") or "")
        if not guard:
            continue

        culprits = []
        for ref in _cells_in(guard, node.get("sheet") or ""):
            src = nodes_map.get(ref)
            if src is None or not _is_off(src.get("value")):
                continue
            culprits.append({
                "coordinate": ref,
                "value": src.get("value"),
                "label": labels.get(ref),
                "named_range": src.get("named_range"),
                "is_input": not src.get("formula"),
            })
        if not culprits:
            continue

        feeds = sorted(t for t, d in depths.items() if coord in d)
        found.append({
            "coordinate": coord,
            "sheet": node.get("sheet"),
            "label": labels.get(coord),
            "formula": node.get("formula"),
            "reach": int(node.get("out_degree", 0)),
            "condition": guard,
            "switched_off_by": culprits,
            "feeds": feeds,
            "distance_to_kpi": min((depths[t][coord] for t in feeds), default=10**6),
            # A defined name marks a cell the workbook's author meant a human to
            # fill in. Blank *and* named therefore reads as "nobody entered this",
            # while a blank unnamed flag usually just means "not installed" — and
            # only the first is a finding worth putting at the top of an audit.
            "blocks_named_input": any(c["named_range"] for c in culprits),
        })

    found.sort(key=lambda t: (not t["blocks_named_input"], t["distance_to_kpi"],
                              -t["reach"], t["coordinate"]))

    # PHPP tabulates, so one dormant condition usually repeats down a whole block
    # — every unused PER energy carrier, every empty window row — and reported per
    # row those siblings fill the list and hide the distinct term that matters.
    # Siblings collapse into the best-ranked member of their family and are named
    # in full under ``similar_terms``, so nothing is hidden — callers reason over
    # that list, and only the display layer should truncate it.
    families: dict[tuple, dict] = {}
    out: list[dict] = []
    for term in found:
        key = (term["sheet"], re.sub(r"\d+", "#", term["condition"] or ""))
        first = families.get(key)
        if first is not None:
            first["similar_terms"].append(term["coordinate"])
            continue
        term["similar_terms"] = []
        families[key] = term
        out.append(term)
    return out[:limit]


def blocked_by_dormant(graph: Any, target: str, dormant: list[str]) -> set[str]:
    """Cells whose every path to ``target`` runs through a switched-off term.

    Deleting the dormant cells and re-walking the cone answers the question
    :func:`levers_for` cannot: a lever left outside the surviving cone has no
    live route to the KPI, so changing it cannot move that KPI while the
    workbook stays configured the way it is.

    The converse is not claimed.  A surviving lever may still be inert for
    reasons the static graph cannot see — a live term multiplied by zero looks
    exactly like a live term that matters.  Only a recalculation settles that.
    """
    if graph is None or not dormant or target not in (graph.nodes or {}):
        return set()
    try:
        cone = _bridge().reverse_cone(graph, [target])
    except Exception:  # noqa: BLE001
        return set()

    blocked = set(dormant) & cone
    g = graph.graph
    alive = {target}
    frontier = [target]
    while frontier:
        nxt = []
        for coord in frontier:
            for pred in g.predecessors(coord):
                if pred in alive or pred in blocked or pred not in cone:
                    continue
                alive.add(pred)
                nxt.append(pred)
        frontier = nxt
    return (cone - alive) - {target}


def _cone_depths(graph: Any, target: str, cone: set[str]) -> dict[str, int]:
    """BFS distance from ``target`` walking predecessors, restricted to ``cone``."""
    g = graph.graph
    depths = {target: 0}
    frontier = [target]
    depth = 0
    while frontier:
        depth += 1
        nxt = []
        for coord in frontier:
            for pred in g.predecessors(coord):
                if pred in depths or pred not in cone:
                    continue
                depths[pred] = depth
                nxt.append(pred)
        frontier = nxt
    return depths


def diff_graphs(graph_a: Any, graph_b: Any, *, limit: int = 200) -> dict:
    """Structural + value diff between two compiled workbooks.

    Answers "what actually changed between these two files?" without either file
    having to be the Platform engine's idea of a building.
    """
    a = (graph_a.nodes or {}) if graph_a is not None else {}
    b = (graph_b.nodes or {}) if graph_b is not None else {}
    only_a = sorted(set(a) - set(b))
    only_b = sorted(set(b) - set(a))

    changed: list[dict] = []
    for coord in sorted(set(a) & set(b)):
        na, nb = a[coord], b[coord]
        va, vb = na.get("value"), nb.get("value")
        fa, fb = na.get("formula"), nb.get("formula")
        if va == vb and fa == fb:
            continue
        entry: dict[str, Any] = {
            "coordinate": coord,
            "sheet": na.get("sheet"),
            "value_a": va,
            "value_b": vb,
        }
        if fa != fb:
            entry["formula_a"] = fa
            entry["formula_b"] = fb
            entry["structural"] = True
        if isinstance(va, (int, float)) and isinstance(vb, (int, float)):
            entry["delta"] = vb - va
        changed.append(entry)

    changed.sort(key=lambda e: (not e.get("structural", False),
                                -abs(e.get("delta") or 0)))
    return {
        "changed_count": len(changed),
        "changed": changed[:limit],
        "only_in_a": only_a[:limit],
        "only_in_b": only_b[:limit],
        "only_in_a_count": len(only_a),
        "only_in_b_count": len(only_b),
        "truncated": len(changed) > limit,
    }
