"""The compiled workbook's DAG, held as CSR arrays and columns instead of dicts.

WHY THIS EXISTS — measured on 2026-08-24 on this machine, loading the real EN
V10.6 cache (``data/phpp_graphs/ec09aa…json.gz``, 13.5 MB gzipped, 592,804 nodes
and 1,422,635 edges) in a bare interpreter:

                              before          after
    RSS after load .......... 1,752 MB        273 MB
    bytes retained .......... 953 MB          179 MB   (tracemalloc)
    load time ............... 3.2 s           3.3 s

So the cost was the REPRESENTATION, not the data: 592,804 node dicts of ten keys
plus an ``nx.DiGraph`` holding 1,422,635 edges as dict-of-dicts. That is what
makes ``PLATFORM_PHPP_MAX_SESSIONS`` 1 and the deployed plan 4 GB (CLAUDE.md, "Built
and measured (2026-08-24)": the server settles at 3.5 GB of 4 with ONE graph, and
a 2 GB container is OOM-killed while compiling).

What is redundant in a node row is exactly what this module stops storing:

    {"id": "Brief instructions!A1", "sheet": "Brief instructions", "cell": "A1",
     "value": "Anleitung", "formula": None, "taxonomy": "LEAF_INPUT",
     "category": "CATEGORY_B", "in_degree": 0, "out_degree": 0,
     "named_range": None}

``id`` IS the key; ``cell`` is ``id`` minus the sheet; ``in_degree``/``out_degree``
are the CSR offsets subtracted; ``sheet`` has 44 distinct values across 592,804
rows, ``taxonomy`` 3, ``category`` 3, and ``named_range`` is set on 950 rows.
Only ``value`` (426,096 rows) and ``formula`` (305,901 rows) are payload.

WHAT MUST NOT CHANGE, and how that is held
------------------------------------------
Every answer this platform gives must stay byte-identical, so this is a change of
representation and nothing else. Two things beyond values make that true:

1. **Order.** NetworkX iterates adjacency in *insertion* order, and the traversals
   in ``analysis.py`` are order-sensitive in ways that reach the answer: in
   ``forward_cone_membership`` the FIRST predecessor to reach a node wins the
   ``reached_via`` chain that a citation reports as its precision. Each CSR buffer
   is therefore built by a *stable* counting sort over an edge list given in the
   order the dict it replaces was filled — ``_succ`` and ``_pred`` separately,
   because a DiGraph's two adjacency dicts do not always agree about it (see
   :meth:`CompactGraph.from_edge_indices`).
2. **Shape.** ``model.nodes[coord]`` still hands back a real ``dict`` (a
   :class:`NodeRow`), because callers ``json.dumps`` it, compare it to a plain
   dict, and — in ``recalc.recalc_and_merge`` — write ``node["value"] = val`` back
   into the model. The row is built lazily from the columns and writes through to
   them, so the merge survives exactly as it did when the row was the storage.

:class:`CompactGraph` subclasses ``nx.DiGraph`` deliberately. It is not for
``isinstance``: ``app/phpp_bridge.detect_cycles`` calls ``nx.is_directed_acyclic_graph``
and ``nx.find_cycle`` on this object, both of which reach for parts of the graph
API no hand-rolled surface survey would have listed (``nbunch_iter``,
``is_multigraph``, ``G.edges(node)``, ``G._adj``). Backing ``_adj``/``_pred``/
``_node`` with read-only CSR views keeps the generic NetworkX algorithms that
only READ working while the hot methods below answer straight from the arrays.

The limit of that, stated rather than implied, because the sentence above used to
read "every generic NetworkX algorithm" and that was false: a generic that
REBUILDS or RE-VIEWS a graph of this class does not work.

``CompactGraph()`` is now constructible with no arguments (it was not, so
``G.__class__()`` raised ``TypeError`` — that is what NetworkX's generics call
first). But construction was never the whole obstacle:

* Anything that fills a fresh graph edge by edge — ``G.reverse(copy=True)``,
  ``G.to_undirected()``, ``nx.compose`` — hits the ``_immutable`` mutators and
  raises ``NotImplementedError``, which is the promise the rest of this class
  makes: a compiled workbook is read-only, and a caller is told so.
* The VIEW-making ones are worse, and are therefore refused explicitly below.
  ``nx.subgraph_view`` (behind ``G.subgraph``) and ``nx.generic_graph_view``
  (behind ``G.reverse(copy=False)``) build a ``G.__class__()`` and filter
  ``_node``/``_adj`` on it — but the fast methods here answer from ``self._ids``
  and the CSR arrays, which on that new object are EMPTY. Measured on a two-node
  graph once the constructor accepted no arguments: ``g.reverse(copy=False)``
  returned a ``CompactGraph`` reporting **0 nodes**, and raised nothing. A wrong
  answer that looks like an answer is the one failure this repo does not accept,
  so the refusal is the fix — the no-arg constructor alone would have been a
  regression.
* ``to_undirected`` / ``to_directed`` deepcopy every node's attribute dict, and
  since GRAPH-2 that dict is a ``MappingProxyType`` (which cannot be deepcopied).
  They are refused for the same reason: an obscure ``TypeError: cannot pickle
  'mappingproxy' object`` is not a useful thing to hand a caller.

``copy()`` is the supported way out: a mutable ``nx.DiGraph`` with the same nodes
and edges in the same order, which every generic then works on. Nothing in this
repo calls any of these — ``grep`` finds no ``.subgraph(``, ``nx.reverse``,
``to_undirected`` or ``edge_subgraph`` against a model graph — so this is a
docstring correction plus a guard, not a behaviour change.
"""
from __future__ import annotations

from array import array
from collections.abc import ItemsView, Mapping, ValuesView
from functools import cached_property
from itertools import islice
from types import MappingProxyType

import networkx as nx
from networkx.classes.reportviews import OutEdgeView as _OutEdgeView

#: The node row's keys, in the order ``GraphModel.to_payload`` has always written
#: them. The cache file's bytes depend on this order, so it is a contract.
NODE_FIELDS = ("id", "sheet", "cell", "value", "formula", "taxonomy",
               "category", "in_degree", "out_degree", "named_range")
_NODE_FIELD_SET = frozenset(NODE_FIELDS)

#: Every edge in this DAG is attribute-free, and so is every node's NetworkX
#: attribute dict (the node's *metadata* lives in :class:`NodeStore`, not here).
#: One shared empty mapping therefore stands in for all of them — but it is a
#: ``MappingProxyType``, not a ``dict``, because a shared *mutable* dict is a
#: loaded gun: ``G.nodes[a] is G.nodes[b]`` is True on this graph, so a single
#: ``G.nodes[a]["seen"] = 1`` would appear on all 592,804 nodes and on every one
#: of the 1,422,635 edges, and would read exactly like data. Nothing writes a
#: node or edge attribute today; the proxy is what makes the first caller that
#: tries get a ``TypeError`` instead of a corrupt graph.
_NO_ATTRS: Mapping = MappingProxyType({})

#: 4 bytes on every platform this runs on; the assert is here so a hypothetical
#: 2-byte ``int`` platform fails loudly rather than truncating node indices.
_INT = "i"
assert array(_INT).itemsize >= 4, "array('i') must hold a 32-bit node index"


# ---------------------------------------------------------------------------
# CSR construction
# ---------------------------------------------------------------------------
def build_csr(n_nodes: int, src, dst) -> tuple[array, array]:
    """Stable counting sort of the edge list into ``(indptr, indices)``.

    ``src``/``dst`` are parallel integer sequences in the edge list's original
    order. Stability is the whole point: within one source node the neighbours
    come out in the order the edges were listed, which is the order NetworkX's
    ``_succ[u]`` dict would have had. Pass the same pair swapped to get the
    reverse (predecessor) CSR.
    """
    m = len(src)
    indptr = array(_INT, bytes(4 * (n_nodes + 1)))
    for s in src:
        indptr[s + 1] += 1
    total = 0
    for i in range(1, n_nodes + 1):
        total += indptr[i]
        indptr[i] = total
    indices = array(_INT, bytes(4 * m)) if m else array(_INT)
    fill = array(_INT, indptr[:n_nodes]) if n_nodes else array(_INT)
    for k in range(m):
        s = src[k]
        p = fill[s]
        indices[p] = dst[k]
        fill[s] = p + 1
    return indptr, indices


def _dedupe_csr(indptr: array, indices: array) -> tuple[array, array]:
    """Drop repeated ``(u, v)`` pairs, keeping the first — what ``add_edge`` does.

    Never needed in practice: both edge lists this module is fed come from a
    ``DiGraph`` (``to_payload`` reads ``graph.edges()``, ``freeze`` reads the
    compile-time graph), and neither can carry a duplicate. It exists so a
    hand-built or hand-edited payload degrades into the right graph instead of
    inflating a degree, and it is only ever run when the cheap check in
    :func:`csr_has_duplicates` says so.
    """
    n = len(indptr) - 1
    out_ptr = array(_INT, bytes(4 * (n + 1)))
    out_idx = array(_INT)
    write = 0
    for i in range(n):
        seen: set[int] = set()
        for k in range(indptr[i], indptr[i + 1]):
            j = indices[k]
            if j in seen:
                continue
            seen.add(j)
            out_idx.append(j)
            write += 1
        out_ptr[i + 1] = write
    return out_ptr, out_idx


def csr_has_duplicates(indptr: array, indices: array) -> bool:
    """True when any node lists the same neighbour twice.

    One pass with a generation marker instead of a set per node: allocating
    592,804 short-lived sets cost more than the whole rest of the load.
    """
    n = len(indptr) - 1
    seen: dict[int, int] = {}
    for i in range(n):
        lo = indptr[i]
        hi = indptr[i + 1]
        if hi - lo < 2:
            continue
        for k in range(lo, hi):
            j = indices[k]
            if seen.get(j) == i:
                return True
            seen[j] = i
    return False


# ---------------------------------------------------------------------------
# Read-only NetworkX-shaped views over the CSR buffers
# ---------------------------------------------------------------------------
class _NbrView(Mapping):
    """One node's neighbours: ``G._adj[u]``, read straight off a CSR slice."""

    __slots__ = ("_ids", "_indices", "_start", "_stop")

    def __init__(self, ids, indices, start, stop):
        self._ids = ids
        self._indices = indices
        self._start = start
        self._stop = stop

    def __iter__(self):
        ids = self._ids
        indices = self._indices
        for k in range(self._start, self._stop):
            yield ids[indices[k]]

    def __len__(self):
        return self._stop - self._start

    def __contains__(self, v):
        ids = self._ids
        indices = self._indices
        for k in range(self._start, self._stop):
            if ids[indices[k]] == v:
                return True
        return False

    def __getitem__(self, v):
        if v in self:
            return _NO_ATTRS
        raise KeyError(v)


class _AdjacencyView(Mapping):
    """``G._adj`` / ``G._pred``: node id -> :class:`_NbrView`."""

    __slots__ = ("_ids", "_index", "_indptr", "_indices")

    def __init__(self, ids, index, indptr, indices):
        self._ids = ids
        self._index = index
        self._indptr = indptr
        self._indices = indices

    def __getitem__(self, n):
        i = self._index.get(n)
        if i is None:
            raise KeyError(n)
        indptr = self._indptr
        return _NbrView(self._ids, self._indices, indptr[i], indptr[i + 1])

    def __iter__(self):
        return iter(self._ids)

    def __len__(self):
        return len(self._ids)

    def __contains__(self, n):
        try:
            return n in self._index
        except TypeError:  # unhashable — not a node
            return False

    def items(self):
        # Overridden (rather than inherited from Mapping) because NetworkX binds
        # ``G._succ.items`` as the edge views' node iterator: this saves one dict
        # lookup per node on every full edge scan.
        ids = self._ids
        indptr = self._indptr
        indices = self._indices
        for i, n in enumerate(ids):
            yield n, _NbrView(ids, indices, indptr[i], indptr[i + 1])


class _NodeAttrView(Mapping):
    """``G._node``: every node maps to the same empty attribute dict."""

    __slots__ = ("_ids", "_index")

    def __init__(self, ids, index):
        self._ids = ids
        self._index = index

    def __getitem__(self, n):
        if n in self._index:
            return _NO_ATTRS
        raise KeyError(n)

    def __iter__(self):
        return iter(self._ids)

    def __len__(self):
        return len(self._ids)

    def __contains__(self, n):
        try:
            return n in self._index
        except TypeError:
            return False


class _DegreeView:
    """``G.in_degree`` / ``G.out_degree``: a degree is two offsets subtracted.

    Mirrors NetworkX's ``DiDegreeView`` on the three shapes this repo and the
    NetworkX algorithms it calls actually use — ``G.out_degree(coord)`` -> int,
    ``G.in_degree()`` -> iterable of ``(node, degree)`` (``topological_generations``
    consumes it twice), and ``G.in_degree[coord]`` -> int.
    """

    __slots__ = ("_ids", "_index", "_indptr")

    def __init__(self, ids, index, indptr):
        self._ids = ids
        self._index = index
        self._indptr = indptr

    def __call__(self, nbunch=None, weight=None):
        if nbunch is None:
            return self
        try:
            if nbunch in self._index:
                return self[nbunch]
        except TypeError:
            pass
        if isinstance(nbunch, str):
            # A node that is not in the graph. NetworkX returns a view restricted
            # to it (which yields nothing); so do we.
            return iter(())
        return ((n, self[n]) for n in nbunch if n in self._index)

    def __getitem__(self, n):
        i = self._index[n]
        indptr = self._indptr
        return indptr[i + 1] - indptr[i]

    def __iter__(self):
        indptr = self._indptr
        for i, n in enumerate(self._ids):
            yield n, indptr[i + 1] - indptr[i]

    def __len__(self):
        return len(self._ids)

    def __contains__(self, n):
        try:
            return n in self._index
        except TypeError:
            return False


class _CompactOutEdgeView(_OutEdgeView):
    """``G.edges``, iterated off the CSR instead of through the adjacency dicts.

    NetworkX's own ``OutEdgeView`` works unchanged on the views above — this
    exists because ``analysis.neighbourhood`` scans all 1,422,635 edges on every
    call, and going through two generator layers per node made that scan slower
    than the dict-of-dicts it replaced.
    """

    __slots__ = ()

    def __iter__(self):
        g = self._graph
        ids = g._ids
        indptr = g._out_indptr
        indices = g._out_indices
        for i, u in enumerate(ids):
            for k in range(indptr[i], indptr[i + 1]):
                yield (u, ids[indices[k]])

    def __len__(self):
        return len(self._graph._out_indices)


# ---------------------------------------------------------------------------
# The graph
# ---------------------------------------------------------------------------
class CompactGraph(nx.DiGraph):
    """An immutable ``nx.DiGraph`` whose topology lives in four int32 arrays.

    1,422,635 edges cost 11.3 MB here against the ~370 MB the dict-of-dicts form
    needs. It is read-only by construction: a compiled workbook is never mutated
    after ``compile_workbook`` returns (``analysis.membership_index`` says as
    much, and caches on that promise), and the mutators below raise rather than
    let a caller believe an edit landed.
    """

    #: An empty CSR index buffer. Shared, and safe to share, because it is only
    #: ever read and there is nothing in it to read.
    _EMPTY_INDICES = array(_INT)

    def __init__(self, ids=None, index=None, out_indptr=None, out_indices=None,
                 in_indptr=None, in_indices=None):
        # Every argument defaults so ``CompactGraph()`` builds an empty graph:
        # NetworkX's generic views do ``G.__class__()`` and fill the result in
        # themselves (``nx.subgraph_view``), and a class that cannot be
        # constructed bare is one they raise a TypeError on before reaching the
        # read-only surface that would have served them.
        if ids is None:
            ids = []
            index = {}
        if index is None:  # pragma: no cover - ids without an index is a caller bug
            index = {c: i for i, c in enumerate(ids)}
        if out_indptr is None:
            out_indptr = array(_INT, bytes(4 * (len(ids) + 1)))
            out_indices = self._EMPTY_INDICES
        if in_indptr is None:
            in_indptr = array(_INT, bytes(4 * (len(ids) + 1)))
            in_indices = self._EMPTY_INDICES
        self.graph = {}
        self.__networkx_cache__ = {}
        self._ids = ids
        self._index = index
        self._out_indptr = out_indptr
        self._out_indices = out_indices
        self._in_indptr = in_indptr
        self._in_indices = in_indices
        # NOTE: assigning ``_adj`` also assigns ``_succ`` (NetworkX's
        # _CachedPropertyResetterAdjAndSucc descriptor); ``_pred`` has its own.
        self._adj = _AdjacencyView(ids, index, out_indptr, out_indices)
        self._pred = _AdjacencyView(ids, index, in_indptr, in_indices)
        self._node = _NodeAttrView(ids, index)

    # -- construction ------------------------------------------------------
    @classmethod
    def from_edge_indices(cls, ids: list[str], index: dict[str, int],
                          src, dst, rev_src=None, rev_dst=None) -> "CompactGraph":
        """Build from parallel ``src``/``dst`` index sequences in edge-list order.

        ``rev_src``/``rev_dst`` are the SAME edges in the order the predecessor
        lists must come out in, and they exist because NetworkX's two adjacency
        dicts do not always agree about it. A DiGraph built edge by edge orders
        ``_pred[v]`` by when each edge was added; the same graph round-tripped
        through ``to_payload`` re-adds its edges grouped by source, which reorders
        every predecessor list. That difference is older than this module — it is
        the difference between a freshly compiled model and a reloaded one — and
        reproducing each path's own order is what keeps both byte-identical. Pass
        nothing and the reverse is derived from the forward list, which is exactly
        right when both came from one edge list (the load path).
        """
        n = len(ids)
        out_indptr, out_indices = build_csr(n, src, dst)
        if csr_has_duplicates(out_indptr, out_indices):
            # Re-derive both directions from the de-duplicated edge list so the
            # two agree; see _dedupe_csr for why this is a guard, not a path.
            out_indptr, out_indices = _dedupe_csr(out_indptr, out_indices)
            src2 = array(_INT)
            dst2 = array(_INT)
            for i in range(n):
                for k in range(out_indptr[i], out_indptr[i + 1]):
                    src2.append(i)
                    dst2.append(out_indices[k])
            src, dst = src2, dst2
            rev_src = rev_dst = None
        if rev_src is None:
            rev_src, rev_dst = src, dst
        elif len(rev_src) != len(src):
            raise ValueError("the reverse edge list is not the forward one reordered")
        in_indptr, in_indices = build_csr(n, rev_dst, rev_src)
        return cls(ids, index, out_indptr, out_indices, in_indptr, in_indices)

    # -- the surface the platform uses -------------------------------------
    def number_of_nodes(self):
        return len(self._ids)

    def order(self):
        return len(self._ids)

    def __len__(self):
        return len(self._ids)

    def __iter__(self):
        return iter(self._ids)

    def __contains__(self, n):
        try:
            return n in self._index
        except TypeError:
            return False

    def has_node(self, n):
        try:
            return n in self._index
        except TypeError:
            return False

    def number_of_edges(self, u=None, v=None):
        if u is None:
            return len(self._out_indices)
        return 1 if self.has_edge(u, v) else 0

    def size(self, weight=None):
        if weight is None:
            return len(self._out_indices)
        return super().size(weight)  # pragma: no cover - no weights on this DAG

    def has_edge(self, u, v):
        i = self._index.get(u)
        if i is None:
            return False
        j = self._index.get(v)
        if j is None:
            return False
        indptr = self._out_indptr
        indices = self._out_indices
        for k in range(indptr[i], indptr[i + 1]):
            if indices[k] == j:
                return True
        return False

    def successors(self, n):
        i = self._index.get(n)
        if i is None:
            raise nx.NetworkXError(f"The node {n} is not in the digraph.")
        ids = self._ids
        indices = self._out_indices
        indptr = self._out_indptr
        return iter([ids[indices[k]] for k in range(indptr[i], indptr[i + 1])])

    neighbors = successors

    def predecessors(self, n):
        i = self._index.get(n)
        if i is None:
            raise nx.NetworkXError(f"The node {n} is not in the digraph.")
        ids = self._ids
        indices = self._in_indices
        indptr = self._in_indptr
        return iter([ids[indices[k]] for k in range(indptr[i], indptr[i + 1])])

    @cached_property
    def in_degree(self):
        return _DegreeView(self._ids, self._index, self._in_indptr)

    @cached_property
    def out_degree(self):
        return _DegreeView(self._ids, self._index, self._out_indptr)

    @cached_property
    def edges(self):
        return _CompactOutEdgeView(self)

    @cached_property
    def out_edges(self):
        return _CompactOutEdgeView(self)

    # -- immutability ------------------------------------------------------
    def _immutable(self, *_a, **_kw):
        raise NotImplementedError(
            "CompactGraph is read-only — a compiled workbook is immutable after "
            "compile_workbook(). Mutate the GraphModel before it is frozen."
        )

    add_node = add_nodes_from = add_edge = add_edges_from = _immutable
    remove_node = remove_nodes_from = remove_edge = remove_edges_from = _immutable
    add_weighted_edges_from = update = clear = clear_edges = _immutable

    def _no_view(self, *_a, **_kw):
        raise NotImplementedError(
            "CompactGraph does not support NetworkX's rebuilding generics "
            "(subgraph / edge_subgraph / reverse / to_undirected / to_directed). "
            "The view-making ones construct a bare graph of this class and filter "
            "its _node and _adj, but this class answers from its own CSR arrays, "
            "which on that new object are EMPTY — g.reverse(copy=False) returned "
            "a graph reporting 0 nodes and raised nothing. The copying ones "
            "deepcopy each node's attribute dict, which is a read-only "
            "MappingProxyType here. Call copy() for a mutable nx.DiGraph with the "
            "same nodes and edges in the same order, and use the generic on that."
        )

    subgraph = edge_subgraph = reverse = to_undirected = to_directed = _no_view

    # -- the arrays, for whole-graph scans ---------------------------------
    #
    # Handed out (not copied) to the few callers that walk EVERY edge and then
    # look one field up per endpoint. ``edges()`` builds 1,422,635 tuples and
    # ``model.nodes[u]`` a row per endpoint; a caller that can work in node
    # indices avoids both. Read-only by contract — the arrays are this graph's
    # storage, and mutating one corrupts it silently.

    def node_ids(self) -> list:
        """The node id list, index-aligned with the CSR and with ``NodeStore``.

        Identity matters and is meant to be tested: ``store.node_ids() is
        graph.node_ids()`` is how a caller proves the two were built together
        (``CompactBuilder`` shares one list) before indexing one by the other's
        positions.
        """
        return self._ids

    def out_csr(self) -> tuple[array, array]:
        """``(indptr, indices)``: node ``i``'s successors are
        ``indices[indptr[i]:indptr[i + 1]]``, as positions into ``node_ids()``."""
        return self._out_indptr, self._out_indices

    def in_csr(self) -> tuple[array, array]:
        """``(indptr, indices)`` for predecessors — ``out_csr``'s mirror."""
        return self._in_indptr, self._in_indices

    def copy(self, as_view=False):
        """A mutable ``nx.DiGraph`` with the same nodes and edges, in the same order."""
        if as_view:  # pragma: no cover - not used in this repo
            return nx.freeze(self)
        g = nx.DiGraph()
        g.add_nodes_from(self._ids)
        g.add_edges_from(self.edges())
        return g


# ---------------------------------------------------------------------------
# The node store
# ---------------------------------------------------------------------------
class NodeRow(dict):
    """One node's metadata: a real ``dict``, built on demand from the columns.

    It has to BE a dict, not merely behave like one — callers ``json.dumps`` these
    rows into tool payloads, compare them against plain dicts in tests, and hand
    them to code that checks ``isinstance(x, dict)``. What it adds is write-back:
    ``recalc.recalc_and_merge`` does ``node["value"] = val`` on ~426,000 rows and
    the merged values must survive in the model (and reach ``save()``), exactly as
    they did when the row *was* the storage.
    """

    __slots__ = ("_store", "_coord")

    def __init__(self, store, coord, items):
        dict.__init__(self, items)
        self._store = store
        self._coord = coord

    def __setitem__(self, key, value):
        dict.__setitem__(self, key, value)
        self._store._write(self._coord, key, value)

    def setdefault(self, key, default=None):
        if key in self:
            return dict.__getitem__(self, key)
        self[key] = default
        return default

    def update(self, *args, **kwargs):  # noqa: D102 - dict semantics, write-through
        for key, value in dict(*args, **kwargs).items():
            self[key] = value

    def copy(self):
        """A detached plain dict — mutating it must not write back."""
        return dict(self)


class NodeStore(Mapping):
    """``GraphModel.nodes`` held as columns instead of 592,804 ten-key dicts.

    ``id`` is not stored (it is the key). ``sheet``, ``taxonomy`` and ``category``
    are small int codes into interned tables (44, 3 and 3 distinct values across
    the whole real workbook). ``cell`` is derived from the id. ``in_degree`` and
    ``out_degree`` are the CSR offsets subtracted, never stored. ``named_range``
    is a sparse dict (950 of 592,804 rows). Only ``value`` and ``formula`` get a
    slot per node, and both are ``None`` for most of them.

    ``_extras`` is the escape hatch that keeps this faithful rather than merely
    equivalent: a write to a key that has no column (``phpp/api.py`` decorates a
    node with ``["label"]``) or one that disagrees with a derived field lands
    there and shadows the derivation on every later read — which is what happened
    when the row was a plain dict.
    """

    __slots__ = ("_ids", "_index", "_n", "_out_indptr", "_in_indptr",
                 "_sheets", "_sheet_codes", "_sheet_of",
                 "_taxonomies", "_taxonomy_codes", "_taxonomy_of",
                 "_categories", "_category_codes", "_category_of",
                 "_values", "_formulas", "_named_ranges", "_extras",
                 "_pending_in", "_pending_out", "_intern")

    def __init__(self, ids, index):
        self._ids = ids
        self._index = index
        self._n = 0
        self._out_indptr = None
        self._in_indptr = None
        self._sheets: list[str] = []
        self._sheet_of: dict[str, int] = {}
        self._sheet_codes = array("H")
        self._taxonomies: list[str] = []
        self._taxonomy_of: dict[str, int] = {}
        self._taxonomy_codes = array("H")
        self._categories: list[str] = []
        self._category_of: dict[str, int] = {}
        self._category_codes = array("H")
        self._values: list = []
        self._formulas: list = []
        self._named_ranges: dict[str, str] = {}
        self._extras: dict[str, dict] = {}
        # Build-time only, dropped by finalize(): the payload's own degrees (to
        # be reconciled against the CSR once it exists) and a string-dedup table
        # (126,196 str values across the real workbook are 22,323 distinct ones,
        # 7.8 MB of objects collapsing to 1.7 MB).
        self._pending_in = array(_INT)
        self._pending_out = array(_INT)
        self._intern: dict | None = {}

    # -- interning ---------------------------------------------------------
    @staticmethod
    def _code(table: list, lookup: dict, value) -> int:
        code = lookup.get(value)
        if code is None:
            code = len(table)
            table.append(value)
            lookup[value] = code
        return code

    def append_row(self, coord: str, node: Mapping) -> None:
        """Take one plain node dict into the columns (load / freeze only).

        Called 592,804 times per load, so the interning and the id/cell checks are
        written out inline rather than delegated — the helper-call overhead alone
        was 0.6 s of the load.
        """
        get = node.get

        sheet = get("sheet")
        lookup = self._sheet_of
        code = lookup.get(sheet)
        if code is None:
            code = lookup[sheet] = len(self._sheets)
            self._sheets.append(sheet)
        self._sheet_codes.append(code)

        taxonomy = get("taxonomy")
        lookup = self._taxonomy_of
        code = lookup.get(taxonomy)
        if code is None:
            code = lookup[taxonomy] = len(self._taxonomies)
            self._taxonomies.append(taxonomy)
        self._taxonomy_codes.append(code)

        category = get("category")
        lookup = self._category_of
        code = lookup.get(category)
        if code is None:
            code = lookup[category] = len(self._categories)
            self._categories.append(category)
        self._category_codes.append(code)

        value = get("value")
        if type(value) is str:
            intern = self._intern
            shared = intern.get(value)
            if shared is None:
                intern[value] = value
            else:
                value = shared
        self._values.append(value)
        self._formulas.append(get("formula"))
        named = get("named_range")
        if named is not None:
            self._named_ranges[coord] = named

        in_degree = get("in_degree")
        out_degree = get("out_degree")
        stated_in = in_degree if type(in_degree) is int and in_degree >= 0 else -1
        stated_out = out_degree if type(out_degree) is int and out_degree >= 0 else -1
        self._pending_in.append(stated_in)
        self._pending_out.append(stated_out)

        # Everything DERIVED is verified rather than trusted: a payload whose
        # id/cell/degree disagrees with what the coordinate and the CSR say keeps
        # its own value in _extras, so no cache is silently rewritten by this
        # compaction. -1 above is the "the payload did not state one" marker,
        # which is not a degree any payload can carry.
        cut = len(sheet) if type(sheet) is str else -1
        if (stated_in >= 0 and stated_out >= 0
                and get("id") == coord
                and coord[:cut] == sheet and coord[cut:cut + 1] == "!"
                and coord[cut + 1:] == get("cell")
                and node.keys() == _NODE_FIELD_SET):
            self._n += 1
            return  # the ordinary row: nothing to shadow

        extras = {}
        node_id = get("id")
        if node_id is not None and node_id != coord:
            extras["id"] = node_id
        cell = get("cell")
        if cell is not None and cell != self._cell_of(coord, sheet):
            extras["cell"] = cell
        if stated_in == -1 and in_degree is not None:
            extras["in_degree"] = in_degree
        if stated_out == -1 and out_degree is not None:
            extras["out_degree"] = out_degree
        for key in node:
            if key not in _NODE_FIELD_SET:
                extras[key] = node[key]
        if extras:
            self._extras[coord] = extras
        self._n += 1

    def finalize(self, out_indptr: array, in_indptr: array) -> None:
        """Attach the CSR offsets and reconcile the payload's stated degrees."""
        self._out_indptr = out_indptr
        self._in_indptr = in_indptr
        pending_in = self._pending_in
        pending_out = self._pending_out
        ids = self._ids
        for i in range(self._n):
            stated_in = pending_in[i]
            stated_out = pending_out[i]
            if stated_in >= 0 and stated_in != in_indptr[i + 1] - in_indptr[i]:
                self._extras.setdefault(ids[i], {})["in_degree"] = stated_in
            if stated_out >= 0 and stated_out != out_indptr[i + 1] - out_indptr[i]:
                self._extras.setdefault(ids[i], {})["out_degree"] = stated_out
        self._pending_in = array(_INT)
        self._pending_out = array(_INT)
        self._intern = None

    @staticmethod
    def _cell_of(coord: str, sheet) -> str:
        if sheet is not None and coord.startswith(sheet) and coord[len(sheet):len(sheet) + 1] == "!":
            return coord[len(sheet) + 1:]
        return coord.rsplit("!", 1)[-1]

    # -- Mapping -----------------------------------------------------------
    def _row(self, i: int, coord: str) -> NodeRow:
        sheet = self._sheets[self._sheet_codes[i]]
        out_indptr = self._out_indptr
        in_indptr = self._in_indptr
        row = NodeRow(self, coord, {
            "id": coord,
            "sheet": sheet,
            "cell": self._cell_of(coord, sheet),
            "value": self._values[i],
            "formula": self._formulas[i],
            "taxonomy": self._taxonomies[self._taxonomy_codes[i]],
            "category": self._categories[self._category_codes[i]],
            "in_degree": in_indptr[i + 1] - in_indptr[i],
            "out_degree": out_indptr[i + 1] - out_indptr[i],
            "named_range": self._named_ranges.get(coord),
        })
        if self._extras:
            extra = self._extras.get(coord)
            if extra:
                dict.update(row, extra)
        return row

    # -- the single-column fast path ---------------------------------------
    #
    # WHY: ``model.nodes[c]["sheet"]`` builds the whole ten-key row to read one
    # key, and the row is the expensive part — measured on the real cache,
    # indexing one row went 0.34 us (dict form) -> 1.6 us (this form). Callers
    # that read ONE field of MANY rows paid it per row: ``sheet_meta_graph``
    # reads ``["sheet"]`` on both ends of all 1,422,635 edges, and
    # ``formula_eval`` reads ``["value"]`` 7.4 M times behind one cold
    # ``forward_cone_membership``. ``field()`` reads the column and builds
    # nothing.
    #
    # It is not a cache: nothing is retained, so the memory this module bought
    # stays bought. Extras shadow the columns here exactly as they do in
    # ``_row`` (``dict.update(row, extra)`` is applied last there, so extras win,
    # and they are consulted first here).

    def field(self, coord, key, default=None):
        """One field of one row, without materialising the row.

        ``store.field(c, "value")`` is ``store[c]["value"]`` for a row that
        exists and ``default`` for one that does not — i.e. it is exactly
        ``(store.get(c) or {}).get(key, default)``, which is the pattern it
        replaces.
        """
        try:
            i = self._index.get(coord)
        except TypeError:
            return default
        if i is None or i >= self._n:
            return default
        return self.field_at(i, coord, key, default)

    def field_at(self, i: int, coord: str, key, default=None):
        """``field`` for a row whose index the caller already resolved."""
        extras = self._extras
        if extras:
            extra = extras.get(coord)
            if extra is not None and key in extra:
                return extra[key]
        # Ordered by how often each is asked for on the hot paths.
        if key == "value":
            return self._values[i]
        if key == "formula":
            return self._formulas[i]
        if key == "sheet":
            return self._sheets[self._sheet_codes[i]]
        if key == "taxonomy":
            return self._taxonomies[self._taxonomy_codes[i]]
        if key == "named_range":
            # NOT ``get(coord, default)``: the row exists and the key is one it
            # has, so a row without a named range reads ``None`` — which is what
            # ``row.get("named_range", default)`` returns, because the key is
            # present with the value None. ``default`` means "no such row, or no
            # such key", never "the field is empty".
            return self._named_ranges.get(coord)
        if key == "id":
            return coord
        if key == "cell":
            return self._cell_of(coord, self._sheets[self._sheet_codes[i]])
        if key == "category":
            return self._categories[self._category_codes[i]]
        if key == "in_degree":
            in_indptr = self._in_indptr
            return in_indptr[i + 1] - in_indptr[i]
        if key == "out_degree":
            out_indptr = self._out_indptr
            return out_indptr[i + 1] - out_indptr[i]
        return default

    def value_at(self, coord):
        """``store[coord]["value"]`` for a row that exists, ``None`` for one that does not.

        Exactly ``(nodes.get(coord) or {}).get("value")`` — the single expression
        ``formula_eval.Ctx.cellval`` evaluates 7.4 M times behind one cold
        ``analysis.forward_cone_membership`` — with no row and no
        :class:`FieldRow` in between. ``None`` is ambiguous here and that is not a
        defect: the expression it replaces cannot tell "no such row" from "value
        is None" either, and the evaluator treats both as an empty cell.

        ``analysis``'s value reads go through :func:`value_reader`, which is
        this method on a compact store. The caller it was actually built for —
        ``formula_eval.Ctx.cellval`` — is another unit's file; see the note on
        :meth:`FieldView.value_at` for the measured size of that hand-off.
        """
        try:
            i = self._index.get(coord)
        except TypeError:  # unhashable — not a coordinate
            return None
        if i is None or i >= self._n:
            return None
        extras = self._extras
        if extras:
            extra = extras.get(coord)
            if extra is not None and "value" in extra:
                return extra["value"]
        return self._values[i]

    def node_ids(self) -> list:
        """The id list this store's row positions index into.

        The SAME list object as ``CompactGraph.node_ids()`` when the two were
        built together, which is what makes a column safe to index by a node's
        graph position. See :meth:`column`.
        """
        return self._ids

    def column(self, key, default=None) -> list:
        """One field for every node, as a list aligned with :meth:`node_ids`.

        The whole-graph form of :meth:`field`, for a caller that reads the same
        field of most of the nodes: ``sheet_meta_graph`` wants the sheet of both
        ends of 1,422,635 edges, and a list index is the cheapest read Python
        has. Building it costs one pass and ~4.7 MB of pointers for a 592,804-row
        column, which the caller drops when it is done — nothing is retained on
        the store, so this is a transient, not a cache.

        ``default`` fills the tail: a graph node that has no row at all (an edge
        endpoint the payload never listed). Pass a sentinel to tell that apart
        from a row whose field is legitimately ``None``.
        """
        n = self._n
        if key == "value":
            col = list(self._values)
        elif key == "formula":
            col = list(self._formulas)
        elif key == "sheet":
            table = self._sheets
            col = [table[c] for c in self._sheet_codes]
        elif key == "taxonomy":
            table = self._taxonomies
            col = [table[c] for c in self._taxonomy_codes]
        elif key == "category":
            table = self._categories
            col = [table[c] for c in self._category_codes]
        else:
            ids = self._ids
            col = [self.field_at(i, ids[i], key, default) for i in range(n)]
        if self._extras:
            index = self._index
            for coord, extra in self._extras.items():
                if key in extra:
                    col[index[coord]] = extra[key]
        tail = len(self._ids) - n
        if tail > 0:
            col.extend([default] * tail)
        return col

    def index_of(self, coord):
        """The row's position, or ``None`` — the handle ``field_at`` wants."""
        try:
            i = self._index.get(coord)
        except TypeError:
            return None
        return i if i is not None and i < self._n else None

    def fields(self) -> "FieldView":
        """A read-only, field-reading stand-in for this store. See :class:`FieldView`."""
        return FieldView(self)

    def __getitem__(self, coord):
        try:
            i = self._index.get(coord)
        except TypeError:
            raise KeyError(coord) from None
        if i is None or i >= self._n:
            raise KeyError(coord)
        return self._row(i, coord)

    def get(self, coord, default=None):
        try:
            i = self._index.get(coord)
        except TypeError:
            return default
        if i is None or i >= self._n:
            return default
        return self._row(i, coord)

    def __contains__(self, coord):
        try:
            i = self._index.get(coord)
        except TypeError:
            return False
        return i is not None and i < self._n

    def __iter__(self):
        ids = self._ids
        for i in range(self._n):
            yield ids[i]

    def __len__(self):
        return self._n

    def __bool__(self):
        return self._n > 0

    # -- bulk iteration ----------------------------------------------------
    #
    # ``keys()`` is deliberately NOT overridden: ``Mapping.keys()`` already
    # iterates ``__iter__``, which is a list walk. ``items()`` and ``values()``
    # ARE, because ``Mapping``'s versions index the store per key —
    # ``self._mapping[key]`` — and each of those indexings re-resolves the
    # coordinate through ``_index`` and re-reads every one of the store's ten
    # attributes off ``self``. :meth:`_iter_rows` hoists all of that out of the
    # loop and walks the columns by position instead.
    #
    # They stay VIEWS (``ItemsView``/``ValuesView`` subclasses), not generators.
    # A generator would be a hair faster still and would quietly drop what the
    # dict this store replaced gave callers: ``len()``, ``in``, and — on
    # ``items()`` — set algebra. A representation change may not narrow the
    # interface, so only ``__iter__`` is replaced and everything the ABC builds
    # on ``__contains__``/``__len__`` is untouched.

    def _iter_rows(self):
        """``(coord, NodeRow)`` for every row, built without re-resolving anything.

        The rows are the same objects :meth:`_row` builds — real write-through
        ``NodeRow`` dicts — so this is faster iteration, not a different answer.
        Callers that only need one or two FIELDS of every row should take
        :meth:`iter_fields` or :meth:`field_map` instead and skip the row
        entirely; building 592,804 ten-key dicts is what this loop costs, and no
        amount of hoisting removes it.

        Measured 2026-08-24 on the real EN V10.6 cache — two independent passes
        of 3 reps each, medians, so the spread is the machine's not the change's:
        ``items()`` 0.50-0.53 s -> **0.33 s**, ``values()`` 0.49 s -> **0.32 s**.
        The output is not merely the same size: the sha256 of every row of the
        whole scan in order is ``f7a048826d60321d`` before and after. RSS after
        load is unchanged (274-289 MB either way), because nothing here is
        retained.

        It is still ~14x the 0.023 s the dict of dicts took, and that gap is the
        trade this module makes, not a defect left lying: materialising those
        rows beside the compact store on the same machine costs **+222 MB** of
        RSS. Buying the 0.31 s back would give the memory back with it.
        """
        ids = self._ids
        sheets = self._sheets
        sheet_codes = self._sheet_codes
        taxonomies = self._taxonomies
        taxonomy_codes = self._taxonomy_codes
        categories = self._categories
        category_codes = self._category_codes
        values = self._values
        formulas = self._formulas
        named = self._named_ranges
        extras = self._extras
        out_indptr = self._out_indptr
        in_indptr = self._in_indptr
        new = NodeRow.__new__
        init = dict.__init__
        for i in range(self._n):
            coord = ids[i]
            sheet = sheets[sheet_codes[i]]
            cut = len(sheet)
            if coord[cut:cut + 1] == "!" and coord.startswith(sheet):
                cell = coord[cut + 1:]
            else:
                cell = coord.rsplit("!", 1)[-1]
            row = new(NodeRow)
            init(row, {
                "id": coord,
                "sheet": sheet,
                "cell": cell,
                "value": values[i],
                "formula": formulas[i],
                "taxonomy": taxonomies[taxonomy_codes[i]],
                "category": categories[category_codes[i]],
                "in_degree": in_indptr[i + 1] - in_indptr[i],
                "out_degree": out_indptr[i + 1] - out_indptr[i],
                "named_range": named.get(coord),
            })
            row._store = self
            row._coord = coord
            if extras:
                extra = extras.get(coord)
                if extra:
                    dict.update(row, extra)
            yield coord, row

    def items(self) -> "_NodeItemsView":
        return _NodeItemsView(self)

    def values(self) -> "_NodeValuesView":
        return _NodeValuesView(self)

    def iter_fields(self, *keys, default=None):
        """``(coord, v1, v2, ...)`` per row, reading COLUMNS instead of rows.

        For the callers that scan every node to read one or two fields —
        ``toolkit.check_compliance`` wants ``value`` and ``phpp_graph_eval``'s
        bare-input sweep wants ``formula`` and ``value``. Each of those pays for
        ten dict entries per node through :meth:`items` and throws eight away.

        ``default`` is what a key with no column reads, exactly as in
        :meth:`field`. The columns are transient (one list of pointers per key,
        ~4.7 MB for a 592,804-row column) and are dropped when the iterator is;
        nothing is retained on the store.

        Measured 2026-08-24 on the real cache, two passes of 3 reps, medians:
        reading ``sheet`` off every node took
        0.54-0.56 s through the old ``items()``, 0.34 s through the repaired one,
        and **0.035 s** here — level with the 0.034 s the same loop cost over the
        dict form this store replaced, and at none of its memory. Same answer
        (sha256/16 ``41f6cffc5926c57c``).
        """
        cols = [self.column(key, default) for key in keys]
        return islice(zip(self._ids, *cols), self._n)

    def field_map(self, key, default=None) -> dict:
        """``{coord: field}`` for every ROW — the dict form of :meth:`iter_fields`.

        Only rows: a graph node the payload never gave a row is absent, which is
        what ``{c: r[key] for c, r in store.items()}`` did. Do not build this as
        ``dict(zip(store.node_ids(), store.column(key)))`` — ``node_ids()`` can be
        longer than the store when the graph carries endpoints with no row, and
        that form would invent an entry for each of them.

        Measured 2026-08-24 on the real cache, two passes of 3 reps, medians:
        ``{c: (n or {}).get("value") for c, n in nodes.items()}`` — which is
        ``toolkit.check_compliance``'s first line — took 0.57-0.60 s before,
        0.40-0.42 s after the ``items()`` repair, and **0.039-0.043 s** here —
        under the 0.049-0.060 s the same comprehension cost over the dict form
        this store replaced. Same answer (sha256/16 ``6bf671e96135d1f4``).
        """
        col = self.column(key, default)
        ids = self._ids
        n = self._n
        if n == len(ids):
            return dict(zip(ids, col))
        return dict(islice(zip(ids, col), n))

    # -- write-through -----------------------------------------------------
    def _write(self, coord: str, key, value) -> None:
        i = self._index.get(coord)
        if i is None or i >= self._n:  # pragma: no cover - row came from this store
            return
        if key == "value":
            self._values[i] = value
        elif key == "formula":
            self._formulas[i] = value
        elif key == "taxonomy":
            self._taxonomy_codes[i] = self._code(
                self._taxonomies, self._taxonomy_of, value)
        elif key == "category":
            self._category_codes[i] = self._code(
                self._categories, self._category_of, value)
        elif key == "named_range":
            if value is None:
                self._named_ranges.pop(coord, None)
            else:
                self._named_ranges[coord] = value
        elif key == "sheet":
            # ``cell`` is derived from the sheet, so the cell this row HAD is
            # pinned before the sheet moves — otherwise assigning ``sheet``
            # would silently change ``cell`` too, which assigning to a dict
            # never did. Read it first: the code below overwrites the column.
            self._extras.setdefault(coord, {}).setdefault(
                "cell", self._cell_of(coord, self._sheets[self._sheet_codes[i]]))
            self._sheet_codes[i] = self._code(self._sheets, self._sheet_of, value)
        elif key == "id" and value == coord:
            return
        elif key == "cell" and value == self._cell_of(
                coord, self._sheets[self._sheet_codes[i]]):
            self._extras.get(coord, {}).pop("cell", None)
        elif key == "in_degree" and value == self._in_indptr[i + 1] - self._in_indptr[i]:
            self._extras.get(coord, {}).pop("in_degree", None)
        elif key == "out_degree" and value == self._out_indptr[i + 1] - self._out_indptr[i]:
            self._extras.get(coord, {}).pop("out_degree", None)
        else:
            self._extras.setdefault(coord, {})[key] = value


class _NodeItemsView(ItemsView):
    """``store.items()`` — a real ``ItemsView``, iterated in bulk.

    Only ``__iter__`` differs from the ABC's: ``__contains__``, ``__len__`` and
    the set operations ``ItemsView`` inherits from ``Set`` are inherited
    untouched, so ``("A!A1", row) in store.items()`` and ``len(store.items())``
    answer as they did — and ``store.items() & other`` still raises
    ``TypeError`` on an unhashable row, exactly as ``dict.items()`` of dicts
    did. The point is that it is the same operation, not that it works.
    """

    __slots__ = ()

    def __iter__(self):
        return self._mapping._iter_rows()


class _NodeValuesView(ValuesView):
    """``store.values()`` — as above, yielding rows without their coordinates."""

    __slots__ = ()

    def __iter__(self):
        for _coord, row in self._mapping._iter_rows():
            yield row


class FieldRow:
    """One node's fields, read a column at a time and never assembled.

    This is deliberately NOT a dict and NOT a :class:`NodeRow`: it is what
    :class:`FieldView` hands back, for the callers that only ever do
    ``(nodes.get(c) or {}).get("value")``. It supports ``.get``, ``[]``, ``in``
    and truth-testing, and nothing else — if a caller needs a real row (to
    ``json.dumps`` it, to compare it to a plain dict, to write through it), it
    must take ``store[c]``, which is unchanged.

    It is read-only on purpose. The write-through path is ``NodeRow``, and a
    silent second way to write the columns is how the two would drift apart.
    """

    __slots__ = ("_store", "_coord", "_i")

    def __init__(self, store, coord, i):
        self._store = store
        self._coord = coord
        self._i = i

    def get(self, key, default=None):
        # ``value`` and ``formula`` are inlined rather than delegated: this runs
        # 7.4 M times behind one cold ``forward_cone_membership`` and they are
        # the only two keys ``formula_eval`` ever asks for, so the delegation
        # was a measurable share of what the fast path exists to remove.
        store = self._store
        extras = store._extras
        if extras:
            extra = extras.get(self._coord)
            if extra is not None and key in extra:
                return extra[key]
        if key == "value":
            return store._values[self._i]
        if key == "formula":
            return store._formulas[self._i]
        return store.field_at(self._i, self._coord, key, default)

    def __getitem__(self, key):
        if key not in _NODE_FIELD_SET:
            extra = self._store._extras.get(self._coord)
            if extra is None or key not in extra:
                raise KeyError(key)
            return extra[key]
        return self._store.field_at(self._i, self._coord, key)

    def __contains__(self, key):
        if key in _NODE_FIELD_SET:
            return True
        extra = self._store._extras.get(self._coord)
        return extra is not None and key in extra

    # NO ``__bool__`` and no ``__len__``, deliberately. A FieldRow only ever
    # exists for a row that does, so it must be truthy — and a class that
    # defines NEITHER is truthy without any Python call at all, where the
    # ``def __bool__: return True`` that used to be here cost a frame on each of
    # the 6.8 M ``(nodes.get(c) or {}).get("value")`` reads behind one cold
    # ``forward_cone_membership``. Measured on 200,000 reads of that exact
    # expression: 0.040 s with the method, 0.036 s without. Adding ``__len__``
    # to this class later would silently make an empty row falsy; it must not
    # grow one.

    def __repr__(self):  # pragma: no cover - debugging aid
        return f"FieldRow({self._coord!r})"

    def as_dict(self) -> "NodeRow":
        """The real row, for a caller that turns out to need one after all."""
        return self._store[self._coord]


class FieldView(Mapping):
    """``store.fields()``: the store, but ``[c]`` gives a :class:`FieldRow`.

    Handed to code that reads fields off rows in bulk and never keeps a row —
    ``formula_eval``'s ``Ctx`` (``(nodes.get(coord) or {}).get("value")``, 7.4 M
    times behind one cold ``forward_cone_membership``) and ``analysis``'s
    ``INDEX``/designation resolvers. Passing a store through this view instead of
    passing the store itself is the difference between building 7.4 M ten-key
    dicts and reading 7.4 M list slots.

    A plain ``dict`` of plain rows is already its own fast path, so
    :func:`fields_of` returns such a dict unchanged — every caller works on both
    the compact model and a hand-built one without asking which it has.
    """

    __slots__ = ("_store",)

    def __init__(self, store: NodeStore):
        self._store = store

    def __getitem__(self, coord):
        i = self._store.index_of(coord)
        if i is None:
            raise KeyError(coord)
        return FieldRow(self._store, coord, i)

    def get(self, coord, default=None):
        # ``index_of`` inlined, for the same reason ``FieldRow.get`` inlines its
        # two columns: this is the outer half of those 7.4 M reads.
        store = self._store
        try:
            i = store._index.get(coord)
        except TypeError:  # unhashable — not a coordinate
            return default
        if i is None or i >= store._n:
            return default
        return FieldRow(store, coord, i)

    def field(self, coord, key, default=None):
        """:meth:`NodeStore.field`, so ``analysis._field_reader`` treats a view
        and a store alike (it dispatches on the presence of ``field``)."""
        return self._store.field(coord, key, default)

    def value_at(self, coord):
        """:meth:`NodeStore.value_at`, so a caller holding the view needs no store.

        This is the accessor the cold-cone residual wants:
        ``formula_eval.Ctx.cellval`` spells its read as
        ``(s.nodes.get(coord) or {}).get("value")``, which forces a
        :class:`FieldRow` per read even though the row is discarded on the next
        line. ``formula_eval.py`` is not this unit's file, so the change that
        would consume this was measured in a scratch copy rather than made here.

        Measured 2026-08-24 on the real cache, one cold
        ``analysis.forward_cone_membership(["U-values!R55", "Ventilation!M23"])``
        per fresh process, 3 processes each, medians — every run producing the
        identical result (sha256/16 ``be46c704df1b5f6d``, cone 57,051):

            as shipped ....................................... 6.744 s
            + ``cellval`` using ``value_at`` .................. 6.070 s
            + memoising ``formula_eval.colL`` ................ 5.543 s
            + both ........................................... 4.851 s

        RSS stayed at 290-299 MB in every one of them. Neither change is in this
        unit's writer set, and neither is guessed: both were run.
        """
        return self._store.value_at(coord)

    def __contains__(self, coord):
        return self._store.index_of(coord) is not None

    def __iter__(self):
        return iter(self._store)

    def __len__(self):
        return len(self._store)


def fields_of(nodes):
    """A field-reading stand-in for ``model.nodes``, whichever form it is in.

    A :class:`NodeStore` becomes a :class:`FieldView`; a plain ``dict`` (the
    model while it is being compiled, and every hand-built model in the tests) is
    returned as-is, because its rows are already plain dicts and indexing one
    costs nothing. Callers therefore never branch on ``model.is_compact``.
    """
    fields = getattr(nodes, "fields", None)
    return fields() if fields is not None else nodes


def value_reader(nodes):
    """A ``coord -> value`` callable over ``model.nodes``, in either form.

    The ``value`` specialisation of :func:`analysis._field_reader`, hoisted out of
    the loops that scan a lookup column cell by cell. On the compact store it is
    :meth:`NodeStore.value_at` — no row, no :class:`FieldRow`, no key chain; on a
    plain ``dict`` of plain rows it is the ``(row or {}).get("value")`` closure
    those loops already were.
    """
    fast = getattr(nodes, "value_at", None)
    if fast is not None:
        return fast

    def read(coord, _nodes=nodes):
        row = _nodes.get(coord)
        return None if row is None else row.get("value")

    return read


def node_field(nodes, coord, key, default=None):
    """One field of one row from ``model.nodes``, in either form.

    ``(nodes.get(coord) or {}).get(key, default)`` with the row-building step
    skipped when ``nodes`` is a :class:`NodeStore`.
    """
    field = getattr(nodes, "field", None)
    if field is not None:
        return field(coord, key, default)
    row = nodes.get(coord)
    return default if not row else row.get(key, default)


def iter_fields(nodes, *keys, default=None):
    """``(coord, v1, ...)`` per row of ``model.nodes``, in either form.

    The bulk counterpart of :func:`node_field`, for the whole-graph scans:
    ``for coord, meta in nodes.items(): meta.get("sheet")`` reads ten fields to
    use one, 592,804 times. On a :class:`NodeStore` this reads the columns; on a
    plain ``dict`` of plain rows it is the comprehension it replaces, so a caller
    never branches on ``model.is_compact``.
    """
    fn = getattr(nodes, "iter_fields", None)
    if fn is not None:
        return fn(*keys, default=default)
    return ((coord, *((row or {}).get(key, default) for key in keys))
            for coord, row in nodes.items())


def field_map(nodes, key, default=None) -> dict:
    """``{coord: field}`` over ``model.nodes``, in either form. See :func:`iter_fields`."""
    fn = getattr(nodes, "field_map", None)
    if fn is not None:
        return fn(key, default)
    return {coord: (row or {}).get(key, default) for coord, row in nodes.items()}


class CompactBuilder:
    """Accumulates the compact form one row and one edge at a time.

    A push interface, because the memory this module exists to save is only saved
    if the payload is never fully materialised: ``GraphModel.load`` streams the
    gzip JSON and hands rows over as they are decoded, which is worth 876 MB of
    RSS on the real workbook (1,124 MB down to 273 MB) — the parsed payload and
    the graph built from it were resident at the same time otherwise.
    """

    __slots__ = ("_ids", "_index", "_store", "_src", "_dst", "_rev_src", "_rev_dst")

    def __init__(self):
        self._ids: list[str] = []
        self._index: dict[str, int] = {}
        self._store = NodeStore(self._ids, self._index)
        self._src = array(_INT)
        self._dst = array(_INT)
        self._rev_src: array | None = None
        self._rev_dst: array | None = None

    def add_row(self, coord: str, node: Mapping) -> None:
        index = self._index
        i = index.get(coord)
        if i is not None:
            if i >= self._store._n:
                raise ValueError(
                    "every node row must be added before any edge that "
                    f"introduces {coord!r}")
            return  # pragma: no cover - a payload's node ids are unique
        index[coord] = len(self._ids)
        self._ids.append(coord)
        self._store.append_row(coord, node)

    def add_node_payload(self, node: Mapping) -> None:
        """Take one serialized node row, which carries its own coordinate."""
        self.add_row(node["id"], node)

    def add_graph_node(self, coord: str) -> None:
        """Register a node the graph has and ``model.nodes`` does not."""
        if coord not in self._index:
            self._index[coord] = len(self._ids)
            self._ids.append(coord)

    def add_edge(self, u: str, v: str) -> None:
        index = self._index
        ids = self._ids
        i = index.get(u)
        if i is None:
            i = index[u] = len(ids)
            ids.append(u)
        j = index.get(v)
        if j is None:
            j = index[v] = len(ids)
            ids.append(v)
        self._src.append(i)
        self._dst.append(j)

    def add_edge_payload(self, pair) -> None:
        """Take one serialized ``[u, v]`` edge."""
        u, v = pair
        self.add_edge(u, v)

    def add_reverse_edge(self, u: str, v: str) -> None:
        """The same edge again, in the order predecessor lists must come out in.

        Only the freeze path uses this: see ``CompactGraph.from_edge_indices``
        for why a DiGraph's two adjacency dicts can disagree about order.
        """
        if self._rev_src is None:
            self._rev_src = array(_INT)
            self._rev_dst = array(_INT)
        index = self._index
        ids = self._ids
        i = index.get(u)
        if i is None:
            i = index[u] = len(ids)
            ids.append(u)
        j = index.get(v)
        if j is None:
            j = index[v] = len(ids)
            ids.append(v)
        self._rev_src.append(i)
        self._rev_dst.append(j)

    def build(self) -> tuple[CompactGraph, NodeStore]:
        graph = CompactGraph.from_edge_indices(
            self._ids, self._index, self._src, self._dst,
            self._rev_src, self._rev_dst)
        self._src = array(_INT)
        self._dst = array(_INT)
        self._rev_src = self._rev_dst = None
        self._store.finalize(graph._out_indptr, graph._in_indptr)
        return graph, self._store


def build_compact(node_items, edges, extra_nodes=(),
                  reverse_edges=None) -> tuple[CompactGraph, NodeStore]:
    """Compile ``(coord, node_dict)`` rows plus an edge list into the compact form.

    ``node_items`` must come in the order the model registered them and ``edges``
    in the order NetworkX would have inserted them — both orders are observable
    (node iteration order reaches ``find_cells``' result order; adjacency order
    reaches a citation's ``reached_via`` chain), so callers hand them over
    already correct rather than sorted here.

    Both arguments may be one-shot iterators that release each row as it is
    consumed, and the two are consumed in that order and never held: a load has
    to fit the parsed JSON payload AND the compact form in memory at once, and
    the payload is the larger of the two.

    An edge endpoint that is not among ``node_items`` becomes a graph node with no
    row, which is exactly what ``add_edge`` on an unknown node did: the DAG grew a
    node, ``model.nodes`` did not. ``extra_nodes`` is the same asymmetry stated up
    front — a graph node the caller knows has no row (there are none on any real
    workbook, because every ``add_node`` in ``compile_workbook`` is paired with a
    ``model.nodes[...] =``; it is here so a node cannot be lost silently).
    """
    builder = CompactBuilder()
    add_row = builder.add_row
    for coord, node in node_items:
        add_row(coord, node)
    add_graph_node = builder.add_graph_node
    for coord in extra_nodes:
        add_graph_node(coord)
    add_edge = builder.add_edge
    for u, v in edges:
        add_edge(u, v)
    if reverse_edges is not None:
        add_reverse_edge = builder.add_reverse_edge
        for u, v in reverse_edges:
            add_reverse_edge(u, v)
    return builder.build()
