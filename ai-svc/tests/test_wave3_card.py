"""Wave 3 / U3b — the loop hands the card to the event.

One unit: ``brain._card_or_none`` calls ``tool_spec.presentation_meta_for`` on the
top-level tool result, and its ``card`` reaches ``events.tool_result``. Everything
below measures that, and the four things it must NOT have changed.

**Two vocabularies called ``card``, kept apart on purpose.** ``turn_events.card``
is a free-text column that has shipped since Wave 0 and holds a clipped refusal, a
clipped summary, the turn's ``answer_source`` or a compaction line
(``brain.py``'s five ``tlog.emit(... card=…)`` sites). The WIRE ``card`` is one of
``events.CARD_KINDS``. The frozen contract for this wave is that the first keeps
its meaning and gains no column, so ``test_the_five_free_text_card_sites_are_
untouched`` reads the source and pins both populations at once — the one thing a
behavioural test cannot see is a rename that keeps every test green while quietly
changing what a persisted row means.

**The harness is COPIED from ``tests/test_wave0_brain.py`` rather than imported**,
which is what that module did from ``tests/test_brain.py`` before it. Importing
another module's autouse fixtures would make what this module measures a function
of a file this unit does not write; sixty lines of scripted LLM is the cheaper
half of that trade.
"""
from __future__ import annotations

import asyncio
import dataclasses
import inspect
import logging
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app import brain, events, evidence, tool_spec
from app.settings import settings

BRAIN_SRC = Path(brain.__file__).read_text(encoding="utf-8")


# ── scripted fake LLM (same shape as tests/test_wave0_brain.py) ───────────────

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

    def __init__(self, rounds: list[list]):
        self.rounds = rounds
        self.calls: list[dict] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    async def _create(self, **kwargs):
        self.calls.append({**kwargs,
                           "messages": [{**m} for m in kwargs.get("messages") or []]})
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
    """A private conversation store — the real one is single-writer and live."""
    from app import conversations as cv

    monkeypatch.setattr(settings, "DB_PATH", str(tmp_path / "wave3.sqlite3"))
    previous, cv._conn = cv._conn, None
    cv.init_db()
    yield cv
    if cv._conn is not None:
        cv._conn.close()
    cv._conn = previous


@pytest.fixture(autouse=True)
def _clean_carry():
    """The conversation carry is process-global; no test may inherit another's."""
    brain.forget_conversation()
    yield
    brain.forget_conversation()


@pytest.fixture
def ask(monkeypatch):
    """Install a scripted LLM and return a caller for one turn."""
    default_ctx = {"file_path": __file__, "conversation_id": "c1"}

    def _install(rounds, *, dispatch=None, ctx=default_ctx, history=None):
        llm = FakeLLM(rounds)
        monkeypatch.setattr(brain, "_client", lambda provider: llm)
        if dispatch is not None:
            monkeypatch.setattr(brain.toolkit, "dispatch", dispatch)
        ev = _run(history or [{"role": "user", "content": "what is the heating demand?"}],
                  ctx)
        return llm, ev
    return _install


def _first(ev, type_):
    return next(e for e in ev if e["type"] == type_)


def _all(ev, type_):
    return [e for e in ev if e["type"] == type_]


#: One well-formed round: the model calls ``name``, then answers.
def _script(name: str, args: str = "{}"):
    return [[_chunk(tool_calls=[_tc(0, "t1", name, args)])],
            [_chunk(content="Heating demand is 15.2 kWh/(m2a).")]]


def _ok(data: Any = None):
    ref = evidence.cell_ref("Verification!I36", label="Heating demand", value=15.2)
    return lambda *a, **k: evidence.result(data if data is not None else {"kpi": 15.2},
                                           [ref])


@pytest.fixture
def declaring() -> dict[str, str]:
    """``{tool: card}`` for every spec that declares a ``presentation_meta``.

    DERIVED, not typed: which tool owns which view is five other units' decision
    and this one must not become the place they are re-litigated. Measured on this
    tree 2026-08-31 — 5 of 27, listed in the assertion below so that a set which
    silently empties is a failure and not a green run over nothing.
    """
    tool_spec.load_specs()
    specs = tool_spec.specs()
    out = {n: tool_spec.presentation_meta_for(s, {}, {}).get("card")
           for n, s in sorted(specs.items()) if s.presentation_meta is not None}
    assert out, ("no registered spec declares a presentation_meta — every test in "
                 "this module would pass while measuring nothing")
    return out


@pytest.fixture
def declared(monkeypatch):
    """Point ``tool_spec.get(name)`` at a variant of a REAL spec whose declaration
    is ``fn``. Returns the variant.

    ``ToolSpec`` is a **frozen** dataclass, so
    ``monkeypatch.setattr(spec, "presentation_meta", …)`` raises
    ``FrozenInstanceError`` — measured, and it is a property worth having rather
    than an obstacle: a registered contract cannot be edited in place by anything,
    a test included. The variant is therefore built with ``dataclasses.replace``,
    which re-runs ``__post_init__`` — so a declaration that is not callable is
    refused here exactly as it would be at registration — and the lookup is
    redirected for the one name under test.
    """
    def _install(name: str, fn):
        tool_spec.load_specs()
        variant = dataclasses.replace(tool_spec.get(name), presentation_meta=fn)
        real_get = tool_spec.get
        monkeypatch.setattr(brain.tool_spec, "get",
                            lambda n: variant if n == name else real_get(n))
        return variant
    return _install


# ── 1. the helper, in isolation ───────────────────────────────────────────────

def test_a_declaring_spec_yields_the_card_it_declares(declaring):
    """The card comes off the SPEC. Read against the live registry rather than a
    literal, because five other units own those five declarations."""
    res = evidence.result({"kpi": 15.2}, [])
    for name, card in declaring.items():
        assert brain._card_or_none(res, name, {}) == card, name
    # …and the eight pinned as LITERALS, because the loop above reads its expected
    # value through the same `presentation_meta_for` the helper does and would
    # pass just as happily over an empty or a re-keyed registry. A sibling unit
    # that deliberately changes one of these updates this line and says why.
    #
    # THIS LINE WAS FIVE, AND THREE THINGS CHANGED AT ONCE, deliberately:
    #   * `check_compliance` -> `compliance`, once `ComplianceView` existed to
    #     name. The view came first; a card naming a panel nobody can open is a
    #     contract with no other party.
    #   * `evaluate_change` and `sweep_changes` -> `recalc`. They ARE "a measured
    #     before/after from a real recalculation" — the gloss `events.py` gives
    #     that key — and they had no card at all, so the two tools this product
    #     exists to run arrived as truncated JSON.
    #   * `change_plan` -> `plan`, the eighth kind, which is what freed `recalc`.
    #     Its old declaration was a recorded compromise: of the seven kinds then
    #     defined, `recalc` was the only key that could reach `ChangePlanView`.
    #
    # AND IT WAS EIGHT UNTIL 2026-09-01, when three kinds and seven declarations
    # landed together. The seven were the tools whose results reached the reader
    # as a raw-JSON `<pre>` clipped at 200 px:
    #   * five into `cells` — their rows carry byte-identical field sets, so one
    #     view serves all of them. Two earn it outright rather than by family
    #     resemblance, and for the same reason: their PARTIALNESS was invisible.
    #     `get_node_neighbors` emits `reached` and `truncated` as its 5th and 6th
    #     scalars, past both `_summarise`'s four slots and the client's
    #     2,000-character slice; `locate_concept` has no truncation flag at all
    #     and reports the SHOWN count under the name of a found one.
    #   * `search_knowledge` -> `passages`. Brain B's only list surface, and
    #     `licence`/`source` are required on every passage under SOURCES.md, so
    #     the attribution is contractual rather than decorative.
    #   * `audit_file` -> `findings`. Its `verdict` was the last of eleven keys.
    #
    # `read_file` and `explain_number` deliberately did NOT join, and that is the
    # decision most likely to be re-litigated: each already has a purpose-built
    # renderer reached through the SAME executor (`/files/{id}/briefing` IS
    # `_inspect("read_file", …)`), and routing them into an existing card means a
    # shape-branch in a component built for another payload — one that renders
    # "No contributor table for this KPI." over nine measured KPIs when it
    # guesses wrong.
    # `search_design` joined on `run`, the twelfth kind: one exact
    # recalculation is 30-56 s and a search needs six to twelve of them, so it
    # starts a job and returns a handle rather than an answer.
    # `review_certification_submission` joined on `submission`, the thirteenth
    # kind. See `test_the_events_module_still_owns_the_vocabulary` below for why
    # this reverses a cut this file recorded.
    assert declaring == {"audit_file": "findings",
                         "review_certification_submission": "submission",
                         "change_plan": "plan",
                         "check_compliance": "compliance",
                         "evaluate_change": "recalc",
                         "find_cells": "cells",
                         "get_node_neighbors": "cells",
                         "kpi_breakdown": "kpis",
                         "list_component_options": "options",
                         "locate_concept": "cells",
                         "read_result": "text",
                         "search_design": "run",
                         "search_knowledge": "passages",
                         "search_nodes": "cells",
                         "sweep_changes": "recalc",
                         "trace_cell": "cells",
                         "trace_impact": "graph",
                         "web_open": "web",
                         "web_research": "run",
                         # F6, on `run` for the same reason as the two above it: it
                         # returns a job handle, not an answer. A mission ends on its
                         # coverage contract minutes later.
                         "start_research_mission": "run",
                         "web_search": "web",
                         "search_agent_knowledge": "web"}


def test_the_declared_cards_are_all_inside_the_vocabulary(declaring):
    """`events.CARD_KINDS` is the vocabulary; a card outside it is dropped on the
    wire, so a declaration outside it would render `generic` and look like a tool
    that declared nothing at all."""
    assert set(declaring.values()) <= events.CARD_KINDS, (
        f"{sorted(set(declaring.values()) - events.CARD_KINDS)} is outside "
        f"{sorted(events.CARD_KINDS)}")


def test_a_tool_that_declares_nothing_yields_none(declaring):
    """13 of the 34 today, down from 19. ``None`` — not ``"generic"``: naming the fallback here
    would put the client's default in two places, and the wire's own rule is that
    an absent key MEANS generic."""
    res = evidence.result({"kpi": 15.2}, [])
    silent = sorted(set(tool_spec.specs()) - set(declaring))
    # 22 declaring since F6: `start_research_mission` declares `card: "run"`, the same
    # as the two other tools that return a job handle rather than an answer.
    assert (len(declaring), len(silent), len(tool_spec.specs())) == (22, 13, 35), (
        "measured 2026-09-01. If this split moved, re-measure the figures quoted "
        "in `brain._card_or_none`'s docstring, in the loop's call-site comment "
        "and in this module — all three cite it as the reason the ABSENT card is "
        "the common path and the client's `generic` fallback the tested one")
    for name in silent:
        assert brain._card_or_none(res, name, {}) is None, name


def test_a_failed_result_is_never_asked_for_a_card(declaring, monkeypatch):
    """A card names the view for a payload, and a failure has none. Proven by
    counting the calls, not by reading the answer: `events.tool_result` would drop
    the card anyway, so an assertion on the return value alone cannot tell "never
    asked" from "asked and discarded"."""
    asked: list[str] = []
    real = tool_spec.presentation_meta_for
    monkeypatch.setattr(brain.tool_spec, "presentation_meta_for",
                        lambda spec, a, v: (asked.append(spec.name), real(spec, a, v))[1])
    assert brain._card_or_none(evidence.error("nope"), "kpi_breakdown", {}) is None
    assert asked == []
    # The control: the same tool, a successful result, IS asked.
    assert brain._card_or_none(evidence.result({}, []), "kpi_breakdown", {}) == "kpis"
    assert asked == ["kpi_breakdown"]


def test_args_none_is_the_same_rule_render_and_continuation_hold():
    """``presentation_meta`` is typed ``(args, value)``. A caller that does not
    know what the model asked has nothing faithful to declare — the rule
    `_render_or_none` and `_continuation_or_none` already state in their own
    docstrings, held here in the same words."""
    res = evidence.result({"kpi": 15.2}, [])
    assert brain._card_or_none(res, "kpi_breakdown", None) is None
    assert brain._card_or_none(res, "kpi_breakdown", {}) == "kpis"


@pytest.mark.parametrize("res", [None, "a string", 42, [], ("kpi", 15.2)])
def test_a_result_that_is_not_an_envelope_yields_none(res):
    """The loop always passes a dict, so this is the guard's dead branch — pinned
    because `_render_or_none` holds the identical one and a helper on the answer
    path may not raise on a shape it was not expecting."""
    assert brain._card_or_none(res, "kpi_breakdown", {}) is None


def test_an_unregistered_tool_yields_none():
    """The gap, not an error — the same answer `toolkit._spec_for` gives."""
    assert brain._card_or_none(evidence.result({}, []), "no_such_tool", {}) is None


def test_a_raising_declaration_costs_a_log_line_and_nothing_else(caplog, declared):
    """An instrument may not break its subject. ``presentation_meta_for`` swallows
    and logs; the result is delivered with no card at all."""
    def _boom(args, value):
        raise RuntimeError("the declaration is broken")

    declared("kpi_breakdown", _boom)
    with caplog.at_level(logging.ERROR):
        assert brain._card_or_none(evidence.result({"kpi": 15.2}, []),
                                   "kpi_breakdown", {}) is None
    assert any("presentation_meta raised" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("meta", ["not a dict", None, 7, ["card", "kpis"]])
def test_a_declaration_that_returns_a_non_dict_yields_none(meta, declared):
    declared("kpi_breakdown", lambda a, v: meta)
    assert brain._card_or_none(evidence.result({}, []), "kpi_breakdown", {}) is None


def test_a_meta_with_no_card_key_yields_none(declared):
    """``presentation_meta`` returns a dict, not a card. A future second key must
    not be mistaken for one."""
    declared("kpi_breakdown", lambda a, v: {"colour": "red"})
    assert brain._card_or_none(evidence.result({}, []), "kpi_breakdown", {}) is None


def test_a_registered_spec_cannot_be_edited_in_place():
    """The reason the fixture above exists, pinned rather than left in a comment:
    a contract that a caller could rewrite is not a contract."""
    tool_spec.load_specs()
    with pytest.raises(dataclasses.FrozenInstanceError):
        tool_spec.get("kpi_breakdown").presentation_meta = lambda a, v: {"card": "x"}


def test_a_broken_spec_package_costs_the_card_and_not_the_result(caplog, monkeypatch):
    """A package that will not import is red in the fast suite by its own design.
    It must not take a live tool result down with it."""
    def _explode():
        raise ImportError("app.tool_specs is broken")

    monkeypatch.setattr(brain.tool_spec, "load_specs", _explode)
    with caplog.at_level(logging.ERROR):
        assert brain._card_or_none(evidence.result({"kpi": 15.2}, []),
                                   "kpi_breakdown", {}) is None
    assert any("presentation card" in r.getMessage() for r in caplog.records)


def test_the_card_is_computed_over_the_payload_the_client_receives(declared):
    """``res["data"]``, and not the value the render sees.

    `_tool_message` strips `VIEW_ONLY_KEYS` and frames quoted text BEFORE
    rendering, so the render's value and the event's `data` are two different
    objects. A card computed over the render's copy would be a key for a payload
    nobody is sent, and both arguments are pinned: the declaration also sees the
    arguments the call ran with."""
    seen: list[tuple] = []
    declared("kpi_breakdown", lambda a, v: (seen.append((a, v)), {"card": "kpis"})[1])
    assert brain.VIEW_ONLY_KEYS, "nothing is view-only, so this proves nothing"
    payload = {"kpi": 15.2, **{k: "dropped" for k in brain.VIEW_ONLY_KEYS}}
    res = evidence.result(payload, [])
    assert brain._card_or_none(res, "kpi_breakdown", {"x": 1}) == "kpis"
    assert seen == [({"x": 1}, payload)], "the declaration saw something else"
    assert set(brain.VIEW_ONLY_KEYS) <= set(seen[0][1]), (
        "the view-only keys had been stripped, so this was the render's copy")


def test_the_helper_never_validates_the_card_and_the_wire_always_does(declared,
                                                                     caplog):
    """Two layers, and the split is the point: a card outside the seven travels
    out of the helper so that `events.tool_result`'s warning can NAME THE TOOL,
    and is dropped there so it never reaches a client. Validating in both places
    would put the vocabulary in two files and swallow that line."""
    declared("kpi_breakdown", lambda a, v: {"card": "sankey"})
    card = brain._card_or_none(evidence.result({}, []), "kpi_breakdown", {})
    assert card == "sankey", "the helper passed judgement it does not own"
    with caplog.at_level(logging.WARNING):
        ev = events.tool_result("t1", "kpi_breakdown", ok=True, data={}, card=card)
    assert "card" not in ev
    assert any("kpi_breakdown" in r.getMessage() and "sankey" in r.getMessage()
               for r in caplog.records)


# ── 2. the loop, end to end ───────────────────────────────────────────────────

def test_the_loop_puts_the_declared_card_on_the_wire(ask, declaring):
    """The unit. Every declaring spec, driven through `stream_reply` — not
    `_card_or_none` called by hand, which would pass just as well if the loop had
    never been wired at all."""
    for name, card in declaring.items():
        _, ev = ask(_script(name), dispatch=_ok())
        result = _first(ev, "tool_result")
        assert result["name"] == name and result["ok"] is True
        assert result["card"] == card, name


def test_a_tool_with_no_declaration_emits_no_card_key_at_all(ask):
    """Absent, not ``null``. A ``"card": null`` on the wire is a THIRD state the
    client would have to distinguish from "declared nothing", and an old server
    sends neither — which is what makes the fallback free."""
    _, ev = ask(_script("read_file", '{"file_path": "x"}'), dispatch=_ok())
    result = _first(ev, "tool_result")
    assert result["ok"] is True and result["name"] == "read_file"
    assert "card" not in result


def test_a_refused_call_carries_no_card(ask):
    """Refused before dispatch — `ms` is ~0 and there is no payload, so there is
    nothing for a card to name. The refusal path emits its own `tool_result` and
    that call site is deliberately unchanged."""
    _, ev = ask([[_chunk(tool_calls=[_tc(0, "t1", "kpi_breakdown", "{not json")])],
                 [_chunk(content="I could not read that call.")]],
                dispatch=_ok())
    result = _first(ev, "tool_result")
    assert result["ok"] is False and "card" not in result
    assert _first(ev, "done")["usage"]["refused_calls"] == 1


def test_a_failing_tool_carries_no_card(ask):
    """A declaring tool that fails. `data` is scrubbed, so a card would point a
    client at an empty recalc panel where an error belongs."""
    _, ev = ask(_script("kpi_breakdown"),
                dispatch=lambda *a, **k: evidence.error("the workbook has no such KPI"))
    result = _first(ev, "tool_result")
    assert result["ok"] is False and result["data"] is None
    assert "card" not in result


#: The five values that differ between two identical turns for reasons that are
#: not behaviour: the two event timestamps (`tool_call`/`tool_result`), and — in
#: the `done` event's request header — the turn's own id and the two wall-clock
#: instants derived from it. Everything else is compared: the whole `usage`
#: block (every counter, every token estimate, `answer_source`, the carry), the
#: ledger, the lanes, the disclaimer, and the rest of the header (both model
#: names, the reasoning effort, the tools hash).
_CLOCK_AND_IDENTITY = ("t", "ms", "turn_id", "started_at", "deadline_at")


def _volatile(ev: list[dict]) -> list[dict]:
    def _strip(d):
        return {k: (_strip(v) if isinstance(v, dict) else v)
                for k, v in d.items() if k not in _CLOCK_AND_IDENTITY}
    return [_strip(e) for e in ev]


def test_a_raising_declaration_changes_nothing_on_the_wire(ask, declared):
    """The strongest form of "an instrument may not break its subject": the whole
    event stream of a turn whose declaration explodes is compared, key for key,
    against the same turn with the declaration removed.

    **The two turns are given different conversations and the carry is cleared
    between them**, and that is not tidiness. Run as `c1` twice, the second turn
    inherits the first's ledger and the streams differ by
    ``carried_available: 1 vs 0`` and 80 tokens of prompt pressure — measured
    here while writing it. Dropping those three keys from the comparison would
    have hidden a real difference behind a rule written to excuse an artefact of
    the harness; separating the conversations makes them genuinely equal.
    """
    declared("kpi_breakdown", None)
    _, without = ask(_script("kpi_breakdown"), dispatch=_ok(),
                     ctx={"file_path": __file__, "conversation_id": "no-card"})

    def _boom(args, value):
        raise RuntimeError("the declaration is broken")

    brain.forget_conversation()
    declared("kpi_breakdown", _boom)
    _, raising = ask(_script("kpi_breakdown"), dispatch=_ok(),
                     ctx={"file_path": __file__, "conversation_id": "raising"})

    assert _volatile(without) == _volatile(raising)
    assert "card" not in _first(raising, "tool_result")
    # …and the comparison above is not vacuous: the stream it compared carries the
    # answer, the evidence and the turn's own account of itself.
    assert "".join(e["text"] for e in _all(raising, "text")).startswith("Heating")
    assert _first(raising, "done")["usage"]["tool_calls"] == 1
    assert _first(raising, "done")["usage"]["tool_failures"] == 0


def test_the_card_rides_beside_the_timing_fields_and_replaces_none_of_them(ask):
    """Wave 0 put `round`/`t`/`ms` on this event and the census found them thrown
    away in TypeScript, not missing on the wire. The card is additive to them."""
    _, ev = ask(_script("kpi_breakdown"), dispatch=_ok())
    call, result = _first(ev, "tool_call"), _first(ev, "tool_result")
    assert call["round"] == 0 and isinstance(call["t"], float)
    assert result["round"] == 0 and isinstance(result["t"], float)
    assert isinstance(result["ms"], float) and result["ms"] >= 0
    assert result["card"] == "kpis"
    assert result["evidence"] and result["data"] == {"kpi": 15.2}


def test_the_wire_card_did_not_reach_the_persisted_row(ask, monkeypatch):
    """NO SCHEMA CHANGE — the frozen contract's first decision. `turn_events.card`
    keeps its free-text meaning; the wire card is not written into it, because a
    card is a function of the payload `data` and `data` is not persisted."""
    rows: list[dict] = []
    from app import conversations as cv
    monkeypatch.setattr(cv, "append_turn_event",
                        lambda **kw: (rows.append(kw), f"ev{len(rows)}")[1],
                        raising=False)
    _, ev = ask(_script("kpi_breakdown"), dispatch=_ok())
    assert _first(ev, "tool_result")["card"] == "kpis"
    row = next(r for r in rows if r["type"] == "tool/result")
    assert row["card"] != "kpis" and row["card"] == brain._clip(
        _first(ev, "tool_result")["summary"], 300)
    assert "card" not in (row["meta"] or {}), (
        "the wire card must not be smuggled into meta either — a key written on "
        "every row and read by nothing is the usage_json failure a third time")


# ── 3. the frozen contract, read out of the source ────────────────────────────

def test_the_loop_asks_the_declaration_and_never_the_tools_name():
    """Read out of the source, not trusted from a comment — the same discipline
    `tests/test_wave2_wiring.py` applies to `_tool_message`'s call site.

    A `card=` computed from a name-keyed table would satisfy every behavioural
    test above and would be the exact design this wave exists to replace."""
    assert BRAIN_SRC.count("card=_card_or_none(res, name, args)") == 1
    code = inspect.getsource(brain._card_or_none).split('"""')[-1]
    assert "presentation_meta_for" in code
    for kind in sorted(events.CARD_KINDS):
        assert f'"{kind}"' not in code and f"'{kind}'" not in code, (
            f"the loop names the card {kind!r} itself; the card belongs to the "
            "tool that produced the payload")


#: Every ``card=`` in ``brain.py``, and what each one is. All but one carry the
#: FREE-TEXT ``turn_events.card`` that has shipped since Wave 0 — four tests pin
#: its values (`test_turn_events.py:69`, `test_wave0_brain.py:417`,
#: `test_wave1_brain.py:104` and `:153`) — and the exception is Wave 3's wire card.
#: The count is asserted as well as the literals, so a new site added without a
#: decision here fails.
#:
#: UPDATED for Wave 4 / A4 (2026-08-31), and it is an addition rather than a
#: relaxation. Measured: this assertion read 8 against 6. `exit_plan_mode` is
#: handled INSIDE the loop rather than dispatched — presenting a plan writes
#: `plan_json`, streams the plan as the turn's answer and concludes the turn, none
#: of which `toolkit.dispatch(args, ctx) -> payload` can reach — so it writes its
#: own two `tool/result` rows, and both carry the same free-text card the dispatched
#: path does: a clipped sentence. No schema change, no rename, and no second
#: producer of the WIRE card, which is still `_card_or_none` and still exactly once
#: (`test_the_loop_asks_the_declaration_and_never_the_tools_name`, unchanged).
_CARD_SITES = {
    "card=card": 1,                             # _TurnLog.emit -> append_turn_event
    "card=_compaction_card(record)": 1,         # compaction/prune
    "card=_clip(refusal, 300)": 1,              # tool/result, refused before dispatch
    "card=_clip(summary, 300)": 2,              # dispatched tool and find_tools
    # Publication now owns exit_plan_mode's result (2026-09-19): the plan may
    # pass or be withheld. Only the local variable changed; its persisted card
    # is still a clipped sentence, never the WIRE card kind. Keep the exact-site
    # census and total unchanged so a new producer cannot slip through.
    "card=_clip(plan_summary, 300)": 1,         # deferred plan publication result
    "card=_clip(bad, 300)": 1,                  # tool/result, a plan of the wrong shape
    "card=answer_source": 1,                    # turn/end
    "card=_card_or_none(res, name, args)": 1,   # the WIRE, Wave 3
    'card="run"': 2,                             # running result and its log row
}


def test_the_free_text_card_sites_are_untouched():
    """NO SCHEMA CHANGE, NO RENAME — the frozen contract's first decision, read
    out of the source because a rename that kept every test green is exactly what
    a behavioural test cannot see.

    Renamed from `test_the_five_free_text_card_sites_are_untouched`: there are six
    such sites since A4, and a test whose NAME carries a count is a second place
    that count has to be maintained — and the one place nothing checks."""
    assert len(re.findall(r"\bcard=", BRAIN_SRC)) == sum(_CARD_SITES.values())
    for site, n in _CARD_SITES.items():
        assert BRAIN_SRC.count(site) == n, site


def test_the_new_code_cannot_reach_the_force_answer_machinery():
    """Wave 1 froze the force-answer path. `_card_or_none` is inert with respect
    to it — checked against the function's own CODE, so a later edit that reaches
    into the failure log has to be typed out loud.

    The code and not the whole source, deliberately: a docstring is entitled to
    explain that this function never touches the refusal machinery, and a gate
    that went red for saying so is a gate the next author deletes."""
    code = inspect.getsource(brain._card_or_none).split('"""')[-1]
    assert code.strip(), "the docstring split found no code to check"
    for name in ("failures", "force_answer", "was_shown", "tool_failures",
                 "dead_end", "MAX_TOOL_FAILURES", "refusal"):
        assert name not in code, f"_card_or_none touches {name!r}"


def test_the_card_is_computed_after_the_arguments_the_call_actually_ran_with():
    """`_drop_broken_variants` rebinds `args` above the dispatch, and
    `presentation_meta(args, value)` is a function of it exactly as `render` is.
    A card computed from the pre-filter arguments would describe variants that
    were never measured."""
    rebind = BRAIN_SRC.index("args, dropped_variants = _drop_broken_variants")
    assert rebind < BRAIN_SRC.index("card=_card_or_none(res, name, args)")


def test_the_events_module_still_owns_the_vocabulary():
    """Eleven, defined ONCE, in `app/events.py`. `brain.py` keeps no copy — a
    second list of the kinds is a second thing to forget to edit, which is the
    `TOOL_VIEWS` failure this wave exists to stop repeating.

    Seven until `plan` joined, and eight until `cells`, `passages` and `findings`
    did on 2026-09-01. Neither growth is vocabulary creep, and both were argued
    the same way. `plan` is what lets `recalc` mean what its own gloss says. The
    three newest each take a payload whose CONCLUSION was unreachable in the raw
    JSON — a partial cell list that could not say it was partial, a corpus answer
    whose grounding level sat in a dict the collapsed line cannot reach, and an
    audit verdict that was the last of eleven keys.

    Four more kinds were proposed in the same round and CUT: `audit`, `anchor`,
    `submission` and `levers`. Each served exactly one tool, and a kind that
    serves one tool fails the test this vocabulary has to pass — that a future
    engineer can place a new tool in it without asking anyone.

    **`submission` is back, and the reason above did not survive being measured.**
    Two things, in order.

    First, the stated rule is not one this vocabulary has ever followed. Measured
    2026-09-09 over `tool_spec.specs()`: of the twelve kinds that any tool
    declares, exactly TWO serve more than one — `cells` (five) and `recalc`
    (two). The other ten, `compliance`, `findings`, `graph`, `kpis`, `options`,
    `passages`, `plan`, `run` and `text` among them, each serve exactly one tool.
    A rule that would disqualify ten of twelve shipped members is not the rule
    the vocabulary is built on.

    Second, the absence had begun to cost something the earlier round could not
    have seen. `cert_review.review_submission` now ORDERS ITS OWN RETURN DICT
    around the client's raw-JSON fallback — `summary` before `requirements`,
    with a comment reading "the client slices the first 2,000 characters" and,
    with the requirement list first, "the counts a reader needs to see (how many
    evidenced, how many missing) sat past the cut". A producer arranging its
    payload around a consumer's DEBUGGING AID is that aid doing a job it was
    never meant to do, and no amount of vocabulary discipline is worth it.

    `audit` and `anchor` and `levers` stay cut; nothing about them was measured
    here, and `audit_file` found a better home in `findings` in the meantime."""
    assert len(events.CARD_KINDS) == 14
    assert events.CARD_KINDS == {"kpis", "recalc", "options", "graph", "text",
                                 "compliance", "plan", "cells", "passages",
                                 "findings", "run", "submission", "web", "generic"}
    assert not hasattr(brain, "CARD_KINDS")
    assert "CARD_KINDS =" not in BRAIN_SRC and "CARD_KINDS:" not in BRAIN_SRC
