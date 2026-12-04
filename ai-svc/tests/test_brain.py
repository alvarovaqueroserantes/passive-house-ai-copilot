"""Tests for the agent loop.

The loop is exercised against a scripted fake LLM: every test states exactly what
the model emits, so what is under test is the loop's own behaviour — the event
sequence, the ledger, and what it puts back into the conversation — and never the
model's judgement. No network, no workbook, no recalculation.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import brain, evidence, toolkit


def test_classify_natural_optimization_request():
    intent = brain.classify_turn_intent(
        "The building is already built. Optimize heating demand toward 35 or 40 and "
        "search online for the best window, wall insulation and roof suppliers.",
        {"web_mode": "search"},
    )
    assert intent["optimization"] is True
    assert intent["existing_building"] is True
    assert intent["supplier_research"] is True
    assert intent["web_requested"] is True
    assert intent["targets"] == [35.0, 40.0]
    assert {"windows", "walls", "insulation", "roof"}.issubset(intent["topics"])


@pytest.mark.parametrize("question", [
    "What did we decide previously about the windows?",
    "¿Qué decidimos anteriormente sobre las ventanas?",
    "Muéstrame el historial de decisiones del proyecto.",
])
def test_project_history_questions_select_only_the_brain_c_route(question):
    intent = brain.classify_turn_intent(question, {})
    assert intent["project_context"] is True
    assert intent["optimization"] is False
    assert intent["supplier_research"] is False


@pytest.mark.parametrize("question", [
    "What would happen to the heating demand if I improved the wall U-value to 0.10 W/(m2K)?",
    "Reduce heating demand with 20 cm of insulation and n50 0.6.",
    "Mejora la calefacción cambiando la transmitancia del muro a 0,10 W/(m2K).",
])
def test_component_inputs_are_not_heating_demand_targets(question):
    ctx = {"file_path": "project.xlsx"}
    assert brain.classify_turn_intent(question, ctx)["targets"] == []
    assert "User targets mentioned" not in brain._optimization_route_note(
        question, ctx, brain._tools_for(ctx))


@pytest.mark.parametrize("question,targets", [
    ("Reduce heating demand to 35 or 40 with 20 cm of insulation", [35.0, 40.0]),
    ("Bajar la demanda de calefacción a 35,5 o 40 con un muro de 0,10 W/(m2K)", [35.5, 40.0]),
    ("Improve heating demand below 15 kWh/(m2a)", [15.0]),
])
def test_heating_demand_targets_are_bound_to_the_named_quantity(question, targets):
    assert brain.classify_turn_intent(question, {})["targets"] == targets


def test_no_workbook_supplier_route_has_a_finish_and_save_condition():
    ctx = {"web_mode": "research"}
    question = "Busca en fuentes oficiales de fabricantes dos soluciones para reducir el puente térmico de ventanas y guarda lo aprendido."
    note = brain._optimization_route_note(question, ctx, brain._tools_for(ctx))
    assert "save_web_knowledge" in note
    assert "stop searching" in note
    assert "No workbook is loaded" in note


def test_opening_messages_adds_optimization_route_and_capabilities():
    history = [{"role": "user", "content": (
        "My building is already built. Improve the heating demand and find suppliers "
        "online for windows and roof insulation."
    )}]
    messages = brain._opening_messages(
        history, {"file_path": "project.xlsx", "web_mode": "search"},
        brain._tools_for({"file_path": "project.xlsx", "web_mode": "search"}),
    )
    text = "\n".join(m["content"] for m in messages if m["role"] == "system")
    assert "OPTIMIZATION ROUTE" in text
    assert "read_file" in text and "find_levers" in text
    assert "search_design" in text and "evaluate_change" in text
    assert "Web Search" in text
    assert "recalculated" in text


def test_project_history_route_requires_a_citable_lookup():
    note = brain._optimization_route_note(
        "What did we decide previously about the windows?",
        {"project_id": "house-1"},
        [{"function": {"name": "execute_cognitive_plan"}}])
    assert "PROJECT HISTORY ROUTE" in note
    assert "intent=project_context" in note
    assert "project_context refs" in note


def test_web_intent_recognizes_supplier_language_without_exact_web_phrase():
    intent = brain.classify_turn_intent(
        "Find the best companies and manufacturers for materials matching the design.",
        {"web_mode": "search"},
    )
    assert intent["supplier_research"] is True
    assert intent["web_requested"] is True


def test_spanish_existing_building_request_gets_low_disruption_constraint():
    intent = brain.classify_turn_intent(
        "El edificio ya está construido. Quiero mejorar la demanda de calefacción "
        "con cambios poco invasivos y buscar fabricantes de ventanas.",
        {"web_mode": "off"},
    )
    assert intent["optimization"] is True
    assert intent["existing_building"] is True
    assert intent["supplier_research"] is True
    assert intent["web_enabled"] is False
    assert "windows" in intent["topics"]


# ── the turn classifies its intent once (2026-09-17) ─────────────────────────

def test_the_turn_classifies_its_intent_exactly_once(ask, monkeypatch):
    """`classify_turn_intent` ran THREE times per turn — once in `stream_reply`,
    which stores the result in `ctx["_turn_intent"]`, and then again in
    `_tools_for` and in `_optimization_route_note`, each from a question string
    of its own. ~40 substring scans, three times, for one answer already in hand.
    """
    real = brain.classify_turn_intent
    asked = []

    def counting(question, ctx):
        asked.append(question)
        return real(question, ctx)

    monkeypatch.setattr(brain, "classify_turn_intent", counting)
    ask([[_chunk(content="Insulation is the cheapest lever here.")]],
        history=[{"role": "user", "content":
                  "My building is already built — improve the heating demand."}])

    assert len(asked) == 1, (
        f"the turn classified its own question {len(asked)} times: {asked}")


def test_the_tool_list_and_the_route_note_read_one_classification():
    """WHY IT IS ONE READ AND NOT THREE CHEAP ONES.

    `_tools_for` narrows the catalogue for a PSI request, and
    `_optimization_route_note` then writes a route naming the tools that survived
    that narrowing. They were two independent classifications of two different
    strings — `question_body` and `_last_user(history)` — so an edit to either
    input could leave the model reading a route for a toolset it was not given,
    with nothing red. Reading `ctx["_turn_intent"]` makes that unrepresentable:
    with the question withheld from both, both still route.
    """
    ctx = {"file_path": "x.xlsx", "web_mode": "search"}
    ctx["_turn_intent"] = brain.classify_turn_intent(
        "find suppliers for the thermal bridges in this building", ctx)
    assert ctx["_turn_intent"]["psi_focus"] and ctx["_turn_intent"]["supplier_research"]

    tools = brain._tools_for(ctx)                      # no question argument…
    names = {t["function"]["name"] for t in tools}
    note = brain._optimization_route_note("", ctx, tools)   # …nor here

    assert "search_nodes" not in names and "locate_concept" not in names, (
        "the PSI narrowing did not happen — `_tools_for` re-classified an empty "
        "question instead of reading the turn's own intent")
    assert "PSI RESEARCH ROUTE" in note
    assert "inspect_thermal_bridges" in note


def test_a_caller_with_no_stored_intent_still_classifies():
    """Anti-vacuity, and the contract for every direct caller: `turn_intent` is a
    READER with a fallback, not a cache. `stream_reply` is the single writer —
    caching from the reader would hand a second, different question the first
    one's answer, which is the same desync wearing a different hat."""
    ctx = {"file_path": "x.xlsx", "web_mode": "off"}
    assert brain.turn_intent(ctx, "optimize the heating demand")["optimization"]
    assert "_turn_intent" not in ctx, "the reader wrote into the caller's ctx"
    assert brain.turn_intent({}, "")["optimization"] is False
    # An empty stored dict is "nobody stored anything", not "no signals".
    assert brain.turn_intent({"_turn_intent": {}}, "improve the heating demand"
                             )["optimization"] is True


# ── the topic noun is not the ask (2026-09-17) ───────────────────────────────
#
# MEASURED BEFORE THE FIX, with `heating demand`, `heating load` and
# `calefacción` as literals in one flat optimization term list:
#
#   "What is the heating demand?"                  -> optimization=True
#   "¿Cuál es la demanda de calefacción?"          -> optimization=True
#   "What does PHPP mean by heating demand?"       -> optimization=True
#   "Show me the heating load for this building."  -> optimization=True
#
# Each one bought a four-stage route ending in an exact recalculation measured at
# ~55 s, for a question that wanted one number read off the file — and the third
# aimed a pure corpus question at the workbook. These are the commonest things
# anyone asks this platform, so the misroute is the default experience.

_PLAIN_QUESTIONS = [
    "What is the heating demand?",
    "what is the heating load",
    "Show me the heating load for this building.",
    "Tell me the thermal performance of this building",
    "¿Cuál es la demanda de calefacción?",
    "¿Cuánto es la demanda de calefacción?",
    "Muéstrame la demanda de calefacción",
]


@pytest.mark.parametrize("question", _PLAIN_QUESTIONS)
def test_a_plain_question_about_a_topic_is_not_an_optimization_request(question):
    """A topic noun says what the turn is ABOUT. Only a verb says move it.

    This enumerates the openers rather than testing one, because the rule that
    keeps them out is "a plain interrogative contains no action term" — a
    property of ``brain._OPTIMIZATION_ACTIONS``, not of a separate opener list.
    An action term loose enough to match "show me" has to be red here.
    """
    intent = brain.classify_turn_intent(question, {"web_mode": "off"})

    assert intent["optimization"] is False, (
        f"{question!r} routed as an optimization request — it asks for a value, "
        "and the route it buys ends in a ~55 s recalculation")


@pytest.mark.parametrize("question", [
    "What does PHPP mean by heating demand?",
    "¿Qué significa demanda de calefacción en PHPP?",
    # The one the action list alone would still get wrong: a definitional
    # question that happens to carry a comparative.
    "What does PHPP mean by the cheapest retrofit?",
])
def test_a_definitional_question_is_not_aimed_at_the_workbook(question):
    """A question about what a word MEANS is the corpus's, and no verb in it
    changes that. Pointing the workbook route at one answers nobody's question."""
    intent = brain.classify_turn_intent(question, {"web_mode": "off"})

    assert intent["optimization"] is False, question


@pytest.mark.parametrize("question", [
    "reduce the heating demand",
    "How do I reduce the heating demand?",
    "cheapest way to pass",
    "What is the cheapest way to pass Passive House?",
    "Optimize heating demand toward 35",
    "Improve the heating demand",
    "¿cómo bajo la demanda?",
    "¿Cómo puedo bajar la demanda de calefacción?",
    "Quiero mejorar la demanda de calefacción",
])
def test_an_explicit_ask_to_change_still_routes_in_both_languages(question):
    """ANTI-VACUITY. Deleting the whole signal would make every test above pass.

    Two of these did NOT fire before the split — "cheapest way to pass" and
    "¿cómo bajo la demanda?" matched nothing in the old list — so this is also
    the half that gets wider, not only narrower.
    """
    intent = brain.classify_turn_intent(question, {"web_mode": "off"})

    assert intent["optimization"] is True, question


@pytest.mark.parametrize("question", [
    "Find the lowest-cost path to certification",
    "What is the least-cost way to certify?",
    "¿Cuál es la vía de menor coste para certificar?",
    "Busca la opción más económica para certificar",
])
def test_a_cost_bound_synonym_of_cheapest_is_an_optimization_request(question):
    """"lower" is not a substring of "lowest", so "lowest-cost" fell through to
    optimization=False; naming "certification" then routed a CHEAPEST-path ask to a
    pass/fail compliance check. These cost-bound synonyms of "cheap" fix that."""
    intent = brain.classify_turn_intent(question, {"web_mode": "off"})

    assert intent["optimization"] is True, question


@pytest.mark.parametrize("question", [
    # NEGATIVE guard: the synonyms are bound to cost, so a bare "lowest" value lookup
    # or a bare "cost" question stays a value lookup, not a ~55 s recalculation.
    "What is the lowest U-value in my model?",
    "What does this window cost?",
    "¿Cuál es el valor U más bajo de mi modelo?",
])
def test_a_bare_lowest_or_cost_value_lookup_is_not_an_optimization_request(question):
    intent = brain.classify_turn_intent(question, {"web_mode": "off"})

    assert intent["optimization"] is False, question


def test_the_route_note_is_silent_on_a_plain_value_question():
    """The consequence, at the place that costs time.

    ``_opening_messages`` injects the route as a system message, so a misroute is
    not a classifier detail — it is an instruction the model follows.
    """
    ctx = {"file_path": "project.xlsx", "web_mode": "off"}
    tools = brain._tools_for(ctx)

    assert brain._optimization_route_note("What is the heating demand?", ctx, tools) == ""
    assert brain._optimization_route_note("¿Cuál es la demanda de calefacción?",
                                          ctx, tools) == ""
    # And still speaks when the reader asks for a change.
    assert "OPTIMIZATION ROUTE" in brain._optimization_route_note(
        "Reduce the heating demand", ctx, tools)


@pytest.mark.parametrize("question", [
    "find the material of the wall",
    "encuentra el material de la pared",
    "look for the product used in the roof buildup",
])
def test_a_workbook_question_about_a_material_is_not_supplier_research(question):
    """The same class of bug, in the same function.

    ``supplier_research`` was ``A or B and C``, which Python groups as
    ``A or (B and C)`` — unparenthesised and unchecked — over a noun list holding
    ``material`` and ``product``. Those name things the WORKBOOK describes, not
    parties you buy from, so "find the material of the wall" set
    ``web_requested``, which ``main._effective_web_mode`` promotes into web mode
    on a pure workbook question.
    """
    intent = brain.classify_turn_intent(question, {"web_mode": "off"})

    assert intent["supplier_research"] is False, question
    assert intent["web_requested"] is False, question


@pytest.mark.parametrize("question", [
    "Find suppliers for the roof insulation",
    "Busca fabricantes de ventanas",
    "Find the best companies and manufacturers for materials matching the design.",
])
def test_real_supplier_language_still_reaches_the_web_route(question):
    """ANTI-VACUITY for the tightening above: a party plus a discovery verb."""
    intent = brain.classify_turn_intent(question, {"web_mode": "off"})

    assert intent["supplier_research"] is True, question
    assert intent["web_requested"] is True, question


# ── comparison relates a result to a reference (2026-09-28) ───────────────────
#
# MEASURED BEFORE THIS SIGNAL EXISTED, over a 50-question honest-labelled cohort
# (scripts/jev_route_eval.jsonl): every "compare my result to the standard / the
# recommendation / a typical building" question fell through `planner.route` to
# `explanation` — cross_source was unreachable with a workbook present, 10/10 wrong.
# The signal makes those reachable; `planner.route` sends `comparison` to cross_source.

@pytest.mark.parametrize("question", [
    "How do my U-values compare to the Passive House recommendations?",
    "Compare my heating demand result to the Passive House limit and what the standard says",
    "Is my window U-value typical for Passive House, and how does mine compare?",
    "Compara mis valores U con las recomendaciones Passivhaus",
    "What is the PH recommended wall U-value versus mine?",
    "How far is my n50 from the standard's limit?",
    "Compare my design's airtightness to a typical certified building",
    "How does my MVHR efficiency compare to what the standard recommends?",
    "¿Cómo se compara mi demanda con el límite del estándar?",
    "Relate my overheating result to the Passive House 10% guidance",
])
def test_comparison_relates_a_result_to_a_reference(question):
    """A turn that sets one result against the standard, a recommendation or a
    typical building needs both the file and the corpus. This is the whole cohort's
    cross_source cluster, enumerated so a marker loose enough to miss one is red."""
    intent = brain.classify_turn_intent(question, {"web_mode": "off"})

    assert intent["comparison"] is True, question


@pytest.mark.parametrize("question", [
    # ANTI-VACUITY. A plain value lookup, a change request and a supplier discovery
    # each mention no reference to relate to, so none may set `comparison` — else the
    # signal would pull ordinary workbook and research turns to cross_source.
    "What is my heating demand?",
    "Optimize the wall insulation to lower heat loss",
    "Find a window supplier for my project",
])
def test_a_value_change_or_supplier_question_is_not_a_comparison(question):
    intent = brain.classify_turn_intent(question, {"web_mode": "off"})

    assert intent["comparison"] is False, question


# ── certification_intent now hears pass/fail phrasing (2026-09-28) ────────────
#
# MEASURED on the same cohort: certification_intent fired only on the literal
# certif*/compliance/submit vocabulary, so 7 pass/fail questions that name no such
# word routed to `explanation` and never reached `check_compliance`. Broadened to
# pass/meet/criteria phrasing, bilingual, without stealing optimization.

@pytest.mark.parametrize("question", [
    "Does my building meet the Passive House heating demand limit?",
    "Does my n50 pass the 0.6 ACH limit?",
    "¿Cumple mi edificio el criterio de sobrecalentamiento?",
    "Is my cooling demand within the Passive House limit?",
    "Will my design pass EnerPHit?",
    "Which Passive House criteria am I currently failing?",
    "Does my primary energy meet the PER class requirement?",
])
def test_certification_intent_hears_pass_meet_and_criteria_phrasing(question):
    intent = brain.classify_turn_intent(question, {"web_mode": "off"})

    assert intent["certification_intent"] is True, question


@pytest.mark.parametrize("question", [
    # A value lookup and an explanation are not compliance questions…
    "What is my heating demand?",
    "Explain my PER result",
    # …and a BARE "limit" with no verb of conformance must not fire it, or a neutral
    # value explanation would be misrouted (the rule the broadening deliberately kept).
    "What limit does my workbook show for the heating demand?",
])
def test_a_value_or_explanation_question_is_not_a_certification_intent(question):
    intent = brain.classify_turn_intent(question, {"web_mode": "off"})

    assert intent["certification_intent"] is False, question


def test_broadened_certification_does_not_steal_an_optimization_that_mentions_passing():
    """"Cheapest way to pass Passive House" sets BOTH signals now — and must still
    route optimization, which `planner.route` guarantees by testing optimization
    first. Asserted at the classifier so the overlap is visible and intended, not a
    latent bug waiting for someone to reorder the router."""
    intent = brain.classify_turn_intent(
        "What's the cheapest way to pass Passive House?", {"web_mode": "off"})

    assert intent["optimization"] is True
    assert intent["certification_intent"] is True


# ── inflection / synonym gaps of the same class (2026-09-28, round 3) ──────────
#
# A marker that caught one inflection but not its obvious siblings: "compliance" but
# not "compliant", "pass the" but not "passed the", "meet the" but not "meet all
# five", the "cumplir" family under "cumple" only, and the irregular "reduzco". Each
# is fixed as a general form (a stem or a verb+criterion combo), not a cohort string.

@pytest.mark.parametrize("question", [
    "Is my building compliant with the Passive House standard?",   # compliant, not compliance
    "Have I passed the airtightness requirement?",                 # passed the (past tense)
    "Does my design meet all five Passive House criteria?",        # meet (+criterion), not meet the
    "¿Supera mi edificio el criterio de hermeticidad?",            # supera … el criterio (split)
    "¿Estoy cumpliendo el requisito de energía primaria?",         # cumpliendo (cumpl stem)
])
def test_certification_intent_hears_inflections_and_synonyms(question):
    intent = brain.classify_turn_intent(question, {"web_mode": "off"})

    assert intent["certification_intent"] is True, question


@pytest.mark.parametrize("question", [
    # OVER-FIRE guards for the broadened meet/verb+criterion combo: a conformance verb
    # with no criterion word, and a criterion word with no conformance verb, each out.
    "Can we meet next week to review the project?",
    "What is the target U-value shown in my workbook?",
])
def test_the_conformance_combo_needs_both_a_verb_and_a_criterion_word(question):
    intent = brain.classify_turn_intent(question, {"web_mode": "off"})

    assert intent["certification_intent"] is False, question


def test_the_irregular_spanish_reduzco_is_an_optimization_request():
    """"reduc" misses "reduzco"/"reduzca" — the stem is redu-Z-, not redu-C-. The
    "reduzc" marker catches the irregular yo / subjunctive forms of reducir, while a
    bare "lowest/más bajo" value lookup still stays a value lookup."""
    intent = brain.classify_turn_intent(
        "¿Cómo reduzco la demanda de calefacción sin cambiar ventanas?",
        {"web_mode": "off"})
    assert intent["optimization"] is True

    neutral = brain.classify_turn_intent(
        "¿Cuál es el valor U más bajo de mi modelo?", {"web_mode": "off"})
    assert neutral["optimization"] is False


def test_expensive_measurement_reservation_is_single_flight(monkeypatch):
    brain._ACTIVE_EXPENSIVE.clear()
    brain._BACKGROUND_EXPENSIVE.clear()
    brain._EXPENSIVE_RESERVATIONS = 0


def test_expensive_measurement_status_deduplicates_background_future():
    from concurrent.futures import Future

    future = Future()
    record = {"future": future, "name": "evaluate_change", "started": time.monotonic()}
    brain._ACTIVE_EXPENSIVE.add(future)
    brain._BACKGROUND_EXPENSIVE.append(record)
    try:
        state = brain.expensive_measurement_status()
        assert state["running"] is True
        assert state["count"] == 1
    finally:
        brain._ACTIVE_EXPENSIVE.discard(future)
        brain._BACKGROUND_EXPENSIVE.clear()
    assert brain._reserve_expensive_slot() is True
    assert brain._reserve_expensive_slot() is False
    brain._EXPENSIVE_RESERVATIONS = 0


def test_sweep_variant_limit_is_configurable():
    assert brain.settings.BRAIN_SWEEP_MAX_VARIANTS == 3


def test_user_time_estimate_uses_the_offered_tool_costs():
    quick = brain._user_time_estimate([
        {"function": {"name": "read_file"}},
    ], 600.0)
    exact = brain._user_time_estimate([
        {"function": {"name": "evaluate_change"}},
    ], 600.0)
    assert "under" in quick and "safety limit" in quick
    assert "exact workbook" in exact and "resumable" in exact
    assert quick != exact


def test_durable_turn_does_not_inherit_the_interactive_deadline(ask):
    """The durable worker has no browser wall-clock ceiling by default."""
    _, events = ask(
        [[_chunk(content="The durable answer is complete.")]],
        ctx={"file_path": __file__, "conversation_id": "durable",
             "durable_job": True},
    )
    done = next(event for event in events if event["type"] == "done")
    assert done["header"]["deadline_s"] is None
    assert done["header"]["deadline_at"] is None
    status = next(event for event in events if event["type"] == "status")
    assert "no wall-clock deadline" in status["detail"]


def test_sweep_price_scales_with_the_number_of_variants():
    one = brain.tool_cost_s("sweep_changes", args={"variants": [{}]})
    three = brain.tool_cost_s("sweep_changes", args={"variants": [{}, {}, {}]})
    assert one < three
    assert three == (brain.settings.BRAIN_SWEEP_SETUP_COST_S
                     + 3 * brain.settings.BRAIN_SWEEP_COST_S)


def test_optimization_route_reports_disabled_web_search():
    history = [{"role": "user", "content": (
        "Improve my existing building and find suppliers for roof insulation."
    )}]
    messages = brain._opening_messages(
        history, {"file_path": "project.xlsx", "web_mode": "off"},
        brain._tools_for({"file_path": "project.xlsx", "web_mode": "off"}),
    )
    text = "\n".join(m["content"] for m in messages if m["role"] == "system")
    assert "Web Search is not available" in text


def test_tools_for_localized_v10_6_layout_keeps_criteria_tools(monkeypatch):
    monkeypatch.setattr(toolkit, "workbook_template",
                        lambda ctx: {"language": "DE", "phpp_version": "10.6"})
    offered = {tool["function"]["name"] for tool in brain._tools_for(
        {"file_id": "x", "file_path": "project.xlsx", "web_mode": "off"})}
    assert toolkit.LAYOUT_TOOLS.issubset(offered)
    assert "read_file" in offered


def test_opening_messages_requires_web_search_for_explicit_request():
    messages = brain._opening_messages(
        [{"role": "user", "content": "Haz una investigación web sobre este tema."}],
        {"web_mode": "search"}, brain._tools_for({"web_mode": "search"}))
    assert any("Call web_search at least once" in message["content"]
               for message in messages if message["role"] == "system")


# ── scripted fake LLM ─────────────────────────────────────────────────────────

def _chunk(*, content: str = "", reasoning: str = "", tool_calls=None, usage=None,
           finish_reason=None):
    delta = SimpleNamespace(content=content or None, tool_calls=tool_calls,
                            reasoning_content=reasoning or None)
    return SimpleNamespace(choices=[SimpleNamespace(delta=delta,
                                                    finish_reason=finish_reason)],
                           usage=usage)


def _tc(index: int, call_id: str, name: str, args: str):
    return SimpleNamespace(index=index, id=call_id,
                           function=SimpleNamespace(name=name, arguments=args))


class FakeLLM:
    """Replays one scripted round per ``create`` call and records its kwargs."""

    def __init__(self, rounds: list[list], *, raises: Exception | None = None):
        self.rounds = rounds
        self.raises = raises
        self.calls: list[dict] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    async def _create(self, **kwargs):
        # Snapshot the messages: the loop keeps appending to the same list — and,
        # with compaction, rewrites old messages in place — so a live reference
        # would let a later round rewrite what this call was sent.
        self.calls.append({**kwargs,
                           "messages": [{**m} for m in kwargs.get("messages") or []]})
        if self.raises is not None:
            raise self.raises
        chunks = self.rounds[min(len(self.calls) - 1, len(self.rounds) - 1)]

        async def _stream():
            for c in chunks:
                yield c
        return _stream()


def _run(history, ctx=None, **kw):
    async def _go():
        return [e async for e in brain.stream_reply(history, ctx or {}, **kw)]
    return asyncio.run(_go())


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    """A private conversation store for every test in this module.

    The carry stopped being process-only after test 7 (a `--reload` at 13:36 wiped
    it mid-conversation), so an ordinary turn now reads and writes
    `app.conversations`. The real store — data/arx.sqlite3 — is single-writer and
    a running backend holds it, so no test may go anywhere near it. Yielded, so a
    test that wants to put something durable in front of the loop can.
    """
    from app import conversations as cv
    from app.settings import settings as s
    monkeypatch.setattr(s, "DB_PATH", str(tmp_path / "brain.sqlite3"))
    previous, cv._conn = cv._conn, None
    cv.init_db()
    yield cv
    if cv._conn is not None:
        cv._conn.close()
    cv._conn = previous


@pytest.fixture(autouse=True)
def _clean_carry():
    """The conversation ledger carry is process-global; no test may inherit another's."""
    brain.forget_conversation()
    yield
    brain.forget_conversation()


@pytest.fixture
def ask(monkeypatch):
    """Install a scripted LLM and return a caller for one turn."""
    default_ctx = {"file_path": __file__, "conversation_id": "c1"}

    def _install(rounds, *, dispatch=None, raises=None, ctx=default_ctx, history=None):
        llm = FakeLLM(rounds, raises=raises)
        monkeypatch.setattr(brain, "_client", lambda provider: llm)
        if dispatch is not None:
            monkeypatch.setattr(brain.toolkit, "dispatch", dispatch)
        events = _run(history or [{"role": "user", "content": "what is the heating demand?"}],
                      ctx)
        return llm, events
    return _install


def _types(events):
    return [e["type"] for e in events]


def _unverified(text):
    """T3 preserves qualitative prose but labels its authority explicitly."""
    return "Unverified analysis (not a validated material result)\n\n" + text.strip()


def _assert_material(events, value, ref_id):
    """Legacy cited prose is replaced by canonical facts, never approved verbatim."""
    publication = events[-1]["publication"]
    assert publication["status"] == "partial"
    assert any(claim.get("value") == value and any(e["ref_id"] == ref_id for e in claim["evidence"])
               for claim in publication["claims"])
    assert publication["rendered_text"] == _text_of(events)
    assert f"[{ref_id}]" in _text_of(events)


@pytest.fixture
def material(tmp_path):
    """A real server-bound snapshot for tests whose witness is a material fact.

    Loop-policy stubs stay cheap and qualitative. Numeric/carry positives instead
    execute production capture/binding over actual bytes; no finalizer is patched.
    The bytes are an identity fixture, not a recalculation of an Excel workbook.
    """
    from app import claim_binding, uploads_store
    path = tmp_path / ("a" * 32 + "_material.xlsx")
    path.write_bytes(b"test material workbook identity")
    ctx = {"owner": "alice", "project_id": None, "file_id": "a" * 32,
           "file_path": str(path), "conversation_id": "c1"}
    ctx["material_context"] = {"owner": "alice", "project_id": None,
                               "workbooks": {ctx["file_id"]: uploads_store.sha256_path(path)}}

    def bind(ref):
        row = claim_binding.bind_result("read_file", evidence.result({}, [ref]),
            claim_binding.capture(ctx, str(path), ctx["file_id"]))["evidence"][0]
        assert row.get("material_binding"), "positive fixture must have production provenance"
        return SimpleNamespace(**row, to_dict=lambda: dict(row))

    return SimpleNamespace(ctx=ctx, ref=bind)


def test_numeric_citation_is_repaired_before_the_answer_is_emitted(ask):
    ref = evidence.cell_ref("Verification!I36", label="Heating demand", value=80.9877,
                            unit="kWh/(m2a)").to_dict()
    llm, result = ask([
        [_chunk(tool_calls=[_tc(0, "call1", "read_file", "{}")])],
        [_chunk(content="Heating demand is 80.99 kWh/(m2a) [c0000000000].")],
        [_chunk(content=json.dumps({"0": ref["ref_id"]}))],
    ], dispatch=lambda *args: {"data": _read_file_data(
        kpis=[("heating", "Verification!I36", "Heating demand", 80.9877)]), "evidence": [ref]})
    text = "".join(e.get("text", "") for e in result if e["type"] == "text")
    assert text == f"Heating demand is 80.99 kWh/(m2a) [{ref['ref_id']}]."
    usage = next(e["usage"] for e in result if e["type"] == "done")
    assert usage["unresolved_citations"] == 0
    assert usage["citation_repair_original_unknown"] == 1
    assert usage["citation_repair_count"] == 1
    assert len(llm.calls) == 3


def test_a_figure_with_no_citation_is_counted_on_a_real_turn(ask):
    """J4's counter, on the path it has to run on, catching what nothing caught.

    `_value_mismatches` above compares a figure against the ref BESIDE it, and its
    own docstring says *zero here does NOT establish that uncited prose or
    arithmetic is correct*. So the answer below — one grounded KPI and one stated
    from nowhere — passed every integrity check this platform had: the scrub found
    no bracket to reject, the reconciler found no pair to compare, and the turn
    reported clean. That is `DOC 16 §4`'s `fabricated_exact_number` floor going
    unmeasured, and it is a number in `usage` now.

    Asserted through `done.usage` rather than by reading `brain.py`, because a
    wiring guard that greps passes on a dead call — J3 learned that twice.
    """
    ref = evidence.cell_ref("Verification!I36", label="Heating demand", value=80.9877,
                            unit="kWh/(m2a)").to_dict()
    llm, result = ask([
        [_chunk(tool_calls=[_tc(0, "call1", "read_file", "{}")])],
        [_chunk(content=f"Heating demand is 80.99 kWh/(m2a) [{ref['ref_id']}]. "
                        "Cooling demand is 12.40.")],
    ], dispatch=lambda *args: {"data": _read_file_data(
        kpis=[("heating", "Verification!I36", "Heating demand", 80.9877)]),
        "evidence": [ref]})
    usage = next(e["usage"] for e in result if e["type"] == "done")

    assert usage["citation_value_mismatches"] == 0, (
        "the old counters see nothing wrong here, which is the point")
    assert usage["unresolved_citations"] == 0
    assert usage["quantitative_claims"] == 2, (
        "the bare exact value is part of the floor even without a recognised unit")
    assert usage["unsupported_claims"] == 1, (
        "the cooling figure is stated with no citation at all — the one failure "
        "mode the citation contract could not see")
    assert usage["claim_verdict"] == "escalate"
    assert any(e["type"] == "text" and "Cooling demand is 12.40." in e.get("text", "")
               for e in result), (
        "J4 reports the metric after streaming; it does not block publication")


def test_the_claim_counter_never_costs_a_turn_its_answer(ask, monkeypatch):
    """An integrity counter that can fail a turn is worse than one that is missing."""
    from app.cognition import claims

    monkeypatch.setattr(claims, "verify",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    ref = evidence.cell_ref("Verification!I36", label="Heating demand", value=80.9877,
                            unit="kWh/(m2a)").to_dict()
    llm, result = ask([
        [_chunk(tool_calls=[_tc(0, "call1", "read_file", "{}")])],
        [_chunk(content=f"Heating demand is 80.99 kWh/(m2a) [{ref['ref_id']}].")],
    ], dispatch=lambda *args: {"data": _read_file_data(
        kpis=[("heating", "Verification!I36", "Heating demand", 80.9877)]),
        "evidence": [ref]})
    text = "".join(e.get("text", "") for e in result if e["type"] == "text")
    assert "80.99" in text
    usage = next(e["usage"] for e in result if e["type"] == "done")
    assert "unsupported_claims" not in usage, (
        "the counter is absent rather than wrong, which is the honest outcome")


@pytest.mark.parametrize("path", ["loop", "closing", "language"])
def test_provider_response_is_explicitly_closed(path, monkeypatch):
    class Response:
        closed = False
        async def __aiter__(self):
            yield _chunk(content="The result is available.")
        async def close(self):
            self.closed = True
    response = Response()
    async def create(**kwargs):
        return response
    llm = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    monkeypatch.setattr(brain, "_client", lambda provider: llm)
    if path == "loop":
        _run([{"role": "user", "content": "Hello"}])
    elif path == "closing":
        asyncio.run(brain._closing_pass(llm, "test", [], "Question", "Evidence",
                                       deadline=time.monotonic() + 10, usage={}))
    else:
        asyncio.run(brain._language_pass(llm, "test", [], "Question", "Answer", "en",
                                        deadline=time.monotonic() + 10, usage={}))
    assert response.closed, "HTTP response was left to asynchronous-generator shutdown"


def _first(events, type_):
    return next(e for e in events if e["type"] == type_)


# ── payloads the executors actually produce ───────────────────────────────────
#
# A tool that declares an `app.tool_spec.ToolSpec` renders its own payload, and
# `brain._tool_message` lands that render under `result`; `data` is what a tool
# with NO declared contract still gets. So a stub returning some other shape is
# not a smaller version of the truth — a render is written against its executor's
# shape, drops what it does not recognise, and hands the model a page with the
# number missing.
#
# That is not cosmetic. `failures.saw(tool_msg["content"])` records EXACTLY what
# the model was shown, and `FailureLog.was_shown` decides from it whether a later
# argument value is a lookup or a guess. A stub the render cannot read therefore
# silently turns dispatched calls into redirects — which is the very mechanism
# `test_repeating_one_dead_end_does_not_spend_the_whole_failure_budget` exists to
# measure. These builders return `toolkit.read_file`'s, `toolkit.explain_number`'s
# and `toolkit.find_levers`' real shapes, so what a test shows the model is what
# production shows it.


def _read_file_data(*, kpis=(), file="reference.xlsx", sheets=("Verification",)):
    """`toolkit.read_file`'s payload. Each `kpis` row is (kpi, coordinate, label, value)."""
    return {
        "file": file,
        # `{}` is the honest stub: a workbook compiled before W4.9 recorded no
        # template, which the schema allows and the tools treat as unknown rather
        # than unsupported.
        "template": {},
        "kpis": [{"kpi": kpi, "label": label, "coordinate": coord, "value": value,
                  "sheet": coord.split("!")[0], "unit": "kWh/(m²a)", "limit": None,
                  "limit_source": None, "limit_exactness": None, "limit_cell": None,
                  "qualification": None,
                  "verdict": None, "margin": None}
                 for kpi, coord, label, value in kpis],
        "sheets": list(sheets),
        "integrity": {"cycles": 0, "crashed": 0, "unresolved": 0},
        "graph": {"cells": 592804, "named_ranges": 2216},
        "active_selections": {},
        "limits_source": None,
        "disclaimer": toolkit.DISCLAIMER,
    }


def _explain_number_data(*, target, value, label=None):
    """`toolkit.explain_number`'s payload, reduced to a one-node chain."""
    return {
        "target": target, "value": value, "label": label,
        "formula": f"={target}", "chain": [f"  {target} = {value}"], "inputs": [],
        "stats": {"node_count": 1, "edge_count": 0, "depth_reached": 1,
                  "input_count": 0, "depth_limit": 6},
        "truncated": [],
    }


def _find_levers_data(*, levers, target="Verification!I36", kpi="heating_demand"):
    """`toolkit.find_levers`' payload. `levers` is a sequence of (lever, coordinate)."""
    return {
        "note": "", "blocked_by_dormant_terms": [], "target": target, "kpi": kpi,
        "lever_count": len(levers),
        "levers": [{"lever": lever, "coordinate": coord, "cell_count": 1,
                    "kind": "scalar", "writable_by_platform": lever,
                    "reaches_kpi": True, "takes": "a U-value in W/(m²K)"}
                   for lever, coord in levers],
        "also_in_cone": [], "also_in_cone_note": "",
    }


def test_the_stub_payloads_here_are_the_shapes_the_specs_declare():
    """The builders above are worth something only while they still validate.

    A stub that drifts out of its schema does not fail loudly: the render stops
    recognising it and prints a page without the numbers, and every test that
    depends on a value having been SHOWN then passes or fails for a reason nothing
    in it names. Catch the drift here instead, where it says so.
    """
    from app import tool_spec
    tool_spec.load_specs()
    payloads = {
        "read_file": _read_file_data(kpis=[("heating_demand", "Verification!I36",
                                            "Heating demand", 15.2)]),
        "explain_number": _explain_number_data(target="Verification!I37", value=5.1),
        "find_levers": _find_levers_data(levers=[("wall_u", "U-values!R55")]),
    }
    for name, data in payloads.items():
        spec = tool_spec.get(name)
        assert spec is not None, f"{name} lost its spec; this fixture is now untested"
        assert tool_spec.validate(spec, data) == [], f"{name} stub drifted from its schema"


# ── the plain path ────────────────────────────────────────────────────────────

def test_a_text_only_turn_streams_text_and_closes_with_an_empty_ledger(ask):
    _, ev = ask([[_chunk(content="No workbook "), _chunk(content="is loaded.")]])

    assert "".join(e["text"] for e in ev if e["type"] == "text") == _unverified("No workbook is loaded.")
    assert _types(ev)[-1] == "done"
    done = ev[-1]
    assert done["ledger"] == [] and done["lanes"] == {}


def test_reasoning_never_leaks_into_the_answer(ask):
    _, ev = ask([[_chunk(reasoning="Let me check "), _chunk(reasoning="the file."),
                  _chunk(content="Here it is.")]])

    assert "".join(e["text"] for e in ev if e["type"] == "reasoning") == "Let me check the file."
    assert "".join(e["text"] for e in ev if e["type"] == "text") == _unverified("Here it is.")


def test_usage_is_accumulated_across_rounds(ask):
    usage = SimpleNamespace(prompt_tokens=100, completion_tokens=20,
                            prompt_cache_hit_tokens=64)
    _, ev = ask([[_chunk(content="hi", usage=usage)]])

    # The three context-composition keys are ESTIMATES over whatever this fixture
    # happened to assemble, so they are asserted by shape and not pinned to a
    # number — pinning one here would make every prompt edit a red test, and would
    # be exactly the unmeasured-number-as-fact this repository forbids. Everything
    # billable or countable stays an exact comparison below.
    measured = dict(ev[-1]["usage"])
    assert measured.pop("pressure_tokens") > 0
    assert measured.pop("projected_tokens") >= measured["prompt"] * 0  # >= pressure
    assert measured.pop("context_window") is None      # no provider states one yet
    # When the turn's first usage report landed (2026-09-29): DeepSeek bills half
    # outside its peak hours, and `cost.cost_for_usage` prices the turn at this
    # instant. A wall-clock value, so asserted by shape — but asserted, because a
    # record without it is billed at full price for ever.
    priced_at = measured.pop("priced_at")
    assert isinstance(priced_at, float) and abs(priced_at - time.time()) < 600

    # `by_model` (A3.1, 2026-09-08) is popped and asserted on its own rather than
    # inlined, because its VALUE is the model the round actually ran on and the
    # fixture picks that from settings — inlining a model name here would pin a
    # configuration, not a behaviour. Asserted at all because the whole point of the
    # unit is that a turn's tokens are attributable: research rounds bill at the loop
    # model's rate, the answering round at the answer model's, and before this they
    # all billed as pro (measured: up to 4.98x over).
    from app.settings import settings as _s

    by_model = measured.pop("by_model")
    assert list(by_model) == [_s.provider_model("deepseek")], by_model
    assert by_model[_s.provider_model("deepseek")] == {
        "prompt": 100, "completion": 20, "cached": 64}

    assert measured == {"prompt": 100, "completion": 20, "cached": 64,
                               "cache_hit_ratio": 0.64, "cache_warn": False,
                               "unresolved_citations": 0,
                               "citation_value_mismatches": 0,
                               "citation_value_mismatch_details": [],
                               # A workbook that failed `verified_baseline`
                               # (`app/unverified_workbook.py`): none here.
                               "unverified_workbook": False,
                               "unverified_withdrawn_refs": 0,
                               "unverified_withdrawn_citations": 0,
                               "unverified_withdrawn_quotes": 0,
                               # J4's four. This assertion is the reason they are
                               # listed rather than merged in quietly: a new usage
                               # key has to be declared here, which is the guard
                               # working, not an obstacle.
                               "unsupported_claims": 0,
                               "quantitative_claims": 0,
                               "uncited_figures": 0,
                               "claim_verdict": "pass",
                               "answer_publication_blocked": False,
                               "material_publication_status": "unverified",
                               "material_claims": 0, "material_unresolved": 0,
                               "answer_publication_unresolved_markers": 0,
                               "published_citation_value_mismatches": 0,
                               "published_unresolved_citations": 0,
                               "burned_rounds": 0,
                               "answer_source": "model", "rounds_used": 1,
                               "tool_calls": 0, "tool_failures": 0, "dead_ends": 0,
                               "refused_calls": 0, "deadline_hit": False,
                               "turn_cut": False, "intention_nudged": False,
                               "pending_calls": 0,
                               "background_tasks": 0, "landed_results": 0,
                               "dead_ends_known": 0, "dead_ends_learned": 0,
                               "language_fixed": False, "reasoning_tokens": 0,
                               "reasoning_downgraded": False,
                               "carried_citations": 0, "carried_available": 0,
                               "unaffordable_calls": 0,
                               "malformed_tool_args": 0,
                               # O3's live counter and its detail list, written
                               # unconditionally like the citation pair above:
                               # an integrity key that appears only on the turns
                               # that failed cannot distinguish "clean" from
                               # "never measured", which is the shape CLAUDE.md
                               # records this platform paying for twice. Summed
                               # by `/ops/turns` into
                               # `integrity_totals_in_window`, so a new key here
                               # is only half a decision — see
                               # `tests/test_ledger_admission.py`.
                               "computed_input_refusals": 0,
                               "computed_input_refusal_details": [],
                               # CiteFix (deterministic): swaps performed, and
                               # the mismatches no swap could repair.
                               "citation_swap": "shadow",
                               "citation_swaps": 0,
                               "citation_swap_proposed": 0,
                               "citation_swap_details": [],
                               "citation_swap_skipped": {"ambiguous": 0,
                                                         "unmatched": 0},
                               # Proof-carrying numbers, telemetry by default
                               # (`app/number_proof.py`). Written every turn so
                               # "no unbacked number" and "never checked" differ.
                               "number_check": "telemetry",
                               "numbers_checked": 0,
                               "unbacked_numbers": 0,
                               "number_rules": {},
                               "number_exemptions": {},
                               "unbacked_number_details": [],
                               "published_unbacked_numbers": 0}


def test_a_citation_the_ledger_cannot_resolve_is_counted(ask):
    # A fabricated id is the one failure the ledger cannot catch for itself, so the
    # turn reports how many it saw rather than leaving it to be found by reading.
    _, ev = ask([[_chunk(content="57.5 kWh/(m²a) [cdeadbeef01].")]])

    assert ev[-1]["usage"]["unresolved_citations"] == 1


def test_a_workbook_backed_answer_carries_the_disclaimer(ask):
    ref = evidence.cell_ref("Verification!I36", label="Heating demand", value=57.5)
    ok = lambda *a, **k: evidence.result({"value": 57.5}, [ref])  # noqa: E731
    _, ev = ask([[_chunk(tool_calls=[_tc(0, "t1", "read_file", "{}")])],
                 [_chunk(content="57.5 kWh/(m²a).")]], dispatch=ok)

    # The model forgot this in 12 of 14 measured answers, so the loop appends it.
    assert "not a Passive House certification" in ev[-1]["disclaimer"]


def test_a_knowledge_only_answer_carries_no_workbook_disclaimer(ask):
    _, ev = ask([[_chunk(content="The limit is n50 ≤ 0.6 h⁻¹.")]])

    assert ev[-1]["disclaimer"] == ""


def test_only_contract_event_types_are_emitted(ask):
    ref = evidence.cell_ref("Verification!I36", label="Heating demand", value=15.2)
    ok = lambda *a, **k: evidence.result({"value": 15.2}, [ref])  # noqa: E731
    _, ev = ask([[_chunk(tool_calls=[_tc(0, "t1", "read_file", "{}")])],
                 [_chunk(content="15.2 kWh/m²a.")]], dispatch=ok)

    assert ev[0]["type"] == "status"
    assert ev[0]["stage"] == "thinking"
    assert ev[0]["detail"].startswith("preparing the analysis — initial estimate:")
    assert set(_types(ev)) <= {"status", "reasoning", "text", "tool_call",
                               "tool_result", "evidence", "error", "done"}


def test_a_waiting_model_keeps_the_stream_alive_with_thinking_heartbeats(monkeypatch):
    """A provider that is slow before its first chunk must not make the UI blank."""
    class DelayedLLM:
        def __init__(self, release):
            self.release = release
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

        async def _create(self, **kwargs):
            await self.release.wait()

            async def stream():
                yield _chunk(content="The workbook is ready.")
            return stream()

    async def run():
        release = asyncio.Event()
        monkeypatch.setattr(brain, "TOOL_HEARTBEAT_S", 0.001)
        monkeypatch.setattr(brain, "_client", lambda provider: DelayedLLM(release))
        stream = brain.stream_reply(
            [{"role": "user", "content": "Read the workbook."}],
            {"file_path": __file__, "conversation_id": "c1"},
        )
        initial = await anext(stream)
        heartbeat = await anext(stream)
        release.set()
        return initial, heartbeat, [event async for event in stream]

    initial, heartbeat, rest = asyncio.run(run())
    assert initial["type"] == "status"
    assert initial["stage"] == "thinking"
    assert initial["detail"].startswith("preparing the analysis — initial estimate:")
    assert heartbeat == {"type": "status", "stage": "thinking",
                         "detail": "waiting for the model response"}
    assert rest[-1]["type"] == "done"


def test_an_unresponsive_model_closes_the_turn_after_heartbeats(monkeypatch):
    """A provider timeout remains visible and produces the terminal stream pair."""
    class UnresponsiveLLM:
        def __init__(self):
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

        async def _create(self, **kwargs):
            await asyncio.Event().wait()

    async def run():
        monkeypatch.setattr(brain, "TOOL_HEARTBEAT_S", 0.001)
        monkeypatch.setattr(brain.settings, "COPILOT_REQUEST_TIMEOUT_S", 0.001)
        monkeypatch.setattr(brain.settings, "BRAIN_LLM_RETRY", False)
        monkeypatch.setattr(brain, "_client", lambda provider: UnresponsiveLLM())
        return [event async for event in brain.stream_reply(
            [{"role": "user", "content": "Read the workbook."}],
            {"file_path": __file__, "conversation_id": "c1"},
        )]

    events = asyncio.run(run())
    assert any(event == {"type": "status", "stage": "thinking",
                         "detail": "waiting for the model response"}
               for event in events)
    assert any(event["type"] == "error" for event in events)
    assert events[-1]["type"] == "done"
    assert events[-1]["publication"]["status"] == "blocked"
    assert events[-1]["publication"]["claims"] == []


# ── tools ─────────────────────────────────────────────────────────────────────

def test_a_tool_call_publishes_evidence_before_its_result(ask):
    ref = evidence.cell_ref("Verification!I36", label="Heating demand", value=15.2)
    _, ev = ask([[_chunk(tool_calls=[_tc(0, "t1", "read_file", '{"file_path": "x.xlsx"}')])],
                 [_chunk(content="done")]],
                dispatch=lambda *a, **k: evidence.result({"kpi": 15.2}, [ref]))

    order = _types(ev)
    assert order.index("tool_call") < order.index("evidence") < order.index("tool_result")
    assert _first(ev, "tool_call")["args"] == {"file_path": "x.xlsx"}
    assert _first(ev, "evidence")["refs"][0]["ref_id"] == ref.ref_id
    result = _first(ev, "tool_result")
    assert result["ok"] and result["data"] == {"kpi": 15.2}
    assert result["summary"] == "kpi=15.2"


def test_the_ledger_dedupes_refs_and_counts_lanes(ask):
    cell = evidence.cell_ref("Verification!I36", label="Heating demand", value=15.2)
    passage = evidence.passage_ref("PHPP manual", label="Criteria", section="3.1")
    both = evidence.result({"a": 1}, [cell, passage])
    _, ev = ask([[_chunk(tool_calls=[_tc(0, "t1", "read_file", "{}"),
                                     _tc(1, "t2", "search_knowledge", "{}")])],
                 [_chunk(content="done")]],
                dispatch=lambda *a, **k: both)

    published = [r["ref_id"] for e in ev if e["type"] == "evidence" for r in e["refs"]]
    assert sorted(published) == sorted({cell.ref_id, passage.ref_id})
    assert ev[-1]["lanes"] == {"file_graph": 1, "corpus": 1}
    assert len(ev[-1]["ledger"]) == 2


def test_a_failed_tool_carries_guidance_and_no_evidence(ask):
    fail = evidence.error("File not found: x.xlsx", guidance="Upload a workbook.")
    fail["evidence"] = [evidence.cell_ref("A1", label="bogus").to_dict()]
    _, ev = ask([[_chunk(tool_calls=[_tc(0, "t1", "read_file", "{}")])],
                 [_chunk(content="I could not read it.")]],
                dispatch=lambda *a, **k: fail)

    result = _first(ev, "tool_result")
    assert result["ok"] is False
    assert result["data"] is None and result["evidence"] == []
    assert result["guidance"] == "Upload a workbook."
    # A ref a failing tool tried to smuggle out must not become citable.
    assert ev[-1]["ledger"] == []
    assert "evidence" not in _types(ev)


def test_tools_receive_the_turn_context_not_the_models_word_for_it(ask):
    seen: list[tuple] = []

    def dispatch(name, args, ctx, request_id=None):
        seen.append((name, args, ctx, request_id))
        return evidence.result({"ok": True}, [])

    ctx = {"file_path": "/tmp/real.xlsx", "file_id": "abc", "conversation_id": "c9"}
    ask([[_chunk(tool_calls=[_tc(0, "t1", "audit_file", "{}")])], [_chunk(content="ok")]],
        dispatch=dispatch, ctx=ctx)

    name, args, got_ctx, req = seen[0]
    assert name == "audit_file" and args == {}
    assert got_ctx["file_path"] == "/tmp/real.xlsx" and got_ctx["conversation_id"] == "c9"


def test_malformed_tool_arguments_are_refused_not_dispatched(ask):
    """Wave 0 changed this contract deliberately, and the old name stated the old one.

    Unparseable arguments used to DEGRADE to ``{}`` and be dispatched: ``read_file``
    ran with no arguments, produced a plausible payload, and nothing downstream could
    tell that the model's actual request had been dropped. On a platform whose whole
    claim is that a number is traceable to what was asked, a silently-substituted
    argument is the one failure mode that must not exist.

    Now the call is refused at the HEAD of the refusal cascade — ahead of every gate
    that reads ``args``, because those gates key on ``_canon(args)`` and a degraded
    ``{}`` would write the identical-call counter, the failure log and the dead-end
    record against arguments the model never sent.

    The ``tool_call`` event still carries ``{}``: the client is told a call was
    attempted and what could be parsed of it. What changed is that nothing runs.
    """
    seen = []
    llm, ev = ask([[_chunk(tool_calls=[_tc(0, "t1", "read_file", "{not json")])],
                   [_chunk(content="ok")]],
                  dispatch=lambda n, a, c, r=None: (seen.append(a),
                                                    evidence.result({"ok": 1}, []))[1])

    assert seen == []                                   # nothing was dispatched
    assert _first(ev, "tool_call")["args"] == {}         # but the attempt is visible
    assert ev[-1]["usage"]["malformed_tool_args"] == 1   # and it is counted


def test_the_tool_turn_is_replayed_to_the_model_with_its_reasoning(ask):
    ref = evidence.cell_ref("Verification!I36", label="Heating demand", value=15.2)
    data = _read_file_data(kpis=[("heating_demand", "Verification!I36",
                                  "Heating demand", 15.2)])
    llm, _ = ask([[_chunk(reasoning="think"),
                   _chunk(tool_calls=[_tc(0, "t1", "read_file", "{}")])],
                  [_chunk(content="15.2")]],
                 dispatch=lambda *a, **k: evidence.result(data, [ref]))

    convo = llm.calls[1]["messages"]
    assistant = next(m for m in convo if m["role"] == "assistant")
    # DeepSeek V4 rejects a tool-call turn that dropped its reasoning, and rejects
    # a null content with no text — both are contract, not style.
    assert assistant["reasoning_content"] == "think"
    assert assistant["content"] == ""
    assert assistant["tool_calls"][0]["function"]["name"] == "read_file"

    tool_msg = next(m for m in convo if m["role"] == "tool")
    payload = json.loads(tool_msg["content"])
    # `result`, not `data`: read_file declares a ToolSpec, so its own render is
    # what the model is replayed — and the two keys are kept distinct so a reader
    # can tell "the tool chose this" from "a byte counter shrank this" without
    # inspecting the type of a value. `data` would mean read_file had lost its
    # contract, so its absence is asserted rather than assumed.
    assert "data" not in payload
    rendered = payload["result"]
    # What the replay is FOR: the number, the cell it came from, and the sentence
    # that stops the number being read as a certification, all reaching the model.
    assert "15.2" in rendered
    assert "Verification!I36" in rendered
    assert toolkit.DISCLAIMER in rendered
    # The VALUE ships with the id from the first round, not only from the
    # compacted copy one round later — see test 7 and _tool_message.
    assert payload["citable_evidence"] == [{"ref": ref.ref_id, "label": "Heating demand",
                                            "value": 15.2}]


# ── modes ─────────────────────────────────────────────────────────────────────

def test_knowledge_mode_offers_only_the_tools_that_can_work(ask):
    # Offering the file tools with no file bought failed calls: one measured turn
    # spent a whole round on a doomed read_file before answering.
    llm, _ = ask([[_chunk(content="EnerPHit is the retrofit standard.")]], ctx={})

    names = {t["function"]["name"] for t in llm.calls[0]["tools"]}
    assert names == brain.KNOWLEDGE_TOOLS - brain.WEB_TOOLS
    system = " ".join(m["content"] for m in llm.calls[0]["messages"] if m["role"] == "system")
    assert "KNOWLEDGE MODE" in system


def test_knowledge_mode_is_framed_as_supported_not_as_a_failure(ask):
    llm, _ = ask([[_chunk(content="ok")]], ctx={})

    system = " ".join(m["content"] for m in llm.calls[0]["messages"] if m["role"] == "system")
    # The old wording told the model to refuse and ask for an upload, which is the
    # opposite of what this mode is for.
    assert "ask for an upload rather than answering" not in system
    assert "not a degraded one" in system


def test_a_loaded_workbook_offers_every_tool(ask):
    """CORRECTED for A4 (2026-08-31), and stated by NAME rather than by count.

    This read ``len(llm.calls[0]["tools"]) == len(toolkit.TOOLS)`` and measured 28
    against 27. What it means to assert — every tool the toolkit has is offered to a
    turn with a workbook — is unchanged and still true; what changed is that the
    offered set is now a strict superset by exactly one, ``brain.EXIT_PLAN_MODE``.
    That schema is declared in ``brain.py`` and has no ``toolkit.EXECUTORS`` entry
    on purpose: presenting a plan writes ``plan_json``, streams the plan as the
    turn's answer and CONCLUDES THE TURN — three effects that live in
    ``stream_reply``'s own state and that ``dispatch(args, ctx) -> payload`` cannot
    reach.

    Naming both halves is stronger than the count it replaces: a count would have
    stayed green if a toolkit tool had been dropped while a loop tool was added.
    """
    llm, _ = ask([[_chunk(content="ok")]], ctx={"file_path": "/tmp/x.xlsx"})

    offered = {t["function"]["name"] for t in llm.calls[0]["tools"]}
    assert offered == ({t["function"]["name"] for t in toolkit.TOOLS}
                       - brain.WEB_TOOLS | {brain.EXIT_PLAN_MODE})


def test_web_mode_offers_web_tools_when_enabled(ask):
    llm, _ = ask([[_chunk(content="ok")]], ctx={"web_mode": "search"})
    offered = {t["function"]["name"] for t in llm.calls[0]["tools"]}
    assert brain.WEB_TOOLS <= offered


# ── bounds ────────────────────────────────────────────────────────────────────

def test_a_model_that_only_calls_tools_is_forced_to_answer(ask, monkeypatch):
    monkeypatch.setattr(brain, "MAX_ROUNDS", 3)
    runs = []
    llm, ev = ask([[_chunk(tool_calls=[_tc(0, "t1", "read_file", "{}")])]],
                  dispatch=lambda *a, **k: (runs.append(1), evidence.result({"ok": 1}, []))[1])

    # Successful operations now supply a receipt even without evidence refs:
    # one tool-free recovery pass reports that receipt, within the existing bound.
    assert len(llm.calls) == brain.MAX_ROUNDS + 1
    assert llm.calls[0]["tools"] is not None
    assert "tool_choice" not in llm.calls[0]
    # The final round forbids tool use but keeps the schema on the request. Removing
    # it while the history is full of tool-call turns made the provider emit its own
    # chat template as the answer, and it also threw away the cached prefix.
    assert llm.calls[-1]["tools"] is not None
    assert llm.calls[-1]["tool_choice"] == "none"
    assert llm.calls[-1]["messages"][-1]["role"] == "system"
    # …and a tool call made anyway on that round is dropped, not run: nothing could
    # carry its result to the user, and these tools recalculate real workbooks.
    assert len(runs) == 2
    assert _types(ev)[-1] == "done"


def test_a_round_that_thinks_itself_out_of_budget_is_retried_without_thinking(ask, monkeypatch):
    # The token budget is shared between reasoning and content, so a round can spend
    # all of it thinking and emit neither text nor a tool call. Treating that as a
    # finished turn handed the user an empty answer after a full agent loop.
    monkeypatch.setattr(brain.settings, "LLM_THINKING", True)
    llm, ev = ask([[_chunk(reasoning="Still working out the contributors…",
                           finish_reason="length")],
                   [_chunk(tool_calls=[_tc(0, "t1", "read_file", "{}")])],
                   [_chunk(content="The available evidence is ready for review.")]])

    # The retry is the SAME round again with thinking off — tools still offered, so
    # the model can act on the plan it was midway through. Jumping straight to the
    # answer instead discards that plan and produces a turn with nothing to say.
    assert llm.calls[1]["extra_body"] == {"thinking": {"type": "disabled"}}
    assert llm.calls[1]["tools"] is not None
    assert "tool_choice" not in llm.calls[1]
    assert ev[-1]["usage"]["burned_rounds"] == 1
    assert "".join(e["text"] for e in ev if e["type"] == "text") == _unverified("The available evidence is ready for review.")


def test_a_template_leak_on_the_final_round_is_retried_not_swallowed(ask, monkeypatch):
    # This shipped a one-character answer after a 217-second turn: the guard cleared
    # the buffer on the last round and there was no round left to try again in.
    monkeypatch.setattr(brain, "MAX_ROUNDS", 1)
    llm, ev = ask([[_chunk(content="<｜tool▁calls▁begin｜>read_file")],
                   [_chunk(content="The available evidence is ready for review.")]])

    assert "".join(e["text"] for e in ev if e["type"] == "text") == _unverified("The available evidence is ready for review.")
    assert any("plain prose" in m["content"]
               for m in llm.calls[1]["messages"] if m["role"] == "system")


def test_an_answer_shorter_than_the_sniff_window_still_reaches_the_user(ask):
    # The opening characters are held back to check for template markup; a short
    # answer never reaches that threshold and must be flushed when the stream ends.
    short = "Hello."  # Shortness, not an unsupported quantity, is the witness.
    assert len(short) < brain.TEMPLATE_SNIFF_CHARS
    _, ev = ask([[_chunk(content=short)]])

    assert "".join(e["text"] for e in ev if e["type"] == "text") == _unverified(short)


def test_provider_chat_template_is_never_shown_as_an_answer(ask, monkeypatch):
    # Measured on 3 of 14 turns: the provider emits its own tool-call template as
    # content, and the whole answer body was that markup.
    monkeypatch.setattr(brain.settings, "LLM_THINKING", True)
    llm, ev = ask([[_chunk(content="<｜tool▁calls▁begin｜>read_file")],
                   [_chunk(content="The available evidence is ready for review.")]])

    assert "".join(e["text"] for e in ev if e["type"] == "text") == _unverified("The available evidence is ready for review.")
    assert llm.calls[1]["extra_body"] == {"thinking": {"type": "disabled"}}


def test_a_turn_with_nothing_at_all_to_say_still_says_so(ask):
    # The one remaining leaf case: no evidence, no failures, nothing gathered. An
    # error is honest here — everywhere else it was a bug.
    llm, ev = ask([[_chunk(reasoning="…")]])

    assert ev[-1]["publication"]["status"] == "blocked"
    assert ev[-1]["publication"]["claims"] == []
    assert _text_of(ev) == ev[-1]["publication"]["rendered_text"]
    err = _first(ev, "error")
    assert "never produced an answer" in err["message"] and err["guidance"]
    assert ev[-1]["usage"]["answer_source"] == "material_fallback"
    assert _types(ev)[-1] == "done"


# ── a turn must never end with nothing ────────────────────────────────────────
#
# The measured failure this section exists for: 19 tool calls, seven of them the
# same tool re-guessing one argument, all 8 rounds consumed, three minutes elapsed,
# and the user shown "The model gathered evidence but never produced an answer."
# The file had already been read, compliance checked and levers found for three
# KPIs. The turn had plenty to say and said none of it.

def _always_fails(message="unknown lever 'shading'"):
    def dispatch(name, args, ctx, request_id=None):
        return evidence.error(message, guidance="Pass a coordinate instead.")
    return dispatch


def _text_of(ev):
    return "".join(e["text"] for e in ev if e["type"] == "text")


def test_a_turn_whose_tools_fail_still_answers_from_the_ledger(ask):
    """The reproduction. Fails on HEAD: HEAD emits an error and no text at all."""
    ref = evidence.cell_ref("Verification!I36", label="Heating demand", value=57.5,
                            unit="kWh/(m²a)")
    calls = {"n": 0}

    def dispatch(name, args, ctx, request_id=None):
        calls["n"] += 1
        if calls["n"] == 1:
            return evidence.result({"heating_demand": 57.5}, [ref])
        return evidence.error(f"no lever named {args.get('lever')!r}")

    llm, ev = ask([[_chunk(tool_calls=[_tc(0, "t1", "read_file", "{}")])],
                   [_chunk(tool_calls=[_tc(0, "t2", "trace_impact", '{"lever": "shading"}')])],
                   # the exact repeat is refused before dispatch; the two further
                   # guesses are lookup misses, which teach rather than ban and so
                   # spend the failure budget instead
                   [_chunk(tool_calls=[_tc(0, "t3", "trace_impact", '{"lever": "shading"}')])],
                   [_chunk(tool_calls=[_tc(0, "t4", "trace_impact", '{"lever": "glazing"}')])],
                   [_chunk(tool_calls=[_tc(0, "t5", "trace_impact", '{"lever": "orient"}')])]],
                  dispatch=dispatch)

    answer = _text_of(ev)
    assert answer, "the turn ended with nothing — this is the bug"
    assert ref.ref_id in answer, "the answer must carry a ref the ledger can resolve"
    assert "57.5" in answer
    usage = ev[-1]["usage"]
    assert usage["answer_source"] == "ledger_fallback"
    assert usage["tool_failures"] and usage["refused_calls"]


def test_generic_tool_failures_force_a_ledger_close(ask):
    """Repeated tool errors must end exploration before it consumes all rounds."""
    ref = evidence.cell_ref("Verification!I36", label="Heating demand", value=57.5)
    dispatch = _always_fails("recalculation failed: LibreOffice exited 134")
    llm, ev = ask([
        [_chunk(tool_calls=[_tc(0, "t1", "evaluate_change", '{"changes": {"n50": 0.4}}')])],
        [_chunk(tool_calls=[_tc(0, "t2", "evaluate_change", '{"changes": {"n50": 0.3}}')])],
        [_chunk(tool_calls=[_tc(0, "t3", "evaluate_change", '{"changes": {"n50": 0.2}}')])],
        [_chunk(content="The exact recalculation failed.")],
    ], dispatch=dispatch)

    assert len(llm.calls) <= brain.MAX_TOOL_FAILURES + 1
    assert _text_of(ev)
    assert ev[-1]["usage"]["tool_failures"] >= brain.MAX_TOOL_FAILURES


def test_the_closing_pass_writes_the_answer_the_loop_never_did(ask, monkeypatch):
    monkeypatch.setattr(brain, "MAX_ROUNDS", 2)
    ref = evidence.cell_ref("Verification!I36", label="Heating demand", value=57.5)
    silent = [_chunk(reasoning="…", finish_reason="length")]
    llm, ev = ask([[_chunk(tool_calls=[_tc(0, "t1", "read_file", "{}")])],
                   silent, silent, silent,
                   [_chunk(content="Your heating demand is 57.5 kWh/(m²a) [%s]." % ref.ref_id)]],
                  dispatch=lambda *a, **k: evidence.result({"heating_demand": 57.5}, [ref]))

    assert _text_of(ev) == f"Your heating demand is 57.5 kWh/(m²a) [{ref.ref_id}]."
    assert ev[-1]["usage"]["answer_source"] == "recovery"
    assert ev[-1]["usage"]["unresolved_citations"] == 0
    # The closing pass is primed with a brief the platform built, not with the
    # transcript that just went silent — that transcript is the failure.
    closing = llm.calls[-1]
    assert closing["tool_choice"] == "none"
    assert closing["extra_body"] == {"thinking": {"type": "disabled"}}
    assert not any(m["role"] == "tool" for m in closing["messages"])
    assert ref.ref_id in closing["messages"][-1]["content"]


def test_the_loop_stays_within_its_round_bound_including_the_closing_pass(ask):
    ref = evidence.cell_ref("Verification!I36", label="Heating demand", value=57.5)
    llm, ev = ask([[_chunk(tool_calls=[_tc(0, "t1", "read_file", "{}")])]],
                  dispatch=lambda *a, **k: evidence.result({"kpi": 57.5}, [ref]))

    assert len(llm.calls) <= brain.MAX_ROUNDS + brain.MAX_STALL_RETRIES + 1
    assert _text_of(ev)


def test_recovery_knows_what_opened_and_what_was_saved(ask, monkeypatch):
    monkeypatch.setattr(brain, "MAX_ROUNDS", 2)
    source = evidence.web_ref("https://manufacturer.example/detail.pdf", label="Official detail",
                              text="The tested installation uses a pre-wall support.")
    intent = {"intent_id": "intent-1", "intent_version": "version-1", "observation_id": "observed-1",
              "state": "confirmed", "scope": "owner",
              "receipt": {"verification": "persisted", "source_id": "saved-1", "chunk_id": "chunk-1",
                          "status": "candidate", "scope": "owner"}}
    monkeypatch.setattr(brain, "_knowledge_intent_rows", lambda ctx: [intent])
    monkeypatch.setattr(brain.toolkit.web_knowledge, "validate_context", lambda **kwargs: None)
    monkeypatch.setattr(brain.toolkit.web_knowledge, "get_intent", lambda **kwargs: intent)

    def dispatch(name, args, ctx, *unused):
        if name == "web_open" and "missing" in args["url"]:
            return evidence.error("404 for missing.pdf")
        if name == "web_open":
            return evidence.result({"page": {"url": source.url}}, [source])
        return evidence.result({"intent": intent, "note": "Previously confirmed source."}, [])

    silent = [_chunk(reasoning="…", finish_reason="length")]
    llm, ev = ask([
        [_chunk(tool_calls=[
            _tc(0, "open", "web_open", json.dumps({"url": source.url})),
            _tc(1, "missing", "web_open", '{"url":"https://manufacturer.example/missing.pdf"}'),
            _tc(2, "save", "save_web_knowledge", json.dumps({"observation_id": "observed-1"})),
        ])], silent, silent, silent,
        [_chunk(content=f"I opened the official detail [{source.ref_id}] and saved it as candidate knowledge.")],
    ], dispatch=dispatch, ctx={"web_mode": "research", "conversation_id": "closing-web"},
        history=[{"role": "user", "content": "Open these sources and save the useful findings."}])
    assert ev[-1]["usage"]["answer_source"] == "recovery"
    brief = llm.calls[-1]["messages"][-1]["content"]
    assert "web_open: completed successfully" in brief
    assert "save_web_knowledge: verification=persisted" in brief
    assert "saved-1" in brief and "candidate" in brief and "chunk-1" in brief
    assert source.url in brief and source.text in brief
    assert "404 for missing.pdf" in brief


def test_knowledge_only_turn_can_page_a_spilled_result():
    for mode in ("off", "search", "research"):
        names = {t["function"]["name"] for t in brain._tools_for({"web_mode": mode})}
        assert "read_result" in names
        if mode == "off":
            assert not (names & brain.WEB_TOOLS)


def test_recovery_distinguishes_reading_memory_from_a_confirmed_write():
    refs = {"p1234567890": {"ref_id": "p1234567890", "label": "Official source", "lane": "web"}}
    brief = brain._brief(refs, brain._FailureLog(), ["web_open: completed successfully",
                                                   "search_agent_knowledge: completed successfully"])
    assert "Persistence this turn: NOT SAVED" in brief
    saved = brain._brief(refs, brain._FailureLog(), ["save_web_knowledge: verification=persisted; actual receipt"])
    assert "Persistence this turn: CONFIRMED" in saved
    assert "Claim new knowledge was saved ONLY" in brain._CLOSING_INSTRUCTION
    assert brain._brief({}, brain._FailureLog(), []) == ""


def test_provider_iterator_is_closed_before_the_http_response():
    closed = []

    async def chunks():
        try:
            yield _chunk(content="partial")
        finally:
            closed.append("iterator")

    async def close():
        closed.append("http")

    async def run():
        stream = SimpleNamespace(_iterator=chunks(), close=close)
        await stream._iterator.__anext__()
        await brain._close_model_stream(stream)

    asyncio.run(run())
    assert closed == ["iterator", "http"]


# ── the failure log ───────────────────────────────────────────────────────────

def test_an_exact_repeat_of_a_failed_call_is_refused_before_dispatch(ask):
    seen = []

    def dispatch(name, args, ctx, request_id=None):
        seen.append(args)
        return evidence.error("no lever named 'shading'")

    llm, ev = ask([[_chunk(tool_calls=[_tc(0, "t1", "trace_impact", '{"lever": "shading"}')])],
                   [_chunk(tool_calls=[_tc(0, "t2", "trace_impact", '{"lever": "shading"}')])],
                   [_chunk(content="I could not trace it.")]],
                  dispatch=dispatch)

    assert seen == [{"lever": "shading"}], "the repeat must never reach the tool"
    refusal = [e for e in ev if e["type"] == "tool_result"][-1]
    assert refusal["ok"] is False
    assert "already tried this turn" in refusal["error"]
    assert "no lever named 'shading'" in refusal["error"]
    assert ev[-1]["usage"]["refused_calls"] == 1
    assert ev[-1]["usage"]["tool_calls"] == 1


def test_a_malformed_argument_guessed_into_two_failures_is_banned(ask):
    seen = []

    def dispatch(name, args, ctx, request_id=None):
        seen.append(args)
        # The tool never got as far as looking: it quotes nothing back, because the
        # argument's shape — not its value — is what it could not use.
        return evidence.error("`lever` must be a canonical lever name, not free text")

    llm, ev = ask([[_chunk(tool_calls=[_tc(0, "t1", "trace_impact", '{"lever": "shading"}')])],
                   [_chunk(tool_calls=[_tc(0, "t2", "trace_impact", '{"lever": "glazing"}')])],
                   [_chunk(tool_calls=[_tc(0, "t3", "trace_impact", '{"lever": "walls"}')])],
                   [_chunk(content="I could not trace any of them.")]],
                  dispatch=dispatch)

    # Two failures differing only in `lever`, and the tool never even read the value:
    # a third value of the same shape cannot be worth a round.
    assert seen == [{"lever": "shading"}, {"lever": "glazing"}]
    refusal = [e for e in ev if e["type"] == "tool_result"][-1]
    assert "banned on trace_impact" in refusal["error"]
    assert _text_of(ev) == _unverified("I could not trace any of them.")


def test_a_lookup_miss_teaches_and_never_bans_the_argument(ask):
    """Test 1's measured failure: `explain_number` on 'Annual heating'!B12, then B14,
    both missing because text cells are not graph nodes — and the third call banned
    `coordinate`, while no column would have worked and the model was doing the right
    thing. A name that is not there is not a shape the tool cannot use."""
    seen = []

    def dispatch(name, args, ctx, request_id=None):
        seen.append(args)
        if name == "read_file":
            # `Heating!O21` has to reach the model for this test to mean anything:
            # `FailureLog.was_shown` reads the rendered payload, so the coordinate
            # must sit where read_file's own render prints it — a KPI row.
            return evidence.result(_read_file_data(
                kpis=[("transmission_losses", "Heating!O21", "Windows", 12.4)]), [])
        # The tool quotes the value back: it parsed the argument, looked, and the
        # referent is what is absent.
        return evidence.error(
            f"{args.get('coordinate')} is not in this workbook's formula graph.",
            guidance="Call read_file for coordinates that exist in this file.")

    llm, ev = ask([[_chunk(tool_calls=[_tc(0, "t0", "read_file", "{}")])],
                   [_chunk(tool_calls=[_tc(0, "t1", "explain_number",
                                           '{"coordinate": "Annual heating!B12"}')])],
                   # another invented coordinate: redirected, not banned
                   [_chunk(tool_calls=[_tc(0, "t2", "explain_number",
                                           '{"coordinate": "Annual heating!B14"}')])],
                   # a coordinate a tool actually showed: runs at once
                   [_chunk(tool_calls=[_tc(0, "t3", "explain_number",
                                           '{"coordinate": "Heating!O21"}')])],
                   [_chunk(content="Windows are the largest transmission loss.")]],
                  dispatch=dispatch)

    # The argument stays open: the value that came from a payload reaches the tool.
    assert [a.get("coordinate") for a in seen] == [None, "Annual heating!B12", "Heating!O21"]
    assert not any("banned on explain_number" in (e.get("error") or "")
                   for e in ev if e["type"] == "tool_result")
    assert _text_of(ev) == _unverified("Windows are the largest transmission loss.")

    # The invented one is redirected before dispatch, and the redirect says why.
    redirect = next(e for e in ev if e["type"] == "tool_result"
                    and "has not appeared in any tool result" in (e.get("error") or ""))
    assert "`coordinate` is NOT banned" in redirect["error"]
    assert "pass a value you have actually seen" in redirect["error"]

    # It teaches too: what kind of thing is missing, and where a real value comes
    # from — including the tool's own guidance, which is the channel for that.
    correction = next(m["content"] for m in llm.calls[-1]["messages"]
                      if m["role"] == "system" and "has failed" in m["content"])
    assert "`coordinate` is NOT banned" in correction
    assert "do not exist in the target" in correction
    assert "must be one you have actually SEEN in a tool result" in correction
    assert "Call read_file for coordinates that exist in this file." in correction


def test_a_redirect_never_spends_the_refusal_budget_that_ends_the_turn(ask):
    # The redirect exists to keep the budget for the work; counting it against the
    # refusal budget would end the turn for doing exactly that.
    def dispatch(name, args, ctx, request_id=None):
        return evidence.error(f"'{args.get('lever')}' is not a lever this platform knows.")

    llm, ev = ask([[_chunk(tool_calls=[_tc(0, "t1", "trace_impact", '{"lever": "window_u"}')])],
                   [_chunk(tool_calls=[_tc(0, "t2", "trace_impact", '{"lever": "roof_u"}')])],
                   [_chunk(tool_calls=[_tc(0, "t3", "trace_impact", '{"lever": "wall_u"}')])],
                   [_chunk(tool_calls=[_tc(0, "t4", "trace_impact", '{"lever": "floor_u"}')])],
                   [_chunk(content="None of those levers exist in this file.")]],
                  dispatch=dispatch)

    usage = ev[-1]["usage"]
    assert usage["tool_calls"] == 1, "only the first guess was ever dispatched"
    assert usage["refused_calls"] == 3
    assert usage["tool_failures"] == 1
    assert _text_of(ev) == _unverified("None of those levers exist in this file.")


def test_repeating_one_dead_end_does_not_spend_the_whole_failure_budget(ask):
    """Three misses of the same argument on the same tool are ONE finding — "this
    file exposes no such thing" — found three times, at a cost of milliseconds.
    Charging each against a budget of three ended a measured turn before it ever
    reached the 45-second recalculation the question was about."""
    ran = []

    def dispatch(name, args, ctx, request_id=None):
        ran.append(name)
        if name == "find_levers":
            # Every guessed name is advertised here, so none of them is "unseen" —
            # and it has to be find_levers' own row shape, because `was_shown`
            # reads the rendered payload and the render prints the `lever` field
            # of a row, not a bare string the schema does not describe.
            return evidence.result(_find_levers_data(
                levers=[("wall_u", "U-values!R55"), ("roof_u", "U-values!R75"),
                        ("floor_u", "U-values!R95")]), [])
        if name == "trace_impact":
            return evidence.error(f"'{args.get('lever')}' is not a single cell in "
                                  "this workbook.")
        return evidence.result({"heating_after": 41.2}, [])

    llm, ev = ask([[_chunk(tool_calls=[_tc(0, "t0", "find_levers", "{}")])],
                   [_chunk(tool_calls=[_tc(0, "t1", "trace_impact", '{"lever": "wall_u"}')])],
                   [_chunk(tool_calls=[_tc(0, "t2", "trace_impact", '{"lever": "roof_u"}')])],
                   [_chunk(tool_calls=[_tc(0, "t3", "trace_impact", '{"lever": "floor_u"}')])],
                   [_chunk(tool_calls=[_tc(0, "t4", "evaluate_change",
                                           '{"changes": {"n50": 0.4}}')])],
                   [_chunk(content="The available evidence is ready for review.")]],
                  dispatch=dispatch)

    usage = ev[-1]["usage"]
    assert usage["tool_failures"] == 3, "all three misses are still reported"
    assert usage["dead_ends"] == 1, "but they are one dead end, not three"
    assert "evaluate_change" in ran, "the expensive call the question needed was reached"
    assert _text_of(ev) == _unverified("The available evidence is ready for review.")


def test_the_lookup_miss_distinction_is_read_out_of_the_error_itself(ask):
    # No keyword list and no PHPP vocabulary: a tool that quotes the value back
    # understood it and looked; one that quotes nothing never got that far.
    assert brain._missed_lookup("Annual heating!B12",
                                "Annual heating!B12 is not in this workbook's formula graph.")
    assert brain._missed_lookup("window_u", "'window_u' is not a lever this platform knows.")
    assert not brain._missed_lookup("shading", "`lever` must be a canonical lever name")
    assert not brain._missed_lookup("", "No target given.")
    assert not brain._missed_lookup("A", "Pass a `coordinate` or a `kpi` name.")


def test_a_required_argument_is_never_banned(ask):
    # Banning `changes` would make evaluate_change uncallable for the rest of the
    # turn — a worse failure than the one being corrected.
    seen = []

    def dispatch(name, args, ctx, request_id=None):
        seen.append(args)
        return evidence.error("recalculation failed")

    ask([[_chunk(tool_calls=[_tc(0, "t1", "evaluate_change", '{"changes": {"n50": 0.4}}')])],
         [_chunk(tool_calls=[_tc(0, "t2", "evaluate_change", '{"changes": {"n50": 0.3}}')])],
         [_chunk(tool_calls=[_tc(0, "t3", "evaluate_change", '{"changes": {"n50": 0.2}}')])],
         [_chunk(content="It failed three times.")]],
        dispatch=dispatch)

    assert len(seen) == 3
    assert "changes" in brain._required_args("evaluate_change")


def test_one_cumulative_correction_per_tool_not_one_per_failure(ask):
    llm, _ = ask([[_chunk(tool_calls=[_tc(0, "t1", "trace_impact", '{"lever": "shading"}')])],
                  [_chunk(tool_calls=[_tc(0, "t2", "trace_impact", '{"coordinate": "A1"}')])],
                  [_chunk(content="done")]],
                 dispatch=_always_fails())

    convo = llm.calls[-1]["messages"]
    corrections = [m["content"] for m in convo
                   if m["role"] == "system" and "has failed" in m["content"]]
    # Corrections are now append-only so the cacheable prefix is never rewritten.
    # The latest immutable snapshot is cumulative; earlier snapshots remain in the
    # prefix for cache ancestry and the model receives the complete latest guidance.
    assert len(corrections) == 2
    text = corrections[-1]
    assert "trace_impact has failed 2 time(s)" in text
    # every attempt, its verbatim error, and what to do instead
    assert '"lever": "shading"' in text and '"coordinate": "A1"' in text
    assert "unknown lever 'shading'" in text
    assert "The only arguments left on this tool" in text


def test_the_failure_budget_ends_the_turn_before_the_round_budget(ask):
    # Eight rounds of failure is three minutes of nothing. The turn is over once the
    # failures are spent, with whatever it has.
    llm, ev = ask([[_chunk(tool_calls=[_tc(0, "t1", "read_file", "{}")])],
                   [_chunk(tool_calls=[_tc(0, "t2", "audit_file", "{}")])],
                   [_chunk(tool_calls=[_tc(0, "t3", "check_compliance", "{}")])],
                   [_chunk(tool_calls=[_tc(0, "t4", "find_levers", "{}")])],
                   [_chunk(content="Nothing could be read from the file.")]],
                  dispatch=_always_fails("the workbook could not be opened"))

    assert ev[-1]["usage"]["tool_failures"] == brain.MAX_TOOL_FAILURES
    assert ev[-1]["usage"]["rounds_used"] == brain.MAX_TOOL_FAILURES + 1 < brain.MAX_ROUNDS
    assert llm.calls[-1]["tool_choice"] == "none"
    assert _text_of(ev) == _unverified("Nothing could be read from the file.")


# ── the identical-call bound is priced, not uniform (2026-09-17) ─────────────
#
# `MAX_IDENTICAL_CALLS` was a literal 4 for every tool in the catalogue, and
# `settled` suppresses only CROSS-turn repeats — so four identical
# `evaluate_change` calls inside ONE turn were structurally permitted. At the
# measured prices that is ~220 s of a 540 s tool budget (55 s cold, 33 s warm)
# spent producing the same numbers four times, with the answer reserve gone.

def test_an_identical_recalculation_is_refused_on_its_first_repeat(ask):
    seen = []

    def dispatch(name, args, ctx, request_id=None):
        seen.append(name)
        return evidence.result({"heating_after": 41.2}, [])

    payload = '{"changes": {"n50": 0.4}}'
    llm, ev = ask([[_chunk(tool_calls=[_tc(0, "t1", "evaluate_change", payload)])],
                   [_chunk(tool_calls=[_tc(0, "t2", "evaluate_change", payload)])],
                   [_chunk(content="The available evidence is ready for review.")]],
                  dispatch=dispatch)

    assert seen == ["evaluate_change"], (
        "the workbook was recalculated twice for one byte-identical argument set")
    refusal = next(e for e in ev if e["type"] == "tool_result" and e["ok"] is False)
    assert "has already run 1 time(s) this turn and its limit is 1" in refusal["error"]
    # …and it says WHY the bound is tighter here than on a graph walk.
    assert "recalculates a copy of the workbook" in refusal["error"]
    assert _text_of(ev) == _unverified("The available evidence is ready for review.")


def test_a_cheap_tool_keeps_the_four_repeats_the_runaway_cap_was_built_for(ask):
    """Anti-vacuity for the test above: the bound moved for recalc and ONLY for
    recalc. The runaway this cap exists for was 16-34 identical `explain_number`
    calls at milliseconds each; tightening that to one would refuse legitimate
    re-reads to buy nothing."""
    seen = []

    def dispatch(name, args, ctx, request_id=None):
        seen.append(name)
        return evidence.result(
            _explain_number_data(target="Verification!I36", value=57.5,
                                 label="Heating demand"), [])

    payload = '{"coordinate": "Verification!I36"}'
    rounds = [[_chunk(tool_calls=[_tc(0, f"t{i}", "explain_number", payload)])]
              for i in range(4)]
    ask(rounds + [[_chunk(content="Same cell, four times.")]], dispatch=dispatch)

    assert len(seen) == 4


def test_the_repeat_bound_is_derived_from_the_cost_class_not_a_name_list():
    """So a fifth recalc tool inherits it. `writes_workbook` reads
    `tool_schemas.TOOL_COST_CLASS`, which is the same single source the plan
    gate, the affordability runway and the payload cap all read."""
    from app import tool_schemas

    writers = sorted(n for n in tool_schemas.TOOL_COST_CLASS
                     if tool_schemas.cost_class(n) in brain.EXPENSIVE_PAYLOAD_CLASSES)
    assert writers == ["evaluate_change", "propose_change", "sweep_changes"]
    for name in writers:
        assert brain.max_identical_calls(name) == brain.MAX_IDENTICAL_CALLS_RECALC == 1
    for name in ("read_file", "explain_number", "find_levers", "search_knowledge",
                 "audit_file", "compare_files"):
        assert brain.max_identical_calls(name) == brain.MAX_IDENTICAL_CALLS == 4
    # A tool this table has never heard of is `cheap`, so it gets the loose bound
    # rather than an exception — the same default `cost_class` already applies.
    assert brain.max_identical_calls("a_tool_that_does_not_exist") == 4


def test_refusing_a_repeated_recalculation_does_not_end_the_turn(ask):
    """The refusal is 0 s and the turn still has its cheap work and its whole
    answer reserve; cutting it there would waste more than the repeat would.
    `force_answer` stays attached to the 16-34-call runaway the cap was built
    for. The brake is still in place: the refusal is not a redirect, so it spends
    `MAX_REFUSED_CALLS`."""
    seen = []

    def dispatch(name, args, ctx, request_id=None):
        seen.append(name)
        return evidence.result({"heating_after": 41.2} if name == "evaluate_change"
                               else _read_file_data(), [])

    payload = '{"changes": {"n50": 0.4}}'
    llm, ev = ask([[_chunk(tool_calls=[_tc(0, "t1", "evaluate_change", payload)])],
                   [_chunk(tool_calls=[_tc(0, "t2", "evaluate_change", payload)])],
                   [_chunk(tool_calls=[_tc(0, "t3", "read_file", "{}")])],
                   [_chunk(content="Done.")]],
                  dispatch=dispatch)

    assert seen == ["evaluate_change", "read_file"], (
        "the turn was cut at the refusal and never reached the cheap call it had "
        "left — the refusal costs 0 s, so ending the turn there loses more than "
        "the repeat would have")
    assert ev[-1]["usage"]["refused_calls"] == 1


# ── the deadline ──────────────────────────────────────────────────────────────

def test_the_answer_reserve_takes_the_tools_away_before_the_deadline(ask, monkeypatch):
    # 180s was one flag checked between rounds, so a round that began at 179s ran to
    # completion and the answer was never reached at all.
    monkeypatch.setattr(brain, "ANSWER_RESERVE_S", 10_000.0)
    llm, ev = ask([[_chunk(content="Answering from what I have.")]])

    assert len(llm.calls) == 1
    assert llm.calls[0]["tool_choice"] == "none"
    assert ev[-1]["usage"]["deadline_hit"] is True


def test_a_research_round_may_not_spend_the_answers_reserve(ask, monkeypatch):
    # A round that began at 134s ran to 178s, the answering round inherited two
    # seconds and a 181-second turn shipped zero characters. Research is capped at
    # the reserve boundary; only the answer may use the tail.
    # Above any plausible deadline, so the per-request clamp never shadows the
    # reserve boundary this test is about (500 sat above the old 420 deadline
    # but below 600, and the answer-window assertion failed for the clamp, not
    # the behaviour).
    monkeypatch.setattr(brain.settings, "COPILOT_REQUEST_TIMEOUT_S", 10_000.0)
    monkeypatch.setattr(brain, "MAX_ROUNDS", 2)
    llm, _ = ask([[_chunk(tool_calls=[_tc(0, "t1", "read_file", "{}")])],
                  [_chunk(content="57.5 kWh/(m²a).")]],
                 dispatch=lambda *a, **k: evidence.result({"kpi": 57.5}, []))

    deadline = brain.settings.COPILOT_DEADLINE_S
    research, answer = llm.calls[0]["timeout"], llm.calls[1]["timeout"]
    assert 0 < research <= deadline - brain.ANSWER_RESERVE_S
    assert deadline - brain.ANSWER_RESERVE_S < answer <= deadline


def test_a_tool_that_outlives_the_turn_keeps_running_and_lands_for_the_next_turn(ask, monkeypatch):
    """Level 3 of the honest-cut contract. A call the loop believed it could
    afford overruns anyway: the turn stops waiting (the user still gets an
    answer) but the work is no longer abandoned into nothing — it finishes in
    the background, its refs land in the carry, and the NEXT turn waits for it,
    is told it landed, and can cite it. Test 4 paid LibreOffice for a sweep and
    then paid it again the next turn for the same numbers."""
    import time as _time
    monkeypatch.setattr(brain, "DEFAULT_TOOL_COST_S", 0.0)
    monkeypatch.setattr(brain, "ANSWER_RESERVE_S",
                        brain.settings.COPILOT_DEADLINE_S - 0.5)
    payload = evidence.result({"kpi": 57.5}, [evidence.cell_ref(
        "Verification!I36", label="heating demand", value=57.5, exact=True)])
    ref_id = payload["evidence"][0]["ref_id"]

    def slow(name, args, ctx, request_id=None):
        _time.sleep(1.6)            # > the 1.0 s floor the turn can wait
        return payload

    llm, ev = ask([[_chunk(tool_calls=[_tc(0, "t1", "read_file", "{}")])],
                   [_chunk(content="It did not finish in time.")]],
                  dispatch=slow)

    result = _first(ev, "tool_result")
    assert result["ok"] is False and "STILL RUNNING" in result["error"]
    assert ev[-1]["usage"]["deadline_hit"] is True
    assert ev[-1]["usage"]["background_tasks"] == 1
    assert _text_of(ev) == _unverified("It did not finish in time.")

    # The next turn waits for it, receives it, and can cite it.
    monkeypatch.setattr(brain, "ANSWER_RESERVE_S", 60.0)
    llm2, ev2 = ask([[_chunk(content="Here it is.")]])
    waited = [e for e in ev2 if e["type"] == "status" and "still running" in e.get("detail", "")]
    assert waited and "read_file" in waited[0]["detail"]
    sent = [m["content"] for m in llm2.calls[0]["messages"] if m["role"] == "system"]
    landed = [c for c in sent if "MEASURED SINCE YOUR LAST TURN" in c]
    assert landed and "read_file" in landed[0] and ref_id in landed[0]
    assert ev2[-1]["usage"]["landed_results"] == 1
    assert ev2[-1]["usage"]["background_tasks"] == 0
    assert ref_id in brain.carried_refs("c1"), "the landed ref is not citable"


def test_a_measurement_already_running_is_a_run_status_not_a_tool_failure(
        ask, monkeypatch):
    monkeypatch.setattr(brain, "_reserve_expensive_slot", lambda: False)
    llm, events_out = ask([
        [_chunk(tool_calls=[_tc(0, "t1", "evaluate_change",
                                '{"changes": {"n50": 0.4}}')])],
        [_chunk(content="The exact measurement is already running.")],
    ])
    result = _first(events_out, "tool_result")
    assert result["ok"] is True
    assert result["card"] == "run"
    assert result["data"]["status"] == "running"
    assert "error" not in result
    assert events_out[-1]["usage"]["tool_failures"] == 0


def test_calls_refused_for_time_become_the_pending_plan_of_the_next_turn(ask, monkeypatch):
    """Level 2. A call the turn could not afford is kept — name and arguments
    verbatim — as the conversation's pending plan, handed to the next turn with
    priority, and consumed by exactly that turn. Test 4's second turn spent its
    whole thinking reconstructing what the first had already decided."""
    # read_file is priced off DEFAULT_TOOL_COST_S (class "cheap"); evaluate_change
    # carries its own measured recalc price and would simply run.
    monkeypatch.setattr(brain, "DEFAULT_TOOL_COST_S", 10_000.0)   # nothing fits
    args = '{"sheet": "Verification"}'
    llm, ev = ask([[_chunk(tool_calls=[_tc(0, "t1", "read_file", args)])],
                   [_chunk(content="That did not fit this turn.")]])
    refusal = _first(ev, "tool_result")
    assert refusal["ok"] is False and "pending plan" in refusal["error"]
    assert ev[-1]["usage"]["pending_calls"] == 1

    llm2, ev2 = ask([[_chunk(content="Running it now.")]])
    sent = [m["content"] for m in llm2.calls[0]["messages"] if m["role"] == "system"]
    plan = [c for c in sent if "RESUMING A CUT TURN" in c]
    assert plan, "the pending plan did not reach the next turn"
    assert "read_file" in plan[0] and '"sheet": "Verification"' in plan[0]
    assert "\"continue\" means exactly this plan" in plan[0]
    # An unaffordable refusal is a TIME problem even though no deadline fired and
    # the round budget was untouched — the call did not fit what was left.
    assert "ran out of time" in plan[0]

    # Consumed once: a third turn is not haunted by it.
    llm3, _ = ask([[_chunk(content="ok")]])
    assert not [m for m in llm3.calls[0]["messages"]
                if m["role"] == "system" and "RESUMING A CUT TURN" in m["content"]]


def test_pending_plan_is_consumed_once_and_subtracts_what_landed():
    brain.remember_pending("p1", [{"name": "sweep_changes", "args": {"variants": [1]},
                                   "reason": "r"}], note="Let me run the sweep")
    plan = brain.take_pending("p1")
    assert plan["calls"][0]["name"] == "sweep_changes" and plan["note"]
    assert brain.take_pending("p1") == {}, "a plan must be consumed exactly once"
    # A call that landed from the background is no longer owed.
    landed = [{"name": "sweep_changes", "args": {"variants": [1]}, "ok": True,
               "summary": "3 variants", "refs": []}]
    assert "Pending calls" not in brain._pending_notice(
        {"calls": plan["calls"], "note": ""}, landed)
    assert "sweep_changes" in brain._pending_notice(plan, [])
    # Nothing pending clears the slot instead of storing an empty plan.
    brain.remember_pending("p1", [], "")
    assert brain.take_pending("p1") == {}


def test_closure_names_background_and_pending_work():
    """The ledger close must say what is still computing and what is owed — the
    user reads the closure, not usage."""
    import inspect
    src = inspect.getsource(brain)
    block = src[src.index("turn_cut = deadline_hit or rounds_used >= MAX_ROUNDS"):]
    block = block[:block.index("# A turn that gathered evidence and said nothing")]
    # Contiguous fragments only — the sentence is split across string literals.
    assert "still running in the" in block and "its result lands in the evidence" in block
    assert "kept as the pending plan" in block
    # The cut's CAUSE travels with the plan (test 7: a round-ceiling cut was
    # reported as "ran out of time" both in the closure and in the next turn).
    assert "remember_pending(scope, pending_calls, pending_note, cut_cause)" in src


# ── what a tool costs ─────────────────────────────────────────────────────────

def test_an_unaffordable_recalculation_is_refused_before_it_is_started(ask, monkeypatch):
    """Test 2's measured failure: ten millisecond calls first, then `evaluate_change`
    started with too little left and killed at 46s, and the question — how much would
    each option give — answered with no numbers at all. The recalculation must be
    refused early enough that the turn can still say so."""
    import time as _time
    monkeypatch.setattr(brain, "ANSWER_RESERVE_S",
                        brain.settings.COPILOT_DEADLINE_S - 20.0)   # 20s of tool budget
    seen = []

    def dispatch(name, args, ctx, request_id=None):
        seen.append(name)
        _time.sleep(5)          # never reached: 45s does not fit in 20s
        return evidence.result({"kpi": 1}, [])

    started = _time.monotonic()
    llm, ev = ask([[_chunk(tool_calls=[_tc(0, "t1", "evaluate_change",
                                           '{"changes": {"window_uw": 0.8}}')])],
                   [_chunk(content="I could not recalculate that in this turn.")]],
                  dispatch=dispatch)
    elapsed = _time.monotonic() - started

    assert seen == [], "the recalculation must never be started"
    assert elapsed < 2.0, "refusing must be instant, not a wait for the deadline"
    result = _first(ev, "tool_result")
    assert result["ok"] is False
    assert f"costs about {brain.settings.BRAIN_RECALC_COST_S:.0f}s" in result["error"] and "was NOT started" in result["error"]
    usage = ev[-1]["usage"]
    assert usage["unaffordable_calls"] == 1
    # Not a deadline hit: nothing was burned and the turn still had its answer.
    assert usage["deadline_hit"] is False
    assert _text_of(ev) == _unverified("I could not recalculate that in this turn.")


def test_a_cheap_call_still_runs_on_the_budget_that_refuses_the_recalculation(ask, monkeypatch):
    monkeypatch.setattr(brain, "ANSWER_RESERVE_S",
                        brain.settings.COPILOT_DEADLINE_S - 20.0)
    seen = []

    def dispatch(name, args, ctx, request_id=None):
        seen.append(name)
        return evidence.result({"kpi": 57.5}, [])

    _, ev = ask([[_chunk(tool_calls=[_tc(0, "t1", "read_file", "{}")])],
                 [_chunk(content="57.5 kWh/(m²a).")]],
                dispatch=dispatch)

    assert seen == ["read_file"]
    assert ev[-1]["usage"]["unaffordable_calls"] == 0


# ── a refused turn learns how much time it has left (2026-09-17) ─────────────
#
# A3.9's `_budget` line was attached to DISPATCHED tool results and nowhere else.
# So a turn whose every call was declined — plan gate, affordability,
# identical-call, dead end, deadline, malformed args — was never told its
# remaining rounds or seconds, and the one state in which the model most needs to
# re-plan was the state in which it was given nothing to re-plan against. It just
# tried again.
#
# The line stays INSIDE the tool-message JSON. Moving it into the system prompt
# would put a per-round counter at the head of the context and invalidate the
# provider's cached prefix every round, which is the whole reason `_budget_line`
# lives where it does; `_budget_is_never_in_the_system_channel` below pins that.

def _tool_msgs(llm) -> list[dict]:
    return [m for m in llm.calls[-1]["messages"] if m["role"] == "tool"]


def _budget_of(payload: dict, what: str) -> str:
    line = payload.get("_budget", "")
    assert line, (
        f"the {what} carries no `_budget` — a turn whose calls are all declined "
        "never learns its remaining rounds or seconds, so it cannot re-plan and "
        f"simply tries again. Payload keys: {sorted(payload)}")
    return line


def _budget_is_never_in_the_system_channel(llm) -> None:
    leaked = [m["content"][:80] for m in llm.calls[-1]["messages"]
              if m["role"] == "system" and "[budget]" in m["content"]]
    assert leaked == [], (
        "the budget line reached the system channel — that is the cached prefix "
        f"it deliberately stays out of: {leaked}")


def test_a_refused_call_is_told_how_much_of_the_turn_is_left(ask, monkeypatch):
    """THE HEADLINE CASE: nothing dispatched, so under the old code nothing in the
    whole turn carried a budget. Driven through the affordability guard because it
    refuses before dispatch in 0 s and needs no store state — but the message it
    builds is the shared one, so this covers the whole cascade."""
    assert brain.settings.BRAIN_BUDGET_LINE is True, "this test would be vacuous"
    monkeypatch.setattr(brain, "ANSWER_RESERVE_S",
                        brain.settings.COPILOT_DEADLINE_S - 20.0)
    seen = []

    def dispatch(name, args, ctx, request_id=None):
        seen.append(name)
        return evidence.result({"kpi": 1}, [])

    llm, ev = ask([[_chunk(tool_calls=[_tc(0, "t1", "evaluate_change",
                                           '{"changes": {"window_uw": 0.8}}')])],
                   [_chunk(content="I could not recalculate that in this turn.")]],
                  dispatch=dispatch)

    assert seen == [], "nothing ran — this is precisely the turn the fix is about"
    assert ev[-1]["usage"]["unaffordable_calls"] == 1

    msgs = _tool_msgs(llm)
    assert len(msgs) == 1
    payload = json.loads(msgs[0]["content"])        # still one JSON document
    assert "was NOT started" in payload["error"]
    line = _budget_of(payload, "refusal message")
    assert line.startswith("[budget] round ")
    # Both halves the model needs to adapt: rounds AND seconds.
    assert "/12" in line and "s for tools" in line and "tokens used" in line
    _budget_is_never_in_the_system_channel(llm)


def test_a_rejected_plan_is_told_how_much_of_the_turn_is_left(ask):
    """`exit_plan_mode` with a plan that has no '# ' heading. Nothing dispatched
    here either — the plan was read and was the wrong shape — and the model is
    being asked to spend a round rewriting a heading, which is a decision about
    the turn's remaining budget."""
    llm, _ = ask([[_chunk(tool_calls=[_tc(0, "p1", "exit_plan_mode",
                                          '{"plan": "no heading on this one"}')])],
                  [_chunk(content="Here is the plan instead.")]])

    payload = json.loads(_tool_msgs(llm)[0]["content"])
    assert "a plan must be a markdown document" in payload["error"]
    assert _budget_of(payload, "rejected-plan message").startswith("[budget] round ")
    _budget_is_never_in_the_system_channel(llm)


def test_a_measurement_already_running_is_told_how_much_of_the_turn_is_left(
        ask, monkeypatch):
    """The single-flight path returns a successful `run` payload with
    `status: running` rather than a failure — but it still dispatched nothing, and
    "wait for it" is only actionable beside how long the turn has left to wait."""
    monkeypatch.setattr(brain, "_reserve_expensive_slot", lambda: False)
    seen = []

    def dispatch(name, args, ctx, request_id=None):
        seen.append(name)
        return evidence.result({"kpi": 1}, [])

    llm, _ = ask([[_chunk(tool_calls=[_tc(0, "t1", "evaluate_change",
                                          '{"changes": {"n50": 0.4}}')])],
                  [_chunk(content="A measurement is already running.")]],
                 dispatch=dispatch)

    assert seen == []
    payload = json.loads(_tool_msgs(llm)[0]["content"])
    assert payload["status"] == "running"
    assert _budget_of(payload, "already-running message").startswith("[budget] round ")
    _budget_is_never_in_the_system_channel(llm)


def test_the_turn_is_told_the_recalculation_no_longer_fits_before_the_deadline(ask, monkeypatch):
    # The warning lands while the model can still plan an honest answer around it —
    # not at the deadline, when the only thing left is silence.
    monkeypatch.setattr(brain, "ANSWER_RESERVE_S",
                        brain.settings.COPILOT_DEADLINE_S - 20.0)
    llm, _ = ask([[_chunk(content="Windows are the biggest loss.")]])

    warnings = [m["content"] for m in llm.calls[-1]["messages"]
                if m["role"] == "system" and "no longer fits" in m["content"]]
    assert len(warnings) == 1
    assert f"evaluate_change (~{brain.settings.BRAIN_RECALC_COST_S:.0f}s)" in warnings[0]
    assert "do not imply a number you do not have" in warnings[0]


def test_the_price_of_the_expensive_tools_is_advertised_in_the_prompt(ask):
    llm, _ = ask([[_chunk(content="ok")]])

    notice = next(m["content"] for m in llm.calls[0]["messages"]
                  if m["role"] == "system" and m["content"].startswith("TOOL COSTS."))
    assert f"evaluate_change (~{brain.settings.BRAIN_RECALC_COST_S:.0f}s each)" in notice and f"compare_files (~{brain.settings.BRAIN_COMPILE_COST_S:.0f}s each)" in notice
    assert "make it FIRST" in notice
    # The price the model plans against is the price the loop refuses on, and the
    # threshold it is told about is the margined runway the guard actually uses.
    assert brain.tool_cost_s("evaluate_change") == brain.settings.BRAIN_RECALC_COST_S
    assert brain.tool_cost_s("read_file") == brain.DEFAULT_TOOL_COST_S
    # The notice leads with the DEAREST tool, which is now the sweep, so the
    # advertised threshold is its runway — that is the one the guard refuses on.
    assert f"~{brain.runway_s('sweep_changes'):.0f}s of tool time remains" in notice


def test_knowledge_mode_is_never_charged_for_tools_it_cannot_call(ask):
    # No workbook: no expensive tool is offered, so no price and no warning.
    llm, _ = ask([[_chunk(content="The limit is 15 kWh/(m²a).")]],
                 ctx={"conversation_id": "c1"})

    assert not any(m["content"].startswith("TOOL COSTS.")
                   for m in llm.calls[0]["messages"] if m["role"] == "system")


def test_audit_file_is_priced_as_a_scan_not_as_cheap():
    # audit_file re-opens the whole workbook cell by cell (measured 28.5-36s), but
    # it was priced as cheap — so the loop dispatched it with two seconds of runway
    # and abandoned it mid-scan. The scan class now maps to its measured seconds.
    assert brain.tool_cost_s("audit_file") == brain.settings.BRAIN_SCAN_COST_S
    assert brain.tool_cost_s("audit_file") > brain.DEFAULT_TOOL_COST_S
    assert brain.tool_cost_s("evaluate_change") == brain.settings.BRAIN_RECALC_COST_S
    assert brain.tool_cost_s("compare_files") == brain.settings.BRAIN_COMPILE_COST_S
    assert brain.tool_cost_s("read_file") == brain.DEFAULT_TOOL_COST_S


def test_every_non_cheap_cost_class_is_priced_in_seconds():
    # A new expensive class added to the surface without a price would be scheduled
    # as if it were free and abandoned mid-run. Every declared non-cheap class must
    # map to a real cost.
    from app import tool_schemas

    for cls in tool_schemas.COST_CLASSES:
        if cls == "cheap":
            continue
        assert cls in brain.CLASS_COST_S, f"class '{cls}' has no price in brain.py"
        assert brain.CLASS_COST_S[cls] > brain.DEFAULT_TOOL_COST_S


def test_a_scan_is_refused_before_it_is_started_when_it_cannot_finish(ask, monkeypatch):
    """The audit_file bug: it was priced cheap and started with two seconds of
    runway. As a 35s scan it must be refused before it starts when it cannot fit."""
    monkeypatch.setattr(brain, "ANSWER_RESERVE_S",
                        brain.settings.COPILOT_DEADLINE_S - 20.0)   # 20s of tool budget
    seen = []

    def dispatch(name, args, ctx, request_id=None):
        seen.append(name)
        return evidence.result({"kpi": 1}, [])

    _, ev = ask([[_chunk(tool_calls=[_tc(0, "t1", "audit_file", "{}")])],
                 [_chunk(content="The audit did not fit in this turn.")]],
                dispatch=dispatch)

    assert seen == [], "a 35s scan must never start on a 20s budget"
    result = _first(ev, "tool_result")
    assert result["ok"] is False
    assert "costs about 35s" in result["error"] and "was NOT started" in result["error"]
    assert ev[-1]["usage"]["unaffordable_calls"] == 1
    assert ev[-1]["usage"]["deadline_hit"] is False
    assert _text_of(ev) == _unverified("The audit did not fit in this turn.")


def test_a_45s_tool_is_refused_when_only_ten_seconds_remain(ask, monkeypatch):
    """The gate case: an evaluate_change priced at 45s is refused the moment the
    tool budget cannot hold it, and the refusal says so — it is not left to be
    abandoned at the deadline."""
    monkeypatch.setattr(brain, "ANSWER_RESERVE_S",
                        brain.settings.COPILOT_DEADLINE_S - 10.0)   # 10s of tool budget
    seen = []

    def dispatch(name, args, ctx, request_id=None):
        seen.append(name)
        return evidence.result({"kpi": 1}, [])

    _, ev = ask([[_chunk(tool_calls=[_tc(0, "t1", "evaluate_change",
                                         '{"changes": {"n50": 0.4}}')])],
                 [_chunk(content="The recalculation did not fit in this turn.")]],
                dispatch=dispatch)

    assert seen == [], "a 45s recalculation must never start on a 10s budget"
    result = _first(ev, "tool_result")
    assert result["ok"] is False
    assert f"costs about {brain.settings.BRAIN_RECALC_COST_S:.0f}s" in result["error"] and "was NOT started" in result["error"]
    usage = ev[-1]["usage"]
    assert usage["unaffordable_calls"] == 1
    assert usage["deadline_hit"] is False
    assert _text_of(ev) == _unverified("The recalculation did not fit in this turn.")


def test_the_budget_math_reserves_the_answers_window(monkeypatch):
    """The last ANSWER_RESERVE_S seconds belong to the answer, provably.

    With a 180s deadline and a 45s reserve the tool budget closes at 135s. The
    guard refuses a call whenever now + runway exceeds that boundary, so a 45s
    tool (margin 1.0 → runway 45s) may start as late as 90s — 90+45 lands exactly
    on the boundary — and never at 135s, where the answer's window begins.
    """
    monkeypatch.setattr(brain, "TOOL_COST_MARGIN", 1.0)
    monkeypatch.setattr(brain.settings, "COPILOT_DEADLINE_S", 180.0)
    monkeypatch.setattr(brain, "ANSWER_RESERVE_S", 45.0)

    deadline = brain.settings.COPILOT_DEADLINE_S
    tool_deadline = deadline - brain.ANSWER_RESERVE_S
    assert tool_deadline == deadline - brain.ANSWER_RESERVE_S

    # Cold and warm are priced separately: the first expensive call of a process
    # pays the lru_cached verification gate and later ones do not. Measured on the
    # reference workbook, evaluate_change is 52.8 s cold and 32.0 s warm, so one
    # constant was above the warm cost and below the cold one — refusing work that
    # fit while admitting work that could not finish.
    cold = brain.tool_cost_s("evaluate_change")
    warm = brain.tool_cost_s("evaluate_change", warm=True)
    assert cold == brain.settings.BRAIN_RECALC_COST_S
    assert warm == brain.settings.BRAIN_RECALC_COST_WARM_S
    assert warm < cold, "a warm recalc must not be priced above a cold one"
    assert brain.runway_s("evaluate_change") == cold * brain.TOOL_COST_MARGIN
    assert brain.runway_s("evaluate_change", warm=True) == warm * brain.TOOL_COST_MARGIN

    # The guard is `now + runway > tool_deadline` → refused. The latest start that
    # fits ends exactly on the boundary; a start at the boundary cannot fit.
    runway = brain.runway_s("evaluate_change")
    assert (tool_deadline - runway) + runway == tool_deadline
    assert (tool_deadline + runway) > tool_deadline
    # The reserve window [135, 180) can never hold a tool, so the answer's 45s is
    # untouched: the boundary is exactly the deadline minus the reserve.
    assert tool_deadline == deadline - 45.0


# ── the conversation's evidence carry ─────────────────────────────────────────

def test_a_ref_from_an_earlier_turn_still_resolves_in_the_next(ask):
    """Test 3's measured waste: the model reasoned at length about whether it could
    cite a ref established in an earlier turn, concluded it could not, and re-ran a
    tool purely to re-ground numbers it already had."""
    ref = evidence.cell_ref("Verification!I36", label="Heating demand", value=81.0,
                            unit="kWh/(m²a)")

    # Turn 1 establishes the ref.
    _, first = ask([[_chunk(tool_calls=[_tc(0, "t1", "read_file", "{}")])],
                    [_chunk(content=f"Heating demand is 81 kWh/(m²a) [{ref.ref_id}].")]],
                   dispatch=lambda *a, **k: evidence.result({"heating": 81.0}, [ref]))
    assert first[-1]["usage"]["unresolved_citations"] == 0

    # Turn 2 cites it again, without calling a single tool.
    calls = []
    llm, second = ask(
        [[_chunk(content=f"As established, it is 81 kWh/(m²a) [{ref.ref_id}] — "
                         "5.4x the 15 limit.")]],
        dispatch=lambda n, a, c, request_id=None: calls.append(n),
        history=[{"role": "user", "content": "what is the heating demand?"},
                 {"role": "assistant", "content": f"81 kWh/(m²a) [{ref.ref_id}]."},
                 {"role": "user", "content": "and how far over the limit is that?"}])

    assert calls == [], "no tool was needed to re-ground a number already established"
    assert f"[{ref.ref_id}]" in _text_of(second), "the citation survives intact"
    usage = second[-1]["usage"]
    assert usage["unresolved_citations"] == 0
    assert usage["carried_citations"] == 1
    assert usage["tool_calls"] == 0

    # The client can still open it: a cited carried ref rides `done`, tagged.
    entry = next(r for r in second[-1]["ledger"] if r["ref_id"] == ref.ref_id)
    assert entry["carried"] is True and entry["value"] == 81.0
    assert second[-1]["lanes"] == {"file_graph": 1}


def test_a_carried_ref_the_answer_never_cites_stays_out_of_the_ledger(ask):
    ref = evidence.cell_ref("Verification!I36", label="Heating demand", value=81.0)
    ask([[_chunk(tool_calls=[_tc(0, "t1", "read_file", "{}")])],
         [_chunk(content=f"81 [{ref.ref_id}].")]],
        dispatch=lambda *a, **k: evidence.result({"heating": 81.0}, [ref]))

    _, ev = ask([[_chunk(content="The Passive House limit is 15 kWh/(m²a).")]])

    assert ev[-1]["ledger"] == [], "the ledger is what this answer rests on"
    assert ev[-1]["usage"]["carried_available"] == 1
    assert ev[-1]["usage"]["carried_citations"] == 0


def test_a_fabricated_id_is_still_unresolvable_with_a_carry_in_hand(ask):
    # The guarantee the carry must not weaken: a cited id has to resolve to a real
    # tool result, whichever turn produced it.
    ref = evidence.cell_ref("Verification!I36", label="Heating demand", value=81.0)
    ask([[_chunk(tool_calls=[_tc(0, "t1", "read_file", "{}")])],
         [_chunk(content=f"81 [{ref.ref_id}].")]],
        dispatch=lambda *a, **k: evidence.result({"heating": 81.0}, [ref]))

    _, ev = ask([[_chunk(content="The wall U-value is 0.10 W/(m²K) [c0123456789].")]])

    assert "[?]" not in _text_of(ev)
    assert "0.10" not in _text_of(ev)
    assert ev[-1]["usage"]["answer_publication_blocked"] is True
    assert ev[-1]["usage"]["unresolved_citations"] == 1
    assert ev[-1]["usage"]["carried_citations"] == 0


def test_another_conversations_refs_are_never_citable_here(ask):
    ref = evidence.cell_ref("Verification!I36", label="Heating demand", value=81.0)
    ask([[_chunk(tool_calls=[_tc(0, "t1", "read_file", "{}")])],
         [_chunk(content=f"81 [{ref.ref_id}].")]],
        dispatch=lambda *a, **k: evidence.result({"heating": 81.0}, [ref]))

    _, ev = ask([[_chunk(content=f"Heating demand is 81 [{ref.ref_id}].")]],
                ctx={"file_path": __file__, "conversation_id": "SOMEONE-ELSE"})

    assert "[?]" not in _text_of(ev)
    assert ref.ref_id not in _text_of(ev)
    assert ev[-1]["usage"]["answer_publication_blocked"] is True
    assert ev[-1]["usage"]["unresolved_citations"] == 1


def test_the_carry_restates_earlier_refs_so_they_can_be_cited(ask):
    ref = evidence.cell_ref("Verification!I36", label="Heating demand", value=81.0,
                            unit="kWh/(m²a)")
    ask([[_chunk(tool_calls=[_tc(0, "t1", "read_file", "{}")])],
         [_chunk(content=f"81 [{ref.ref_id}].")]],
        dispatch=lambda *a, **k: evidence.result({"heating": 81.0}, [ref]))

    llm, _ = ask([[_chunk(content="ok")]])

    carry = next(m["content"] for m in llm.calls[0]["messages"]
                 if m["role"] == "system" and m["content"].startswith("Established earlier"))
    assert ref.ref_id in carry and "Heating demand" in carry and "81.0" in carry
    assert "do not spend a call re-establishing one" in carry


def test_the_carry_is_bounded_and_evicts_the_oldest_refs(monkeypatch):
    monkeypatch.setattr(brain, "CARRY_MAX_REFS", 3)
    brain.forget_conversation("bounded")
    refs = [evidence.cell_ref(f"S!A{i}", label=f"cell {i}", value=i).to_dict()
            for i in range(6)]
    for r in refs:
        brain.remember_refs("bounded", [r])

    kept = brain.carried_refs("bounded")
    assert len(kept) == 3
    assert [r["ref_id"] for r in refs[3:]] == list(kept)
    brain.forget_conversation("bounded")


def test_an_expired_carry_is_dropped_rather_than_served_stale(monkeypatch):
    monkeypatch.setattr(brain, "CARRY_TTL_S", -1.0)
    ref = evidence.cell_ref("S!A1", label="cell", value=1).to_dict()
    brain.remember_refs("expiring", [ref])

    assert brain.carried_refs("expiring") == {}


def test_an_llm_failure_still_closes_the_stream(ask):
    llm, ev = ask([[]], raises=RuntimeError("boom"))

    err = _first(ev, "error")
    assert "boom" in err["message"] and err["guidance"]
    assert _types(ev)[-1] == "done"


def test_a_missing_provider_is_reported_not_faked(monkeypatch):
    monkeypatch.setattr(brain, "_client", lambda provider: None)
    ev = _run([{"role": "user", "content": "hi"}])

    assert _types(ev) == ["error", "done"]
    assert "DEEPSEEK_API_KEY" in ev[0]["guidance"]


def test_a_multi_provider_setting_resolves_to_one_named_provider(monkeypatch):
    # PLATFORM_LLM_PROVIDER is allowed to hold a comma-joined list, and the raw string
    # matches no config key — which resolved the model name to "" and made every
    # turn 400 at the provider.
    monkeypatch.setattr(brain.settings, "LLM_PROVIDERS", ["deepseek", "anthropic"])

    provider = brain._provider()

    assert provider == "deepseek"
    assert brain.settings.provider_model(provider)


# ── message assembly ──────────────────────────────────────────────────────────

def test_a_turn_without_a_file_says_so_instead_of_improvising(ask):
    llm, _ = ask([[_chunk(content="ok")]], ctx={})

    system = " ".join(m["content"] for m in llm.calls[0]["messages"] if m["role"] == "system")
    assert "No workbook is loaded" in system


def test_both_brains_are_offered_to_the_model_every_turn(ask):
    """The corpus tools must be in the schema the model actually receives.

    They always were — but nothing downstream checked it, so when the ledger came
    back with no `corpus` lane there was no way to tell a missing tool from an
    unused one.

    CORRECTED for A4 (2026-08-31). The equality was `offered == set(EXECUTORS)` and
    measured one extra name on the left: `exit_plan_mode`, which is declared in
    `brain.py` and deliberately has no executor — see
    `test_a_loaded_workbook_offers_every_tool` above for why. The claim this test
    exists to make is "every EXECUTOR is offered"; that is unchanged, and writing
    the one exception out by name is what keeps a second unexplained addition from
    slipping in behind it.
    """
    llm, _ = ask([[_chunk(content="ok")]])

    offered = {t["function"]["name"] for t in llm.calls[0]["tools"]}
    assert {"search_knowledge", "lookup_reference_data"} <= offered
    assert offered == (set(brain.toolkit.EXECUTORS) - brain.WEB_TOOLS
                       | {brain.EXIT_PLAN_MODE})


def test_the_prompt_makes_the_corpus_an_obligation_not_an_option(ask):
    """Standards questions must route to the corpus.

    Every rule in the original prompt pushed toward the file, and the only tool
    directive was "start with read_file … prefer few calls". The model obeyed it
    perfectly: across every observed run the ledger held `file_graph` and `derived`
    and nothing else, because consulting the standard was never asked for.
    """
    llm, _ = ask([[_chunk(content="ok")]])
    system = " ".join(m["content"] for m in llm.calls[0]["messages"] if m["role"] == "system")

    assert "search_knowledge" in system and "lookup_reference_data" in system
    assert "NEVER state what the standard requires" in system
    # A limit printed by a file tool must not be mistaken for a source for it.
    assert "is not a source for that threshold" in system


def test_corpus_evidence_reaches_the_done_lane_histogram(ask):
    """A passage ref must survive the loop into `done.lanes` as `corpus`.

    This is the observable the user actually sees; a fix that only changed the
    prompt would be unverifiable without it.
    """
    passage = evidence.passage_ref("PHPP manual", label="Airtightness", section="9.2",
                                   text="n50 ≤ 0.6 h⁻¹", score=0.8)
    record = evidence.record_ref("components", "c1", label="Certified window")
    _, ev = ask([[_chunk(tool_calls=[_tc(0, "t1", "search_knowledge",
                                         '{"query": "n50 limit"}'),
                                     _tc(1, "t2", "lookup_reference_data",
                                         '{"dataset": "components"}')])],
                 [_chunk(content="0.6 h⁻¹ at 50 Pa.")]],
                dispatch=lambda *a, **k: evidence.result({"hit_count": 1},
                                                         [passage, record]))

    assert ev[-1]["lanes"] == {"corpus": 1, "reference_data": 1}
    assert {r["ref_id"] for r in ev[-1]["ledger"]} == {passage.ref_id, record.ref_id}


def test_durable_memory_blocks_are_carried_into_the_prompt(ask, monkeypatch):
    monkeypatch.setattr(brain.memory, "get_blocks",
                        lambda scope: {"climate": "Amsterdam, NL"})
    llm, _ = ask([[_chunk(content="ok")]])

    system = " ".join(m["content"] for m in llm.calls[0]["messages"] if m["role"] == "system")
    assert "climate: Amsterdam, NL" in system


def test_empty_history_turns_are_dropped(ask):
    llm, _ = ask([[_chunk(content="ok")]],
                 history=[{"role": "user", "content": "first"},
                          {"role": "assistant", "content": "  "},
                          {"role": "tool", "content": "leftover"},
                          {"role": "user", "content": "second"}])

    roles = [(m["role"], m["content"]) for m in llm.calls[0]["messages"] if m["role"] != "system"]
    assert roles == [("user", "first"), ("user", "second")]


# ── helpers ───────────────────────────────────────────────────────────────────

def test_summarise_restates_the_payload_and_never_invents():
    assert brain._summarise("audit_file", {"error": "no file"}) == "no file"
    assert brain._summarise("read_file", {"data": {"kpi": 15.2, "unit": "kWh"}}) == "kpi=15.2; unit=kWh"
    assert brain._summarise("find_levers", {"data": {"levers": [1, 2, 3]}}) == "3 levers"
    assert brain._summarise("x", {"data": [1, 2]}) == "2 results"


def test_an_oversized_tool_payload_drops_whole_rows_and_stays_parseable():
    big = evidence.result({"rows": ["x" * 200 for _ in range(200)]}, [])
    text = brain._tool_message(big, [])

    assert len(text) <= brain.MAX_TOOL_PAYLOAD_CHARS
    # Slicing the serialised JSON left the model a dangling half-object it could
    # not parse. Whole rows go instead, and the payload says how many.
    rows = json.loads(text)["data"]["rows"]
    assert all(isinstance(r, str) for r in rows[:-1])
    assert rows[-1]["omitted"] == 200 - (len(rows) - 1)


def test_citable_ids_survive_a_payload_far_over_the_cap():
    # The ids used to be serialised last and cut first, so every large result gave
    # the model nothing legal to cite — measured at 0 of 40 on the real workbook.
    refs = [{"ref_id": f"c{i:010x}", "label": f"Cell {i}"} for i in range(60)]
    big = evidence.result({"rows": ["x" * 400 for _ in range(400)]}, [])
    payload = json.loads(brain._tool_message(big, refs))

    assert len(payload["citable_evidence"]) == brain.MAX_REFS_TO_MODEL
    assert payload["citable_evidence"][0]["ref"] == "c0000000000"


def test_a_verdict_is_not_evicted_by_a_list_serialised_before_it():
    # audit_file spent its whole allowance on dormant terms and lost the verdict
    # those terms were evidence for.
    res = evidence.result({"dormant": ["y" * 300 for _ in range(100)],
                           "verdict": "fail"}, [])
    data = json.loads(brain._tool_message(res, []))["data"]

    assert data["verdict"] == "fail"


def test_view_only_keys_never_reach_the_model():
    # graph_view is a whole derivation DAG the inspector renders; it was 78% of
    # explain_number's payload and the model was never meant to read it.
    res = evidence.result({"chain": "A ← B", "graph_view": {"nodes": ["n"] * 2000}}, [])
    data = json.loads(brain._tool_message(res, []))["data"]

    assert data == {"chain": "A ← B"}


# ── the loop trust floor ───────────────────────────────────────────────────────
#
# Batch 1 of the rebuild. One regression per item: the truncation guard, the
# always-present reasoning_content, the identical-call cap, narration containment,
# the language post-check and the citation scrub.

def test_a_tool_call_cut_off_mid_arguments_is_retried_not_dispatched(ask, monkeypatch):
    # The generation cap is shared between reasoning and content, so a round can be
    # cut mid-call. HEAD dispatched that call with args={} — a wrong call run for
    # real. It is a stall instead: retried with thinking off, never dispatched.
    monkeypatch.setattr(brain.settings, "LLM_THINKING", True)
    seen = []
    llm, ev = ask([[_chunk(tool_calls=[_tc(0, "t1", "explain_number", '{"cell": "Ver')],
                           finish_reason="length")],
                   [_chunk(tool_calls=[_tc(0, "t2", "explain_number",
                                           '{"cell": "Verification!I36"}')])],
                   [_chunk(content="The available evidence is ready for review.")]],
                  dispatch=lambda n, a, c, r=None: (seen.append((n, a)),
                                                    evidence.result({"kpi": 57.5}, []))[1])

    assert seen == [("explain_number", {"cell": "Verification!I36"})], \
        "the truncated call must never be dispatched"
    assert llm.calls[1]["extra_body"] == {"thinking": {"type": "disabled"}}
    assert any("cut off by the token limit" in m["content"]
               for m in llm.calls[1]["messages"] if m["role"] == "system")
    assert ev[-1]["usage"]["burned_rounds"] == 1
    assert _text_of(ev) == _unverified("The available evidence is ready for review.")


def test_a_tool_call_message_always_carries_reasoning_content_even_when_empty(ask):
    # A thinking-off retry round has an empty reasoning buffer, and HEAD omitted the
    # field — which DeepSeek V4 rejects on the next thinking-enabled round with a
    # raw 400 mid-answer. The field must be present, content-free.
    ref = evidence.cell_ref("Verification!I36", label="Heating demand", value=57.5)
    llm, _ = ask([[_chunk(tool_calls=[_tc(0, "t1", "read_file", "{}")])],
                  [_chunk(content="57.5 kWh/(m²a).")]],
                 dispatch=lambda *a, **k: evidence.result({"kpi": 57.5}, [ref]))

    assistant = next(m for m in llm.calls[1]["messages"] if m["role"] == "assistant")
    assert assistant["reasoning_content"] == ""


def test_a_fifth_identical_call_is_refused_and_forces_the_answer(ask):
    # The measured runaway ran the same explain_number 16-34 times on one cell; the
    # fifth identical call is refused and the turn moves to the answer.
    seen = []
    rounds = [[_chunk(tool_calls=[_tc(0, f"t{i}", "explain_number",
                                      '{"cell": "Verification!I36"}')])]
              for i in range(5)]
    rounds.append([_chunk(content="The available evidence is ready for review.")])
    llm, ev = ask(rounds,
                  dispatch=lambda n, a, c, r=None: (seen.append(a),
                                                    evidence.result({"kpi": 57.5}, []))[1])

    assert len(seen) == 4, "the fifth identical call must never reach the tool"
    refusal = [e for e in ev if e["type"] == "tool_result" and not e["ok"]][-1]
    assert "already run" in refusal["error"]
    assert llm.calls[-1]["tool_choice"] == "none"
    assert ev[-1]["usage"]["refused_calls"] == 1
    assert ev[-1]["usage"]["tool_calls"] == 4
    assert _text_of(ev) == _unverified("The available evidence is ready for review.")


def test_narration_on_a_tool_round_never_reaches_the_text_stream(ask):
    # "Let me take a closer look…" inside the answer card was the leak every audit
    # saw. A tool round's content is narration: it travels with the assistant
    # message so the provider accepts the turn, but the text stream stays clean.
    ref = evidence.cell_ref("Verification!I36", label="Heating demand", value=15.2)
    llm, ev = ask([[_chunk(content="Let me take a closer look at "),
                    _chunk(content="the verification sheet first."),
                    _chunk(tool_calls=[_tc(0, "t1", "read_file", "{}")])],
                   [_chunk(content=f"15.2 kWh/(m²a) [{ref.ref_id}].")]],
                  dispatch=lambda *a, **k: evidence.result({"kpi": 15.2}, [ref]))

    assert _text_of(ev) == f"15.2 kWh/(m²a) [{ref.ref_id}]."
    assistant = next(m for m in llm.calls[1]["messages"] if m["role"] == "assistant")
    assert "closer look" in assistant["content"]


def test_a_wrong_language_answer_triggers_one_corrective_round(ask, monkeypatch):
    # A measured failure: an English question answered in German or Chinese. The
    # post-check injects one corrective answering round before `done`.
    monkeypatch.setattr(brain.settings, "LLM_THINKING", True)
    llm, ev = ask([[_chunk(content="Die Heizlast muss im hochgeladenen Gebäude geprüft werden.")],
                   [_chunk(content="The heating demand needs checking in the uploaded building.")]])

    assert ev[-1]["usage"]["language_fixed"] is True
    fix = llm.calls[-1]
    assert fix["tool_choice"] == "none"
    assert fix["extra_body"] == {"thinking": {"type": "disabled"}}
    assert "Rewrite" in fix["messages"][-1]["content"]
    text_events = [event["text"] for event in ev if event["type"] == "text"]
    assert text_events == [_unverified("The heating demand needs checking in the uploaded building.")]
    assert "Die Heizlast" not in text_events[0]


def test_a_presented_plan_is_also_replaced_before_the_single_final_text(ask, monkeypatch):
    monkeypatch.setattr(brain.settings, "LLM_THINKING", True)
    llm, ev = ask([[_chunk(tool_calls=[_tc(0, "plan", brain.EXIT_PLAN_MODE,
                                           '{"plan":"# Plan\\nDie Heizlast ist 15,2."}')])],
                   [_chunk(content="# Plan\nThe heating demand is 15.2.")]])

    text_events = [event["text"] for event in ev if event["type"] == "text"]
    assert text_events == ["# Plan\nThe heating demand is 15.2."]
    assert ev[-1]["publication"]["status"] == "unverified"
    assert ev[-1]["publication"]["claims"] == []
    assert ev[-1]["review"] == brain.REVIEW_PLAN
    assert len(llm.calls) == 2


def test_language_replacement_does_not_reannounce_a_carried_ref(ask):
    ref = evidence.cell_ref("Verification!I36", label="Heating demand", value=15.2)
    ask([[_chunk(tool_calls=[_tc(0, "t1", "read_file", "{}")])],
         [_chunk(content=f"The demand is 15.2 [{ref.ref_id}].")]],
        dispatch=lambda *args, **kwargs: evidence.result({"value": 15.2}, [ref]))

    _, ev = ask(
        [[_chunk(content=f"Die Heizlast beträgt 15,2 [{ref.ref_id}].")],
         [_chunk(content=f"The heating demand is 15.2 [{ref.ref_id}].")]],
        history=[
            {"role": "user", "content": "what is the heating demand?"},
            {"role": "assistant", "content": f"15.2 [{ref.ref_id}]."},
            {"role": "user", "content": "and repeat it in English"},
        ],
    )

    announced = [r["ref_id"] for event in ev if event["type"] == "evidence"
                 for r in event["refs"]]
    assert announced == [ref.ref_id]
    assert [event["text"] for event in ev if event["type"] == "text"] == [
        f"The heating demand is 15.2 [{ref.ref_id}]."
    ]


def test_a_matching_language_skips_the_corrective_round(ask):
    llm, ev = ask([[_chunk(content="The heating demand is 15.2 kWh/(m²a).")]])

    assert ev[-1]["usage"]["language_fixed"] is False
    assert len(llm.calls) == 1


def test_unknown_citations_block_publication_but_metric_brackets_are_not_citations(ask):
    # A fabricated id becomes [?] — a visible marker, not silent removal and not
    # a dead id the client would render as unverified.
    #
    # CORRECTED 2026-08-30: `[n50]` used to be counted here as "a malformed id"
    # and asserted to become `[?]`. It is not a malformed id. It is n50, the
    # airtightness metric this platform exists to certify, and `_CITATION_RE`
    # matched it only because the pattern had no length floor. The client now
    # renders `[?]` as a red badge labelled "Fabricated citation", so keeping
    # this assertion would have meant a screen reader announcing that the model
    # invented a source — over the product's own units. The band is 8-15; the
    # measurement is on `_CITATION_RE`.
    _, ev = ask([[_chunk(content="The demand is 57.5 [cdeadbeef01] and the "
                                  "limit [n50] is real.")]])

    assert "[?]" not in _text_of(ev) and "57.5" not in _text_of(ev)
    assert ev[-1]["usage"]["answer_publication_blocked"] is True
    assert ev[-1]["usage"]["unresolved_citations"] == 1
    # Preserve the independent positive control: the real metric is no citation.
    _, clean = ask([[_chunk(content="The metric [n50] describes airtightness.")]])
    assert clean[-1]["usage"]["unresolved_citations"] == 0
    scrub = brain._CitationScrub({})
    assert scrub.feed("The metric [n50] describes airtightness.") + scrub.flush() == \
        "The metric [n50] describes airtightness."
    # T3 separately withholds digit-bearing untyped prose; this is not a citation error.
    assert not scrub.unknown


def test_classified_psi_failure_code_reaches_the_tool_result_event(ask):
    _, ev = ask(
        [[_chunk(tool_calls=[_tc(0, "psi", "inspect_thermal_bridges", "{}")])],
         [_chunk(content="The PSI catalogue is unavailable.")]],
        dispatch=lambda *args, **kwargs: evidence.error(
            "thermal bridge catalogue is not available right now.",
            code="PSI_CATALOGUE_UNAVAILABLE",
        ),
    )

    result = next(event for event in ev if event["type"] == "tool_result")
    assert result["code"] == "PSI_CATALOGUE_UNAVAILABLE"
    assert result["ok"] is False


def test_a_citation_split_across_chunks_is_resolved_against_the_ledger(ask, monkeypatch):
    # The scrub holds an open bracket back, so a citation the model splits across
    # two chunks still resolves — and a resolvable id passes through untouched.
    monkeypatch.setattr(brain, "MAX_ROUNDS", 2)
    ref = evidence.cell_ref("Verification!I36", label="Heating demand", value=57.5)
    _, ev = ask([[_chunk(tool_calls=[_tc(0, "t1", "read_file", "{}")])],
                 [_chunk(content="The specific heating demand is "),
                  _chunk(content="[" + ref.ref_id[:6]),
                  _chunk(content=ref.ref_id[6:] + "].")]],
                dispatch=lambda *a, **k: evidence.result({"kpi": 57.5}, [ref]))

    assert _text_of(ev) == f"The specific heating demand is [{ref.ref_id}]."
    assert ev[-1]["usage"]["unresolved_citations"] == 0


# ── batch 4: the token budget and progressive compaction ──────────────────────
#
# The owner's rule for this batch: the agent must never hit its token limit and
# never grow unbounded across rounds. Two mechanisms: a cumulative reasoning
# budget that downgrades reasoning_effort high→medium, and progressive
# compaction of consumed rounds (1..N-2 reduced, N-1 verbatim).

def _asst_for(messages, call_id):
    return next(m for m in messages
                if m.get("role") == "assistant"
                and any(tc.get("id") == call_id for tc in m.get("tool_calls") or []))


def _tool_for(messages, call_id):
    return next(m for m in messages
                if m.get("role") == "tool" and m.get("tool_call_id") == call_id)


def test_reasoning_budget_downgrades_effort_for_the_remaining_rounds(ask, monkeypatch):
    # The cap is cumulative across the turn, not per round: a turn that has
    # burned its reasoning budget on early rounds gets effort "low" for the rest
    # (Harness vocabulary off|low|high|max — "medium" is not in the set),
    # leaving more of the shared generation cap for content — and it still
    # completes. Four chars are estimated as one reasoning token.
    monkeypatch.setattr(brain.settings, "LLM_THINKING", True)
    monkeypatch.setattr(brain.settings, "COPILOT_REASONING_EFFORT", "high")
    monkeypatch.setattr(brain, "MAX_REASONING_TOKENS", 5)
    rounds = [
        [_chunk(reasoning="x" * 40, tool_calls=[_tc(0, "t1", "read_file", "{}")])],
        [_chunk(reasoning="y" * 40, tool_calls=[_tc(0, "t2", "read_file", "{}")])],
        [_chunk(content="The available evidence is ready for review.")],
    ]
    llm, ev = ask(rounds,
                  dispatch=lambda *a, **k: evidence.result({"kpi": 57.5}, []))

    assert llm.calls[0]["extra_body"] == {"thinking": {"type": "enabled"},
                                          "reasoning_effort": "high"}
    assert llm.calls[1]["extra_body"] == {"thinking": {"type": "enabled"},
                                          "reasoning_effort": "low"}
    assert ev[-1]["usage"]["reasoning_tokens"] == 20
    assert ev[-1]["usage"]["reasoning_downgraded"] is True
    assert _text_of(ev) == _unverified("The available evidence is ready for review.")


def test_a_reasoning_spend_below_the_cap_never_downgrades(ask, monkeypatch):
    # A short reasoning pass under a generous cap: effort stays as configured and
    # the usage account reports the spend without the flag.
    monkeypatch.setattr(brain.settings, "LLM_THINKING", True)
    monkeypatch.setattr(brain.settings, "COPILOT_REASONING_EFFORT", "high")
    llm, ev = ask([[_chunk(reasoning="Let me think.", tool_calls=[_tc(0, "t1", "read_file", "{}")])],
                   [_chunk(content="57.5 kWh/(m²a).")]],
                  dispatch=lambda *a, **k: evidence.result({"kpi": 57.5}, []))

    assert llm.calls[0]["extra_body"] == {"thinking": {"type": "enabled"},
                                          "reasoning_effort": "high"}
    assert ev[-1]["usage"]["reasoning_downgraded"] is False
    assert ev[-1]["usage"]["reasoning_tokens"] == 4


def test_consumed_rounds_are_compacted_but_the_latest_stays_verbatim(ask, monkeypatch):
    # Rounds 1..N-2 are compacted after their results are consumed: reasoning
    # stripped, payloads reduced to the citable ids + one-line summary. The most
    # recent round stays verbatim so the model can keep acting on it — and the
    # citations it makes from old ids still resolve, because the ledger is
    # untouched by compaction.
    ref1 = evidence.cell_ref("Verification!I36", label="Heating demand", value=15.2)
    ref2 = evidence.cell_ref("Verification!I37", label="Heating load", value=5.1)
    monkeypatch.setattr(brain, "COMPACT_ROUNDS", True)  # env-independent
    res1 = evidence.result(_read_file_data(
        kpis=[("heating_demand", "Verification!I36", "Heating demand", 15.2)]), [ref1])
    res2 = evidence.result(_explain_number_data(
        target="Verification!I37", value=5.1, label="Heating load"), [ref2])
    rounds = [
        [_chunk(reasoning="plan one", tool_calls=[_tc(0, "t1", "read_file", "{}")])],
        [_chunk(reasoning="plan two", tool_calls=[_tc(0, "t2", "search_knowledge", "{}")])],
        [_chunk(reasoning="plan three", tool_calls=[_tc(0, "t3", "explain_number", "{}")])],
        [_chunk(content=f"15.2 [{ref1.ref_id}] and 5.1 [{ref2.ref_id}].")],
    ]
    llm, ev = ask(rounds,
                  dispatch=lambda n, a, c, r=None: res1 if n == "read_file" else res2)

    msgs = llm.calls[3]["messages"]  # the answering round's request
    assert _asst_for(msgs, "t1")["reasoning_content"] == ""
    assert _asst_for(msgs, "t2")["reasoning_content"] == ""
    assert _asst_for(msgs, "t3")["reasoning_content"] == "plan three"
    t1 = json.loads(_tool_for(msgs, "t1")["content"])
    # A consumed round keeps neither form of its payload — `data` was the only key
    # before the tool-surface contract and `result` is the only one after it, so
    # both are named: compaction that spared the new key would be no compaction.
    assert "data" not in t1 and "result" not in t1 and "summary" in t1
    # The compact form keeps the VALUE. It used to be {ref, label} only, and a
    # turn answering in round 6 had no number left in context from a round-1
    # tool — the model then re-derived facts it had already been given.
    assert t1["citable_evidence"] == [
        {"ref": ref1.ref_id, "label": "Heating demand", "value": 15.2}]
    t3 = json.loads(_tool_for(msgs, "t3")["content"])
    # The latest round must stay verbatim: explain_number declares a spec, so
    # verbatim means its own render — carrying the number and the cell, not a
    # summary of them.
    assert "summary" not in t3, "the latest round must stay verbatim"
    assert "5.1" in t3["result"] and "Verification!I37" in t3["result"]
    assert _text_of(ev) == f"15.2 [{ref1.ref_id}] and 5.1 [{ref2.ref_id}]."
    assert ev[-1]["usage"]["unresolved_citations"] == 0


def test_compaction_never_drops_a_citable_id(ask, monkeypatch):
    # The citation contract: every id the model was ever shown must survive
    # compaction, or a later citation would point at a ledger entry the model
    # could no longer see. The ids are the lossless part of the payload.
    monkeypatch.setattr(brain, "COMPACT_ROUNDS", True)  # env-independent
    refs = [evidence.cell_ref(f"Verification!I{i}", label=f"Value {i}", value=i)
            for i in range(36, 44)]
    rounds = [
        [_chunk(tool_calls=[_tc(0, "t1", "read_file", "{}")])],
        [_chunk(tool_calls=[_tc(0, "t2", "read_file", "{}")])],
        [_chunk(content="done.")],
    ]
    llm, _ = ask(rounds,
                 dispatch=lambda *a, **k: evidence.result({"kpi": 1}, refs))

    compact = json.loads(_tool_for(llm.calls[2]["messages"], "t1")["content"])
    assert [r["ref"] for r in compact["citable_evidence"]] == [r.ref_id for r in refs]
    assert "data" not in compact


def test_compaction_keeps_the_cached_prefix_byte_stable(ask, monkeypatch):
    # Every request must share the longest prefix the provider can cache: the
    # system messages, history and already-compacted rounds are byte-identical
    # across requests; only the trailing verbatim round advances with the turn.
    monkeypatch.setattr(brain, "COMPACT_ROUNDS", True)  # env-independent
    ref = evidence.cell_ref("Verification!I36", label="Heating demand", value=15.2)
    rounds = [
        [_chunk(reasoning="plan one", tool_calls=[_tc(0, "t1", "read_file", "{}")])],
        [_chunk(reasoning="plan two", tool_calls=[_tc(0, "t2", "read_file", "{}")])],
        [_chunk(reasoning="plan three", tool_calls=[_tc(0, "t3", "read_file", "{}")])],
        [_chunk(content="15.2 kWh/(m²a).")],
    ]
    llm, _ = ask(rounds,
                 dispatch=lambda *a, **k: evidence.result({"kpi": 15.2}, [ref]))

    m2, m3, m4 = (llm.calls[i]["messages"] for i in (1, 2, 3))
    cut = next(i for i, m in enumerate(m2) if m["role"] == "assistant")
    assert m2[:cut] == m3[:cut] == m4[:cut], \
        "system messages and history must stay byte-identical across rounds"
    # The answering request shares everything through the compacted round 1 with
    # the previous request; only round 2 crossed from verbatim to compacted.
    assert m3[: cut + 2] == m4[: cut + 2]
    assert _asst_for(m3, "t2")["reasoning_content"] == "plan two"
    assert _asst_for(m4, "t2")["reasoning_content"] == ""


def test_compaction_can_be_switched_off_for_measurement(ask, monkeypatch):
    # The A/B control arm: with the flag off, every round's payload travels
    # verbatim to the end, so the same battery can compare token totals.
    monkeypatch.setattr(brain, "COMPACT_ROUNDS", False)
    ref = evidence.cell_ref("Verification!I36", label="Heating demand", value=15.2)
    data = _read_file_data(kpis=[("heating_demand", "Verification!I36",
                                  "Heating demand", 15.2)])
    rounds = [
        [_chunk(reasoning="plan one", tool_calls=[_tc(0, "t1", "read_file", "{}")])],
        [_chunk(reasoning="plan two", tool_calls=[_tc(0, "t2", "read_file", "{}")])],
        [_chunk(content="15.2 kWh/(m²a).")],
    ]
    llm, _ = ask(rounds,
                 dispatch=lambda *a, **k: evidence.result(data, [ref]))

    msgs = llm.calls[2]["messages"]
    assert _asst_for(msgs, "t1")["reasoning_content"] == "plan one"
    # Round 1 travelled whole to the end: its payload is still the tool's own
    # render (read_file declares a spec) and not the compacted `summary` form.
    t1 = json.loads(_tool_for(msgs, "t1")["content"])
    assert "summary" not in t1
    assert "15.2" in t1["result"] and "Verification!I36" in t1["result"]


# ── citation values ───────────────────────────────────────────────────────────

def _mm(text, ledger):
    return brain._count_value_mismatches(text, ledger)


def test_a_figure_that_contradicts_the_ref_it_cites_is_counted():
    """A resolvable id is not a true claim.

    Asked about airtightness the model wrote "n50 is 50.00 1/h" and cited a ref
    holding 0.6 — it completed the number from the name. Every existing check
    passed, because the id resolved.
    """
    ledger = [{"ref_id": "c93d8cf49c8", "value": 0.6}]

    assert _mm("Your file's n50 is **50.00 1/h** [c93d8cf49c8].", ledger) == 1
    assert _mm("Airtightness n50 = **0.6 1/h** [c93d8cf49c8].", ledger) == 0


def test_rounding_and_percent_scaling_are_not_mismatches():
    # The check is a metric, not a gate: an answer may round, and PHPP stores an
    # overheating frequency as a fraction that reads naturally as a percentage.
    ledger = [{"ref_id": "cd1f23a9a9d", "value": 57.52615762365121},
              {"ref_id": "cf25120b975", "value": 0.0027},
              {"ref_id": "cx1", "value": 10533.929185929315}]

    assert _mm("demand is **57.5 kWh/(m²a)** [cd1f23a9a9d]", ledger) == 0
    assert _mm("overheating 0.27 % [cf25120b975]", ledger) == 0
    assert _mm("losses are **10,533.9 kWh/a** [cx1]", ledger) == 0


def test_a_ref_without_a_number_is_never_blamed():
    ledger = [{"ref_id": "ca1", "value": None}, {"ref_id": "cb2", "value": "—"}]

    assert _mm("the term is switched off [ca1] and unset [cb2]", ledger) == 0
    assert _mm("41.6 m² [ca1]", ledger) == 0


def test_a_tool_that_still_fits_is_not_declared_unaffordable(ask, monkeypatch):
    """The warning fired once, for the dearest tool, and condemned all of them.

    `dearest_runway` is sweep_changes' 75 s. The moment that stopped fitting, the
    turn told the model that evaluate_change (56 s of runway) "no longer fits and
    will be refused unrun" — with tens of seconds of headroom left. Measured on
    the live database: across 57 turns on current code the guard that actually
    refuses calls fired ZERO times, while two turns told the user the
    recalculation did not fit. This line wrote those sentences.
    """
    # A budget where the dearest tool no longer fits but a cheaper one still does.
    dear = brain.runway_s("sweep_changes")
    cheap = brain.runway_s("evaluate_change")
    assert cheap < dear, "the fixture assumes sweep is the dearest tool"

    priced = brain._expensive_tools([
        {"function": {"name": "sweep_changes"}},
        {"function": {"name": "evaluate_change"}},
    ])
    names = [n for n, _ in priced]
    assert names[0] == "sweep_changes", "pricing order changed; update this test"

    # With `left` between the two runways, exactly one tool has become unaffordable.
    left = (dear + cheap) / 2
    lost = [n for n, _ in priced if left < brain.runway_s(n)]
    still = [n for n, _ in priced if left >= brain.runway_s(n)]
    assert lost == ["sweep_changes"]
    assert still == ["evaluate_change"], (
        "a tool with headroom was swept up with the one that ran out")


def test_the_warning_tells_the_model_what_it_can_still_run(ask):
    """Naming only what died leaves the model with a prohibition and no option.

    The half that matters is the affordable half: 'run one of these NOW'.
    """
    import inspect

    src = inspect.getsource(brain)
    block = src[src.index("just_lost = ["):src.index("text_buf: list[str] = []")]
    assert "STILL AFFORDABLE" in block
    assert "afford_warned: set[str]" in src, "the flag is still per-turn, not per-tool"
    assert "dearest_runway" not in src, "the dearest-tool runway still drives the warning"


def test_an_answer_cut_at_an_intention_is_detected():
    """A real turn's visible answer was "Now let me run the evaluate_change on the
    airtightness and wall levers" — an announcement, then nothing. The detector
    must catch that shape and must NOT fire on a concluded answer, including one
    that quotes intention-like wording in a prohibition."""
    assert brain._ends_in_intention(
        "Now let me run the evaluate_change on the airtightness and wall levers, "
        "which are the two real writable improvements.")
    assert brain._ends_in_intention("I'll measure the glazing upgrade twice")
    assert brain._ends_in_intention("The heating demand is 80.99 kWh/(m2a")  # cut mid-number
    assert not brain._ends_in_intention("The wall change wins: -6.81 kWh/(m2a).")
    assert not brain._ends_in_intention(
        "Do not promise it, do not imply a number you do not have.")


def test_a_deadline_cut_plan_gets_a_ledger_close_not_silence():
    """The closure is wired: intention tail AND an actually-cut turn (deadline or
    rounds), because the shape check alone fired twice on answers that had
    concluded normally, appending a false "time ended" to finished work."""
    import inspect

    src = inspect.getsource(brain)
    block = src[src.index("turn_cut = deadline_hit or rounds_used >= MAX_ROUNDS"):]
    assert "if (said_something and turn_cut and _ends_in_intention" in block
    # Audit cd638dc44874: a complete answer ending in an offer ("Re-upload and
    # I'll measure it exactly") must NOT get the closure — substance + intention
    # is an offer, not a failed plan.
    assert "not _answer_has_substance" in block, "the substance guard is gone"
    block = block[:block.index("# A turn that gathered evidence and said nothing")]
    # The brief goes in directly, NOT via _fallback_text: its preamble says
    # "I could not compose the write-up", which contradicted the composed answer
    # right above it in a real transcript.
    assert "+ brief)" in block, "the close must come from the ledger"
    # Statement lines only — the comment in the closure names _fallback_text
    # precisely to say it must NOT be used, and a literal check cannot tell
    # prose from code (the third time this lesson has been paid for).
    code_lines = [ln for ln in block.splitlines() if not ln.strip().startswith("#")]
    assert not [ln for ln in code_lines if "_fallback_text(" in ln], \
        "the contradictory preamble is back"
    assert "was NOT executed" in block, "the close must say the plan did not run"
    assert 'answer_source = "model+ledger_close"' in block
    # The closure is a resumption CONTRACT (test 4, 2026-08-21): it must state
    # that cited evidence survives the cut, and hand the user the literal word
    # that resumes the work — "ask for the remaining measurement" left users
    # unsure whether anything was kept.
    assert "resumes from exactly this" in block, "the continuity guarantee is gone"
    assert 'continue' in block, "the literal resume word is gone from the closure"
    # The cut is surfaced to the client so the Continue chip can render.
    assert 'usage["turn_cut"] = turn_cut' in src, "turn_cut no longer reaches events.done"


def test_thinking_off_is_stated_not_omitted(monkeypatch):
    """PLATFORM_LLM_THINKING=0 returned {} — omitting the thinking block — and DeepSeek
    V4's default is thinking ON, so the switch silently did nothing: a probe run
    with it recorded 21,625 reasoning tokens. Disabled must be SAID."""
    monkeypatch.setattr(brain.settings, "LLM_THINKING", False)
    assert brain._extra_body() == {"thinking": {"type": "disabled"}}
    monkeypatch.setattr(brain.settings, "LLM_THINKING", True)
    assert brain._extra_body(thinking=False) == {"thinking": {"type": "disabled"}}
    assert brain._extra_body()["thinking"] == {"type": "enabled"}


# ── test 5 (2026-08-21): the four platform gaps behind the frame saga ─────────

def test_compaction_keeps_the_names_a_model_must_pass_back_verbatim():
    """A consumed list_component_options payload used to compact to ids and a
    summary; the model then reconstructed frame names from memory over a list
    it had been shown. Enumerations survive compaction."""
    res = {"data": {"options": [f"{i:02d}ud-Frame {i}" for i in range(60)],
                    "ranked_by_u": [{"value": "52ud-Frame 52", "uf": 0.72}],
                    "note": "long prose " * 200}}
    keep = brain._enumeration_keep(res)
    assert "options" in keep and keep["options"][0] == "00ud-Frame 0"
    assert keep["ranked_by_u"][0]["uf"] == 0.72
    assert len(brain._dump(keep)) <= brain.COMPACT_KEEP_CHARS + 200
    msg = brain._compact_tool_message([], "60 options", keep=keep)
    assert "52ud-Frame 52" in msg and "long prose" not in msg
    assert brain._enumeration_keep({"data": {"count": 3}}) == {}


def test_scrub_drops_a_template_fragment_left_by_a_cut():
    """A turn cut mid-chunk left a bare '<' in the answer and «<» as its pending
    note. The scrub now holds a trailing '<'-fragment and drops it at flush."""
    s = brain._CitationScrub({})
    out = s.feed("Rather than guessing further names, let me measure it.\n\n<")
    assert out.endswith("measure it.\n\n") and "<" not in out
    assert s.flush() == ""
    s2 = brain._CitationScrub({})
    assert s2.feed("a < b is fine") == "a < b is fine"   # not a fragment: text follows
    s3 = brain._CitationScrub({})
    s3.feed("done <|tool")
    assert s3.flush() == ""
    assert brain._intention_line("Let me read the catalogue.\n\n<") == "Let me read the catalogue."
    assert brain._intention_line("<\n---\n") == ""


def test_an_uncut_turn_that_ends_on_an_announcement_is_nudged_to_act(ask):
    """Test 5, turn 3: 'Let me read the actual frame catalogue entries instead of
    guessing.' — then nothing, with 500 s and six rounds to spare. Only a CUT
    turn got the closure; an un-cut one is now given one round to call or
    conclude."""
    llm, ev = ask([[_chunk(content="The frame broke again. Let me read the catalogue entries now.")],
                   [_chunk(content=" The catalogue needs checking before selecting a frame.")]])
    assert len(llm.calls) == 2, "the announcement was accepted as the answer"
    nudge = [m for m in llm.calls[1]["messages"]
             if m["role"] == "system" and "never end on an announcement" in m["content"]]
    assert nudge, "no nudge reached the model"
    assert ev[-1]["usage"]["intention_nudged"] is True
    assert _text_of(ev).endswith("before selecting a frame.")
    # a concluded answer is left alone
    llm2, ev2 = ask([[_chunk(content="The available evidence is ready for review.")]])
    assert len(llm2.calls) == 1 and ev2[-1]["usage"]["intention_nudged"] is False


def test_a_change_that_broke_the_model_is_refused_in_the_next_turn(ask, monkeypatch):
    """Turn 2's sweeps broke the frame swap twice; turn 3 paid 55 s to break it
    a third time. Dead ends now live in the carry: restated to the next turn,
    and an identical repeat refused before dispatch — for free."""
    monkeypatch.setattr(brain, "DEFAULT_TOOL_COST_S", 0.0)
    changes = {"window_frame_component": "1885wi02-smartwin arctic", "n50": 0.4}
    broken = dict(evidence.error("Recalculation did not complete: BREAKS this workbook's model"),
                  dead_end={"kind": "breaks_model", "tool": "evaluate_change", "changes": changes})
    llm, ev = ask([[_chunk(tool_calls=[_tc(0, "t1", "evaluate_change", json.dumps({"changes": changes}))])],
                   [_chunk(content="It broke.")]],
                  dispatch=lambda *a, **k: broken)
    assert ev[-1]["usage"]["dead_ends_learned"] == 1

    calls = []
    def dispatch(name, args, ctx, request_id=None):
        calls.append(name)
        return evidence.result({"ok": 1}, [])
    llm2, ev2 = ask([[_chunk(tool_calls=[_tc(0, "t2", "evaluate_change", json.dumps({"changes": changes}))])],
                     [_chunk(content="Not again.")]],
                    dispatch=dispatch)
    notice = [m for m in llm2.calls[0]["messages"]
              if m["role"] == "system" and "KNOWN DEAD ENDS" in m["content"]]
    assert notice and "smartwin arctic" in notice[0]["content"]
    refusal = _first(ev2, "tool_result")
    assert refusal["ok"] is False and "broke the workbook's model earlier" in refusal["error"]
    assert calls == [], "the known-broken change was dispatched again"
    assert ev2[-1]["usage"]["dead_ends_known"] == 1


def test_a_sweep_drops_its_known_broken_variants_and_keeps_the_rest():
    dead = [{"kind": "breaks_model", "tool": "sweep_changes",
             "changes": {"window_frame_component": "X"}, "count": 2}]
    args = {"variants": [{"window_frame_component": "X"}, {"n50": 0.4}]}
    kept, dropped = brain._drop_broken_variants(dead, args)
    assert kept["variants"] == [{"n50": 0.4}] and dropped == [{"window_frame_component": "X"}]
    same, none = brain._drop_broken_variants(dead, {"variants": [{"n50": 0.3}]})
    assert none == [] and same["variants"] == [{"n50": 0.3}]
    assert brain._dead_end_refusal(dead, "evaluate_change", {"changes": {"window_frame_component": "X"}})
    assert brain._dead_end_refusal(dead, "evaluate_change", {"changes": {"n50": 0.4}}) is None


# ── test 6 (2026-08-21): the recovery brief and refused levers ───────────────

def test_brief_leads_with_measured_deltas_not_insertion_order():
    """A cut turn's recovery answer said 'I do not have the breakdown' while the
    ledger held the sweep's deltas — the brief was the first 14 refs by
    insertion, i.e. read_file's KPIs. Measured deltas come first now."""
    refs = [{"ref_id": f"c{i:010d}", "label": f"kpi {i}", "value": i, "kind": "cell"}
            for i in range(20)]
    refs.append({"ref_id": "cdeltadeltad", "label": "KPI deltas for roof", "kind": "computed",
                 "value": {"specific_heating_demand_kwh_m2": -9.5}})
    refs.append({"ref_id": "cnovaluenov", "label": "a pick", "kind": "cell"})
    ledger = {r["ref_id"]: r for r in refs}
    brief = brain._brief(ledger, brain._FailureLog())
    lines = brief.splitlines()
    # Wording widened by test 7: the absolute after-values lead beside the deltas.
    assert "measured values and deltas first" in lines[0]
    assert "cdeltadeltad" in lines[1], "the computed delta must lead the brief"
    assert "cnovaluenov" not in brief, "a valueless ref must not displace numbers"


def test_a_lever_refused_inside_a_sweep_becomes_a_dead_end_for_the_next_turn(ask, monkeypatch):
    """roof_u was refused in three sweeps across two turns of test 6 and each
    turn re-learned it for ~60 s: the refusal sat in the row's not_writable list."""
    monkeypatch.setattr(brain, "DEFAULT_TOOL_COST_S", 0.0)
    res = evidence.result({"results": [{"changes": {"roof_u": 0.022, "n50": 0.4}, "applied": ["n50"],
                                        "not_writable": [{"lever": "roof_u", "action": "Roof TBC: refused: U-values!R99 holds a formula (=G99) — writing a constant over it would delete it (D13)"}],
                                        "recalc_status": "exact", "deltas": {}}]}, [])
    _, ev = ask([[_chunk(tool_calls=[_tc(0, "t1", "sweep_changes", '{"variants": [{"roof_u": 0.022, "n50": 0.4}]}')])],
                 [_chunk(content="roof refused.")]],
                dispatch=lambda *a, **k: res)
    assert ev[-1]["usage"]["dead_ends_learned"] == 1
    llm2, _ = ask([[_chunk(content="ok")]])
    notice = [m["content"] for m in llm2.calls[0]["messages"]
              if m["role"] == "system" and "KNOWN DEAD ENDS" in m["content"]]
    assert notice and "LEVER REFUSED" in notice[0] and "roof_u" in notice[0]


# ── test 7 (2026-08-21, conversation 787d964f7cff): the loop's memory ─────────
#
# Four turns, one workbook. What they showed, in order: a stacked sweep whose ids
# reached the model with no numbers behind them; a closing brief that listed the
# cells a write touched and not the KPI it produced; a compaction that dropped the
# ranking the tool had just computed; and two closures that blamed the clock for a
# cut the round ceiling made.

def _stacked_sweep_payload_fixture():
    """The 3-variant × 5-lever stacked sweep of iteration 3, built the way
    PRODUCTION builds it — not a shorter stand-in.

    The first cut of this test invented its own labels ("glazing_component set to
    X", 30-char write details) and so measured a payload two thousand characters
    smaller than the one the loop actually sends. Three things it left out, all of
    them real: `toolkit.sweep_changes` appends ``— {write detail}`` from
    `phpp_graph_eval` (the component detail names every slot it wrote — 190 chars;
    the insulation detail names the assembly, the layer, both thicknesses, the cell
    and λ — 90), it mints a sixth after-ref for `treated_floor_area`, and it adds a
    `phpp_sweep_delta` computed ref per variant whose label comes from
    `_sweep_delta_label` and is capped by nothing. 36 refs, not 33.
    """
    from app.toolkit import _changes_brief, _sweep_delta_label

    changes = {"glazing_component": "95ud-Quadruple low-E glazing 12mm Krypton",
               "window_frame_component": "09ud-Enersign",
               "roof_insulation_thickness_mm": 500,
               "wall_insulation_thickness_mm": 400,
               "floor_insulation_thickness_mm": 250}
    # Verbatim shapes from app/phpp_graph_eval.py — the component write detail
    # (`_write_component`) and the insulation thickness detail (`_write_thickness`).
    details = {
        "glazing_component":
            "4 cell(s) set to '95ud-Quadruple low-E glazing 12mm Krypton' (validated "
            "against Windows!Glasliste): Variants!G605, Variants!G614, Variants!G623, "
            "Variants!G632",
        "window_frame_component":
            "3 cell(s) set to '09ud-Enersign' (validated against Windows!Rahmenliste): "
            "Variants!G605, Variants!G623, Variants!G632; 1 slot(s) left unchanged: "
            "Variants!G614 (currently '02ud-Flora - Wood Alu IV78 F')",
        "roof_insulation_thickness_mm":
            "Roof - ambient: Mineral wool 350 → 500 mm at Variants!G383 "
            "(λ 0.035 W/(mK) unchanged)",
        "wall_insulation_thickness_mm":
            "Exterior wall - ambient: Mineral wool 175 → 400 mm at Variants!G377 "
            "(λ 0.032 W/(mK) unchanged)",
        "floor_insulation_thickness_mm":
            "Floor slab: EPS 120 → 250 mm at Variants!G389 (λ 0.038 W/(mK) unchanged)",
    }
    brief = _changes_brief(changes)
    kpis = {"specific_heating_demand_kwh_m2": 20.99, "heating_load_w_m2": 14.32,
            "per_demand_kwh_m2a": 46.55, "per_primary_kwh_m2a": 96.68,
            "overheating_frequency_pct": 1.66, "treated_floor_area": 199.5}
    units = {"specific_heating_demand_kwh_m2": "kWh/(m²a)", "heating_load_w_m2": "W/m²",
             "per_demand_kwh_m2a": "kWh/(m²a)", "per_primary_kwh_m2a": "kWh/(m²a)",
             "overheating_frequency_pct": "%", "treated_floor_area": "m²"}
    deltas = {k: round(v - 80, 2) for k, v in kpis.items()}
    refs, rows = [], []
    for n in (1, 2, 3):
        refs += [evidence.cell_ref(f"lever:{k}",
                                   label=f"{k} set to {v} — {details[k]}",
                                   value=v, exact=True).to_dict()
                 for k, v in changes.items()]
        refs += [evidence.cell_ref(f"Verification!I{36 + i}",
                                   label=f"{k} after variant {n} ({brief})",
                                   value=v, unit=units[k], exact=True).to_dict()
                 for i, (k, v) in enumerate(kpis.items())]
        refs.append(evidence.computed_ref(
            "phpp_sweep_delta", label=_sweep_delta_label(changes, list(changes)),
            value=deltas, inputs=["workbook"]).to_dict())
        rows.append({"variant": n, "changes": changes, "applied": list(changes),
                     "not_writable": [], "recalc_status": "exact", "after": kpis,
                     "deltas": deltas, "write_details": details,
                     "recalc": {"verified": True, "partial_write": False}})
    res = evidence.result({"variant_count": 3, "results": rows,
                           "ranked_by": "absolute change in specific heating demand",
                           "note": "x" * 400,
                           "disclaimer": "Design-stage estimate — not a certification."}, [])
    return res, refs, kpis


def test_a_fresh_ref_carries_its_number_and_a_recalc_gets_the_bigger_cap():
    """Iteration 3: a stacked sweep (3 variants × 5 levers) minted 33 refs.

    At {ref,label} those ids alone serialised to 7,044 chars — past the whole
    6,000-char payload cap — so `_fit` replaced `results` with "[omitted: 6175
    chars…]" and the model held 33 ids and not one number until the next round's
    compaction handed the values back. Three parts to the fix: the value ships with
    the id on the FIRST round, a tool that pays LibreOffice gets a cap sized for
    what it returns, and the id block gets a budget of its own — because with
    production's labels those 36 ids are 9,009 chars and ate the raised cap whole,
    evicting `results` a second time one cap higher.
    """
    from app import tool_schemas

    res, refs, kpis = _stacked_sweep_payload_fixture()
    assert len(refs) == 36

    text = brain._tool_message(res, refs, "sweep_changes")
    payload = json.loads(text)
    assert brain._payload_cap("sweep_changes") == brain.MAX_TOOL_PAYLOAD_CHARS_RECALC
    assert brain._payload_cap("evaluate_change") == brain.MAX_TOOL_PAYLOAD_CHARS_RECALC
    assert brain._payload_cap("read_file") == brain.MAX_TOOL_PAYLOAD_CHARS
    # The cost classes the bigger cap is keyed off must exist on the tool surface;
    # a rename there would silently revert it.
    assert brain.EXPENSIVE_PAYLOAD_CLASSES <= set(tool_schemas.COST_CLASSES)
    assert len(text) <= brain.MAX_TOOL_PAYLOAD_CHARS_RECALC
    # Every id arrives, with the number it stands for. None is dropped.
    assert len(payload["citable_evidence"]) == 36
    assert all("value" in r for r in payload["citable_evidence"])
    assert payload["citable_evidence"][5]["value"] == 20.99
    # A label may be abbreviated, but never past the part that says WHICH variant
    # the number belongs to — that phrase is the whole defence against pinning
    # variant 3's number to variant 1.
    assert all("after variant 3" in r["label"]
               for r in payload["citable_evidence"][-7:-1])
    # …and `results` survives: the model can read a whole measured variant.
    rows = payload["data"]["results"]
    assert isinstance(rows, list)
    assert rows[0]["after"] == kpis and rows[0]["write_details"]
    # Under the general cap — which is what this payload got before — the ids and
    # their numbers still all arrive, but the block can only afford 36 labels by
    # taking the room `results` needs, so most of them are shed. That is what the
    # recalc cap buys: not the ids (they are never at risk) but the phrases that
    # say WHICH variant each number belongs to.
    small = json.loads(brain._tool_message(res, refs))
    ids = small["citable_evidence"]
    assert len(ids) == 36 and all("value" in r for r in ids)
    labelled = [r for r in ids if r.get("label")]
    assert 0 < len(labelled) < 36
    # The ones that keep their labels are the ones a citation cannot do without:
    # every "after variant 3" phrase survives the squeeze.
    assert sum(1 for r in labelled if "after variant 3" in r["label"]) == 6


def test_check_compliance_payload_cap_override_fits_enerphit_component_whole(
        monkeypatch, tmp_path):
    """C1 repair round finding #4 (Tech-Lead ruling): `check_compliance`'s
    non-"file" standards now carry the SAME keys as the "file" path (status/
    margin/coordinate) ALONGSIDE limit_cell/limit_exactness/limit_source
    (row-shape parity) — heavier than the "cheap" cost-class cap can carry,
    even though the tool never recalculates. `PAYLOAD_CAP_BY_TOOL` grants it
    the bigger recalc cap without reclassifying its cost class. Measured on
    the compliance fixture's `enerphit_component` table (criteria + the
    18-row component table): the payload must fit with zero `[omitted`
    markers, not merely under the smaller "cheap" cap. The parity claim
    itself (not just the cap) is checked below — the first pass at this
    finding raised the cap alone and left the parity keys unimplemented, so a
    docstring asserting them was true of nothing the test body verified."""
    from .test_derivation import FakeGraph, FakeKnowledge
    from .test_criteria_standards import _base_values

    path = tmp_path / "enerphit.xlsx"
    path.write_bytes(b"not really a workbook")
    values = _base_values()
    nodes = {coord: {"value": v} for coord, v in values.items()}
    graph = FakeGraph(nodes)
    session = SimpleNamespace(graph=graph, knowledge=FakeKnowledge(), path=str(path))
    monkeypatch.setattr(toolkit, "_session", lambda args, ctx: session)
    monkeypatch.setattr(toolkit.phpp_bridge, "kpi_names", lambda: {
        "Verification!I36": "specific_heating_demand",
        "Verification!I37": "peak_heating_load",
        "Verification!I39": "cooling_demand",
        "Verification!I43": "airtightness_n50",
        "Verification!I40": "overheating_frequency",
        "Verification!I55": "per_demand",
    })
    ctx = {"file_path": str(path)}

    # The recalc cap plus the measured headroom its limit and margin refs need
    # (2026-09-30; `brain.COMPLIANCE_EVIDENCE_HEADROOM` carries the figures).
    assert brain._payload_cap("check_compliance") == (
        brain.MAX_TOOL_PAYLOAD_CHARS_RECALC + brain.COMPLIANCE_EVIDENCE_HEADROOM)
    res = toolkit.check_compliance({"standard": "enerphit_component"}, ctx)
    msg = brain._tool_message(res, res["evidence"], "check_compliance")
    assert len(msg) <= brain._payload_cap("check_compliance")
    assert "[omitted" not in msg
    data = json.loads(msg)["data"]
    assert data["criteria"] and data["component_method"]
    # The parity claim this test's own docstring makes, actually checked:
    # every row (criteria AND component) carries `status`/`margin`/
    # `coordinate` — the "file" path's own key names — ALONGSIDE
    # `limit_cell`/`limit_exactness`/`limit_source`, never one set without
    # the other regardless of which standard produced the row.
    parity_keys = {"status", "margin", "coordinate",
                   "limit_cell", "limit_exactness", "limit_source"}
    for row in data["criteria"] + data["component_method"]:
        assert parity_keys <= row.keys(), row
    binding = data["binding_criterion"]
    assert binding is not None
    assert {"status", "margin", "coordinate"} <= binding.keys()


def test_both_briefs_carry_the_after_values_under_a_crowd_of_deltas():
    """Iteration 2 measured a package at 25.51 kWh/(m²a) and closed with one
    delta, eight `Variants!G6xx` slot picks and five lever writes — not the 25.51.
    Iteration 3 paid a 55 s recalc to re-measure it and reasoned that the previous
    turn "may have FABRICATED" the figure.
    With more computed refs than either brief has slots, the after-values must
    still be in both.
    """
    after = [evidence.cell_ref(f"Verification!I{36 + i}",
                               label=f"kpi_{i} after variant 1 (n50=0.4)",
                               value=20.0 + i, exact=True).to_dict()
             for i in range(5)]
    computed = [evidence.computed_ref("phpp_sweep_delta", label=f"KPI deltas {i}",
                                      value={"specific_heating_demand_kwh_m2": -1.0 * i},
                                      inputs=["workbook"]).to_dict()
                for i in range(16)]
    writes = [evidence.cell_ref(f"Variants!G6{i:02d}", label=f"slot {i} set",
                                value="picked", exact=True).to_dict()
              for i in range(8)]
    refs = writes + computed + after      # the after-values inserted LAST, as a sweep does

    ids = {r["ref_id"] for r in after}
    closing = brain._brief({r["ref_id"]: r for r in refs}, brain._FailureLog())
    assert all(rid in closing for rid in ids), "the closing brief lost the after-values"
    carry = brain._carry_notice({r["ref_id"]: r for r in refs})
    assert all(rid in carry for rid in ids), "the carry brief lost the after-values"
    # Tier 0 is the turn's product; a lever write is a footnote to it. Within
    # tier 0 the absolute after-value is shed last — a delta with no absolute
    # behind it is precisely what iteration 3 paid 55 s to re-derive.
    assert brain._ref_tier(after[0]) == 0 and brain._ref_tier(computed[0]) == 0
    assert brain._ref_rank(after[0]) < brain._ref_rank(computed[0])
    assert brain._ref_tier(writes[0]) == 1
    assert brain._ref_tier({"value": 3}) == 2 and brain._ref_tier({}) == 3


def test_compaction_keeps_the_ranking_and_the_standards_own_words():
    """Two amnesias, both measured.

    (a) `_enumeration_keep` spent its 3,000 chars on "options" first, and 60
    ventilation-unit names are 2,940 of them — so `ranked_by_u` was dropped every
    time. Iteration 4 wrote "I did not exhaustively rank…" two rounds after the
    tool had ranked them. (b) A passage ref compacts to {ref,label} and carries no
    text, so iteration 2 wrote the EnerPHit Table-2 limits from memory while
    citing the real ref [pe166d820cb] (lines 1122-1134).
    """
    names = [f"{1800 + i}vs03-Manufacturer GmbH - Model V{5000 + i}C {200 + i}"
             for i in range(60)]
    # 12 is `toolkit._rank_by_u`'s own cap, so this is the real payload shape:
    # 60 names are 2,940 of COMPACT_KEEP_CHARS' 3,000 and "options" first left
    # nothing for the ranking. Order decides it, so both now fit.
    ranked = [{"value": n, "hr_efficiency": round(0.93 - i * 0.004, 4)}
              for i, n in enumerate(names[:12])]
    keep = brain._enumeration_keep({"data": {"options": names, "ranked_by_u": ranked}})
    assert keep["ranked_by_u"][0]["hr_efficiency"] == 0.93, "the ranking was dropped again"
    assert len(keep["ranked_by_u"]) == 12
    assert "options" in keep and keep["options"][0] == names[0]

    passages = [{"source": "Passivhaus Building Certification Criteria.pdf",
                 "section": "Table 2", "licence": "bodye-licensed-internal",
                 "score": 0.81, "ranked_by": "cross-encoder",
                 "text": "Cool-temperate 0.15 0.35 - 0.85 1.00 1.10 " + "z" * 900}
                for _ in range(4)]
    kept = brain._enumeration_keep({"data": {"passages": passages}})["passages"]
    assert kept[0]["source"].endswith(".pdf") and kept[0]["licence"] == "bodye-licensed-internal"
    assert kept[0]["text"].startswith("Cool-temperate 0.15 0.35")
    assert len(kept[0]["text"]) == brain.COMPACT_PASSAGE_CHARS
    assert "score" not in kept[0], "a rerank score is not what a citation rests on"
    assert len(brain._dump(kept)) <= brain.COMPACT_KEEP_CHARS + 200

    # (c) When the budget runs out before a key is reached, the key is not dropped
    # in silence — an absent list reads as "the tool returned nothing", which is
    # how this whole failure class starts. It says what it dropped.
    starved = brain._enumeration_keep({"data": {
        "ranked_by_u": [{"value": n, "uf": 0.7} for n in names], "options": names}})
    assert starved["options"] == [{"omitted": 60,
                                   "note": "60 options dropped by compaction; "
                                           "call the tool again to see them"}]


def test_a_round_ceiling_cut_says_rounds_not_time(ask, monkeypatch):
    """Iteration 2 was cut by the ROUND ceiling — deadline_hit false, 10 rounds =
    8 plus 2 burned — and both the closure and the next turn's resume notice said
    it "ran out of time". Out of rounds is fixed by a narrower question; out of
    time by less work per question. Naming the wrong one is advice that cannot work.
    """
    monkeypatch.setattr(brain, "MAX_ROUNDS", 2)
    monkeypatch.setattr(brain, "DEFAULT_TOOL_COST_S", 0.0)
    ref = evidence.cell_ref("Verification!I36", label="Heating demand", value=81.0)
    _, ev = ask([[_chunk(tool_calls=[_tc(0, "t1", "read_file", "{}")])],
                 [_chunk(content="The baseline needs checking. Now let me run the sweep")]],
                dispatch=lambda *a, **k: evidence.result({"kpi": 81.0}, [ref]))

    answer = "".join(e["text"] for e in ev if e["type"] == "text")
    assert ev[-1]["usage"]["turn_cut"] is True
    assert ev[-1]["usage"]["deadline_hit"] is False
    assert "ran out of rounds before the plan above could execute" in answer
    assert "ran out of time" not in answer
    # Every other sentence of the closure is unchanged.
    assert "resumes from exactly this" in answer and 'Reply **"continue"**' in answer

    llm2, _ = ask([[_chunk(content="ok")]])
    notice = next(m["content"] for m in llm2.calls[0]["messages"]
                  if m["role"] == "system" and m["content"].startswith("RESUMING A CUT TURN"))
    assert "ran out of rounds with work declared and NOT run" in notice


def test_a_substantial_answer_cut_at_an_offer_gets_no_closure(ask, monkeypatch):
    """Audit cd638dc44874, msg 10: a complete 4.4k-char answer (three questions
    answered, correct citation) ended with "Re-upload with lower psi values and
    I will measure it exactly" — and the closure bolted "the plan was NOT
    executed" under it. Substance + an intention tail is an OFFER, not a failed
    plan; the closure is for plans with no content, where the user has nothing
    yet. The turn still reports turn_cut so the client keeps its Continue chip.
    """
    monkeypatch.setattr(brain, "MAX_ROUNDS", 2)
    monkeypatch.setattr(brain, "DEFAULT_TOOL_COST_S", 0.0)
    ref = evidence.cell_ref("Verification!I36", label="Heating demand", value=81.0)
    body = "Inspect the envelope inputs and compare the available insulation options before choosing a retrofit. " * 8
    # The offer/closure policy depends on substance and length, not unbacked figures.
    tail = "Re-upload with lower psi values and I will measure it exactly"
    _, ev = ask([[_chunk(tool_calls=[_tc(0, "t1", "read_file", "{}")])],
                 [_chunk(content=body + tail)]],
                dispatch=lambda *a, **k: evidence.result({"kpi": 81.0}, [ref]))

    answer = "".join(e["text"] for e in ev if e["type"] == "text")
    assert ev[-1]["usage"]["turn_cut"] is True
    assert "ran out of rounds" not in answer
    assert body[:40] in answer


def test_a_pending_plan_defaults_to_the_clock_but_records_the_real_cause():
    brain.forget_conversation("cause")
    calls = [{"name": "sweep_changes", "args": {"variants": [{"n50": 0.4}]}, "reason": "r"}]
    brain.remember_pending("cause", calls, "Let me run it", brain.CUT_ROUNDS)
    assert "ran out of rounds" in brain._pending_notice(brain.take_pending("cause"), [])
    brain.remember_pending("cause", calls, "Let me run it")
    assert "ran out of time" in brain._pending_notice(brain.take_pending("cause"), [])
    brain.forget_conversation("cause")


def test_a_value_mismatch_can_be_opened_not_only_counted(ask):
    """Test 7 recorded 6 citation/value mismatches over four turns and there was
    no way to see WHICH sentences they were: the check returned an integer and
    threw the pairs away. The count is unchanged; the pairs are now on `done`.
    """
    ledger = [{"ref_id": "c93d8cf49c8", "value": 57.5, "label": "Heating demand (I36)"},
              {"ref_id": "cd1f23a9a9d", "value": 0.6, "label": "n50"}]
    text = ("Heating demand is **150.0 kWh/(m²a)** [c93d8cf49c8] and n50 is "
            "0.6 [cd1f23a9a9d].")
    details = brain._value_mismatches(text, ledger)

    assert brain._count_value_mismatches(text, ledger) == 1
    assert details == [{"figure": 150.0, "ref": "c93d8cf49c8", "value": 57.5,
                        "label": "Heating demand (I36)"}]

    ref = evidence.cell_ref("Verification!I36", label="Heating demand", value=57.5)
    _, ev = ask([[_chunk(tool_calls=[_tc(0, "t1", "read_file", "{}")])],
                 [_chunk(content=f"Heating demand is **150.0 kWh/(m²a)** [{ref.ref_id}].")]],
                dispatch=lambda *a, **k: evidence.result({"heating": 57.5}, [ref]))
    usage = ev[-1]["usage"]
    assert usage["citation_value_mismatches"] == 1
    assert usage["citation_value_mismatch_details"][0]["figure"] == 150.0
    assert usage["citation_value_mismatch_details"][0]["value"] == 57.5
    assert usage["citation_value_mismatch_details"][0]["label"] == "Heating demand"
    assert len(usage["citation_value_mismatch_details"]) <= brain.MAX_MISMATCH_DETAILS


def test_the_schemas_name_the_catalogue_levers_and_the_fresh_copy_rule():
    """Iteration 4 wanted the ventilation catalogue, did not find
    `ventilation_unit_component` in list_component_options' lever description and
    fell back to a coordinate; iteration 3 spent a 60 s sweep measuring single
    levers against the BASELINE when the question was what each adds on top of the
    package already measured."""
    from app import tool_schemas

    fns = {t["function"]["name"]: t["function"] for t in tool_schemas.TOOLS}
    lever = fns["list_component_options"]["parameters"]["properties"]["lever"]["description"]
    assert "ventilation_unit_component" in lever
    assert "glazing_component" in lever and "window_frame_component" in lever
    assert "catalogue pick" in lever and "coordinate" in lever

    sweep = fns["sweep_changes"]["description"]
    assert "fresh copy of the uploaded file, never to a previous variant" in sweep
    assert "repeat the package's levers in every change-set" in sweep


# ── test 7 (2026-08-21, 787d964f7cff): the carry survives a restart ───────────
#
# The honest-cut closure promises "Everything cited here is saved — the next turn
# resumes from exactly this point". An edit under app/ while the user was testing
# reloaded uvicorn at 13:36, `_CARRY` went with the process, and iteration 2
# opened with `carried_available: 0` and re-ran `list_component_options` twice to
# recover names iteration 1 had already handed it. These tests are that reload:
# `forget_conversation()` empties the process cache and leaves the store alone,
# which is exactly what a restart does.

def _stored_turn(store, cid: str, refs: list[dict]) -> None:
    """One assistant turn in the store, with the ledger `main.py` writes after `done`."""
    store.append(cid, "user", "q")
    store.append(cid, "assistant", "a", tokens={"prompt": 1, "completion": 1}, ledger=refs)


def test_a_carry_lost_to_a_reload_is_rebuilt_from_the_store(store):
    c = store.create("T")
    cid = c["id"]
    after = evidence.cell_ref("Verification!I36",
                              label="specific heating demand after variant 1",
                              value=25.51, unit="kWh/(m²a)", exact=True).to_dict()
    _stored_turn(store, cid, [after])
    brain.remember_pending(cid, [{"name": "evaluate_change",
                                  "args": {"changes": {"roof_insulation_thickness_mm": 500}},
                                  "reason": "the package's last lever"}],
                           note="then compare against the EnerPHit limit",
                           cause=brain.CUT_ROUNDS)
    brain.remember_dead_ends(cid, [{"kind": "breaks_model", "tool": "evaluate_change",
                                    "changes": {"window_frame_component": "09ud-Enersign"},
                                    "error": "Variants!G614 breaks the model"}])

    brain.forget_conversation()          # ← the reload
    assert brain._CARRY == {}

    refs = brain.carried_refs(cid)
    assert list(refs) == [after["ref_id"]]
    assert refs[after["ref_id"]]["value"] == 25.51
    assert refs[after["ref_id"]]["label"] == "specific heating demand after variant 1"

    dead = brain.known_dead_ends(cid)
    assert len(dead) == 1
    assert dead[0]["kind"] == "breaks_model" and dead[0]["count"] == 1
    assert dead[0]["changes"] == {"window_frame_component": "09ud-Enersign"}
    # and it still refuses the repeat, which is the whole point of remembering it
    assert brain._dead_end_refusal(
        dead, "evaluate_change",
        {"changes": {"window_frame_component": "09ud-Enersign"}}) is not None

    plan = brain.take_pending(cid)
    assert plan["calls"][0]["name"] == "evaluate_change"
    assert plan["calls"][0]["args"]["changes"] == {"roof_insulation_thickness_mm": 500}
    assert plan["cause"] == brain.CUT_ROUNDS
    assert plan["note"] == "then compare against the EnerPHit limit"


def test_a_resumed_plan_is_consumed_in_the_store_too(store):
    """A plan is resumed exactly once. A reload between the two turns must not
    hand the same declared work out a second time."""
    c = store.create("T")
    cid = c["id"]
    brain.remember_pending(cid, [{"name": "sweep_changes", "args": {}, "reason": "r"}])
    brain.forget_conversation()
    assert brain.take_pending(cid)["calls"][0]["name"] == "sweep_changes"

    brain.forget_conversation()          # ← a second reload
    assert brain.take_pending(cid) == {}
    assert store.get_carry(cid)["pending"] is None


def test_a_turn_that_owes_nothing_clears_a_stale_plan_in_the_store(store):
    c = store.create("T")
    cid = c["id"]
    brain.remember_pending(cid, [{"name": "sweep_changes", "args": {}, "reason": "r"}])
    brain.remember_pending(cid, [], "")          # the next turn finished its work
    brain.forget_conversation()
    assert brain.take_pending(cid) == {}


def test_what_reaches_the_store_is_json_with_a_wall_clock_time(store):
    """`_key` is a tuple and `at` is `time.monotonic()` — neither survives a
    process, so neither is written. The in-memory shape is rebuilt on load."""
    c = store.create("T")
    cid = c["id"]
    brain.remember_dead_ends(cid, [{"kind": "failed_call", "tool": "read_file",
                                    "args": {"target": "nope"}, "error": "not found"}])

    stored = store.get_carry(cid)
    item = stored["dead_ends"][0]
    assert "_key" not in item
    assert isinstance(item["at"], str) and item["at"].startswith("20")
    json.dumps(stored)                          # the column holds JSON, not repr()

    # …and the loaded copy has the derived fields back
    brain.forget_conversation()
    rebuilt = brain.known_dead_ends(cid)[0]
    assert rebuilt["_key"] == ("failed_call", "read_file", brain._change_key({"target": "nope"}))
    assert isinstance(rebuilt["at"], float)     # monotonic again, and this process's
    assert rebuilt["at_iso"] == item["at"]


def test_refs_are_not_written_twice_the_turn_record_is_the_record(store):
    """`main.py` persists the ledger with the turn. Writing it here as well would
    only give two records to disagree; the carry column holds plan and dead ends."""
    c = store.create("T")
    cid = c["id"]
    ref = evidence.cell_ref("Verification!I36", label="x", value=1.0).to_dict()
    brain.remember_refs(cid, [ref])
    assert "refs" not in store.get_carry(cid)
    brain.forget_conversation()
    assert brain.carried_refs(cid) == {}         # nothing in the store to rebuild from
    _stored_turn(store, cid, [ref])              # …until main.py writes the turn's ledger
    brain.forget_conversation()
    assert list(brain.carried_refs(cid)) == [ref["ref_id"]]


def test_a_conversation_with_nothing_stored_behaves_exactly_as_before(store):
    assert brain.carried_refs("never-seen") == {}
    assert brain.known_dead_ends("never-seen") == []
    assert brain.take_pending("never-seen") == {}
    assert brain._CARRY == {}                    # no entry minted for an empty rebuild


def test_the_store_is_read_at_most_once_per_conversation_per_process(store, monkeypatch):
    c = store.create("T")
    cid = c["id"]
    _stored_turn(store, cid, [evidence.cell_ref("A1", label="x", value=1.0).to_dict()])
    brain.forget_conversation()

    reads = []
    real = store.conversation_refs
    monkeypatch.setattr(store, "conversation_refs",
                        lambda *a, **k: (reads.append(a[0]), real(*a, **k))[1])
    assert brain.carried_refs(cid)
    brain.carried_refs(cid)
    brain.known_dead_ends(cid)
    brain.take_pending(cid)
    assert reads == [cid]


def test_an_unreachable_store_degrades_to_the_process_cache(store, monkeypatch, caplog):
    """A read-only or missing database costs a citation, exactly as a cold cache
    always did. It must never raise into a turn."""
    def _boom(*a, **k):
        raise RuntimeError("attempt to write a readonly database")
    monkeypatch.setattr(store, "conversation_refs", _boom)
    monkeypatch.setattr(store, "set_carry", _boom)
    monkeypatch.setattr(brain, "_CARRY_DB_WARNED", False)

    with caplog.at_level("WARNING", logger="arx.brain"):
        brain.remember_pending("c9", [{"name": "read_file", "args": {}, "reason": "r"}])
        assert brain.take_pending("c9")["calls"]          # memory still serves the turn
        brain.forget_conversation()
        assert brain.carried_refs("c9") == {}
        assert brain.take_pending("c9") == {}
    assert sum("durable carry unavailable" in r.message for r in caplog.records) == 1


def test_a_synthetic_conversation_id_is_written_once_and_then_left_alone(store, monkeypatch):
    """`set_carry` returns False for a cid with no row (a test, a direct call).
    That is not an error, and not worth a write every turn for the rest of the run."""
    writes = []
    real = store.set_carry
    monkeypatch.setattr(store, "set_carry",
                        lambda cid, carry: (writes.append(cid), real(cid, carry))[1])
    brain.remember_pending("no-such-conversation", [{"name": "read_file", "args": {},
                                                     "reason": "r"}])
    brain.remember_dead_ends("no-such-conversation", [{"kind": "failed_call",
                                                       "tool": "read_file", "args": {}}])
    assert writes == ["no-such-conversation"]


def test_the_ref_block_is_budgeted_and_never_costs_a_value(store):
    """A1's reviewer: `citable_evidence` now carries values, so a cheap tool
    minting many valued refs can spend the whole payload cap on ids alone — 33
    refs measured at 8,391 chars against a 6,000-char cap. Labels are elastic;
    ids, numbers and units are not.
    """
    detail = ("4 cell(s) set to '95ud-Quadruple low-E glazing 12mm Krypton' (validated "
              "against Windows!Glasliste): Variants!G605, Variants!G614, Variants!G623, "
              "Variants!G632")
    refs = [evidence.cell_ref(f"Variants!G{600 + i}",
                              label=f"lever_{i} set to 0.12 — {detail}",
                              value=1.234567, unit="kWh/(m²a)", exact=True).to_dict()
            for i in range(33)]
    refs += [evidence.cell_ref(f"Verification!I{36 + i}",
                               label=f"kpi_{i} after variant 3 (n50=0.4)",
                               value=20.0 + i, unit="kWh/(m²a)", exact=True).to_dict()
             for i in range(7)]
    res = evidence.result({"rows": [{"i": i, "note": "y" * 40} for i in range(40)]}, [])

    raw = brain._dump([brain._compact_ref(r) for r in refs])
    assert len(raw) > brain.MAX_TOOL_PAYLOAD_CHARS          # the finding, reproduced

    text = brain._tool_message(res, refs, "find_levers")
    payload = json.loads(text)
    ids = payload["citable_evidence"]
    assert len(text) <= brain.MAX_TOOL_PAYLOAD_CHARS
    assert len(brain._dump(ids)) <= brain.MAX_TOOL_PAYLOAD_CHARS * brain.REF_BLOCK_SHARE
    # every id, every number, every unit — the contract
    assert len(ids) == 40
    assert all("value" in r and r["unit"] == "kWh/(m²a)" for r in ids)
    # and the data the ids stand for is not starved to its floor
    assert len(brain._dump(payload["data"])) > 1000
    # the labels that survive are the ones that say which measurement a number is
    kept = [r for r in ids if r.get("label")]
    assert 0 < len(kept) < 40
    assert sum(1 for r in kept if "after variant 3" in r["label"]) == 7


def test_an_abbreviated_label_keeps_its_head_and_its_tail(store):
    """The head disambiguates ("<kpi> after variant 3"), the tail is where the
    write detail names the cells it wrote. A pure head cut deleted the cells."""
    ref = evidence.cell_ref("Variants!G605",
                            label=("glazing_component set to 95ud-Quadruple low-E glazing "
                                   "12mm Krypton — 4 cell(s) set (validated against "
                                   "Windows!Glasliste): Variants!G605, G614, G623, G632"),
                            value="95ud", exact=True).to_dict()
    short = brain._compact_ref(ref, 96)
    assert len(short["label"]) == 96
    assert short["label"].startswith("glazing_component set to 95ud-Quadruple")
    assert short["label"].endswith("G614, G623, G632")
    assert "…" in short["label"]
    # the floor still keeps the phrase that tells one variant's number from another
    kpi = evidence.cell_ref("Verification!I36",
                            label=("specific_heating_demand_kwh_m2 after variant 3 "
                                   "(glazing_component=95ud-Quadruple low-E glazing 12mm "
                                   "Krypton, roof_insulation_thickness_mm=500 +3 more)"),
                            value=20.99, exact=True).to_dict()
    assert "after variant 3" in brain._compact_ref(kpi, min(brain.REF_LABEL_STEPS))["label"]


def test_a_reload_between_two_turns_no_longer_empties_the_carry(ask, store):
    """End to end, as test 7 ran it: turn 1 measures, `main.py` persists the turn's
    ledger, uvicorn reloads, turn 2 cites what turn 1 established. The turn record
    in the transcript said `carried_available: 0` and the model re-ran a tool.
    """
    c = store.create("T")
    ctx = {"file_path": __file__, "conversation_id": c["id"]}
    ref = evidence.cell_ref("Verification!I36", label="Heating demand", value=81.0,
                            unit="kWh/(m²a)")
    _, first = ask([[_chunk(tool_calls=[_tc(0, "t1", "read_file", "{}")])],
                    [_chunk(content=f"81 kWh/(m²a) [{ref.ref_id}].")]],
                   dispatch=lambda *a, **k: evidence.result({"heating": 81.0}, [ref]),
                   ctx=ctx)
    # …what `/ask` does in its `finally`, after the `done` event.
    store.append(c["id"], "assistant", f"81 kWh/(m²a) [{ref.ref_id}].",
                 tokens=first[-1]["usage"], ledger=first[-1]["ledger"])

    brain.forget_conversation()          # ← the 13:36 reload

    calls = []
    _, second = ask([[_chunk(content=f"As established, 81 kWh/(m²a) [{ref.ref_id}].")]],
                    dispatch=lambda n, a, c_, request_id=None: calls.append(n),
                    ctx=ctx,
                    history=[{"role": "user", "content": "what is the heating demand?"},
                             {"role": "assistant", "content": f"81 [{ref.ref_id}]."},
                             {"role": "user", "content": "and against the limit?"}])

    assert calls == [], "no tool was needed to re-ground a number a restart lost"
    usage = second[-1]["usage"]
    assert usage["carried_available"] == 1          # the transcript's 0
    assert usage["carried_citations"] == 1
    assert usage["unresolved_citations"] == 0


def test_a_dead_end_seen_again_after_a_reload_counts_up_instead_of_doubling(store):
    """The key a dead end is matched on is derived (`_change_key`), so it has to be
    rebuilt on load — or the same proven failure would be stored twice and the
    notice would say it happened once, twice."""
    cid = store.create("T")["id"]
    item = {"kind": "breaks_model", "tool": "evaluate_change",
            "changes": {"window_frame_component": "09ud-Enersign"}, "error": "G614"}
    brain.remember_dead_ends(cid, [item])
    brain.forget_conversation()          # ← the reload
    brain.remember_dead_ends(cid, [dict(item)])

    dead = brain.known_dead_ends(cid)
    assert len(dead) == 1 and dead[0]["count"] == 2
    assert len(store.get_carry(cid)["dead_ends"]) == 1
    assert "(2×)" in brain._dead_ends_notice(dead)


# ── the review of the write-through carry: an eviction is not a delete ────────
#
# The first pass of this unit tracked "already loaded from the store" in a marker
# swept only above 512 cids, while `_CARRY` evicts at 64 conversations or after
# CARRY_TTL_S. A conversation therefore routinely left memory while still marked
# loaded: its next turn read an empty entry, was refused the rebuild by its own
# stale marker, and the end-of-turn `remember_pending` — which runs on EVERY turn
# — replaced the stored plan and dead ends with `{"pending": None,
# "dead_ends": []}`. Worse than never having written: the honest-cut promise
# "Everything cited here is saved" would now be false WITH a database behind it.

def _dead_end() -> dict:
    return {"kind": "breaks_model", "tool": "evaluate_change",
            "changes": {"window_frame_component": "09ud-Enersign"},
            "error": "Variants!G614 breaks the model"}


def _stored_plan(store, cid: str) -> None:
    brain.remember_pending(cid, [{"name": "evaluate_change",
                                  "args": {"changes": {"roof_insulation_thickness_mm": 500}},
                                  "reason": "the package's last lever"}],
                           cause=brain.CUT_ROUNDS)
    brain.remember_dead_ends(cid, [_dead_end()])


def _assert_survived(store, cid: str) -> None:
    """The conversation is served from the store again — and the ordinary turn that
    follows does not erase what it could not see."""
    dead = brain.known_dead_ends(cid)
    assert [d["changes"] for d in dead] == [_dead_end()["changes"]]
    plan = brain.take_pending(cid)
    assert plan["calls"][0]["args"]["changes"] == {"roof_insulation_thickness_mm": 500}
    assert plan["cause"] == brain.CUT_ROUNDS

    brain.remember_pending(cid, [], "")        # every turn ends with this
    stored = store.get_carry(cid)
    assert stored["pending"] is None           # the plan was resumed: correctly cleared
    assert len(stored["dead_ends"]) == 1       # what it PROVED is still there


def test_an_lru_evicted_conversation_is_rebuilt_not_overwritten_empty(store):
    """65 other conversations in one process is all it took."""
    cid = store.create("T")["id"]
    _stored_plan(store, cid)
    for i in range(brain.CARRY_CONVERSATIONS + 1):
        brain.remember_refs(f"other-{i}", [])
    assert cid not in brain._CARRY               # evicted, as the bound intends
    assert cid not in brain._CARRY_LOADED        # …and it took its marker with it
    _assert_survived(store, cid)


def test_a_ttl_expired_conversation_is_rebuilt_not_overwritten_empty(store):
    """The same defect down the other eviction path, without touching the clock."""
    cid = store.create("T")["id"]
    _stored_plan(store, cid)
    brain._CARRY[cid]["at"] -= brain.CARRY_TTL_S + 1
    brain._evict_carry()
    assert cid not in brain._CARRY and cid not in brain._CARRY_LOADED
    _assert_survived(store, cid)


def test_a_snapshot_from_an_entry_that_is_not_the_live_carry_is_never_written(store):
    """The second guard, on its own: `_persist_carry` writes the whole value, so it
    may only ever write from the entry the carry is actually serving."""
    cid = store.create("T")["id"]
    _stored_plan(store, cid)
    stale = {"at": 0.0, "refs": {}, "pending": None, "dead_ends": [],
             "background": [], "landed": []}
    brain._persist_carry(cid, stale)
    assert len(store.get_carry(cid)["dead_ends"]) == 1
    assert store.get_carry(cid)["pending"]["calls"]


def test_a_record_that_could_not_be_read_is_never_written_over(store, monkeypatch):
    """A store that failed the read leaves the entry non-authoritative: it has no
    idea what is stored, so it does not get to replace it. When the store answers
    again, the record is exactly what it was."""
    cid = store.create("T")["id"]
    _stored_plan(store, cid)
    brain.forget_conversation()                  # ← the reload

    real = store.conversation_refs
    def _boom(*a, **k):
        raise RuntimeError("attempt to write a readonly database")
    monkeypatch.setattr(store, "conversation_refs", _boom)
    writes = []
    monkeypatch.setattr(store, "set_carry", lambda *a, **k: writes.append(a[0]) or True)

    brain.remember_pending(cid, [], "")          # an ordinary turn against a dead store
    assert writes == []                          # nothing was overwritten

    monkeypatch.setattr(store, "conversation_refs", real)
    brain.forget_conversation()
    assert len(brain.known_dead_ends(cid)) == 1
    assert brain.take_pending(cid)["calls"]


def test_a_measurement_lost_to_a_restart_is_owed_by_the_pending_plan(ask, store, monkeypatch):
    """Level 3 is the one part of the carry that cannot be persisted — a Future is
    a live thread, not a row. So the call that outlived the turn is ALSO written
    into the pending plan, which is durable: if the process dies, nothing lands and
    the next turn is told to run it; if it lands, `_pending_notice` subtracts it.
    """
    import time as _time
    monkeypatch.setattr(brain, "DEFAULT_TOOL_COST_S", 0.0)
    monkeypatch.setattr(brain, "ANSWER_RESERVE_S",
                        brain.settings.COPILOT_DEADLINE_S - 0.5)
    cid = store.create("T")["id"]
    ctx = {"file_path": __file__, "conversation_id": cid}
    payload = evidence.result({"kpi": 57.5}, [evidence.cell_ref(
        "Verification!I36", label="heating demand", value=57.5, exact=True)])

    def slow(name, args, ctx_, request_id=None):
        _time.sleep(1.6)
        return payload

    _, ev = ask([[_chunk(tool_calls=[_tc(0, "t1", "read_file", "{}")])],
                 [_chunk(content="It did not finish in time.")]],
                dispatch=slow, ctx=ctx)
    assert ev[-1]["usage"]["background_tasks"] == 1
    stored = store.get_carry(cid)["pending"]
    assert [c["name"] for c in stored["calls"]] == ["read_file"]
    assert "still running in the background" in stored["calls"][0]["reason"]

    brain.forget_conversation()          # ← the restart: the thread went with the process
    llm, _ = ask([[_chunk(content="Running it again.")]], ctx=ctx,
                 dispatch=lambda *a, **k: payload)
    sent = [m["content"] for m in llm.calls[0]["messages"] if m["role"] == "system"]
    resume = [c for c in sent if "RESUMING A CUT TURN" in c]
    assert resume and "read_file" in resume[0]


def test_a_measurement_still_running_is_not_offered_to_be_run_again(ask, store, monkeypatch):
    """The same entry must NOT resume while the call is genuinely still running in
    this process — that would pay LibreOffice twice for one measurement."""
    import time as _time
    monkeypatch.setattr(brain, "DEFAULT_TOOL_COST_S", 0.0)
    monkeypatch.setattr(brain, "ANSWER_RESERVE_S",
                        brain.settings.COPILOT_DEADLINE_S - 0.5)
    monkeypatch.setattr(brain, "BACKGROUND_WAIT_S", 0.0)   # do not wait for it
    cid = store.create("T")["id"]
    ctx = {"file_path": __file__, "conversation_id": cid}

    def slow(name, args, ctx_, request_id=None):
        _time.sleep(2.0)
        return evidence.result({"kpi": 1.0}, [])

    ask([[_chunk(tool_calls=[_tc(0, "t1", "read_file", "{}")])],
         [_chunk(content="Still going.")]], dispatch=slow, ctx=ctx)

    llm, _ = ask([[_chunk(content="Then I will wait.")]], ctx=ctx,
                 dispatch=lambda *a, **k: evidence.result({}, []))
    sent = [m["content"] for m in llm.calls[0]["messages"] if m["role"] == "system"]
    assert not [c for c in sent if "RESUMING A CUT TURN" in c]


# ── the wait for last turn's work cannot outlive this turn (2026-09-17) ──────

def test_the_background_wait_is_bounded_by_the_turn_it_is_spent_in():
    """`BRAIN_BACKGROUND_WAIT_S` (90 s) is spent AFTER `hard_deadline` is set and
    had no relationship to it. At the 600 s default it is 17% of the 540 s tool
    budget; on a shortened `PLATFORM_COPILOT_DEADLINE_S` it would consume the whole
    tool budget AND part of the answer reserve before the first token.

    A GUARD, NOT A RE-TUNE — the first assertion is the one that says so."""
    shipped_tool_budget = (brain.settings.COPILOT_DEADLINE_S
                           - brain.settings.BRAIN_ANSWER_RESERVE_S)
    assert brain.background_wait_budget(shipped_tool_budget) == brain.BACKGROUND_WAIT_S, (
        "the shipped configuration must be untouched: 0.25 x 540 s = 135 s is "
        "above the 90 s wait, so this guard binds only where 90 s was already "
        "impossible")

    # A 120 s deadline leaves 60 s of tool time, and 90 s of waiting does not fit
    # in it. This is the case the guard exists for.
    assert brain.background_wait_budget(60.0) == 15.0
    # …and it can never be negative, nor wait at all once the budget is gone.
    assert brain.background_wait_budget(0.0) == 0.0
    assert brain.background_wait_budget(-42.0) == 0.0
    # The absolute figure still wins when it is the smaller of the two.
    assert brain.background_wait_budget(10_000.0) == brain.BACKGROUND_WAIT_S


def test_a_short_deadline_does_not_spend_the_whole_turn_waiting(ask, store, monkeypatch):
    """The property end to end: a turn with almost no tool budget must not block
    on the previous turn's measurement. Measured by the clock, because the bound
    that matters is wall-clock seconds, not a number in a settings file."""
    import time as _time

    monkeypatch.setattr(brain, "DEFAULT_TOOL_COST_S", 0.0)
    # 2 s of tool budget, against a 90 s background wait.
    monkeypatch.setattr(brain, "ANSWER_RESERVE_S",
                        brain.settings.COPILOT_DEADLINE_S - 2.0)
    cid = store.create("T")["id"]
    ctx = {"file_path": __file__, "conversation_id": cid}

    def slow(name, args, ctx_, request_id=None):
        _time.sleep(5.0)
        return evidence.result({"kpi": 1.0}, [])

    ask([[_chunk(tool_calls=[_tc(0, "t1", "read_file", "{}")])],
         [_chunk(content="Still going.")]], dispatch=slow, ctx=ctx)
    assert brain.background_tasks(cid), "nothing was left running — test is vacuous"

    started = _time.monotonic()
    ask([[_chunk(content="Answering now.")]], ctx=ctx,
        dispatch=lambda *a, **k: evidence.result({}, []))
    waited = _time.monotonic() - started

    assert waited < 2.0, (
        f"the turn spent {waited:.1f}s waiting for the previous turn's work out "
        "of a 2s tool budget — BRAIN_BACKGROUND_WAIT_S is spent after "
        "hard_deadline is set and must be bounded by what the turn has left")


# ── the stream must never go silent (2026-08-24) ─────────────────────────────

def test_a_long_tool_call_emits_a_heartbeat_instead_of_silence(monkeypatch):
    """A proxy cannot tell a silent stream from a dead one, and every request
    reaches this platform through two of them (Caddy, oauth2-proxy): a response
    that stops producing bytes for longer than their timeout is severed. The loop
    used to block on one
    `fut.result(budget)` from `tool_call` to `tool_result`, and the expensive
    tools are advertised at 35-60 s with a graph compile measured at 88 s and a
    195 s call on record — so the proxy would sever exactly the turns this
    platform exists to produce."""
    import inspect

    from app import brain

    src = inspect.getsource(brain)
    # The wait is sliced, not single-shot…
    assert "TOOL_HEARTBEAT_S" in src
    assert "min(TOOL_HEARTBEAT_S, budget - waited)" in src
    # …and something is emitted between the slices.
    assert 'yield events.status(\n                            "working"' in src or \
           'events.status(\n                            "working", f"{name}' in src
    # A silence shorter than any proxy's patience.
    assert brain.TOOL_HEARTBEAT_S <= 60.0


def test_the_heartbeat_interval_is_configurable_and_sane():
    from app.settings import settings
    assert 1.0 <= settings.BRAIN_TOOL_HEARTBEAT_S <= 120.0


# ── D2 (2026-08-30): the two citation markers were inverted ───────────────────
#
# Measured before these tests existed, against the real scrub:
#
#   'Load is 31.5 [ref aaaaaaaaaaa].'  -> unchanged   unknown=set()
#   'Load is 31.5 [d1234567890].'      -> unchanged   carried_used={'d1234567890'}
#
# A FABRICATED citation reached the reader as ordinary prose — the client fails
# all four of its branches on a wrapped bracket and returns it verbatim — while
# the accessible "[?] Unverified citation" span fired on carried refs, which are
# real. A marker that says a citation is unverified is a safety control; one that
# fires on the wrong things teaches the reader to ignore it.


def test_a_fabricated_id_wrapped_in_the_models_own_syntax_is_still_marked():
    """`_CITATION_RE` requires the bracket to hold the id and nothing else, so
    every wrapper the model invents escaped the scrub. The system prompt's own
    "no quotes, no tags, no label, no word 'ref'" is the record that it invents
    them; 6 of 341 citation-bearing brackets in the recorded transcripts do."""
    real = evidence.cell_ref("Heating!O21", label="Heating demand", value=80.99)
    ledger = {real.ref_id: real.to_dict()}

    for wrapped in (f"[ref {'a' * 11}]",
                    f"[{'a' * 11}, {'b' * 11}]",
                    f"[{'a' * 11} / value at Heating!O21]"):
        s = brain._CitationScrub(dict(ledger))
        out = s.feed(f"The load is 31.5 W/m2 {wrapped}.") + s.flush()
        assert out == "The load is 31.5 W/m2 [?].", f"{wrapped} reached the reader as prose"
        assert s.unknown, f"{wrapped} was not counted as unresolved"

    # A bracket carrying a fabrication is rewritten WHOLE, even when a real id
    # sits beside it: `[c..., ?]` renders as one clean chip with the `?` dropped,
    # i.e. the fabrication erased rather than shown.
    s = brain._CitationScrub(dict(ledger))
    assert s.feed(f"[{real.ref_id}, {'a' * 11}]") + s.flush() == "[?]"
    assert s.unknown == {"a" * 11}


def test_a_real_id_is_never_read_out_of_a_longer_run():
    """The client resolves an id by UNANCHORED substring, so `[ref c9f3a1b2c7dd]`
    — a real id with one extra hex character — rendered as a VERIFIED chip for a
    source the model never named. False verification is worse than a missing
    marker, and the ledger lives here, so it is caught here."""
    real = evidence.cell_ref("Heating!O21", label="Heating demand", value=80.99)
    ledger = {real.ref_id: real.to_dict()}
    for near in (f"[ref {real.ref_id}d]",
                 f"[{real.ref_id}0 of Heating]",
                 f"[see {real.ref_id}1 below]"):
        s = brain._CitationScrub(dict(ledger))
        assert s.feed(near) + s.flush() == "[?]", f"{near} passed as a verified citation"
        assert s.unknown and real.ref_id not in s.unknown


def test_a_wrapped_fabrication_is_counted_where_it_can_be_watched(ask):
    """The half of the fix that is not on screen. `usage.unresolved_citations` is
    what makes a fabricated citation watchable in `GET /ops/turns` instead of
    something you rediscover by reading answers — and a wrapped one used to be
    invisible to it, because the scrub never saw the bracket at all. A failure
    nobody can count is not a failure anybody will fix."""
    _, ev = ask([[_chunk(content=f"The wall U-value is 0.10 W/(m2K) [ref {'a' * 11}].")]])

    assert "[?]" not in _text_of(ev)
    assert "0.10" not in _text_of(ev)
    assert ev[-1]["usage"]["answer_publication_blocked"] is True
    assert ev[-1]["usage"]["unresolved_citations"] == 1, \
        "a wrapped fabrication left no trace in the turn's own account of itself"


def test_a_genuine_citation_the_model_wrapped_is_left_alone():
    """The rule marks fabrications, not wrappers. An id that resolves passes
    through inside whatever syntax the model put around it."""
    real = evidence.cell_ref("Heating!O21", label="Heating demand", value=80.99)
    ledger = {real.ref_id: real.to_dict()}
    for wrapped in (f"[ref {real.ref_id}]", f"[ref: {real.ref_id}]",
                    f'[ref="{real.ref_id}"]', f"[{real.ref_id} / Heating!O21]"):
        s = brain._CitationScrub(dict(ledger))
        assert s.feed(f"31.5 W/m2 {wrapped}.") + s.flush() == f"31.5 W/m2 {wrapped}."
        assert s.unknown == set()


def test_ordinary_prose_in_brackets_is_not_a_citation():
    """The false-positive floor, measured rather than hoped for. Against the real
    BODYE corpus — 17,735,002 characters, `data/knowledge/chunks.jsonl` — the
    citation band now marks NOTHING: the 18 brackets the old pattern rewrote were
    `[m7]`x5, `[m2]`x3, `[ea]`x3, `[mf]`, `[sa]`, `[m4]`, `[oa]`, `[aa]`, `[x2]`,
    `[pe]` — every one exactly two characters, every one a unit or an OCR
    fragment, not one a citation. `[Table 2]` and `[fig 3]` never matched."""
    for prose in ("See [Table 2] and [fig 3].", "Value [c] alone.",
                  "Rows [4 and 5] of [the schedule].", "[see the appendix] for detail."):
        s = brain._CitationScrub({})
        assert s.feed(prose) + s.flush() == prose, prose
        assert s.unknown == set()

    # AND THE CASE THIS TEST WAS NAMED FOR, which it used to assert the opposite of.
    #
    # This block pinned `[id]`, `[ea]` and `[decade]` as brackets that DO become
    # `[?]` — in a test called "ordinary prose in brackets is not a citation". The
    # name and the assertion said opposite things, and the assertion won for as
    # long as `[?]` was invisible: it rendered as bare unmarked text, so nobody
    # saw the platform rewriting `[id]` in 136 places of its own markdown and
    # `[m7]`/`[ea]`/`[sa]` 18 times across the 16 M-character BODYE corpus.
    #
    # The moment the client made `[?]` a red badge reading "the model named a
    # source that does not exist", every one of those became an accusation
    # against the product's own prose. `_CITATION_RE` now carries an 8-15 band,
    # so they are prose again — which is what this test's name always said.
    for prose in ("The [id] column.", "Row [ea] of the sheet.", "See [decade].",
                  "Treated floor area [m2].", "The [n50] value.", "[cafe] in the town."):
        s = brain._CitationScrub({})
        assert s.feed(prose) + s.flush() == prose, prose
        assert s.unknown == set(), prose

    # …and a near-miss id is STILL caught, which is why the band is 8-15 rather
    # than exactly 11: an id the model typed one character wrong is a fabrication,
    # not prose, and must not reach the reader looking like either.
    for fabricated in ("Load is 31.5 [aaaaaaaaaaa].", "PER is 119.4 [c9f3a1b2c7].",
                       "TFA is 88.7 [c9f3a1b2c7dd]."):
        s = brain._CitationScrub({})
        assert "[?]" in s.feed(fabricated) + s.flush(), fabricated


def test_a_bracket_too_long_to_be_a_citation_is_left_whole():
    """The blast-radius control. Two OCR'd BODYE course slides in the corpus carry
    an unclosed `[`, so `feed` holds everything after it and `flush` closes it:
    the "bracket" became 817 and 1,141 characters of scanned-slide text, and the
    OCR inside had produced `eeeeeeeeeee` — eleven characters over the hex
    alphabet, indistinguishable from a ref_id. Uncapped, each whole passage
    collapsed to `[?]`. That is the false positive that matters: not a wrong
    marker on a citation, but a paragraph of real text destroyed by one."""
    ocr = "[4 73 1 SS = 1 North | " + "x" * 800 + " eeeeeeeeeee eee eee ."
    s = brain._CitationScrub({})
    out = s.feed(ocr) + s.flush()
    assert out == ocr, "a paragraph was swallowed by one marker"
    assert s.unknown == set()
    assert not out.endswith("]"), "a closing bracket the model never wrote was invented"

    # The cap is above every genuine wrapped citation measured (longest: 63 chars).
    real = evidence.cell_ref("Heating!O21", label="Heating demand", value=80.99)
    long_real = f"[{real.ref_id} shows Windows value 5004 kWh/a, area 41.6, U 1.401]"
    assert len(long_real) == 64
    s2 = brain._CitationScrub({})
    assert s2.feed(long_real) + s2.flush() == "[?]"


def test_a_wrapped_fabrication_cannot_escape_by_never_closing():
    """`flush` runs the held text through the same resolver, so a citation cut
    mid-bracket is checked like any other. What it must NOT do is invent a
    closing bracket for text that is not a citation."""
    s = brain._CitationScrub({})
    assert s.feed(f"31.5 [ref {'a' * 11}") == "31.5 "
    assert s.flush() == "[?]"
    assert s.unknown == {"a" * 11}

    # Unchanged: a known bare id that never closed is closed and kept...
    real = evidence.cell_ref("Heating!O21", label="Heating demand", value=80.99)
    s2 = brain._CitationScrub({real.ref_id: real.to_dict()})
    s2.feed(f"31.5 [{real.ref_id}")
    assert s2.flush() == f"[{real.ref_id}]"
    # ...and prose that never closed comes back exactly as it went in.
    s3 = brain._CitationScrub({})
    s3.feed("see [Table 2")
    assert s3.flush() == "[Table 2"


def test_a_carried_ref_is_announced_when_the_answer_cites_it(ask):
    """Marker (b), inverted. A carried ref is a REAL id the backend accepts and no
    `evidence` event ever announced, so the client's ledger did not hold it while
    the answer streamed: the whole answering phase of every follow-up question
    rendered its citations as "[?] Unverified citation" until `done` arrived.

    Announced ON USE, the set is identical by construction to the `cited_carried`
    that `done` already ships — tag included — so no new claim is made and `done`'s
    replace is a no-op for these rows. Only the moment the chip appears changes."""
    ref = evidence.cell_ref("Verification!I36", label="Heating demand", value=81.0,
                            unit="kWh/(m2a)")
    ask([[_chunk(tool_calls=[_tc(0, "t1", "read_file", "{}")])],
         [_chunk(content=f"81 [{ref.ref_id}].")]],
        dispatch=lambda *a, **k: evidence.result({"heating": 81.0}, [ref]))

    _, ev = ask([[_chunk(content=f"As established, 81 kWh/(m2a) [{ref.ref_id}].")]],
                history=[{"role": "user", "content": "what is the heating demand?"},
                         {"role": "assistant", "content": f"81 [{ref.ref_id}]."},
                         {"role": "user", "content": "and how far over the limit?"}])

    announced = [r for e in ev if e["type"] == "evidence" for r in e["refs"]]
    assert [r["ref_id"] for r in announced] == [ref.ref_id], \
        "the carried ref the answer cited was never announced to the client"
    assert announced[0]["carried"] is True
    assert announced[0]["value"] == 81.0

    # It reaches the client BEFORE the sentence that cites it — announcing after
    # would leave exactly the "Unverified citation" flash this closes.
    order = _types(ev)
    assert order.index("evidence") < order.index("text")

    # And the announcement is the same set `done` ships, so nothing appears and
    # then vanishes when the client replaces its ledger.
    assert [r["ref_id"] for r in ev[-1]["ledger"]] == [ref.ref_id]
    assert ev[-1]["usage"]["carried_citations"] == 1


def test_a_carried_ref_the_answer_never_cites_is_never_announced(ask):
    """The reason it is announced on USE and not at turn start: announcing the
    whole carry up front would put chips and Evidence rows on screen that `done`
    then replaces away, and would assert citability for refs the turn never
    touched. Nothing invalidates a carried ref when the workbook changes — there
    is no caller of `forget_conversation` outside these tests — so the carry is
    exactly the wrong thing to advertise wholesale."""
    ref = evidence.cell_ref("Verification!I36", label="Heating demand", value=81.0)
    ask([[_chunk(tool_calls=[_tc(0, "t1", "read_file", "{}")])],
         [_chunk(content=f"81 [{ref.ref_id}].")]],
        dispatch=lambda *a, **k: evidence.result({"heating": 81.0}, [ref]))

    _, ev = ask([[_chunk(content="The Passive House limit is 15 kWh/(m2a).")]])

    assert ev[-1]["usage"]["carried_available"] == 1
    assert "evidence" not in _types(ev), "a ref the answer never cited was advertised"
    assert ev[-1]["ledger"] == []


def test_a_carried_ref_is_announced_once_however_often_it_is_cited(ask):
    """`events.evidence` is a DELTA — see its docstring. Every producer emits only
    what the ledger did not already hold, and the client MERGES on that promise; a
    ref restated by a later event would be a second row for one source."""
    ref = evidence.cell_ref("Verification!I36", label="Heating demand", value=81.0)
    ask([[_chunk(tool_calls=[_tc(0, "t1", "read_file", "{}")])],
         [_chunk(content=f"81 [{ref.ref_id}].")]],
        dispatch=lambda *a, **k: evidence.result({"heating": 81.0}, [ref]))

    _, ev = ask([[_chunk(content=f"It is 81 [{ref.ref_id}], "),
                  _chunk(content=f"still 81 [{ref.ref_id}], "),
                  _chunk(content=f"and 81 [{ref.ref_id}].")]])

    announced = [r["ref_id"] for e in ev if e["type"] == "evidence" for r in e["refs"]]
    assert announced == [ref.ref_id], f"announced {len(announced)} times, not once"


def test_the_evidence_event_is_a_delta_and_never_restates_the_ledger(ask):
    """The contract `events.evidence`'s docstring used to get backwards, and the
    one the client's merge depends on. Two tools returning the SAME ref publish it
    once: an event carries what the turn's ledger did not already hold, never the
    accumulated set."""
    ref = evidence.cell_ref("Verification!I36", label="Heating demand", value=15.2)
    other = evidence.passage_ref("PHPP manual", label="Criteria", section="3.1")
    _, ev = ask([[_chunk(tool_calls=[_tc(0, "t1", "read_file", "{}"),
                                     _tc(1, "t2", "search_knowledge", "{}")])],
                 [_chunk(content="done")]],
                dispatch=lambda name, *a, **k: evidence.result(
                    {"a": 1}, [ref] if name == "read_file" else [ref, other]))

    batches = [[r["ref_id"] for r in e["refs"]] for e in ev if e["type"] == "evidence"]
    assert batches == [[ref.ref_id], [other.ref_id]], (
        "an evidence event restated a ref an earlier event had already published; "
        "the client merges on the promise that it never does")
    assert len(ev[-1]["ledger"]) == 2

# ── the containment nobody was asserting ──────────────────────────────────────


def test_the_backend_bracket_window_contains_the_clients():
    """The scrub must see every bracket the client will split on. Nothing checked.

    THE HOLE THIS CLOSES, measured by review. The two windows were:

        backend  _BRACKET_RE   \\[[^\\[\\]\\n]{0,118}\\]   inner 0-118, no newline, no `[`
        client   split          \\[[^\\]]{1,120}\\]         inner 1-120, newline OK, `[` OK

    Everything in that gap reached the client unscrubbed, and the client's
    embedded resolver then pulled a real id out of the middle of it. Four shapes
    reached the reader as a VERIFIED chip with the fabrication erased::

        [aaaaaaaaaaa,\\nc9f3a1b2c7d]     -> chip "Heating!O21"
        [aaaaaaaaaaa[c9f3a1b2c7d]       -> chip "Heating!O21"
        <119- and 120-character forms>  -> chip "Heating!O21"

    **False verification is strictly worse than a missing marker.**

    And the reason it survived is worth more than the fix: TWO SUITES EACH PINNED
    ONE HALF. ``test_a_bracket_too_long_to_be_a_citation_is_left_whole`` pinned
    the backend at 118 as desirable; ``citation-parse.test.tsx`` pinned the
    client at 120. Both green, and together they described a two-character hole
    that neither could see. A property that lives in the RELATIONSHIP between two
    constants cannot be gated by two tests that each know one of them.

    So this test reads the client's regex out of the frontend source rather than
    restating it — the same discipline ``test_wiring_invariants.py`` already uses
    for the lane union and ``LANE_META``. If the frontend widens, this goes red
    here.
    """
    from app import brain

    web_src = Path(__file__).resolve().parents[2] / "web" / "src"
    client_src = (web_src / "components" / "conversation" / "citation-parse.tsx").read_text(
        encoding="utf-8")

    # Read the client's own bracket-split bound out of its source rather than
    # restating it -- the discipline `test_wiring_invariants.py` already uses for
    # the lane union. A restated constant is exactly how the two halves drifted
    # apart in the first place.
    #
    # Located by CONTENT (the line that splits `raw`), then the `{1,N}` bound is
    # taken from it. A regex matching the client's regex character for character
    # would be a third place the same shape is written down, which is the defect.
    split_line = next((ln for ln in client_src.splitlines()
                       if "raw.split(" in ln), None)
    assert split_line, ("citation-parse.tsx no longer splits `raw` on a bracket -- "
                        "UPDATE this test, do not delete it: it is the only thing "
                        "asserting the backend window contains the client's")
    m = re.search(r"\{1,(\d+)\}", split_line)
    assert m, f"no length bound in the client's bracket split: {split_line.strip()}"
    client_max = int(m.group(1))

    # The backend window, read off the compiled pattern rather than restated.
    backend_max = int(re.search(r"\{0,(\d+)\}", brain._BRACKET_RE.pattern).group(1))

    assert backend_max >= client_max, (
        f"backend bracket window ({backend_max}) is NARROWER than the client's "
        f"({client_max}); brackets in the gap reach the reader unscrubbed and the "
        f"client resolves an id out of the middle of them")

    # …and the character classes, which is the half a bound comparison misses.
    for name, probe in (
            ("newline", "[aaaaaaaaaaa,\nc9f3a1b2c7d]"),
            ("open bracket", "[aaaaaaaaaaa[c9f3a1b2c7d]"),
            ("at the client's ceiling", "[" + "a" * client_max + "]"),
    ):
        assert brain._BRACKET_RE.search(probe), (
            f"the backend window does not see a bracket containing a {name}; the "
            f"client splits on it, so a fabrication inside one reaches the reader")


def test_a_unit_in_brackets_is_not_accused_of_being_a_fabricated_citation():
    """`[m2]` and `[n50]` are units. The scrub used to call them fabrications.

    `_CITATION_RE` had no length floor, so every bracketed lowercase hex-ish token
    was a "citation" and was rewritten to `[?]`. That was invisible while `[?]`
    rendered as bare text; the moment the client made it a red badge with
    `aria-label="Fabricated citation"`, the platform began telling a screen-reader
    user that its own units were invented — over *square metres*, and over `n50`,
    the airtightness metric this product exists to certify. Each also counted into
    `unresolved_citations`, the integrity figure `/ops/turns` publishes.

    Measured before the band was chosen: the old pattern fires 18 times across the
    17,735,002-character BODYE corpus and all 18 are units or OCR fragments, every
    one exactly two characters. 20,000 ids minted through the real factories are
    length 11 without exception.
    """
    from app import brain

    for unit in ("[m2]", "[n50]", "[ea]", "[m7]", "[x2]", "[decade]", "[cafe]",
                 "[deadbeef]", "[facade]", "[defaced]", "[accede]"):
        assert not brain._CITATION_RE.search(unit), f"{unit} is not a citation"

    for ident in ("[c9f3a1b2c7d]", "[d1234567890]", "[p0fb3a8a586]", "[r90169dff38]"):
        assert brain._CITATION_RE.search(ident), f"{ident} is a real id shape"

    # …and a near-miss is still caught, which is why the band is 8-15 and not
    # exactly 11: an id the model typed wrong is a fabrication, not prose.
    for near in ("[c9f3a1b2c7]", "[c9f3a1b2c7dd]", "[aaaaaaaaaaa]"):
        assert brain._CITATION_RE.search(near), f"{near} must still be caught"
