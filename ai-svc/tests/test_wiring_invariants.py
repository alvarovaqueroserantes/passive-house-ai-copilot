"""Wiring invariants — the checks that can actually fail.

Every assertion here guards a defect that *shipped* on this branch and was found
by reading code rather than by a test:

  * a sixth evidence lane existed in the backend and in neither the frontend
    union nor the badge map, so a ``supplied_doc`` ref rendered with the
    ``lane-graph`` style — a user-supplied document dressed as file evidence;
  * a hand-authored Platform summary of the BODYE criteria carried
    ``licence: bodye-licensed-internal`` and a ``passivehouse.com`` URL, and
    outranked the real 131-page v10c PDF that was already in the corpus;
  * ``toolkit.py`` imported ``certification_pack`` and never used it (ruff is
    not installed, so nothing complained).

The point is not tidiness. Each one let the platform present something as more
authoritative than it was, which is the single thing it must never do.

A second class of assertion arrived with R1 (the NDJSON ``EventType`` union and
the certification disclaimer, below) and is **green on the day it lands**. That
is deliberate, not a weaker test: both guard a contract that today's tree gets
right and that is restated by hand across four files with no build step tying
them together — the exact shape the lane defect had before it drifted. A freeze
nobody checks is a comment.
"""
from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
APP = REPO / "ai-svc" / "app"
WEB = REPO / "web" / "src"

# The repository root, so `import data.rag` resolves — and so that it resolves to
# the RIGHT `data`. `conftest.py` puts `ai-svc/` on the path, and `ai-svc/data/` is
# a real directory (uploads, spills, the graph cache) with no `__init__.py`. With
# only `ai-svc/` on the path, `import data` finds that directory, creates a
# NAMESPACE package from it, and caches it under the name `data` for the rest of the
# process — after which every `data.rag` import in every later test module fails,
# including five in `test_rag.py` that pass perfectly well when run on their own.
# The poisoning is order-dependent and therefore intermittent, which is the worst
# way for it to be true. Inserting the repo root first makes the regular package at
# `data/__init__.py` win the scan, permanently and for everyone.
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))


# ── lane parity ───────────────────────────────────────────────────────────────

def _backend_lanes() -> set[str]:
    src = (APP / "evidence.py").read_text(encoding="utf-8")
    block = re.search(r"Lane\s*=\s*Literal\[(.*?)\]", src, re.S)
    assert block, "evidence.Lane is no longer a Literal[...] — update this test"
    return set(re.findall(r'"([a-z_]+)"', block.group(1)))


def test_every_backend_evidence_kind_is_in_the_frontend_union():
    """Parity, replacing a guard that had been holding a drift open since Wave 3.

    `evidence.EvidenceRef.kind` gained `"document"` when the `supplied_doc` lane
    was added, and `web/src/lib/types.ts` was not updated with it. That went
    unnoticed for three waves because it was INERT — every rendering decision in
    `web/src` routes on `lane`, so a `document` ref rendered correctly while
    carrying a kind the interface did not admit.

    `tests/test_evidence_lanes.py` pinned it deliberately rather than fixing it,
    with a guard asserting that nothing in `web/src` read a `.kind` at all — and
    the note that closing it was "a one-line change to types.ts plus a parity
    assertion beside the lane one". This is that assertion. The guard fired on
    2026-09-01 when `export-answer.ts` became the first module to read a kind.

    Adding an evidence category to this platform means coordinated edits across
    `evidence.py`, `types.ts`, `lanes.ts`, `SourceBadge.tsx` and `globals.css`.
    The last time it was done, one of them was missed. This is what makes the
    next miss red instead of invisible.
    """
    import typing
    from app.evidence import EvidenceRef

    backend = set(typing.get_args(typing.get_type_hints(EvidenceRef)["kind"]))
    types = (WEB / "lib" / "types.ts").read_text(encoding="utf-8")
    union = re.search(r"^\s*kind: ([^;]+);", types, re.M)
    assert union, "types.ts no longer declares EvidenceRef.kind — update this test"
    frontend = set(re.findall(r'"(\w+)"', union.group(1)))

    assert backend == frontend, (
        f"evidence kinds in evidence.py but not in types.ts: "
        f"{sorted(backend - frontend)}; the reverse: {sorted(frontend - backend)}. "
        "A ref whose kind the interface does not admit renders correctly only for "
        "as long as nothing reads it.")


def test_every_backend_lane_is_typed_and_styled_in_the_frontend():
    backend = _backend_lanes()

    union = re.search(r"export type Lane =(.*?);",
                      (WEB / "lib" / "types.ts").read_text(encoding="utf-8"), re.S)
    assert union, "web/src/lib/types.ts no longer declares `export type Lane`"
    frontend = set(re.findall(r'"([a-z_]+)"', union.group(1)))

    badge_src = (WEB / "components" / "SourceBadge.tsx").read_text(encoding="utf-8")
    meta = re.search(r"const LANE_META.*?=\s*\{(.*?)\n\};", badge_src, re.S)
    assert meta, "SourceBadge no longer declares LANE_META"
    badged = set(re.findall(r"^\s*([a-z_]+):", meta.group(1), re.M))

    css = (WEB / "app" / "globals.css").read_text(encoding="utf-8")
    css_classes = set(re.findall(r"^\.lane-([a-z-]+)\s*\{", css, re.M))
    styled = {re.search(r'css:\s*"lane-([a-z-]+)"', line).group(1)
              for line in meta.group(1).splitlines() if "css:" in line}

    assert backend == frontend, (
        f"lanes in evidence.Lane but not in types.ts: {sorted(backend - frontend)}; "
        f"the reverse: {sorted(frontend - backend)}")
    assert backend == badged, (
        f"lanes with no SourceBadge entry fall back to the *file-graph* style, "
        f"which mislabels their provenance: {sorted(backend - badged)}")
    assert styled <= css_classes, (
        f"LANE_META names css classes that globals.css does not define: "
        f"{sorted(styled - css_classes)}")


# ── wire-format parity: the eight NDJSON event types ──────────────────────────
#
# The lane gate above was written after a defect shipped. The three below are the
# same shape of gate applied *before* one does, and they are green the day they
# land — which is the correct outcome for a contract that is currently intact.
# What they buy is that it stays intact: `EventType` is the larger version of the
# lane surface (eight members, four hand-maintained faces, no build step tying
# them together), and the failure mode is not cosmetic. `api.ts` treats an
# unrecognised type as an ERROR the user sees — ``Unknown stream event type: …``
# (api.ts:222) — so a ninth type added to the backend alone does not degrade, it
# replaces the answer with a fault message.
#
# The eight, written out. events.py's docstring says they are FROZEN and names
# what a ninth breaks: every consumer that switches on the type — the renderer,
# the replay path that rebuilds a stored turn, and any future reader of the
# durable log — with no version negotiation on the wire to hang a migration off.
# Nothing checked that. This frozenset is a DELIBERATE extra copy: it is the
# gate's own record of the freeze, so a ninth type has to be typed here too and
# cannot arrive by drifting one face at a time. Wave 0 (2026-08-27) added four
# OPTIONAL fields to three of these types, which is within contract precisely
# because the type list did not move.
_FROZEN_EVENT_TYPES = frozenset({
    "status", "reasoning", "text", "tool_call",
    "tool_result", "evidence", "error", "done",
})


def _backend_event_types() -> tuple[set[str], str]:
    """The union, plus the whole of events.py for the emitter check below."""
    src = (APP / "events.py").read_text(encoding="utf-8")
    # Anchor: `EventType = Literal[...]` at events.py:45. If it is ever replaced
    # by an enum, a StrEnum or a plain tuple this assert fires and names the file
    # — the one thing that must not happen is the regex quietly matching nothing
    # and the parity check comparing two empty sets, which passes.
    block = re.search(r"EventType\s*=\s*Literal\[(.*?)\]", src, re.S)
    assert block, "events.EventType is no longer a Literal[...] — update this test"
    return set(re.findall(r'"([a-z_]+)"', block.group(1))), src


def test_the_eight_ndjson_event_types_agree_across_every_face():
    """One wire contract, restated by hand in four places and checked in none.

    Read as TEXT with a regex on purpose, like the lane gate above: the frontend
    half of this contract must be checkable from `pytest` alone, with no node
    toolchain and no build — a gate that only runs where npm does is a gate that
    does not run in CI's fast job.
    """
    backend, ev_src = _backend_event_types()

    assert backend == _FROZEN_EVENT_TYPES, (
        f"events.EventType no longer matches the frozen eight: "
        f"added {sorted(backend - _FROZEN_EVENT_TYPES)}, "
        f"removed {sorted(_FROZEN_EVENT_TYPES - backend)}. Adding a type is a "
        "breaking change to a wire with no version negotiation — if it is "
        "genuinely intended, update every face AND this list in the same commit.")

    # The constructors must not emit a type the union does not declare. This is
    # the one direction the frontend cannot police for us: such an event is
    # well-formed JSON, reaches api.ts, misses KNOWN_EVENT_TYPES, and turns into
    # the "Unknown stream event type" error card mid-answer.
    emitted = set(re.findall(r'"type":\s*"([a-z_]+)"', ev_src))
    assert emitted == backend, (
        f"constructors emit types outside the union: {sorted(emitted - backend)}; "
        f"union members no constructor emits: {sorted(backend - emitted)}")

    # Anchor: `export type EventType =` at types.ts:44 (same shape as the Lane
    # union this file already reads). Renaming it fails here rather than silently.
    types_src = (WEB / "lib" / "types.ts").read_text(encoding="utf-8")
    union = re.search(r"export type EventType =(.*?);", types_src, re.S)
    assert union, "web/src/lib/types.ts no longer declares `export type EventType`"
    typed = set(re.findall(r'"([a-z_]+)"', union.group(1)))

    # Anchor: `const KNOWN_EVENT_TYPES = new Set([...])` at api.ts:53. This is the
    # runtime gate on the client, so it is the face where a mismatch is loudest.
    api_src = (WEB / "lib" / "api.ts").read_text(encoding="utf-8")
    known_block = re.search(r"const KNOWN_EVENT_TYPES\s*=\s*new Set\(\[(.*?)\]\)",
                            api_src, re.S)
    assert known_block, "web/src/lib/api.ts no longer declares KNOWN_EVENT_TYPES"
    known = set(re.findall(r'"([a-z_]+)"', known_block.group(1)))

    assert backend == typed, (
        f"types in events.EventType but not in types.ts: {sorted(backend - typed)}; "
        f"the reverse: {sorted(typed - backend)}")
    assert backend == known, (
        f"api.ts rejects these emitted types with an on-screen error: "
        f"{sorted(backend - known)}; it admits types the backend cannot send: "
        f"{sorted(known - backend)}")


def test_every_event_type_has_a_frontend_interface_and_an_explicit_handler():
    """Membership in the union is not enough: the client must be able to READ it.

    A type in `EventType` with no `type: "<name>"` interface has no declared
    payload, so every consumer reaches for its fields through a cast; a type with
    no `case` in `Conversation.tsx` passes api.ts's filter and is then dropped in
    silence — the worst of the three outcomes, because nothing appears anywhere.
    """
    backend, _ = _backend_event_types()

    types_src = (WEB / "lib" / "types.ts").read_text(encoding="utf-8")
    # Anchor: `export interface XEvent { type: "x"; … }` (types.ts:56-113). The
    # discriminant literal is what makes the union narrowable, so it is also the
    # right thing to key on — an interface that loses it stops being reachable
    # from `StreamEvent` and disappears from this map, failing loudly below.
    declared = {}
    for name, body in re.findall(r"export interface (\w+)\s*\{(.*?)\n\}",
                                 types_src, re.S):
        disc = re.search(r'^\s*type:\s*"([a-z_]+)";', body, re.M)
        if disc:
            declared[disc.group(1)] = name
    assert declared, "no discriminated `type: \"…\"` interfaces found in types.ts"
    assert backend <= set(declared), (
        f"event types with no interface declaring their payload: "
        f"{sorted(backend - set(declared))}")

    # Anchor: `export type StreamEvent =` (types.ts). An interface that exists but
    # is not a member of the union cannot be narrowed to by `switch (event.type)`.
    stream = re.search(r"export type StreamEvent =(.*?);", types_src, re.S)
    assert stream, "web/src/lib/types.ts no longer declares `export type StreamEvent`"
    in_union = set(re.findall(r"\|\s*(\w+)", stream.group(1)))
    missing = {t: n for t, n in declared.items() if t in backend and n not in in_union}
    assert not missing, (
        f"declared but absent from the StreamEvent union, so `switch (event.type)` "
        f"cannot narrow to them: {sorted(missing.values())}")

    conv_src = (WEB / "components" / "Conversation.tsx").read_text(encoding="utf-8")
    # Anchor: the single `switch (event.type)` inside `onEvent`. Asserted to be
    # unique because this file USED to hold a SECOND switch — `narrateToolCall`'s,
    # over tool NAMES — and silently reading that one instead would report eight
    # missing handlers, or worse, none. R3/W1 moved that second switch into
    # `conversation/narrate.ts`, so the count is 1 for two reasons now; the
    # assertion still earns its place, because a third switch landing here would
    # break the anchor exactly as the second one would have.
    assert conv_src.count("switch (event.type)") == 1, (
        "Conversation.tsx no longer has exactly one `switch (event.type)` — this "
        "test would be reading the wrong switch; update the anchor")
    body = _balanced_braces(conv_src, conv_src.index("switch (event.type)"))
    handled = set(re.findall(r'case "([a-z_]+)":', body))

    assert backend <= handled, (
        f"emitted by the backend, admitted by api.ts, and then dropped without a "
        f"trace by the client's switch: {sorted(backend - handled)}")
    assert handled <= backend, (
        f"the client handles types the backend cannot send: {sorted(handled - backend)}")


def _balanced_braces(src: str, start: int) -> str:
    """The ``{…}`` block whose opening brace follows ``start``.

    A regex cannot do this job: the switch body contains nested blocks (`case
    "done": {`), so matching to the first de-indented `}` stops inside one and
    the handler set comes back short — a parity gate reporting a failure that
    is really its own parser. Strings and comments are skipped so a brace in
    prose or a template literal cannot unbalance the count.
    """
    i = src.index("{", start)
    depth, j, n = 0, i, len(src)
    while j < n:
        ch = src[j]
        if ch == "/" and src[j + 1:j + 2] == "/":
            j = src.find("\n", j)
            if j == -1:
                break
            continue
        if ch == "/" and src[j + 1:j + 2] == "*":
            end = src.find("*/", j + 2)
            j = n if end == -1 else end + 2
            continue
        if ch in "\"'`":
            quote, j = ch, j + 1
            while j < n and src[j] != quote:
                j += 2 if src[j] == "\\" else 1
            j += 1
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return src[i:j + 1]
        j += 1
    raise AssertionError("unbalanced braces from index %d — update this test" % start)


# ── the certification disclaimer ──────────────────────────────────────────────

def test_the_certification_disclaimer_is_identical_on_both_sides():
    """One sentence, two languages, and it is the platform's legal line.

    `brain.py:3740` sets it on the `done` event whenever the answer rests on the
    workbook, so the live path never hardcodes it. But `conversations.py` persists
    only `usage` and `ledger`, so a RELOADED turn cannot read the sentence back —
    the client re-renders it from its own copy under the same precondition. That
    copy is annotated (conversation/replay.ts, R3/W1 — it was Conversation.tsx
    :125-135 before the move) with a request that the next editor remember to
    change both. This is that request, enforced.

    Drift here is not cosmetic: the two halves would say different things about
    the same answer depending on whether the user reloaded the page, and CLAUDE.md
    lists "never present an estimate as certified" among the things that may never
    move.
    """
    from app import toolkit

    # R3/W1 moved the constant into `conversation/replay.ts`. The path is the ONLY
    # thing that changed here; the anchor and every assertion below are verbatim.
    conv_src = (WEB / "components" / "conversation" / "replay.ts").read_text(encoding="utf-8")
    # Anchor: `const FILE_DISCLAIMER = "…";`. Deliberately NOT a search for the
    # sentence anywhere in web/: `i18n.tsx:162`
    # (`conv.disclaimerHint`) carries a third, intentionally shorter wording as a
    # UI hint, and widening this test would demand the two be made the same when
    # they are meant to differ. If the constant is renamed or becomes a template
    # literal or a concatenation, this fires instead of matching nothing.
    m = re.search(r'const FILE_DISCLAIMER\s*=\s*("(?:[^"\\]|\\.)*")\s*;', conv_src)
    assert m, ("conversation/replay.ts no longer declares FILE_DISCLAIMER as a "
               "single double-quoted string literal — update this test")
    frontend = json.loads(m.group(1))   # a TS string literal of this shape is JSON

    assert toolkit.DISCLAIMER == frontend, (
        "the disclaimer has drifted between the two languages, so a reloaded turn "
        "and a live one make different claims about the same answer:\n"
        f"  toolkit.py {toolkit.DISCLAIMER!r}\n"
        f"  replay.ts  {frontend!r}")

    # Equality alone is satisfied by two copies of the empty string. These two
    # checks are what make the promise, rather than the agreement, the invariant —
    # loose on purpose, so the sentence can still be reworded.
    assert "estimate" in toolkit.DISCLAIMER.lower(), \
        "the disclaimer no longer says the number is an estimate"
    assert re.search(r"not a .*certification", toolkit.DISCLAIMER, re.I), \
        "the disclaimer no longer denies that this is a certification"


# ── tool wiring ───────────────────────────────────────────────────────────────

def test_every_tool_schema_has_an_executor_and_a_known_read_only_flag():
    from app import mcp_server, tool_schemas, toolkit

    names = {t.get("function", t).get("name") for t in tool_schemas.TOOLS}
    executors = set(toolkit.EXECUTORS)
    assert names == executors, (
        f"declared to the model but unrunnable: {sorted(names - executors)}; "
        f"runnable but never offered: {sorted(executors - names)}")

    unknown = set(mcp_server._READ_ONLY) - names
    assert not unknown, f"_READ_ONLY names tools that do not exist: {sorted(unknown)}"


# ── dead imports ──────────────────────────────────────────────────────────────

def _unused_imports(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    bound: dict[str, int] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level:      # relative only
            for a in node.names:
                if a.name != "*":
                    bound[a.asname or a.name] = node.lineno
    used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    used |= {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    for n in ast.walk(tree):
        if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name):
            used.add(n.value.id)
    lines = path.read_text(encoding="utf-8").splitlines()
    src = "\n".join(lines)
    return [f"{path.name}:{ln} {name}" for name, ln in bound.items()
            # a deliberate re-export marks itself; anything else is dead weight
            if name not in used and f'"{name}"' not in src
            and "F401" not in lines[ln - 1]]


@pytest.mark.parametrize("module", ["toolkit.py", "brain.py", "main.py"])
def test_no_dead_relative_imports(module: str):
    dead = _unused_imports(APP / module)
    assert not dead, f"imported and never used: {dead}"


# ── corpus provenance ─────────────────────────────────────────────────────────

_AUTHORITY = re.compile(r"https?://[^\s)]*(passivehouse|passipedia|passiv\.de|iso\.org)",
                        re.I)


def test_no_generated_chunk_wears_an_external_authority_url():
    """A chunk Platform wrote about a standard must not cite the standard's own domain.

    This is the invariant that the certification-criteria summary broke: it was
    a hand-typed f-string in an ingest script, stamped with ``passivehouse.com``
    and ``bodye-licensed-internal``, and it was the top hit for six of the seven
    certification queries in the gold set — outranking the actual BODYE PDF.
    """
    chunks = REPO / "data" / "knowledge" / "chunks.jsonl"
    if not chunks.exists():
        pytest.skip("corpus not built in this checkout")

    offenders = []
    for line in chunks.open(encoding="utf-8"):
        c = json.loads(line)
        if c.get("licence") == "platform-generated-summary" and _AUTHORITY.search(c.get("url") or ""):
            offenders.append(c.get("chunk_id"))
    assert not offenders, (
        f"Platform-generated text citing an external authority's domain: {offenders}")


def test_the_authoritative_criteria_pdf_is_the_one_carrying_the_bodye_licence():
    chunks = REPO / "data" / "knowledge" / "chunks.jsonl"
    if not chunks.exists():
        pytest.skip("corpus not built in this checkout")

    summary_licence = None
    v10c = 0
    for line in chunks.open(encoding="utf-8"):
        c = json.loads(line)
        if (c.get("doc_id") or "") == "phpp_templates:certification_criteria":
            summary_licence = c.get("licence")
        if "Passivhaus_Building_Certification_Criteria" in (c.get("doc_id") or "") \
                and re.search(r"Version\s*10c", c.get("text") or "", re.I):
            v10c += 1

    assert v10c > 100, (
        f"only {v10c} chunks of the v10c criteria PDF carry its version footer; "
        "cert_review.CRITERIA_VERSION claims v10c is retrievable from the corpus")
    if summary_licence is not None:
        assert summary_licence == "platform-generated-summary", (
            f"the Platform criteria summary is labelled {summary_licence!r}, so it "
            "competes with the real BODYE PDF on equal footing")


# ── narration ↔ schema ────────────────────────────────────────────────────────

def test_the_ui_only_narrates_args_the_schema_can_deliver():
    """``narrateToolCall`` read five args that no schema declares.

    ``read_file`` narrated ``args.sheet`` and ``args.named_range``, ``audit_file``
    ``args.mode``, ``evaluate_change`` ``args.lever``, ``check_compliance``
    ``args.standard`` — none of which exist. Every one silently took the generic
    branch, so the tool-call line promised detail it structurally could not show.
    """
    from app import tool_schemas

    schemas = {t.get("function", t)["name"]:
               set(((t.get("function", t).get("parameters") or {}).get("properties") or {}))
               for t in tool_schemas.TOOLS}

    # R3/W1 moved the narration into its own module. The path is the ONLY thing
    # that changed here; the regex and every assertion below are verbatim.
    src = (WEB / "components" / "conversation" / "narrate.ts").read_text(encoding="utf-8")
    body = re.search(r"function narrateToolCall.*?\n\}\n", src, re.S)
    assert body, "narrateToolCall not found — update this test"

    bad, current = [], None
    for line in body.group(0).splitlines():
        case = re.search(r'case "([a-z_]+)":', line)
        if case:
            current = case.group(1)
            continue
        if current in schemas:
            for key in re.findall(r"args\.([a-zA-Z_]+)", line):
                if key not in schemas[current]:
                    bad.append(f"{current}.{key}")
    assert not bad, f"narrated args absent from the tool schema: {sorted(set(bad))}"


# ── the health check must be able to fail ─────────────────────────────────────

def test_status_reports_degraded_when_a_subsystem_is_down():
    """``/status`` returned the literal "ok" on every path it had.

    It is the endpoint a deploy would watch, and it could not distinguish a
    healthy service from one with no corpus and no LibreOffice — i.e. one that
    can neither cite the standard nor recalculate a workbook.
    """
    from app import main

    class _Store:
        components = ["one"]

    healthy = {"store_available": True, "hybrid_sparse_available": True,
               "reranker_available": True, "model_matches_index": True}
    # Two families may legitimately appear on a healthy developer machine, and
    # neither says the SERVICE is degraded: `libreoffice` when the binary is not
    # installed, and `backup` when this checkout has no off-site destination —
    # which is every checkout, and is exactly why that slug exists.
    residual = [d for d in main._degradations(_Store(), healthy)
                if not d.startswith(("libreoffice", "backup"))]
    assert residual == [], residual

    broken = {"store_available": False, "hybrid_sparse_available": False,
              "reranker_available": False, "model_matches_index": False}
    reported = main._degradations(_Store(), broken)
    assert len(reported) >= 4, f"subsystems down but only {reported} reported"
    assert any("rag_store_unavailable" in d for d in reported)
    assert any("encoder_index_mismatch" in d for d in reported)


def test_health_does_not_advertise_languages_the_encoder_cannot_serve():
    """check_health listed twenty languages while running an English-only encoder.

    The multilingual claim was the thing the E5 experiment was run to earn, and
    it lost: recall@6 fell. Advertising it anyway is an unbacked promise in the
    one place an operator would go to check.
    """
    from app import rag as rag_mod

    health = rag_mod.check_health()
    assert "languages_supported" not in health, "the unbacked 20-language claim is back"
    assert health["query_languages_supported"] == ["en"]


# ── passage budget ────────────────────────────────────────────────────────────

def test_snippet_budget_is_spent_by_rank_not_flat():
    """A flat 700-char cap truncated 87% of chunks and dropped 76% of the
    characters retrieved, while k=6 left ~1,800 chars of the payload unspent.
    It also spent as much on the sixth-ranked passage as on the first."""
    from app import rag as rag_mod
    from app.settings import settings

    rows = [{"text": "x" * 9000} for _ in range(6)]
    rag_mod._allocate_snippets(rows)
    lengths = [len(r["text"]) for r in rows]

    assert lengths == sorted(lengths, reverse=True), \
        f"budget must decay with rank, got {lengths}"
    assert lengths[0] > 2 * lengths[-1], \
        f"top hit barely favoured over the tail: {lengths}"
    assert sum(lengths) <= settings.RAG_SNIPPET_BUDGET_CHARS + 64, \
        f"budget overspent: {sum(lengths)}"
    assert all(r["snippet_truncated"] for r in rows)
    assert all(r["full_chars"] == 9000 for r in rows)


def test_a_short_passage_hands_its_unused_budget_back():
    from app import rag as rag_mod

    greedy = [{"text": "x" * 9000} for _ in range(3)]
    rag_mod._allocate_snippets(greedy)
    baseline = len(greedy[0]["text"])

    mixed = [{"text": "x" * 9000}, {"text": "short."}, {"text": "y" * 9000}]
    rag_mod._allocate_snippets(mixed)

    assert mixed[1]["text"] == "short."
    assert mixed[1]["snippet_truncated"] is False
    assert len(mixed[0]["text"]) >= baseline, \
        "budget freed by a short passage was not redistributed"


def test_search_results_are_labelled_with_the_score_they_were_ranked_by():
    """Passages are sorted by rerank_score. Emitting the dense `score` next to
    that order made the number and the rank visibly disagree."""
    src = (APP / "toolkit.py").read_text(encoding="utf-8")
    block = re.search(r"def search_knowledge.*?\n\n\n", src, re.S)
    assert block, "search_knowledge not found"
    assert 'r.get("rerank_score", r.get("score"))' in block.group(0), \
        "search_knowledge no longer prefers the cross-encoder score it sorted by"
    assert '"licence"' in block.group(0), \
        "passages must carry their licence or the model cannot tell BODYE's words " \
        "from Platform prose about BODYE"


# ── grounding gate ────────────────────────────────────────────────────────────

def test_search_knowledge_reports_grounding_not_just_passages():
    """``rag.classify`` existed with five tests and no production caller.

    Retrieval always returns k passages — it has no notion of "nothing here" — so
    an off-topic question produced a payload indistinguishable from a
    well-answered one, and the model had no signal that the six real BODYE passages
    in front of it did not address the question.
    """
    src = (APP / "toolkit.py").read_text(encoding="utf-8")
    block = re.search(r"def search_knowledge.*?\n\n\n", src, re.S)
    assert block, "search_knowledge not found"
    assert "rag.classify(" in block.group(0), \
        "search_knowledge no longer consults the grounding gate"
    assert '"grounding"' in block.group(0)

    from app import toolkit
    for level in ("grounded", "weak", "none", "unavailable"):
        assert level in toolkit._GROUNDING_NOTE, f"no guidance for level {level!r}"
    assert "do NOT cite" in toolkit._GROUNDING_NOTE["weak"]
    # An absent corpus must never read as an absent standard.
    assert "not evidence" in toolkit._GROUNDING_NOTE["unavailable"].lower()


def test_an_unreachable_corpus_is_not_reported_as_an_empty_one(monkeypatch):
    from app import rag as rag_mod

    monkeypatch.setattr(rag_mod, "search", lambda *a, **k: [])
    monkeypatch.setattr(rag_mod, "available", lambda: False)
    assert rag_mod.classify("anything")["level"] == "unavailable"

    monkeypatch.setattr(rag_mod, "available", lambda: True)
    assert rag_mod.classify("anything")["level"] == "none"


# ── usage telemetry ───────────────────────────────────────────────────────────

def test_the_usage_column_split_keeps_the_integrity_record():
    """`messages.tokens` is declared INTEGER and held a JSON blob.

    Measured on the live database: 359 integer rows and 224 JSON rows in the same
    column. SQLite's dynamic typing allowed it, and SUM(tokens) silently skipped
    every JSON row — the per-conversation totals counted 359 of 583 turns.

    The blob is not junk. It is the only production record of the platform's own
    honesty promises: 16 turns carry citation_value_mismatches > 0 and 5 carry
    unresolved_citations > 0. Coercing the column to an integer would have
    destroyed exactly that evidence, which is why the migration MOVES it.
    """
    src = (APP / "conversations.py").read_text(encoding="utf-8")
    assert "_migrate_usage_columns" in src
    assert "ADD COLUMN usage_json TEXT" in src
    assert "ADD COLUMN total_tokens INTEGER" in src
    # Every aggregate reads the derived column, never the overloaded one. Checked
    # on SQL lines only — the docstring above names SUM(tokens) to explain what was
    # wrong, and a test that cannot tell prose from code would forbid saying so.
    sql_lines = [ln for ln in src.splitlines()
                 if "SELECT" in ln.upper() and "SUM(" in ln.upper()]
    assert not [ln for ln in sql_lines if "SUM(tokens)" in ln], \
        "an aggregate still sums the overloaded column"
    assert src.count("SUM(total_tokens)") >= 3

    # The migration runs under init_db's lock and must not re-acquire it: _lock is
    # a plain threading.Lock, and doing so deadlocked the entire suite on import.
    body = re.search(r"def _migrate_usage_columns.*?\n\n\ndef ", src, re.S)
    assert body, "the migration is gone"
    # Statement lines only: the comment inside names `with _lock` precisely to say
    # it must NOT be there, and a literal check cannot tell the two apart.
    assert not [ln for ln in body.group(0).splitlines()
                if ln.strip().startswith("with _lock")], \
        "the migration re-acquires a lock init_db already holds — that deadlocks"


def test_the_turn_telemetry_is_reachable():
    """A promise nobody can check is not a promise.

    citation_value_mismatches was written on every turn and read by nothing.
    """
    src = (APP / "main.py").read_text(encoding="utf-8")
    assert '@app.get("/ops/turns"' in src   # now carries dependencies=_GUARDED
    assert "citation_value_mismatches" in src
    assert "integrity_totals_in_window" in src


def test_the_retrieval_numbers_name_the_environment_that_produced_them():
    """recall@6 0.76 is not reproducible without saying what produced it.

    A retrieval score is a property of corpus + encoder + reranker + library
    versions, not of the repository. requirements.txt carries floors (>=), so two
    checkouts a month apart resolve different fastembed builds and the number
    moves for reasons nobody can see. The lockfile pins what to install; this
    manifest records what the measurement was taken on.
    """
    lock = REPO / "ai-svc" / "requirements.lock.txt"
    assert lock.exists(), "no lockfile — the environment is not reproducible"
    # `ln.strip().startswith("#")`, not `ln.startswith("#")`. The lock is compiled
    # with `uv pip compile --universal` since P6.3 and carries an INDENTED `# via`
    # annotation under each pin — which says which requirement pulled it in, and
    # is how `pymupdf` was found to be in the lock with no requirer at all. An
    # unstripped test read those two-space-indented comments as pins and failed
    # every one of them for having no `==`.
    pinned = [ln for ln in lock.read_text(encoding="utf-8").splitlines()
              if ln.strip() and not ln.strip().startswith("#")]
    assert len(pinned) > 40
    # A PIN, and a marker is not a floor. `--universal` appends environment
    # markers — `uvloop==0.22.1 ; sys_platform != 'win32'` — so the version is
    # still exactly one value; what the marker decides is whether it installs at
    # all. That is what makes one lockfile work on Linux and on Windows.
    assert all("==" in ln for ln in pinned), "a floor, not a pin, is in the lockfile"
    assert not any(">=" in ln.split(";")[0] for ln in pinned), (
        "a floor reached the lockfile — `uv pip compile` emits `==` for every "
        "resolved package, so a `>=` here means the file was hand-edited")

    env = REPO / "data" / "knowledge" / "retrieval_env.json"
    assert env.exists(), "the measured numbers name no environment"
    payload = json.loads(env.read_text(encoding="utf-8"))
    for key in ("recall_at_6", "mrr", "gold_queries", "embedding_model",
                "reranker_model", "fastembed", "qdrant_client"):
        assert payload.get(key), f"{key} missing from the retrieval manifest"
    from app.settings import settings
    assert payload["embedding_model"] == settings.RAG_MODEL, (
        "the manifest records a different encoder than the one configured — the "
        "recorded score does not describe this checkout")


def test_find_cells_is_bounded_and_ranked():
    """A structural filter over 589,838 nodes must bound and rank, or it floods.

    A bare sheet filter on Climate matches ~160,000 cells. Returning them, or
    walking all of them to rank twenty, makes the agent worse — the measured
    lesson from find_levers, where an unranked payload pushed the safety fields
    out of the budget.
    """
    from app import toolkit

    assert toolkit._FIND_CELLS_MAX <= 50
    assert toolkit._FIND_CELLS_SCAN <= 10000
    src = (APP / "toolkit.py").read_text(encoding="utf-8")
    block = re.search(r"def find_cells.*?\n\n\n", src, re.S)
    assert block, "find_cells not found"
    body = block.group(0)
    assert "_reach_cone_all" in body, "results are not ranked by KPI reach"
    assert "scan_capped" in body, "a capped scan must say so"
    # It must refuse a filterless call rather than returning the whole workbook.
    assert "Give at least one filter" in body


# ══════════════════════════════════════════════════════════════════════════════
# Wave 3 / U9 — three wiring invariants, in the same technique as everything
# above: the frontend is read as TEXT, with a regex that must assert it matched.
#
# That is not laziness, it is the only way these can run where they are needed.
# CI's fast job is `pytest` with no node toolchain, no `npm ci` and no build; a
# gate that only runs where `npx` does is a gate that does not run on the push
# that breaks it. The cost is that a rename defeats a regex, so every anchor
# below asserts it matched and names the file it was looking in — the one
# failure mode that must never happen is a pattern quietly matching nothing and
# a parity check comparing two empty sets, which passes.
# ══════════════════════════════════════════════════════════════════════════════


# ── G1: the same wire, one level deeper — the FIELDS ──────────────────────────
#
# `test_the_eight_ndjson_event_types_agree_across_every_face` freezes the eight
# NAMES. This freezes what each one CARRIES, and the two are different contracts
# with different failure modes. An undeclared TYPE is loud: `api.ts` misses it in
# `KNOWN_EVENT_TYPES` and the user gets "Unknown stream event type" where the
# answer belongs. An undeclared FIELD is silent: the JSON arrives, `JSON.parse`
# keeps it, and the boundary that decides what the client may read — `types.ts` —
# simply does not mention it, so every consumer either loses it or reaches for it
# through a cast.
#
# It is not hypothetical. Measured on this branch: `round` and `t` (tool_call),
# `round`, `t` and `ms` (tool_result) shipped on the wire with Wave 0 on
# 2026-08-27; `code` with Wave 1 on 2026-08-28; `card` with Wave 3. Every one of
# them was parsed off the stream and discarded at that boundary until Wave 3
# declared them, which is the whole reason this wave exists. Nothing noticed,
# because nothing was asking.

#: Fields the backend emits and the frontend deliberately does not declare.
#:
#: The same shape as `_FROZEN_EVENT_TYPES` above and for the same reason: a
#: DELIBERATE extra copy, so the exemption has to be typed out loud and cannot be
#: acquired by drifting one face at a time. Both directions of rot are checked
#: below — an entry whose field the frontend HAS since declared fails as stale,
#: and an entry naming a field the backend no longer emits fails too.
#:
#: `done.header` is the only member, measured 2026-08-31 (the figures are in the
#: test's docstring). It ships from `events.done` and is persisted by `main.py`
#: into `messages.header_json`, and the client DOES read it — but structurally,
#: through `turn-model.ts`'s `serverTurnIdFrom`, which says so at its line 150:
#: "Neither `DoneEvent` nor `StoredMessage` declares `header` in types.ts today,
#: [so this reads it] rather than asserting." So this is a knowingly undeclared
#: field with a documented structural reader, not a field nobody noticed — and
#: the exemption is what keeps that distinction checkable, and what makes a
#: SECOND one impossible to acquire quietly. Declaring it is a one-line change to
#: `types.ts` plus a correction to that comment; both files belong to other
#: writers this cycle, and neither is this gate's to edit.
_UNDECLARED_ON_PURPOSE: frozenset[tuple[str, str]] = frozenset({
    ("done", "header"),
})


def _events_py_constructors() -> dict[str, tuple[str, frozenset[str], frozenset[str]]]:
    """``discriminant -> (function, always-emitted, conditionally-emitted)``.

    Read with `ast`, not a regex, because the distinction this returns is
    structural: a key in the constructor's own ``{...}`` literal is on EVERY
    event of that type, and a key written by ``out["k"] = ...`` is written under
    an ``if``. That split IS the optionality contract — `events.py`'s own rule is
    that an unsupplied optional field is *omitted*, never emitted as ``null``, so
    "conditionally emitted" and "declared ``?:``" have to be the same set, or the
    client is guarding a field that is always there, or worse, not guarding one
    that is genuinely sometimes absent.
    """
    tree = ast.parse((APP / "events.py").read_text(encoding="utf-8"))
    out: dict[str, tuple[str, frozenset[str], frozenset[str]]] = {}
    for fn in tree.body:
        if not isinstance(fn, ast.FunctionDef):
            continue
        # The base event is the one dict literal in the function that carries a
        # "type" key. `done`'s `lanes or {}` and `usage or {}` are Dict nodes
        # too, and are excluded by that test rather than by walk order, which
        # `ast.walk` does not promise.
        base: dict[str, ast.expr] = {}
        for node in ast.walk(fn):
            if not isinstance(node, ast.Dict):
                continue
            pairs = {k.value: v for k, v in zip(node.keys, node.values)
                     if isinstance(k, ast.Constant) and isinstance(k.value, str)}
            if "type" in pairs:
                base = pairs
                break
        if not isinstance(base.get("type"), ast.Constant):
            continue
        required = frozenset(base)
        optional = frozenset(
            n.slice.value for n in ast.walk(fn)
            if isinstance(n, ast.Subscript) and isinstance(n.ctx, ast.Store)
            and isinstance(n.slice, ast.Constant) and isinstance(n.slice.value, str)
        ) - required
        out[base["type"].value] = (fn.name, required, optional)
    return out


def _types_ts_interfaces() -> dict[str, tuple[str, frozenset[str], frozenset[str]]]:
    """``discriminant -> (interface, required fields, optional fields)``.

    Comments are stripped first, and only lines indented exactly two spaces
    count: the doc comments in that file are dense enough that a field spelling
    appears in prose, and a nested object type's members are indented four.
    """
    src = (WEB / "lib" / "types.ts").read_text(encoding="utf-8")
    src = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
    src = re.sub(r"//[^\n]*", "", src)
    out: dict[str, tuple[str, frozenset[str], frozenset[str]]] = {}
    for name, body in re.findall(r"export interface (\w+)\s*\{(.*?)\n\}", src, re.S):
        disc = re.search(r'^\s*type:\s*"([a-z_]+)";', body, re.M)
        if not disc:
            continue
        fields = re.findall(r"^\s{2}([A-Za-z_][A-Za-z0-9_]*)(\??):", body, re.M)
        out[disc.group(1)] = (name,
                              frozenset(f for f, q in fields if not q),
                              frozenset(f for f, q in fields if q))
    return out


def test_the_ndjson_event_fields_agree_across_every_face():
    """Every field the backend can emit is declared, with the right optionality.

    Measured 2026-08-31 on this worktree, by walking `events.py` with `ast` and
    `types.ts` with the reader above::

        done          emitted-not-declared ['header']  declared-not-emitted []
        error         []                               []
        evidence      []                               []
        reasoning     []                               []
        status        []                               []
        text          []                               []
        tool_call     []                               []
        tool_result   []                               []

    One gap across eight types, and it is the recorded exemption above.
    Everything else — including all five fields this wave was about — is exact in
    both directions, and the required/optional split matches too.

    Both directions are checked, and the second is not the first restated. A
    field the backend emits and nobody declares is thrown away at the client's
    type boundary. A field TypeScript declares that no constructor can emit is
    the opposite defect, and `types.ts` opens by forbidding it in its own words —
    "Do not add speculative fields" — because a consumer written against one
    compiles, ships, and reads `undefined` forever.
    """
    back = _events_py_constructors()
    front = _types_ts_interfaces()

    assert set(back) == _FROZEN_EVENT_TYPES, (
        f"the `ast` reader found constructors for {sorted(back)}, not the frozen "
        f"eight — if `events.py` changed shape, update this test rather than "
        f"letting it compare a short list")
    missing = sorted(_FROZEN_EVENT_TYPES - set(front))
    assert not missing, f"no discriminated interface in types.ts for: {missing}"

    drift: list[str] = []
    for disc in sorted(_FROZEN_EVENT_TYPES):
        fn, req, opt = back[disc]
        iface, declared_req, declared_opt = front[disc]
        exempt = {f for d, f in _UNDECLARED_ON_PURPOSE if d == disc}
        declared = declared_req | declared_opt

        for f in sorted((req | opt) - declared - exempt):
            drift.append(f"{disc}.{f}: emitted by events.{fn} and declared by no "
                         f"field of {iface} — the client parses it and drops it")
        for f in sorted(declared - (req | opt)):
            drift.append(f"{disc}.{f}: declared on {iface} and emitted by "
                         f"nothing in events.{fn} — a consumer reads undefined")
        for f in sorted((req & declared_opt) - exempt):
            drift.append(f"{disc}.{f}: always emitted (it is in events.{fn}'s own "
                         f"dict literal) but declared optional on {iface}")
        for f in sorted((opt & declared_req) - exempt):
            drift.append(f"{disc}.{f}: emitted only under a condition in "
                         f"events.{fn} but declared REQUIRED on {iface} — "
                         f"`events.py` omits an unsupplied optional rather than "
                         f"sending null, so this field is genuinely absent")

    assert not drift, ("the wire and its TypeScript have drifted:\n  "
                       + "\n  ".join(drift))

    # The exemption cannot rot in either direction.
    stale = sorted((d, f) for d, f in _UNDECLARED_ON_PURPOSE
                   if d in front and f in (front[d][1] | front[d][2]))
    assert not stale, (
        f"types.ts now declares {stale}, so the exemption is obsolete — delete "
        f"the entry from _UNDECLARED_ON_PURPOSE (and, for done.header, the "
        f"paragraph at turn-model.ts:150 that says it is undeclared)")
    unknown = sorted((d, f) for d, f in _UNDECLARED_ON_PURPOSE
                     if d not in back or f not in (back[d][1] | back[d][2]))
    assert not unknown, (
        f"_UNDECLARED_ON_PURPOSE exempts {unknown}, which no constructor in "
        f"events.py emits any more — an exemption for a field that is gone hides "
        f"the next one that arrives")


# ── G2: one string, two locales ───────────────────────────────────────────────

def test_every_ui_string_exists_in_every_locale():
    """"Every new string goes through `useI18n` (en/es)" was a rule with no gate.

    Measured 2026-08-31, `web/src/lib/i18n.tsx`: **238 keys in `en`, 238 in `es`,
    the sets identical, no duplicate key in either** — and nothing checked it.
    The contract held by care alone, across ~24 sections of a 772-line file.

    It cannot be checked through `translate()`, and `i18n.tsx` records both
    reasons where the affordance for this gate was added (the comment above
    `DICTIONARIES`): `translate` takes a key and returns a string, so it cannot
    enumerate — a missing key is not ambiguous, it is unreachable; and value
    equality is not absence, because 10 of the 238 keys hold the SAME string in
    both dictionaries on purpose (`time.min`, `graph.dag`,
    `trajectory.durationMs`, `integrity.chipAria`, ...), so a gate built on it
    would report ten defects on its first day. Hence the key SETS, read here off
    the two literals.

    What a failure means, concretely: `translate` falls back locale -> `en` ->
    the key itself, so a key missing from `es` does not blank a label — it prints
    the English string to a Spanish reader, silently, in a product whose
    `DEFAULT_LOCALE` is `es`. The fallback is what stops that being fatal; this
    is what stops it shipping.

    The locale list is read from `LOCALES` rather than hard-coded, so a third
    language is covered the moment it is declared instead of needing somebody to
    remember this file.
    """
    src = (WEB / "lib" / "i18n.tsx").read_text(encoding="utf-8")

    locales = re.search(r"export const LOCALES: Locale\[\] = \[(.*?)\];", src)
    assert locales, "web/src/lib/i18n.tsx no longer declares `export const LOCALES`"
    names = re.findall(r'"([a-z-]{2,5})"', locales.group(1))
    assert len(names) >= 2, (
        f"LOCALES parsed as {names} — a one-locale read makes the comparison "
        f"below vacuous, so this is a broken anchor, not a passing gate")

    dicts: dict[str, list[str]] = {}
    for loc in names:
        # Anchor: `const en: Record<string, string> = {` at column 0, closed by
        # `\n};`. A dictionary that becomes a spread, a merge or an import fails
        # here by name instead of silently yielding an empty key set.
        block = re.search(r"\nconst " + re.escape(loc) +
                          r": Record<string, string> = \{(.*?)\n\};", src, re.S)
        assert block, (
            f"i18n.tsx lists {loc!r} in LOCALES but declares no "
            f"`const {loc}: Record<string, string> = {{...}}` dictionary")
        keys = re.findall(r'^\s{2}"([^"]+)":', block.group(1), re.M)
        assert len(keys) > 200, (
            f"only {len(keys)} keys parsed out of the {loc!r} dictionary; 238 "
            f"were measured on 2026-08-31, so the anchor is reading the wrong "
            f"thing rather than the dictionary having shrunk by 90%")
        # A duplicate key is legal TypeScript and the LAST one wins, so the
        # earlier value is dead and the two dictionaries can be the same SIZE
        # while one of them silently answers with the wrong string.
        dupes = sorted({k for k in keys if keys.count(k) > 1})
        assert not dupes, f"duplicate keys in the {loc!r} dictionary: {dupes}"
        dicts[loc] = keys

    ref = names[0]
    for loc in names[1:]:
        only_ref = sorted(set(dicts[ref]) - set(dicts[loc]))
        only_loc = sorted(set(dicts[loc]) - set(dicts[ref]))
        assert not only_ref and not only_loc, (
            f"the {ref!r} and {loc!r} dictionaries disagree.\n"
            f"  in {ref!r}, missing from {loc!r} (a {loc!r} reader silently gets "
            f"the {ref!r} string): {only_ref}\n"
            f"  in {loc!r}, missing from {ref!r} (unreachable — `translate` falls "
            f"back to {ref!r}, never the other way): {only_loc}")


# ── G3: a card the client has no view for ─────────────────────────────────────

def _card_kinds() -> frozenset[str]:
    from app import events
    kinds = frozenset(events.CARD_KINDS)
    assert kinds, "events.CARD_KINDS is empty — update this test"
    return kinds


def _tool_views() -> frozenset[str]:
    """The card keys `ToolResultView.tsx` can actually render.

    Anchor: `const TOOL_VIEWS` — the same literal four backend test modules in
    `ai-svc/tests/` already locate by that exact string, which is why U5 kept the
    name after measuring the alternative (15 failed with `CARD_VIEWS`, 5 with the
    name kept and only the keys re-keyed). Renaming it is a five-file edit, and
    this is now the fifth.
    """
    src = (WEB / "components" / "ToolResultView.tsx").read_text(encoding="utf-8")
    block = re.search(r"const TOOL_VIEWS[^=]*=\s*\{(.*?)\n\};", src, re.S)
    assert block, ("web/src/components/ToolResultView.tsx no longer declares "
                   "`const TOOL_VIEWS` as an object literal — update this test")
    keys = frozenset(re.findall(r"^\s{2}([A-Za-z_][A-Za-z0-9_]*):",
                                block.group(1), re.M))
    assert keys, "TOOL_VIEWS parsed as empty — the anchor matched the wrong block"
    return keys


def _statically_declared_cards() -> dict[str, frozenset[str]]:
    """Every card literal reachable inside a spec's ``presentation_meta``.

    Static, and paired with a real call in the test, because neither alone is
    honest. A call exercises ONE branch: ``{"card": "kpis" if groups else
    "generic"}`` would probe as ``generic`` and the ``kpis`` half would never be
    seen. A static read catches both branches but cannot follow indirection. So
    the static union must CONTAIN what a real call returns — asserted below — and
    the union is what the parity check runs over.

    **That pairing earned itself on its first run.** The first draft of this
    reader looked only inside the function body, and the dynamic half immediately
    reported ``['graph', 'kpis']`` missing: 2 of the 5 declarations return a
    MODULE-level constant (``compliance.py:1614`` ``_TRACE_IMPACT_CARD =
    "graph"``, ``file_reading.py:1840`` ``_KPI_BREAKDOWN_CARD = "kpis"``) rather
    than a literal. Module-scope ``NAME = "literal"`` bindings are resolved below
    because of it. A static reader on its own would have reported clean parity
    over three declarations and silently ignored the other two.
    """
    kinds = _card_kinds()
    found: dict[str, frozenset[str]] = {}
    for path in sorted((APP / "tool_specs").glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        wanted = {kw.value.id
                  for node in ast.walk(tree) if isinstance(node, ast.Call)
                  for kw in node.keywords
                  if kw.arg == "presentation_meta" and isinstance(kw.value, ast.Name)}
        if not wanted:
            continue
        # Module-scope string constants, so `_TRACE_IMPACT_CARD` resolves. Only
        # top-level single-target assignments: anything conditional or nested is
        # precisely the indirection the dynamic half exists to catch, and
        # guessing at it here would make this reader claim a coverage it has not
        # got.
        consts = {t.id: n.value.value
                  for n in tree.body if isinstance(n, ast.Assign)
                  and isinstance(n.value, ast.Constant)
                  and isinstance(n.value.value, str)
                  for t in n.targets if isinstance(t, ast.Name)}
        for fn in ast.walk(tree):
            if not isinstance(fn, ast.FunctionDef) or fn.name not in wanted:
                continue
            cards = {v.value
                     for n in ast.walk(fn) if isinstance(n, ast.Dict)
                     for k, v in zip(n.keys, n.values)
                     if isinstance(k, ast.Constant) and k.value == "card"
                     and isinstance(v, ast.Constant) and isinstance(v.value, str)}
            # Indirection insurance: any exact card-kind string anywhere in the
            # body counts too, so `kind = "compliance"; return {"card": kind}` is
            # not invisible here. Exact equality only — a docstring that
            # discusses graphs is not a `graph` card.
            cards |= {n.value for n in ast.walk(fn)
                      if isinstance(n, ast.Constant) and isinstance(n.value, str)
                      and n.value in kinds}
            # ...and any module constant the body NAMES whose value is a kind.
            cards |= {consts[n.id] for n in ast.walk(fn)
                      if isinstance(n, ast.Name) and n.id in consts
                      and consts[n.id] in kinds}
            found[f"{path.name}:{fn.name}"] = frozenset(cards)
    return found


def test_every_card_a_tool_can_declare_has_a_view_to_land_in():
    """R3's registry property, extended across the language boundary.

    A card with no view is the same defect as "in the Set, missing from the
    switch": the payload arrives, `cardView` finds nothing, and the reader who
    expanded that row gets a JSON dump in a 200px box instead of the panel the
    tool asked for. The backend cannot catch it — `events.tool_result` validates
    a card against `CARD_KINDS` and knows nothing about which of the seven the
    client can draw.

    Measured 2026-08-31::

        sorted(events.CARD_KINDS)
          -> ['compliance', 'generic', 'graph', 'kpis', 'options', 'recalc', 'text']
        TOOL_VIEWS keys
          -> {'graph', 'kpis', 'options', 'recalc', 'text'}
        presentation_meta declarations (5 of 27 specs)
          -> change_plan: recalc · kpi_breakdown: kpis
             list_component_options: options · read_result: text
             trace_impact: graph

    Note what is deliberately NOT asserted: ``CARD_KINDS <= TOOL_VIEWS |
    {"generic"}``. `compliance` is minted and unclaimed — in the vocabulary,
    declared by no spec, drawn by no view — and that is a legitimate state.
    Minting a key ahead of its producer and its view costs nothing; SHIPPING a
    card no view can render costs a user the payload. So the containment is
    asserted in the direction where the cost lands, and the other direction gets
    the weaker check that no view is keyed on something the wire can never carry
    — which is also the check that catches a half-finished re-key, where
    `TOOL_VIEWS` still holds tool NAMES.
    """
    kinds = _card_kinds()
    views = _tool_views()

    # The client's mirror of the vocabulary — same family as the `Lane` and
    # `EventType` unions this file already pins, and the thing that decides which
    # cards an editor offers as completions.
    #
    # READ FROM `ALL_CARD_KINDS`, NOT FROM THE UNION. The client used to spell the
    # twelve twice — once as a `type CardKind = "a" | "b" | …` union and once,
    # partially, in a hand-typed list inside its own test, which had EIGHT of them
    # and so left four kinds outside the client's own guard. The union is now
    # DERIVED (`type CardKind = (typeof ALL_CARD_KINDS)[number]`) so the type and
    # every runtime check come from one literal.
    #
    # That change broke this assertion, which parsed quoted literals out of the
    # union and found none — a true failure, and the reason it is worth recording:
    # de-duplicating on one side of a cross-layer contract silently blinds the
    # guard on the other side. The guard is what keeps `events.CARD_KINDS` and the
    # client in step; it follows the literal to where the literal now lives.
    types_src = (WEB / "lib" / "types.ts").read_text(encoding="utf-8")
    literal = re.search(r"export const ALL_CARD_KINDS = \[(.*?)\] as const;",
                        types_src, re.S)
    assert literal, (
        "web/src/lib/types.ts no longer declares `export const ALL_CARD_KINDS = "
        "[...] as const` — the client's single source for the card vocabulary. If "
        "it moved, move this check with it; do NOT delete the check, it is what "
        "stops `events.CARD_KINDS` and the client drifting apart.")
    mirrored = set(re.findall(r'"([a-z_]+)"', literal.group(1)))
    assert mirrored == set(kinds), (
        f"kinds in events.CardKind but not types.ts: {sorted(set(kinds) - mirrored)}; "
        f"the reverse: {sorted(mirrored - set(kinds))}")

    # And the union is still DERIVED from that literal rather than re-typed beside
    # it. Without this, someone "restoring" the explicit union would satisfy every
    # assertion above while reintroducing exactly the second copy that let the
    # client's own guard fall four kinds behind.
    union = re.search(r"export type CardKind =(.*?);", types_src, re.S)
    assert union, "web/src/lib/types.ts no longer declares `export type CardKind`"
    assert "ALL_CARD_KINDS" in union.group(1), (
        "`CardKind` is spelled out again instead of being derived from "
        "`ALL_CARD_KINDS`. Two copies of one vocabulary is how the client's guard "
        f"came to cover 8 of 12 kinds. Union body: {union.group(1).strip()[:200]!r}")

    assert views <= kinds, (
        f"TOOL_VIEWS is keyed on {sorted(views - kinds)}, which `events.py` will "
        f"never put on the wire — either the re-key from tool NAMES to cards is "
        f"half done, or a card kind was renamed on one side only. Those views are "
        f"unreachable: `cardView` looks the wire's `card` up in this table.")

    static = _statically_declared_cards()
    assert static, (
        "no `presentation_meta=` declaration found anywhere in app/tool_specs/. "
        "Five were measured on 2026-08-31; with none, every tool result falls "
        "back to `generic` and the five working views in ToolResultView.tsx are "
        "unreachable — which is the state this wave existed to end.")

    # What a real call returns, through the production path
    # (`presentation_meta_for` answers `{}` on a raise, exactly as in `brain.py`).
    import app.tool_specs  # noqa: F401 — importing registers all 27 specs
    from app import tool_spec

    live: dict[str, str] = {}
    for name in sorted(tool_spec.REGISTRY.names()):
        spec = tool_spec.REGISTRY.get(name)
        if spec.presentation_meta is None:
            continue
        card = tool_spec.presentation_meta_for(spec, {}, {}).get("card")
        if card is None:
            continue
        assert isinstance(card, str) and card in kinds, (
            f"{name}.presentation_meta returned card {card!r}, which is not one "
            f"of {sorted(kinds)} — `events.tool_result` DROPS it and logs a "
            f"warning, so the payload silently renders `generic`")
        live[name] = card

    declared = frozenset().union(*static.values())
    assert set(live.values()) <= declared, (
        f"a real call returned {sorted(set(live.values()) - declared)}, which the "
        f"static reader in `_statically_declared_cards` found in no "
        f"`presentation_meta` body. The card is reached by indirection this test "
        f"cannot follow, so the static half has stopped covering the branches the "
        f"dynamic half misses — update the reader.")

    orphans = sorted(declared - views - {"generic"})
    assert not orphans, (
        f"these cards can be declared by a tool and have no entry in "
        f"ToolResultView.tsx's TOOL_VIEWS: {orphans}. The wire accepts them (they "
        f"are in CARD_KINDS), so they reach the client, `cardView` returns "
        f"undefined, and the reader who expanded that row gets the raw-JSON "
        f"fallback instead of the view the tool asked for. Declared by: "
        + "; ".join(f"{fn} -> {sorted(cards & set(orphans))}"
                    for fn, cards in sorted(static.items())
                    if cards & set(orphans)))


# ── corpus provenance, part two: the Platform documents (R2.1, 2026-09-07) ─────────
#
# WHY ONLY "Platform repo docs". A blanket "every non-http url must resolve" was the
# first shape of this guard and it is wrong. Measured: 32 `course_materials`
# chunks carry urls like "11 Passivhaus Building Certification Criteria.pdf p.44"
# — a citation label naming a page of a licensed PDF that lives in the gitignored
# `raw/`, not a path anyone can open. Those are legitimate. "Platform repo docs" is the
# one source whose `url` is, by construction in `data/rag/acquire_repo_docs.py`, a
# repository-relative path — so it is the one source where non-existence is a
# defect rather than a different citation convention.
#
# WHAT THIS CAUGHT. `acquire_repo_docs.INCLUDE` recorded on 2026-08-27 that two
# aspirational strategy essays had been dropped, because one of them put the
# invented figure "Increasing South glazing g-value from 0.50 to 0.62 reduces
# heating demand by 2.1 kWh/(m2a)" one retrieval away from an answer. The list was
# edited; the shipped corpus never was. Measured before the repair: 31 of 33 "Platform
# repo docs" chunks cited files that no longer existed, including all 12 Blueprint
# chunks — two of which carried that sentence verbatim, retrievable and citable
# against a platform whose first guardrail is that numbers come from tools.
# Deleting a source document does not delete its passages. Only re-chunking does,
# and nothing was watching the gap between the two.

def _arx_repo_chunks() -> list[dict]:
    chunks = REPO / "data" / "knowledge" / "chunks.jsonl"
    if not chunks.exists():
        pytest.skip("corpus not built in this checkout")
    out = []
    for line in chunks.open(encoding="utf-8"):
        c = json.loads(line)
        if c.get("source") == "Platform repo docs":
            out.append(c)
    return out


def test_every_arx_repo_doc_chunk_cites_a_file_that_exists():
    """A citable passage whose source file was deleted is unreviewable by anyone.

    Nobody can check what it says against the document it claims to come from,
    because the document is gone — and the passage keeps answering questions.
    """
    chunks = _arx_repo_chunks()
    assert chunks, "the corpus carries no 'Platform repo docs' chunks at all"
    dead = sorted({c["url"] for c in chunks if not (REPO / c["url"]).exists()})
    assert not dead, (
        f"{len(dead)} Platform repo document(s) cited by the corpus no longer exist: {dead}. "
        "Re-chunk with: python data/rag/rebuild_source.py --rebuild-repo-docs, "
        "then re-embed (data.rag.embed_index) with the backend stopped.")


def test_the_arx_repo_source_holds_exactly_the_documents_include_names():
    """The corpus and `INCLUDE` must agree in BOTH directions.

    One direction catches a document that was removed from the list but left in the
    index — the 2026-08-27 drift. The other catches one added to the list and never
    ingested, which is the failure `acquire_repo_docs.run()` already refuses to
    perform silently, but only for whoever remembers to run it.
    """
    from data.rag.acquire_repo_docs import INCLUDE

    in_corpus = {c["doc_id"] for c in _arx_repo_chunks()}
    expected = {f"repo:{rel}" for rel in INCLUDE}
    stale = sorted(in_corpus - expected)
    missing = sorted(expected - in_corpus)
    assert not stale and not missing, (
        f"corpus and acquire_repo_docs.INCLUDE disagree.\n"
        f"  indexed but no longer listed ({len(stale)}): {stale}\n"
        f"  listed but never indexed ({len(missing)}): {missing}\n"
        "Editing INCLUDE does not change the shipped corpus; re-chunk and re-embed.")


# ── one model, one protocol (R2.11, 2026-09-07) ───────────────────────────────
#
# "query: " / "passage: " is E5's asymmetric protocol. BGE — the shipped encoder —
# puts an instruction on the query side only and never on the document side, so for
# `BAAI/bge-small-en-v1.5` both prefixes are the empty string.
#
# `app/data.py` was applying BOTH E5 prefixes to the certified-component index while
# running BGE: "passage: " on all 1,441 component names and "query: " on every
# component search. `data/rag/embed_index.py` had already been made model-aware for
# the main corpus; the component index is the copy that was missed. A rule written
# out by hand in three places is a rule that gets fixed in two, so it now lives once,
# in `settings`, and these guards keep the hand-written form from coming back.

def test_the_component_index_takes_its_prefixes_from_the_model_not_from_a_literal():
    """Both sides of the component index must read `settings`, not a typed string.

    AST rather than a text search: the words appear in the explanatory comments
    around the code (including this file's own), and a guard that matches its own
    prose is a guard that passes with the defect restored.
    """
    src = (REPO / "ai-svc" / "app" / "data.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    literals = [
        (node.lineno, node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
        and node.value.strip() in {"query:", "passage:"}
    ]
    assert not literals, (
        f"app/data.py hard-codes an encoder prefix at line(s) "
        f"{[ln for ln, _ in literals]}: {[v for _, v in literals]}. "
        "Use settings.RAG_QUERY_INSTRUCTION / settings.RAG_DOC_INSTRUCTION — the "
        "prefix is a property of the model, and the shipped model wants neither.")


def test_the_two_halves_of_the_encoder_protocol_agree_with_each_other():
    """A document prefix without a query prefix (or the reverse) is a broken pair.

    E5 wants both. BGE wants neither. One without the other means every stored
    vector is offset from every query vector by a constant nothing accounts for.
    """
    from app.settings import settings

    q, d = settings.RAG_QUERY_INSTRUCTION, settings.RAG_DOC_INSTRUCTION
    assert bool(q) == bool(d), (
        f"asymmetric encoder protocol: query prefix {q!r}, document prefix {d!r}. "
        "Set both (E5) or neither (BGE).")
    if "e5" not in settings.RAG_MODEL.lower():
        assert q == "" and d == "", (
            f"{settings.RAG_MODEL} is not an E5 model but carries prefixes "
            f"{q!r}/{d!r}; those belong to E5's asymmetric protocol.")


def test_the_component_index_embeds_what_the_settings_say(monkeypatch):
    """Exercise the real `_ensure_embeddings` and read back what it asked to embed.

    The Store is built with ``__new__`` and given the two attributes the method
    touches — `components` (a list of the same plain dicts production loads from
    `master_components.csv`) and the `_comp_*` cache slots. The METHOD under test is
    the production one, unmodified; only the dataset is small.
    """
    from app import data as data_mod

    seen: dict[str, list[str]] = {}

    class _Recorder:
        model_name = "fake"

        def __init__(self, *a, **kw):
            pass

        def embed(self, texts, **kw):
            seen["docs"] = list(texts)
            import numpy as np
            return iter([np.array([0.1, 0.2], dtype="float32") for _ in seen["docs"]])

    import fastembed
    monkeypatch.setattr(fastembed, "TextEmbedding", _Recorder)
    monkeypatch.setattr(data_mod.settings, "RAG_DOC_INSTRUCTION", "")

    store = data_mod.Store.__new__(data_mod.Store)
    store.components = [{"name": "Passivhaus window X", "manufacturer": "Acme",
                         "type": "window"}]
    store._comp_embeddings = None
    store._comp_embedder = None
    store._ensure_embeddings()

    assert seen["docs"] == ["Passivhaus window X Acme window"], (
        f"the component index embedded {seen['docs']!r}; with an empty document "
        "instruction it must embed the component text and nothing else.")

    monkeypatch.setattr(data_mod.settings, "RAG_DOC_INSTRUCTION", "passage: ")
    store._comp_embeddings = None
    store._ensure_embeddings()
    assert seen["docs"] == ["passage: Passivhaus window X Acme window"], (
        "the document instruction is not reaching the embedded text at all, so "
        "switching to an E5 encoder would silently index without its prefix")


# ── one licence list, two languages (R2.6, 2026-09-07) ───────────────────────
#
# `SOURCES.md` has always said the PHPP manual, the MosArt course material and the
# PHPP templates are licensed rather than owned, and may be surfaced only as short
# attributed snippets. That sentence is now enforced in two places, which is two
# places it can drift: `rag.LICENSED_SNIPPET_LICENCES` decides how much text a
# passage may show, and `web/src/lib/lanes.ts` decides whether the reader is told.
# A label in one and not the other means either a licensed quote at full length or
# a licensed quote with nothing on it saying so.

def test_the_two_licence_lists_agree():
    from app.rag import LICENSED_SNIPPET_LICENCES

    src = (WEB / "lib" / "lanes.ts").read_text(encoding="utf-8")
    block = re.search(r"LICENSED_LICENCES\s*=\s*\[(.*?)\]", src, re.S)
    assert block, "LICENSED_LICENCES not found in web/src/lib/lanes.ts"
    web_side = set(re.findall(r'"([^"]+)"', block.group(1)))
    assert web_side == set(LICENSED_SNIPPET_LICENCES), (
        f"backend says {sorted(LICENSED_SNIPPET_LICENCES)}, frontend says "
        f"{sorted(web_side)} — a label in only one is either an unbadged licensed "
        "quote or an unclamped one")


def test_every_licence_label_the_corpus_carries_is_a_decision():
    """A new licensed source must not arrive as an unrestricted one by default.

    `_snippet_ceiling` treats an unknown label as unrestricted, on purpose: a
    guessed ceiling is a policy nobody chose. That default is only safe while
    somebody notices the arrival, which is what this does.
    """
    from app.rag import LICENSED_SNIPPET_LICENCES

    chunks = REPO / "data" / "knowledge" / "chunks.jsonl"
    if not chunks.exists():
        pytest.skip("corpus not built in this checkout")
    labels = set()
    for line in chunks.open(encoding="utf-8"):
        labels.add(json.loads(line).get("licence") or "")

    known = set(LICENSED_SNIPPET_LICENCES) | {"public", "passipedia-free", "internal"}
    unknown = sorted(labels - known)
    assert not unknown, (
        f"the corpus carries licence label(s) {unknown} that no snippet policy "
        "names. Decide whether they are licensed (add them to "
        "rag.LICENSED_SNIPPET_LICENCES and web/src/lib/lanes.ts) or unrestricted "
        "(add them to the `known` set here) — the current default is unrestricted.")


# -- parked, and the test that says so (W4.12) ---------------------------------
#
# PARKED, AND THE TEST THAT SAYS SO.
#
# `CLAUDE.md` lists `data/schema.sql` as "parked, not wired", and
# `docs/architecture.md` says the same. A sentence in a document is not a
# constraint: the ISO 52016-1
# engine is importable, `app/engine.py` sits beside `app/toolkit.py`, and the
# day one tool reaches for it the platform starts answering a customer's
# question about THEIR workbook with a number computed from a MODEL of a
# building. That is the one substitution the whole product exists to refuse, and
# nothing but a reviewer's memory currently prevents it.
#
# A surrogate of the ISO engine is not a surrogate of a customer's workbook.

#: The modules the agent layer must never reach for. These are not broken and
#: not unfinished -- they are a different answer to the same question, and the
#: platform's promise is about which answer it gives.
PARKED_MODULES = frozenset({
    "engine", "engine_hourly", "certification_pack", "uncertainty",
})

#: NOT in that set, and the first version of this guard had it there wrongly:
#: ``design_search`` is a LIVE feature -- ``search_design`` is one of the 28
#: tools, and it reaches the workbook through ``phpp_graph_eval``, never through
#: ``engine``. The guard reported it on the first run, which is the only reason
#: this comment is accurate rather than confident.
_NOT_PARKED_DESPITE_THE_NAME = ("design_search",)

#: The one function name that means "compute the building from a model".
PARKED_CALLS = frozenset({"build_and_calculate"})

#: Everything that runs inside a turn. `toolkit.py` executes the tools,
#: `tool_specs/` declares them, `harness/` shapes the payloads, `brain.py` runs
#: the loop.
def _agent_layer_modules() -> list[Path]:
    out = [APP / "toolkit.py", APP / "brain.py"]
    for directory in (APP / "tool_specs", APP / "harness"):
        out.extend(sorted(directory.rglob("*.py")))
    return [p for p in out if p.exists()]


def test_the_agent_layer_has_modules_to_check():
    """An empty file list would make every guard below vacuously green."""
    modules = _agent_layer_modules()
    assert len(modules) >= 10, f"only found {len(modules)} agent-layer modules"
    assert (APP / "toolkit.py") in modules


def _local_imports(path: Path) -> set[str]:
    """The `app.*` modules `path` imports, by bare name.

    Parsed from the AST, not grepped. A grep for `engine` matches this test's own
    explanation, the word in a docstring, and `phpp_graph_eval`'s prose about
    what it is NOT. Four guards on this branch passed while the behaviour they
    described had been deleted, because they were reading their own comments.
    """
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except SyntaxError:  # pragma: no cover - a broken module fails louder elsewhere
        return set()
    out: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if node.level:                       # from . import x / from .x import y
                if node.module:
                    out.add(node.module.split(".")[-1])
                out.update(a.name for a in node.names)
            elif node.module and node.module.startswith("app."):
                out.add(node.module.split(".")[-1])
                out.update(a.name for a in node.names)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("app."):
                    out.add(alias.name.split(".")[-1])
    return out


def _import_graph() -> dict[str, set[str]]:
    return {p.stem: _local_imports(p) for p in APP.rglob("*.py")}


@pytest.mark.parametrize("path", _agent_layer_modules(),
                         ids=lambda p: str(p.relative_to(APP)))
def test_the_agent_layer_does_not_import_the_parked_engine(path):
    """Direct imports, and the scope is deliberate.

    A TRANSITIVE guard was tried first and is worthless here: 129 of the app's
    modules are reachable from the agent layer, which is very nearly all of them,
    so "can it reach `engine`?" answers yes for a reason that has nothing to do
    with whether a tool computes anything. `toolkit` -> `phpp_graph_eval` ->
    `phpp_importer` -> `engine` exists because the IMPORTER maps a workbook onto
    `engine.Building` -- a data model, not a calculation.

    What matters is the CALL, and the two guards below are about that.
    """
    found: list[str] = []
    for name in _local_imports(path):
        if name in PARKED_MODULES:
            found.append(name)
    assert not found, (
        f"{path.relative_to(REPO)} imports the parked engine: {sorted(set(found))}. "
        "A KPI comes from the customer's workbook, never from a model of a building.")


#: The wrapper key `error_scanner` puts its engine result under. If it reaches a
#: tool payload, a number computed from a MODEL of the building has been handed
#: to the agent as if it came from the customer's workbook.
#:
#: JUST THE WRAPPER, and the first version of this list was wrong to hold more.
#: `specific_heating_demand_kwh_m2` is NOT an engine name -- `toolkit.py:3853`
#: reads that same key out of `phpp_graph_eval.evaluate_designs`, which is the
#: LibreOffice path. The two producers share a vocabulary, which is exactly what
#: made the `export_answer` defect possible (a PHPP tool payload piped into the
#: ISO-52016 renderer, `toolkit.py:4661`) and exactly why a guard keyed on those
#: names would cry wolf on the correct code and be deleted.
ENGINE_KPI_KEYS = frozenset({"engine_kpis"})


def test_audit_file_does_not_hand_the_error_scanner_a_climate():
    """THE ONE THAT MATTERS, and it is one keyword argument wide.

    `error_scanner.scan_file(path, climate_uid=...)` runs
    `phpp_importer.build_and_calculate` -- the parked ISO 52016-1 engine, on a
    Building extracted from the workbook -- and passes the result to seven rules
    (C01, C02, C03, C05, C06, C07, D08) that emit findings like

        "Specific heating demand is 23.4 kWh/(m2a) - exceeds the PH Classic
         limit of 15."

    with `confidence=CONFIDENCE_HIGH`. That is a pass/fail verdict on a number
    that never went near LibreOffice, never went behind `verified_baseline`, and
    is not the customer's own formula result. It is precisely the substitution
    `CLAUDE.md` forbids twice over: a KPI that did not come from a tool that
    recalculates the workbook, and an estimate wearing certification language.

    Today `toolkit.audit_file` calls `scan_file(path)` with no climate, so none
    of it fires. The distance between the platform's promise and breaking it is
    one keyword argument, added in good faith by someone who wants Category C
    findings to work. This test is that distance, written down.
    """
    tree = ast.parse((APP / "toolkit.py").read_text(encoding="utf-8"))
    calls = [
        node for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
        and node.func.attr == "scan_file"
    ]
    assert calls, "toolkit.py no longer calls error_scanner.scan_file — update this test"
    for call in calls:
        assert len(call.args) <= 1, (
            f"toolkit.py:{call.lineno} passes a positional climate to scan_file")
        supplied = {kw.arg for kw in call.keywords}
        assert "climate_uid" not in supplied, (
            f"toolkit.py:{call.lineno} hands error_scanner a climate, which turns on "
            "the seven rules that judge the workbook against an ISO 52016-1 number "
            "computed from a MODEL of the building. See this test's docstring.")


def test_the_climate_argument_still_exists_to_be_guarded():
    """Anti-vacuity. If `scan_file` lost its `climate_uid` parameter the guard
    above would pass for the wrong reason, and stay passing after someone
    reintroduced the engine run under a different name."""
    tree = ast.parse((APP / "error_scanner.py").read_text(encoding="utf-8"))
    fn = next(n for n in ast.walk(tree)
              if isinstance(n, ast.FunctionDef) and n.name == "scan_file")
    assert "climate_uid" in {a.arg for a in fn.args.args}, (
        "error_scanner.scan_file no longer takes climate_uid — the engine run has "
        "moved, and the guard above is now watching a door that is not there")


def test_no_tool_payload_carries_an_engine_kpi():
    """The second half of the same promise: even if the engine ran, its numbers
    must not travel. Read off `toolkit.py`'s source rather than a live call,
    because reproducing the climate path here would mean running the engine."""
    src = (APP / "toolkit.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    literals = {
        node.value for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    }
    # Docstrings are literals too, and this file's own explanations name the key.
    docstrings = {
        node.value.value for node in ast.walk(tree)
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
    }
    leaked = sorted((literals - docstrings) & ENGINE_KPI_KEYS)
    assert not leaked, f"toolkit.py names engine KPI keys in its payloads: {leaked}"


@pytest.mark.parametrize("path", _agent_layer_modules(),
                         ids=lambda p: str(p.relative_to(APP)))
def test_the_agent_layer_does_not_call_the_engine_entry_point(path):
    """The import guard is not enough on its own: a late `importlib` or a
    re-export would carry the call in without an import node naming it."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    called = {
        node.func.id if isinstance(node.func, ast.Name) else node.func.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, (ast.Name, ast.Attribute))
    }
    assert not (called & PARKED_CALLS), (
        f"{path.relative_to(REPO)} calls {sorted(called & PARKED_CALLS)}")


#: Tool names that would put an engine result in front of a customer. None has
#: existed since the Fase 3 gold set was rewritten; this is what keeps it so.
PARKED_TOOL_NAMES = frozenset({
    "run_energy_model", "optimize_design", "benchmark_design", "calculate",
})


def test_no_tool_offers_the_engine_to_the_model():
    """The catalogue is what the model can reach. A parked module with a tool
    schema is not parked."""
    from app.tool_schemas import TOOLS

    names = {t["function"]["name"] if "function" in t else t["name"] for t in TOOLS}
    assert len(names) >= 20, f"the catalogue collapsed to {len(names)} tools"
    assert not (names & PARKED_TOOL_NAMES), (
        f"the model can call {sorted(names & PARKED_TOOL_NAMES)}")


#: The four engine routes. They are reachable on the backend by design (see
#: W4.13); what must stay true is that the PRODUCT does not lead a user into
#: them.
ENGINE_ROUTES = ("/calculate", "/report", "/certification/generate-pack",
                 "/scan-errors")


def _strip_ts_comments(src: str) -> str:
    """Remove `//` and `/* */` comments without touching string literals.

    Needed in both directions. A guard that greps raw source trips on
    `export-answer.ts`, which mentions `app/report.py` in a block comment and
    calls nothing -- and a guard that trips on prose gets deleted, not fixed.
    """
    out: list[str] = []
    i, n = 0, len(src)
    quote: str | None = None
    while i < n:
        ch = src[i]
        if quote:
            out.append(ch)
            if ch == chr(92):
                if i + 1 < n:
                    out.append(src[i + 1])
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in "'" + chr(34) + chr(96):
            quote = ch
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < n and src[i + 1] == "/":
            while i < n and src[i] != chr(10):
                i += 1
            continue
        if ch == "/" and i + 1 < n and src[i + 1] == "*":
            i = src.find("*/", i + 2)
            i = n if i == -1 else i + 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def test_the_comment_stripper_keeps_code_and_drops_prose():
    """The guard below is only as good as this, so it is checked directly."""
    nl = chr(10)
    src = ('// calls /calculate one day' + nl +
           '/* see app/report.py */' + nl +
           'fetch("/calculate");' + nl +
           'const s = "// not a comment";' + nl)
    stripped = _strip_ts_comments(src)
    assert 'fetch("/calculate")' in stripped
    assert "one day" not in stripped
    assert "app/report.py" not in stripped
    assert "// not a comment" in stripped, "a string literal was eaten"


@pytest.mark.parametrize("route", ENGINE_ROUTES)
def test_the_frontend_never_calls_an_engine_route(route):
    """`web/` talks to the agent. If a component starts posting to `/calculate`,
    a user sees an ISO 52016-1 number in a product whose whole claim is that the
    number came out of their own spreadsheet."""
    offenders = []
    for path in sorted(WEB.rglob("*.ts")) + sorted(WEB.rglob("*.tsx")):
        code = _strip_ts_comments(path.read_text(encoding="utf-8"))
        for quote in (chr(34), "'", chr(96)):
            if quote + route in code:
                offenders.append(str(path.relative_to(REPO)))
                break
    assert not offenders, f"{route} is called from {offenders}"


def test_the_frontend_scan_reads_actual_files():
    """Without this the loop above would pass on an empty glob, which is how a
    moved directory turns four guards green at once."""
    files = list(WEB.rglob("*.ts")) + list(WEB.rglob("*.tsx"))
    assert len(files) >= 50, f"only {len(files)} frontend files found under {WEB}"
