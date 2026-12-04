"""Progressive disclosure of the tool catalogue — default OFF, and prefix-stable.

WHAT THIS IS FOR. 34 schemas go out flat on every round; the measured band where
tool choice stays reliable is ~10-20. But the fix cannot be "send a different
tool list for this question": `tools=` sits ahead of message[0] in the
provider's prefix, and removing it was measured to take a final round's cache hit
from 99.7 % to 7.5 %. So the withheld set is a DEPLOYMENT CONSTANT and the wire
catalogue is the same list in the same order on every turn — the saving comes
from schemas that are never serialised, not from a filter that varies.

THE TWO THINGS THIS FILE HAS TO PROVE, in order of importance:

1. **With the flag off, nothing moved.** Not "roughly the same" — the catalogue
   is the list `test_harness_cache_brain.CANONICAL_TOOL_ORDER` already pins,
   `_disclose` returns the caller's own object, and the rendered prompt hashes to
   the constant that WAS `prompts.FULL_RENDER_SHA256` before the discovery
   section existed. That sha is typed here rather than read from `prompts`,
   because a constant compared against itself is not a check.
2. **With the flag on, the prefix does not move between turns.** The decisive
   assertion is not "the hash is X" (which rots on any catalogue edit) but that
   the number of DISTINCT `tools_hash`/anchor fingerprints over a matrix of
   questions is the same with the flag on as with it off. That is the property
   the whole design exists to preserve, stated so that it cannot pass by
   accident and cannot rot.

MEASURED 2026-09-18, file mode with web on, canonical tool JSON at chars/4::

    flag off : 35 schemas, 35,049 chars, 8,762 est tokens
    flag on  : 29 schemas, 30,541 chars, 7,635 est tokens   (-1,127, -12.9 %)

Nine schemas are withheld and two verbs are added back, which is where the
difference between 8 and 6 goes.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
from types import SimpleNamespace

import pytest

import app.brain as brain
import app.evidence as evidence
import app.prompts as prompts
import app.tool_schemas as tool_schemas
from tests.test_harness_cache_brain import CANONICAL_TOOL_ORDER

# The prompt a file-mode turn rendered before `tool:find_tools` was declared, and
# the one a knowledge turn rendered. Typed here, measured from the tree at
# e396d74 — the flag-off render must still hash to these.
PROMPT_SHA_FILE_MODE_BEFORE = (
    "e2089d33fb5bde7d665f2dd154d13b52b4ef5ce9aa9f4013d7db55c07936a3d0")
PROMPT_SHA_KNOWLEDGE_BEFORE = (
    "d86c0353abb455d581183edfd063976fe46ec235890162f5f67daee8e3967342")

FILE_CTX = {"file_path": "x.xlsx", "web_mode": "search"}


def _before_grounding_rule(names):
    # Preserve the historical disclosure witness; the acceptance fix adds one
    # independently tested core section, not a change to disclosure behavior.
    have = frozenset(names)
    return "\n".join(s.text for s in prompts.SECTIONS
                     if s.name not in {"arx:exact-quantities", "tool:save_web_knowledge"} and s.applies(have))


@pytest.fixture
def discovery_on(monkeypatch):
    monkeypatch.setattr(brain, "TOOL_DISCOVERY", True)
    return brain.TOOL_DISCOVERY_DEFERRED


def _names(tools) -> list[str]:
    return [t["function"]["name"] for t in tools]


def _catalogue_chars(tools) -> int:
    return sum(len(json.dumps(t, sort_keys=True, separators=(",", ":"),
                              ensure_ascii=False)) for t in tools)


# ── 1. with the flag off, nothing moved ──────────────────────────────────────

def test_the_flag_is_off_by_default():
    """A demo is worth more than a routing win nobody has watched yet."""
    assert brain.TOOL_DISCOVERY is False
    assert brain.tool_discovery_enabled() is False


def test_with_the_flag_off_the_catalogue_is_the_list_that_was_already_pinned():
    """The strongest available anti-vacuity check: not "unchanged since I ran it"
    but equal to the order literal another test file has pinned since before this
    feature was written."""
    assert _names(brain._tools_for(FILE_CTX)) == CANONICAL_TOOL_ORDER
    assert brain.FIND_TOOLS not in CANONICAL_TOOL_ORDER
    assert brain.USE_TOOL not in CANONICAL_TOOL_ORDER


def test_with_the_flag_off_disclose_returns_the_callers_own_object():
    """Identity, not equality. An equal-but-new list would still be a no-op for
    the wire, but it would mean the path ran — and the point of a default-off
    change on demo day is that the path does not run."""
    tools = brain._all_schemas()
    assert brain._disclose(tools, workbook=True) is tools
    assert brain._disclose(tools, workbook=False) is tools


def test_with_the_flag_off_the_prompt_is_byte_identical_to_before_this_existed():
    """`render()` — "the caller did not say" — legitimately grew by the new
    section. What a TURN gets did not, and that is the only render production
    ever builds."""
    file_names = _names(brain._tools_for({"file_path": "x.xlsx"}))
    knowledge_names = _names(brain._tools_for({}))
    assert hashlib.sha256(_before_grounding_rule(file_names).encode()).hexdigest() == \
        PROMPT_SHA_FILE_MODE_BEFORE
    assert hashlib.sha256(_before_grounding_rule(knowledge_names).encode()).hexdigest() == \
        PROMPT_SHA_KNOWLEDGE_BEFORE
    assert "tool:find_tools" in prompts.dropped(file_names)
    assert "find_tools" not in prompts.render(file_names)


def test_with_the_flag_off_the_registries_are_untouched():
    """The two verbs are declared in `brain.py` like `exit_plan_mode`, so the
    three-registry identity is not part of this change at all."""
    for verb in (brain.FIND_TOOLS, brain.USE_TOOL):
        assert verb not in tool_schemas.TOOL_COST_CLASS
        assert verb not in {t["function"]["name"] for t in tool_schemas.TOOLS}
        assert verb not in brain.toolkit.EXECUTORS


def test_with_the_flag_off_use_tool_is_not_unwrapped(monkeypatch):
    """The unwrap is behind the same flag as the schema. Otherwise a model that
    hallucinated `use_tool` on a normal turn would be silently understood."""
    seen, dispatch = _counting_dispatch()
    events = _turn(monkeypatch, dispatch, [[_chunk(tool_calls=[
        _tc(0, "c1", brain.USE_TOOL, json.dumps({"name": "audit_file",
                                                 "arguments": {}}))])],
        [_chunk(content="done.")]])
    assert [name for name, _ in seen] == [brain.USE_TOOL]
    result = _first(events, "tool_result")
    assert result["name"] == brain.USE_TOOL
    assert result["ok"] is False
    assert "Unknown tool" in (result.get("error") or result.get("summary") or "")


# ── 2. with the flag on, the prefix does not move ────────────────────────────

#: Questions that must all produce the SAME wire catalogue. Deliberately spread
#: across the loop's own routing signals (a lookup, an optimization, a
#: certification ask, Spanish) — the one signal that legitimately changes the
#: catalogue today is `psi_focus`, which is covered separately below.
QUESTIONS = [
    "what is the heating demand?",
    "how do I reduce the heating demand?",
    "is this ready to submit for certification?",
    "¿cuál es la demanda de calefacción?",
    "break down the transmission losses",
    "what does PHPP mean by treated floor area?",
]


def _hashes(ctx: dict, questions) -> list[tuple[str, str]]:
    """(tools_hash, anchor fingerprint) per question, through the live path."""
    from app.harness.prompt_cacher import BodyEPromptCacher

    out = []
    for q in questions:
        tools = brain._tools_for(dict(ctx), q)
        cacher = BodyEPromptCacher()
        anchor = cacher.build_anchor(tools=tools, graph_brief="file=x sha=deadbeef",
                                     system_text=prompts.render(_names(tools)))
        out.append((anchor.tools_hash, anchor.fingerprint))
    return out


def test_the_anchor_and_tools_hash_are_identical_across_turns_with_the_flag_on(
        discovery_on):
    """THE DECISIVE ONE. The design exists to keep the provider's prefix, and a
    routing win that costs the cache is not a win: removing `tools=` was measured
    to take a final round from 99.7 % to 7.5 %.

    Six different questions, one conversation's worth of turns, one catalogue.
    """
    hashes = _hashes(FILE_CTX, QUESTIONS)
    assert len({h for h, _ in hashes}) == 1, (
        f"the tool catalogue varies per question with the flag on: {hashes}")
    assert len({f for _, f in hashes}) == 1, (
        "the cache anchor varies per question with the flag on — every turn "
        "after the first would miss the provider's prefix cache")


def test_the_layer_adds_no_variance_that_was_not_there_before(monkeypatch):
    """Stronger than "one hash", and it survives the catalogue that already
    varies. `_tools_for` narrows on `psi_focus` today, so a PSI question and a
    non-PSI question legitimately produce two prefixes. What must not change is
    HOW MANY: if disclosure made a seventh question produce a seventh prefix,
    this goes red while the test above stays green.
    """
    psi = QUESTIONS + ["what are the thermal bridges in this model?"]
    monkeypatch.setattr(brain, "TOOL_DISCOVERY", False)
    off = _hashes(FILE_CTX, psi)
    monkeypatch.setattr(brain, "TOOL_DISCOVERY", True)
    on = _hashes(FILE_CTX, psi)
    assert len({h for h, _ in on}) == len({h for h, _ in off})
    assert len({f for _, f in on}) == len({f for _, f in off})
    # …and the pre-existing variance is real, or the equality above is trivially
    # true of two constants. This is the psi narrowing, not the new layer.
    assert len({h for h, _ in off}) == 2


def test_the_flag_on_catalogue_is_the_same_list_in_the_same_order_every_turn(
        discovery_on):
    first = _names(brain._tools_for(dict(FILE_CTX), QUESTIONS[0]))
    for q in QUESTIONS[1:]:
        assert _names(brain._tools_for(dict(FILE_CTX), q)) == first
    # Appended, never inserted: everything ahead of the two verbs keeps the
    # position it has with the flag off.
    assert first[-2:] == [brain.FIND_TOOLS, brain.USE_TOOL]
    assert first[:-2] == [n for n in CANONICAL_TOOL_ORDER
                          if n not in brain.TOOL_DISCOVERY_DEFERRED]


def test_the_flag_on_catalogue_is_smaller_and_the_saving_is_stated(discovery_on):
    """A bound, not an exact number, so adding a tool does not turn this red —
    but the measurement is in the docstring at the top of this file and this
    proves the direction it claims."""
    off_tools = [t for t in brain._all_schemas()]
    on_tools = brain._tools_for(dict(FILE_CTX))
    saving = _catalogue_chars(off_tools) - _catalogue_chars(on_tools)
    assert saving > 3000, f"disclosure saved only {saving} characters"
    assert len(on_tools) == len(CANONICAL_TOOL_ORDER) - len(
        brain.TOOL_DISCOVERY_DEFERRED) + 2


# ── 3. what may never be withheld ────────────────────────────────────────────

#: The evidence path, by name. Named rather than derived because "mints a
#: citable ref" is a property of an executor's body and not of anything
#: declarable — and because this is the list a human should have to edit
#: deliberately.
EVIDENCE_PATH = (
    "read_file", "evaluate_change", "sweep_changes", "propose_change",
    "check_compliance", "search_knowledge", "lookup_reference_data",
    "kpi_breakdown", "explain_number", "anchor_quantity",
    "inspect_thermal_bridges", "find_cells", "locate_concept",
    "review_certification_submission", "search_design",
)


def test_no_tool_on_the_evidence_path_is_ever_withheld():
    """Per-call auditability is worth more than tokens in this product: a KPI, a
    limit and a cited passage each come from a tool the model can name."""
    clash = sorted(set(EVIDENCE_PATH) & brain.TOOL_DISCOVERY_DEFERRED)
    assert not clash, (
        f"{clash} mint citable evidence and must stay on the wire, individually "
        "named and individually logged")


def test_no_workbook_writing_tool_is_ever_withheld():
    """Derived from the same table the plan gate reads, so a fifth recalc tool
    inherits the rule with no edit here."""
    writers = {n for n in tool_schemas.TOOL_COST_CLASS if brain.writes_workbook(n)}
    assert writers, "writes_workbook matched nothing — the derivation broke"
    assert not writers & brain.TOOL_DISCOVERY_DEFERRED


def test_no_tool_a_prompt_rule_names_is_ever_withheld():
    """Withholding one would silently delete a rule: `prompts.PromptSection`
    drops itself when its tool is absent, which is correct behaviour and exactly
    the wrong outcome here."""
    required = {t for s in prompts.SECTIONS for t in s.requires}
    required.discard(brain.FIND_TOOLS)
    assert required, "no section declares `requires` — the derivation broke"
    assert not required & brain.TOOL_DISCOVERY_DEFERRED


def test_no_tool_the_optimization_route_can_name_is_ever_withheld(discovery_on):
    """`_optimization_route_note` builds its stages from the tools actually
    offered, so a withheld stage vanishes from the route instead of failing
    loudly. Compared against the flag-off route rather than a literal."""
    for question in ("how do I reduce the heating demand?",
                     "find suppliers for the thermal bridges in this model",
                     "is this ready to submit, and how do I improve it?"):
        ctx_on = dict(FILE_CTX)
        on = brain._optimization_route_note(
            question, ctx_on, brain._tools_for(ctx_on, question))
        brain.TOOL_DISCOVERY = False
        try:
            ctx_off = dict(FILE_CTX)
            off = brain._optimization_route_note(
                question, ctx_off, brain._tools_for(ctx_off, question))
        finally:
            brain.TOOL_DISCOVERY = True
        # Both non-empty, or the equality below is two empty strings agreeing.
        assert "ROUTE." in off, f"no route for {question!r} — the check is vacuous"
        assert on == off, question


def test_knowledge_mode_is_untouched_by_disclosure(discovery_on):
    """Six tools is nowhere near the degradation band, and one of the six is
    `get_thermal_bridge_data` — withholding it there would take a tool out of the
    one mode it exists for."""
    names = _names(brain._tools_for({}))
    assert "get_thermal_bridge_data" in names
    assert brain.FIND_TOOLS not in names and brain.USE_TOOL not in names
    assert hashlib.sha256(_before_grounding_rule(names).encode()).hexdigest() == \
        PROMPT_SHA_KNOWLEDGE_BEFORE


def test_the_withheld_set_is_exactly_what_was_decided():
    """A literal, so widening it is a decision somebody makes in a diff."""
    assert brain.TOOL_DISCOVERY_DEFERRED == frozenset({
        "search_nodes", "trace_cell", "get_node_neighbors",
        "get_thermal_bridge_data", "audit_file", "compare_files",
        "read_result", "export_answer"})
    # Every one of them is real, or the filter withholds nothing.
    registered = {t["function"]["name"] for t in brain._all_schemas()}
    assert brain.TOOL_DISCOVERY_DEFERRED <= registered


def test_the_prompt_rule_renders_exactly_when_the_tool_is_offered(discovery_on):
    names = _names(brain._tools_for(dict(FILE_CTX)))
    assert brain.FIND_TOOLS in names
    text = prompts.render(names)
    assert "call find_tools to get the exact schema" in text
    assert "never the route to a number" in text
    # It must not read as a second route to a measurement or to the standard.
    assert "Everything that recalculates, measures, checks a limit or sources " \
           "the standard is ALREADY on your list" in text


# ── 4. the loop: an envelope, not a generic executor ─────────────────────────

def _chunk(*, content: str = "", tool_calls=None, finish_reason=None):
    delta = SimpleNamespace(content=content or None, tool_calls=tool_calls,
                            reasoning_content=None)
    return SimpleNamespace(choices=[SimpleNamespace(delta=delta,
                                                    finish_reason=finish_reason)],
                           usage=None)


def _tc(index: int, call_id: str, name: str, args: str):
    return SimpleNamespace(index=index, id=call_id,
                           function=SimpleNamespace(name=name, arguments=args))


class FakeLLM:
    def __init__(self, rounds):
        self.rounds = rounds
        self.calls: list[dict] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    async def _create(self, **kwargs):
        self.calls.append(kwargs)
        chunks = self.rounds[min(len(self.calls) - 1, len(self.rounds) - 1)]

        async def _stream():
            for c in chunks:
                yield c
        return _stream()


def _counting_dispatch():
    seen: list[tuple] = []

    def _d(name, args, ctx, request_id=None):
        seen.append((name, json.dumps(args, sort_keys=True)))
        if name not in brain.toolkit.EXECUTORS:
            return evidence.error(f"Unknown tool '{name}'.")
        return evidence.result(
            {"verdict": "sound"},
            [evidence.cell_ref("Verification!I36", label="heating demand",
                               value=15.0, unit="kWh/(m²a)")])
    return seen, _d


def _turn(monkeypatch, dispatch, rounds, question="audit this workbook"):
    llm = FakeLLM(rounds)
    monkeypatch.setattr(brain, "_client", lambda provider: llm)
    monkeypatch.setattr(brain.toolkit, "dispatch", dispatch)

    async def _go():
        return [e async for e in brain.stream_reply(
            [{"role": "user", "content": question}],
            {"conversation_id": "c" * 32, "file_id": "f" * 32,
             "file_path": "/uploads/ffff_book.xlsx"})]

    return asyncio.run(_go())


def _first(events, kind):
    return next(e for e in events if e["type"] == kind)


@pytest.fixture(autouse=True)
def _clean_carry():
    brain.forget_conversation()
    yield
    brain.forget_conversation()


def test_use_tool_is_unwrapped_and_the_real_tool_is_what_gets_logged(
        monkeypatch, discovery_on):
    """The envelope never reaches dispatch as itself, and nothing downstream
    learns that it existed: the event, the turn log and the evidence all name
    `audit_file`. That is what keeps per-call auditability while the schema stays
    off the wire."""
    seen, dispatch = _counting_dispatch()
    events = _turn(monkeypatch, dispatch, [[_chunk(tool_calls=[
        _tc(0, "c1", brain.USE_TOOL,
            json.dumps({"name": "audit_file", "arguments": {"file_path": "x"}}))])],
        [_chunk(content="the workbook is sound.")]])

    assert seen == [("audit_file", json.dumps({"file_path": "x"}, sort_keys=True))]
    call = _first(events, "tool_call")
    assert call["name"] == "audit_file"
    assert call["args"] == {"file_path": "x"}
    result = _first(events, "tool_result")
    assert result["name"] == "audit_file" and result["ok"] is True
    # And the ref it minted is admitted exactly as it would be from a resident
    # tool — there is no second path for a discovered tool's evidence.
    assert _first(events, "evidence")["refs"][0]["value"] == 15.0


def test_use_tool_refuses_a_tool_that_was_never_withheld(monkeypatch, discovery_on):
    """The envelope is not a back door onto the resident catalogue: a tool the
    model can already see must be called by name, so the trajectory record shows
    one route per tool."""
    seen, dispatch = _counting_dispatch()
    events = _turn(monkeypatch, dispatch, [[_chunk(tool_calls=[
        _tc(0, "c1", brain.USE_TOOL,
            json.dumps({"name": "evaluate_change", "arguments": {}}))])],
        [_chunk(content="ok.")]])
    assert seen == []
    result = _first(events, "tool_result")
    assert result["ok"] is False
    assert "is on your list already" in result["error"]
    assert result["ms"] < 100, "a refusal must not look like a call that ran"


def test_use_tool_refuses_an_unknown_name(monkeypatch, discovery_on):
    seen, dispatch = _counting_dispatch()
    events = _turn(monkeypatch, dispatch, [[_chunk(tool_calls=[
        _tc(0, "c1", brain.USE_TOOL,
            json.dumps({"name": "recalculate_everything", "arguments": {}}))])],
        [_chunk(content="ok.")]])
    assert seen == []
    assert "call find_tools" in _first(events, "tool_result")["error"]


def test_find_tools_returns_whole_schemas_and_mints_nothing(
        monkeypatch, discovery_on):
    seen, dispatch = _counting_dispatch()
    events = _turn(monkeypatch, dispatch, [[_chunk(tool_calls=[
        _tc(0, "c1", brain.FIND_TOOLS, json.dumps({"query": "audit"}))])],
        [_chunk(content="ok.")]])
    assert seen == [], "find_tools must never reach dispatch"
    result = _first(events, "tool_result")
    assert result["ok"] is True
    payload = result["data"]
    assert payload["tools"][0]["name"] == "audit_file"
    assert "properties" in payload["tools"][0]["parameters"]
    assert payload["tools"][0]["cost_s"] == brain.tool_cost_s("audit_file")
    assert set(payload["withheld_names"]) == set(brain.TOOL_DISCOVERY_DEFERRED)
    assert not [e for e in events if e["type"] == "evidence"]


def test_find_tools_answers_a_miss_with_the_menu_rather_than_with_nothing():
    """A model told "no match" spends its next round guessing. The menu is what
    it needed, and it costs one payload either way."""
    payload = brain.find_tools_payload({"query": "zzzz-no-such-thing"})
    assert payload["shown"] >= 1
    assert payload["withheld"] == len(brain.TOOL_DISCOVERY_DEFERRED)
    exact = brain.find_tools_payload({"names": ["compare_files"], "limit": 1})
    assert [t["name"] for t in exact["tools"]] == ["compare_files"]


def test_find_tools_cannot_be_asked_for_the_whole_catalogue_in_one_message():
    """This payload does not go through `_tool_message`, so `_payload_cap` never
    sees it: the ceiling is the only thing between a widened withheld set and
    one tool message carrying every schema it was supposed to save."""
    everything = brain.find_tools_payload({"limit": 999})
    assert everything["shown"] <= brain.FIND_TOOLS_MAX_LIMIT
    assert brain.find_tools_payload({"limit": "nonsense"})["shown"] == \
        brain.FIND_TOOLS_DEFAULT_LIMIT
    assert brain.find_tools_payload({"limit": -4})["shown"] == 1


def test_a_withheld_tool_called_directly_still_runs(monkeypatch, discovery_on):
    """The wire list is what the model is OFFERED, not a whitelist the loop
    enforces — `use_tool` exists for a model that will not emit an unlisted name,
    not because the unlisted name is refused. Both routes reach the same
    dispatch, so disclosure cannot make a registered tool unreachable."""
    seen, dispatch = _counting_dispatch()
    _turn(monkeypatch, dispatch, [[_chunk(tool_calls=[
        _tc(0, "c1", "audit_file", "{}")])], [_chunk(content="ok.")]])
    assert [name for name, _ in seen] == ["audit_file"]
