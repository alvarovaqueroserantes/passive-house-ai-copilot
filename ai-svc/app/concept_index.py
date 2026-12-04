"""U5 — concept -> cell: letting the model navigate the graph semantically.

The failure this fixes: asked "what can I do to improve the score related to
shading or materials/components?", the model had no way to turn "shading"
into a coordinate — it guessed lever names from a closed 9-entry list, failed
seven times, and the turn died. :class:`ConceptIndex` answers a free-text
concept query with ranked cells/named-ranges, each carrying enough context
(label, designation, populated-ness, KPI reach) for the model — or a
downstream write-resolution tool — to act on.

Four text surfaces are indexed per candidate (see docs/phpp-graph.md):
  (a) the defined name itself (``U_Werte_Bauteil_5_Bezeichnung``)
  (b)+(c) the *designation* — the range's own cached string cell value(s),
      which is where PHPP's users actually type the thing a human would call
      it (``U-values!L92 == "Roof TBC"``); the name never does.
  (d) ``knowledge.labels`` (81,119 of them) — the adjacent-cell text PHPP's
      own layout puts next to a value cell.

THE RANKING RULE, and it is counter-intuitive: designation beats name. Proven
on the real file — ``U_Werte_Bauteil_5_Bezeichnung``'s NAME carries no "roof"
token in any language (``Bauteil`` means "component"), but its own cached
VALUE is the string ``"Roof TBC"``. A name-token / German-translation
approach resolves "roof" -> "Dach" and lands on nothing; matching the
designation surface finds it directly, language-agnostically, because the
user already typed the English word.

No embeddings (ruled out — see ``phpp_concepts.py`` docstring). Populated-ness
is a tie-break, never a filter: an empty candidate must never outrank a
populated one at EQUAL lexical score, but a strong lexical hit on an empty
cell still ranks above a weak/no hit on a populated one — deleting envelope
levers that happen to be unfilled inputs would be its own kind of wrong.
``reachable_kpis`` (from ``phpp_bridge``) is used the same way: a POSITIVE,
opt-in tie-break only, never a hard filter — the KPI cone contains zero
U-values cells (the assembly join is severed, a separate unit's problem), so
hard-filtering on reach would silently delete every envelope lever.
"""
from __future__ import annotations

import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Optional

from .phpp_concepts import expand_query, tokenize

# Surface weights: designation/cached-strings > label > name > domain. This
# ordering IS the ranking rule above, expressed as numbers.
#
# A named range whose OWN NAME ends in one of PHPP's "this cell's job is to
# hold a name" suffixes (``*_Bezeichnung`` / ``*_Name`` / ``*_Typ`` / German
# ``*_Beschreibung``) is exactly the surface the U5 ranking rule is about: the
# workbook is TELLING you this cell's value is the human-facing identity of
# an assembly/component, as opposed to an incidental text match inside a cost
# row or a 4,700-row component catalogue (both real, both in the top-15
# before this weight existed — see the measured report). It gets a materially
# higher designation weight so "Roof TBC" (one clean token) still outranks a
# two-token coincidental hit in an unrelated label.
_W_DESIGNATION = 6
_W_IDENTITY_DESIGNATION = 14
_W_LABEL = 3
_W_NAME = 2
_W_DOMAIN = 1

_IDENTITY_SUFFIXES = frozenset({"bezeichnung", "beschreibung", "name", "typ", "type"})

_MAX_RANGE_SCAN = 40   # cap per-named-range cell scan (large lookup tables exist)
_DEFAULT_LIMIT = 10
_HARD_LIMIT = 50
_REACH_SAMPLE = 3      # cells sampled per candidate for the opt-in reach check


@dataclass
class _Candidate:
    id: str
    kind: str                       # "named_range" | "cell"
    name: Optional[str]
    sheet: str
    coordinate: str                 # representative coordinate
    cells: list[str]
    domain: Optional[str]
    label: Optional[str]
    designation: Optional[str]
    value: Any
    formula: Optional[str]
    name_tokens: frozenset
    designation_tokens: frozenset
    label_tokens: frozenset
    domain_tokens: frozenset
    populated: bool
    is_identity: bool = False


class ConceptIndex:
    """Lexical concept -> cell/named-range resolver over one compiled workbook.

    Built from a ``KnowledgeModel``-like object (``.named_ranges``, ``.labels``)
    and, optionally, the compiled ``GraphModel`` (``.nodes``) — the graph is what
    supplies cached cell VALUES (the designation surface) and, opt-in, the
    ``reachable_kpis`` positive signal. Without a graph the index still builds
    (from names + labels only) but designation matching degrades to whatever
    string values the caller injects via labels.
    """

    def __init__(self, knowledge: Any, graph: Any = None):
        self.knowledge = knowledge
        self.graph = graph
        self._candidates: dict[str, _Candidate] = {}
        self._postings: dict[str, set[str]] = {}
        self.build_ms: float = 0.0

    # ── build ────────────────────────────────────────────────────────────
    def build(self) -> "ConceptIndex":
        t0 = time.perf_counter()
        nodes = getattr(self.graph, "nodes", None) or {}
        labels = getattr(self.knowledge, "labels", None) or {}
        named_ranges = getattr(self.knowledge, "named_ranges", None) or {}

        covered: set[str] = set()
        for name, nr in named_ranges.items():
            cand = self._named_range_candidate(name, nr, nodes, labels)
            self._add(cand)
            covered.update(cand.cells)

        for coord, label in labels.items():
            if coord in covered:
                continue
            self._add(self._cell_candidate(coord, label, nodes))

        self.build_ms = (time.perf_counter() - t0) * 1000
        return self

    def _named_range_candidate(self, name: str, nr: dict, nodes: dict,
                                labels: dict) -> _Candidate:
        sheet = nr.get("sheet") or ""
        cells = list(nr.get("cells") or [])
        scan = cells[:_MAX_RANGE_SCAN]
        designation_parts: list[str] = []
        label = None
        value = formula = None
        populated = False
        for i, cell in enumerate(scan):
            node = nodes.get(cell)
            if node is None:
                continue
            v = node.get("value")
            if isinstance(v, str) and v.strip():
                designation_parts.append(v.strip())
            if v not in (None, ""):
                populated = True
            if i == 0:
                value, formula = v, node.get("formula")
                label = labels.get(cell)
        coordinate = cells[0] if cells else f"{sheet}!?"
        designation = "; ".join(dict.fromkeys(designation_parts))[:300] or None
        name_tokens = frozenset(tokenize(name))
        is_identity = bool(name_tokens & _IDENTITY_SUFFIXES)
        return _Candidate(
            id=f"name:{name}", kind="named_range", name=name, sheet=sheet,
            coordinate=coordinate, cells=cells, domain=nr.get("domain"),
            label=label, designation=designation, value=value, formula=formula,
            name_tokens=name_tokens,
            designation_tokens=frozenset(tokenize(designation or "")),
            label_tokens=frozenset(tokenize(label or "")),
            domain_tokens=frozenset(tokenize(nr.get("domain") or "")),
            populated=populated,
            is_identity=is_identity,
        )

    def _cell_candidate(self, coord: str, label: str, nodes: dict) -> _Candidate:
        sheet = coord.split("!", 1)[0] if "!" in coord else ""
        node = nodes.get(coord) or {}
        value = node.get("value")
        designation = value if isinstance(value, str) and value.strip() else None
        return _Candidate(
            id=f"cell:{coord}", kind="cell", name=None, sheet=sheet,
            coordinate=coord, cells=[coord], domain=None,
            label=label, designation=designation, value=value,
            formula=node.get("formula"),
            name_tokens=frozenset(),
            designation_tokens=frozenset(tokenize(designation or "")),
            label_tokens=frozenset(tokenize(label or "")),
            domain_tokens=frozenset(),
            populated=value not in (None, ""),
        )

    def _add(self, cand: _Candidate) -> None:
        self._candidates[cand.id] = cand
        all_tokens = (cand.name_tokens | cand.designation_tokens
                      | cand.label_tokens | cand.domain_tokens)
        for tok in all_tokens:
            self._postings.setdefault(tok, set()).add(cand.id)

    @property
    def candidate_count(self) -> int:
        return len(self._candidates)

    # ── query ────────────────────────────────────────────────────────────
    def query(self, text: str, *, limit: int = _DEFAULT_LIMIT,
              compute_reach: bool = False) -> dict:
        """Rank candidates against ``text``. Never raises; an empty/unknown
        query returns an empty result list, never a fabricated match.

        ``compute_reach`` is opt-in and adds one ``phpp_bridge.reachable_kpis``
        BFS per returned row (bounded by ``limit``) — real cost on a
        589k-node graph, so it is NOT part of the default (<100ms) query
        path; callers that want the KPI-reach tie-break pay for it explicitly.
        """
        t0 = time.perf_counter()
        limit = max(1, min(int(limit or _DEFAULT_LIMIT), _HARD_LIMIT))
        base_tokens, expanded = expand_query(text)
        if not expanded:
            return {"query": text, "tokens": [], "results": [],
                    "candidate_count": 0, "query_ms": 0.0}

        candidate_ids: set[str] = set()
        for tok in expanded:
            candidate_ids |= self._postings.get(tok, set())

        scored: list[tuple[int, _Candidate, tuple[str, ...]]] = []
        for cid in candidate_ids:
            cand = self._candidates[cid]
            d = len(expanded & cand.designation_tokens)
            l = len(expanded & cand.label_tokens)
            n = len(expanded & cand.name_tokens)
            dom = len(expanded & cand.domain_tokens)
            w_designation = _W_IDENTITY_DESIGNATION if cand.is_identity else _W_DESIGNATION
            score = (d * w_designation + l * _W_LABEL
                     + n * _W_NAME + dom * _W_DOMAIN)
            if score <= 0:
                continue
            surfaces = tuple(s for s, hit in (
                ("designation", d), ("label", l), ("name", n), ("domain", dom)
            ) if hit)
            scored.append((score, cand, surfaces))

        # Primary: lexical score. Tie-breaks, in order:
        #  1. populated beats empty (never overrides a real lexical difference)
        #  2. FEWER cells beats more — a single-item identity field ("Roof
        #     TBC") is a more precise designation match than a 100-cell list
        #     range where the match came from one entry buried in a
        #     concatenation of many unrelated ones (thermal-bridge junction
        #     lists, variant-name columns); at equal token-overlap score the
        #     smaller, more specific candidate is the better answer.
        #  3. candidate id, so ties are reproducible across runs/hash seeds.
        scored.sort(key=lambda row: (row[0], row[1].populated,
                                      -len(row[1].cells), row[1].id),
                    reverse=True)
        # Reach is applied to the FULL candidate set, BEFORE truncation, and it
        # sorts ahead of the lexical score rather than breaking ties behind it.
        #
        # Both halves of that were wrong. Reach used to run after `[:limit]`, so it
        # could only reorder six rows already chosen lexically and could never
        # rescue a cell that lost on wording — locate_concept("airtightness")
        # returned three warning-text cells and never Ventilation!M23, the n50
        # lever, whose lexical score is 3 against a top of 21. A tie-break cannot
        # close a gap of 18; measured, an additive bonus only lifts M23 into the
        # top five at >= 18, at which point it is indistinguishable from sorting on
        # reach first. So it sorts on reach first.
        reach: dict[str, str] = {}
        if compute_reach and self.graph is not None:
            cone = self._kpi_cone()
            for _, cand, _s in scored:
                reach[cand.id] = self._reach(cand, cone)
            # A DIRECT hit on the candidate's own words outranks everything but
            # reach: a term the user typed, present verbatim in a label or defined
            # name, is the strongest signal this index has.
            #
            # HONEST LIMIT — this did NOT fix the case it was written for.
            # locate_concept("airtightness") still leads with "Interior drain pipes
            # pipes" and an exterior door while Verification!I43 "Pressurisation
            # test result n50" sits below them, and the workbook HAS a cell
            # labelled literally "Airtightness" (Verification!G43, found by
            # find_cells). Since none of the leaders shares a token with the query,
            # the key cannot be what is ordering them — the cause is upstream, in
            # which cells become candidates at all, and that is unverified. Kept
            # because it is right on its own terms and the queries that already
            # worked (shading, ventilation unit) still do.
            q_tokens = frozenset(tokenize(text))

            def _direct(cand) -> bool:
                return bool(q_tokens & (cand.label_tokens | cand.name_tokens
                                        | cand.designation_tokens))

            def _focus(cand) -> float:
                """How much of the candidate's own wording the query accounts for.

                A direct hit is not enough on its own: PHPP's Data and Check sheets
                are full of advisory sentences ("An excellent level of airtightness
                has been set"), and they contain the query word as surely as the
                cell labelled "Airtightness" does. Promoting direct matches without
                this put the prose first and the label third. Scoring the SHARE of
                the label the query covers separates a name from a paragraph.
                """
                own = cand.label_tokens | cand.name_tokens
                if not own or not q_tokens:
                    return 0.0
                shared = len(q_tokens & own)
                if not shared:
                    return 0.0
                # Both directions, multiplied. Precision alone ("what share of this
                # label did the query account for") crowns any one-word header:
                # "Thermal" scores 1.0 against "thermal bridge" and beats
                # "15-Thermal Bridges Ambient". Recall alone ("what share of the
                # query did this label cover") crowns long prose that happens to
                # contain every word. The product wants both.
                return (shared / len(own)) * (shared / len(q_tokens))

            # DIRECT MATCH OUTRANKS REACH, and that ordering was the bug.
            #
            # Reach-primary buried a verbatim hit: Verification!G43 is labelled
            # exactly "Airtightness", but a label cell feeds no KPI, so reach="no"
            # put it below every one of the 119,284 cells that sit in some cone —
            # including "Interior drain pipes pipes". Being somewhere in a KPI cone
            # is true of a fifth of the workbook and is therefore weak evidence;
            # the user's own word appearing verbatim in a label or defined name is
            # the strongest signal this index has. Reach still decides among
            # candidates that match equally, which is what it is good for.
            scored.sort(
                key=lambda row: (_direct(row[1]), round(_focus(row[1]), 2),
                                  reach.get(row[1].id) == "yes",
                                  row[0], row[1].populated,
                                  -len(row[1].cells), row[1].id),
                reverse=True,
            )
        top = scored[:limit]

        results = [{
            "coordinate": cand.coordinate,
            "sheet": cand.sheet,
            "cells": cand.cells if len(cand.cells) > 1 else [],
            "named_range": cand.name,
            "domain": cand.domain,
            "label": cand.label,
            "designation": cand.designation,
            "value": cand.value,
            "formula": cand.formula,
            "score": score,
            "matched_on": list(surfaces),
            "populated": cand.populated,
            "reaches_kpi": reach.get(cand.id, "unknown"),
        } for score, cand, surfaces in top]

        return {
            "query": text,
            "tokens": sorted(expanded),
            "results": results,
            "candidate_count": len(candidate_ids),
            "query_ms": (time.perf_counter() - t0) * 1000,
        }

    def _kpi_cone(self) -> set:
        """Every cell that can move any KPI, once per index.

        Replaces a per-candidate ``reachable_kpis`` BFS. That cost one graph walk
        per row and was therefore affordable only on a handful of rows, which is
        why the signal was applied after truncation. One membership-aware reverse
        cone over all KPIs costs ~1.2 s and turns the test into set membership, so
        it can be applied to every candidate.
        """
        cached = getattr(self, "_kpi_cone_cache", None)
        if cached is not None:
            return cached
        cone: set = set()
        try:
            from . import phpp_bridge as bridge
            cone = set(bridge.membership_reverse_cone(
                self.graph, list(bridge.kpi_names() or {}))["cone"])
        except Exception:  # noqa: BLE001 — no cone means no positive signal, not a crash
            cone = set()
        self._kpi_cone_cache = cone
        return cone

    def _reach(self, cand: _Candidate, cone: set | None = None) -> str:
        """Tri-state, positive-only reach signal. Never raises."""
        if cone is None:
            cone = self._kpi_cone()
        if not cone:
            return "unknown"
        cells = cand.cells[:_REACH_SAMPLE] or [cand.coordinate]
        return "yes" if any(c in cone for c in cells) else "no"


# ── module-level cache + the tool-facing entry point ────────────────────────
#
# One ConceptIndex per compiled knowledge model. The cheapest way to tie its
# lifetime to the knowledge model's own lifetime is to stash it AS an
# attribute of that object — it works whether ``knowledge`` is the brain's
# ``KnowledgeModel`` dataclass or the ``SimpleNamespace`` that
# ``phpp_brain._rehydrate_knowledge`` hands back after a store reload (a
# ``weakref.WeakKeyDictionary`` cannot hold a ``SimpleNamespace`` at all — it
# has no ``__weakref__`` slot). A small id-keyed LRU is the fallback for
# objects that refuse attribute assignment.

_MAX_FALLBACK_ENTRIES = 4
_fallback_cache: "OrderedDict[int, tuple[Any, ConceptIndex]]" = OrderedDict()
_cache_lock = threading.Lock()
_CACHE_ATTR = "_concept_index_cache"


def get_index(knowledge: Any, graph: Any = None) -> ConceptIndex:
    """Return the (cached, built) :class:`ConceptIndex` for ``knowledge``."""
    cached = getattr(knowledge, _CACHE_ATTR, None)
    if cached is not None:
        return cached

    with _cache_lock:
        entry = _fallback_cache.get(id(knowledge))
        if entry is not None and entry[0] is knowledge:
            _fallback_cache.move_to_end(id(knowledge))
            return entry[1]

    idx = ConceptIndex(knowledge, graph).build()
    try:
        setattr(knowledge, _CACHE_ATTR, idx)
        return idx
    except (AttributeError, TypeError):
        pass  # e.g. a __slots__ object — fall back to the bounded id cache

    with _cache_lock:
        _fallback_cache[id(knowledge)] = (knowledge, idx)
        _fallback_cache.move_to_end(id(knowledge))
        while len(_fallback_cache) > _MAX_FALLBACK_ENTRIES:
            _fallback_cache.popitem(last=False)
    return idx


def locate_concept(session: Any, query: str, *, limit: int = 10,
                    compute_reach: bool = False) -> dict:
    """The ``locate_concept`` tool's Python API.

    ``session`` is a ``phpp_brain.BrainSession`` (or any object exposing
    ``.knowledge`` / ``.graph``). Turns free text ("shading", "what can I do
    about the roof insulation") into ranked candidate cells. Returns a
    structured "not found" (``results: []``), never a fabricated coordinate,
    when nothing in the workbook matches.
    """
    knowledge = getattr(session, "knowledge", None)
    if knowledge is None:
        return {"error": "no knowledge model on this session", "results": []}
    graph = getattr(session, "graph", None)
    index = get_index(knowledge, graph)
    return index.query(query, limit=limit, compute_reach=compute_reach)
