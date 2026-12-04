"""Tests for the F1 cache wiring in brain.py.

The cache contract: the first system message becomes a byte-stable envelope
that still contains the platform's SYSTEM text verbatim; the loop's drift
check keeps the append-only invariant observable.
"""
from __future__ import annotations

import app.brain as brain


# ── F1: the anchor envelope ─────────────────────────────────────────────────

def test_cache_setup_returns_system_when_off(monkeypatch, tmp_path):
    monkeypatch.setattr(brain.settings, "HARNESS_CACHE_ANCHOR", False)
    cacher, system_text = brain._cache_setup([], {"file_path": str(tmp_path / "x.xlsx")})
    assert cacher is None
    assert system_text == brain.SYSTEM


def test_cache_setup_embeds_system_verbatim(monkeypatch, tmp_path):
    wb = tmp_path / "fake.xlsx"
    wb.write_bytes(b"PK")
    monkeypatch.setattr(brain.settings, "HARNESS_CACHE_ANCHOR", True)
    cacher, system_text = brain._cache_setup([], {"file_path": str(wb)})
    assert cacher is not None
    assert "You are the Passive House Copilot analyst" in system_text  # SYSTEM preserved
    assert system_text != brain.SYSTEM                    # stable header added


def test_opening_messages_uses_the_anchor_text():
    convo = brain._opening_messages([], {}, [], system_text="ANCHORED")
    assert convo[0] == {"role": "system", "content": "ANCHORED"}
    convo2 = brain._opening_messages([], {}, [])
    assert convo2[0] == {"role": "system", "content": brain.SYSTEM}


def test_graph_brief_is_stable_per_file(monkeypatch, tmp_path):
    wb = tmp_path / "fake.xlsx"
    wb.write_bytes(b"PK")
    a = brain._graph_brief({"file_path": str(wb)})
    b = brain._graph_brief({"file_path": str(wb)})
    assert a == b
    assert a.startswith("file=fake.xlsx sha=")


# ── the anchor's own "do not reorder", enforced instead of requested ──────────

#: The catalogue order as it enters the cache anchor, in file mode. Pinned, not
#: derived — a list computed from the thing under test would agree with any order.
#: 29 since `search_design`, APPENDED at index 21 rather than inserted.
#: It first landed at 18, ahead of `export_answer` — which would have
#: invalidated eleven tools' worth of cached schema prefix on every
#: conversation on the platform. This pin is what caught it.
CANONICAL_TOOL_ORDER = [
    "read_file",
    "explain_number",
    "kpi_breakdown",
    "find_levers",
    "trace_impact",
    "audit_file",
    "change_plan",
    "list_component_options",
    "evaluate_change",
    "check_compliance",
    "review_certification_submission",
    "locate_concept",
    "sweep_changes",
    "find_cells",
    "compare_files",
    "search_knowledge",
    "anchor_quantity",
    "lookup_reference_data",
    "export_answer",
    "remember",
    "read_result",
    "search_design",
    "web_search",
    "web_open",
    "save_web_knowledge",
    "search_agent_knowledge",
    "web_research",
    # F6, placed with its family rather than appended. Any new tool invalidates the
    # cached prefix once on deploy; grouping the two research operations together is
    # what a reader of this list needs, and `DOC 06 §0`'s whole point is that the
    # model must be able to tell a mission from a lookup.
    "start_research_mission",
    "inspect_thermal_bridges",
    "get_node_neighbors",
    "query_passivhaus_metric",
    "get_thermal_bridge_data",
    "search_nodes",
    "trace_cell",
    "propose_change",
    "exit_plan_mode",
]


def test_the_tool_catalogue_order_is_pinned_because_the_anchor_asks_for_it():
    """``_tools_for`` fixes the order the catalogue goes on the wire in, and
    ``brain.py`` passes that same list as the request's ``tools=`` parameter every
    round — order preserved, order unchecked. A rule enforced by remembering is not
    enforced; this repository has paid for that shape three times
    (``check_continuation(page=)`` optional with a docstring asking callers to pass
    it, six routes that forgot ``owner``, the deny-by-enumeration guard list).

    Reordering the catalogue is legitimate. Doing it BY ACCIDENT is what this stops:
    ``tools=`` sits ahead of message[0] in the provider's prefix — measured, removing
    it dropped a final round from a 99.7% cache hit to 7.5% — so a reorder
    invalidates the cached prefix of every conversation on the platform. If you meant
    it, update this list in the same commit.

    (Until 2026-09-17 the anchor ALSO inlined the whole catalogue as JSON, and this
    docstring said "the schema JSON is 81% of the anchor's 33.9 KB". That copy is
    gone — see the two tests below — but the order still matters, for the wire
    parameter rather than for the anchor text.)
    """
    import app.brain as brain
    names = [t["function"]["name"] for t in brain._tools_for(
        {"file_path": "x.xlsx", "web_mode": "search"})]
    assert names == CANONICAL_TOOL_ORDER


# ── the catalogue is sent ONCE: on the wire, never inlined in the anchor ──────

def test_the_anchor_does_not_carry_the_tool_schema_payload(monkeypatch, tmp_path):
    """THE PROPERTY, not a byte count — a byte count rots the next time a tool is
    added, and the thing that must not come back is the PAYLOAD.

    Measured 2026-09-17 before the change, on the 35-schema web-on file catalogue:
    the canonical tool JSON was 32,438 of the anchor's 38,995 characters (83%), and
    the identical catalogue also went on the wire as ``tools=`` (``brain.py``'s
    streaming call). ~8.1k tokens duplicated on every request of every round.

    What must survive is the catalogue's IDENTITY — ``tools_hash`` — because that is
    what makes a catalogue change a deliberate cache invalidation. So this asserts
    both halves: the hash is in the text, the payload is not.
    """
    import json

    import app.brain as brain

    wb = tmp_path / "fake.xlsx"
    wb.write_bytes(b"PK")
    monkeypatch.setattr(brain.settings, "HARNESS_CACHE_ANCHOR", True)
    ctx = {"file_path": str(wb), "web_mode": "search"}
    tools = brain._tools_for(ctx)
    cacher, system_text = brain._cache_setup(tools, ctx)
    assert cacher is not None

    # The payload is not there. A schema's `parameters` object is the bulk of it
    # and the part no other message could plausibly contain; `description` strings
    # are the other half. Neither may appear.
    assert '"parameters"' not in system_text, (
        "the tool catalogue is inlined in the cache anchor again — it is already "
        "on the wire as the request's tools= parameter, so this is a second copy "
        "of ~8k tokens per request, re-sent every round")
    for tool in tools:
        fn = tool["function"]
        desc = str(fn.get("description") or "")
        if len(desc) > 40:
            assert desc not in system_text, (
                f"{fn['name']}'s schema description is inlined in the anchor again — "
                "the catalogue is already on the wire as tools=")
        params = fn.get("parameters") or {}
        for arg in (params.get("properties") or {}):
            # An argument name alone can legitimately appear in prose; the JSON
            # spelling of the whole properties block cannot.
            assert json.dumps({arg: params["properties"][arg]},
                              separators=(",", ":")) not in system_text

    # …and the identity IS there, so a catalogue change is still a deliberate
    # invalidation rather than a silent one.
    assert cacher.anchor().tools_hash in system_text

    # And the win, stated as a bound rather than an exact number so adding a tool
    # does not turn this red: the anchor is now the same order of magnitude as the
    # prompt it wraps, not five times it.
    assert len(system_text) < 2 * len(brain.SYSTEM), (
        f"the anchor is {len(system_text)} chars against a {len(brain.SYSTEM)}-char "
        "system prompt — something large came back into message[0]")


def test_a_catalogue_change_still_moves_the_anchor(monkeypatch, tmp_path):
    """``tools_hash`` is the change-detector and it must keep detecting.

    Dropping the inlined JSON would be a silent regression if it also made the
    anchor blind to the catalogue: two deployments with different tool sets would
    share a prefix fingerprint, and `done.header.tools_hash` — which
    `test_wave0_brain.py` and `test_plan_mode.py` both read — would stop
    distinguishing them.
    """
    import app.brain as brain
    from app.harness.prompt_cacher import BodyEPromptCacher

    wb = tmp_path / "fake.xlsx"
    wb.write_bytes(b"PK")
    monkeypatch.setattr(brain.settings, "HARNESS_CACHE_ANCHOR", True)
    ctx = {"file_path": str(wb), "web_mode": "search"}
    tools = brain._tools_for(ctx)

    c = BodyEPromptCacher()
    base = c.build_anchor(tools=tools, graph_brief="b", system_text="S")
    same = BodyEPromptCacher().build_anchor(tools=tools, graph_brief="b", system_text="S")
    assert (base.tools_hash, base.fingerprint) == (same.tools_hash, same.fingerprint)

    # One tool removed…
    fewer = c.build_anchor(tools=tools[:-1], graph_brief="b", system_text="S")
    assert fewer.tools_hash != base.tools_hash
    assert fewer.fingerprint != base.fingerprint

    # …and the same tools REORDERED, which is the case the order pin above is
    # about: same count, same names, different prefix.
    swapped = list(tools)
    swapped[0], swapped[1] = swapped[1], swapped[0]
    other = c.build_anchor(tools=swapped, graph_brief="b", system_text="S")
    assert other.tools_hash != base.tools_hash
    assert other.fingerprint != base.fingerprint


#: The five schemas `PLATFORM_HARNESS_GRAPH_TOOLS` appends.
_GRAPH_TOOLS = ('get_node_neighbors', 'query_passivhaus_metric',
                'get_thermal_bridge_data', 'search_nodes', 'trace_cell')


def test_flipping_the_harness_flag_inserts_and_does_not_reorder():
    """The plan claims flipping ``PLATFORM_HARNESS_GRAPH_TOOLS`` "reorders the schema
    block". Measured: it does not. The graph tools are INSERTED after the base
    catalogue; every name before them is byte-identical either way, and
    ``propose_change``/``exit_plan_mode`` still bring up the rear. The cache
    boundary does move — but by insertion, and only across a deploy-time change of
    an environment variable, never between two turns of one conversation.

    THIS TEST DID NOT MEASURE ANY OF THAT. It built `base` by filtering
    `CANONICAL_TOOL_ORDER` and then compared the result back to
    `CANONICAL_TOOL_ORDER` — a statement about a list literal, true whatever the
    application does. It never read the flag, never called `brain._tools_for`, and
    never compared flag-on to flag-off. It now runs the catalogue in a fresh
    interpreter with the flag OFF and compares that to the live, flag-on order.
    """
    import json
    import os
    import subprocess
    import sys
    from pathlib import Path

    off = subprocess.run(
        [sys.executable, "-c",
         # `brain._tools_for`, not `tool_schemas.TOOLS`: the loop appends
         # `exit_plan_mode` per turn, so comparing the raw catalogue to
         # `CANONICAL_TOOL_ORDER` compares two different lists.
         "import json,app.brain as b;"
         "print(json.dumps([s['function']['name'] "
             "for s in b._tools_for({'file_path':'x.xlsx', 'web_mode':'search'})]))"],
        capture_output=True, text=True, cwd=str(Path(__file__).resolve().parents[1]),
        env={**os.environ, "PLATFORM_HARNESS_GRAPH_TOOLS": "0", "PLATFORM_TESTING": "1"})
    assert off.returncode == 0, off.stderr[-2000:]
    names_off = json.loads(off.stdout.strip().splitlines()[-1])

    # INSERTION, not reordering: with the flag off the graph tools are simply
    # absent, and everything else keeps its position and its neighbours.
    assert [n for n in CANONICAL_TOOL_ORDER if n not in _GRAPH_TOOLS] == names_off
    assert set(CANONICAL_TOOL_ORDER) - set(names_off) == set(_GRAPH_TOOLS)

    # The whole cached prefix a flag-off deployment shares with a flag-on one:
    # every base tool up to and including the last one, `search_design`.
    cut = CANONICAL_TOOL_ORDER.index('search_design') + 1
    assert names_off[:cut] == CANONICAL_TOOL_ORDER[:cut], (
        "the base catalogue must be byte-identical either way — it is the prompt "
        "cache anchor, and 80% of it survives adding a tool only because nothing "
        "before the new one moves")
    assert CANONICAL_TOOL_ORDER[-2:] == ['propose_change', 'exit_plan_mode']


def test_the_catalogue_is_complete_when_read_from_outside_the_harness():
    """``app.tool_schemas`` imports ``app.harness.graph_tools`` at module scope under
    a default-on flag, and the flag-gated schemas are appended BELOW that import.
    So a harness module that reached back for the catalogue would see 22 of 28 — no
    error, no failure, just the base list. Read from here, after imports have
    settled, it is 28."""
    import app.tool_spec as tool_spec
    import app.tool_schemas as tool_schemas
    import app.tool_specs  # noqa: F401 — registers the specs
    import app.toolkit as toolkit
    # 28 since `search_design` — the first tool that does not answer. All THREE
    # numbers move together on purpose: a tool that lands in the schemas and not
    # the executors, or in either and not the registry, is the one-sided addition
    # this triple exists to catch. It caught this one — and for a release the
    # third number was named and never asserted, which is the same shape one level
    # up.
    # 35 since F6's `start_research_mission`, and the triple moved together in one
    # commit — which is what this assertion is for.
    assert len(tool_schemas.TOOLS) == 35
    assert len(toolkit.EXECUTORS) == 35
    assert len(tool_spec.REGISTRY.names()) == 35
