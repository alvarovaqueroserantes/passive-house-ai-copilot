"""O3 — a ``computed`` ref's inputs must resolve in the ledger it is published with.

``computed_ref`` already refuses the two fabrications it can see at construction
time: zero inputs (*"a derived number with no provenance is a fabrication"*) and an
unconfirmed ``document`` object. It cannot see the third — an input ``ref_id`` that
names nothing at all — because at construction time there is no ledger to resolve
against.

So the check runs where a ledger exists, and it runs TWICE, on purpose:

* ``Ledger.add`` refuses the batch, before it stores anything;
* ``unresolved_computed_inputs`` reports faults over the persisted rows.

The second is not a duplicate of the first. ``ledger_json`` is the copy that
outlives the turn and the only one a reviewer can open a week later, and this
repository has already paid twice for a promise checked only in the live object
(CLAUDE.md: ``usage_json`` filled by a startup migration, so the endpoint was blind
to every turn since the last restart; ``citation_value_mismatches`` written into a
column read by nothing). A check that runs only on the object under suspicion is
the failure mode, not the fix.

Scope, stated because half the original proposal was deliberately dropped: this
file tests the inputs-resolve half only. The other half asked that a computed ref
whose method is a limit check carry a ``corpus``/``reference_data`` input, which
would fail the platform's own intended path — ``check_compliance`` derives limits
from the FILE's criteria cells (``Verification!T11``, AM/AN, AO/AP, AQ/AR, rows
59-78, per docs/phpp-graph.md). It is not built and must not be.
"""
from __future__ import annotations

import json

import pytest

from app.evidence import (Ledger, cell_ref, computed_ref, document_ref,
                          passage_ref, result, unresolved_computed_inputs)


def _persist(ledger: Ledger) -> list[dict]:
    """What ``ledger_json`` actually holds: rows that survived a JSON round trip.

    Going through ``json.dumps``/``loads`` is the point of the helper — the stored
    copy has no ``EvidenceRef`` objects in it, tuples have become lists, and the
    checker has to work on exactly that.
    """
    return json.loads(json.dumps(ledger.to_list()))


# ── the live ledger ───────────────────────────────────────────────────────────

def test_an_input_that_names_nothing_is_refused():
    ledger = Ledger()
    orphan = computed_ref("margin", label="Margin to the 15 kWh limit",
                          inputs=["c0000000000"], value=-0.2)

    with pytest.raises(ValueError) as exc:
        ledger.add(orphan)

    # The message has to name the id, because the fix is to find out what that id
    # was meant to be — not to learn that "something" did not resolve.
    assert "c0000000000" in str(exc.value)
    assert "margin" in str(exc.value)


def test_a_resolving_input_passes():
    ledger = Ledger()
    demand = cell_ref("Verification!I36", label="Heating demand", value=15.2)
    limit = passage_ref("PHPP manual", label="The 15 kWh criterion")
    ledger.add(demand, limit)

    margin = computed_ref("margin", label="Margin", inputs=[demand, limit], value=-0.2)
    ids = ledger.add(margin)

    assert ids == [margin.ref_id]
    assert len(ledger) == 3


def test_the_order_inside_one_call_does_not_decide_whether_it_is_a_fabrication():
    demand = cell_ref("Verification!I36", label="Heating demand", value=15.2)
    margin = computed_ref("margin", label="Margin", inputs=[demand], value=-0.2)

    # A tool returns its refs in whatever order it built them, and
    # ``ledger.add(*refs)`` publishes them as one batch. If the derived ref came
    # first, an input-before-output rule would refuse a correct tool result for
    # the order it happened to list — a false positive with no defect behind it.
    before = Ledger()
    before.add(demand, margin)
    after = Ledger()
    after.add(margin, demand)

    assert len(before) == len(after) == 2


def test_a_refused_batch_leaves_the_ledger_exactly_as_it_was():
    ledger = Ledger()
    kept = cell_ref("Verification!I36", label="Heating demand", value=15.2)
    ledger.add(kept)

    good = cell_ref("Verification!I37", label="Heating load", value=10.1)
    bad = computed_ref("margin", label="Margin", inputs=["c0000000000"])
    with pytest.raises(ValueError):
        ledger.add(good, bad)

    # The check runs before anything is stored. A half-applied batch would leave
    # the caller holding an exception and the ledger holding part of what raised
    # it, which is the state nobody writes a handler for.
    assert len(ledger) == 1 and kept.ref_id in ledger
    assert good.ref_id not in ledger


def test_a_derivation_may_rest_on_another_derivation():
    ledger = Ledger()
    area = cell_ref("Areas!K30", label="Treated floor area", value=210.0)
    demand = cell_ref("Verification!I36", label="Heating demand", value=15.2)
    per_area = computed_ref("per_area", label="Demand per m2",
                            inputs=[demand, area], value=0.072)
    margin = computed_ref("margin", label="Margin", inputs=[per_area], value=-0.2)

    ledger.add(area, demand, per_area, margin)

    assert len(ledger) == 4
    assert unresolved_computed_inputs(_persist(ledger)) == []


def test_an_input_published_in_an_earlier_call_still_resolves():
    ledger = Ledger()
    demand = cell_ref("Verification!I36", label="Heating demand", value=15.2)
    ledger.add(demand)

    ledger.add(computed_ref("margin", label="Margin", inputs=[demand.ref_id]))

    assert len(ledger) == 2


def test_a_ref_carried_from_an_earlier_turn_resolves_and_is_not_a_fabrication():
    demand = cell_ref("Verification!I36", label="Heating demand", value=15.2)

    # The conversation's ``carry_json``: what an earlier turn published and this
    # one may still cite. Without it every carried derivation would read as a
    # fabrication — a false positive on entirely correct behaviour, which is how
    # an invariant gets switched off.
    ledger = Ledger(carried=(demand.to_dict(),))
    ledger.add(computed_ref("margin", label="Margin", inputs=[demand.ref_id]))

    assert len(ledger) == 1
    # And a ledger given no carry refuses it, which is correct for a ledger that
    # genuinely stands alone: nothing in it can open that id.
    with pytest.raises(ValueError):
        Ledger().add(computed_ref("margin", label="Margin", inputs=[demand.ref_id]))


def test_non_computed_refs_are_never_faulted():
    ledger = Ledger()
    ledger.add(
        cell_ref("Verification!I36", label="Heating demand", value=15.2),
        passage_ref("PHPP manual", label="Criteria"),
        document_ref("datasheet.pdf", label="Ug", text="Ug = 0.52", page=3),
    )

    # Only ``computed`` names inputs. Every other kind points at something that
    # exists outside this ledger, so there is nothing here to resolve.
    assert len(ledger) == 3
    assert unresolved_computed_inputs(_persist(ledger)) == []


# ── the persisted copy ────────────────────────────────────────────────────────

def test_the_check_runs_on_the_persisted_ledger_too():
    ledger = Ledger()
    demand = cell_ref("Verification!I36", label="Heating demand", value=15.2)
    margin = computed_ref("margin", label="Margin", inputs=[demand], value=-0.2)
    ledger.add(demand, margin)

    stored = _persist(ledger)
    assert unresolved_computed_inputs(stored) == []

    # Now the failure the live check cannot see: the input row is gone from what
    # was WRITTEN. A live ledger that passed and a stored ledger that cannot be
    # opened is exactly the split this platform has already paid for twice, and
    # only a check over the stored rows finds it.
    truncated = [r for r in stored if r["ref_id"] != demand.ref_id]
    faults = unresolved_computed_inputs(truncated)

    assert len(faults) == 1
    assert faults[0]["ref_id"] == margin.ref_id
    assert faults[0]["method"] == "margin"
    assert faults[0]["missing"] == [demand.ref_id]
    assert faults[0]["unconfirmed"] == []


def test_the_persisted_check_reports_rather_than_raises():
    broken = [{"kind": "computed", "ref_id": "cdead", "method": "margin",
               "label": "Margin", "inputs": ["c0000000000"]}]

    # Deliberate asymmetry with ``Ledger.add``. At the storage boundary the turn
    # is over and the answer has already reached the user; raising there would
    # destroy the record of what happened instead of recording that it did.
    faults = unresolved_computed_inputs(broken)

    assert faults[0]["missing"] == ["c0000000000"]


def test_the_persisted_check_does_not_re_run_the_zero_inputs_rule_and_says_so():
    """The reach of this check, pinned rather than assumed.

    A stored ``computed`` row with no inputs at all is the fabrication
    ``computed_ref`` refuses outright — but it refuses it AT CONSTRUCTION, so such
    a row can only reach ``ledger_json`` through corruption or a hand-built dict.
    This checker is the inputs-RESOLVE half and reports nothing for it. Recorded
    here so the next reader does not infer coverage from the function's name; if
    the persisted copy is ever to carry that rule too, it is a deliberate addition
    with a fault shape of its own, not a quiet widening of this one.
    """
    with pytest.raises(ValueError, match="fabrication"):
        computed_ref("margin", label="Margin", inputs=[])

    assert unresolved_computed_inputs(
        [{"kind": "computed", "ref_id": "cdead", "method": "margin", "inputs": []}]
    ) == []


def test_a_carried_id_resolves_a_persisted_ledger_that_does_not_hold_it():
    demand = cell_ref("Verification!I36", label="Heating demand", value=15.2)
    stored = [computed_ref("margin", label="Margin",
                           inputs=[demand.ref_id]).to_dict()]

    assert unresolved_computed_inputs(stored) != []
    assert unresolved_computed_inputs(stored, also_resolvable=[demand.ref_id]) == []
    assert unresolved_computed_inputs(stored, also_resolvable=[demand.to_dict()]) == []


def test_the_checker_takes_refs_and_rows_alike():
    demand = cell_ref("Verification!I36", label="Heating demand", value=15.2)
    margin = computed_ref("margin", label="Margin", inputs=[demand], value=-0.2)

    # One implementation serves the live ledger (objects) and ``ledger_json``
    # (dicts). Two implementations that disagreed would disagree invisibly.
    assert unresolved_computed_inputs([demand, margin]) == []
    assert unresolved_computed_inputs([demand.to_dict(), margin.to_dict()]) == []


def test_a_tool_result_is_the_shape_the_checker_reads():
    demand = cell_ref("Verification!I36", label="Heating demand", value=15.2)
    margin = computed_ref("margin", label="Margin", inputs=[demand], value=-0.2)

    # ``evidence.result`` is what every tool returns, and its ``evidence`` list is
    # what the loop folds into the turn ledger. The checker has to read that shape
    # without translation, or the invariant only holds for ledgers built by hand.
    out = result({"margin": -0.2}, [demand, margin])

    assert unresolved_computed_inputs(out["evidence"]) == []
    assert unresolved_computed_inputs([out["evidence"][1]])[0]["missing"] == [
        demand.ref_id]


# ── the confirmation guard, closed where it can be ────────────────────────────

def test_a_bare_unconfirmed_document_id_is_refused_by_the_ledger():
    reading = document_ref("supplier-quote.pdf", label="Uf",
                           text="Uf = 0.95 W/(m²K)", page=2, value=0.95)

    # R1 measured that ``computed_ref``'s confirmation guard is object-level, so
    # passing the bare id — which is exactly what ``Ledger.add`` hands back —
    # slips past it. That is still true and still pinned in test_evidence.py: the
    # constructor has no ledger and cannot resolve an id to the ref behind it.
    derived = computed_ref("uw_from_components", label="Uw", inputs=[reading.ref_id])

    # O3 is the layer that CAN resolve it, so this is where the hole closes. The
    # ledger holds the reading, so the id is not missing — it is unconfirmed, and
    # the refusal says which of the two it is.
    ledger = Ledger()
    with pytest.raises(ValueError) as exc:
        ledger.add(reading, derived)

    assert "unconfirmed" in str(exc.value)
    assert reading.ref_id in str(exc.value)
    assert len(ledger) == 0


def test_a_confirmed_reading_passes_the_ledger_as_it_passes_the_constructor():
    reading = document_ref("supplier-quote.pdf", label="Uf", text="Uf = 0.95",
                           page=2, value=0.95, confirmed=True)
    area = cell_ref("Windows!L15", label="Frame area", value=1.2)

    ledger = Ledger()
    ledger.add(reading, area,
               computed_ref("uw_from_components", label="Uw",
                            inputs=[reading.ref_id, area.ref_id], value=0.81))

    assert len(ledger) == 3
    assert unresolved_computed_inputs(_persist(ledger)) == []


def test_the_persisted_check_sees_confirmation_state_too():
    reading = document_ref("supplier-quote.pdf", label="Uf", text="Uf = 0.95", page=2)
    derived = computed_ref("uw_from_components", label="Uw", inputs=[reading.ref_id])

    faults = unresolved_computed_inputs([reading.to_dict(), derived.to_dict()])

    assert faults[0]["unconfirmed"] == [reading.ref_id]
    assert faults[0]["missing"] == []


def test_a_carried_bare_id_cannot_be_judged_on_confirmation_and_does_not_guess():
    reading = document_ref("supplier-quote.pdf", label="Uf", text="Uf = 0.95", page=2)
    derived = computed_ref("uw_from_components", label="Uw", inputs=[reading.ref_id])

    # A bare id resolves but carries no state, so the confirmation half cannot
    # run on it. Asserted rather than left implicit: the honest answer is "this
    # id resolves", not a guess in either direction. A caller that needs the
    # confirmation check on carried evidence passes the ROW, and the test above
    # shows it then fires.
    assert unresolved_computed_inputs([derived.to_dict()],
                                      also_resolvable=[reading.ref_id]) == []
    assert unresolved_computed_inputs([derived.to_dict()],
                                      also_resolvable=[reading.to_dict()]) != []


# ══ AND IT HAS TO RUN IN PRODUCTION ═══════════════════════════════════════════
#
# Everything above calls the checker directly. That proves the function is
# right; it proves nothing about whether anybody calls it — which is this
# repository's own most common defect shape, and it was the state of this exact
# function.
#
# MEASURED on this branch, 2026-09-17, before the wiring below:
# `unresolved_computed_inputs` had ZERO importers anywhere under `app/`, and so
# did `Ledger`. `docs/ai-agent.md` §6 named this function as the guard against a
# `computed` ref whose inputs resolve to nothing; what actually ran at the
# persistence boundary was a private re-derivation inside `main`, a second
# implementation of the same rule that the documentation did not describe and
# nothing held in step. It had already drifted: it checked membership only, so a
# derived number resting on an UNCONFIRMED document reading passed it clean.
#
# So these two tests are about the CALL, not the arithmetic.

from app import brain, conversations, events, main  # noqa: E402
from app.evidence import cell_ref  # noqa: E402
from app.settings import settings  # noqa: E402


@pytest.fixture()
def turn(tmp_path, monkeypatch):
    """A private database and a scripted turn — the real `/ask` persistence path."""
    from types import SimpleNamespace

    from fastapi.testclient import TestClient

    monkeypatch.setattr(settings, "DB_PATH", str(tmp_path / "o3.sqlite3"))
    monkeypatch.setattr(conversations, "_conn", None)
    conversations.init_db()
    monkeypatch.setattr(main, "_UPLOAD_DIR", tmp_path / "uploads")
    client = TestClient(main.app)

    def _ask(text: str, ledger: list[dict]):
        async def fake(history, ctx=None, *, request_id=None):
            yield events.text(text)
            yield events.done(ledger=ledger, usage={"prompt": 1, "completion": 1})
        monkeypatch.setattr(brain, "stream_reply", fake)
        cid = client.post("/ask", json={"message": "?"}).headers["X-Conversation-Id"]
        row = conversations._connect().execute(
            "SELECT usage_json FROM messages WHERE conversation_id = ? "
            "AND role = 'assistant' ORDER BY id DESC LIMIT 1", (cid,)).fetchone()
        return cid, json.loads(row["usage_json"])

    yield SimpleNamespace(ask=_ask, client=client)
    if conversations._conn is not None:
        conversations._conn.close()
    conversations._conn = None


def test_the_boundary_report_is_produced_by_THIS_function_and_not_a_copy(turn,
                                                                         monkeypatch):
    """The decisive one: the WIRING is the subject.

    A unit test of `unresolved_computed_inputs` passes whether or not `main`
    calls it — which is precisely how a documented guard came to have no
    importer. So this replaces the function with a spy that returns a fault no
    re-derivation could invent, drives a real turn through `/ask`, and reads the
    verdict back out of the row the endpoint STORED. If `main` ever goes back to
    computing this itself, the planted fault cannot appear and this goes red.
    """
    from app import evidence as evidence_module

    seen: list[tuple] = []

    def spy(ledger, *, also_resolvable=()):
        seen.append((list(ledger), list(also_resolvable)))
        return [{"ref_id": "PLANTED", "method": "m", "label": "l",
                 "missing": ["nothing-can-open-this"], "unconfirmed": []}]

    monkeypatch.setattr(evidence_module, "unresolved_computed_inputs", spy)

    demand = cell_ref("Verification!I36", label="Heating demand", value=57.5)
    margin = computed_ref("margin", label="Margin", inputs=[demand], value=-0.2)
    _cid, usage = turn.ask(f"Demand is 57.5 [{demand.ref_id}], margin [{margin.ref_id}].",
                       [demand.to_dict(), margin.to_dict()])

    assert usage["boundary_computed_input_gaps"] == 1
    assert usage["boundary_computed_input_gap_details"] == [
        {"ref": "PLANTED", "missing": ["nothing-can-open-this"]}]

    # …and it was handed the real thing: the cited COMPUTED rows, resolved
    # against everything this answer was allowed to cite. A call with the right
    # name and the wrong arguments is a wire that carries nothing.
    assert seen, "the documented guard was never called"
    rows, resolvable = seen[-1]
    assert [r["ref_id"] for r in rows] == [margin.ref_id]
    assert {r["ref_id"] for r in resolvable} == {demand.ref_id, margin.ref_id}


def test_an_unconfirmed_reading_under_a_cited_number_is_counted_at_the_boundary(turn):
    """The half the re-derivation could not see, end to end.

    `main`'s own copy asked one question — is the input id in the citable set —
    so a derived number resting on an OCR guess nobody has confirmed resolved
    cleanly and was counted as sound. `evidence._input_faults` treats it as a
    fault of the same family, and it has to, for the reason `computed_ref`'s
    docstring gives: the moment an unconfirmed reading becomes an input to a
    derived number, the number looks exactly as traceable as a real one.
    """
    reading = document_ref("supplier-quote.pdf", label="Uf",
                           text="Uf = 0.95 W/(m²K)", page=2, value=0.95)
    # Built from the bare id, which is what a tool holds once `Ledger.add` has
    # handed the ids back — and the path `computed_ref`'s object-level guard
    # cannot inspect.
    uw = computed_ref("uw_from_components", label="Uw", inputs=[reading.ref_id],
                      value=0.81)

    _cid, usage = turn.ask(f"Uw works out at 0.81 W/(m²K) [{uw.ref_id}].",
                       [reading.to_dict(), uw.to_dict()])

    assert usage["boundary_computed_input_gaps"] == 1
    assert usage["boundary_computed_input_gap_details"] == [
        {"ref": uw.ref_id, "missing": [], "unconfirmed": [reading.ref_id]}]


def test_a_confirmed_reading_under_the_same_number_is_clean(turn):
    """The other side of it, so the counter is not simply pessimistic."""
    reading = document_ref("supplier-quote.pdf", label="Uf", text="Uf = 0.95",
                           page=2, value=0.95, confirmed=True)
    uw = computed_ref("uw_from_components", label="Uw", inputs=[reading.ref_id],
                      value=0.81)

    _cid, usage = turn.ask(f"Uw works out at 0.81 W/(m²K) [{uw.ref_id}].",
                           [reading.to_dict(), uw.to_dict()])

    assert usage["boundary_computed_input_gaps"] == 0
    assert usage["boundary_computed_input_gap_details"] == []


def test_the_count_reaches_an_operator_and_not_only_the_row(turn):
    """A counter nobody sums is the instrument failure this repository names.

    `boundary_computed_input_gaps` rode into `usage_json` on every turn and was
    left out of `/ops/turns`' `integrity_totals_in_window`, which aggregates the
    loop's own counters. It is the ONE integrity dimension with no counter of the
    loop's own — `brain._value_mismatches` and `_CitationScrub` ask whether a
    citation resolves and whether a figure matches it, and neither asks whether a
    derived number's own inputs can be opened — so out of that dict the fault had
    no aggregate anywhere on the platform.
    """
    orphan = computed_ref("margin", label="Margin", inputs=["c0000000000"],
                          value=-0.2)
    clean = cell_ref("Verification!I36", label="Heating demand", value=57.5)

    turn.ask(f"The margin is -0.2 [{orphan.ref_id}].", [orphan.to_dict()])
    turn.ask(f"Demand is 57.5 [{clean.ref_id}].", [clean.to_dict()])

    totals = turn.client.get("/ops/turns").json()["integrity_totals_in_window"]

    assert totals["boundary_computed_input_gaps"] == 1, (
        "two turns, one of them citing a derived number whose input opens onto "
        "nothing — the window has to say so")


# ── the checker, pointed at a real executor (W6.2) ────────────────────────────
#
# Everything above builds its refs by hand. That is what let the one production
# violation of this rule live for a wave: ``unresolved_computed_inputs`` has no
# importer under ``app/`` — the live loop keeps its ledger as a plain dict, so
# the guard never ran on anything a tool actually returned.
#
# MEASURED, before the fix:
#
#   query_passivhaus_metric({'metric': 'transmission_coefficient',
#                            'surface_area': 500.0, 'u_value': 0.15}, {})
#     -> 1 ref, kind=computed, lane=derived, ref_id=cf1f972bffa,
#        inputs=['surface_area=500.0', 'u_value=0.15']
#   unresolved_computed_inputs(that ledger)
#     -> missing: ['surface_area=500.0', 'u_value=0.15']
#
# The detector was right and nothing asked it. KNOWLEDGE MODE is where this
# matters most: there is no workbook, so nothing a turn holds can ever resolve an
# input like that — a computed ref minted there is unbacked by construction.

def _knowledge_mode_graph_tools() -> list[str]:
    """The file-free graph tools a turn with no workbook is offered.

    Derived from ``brain.KNOWLEDGE_TOOLS`` and ``graph_tools.EXECUTORS`` rather
    than typed, so a third one added to that mode is covered by this test on the
    day it is added instead of the day somebody remembers.
    """
    from app import brain
    from app.harness import graph_tools

    return sorted(set(brain.KNOWLEDGE_TOOLS) & set(graph_tools.EXECUTORS))


#: One call per tool. A tool with no entry fails the coverage assertion below.
_KNOWLEDGE_MODE_CALLS: dict[str, dict] = {
    "query_passivhaus_metric": {"metric": "transmission_coefficient",
                                "surface_area": 500.0, "u_value": 0.15},
    "get_thermal_bridge_data": {"junction_id": "module_vertical_timber"},
}


def test_every_knowledge_mode_graph_tool_has_a_call_here():
    """ANTI-DRIFT, and the half that cannot pass by accident: the test below
    iterates this map, so a tool missing from it would be silently unchecked."""
    assert sorted(_KNOWLEDGE_MODE_CALLS) == _knowledge_mode_graph_tools()


@pytest.mark.parametrize("name", sorted(_KNOWLEDGE_MODE_CALLS))
def test_a_knowledge_mode_tool_publishes_nothing_whose_inputs_cannot_be_opened(name):
    """Through ``toolkit.dispatch``, the one dispatcher production uses.

    ``also_resolvable`` is empty on purpose: in knowledge mode there is no
    workbook and no earlier file read, so the turn's own result is the whole of
    what a citation could resolve against.
    """
    from app import toolkit

    res = toolkit.dispatch(name, dict(_KNOWLEDGE_MODE_CALLS[name]), {})

    assert res.get("error") is None, res
    faults = unresolved_computed_inputs(res.get("evidence") or [])
    assert faults == [], (
        f"{name} published a derived number whose inputs resolve to nothing: "
        f"{[f['missing'] for f in faults]} — in knowledge mode there is no "
        f"workbook for them to have come from")


def test_the_psi_derivation_names_the_two_cells_it_multiplied():
    """The one derived number on the thermal-bridge path, run rather than read.

    `psi_contract.attach_evidence` is the only `computed_ref` outside
    `toolkit`/`eval_runner`/`energy_balance`, and it is a pure function, so the
    production code that mints the ref can be driven directly — no session, no
    workbook, no fake of the thing under test.
    """
    from app import psi_contract

    group = {
        "group_id": "thermal_bridge:Areas:42", "row": 42, "label": "Balcony slab",
        "label_coordinate": "Areas!C42", "state": "complete",
        "fields": {
            "psi": {"coordinate": "Areas!M42", "value": 0.08, "unit": "W/(mK)"},
            "length": {"coordinate": "Areas!N42", "value": 12.0, "unit": "m"},
            "fRsi": {"coordinate": "Areas!O42", "value": 0.78, "unit": None},
            "connector": {"coordinate": "Areas!P42", "value": "Roof", "unit": None},
        },
    }

    decorated, refs = psi_contract.attach_evidence([group])

    published = [r.to_dict() for r in refs]
    derived = [r for r in published if r["kind"] == "computed"]
    assert derived, "psi * length is the derivation this contract exists for"
    assert unresolved_computed_inputs(published) == []
    # The value on the payload cites the same ids, so the card and the ledger
    # cannot disagree about what the contribution was derived from.
    contribution = decorated[0]["fields"]["psi_length_contribution"]
    assert contribution["inputs"] == derived[0]["inputs"]


# ══ AND NO OTHER TOOL MAY REINTRODUCE IT ══════════════════════════════════════
#
# The two defects this rule has actually caught were different shapes of the
# same mistake — an `inputs=` list holding something that is not a published
# ref id:
#
#   toolkit (8 sites)         inputs=[cell_ref("workbook", label=...)]
#                             a ref BUILT on the spot: the id is well formed and
#                             nothing else holds the object, so it can never be
#                             appended to the result.
#   query_passivhaus_metric   inputs=[f"surface_area={a}", f"u_value={u}"]
#   propose_change            inputs=[patch.target]
#                             not a ref id at all — a formatted argument and a
#                             lever name.
#
# The first two are visible in the source. The third is NOT: `patch.target` is
# an attribute access and reads exactly like `self._demand_ref` would. So the
# guard is deliberately in two halves, and the split is stated rather than
# implied: a structural rule for what can be seen statically, and a PINNED
# INVENTORY for everything else, which fails until a human says how a new
# derivation's inputs get published.

_REF_FACTORIES = frozenset({"cell_ref", "passage_ref", "record_ref",
                            "document_ref", "web_ref", "computed_ref"})


def _app_sources() -> list[tuple[str, "ast.Module"]]:
    """Every module under `app/`, derived from the filesystem, never typed.

    A module added tomorrow is covered by these two tests on the day it is
    written. The existing `toolkit.py`-only version of the structural rule
    (`tests/test_toolkit.py::test_no_computed_ref_names_an_input_it_builds_on_
    the_spot`) could not see `app/harness/`, which is where the remaining
    violation actually lived.
    """
    import ast
    import pathlib

    from app import evidence as evidence_module

    root = pathlib.Path(evidence_module.__file__).parent
    out = []
    for path in sorted(root.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        name = ".".join(path.relative_to(root.parent).with_suffix("").parts)
        out.append((name, ast.parse(path.read_text(encoding="utf-8"))))
    return out


def _called_name(call) -> str:
    """`cell_ref(...)` and `evidence.cell_ref(...)` are the same factory here."""
    import ast

    fn = call.func
    if isinstance(fn, ast.Attribute):
        return fn.attr
    if isinstance(fn, ast.Name):
        return fn.id
    return ""


def _computed_ref_sites() -> dict[str, list[str]]:
    """`module:function` -> the source of each `inputs=` expression it passes."""
    import ast

    sites: dict[str, list[str]] = {}
    for module, tree in _app_sources():
        def walk(node, enclosing: str) -> None:
            for child in ast.iter_child_nodes(node):
                inner = (child.name
                         if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
                         else enclosing)
                if isinstance(child, ast.Call) and _called_name(child) == "computed_ref":
                    expr = next((ast.unparse(k.value) for k in child.keywords
                                 if k.arg == "inputs"), "<positional>")
                    sites.setdefault(f"{module}:{enclosing}", []).append(expr)
                walk(child, inner)
        walk(tree, "<module>")
    return sites


def test_no_computed_ref_input_is_built_where_it_cannot_be_published():
    """The half a reader can see: a ref made inside `inputs=`, or a bare string.

    Two clauses, each for one of the shapes measured above:

    * a call to any `evidence` ref factory ANYWHERE inside the expression — the
      object it makes is held by nothing else, so nothing can append it to the
      result and the id it contributes is unopenable by construction. This is
      the rule `tests/test_toolkit.py` proved on eight sites; here it runs over
      every module under `app/`, `app/harness/` included.
    * a string literal or an f-string as a top-level element of an `inputs=`
      list — `query_passivhaus_metric`'s `f"surface_area={a}"`. A ref id is a
      kind initial plus ten hex characters and is never written by hand.

    Only TOP-LEVEL elements are read for the second clause, which is not
    timidity: `app/energy_balance.py` legitimately passes
    `[by_coord[TERMS['total_gains']], ...]`, and a rule that flagged any string
    anywhere inside would call that a fabrication.
    """
    import ast

    offenders: list[str] = []
    for module, tree in _app_sources():
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or _called_name(node) != "computed_ref":
                continue
            for kw in node.keywords:
                if kw.arg != "inputs":
                    continue
                offenders += [
                    f"{module}:{node.lineno} builds {_called_name(inner)}() "
                    f"inside inputs= (a ref made there is never published)"
                    for inner in ast.walk(kw.value)
                    if isinstance(inner, ast.Call)
                    and _called_name(inner) in _REF_FACTORIES
                ]
                if isinstance(kw.value, (ast.List, ast.Tuple)):
                    offenders += [
                        f"{module}:{node.lineno} passes the literal "
                        f"{ast.unparse(el)} inside inputs= (a ref id is minted, "
                        f"never written)"
                        for el in kw.value.elts
                        if isinstance(el, ast.JoinedStr)
                        or (isinstance(el, ast.Constant) and isinstance(el.value, str))
                    ]

    assert offenders == [], (
        "a derived number may only name ids this same result publishes: "
        + "; ".join(offenders))


#: Every `computed_ref` call site under `app/`, as `module:function` -> the
#: exact source of each `inputs=` expression, and how that expression is known
#: to hold refs the same result publishes. Derived with `_computed_ref_sites()`,
#: reviewed one by one on 2026-09-17.
_REVIEWED_COMPUTED_REF_INPUTS: dict[str, list[str]] = {
    # KPI and limit are appended before margin/excess. The producer regression
    # resolves all computed inputs in the returned evidence (2026-09-18).
    "app.toolkit:read_file": ["[limit_ref, value_ref]", "[value_ref, limit_ref]"],
    # check_compliance's margin and, on a failing row, its positive twin (2026-09-30).
    # Both callers append the row's value and limit refs to the same `refs` list
    # BEFORE calling it and extend that list with what it returns; the standard
    # path calls it only when both are in its `minted` index (`"limit" in ids and
    # "value" in ids`). `tests/test_compliance_limit_refs.py::
    # test_every_computed_input_resolves_in_the_published_evidence` runs all five
    # standards through `unresolved_computed_inputs` and asserts it is empty.
    "app.toolkit:_margin_refs": ["[limit_ref, value_ref]",
                                 "[value_ref, limit_ref] if upper else [limit_ref, value_ref]"],
    # `refs` is the list handed to `evidence.result`; `[1:]` is every node of
    # the derivation chain except the root the ref itself describes.
    "app.toolkit:explain_number": ["refs[1:]"],
    # Each scalar share requires its row AND group total. Filtered against the
    # final published IDs after the cap; capped-producer tests resolve all inputs.
    "app.toolkit:kpi_breakdown": ["[row_ref, group_ref]"],
    # Before/after refs and levers are published before each scalar delta. The
    # aggregate delta also includes the baseline refs; verdict inputs are unchanged.
    # The toolkit regression resolves every input through the returned evidence.
    "app.toolkit:evaluate_change": ["[before_ref, after_ref, *lever_refs]",
                                    "delta_inputs", "verdict_inputs"],
    # Same shape per variant, and `refs.extend(variant_refs)` publishes all of
    # them — the per-variant ref budget trims what is BUILT, not what is named.
    # Shared baselines precede variants; each scalar delta's after/lever refs are
    # kept in that variant's core budget. Three-variant producer test checks O3.
    "app.toolkit:sweep_changes": ["[before_ref, after_ref, *lever_refs]",
                                  "delta_inputs", "verdict_inputs"],
    # `by_coord` is an index over the `refs` list this route returns.
    "app.energy_balance:build": [
        "[by_coord[TERMS['total_gains']], by_coord[TERMS['usable_gains']]]"],
    # Both appended to `refs` in the loop above, and the ref is only minted when
    # both are present (`if psi_ref and length_ref and ...`).
    "app.psi_contract:attach_evidence": ["[psi_ref, length_ref]"],
    # W6.2: was `[patch.target]`, a lever name. Now the exact cell ref for the
    # write this call made, published as `refs[0]` of the same result.
    "app.harness.eval_runner:propose_change": ["[write_ref]"],
    # F3, and it is the first site that does NOT publish its own inputs — worth
    # reading rather than pattern-matching against the rows above.
    #
    # `refs` is built from the `ref_id` of each input ROW, and every row is evidence
    # the turn already admitted: this operator computes over the ledger rather than
    # producing anything to go in it, so there is nothing for it to publish. The
    # inputs resolve against the turn's own ledger, which is exactly what
    # `brain._admit_refs` passes as `resolvable=[*carried.values(), *ledger.values()]`.
    #
    # Reviewed by the procedure this test's docstring asks for, not by editing the
    # dict: `tests/test_pure_operators.py::test_the_minted_ref_survives_ledger_admission`
    # runs the producer, hands the result to `unresolved_computed_inputs` with the
    # inputs present (empty) and absent (a fault). A row arriving with a `ref_id`
    # the turn never admitted is therefore refused at admission, which is the
    # outcome it should have.
    #
    # `op_arithmetic` also refuses a row with no `ref_id` before it gets here, so
    # `refs` cannot contain a lever name or a typed-in number — the defect the
    # structural rule above is blind to.
    "app.cognition.pure:op_arithmetic": ["refs"],
}


def test_every_production_computed_ref_names_a_reviewed_input_expression():
    """The half no AST rule can judge, held by a human decision instead.

    `inputs=[patch.target]` and `inputs=[self._demand_ref]` are the same three
    node types. Nothing static separates a lever name from a ref, so the
    structural rule above is blind to exactly the defect that survived longest —
    and an aggregate count ("7 sites, still 7") cannot see a swap either.

    So each site is pinned to the SOURCE TEXT it passes. A new derivation, a
    renamed input list, or a changed expression turns this red, and the fix is
    not to update the dict: it is to run the producer, hand its published
    `evidence` list to `unresolved_computed_inputs`, check the result is empty,
    and then record here where the named refs are published. This is the gate
    that stands between `Ledger.add`'s raise and a turn it would kill.
    """
    assert _computed_ref_sites() == _REVIEWED_COMPUTED_REF_INPUTS
