"""T4b — the failure code on the wire, and the three things it must not change.

Wave 1's claim is that a tool failure stops being only a sentence. What makes
that worth having is not the code itself but the guarantees around it, so this
module tests the guarantees first and the feature second:

1. **The dedupe key does not move.** ``brain._FailureLog`` keys the ban-after-N
   rule, the identical-call refusal and the dead-end learning on a clipped copy
   of ``res["error"]``. When the loop force-answers is measured, tuned behaviour;
   a wave that changed both the taxonomy and the key at once would make any
   regression unattributable. Every coded site's message is therefore pinned here
   BYTE FOR BYTE — not "contains", not "startswith".
2. **The remedy lives at the model boundary only.** ``guidance`` teaches
   (``_FailureLog.guidance``); ``error`` bans. A remedy inside the message would
   be inside the key.
3. **The code does not reach the model.** ``fs_policy``'s two refusal codes are
   deliberately indistinguishable to the model — that is what stops a probe
   learning whether a guessed path is another tenant's upload or nothing at all.
   The code goes to the client and to ``/ops/turns``; the model's copy is
   composed by ``brain._tool_message`` from four keys, and ``info`` is not one.

T4a owns the vocabulary (``evidence.ERROR_CODES``) and the remedy table
(``evidence.REMEDIES``); this module owns the wire field and the call sites, and
several tests below exist precisely to catch the two halves drifting apart.

Everything here is in-process: no workbook, no LibreOffice, no network.
"""
from __future__ import annotations

import inspect
import json
import re
from pathlib import Path

import pytest

from app import brain, evidence, events, fs_policy, toolkit


# The exact sentences the coded call sites emit. These are the dedupe keys, and
# a diff to any of them is a behaviour change in the loop, not a copy edit.
GRAPH_MESSAGE = "The formula graph for this workbook is not available."
FS_GUIDANCE = ("Tools default to the workbook this conversation is grounded in. "
               "Omit the path argument and call the tool again.")


# ── the wire ──────────────────────────────────────────────────────────────────

def test_tool_result_carries_the_code_when_the_failure_has_one():
    ev = events.tool_result("c1", "read_file", ok=False,
                            error_message=GRAPH_MESSAGE,
                            code="GRAPH_NOT_COMPILED")
    assert ev["type"] == "tool_result"
    assert ev["code"] == "GRAPH_NOT_COMPILED"
    assert ev["error"] == GRAPH_MESSAGE
    # A failure never carries evidence, code or not.
    assert ev["evidence"] == [] and ev["data"] is None


def test_tool_result_omits_the_key_rather_than_sending_null():
    """The rule that makes an additive field safe (``events.py``'s docstring): an
    event built without the field is BYTE-IDENTICAL to the one that shipped
    before the field existed. ``null`` would not be — a client switching on
    ``"code" in ev`` and one switching on ``ev.code`` would disagree."""
    without = events.tool_result("c1", "read_file", ok=False,
                                 error_message="Nothing to export.")
    assert "code" not in without
    assert without == events.tool_result("c1", "read_file", ok=False,
                                         error_message="Nothing to export.",
                                         code=None)
    assert '"code"' not in events.dumps(without)
    # And explicitly on the empty string, which is what a `.get("code") or ""`
    # caller in brain.py would hand us for an unclassified failure.
    assert "code" not in events.tool_result("c1", "x", ok=False,
                                            error_message="e", code="")


def test_a_successful_result_never_carries_a_code():
    """An outcome that succeeded has no failure to name. A client that saw a code
    beside a payload would have to decide which of the two to believe."""
    ev = events.tool_result("c1", "read_file", ok=True, data={"kpis": []},
                            code="GRAPH_NOT_COMPILED")
    assert "code" not in ev
    assert ev["data"] == {"kpis": []}


def test_the_eight_ndjson_types_are_still_eight():
    """The frozen half of the contract, asserted rather than trusted: this wave
    added a field, not a type."""
    assert set(events.EventType.__args__) == {
        "status", "reasoning", "text", "tool_call", "tool_result",
        "evidence", "error", "done",
    }


# ── one vocabulary, and it is not this module's ───────────────────────────────

def test_this_module_mints_no_codes_of_its_own():
    """The drift guard. `evidence.ERROR_CODES` is the union of CLAUDE.md's eight
    facts, `fs_policy`'s two and `patch_engine`'s seven; a second table in the
    biggest file in the service is how two spellings of one failure come to
    exist. Read from the source, so adding one here fails rather than ships."""
    src = Path(inspect.getfile(toolkit)).read_text(encoding="utf-8")
    assert not re.search(r"^(FAILURE_CODES|ERROR_CODES|REMEDIES)\s*[:=]", src,
                         re.MULTILINE)
    for code in re.findall(r'code="([A-Z_]+)"', src):
        assert code in evidence.ERROR_CODES, code


def test_the_fs_codes_are_the_fs_policy_constants():
    """Not strings that happen to match them today and drift tomorrow."""
    assert fs_policy.OWNER_SCOPE in evidence.ERROR_CODES
    assert fs_policy.FS_SANDBOX_DENIED in evidence.ERROR_CODES


# ── the remedy is at the model boundary, and only there ───────────────────────

def test_the_remedy_is_guidance_and_never_the_message():
    raw = evidence.error(GRAPH_MESSAGE, code="GRAPH_NOT_COMPILED")
    assert "guidance" not in raw          # `evidence.error` appends nothing
    res = toolkit._classify("read_file", raw)
    assert res["error"] == GRAPH_MESSAGE   # byte for byte: the dedupe key
    remedy = evidence.REMEDIES["GRAPH_NOT_COMPILED"]
    assert remedy in res["guidance"]
    assert remedy not in res["error"]


def test_a_site_with_its_own_guidance_keeps_it_and_gains_the_remedy():
    """Appended, never replaced: a site knows more about its own failure than a
    per-code default does, and the default is still worth having."""
    own = "The file may still be compiling, or it may not be a PHPP workbook."
    res = toolkit._classify("read_file", evidence.error(
        GRAPH_MESSAGE, code="GRAPH_NOT_COMPILED", guidance=own))
    assert res["guidance"].startswith(own)
    assert evidence.REMEDIES["GRAPH_NOT_COMPILED"] in res["guidance"]


def test_the_remedy_renders_the_same_way_every_time():
    """One renderer, byte-stable — the C3 rule, applied to this table too. Two
    spellings of one remedy would drift exactly as two vocabularies would."""
    with_own = toolkit._classify("read_file", evidence.error(
        GRAPH_MESSAGE, code="GRAPH_NOT_COMPILED", guidance="Own."))
    without = toolkit._classify("read_file", evidence.error(
        GRAPH_MESSAGE, code="GRAPH_NOT_COMPILED"))
    tail = f"Remedy: {evidence.REMEDIES['GRAPH_NOT_COMPILED']}."
    assert with_own["guidance"] == f"Own. {tail}"
    assert without["guidance"] == tail


#: (label, code, the site's own guidance) for every coded shape this module
#: produces. Grown by hand alongside the call sites — the source-derived gate
#: below keeps the GRAPH_NOT_COMPILED half honest.
CODED_SHAPES = [
    ("read_file", "GRAPH_NOT_COMPILED",
     "The file may still be compiling, or it may not be a PHPP workbook."),
    ("ten bare graph refusals", "GRAPH_NOT_COMPILED", ""),
    ("evaluate_change recalc gate", "RECALC_UNVERIFIED",
     "No KPI is reported, because an unverified one would be a guess."),
    # Composed by the real writer rather than transcribed, so the length this
    # test reasons about is the one production produces.
    ("evaluate_change broken slot", "BROKEN_WRITE_SLOT",
     "No KPI is reported: the numbers are arithmetic over a broken building. "
     "Do NOT repeat this exact change. " + toolkit._breakage_guidance({
         "slot_diagnosis": {"breaking": ["Variants!G614"],
                            "targets": ["a", "b", "c", "d"]},
         "unreadable_cells": {"by_sheet": {"Verification": 31,
                                           "Annual heating": 12}}})),
    ("_fs_refusal", fs_policy.OWNER_SCOPE, FS_GUIDANCE),
]


@pytest.mark.parametrize("label,code,own", CODED_SHAPES)
def test_the_remedy_never_costs_a_site_its_own_advice(label, code, own):
    """``_FailureLog.record`` clips the teaching hint to 220 characters. Because
    the remedy is APPENDED, the head is untouched — so either the hint gains the
    remedy, or (where the site's own guidance already ran past the clip) the hint
    is byte-identical to what it was. What must never happen is a site crossing
    the clip BECAUSE of the remedy, which would trade its own specific advice for
    the generic one. Measured 2026-08-28: growth is +62..+107 characters and no
    coded site crosses; this pins it so a longer remedy cannot quietly change it.
    """
    res = toolkit._classify("t", evidence.error(
        "m", code=code, guidance=own or None))
    after = res["guidance"]
    assert len(after) - len(own) <= 110, label
    if len(own) <= 220:
        assert len(after) <= 220, f"{label} crossed the 220-char hint clip"
        assert brain._clip(after, 220) == after
    else:
        # Already clipped before this wave; appending cannot change the head.
        assert brain._clip(after, 220) == brain._clip(own, 220)


def test_an_uncoded_failure_is_untouched():
    """The third state on the wire — a real failure nobody classified — must stay
    exactly what it was, or "uncoded" becomes its own silent behaviour change."""
    plain = evidence.error("Pass a `query`.")
    assert toolkit._classify("search_knowledge", plain) == \
           evidence.error("Pass a `query`.")
    assert "info" not in plain and "guidance" not in plain


def test_a_successful_result_is_never_remediated():
    ok = evidence.result({"rows": []}, [])
    assert toolkit._classify("read_file", ok) == evidence.result({"rows": []}, [])


# ── the dedupe key, which is what this wave promised not to touch ─────────────

def test_failure_ledger_dedupes_on_the_same_string_as_before():
    """THE guarantee. A coded, remediated result and the pre-wave uncoded one
    produce an identical ``_FailureLog`` state and an identical refusal sentence.

    Asserted on the refusal STRING because that is what the model is shown and
    what ends the retry: ``_FailureLog.refusal`` quotes ``att['error']`` verbatim.
    """
    args = {"coordinate": "Verification!I36"}
    coded = toolkit._classify("explain_number",
                              evidence.error(GRAPH_MESSAGE,
                                             code="GRAPH_NOT_COMPILED"))
    plain = evidence.error(GRAPH_MESSAGE)

    a, b = brain._FailureLog(), brain._FailureLog()
    a.record("explain_number", args, str(coded.get("error")),
             str(coded.get("guidance") or ""))
    b.record("explain_number", args, str(plain.get("error")), "")

    assert a.attempts["explain_number"][0]["error"] == \
           b.attempts["explain_number"][0]["error"] == GRAPH_MESSAGE
    assert a.attempts["explain_number"][0]["key"] == \
           b.attempts["explain_number"][0]["key"]
    assert a.refusal("explain_number", args) == b.refusal("explain_number", args)
    assert a.banned == b.banned
    assert (a.failures, a.dead_ends) == (b.failures, b.dead_ends)


def test_the_code_does_not_change_when_an_argument_gets_banned():
    """The ban is what decides force-answering, so it is checked on the mechanism
    and not only on the first record: three coded failures differing in one
    optional argument ban that argument at exactly the same call as three uncoded
    ones did."""
    def run(make):
        log = brain._FailureLog()
        for depth in (1, 2, 3):
            res = make()
            log.record("explain_number", {"coordinate": "A!B1", "depth": depth},
                       str(res["error"]), str(res.get("guidance") or ""))
        return log.banned

    assert run(lambda: toolkit._classify(
        "explain_number",
        evidence.error(GRAPH_MESSAGE, code="GRAPH_NOT_COMPILED"))) == \
        run(lambda: evidence.error(GRAPH_MESSAGE))


# ── the code reaches the client, and not the model ────────────────────────────

def test_the_model_boundary_payload_carries_no_code():
    """``brain._tool_message`` composes the model's copy from error, guidance,
    data and citable_evidence. ``info`` is not one of them, and that is what
    preserves ``fs_policy``'s property: OWNER_SCOPE and FS_SANDBOX_DENIED read
    identically to the model, so a probe cannot learn whether a guessed path is
    another tenant's upload or nothing at all."""
    owned = toolkit._classify("compare_files", toolkit._fs_refusal(
        fs_policy.FsPolicyError("Refused.", code=fs_policy.OWNER_SCOPE,
                                candidate="/uploads/deadbeef_other.xlsx")))
    nothing = toolkit._classify("compare_files", toolkit._fs_refusal(
        fs_policy.FsPolicyError("Refused.", code=fs_policy.FS_SANDBOX_DENIED,
                                candidate="/etc/passwd")))

    assert toolkit.failure_code(owned) == fs_policy.OWNER_SCOPE
    assert toolkit.failure_code(nothing) == fs_policy.FS_SANDBOX_DENIED

    seen_owned = brain._tool_message(owned, [], "compare_files")
    seen_nothing = brain._tool_message(nothing, [], "compare_files")
    assert seen_owned == seen_nothing            # the model cannot tell them apart
    assert fs_policy.OWNER_SCOPE not in seen_owned
    assert fs_policy.FS_SANDBOX_DENIED not in seen_nothing
    assert "info" not in json.loads(seen_owned)
    # …and the candidate path never travels either.
    assert "other.xlsx" not in seen_owned and "passwd" not in seen_nothing


def test_both_fs_refusals_share_one_remedy_string():
    """The third reason the two refusals stay indistinguishable, and the one a
    future edit could break by hand: a per-code remedy would undo with two
    spellings what the shared guidance sentence establishes."""
    assert evidence.REMEDIES[fs_policy.OWNER_SCOPE] == \
           evidence.REMEDIES[fs_policy.FS_SANDBOX_DENIED]
    for code in (fs_policy.OWNER_SCOPE, fs_policy.FS_SANDBOX_DENIED):
        res = toolkit._fs_refusal(fs_policy.FsPolicyError("Refused.", code=code))
        assert res["error"] == "Refused."
        assert res["guidance"] == FS_GUIDANCE


# ── the real call sites ───────────────────────────────────────────────────────

@pytest.fixture()
def uncompiled(tmp_path, monkeypatch):
    """A workbook that exists on disk and has no compiled graph — the state twelve
    tools refuse in identically."""
    book = tmp_path / "house.xlsx"
    book.write_bytes(b"not really a workbook")
    monkeypatch.setattr(toolkit, "_file_path", lambda args, ctx: str(book))
    monkeypatch.setattr(toolkit, "_session", lambda args, ctx: None)
    return {"file_path": str(book)}


#: Every tool that refuses on a missing graph. Derived by hand and then CHECKED
#: against the module by `test_every_graph_refusal_in_the_module_is_classified`,
#: which is what makes a thirteenth one a test failure rather than a silent gap.
GRAPH_REFUSING_TOOLS = [
    "read_file", "explain_number", "kpi_breakdown", "find_levers", "trace_impact",
    "change_plan", "list_component_options", "check_compliance", "locate_concept",
    "find_cells", "inspect_thermal_bridges", "anchor_quantity",
]

#: `locate_concept` validates its `query` before it looks for a session; the rest
#: refuse on the graph first. Minimal arguments, so the test is about the refusal
#: and not about argument validation.
_MIN_ARGS = {"locate_concept": {"query": "airtightness"}}


@pytest.mark.parametrize("tool", GRAPH_REFUSING_TOOLS)
def test_graph_not_compiled_is_classified_at_every_site(tool, uncompiled):
    res = toolkit.dispatch(tool, dict(_MIN_ARGS.get(tool, {})), dict(uncompiled))
    assert res["error"] == GRAPH_MESSAGE, tool
    assert res["data"] is None and res["evidence"] == []
    assert toolkit.failure_code(res) == "GRAPH_NOT_COMPILED", tool
    # `dispatch` is the only place that knows which tool ran, so the name is
    # stamped there rather than passed down into eleven private helpers.
    assert res["info"] == {"name": tool, "code": "GRAPH_NOT_COMPILED"}
    assert evidence.REMEDIES["GRAPH_NOT_COMPILED"] in res["guidance"]


def test_every_graph_refusal_in_the_module_is_classified():
    """Derived from the source, not from the list above, so a twelfth tool that
    refuses on a missing graph cannot ship uncoded — the same reasoning
    ``test_toolkit_wrappers`` uses to derive its gates from ``EXECUTORS`` instead
    of a hand-typed list, which cannot fail when a tool is added."""
    lines = Path(inspect.getfile(toolkit)).read_text(encoding="utf-8").splitlines()
    owners, current = [], None
    for i, line in enumerate(lines):
        m = re.match(r"^def (\w+)\(", line)
        if m:
            current = m.group(1)
        if GRAPH_MESSAGE in line and not line.lstrip().startswith("#"):
            # The call opens on this line or on the one above it.
            call = lines[i - 1] + line + lines[i + 1]
            assert 'code="GRAPH_NOT_COMPILED"' in call, \
                f"{current} refuses on a missing graph without a code (line {i + 1})"
            owners.append(current)
    assert owners == GRAPH_REFUSING_TOOLS


def test_the_classified_failure_reaches_the_wire_end_to_end(uncompiled):
    """The join this unit exists to make possible: a toolkit result carries a
    fact, ``failure_code`` reads it, and the event publishes it. This is exactly
    the one-line wiring ``brain.py`` needs — ``code=toolkit.failure_code(res)`` on
    its ``events.tool_result(...)`` call — written here as a test because
    ``brain.py`` is another writer's file this wave."""
    res = toolkit.dispatch("read_file", {}, dict(uncompiled))
    ev = events.tool_result("call-1", "read_file", ok=False,
                            error_message=res.get("error"),
                            guidance=res.get("guidance"),
                            code=toolkit.failure_code(res))
    assert ev["code"] == "GRAPH_NOT_COMPILED"
    assert json.loads(events.dumps(ev))["code"] == "GRAPH_NOT_COMPILED"


def test_failure_code_is_none_for_a_success_and_for_an_unclassified_failure():
    assert toolkit.failure_code(evidence.result({"a": 1}, [])) is None
    assert toolkit.failure_code(evidence.error("Pass a `query`.")) is None
    assert toolkit.failure_code(None) is None
    # A code on a payload with no error is not a failure — `info` alone must not
    # be enough to make one.
    assert toolkit.failure_code({"data": {}, "info": {"code": "TOOL_TIMEOUT"}}) is None


def test_an_unknown_tool_stays_deliberately_unclassified():
    """"The model named a tool that does not exist" is a fact about the request,
    not about this platform's machinery. Coding it would put a label on
    ``/ops/turns`` that no call site stands behind."""
    res = toolkit.dispatch("no_such_tool", {}, {})
    assert res["error"] == "Unknown tool 'no_such_tool'."
    assert toolkit.failure_code(res) is None


def test_a_tool_crash_stays_deliberately_unclassified(monkeypatch):
    """An unclassified crash is what that branch IS. The exception type is in the
    log with its stack; guessing a code from it would label ``/ops/turns`` with
    something no call site stands behind."""
    monkeypatch.setitem(toolkit.EXECUTORS, "read_file",
                        lambda a, c: (_ for _ in ()).throw(RuntimeError("boom")))
    res = toolkit.dispatch("read_file", {}, {})
    assert res["error"] == "read_file failed: boom"
    assert toolkit.failure_code(res) is None


def test_recalc_gate_separates_a_broken_change_from_an_unverifiable_file(monkeypatch,
                                                                        tmp_path):
    """Two different findings that used to read alike. ``broken_by_change`` means
    THIS change broke the model and the file is fine — CLAUDE.md's G614 slot,
    behind which a real −22.3 kWh/(m²a) hid across three tests; ``unverified``
    means the workbook does not reproduce outside Excel at all and no change would
    have helped. ``tool_failures`` could never have told them apart."""
    book = tmp_path / "house.xlsx"
    book.write_bytes(b"x")
    monkeypatch.setattr(toolkit, "_file_path", lambda args, ctx: str(book))
    monkeypatch.setattr(toolkit, "_session", lambda args, ctx: None)
    monkeypatch.setattr(toolkit.phpp_bridge, "soffice_available", lambda: True)

    def evaluate(status, reason):
        monkeypatch.setattr(
            toolkit.phpp_graph_eval, "evaluate_design",
            lambda *a, **k: {"applied": ["n50"],
                             "recalc": {"status": status, "reason": reason,
                                        "broken_kpis": ["heating"]}})
        return toolkit.dispatch("evaluate_change", {"changes": {"n50": 0.4}},
                                {"file_path": str(book)})

    unverified = evaluate("unverified", "does not reproduce the cached values")
    assert toolkit.failure_code(unverified) == "RECALC_UNVERIFIED"
    assert unverified["error"] == ("Recalculation did not complete: "
                                   "does not reproduce the cached values")

    broken = evaluate("broken_by_change", "KPIs unreadable after the change")
    assert toolkit.failure_code(broken) == "BROKEN_WRITE_SLOT"
    assert broken["dead_end"]["kind"] == "breaks_model"
    assert broken["error"].startswith("Recalculation did not complete: ")
    # The breakage guidance is written AFTER `evidence.error` returns, so the
    # remedy has to land on the final sentence, not on the one it replaced.
    assert "Do NOT repeat this exact change." in broken["guidance"]
    assert evidence.REMEDIES["BROKEN_WRITE_SLOT"] in broken["guidance"]
