"""Phase 1: OpenXML ingestion + formula dependency-graph compilation.

Reads the PHPP workbook (formulas preserved), extracts cell->cell references
with `openpyxl.formula.Tokenizer` (resolving named ranges and expanding ranges),
builds a NetworkX DAG, and classifies every cell into the three-tier taxonomy
(LAW 2 / docs Phase 1 & 2).

NOTE (2026-08-27): this line used to point at a document named
EXTRACTION-ARCHITECTURE.md under docs/. It has never existed in this
repository's history on any branch - it came across with the phpp-graph
sub-project and its companion docs did not. The pointer is removed rather than
left dangling; the taxonomy it described is implemented below and in
docs/phpp-graph.md.
"""
from __future__ import annotations

import gzip
import json
import re
from pathlib import Path

import networkx as nx

from .compact_graph import CompactBuilder, CompactGraph, build_compact
from .config import KPI_MAP, TAXONOMY_COLORS, Taxonomy, WORKBOOK_REFERENCE
from .formula_parse import analyze_formula, build_name_map, extract_references

# Canonical node id pattern (used for single-cell named-range reverse mapping)
_SHEET_RE = re.compile(r"^(?:'([^']+)'|([^!]+))!(.+)$")


class GraphModel:
    """Compiled dependency graph + taxonomy over the whole workbook.

    It has two lives. While it is being BUILT (``compile_workbook``) ``graph`` is a
    plain ``nx.DiGraph`` and ``nodes`` a plain dict, because building wants
    mutation. From :meth:`freeze` onward — which every compile ends with and every
    :meth:`load` produces directly — ``graph`` is a
    :class:`~phpp.compact_graph.CompactGraph` and ``nodes`` a
    :class:`~phpp.compact_graph.NodeStore`, and the DiGraph is gone.

    Measured on 2026-08-24 with the real workbook: one loaded model was 1,752 MB
    resident in the dict form and is 273 MB in this one — the same 592,804 nodes
    and 1,422,635 edges, the same traversals, the same lookups, the same answers.
    The full before/after is in ``compact_graph``'s module docstring.
    """

    def __init__(self):
        self.graph = nx.DiGraph()
        self.nodes: dict[str, dict] = {}       # coordinate -> node metadata
        self.sheets: dict[str, dict] = {}      # sheet -> summary
        self.named_ranges: dict[str, str] = {}
        self.sheet_names: list[str] = []
        self.validation: dict = {}             # completeness summary (set at compile)

    # -- compaction --------------------------------------------------------
    @property
    def is_compact(self) -> bool:
        return isinstance(self.graph, CompactGraph)

    def freeze(self) -> "GraphModel":
        """Swap the DiGraph + node dicts for the compact form, in place.

        Called at the end of ``compile_workbook`` rather than left to the caller:
        the peak is the compile, but what stays resident for the life of a
        ``BrainSession`` is this, and a session that compiled its own workbook was
        paying the dict form's 1.6 GB just as surely as one that loaded it.

        The node order handed to the compaction is ``self.nodes``' — which is also
        ``self.graph``'s, because ``compile_workbook`` registers a coordinate in
        both at the same moment. That equality is what lets one id list serve the
        graph and the store; ``extra_nodes`` catches any graph node that has no
        row anyway, so nothing can be dropped silently.

        ``in_edges()`` is passed alongside ``edges()`` and is not redundant: a
        DiGraph built edge by edge orders ``_pred[v]`` by insertion, and reading
        it back through ``edges()`` (grouped by source) would re-order every
        predecessor list. Traversals read that order — in
        ``forward_cone_membership`` the first predecessor to reach a node wins the
        ``reached_via`` chain a citation reports — so it is taken from the dict
        that actually holds it.
        """
        if self.is_compact:
            return self
        nx_graph = self.graph
        rows = self.nodes
        graph, store = build_compact(
            ((coord, rows.pop(coord)) for coord in list(rows)),
            nx_graph.edges(),
            extra_nodes=nx_graph.nodes,
            reverse_edges=nx_graph.in_edges(),
        )
        self.graph = graph
        self.nodes = store
        return self

    # -- summary -----------------------------------------------------------
    @property
    def node_count(self) -> int:
        return self.graph.number_of_nodes()

    @property
    def edge_count(self) -> int:
        return self.graph.number_of_edges()

    def taxonomy_summary(self) -> dict[str, int]:
        counts = {Taxonomy.LEAF_INPUT: 0, Taxonomy.INTERMEDIATE: 0, Taxonomy.TARGET_KPI: 0}
        for n in self.nodes.values():
            counts[n["taxonomy"]] = counts.get(n["taxonomy"], 0) + 1
        return counts

    # -- serialization -----------------------------------------------------
    def to_payload(self) -> dict:
        """Serialised model: nodes, edges, sheets, validation and defined names.

        NOT only the web UI's payload, despite what this docstring used to say —
        ``save()`` writes it to the disk cache too, and that dual use is why
        ``named_ranges`` went missing for so long. The UI does not need the names,
        so nobody added them; the cache inherited the omission silently, and every
        reloaded model came back with 0 defined names where the live extract has
        2,212. Anything resolving a table BY NAME —
        ``INDEX(Komponenten_User_Waermerueckgewinnungsgeraet, ...)`` — was
        unresolvable from cache, which degrades the join evaluator without
        erroring anywhere.
        """
        nodes = [
            {
                "id": coord,
                "sheet": m["sheet"],
                "cell": m["cell"],
                "value": m["value"],
                "formula": m["formula"],
                "taxonomy": m["taxonomy"],
                "category": m["category"],
                "in_degree": m["in_degree"],
                "out_degree": m["out_degree"],
                "named_range": m.get("named_range"),
            }
            for coord, m in self.nodes.items()
        ]
        edges = [[u, v] for u, v in self.graph.edges()]
        return {"nodes": nodes, "edges": edges, "sheets": self.sheets,
                "validation": self.validation,
                "named_ranges": self.named_ranges}

    def save(self, path: Path) -> None:
        # Atomic write: dump to a temp file, then rename, so a failure mid-write
        # never corrupts an existing cache.
        import os
        tmp = path.with_name(path.name + ".tmp")
        with gzip.open(tmp, "wt", encoding="utf-8") as f:
            json.dump(self.to_payload(), f)
        os.replace(tmp, path)

    @classmethod
    def load(cls, path: Path) -> "GraphModel":
        """Rehydrate a saved model straight into the compact form.

        The on-disk format is untouched — same gzip JSON, same keys, same order —
        so every cache written before this still loads. What changed is that no
        ``nx.DiGraph`` is ever built, and the payload is never held whole.

        That second half is not a refinement, it is most of the saving. Measured
        on the real workbook: parsing the 198 MB of JSON with ``json.load`` and
        then compacting it leaves the process at **1,124 MB** of RSS even though
        only 179 MB is retained — the freed node dicts cannot be returned to the
        OS because the strings that survive them are scattered through the same
        pymalloc arenas. Reading it through a sliding window instead, so a row is
        decoded, consumed and released before the next is read, ends at **273 MB**
        for the same graph and the same load time.

        ``json.load`` is still here as the fallback: the streaming reader is a
        memory optimisation, never a new definition of what a valid cache is.
        """
        model = cls()
        try:
            builder = CompactBuilder()
            with gzip.open(path, "rt", encoding="utf-8") as f:
                rest, streamed = _stream_payload(
                    f, {"nodes": builder.add_node_payload,
                        "edges": builder.add_edge_payload})
            if "sheets" not in rest or streamed != {"nodes", "edges"}:
                raise ValueError("payload is not a saved GraphModel")
            graph, nodes = builder.build()
        except Exception:  # noqa: BLE001 — any shape the window reader does not
            # recognise (a different key order, a payload written by something
            # else) is parsed the plain way instead of refused.
            with gzip.open(path, "rt", encoding="utf-8") as f:
                rest = json.load(f)
            raw_nodes = rest.pop("nodes")
            raw_edges = rest.pop("edges")
            graph, nodes = build_compact(_drain_nodes(raw_nodes),
                                         _drain_edges(raw_edges))
        model.graph = graph
        model.nodes = nodes
        model.sheets = rest["sheets"]
        model.sheet_names = list(rest["sheets"].keys())
        model.validation = rest.get("validation", {})
        # ``.get`` with a default, not ``[...]``: a cache written before this key
        # existed must still load, just without names — the same degraded state it
        # already had, rather than a crash on every stale cache file.
        model.named_ranges = rest.get("named_ranges", {}) or {}
        return model


_JSON_WS = " \t\n\r"
_JSON_DECODER = json.JSONDecoder()


class _PayloadWindow:
    """A sliding window over a text stream, big enough to decode one JSON value.

    ``json.load`` builds the whole payload before anything can consume it; on the
    real workbook that is 198 MB of text becoming ~950 MB of dicts, lists and
    strings, and the arenas it churns are what leaves a process at 1,124 MB RSS
    holding 179 MB of graph. This reads a megabyte at a time and drops what has
    been consumed, so the payload is never resident.
    """

    __slots__ = ("_fh", "_chunk", "buf", "pos", "eof")

    def __init__(self, fh, chunk: int = 1 << 20):
        self._fh = fh
        self._chunk = chunk
        self.buf = ""
        self.pos = 0
        self.eof = False

    def _fill(self) -> bool:
        """Pull the next chunk in, discarding everything already consumed."""
        if self.eof:
            return False
        data = self._fh.read(self._chunk)
        if not data:
            self.eof = True
            return False
        self.buf = (self.buf[self.pos:] + data) if self.pos else (self.buf + data)
        self.pos = 0
        return True

    def peek(self) -> str:
        """The next non-whitespace character, without consuming it."""
        while True:
            buf = self.buf
            pos = self.pos
            end = len(buf)
            while pos < end and buf[pos] in _JSON_WS:
                pos += 1
            self.pos = pos
            if pos < end:
                return buf[pos]
            if not self._fill():
                raise ValueError("payload ended mid-value")

    def take(self) -> str:
        """Consume and return the next non-whitespace character."""
        char = self.peek()
        self.pos += 1
        return char

    def value(self):
        """Decode the next JSON value with the real decoder, refilling as needed."""
        self.peek()
        while True:
            try:
                obj, end = _JSON_DECODER.raw_decode(self.buf, self.pos)
            except ValueError:
                # Could be a truncated value at the window's edge or a genuinely
                # broken payload; refilling tells the two apart, and at EOF the
                # decoder's own error is the right one to raise.
                if self._fill():
                    continue
                raise
            if end >= len(self.buf) and not self.eof:
                # A number or a bare token that runs to the edge may still have
                # more digits coming; only EOF proves it ended.
                self._fill()
                continue
            self.pos = end
            return obj


def _stream_payload(fh, array_handlers: dict) -> tuple[dict, set]:
    """Parse one top-level JSON object, streaming the named arrays element-wise.

    Returns ``(other_members, streamed_keys)``: everything that was not streamed
    (``sheets``, ``validation``, ``named_ranges`` — kilobytes) plus the names of
    the arrays that were, so the caller can tell a saved GraphModel from some
    other object that happens to parse.
    """
    window = _PayloadWindow(fh)
    if window.take() != "{":
        raise ValueError("payload is not a JSON object")
    rest: dict = {}
    streamed: set = set()
    if window.peek() == "}":
        window.pos += 1
        return rest, streamed
    while True:
        key = window.value()
        if not isinstance(key, str):
            raise ValueError("payload has a non-string member name")
        if window.take() != ":":
            raise ValueError("payload member has no ':'")
        handler = array_handlers.get(key)
        if handler is not None and window.peek() == "[":
            window.pos += 1
            streamed.add(key)
            if window.peek() == "]":
                window.pos += 1
            else:
                while True:
                    handler(window.value())
                    char = window.take()
                    if char == "]":
                        break
                    if char != ",":
                        raise ValueError("payload array has no ',' or ']'")
        else:
            rest[key] = window.value()
        char = window.take()
        if char == "}":
            break
        if char != ",":
            raise ValueError("payload object has no ',' or '}'")
    # Nothing may follow the object. ``json.load`` refuses trailing content, and
    # a truncated cache that happens to open with a complete object must not load
    # as though it were whole — ``peek`` raising at EOF IS the clean ending.
    try:
        window.peek()
    except ValueError:
        return rest, streamed
    raise ValueError("payload has trailing content")


def _drain_nodes(rows: list):
    """Yield ``(coord, node)`` and let go of each row as it is consumed.

    A 13.5 MB cache parses into ~600 MB of node dicts. Holding that list while the
    columns are being filled from it doubles the peak for no reason, so the slot is
    cleared the moment its row is handed over.
    """
    for i in range(len(rows)):
        node = rows[i]
        rows[i] = None
        yield node["id"], node


def _drain_edges(pairs: list):
    """Yield ``(u, v)`` and let go of each pair as it is consumed."""
    for i in range(len(pairs)):
        u, v = pairs[i]
        pairs[i] = None
        yield u, v


def _classify(has_formula: bool, in_deg: int, out_deg: int, is_kpi: bool) -> tuple[str, str]:
    """Return (taxonomy, category) for a cell."""
    if is_kpi:
        return Taxonomy.TARGET_KPI, Taxonomy.CATEGORY_C
    if has_formula or in_deg > 0:
        # Formula cell -> read-only equational cell
        if out_deg == 0:
            return Taxonomy.TARGET_KPI, Taxonomy.CATEGORY_C
        return Taxonomy.INTERMEDIATE, Taxonomy.CATEGORY_C
    # Leaf input (no formula, nothing depends on it)
    return Taxonomy.LEAF_INPUT, Taxonomy.CATEGORY_A


def _formula_text(value) -> str | None:
    """The formula string for a cell, whatever shape openpyxl hands it back in.

    openpyxl returns a plain ``str`` for an ordinary formula but an
    ``ArrayFormula`` object for an array-entered one, and the old test was
    ``isinstance(v, str) and v.startswith("=")``.  So every array formula failed it:
    the cell was filed as a LEAF_INPUT with ``formula: None`` and the edge pass
    skipped it entirely.  1,993 cells on the real workbook, and they are not
    incidental — ``Verification!AN8`` is ``SUM(IF(Areas!AD41:AD140="x")...)`` and
    ``Overview!DN1023`` is an ``INDEX(...MATCH(...COUNTIF(...)))``.  Those are the
    very assembly-to-envelope joins the platform had been reporting as unreachable:
    not unparseable, discarded.

    ``ArrayFormula.text`` is the formula; ``.ref`` is the range it spills across and
    is deliberately ignored here — the dependency is the same for every cell in the
    spill, and the node pass has already registered them individually.
    """
    if isinstance(value, str):
        return value if value.startswith("=") else None
    text = getattr(value, "text", None)          # openpyxl ArrayFormula
    if isinstance(text, str) and text.startswith("="):
        return text
    return None


def compile_workbook(
    path: Path = WORKBOOK_REFERENCE,
    data_only_path: Path | None = None,
    limit_sheets: int | None = None,
) -> GraphModel:
    """Compile a workbook into a GraphModel.

    `path` is read with data_only=False (formulas); `data_only_path` (if given)
    is read with data_only=True to populate cached values.
    """
    import openpyxl

    model = GraphModel()

    wb = openpyxl.load_workbook(path, data_only=False, read_only=True)
    sheet_names = wb.sheetnames
    model.sheet_names = sheet_names
    name_set = set(sheet_names)
    if limit_sheets:
        sheet_names = sheet_names[:limit_sheets]

    # Named ranges + resolution map (name -> canonical cells / range node)
    for name, defn in wb.defined_names.items():
        model.named_ranges[name] = defn.attr_text if hasattr(defn, "attr_text") else str(defn)
    name_map = build_name_map(wb.defined_names, name_set)

    def _cell_coord(c) -> str | None:
        return getattr(c, "coordinate", None)

    # Cached values (optional second pass)
    cached: dict[str, object] = {}
    if data_only_path is not None:
        wbv = openpyxl.load_workbook(data_only_path, data_only=True, read_only=True)
        for s in sheet_names:
            ws = wbv[s]
            for row in ws.iter_rows():
                for c in row:
                    coord = _cell_coord(c)
                    if coord is not None and c.value is not None and c.value != "":
                        cached[f"{s}!{coord}"] = c.value
        wbv.close()

    # KPI target coordinates (for TARGET_KPI classification)
    kpi_coords = {cfg["coordinate"] for cfg in KPI_MAP.values()}

    # First pass: register non-empty cells as nodes + capture formulas
    for s in sheet_names:
        ws = wb[s]
        sheet_nodes = 0
        for row in ws.iter_rows():
            for c in row:
                coord = _cell_coord(c)
                if coord is None:
                    continue  # EmptyCell marker (read-only mode gap)
                v = c.value
                if v is None or v == "":
                    continue
                formula = _formula_text(v)
                value = cached.get(f"{s}!{coord}", None if formula is not None else v)
                model.nodes[f"{s}!{coord}"] = {
                    "id": f"{s}!{coord}",
                    "sheet": s,
                    "cell": coord,
                    "value": _jsonable(value),
                    "formula": formula,
                    "taxonomy": Taxonomy.LEAF_INPUT,
                    "category": Taxonomy.CATEGORY_A,
                    "in_degree": 0,
                    "out_degree": 0,
                    "named_range": None,
                }
                model.graph.add_node(f"{s}!{coord}")
                sheet_nodes += 1
        model.sheets[s] = {"nodes": sheet_nodes}

    wb.close()

    # Second pass: extract references + build edges. Empty-but-referenced
    # cells become leaf input nodes (Category A mandatory inputs).
    unresolved_names: set[str] = set()
    crashed_cells: list[str] = []
    wb2 = openpyxl.load_workbook(path, data_only=False, read_only=True)
    for s in sheet_names:
        ws = wb2[s]
        for row in ws.iter_rows():
            for c in row:
                coord = _cell_coord(c)
                if coord is None:
                    continue
                v = _formula_text(c.value)
                if v is None:
                    continue
                res = analyze_formula(v, s, name_set, name_map)
                deps = res["deps"]
                unresolved_names.update(res["unresolved"])
                if res["crashed"]:
                    crashed_cells.append(f"{s}!{coord}")
                key = f"{s}!{coord}"
                if key not in model.nodes:
                    model.nodes[key] = {
                        "id": key, "sheet": s, "cell": coord, "value": None, "formula": v,
                        "taxonomy": Taxonomy.LEAF_INPUT, "category": Taxonomy.CATEGORY_A,
                        "in_degree": 0, "out_degree": 0, "named_range": None,
                    }
                    model.graph.add_node(key)
                model.nodes[key]["formula"] = v
                for dep in deps:
                    if dep == key:
                        continue
                    if dep not in model.nodes:
                        sheet_d, cell_d = dep.rsplit("!", 1)
                        model.nodes[dep] = {
                            "id": dep, "sheet": sheet_d, "cell": cell_d, "value": None,
                            "formula": None, "taxonomy": Taxonomy.LEAF_INPUT,
                            "category": Taxonomy.CATEGORY_A, "in_degree": 0,
                            "out_degree": 0, "named_range": None,
                        }
                        model.graph.add_node(dep)
                    model.graph.add_edge(dep, key)
    wb2.close()

    # Reverse-map named ranges (single-cell) onto nodes for KPI labelling
    for name, ref in model.named_ranges.items():
        cell = _single_cell_range(ref)
        if cell:
            model.named_ranges[name] = cell
            if cell in model.nodes:
                model.nodes[cell]["named_range"] = name

    # Classify
    for coord, node in model.nodes.items():
        in_deg = model.graph.in_degree(coord)
        out_deg = model.graph.out_degree(coord)
        node["in_degree"] = in_deg
        node["out_degree"] = out_deg
        is_kpi = coord in kpi_coords
        tax, cat = _classify(node["formula"] is not None, in_deg, out_deg, is_kpi)
        node["taxonomy"] = tax
        node["category"] = cat
        # Refine leaf inputs: non-empty value -> Category B (has a default)
        if node["formula"] is None and in_deg == 0:
            if node["value"] is not None:
                node["category"] = Taxonomy.CATEGORY_B
            else:
                node["category"] = Taxonomy.CATEGORY_A

    # Completeness summary (for the "what's broken in this file" signal).
    model.validation = {
        "unresolved": len(unresolved_names),
        "crashed": len(crashed_cells),
        "unresolved_names": sorted(unresolved_names),
        "crashed_cells": crashed_cells,
    }
    # The build is over; nothing mutates a compiled model again (analysis.py's
    # caches are keyed on the node count and say so). Freezing here means a
    # session that compiled its own workbook costs the same as one that loaded a
    # cache, rather than carrying the 1.6 GB dict form for its whole life.
    return model.freeze()


def _single_cell_range(ref: str) -> str | None:
    """If a named-range attr_text is a single cell, return its canonical id."""
    ref = ref.strip()
    m = _SHEET_RE.match(ref)
    if not m:
        return None
    sheet = (m.group(1) or m.group(2)).strip()
    coord = m.group(3).upper().replace("$", "")
    if ":" in coord:  # range, not single cell
        return None
    if re.fullmatch(r"[A-Z]{1,3}[0-9]+", coord):
        return f"{sheet}!{coord}"
    return None


def _jsonable(v):
    """Coerce openpyxl values to JSON-safe primitives."""
    if v is None:
        return None
    if isinstance(v, (str, int, float, bool)):
        return v
    return str(v)


def subgraph_for_sheet(model: GraphModel, sheet: str, depth: int = 1,
                       max_nodes: int | None = None) -> dict:
    """Extract a sheet sub-graph with `depth`-degree foreign neighbours.

    When `max_nodes` is set, the result is bounded to the highest-degree
    (most-connected) cells so the returned sub-graph stays meaningful for
    visualisation rather than an arbitrary slice.
    """
    # One field of every row, so it reads the ``sheet`` column rather than
    # assembling 592,804 ten-key rows to compare one key of each — the same
    # defect ``analysis.sheet_meta_graph`` had, measured there at 2.32 s.
    column = getattr(model.nodes, "column", None)
    if column is not None:
        ids = model.nodes.node_ids()
        target = [ids[i] for i, s in enumerate(column("sheet")) if s == sheet]
    else:
        target = [c for c in model.nodes if model.nodes[c]["sheet"] == sheet]
    selected = set(target)
    frontier = set(target)
    for _ in range(depth):
        nxt = set()
        for n in frontier:
            nxt.update(model.graph.predecessors(n))
            nxt.update(model.graph.successors(n))
        nxt -= selected
        selected |= nxt
        frontier = nxt

    total = len(selected)
    nodes = [(c, model.nodes[c]) for c in selected]  # (coord, node)
    if max_nodes and len(nodes) > max_nodes:
        nodes.sort(key=lambda cn: (cn[1]["in_degree"] + cn[1]["out_degree"]), reverse=True)
        nodes = nodes[:max_nodes]

    ids = {c for c, _ in nodes}  # coord is the node id, independent of dict shape
    edges: list[list[str]] = []
    for nid in ids:
        for pred in model.graph.predecessors(nid):
            if pred in ids:
                edges.append([pred, nid])

    for c, n in nodes:
        n.setdefault("id", c)  # guarantee every node dict carries its id
    return {"sheet": sheet, "nodes": [n for _, n in nodes],
            "edges": edges, "total_nodes": total}
