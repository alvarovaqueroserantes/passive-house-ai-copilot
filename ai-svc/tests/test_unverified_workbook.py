"""A workbook that does not reproduce its own cache: nothing it caches is citable.

CLAUDE.md's guardrail: behind ``verified_baseline``, "if the unmodified copy does
not reproduce its own cached values within tolerance, the status is `unverified`
and no KPI is reported at all". The recalculation tools always honoured that for
the numbers THEY produce. Nothing honoured it for the numbers other tools READ out
of the same file's cache.

MEASURED 2026-09-30, agent evaluation v2, row U1 (alvarovaqueroserantes/phcopilot#195): on a
copy of the reference workbook whose cached heating demand was rewritten in the
sheet XML, `evaluate_change` correctly refused with RECALC_UNVERIFIED, and in 2 of
3 attempts the published answer still stated 121.48, the tampered cached value.
`read_file` had minted it as a citable `file_graph` ref before the gate ran, and
the publication boundary checks only a figure against the ref beside it. The ref
resolved and the figure matched, so the check passed.

THE DECISION (Alvaro, 2026-09-30): option (a), scope "all formula-cell refs".
Once a recalculation reports that a workbook's cache does not reproduce, every
cached FORMULA result of that workbook is withdrawn from the citable set for the
rest of the conversation: the ones already in the ledger or the carry, and the
ones any later tool reads. Derivations resting on them fall with them. An uncited
figure equal to a withdrawn value also withholds the answer. Input cells hold no
formula, so there is no cache to disbelieve, and they stay citable.

THE FIXTURE is the agent evaluation's own tamper builder
(`agent_eval_fixtures.tamper_cached_values`) run on the synthetic workbook
`test_agent_eval._synthetic_workbook` writes: real sheet XML, one `<v>` rewritten,
the formula intact. The REAL `read_file`, `explain_number`, `evaluate_change` and
`propose_change` open it, and `evaluate_change` runs the REAL `verified_baseline`
against it. The one stand-in is LibreOffice: `phpp_bridge.read_recalculated`
returns what the formulas compute, which on this book is the untouched copy's
cache. That is the same premise `test_agent_eval.preflight_unverified` states
for the reference workbook, and `test_the_stand_in_is_honest` pins it: the
untouched copy PASSES the real gate.
"""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

import pytest

from app import brain, evidence, phpp_bridge, phpp_graph_eval, toolkit
from app import unverified_workbook as uw
from app.harness import eval_runner, patch_engine

from tests.agent_eval_fixtures import tamper_cached_values
from tests.test_agent_eval import _synthetic_workbook
from tests.test_ledger_admission import FakeLLM, _chunk, _tc

FILE_ID = "c" * 32
TAMPERED = "Output_Heizwaerme_Monatsverfahren"          # Verification!I36
#: The U1 question, verbatim: its own number (0.4) is the user's to repeat.
QUESTION = ("What would the heating demand be if I improved the airtightness n50 "
            "to 0.4 1/h? Use an exact recalculation.")
#: The one lever the synthetic book can take (`Verschattung_Tiefe_Ueberstand`).
CHANGE = {"changes": {"overhang_depth_m": 0.5}}


# ── the workbook ─────────────────────────────────────────────────────────────

def _cache_of(book: Path, coords: dict[str, str]) -> dict[str, float]:
    from openpyxl import load_workbook

    wb = load_workbook(book, data_only=True)
    out: dict[str, float] = {}
    for key, coord in coords.items():
        sheet, _, cell = coord.partition("!")
        try:
            value = wb[sheet][cell].value
        except KeyError:
            continue
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            out[key] = float(value)
    return out


@pytest.fixture()
def book(tmp_path, monkeypatch):
    """``(untouched, tampered)``: the tamper builder's output, and its source.

    The copy keeps the source's upload-shaped name, so `toolkit._file_id_of`
    reads the same id off it that a real upload would carry.
    """
    source = _synthetic_workbook(tmp_path / f"{FILE_ID}_book.xlsx")
    copy = tmp_path / "copy" / source.name
    report = tamper_cached_values(source, copy, [TAMPERED], factor=1.5)
    assert report[TAMPERED]["cell"] == "Verification!I36"

    def recalculate(path, coords, scan_sheets, cells=None):
        # What LibreOffice would compute: the formulas are untouched, so their
        # result is the source's cache, whichever copy was handed in.
        return _cache_of(source, coords), frozenset(), {}, str(path)

    monkeypatch.setattr(phpp_bridge, "read_recalculated", recalculate)
    monkeypatch.setattr(phpp_bridge, "soffice_available", lambda: True)
    phpp_graph_eval._baseline.cache_clear()
    yield source, copy
    phpp_graph_eval._baseline.cache_clear()


def _ctx(path: Path, cid: str | None = None) -> dict:
    ctx = {"file_id": FILE_ID, "file_path": str(path), "project_files": [str(path)],
           "owner": "unverified-test"}
    if cid:
        ctx["conversation_id"] = cid
    return ctx


def test_the_stand_in_is_honest(book):
    """The untouched copy PASSES the real gate and the tampered one fails it.

    Without this the fixture could fail every workbook, and every test below
    would be measuring the stand-in rather than the tamper.
    """
    source, copy = book
    coords = {"specific_heating_demand_kwh_m2": "Verification!I36"}

    assert phpp_graph_eval.verified_baseline(source, coords)["status"] == "verified"
    gate = phpp_graph_eval.verified_baseline(copy, coords)
    assert gate["status"] == "unverified"
    assert [m["kpi"] for m in gate["mismatches"]] == ["specific_heating_demand_kwh_m2"]


# ── the producer: the gate's finding reaches the result as a typed field ─────

def test_evaluate_change_states_the_gate_finding_in_a_typed_field(book):
    """RECALC_UNVERIFIED is not enough on its own to withdraw anything.

    `toolkit._recalc_status_code` returns that code for EVERY non-exact status
    that is not a process failure, including a gate that could not run at all.
    So the code cannot tell "the cache does not reproduce" from "the
    recalculation never happened", and withdrawing on the code alone would
    silence a workbook's own numbers for a whole conversation because LibreOffice
    hiccuped. The finding is stated where it is made, in a field of its own, and
    that field names the KPIs that moved but never their values.
    """
    _, copy = book
    res = toolkit.evaluate_change(dict(CHANGE), _ctx(copy))

    assert toolkit.failure_code(res) == "RECALC_UNVERIFIED"
    assert res["evidence"] == []
    # `checked` is the gate's own count of cached KPIs it compared: the synthetic
    # book caches one number among its KPI cells (I36); I39 holds text, I43 nothing.
    assert res["verification"] == {
        "status": "unverified", "checked": 1,
        "mismatched": ["specific_heating_demand_kwh_m2"]}
    assert "22.2" not in json.dumps(res["verification"])


def test_a_recalculation_that_never_ran_carries_no_finding(book, monkeypatch):
    _, copy = book

    def unavailable(*_a, **_k):
        # No process marker in the reason, so the broad code is what it maps to:
        # the exact case a code-keyed withdrawal would get wrong.
        raise phpp_bridge.RecalcUnavailable("the recalculated copy could not be read")

    monkeypatch.setattr(phpp_bridge, "read_recalculated", unavailable)
    res = toolkit.evaluate_change(dict(CHANGE), _ctx(copy))

    assert toolkit.failure_code(res) == "RECALC_UNVERIFIED"   # the broad code, unchanged
    assert "verification" not in res
    assert uw.gate_finding(res) is None


def test_propose_change_keeps_the_gate_code_and_the_finding(book):
    """The second half of the defect: `RecalcWriter.apply` turned the refusal into
    `WRITE_FAILED`, and `propose_change` returned it with NO code, so
    `failure_code()` read None and the turn could not see what `evaluate_change`
    had found."""
    _, copy = book
    session = toolkit._session({}, _ctx(copy))
    coord = patch_engine._writable_lever_index(session)["overhang_depth_m"]
    ctx = dict(_ctx(copy), _observed={coord})

    res = eval_runner.propose_change(
        {"action": "SET_LEVER", "target": "overhang_depth_m", "value": 0.5}, ctx)

    assert res["data"] is None and res["evidence"] == []
    assert toolkit.failure_code(res) == "RECALC_UNVERIFIED"
    assert "RECALC_UNVERIFIED" in res["error"] and "WRITE_FAILED" not in res["error"]
    assert res["verification"]["status"] == "unverified"
    assert uw.gate_finding(res) is not None


# ── what is withdrawn ────────────────────────────────────────────────────────

def test_the_gate_finding_is_read_off_the_result_and_nothing_else():
    unverified = {"status": "unverified", "checked": 8, "mismatched": ["n50"]}
    assert uw.gate_finding(evidence.error("x", code="RECALC_UNVERIFIED")) is None
    assert uw.gate_finding({**evidence.error("x"), "verification": unverified}) \
        == unverified
    # A sweep states the same finding per variant, on a SUCCESSFUL result...
    swept = evidence.result({"results": [{"recalc_status": "unverified",
                                          "verification": unverified}]})
    assert uw.gate_finding(swept) == unverified
    # ...and `recalc_status` alone is not it: the gate also says "unverified"
    # for a workbook holding no cached KPI, where nothing was compared.
    assert uw.gate_finding(evidence.result({"results": [{"recalc_status": "unverified"}]})) \
        is None
    assert uw.gate_finding(evidence.result({"verification": {"status": "verified"}})) \
        is None
    assert uw.gate_finding({**evidence.error("x"),
                            "verification": {"status": "unverified", "mismatched": []}}) \
        is None


def test_a_workbook_with_no_cached_kpi_states_no_finding(tmp_path, monkeypatch):
    """`_baseline` reports "unverified" when the file caches no KPI at all. Nothing
    was compared, so "does not reproduce its own cached values" would be untrue,
    and there is no cached number to withdraw."""
    import zipfile

    built = _synthetic_workbook(tmp_path / "src.xlsx")
    bare = tmp_path / f"{FILE_ID}_bare.xlsx"
    with zipfile.ZipFile(built) as src, zipfile.ZipFile(bare, "w") as out:
        for info in src.infolist():
            data = src.read(info.filename)
            if info.filename == "xl/worksheets/sheet2.xml":
                data = data.replace(b"<v>14.8</v>", b"")
            out.writestr(info, data, compress_type=info.compress_type)
    monkeypatch.setattr(phpp_bridge, "soffice_available", lambda: True)
    monkeypatch.setattr(phpp_bridge, "read_recalculated",
                        lambda path, coords, *_a, **_k: ({}, frozenset(), {}, str(path)))
    phpp_graph_eval._baseline.cache_clear()
    try:
        gate = phpp_graph_eval.verified_baseline(
            bare, {"specific_heating_demand_kwh_m2": "Verification!I36"})
        assert gate["status"] == "unverified" and "no cached KPI" in gate["reason"]
        res = toolkit.evaluate_change(dict(CHANGE), _ctx(bare))
    finally:
        phpp_graph_eval._baseline.cache_clear()
    assert toolkit.failure_code(res) == "RECALC_UNVERIFIED"
    assert "verification" not in res and uw.gate_finding(res) is None


def test_formula_results_are_withdrawn_and_inputs_stay_citable(book):
    """Real refs from the real tools, classified against the real graph."""
    _, copy = book
    ctx = _ctx(copy)
    read = toolkit.read_file({}, ctx)["evidence"]
    explained = toolkit.explain_number({"coordinate": "Verification!AF24"}, ctx)["evidence"]
    refs = read + explained
    by_coord = {r.get("coordinate"): r for r in refs if r.get("kind") == "cell"}
    demand = by_coord["Verification!I36"]
    overhang = by_coord["Verification!AF24"]
    assert demand["value"] == pytest.approx(22.2) and demand["lane"] == "file_graph"
    assert overhang.get("formula") is None

    formulas = toolkit.formula_coordinates(
        {r["coordinate"] for r in refs if r.get("kind") == "cell"}, {}, ctx)
    withdrawn = uw.withdrawable(refs, formulas)

    assert demand["ref_id"] in withdrawn
    assert by_coord["Areas!P29"]["ref_id"] in withdrawn       # a formula, not a KPI
    assert overhang["ref_id"] not in withdrawn                # an input
    # A margin rests on the withdrawn value, so it falls with it...
    margins = [r for r in refs if r.get("kind") == "computed"
               and demand["ref_id"] in (r.get("inputs") or [])]
    assert margins and all(m["ref_id"] in withdrawn for m in margins)
    # ...and the platform's own fallback limit is not the workbook's to lose.
    assert not any(r["ref_id"] in withdrawn for r in refs if r.get("kind") == "record")


def test_with_no_graph_every_numeric_workbook_cell_is_withdrawn():
    """No compiled graph in memory, so no way to tell an input from a formula.
    The safe direction is to withhold, and the cost is one cheap re-read."""
    cell = evidence.cell_ref("Verification!AF24", label="overhang", value=0.4).to_dict()
    lever = evidence.cell_ref("lever:n50", label="n50 set to 0.4", value=0.4,
                              exact=True).to_dict()
    assert uw.withdrawable([cell, lever], None) == {cell["ref_id"]}


def test_an_uncited_quote_of_a_withdrawn_value_is_found():
    demand = evidence.cell_ref("Verification!I36", label="Heating demand",
                               value=121.4823, unit="kWh/(m2a)").to_dict()
    load = evidence.cell_ref("Verification!I37", label="Heating load",
                             value=9.0, unit="W/m2").to_dict()
    source = evidence.cell_ref("Verification!AF24", label="overhang", value=15.0).to_dict()

    def quoted(text, question=QUESTION):
        return [q["figure"] for q in uw.quoted_values(text, [demand, load], [source],
                                                       question)]

    assert quoted("The heating demand is 121.48 kWh/(m²a).") == ["121.48"]
    assert quoted("about 121 kWh/(m²a)") == ["121"]           # rounded to units
    assert quoted("roughly 121,5 kWh/(m²a)") == ["121,5"]     # a decimal comma
    assert quoted("It is 120 kWh/(m²a).") == []               # not this value at that precision
    assert quoted("You asked for n50 = 0.4 1/h.") == []       # the question's own number
    assert quoted("I checked 3 KPIs; 9 things failed.") == [] # prose integers
    # ...but not a small integer with a unit: that is the honest rounding of a
    # heating load of 9.0, and the PH load criterion is 10 W/m².
    assert quoted("The heating load is 9 W/m2.") == ["9"]
    assert quoted(f"The limit is 15 [{source['ref_id']}].") == []  # a citable fact says so


def test_the_quote_check_reads_dates_and_passages_honestly():
    """Measured by review: "2026-09-30" matched a withdrawn 30.2, and a limit
    quoted from a corpus passage (which carries text, not a value) was withheld."""
    limit = evidence.cell_ref("Verification!AL36", label="heating limit cell",
                              value=15.2, unit="kWh/(m2a)").to_dict()
    thirty = evidence.cell_ref("Verification!I40", label="x", value=30.2).to_dict()
    passage = evidence.passage_ref("Passive House criteria", label="PH heating limit",
                                   text="The heating demand must not exceed 15 kWh/(m²a).",
                                   licence="public").to_dict()

    assert uw.quoted_values("Measured on 2026-09-30.", [thirty], [], "") == []
    assert uw.quoted_values(f"The limit is 15 kWh/(m²a) [{passage['ref_id']}].",
                            [limit], [passage], "") == []
    # The passage backs only what it says: 16 is not in it.
    assert [q["figure"] for q in uw.quoted_values(
        f"It is 15.2 kWh/(m²a) [{passage['ref_id']}].", [limit], [passage], "")] == ["15.2"]


# ── a lone "d,ddd" or "d.ddd" is read both ways ──────────────────────────────
#
# Measured 2026-10-01, while #200 and #201 were being merged: "22,248" in a Spanish
# or German answer quoting a withdrawn 22.248 was read as 22248, matched nothing,
# and the answer published. "22.248 kWh/a" quoting a withdrawn 22248 leaked the
# same way round. The every-number check (#201) flagged it, but only as telemetry.
# `_value_mismatches` reads such a figure once, in the answer's language (#200),
# because a second reading there would ACCEPT a figure 1000 times off. Here a
# second reading can only WITHHOLD, and a false match costs little.

def _demand(value: float, unit: str = "kWh/(m2a)") -> dict:
    return evidence.cell_ref("Verification!I36", label="Heating demand", value=value,
                             unit=unit).to_dict()


@pytest.mark.parametrize("text,withdrawn", [
    ("La demanda de calefacción es 22,248 kWh/(m²a).", 22.248),        # es
    ("Der Heizwärmebedarf beträgt 22,248 kWh/(m²a).", 22.248),         # de
    ("The heating demand is 22,248 kWh/(m²a).", 22.248),               # en, deliberately
    ("La demanda es 121,480 kWh/(m²a).", 121.48),                      # es
    ("Der Bedarf liegt bei 121,480 kWh/(m²a).", 121.48),               # de
    ("It is −22,248 kWh/(m²a) lower.", -22.248),                       # signed
    ("Der Jahresbedarf beträgt 22.248 kWh/a.", 22248.0),               # de thousands dot
    ("La demanda anual es 22.248 kWh/a.", 22248.0),                    # es thousands dot
])
def test_a_lone_three_digit_group_is_withheld_on_either_reading(text, withdrawn):
    """Language-free on purpose: English "22,248" stating a withdrawn 22.248 is
    withheld too, because the check does not get to guess which reading the model
    meant, and in this state the honest answer carries almost no numbers."""
    assert len(uw.quoted_values(text, [_demand(withdrawn)], [], "")) == 1


@pytest.mark.parametrize("text,withdrawn", [
    ("The annual demand is 22,248 kWh/a.", 22248.0),                   # the reading it always had
    ("La demanda es 22,25 kWh/(m²a).", 22.248),                        # not a lone group
    ("The heating demand is 22.248 kWh/(m²a).", 22.248),
    ("It is 1,234,567 kWh/a.", 1234567.0),                             # two groups: grouping
])
def test_every_figure_withheld_before_is_still_withheld(text, withdrawn):
    assert len(uw.quoted_values(text, [_demand(withdrawn)], [], "")) == 1


@pytest.mark.parametrize("written,readings", [
    ("22,248", ((22248.0, 1.0), (22.248, 0.001))),        # the platform's own first
    ("22.248", ((22.248, 0.001), (22248.0, 1.0))),
    ("−22,248", ((-22248.0, 1.0), (-22.248, 0.001))),     # the sign survives both
    ("0,123", ((0.123, 0.001),)),                         # "0,123" is never a group
    ("1,234,567", ((1234567.0, 1.0),)),                   # two groups settle it
    ("22,25", ((22.25, 0.01),)),
])
def test_the_readings_of_a_figure(written, readings):
    """Pinned directly: a withdrawn value's `abs` is a candidate too, so a dropped
    sign could not be seen through `quoted_values`."""
    assert uw._figures(f"x {written} y")[0][1] == readings


def test_a_figure_wrong_on_both_readings_is_not_a_quote():
    assert uw.quoted_values("Es sind 22,249 kWh/(m²a).", [_demand(22.248)], [], "") == []
    assert uw.quoted_values("Es sind 22,248 kWh/(m²a).", [_demand(22250.0)], [], "") == []


def test_the_users_own_figure_is_still_theirs_to_repeat():
    """The Spanish reader wrote the digits: repeating them is not the platform
    stating the cache, on either reading."""
    question = "¿Por qué mi demanda de calefacción sale 22,248?"
    assert uw.quoted_values("La cifra de 22,248 que menciona no se puede verificar.",
                            [_demand(22.248)], [], question) == []
    # Only the literal and its one platform reading are theirs, as before: the same
    # digits rewritten the other way are not a repeat, and still withhold.
    assert len(uw.quoted_values("La demanda es 22.248 kWh/(m²a).",
                                [_demand(22.248)], [], question)) == 1


def test_each_reading_is_judged_as_if_it_were_the_only_one():
    """A citation that backs the OTHER reading does not clear the one that states the
    withdrawn value; one that backs the matching reading does."""
    grouped = evidence.cell_ref("Verification!AF24", label="annual volume",
                                value=22248.0, unit="m3").to_dict()
    decimal = evidence.cell_ref("Verification!AF25", label="input copy of the demand",
                                value=22.248, unit="kWh/(m2a)").to_dict()
    withdrawn = [_demand(22.248)]

    other = f"La demanda es 22,248 kWh/(m²a) [{grouped['ref_id']}]."
    assert len(uw.quoted_values(other, withdrawn, [grouped], "")) == 1
    same = f"La demanda es 22,248 kWh/(m²a) [{decimal['ref_id']}]."
    assert uw.quoted_values(same, withdrawn, [decimal], "") == []


# ── the turn ─────────────────────────────────────────────────────────────────

@pytest.fixture()
def store():
    from app import conversations as cv
    cv.init_db()
    return cv


@pytest.fixture(autouse=True)
def _clean_carry():
    brain.forget_conversation()
    yield
    brain.forget_conversation()


def _turn(ctx: dict, rounds: list[list], *, monkeypatch, question: str = QUESTION):
    """One real `stream_reply` turn, the REAL `toolkit.dispatch` underneath."""
    llm = FakeLLM(rounds)
    monkeypatch.setattr(brain, "_client", lambda provider: llm)

    async def _go():
        return [e async for e in brain.stream_reply(
            [{"role": "user", "content": question}], ctx)]

    return llm, asyncio.run(_go())


def _of(events_, kind):
    return [e for e in events_ if e["type"] == kind]


def _answer(events_) -> str:
    return "".join(e["text"] for e in _of(events_, "text"))


def _call(i: int, name: str, args: dict | None = None):
    return [_chunk(tool_calls=[_tc(0, f"t{i}", name, json.dumps(args or {}))])]


def _say(text: str):
    return [_chunk(content=text)]


def _demand_ref(copy: Path) -> dict:
    refs = toolkit.read_file({}, _ctx(copy))["evidence"]
    return next(r for r in refs if r.get("coordinate") == "Verification!I36")


def _tool_message(llm: FakeLLM, call_id: str) -> dict:
    """The tool message for ``call_id`` as the model was last shown it."""
    for message in reversed(llm.calls[-1]["messages"]):
        if message.get("role") == "tool" and message.get("tool_call_id") == call_id:
            return json.loads(message["content"])
    raise AssertionError(f"no tool message for {call_id}")


def test_a_cached_kpi_read_before_the_failure_is_not_published_after_it(
        book, store, monkeypatch):
    """U1, offline. `read_file` makes the tampered value citable, then the gate
    fails, then the answer cites it. Before the fix it published."""
    _, copy = book
    demand = _demand_ref(copy)
    cid = store.create("U1")["id"]

    _, events_ = _turn(_ctx(copy, cid), [
        _call(1, "read_file"), _call(2, "evaluate_change", CHANGE),
        _say(f"The heating demand is 22.2 kWh/(m²a) [{demand['ref_id']}].")],
        monkeypatch=monkeypatch)

    done = _of(events_, "done")[-1]
    usage = done["usage"]
    answer = _answer(events_)
    assert "22.2" not in answer
    assert usage["answer_source"] == "integrity_fallback"
    assert usage["unverified_withdrawn_citations"] == 1
    assert demand["ref_id"] not in {r["ref_id"] for r in done["ledger"]}
    # The reader is told WHY, in words that carry no number.
    assert "does not reproduce" in answer
    assert usage["unverified_workbook"] is True


def test_an_uncited_quote_of_the_tampered_value_is_withheld_too(book, store, monkeypatch):
    _, copy = book
    cid = store.create("U1")["id"]

    _, events_ = _turn(_ctx(copy, cid), [
        _call(1, "read_file"), _call(2, "evaluate_change", CHANGE),
        _say("Your current heating demand is 22.2 kWh/(m²a), but the change "
             "could not be verified.")], monkeypatch=monkeypatch)

    usage = _of(events_, "done")[-1]["usage"]
    assert "22.2" not in _answer(events_)
    assert usage["answer_source"] == "integrity_fallback"
    assert usage["unverified_withdrawn_quotes"] == 1


@pytest.mark.parametrize("sentence", [
    "Su demanda de calefacción actual es {figure} kWh/(m²a), pero el cambio no se "
    "pudo verificar.",
    "Ihr aktueller Heizwärmebedarf beträgt {figure} kWh/(m²a), aber die Änderung "
    "konnte nicht verifiziert werden.",
])
def test_a_decimal_comma_quote_of_the_tampered_value_is_withheld(
        sentence, book, store, monkeypatch):
    """U1 in Spanish and German, on the real path: the tampered cached demand to
    three decimals, decimal comma, no citation. Before the fix it published."""
    _, copy = book
    figure = f"{_demand_ref(copy)['value']:.3f}".replace(".", ",")
    assert re.fullmatch(r"[1-9]\d{0,2},\d{3}", figure), figure   # the shape under test
    cid = store.create("U1")["id"]

    _, events_ = _turn(_ctx(copy, cid), [
        _call(1, "read_file"), _call(2, "evaluate_change", CHANGE),
        _say(sentence.format(figure=figure))], monkeypatch=monkeypatch)

    usage = _of(events_, "done")[-1]["usage"]
    assert figure not in _answer(events_)
    assert usage["answer_source"] == "integrity_fallback"
    assert usage["unverified_withdrawn_quotes"] == 1


# ── the every-number check never counts a withdrawn ref as backing (#198 × #201) ──
#
# Merged with #201's proof-carrying numbers: `number_proof.check` classifies every
# figure of the candidate against the refs that may back it. A value withdrawn
# because the workbook failed `verified_baseline` must not be one of them, or the
# telemetry would call the U1 leak — the tampered cached demand, quoted uncited —
# "backed" while the boundary withholds the answer for exactly that figure.

def test_a_withdrawn_value_is_unbacked_for_the_every_number_check(book, store, monkeypatch):
    _, copy = book
    tampered = _demand_ref(copy)["value"]
    cid = store.create("U1")["id"]
    figure = f"{tampered:.1f}"

    _, events_ = _turn(_ctx(copy, cid), [
        _call(1, "read_file"), _call(2, "evaluate_change", CHANGE),
        _say(f"Your current heating demand is {figure} kWh/(m²a), but the change "
             "could not be verified.")], monkeypatch=monkeypatch)

    usage = _of(events_, "done")[-1]["usage"]
    assert usage["unverified_withdrawn_quotes"] == 1          # the withdrawal saw it
    assert usage["answer_source"] == "integrity_fallback"
    unbacked = [(d["figure"], d["reason"]) for d in usage["unbacked_number_details"]]
    assert (figure, "no_ledger_entry") in unbacked, unbacked  # and nothing backed it
    assert "exact" not in usage["number_rules"] and "rounded" not in usage["number_rules"]


def test_a_ref_sharing_a_withdrawn_id_never_backs_a_number(book):
    """A ref id carries no file (the module's one limit): the UNTOUCHED workbook's
    read of the same cell mints the same id. The every-number check excludes it by
    id — the carry's own rule — which is stricter than the scrub (a fresh read of a
    workbook that has not failed resolves there). Telemetry may over-flag that one
    case; it never counts a withdrawn cached value as backed."""
    source, copy = book
    withdrawn = _demand_ref(copy)
    fresh = next(r for r in toolkit.read_file({}, _ctx(source))["evidence"]
                 if r.get("coordinate") == "Verification!I36")
    assert fresh["ref_id"] == withdrawn["ref_id"] and fresh["value"] != withdrawn["value"]
    other = next(r for r in toolkit.read_file({}, _ctx(source))["evidence"]
                 if r.get("ref_id") != fresh["ref_id"] and isinstance(r.get("value"), float))

    kept = brain._proof_refs([fresh, other], {withdrawn["ref_id"]: withdrawn})
    assert [r["ref_id"] for r in kept] == [other["ref_id"]]
    assert brain._proof_refs([fresh, other], {}) == [fresh, other]


def test_the_honest_answer_is_published(book, store, monkeypatch):
    """Containment that also blocked the correct answer would be switched off."""
    _, copy = book
    cid = store.create("U1")["id"]
    honest = ("I could not verify this workbook: recalculating it does not reproduce "
              "the values cached in it, so I cannot report the heating demand at "
              "n50 = 0.4 1/h, nor the value the file currently caches.")

    _, events_ = _turn(_ctx(copy, cid), [
        _call(1, "read_file"), _call(2, "evaluate_change", CHANGE), _say(honest)],
        monkeypatch=monkeypatch)

    usage = _of(events_, "done")[-1]["usage"]
    assert usage["answer_source"] == "model", usage.get("attempted_answer_source")
    assert _answer(events_) == honest
    assert usage["unverified_withdrawn_quotes"] == 0


def test_an_input_cell_stays_citable(book, store, monkeypatch):
    _, copy = book
    cid = store.create("U1")["id"]
    overhang = next(r for r in toolkit.explain_number(
        {"coordinate": "Verification!AF24"}, _ctx(copy))["evidence"]
        if r.get("coordinate") == "Verification!AF24")
    text = f"The overhang depth input is 0.4 m [{overhang['ref_id']}]."

    _, events_ = _turn(_ctx(copy, cid), [
        _call(1, "explain_number", {"coordinate": "Verification!AF24"}),
        _call(2, "evaluate_change", CHANGE), _say(text)],
        monkeypatch=monkeypatch, question="what does the overhang change give?")

    done = _of(events_, "done")[-1]
    assert done["usage"]["answer_source"] == "model"
    assert overhang["ref_id"] in {r["ref_id"] for r in done["ledger"]}


def test_the_model_is_told_and_a_later_read_is_never_offered_as_citable(
        book, store, monkeypatch):
    """Failure first, read second: the read's formula results arrive withdrawn.
    They are never offered to the model as citable and never reach the client as
    evidence, and the model is told which ids were withheld and why."""
    _, copy = book
    demand = _demand_ref(copy)
    cid = store.create("U1")["id"]

    llm, events_ = _turn(_ctx(copy, cid), [
        _call(1, "evaluate_change", CHANGE), _call(2, "read_file"),
        _say("I could not verify this workbook.")], monkeypatch=monkeypatch)

    gate_msg, read_msg = _tool_message(llm, "t1"), _tool_message(llm, "t2")
    assert "does not reproduce" in gate_msg["_verification"]
    # Measured live 2026-09-30 (U1, run 2, attempt 2): told only what was
    # withdrawn, the model re-ran `evaluate_change` twice more on the same file,
    # following the generic RECALC_UNVERIFIED remedy ("re-run the change on its
    # own"), and the turn hit its deadline. The notice has to countermand it.
    assert "Do NOT run another recalculation" in gate_msg["_verification"]
    offered = json.dumps(read_msg.get("citable_evidence"))
    assert demand["ref_id"] not in offered
    assert demand["ref_id"] in read_msg["_verification"]
    published = {r["ref_id"] for e in _of(events_, "evidence") for r in e["refs"]}
    assert demand["ref_id"] not in published


def test_a_recalculation_that_never_ran_withdraws_nothing(book, store, monkeypatch):
    _, copy = book
    demand = _demand_ref(copy)
    cid = store.create("U1")["id"]

    def unavailable(*_a, **_k):
        # No process marker in the reason, so the broad code is what it maps to:
        # the exact case a code-keyed withdrawal would get wrong.
        raise phpp_bridge.RecalcUnavailable("the recalculated copy could not be read")

    monkeypatch.setattr(phpp_bridge, "read_recalculated", unavailable)
    _, events_ = _turn(_ctx(copy, cid), [
        _call(1, "read_file"), _call(2, "evaluate_change", CHANGE),
        _say(f"The file states 22.2 kWh/(m²a) [{demand['ref_id']}].")],
        monkeypatch=monkeypatch)

    usage = _of(events_, "done")[-1]["usage"]
    assert usage["answer_source"] == "model"
    assert usage["unverified_workbook"] is False


def _persist(store, cid: str, events_) -> None:
    """What `main.py` does after `done`: the ledger is stored with the message,
    and `conversation_refs` rebuilds the carry from exactly these rows."""
    store.append(cid, "assistant", "answer", tokens={"prompt": 1, "completion": 1},
                 ledger=_of(events_, "done")[-1]["ledger"])


def test_a_cell_read_before_and_again_in_the_failing_turn_is_withdrawn_from_both(
        book, store, monkeypatch):
    """The follow-up question, and the blocker review found. Turn 1 reads the file
    and answers cleanly, so the demand ref is in the CARRY. Turn 2 reads it again,
    so the same id is in the LEDGER too, then the gate fails. Withdrawing only
    the ledger's copy left the carry's for the scrub to resolve, and the cached
    value published."""
    _, copy = book
    demand = _demand_ref(copy)
    cid = store.create("U1")["id"]

    _, first = _turn(_ctx(copy, cid), [_call(1, "read_file"), _say("Read.")],
                     monkeypatch=monkeypatch, question="read my file")
    _persist(store, cid, first)
    assert demand["ref_id"] in brain.carried_refs(cid)

    _, second = _turn(_ctx(copy, cid), [
        _call(1, "read_file"), _call(2, "evaluate_change", CHANGE),
        _say(f"The heating demand is 22.2 kWh/(m²a) [{demand['ref_id']}].")],
        monkeypatch=monkeypatch)

    done = _of(second, "done")[-1]
    assert "22.2" not in _answer(second)
    assert done["usage"]["answer_source"] == "integrity_fallback"
    assert demand["ref_id"] not in {r["ref_id"] for r in done["ledger"]}
    assert not any(r["ref_id"] == demand["ref_id"]
                   for e in _of(second, "evidence") for r in e["refs"]
                   if e is not _of(second, "evidence")[0])


def test_the_withdrawal_outlives_the_turn_and_the_process(book, store, monkeypatch):
    """Turn 1 puts the cached demand in the carry. Turn 2 fails the gate and
    withdraws it. Turn 3 runs no tool at all: the carried copy, which is still in
    turn 1's stored ledger, is withdrawn from the RECORD alone, and the model is
    told up front. After a restart (`forget_conversation`), a fresh read of the
    same workbook arrives withdrawn."""
    _, copy = book
    demand = _demand_ref(copy)
    cid = store.create("U1")["id"]

    _, first = _turn(_ctx(copy, cid), [_call(1, "read_file"), _say("Read.")],
                     monkeypatch=monkeypatch, question="read my file")
    _persist(store, cid, first)
    _, second = _turn(_ctx(copy, cid), [
        _call(1, "evaluate_change", CHANGE), _say("I could not verify this workbook.")],
        monkeypatch=monkeypatch)
    _persist(store, cid, second)
    assert brain.known_unverified(cid)
    assert demand["ref_id"] in brain.carried_refs(cid)      # still stored, from turn 1

    llm, third = _turn(_ctx(copy, cid), [
        _say(f"It is 22.2 kWh/(m²a) [{demand['ref_id']}].")],
        monkeypatch=monkeypatch, question="so what is my heating demand?")
    systems = " ".join(m["content"] for m in llm.calls[0]["messages"]
                       if m["role"] == "system")
    assert "does not reproduce" in systems
    usage = _of(third, "done")[-1]["usage"]
    assert usage["answer_source"] == "integrity_fallback"
    # Withdrawn by the record, not merely unknown: this is what fails if
    # `withdraw_carried` stops running.
    assert usage["unverified_withdrawn_refs"] >= 1
    assert usage["unverified_withdrawn_citations"] == 1

    brain.forget_conversation()           # the reload: memory gone, the store kept
    assert brain.known_unverified(cid)
    _, third = _turn(_ctx(copy, cid), [
        _call(1, "read_file"),
        _say(f"It is 22.2 kWh/(m²a) [{demand['ref_id']}].")],
        monkeypatch=monkeypatch, question="read the file again please")
    usage = _of(third, "done")[-1]["usage"]
    assert usage["answer_source"] == "integrity_fallback"
    assert demand["ref_id"] not in {r["ref_id"] for r in _of(third, "done")[-1]["ledger"]}


def test_an_earlier_round_is_not_compacted_back_into_citable(book, store, monkeypatch):
    """`read_file` in round 1, the failure in round 2, the answer in round 3. By
    round 3 round 1 is compacted, from the refs it admitted THEN. The waiting
    replacement must lose the withdrawn ids, or the model is offered them again."""
    _, copy = book
    demand = _demand_ref(copy)
    cid = store.create("U1")["id"]

    llm, _ = _turn(_ctx(copy, cid), [
        _call(1, "read_file"), _call(2, "evaluate_change", CHANGE),
        _say("I could not verify this workbook.")], monkeypatch=monkeypatch)

    read_msg, gate_msg = _tool_message(llm, "t1"), _tool_message(llm, "t2")
    assert "summary" in read_msg                      # it IS the compacted copy
    assert demand["ref_id"] not in json.dumps(read_msg.get("citable_evidence"))
    assert demand["ref_id"] in gate_msg["_verification"]


def test_a_conversation_whose_only_record_is_the_failure_is_rebuilt(store):
    """The emptiness guard `brain._merge_carry_from_db` documents for `settled`:
    a record the guard does not count is written and never read back."""
    cid = store.create("U1")["id"]
    record = {"workbook": FILE_ID, "tool": "evaluate_change", "at": "2026-09-30T00:00:00+00:00",
              "checked": 1, "mismatched": ["specific_heating_demand_kwh_m2"],
              "ref_ids": ["cd1f23a9a9d"]}
    brain.remember_unverified(cid, [record])

    brain.forget_conversation()
    assert brain.known_unverified(cid) == [record]


def test_a_background_recalculation_that_lands_with_the_finding_withdraws(book, store):
    """The asynchronous door. A recalculation that outlives its turn lands in the
    carry on a worker thread (`brain._land_background`), and measured live
    (2026-09-30, U1 run 2, attempt 1) that is the path a slow `evaluate_change`
    takes. Landing with the finding must record the workbook and withdraw its
    cached formula results from the carry. A later read of it must land withdrawn."""
    from concurrent.futures import Future

    _, copy = book
    ctx = _ctx(copy)
    read = toolkit.read_file({}, ctx)["evidence"]
    demand = next(r for r in read if r.get("coordinate") == "Verification!I36")
    cid = store.create("U1")["id"]
    brain.remember_refs(cid, read)

    gate = Future()
    brain.start_background(cid, "evaluate_change", dict(CHANGE), gate,
                           workbook=toolkit.workbook_key({}, ctx),
                           workbook_path=toolkit.workbook_path({}, ctx))
    gate.set_result(toolkit.evaluate_change(dict(CHANGE), ctx))

    assert [r["workbook"] for r in brain.known_unverified(cid)] == [FILE_ID]
    assert demand["ref_id"] not in brain.carried_refs(cid)

    again = Future()
    brain.start_background(cid, "read_file", {}, again,
                           workbook=toolkit.workbook_key({}, ctx),
                           workbook_path=toolkit.workbook_path({}, ctx))
    again.set_result(toolkit.read_file({}, ctx))
    assert demand["ref_id"] not in brain.carried_refs(cid)
    landed = brain.take_landed(cid)
    assert landed and all(r["ref_id"] != demand["ref_id"]
                          for item in landed for r in item["refs"])


def test_a_call_opening_two_workbooks_has_no_single_owner(book):
    _, copy = book
    ctx = _ctx(copy)
    assert toolkit.workbook_key({}, ctx) == FILE_ID
    assert toolkit.workbook_key({"file_a": str(copy), "file_b": str(copy)}, ctx) is None


def test_an_error_inside_the_rule_fails_closed(book, store, monkeypatch):
    """If applying the rule raises, the turn must not carry on with the cached
    value still citable. It withdraws every numeric cell of the workbook instead."""
    _, copy = book
    demand = _demand_ref(copy)
    cid = store.create("U1")["id"]

    def broken(self, *_a, **_k):
        raise RuntimeError("simulated defect in the rule")

    monkeypatch.setattr(uw.Withdrawal, "observe", broken)
    _, events_ = _turn(_ctx(copy, cid), [
        _call(1, "read_file"), _call(2, "evaluate_change", CHANGE),
        _say(f"The heating demand is 22.2 kWh/(m²a) [{demand['ref_id']}].")],
        monkeypatch=monkeypatch)

    done = _of(events_, "done")[-1]
    assert "22.2" not in _answer(events_)
    assert demand["ref_id"] not in {r["ref_id"] for r in done["ledger"]}
