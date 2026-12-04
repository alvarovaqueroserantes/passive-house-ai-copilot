"""Wave 2 / T2 and T3 — the continuation and the stored copy, both in the payload.

U1 gave :class:`app.tool_spec.ToolSpec` an optional pure ``continuation(args,
value)`` and the rules a descriptor must satisfy. This module tests the WIRING:
that ``brain._tool_message`` allocates that descriptor as its OWN payload key,
budgets it BEFORE the render so the render is what shrinks, writes the two figures
only the cutter can know AFTER ``_fit_text`` has run, and changes nothing at all
for a tool that declares no continuation.

**And, since 2026-08-29, the other half of the same sentence: what the cutter cut
is STORED rather than lost.** Saying how much was dropped is not being able to get
it back. The last section of this file covers ``brain``'s write side — a cut
render goes to that owner's ``app.spill`` store and the payload carries a
``stored_result`` locator ``read_result`` can open. It exists because the store,
its sweep and the tool all shipped one wave earlier with **nothing calling
``spill.put``**: measured, ``grep -c spill app/brain.py`` → 0, while the tool was
advertised to the model on every turn with a description that begins "When a
result printed a locator…". Nothing printed one.

WHY THE DESCRIPTOR CANNOT BE A FOOTER, restated here because every test below
depends on it: a render is composed before the cap is applied to it. A footer at
the TAIL is the first thing the cutter removes; a footer at the HEAD survives and
then states a total the model did not receive. The producer knows how many rows it
had; only the cutter knows how many arrived. No single string authored before
``_fit_text`` runs can say both.

MEASURED ON THIS WORKTREE. The figures below carry the date they were taken,
because two of them have already expired once — the "0 of 26" line was the whole
justification for two tests and for a comment in ``brain.py``, and it stayed
written down after it stopped being true. Every number is one this file's own code
printed.

* **27 registered specs; 23 declare a ``continuation``** (2026-08-29,
  ``sum(sp.continuation is not None for sp in tool_spec.specs().values())``).
  It was 26 and 0 on 2026-08-28. Two tests here compared a declared payload
  against "the live spec's payload" and were correct only while that count was
  zero; they now build their baseline with ``_undeclare`` instead.
* **113 distinct golden triples covering 27 of 27 tools** (2026-08-30; 107 and 27
  on 2026-08-29, 63 and 26 on 2026-08-28), harvested by U1's ``golden_payloads``
  fixture, which this module imports rather than re-deriving: a second harvest
  would be a second definition of "the golden payloads". It moved on 2026-08-30
  because ``tests/test_tool_specs_file_reading.py``'s four headline-KPI payloads
  were RE-CAPTURED from the real compiled cache — the previous capture predated
  ``derivation.derive`` opening collapsed ranges, so the harvest had been feeding
  every test in this file a payload shape the executor no longer produces.
* **252 comparisons (63 goldens x 4 ref counts), 0 byte differences** between
  ``brain._tool_message`` in this tree and the same function at
  ``4b2b2bc`` (the commit this branch was cut from, i.e. before this unit). That
  differential is a measurement in the unit's report and NOT a test here, on
  purpose: it needs ``git show`` of a specific object, and ``actions/checkout``
  defaults to depth 1, so shipping it would be a gate that is red in CI for a
  reason unrelated to the code. What is shipped instead is the pair below —
  frozen bytes for payloads this file owns end to end, and the derived property
  over every golden.
* **ELEVEN tools truncate, and one of them truncates with NO REF BLOCK AT ALL**
  (2026-08-30, re-measured 2026-09-08). At 20, 25 and 40 refs the same eleven —
  ``anchor_quantity``, ``check_compliance``, ``compare_files``,
  ``explain_number``, ``get_node_neighbors``, ``list_component_options``,
  ``review_certification_submission``, ``search_knowledge``, ``search_nodes``,
  ``sweep_changes``, ``trace_cell`` — and at **0 refs, ``explain_number`` alone**.

  **``read_file`` joins them at 40 refs and only at 40** (2026-09-08), and it is
  the first entry here that truncates at some ref counts and not others — so the
  expected set stopped being one set. W4.2 gave its KPI rows a per-criterion
  ``qualification`` and a per-row limit provenance; rendered in full the caveats
  alone ran **456 characters across three rows** (1,777 -> 2,251 for the render).
  Clipping each caveat to ``file_reading._QUALIFICATION_CHARS`` — the payload
  keeps the whole sentence — brought it back under at 20 and 25, and left **149
  characters** more than before at 40, where forty refs fill the cap on their own.

  It was NOT clipped further to make the set uniform again. Trimming an answer to
  fit a threshold is how a cap starts deciding what the reader is told; the
  honest record is that this tool now carries more, and truncates one ref count
  earlier for it.
  That last one is new and it is not a drift: this file's own assertion used to be
  "at 0 refs none", on the reasoning that the ref block is what pushes a render
  over. It is not, for this tool. ``explain_number``'s LOAD payload renders **5,872
  characters** against a 6,000 cap before a single citable id is allocated, because
  the re-captured chain is 58 lines and five of its seven leaf inputs now carry a
  provenance field naming the collapsed range that admitted them. A render can
  outgrow its cap on its own. (**5,781 earlier the same day**: the render was
  corrected twice on 2026-08-30, and the second correction spelled that field
  ``downstream of <range>`` instead of ``via table <range>`` and grew the scope
  paragraph by the sentence that tells the two labels apart. The tool is still the
  only one cut at 0 refs; what moved is how far over it is.)

  The tripwire that caught both moves is
  ``test_the_overrunning_tools_are_the_measured_set``, and the set is still
  PINNED rather than bounded below — "at least four" would have gone green through
  the drift three times over. It went four → six → ten → eleven, and the reasons
  were different every time: the third because the graph group's renders stopped
  shedding rows internally, the fourth because a producer got wider.
* **Every one of the 89 truncating payloads at 20/25/40 refs carries both a
  ``continuation`` and a ``stored_result``** (2026-08-30; 69 on 2026-08-29, before
  the re-capture). Which is not the reason the two are separate keys: over a wider
  sweep (20 and 40 refs, eight caps from 9,000 to 400) **169 cut payloads had a
  declared descriptor dropped as unaffordable and 5 of them still delivered a
  locator**, and **86 cut payloads belong to the four tools that declare no
  continuation at all** — ``export_answer``, ``find_levers``, ``propose_change``,
  ``remember`` — **8 of which delivered one**. 13 recoveries that a locator filed
  under ``continuation`` would have thrown away. Those four wider-sweep figures are
  the 2026-08-29 harvest's and were NOT re-taken on 2026-08-30: they parametrise a
  cap sweep this file does not run, and re-stating them as current would be the
  drift the bullet above is about. The four tools they name are still the four
  tools with no continuation, re-checked.
* **A cut render loses up to 4,645 characters** (``sweep_changes``, 7,514
  rendered, 2,869 delivered, 40 refs — unchanged across both of 2026-08-30's render
  corrections, and it is the same payload) and **183,465 across the truncating set
  at 20/25/40 refs** (179,564 earlier on 2026-08-30, 130,953 on 2026-08-29 over 69
  cut payloads rather than 89) — every one of which is recoverable through
  ``stored_result``. The +3,901 is the four ``explain_number`` payloads growing;
  the set of 89 and the worst case are the same. The notice that makes it
  recoverable costs **209 characters**, and the 89 stored renders came to **367 KB
  on disk** (measured as the size of the 89 files under ``spill.spill_root()``
  after one pass over the harvest at 20, 25 and 40 refs).
* **The payload cap was being missed by up to 5 characters, and is not any more.**
  Measured through ``_tool_message`` with no spill involved: ``compare_files`` at
  20 refs finished at 6,005 against its 6,000 cap and ``sweep_changes`` at 20 refs
  at 9,002 against 9,000, because the correction loop subtracts the overshoot and
  a render whose lines are longer than the overshoot does not move its cut. A
  differential over 428 (golden, ref-count) pairs against this module with the T3
  write side and that repair removed: **425 byte-identical, 3 differing, and all 3
  are exactly those two over-cap payloads** (now 5,963 and 8,949).
* The descriptor costs **133 characters** of render budget with ``next_arg:
  null`` and **160** with a ``next_arg`` (``list_component_options``'s real
  ``limit``), on a payload that was not already being cut. Where the render was
  already being cut the cost is smaller and can be negative (measured: -500 on
  ``check_compliance`` at 20 refs), because the render sheds a whole line and the
  cut note's own dropped-character count grows to say so. Measured over 16
  (tool, ref-count) combinations, **0 exceeded the cap**.
* A ``next_arg.value`` carrying a 20,000-character string put a 9,000-capped
  payload at **20,224 characters** before the affordability guard existed. The
  correction loop cannot fix that: it only ever shrinks the block it owns, and it
  does not own this key. See ``test_a_continuation_too_fat_to_afford_is_dropped``.

Nothing here mocks the thing under test. Where a spec needs a continuation it does
not have, the REAL registered spec is used with only that one field replaced
(``dataclasses.replace``), so the render, the schema, the advertised arguments and
the cap are all the production ones and the descriptor is validated by the real
``tool_spec.check_continuation``.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import logging
from pathlib import Path
from typing import Any, Optional

import pytest

from app import brain, identity, spill, tool_spec, toolkit

# U1's harvest, imported rather than rebuilt. `noqa` because pytest resolves it as
# a fixture by name and no line here calls it.
from tests.test_continuation_contract import golden_payloads  # noqa: F401


#: A tool name no executor advertises and no spec claims — the pre-contract path.
NO_SUCH_TOOL = "a_tool_that_does_not_exist"

#: The ref counts the wiring is exercised at. 0 and 20 bracket the point where the
#: ids stop being free; 25 is where the survey measured the four overruns; 40 is
#: `MAX_REFS_TO_MODEL`-shaped and is where `_fit_refs` starts dropping labels.
REF_COUNTS = (0, 20, 25, 40)


def _refs(n: int) -> list[dict]:
    """``n`` citable refs carrying the write details `phpp_graph_eval` produces.

    Fat on purpose: a thin ref block leaves the render a budget production never
    gives it. This is the 190-char shape CLAUDE.md records as having evicted
    ``results`` twice.
    """
    return [{"ref_id": f"r{i:04d}", "kind": "cell",
             "label": (f"Verification!I{i} heating demand after variant {i} "
                       f"(4 cell(s) set to '95ud-Quadruple low-E glazing 12mm "
                       f"Krypton' (validated against Windows!Glasliste): "
                       f"Variants!G605, G614, G623, G632)"),
             "value": 80.9877408 + i, "unit": "kWh/(m2a)"}
            for i in range(n)]


def _declare(monkeypatch, name: str, continuation) -> tool_spec.ToolSpec:
    """The REAL spec for ``name`` with ``continuation`` attached, for one test.

    ``tool_spec.get`` is what both halves of the path resolve through —
    ``toolkit._spec_for`` for the render and ``brain._continuation_or_none`` for
    the descriptor — so patching it once drives the whole wiring with the
    production render, schema, advertised arguments and cap.
    """
    tool_spec.load_specs()
    real_get = tool_spec.get
    spec = real_get(name)
    assert spec is not None, f"{name} has no registered spec; this test is stale"
    patched = dataclasses.replace(spec, continuation=continuation)
    monkeypatch.setattr(tool_spec, "get",
                        lambda n: patched if n == name else real_get(n))
    return patched


def _undeclare(monkeypatch, name: str) -> tool_spec.ToolSpec:
    """The REAL spec for ``name`` with its continuation REMOVED, for one test.

    The pre-T2 baseline, and it has to be constructed rather than found. When this
    module was written 0 of 26 registered specs declared a continuation, so "the
    payload a tool with no descriptor produces" was simply what the live registry
    gave you. Measured on 2026-08-29 it is **23 of 27**, and every one of the ten
    tools in ``OVERRUNNING`` is among them — so a test that compares "declared"
    against the live spec is now comparing two descriptors and not a descriptor
    against none.

    This is a correction to a premise that deliberately changed, not a relaxation:
    the property under test is unchanged, and the thing it is measured against is
    the same object it always was — the real render, the real schema, the real
    advertised arguments, the real cap — minus the one field.
    """
    return _declare(monkeypatch, name, None)


def _goldens_for(goldens, name: str) -> list[tuple[str, dict, Any]]:
    return [g for g in goldens if g[0] == name]


def _payload(res: dict, refs: list[dict], name: str, args: Optional[dict]) -> dict:
    return json.loads(brain._tool_message(res, refs, name, args))


def _truncating_tools(goldens, n: int) -> set[str]:
    """The tools whose render the cap actually cuts at ``n`` refs."""
    out = set()
    for name, args, value in goldens:
        p = _payload({"data": value}, _refs(n), name, args)
        if "[payload cap:" in str(p.get("result", "")):
            out.add(name)
    return out


# ── anti-vacuity: what this file rests on ─────────────────────────────────────

def test_the_goldens_cover_every_registered_tool(golden_payloads):
    """The floor. Half this module is parametrised over the harvest; an empty or
    shrunken one would make it green and blind."""
    tool_spec.load_specs()
    covered = {name for name, _a, _v in golden_payloads}
    registered = set(tool_spec.specs())
    assert registered, "no specs registered — the spec package did not import"
    assert not (registered - covered), (
        f"{len(registered - covered)} registered tools have no golden payload, so "
        f"this module proves nothing about them: {sorted(registered - covered)}")
    assert len(golden_payloads) >= 26, (
        f"only {len(golden_payloads)} golden triples harvested; 63 were measured "
        "on this worktree and fewer than one per tool cannot cover 26")


def test_the_overrunning_tools_are_the_measured_set(golden_payloads):
    """The truncating set, re-measured rather than quoted — and it has moved three
    times now.

    This test used to name FOUR — ``check_compliance``,
    ``list_component_options``, ``review_certification_submission`` and
    ``sweep_changes`` — which is what the pre-build survey measured one wave ago
    and what this file was written against. Re-measured on 2026-08-29 it was TEN:
    those four plus ``anchor_quantity``, ``compare_files``, ``get_node_neighbors``,
    ``search_knowledge``, ``search_nodes`` and ``trace_cell``, with nothing cut at
    0 refs.

    RE-MEASURED 2026-08-30 over the 113 golden triples the harvest now yields, by
    the same ``_truncating_tools`` below: **ELEVEN at 20, 25 and 40 refs**, and at
    **0 refs, ``explain_number`` alone**. Both halves changed and the second is the
    one worth reading. This test's own docstring said "Re-measure — do not edit the
    expected set to match a failure", and the same discipline applies to the zero-ref
    line: it was an ASSERTION that nothing is cut without a ref block, resting on
    the premise that the ref block is what pushes a render over, and the premise is
    simply false for a tool whose render is long on its own. ``explain_number``'s
    ``Verification!I37`` payload renders **5,872** characters against a 6,000 cap
    with no ids allocated at all, because ``derivation.derive`` was widened to open
    collapsed ranges: its chain went 50 lines to 58 and five of its seven leaf
    inputs gained a provenance field naming the range that admitted them.
    (5,781 earlier on 2026-08-30, before the render's second correction the same
    day spelled that field ``downstream of <range>`` rather than
    ``via table <range>`` and grew the scope paragraph by the sentence that tells
    the two labels apart. RE-MEASURED, not adjusted: the figure is what
    ``spec.render(args, value)`` returns on the LOAD golden.)

    So the zero-ref case is now PINNED to what it is rather than to zero, for the
    same reason the ref-count set is pinned rather than bounded: "nothing is cut at
    0 refs" would go quietly wrong the day a second producer grows, and
    "``explain_number`` is cut at 0 refs" goes red instead.

    A set of "the tools that truncate" is a property of the whole tool surface on
    the day it is taken, not a fact about this file: it went four → six → ten →
    eleven, and the reason was different every time. Re-measure — do not edit the
    expected sets to match a failure.

    THE EXPECTED SET IS PER REF COUNT SINCE 2026-09-08, because `read_file`
    became the first tool that truncates at some counts and not others: eleven at
    20 and 25, twelve at 40. W4.2's per-row limit provenance and per-criterion
    qualifications cost it 149 rendered characters even after the caveats were
    clipped, and at forty refs the ref block fills the cap on its own.

    It was not clipped further to keep one set. Trimming an answer to fit a
    threshold is how a cap starts deciding what the reader is told.
    """
    assert _truncating_tools(golden_payloads, 0) == {"explain_number"}, (
        "the set of renders that overrun the cap with NO ref block has changed. "
        "That set is not 'the tools with fat ids' — it is the tools whose render "
        "is too long on its own — so re-measure this file's docstring rather than "
        "assuming a ref-block regression")
    eleven = {"anchor_quantity", "check_compliance", "compare_files",
              "explain_number", "get_node_neighbors", "list_component_options",
              "review_certification_submission", "search_knowledge",
              "search_nodes", "sweep_changes", "trace_cell"}
    #: Per ref count, because `read_file` is the first tool that does not
    #: truncate at every one. See the docstring above for the 149 characters.
    measured_at = {20: eleven, 25: eleven, 40: eleven | {"read_file"}}
    for n, expected in measured_at.items():
        got = _truncating_tools(golden_payloads, n)
        assert got == expected, (
            f"the set of tools whose render the cap cuts at {n} refs has changed "
            f"by {sorted(got ^ expected)}; re-measure this file's docstring and "
            "`OVERRUNNING` before editing this assertion")
    assert set(OVERRUNNING) == set().union(*measured_at.values()), (
        "`OVERRUNNING` and the measured truncating set have diverged, so the "
        "parametrised cut tests below are exercising a stale list: "
        f"{sorted(set(OVERRUNNING) ^ eleven)}")


# ── byte-unchanged where no descriptor exists ─────────────────────────────────
#
# Captured from `git show 4b2b2bc:ai-svc/app/brain.py` — the commit this branch
# was cut from — by running THAT module's `_tool_message` on these exact inputs.
# The three short cases are frozen as literal bytes because a reviewer can read
# them; the fourth is 5,787 characters of `_fit`'s own shedding, so it is frozen
# as a length and a digest.
#
# These four payloads take the pre-contract path (`NO_SUCH_TOOL` has no spec), and
# they are built here rather than harvested precisely so that no other agent's
# edit to a render or a golden can move them.

_FROZEN_NO_REFS = '{"data": {"heating": 80.9877408, "unit": "kWh/(m2a)"}}'
_FROZEN_WITH_REFS = (
    '{"citable_evidence": [{"ref": "c9f1", "label": "Verification!I36 heating '
    'demand", "value": 80.9877, "unit": "kWh/(m2a)"}], "data": {"heating": '
    '80.9877408}}')
_FROZEN_ERROR = ('{"error": "no such cell", "guidance": "call read_file first", '
                 '"data": null}')
_FROZEN_OVER_CAP_LEN = 5787
_FROZEN_OVER_CAP_SHA = ("9c0a59d4803096d4608e8794320cddd2cd82400be57fdbee8f539a5b"
                        "be16f543")

_ONE_REF = [{"ref_id": "c9f1", "kind": "cell",
             "label": "Verification!I36 heating demand",
             "value": 80.9877408, "unit": "kWh/(m2a)"}]


def test_a_payload_with_no_render_is_the_bytes_it_was_before_this_unit():
    """The pre-contract budgeter, frozen against the commit this branch was cut from.

    Not a tautology and not derived from anything this branch can move: the
    expected strings were produced by ``4b2b2bc``'s own ``_tool_message`` and
    typed in. If the continuation wiring ever leaks a key, a reservation or a
    recomputation onto the path that has no render, this is where it shows.
    """
    assert brain._tool_message(
        {"data": {"heating": 80.9877408, "unit": "kWh/(m2a)"}},
        [], NO_SUCH_TOOL, None) == _FROZEN_NO_REFS
    assert brain._tool_message(
        {"data": {"heating": 80.9877408}},
        _ONE_REF, NO_SUCH_TOOL, None) == _FROZEN_WITH_REFS
    assert brain._tool_message(
        {"error": "no such cell", "guidance": "call read_file first"},
        [], NO_SUCH_TOOL, None) == _FROZEN_ERROR

    over = brain._tool_message(
        {"data": {"rows": [{"i": i, "note": "x" * 200} for i in range(60)]}},
        _ONE_REF, NO_SUCH_TOOL, None)
    assert len(over) == _FROZEN_OVER_CAP_LEN
    assert hashlib.sha256(over.encode("utf-8")).hexdigest() == _FROZEN_OVER_CAP_SHA


@pytest.mark.parametrize("n", REF_COUNTS)
def test_no_golden_of_a_spec_without_a_continuation_carries_one(golden_payloads, n):
    """Derived from the registry, so it narrows by itself as U3 lands descriptors.

    Measured today: 0 of 26 specs declare a continuation, so this covers all 63
    goldens at each ref count. The assertion is on the KEYS rather than on the
    bytes because the bytes belong to whoever owns the render; what belongs to
    this unit is that it added nothing.
    """
    tool_spec.load_specs()
    pre_t2_keys = {"citable_evidence", "error", "guidance", "result", "data"}
    for name, args, value in golden_payloads:
        spec = tool_spec.get(name)
        if spec is not None and spec.continuation is not None:
            continue
        payload = _payload({"data": value}, _refs(n), name, args)
        assert brain.CONTINUATION_KEY not in payload, (
            f"{name} declares no continuation but its payload carries one")
        assert set(payload) <= pre_t2_keys, (
            f"{name}'s payload grew a key this unit did not exist to add: "
            f"{sorted(set(payload) - pre_t2_keys)}")
        assert brain.DELIVERED_LINES_KEY not in json.dumps(payload)
        assert brain.RENDER_LINES_KEY not in json.dumps(payload)


@pytest.mark.parametrize("n", REF_COUNTS)
def test_a_declared_continuation_that_returns_none_costs_nothing(
        monkeypatch, golden_payloads, n):
    """Opting in and having nothing to say is free, to the byte.

    ``None`` is the contract's "the result is complete", and it is the case a
    real ``sweep_changes`` will hit on most calls. If declaring the callable cost
    even one character on those calls, every tool would be paying for the
    truncation of a few.

    THE BASELINE IS BUILT, NOT FOUND, and that is the correction this test needed.
    It used to compare against the live spec, which was valid while 0 of 26
    declared a continuation and is not now that 23 of 27 do — ``plain`` was the
    real descriptor, so the test was asserting "a continuation returning None
    equals a continuation returning something", which is false and should be.
    ``_undeclare`` strips the field and nothing else, so the comparison is against
    the same render, cap and arguments it always was.
    """
    for name in sorted(OVERRUNNING):
        for gname, args, value in _goldens_for(golden_payloads, name):
            _undeclare(monkeypatch, name)
            plain = brain._tool_message({"data": value}, _refs(n), gname, args)
            monkeypatch.undo()
            _declare(monkeypatch, name, lambda _a, _v: None)
            declared = brain._tool_message({"data": value}, _refs(n), gname, args)
            monkeypatch.undo()
            assert brain.CONTINUATION_KEY not in json.loads(plain), (
                f"{name}: `_undeclare` left a descriptor behind, so this test is "
                "comparing two descriptors and proves nothing")
            assert declared == plain, (
                f"{name} at {n} refs: a continuation returning None changed the "
                f"payload by {len(declared) - len(plain)} characters")


# ── the descriptor is allocated, budgeted, and survives the cut ───────────────

def _capped_by_limit(next_arg: Optional[dict] = None):
    """A descriptor for a producer that built the whole set and then sliced it."""
    def continuation(_args, _value):
        return {"shown": 30, "total": 81, "basis": "capped_by_limit",
                "next_arg": next_arg}
    return continuation


#: The ELEVEN that truncate, each with the paging argument it actually advertises.
#: Measured 2026-08-30 (see
#: :func:`test_the_overrunning_tools_are_the_measured_set`, which asserts
#: this dict against its own re-measurement rather than trusting this comment).
#:
#: ``next_arg.name`` must be a key of the tool's advertised
#: ``parameters.properties`` or ``check_continuation`` refuses the descriptor, so
#: the six entries that carry one are the six tools that have somewhere to go —
#: read out of ``spec.parameters['properties']`` for each, not guessed:
#: ``list_component_options`` and ``search_nodes`` advertise ``limit``,
#: ``search_knowledge`` advertises ``k``, ``trace_cell`` and
#: ``get_node_neighbors`` advertise ``max_nodes``, and ``explain_number``
#: advertises ``depth`` (ceiling ``file_reading._EXPLAIN_MAX_DEPTH``, 12 — the same
#: value its real continuation offers). The other five advertise no paging argument
#: at all, which is the survey's finding (no tool advertises an ``offset``) landing
#: on real tools, and is why this wave's answer to "there is more" is a stored copy
#: rather than a re-call.
OVERRUNNING = {
    "anchor_quantity": None,
    "check_compliance": None,
    "compare_files": None,
    # Added 2026-08-30, and it is the first entry here that overruns with NO ref
    # block: 5,872 rendered characters against a 6,000 cap on `Verification!I37`
    # (5,781 before the render's second correction the same day).
    "explain_number": {"name": "depth", "value": 12},
    "get_node_neighbors": {"name": "max_nodes", "value": 200},
    "list_component_options": {"name": "limit", "value": 120},
    # Added 2026-09-08 (W4.2). Truncates at 40 refs only — see the module
    # docstring. No continuation argument, because `read_file` has no page to ask
    # for: it reports one workbook, and its KPI list is already capped at
    # `_READ_FILE_KPIS`.
    "read_file": None,
    "review_certification_submission": None,
    "search_knowledge": {"name": "k", "value": 12},
    "search_nodes": {"name": "limit", "value": 100},
    "sweep_changes": None,
    "trace_cell": {"name": "max_nodes", "value": 200},
}


@pytest.mark.parametrize("n", REF_COUNTS)
@pytest.mark.parametrize("name", sorted(OVERRUNNING))
def test_the_continuation_survives_the_cut_and_the_cap_still_holds(
        monkeypatch, golden_payloads, name, n):
    """The unit's whole claim, on the eleven tools that actually overrun.

    Three things at once, because they are one property: the descriptor is
    present after ``_fit_text`` has run (a tail footer would have been cut away),
    it is intact rather than truncated, and the payload is still inside its cap —
    so the render, not the note, is what paid.
    """
    goldens = _goldens_for(golden_payloads, name)
    assert goldens, f"no golden payload for {name}; this parametrisation is stale"
    cap = brain._payload_cap(name)
    _declare(monkeypatch, name, _capped_by_limit(OVERRUNNING[name]))
    for gname, args, value in goldens:
        text = brain._tool_message({"data": value}, _refs(n), gname, args)
        assert len(text) <= cap, (
            f"{name} at {n} refs: {len(text)} characters against a {cap} cap")
        payload = json.loads(text)
        cont = payload.get(brain.CONTINUATION_KEY)
        assert cont is not None, (
            f"{name} at {n} refs: the continuation did not survive to the model")
        assert cont["shown"] == 30 and cont["total"] == 81
        assert cont["basis"] == "capped_by_limit"
        assert cont.get("next_arg") == OVERRUNNING[name]


@pytest.mark.parametrize("n", REF_COUNTS)
@pytest.mark.parametrize("name", sorted(OVERRUNNING))
def test_the_continuation_is_allocated_between_the_ids_and_the_render(
        monkeypatch, golden_payloads, name, n):
    """Key ORDER is the allocation order, and the allocation order is the policy.

    The ids go first because a citation the model cannot resolve is worse than a
    row it cannot read; the continuation goes next because it is a fact about the
    result and is ~165 characters against a 6,000 or 9,000 cap; the render goes
    last because it is the only elastic part. Serialised order is how a reader —
    and the model — can see that.
    """
    _declare(monkeypatch, name, _capped_by_limit(OVERRUNNING[name]))
    for gname, args, value in _goldens_for(golden_payloads, name):
        keys = list(_payload({"data": value}, _refs(n), gname, args))
        assert keys[-1] == "result", f"{name}: the render is not last: {keys}"
        assert brain.CONTINUATION_KEY in keys
        if n:
            assert keys.index("citable_evidence") < keys.index(brain.CONTINUATION_KEY)
        assert keys.index(brain.CONTINUATION_KEY) < keys.index("result")


# ── the delivered count, which only the cutter can know ───────────────────────

@pytest.mark.parametrize("n", REF_COUNTS)
@pytest.mark.parametrize("name", sorted(OVERRUNNING))
def test_the_delivered_count_is_the_cutters_and_never_exceeds_the_render(
        monkeypatch, golden_payloads, name, n):
    """``render_lines`` is the render's; ``delivered_lines`` is what arrived.

    Both are asserted against the render the production path actually composed —
    recomputed here through ``toolkit.render_for_model`` rather than read back out
    of the payload, so a payload that lied about its own render would fail.
    """
    from app import toolkit

    _declare(monkeypatch, name, _capped_by_limit(OVERRUNNING[name]))
    for gname, args, value in _goldens_for(golden_payloads, name):
        framed = brain._frame_untrusted_payload(
            {k: v for k, v in value.items() if k not in brain.VIEW_ONLY_KEYS}
            if isinstance(value, dict) else value)
        rendered = toolkit.render_for_model(gname, args, framed).text
        payload = _payload({"data": value}, _refs(n), gname, args)
        cont = payload[brain.CONTINUATION_KEY]
        delivered = cont[brain.DELIVERED_LINES_KEY]
        assert cont[brain.RENDER_LINES_KEY] == len(rendered.splitlines())
        assert 0 <= delivered <= cont[brain.RENDER_LINES_KEY]
        # And the count is not merely in range — those lines are the render's own
        # first `delivered`, present verbatim in what the model was handed. A
        # number that is only bounded is a number nobody checked.
        assert (payload["result"].splitlines()[:delivered]
                == rendered.splitlines()[:delivered])


def test_the_delivered_count_is_written_after_the_cut_and_not_before(
        monkeypatch, golden_payloads):
    """The measurement that makes this unit necessary rather than tidy.

    The SAME producer, the SAME arguments and the SAME payload — so the same
    descriptor, byte for byte, from the pure callable — deliver a different number
    of lines under a smaller cap. A figure that changes when nothing the producer
    can see changed is a figure the producer cannot state, which is why it is
    written here and not in the render.
    """
    name = "review_certification_submission"
    goldens = _goldens_for(golden_payloads, name)
    assert goldens, f"no golden payload for {name}"
    gname, args, value = goldens[0]

    produced: list[dict] = []

    def continuation(_a, _v):
        made = {"shown": 30, "total": 81, "basis": "capped_by_limit",
                "next_arg": None}
        produced.append(dict(made))
        return made

    _declare(monkeypatch, name, continuation)

    # Zero refs, so the only elastic thing in the payload is the render and the
    # cap is the only variable. With fat refs at a 1,500-char cap the ID block
    # alone overruns (`_fit_refs` is documented to prefer that to trimming a
    # value) and the test would be measuring `_fit_refs`, not the cut.
    delivered = {}
    for cap in (6000, 3000, 1500):
        monkeypatch.setitem(brain.PAYLOAD_CAP_BY_TOOL, name, cap)
        text = brain._tool_message({"data": value}, [], gname, args)
        assert len(text) <= cap
        cont = json.loads(text)[brain.CONTINUATION_KEY]
        delivered[cap] = cont[brain.DELIVERED_LINES_KEY]

    assert len({json.dumps(p, sort_keys=True) for p in produced}) == 1, (
        "the producer's own descriptor differed between caps, so this test is "
        "measuring the producer and not the cutter")
    assert delivered[6000] > delivered[3000] > delivered[1500], (
        f"the delivered count did not fall as the cap fell: {delivered} — either "
        "it is being read from the pre-cut render, or the render is not what shrank")


def test_a_render_that_was_not_cut_reports_every_line_delivered(
        monkeypatch, golden_payloads):
    """The other half: when nothing was lost in transit, the pair says so.

    Absence would have been ambiguous — an old tool and a complete delivery would
    look identical — so both figures are always present and equal here.
    """
    name = "sweep_changes"
    _declare(monkeypatch, name, _capped_by_limit(None))
    uncut = 0
    for gname, args, value in _goldens_for(golden_payloads, name):
        payload = _payload({"data": value}, [], gname, args)
        if "[payload cap:" in payload["result"]:
            continue
        uncut += 1
        cont = payload[brain.CONTINUATION_KEY]
        assert cont[brain.DELIVERED_LINES_KEY] == cont[brain.RENDER_LINES_KEY]
        assert cont[brain.RENDER_LINES_KEY] == len(payload["result"].splitlines())
    assert uncut, f"no uncut {name} golden at zero refs; this test proved nothing"


# ── `_delivered_whole_lines` and the split of `_fit_text` ─────────────────────

def test_fit_text_is_its_parts_joined_and_unchanged_for_a_non_string():
    """`_fit_text_parts` is the only definition of the cut; `_fit_text` is its join.

    The non-string case is asserted because it is the one where a naive
    ``kept + note`` would raise instead of passing the value through, which is
    what `_fit` relies on one level up.
    """
    for text, budget in (("a\nb\nc", 5), ("a\nb\nc", 4), ("x" * 9000, 900),
                         ("word " * 900, 700), ("9" * 20_000, 256)):
        kept, note = brain._fit_text_parts(text, budget)
        assert brain._fit_text(text, budget) == (kept + note if note else kept)
        assert text.startswith(kept), "the kept half is not a prefix of the render"
    for value in (None, 17, {"a": 1}, ["x"]):
        assert brain._fit_text_parts(value, 3) == (value, "")
        assert brain._fit_text(value, 3) is value


def test_a_partial_last_line_is_not_counted_as_delivered():
    """A word-boundary cut delivers part of a line; counting it would be the lie.

    ``_fit_text`` cuts on a line boundary when it can and on a word boundary when
    it cannot. Both are exercised: the first delivers whole lines, the second
    delivers a fragment and must report the whole lines only.
    """
    lines = "\n".join(f"row {i} heating {80 + i}" for i in range(200))
    kept, note = brain._fit_text_parts(lines, 900)
    assert "at a line boundary" in note
    delivered = brain._delivered_whole_lines(lines, kept)
    assert delivered == len(kept.splitlines()) > 0
    assert lines.splitlines()[:delivered] == kept.splitlines()

    one_line = "word " * 3000
    kept, note = brain._fit_text_parts(one_line, 900)
    assert "at a word boundary" in note
    assert kept and one_line.startswith(kept)
    assert brain._delivered_whole_lines(one_line, kept) == 0, (
        "a fragment of the only line was counted as that line being delivered")


def test_nothing_kept_is_nothing_delivered():
    """The uncuttable case: no boundary inside the budget, so no line arrives."""
    kept, note = brain._fit_text_parts("9" * 20_000, 256)
    assert kept == "" and note.startswith("[payload cap:")
    assert brain._delivered_whole_lines("9" * 20_000, kept) == 0
    assert brain._delivered_whole_lines("a\nb", "") == 0
    assert brain._delivered_whole_lines("a\nb", "a\nb") == 2


# ── a bug in the note must never cost the result ──────────────────────────────

def test_a_continuation_too_fat_to_afford_is_dropped(monkeypatch, golden_payloads,
                                                     caplog):
    """Measured: a 20,000-char ``next_arg.value`` put a 9,000-capped payload at 20,224.

    ``CONTINUATION_SCHEMA`` bounds ``next_arg.value`` in DEPTH and not in width, so
    a producer can mint one of any size, and the correction loop cannot help — it
    only ever shrinks the block it owns. The descriptor is therefore dropped when
    carrying it would starve the result below its floor, which is the same policy
    ``tool_spec.continuation_for`` applies to a MALFORMED descriptor applied to an
    unaffordable one.
    """
    name = "sweep_changes"
    goldens = _goldens_for(golden_payloads, name)
    gname, args, value = goldens[0]
    cap = brain._payload_cap(name)

    def fat(_a, _v):
        return {"shown": 1, "total": 2, "basis": "capped_by_limit",
                "next_arg": {"name": "variants", "value": [{"lever": "x" * 20_000}]}}

    _declare(monkeypatch, name, fat)
    with caplog.at_level(logging.ERROR, logger="arx.brain"):
        text = brain._tool_message({"data": value}, _refs(20), gname, args)
    payload = json.loads(text)
    assert len(text) <= cap, f"{len(text)} characters against a {cap} cap"
    assert brain.CONTINUATION_KEY not in payload
    assert payload["result"], "the result was sacrificed to an unaffordable note"
    assert any("starve the result" in r.getMessage() for r in caplog.records), (
        "the drop was silent")


def test_a_note_that_is_not_what_starved_the_result_is_kept(monkeypatch,
                                                            golden_payloads):
    """The other side of the guard, and the reason it is a delta and not a level.

    Measured on this worktree: ``review_certification_submission``'s golden with
    20 fat refs has an ID block of **1,140 characters** once ``_fit_refs`` has
    dropped every label — it is documented to overrun rather than trim a value —
    so at a 1,000-char cap the result is already at its floor before any
    descriptor exists, and 0 of the render's 31 lines are delivered. A guard that
    read the ABSOLUTE room left would drop the 133-character note exactly there:
    where the model most needs to be told how much it is missing, and saving
    nothing, because the payload is over its cap either way. Measured room left
    before the note exists: **-178** at a 1,000-char cap, **322** at 1,500.

    The first draft of this test asserted the block was ~4,000 characters at a
    1,500-char cap. It is 1,140, and the note IS correctly dropped at that cap.
    The number is measured here rather than guessed a second time.
    """
    name = "review_certification_submission"
    gname, args, value = _goldens_for(golden_payloads, name)[0]
    _declare(monkeypatch, name, _capped_by_limit(None))
    monkeypatch.setitem(brain.PAYLOAD_CAP_BY_TOOL, name, 1000)

    starved = json.loads(brain._tool_message({"data": value}, _refs(20), gname, args))
    block = len(json.dumps(starved["citable_evidence"], ensure_ascii=False))
    assert block > 1000, (
        f"the ID block is {block} characters and no longer overruns the 1,000-char "
        "cap on its own, so this test is not exercising the case it names — "
        "re-measure before editing the assertion")
    cont = starved.get(brain.CONTINUATION_KEY)
    assert cont is not None, "the note was dropped for a starvation it did not cause"
    assert cont[brain.DELIVERED_LINES_KEY] < cont[brain.RENDER_LINES_KEY]

    # And the boundary itself, measured: one cap higher the same block leaves 322
    # characters of room, the note costs 133 of them, and 189 is below the 256
    # floor — so there the note IS what crossed it and IS dropped. The pair is
    # what makes the guard a rule rather than a preference.
    monkeypatch.setitem(brain.PAYLOAD_CAP_BY_TOOL, name, 1500)
    at_the_boundary = json.loads(
        brain._tool_message({"data": value}, _refs(20), gname, args))
    assert brain.CONTINUATION_KEY not in at_the_boundary
    assert len(json.dumps(at_the_boundary, ensure_ascii=False)) <= 1500


def test_a_continuation_that_raises_or_lies_costs_the_result_nothing(
        monkeypatch, golden_payloads):
    """Four broken producers, one outcome: the result, delivered, with no key.

    Every judgement here is ``tool_spec``'s — this asserts only that the wiring
    honours it and does not fall back to something worse than a missing note.

    The baseline is the spec with its continuation REMOVED (``_undeclare``), for
    the reason given there: ``list_component_options`` declares a real one today,
    so the live payload carries a real descriptor and "a broken producer costs the
    result nothing" has to be measured against a payload that has no descriptor at
    all. The property is unchanged; what changed is that the tree grew the thing
    this file was written before.
    """
    name = "list_component_options"
    goldens = _goldens_for(golden_payloads, name)
    gname, args, value = goldens[0]
    _undeclare(monkeypatch, name)
    baseline = brain._tool_message({"data": value}, _refs(25), gname, args)
    monkeypatch.undo()
    assert brain.CONTINUATION_KEY not in json.loads(baseline), (
        "the baseline still carries a descriptor, so `== baseline` below would "
        "pass only for a producer that reproduced it")

    def raises(_a, _v):
        raise RuntimeError("the producer is broken")

    broken = {
        "raises": raises,
        # `next_arg` naming an argument the tool does not advertise — the single
        # rule that stops "use offset=13" on a tool with no `offset`.
        "unadvertised_next_arg": lambda _a, _v: {
            "shown": 5, "total": 9, "basis": "capped_by_limit",
            "next_arg": {"name": "offset", "value": 13}},
        # A producer that stopped walking may not state a total nobody counted.
        "early_stopped_with_a_total": lambda _a, _v: {
            "shown": 5, "total": 9, "basis": "early_stopped", "scanned": 20_000},
        # Not a dict at all.
        "not_a_descriptor": lambda _a, _v: "shown 5 of 9",
    }
    for label, cont in broken.items():
        _declare(monkeypatch, name, cont)
        text = brain._tool_message({"data": value}, _refs(25), gname, args)
        monkeypatch.undo()
        assert brain.CONTINUATION_KEY not in json.loads(text), (
            f"{label}: a descriptor tool_spec refuses reached the model")
        assert text == baseline, (
            f"{label}: a broken continuation changed the payload by "
            f"{len(text) - len(baseline)} characters")


@pytest.mark.parametrize("case", ["args_are_unknown", "the_result_is_an_error",
                                  "the_render_failed"])
def test_no_render_means_no_continuation(monkeypatch, golden_payloads, case):
    """``shown`` describes what went INTO the render, so with no render there is
    nothing to describe — and every one of these paths is the pre-contract
    budgeter, which must stay byte-for-byte what it was."""
    name = "sweep_changes"
    gname, args, value = _goldens_for(golden_payloads, name)[0]

    def exploding(_args, _value):
        raise RuntimeError("render is broken")

    declared = _declare(monkeypatch, name, _capped_by_limit(None))
    if case == "the_render_failed":
        broken = dataclasses.replace(declared, render=exploding)
        real_get = tool_spec.get
        monkeypatch.setattr(tool_spec, "get",
                            lambda n: broken if n == name else real_get(n))

    if case == "args_are_unknown":
        text = brain._tool_message({"data": value}, _refs(20), gname, None)
    elif case == "the_result_is_an_error":
        text = brain._tool_message({"error": "recalc failed", "guidance": "retry"},
                                   _refs(20), gname, args)
    else:
        text = brain._tool_message({"data": value}, _refs(20), gname, args)

    payload = json.loads(text)
    assert brain.CONTINUATION_KEY not in payload
    assert "result" not in payload, (
        f"{case} produced a render, so it is not the case this test names")


def test_the_descriptor_the_model_sees_is_the_producers_plus_exactly_two_keys(
        monkeypatch, golden_payloads):
    """What the wiring adds, named and bounded.

    ``tool_spec.CONTINUATION_SCHEMA`` is ``additionalProperties: false`` and
    describes what a PURE ``continuation(args, value)`` may return; at the moment
    that callable runs, neither delivered figure exists. So the descriptor is
    validated by ``check_continuation`` BEFORE these two are added, and the
    difference between what the producer returned and what the model receives is
    exactly ``delivered_lines`` and ``render_lines`` — never anything else, and
    never a changed value.
    """
    name = "check_compliance"
    gname, args, value = _goldens_for(golden_payloads, name)[0]
    produced: list[dict] = []

    def continuation(_a, _v):
        made = {"shown": 12, "total": 47, "basis": "capped_by_limit",
                "next_arg": None}
        produced.append(dict(made))
        return made

    _declare(monkeypatch, name, continuation)
    cont = _payload({"data": value}, _refs(25), gname, args)[brain.CONTINUATION_KEY]

    assert produced, "the producer was never called"
    added = set(cont) - set(produced[0])
    assert added == {brain.DELIVERED_LINES_KEY, brain.RENDER_LINES_KEY}, (
        f"the wiring added {sorted(added)} to the producer's descriptor")
    for key, was in produced[0].items():
        assert cont[key] == was, f"the wiring changed the producer's {key}"
    assert tool_spec.check_continuation(tool_spec.get(name), produced[0]) == [], (
        "the fixture's own descriptor does not satisfy the contract it is "
        "standing in for")


# ══════════════════════════════════════════════════════════════════════════════
# Wave 2 / T3 — THE WRITE SIDE. What the cutter cuts is stored, not lost.
# ══════════════════════════════════════════════════════════════════════════════
#
# WHAT THIS SECTION EXISTS BECAUSE OF. `app/spill.py` (the store), its sweep and
# the `read_result` tool all shipped in this wave, and `read_result` was
# advertised to the model on every turn with a description opening "When a result
# printed a locator (`sp_` followed by 32 hex characters)…". Measured before this
# section was written: `grep -c spill app/brain.py` -> **0**. No result printed
# one, so the tool had no reachable success path at all, and the review's check
# "a store failure keeps the inline result" was unreachable rather than passing.
#
# So the first thing every test below does is REACH it. `_stored_case` returns
# nothing unless a real golden payload, through the real render, through the real
# `_tool_message`, was actually cut and actually stored — and every test that uses
# it asserts it examined at least one case. A green run here means the path ran.

#: The caller these tests spill as. Any non-anonymous string does: the store
#: derives its directory from `sha256(owner)`, so this never touches a real one.
OWNER = "wiring-test@example.com"

#: A second identity, used for one assertion only — that a locator minted for
#: OWNER resolves to nothing for anybody else. Ownership in this store is the
#: PATH, so the wrong owner is a directory that does not exist rather than a
#: comparison somebody could forget to write; this is what pins that.
OTHER_OWNER = "somebody-else@example.com"

#: The three ways a caller can arrive with no identity. `mcp_server` passes `{}`
#: and `main._inspect` passes `file_id`/`file_path` only, so `None` is the live
#: one; the other two are what a half-configured proxy produces.
NO_IDENTITY = (None, "", identity.ANONYMOUS)


def _spill_root() -> Path:
    """The spill root these tests write into — asserted NOT to be production.

    ``conftest._isolate_state`` repoints ``main._UPLOAD_DIR`` per test and
    ``spill.uploads_root`` reads that LIVE rather than a copy, so the spill root
    follows it into ``tmp_path``. This function is where that is checked instead
    of assumed: a test that quietly wrote rendered client workbook text into
    ``ai-svc/data/spills`` would pass while doing the one thing this store's own
    module docstring is about.
    """
    root = spill.spill_root()
    assert root is not None, "spilling is off in this test process"
    production = Path(spill.__file__).resolve().parent.parent / "data" / spill.DIRNAME
    assert root.resolve() != production, (
        f"the spill root is the production one ({root}); conftest's isolation is "
        "not reaching `spill.spill_root()` and this test would write real spills")
    return root


def _stored_files() -> list[Path]:
    root = _spill_root()
    return sorted(p for p in root.rglob("*") if p.is_file()) if root.exists() else []


def _render_of(name: str, args: dict, value: Any) -> Optional[str]:
    """The composed render the production path would hand ``_tool_message``.

    Rebuilt through the same two steps the wiring performs — strip the view-only
    keys, frame the quoted leaves, then ask the spec — so that "the stored text is
    the composed render" is checked against an independently produced copy and not
    against something read back out of the payload under test.
    """
    framed = brain._frame_untrusted_payload(
        {k: v for k, v in value.items() if k not in brain.VIEW_ONLY_KEYS}
        if isinstance(value, dict) else value)
    result = toolkit.render_for_model(name, args, framed)
    if result is None or result.render_failed:
        return None
    return result.text


def _stored_case(goldens, name: str, n: int):
    """Yield each golden of ``name`` the cap actually cut at ``n`` refs AND stored."""
    for gname, args, value in _goldens_for(goldens, name):
        rendered = _render_of(gname, args, value)
        if rendered is None:
            continue
        text = brain._tool_message({"data": value}, _refs(n), gname, args, owner=OWNER)
        payload = json.loads(text)
        if brain.SPILL_KEY not in payload:
            continue
        yield gname, args, value, rendered, payload, text


#: The ref counts at which the WHOLE overrunning set is cut. ``REF_COUNTS`` minus
#: zero, because at zero refs only ``explain_number`` truncates — measured
#: 2026-08-30 and asserted by
#: :func:`test_the_overrunning_tools_are_the_measured_set`; this comment
#: read "nothing truncates" until that stopped being true. The zero case is not
#: skipped, it is covered by :func:`test_a_render_that_fits_is_never_stored`, which
#: asserts the complementary property there: the store gains one file per cut
#: payload and nothing for an uncut one.
CUT_REF_COUNTS = tuple(n for n in REF_COUNTS if n)


@pytest.mark.parametrize("n", CUT_REF_COUNTS)
def test_a_cut_render_is_stored_whole_and_its_locator_opens_it(golden_payloads, n):
    """The unit's whole claim, end to end on the tools that actually overrun.

    Six things, and they are one property: a cut render carries a locator, the
    locator is one, the stored text is the COMPLETE render (not the delivered
    prefix, and not the payload behind it), the notice's ``chars`` is that whole
    length, the payload still fits its cap, and the delivered prefix the model got
    is still the render's own first ``delivered_lines`` lines AFTER the notice
    took its room — so reserving it did not silently invalidate the T2 count.
    """
    examined = 0
    for name in sorted(OVERRUNNING):
        for gname, _a, _v, rendered, payload, text in _stored_case(golden_payloads,
                                                                   name, n):
            examined += 1
            note = payload[brain.SPILL_KEY]
            assert spill.is_locator(note["locator"]), note["locator"]
            assert note["chars"] == len(rendered), (
                f"{gname}: the notice says {note['chars']} characters and the "
                f"render is {len(rendered)}")
            assert note["note"] == brain.SPILL_NOTE
            assert len(text) <= brain._payload_cap(gname), (
                f"{gname} at {n} refs: {len(text)} characters against a "
                f"{brain._payload_cap(gname)} cap")

            back = spill.read(note["locator"], owner=OWNER)
            assert back == rendered, (
                f"{gname}: the stored text is not the composed render "
                f"({len(back or '')} chars stored against {len(rendered)} rendered)")
            assert len(payload["result"]) < len(rendered), (
                "nothing was actually cut, so this case is not the one it names")

            cont = payload.get(brain.CONTINUATION_KEY)
            if cont is not None:
                delivered = cont[brain.DELIVERED_LINES_KEY]
                assert (payload["result"].splitlines()[:delivered]
                        == rendered.splitlines()[:delivered]), (
                    f"{gname}: `delivered_lines` no longer describes the render "
                    "the model got — it was not recomputed after the notice took "
                    "its room")
    assert examined, (
        f"no golden was cut AND stored at {n} refs, so this test asserted nothing "
        "— either the truncating set has emptied or the write side is not wired")


def test_read_result_opens_a_locator_a_real_tool_result_printed(golden_payloads):
    """THE CHECK THAT USED TO BE UNREACHABLE, made reachable.

    Nothing printed a locator, so ``read_result``'s success path had never been
    exercised from the producing end — only from tests that wrote a spill by hand.
    This drives the whole loop: a real golden through the real render, cut by the
    real cap, stored by the real wiring, and the locator handed straight back to
    ``toolkit.read_result`` with an owner in ``ctx``, exactly as the agent loop
    would.

    And it asserts the recovery is WORTH something: the first page must carry text
    the inline payload did not deliver. A recovery that returns only what the model
    already had is a round spent for nothing.
    """
    examined = 0
    for name in sorted(OVERRUNNING):
        for gname, _a, _v, rendered, payload, _t in _stored_case(golden_payloads,
                                                                 name, 25):
            examined += 1
            locator = payload[brain.SPILL_KEY]["locator"]
            res = toolkit.read_result({"locator": locator}, {"owner": OWNER})
            assert not res.get("error"), res.get("error")
            page = res["data"]
            assert page["locator"] == locator
            assert page["chars"] == len(rendered)
            assert rendered.startswith(page["text"]), (
                "the recovered page is not a prefix of the render that was stored")
            assert len(page["text"]) > len(payload["result"]), (
                f"{gname}: one page of the stored copy ({len(page['text'])} chars) "
                f"is no more than the model already had inline "
                f"({len(payload['result'])}), so the recovery bought nothing")
            assert res.get("evidence") == [], (
                "read_result minted a ref; a re-read is not a measurement")
    assert examined, "no stored case reached read_result; this test proved nothing"


@pytest.mark.parametrize("owner", NO_IDENTITY)
def test_nothing_is_stored_without_an_identity(golden_payloads, owner):
    """No identity, no store — and the payload is the one it always was.

    Two anonymous callers are not one person, and a shared spill directory is
    exactly the "authenticating is not authorising" failure this repository
    records. The assertion is doubled on purpose: no key in the payload AND no
    byte on disk, because a store that wrote the file and then declined to
    advertise it would satisfy the first alone.
    """
    before = _stored_files()
    examined = 0
    for name in sorted(OVERRUNNING):
        for gname, args, value in _goldens_for(golden_payloads, name):
            text = brain._tool_message({"data": value}, _refs(25), gname, args,
                                       owner=owner)
            assert brain.SPILL_KEY not in json.loads(text), (
                f"{gname} spilled for owner={owner!r}")
            assert text == brain._tool_message({"data": value}, _refs(25), gname,
                                               args), (
                f"{gname}: an anonymous caller's payload is not the payload a "
                "caller with no owner argument at all would have received")
            examined += 1
    assert examined, "no golden was exercised"
    assert _stored_files() == before, "a spill was written for an anonymous caller"


def test_a_render_that_fits_is_never_stored(golden_payloads):
    """The store keeps what was LOST, not what was sent.

    A payload the cutter did not touch has nothing to recover, and storing it
    would put a copy of every rendered client workbook on disk for the TTL in
    exchange for nothing. Measured over the goldens at zero refs.

    CORRECTED 2026-08-30. The last line used to read ``_stored_files() == before``
    — "nothing at all was written" — which was a correct assertion only while its
    docstring's "where nothing truncates" held. It does not: ``explain_number``'s
    ``Verification!I37`` payload renders 5,872 characters against a 6,000 cap with
    no ref block, so one golden IS cut at zero refs and IS legitimately stored.
    The property being tested is unchanged and is now stated against the CUT count
    rather than against zero: the store grew by exactly one file per cut payload,
    so no uncut render reached it. Weakening this to "grew by at most the cut
    count" would let an uncut render through whenever a cut one did not store.
    """
    before = _stored_files()
    uncut = cut = 0
    for gname, args, value in golden_payloads:
        payload = json.loads(brain._tool_message({"data": value}, [], gname, args,
                                                 owner=OWNER))
        if "[payload cap:" in str(payload.get("result", "")):
            cut += 1
            continue
        uncut += 1
        assert brain.SPILL_KEY not in payload, f"{gname} was stored but was not cut"
    assert uncut, "every golden truncated at zero refs; this test proved nothing"
    assert len(_stored_files()) == len(before) + cut, (
        "the store did not gain exactly one file per cut payload, so either an "
        "uncut render was written to it or a cut one was not")


@pytest.mark.parametrize("how", ["refuses", "raises"])
def test_a_store_that_refuses_or_raises_costs_the_result_nothing(monkeypatch,
                                                                 golden_payloads,
                                                                 caplog, how):
    """The DSH rule: a full disk must not cost a 55-second measurement.

    ``spill.put`` is documented never to raise, and the ``raises`` case is here
    anyway — the rule being kept is "the measurement outranks the copy", and a
    rule that holds only while another module keeps its promise is the shape this
    repository has already paid for. Both failures must produce the payload the
    caller would have received with no store at all, byte for byte.

    That byte-for-byte comparison is also the regression pin for a real defect
    found while writing this: the re-fit after the notice is dropped measures the
    payload with the previous pass's render still in it unless the render block is
    removed first, which starved ``sweep_changes`` at 20 refs to the 256-character
    floor. Without the drop path reproducing the no-spill bytes exactly, that bug
    is invisible.
    """
    def boom(*_a, **_kw):
        raise OSError(28, "No space left on device")

    examined = 0
    for name in sorted(OVERRUNNING):
        for gname, args, value in _goldens_for(golden_payloads, name):
            plain = brain._tool_message({"data": value}, _refs(25), gname, args,
                                        owner=None)
            monkeypatch.setattr(spill, "put",
                                boom if how == "raises" else lambda *_a, **_k: None)
            with caplog.at_level(logging.WARNING, logger="arx.brain"):
                text = brain._tool_message({"data": value}, _refs(25), gname, args,
                                           owner=OWNER)
            monkeypatch.undo()
            assert brain.SPILL_KEY not in json.loads(text), (
                f"{gname}: a locator was advertised for a spill that failed")
            assert text == plain, (
                f"{gname}: a failed store changed the payload by "
                f"{len(text) - len(plain)} characters")
            examined += 1
    assert examined, "no golden was exercised"
    assert any("spill" in r.getMessage() for r in caplog.records), (
        "every store failure was silent")


def test_the_notice_is_dropped_when_it_is_what_starves_the_result(monkeypatch,
                                                                  golden_payloads,
                                                                  caplog):
    """A note about a result must never cost the result — the same delta rule the
    continuation is held to, measured at both ends.

    The cap is walked down until the notice stops being affordable. Both sides
    have to exist for this to be a rule rather than a preference: at some cap the
    notice IS carried over a cut render, and at some smaller cap it is dropped and
    the result is still delivered. A test that only saw one side would pass on a
    wiring that always dropped it, which is the failure mode of the whole unit.
    """
    name = "sweep_changes"
    gname, args, value = _goldens_for(golden_payloads, name)[0]
    kept = dropped = 0
    for cap in (9000, 6000, 4000, 3000, 2000, 1500, 1000, 700, 500, 400):
        monkeypatch.setitem(brain.PAYLOAD_CAP_BY_TOOL, name, cap)
        with caplog.at_level(logging.WARNING, logger="arx.brain"):
            text = brain._tool_message({"data": value}, [], gname, args, owner=OWNER)
        payload = json.loads(text)
        assert len(text) <= cap, f"cap {cap}: {len(text)} characters"
        assert payload.get("result"), (
            f"cap {cap}: the result was sacrificed to a note about the result")
        if brain.SPILL_KEY in payload:
            kept += 1
        else:
            dropped += 1
            # And dropping it costs nothing beyond itself: the payload is the one
            # a caller with no identity would have received at the same cap.
            assert text == brain._tool_message({"data": value}, [], gname, args,
                                               owner=None), (
                f"cap {cap}: the dropped-notice payload is not the no-spill payload")
    assert kept, "the notice was never carried at any cap; the write side is dead"
    assert dropped, (
        "the notice was affordable at every cap down to 400 characters, so the "
        "guard was never exercised — lower the smallest cap and re-measure")
    assert any("starve the result" in r.getMessage() for r in caplog.records), (
        "the drop was silent")


def test_the_stored_text_is_the_composed_render_and_its_frames_are_balanced(
        golden_payloads):
    """A spill is a RENDER, never the payload behind it — and the framing holds.

    This is the invariant the whole replay posture rests on. What is stored has
    already been through ``_frame_untrusted_payload`` (so every quoted workbook or
    corpus leaf is inside an ``<untrusted-content>`` block) and through
    ``_render_or_none``'s refusal (so no render with an unbalanced frame can reach
    the store at all). Replaying it therefore reproduces exactly the posture the
    model had inline, and ``read_result`` adds no frame of its own — which would
    nest, and ``_frames_balanced`` is written on the premise that frames do not.

    Storing ``data`` instead of the render is the plausible wrong implementation:
    it would put text into the store that had never been through that refusal. So
    the assertion is not merely "the frames balance" — it is that what came back is
    the render and is NOT the JSON of the payload.
    """
    examined = framed = 0
    for name in sorted(OVERRUNNING):
        for gname, _a, value, rendered, payload, _t in _stored_case(golden_payloads,
                                                                    name, 25):
            back = spill.read(payload[brain.SPILL_KEY]["locator"], owner=OWNER)
            examined += 1
            assert back == rendered
            assert brain._frames_balanced(back), f"{gname}: stored an unbalanced frame"
            assert back != json.dumps(value, ensure_ascii=False, default=str), (
                f"{gname}: the raw payload was stored instead of the render")
            if brain._frame_opens(back):
                framed += 1
    assert examined, "no stored case; this test proved nothing"
    assert framed, (
        "not one stored render carried an untrusted frame, so the balance "
        "assertion above never had anything to balance — `search_knowledge` and "
        "`check_compliance` quote corpus text and are expected to")


def test_read_result_never_stores_its_own_page(monkeypatch, golden_payloads):
    """Recovery is not a thing to recover.

    Storing a ``read_result`` page would put a copy of a copy under a second
    locator, and a model following the new one would page the same text again, one
    indirection deeper — with ``READ_RESULT_MAX_CALLS`` counting every trip. The
    exemption is asserted against a page that WOULD otherwise be stored: the cap
    is forced small enough that the render is genuinely cut, so this is a refusal
    and not a case that never arose.

    300, measured rather than picked. ``read_result``'s five golden renders are
    113, 308, 310, 357 and 434 characters (2026-08-29), and ``_fill`` never offers
    the block less than ``RESULT_FLOOR_CHARS`` (256) however small the cap, so a
    cap above ~452 cuts none of them. At 300 the four largest are cut.
    """
    name = "read_result"
    goldens = _goldens_for(golden_payloads, name)
    assert goldens, "no read_result golden; this parametrisation is stale"
    before = _stored_files()
    cut = 0
    monkeypatch.setitem(brain.PAYLOAD_CAP_BY_TOOL, name, 300)
    for gname, args, value in goldens:
        text = brain._tool_message({"data": value}, [], gname, args, owner=OWNER)
        payload = json.loads(text)
        if "[payload cap:" not in str(payload.get("result", "")):
            continue
        cut += 1
        assert brain.SPILL_KEY not in payload, "a read_result page was stored"
    assert cut, (
        "no read_result golden was cut even at a 300-character cap, so the "
        "exemption was never reached — lower the cap and re-measure")
    assert _stored_files() == before
    assert name in brain.SPILL_EXEMPT


def test_another_owner_cannot_open_a_stored_render(golden_payloads):
    """Ownership here is the PATH, not a comparison somebody could forget.

    A locator minted for OWNER resolves to nothing for anybody else, and the
    positive control in the same call is what stops this passing by resolving
    nothing at all — the 2026-08-24 lesson, where a reviewer read
    "CLIENT NAME: Jane Doe, 12 Privet Drive" out of another owner's workbook
    because a scoped-looking helper had the owner argument omitted.
    """
    examined = 0
    for name in sorted(OVERRUNNING):
        for _g, _a, _v, rendered, payload, _t in _stored_case(golden_payloads,
                                                              name, 25):
            locator = payload[brain.SPILL_KEY]["locator"]
            assert spill.read(locator, owner=OWNER) == rendered   # positive control
            assert spill.read(locator, owner=OTHER_OWNER) is None
            res = toolkit.read_result({"locator": locator}, {"owner": OTHER_OWNER})
            assert res.get("error"), "another owner's read_result succeeded"
            examined += 1
    assert examined, "no stored case; this test proved nothing"


@pytest.mark.parametrize("n", REF_COUNTS)
def test_the_placeholder_locator_never_reaches_the_model(golden_payloads, n):
    """The stand-in used to PRICE the notice is never delivered.

    The notice is costed before anything is written to disk, so that a spill the
    caller has already decided it cannot afford to advertise is never created — a
    rendered tool result can carry a client's name and address, and one nobody
    will ever be offered is pure retained risk. That pricing needs a string of a
    real locator's exact width. It is deliberately not hex, so ``is_locator``
    refuses it; this asserts the stronger property, that it is not in the payload
    at all, on either path.
    """
    for gname, args, value in golden_payloads:
        for owner in (OWNER, None):
            text = brain._tool_message({"data": value}, _refs(n), gname, args,
                                       owner=owner)
            assert brain._LOCATOR_PLACEHOLDER not in text, (
                f"{gname} at {n} refs (owner={owner!r}) delivered the placeholder")
    assert not spill.is_locator(brain._LOCATOR_PLACEHOLDER), (
        "the placeholder is a valid locator shape, so a leak would send the model "
        "looking for a file rather than being refused")


def test_the_notice_costs_what_this_file_measured_it_costing():
    """209 characters, pinned so that widening it is a decision and not a drift.

    Measured on this worktree (2026-08-29) by serialising the key and its object
    through ``brain._dump``: **209 characters**, against a 6,000-char cap (3.5%)
    or a 9,000-char cap (2.3%). What it buys was measured over the goldens in the
    same session: up to **4,645 characters** recovered on one ``sweep_changes``
    render, and 68,056 across the truncating set at three ref counts.

    ``chars`` is the WHOLE render and not the delivered part, deliberately: the
    delivered figure is ``continuation``'s to state, and two differently derived
    counts of one fact beside each other is how this platform's measured failures
    start.
    """
    notice = brain._spill_notice(brain._LOCATOR_PLACEHOLDER, 12_290)
    cost = len(brain._dump({brain.SPILL_KEY: notice})) - 2
    assert cost == 209, (
        f"the stored-result notice is now {cost} characters, not 209; re-measure "
        "and update this file's numbers rather than the assertion")
    assert set(notice) == {"locator", "chars", "note"}
    assert notice["chars"] == 12_290
    assert "read_result" in brain.SPILL_NOTE, (
        "the notice does not name the tool that opens it")


def test_the_wiring_refuses_an_anonymous_owner_before_the_store_does():
    """Two independent refusals for one rule, and this pins BOTH of them.

    ``spill.put`` refuses an anonymous owner and ``_spillable`` refuses it first.
    That is deliberate duplication: on 2026-08-24 nineteen routes reached
    ``_uploaded_path`` having simply left the owner off, and the fix was to make
    forgetting impossible rather than to trust one layer to remember. A test that
    checked only the outcome would go on passing if either half were deleted.
    """
    for owner in NO_IDENTITY:
        assert brain._spillable("sweep_changes", owner) is False, owner
        assert spill.put("x" * 100, owner=owner) is None, owner
    assert brain._spillable("sweep_changes", OWNER) is True
    assert brain._spillable("read_result", OWNER) is False, (
        "the exemption is not being read by `_spillable`")


@pytest.mark.parametrize("n", REF_COUNTS)
def test_no_payload_overruns_its_cap_on_any_golden(golden_payloads, n):
    """The cap is a promise, and it was being missed by up to five characters.

    Measured on this worktree (2026-08-29) through ``_tool_message`` with no spill
    involved — ``owner=None``, which is the pre-T3 path byte for byte:
    ``compare_files`` at 20 refs finished at **6,005 against a 6,000 cap** and
    ``sweep_changes`` at 20 refs at **9,002 against 9,000**.

    The cause is in the correction loop, not in either render. It subtracts the
    OVERSHOOT from the budget, and ``_fit_text`` only emits a shorter block when
    the budget falls past a line boundary — so on a render whose lines are longer
    than the overshoot, eight passes move the budget forty characters and move the
    cut zero times. ``brain._tool_message`` now finishes with a pass that budgets
    against what the render actually EMITTED rather than the room it was offered,
    which cannot fail to shrink it; it runs only while the payload is over its
    cap, so a differential over 428 (golden, ref-count) pairs found **425
    byte-identical and 3 differing — exactly those two payloads**.

    Both were pre-existing and neither is large. They are here because a cap that
    is only nearly held is the reason ``citable_evidence`` needed a budget of its
    own in the first place, and because this is the assertion that would have
    caught them: it is over every golden, at every ref count, on both paths.
    """
    checked = 0
    for gname, args, value in golden_payloads:
        cap = brain._payload_cap(gname)
        for owner in (None, OWNER):
            text = brain._tool_message({"data": value}, _refs(n), gname, args,
                                       owner=owner)
            assert len(text) <= cap, (
                f"{gname} at {n} refs (owner={owner!r}): {len(text)} characters "
                f"against a {cap} cap")
            checked += 1
    assert checked, "no golden was measured"
