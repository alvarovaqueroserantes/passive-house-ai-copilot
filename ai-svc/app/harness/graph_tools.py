"""MCP graph tools — sub-tree access to the PHPP formula graph.

Pattern source: DeepSeek Harness dsh-tool-fs-search + dsh-tool-fs (search-first
doctrine). The agent never receives a bulk dump of the ~590k-node graph: it
discovers with a counted scan, reads a paged window, and every result says how
many rows it returned and whether more exist. The model sees a compact text
envelope, never the raw canonical value.

COUNTING, and the defect this module carried until 2026-08-28
=============================================================
Every list here used to publish ``"total": len(rows)`` — the rows RETURNED,
under the name of the number they are a subset of. Three lies came out of that
one shape, all reproduced on this branch before they were fixed:

1. ``search_nodes`` broke its scan at ``seen > 20_000`` of the compiled
   workbook's 589,838 nodes — **3.39%**. Measured against the real
   ``phpp-graph/build/compiled_graph.json.gz``: the query ``"window"`` matches
   **56,578** nodes and the bounded scan returned **0** of them, because no
   match falls in the first 20,000 nodes of iteration order. The tool was not
   returning a sample. It was returning nothing and calling it a total.
2. ``truncated`` was ``(seen >= 20_000) or (len(hits) == limit and seen >
   limit)``. When the first ``limit`` nodes all matched, ``seen == limit``, so
   ``seen > limit`` was False and a result capped at the limit reported
   ``truncated: False``. Measured: 500 matching nodes at ``limit=20`` gave
   ``total: 20, truncated: False``, and the spec render told the model *"the
   scan completed over the nodes it visited"*.
3. ``scanned`` overstated the walk by one — the break fires at ``seen ==
   20_001`` *before* that node is examined, so 20,000 visited nodes were
   reported as 20,001. Reproduced at real scale.

The repair is to make each number true under the name it already has, never to
keep a false number and re-describe it:

* ``search_nodes`` now counts **every** match in the graph. That is affordable
  because it no longer materialises a row per node: :func:`_iter_coord_label`
  reads ``NodeStore.node_ids()`` and ``.column("label")``, two parallel columnar
  lists. Measured on the real 589,838-node graph, 3 reps each — the honest full
  count costs **0.102 s**, against **0.517 s** for the same count through
  ``nodes.items()`` and **0.020 s** for the old 3.39% scan that answered 0.
  Both paths return the identical 56,578. So ``match_count`` is a measured
  total and ``scanned`` is the whole graph.
* ``get_node_neighbors`` and ``trace_cell`` walk a cone, and a true total there
  means walking the whole cone — ``forward_cone_membership`` costs 4.3-6 s on
  this graph (CLAUDE.md) and is unbounded. So they do NOT state one. They
  report ``returned``, an honest ``truncated``, and hand the unknowable total to
  the continuation descriptor as ``total: None`` with ``basis:
  "early_stopped"`` — the contract field built to carry exactly that.

``total`` is no longer a payload key anywhere in this module. ``returned`` is
what was returned, ``match_count`` is a counted total, and a total nobody
measured is ``None`` in the continuation and absent from the payload.

Every tool here is read-only, capped, and returns the toolkit contract
{"data": ..., "evidence": [...]} (app/evidence.py), so the same functions can
be registered in TOOLS (app/tool_schemas.py) — the MCP server (app/mcp_server.py)
then exposes them automatically, because it reads TOOLS.

Wired, and this paragraph used to say the opposite. The five executors below are
merged into ``toolkit.EXECUTORS`` and their schemas into ``tool_schemas.TOOLS``
under PLATFORM_HARNESS_GRAPH_TOOLS (default ON), so the module is NOT standalone: it
exports executors and schemas, and ``toolkit.dispatch`` is the only thing that
runs them. There is no ``dispatch`` in this module; the pre-wiring contract that
described one is gone (see docs/ai-agent.md for the wiring as it stands).
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Iterable, Optional

from .. import evidence, fs_policy
from ..settings import REPO_DIR

log = logging.getLogger("arx.harness.graph_tools")

# ── caps (named constants, harness-style) ─────────────────────────────────────
#  Max neighbours one call returns inline. Deterministic order, capped like
#  GLOB_MAX_RESULTS=100 — the agent narrows instead of assuming completeness.
NEIGHBOR_MAX_NODES = 40
TRACE_MAX_NODES = 60
SEARCH_MAX_MATCHES = 20
#  Hard ceilings the executors clamp their arguments to. Named because the
#  continuation has to know whether a HIGHER argument value exists before it
#  offers one: at the ceiling there is nothing to suggest, and a `next_arg` the
#  tool would silently clamp back is a continuation that does not continue.
SEARCH_LIMIT_MAX = 100
WINDOW_NODES_MAX = 200
#  The BFS walks at most this many levels however deep the caller asks.
MAX_WALK_DEPTH = 6
#  Max rows in one query result / max characters of payload text.
METRIC_RESULT_ROWS = 30
#  Per-line preview cap when rendering node rows (GREP_MAX_LINE_BYTES analog).
NODE_LINE_CHARS = 2000

_NODE_KEYS = ("sheet", "value", "formula", "label", "taxonomy", "named_range")

_JUNCTION_CATALOG = REPO_DIR / "data" / "junction_catalog.json"


# ── shared helpers ────────────────────────────────────────────────────────────

def _file_path(args: dict, ctx: dict) -> Optional[str]:
    """The PHPP workbook this turn is about — fenced, same resolver as toolkit.

    This function used to be a verbatim copy of ``toolkit._file_path``'s old body,
    and its docstring said "same rule as app/toolkit.py" while the rule it copied
    was the cross-tenant defect. When Wave 0 fenced ``toolkit`` and swept
    ``toolkit.py``, this copy sat outside the sweep, so ``search_nodes``,
    ``trace_cell`` and ``get_node_neighbors`` — all three advertised to the model
    through ``toolkit.TOOLS`` — still opened another owner's workbook. Measured
    2026-08-27 by dispatching all 26 registered tools with a stranger's upload and
    a spy on ``phpp_brain.get_session``.

    A copied rule drifts from the thing it copied. There is now one resolver.
    """
    return fs_policy.resolve_workbook_arg(args, ctx)


def _session(args: dict, ctx: dict):
    """Compiled graph session (app.phpp_brain.BrainSession) or None."""
    path = _file_path(args, ctx)
    if not path or not Path(path).exists():
        return None
    try:
        from .. import phpp_brain

        return phpp_brain.get_session(path, ctx.get("file_id"))
    except Exception as exc:  # noqa: BLE001 — a missing brain is a degraded answer, not a crash
        log.warning("brain session unavailable for %s: %s", path, exc)
        return None


def _need_file(args: dict, ctx: dict) -> Optional[dict]:
    """Toolkit-style refusal when no workbook is loaded."""
    path = _file_path(args, ctx)
    if not path:
        return evidence.error(
            "No PHPP workbook is loaded.",
            guidance="Upload a PHPP workbook (.xlsx/.xlsm) — graph tools answer against a specific file.",
        )
    if not Path(path).exists():
        return evidence.error(f"File not found: {Path(path).name}")
    return None


def _node_row(session, coord: str) -> dict:
    """One node row read through the columnar fast path (NodeStore.field), so a
    single-key read never materialises the whole row (compact_graph.py:852)."""
    store = getattr(session, "graph", None) and session.graph.nodes
    if store is None:
        return {"coordinate": coord}
    row: dict[str, Any] = {"coordinate": coord}
    for key in _NODE_KEYS:
        try:
            val = store.field(coord, key) if hasattr(store, "field") else (store.get(coord) or {}).get(key)
        except Exception:  # pragma: no cover - defensive; a field read must never kill a query
            val = None
        if val is not None and val != "":
            row[key] = val
    return row


def _iter_coord_label(nodes) -> Iterable[tuple[str, Any]]:
    """``(coordinate, label)`` for every node, through the columnar fast path.

    A scan that needs only these two fields must not pay for the other four.
    ``NodeStore.node_ids()`` and ``.column("label")`` return two parallel lists
    (``compact_graph.py``), so zipping them reads the two columns and builds no
    row at all; ``nodes.items()`` materialises a ``FieldRow`` per node and then
    throws it away, which is the 15x ``items()`` regression CLAUDE.md records.

    Measured on the real 589,838-node graph, query ``"window"``, 3 reps each:
    columnar **0.102 s**, ``items()`` **0.517 s**, both returning the identical
    **56,578** matches. That 5x is what makes an honest total affordable.

    Falls back to ``items()`` for any store without the columnar API — the fake
    graphs in the test suite are plain dicts, and a dict is exactly as correct
    here, only slower. The two lists are checked for equal length before they
    are trusted: a short column would silently truncate the scan, which is the
    class of bug this whole module is being repaired for.
    """
    node_ids = getattr(nodes, "node_ids", None)
    column = getattr(nodes, "column", None)
    if callable(node_ids) and callable(column):
        try:
            coords = node_ids()
            labels = column("label")
        except Exception:  # noqa: BLE001 — a store without these columns is not an error
            log.debug("columnar scan unavailable; falling back to items()", exc_info=True)
        else:
            if coords is not None and labels is not None and len(coords) == len(labels):
                return zip(coords, labels)
            log.warning("columnar scan skipped: node_ids/label columns disagree "
                        "(%s vs %s)", len(coords or ()), len(labels or ()))
    return ((coord, (meta or {}).get("label")) for coord, meta in nodes.items())


def _dag(session):
    """The dependency graph itself, unwrapped from the model that holds it.

    `session.graph` is a `GraphModel`, and a `GraphModel` is a CONTAINER, not a
    graph: it holds `.graph` (an `nx.DiGraph` while compiling, a `CompactGraph`
    after `load`) and `.nodes` (a dict, then a `NodeStore`). Calling a graph method
    on it works for exactly as long as the method happens to be one of the two
    attributes it exposes.

    THAT IS HOW TWO OF THESE TOOLS SHIPPED BROKEN. `coord in session.graph.nodes`
    resolves, because `.nodes` is a real attribute of the model — so the membership
    check passed and the walk on the next line raised
    `'GraphModel' object has no attribute 'predecessors'`. `get_node_neighbors` and
    `trace_cell` failed on every call, and `search_nodes`'s `.edges()` had the same
    defect one line further on, unreached only because the walk died first.
    `app/derivation.py:152` already unwraps with exactly this idiom; these did not.

    Measured by dispatching all 27 tools against the real reference workbook: 18
    answered, and these two were the only ones raising rather than refusing.
    """
    model = getattr(session, "graph", None)
    return getattr(model, "graph", model)


def _neighbors(session, coord: str, direction: str, depth: int,
               cap: int) -> tuple[list[str], bool, int]:
    """BFS over the formula graph, deterministic (sorted) and capped.

    Returns ``(coords, truncated, reached)``. ``reached`` is how many nodes the
    walk actually touched before it stopped — the continuation's ``scanned``,
    and the only honest thing this function knows about size, because the total
    reachable set is what it deliberately did not walk.

    ``truncated`` used to be ``len(selected) > cap``, which reported a walk that
    stopped early as COMPLETE whenever the cap was hit exactly. Reproduced: a
    centre with 9 successors each having 5 of their own, ``max_nodes=10``,
    ``depth=3`` — the walk broke at depth 1 with 45 nodes unvisited and returned
    ``truncated: False``. Truncation is now the disjunction of the three ways
    this walk can hide a node, and each is named:

    * ``dropped``  — the sort/slice cut rows the walk had already selected;
    * ``capped``   — the walk abandoned a non-empty frontier at the node cap;
    * the depth clamp cut the walk below the depth the caller asked for.

    An exhausted frontier is the one case that is genuinely complete: nothing
    was left anywhere, so ``truncated`` is False and the continuation may say
    ``basis: "complete"``.
    """
    # The DAG for the walk, the MODEL for membership: `.nodes` is the node
    # store and lives on the model, `.predecessors` lives on the graph.
    g = _dag(session)
    selected: set[str] = {coord} if coord in (session.graph.nodes or {}) else set()
    frontier = set(selected)
    requested = max(1, int(depth))
    levels = min(requested, MAX_WALK_DEPTH)
    capped = False
    for _ in range(levels):
        nxt: set[str] = set()
        for n in frontier:
            if direction in ("up", "both"):
                nxt.update(g.predecessors(n))
            if direction in ("down", "both"):
                nxt.update(g.successors(n))
        nxt -= selected
        if not nxt:
            frontier = set()  # exhausted — there is nowhere left to walk
            break
        selected |= nxt
        frontier = nxt
        if len(selected) >= cap:
            capped = True
            break
    coords = sorted(selected)[:cap]
    dropped = len(selected) > len(coords)
    # A non-empty frontier is the precondition for "there is more": without it
    # the walk finished, and neither the cap nor the clamp hid anything.
    more_to_walk = bool(frontier) and (capped or levels < requested)
    return coords, bool(dropped or more_to_walk), len(selected)


# ── tool 1: get_node_neighbors ─────────────────────────────────────────────────

def get_node_neighbors(args: dict, ctx: dict) -> dict:
    """The sub-tree read the loop uses instead of bulk dumps (pattern 2).

    Returns the node itself plus its predecessors/successors up to ``depth``,
    capped at NEIGHBOR_MAX_NODES. The payload reports ``returned`` — the rows
    that are in it — and never a total: the number of neighbours this node has
    is exactly what the capped walk declined to find out. The continuation
    carries that as ``total: None``.
    """
    miss = _need_file(args, ctx)
    if miss:
        return miss
    session = _session(args, ctx)
    if session is None:
        return evidence.error("Workbook graph is not compiled yet — retry in a moment.")
    coord = str(args.get("node_id") or "").strip()
    if not coord:
        return evidence.error("node_id is required, e.g. 'Verification!I36'.")
    direction = str(args.get("direction") or "both")
    if direction not in ("up", "down", "both"):
        return evidence.error("direction must be one of up | down | both.")
    depth = int(args.get("depth") or 1)
    cap = int(args.get("max_nodes") or NEIGHBOR_MAX_NODES)
    cap = max(1, min(cap, WINDOW_NODES_MAX))
    if coord not in (session.graph.nodes or {}):
        return evidence.error(f"node {coord} is not in the graph.",
                             guidance="Use search_nodes or trace_cell to find coordinates.")
    coords, truncated, reached = _neighbors(session, coord, direction, depth, cap)
    rows = [_node_row(session, c) for c in coords]
    edges = [
        {"from": u, "to": v}
        for u, v in _dag(session).edges()
        if u in coords and v in coords and u != v
    ][: cap * 4]
    data: dict[str, Any] = {
        "center": coord,
        "direction": direction,
        "depth": depth,
        "nodes": rows,
        "edges": edges,
        "returned": len(rows),
        "reached": reached,
        "truncated": truncated,
    }
    if truncated:
        data["note"] = (
            "More neighbours exist — narrow with depth=1 and a specific "
            "direction, or read specific coordinates with trace_cell."
        )
    return evidence.result(
        data,
        [evidence.cell_ref(coord, label=f"Node {coord}", value=rows[0].get("value") if rows else None)],
    )


# ── tool 2: query_passivhaus_metric ────────────────────────────────────────────

_METRICS = frozenset({"transmission_coefficient", "heat_loss_rate"})

#: WHY THIS TOOL MINTS NO EVIDENCE (W6.2).
#:
#: It used to return one ``computed`` ref, lane ``derived``, whose ``inputs``
#: were the literal strings ``surface_area=500.0`` and ``u_value=0.15``.
#: Reproduced: ``query_passivhaus_metric({'metric': 'transmission_coefficient',
#: 'surface_area': 500.0, 'u_value': 0.15}, {})`` → ``75.0 W/K`` behind ref
#: ``cf1f972bffa``. The arithmetic is exact; the provenance is not. **Both
#: numbers came out of the model**, and the ref dressed them in the same citable
#: clothing as a KPI recalculated out of the user's own workbook — which
#: contradicts the platform's first guardrail. The tool is offered in
#: KNOWLEDGE-ONLY mode, where there is no workbook for A and U to have come from
#: at all.
#:
#: ``evidence.unresolved_computed_inputs`` detects exactly this and returns
#: ``missing: ['surface_area=500.0', 'u_value=0.15']`` for that ref — but it has
#: no importer under ``app/``: the live loop keeps its ledger as a plain dict, so
#: the guard never ran in production.
#:
#: The fix a reviewer will reach for first is "require the inputs to be ref ids
#: already in the turn's evidence". THAT IS NOT REACHABLE FROM HERE. ``ctx`` is
#: the turn's grounding (``main.ask``: ``conversation_id``, ``owner``,
#: ``file_id``, ``file_path``, ``project_id``, ``project_files``,
#: ``reasoning_effort``, ``plan_mode``, ``web_mode``) and carries no refs; the
#: ledger is a local in ``brain``'s turn generator. Wiring it through is a
#: separate, larger piece of work, and it would also mean re-typing two
#: ``{"type": "number"}`` arguments as ref ids across the schema, the spec's
#: by-reference ``parameters`` and the harness contracts.
#:
#: So the honest move is the one that needs nothing wired: publish the number
#: with no citable id, and say in the payload what it rests on. An answer may
#: still use it — as the caller's own arithmetic, stated as such.
CALLER_SUPPLIED = "caller_supplied"
CALLER_SUPPLIED_CAVEAT = (
    "Arithmetic over the surface_area and u_value supplied in this call. It is "
    "NOT a reading of the uploaded workbook, of the BODYE datasets or of anything "
    "else this platform measured, so it carries no citable evidence id and may "
    "not be presented as this building's value. State the inputs as the "
    "assumption they are, or read them from the workbook with a file tool first."
)


def query_passivhaus_metric(args: dict, ctx: dict) -> dict:
    """Deterministic metric query (engine-grade, never a surrogate).

    transmission_coefficient:  H_tr = U * A            [W/K]   (ISO 52016-1)
    heat_loss_rate:            Q = U * A * delta_t     [W]

    The FORMULA is exact and the arithmetic is done here rather than estimated.
    The INPUTS are whatever the caller passed, and this tool has no way to check
    where they came from — see ``CALLER_SUPPLIED_CAVEAT``. It therefore returns
    no evidence: a derived number is citable only when its inputs are, and a
    ``computed`` ref over two literals the model typed is traceable in
    appearance only.
    """
    try:
        area = float(args.get("surface_area"));
        u = float(args.get("u_value"));
    except (TypeError, ValueError):
        return evidence.error("surface_area and u_value must be numbers.")
    metric = str(args.get("metric") or "transmission_coefficient")
    if metric not in _METRICS:
        return evidence.error(f"metric must be one of {sorted(_METRICS)}.")
    if area <= 0 or area > 1e6:
        return evidence.error(f"surface_area {area} out of bounds (0, 1e6] m2.")
    if u <= 0 or u > 10:
        return evidence.error(f"u_value {u} out of bounds (0, 10] W/(m2K).")
    value = area * u
    unit = "W/K"
    dt: Optional[float] = None
    if metric == "heat_loss_rate":
        try:
            dt = float(args.get("delta_t"));
        except (TypeError, ValueError):
            return evidence.error("heat_loss_rate requires delta_t (K).")
        if abs(dt) > 200:
            return evidence.error(f"delta_t {dt} out of bounds [-200, 200] K.")
        value = value * dt
        unit = "W"
    return evidence.result(
        {
            "metric": metric,
            "surface_area": area,
            "u_value": u,
            # IN THE PAYLOAD NOW, and it has to be. It used to reach the model
            # only inside the computed ref's `inputs`, which is what justified
            # the spec's "the payload omits delta_t" note; with the ref gone that
            # justification goes with it, and a heat-loss rate whose ΔT nobody
            # can see is a number with a third of its derivation missing.
            # `None` for transmission_coefficient, which takes no ΔT.
            "delta_t": dt,
            "value": value,
            "unit": unit,
            "formula": ("H_tr = U * A" if metric == "transmission_coefficient" else "Q = U * A * delta_t"),
            # The provenance, machine-readable and then in words. Both, because
            # the first groups and the second is what the model reads.
            "inputs_source": CALLER_SUPPLIED,
            "caveat": CALLER_SUPPLIED_CAVEAT,
        },
        # DELIBERATELY EMPTY — see CALLER_SUPPLIED_CAVEAT above. `evidence.result`
        # is still the return shape, so the envelope the dispatcher and the
        # client read is unchanged; what is gone is the citable id.
        [],
    )


# ── tool 3: get_thermal_bridge_data ────────────────────────────────────────────

def _junction_entries() -> tuple[list[dict], bool]:
    """The 28-entry module-junction catalogue (data/junction_catalog.json).
    Returns (entries, loaded). Never raises — a missing catalogue is a refusal."""
    try:
        with open(_JUNCTION_CATALOG, encoding="utf-8") as fh:
            doc = json.load(fh)
        return list(doc.get("entries") or []), True
    except Exception as exc:  # noqa: BLE001
        log.warning("junction catalogue unreadable: %s", exc)
        return [], False


def get_thermal_bridge_data(args: dict, ctx: dict) -> dict:
    """One junction by id (exact first, then prefix match). Ambiguity is an
    error listing the candidates — the str_replace uniqueness rule, applied to
    a catalogue lookup instead of a text file."""
    jid = str(args.get("junction_id") or "").strip().lower()
    if not jid:
        return evidence.error("junction_id is required (e.g. 'module_vertical_timber').")
    entries, loaded = _junction_entries()
    if not loaded:
        return evidence.error(
            "thermal bridge catalogue is not available right now.",
            guidance=("Use inspect_thermal_bridges for the uploaded workbook's own PSI "
                      "schedule; catalogue values are not available in this turn."),
            code="PSI_CATALOGUE_UNAVAILABLE",
        )
    exact = [e for e in entries if str(e.get("junction_id") or "").lower() == jid]
    if len(exact) == 1:
        entry = exact[0]
    else:
        candidates = [e for e in entries if str(e.get("junction_id") or "").lower().startswith(jid)
                     or str(e.get("type") or "").lower() == jid]
        if len(candidates) != 1:
            ids = sorted(str(e.get("junction_id")) for e in (candidates or entries[:8]))
            return evidence.error(
                f"junction_id {jid!r} does not resolve uniquely. Candidates: {ids}",
                guidance="Pass an exact junction_id from the candidates list.",
            )
        entry = candidates[0]
    rid = str(entry.get("junction_id"))
    value = entry.get("psi") if entry.get("psi") is not None else entry.get("chi")
    unit = "W/(mK)" if entry.get("psi") is not None else "W/K"
    # record_ref carries value only; the unit rides in the data payload below.
    ref = evidence.record_ref(
        "junction_catalog", rid,
        label=f"Thermal bridge {rid}",
        value=value, unit=unit,
    )
    return evidence.result({**entry, "junction_id": rid}, [ref])


# ── tool 4: search_nodes (discovery analog of glob/grep) ───────────────────────

def search_nodes(args: dict, ctx: dict) -> dict:
    """Counted discovery over node labels/coordinates (glob analog).

    The scan visits the WHOLE graph and counts every match, then returns the
    first ``limit`` of them as rows. So ``match_count`` is a measured total and
    ``truncated`` is the plain comparison ``match_count > returned`` — no
    inference, nothing to be off by one about.

    This used to stop at 20,000 nodes. On the real 589,838-node workbook that is
    3.39% of the graph, and it was not a sample of the answer but a different
    answer: measured, ``query="window"`` matches 56,578 nodes and the bounded
    scan returned **0**, reporting ``total: 0`` — because iteration order puts
    no ``Windows!`` cell in the first 20,000 nodes. Counting all of them costs
    **0.102 s** through the columnar path (:func:`_iter_coord_label`), which is
    0.08 s more than the scan that answered nothing.

    Only the ``limit`` returned coordinates are turned into rows, so the cost
    that scales with the graph is two column reads and a substring test, never
    ``_node_row``.
    """
    miss = _need_file(args, ctx)
    if miss:
        return miss
    session = _session(args, ctx)
    if session is None:
        return evidence.error("Workbook graph is not compiled yet — retry in a moment.")
    q = str(args.get("query") or "").strip().lower()
    if not q:
        return evidence.error("query is required (substring over coordinates and labels).")
    sheet = str(args.get("sheet") or "").strip()
    limit = max(1, min(int(args.get("limit") or SEARCH_MAX_MATCHES), SEARCH_LIMIT_MAX))
    # `or {}` because a session can carry a null node store, and the two window
    # tools have always guarded for it while this one did not: `nodes.items()`
    # raised `AttributeError` and cost the caller the whole turn. Pre-existing,
    # and closed here rather than reported because it is one token in the file
    # this unit owns. An empty store is an empty answer, not a crash.
    nodes = session.graph.nodes or {}

    prefix = (sheet.lower() + "!") if sheet else ""
    matched: list[str] = []   # the first `limit` matching coordinates
    match_count = 0           # every match, whether or not it is returned
    scanned = 0
    for coord, label in _iter_coord_label(nodes):
        scanned += 1
        coord = str(coord)
        if prefix and not coord.lower().startswith(prefix):
            continue
        if q in (coord + " " + str(label or "")).lower():
            match_count += 1
            if len(matched) < limit:
                matched.append(coord)

    hits = [_node_row(session, c) for c in matched]
    truncated = match_count > len(hits)
    data: dict[str, Any] = {
        "query": q,
        "nodes": hits,
        "returned": len(hits),
        "match_count": match_count,
        "truncated": truncated,
        "scanned": scanned,
    }
    if truncated:
        data["note"] = (
            f"Showing {len(hits)} of {match_count} matching nodes — raise `limit` "
            f"(max {SEARCH_LIMIT_MAX}), or narrow with a longer query or a sheet filter."
        )
    return evidence.result(data, [])


# ── tool 5: trace_cell (paged read analog) ─────────────────────────────────────

def trace_cell(args: dict, ctx: dict) -> dict:
    """One cell + its neighbourhood, rendered with a continuation footer.
    Mirrors phpp-graph/api.cell_neighbourhood but capped and with the
    harness footer contract: "Showing N of M — use depth=1 / direction to"
    continue."""
    miss = _need_file(args, ctx)
    if miss:
        return miss
    session = _session(args, ctx)
    if session is None:
        return evidence.error("Workbook graph is not compiled yet — retry in a moment.")
    coord = str(args.get("coord") or "").strip()
    if not coord or coord not in (session.graph.nodes or {}):
        return evidence.error(f"coord {coord!r} is not in the graph.",
                             guidance="Use search_nodes to find coordinates.")
    direction = str(args.get("direction") or "both")
    depth = max(1, min(int(args.get("depth") or 1), MAX_WALK_DEPTH))
    cap = max(1, min(int(args.get("max_nodes") or TRACE_MAX_NODES), WINDOW_NODES_MAX))
    coords, truncated, reached = _neighbors(session, coord, direction, depth, cap)
    center = _node_row(session, coord)
    data: dict[str, Any] = {
        "coord": coord,
        "center": center,
        "nodes": [_node_row(session, c) for c in coords if c != coord],
        # The window INCLUDING the centre, while `nodes` excludes it — so these
        # differ by one on a normal result, and the render says which is which.
        "returned": len(coords),
        "reached": reached,
        "truncated": truncated,
    }
    if truncated:
        data["note"] = "Showing a capped window — use depth=1 and one direction to continue."
    return evidence.result(
        data,
        [evidence.cell_ref(coord, label=f"Cell {coord}", value=center.get("value"))],
    )


# ── continuations ─────────────────────────────────────────────────────────────
#
# PURE ``(args, value) -> dict | None``, to the frozen contract in
# ``app/tool_spec.py`` (``CONTINUATION_SCHEMA`` + ``check_continuation``). They
# live HERE, beside the executors, because a continuation is a statement about
# how the producer counted, and the caps it has to reason about — SEARCH_LIMIT_MAX,
# WINDOW_NODES_MAX — are this module's constants. A copy of them in the spec
# module would be a second source of truth for the same numbers, which is the
# defect ``_file_path`` above already paid for once.
#
# ``app/tool_specs/graph_and_compare.py`` owns the ``ToolSpec`` objects and is
# written by another unit; :data:`CONTINUATIONS` is the seam it wires from.

def _payload(value: Any) -> Optional[dict]:
    """The payload as a dict, or None for anything a continuation cannot read.

    A continuation never raises in production — ``tool_spec`` logs and drops —
    but "drops silently" and "declined for a stated reason" are different states
    to debug, so a shape this module does not recognise returns None here rather
    than reaching an expression that would throw.
    """
    return value if isinstance(value, dict) else None


def _int(value: Any) -> Optional[int]:
    """A non-negative int, or None. ``bool`` is excluded: ``True`` is not 1 here."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def search_nodes_continuation(args: dict, value: Any) -> Optional[dict]:
    """``search_nodes`` counted the whole graph, so it may state a total.

    ``basis`` is ``capped_by_limit`` and never ``early_stopped``: the scan built
    the complete match set and then sliced it, which is exactly the distinction
    the two bases exist to draw. ``scanned`` is therefore ABSENT — the contract
    requires it *iff* ``early_stopped``, and a scan count on a sliced-from-complete
    result would describe a walk that did not happen.

    ``next_arg`` offers ``limit`` (advertised in ``TOOLS`` above) and only when a
    higher one exists: at ``SEARCH_LIMIT_MAX`` the executor clamps anything larger
    back down, so suggesting it would be a continuation that does not continue.
    """
    data = _payload(value)
    if data is None:
        return None
    total = _int(data.get("match_count"))
    shown = _int(data.get("returned"))
    if total is None or shown is None or total < shown:
        return None
    if total == shown:
        return {"shown": shown, "total": total, "basis": "complete", "next_arg": None}

    limit = _int(args.get("limit")) or SEARCH_MAX_MATCHES
    limit = max(1, min(limit, SEARCH_LIMIT_MAX))
    next_arg = None
    if limit < SEARCH_LIMIT_MAX:
        next_arg = {"name": "limit", "value": min(total, SEARCH_LIMIT_MAX)}
    return {"shown": shown, "total": total, "basis": "capped_by_limit",
            "next_arg": next_arg}


def _window_continuation(args: dict, value: Any) -> Optional[dict]:
    """Shared by ``get_node_neighbors`` and ``trace_cell`` — both walk a cone.

    The total is ``None`` and that is the honest answer, not a gap: counting the
    neighbours a node really has means walking the whole cone, and
    ``forward_cone_membership`` measures 4.3-6 s on the real graph (CLAUDE.md)
    with no bound on the result. The walk stopped; ``basis`` says
    ``early_stopped`` and ``scanned`` reports how far it got, which is the one
    size fact it did measure.

    Both payloads carry ``returned`` and ``reached``, and ``reached >= returned``
    always — the walk selects, then the slice cuts. A payload that violates that
    is not one this module produced, so the descriptor is declined rather than
    repaired into something plausible.
    """
    data = _payload(value)
    if data is None:
        return None
    shown = _int(data.get("returned"))
    reached = _int(data.get("reached"))
    if shown is None or reached is None or reached < shown:
        return None
    if data.get("truncated") is not True:
        return {"shown": shown, "total": shown, "basis": "complete", "next_arg": None}

    cap = _int(args.get("max_nodes"))
    cap = max(1, min(cap, WINDOW_NODES_MAX)) if cap else shown
    next_arg = None
    if cap < WINDOW_NODES_MAX:
        next_arg = {"name": "max_nodes", "value": min(cap * 2, WINDOW_NODES_MAX)}
    return {"shown": shown, "total": None, "basis": "early_stopped",
            "scanned": reached, "next_arg": next_arg}


get_node_neighbors_continuation = _window_continuation
trace_cell_continuation = _window_continuation


def _no_continuation(_args: dict, _value: Any) -> None:
    """Class D: one record, never a list, so there is nothing to continue to.

    ``query_passivhaus_metric`` returns a single computed scalar and
    ``get_thermal_bridge_data`` a single catalogue entry — both resolve to one
    thing or refuse. Declared explicitly rather than left off the registry so
    that "this tool cannot paginate" is a decision on the record and not an
    omission somebody later reads as an oversight.
    """
    return None


#: Wired into ``ToolSpec.continuation`` by ``app/tool_specs/graph_and_compare.py``.
CONTINUATIONS: dict[str, Any] = {
    "get_node_neighbors": get_node_neighbors_continuation,
    "query_passivhaus_metric": _no_continuation,
    "get_thermal_bridge_data": _no_continuation,
    "search_nodes": search_nodes_continuation,
    "trace_cell": trace_cell_continuation,
}


# ── registration surface ───────────────────────────────────────────────────────

def _schema(name: str, description: str, properties: dict, required: list[str]) -> dict:
    return {
        "type": "function",
        "function": {"name": name, "description": description,
                     "parameters": {"type": "object", "properties": properties, "required": required}},
    }


TOOLS: list[dict] = [
    _schema(
        "get_node_neighbors",
        "Read a sub-tree of the workbook formula graph around ONE coordinate: the node itself plus its predecessors (inputs) and/or successors (dependents) up to depth. Call this instead of reading whole sheets — it returns at most 40 nodes with values, capped and deterministic. trace_cell is the SAME read with the coordinate spelled `coord` and a 60-node default page: call one or the other, never both for one coordinate.",
        {
            "node_id": {"type": "string", "description": "Coordinate, e.g. 'Verification!I36'."},
            "direction": {"type": "string", "enum": ["up", "down", "both"], "description": "Default both."},
            "depth": {"type": "integer", "description": "Default 1, max 6."},
            "max_nodes": {"type": "integer", "description": "Default 40, max 200."},
        },
        ["node_id"],
    ),
    _schema(
        "query_passivhaus_metric",
        "Deterministic engine metric: transmission_coefficient (H_tr = U*A, W/K) or heat_loss_rate (Q = U*A*delta_t, W). Exact formula, never an estimate.",
        {
            "surface_area": {"type": "number", "description": "m2, > 0."},
            "u_value": {"type": "number", "description": "W/(m2K), (0, 10]."},
            "delta_t": {"type": "number", "description": "K, required only for heat_loss_rate."},
            "metric": {"type": "string", "enum": ["transmission_coefficient", "heat_loss_rate"], "description": "Default transmission_coefficient."},
        },
        ["surface_area", "u_value"],
    ),
    _schema(
        "get_thermal_bridge_data",
        "One module-junction thermal bridge from the platform's OWN DfMA junction catalogue (psi/chi, W/(mK) or W/K): a reference figure for a construction type. It needs no workbook and it is NOT this building — to read the uploaded file's own thermal-bridge schedule call inspect_thermal_bridges, and never present a catalogue psi as the psi this project models. Exact id wins; ambiguity lists candidates.",
        {"junction_id": {"type": "string", "description": "e.g. 'module_vertical_timber' or 'lifting_lug'."}},
        ["junction_id"],
    ),
    _schema(
        "search_nodes",
        "Discovery over the graph: coordinates/labels containing the query. Counts every match in the workbook and returns the first `limit` of them, so `match_count` is the real number of matches and `returned` is how many are in this result. Raise `limit` for more, or narrow with a longer query or a sheet filter. It ORIENTS you and mints NO citable evidence ref: a coordinate you intend to quote must be read with find_cells (exact and structural) or locate_concept (a word in the user's own language), which do mint one.",
        {
            "query": {"type": "string", "description": "Substring (case-insensitive)."},
            "sheet": {"type": "string", "description": "Optional sheet prefix, e.g. 'Verification'."},
            "limit": {"type": "integer", "description": "Default 20, max 100."},
        },
        ["query"],
    ),
    _schema(
        "trace_cell",
        "One cell with its neighbourhood — its predecessors (inputs) and/or successors (dependents) to `depth` — paged, with a continuation footer saying what was not shown. get_node_neighbors is the SAME read with the coordinate spelled `node_id` and a smaller default page (40 nodes against 60): call one or the other, never both for one coordinate. For 'why is this value what it is', prefer explain_number, which walks back to the input cells and says what they are.",
        {
            "coord": {"type": "string", "description": "Coordinate, e.g. 'Verification!I36'."},
            "direction": {"type": "string", "enum": ["up", "down", "both"], "description": "Default both."},
            "depth": {"type": "integer", "description": "Default 1, max 6."},
            "max_nodes": {"type": "integer", "description": "Default 60, max 200."},
        },
        ["coord"],
    ),
]


EXECUTORS: dict[str, Any] = {
    "get_node_neighbors": get_node_neighbors,
    "query_passivhaus_metric": query_passivhaus_metric,
    "get_thermal_bridge_data": get_thermal_bridge_data,
    "search_nodes": search_nodes,
    "trace_cell": trace_cell,
}


#  There is deliberately NO dispatch() in this module. The five executors above are
#  merged into ``toolkit.EXECUTORS`` under PLATFORM_HARNESS_GRAPH_TOOLS (toolkit.py), so
#  every real request has always gone through ``toolkit.dispatch``; the loop that
#  used to stand here had no production caller. Worse than duplication: it never
#  called ``toolkit._observe``, the F3 read-before-write bookkeeping the patch
#  engine's gate is satisfied by, so the tests that reached the graph tools through
#  it exercised a path production does not have. Nothing was lost:
#  ``toolkit.dispatch`` carries the same ``except fs_policy.FsPolicyError`` branch
#  (Wave 0), routed to ``toolkit._fs_refusal`` — the same one-shape refusal, the
#  same "omit the path argument" guidance, exc.code kept in the log only.

#  The subset of graph tools that only read (for MCP readOnlyHint).
READ_ONLY = frozenset(EXECUTORS)
