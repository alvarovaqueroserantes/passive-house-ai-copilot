"""Output contracts for the KNOWLEDGE group — the tools that are not the file.

``search_knowledge``, ``lookup_reference_data``, ``locate_concept``, ``remember``,
``export_answer``.

**The two-brain rule is what these renders exist to hold.** ``search_knowledge``
and ``lookup_reference_data`` are Brain B — the BODYE corpus and the BODYE datasets.
``locate_concept`` is Brain A — cells of the uploaded workbook. Neither can answer
for the other, and CLAUDE.md's guardrail is specific about the direction that
costs money: *a limit printed by a file tool is never a source for that limit;
only the corpus can cite the standard.* So every render here names its lane in its
first line. One clause per call is the whole price.

**Why source and licence ride with every passage, and never behind it.** The
corpus contains Platform prose about BODYE as well as BODYE's own words, and
``toolkit.search_knowledge`` records the measurement: one generated summary of the
certification criteria was ranking *second* for EnerPHit queries, above the real
131-page PDF. A passage whose attribution has been dropped is indistinguishable
from the standard. The ``authority`` warning an ``platform-generated-summary`` carries
is therefore emitted BEFORE its own text, not after it, so a cut that takes the
text cannot take the warning that the text is not the standard.

**Why the grounding note is emitted before the passages.** ``rag.classify`` is a
deterministic relevance gate, and the numbers behind it are measured on this
corpus: on-topic queries score +0.6..+4.5, off-topic -2.4..-9.3. Retrieval always
returns *k* passages — it has no notion of "nothing here" — so on a ``weak`` verdict
the model is looking at six real BODYE passages that do not answer the question. The
note is the only thing in the payload that says so. It is worth more than any
passage under it, so it goes above all of them: a render is front-loaded because
the byte backstop cuts from the end.

**The framing is Wave 1's and is neither added nor removed here.**
``brain._frame_untrusted_payload`` wraps ``passages[].text`` in
``_untrusted_block`` before the payload is budgeted, and ``brain._escape_untrusted``
has exactly one caller by design. These renders emit ``text`` byte for byte, so a
frame already on the value survives and no second frame is minted. Two consequences
worth stating rather than discovering:

* the framing must be applied to ``value`` BEFORE ``render`` is called, exactly as
  ``_tool_message`` applies it before ``_fit`` today. A render is handed a payload,
  not asked to secure one;
* the byte backstop must not cut inside a passage. ``_fit``/``_fit_list`` shed whole
  elements precisely so a frame is "kept intact or dropped intact", and a
  character-count cut across a rendered string does not inherit that property.
  ``test_tool_specs_knowledge.py`` pins that this render leaves every frame balanced;
  keeping it balanced through the backstop belongs to the wiring.

Measured cost of that defence, recorded in ``brain.py`` (2026-08-28): on ~950-char
corpus passages under ``search_knowledge``'s 6,000-char cap, five survive unframed
and four framed.

**What a cut result says, and which of these five may say it (Wave 2 / T2).** A
render is authored before ``brain._fit_text`` runs, so no string inside it can state
both how many rows the producer had and how many survived the cutter. The fact
travels beside the render instead, as the ``ToolSpec.continuation`` descriptor
``brain._tool_message`` allocates under its own payload key. Three of these five
declare one, and the deciding question is never "does the tool return a list" but
*did anything count the rest*:

* ``lookup_reference_data`` is the only tool in this group that can carry a TRUE
  total, and only on ``buildings``: ``data.Store.search_buildings`` filters the
  whole corpus, takes ``total = len(rows)`` and pages **afterwards**, so the number
  is the store's own count and ``toolkit`` passes it through as ``matched``.
  ``search_components`` and ``search_climate`` instead ``break`` out of their scan
  the moment ``len(out) >= limit`` and never reach — let alone count — the rest, so
  those two get ``total: None``. A page size wearing the name of a total is the
  defect this contract was written against (``harness/graph_tools.py:323``).
* ``locate_concept`` builds the FULL scored candidate set, sorts it, and only then
  slices ``scored[:limit]``. So a result SHORTER than the limit **is** the whole
  set: ``basis: "complete"``, ``total == shown``, and the model is spared a second
  call it would otherwise have to guess at. At the limit the payload carries no
  count of what was dropped, so ``total`` is ``None`` there.
* ``search_knowledge``'s total is ``None`` on every path and always will be. It is
  a similarity search: ``rag.search`` over-fetches ``RAG_CANDIDATES`` (30) chunks,
  reranks them and returns ``rows[:k]``, and "how many of 5,562 chunks answer this
  question" is not a quantity anything in the pipeline computes. What IS true and
  actionable is that ``k`` cut the list, and that ``k`` is one of the three
  arguments this tool advertises.
* ``remember`` and ``export_answer`` declare **no continuation at all**, and that is
  the answer rather than a gap — each says why in its own section.

**``early_stopped`` appears nowhere in this module, and that is a measurement rather
than an omission.** The basis requires a ``scanned`` count — "I stopped" without
"after how much" is not a measurement — and a continuation is PURE over
``(args, value)``: no payload in this group carries a scan count, so no continuation
here can honestly produce one. ``search_components`` genuinely does stop mid-scan,
and the descriptor it gets says ``capped_by_limit`` with ``total: None``, which makes
exactly the two claims that are true of it — the limit is why the list is this long,
and nobody counted the remainder — and no third one.

**The two-brain rule decides what an EMPTY result may claim.** ``locate_concept``
with no hits says ``complete`` / ``total: 0``: the index scored every candidate in
this workbook and none matched, which is a fact about the file, and the file is
Brain A's to speak for. ``search_knowledge`` with no passages says **nothing at
all**, because ``rag.classify`` returns ``level: "none"`` when the corpus matched
nothing and ``level: "unavailable"`` when the store could not be searched — one
descriptor reading ``total: 0`` cannot tell those apart, while the ``note`` under it
can. CLAUDE.md is explicit about the direction that costs money: an absent corpus is
a degraded service, **not** evidence that the standard is silent.

**No ``presentation_meta`` in this group, deliberately.** The plan's W3.2 rules that
"a tool with no ``presentation_meta`` yields ``card: "generic"`` — and that is a
correct card, not a gap". The card vocabulary is Wave 3's to mint; five parallel
groups each inventing one now is how a vocabulary ends up with five spellings.

**No ``timeout_s`` in this group, deliberately.** It is consumed in Wave 4 and it is
a measurement, not a preference. Nothing in this tree has timed these five calls, and
CLAUDE.md's rule is that a number written down describes something someone ran. Wave 4
measures them; guessing now would put a fabricated budget where a measured one belongs.
"""
from __future__ import annotations

import json
from typing import Any

from .. import tool_schemas
from ..tool_spec import (ToolSpec, ToolSpecError, number_text, page_shed_count,
                         register)

__all__ = ["SEARCH_KNOWLEDGE", "LOOKUP_REFERENCE_DATA", "LOCATE_CONCEPT",
           "REMEMBER", "EXPORT_ANSWER", "MAX_CELLS_LISTED",
           "SEARCH_K_DEFAULT", "SEARCH_K_MAX",
           "LOOKUP_LIMIT_DEFAULT", "LOOKUP_LIMIT_MAX",
           "LOCATE_LIMIT_DEFAULT", "LOCATE_LIMIT_MAX"]


def _parameters(name: str) -> dict:
    """The tool's EXISTING input schema, by reference and unmodified.

    Read out of ``tool_schemas.TOOLS`` rather than copied: ``parameters`` goes
    verbatim onto the wire to an OpenAI-compatible endpoint, and a copy is a second
    place for it to drift. A missing name raises at import time, so renaming a tool
    without its spec is red in the fast suite instead of a quiet hole.
    """
    for tool in tool_schemas.TOOLS:
        fn = tool.get("function") or {}
        if fn.get("name") == name:
            return fn["parameters"]
    raise ToolSpecError(f"tool_specs.knowledge: no tool named {name!r} in "
                        "tool_schemas.TOOLS — the spec and the tool surface disagree")


# ── putting one payload value on the page ─────────────────────────────────────

def _scalar(value: Any) -> str:
    """One payload value as text. Numbers go through :func:`number_text`.

    The house rule is that a render may re-order and omit and may NEVER compute,
    round or reformat a figure the engine produced. ``number_text`` is the only
    sanctioned way to write one down; ``str(0.30000000000000004)`` would keep its
    tail too, but ``f"{x:g}"`` — the shape ``toolkit._consistency_line`` uses for
    *prose it authors* — would not, and that is the difference this function exists
    to make impossible to get wrong by accident.

    A container falls back to ``json.dumps``, which serialises a float through
    ``float.__repr__`` and therefore round-trips exactly as ``number_text`` does.
    ``default=str`` mirrors ``brain._dump``, so an exotic value degrades the same
    way here as it does on the wire.
    """
    if value is None:
        return "null"
    if isinstance(value, bool):
        # Before the int branch: Python's bool is an int subclass, and "1" where a
        # payload said `populated: true` is a different claim.
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return number_text(value)
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, default=str)


# ── the continuation descriptor: the parts all three share ────────────────────
#
# Each of the three clamps below MIRRORS an expression in `app/toolkit.py`, and a
# mirror is a second place for a number to live. That is accepted here for one
# reason and closed by one test: a continuation is pure over `(args, value)`, so the
# only way it can know whether the limit bit is to apply the same clamp the executor
# applied — the payload carries the rows, never the limit that produced them. The
# executor is the source of truth, this is the copy, and
# `test_tool_specs_knowledge.py` reads `toolkit`'s own source and fails if the two
# ever disagree. Asking `toolkit` for a shared helper instead would be the better
# shape and is another agent's file this wave.

#: ``toolkit.search_knowledge``: ``k = max(1, min(int(args.get("k") or 6), 12))``.
SEARCH_K_DEFAULT, SEARCH_K_MAX = 6, 12

#: ``toolkit.lookup_reference_data``:
#: ``limit = max(1, min(int(args.get("limit") or _MAX_ROWS), 50))``, ``_MAX_ROWS`` 25.
LOOKUP_LIMIT_DEFAULT, LOOKUP_LIMIT_MAX = 25, 50

#: ``toolkit.locate_concept``: ``limit = max(1, min(int(args.get("limit") or 10), 25))``.
LOCATE_LIMIT_DEFAULT, LOCATE_LIMIT_MAX = 10, 25


def _effective(args: Any, name: str, default: int, maximum: int) -> int:
    """What the executor's clamp made of ``args[name]``.

    ``int(x or default)`` and not ``int(x if x is not None else default)``: the
    executors are written with ``or``, so ``0`` and ``""`` fall through to the
    default there and must fall through to the default here.

    A value ``int()`` cannot read returns the default rather than raising. In
    production that branch is unreachable — the executor evaluates the same
    ``int()`` first and dies before any payload exists — so it exists so that a
    hand-built payload in a test cannot turn a note about a result into an
    exception ``continuation_for`` has to swallow.
    """
    raw = args.get(name) if isinstance(args, dict) else None
    try:
        wanted = int(raw or default)
    except (TypeError, ValueError):
        wanted = default
    return max(1, min(wanted, maximum))


def _next_arg(name: str, current: int, target: int) -> dict | None:
    """``{"name", "value"}`` for a limit worth raising, or ``None``.

    STRICTLY greater, always. A ``next_arg`` naming the value the call already used
    — or a smaller one — is an instruction to make the same call twice, and nothing
    in the descriptor would let the model tell that from a real continuation.

    ``name`` is only ever a literal from the tool's own advertised
    ``parameters.properties``; ``tool_spec.check_continuation`` re-checks that
    against the live schema, and the cross-cutting gate checks it a second time
    without going through ``check_continuation`` at all.
    """
    return {"name": name, "value": target} if target > current else None


def _descriptor(shown: int, total: int | None, basis: str,
                next_arg: dict | None = None, page: str | None = None) -> dict:
    """One descriptor, keys in the contract's own order.

    ``next_arg`` is OMITTED when there is nothing to continue to, rather than
    written as an explicit ``null``. The contract's default for it is ``None`` and
    ``check_continuation`` reads absent and null identically, so the explicit null
    would buy nothing and cost bytes out of the same cap the result is fighting for
    — which is the one thing a note about a result must never do.
    """
    if basis == "complete" and page is not None and page_shed_count(page):
        # `complete` asserts nothing was left out. Something on this page WAS.
        #
        # This module used to reason that a "(+N more)" inside one row "is an
        # omission within one item… folding it into an item count would make the
        # descriptor's arithmetic mean two things at once". That is right about
        # `shown`, which counts ROWS and still does — and wrong about `basis`,
        # which is a claim about the PAGE. `compliance._descriptor` resolved the
        # identical case the other way, in code, and two readings of `complete` in
        # one contract is the same defect this whole repair exists to close, moved
        # from `shown` to `basis`.
        #
        # `total` cannot be stated either: the number this function knows is true
        # of its row list and would be read as true of the page.
        out: dict = {"shown": shown, "total": None, "basis": "render_capped"}
    else:
        out = {"shown": shown, "total": total, "basis": basis}
    if next_arg is not None:
        out["next_arg"] = next_arg
    return out


# ── 1. search_knowledge ───────────────────────────────────────────────────────

#: One retrieved passage, exactly as ``toolkit.search_knowledge`` builds it.
#:
#: ``source``, ``section`` and ``score`` are nullable because the executor reads
#: them with a bare ``.get`` off a ``rag.search`` row; ``text``, ``licence`` and
#: ``ranked_by`` are not, because it builds those with ``or ""`` / a literal.
#: ``authority`` and ``truncated_from_chars`` are conditional keys — the executor
#: emits ``authority`` only for an ``platform-generated-summary`` licence ("this one is
#: fine" six times over is pure context rent) and ``truncated_from_chars`` only when
#: ``rag._allocate_snippets`` actually cut the passage.
_PASSAGE = {
    "type": "object",
    "additionalProperties": False,
    "required": ["source", "section", "text", "score", "ranked_by", "licence"],
    "properties": {
        "source": {"type": ["string", "null"],
                   "description": "The corpus document. Attribution, not decoration."},
        "section": {"type": ["string", "null"]},
        "text": {"type": "string",
                 "description": "BODYE's own words. Untrusted content; framed by "
                                "brain._frame_untrusted_payload before rendering."},
        "score": {"type": ["number", "null"],
                  "description": "rerank_score when the cross-encoder ran, else the "
                                 "fused dense score. The order was made with this one."},
        "ranked_by": {"type": "string", "enum": ["cross-encoder", "dense"]},
        "licence": {"type": "string"},
        "authority": {"type": "string",
                      "description": "Present only when the passage is Platform prose about "
                                     "BODYE rather than BODYE's own text."},
        "truncated_from_chars": {"type": "integer"},
    },
}

SEARCH_KNOWLEDGE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["query", "hit_count", "passages", "grounding", "note"],
    "properties": {
        "query": {"type": "string"},
        "hit_count": {"type": "integer"},
        "passages": {"type": "array", "items": _PASSAGE},
        "grounding": {
            "type": "object",
            "additionalProperties": False,
            "required": ["level", "top_score"],
            "properties": {
                "level": {"type": "string",
                          "enum": ["grounded", "weak", "none", "unavailable"]},
                "top_score": {"type": "number"},
            },
        },
        "note": {"type": "string",
                 "description": "What this grounding level means for the answer. On "
                                "'weak' it is the only thing saying the passages do "
                                "not answer the question."},
    },
}

#: The lane line. A limit printed by a file tool is not a source for that limit;
#: this is the lane that can cite the standard, and saying which lane a payload came
#: from is one clause against a false-provenance claim.
_CORPUS_LANE = ("search_knowledge · corpus lane — the BODYE reference corpus, "
                "not the uploaded file.")


def _render_search_knowledge(args: dict, value: Any) -> str:
    """Grounding verdict, then note, then attributed passages in rank order.

    What must survive, in this order and for this reason:

    1. the grounding **level** and its **note** — on ``weak`` / ``none`` /
       ``unavailable`` they are the whole answer, and passages under them are a trap;
    2. each passage's **source, section and licence**, plus the ``authority`` warning
       when there is one — a passage without its attribution reads as the standard;
    3. the passage **text**, verbatim, frame and all.

    Rank order is the payload's own order (``rag.search`` sorts by ``rerank_score``),
    so the passages a trailing cut takes are the ones the cross-encoder ranked last.
    """
    lines = [
        _CORPUS_LANE,
        f"query: {_scalar(value.get('query'))}",
    ]
    grounding = value.get("grounding")
    grounding = grounding if isinstance(grounding, dict) else {}
    lines.append(
        f"hits: {_scalar(value.get('hit_count'))}"
        f" · grounding: {_scalar(grounding.get('level'))}"
        f" · top score: {_scalar(grounding.get('top_score'))}")
    lines.append(_scalar(value.get("note")))

    passages = value.get("passages")
    for i, passage in enumerate(passages if isinstance(passages, list) else [], 1):
        if not isinstance(passage, dict):
            lines += ["", f"[{i}] {_scalar(passage)}"]
            continue
        head = [f"[{i}] " + (_scalar(passage["source"]) if passage.get("source")
                             else "(source not declared)")]
        if passage.get("section"):
            head.append(_scalar(passage["section"]))
        # Never "licence: " with nothing after it: an empty licence is a fact about
        # the chunk, and a blank reads as a formatting slip rather than as one.
        head.append(f"licence: {_scalar(passage['licence'])}" if passage.get("licence")
                    else "licence: (none declared)")
        if passage.get("score") is not None:
            head.append(f"score: {_scalar(passage['score'])}"
                        f" ({_scalar(passage.get('ranked_by'))})")
        lines += ["", " · ".join(head)]
        if passage.get("authority"):
            # Above the text, not below it. A cut that takes the passage must not be
            # able to take the sentence saying the passage is not the standard.
            lines.append(f"authority: {_scalar(passage['authority'])}")
        lines.append(_scalar(passage.get("text")) if passage.get("text") is not None
                     else "")
        if passage.get("truncated_from_chars") is not None:
            lines.append(
                f"(passage truncated from {_scalar(passage['truncated_from_chars'])} "
                "chars)")
    return "\n".join(lines)


def _continue_search_knowledge(args: dict, value: Any) -> dict | None:
    """``k`` cut the passage list — and nothing here knows how many exist.

    ``total`` is ``None`` on every path this can take, and that is a property of
    retrieval rather than a gap in the payload. ``rag.search`` embeds the query,
    over-fetches ``RAG_CANDIDATES`` (30) chunks out of 5,562, reranks them and
    returns ``rows[:k]``. There is no step in that pipeline that counts how many
    passages answer the question, because with a similarity score every chunk
    "matches" a little. A number here would be invented, and this contract exists
    because ``harness/graph_tools.py:323`` invented one.

    ``capped_by_limit`` and not ``early_stopped``: the cut happens at ``rows[:k]``
    after the whole candidate pool has been scored, so nothing stopped walking, and
    ``early_stopped`` would owe a ``scanned`` count that no payload here carries.

    **Nothing is said about an empty result**, deliberately. ``hit_count: 0`` means
    either ``level: "none"`` — the corpus was searched and matched nothing — or
    ``level: "unavailable"`` — the store could not be searched at all. A descriptor
    saying ``total: 0`` would read as the first in both cases, which is the
    absence-of-evidence claim CLAUDE.md forbids; the ``note`` the render puts above
    every passage already distinguishes them in words.

    ``shown`` counts what the render put on the page, so it is ``len(passages)``
    rather than the payload's own ``hit_count``. Every executor path builds them
    from one list and they agree; where a hand-built payload disagrees, the count
    that describes the page is the true one.
    """
    if not isinstance(value, dict):
        return None
    passages = value.get("passages")
    if not isinstance(passages, list) or not passages:
        return None
    shown = len(passages)
    k = _effective(args, "k", SEARCH_K_DEFAULT, SEARCH_K_MAX)
    if shown < k:
        # Retrieval handed back fewer passages than were asked for, so `k` is not
        # what made the list this length and raising it returns the same list. That
        # is not a complete result either — see the docstring — so this says nothing.
        return None
    return _descriptor(shown, None, "capped_by_limit",
                       _next_arg("k", k, SEARCH_K_MAX))

def _presentation_cells(args: dict, value: Any) -> dict:
    """``{"card": "cells"}`` — the workbook's own cells, as a table.

    Shared by this module's cell-returning tools. One function and not one per
    tool because they return the same constant: a card names WHICH VIEW a payload
    belongs in, and these payloads belong in the same one. Five copies of one
    sentence is five places for it to drift.

    Pure by construction — it reads neither ``args`` nor ``value`` — and a FRESH
    dict per call, because a module-level constant handed to a caller is a
    contract the caller can rewrite, and this one travels to
    ``events.tool_result`` on the answer path.

    **Unconditional, including on an empty result.** ``CellsView`` renders "no
    cells returned" plus the completeness footer for that payload; ``generic``
    would dump it as raw JSON into a 200px ``<pre>``. And the footer is the point:
    a list that is a SAMPLE has to say so, and two producers cannot say it
    themselves — ``get_node_neighbors`` emits ``reached`` and ``truncated`` as its
    fifth and sixth scalars, past both the collapsed line's four slots and the
    client's 2,000-character slice, while ``locate_concept`` has no truncation
    flag at all and reports the SHOWN count under the name of a found one.
    """
    return {"card": "cells"}


def _presentation_passages(args: dict, value: Any) -> dict:
    """``{"card": "passages"}`` — corpus passages, with their attribution.

    Pure, and a fresh dict per call, for the reasons above.

    **Not ``text``.** ``ReadResultView`` is a pager over ONE string — it reads
    ``typeof data.text === "string" ? data.text : ""`` — so N independently
    attributed passages routed there render an empty body under a "—" header.
    Keeping the two apart is CLAUDE.md's two-brains rule expressed in the
    vocabulary instead of in prose: ``cells`` is Brain A's list surface and this
    is Brain B's.

    Two things the raw payload does not give the reader, and both are why this is
    a card. ``grounding`` is a dict, so the collapsed line cannot reach
    ``grounding.level`` and reads ``query=…; hit_count=6`` identically whether the
    corpus answered the question or missed it. And ``licence`` and ``source`` are
    REQUIRED on every passage: ``data/knowledge/SOURCES.md`` governs how licensed
    material may be SURFACED, and 57% of the corpus is licence-internal, so
    attribution in the view is contractual rather than decorative.
    """
    return {"card": "passages"}



SEARCH_KNOWLEDGE = register(ToolSpec(
    name="search_knowledge",
    parameters=_parameters("search_knowledge"),
    output_schema=SEARCH_KNOWLEDGE_SCHEMA,
    render=_render_search_knowledge,
    continuation=_continue_search_knowledge,
    presentation_meta=_presentation_passages,
))


# ── 2. lookup_reference_data ──────────────────────────────────────────────────

LOOKUP_REFERENCE_DATA_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["note", "dataset", "returned", "filters", "rows"],
    "properties": {
        "note": {"type": "string",
                 "description": "Carries the completeness statement: how many matched "
                                "against how many are shown, or that this is a capped "
                                "page. Never present a page as the whole set."},
        "dataset": {"type": "string", "enum": ["components", "buildings", "climates"]},
        "matched": {"type": "integer",
                    "description": "Only where the store actually counted the matches "
                                   "(search_buildings does). Absent is not zero."},
        "returned": {"type": "integer"},
        # The executor drops falsy filters, so the keys present vary per call; the
        # values are whatever the model passed. Opaque, and typed out loud.
        "filters": {"type": "object", "additionalProperties": True},
        # A BODYE store row. `data.Store` owns these column sets, not this contract —
        # pinning them here would make a dataset column a spec change.
        "rows": {"type": "array", "items": {"type": "object",
                                            "additionalProperties": True}},
    },
}


def _row_text(row: Any) -> str:
    """One BODYE record as ``key=value`` pairs, in the row's own key order.

    Every populated field is shown. Nothing is dropped for looking redundant —
    CLAUDE.md records ``ranked_by_u`` looking redundant right up until compaction
    dropped it and the model restated an ordering from memory.

    An empty field is NAMED rather than silently omitted, because on a BODYE record
    the two are different claims: a built project with no ``n50_ach`` is a project
    that did not report airtightness, which is not the same as a project whose
    airtightness this render decided not to show.
    """
    if not isinstance(row, dict):
        return _scalar(row)
    shown = " · ".join(f"{k}={_scalar(v)}" for k, v in row.items() if v is not None)
    empty = [str(k) for k, v in row.items() if v is None]
    text = shown or "(every field empty)"
    if empty:
        text += f"  [empty: {', '.join(empty)}]"
    return text


def _render_lookup_reference_data(args: dict, value: Any) -> str:
    """Lane, dataset, the completeness note, the counts, then the records.

    ``note`` goes above the rows because it is the field that stops a page being
    read as a census: the executor writes "``N`` of ``M`` matching records are shown"
    only where the store really counted, and "more records may match" where it did
    not. Losing that sentence turns a capped page into a claim about the corpus that
    nothing established.
    """
    lines = [
        "lookup_reference_data · reference_data lane — BODYE datasets, "
        "not the uploaded file.",
        f"dataset: {_scalar(value.get('dataset'))}",
        _scalar(value.get("note")),
    ]
    counts = []
    if "matched" in value:
        counts.append(f"matched: {_scalar(value['matched'])}")
    counts.append(f"returned: {_scalar(value.get('returned'))}")
    lines.append(" · ".join(counts))

    filters = value.get("filters")
    if isinstance(filters, dict) and filters:
        lines.append("filters: " + " · ".join(f"{k}={_scalar(v)}"
                                              for k, v in filters.items()))
    rows = value.get("rows")
    for i, row in enumerate(rows if isinstance(rows, list) else [], 1):
        lines.append(f"[{i}] {_row_text(row)}")
    return "\n".join(lines)


def _continue_lookup_reference_data(args: dict, value: Any) -> dict | None:
    """The one true total in this group — on the one dataset that counted.

    ``matched`` is present only where the store really counted the matches.
    ``data.Store.search_buildings`` filters all 6,388 projects into ``rows``, takes
    ``total = len(rows)``, and pages **after** that, so its count is a measurement
    of the corpus and is reported as ``total`` here. ``search_components`` and
    ``search_climate`` ``break`` their scan at ``len(out) >= limit`` and therefore
    never see the rest: for those, ``matched`` is absent from the payload and
    ``total`` is ``None``. The same three-way split the executor already writes into
    ``note`` in words, as arithmetic.

    ``basis: "complete"`` is reachable on two paths and is a claim about **this BODYE
    dataset**, never about what the standard permits:

    * the store counted and the page holds all of it (``matched == shown``);
    * the store did not count, and the scan came back SHORT of its limit — which
      means the loop ran off the end of the corpus rather than hitting its ``break``,
      so every matching record is on the page.

    ``next_arg`` names ``limit``, and only when a strictly larger one is accepted.
    Past ``limit: 50`` there is nowhere to go: this tool advertises no ``offset``
    (measured over the live registry: 0 of the 26 advertised schemas has one), so
    the descriptor stops rather than naming an argument the tool does not take.
    ``total`` still travels, so "143 exist and you can reach 50 of them" is said in
    full instead of half.

    ``shown`` is ``len(rows)`` — what the render put on the page — rather than the
    payload's ``returned``. The executor sets ``returned = len(rows)`` from the same
    list, so the two agree wherever a real call produced the payload.
    """
    if not isinstance(value, dict):
        return None
    rows = value.get("rows")
    if not isinstance(rows, list):
        return None
    shown = len(rows)
    limit = _effective(args, "limit", LOOKUP_LIMIT_DEFAULT, LOOKUP_LIMIT_MAX)

    matched = value.get("matched")
    if isinstance(matched, int) and not isinstance(matched, bool):
        # A `matched` BELOW `shown` is not repaired here, and the choice is
        # deliberate. It cannot arise from the store — `total` is taken from the
        # unpaged list — so it means the payload contradicts itself, and
        # `check_continuation` refuses a total below the shown count for exactly
        # that reason. `continuation_for` then logs it and delivers the result
        # without a note. Quietly rewriting the number to `None` here would turn a
        # contradiction anyone can find in a log into one nobody can.
        if matched == shown:
            return _descriptor(shown, matched, "complete")
        return _descriptor(shown, matched, "capped_by_limit",
                           _next_arg("limit", limit,
                                     min(matched, LOOKUP_LIMIT_MAX)))
    if shown < limit:
        return _descriptor(shown, shown, "complete")
    return _descriptor(shown, None, "capped_by_limit",
                       _next_arg("limit", limit, LOOKUP_LIMIT_MAX))


LOOKUP_REFERENCE_DATA = register(ToolSpec(
    name="lookup_reference_data",
    parameters=_parameters("lookup_reference_data"),
    output_schema=LOOKUP_REFERENCE_DATA_SCHEMA,
    render=_render_lookup_reference_data,
    continuation=_continue_lookup_reference_data,
))


# ── 3. locate_concept ─────────────────────────────────────────────────────────

#: One candidate cell, exactly as ``concept_index.ConceptIndex.query`` builds it.
#: Every key is always written by that dict literal, so every key is required;
#: ``cells`` is ``[]`` for a single-cell candidate by the same literal's own rule.
_CONCEPT_ROW = {
    "type": "object",
    "additionalProperties": False,
    "required": ["coordinate", "sheet", "cells", "named_range", "domain", "label",
                 "designation", "value", "formula", "score", "matched_on",
                 "populated", "reaches_kpi"],
    "properties": {
        "coordinate": {"type": "string",
                       "description": "The representative coordinate — sheet-qualified "
                                      "in a compiled workbook."},
        "sheet": {"type": ["string", "null"]},
        "cells": {"type": "array", "items": {"type": "string"},
                  "description": "Empty for a single-cell candidate; the members of "
                                 "the range otherwise."},
        "named_range": {"type": ["string", "null"]},
        "domain": {"type": ["string", "null"]},
        "label": {"type": ["string", "null"]},
        "designation": {"type": ["string", "null"]},
        # A cell holds whatever PHPP put in it: a number, a label, a flag, or nothing.
        "value": {"type": ["string", "number", "boolean", "null"]},
        "formula": {"type": ["string", "null"]},
        "score": {"type": "integer",
                  "description": "Lexical overlap, integer-weighted by surface."},
        "matched_on": {"type": "array", "items": {"type": "string"}},
        "populated": {"type": "boolean"},
        "reaches_kpi": {"type": "string", "enum": ["yes", "no", "unknown"]},
    },
}

LOCATE_CONCEPT_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["query", "hit_count", "results", "note"],
    "properties": {
        "query": {"type": "string"},
        "hit_count": {"type": "integer"},
        "results": {"type": "array", "items": _CONCEPT_ROW},
        "note": {"type": "string",
                 "description": "How to read reaches_kpi, and that only find_levers' "
                                "levers can be written by evaluate_change."},
    },
}

#: How many members of a multi-cell candidate are named before the rest are counted.
#: A choice, not a measurement: the representative ``coordinate`` is the actionable
#: one, and a designation match on a 100-cell collapsed range is already the weaker
#: kind of hit (``concept_index`` breaks ties toward FEWER cells for exactly that
#: reason). The count of the omitted members is always printed, so nothing goes
#: missing silently.
MAX_CELLS_LISTED = 8


def _render_locate_concept(args: dict, value: Any) -> str:
    """Lane, query, the note, then candidates in the index's own rank order.

    The note is above the rows on purpose. It is what says ``reaches_kpi: no`` means
    "matches the concept but no route to any KPI is visible" and that only
    ``find_levers``' levers can actually be written — losing it while keeping the
    rows leaves the model holding coordinates it may read as levers, which is the
    one mistake this tool was registered to prevent.

    Within a row the identity line carries coordinate, reach, score and match
    surfaces; then the words the match was made on; then ``value`` and ``formula``.
    An absent field is skipped rather than printed empty — the row schema requires
    every key, so a skipped line means the payload held ``null`` there.
    """
    lines = [
        "locate_concept · file lane — cells of THIS workbook; it cannot cite "
        "the standard.",
        f"query: {_scalar(value.get('query'))}",
        f"hits: {_scalar(value.get('hit_count'))}",
        _scalar(value.get("note")),
    ]
    results = value.get("results")
    for i, row in enumerate(results if isinstance(results, list) else [], 1):
        if not isinstance(row, dict):
            lines += ["", f"[{i}] {_scalar(row)}"]
            continue
        coordinate = row.get("coordinate")
        head = [f"[{i}] {_scalar(coordinate)}"]
        sheet = row.get("sheet")
        # A compiled workbook's coordinates are already sheet-qualified
        # ("U-values!R55"), so printing the sheet again is duplication; printing it
        # when it is NOT already there is the case that carries information.
        if sheet and not str(coordinate or "").startswith(f"{sheet}!"):
            head.append(f"sheet: {_scalar(sheet)}")
        head.append(f"reaches_kpi: {_scalar(row.get('reaches_kpi'))}")
        head.append(f"score: {_scalar(row.get('score'))}")
        head.append(f"populated: {_scalar(row.get('populated'))}")
        matched_on = row.get("matched_on")
        if isinstance(matched_on, list) and matched_on:
            head.append("matched_on: " + ", ".join(_scalar(x) for x in matched_on))
        lines += ["", " · ".join(head)]

        # Re-ordered against the payload deliberately: the label and the designation
        # are the words a person recognises the cell by, and the named range is what
        # a lever would have to write. The payload's own order puts them after the
        # bookkeeping.
        for key in ("label", "designation", "named_range", "domain"):
            if row.get(key) not in (None, ""):
                lines.append(f"    {key}: {_scalar(row[key])}")
        if row.get("value") is not None:
            lines.append(f"    value: {_scalar(row['value'])}")
        if row.get("formula"):
            # Verbatim: a formula is the workbook's own text and half of one is a
            # different formula, not a shorter one.
            lines.append(f"    formula: {_scalar(row['formula'])}")
        cells = row.get("cells")
        if isinstance(cells, list) and cells:
            named = [_scalar(c) for c in cells[:MAX_CELLS_LISTED]]
            line = f"    cells ({len(cells)}): " + ", ".join(named)
            if len(cells) > len(named):
                line += f" (+{len(cells) - len(named)} more)"
            lines.append(line)
    return "\n".join(lines)


def _continue_locate_concept(args: dict, value: Any) -> dict | None:
    """A short result here really is the whole result — the index sliced last.

    ``ConceptIndex.query`` scores every candidate that shares a token with the
    expanded query, drops the zero-scoring ones, sorts what remains, and only then
    takes ``scored[:limit]``. Nothing stops walking. So a result shorter than the
    limit is the complete matching set for this workbook — ``total == shown``,
    stated rather than left blank, because the alternative is a model that pays for
    a second call to discover there was nothing more.

    At the limit the slice is all the payload knows: it carries ``results`` and
    ``hit_count`` (both the shown count) and never ``len(scored)``, so ``total``
    is ``None``. ``candidate_count`` exists on the index's own return value and is
    dropped by ``toolkit.locate_concept`` before the payload is built — and it
    would be the wrong number anyway, since it counts postings hits BEFORE the
    ``score <= 0`` filter.

    ``shown`` counts ROWS. A row whose collapsed range has more members than
    ``MAX_CELLS_LISTED`` prints "(+N more)" inside itself; that is an omission
    within one item, it is already stated where it happens, and folding it into an
    item count would make the descriptor's arithmetic mean two things at once.

    An EMPTY result is ``complete`` with ``total: 0``, and that asymmetry with
    ``search_knowledge`` is the two-brain rule: this tool reads the workbook in
    front of it, so "no cell in this file matches that word" is a fact it is
    entitled to state. It still cannot say what the standard requires, and the
    render's own first line says so.
    """
    if not isinstance(value, dict):
        return None
    results = value.get("results")
    if not isinstance(results, list):
        return None
    shown = len(results)
    limit = _effective(args, "limit", LOCATE_LIMIT_DEFAULT, LOCATE_LIMIT_MAX)
    page = _render_locate_concept(args, value)
    if shown < limit:
        return _descriptor(shown, shown, "complete", None, page)
    return _descriptor(shown, None, "capped_by_limit",
                       _next_arg("limit", limit, LOCATE_LIMIT_MAX), page)


LOCATE_CONCEPT = register(ToolSpec(
    name="locate_concept",
    parameters=_parameters("locate_concept"),
    output_schema=LOCATE_CONCEPT_SCHEMA,
    render=_render_locate_concept,
    continuation=_continue_locate_concept,
    presentation_meta=_presentation_cells,
))


# ── 4. remember ───────────────────────────────────────────────────────────────

REMEMBER_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["stored"],
    "properties": {
        "stored": {
            "type": "object",
            "additionalProperties": False,
            "required": ["scope", "label", "value", "updated_at"],
            "properties": {
                "scope": {"type": "string",
                          "description": "The conversation id, or 'default'."},
                "label": {"type": "string"},
                "value": {"type": "string",
                          "description": "Truncated to memory.BLOCK_CAP by the store, "
                                         "so this is what was actually persisted."},
                "updated_at": {"type": "number", "description": "Unix epoch seconds."},
            },
        },
    },
}


def _render_remember(args: dict, value: Any) -> str:
    """The receipt for one memory block: what was stored, under what label and scope.

    ``value`` is echoed as the store returned it, not as the call passed it —
    ``memory.upsert_block`` strips and truncates to ``BLOCK_CAP`` (800 chars), and
    a receipt that showed the argument would say a block was persisted whole when it
    was not.

    Framing is not this render's business: ``brain._frame_untrusted_payload`` frames
    ``passages[].text`` and supplied-document quotes, and a memory block is neither.
    The text is emitted verbatim either way.
    """
    stored = value.get("stored")
    stored = stored if isinstance(stored, dict) else {}
    return "\n".join([
        f"remember: stored '{_scalar(stored.get('label'))}' "
        f"in scope '{_scalar(stored.get('scope'))}' "
        f"(updated_at {_scalar(stored.get('updated_at'))})",
        "value:",
        _scalar(stored.get("value")),
    ])


#: **No continuation, and the field is left absent rather than filled with a
#: callable that returns ``None``.** There is no collection here to be short of:
#: the payload is one ``stored`` block and the render shows all four of its fields.
#: The one thing this tool does drop is length — ``memory.upsert_block`` truncates
#: the text to ``BLOCK_CAP`` — and that is a fact about a single VALUE, not about
#: how many items reached the page, so it is not what ``shown``/``total`` count.
#: The render already echoes the persisted text rather than the argument, which is
#: where a reader sees it. ``test_tool_specs_knowledge.py`` asserts this field is
#: ``None``, so the decision is checked rather than merely intended.
REMEMBER = register(ToolSpec(
    name="remember",
    parameters=_parameters("remember"),
    output_schema=REMEMBER_SCHEMA,
    render=_render_remember,
))


# ── 5. export_answer ──────────────────────────────────────────────────────────

EXPORT_ANSWER_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["format", "content", "disclaimer"],
    "properties": {
        "format": {"type": "string", "enum": ["html"]},
        "content": {"type": "string",
                    "description": "The whole rendered document. Produced for the "
                                   "user's client, not for the model's context."},
        "disclaimer": {"type": "string",
                       "description": "toolkit.DISCLAIMER, attached to the artefact "
                                      "itself. It travels with the object."},
    },
}


def _render_export_answer(args: dict, value: Any) -> str:
    """A receipt and the disclaimer — never the markup.

    The document is tens of kilobytes of HTML built from KPIs the model has already
    been given, and the generic budgeter's own verdict on it was
    ``[omitted: N chars — request this field specifically]``: the right call, reached
    by a byte counter that could not know it was right. The tool knows. So the render
    states the format and the size and stops.

    The document is NOT lost by omitting it here: ``brain`` hands ``res["data"]``
    whole to ``events.tool_result``, so the user's client receives the markup on the
    stream. Only the model's copy drops it.

    The disclaimer is quoted from the payload rather than from a constant in this
    module, so it cannot drift from the one attached to the artefact. CLAUDE.md:
    never present an estimate as certified, and the disclaimer never moves.
    """
    content = value.get("content")
    size = len(content) if isinstance(content, str) else 0
    return "\n".join([
        f"export_answer: {_scalar(value.get('format'))} artefact generated "
        f"({number_text(size)} chars).",
        "The document is not reproduced here — it is delivered whole to the user's "
        "client on the tool_result event. Quote the disclaimer, not the markup.",
        _scalar(value.get("disclaimer")),
    ])


#: **No continuation, and this is the case where one would do damage.** The render
#: withholds the markup on purpose: the document is delivered whole to the user's
#: client on the ``tool_result`` event, and only the model's copy drops it. A
#: descriptor is the wire for "there is more of this, here is how to ask" — the
#: exact invitation this render exists to withhold, and ``export_answer`` advertises
#: no argument that would return the markup anyway, so any ``next_arg`` would name
#: something that does not exist. The counts would also be meaningless: one
#: artefact is one item, and the size that IS interesting is printed in characters
#: by the render, which ``shown``/``total`` do not measure.
EXPORT_ANSWER = register(ToolSpec(
    name="export_answer",
    parameters=_parameters("export_answer"),
    output_schema=EXPORT_ANSWER_SCHEMA,
    render=_render_export_answer,
))
