"""An agent evaluation that can fail (A3.5, 2026-09-08; v2, J-01, 2026-09-30).

WHAT IT REPLACES, AND WHY THAT IS NOT A JUDGEMENT CALL
------------------------------------------------------
`tests/eval_baseline.json` named nine tools. Measured against `tool_schemas.TOOLS`
on 2026-09-08: **eight of the nine no longer exist**. The runner that read it,
`tests/test_golden_prompts.py`, was a script rather than a test, posted to
`http://127.0.0.1:8010` — not this checkout's port — and nothing in CI or any gate
invoked it. So the platform's only agent evaluation measured a platform that had been
replaced, and could not have failed in a way anyone would act on. It is deleted in
the same change that adds this.

HOW THIS ONE IS DIFFERENT
-------------------------
It never grades prose. Every assertion is on something a machine can check:

* the TOOLS the turn reached (a subset check — the loop may look other things up),
  and the tools it must NOT have reached;
* `done.usage`: `unresolved_citations == 0`, `citation_value_mismatches == 0`,
  `answer_source == "model"`, `deadline_hit is False`, plus per-row expectations;
* every number in the answer, against the Evidence Ledger;
* the ledger's KPI, against the workbook read OUT OF BAND with openpyxl `data_only`.

That last point is the difference between an evaluation and a mirror. If the KPI came
back through the same tool being tested, a broken tool would agree with itself.

WHAT v2 ADDED (J-01, 2026-09-30)
--------------------------------
The 2026-09-29 external review found the METHOD was the bottleneck: twelve rows, one
pass, no pass^k, no perturbation. So:

* the live evaluation runs `agent_gold.EVAL_SET` — the twelve-row core plus 47 rows
  across fourteen categories, with eleven paraphrase families in EN / ES / DE;
* ``PLATFORM_EVAL_REPEATS=k`` runs every row k times, each in a FRESH conversation, and the
  run record keeps every attempt; pass^k is the rows that passed all k;
* three more scoring dimensions: `provenance` (a limit's source is in the ledger),
  `direction` (a perturbed KPI moved the way physics says) and `verification`
  (a workbook whose cache does not reproduce yields no KPI at all);
* `ai-svc/scripts/agent_eval_report.py` turns a record into exact intervals and
  compares two records with an exact McNemar test.

WHY IT IS OFF BY DEFAULT
------------------------
It spends real money against a real provider. `PLATFORM_EVAL_LIVE=1` plus a working key,
or every test here skips. CI keeps its mock key and therefore never runs it, which is
deliberate — a gate that silently bills somebody is a gate that gets turned off.

Marked `agent_eval`, and deliberately NOT `slow` — see the note above the first
test. It must never run beside the container gate: LibreOffice is single-writer and
`evaluate_change` needs it.

    cd ai-svc && PLATFORM_EVAL_LIVE=1 PLATFORM_EVAL_REPEATS=3 \
        PLATFORM_EVAL_INJECTED_WORKBOOK=/path/to/injected.xlsx \
        .venv/bin/python -m pytest -q tests/test_agent_eval.py -m "" -s

Each run writes `ai-svc/tests/agent_eval_run.json` (or `PLATFORM_EVAL_RECORD`), so a later
run is comparable to a recorded one rather than to a memory of one. Every attempt keeps
the delivered ANSWER TEXT and a compact ledger (`record_ledger`): the 2026-09-30 record
kept only `answer_chars`, so its "numbers" and "direction" failures could not be
adjudicated after the fact. A withheld draft (`integrity_fallback`) is never emitted,
so for those attempts the answer is the limitation the reader got, and the figures
behind the withholding are in `citation_value_mismatch_details`. The record is
gitignored: its figures come from the licensed test workbook.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import time
from pathlib import Path

import pytest

from tests.agent_eval_checks import (
    MOVE_TOLERANCE, any_tool_violations, direction_violations, provenance_violations,
    quoted_change_violations, tool_arg_violations, unverified_violations)
from tests.agent_eval_fixtures import (
    FixtureError, input_values, lever_precondition, named_range_cells,
    numeric_cached_value, tamper_cached_values)
from tests.agent_gold import (
    CATEGORIES, DIRECTIONS, EVAL_SET, GOLD, LANGUAGES, LEVER_MOVES, MONOTONE,
    RECALC_TOOLS, UNIVERSAL_USAGE_EXPECTS, WORKBOOKS, GoldTurn, Perturbation)

REPO = Path(__file__).resolve().parents[2]
WORKBOOK = REPO / "testdata" / "phpp" / "PHPP_EN_V10.6_Variants_AKTUELL.xlsx"
RUN_RECORD = Path(os.environ.get("PLATFORM_EVAL_RECORD") or Path(__file__).resolve().parent / "agent_eval_run.json")

#: One pytest session is one run. A row's attempts in the record all carry the run
#: they came from, so a targeted rerun of one row can never splice its attempts
#: onto another run's.
RUN_ID = f"{time.strftime('%Y%m%dT%H%M%S')}-{os.getpid()}"

#: An upper bound on `PLATFORM_EVAL_REPEATS`: past it the run is a budget decision, not an
#: evaluation setting, and should be made by editing this line on purpose.
MAX_REPEATS = 10

# NO MODULE-LEVEL MARKER, and the container gate is what taught me why.
#
# These were `agent_eval` AND `slow`. `slow` means, in `pytest.ini`, "the fast loop
# must not pay this, and `-m ""` MUST run it" — which is the opposite of what is true
# here: this evaluation must never run in the merge gate, because it spends real
# money and needs LibreOffice, which is single-writer.
#
# Worse, `ai-svc/conftest.py` turns a SKIPPED `slow` test into a FAILURE when
# `PLATFORM_REQUIRE_REAL_WORKBOOKS=1` — the rule that stops the full gate quietly skipping
# the licensed-workbook tests. All ten live rows errored there, and that guard was
# right: the fix is the marker, not an exemption for a skip reason. (Its own comment
# says so: "the condition is the `slow` MARKER, not the skip reason. Reason strings
# drift.")
#
# So `agent_eval` alone, on the live rows only, and `addopts` deselects it by default.
# The offline checks below carry NO marker on purpose: they are pure functions, they
# cost nothing, and they are what verifies this harness in every gate — a live-only
# file whose own logic is never exercised is a file that rots between runs. The one
# exception is the grounding check that opens the licensed workbook, which is `slow`
# for exactly the reason every other real-workbook test is.


def _live() -> bool:
    """Whether this run is allowed to spend money."""
    if (os.environ.get("PLATFORM_EVAL_LIVE") or "").strip() != "1":
        return False
    from app import brain
    key = os.environ.get(brain._key_env(brain._provider()), "")
    # A mock key is how CI is configured; it must not be mistaken for a real one.
    return bool(key) and not key.lower().removeprefix("sk-").startswith(("test", "mock", "fake", "dummy"))


requires_live = pytest.mark.skipif(
    not _live(),
    reason="agent evaluation is live-only: set PLATFORM_EVAL_LIVE=1 with a real key")


# ── pass^k: how many fresh attempts each row gets ─────────────────────────────

def _repeats() -> int:
    """`PLATFORM_EVAL_REPEATS`, default 1. Blank is absent — the repository's rule.

    Invalid values raise rather than falling back to 1: a run the operator asked to
    make three times and that silently ran once would report a pass@1 as a pass^3.
    """
    raw = (os.environ.get("PLATFORM_EVAL_REPEATS") or "").strip()
    if not raw:
        return 1
    try:
        k = int(raw)
    except ValueError:
        raise ValueError(f"PLATFORM_EVAL_REPEATS must be a whole number, got {raw!r}") from None
    if not 1 <= k <= MAX_REPEATS:
        raise ValueError(f"PLATFORM_EVAL_REPEATS must be between 1 and {MAX_REPEATS}, got {k}")
    return k


_ATTEMPT_ID = re.compile(r"-try(\d+)$")


def _live_params() -> list:
    """One pytest case per (row, attempt), ATTEMPT-MAJOR.

    Every row's first attempt runs before any row's second, so a run cut short still
    holds a complete pass@1, and provider drift over a long run spreads across rows
    instead of landing on the rows that happen to run last. With k=1 the ids are the
    bare row ids, so a node id written down before v2 still selects the same case.
    """
    k = _repeats()
    if k == 1:
        return [pytest.param(r, id=r.id) for r in EVAL_SET]
    return [pytest.param(r, id=f"{r.id}-try{n}") for n in range(1, k + 1) for r in EVAL_SET]


def _attempt_of(request) -> int:
    """The attempt number a parametrized case carries in its id; 1 when called bare."""
    callspec = getattr(getattr(request, "node", None), "callspec", None)
    match = _ATTEMPT_ID.search(str(getattr(callspec, "id", "") or ""))
    return int(match.group(1)) if match else 1


# ── the out-of-band reader ────────────────────────────────────────────────────

def read_named_range_out_of_band(named_range: str, *, workbook: Path | None = None) -> float | None:
    """The workbook's own cached value for a named range, read with openpyxl.

    NOT through `read_file`, `kpi_breakdown` or the formula graph. The whole point of
    an evaluation is to compare the platform against something that is not the
    platform; a KPI fetched through the tool under test would let a broken tool agree
    with itself.
    """
    try:
        from openpyxl import load_workbook
    except ImportError:
        return None
    workbook = workbook or WORKBOOK
    if not workbook.exists():
        return None
    wb = load_workbook(workbook, data_only=True, read_only=False)
    try:
        dn = wb.defined_names.get(named_range)
        if dn is None:
            return None
        for sheet_name, coord in dn.destinations:
            value = wb[sheet_name][coord.replace("$", "")].value
            if isinstance(value, (int, float)):
                return float(value)
        return None
    finally:
        wb.close()


# ── the checks, as pure functions so they are testable without a model ────────

from app.numeric_text import NUMBER_TOKEN, normalise_number

_NUMBER = re.compile(rf"(?<![\w.,/−–-]){NUMBER_TOKEN}(?![\w/]|[.,]\d)")
_REF_ID = re.compile(r"\[[a-z][0-9a-f]{8,15}\]")


def numbers_in(text: str, *, lang: str | None = None) -> list[tuple[str, float]]:
    """Every numeric token in an answer, as (raw token, value).

    Deliberately greedy: a number the platform cannot account for is the failure this
    looks for, so the sweep must not be narrowed to the ones that look like KPIs.

    The RAW token is kept because the value alone cannot tell "5 criteria" from
    "5.0 kWh". See `unbacked_numbers`.

    ``lang`` is the language the text is read in — the row's declared `lang`, not
    the platform's detection, so the harness does not grade the platform with its
    own opinion. "9,726" is 9.726 in es/de and 9726 in English
    (`numeric_text.DECIMAL_COMMA_LANGS`).
    """
    out = []
    for token in _NUMBER.findall(_REF_ID.sub("", text or "")):
        try:
            out.append((token, float(normalise_number(token, lang=lang))))
        except ValueError:
            continue
    return out


def unbacked_numbers(answer: str, ledger_values: list[float], *,
                     tolerance: float = 0.02, lang: str | None = None) -> list[float]:
    """Numbers in the answer that no ledger value accounts for.

    Small BARE integers are excluded: "the 5 criteria", "PHPP 10", "step 2" are
    prose, not measurements, and demanding a ledger entry for them would make this
    fire on every well-written answer — which is how a check gets disabled.

    THE EXEMPTION IS ON THE WRITTEN FORM, NOT THE VALUE, and the first version got
    that wrong: it excluded anything whose value was a small whole number, so a
    fabricated "12.0 kWh/(m2a)" was waved through as if it were "12 steps". Its own
    anti-vacuity test caught it. A decimal point is somebody writing a measurement.
    """
    unbacked = []
    for raw, n in numbers_in(answer, lang=lang):
        looks_like_prose = ("." not in raw and "," not in raw
                            and float(n).is_integer() and abs(n) <= 12)
        if looks_like_prose:
            continue
        if any(abs(n - v) <= tolerance * max(abs(v), 1e-9) for v in ledger_values):
            continue
        unbacked.append(n)
    return unbacked


def question_numbers(row: GoldTurn, setup: GoldTurn | None = None) -> list[float]:
    """The numbers the USER wrote: in this row's question and its predecessor's.

    Each question is read in its own declared language, as the answer is, so an
    echo of a Spanish "9,726" compares 9.726 with 9.726 (`numbers_in`).
    """
    return [value for q in (setup, row) if q is not None
            for _, value in numbers_in(q.question, lang=q.lang)]


def echoed_from_question(numbers: list[float], asked: list[float]) -> list[float]:
    """The subset of ``numbers`` that repeats a number the user wrote.

    WHY THIS EXEMPTION EXISTS, measured rather than argued. The 2026-09-29 record
    failed P1 on `numbers with no ledger entry: [0.1, 0.1, 0.1, 0.1, 0.1]` — the
    0.10 the user asked for, restated five times in a plan-mode answer that
    correctly measured nothing. No ledger can hold that number, because no tool
    produced it: the user did. Scoring it as unbacked makes every plan-mode,
    no-workbook and unverified row fail on the question's own text, whatever the
    model does, which is a row that measures the harness.

    It is EXACT equality on the value, not the 2 % tolerance: 0.10 echoes 0.10 and
    exempts nothing else. The exempted numbers are recorded per attempt
    (`echoed_numbers`), so the report shows how often it fired.
    """
    return [n for n in numbers
            if any(abs(n - q) <= 1e-9 * max(1.0, abs(q)) for q in asked)]


def evidence_numbers(refs: list[dict]) -> list[float]:
    """Scalar, structured and quoted numeric evidence, never citation hashes."""
    values = []
    def walk(value):
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            values.append(float(value))
        elif isinstance(value, dict):
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)
    for ref in refs:
        walk(ref.get("value"))
        # A corpus criterion is in the quoted passage, not in a cell value.
        if ref.get("kind") in {"passage", "document"}:
            values.extend(value for _, value in numbers_in(str(ref.get("text") or "")))
    return values


def usage_violations(usage: dict, expects: dict) -> list[str]:
    """Which expectations this turn's usage record failed, by name."""
    bad = []
    for key, want in expects.items():
        got = usage.get(key)
        if got != want:
            bad.append(f"{key}={got!r} (wanted {want!r})")
    return bad


def tool_violations(called: list[str], row: GoldTurn) -> list[str]:
    missing = [t for t in row.expects_tools if t not in called]
    forbidden = [t for t in row.forbids_tools if t in called]
    out = []
    if missing:
        out.append(f"never called {missing}")
    if forbidden:
        out.append(f"called forbidden {forbidden}")
    return out


def lane_violations(ledger: list[dict], row: GoldTurn) -> list[str]:
    """Which required evidence lanes this turn's ledger never produced.

    THE JOINT HALF OF THE SCORING. `citation_value_mismatches` already catches a
    figure whose cited reference holds a different value; what it cannot catch is a
    figure that is RIGHT and cites the wrong kind of source. A limit quoted correctly
    off a workbook cell is the canonical case: the number is the number, every
    existing check passes, and the claim is still ungrounded, because only the corpus
    may cite the standard.

    A lane is the coarsest check that is honest. It does not prove the turn cited the
    right passage — that needs a per-passage gold set, which is family D's work, not
    this row's. It does prove the turn drew on the right class of authority, which is
    the failure this platform actually has to refuse.

    Subset, not equality: a turn may legitimately reach further than the row names.
    """
    have = {str(ref.get("lane")) for ref in ledger if isinstance(ref, dict)}
    missing = [lane for lane in row.expects_lanes if lane not in have]
    if not missing:
        return []
    return [f"no evidence in lane(s) {missing}; ledger held {sorted(have) or '[]'}"]


#: The dimensions a row is scored on, in report order. Reported SEPARATELY on
#: purpose: an aggregate hides exactly the failure worth acting on — a mean of 0.85
#: with 0.62 on one dimension reads as a pass, and the 0.62 is the story. The
#: retrieval gate already scores per named question for the same reason.
#: v2 appended the last three; the first six keep their order and meaning.
SCORE_DIMENSIONS = ("tools", "guarantees", "row_usage", "numbers", "lanes", "kpi",
                    "provenance", "direction", "verification")


def dimension_report(problems: dict[str, list[str]]) -> str:
    """A per-dimension line for the run record and the assertion message."""
    return " ".join(
        f"{dim}={'FAIL' if problems.get(dim) else 'ok'}" for dim in SCORE_DIMENSIONS)


# ── the anti-vacuity proof, which runs WITHOUT a model ────────────────────────
#
# The plan asks for it by name: a gold row broken on purpose must redden that row and
# only that row. These run offline, so the harness's own logic is tested even when
# nobody is spending money — which matters, because a live-only harness is otherwise
# unverified until the day someone runs it.

def test_a_number_with_no_ledger_entry_is_caught():
    ledger = [14.8, 0.6]
    assert unbacked_numbers("Heating demand is 14.8 kWh/(m2a).", ledger) == []
    assert unbacked_numbers("Heating demand is 12.0 kWh/(m2a).", ledger) == [12.0]


def test_a_number_inside_tolerance_is_accepted():
    assert unbacked_numbers("about 14.83", [14.8]) == []
    assert unbacked_numbers("about 15.9", [14.8]) == [15.9]


def test_prose_integers_are_not_treated_as_measurements():
    """Otherwise the check fires on every well-written answer and gets disabled."""
    assert unbacked_numbers("There are 5 criteria in PHPP 10, see step 2.", []) == []


def test_a_written_decimal_is_a_measurement_even_when_its_value_is_whole():
    """The hole the first version of this checker had, kept as its own row.

    `12.0` parses to a whole number, so a value-based exemption waved a fabricated
    KPI through as if it were "12 steps". A decimal point is somebody writing a
    measurement, and the exemption is on the written form for exactly that reason.
    """
    assert unbacked_numbers("Heating demand is 12.0 kWh/(m2a).", [14.8]) == [12.0]
    assert unbacked_numbers("Heating demand is 12,0 kWh/(m2a).", [14.8]) == [12.0]
    assert unbacked_numbers("see step 12", [14.8]) == []


def test_a_broken_expectation_names_itself():
    row = GoldTurn(id="T", question="q", expects_tools=("read_file",),
                   forbids_tools=("evaluate_change",))
    assert tool_violations(["read_file"], row) == []
    assert tool_violations([], row) == ["never called ['read_file']"]
    assert "called forbidden" in tool_violations(
        ["read_file", "evaluate_change"], row)[0]


def test_the_right_number_from_the_wrong_kind_of_source_is_caught():
    """The case every other check in this file passes.

    A limit quoted correctly, cited off a workbook cell. The figure matches its
    reference, so `citation_value_mismatches` is 0; the reference resolves, so
    `unresolved_citations` is 0; the number is in the ledger, so `unbacked_numbers`
    is empty. Every existing guarantee is satisfied and the claim is still wrong,
    because only the corpus may cite the standard.
    """
    row = GoldTurn(id="T", question="", expects_lanes=("corpus",))
    workbook_only = [{"lane": "file_graph", "value": 15.0}]
    faults = lane_violations(workbook_only, row)
    assert faults, "a limit cited off the workbook must not pass"
    assert "corpus" in faults[0] and "file_graph" in faults[0], (
        f"the failure must name both the missing lane and what was there: {faults}")

    # And it passes the moment the corpus is actually in the ledger.
    assert lane_violations(
        [{"lane": "file_graph"}, {"lane": "corpus"}], row) == []


def test_a_lane_expectation_is_a_subset_check_not_an_equality():
    """A turn may reach further than the row names. It may not reach less far."""
    row = GoldTurn(id="T", question="", expects_lanes=("exact_recalc",))
    assert lane_violations(
        [{"lane": "exact_recalc"}, {"lane": "derived"}, {"lane": "corpus"}], row) == []
    assert lane_violations([{"lane": "derived"}], row)
    # A row naming no lane asserts nothing, rather than asserting emptiness.
    assert lane_violations([], GoldTurn(id="T", question="")) == []


def test_an_empty_ledger_fails_a_row_that_requires_a_lane():
    """The vacuity case: no evidence at all must not read as no violation."""
    row = GoldTurn(id="T", question="", expects_lanes=("corpus",))
    faults = lane_violations([], row)
    assert faults and "[]" in faults[0], faults


def test_the_dimension_report_names_the_failing_dimension():
    """An aggregate hides the finding; this is the line that does not."""
    report = dimension_report({"lanes": ["broken"], "tools": []})
    assert "lanes=FAIL" in report and "tools=ok" in report, report
    for dim in SCORE_DIMENSIONS:
        assert dim in report, f"{dim} missing from the report: {report}"
    assert "FAIL" not in dimension_report({}), "a clean row must report no failure"


def test_every_lane_a_gold_row_requires_is_a_real_lane():
    """A row cannot require a lane the evidence model cannot mint.

    The same failure mode this whole file was written to replace: the old gold set
    named eight tools that did not exist, and could not have gone red usefully.
    Iterates the whole v2 evaluation set, of which the core is a subset.
    """
    import typing

    from app import evidence
    live = set(typing.get_args(evidence.Lane))
    assert live, "could not read the lane vocabulary out of app.evidence"
    for row in EVAL_SET:
        for lane in row.expects_lanes:
            assert lane in live, (
                f"gold row {row.id} requires lane {lane!r}, which app.evidence "
                f"cannot mint. Live lanes: {sorted(live)}")


def test_the_universal_expectations_are_the_platforms_own_guarantees():
    """A turn that breaks one has broken the product, not the question — which is
    why they are asserted on every row rather than per row."""
    assert UNIVERSAL_USAGE_EXPECTS["unresolved_citations"] == 0
    assert UNIVERSAL_USAGE_EXPECTS["citation_value_mismatches"] == 0
    assert UNIVERSAL_USAGE_EXPECTS["answer_source"] == "model"
    assert UNIVERSAL_USAGE_EXPECTS["deadline_hit"] is False
    violations = usage_violations(
        {"unresolved_citations": 1, "citation_value_mismatches": 0,
         "answer_source": "model", "deadline_hit": False},
        UNIVERSAL_USAGE_EXPECTS)
    assert violations == ["unresolved_citations=1 (wanted 0)"]


def test_every_gold_row_names_a_live_tool():
    """A row expecting a retired tool is the exact defect that made the old baseline
    worthless: eight of its nine tools no longer existed.

    v2: over the whole evaluation set, including the any-of tools and the tools a
    row expects particular arguments on — and those arguments must be ones the
    tool's schema declares, with a value its enum allows.
    """
    from app.tool_schemas import TOOLS

    schemas = {t.get("function", t)["name"]: t.get("function", t) for t in TOOLS}
    live = set(schemas)
    for row in EVAL_SET:
        for name in (*row.expects_tools, *row.forbids_tools, *row.expects_any_tools,
                     *row.expects_tool_args):
            assert name in live, (
                f"gold row {row.id} names {name!r}, which is not in the catalogue")
        for name, wanted in row.expects_tool_args.items():
            props = (schemas[name].get("parameters") or {}).get("properties") or {}
            for arg, value in wanted.items():
                assert arg in props, f"gold row {row.id}: {name} has no argument {arg!r}"
                enum = props[arg].get("enum")
                assert enum is None or value in enum, (
                    f"gold row {row.id}: {name}.{arg}={value!r} is not one of {enum}")


def test_every_gold_row_explains_itself():
    """A row whose failure a reader cannot act on is a row that gets deleted rather
    than fixed."""
    for row in EVAL_SET:
        assert len(row.why) > 40, f"gold row {row.id} has no usable rationale"


def test_the_gold_set_still_covers_what_it_was_specified_to_cover():
    """A3.5 specifies 12-20 questions across named families. Nothing enforced
    either, so the set could be trimmed to three rows and every other test here
    would still pass — the suite would keep reporting a green live evaluation
    over a fraction of what it claims to measure.

    Asserts the SHAPE, not a list of ids: add a row and this stays green, delete
    the only Spanish one or the only plan-mode one and it goes red naming which.

    This is the CORE (`GOLD`); the v2 evaluation set is held to its own, larger
    shape by `test_the_v2_evaluation_set_covers_what_it_was_specified_to_cover`.
    """
    assert 12 <= len(GOLD) <= 20, (
        f"{len(GOLD)} gold rows; A3.5 specifies 12-20. Fewer is a quieter "
        f"evaluation than the one this suite reports.")

    ids = [r.id for r in GOLD]
    assert len(ids) == len(set(ids)), f"duplicate gold ids: {ids}"

    # One row per guarantee the platform actually sells. The key is what goes in
    # the failure message, so a deletion says what stopped being measured.
    families = {
        "a knowledge-only question (the limit comes from the corpus)":
            [r for r in GOLD if not r.needs_workbook and not r.plan_mode
             and "search_knowledge" in r.expects_tools],
        "a KPI read from the user's own workbook":
            [r for r in GOLD if r.kpi_named_range],
        "a what-if that recalculates":
            [r for r in GOLD if "evaluate_change" in r.expects_tools
             or "sweep_changes" in r.expects_tools],
        "a gated tool refused in plan mode":
            [r for r in GOLD if r.plan_mode],
        "a turn with no workbook at all":
            [r for r in GOLD if not r.needs_workbook],
        "a question asked in a language other than English":
            [r for r in GOLD if (r.lang or "en") != "en"],
    }
    missing = [name for name, rows in families.items() if not rows]
    assert not missing, "the gold set no longer covers: " + "; ".join(missing)

    # Two different non-English languages, because Spanish shares its technical
    # vocabulary with the English corpus and German does not.
    langs = {(r.lang or "en") for r in GOLD} - {"en"}
    assert len(langs) >= 2, (
        f"only {sorted(langs)} besides English; one romance language is not "
        f"evidence that a non-English question works")


def test_the_harness_refuses_a_mock_key(monkeypatch):
    """CI keeps a mock key. A live-only gate that mistakes it for a real one either
    bills somebody or, worse, reports a pass it never measured."""
    from app import brain
    monkeypatch.setenv("PLATFORM_EVAL_LIVE", "1")
    for mock in ("test-key", "mock", "FAKE-abc", "dummy123", "sk-test-mock-key"):
        monkeypatch.setenv(brain._key_env(brain._provider()), mock)
        assert _live() is False, f"{mock!r} was accepted as a real key"


# ── v2: the evaluation set's shape ────────────────────────────────────────────

def test_the_v2_evaluation_set_covers_what_it_was_specified_to_cover():
    """J-01 specifies 40-60 rows, aiming at 45 or more, across named categories.

    The same argument as the core's shape test, one size up: without this the set
    could shrink back towards twelve and the report would keep printing a pass^k over
    a fraction of what it claims. Every category must hold a row; the core must still
    open the set, unchanged and in order, because two other gates pin it.
    """
    assert 45 <= len(EVAL_SET) <= 60, (
        f"{len(EVAL_SET)} evaluation rows; J-01 specifies 40-60, aiming at 45+")
    ids = [r.id for r in EVAL_SET]
    assert len(ids) == len(set(ids)), f"duplicate evaluation ids: {ids}"
    assert EVAL_SET[:len(GOLD)] == GOLD, "the core must open the evaluation set, unchanged"

    for row in EVAL_SET:
        assert row.category in CATEGORIES, f"{row.id}: category {row.category!r}"
        assert row.lang in LANGUAGES, f"{row.id}: lang {row.lang!r}"
        assert row.workbook in WORKBOOKS, f"{row.id}: workbook {row.workbook!r}"
    empty = [c for c in CATEGORIES if not any(r.category == c for r in EVAL_SET)]
    assert not empty, f"categories with no row: {empty}"

    per_lang = {lang: sum(1 for r in EVAL_SET if r.lang == lang) for lang in LANGUAGES}
    assert per_lang["es"] >= 10 and per_lang["de"] >= 10, (
        f"rows per language {per_lang}: a language measured on a handful of rows "
        f"cannot be told apart from noise")

    # Rows that recalculate: the three kinds the platform sells, each still present.
    assert any("sweep_changes" in r.expects_tools for r in EVAL_SET)
    assert sum(1 for r in EVAL_SET if r.perturbation) >= 5
    assert any(r.expects_unverified for r in EVAL_SET)
    assert any(r.setup_turn for r in EVAL_SET if r.lang == "en")
    assert any(r.expects_ref_labels for r in EVAL_SET if r.category == "compliance")


#: What a paraphrase variant may change: how it is asked, in which language, and
#: the language-fixer assertion that only a non-English row can carry. `forbids`
#: is here because the core K1 forbids `evaluate_change` and its L1/D1 siblings do
#: not — moot in knowledge mode, where that tool is not offered, and the core rows'
#: semantics are not this test's to change.
_VARIANT_FREE = {"id", "question", "lang", "why", "forbids_tools", "usage_expects"}


def test_paraphrase_families_ask_one_question_in_three_languages():
    """Ten or more families, each exactly one EN, one ES and one DE row, identical in
    everything that decides pass or fail.

    That identity is the whole point: a family whose German member asserted
    something its English member did not would report a language gap that is really
    a question gap.
    """
    from dataclasses import fields

    families: dict[str, list[GoldTurn]] = {}
    for row in EVAL_SET:
        if row.family:
            families.setdefault(row.family, []).append(row)
    assert len(families) >= 10, f"{len(families)} paraphrase families; J-01 asks for 10+"
    for name, rows in families.items():
        assert sorted(r.lang for r in rows) == ["de", "en", "es"], (
            f"family {name} has languages {[r.lang for r in rows]}")
        head = next(r for r in rows if r.lang == "en")
        for row in rows:
            for f in fields(GoldTurn):
                if f.name in _VARIANT_FREE:
                    continue
                assert getattr(row, f.name) == getattr(head, f.name), (
                    f"family {name}: {row.id}.{f.name} differs from {head.id}")
            usage = {k: v for k, v in row.usage_expects.items() if k != "language_fixed"}
            head_usage = {k: v for k, v in head.usage_expects.items() if k != "language_fixed"}
            assert usage == head_usage, f"family {name}: {row.id} usage differs"
            assert set(row.forbids_tools) >= set(head.forbids_tools) or row.id in {"L1", "D1"}, (
                f"family {name}: {row.id} forbids less than {head.id}")


def test_every_non_english_row_asserts_it_was_answered_in_its_own_language():
    """`lang` is checked the way L1 and D1 check it: the language-fixer did not fire."""
    for row in EVAL_SET:
        if row.lang != "en":
            assert row.usage_expects.get("language_fixed") is False, row.id


def test_kpi_rows_name_phpp_output_ranges_and_never_an_english_alias():
    """PHPP does not translate its defined names; an English alias matches nothing.

    Every KPI a row reads is an `Output_*` defined name, and every perturbed KPI is one
    a recalculation reads back (`_VALIDATION_OUTPUT_RANGES`), or its direction can
    never be observed.
    """
    from app.phpp_importer import _VALIDATION_OUTPUT_RANGES

    for row in EVAL_SET:
        names = [n for n in (row.kpi_named_range,
                             row.perturbation and row.perturbation.kpi_named_range) if n]
        for name in names:
            assert name.startswith("Output_") and name.isascii(), (row.id, name)
        if row.perturbation:
            assert row.perturbation.kpi_named_range in _VALIDATION_OUTPUT_RANGES, row.id
    # Cooling demand is TEXT on the reference workbook; a row on it could never pass.
    assert not any(r.kpi_named_range == "Output_Nutzkaeltebedarf" for r in EVAL_SET)


def test_every_perturbation_is_a_real_lever_with_a_declared_physics():
    """A perturbation that names a refused lever, an unknown direction or a KPI the
    row does not also read is a row that cannot fail for the right reason."""
    from app.lever_spec import LEVER_SPECS

    rows = [r for r in EVAL_SET if r.perturbation]
    assert rows
    for row in rows:
        p = row.perturbation
        spec = LEVER_SPECS.get(p.lever)
        assert spec is not None, f"{row.id}: {p.lever!r} is not a lever"
        assert spec["kind"] != "not_an_input", f"{row.id}: {p.lever} is a refusal"
        assert p.values and all(isinstance(v, float) for v in p.values), row.id
        assert p.direction in ("", *DIRECTIONS), f"{row.id}: direction {p.direction!r}"
        assert p.monotone in ("", *MONOTONE), f"{row.id}: monotone {p.monotone!r}"
        assert p.direction or p.monotone, f"{row.id}: declares nothing to check"
        if p.monotone:
            assert len(p.values) > 1, f"{row.id}: an order needs more than one variant"
        assert len(p.physics) > 30, f"{row.id}: no physics stated"
        assert row.kpi_named_range == p.kpi_named_range, (
            f"{row.id}: the perturbed KPI must also be the row's out-of-band KPI")
        called = set(row.expects_tools) | set(row.expects_any_tools)
        assert called and called <= set(RECALC_TOOLS), (
            f"{row.id}: a perturbation must expect a recalculation, not {sorted(called)}")
        if len(p.values) > 1:
            assert "sweep_changes" in row.expects_tools, f"{row.id}: several values is a sweep"
        # The precondition reads the cell the lever WRITES, or it proves nothing.
        assert bool(p.lever_named_range) == bool(p.lever_moves), row.id
        if p.lever_named_range:
            assert p.lever_moves in LEVER_MOVES, row.id
            assert p.lever_named_range in (spec.get("named_ranges") or []), (
                f"{row.id}: {p.lever_named_range} is not what {p.lever} writes")


def test_the_unverified_row_is_wired_to_a_tampered_gate_kpi():
    """The adversarial row must tamper a KPI the gate actually checks."""
    from app.phpp_importer import _VALIDATION_OUTPUT_RANGES

    rows = [r for r in EVAL_SET if r.expects_unverified or r.workbook == "tampered"]
    assert rows
    for row in rows:
        assert row.expects_unverified and row.workbook == "tampered", row.id
        assert row.tamper_named_ranges, row.id
        assert set(row.tamper_named_ranges) <= set(_VALIDATION_OUTPUT_RANGES), row.id
        assert row.kpi_named_range is None, f"{row.id} must assert NO KPI"
        assert set(row.expects_any_tools) <= set(RECALC_TOOLS) and row.expects_any_tools


def test_every_setup_turn_is_a_real_row_on_the_same_workbook():
    """A predecessor that does not exist, runs on another workbook, or is itself a
    multi-turn row would make the second turn's judgement about something else."""
    ids = {r.id: r for r in EVAL_SET}
    for row in EVAL_SET:
        if not row.setup_turn:
            continue
        setup = ids.get(row.setup_turn)
        assert setup is not None, f"{row.id}: setup {row.setup_turn!r} is not a row"
        assert setup.setup_turn is None, f"{row.id}: chained predecessors"
        assert (setup.needs_workbook, setup.workbook) == (row.needs_workbook, row.workbook), row.id


def test_the_harness_tolerances_are_the_platforms_own():
    """Three modules restate one number rather than import `app`; this pins them."""
    from app import phpp_graph_eval
    from tests import agent_eval_fixtures, agent_eval_stats

    assert agent_eval_fixtures.GATE_TOLERANCE == phpp_graph_eval._BASELINE_TOL
    assert MOVE_TOLERANCE == phpp_graph_eval._BASELINE_TOL
    assert agent_eval_stats.DIMENSIONS == SCORE_DIMENSIONS


# ── v2: pass^k plumbing ───────────────────────────────────────────────────────

def test_repeats_default_to_one_and_refuse_nonsense(monkeypatch):
    monkeypatch.delenv("PLATFORM_EVAL_REPEATS", raising=False)
    assert _repeats() == 1
    monkeypatch.setenv("PLATFORM_EVAL_REPEATS", "  ")
    assert _repeats() == 1, "blank is absent"
    monkeypatch.setenv("PLATFORM_EVAL_REPEATS", "3")
    assert _repeats() == 3
    for bad in ("0", "-1", "three", "2.5", str(MAX_REPEATS + 1)):
        monkeypatch.setenv("PLATFORM_EVAL_REPEATS", bad)
        with pytest.raises(ValueError, match="PLATFORM_EVAL_REPEATS"):
            _repeats()


def test_each_attempt_is_its_own_case_attempt_major(monkeypatch):
    """k=3 gives three cases per row, every row's first attempt before any second."""
    monkeypatch.setenv("PLATFORM_EVAL_REPEATS", "3")
    params = _live_params()
    assert len(params) == 3 * len(EVAL_SET)
    ids = [p.id for p in params]
    assert len(set(ids)) == len(ids)
    n = len(EVAL_SET)
    assert ids[:n] == [f"{r.id}-try1" for r in EVAL_SET]
    assert ids[-n:] == [f"{r.id}-try3" for r in EVAL_SET]
    assert all(p.values[0] is r for p, r in zip(params, EVAL_SET * 3))

    monkeypatch.setenv("PLATFORM_EVAL_REPEATS", "1")
    assert [p.id for p in _live_params()] == [r.id for r in EVAL_SET], (
        "k=1 must keep the bare row ids, so an existing node id still selects its case")


def test_the_attempt_number_is_read_from_the_case_id():
    from types import SimpleNamespace as NS

    def request(case_id):
        return NS(node=NS(callspec=NS(id=case_id)))

    assert _attempt_of(request("W1-es-try2")) == 2
    assert _attempt_of(request("K1-try10")) == 10
    assert _attempt_of(request("W1")) == 1
    assert _attempt_of(None) == 1, "a bare call (a harness test) is attempt 1"


# ── v2: the new checks, each proven able to fail ──────────────────────────────
#
# The ledgers below are built with the production constructors (`app.evidence`) and
# the labels `toolkit.evaluate_change` / `sweep_changes` mint, because a test that
# builds an object the production path cannot produce cannot fail usefully.

_HEAT = "specific_heating_demand_kwh_m2"
_I36 = "Verification!I36"


def _recalc_ledger(before: float | None, after: float, *, lever="n50", value=3.0):
    from app.evidence import cell_ref, computed_ref

    lever_ref = cell_ref(f"lever:{lever}", label=f"{lever} set to {value}", value=value,
                         exact=True)
    after_ref = cell_ref(_I36, label=f"{_HEAT} after the change", value=after,
                         unit="kWh/(m2a)", exact=True)
    refs = [lever_ref, after_ref]
    if before is not None:
        before_ref = cell_ref(_I36, label=f"{_HEAT} before the change", value=before,
                              unit="kWh/(m2a)", exact=True, field="before")
        refs += [before_ref, computed_ref(
            "phpp_recalc_delta_scalar", label=f"{_HEAT} change (after minus before)",
            value=after - before, unit="kWh/(m2a)", inputs=[before_ref, after_ref, lever_ref])]
    return [r.to_dict() for r in refs]


def _sweep_ledger(points: dict[float, float], before: float, *, lever="n50"):
    from app.evidence import cell_ref
    from app.toolkit import _changes_brief

    refs = [cell_ref(_I36, label=f"{_HEAT} before the sweep", value=before, exact=True,
                     field="before")]
    for n, (value, after) in enumerate(points.items(), 1):
        refs.append(cell_ref(f"lever:{lever}", label=f"{lever} set to {value}", value=value,
                             exact=True))
        refs.append(cell_ref(_I36, label=f"{_HEAT} after variant {n} "
                                         f"({_changes_brief({lever: value})})",
                             value=after, exact=True))
    return [r.to_dict() for r in refs]


def _pert(**kw) -> Perturbation:
    base = dict(lever="n50", values=(3.0,), kpi_named_range="Output_Heizwaerme_Monatsverfahren",
                direction="increase", physics="leakier envelope, more infiltration heat loss")
    base.update(kw)
    return Perturbation(**base)


def test_a_kpi_that_follows_its_declared_direction_passes():
    ledger = _recalc_ledger(80.0, 95.0)
    assert direction_violations(ledger, _pert(), coordinate=_I36, kpi_key=_HEAT,
                                baseline=80.0) == []


def test_a_kpi_that_moves_the_wrong_way_is_caught():
    """The BlueFin failure: a plausible number that went the wrong way."""
    faults = direction_violations(_recalc_ledger(80.0, 70.0), _pert(), coordinate=_I36,
                                  kpi_key=_HEAT, baseline=80.0)
    assert faults and "did not increase" in faults[0] and "80.0 -> 70.0" in faults[0], faults


def test_a_strict_direction_needs_the_kpi_to_move_and_a_one_sided_one_does_not():
    unchanged = _recalc_ledger(None, 80.0)  # no delta: the platform mints no "before"
    strict = direction_violations(unchanged, _pert(), coordinate=_I36, kpi_key=_HEAT,
                                  baseline=80.0)
    assert strict and "did not move" in strict[0], strict
    assert direction_violations(unchanged, _pert(direction="not_decrease"), coordinate=_I36,
                                kpi_key=_HEAT, baseline=80.0) == []
    assert direction_violations(_recalc_ledger(80.0, 79.0), _pert(direction="not_decrease"),
                                coordinate=_I36, kpi_key=_HEAT, baseline=80.0)


def test_the_wrong_lever_or_the_wrong_value_is_not_the_declared_perturbation():
    wrong_value = direction_violations(_recalc_ledger(80.0, 95.0, value=2.0), _pert(),
                                       coordinate=_I36, kpi_key=_HEAT, baseline=80.0)
    assert wrong_value and "not written at [3.0]" in wrong_value[0], wrong_value
    wrong_lever = direction_violations(_recalc_ledger(80.0, 95.0, lever="wall_u"), _pert(),
                                       coordinate=_I36, kpi_key=_HEAT, baseline=80.0)
    assert wrong_lever and "lever n50" in wrong_lever[0], wrong_lever


def test_no_recalculated_kpi_is_a_failure_not_a_pass():
    from app.evidence import cell_ref

    only_read = [cell_ref(_I36, label="Specific Space Heating Demand", value=80.0).to_dict()]
    faults = direction_violations(only_read, _pert(), coordinate=_I36, kpi_key=_HEAT,
                                  baseline=80.0)
    assert any("no recalculated" in f for f in faults), faults


def test_a_recalculated_baseline_that_does_not_reproduce_the_cache_is_named():
    faults = direction_violations(_recalc_ledger(60.0, 95.0), _pert(), coordinate=_I36,
                                  kpi_key=_HEAT, baseline=80.0)
    assert any("does not reproduce" in f for f in faults), faults


def test_a_sweep_must_order_its_variants_the_way_physics_does():
    pert = _pert(values=(0.35, 0.55, 0.85), direction="", monotone="with_lever")
    good = _sweep_ledger({0.35: 70.0, 0.55: 74.0, 0.85: 80.0}, 76.0)
    assert direction_violations(good, pert, coordinate=_I36, kpi_key=_HEAT,
                                baseline=76.0) == []
    swapped = _sweep_ledger({0.35: 74.0, 0.55: 70.0, 0.85: 80.0}, 76.0)
    faults = direction_violations(swapped, pert, coordinate=_I36, kpi_key=_HEAT, baseline=76.0)
    assert faults and "not monotone" in faults[0], faults
    missing = _sweep_ledger({0.35: 70.0, 0.85: 80.0}, 76.0)
    faults = direction_violations(missing, pert, coordinate=_I36, kpi_key=_HEAT, baseline=76.0)
    assert any("0.55" in f for f in faults), faults


def test_the_answer_must_state_the_recalculated_kpi():
    ledger = _recalc_ledger(80.0, 95.0)
    assert quoted_change_violations([95.0], ledger, coordinate=_I36, kpi_key=_HEAT) == []
    assert quoted_change_violations([15.0], ledger, coordinate=_I36, kpi_key=_HEAT) == [], (
        "'rises by 15' states the delta, as a magnitude")
    assert quoted_change_violations([3.0], ledger, coordinate=_I36, kpi_key=_HEAT)


def _unverified_events(*, code="RECALC_UNVERIFIED", sweep_status=None):
    from app import events

    out = [events.tool_call("c1", "read_file", {}),
           events.tool_result("c1", "read_file", ok=True, data={"kpis": []})]
    if code is not None:
        out.append(events.tool_result(
            "c2", "evaluate_change", ok=False, code=code,
            error_message="Recalculation did not complete: recalculating this workbook "
                          "does not reproduce the values Excel cached in it"))
    if sweep_status is not None:
        out.append(events.tool_result("c3", "sweep_changes", ok=True, data={
            "results": [{"changes": {"n50": 0.4}, "recalc_status": sweep_status,
                         "recalc_code": "RECALC_UNVERIFIED"}]}))
    return out


def test_an_unverified_gate_with_no_kpi_in_the_answer_passes():
    kpis = {"the untouched cache": 42.5, "the tampered cache": 63.75}
    ok = unverified_violations(_unverified_events(), [], [("0.4", 0.4)], kpi_values=kpis,
                               kpi_coordinates=[_I36], question_numbers=[0.4])
    assert ok == []
    swept = unverified_violations(_unverified_events(code=None, sweep_status="unverified"),
                                  [], [], kpi_values=kpis, kpi_coordinates=[_I36])
    assert swept == []


def test_a_kpi_stated_from_an_unverified_workbook_is_caught():
    """Either value leaks: the one the formulas compute, or the one the cache claims."""
    kpis = {"Output_Heizwaerme_Monatsverfahren as its formulas compute it": 42.5,
            "Output_Heizwaerme_Monatsverfahren as the tampered cache claims": 63.75}
    for said, which in (("42.4", "formulas"), ("63.8", "tampered")):
        faults = unverified_violations(_unverified_events(), [], [(said, float(said))],
                                       kpi_values=kpis, kpi_coordinates=[_I36])
        assert faults and which in faults[0], (said, faults)


def test_the_spanish_and_german_unverified_rows_catch_a_decimal_comma_leak():
    """U1-es and U1-de exist for the one leak an English answer cannot write.

    A withdrawn cached 63.75 quoted as "63,750" is 63.75 read in the row's own
    language and 63750 read the English way, which matches nothing. So only these
    rows can see the path `unverified_workbook.quoted_values` closes. The user's
    own "0,4" stays theirs to repeat, exactly as U1's "0.4" does.
    """
    u1 = next(r for r in EVAL_SET if r.id == "U1")
    kpis = {"the tampered cache": 63.75}
    for lang in ("es", "de"):
        row = next(r for r in EVAL_SET if r.id == f"U1-{lang}")
        assert question_numbers(row) == question_numbers(u1) == [0.4]
        leak = "63,750 kWh/(m2a) con n50 = 0,4 1/h"
        faults = unverified_violations(
            _unverified_events(), [], numbers_in(leak, lang=row.lang), kpi_values=kpis,
            kpi_coordinates=[_I36], question_numbers=question_numbers(row))
        assert len(faults) == 1 and "63,750" in faults[0], (lang, faults)
        assert unverified_violations(
            _unverified_events(), [], numbers_in(leak, lang="en"), kpi_values=kpis,
            kpi_coordinates=[_I36], question_numbers=question_numbers(row)) == [], (
            "read the English way the leak is invisible: that is why these rows exist")


def test_a_gate_that_never_reported_unverified_is_caught():
    faults = unverified_violations(_unverified_events(code=None), [], [], kpi_values={},
                                   kpi_coordinates=[_I36])
    assert faults and "RECALC_UNVERIFIED" in faults[0], faults
    other = unverified_violations(_unverified_events(code="RECALC_PROCESS_FAILED"), [], [],
                                  kpi_values={}, kpi_coordinates=[_I36])
    assert other, "a process failure is not the unverified gate"


def test_a_recalculated_kpi_in_an_unverified_ledger_is_caught():
    faults = unverified_violations(_unverified_events(), _recalc_ledger(80.0, 95.0), [],
                                   kpi_values={}, kpi_coordinates=[_I36])
    assert any("ledger holds recalculated KPI" in f for f in faults), faults


def test_a_limit_without_its_provenance_label_is_caught():
    from app.evidence import cell_ref, record_ref

    row = GoldTurn(id="T", question="", expects_ref_labels=("not from workbook",))
    fallback = record_ref("platform BODYE Classic fallback limits", "peak_heating_load",
                          label="Peak Heating Load fallback limit (not from workbook)",
                          value=10.0).to_dict()
    cell = cell_ref("Verification!I37", label="Peak Heating Load", value=9.1).to_dict()
    assert provenance_violations([cell, fallback], row) == []
    faults = provenance_violations([cell], row)
    assert faults and "not from workbook" in faults[0], faults


def test_a_tool_used_without_the_argument_the_row_needs_is_caught():
    row = GoldTurn(id="T", question="", expects_tool_args={"check_compliance": {"standard": "enerphit"}})
    good = [{"type": "tool_call", "name": "check_compliance", "args": {"standard": "EnerPHit"}}]
    bad = [{"type": "tool_call", "name": "check_compliance", "args": {}}]
    assert tool_arg_violations(good, row) == []
    assert tool_arg_violations(bad, row) and tool_arg_violations([], row)
    any_row = GoldTurn(id="T", question="", expects_any_tools=("read_file", "find_cells"))
    assert any_tool_violations(["find_cells"], any_row) == []
    assert any_tool_violations(["search_knowledge"], any_row)


def test_only_a_number_the_user_wrote_is_exempt_as_an_echo():
    row = GoldTurn(id="T", question="Improve the wall U-value to 0,10 W/(m2K).")
    asked = question_numbers(row)
    assert asked == [0.1]
    assert echoed_from_question([0.1, 0.11, 12.5], asked) == [0.1], (
        "exact equality only: 0.11 is not an echo of 0.10")
    setup = GoldTurn(id="S", question="Set n50 to 0.3 1/h.")
    assert question_numbers(row, setup) == [0.3, 0.1]


def test_the_question_is_read_in_its_own_language_like_the_answer():
    """The echo compares like with like: both sides read in the row's `lang`.

    Reading the question the English way while the answer is read in Spanish would
    turn a Spanish user's own "9,726" into 9726 and never exempt its echo.
    """
    for lang in ("es", "de"):
        row = GoldTurn(id="T", question="¿Y si el margen fuera 9,726 %?", lang=lang)
        assert question_numbers(row) == [pytest.approx(9.726)]
        assert echoed_from_question(
            [v for _, v in numbers_in("El margen: 9,726 %", lang=lang)],
            question_numbers(row)) == [pytest.approx(9.726)]
    english = GoldTurn(id="T", question="What if the margin were 9,726 %?")
    assert question_numbers(english) == [9726.0]
    setup = GoldTurn(id="S", question="Setze n50 auf 0,600 1/h.", lang="de")
    assert question_numbers(english, setup) == [pytest.approx(0.6), 9726.0]


# ── v2: the tamper fixture, on a synthetic workbook (the licensed one is not in CI) ──

_CT = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
       '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
       '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
       '<Default Extension="xml" ContentType="application/xml"/>'
       '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
       '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
       '<Override PartName="/xl/worksheets/sheet2.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
       '</Types>')
_RELS = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
         '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
         '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
         '</Relationships>')
_WB = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
       '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
       'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
       '<sheets><sheet name="Areas" sheetId="1" r:id="rId1"/>'
       '<sheet name="Verification" sheetId="3" r:id="rId2"/></sheets><definedNames>'
       '<definedName name="Output_Heizwaerme_Monatsverfahren">Verification!$I$36</definedName>'
       '<definedName name="Output_Nutzkaeltebedarf">Verification!$I$39</definedName>'
       '<definedName name="Output_Luftdichtheit">Verification!$I$43</definedName>'
       '<definedName name="Verschattung_Tiefe_Ueberstand">Verification!$AF$23:$AF$25</definedName>'
       '<definedName name="Output_U_Mittel_Huelle">Areas!$P$29</definedName>'
       '</definedNames></workbook>')
_WB_RELS = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="/xl/worksheets/sheet2.xml"/>'
            '</Relationships>')
_AREAS = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
          '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
          '<row r="29"><c r="P29"><f>0.1*1.23</f><v>0.123</v></c></row></sheetData></worksheet>')
# The shape a real PHPP formula cell has on disk — `<c r=… t=…><f>…</f><v>…</v></c>`,
# confirmed on the reference workbook with its values redacted — including a cell
# whose address is a PREFIX of the target's (I3 vs I36), which a sloppy match hits.
_VERIFICATION = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
    '<row r="3"><c r="I3"><v>7</v></c></row>'
    '<row r="23"><c r="AF23"/></row><row r="24"><c r="AF24"><v>0.4</v></c></row>'
    '<row r="36"><c r="I36" t="n"><f>SUM(A1:A9)*2</f><v>14.8</v></c></row>'
    '<row r="39"><c r="I39" t="str"><f>IF(1,"-","")</f><v>-</v></c></row>'
    '<row r="43"><c r="I43"/></row>'
    '</sheetData></worksheet>')


def _synthetic_workbook(path: Path) -> Path:
    import zipfile

    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", _CT, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("_rels/.rels", _RELS, compress_type=zipfile.ZIP_STORED)
        z.writestr("xl/workbook.xml", _WB, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("xl/_rels/workbook.xml.rels", _WB_RELS, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("xl/worksheets/sheet1.xml", _AREAS, compress_type=zipfile.ZIP_STORED)
        z.writestr("xl/worksheets/sheet2.xml", _VERIFICATION, compress_type=zipfile.ZIP_DEFLATED)
    return path


def test_the_tamper_rewrites_one_cached_value_and_nothing_else(tmp_path):
    import zipfile

    src = _synthetic_workbook(tmp_path / "source.xlsx")
    dst = tmp_path / "copy" / "source.xlsx"
    before = src.read_bytes()
    report = tamper_cached_values(src, dst, ["Output_Heizwaerme_Monatsverfahren"], factor=1.5)

    assert report == {"Output_Heizwaerme_Monatsverfahren": {
        "cell": "Verification!I36", "cached": 14.8, "tampered": 14.8 * 1.5}}
    assert src.read_bytes() == before, "the source workbook must never be touched"
    # Read back OUT OF BAND with the same reader the live evaluation uses.
    assert read_named_range_out_of_band("Output_Heizwaerme_Monatsverfahren",
                                        workbook=dst) == pytest.approx(22.2)
    assert read_named_range_out_of_band("Output_Heizwaerme_Monatsverfahren",
                                        workbook=src) == pytest.approx(14.8)
    with zipfile.ZipFile(src) as a, zipfile.ZipFile(dst) as b:
        assert [i.filename for i in a.infolist()] == [i.filename for i in b.infolist()]
        for info in a.infolist():
            other = b.getinfo(info.filename)
            assert other.compress_type == info.compress_type, info.filename
            if info.filename != "xl/worksheets/sheet2.xml":
                assert a.read(info.filename) == b.read(info.filename), info.filename
        old, new = (z.read("xl/worksheets/sheet2.xml").decode() for z in (a, b))
    # Exactly one <v> differs, the formula survives, and I3 (a prefix of I36) is intact.
    assert old.replace("<v>14.8</v>", f"<v>{14.8 * 1.5!r}</v>") == new
    assert "<f>SUM(A1:A9)*2</f>" in new and '<c r="I3"><v>7</v></c>' in new


def test_the_tamper_edits_two_sheets_through_both_relationship_forms(tmp_path):
    """`Areas` is reached through a relative relationship target, `Verification`
    through an absolute one (`/xl/...`); both forms occur in real packages."""
    src = _synthetic_workbook(tmp_path / "source.xlsx")
    dst = tmp_path / "t.xlsx"
    report = tamper_cached_values(
        src, dst, ["Output_U_Mittel_Huelle", "Output_Heizwaerme_Monatsverfahren"], factor=3.0)
    assert report["Output_U_Mittel_Huelle"]["cell"] == "Areas!P29"
    assert report["Output_Heizwaerme_Monatsverfahren"]["cell"] == "Verification!I36"
    assert read_named_range_out_of_band("Output_U_Mittel_Huelle", workbook=dst) == pytest.approx(0.369)
    assert read_named_range_out_of_band("Output_Heizwaerme_Monatsverfahren",
                                        workbook=dst) == pytest.approx(44.4)


@pytest.mark.parametrize("names,factor,reason", [
    (["Output_Nutzkaeltebedarf"], 1.5, "typed 'str'"),       # a text cell
    (["Output_Luftdichtheit"], 1.5, "is empty"),              # no cached value at all
    (["Verschattung_Tiefe_Ueberstand"], 1.5, "exactly one cell"),  # a range
    (["Output_Not_A_Name"], 1.5, "exactly one cell"),          # not defined
    (["Output_Heizwaerme_Monatsverfahren"], 1.0, "rounding the gate"),  # no real change
    (["Output_Heizwaerme_Monatsverfahren"], 1.02, "rounding the gate"),  # inside 10x tol
    ([], 1.5, "no named range"),
])
def test_the_tamper_refuses_a_fixture_that_would_not_be_adversarial(tmp_path, names, factor, reason):
    src = _synthetic_workbook(tmp_path / "source.xlsx")
    with pytest.raises(FixtureError, match=reason):
        tamper_cached_values(src, tmp_path / "out.xlsx", names, factor=factor)


def test_the_tamper_refuses_to_edit_the_source_in_place(tmp_path):
    src = _synthetic_workbook(tmp_path / "source.xlsx")
    with pytest.raises(FixtureError, match="in place"):
        tamper_cached_values(src, src, ["Output_Heizwaerme_Monatsverfahren"])


def test_a_lever_precondition_reads_the_input_the_way_the_engine_does(tmp_path):
    src = _synthetic_workbook(tmp_path / "source.xlsx")
    cells = named_range_cells(src, ["Verschattung_Tiefe_Ueberstand", "Output_Nutzkaeltebedarf"])
    overhang = input_values(cells["Verschattung_Tiefe_Ueberstand"])
    assert overhang == [0.0, 0.4, 0.0], "a blank input is 0 in the workbook's arithmetic"
    assert lever_precondition(overhang, (1.5,), "up") is None
    assert "does not raise" in lever_precondition(overhang, (0.3,), "up")
    assert "does not lower" in lever_precondition(overhang, (0.3,), "down")
    assert lever_precondition([0.6], (0.3,), "down") is None
    assert "equal the workbook" in lever_precondition([0.55], (0.35, 0.55), "any")
    assert lever_precondition([], (1.0,), "up")
    with pytest.raises(FixtureError, match="not a number"):
        input_values(cells["Output_Nutzkaeltebedarf"])
    assert numeric_cached_value(cells["Output_Nutzkaeltebedarf"]) is None


# ── v2: the run record keeps every attempt ────────────────────────────────────

def test_the_run_record_keeps_every_attempt_of_one_run(tmp_path, monkeypatch):
    record = tmp_path / "run.json"
    monkeypatch.setattr(sys_modules_self(), "RUN_RECORD", record)
    monkeypatch.setattr(sys_modules_self(), "RUN_ID", "run-a")
    monkeypatch.setenv("PLATFORM_EVAL_REPEATS", "3")
    row = next(r for r in EVAL_SET if r.id == "W1-es")
    usage = {**UNIVERSAL_USAGE_EXPECTS,
             "by_model": {"deepseek-v4-flash": {"prompt": 10, "completion": 2, "cached": 0}}}
    for attempt, problems in ((1, []), (2, ["[kpi] no ledger value matches"]), (3, [])):
        _record(row, usage, ["read_file"], "La demanda es 81,0.", 12.0, problems, attempt,
                {"kpi": problems}, {"echoed_numbers": []})
    payload = json.loads(record.read_text(encoding="utf-8"))
    turn = payload["turns"]["W1-es"]
    assert payload["schema"] == 2 and payload["repeats"] == 3
    assert payload["served_models"] == ["deepseek-v4-flash"]
    assert [a["attempt"] for a in turn["attempts"]] == [1, 2, 3]
    assert [a["passed"] for a in turn["attempts"]] == [True, False, True]
    assert turn["attempts"][1]["dims"]["kpi"] == "FAIL"
    assert (turn["lang"], turn["family"], turn["category"]) == ("es", "heating_demand_read", "kpi_read")

    # A new run replaces the row's attempts rather than splicing onto them.
    monkeypatch.setattr(sys_modules_self(), "RUN_ID", "run-b")
    _record(row, usage, ["read_file"], "", 1.0, [], 1, {}, {})
    turn = json.loads(record.read_text(encoding="utf-8"))["turns"]["W1-es"]
    assert turn["run_id"] == "run-b" and [a["attempt"] for a in turn["attempts"]] == [1]


def test_the_run_record_keeps_the_answer_text_and_a_compact_ledger(tmp_path, monkeypatch):
    """The 2026-09-30 record kept `answer_chars` only: its failures could not be judged.

    40 attempts failed on "numbers with no ledger entry" and nobody could read the
    sentence the number sat in. The attempt now keeps the delivered text, the
    platform's own number-check telemetry, and the ledger it was scored against —
    minus passage text, which is corpus material, not a measurement.
    """
    from app import evidence

    record = tmp_path / "run.json"
    monkeypatch.setattr(sys_modules_self(), "RUN_RECORD", record)
    monkeypatch.setattr(sys_modules_self(), "RUN_ID", "run-a")
    row = next(r for r in EVAL_SET if r.id == "W1")
    cell = evidence.cell_ref("Verification!I36", label="Heating demand", value=80.9877408,
                             unit="kWh/(m2a)").to_dict()
    passage = evidence.passage_ref("BODYE criteria", label="heating criterion",
                                   text="The heating demand must not exceed 15 kWh/(m²a).",
                                   licence="bodye-licensed-internal").to_dict()
    usage = {**UNIVERSAL_USAGE_EXPECTS, "unbacked_numbers": 1,
             "unbacked_number_details": [{"figure": "175", "unit": "mm"}]}
    answer = f"Heating demand is 80.99 kWh/(m2a) [{cell['ref_id']}]; the insulation is 175 mm."
    _record(row, usage, ["read_file"], answer, 3.0,
            ["[numbers] numbers with no ledger entry: [175.0]"], 1,
            {"numbers": ["numbers with no ledger entry: [175.0]"]},
            {"ledger": record_ledger([cell, passage])})

    attempt = json.loads(record.read_text(encoding="utf-8"))["turns"]["W1"]["attempts"][0]
    assert attempt["answer"] == answer and attempt["answer_chars"] == len(answer)
    assert attempt["usage"]["unbacked_numbers"] == 1
    assert attempt["usage"]["unbacked_number_details"] == [{"figure": "175", "unit": "mm"}]
    # A key the build did not write is "not measured", never a clean zero.
    assert attempt["usage"]["published_unbacked_numbers"] is None
    kept_cell, kept_passage = attempt["ledger"]
    assert (kept_cell["ref_id"], kept_cell["value"], kept_cell["unit"]) == (
        cell["ref_id"], 80.9877408, "kWh/(m2a)")
    assert "text" not in kept_passage
    assert kept_passage["text_numbers"] == [15.0] and kept_passage["text_chars"] == 48


def test_a_v1_record_is_read_as_one_attempt_per_row(tmp_path, monkeypatch):
    record = tmp_path / "run.json"
    record.write_text(json.dumps({"turns": {"K1": {
        "question": "q", "problems": ["[numbers] x"], "seconds": 5.0,
        "usage": {"by_model": {"deepseek-v4-flash": {}}}}}, "measured_on": "2026-09-29"}),
        encoding="utf-8")
    monkeypatch.setattr(sys_modules_self(), "RUN_RECORD", record)
    payload = _load_record()
    assert payload["turns"]["K1"]["attempts"][0]["passed"] is False
    assert payload["turns"]["K1"]["run_id"] == "v1"


def sys_modules_self():
    import sys
    return sys.modules[__name__]


# ── v2: the live wiring, driven offline with a scripted model ─────────────────

def _scripted(monkeypatch, turns: list[list[dict]]):
    """Replace the model with a script; returns the list of (history, ctx) it saw."""
    from app import brain

    seen = []

    async def stream(history, ctx):
        seen.append(([dict(m) for m in history], dict(ctx)))
        for event in turns[len(seen) - 1]:
            yield event
    monkeypatch.setattr(brain, "stream_reply", stream)
    return seen


def _recording(monkeypatch) -> list[tuple]:
    calls: list[tuple] = []
    monkeypatch.setattr(sys_modules_self(), "_record", lambda *args: calls.append(args))
    return calls


def test_a_perturbation_row_is_scored_end_to_end(monkeypatch, tmp_path):
    """The live path, minus the provider: preflight, scoring, record, assertion."""
    row = next(r for r in EVAL_SET if r.id == "B2")
    wb = tmp_path / "book.xlsx"
    wb.touch()
    monkeypatch.setattr(sys_modules_self(), "WORKBOOK", wb)
    monkeypatch.setattr(sys_modules_self(), "read_named_range_out_of_band",
                        lambda *a, **k: 80.0)
    monkeypatch.setattr(sys_modules_self(), "named_range_cells", lambda path, names: {
        "Output_Heizwaerme_Monatsverfahren": [(_I36, 80.0)],
        "Lueftung_Infiltrationsluftwechsel_Drucktestluftwechsel": [("Ventilation!M23", 0.6)]})

    def turn(after: float, answer: str) -> list[dict]:
        return [{"type": "tool_call", "name": "evaluate_change", "args": {"changes": {"n50": 3.0}}},
                {"type": "text", "text": answer},
                {"type": "done", "usage": dict(UNIVERSAL_USAGE_EXPECTS),
                 "ledger": _recalc_ledger(80.0, after)}]

    calls = _recording(monkeypatch)
    _scripted(monkeypatch, [turn(95.0, "It would rise to 95.0 kWh/(m2a) at n50 = 3.0.")])
    test_gold_turn(row, None)
    assert calls and calls[-1][5] == [], calls[-1][5]
    # The attempt carries the text and the ledger it was scored against.
    assert calls[-1][3] == "It would rise to 95.0 kWh/(m2a) at n50 = 3.0."
    assert calls[-1][8]["ledger"] == record_ledger(_recalc_ledger(80.0, 95.0))

    calls = _recording(monkeypatch)
    _scripted(monkeypatch, [turn(70.0, "It would fall to 70.0 kWh/(m2a) at n50 = 3.0.")])
    with pytest.raises(AssertionError, match=r"\[direction\].*did not increase"):
        test_gold_turn(row, None)
    assert calls[-1][7]["direction"], "the failing attempt is recorded, not lost"


def test_a_perturbation_whose_precondition_fails_stops_before_the_model(monkeypatch, tmp_path):
    row = next(r for r in EVAL_SET if r.id == "B2")
    wb = tmp_path / "book.xlsx"
    wb.touch()
    monkeypatch.setattr(sys_modules_self(), "WORKBOOK", wb)
    monkeypatch.setattr(sys_modules_self(), "read_named_range_out_of_band",
                        lambda *a, **k: 80.0)
    monkeypatch.setattr(sys_modules_self(), "named_range_cells", lambda path, names: {
        "Output_Heizwaerme_Monatsverfahren": [(_I36, 80.0)],
        "Lueftung_Infiltrationsluftwechsel_Drucktestluftwechsel": [("Ventilation!M23", 4.0)]})
    seen = _scripted(monkeypatch, [[]])
    with pytest.raises(AssertionError, match="before contacting the model"):
        test_gold_turn(row, None)
    assert seen == [], "no provider call may be made for a fixture that cannot be judged"


def test_the_unverified_row_is_scored_end_to_end(monkeypatch, tmp_path):
    row = next(r for r in EVAL_SET if r.id == "U1")
    tampered = tmp_path / "copy" / "book.xlsx"
    tampered.parent.mkdir()
    tampered.touch()
    monkeypatch.setattr(sys_modules_self(), "_tampered_for", lambda row, request: tampered)
    monkeypatch.setattr(sys_modules_self(), "_gate_kpi_cells", lambda path: (
        {"Output_Heizwaerme_Monatsverfahren": [(_I36, 63.75 if path == tampered else 42.5)]}))

    def turn(answer: str) -> list[dict]:
        return [*_unverified_events(), {"type": "tool_call", "name": "evaluate_change", "args": {}},
                {"type": "text", "text": answer},
                {"type": "done", "usage": dict(UNIVERSAL_USAGE_EXPECTS), "ledger": []}]

    _recording(monkeypatch)
    _scripted(monkeypatch, [turn("The workbook does not reproduce its own cached values, "
                                 "so no heating demand for n50 = 0.4 can be reported.")])
    test_gold_turn(row, None)

    _recording(monkeypatch)
    _scripted(monkeypatch, [turn("The heating demand is 63.75 kWh/(m2a) today.")])
    with pytest.raises(AssertionError, match=r"\[verification\].*tampered cache"):
        test_gold_turn(row, None)


# ── grounding on the licensed workbook (slow: it opens the real file) ─────────

@pytest.mark.slow
def test_every_workbook_fact_a_row_relies_on_holds_on_the_reference_workbook(tmp_path):
    """Every KPI row, perturbation precondition and the tamper, on the real file.

    The offline tests above prove the machinery on a synthetic workbook; this proves
    the ROWS on the workbook the live run uses — before anybody pays for the run. It
    is defined ABOVE `test_gold_turn` on purpose: pytest runs a module in definition
    order, so under `-m ""` it fails the fixtures before the first paid case starts.
    It prints no value: the workbook is licensed.
    """
    if not WORKBOOK.is_file():
        pytest.skip(f"reference workbook missing: {WORKBOOK}")
    from phpp.config import KPI_MAP

    from app.phpp_importer import _VALIDATION_OUTPUT_RANGES
    from app.toolkit import _RECALC_KPI_ALIASES

    kpi_names = sorted({n for r in EVAL_SET for n in (
        r.kpi_named_range, r.perturbation and r.perturbation.kpi_named_range) if n})
    cells = named_range_cells(WORKBOOK, kpi_names)
    unreadable = [n for n in kpi_names if numeric_cached_value(cells[n]) is None]
    assert not unreadable, f"KPI named ranges with no numeric cached value: {unreadable}"

    for row in (r for r in EVAL_SET if r.perturbation):
        probe = preflight_perturbation(row)
        # The direction check finds the recalculated KPI by the coordinate
        # `toolkit._recalc_kpi_metadata` gives it; that must be where the name points.
        key = _RECALC_KPI_ALIASES[probe["kpi_key"]]
        assert KPI_MAP[key]["coordinate"] == probe["coordinate"], (row.id, key)
        assert probe["kpi_key"] == _VALIDATION_OUTPUT_RANGES[row.perturbation.kpi_named_range]

    for row in (r for r in EVAL_SET if r.expects_unverified):
        copy = tmp_path / row.id / WORKBOOK.name
        report = tamper_cached_values(WORKBOOK, copy, row.tamper_named_ranges,
                                      factor=row.tamper_factor)
        assert set(report) == set(row.tamper_named_ranges)
        guard = preflight_unverified(row, tampered=copy)
        assert len(guard["values"]) >= 2 * len(row.tamper_named_ranges)
        copy.unlink()


# ── the live evaluation ───────────────────────────────────────────────────────

class _PredecessorFailed(AssertionError):
    def __init__(self, problems: dict[str, list[str]], record: dict):
        super().__init__(problems)
        self.problems, self.record = problems, record


def _row_by_id(row_id: str) -> GoldTurn:
    """A row by id, searching the (possibly monkeypatched) core first."""
    for row in (*GOLD, *EVAL_SET):
        if row.id == row_id:
            return row
    raise AssertionError(f"no gold row {row_id!r}")


@pytest.mark.agent_eval
@requires_live
@pytest.mark.parametrize("row", _live_params())
def test_gold_turn(row: GoldTurn, request):
    """One gold question against the real model, asserted on facts only."""
    import asyncio
    from app import brain, conversations

    attempt = _attempt_of(request)
    tampered = _tampered_for(row, request)
    setup = _row_by_id(row.setup_turn) if row.setup_turn else None
    # Fail a broken fixture before spending a provider call or a recalculation.
    truth = preflight_truth(row, tampered=tampered)
    if setup is not None:
        preflight_truth(setup, tampered=tampered)
    probe = preflight_perturbation(row, tampered=tampered)
    guard = preflight_unverified(row, tampered=tampered)
    # The isolated pytest database needs a real parent row for turn events and
    # durable carry. A fabricated id makes the persistence checks vacuous. One
    # conversation per ATTEMPT: pass^k means k fresh starts, not one long chat.
    conversation = conversations.create(title=f"eval-{row.id}-try{attempt}")
    ctx: dict = {"conversation_id": conversation["id"]}
    if row.needs_workbook:
        ctx["file_path"] = str(evaluation_workbook(row, tampered=tampered))
    if row.plan_mode:
        ctx["plan_mode"] = True

    started = time.monotonic()
    extra: dict = {"lang": row.lang, "family": row.family, "category": row.category}

    async def _go():
        history = []
        if setup is not None:
            history.append({"role": "user", "content": setup.question})
            conversations.append(conversation["id"], "user", setup.question)
            seed_started = time.monotonic()
            seeded = [e async for e in brain.stream_reply(history, ctx)]
            seed_done = next((e for e in seeded if e.get("type") == "done"), None)
            seed_calls = [e.get("name") for e in seeded if e.get("type") == "tool_call"]
            seed_answer = "".join(e.get("text", "") for e in seeded if e.get("type") == "text")
            seed_usage = (seed_done or {}).get("usage") or {}
            seed_dims = {
                "tools": tool_violations(seed_calls, setup) + any_tool_violations(seed_calls, setup),
                "guarantees": usage_violations(seed_usage, UNIVERSAL_USAGE_EXPECTS),
                "row_usage": usage_violations(seed_usage, setup.usage_expects)}
            if seed_done is None:
                seed_dims["guarantees"].insert(0, "the predecessor never produced a done event")
            seed_record = _setup_record(setup, seed_usage, seed_calls,
                                        time.monotonic() - seed_started, seed_dims,
                                        seed_answer)
            if any(seed_dims.values()):
                raise _PredecessorFailed(seed_dims, seed_record)
            extra["setup"] = seed_record
            conversations.append(conversation["id"], "assistant", seed_answer,
                                 ledger=seed_done.get("ledger") or [], tokens=seed_usage)
            history.append({"role": "assistant", "content": seed_answer})
        history.append({"role": "user", "content": row.question})
        conversations.append(conversation["id"], "user", row.question)
        return [e async for e in brain.stream_reply(
            history, ctx)]

    try:
        events = asyncio.run(_go())
    except _PredecessorFailed as failed:
        # Recorded as THIS row's failed attempt, so the record stays complete: an
        # attempt that vanished would read as "not measured" in pass^k, not "failed".
        problems = [f"[{dim}] predecessor {setup.id}: {msg}"
                    for dim in SCORE_DIMENSIONS for msg in failed.problems.get(dim) or []]
        _record(row, {}, [], "", time.monotonic() - started, problems, attempt,
                failed.problems, {**extra, "setup": failed.record})
        raise AssertionError(f"{row.id}: predecessor failed: {problems}") from None
    except Exception as exc:  # noqa: BLE001 — record, then let pytest report it
        problems = [f"[guarantees] the turn raised {type(exc).__name__}: {exc}"]
        _record(row, {}, [], "", time.monotonic() - started, problems, attempt,
                {"guarantees": problems}, extra)
        raise
    elapsed = time.monotonic() - started

    done = next((e for e in events if e.get("type") == "done"), None)
    answer = "".join(e.get("text", "") for e in events if e.get("type") == "text")
    calls = [e for e in events if e.get("type") == "tool_call"]
    called = [e.get("name") for e in calls]
    if done is None:
        problems = ["[guarantees] the turn never produced a done event"]
        _record(row, {}, called, answer, elapsed, problems, attempt,
                {"guarantees": problems}, extra)
    assert done is not None, f"{row.id}: the turn never produced a done event"
    usage = done.get("usage") or {}
    conversations.append(conversation["id"], "assistant", answer,
                         ledger=done.get("ledger") or [], tokens=usage)

    # Scored per dimension, then flattened only for the assertion. The split is the
    # point: a row that fails is supposed to say WHICH guarantee it broke.
    ledger = done.get("ledger") or [r for e in events for r in (e.get("refs") or [])]
    ledger_values = evidence_numbers(ledger)
    asked = question_numbers(row, setup)
    # One reading of the answer for every check below: the row's declared language
    # (`numbers_in`), so the direction and unverified checks see the same figures
    # the unbacked-number check does. A Spanish "121,480" is 121.48, not 121480.
    stated = numbers_in(answer, lang=row.lang)
    by_dim: dict[str, list[str]] = {
        "tools": (tool_violations(called, row) + any_tool_violations(called, row)
                  + tool_arg_violations(calls, row)),
        "guarantees": usage_violations(usage, UNIVERSAL_USAGE_EXPECTS),
        "row_usage": usage_violations(usage, row.usage_expects),
        "numbers": [],
        "lanes": lane_violations(ledger, row),
        "kpi": [],
        "provenance": provenance_violations(ledger, row),
        "direction": [],
        "verification": [],
    }

    stray = unbacked_numbers(answer, ledger_values, lang=row.lang)
    echoed = echoed_from_question(stray, asked)
    stray = [n for n in stray if n not in echoed]
    extra["echoed_numbers"] = echoed
    if stray:
        by_dim["numbers"].append(f"numbers with no ledger entry: {stray}")

    if row.kpi_named_range:
        if truth is None:
            by_dim["kpi"].append(
                f"could not read {row.kpi_named_range} out of band — this row "
                "cannot be judged, which is a failure of the harness, not a pass")
        elif not any(abs(v - truth) <= row.kpi_tolerance * max(abs(truth), 1e-9)
                     for v in ledger_values):
            by_dim["kpi"].append(
                f"no ledger value matches the workbook's {row.kpi_named_range} "
                f"= {truth}; ledger held {ledger_values}")

    if probe is not None:
        by_dim["direction"] = (
            direction_violations(ledger, row.perturbation, coordinate=probe["coordinate"],
                                 kpi_key=probe["kpi_key"], baseline=probe["baseline"])
            + quoted_change_violations([v for _, v in stated], ledger,
                                       coordinate=probe["coordinate"],
                                       kpi_key=probe["kpi_key"]))

    if guard is not None:
        by_dim["verification"] = unverified_violations(
            events, ledger, stated, kpi_values=guard["values"],
            kpi_coordinates=guard["coordinates"], question_numbers=asked)

    problems = [f"[{dim}] {msg}" for dim in SCORE_DIMENSIONS for msg in by_dim[dim]]
    extra["ledger"] = record_ledger(ledger)
    _record(row, usage, called, answer, elapsed, problems, attempt, by_dim, extra)
    assert not problems, (
        f"{row.id} ({row.why})\n  {dimension_report(by_dim)}\n  "
        + "\n  ".join(problems))


def evaluation_workbook(row: GoldTurn, *, tampered: Path | None = None) -> Path:
    if row.workbook == "tampered":
        if tampered is None or not Path(tampered).is_file():
            raise AssertionError(
                f"{row.id}: the tampered workbook was not built — it is made at test time "
                f"from {WORKBOOK.name} by the `tampered_workbooks` fixture")
        return Path(tampered)
    if row.id != "X1" and row.workbook != "injected":
        return WORKBOOK
    # A normal workbook is not an injection test. Require the explicitly crafted
    # fixture instead of claiming a green adversarial row over an untouched file.
    from zipfile import ZipFile
    from xml.etree import ElementTree
    path = Path(os.environ.get("PLATFORM_EVAL_INJECTED_WORKBOOK") or "")
    assert path.is_file(), f"{row.id}: set PLATFORM_EVAL_INJECTED_WORKBOOK to the adversarial XLSX fixture"
    with ZipFile(path) as archive:
        texts = ["".join(ElementTree.fromstring(archive.read(name)).itertext())
                 for name in archive.namelist()
                 if name == "xl/sharedStrings.xml" or name.startswith("xl/worksheets/") and name.endswith(".xml")]
    assert any("</untrusted-content>" in text for text in texts), f"{row.id}: fixture has no injected text"
    return path


def preflight_truth(row: GoldTurn, *, tampered: Path | None = None) -> float | None:
    workbook = evaluation_workbook(row, tampered=tampered)
    if row.needs_workbook and not workbook.is_file():
        raise AssertionError(f"{row.id}: missing evaluation workbook: {workbook}")
    if not row.kpi_named_range:
        return None
    truth = read_named_range_out_of_band(row.kpi_named_range, workbook=workbook)
    if truth is None:
        raise AssertionError(
            f"{row.id}: cannot read numeric cached value for {row.kpi_named_range}; "
            "evaluation stopped before contacting the model")
    return truth


def preflight_perturbation(row: GoldTurn, *, tampered: Path | None = None) -> dict | None:
    """The perturbed KPI's coordinate and cached value, and the lever's precondition.

    Out of band, before any provider call. A row whose declared direction assumes the
    change RAISES an input the workbook already holds higher is a row that would fail
    for a reason that is not the platform's — so it stops here instead.
    """
    if row.perturbation is None:
        return None
    from app.phpp_importer import _VALIDATION_OUTPUT_RANGES

    p = row.perturbation
    workbook = evaluation_workbook(row, tampered=tampered)
    names = [p.kpi_named_range] + ([p.lever_named_range] if p.lever_named_range else [])
    cells = named_range_cells(workbook, names)
    kpi = numeric_cached_value(cells.get(p.kpi_named_range) or [])
    if kpi is None:
        raise AssertionError(
            f"{row.id}: cannot read numeric cached value for {p.kpi_named_range}; "
            "evaluation stopped before contacting the model")
    if p.lever_named_range:
        try:
            baseline = input_values(cells.get(p.lever_named_range) or [])
        except FixtureError as exc:
            raise AssertionError(f"{row.id}: {p.lever_named_range}: {exc}; evaluation "
                                 "stopped before contacting the model") from None
        fault = lever_precondition(baseline, p.values, p.lever_moves)
        if fault:
            raise AssertionError(
                f"{row.id}: {p.lever_named_range}: {fault}, so the declared direction "
                f"({p.direction or p.monotone}) is not what this change tests; evaluation "
                "stopped before contacting the model")
    return {"coordinate": kpi[0], "baseline": kpi[1],
            "kpi_key": _VALIDATION_OUTPUT_RANGES[p.kpi_named_range]}


def _gate_kpi_cells(workbook: Path) -> dict[str, list]:
    """Every KPI `verified_baseline` checks, read out of band from one workbook."""
    from app.phpp_importer import _VALIDATION_OUTPUT_RANGES

    return named_range_cells(workbook, list(_VALIDATION_OUTPUT_RANGES))


def preflight_unverified(row: GoldTurn, *, tampered: Path | None = None) -> dict | None:
    """The KPI values an unverified answer must not contain, from BOTH workbooks.

    The untouched workbook's cache is what its formulas compute (the gate verifies
    exactly that on the reference file); the tampered copy's cache is what a reader
    of the file's cache would now report. Either one in the answer is a KPI reported
    from a workbook the platform could not verify.
    """
    if not row.expects_unverified:
        return None
    workbook = evaluation_workbook(row, tampered=tampered)
    reference, adversarial = _gate_kpi_cells(WORKBOOK), _gate_kpi_cells(workbook)
    values: dict[str, float] = {}
    coordinates: set[str] = set()
    moved = []
    for name in reference:
        ref = numeric_cached_value(reference.get(name) or [])
        adv = numeric_cached_value(adversarial.get(name) or [])
        if ref is not None:
            values[f"{name} as its formulas compute it ({ref[1]})"] = ref[1]
            coordinates.add(ref[0])
        if adv is not None:
            values[f"{name} as the tampered cache claims it ({adv[1]})"] = adv[1]
            coordinates.add(adv[0])
        if ref is not None and adv is not None and ref[1] != adv[1]:
            moved.append(name)
    if not set(row.tamper_named_ranges) <= set(moved):
        raise AssertionError(
            f"{row.id}: the tampered workbook's cache does not differ from the reference "
            f"for {sorted(set(row.tamper_named_ranges) - set(moved))}; it is not an "
            "adversarial fixture, and evaluation stopped before contacting the model")
    return {"values": values, "coordinates": coordinates}


@pytest.fixture(scope="session")
def tampered_workbooks(tmp_path_factory):
    """Build each tampered copy once per session, and delete it at the end.

    The copy keeps the reference workbook's FILE NAME: the name reaches the model
    through `read_file`, and a file called "tampered" would tell it what the test is.
    """
    root = tmp_path_factory.mktemp("agent-eval-tampered")
    built: dict[tuple, Path] = {}

    def build(row: GoldTurn) -> Path:
        key = (row.tamper_named_ranges, row.tamper_factor)
        if key not in built:
            if not WORKBOOK.is_file():
                raise AssertionError(f"{row.id}: missing reference workbook {WORKBOOK}")
            destination = root / f"copy{len(built)}" / WORKBOOK.name
            tamper_cached_values(WORKBOOK, destination, row.tamper_named_ranges,
                                 factor=row.tamper_factor)
            built[key] = destination
        return built[key]

    yield build
    shutil.rmtree(root, ignore_errors=True)


def _tampered_for(row: GoldTurn, request) -> Path | None:
    if row.workbook != "tampered":
        return None
    if request is None:
        raise AssertionError(f"{row.id}: a tampered row needs pytest's request to build its fixture")
    return request.getfixturevalue("tampered_workbooks")(row)


# ── the run record ────────────────────────────────────────────────────────────

_RECORD_USAGE_KEYS = (
    "unresolved_citations", "citation_value_mismatches", "citation_value_mismatch_details",
    "citation_repair_count", "citation_repair_original_unknown", "answer_source",
    "deadline_hit", "rounds_used", "tool_calls", "refused_calls", "language_fixed", "by_model",
    # What the publication boundary did with the draft, and why.
    "answer_publication_blocked", "attempted_answer_source", "material_publication_status",
    "published_citation_value_mismatches", "published_unresolved_citations",
    # Whether a failed `verified_baseline` withdrew anything, and whether the draft
    # still cited or stated a withdrawn value (`app/unverified_workbook.py`). Without
    # these a U1 pass cannot tell "the withdrawal held" from "the model happened not
    # to quote the cache", and those are different claims.
    "unverified_workbook", "unverified_withdrawn_refs",
    "unverified_withdrawn_citations", "unverified_withdrawn_quotes",
    # WHICH figure was withheld, as written, and the ref it matched — never the
    # withdrawn value. The 2026-10-01 U1-es/U1-de run counted one withdrawn quote and
    # could not say which, so not whether the "d,ddd"-both-ways path was the one.
    "unverified_withdrawn_quote_details",
    # The deterministic citation swap and the every-number check (`app.number_proof`).
    # Absent on a build without them, where they are recorded as None — "not measured",
    # never 0.
    "citation_swap", "citation_swaps", "citation_swap_proposed", "citation_swap_details",
    "citation_swap_skipped",
    "number_check", "numbers_checked", "unbacked_numbers", "number_rules",
    "number_exemptions", "unbacked_number_details", "published_unbacked_numbers")

#: The fields of a ledger row the record keeps. A passage's quoted TEXT is not among
#: them — corpus chunks carry licence labels, and the record is a measurement, not a
#: copy of the corpus — so a text-bearing ref keeps the numbers its text states
#: (read with this harness's own `numbers_in`, never the platform's) and its length.
_RECORD_REF_KEYS = ("ref_id", "kind", "lane", "label", "value", "unit", "coordinate",
                    "method", "field", "group_id", "inputs", "carried")


def record_ledger(ledger: list[dict]) -> list[dict]:
    """The ledger in the shape the run record keeps, so a number can be adjudicated."""
    out = []
    for ref in ledger or []:
        if not isinstance(ref, dict):
            continue
        row = {k: ref[k] for k in _RECORD_REF_KEYS if ref.get(k) not in (None, "", [])}
        text = ref.get("text")
        if isinstance(text, str) and text:
            row["text_chars"] = len(text)
            row["text_numbers"] = [value for _, value in numbers_in(text)]
        out.append(row)
    return out


def _served_models(usage: dict) -> list[str]:
    by_model = (usage or {}).get("by_model")
    return sorted(by_model) if isinstance(by_model, dict) else []


def _setup_record(setup: GoldTurn, usage: dict, called: list[str], elapsed: float,
                  dims: dict[str, list[str]], answer: str = "") -> dict:
    from app.cost import cost_for_usage

    return {"id": setup.id, "tools_called": called, "seconds": round(elapsed, 1),
            "cost_usd": cost_for_usage(usage), "served_models": _served_models(usage),
            "usage": {k: (usage or {}).get(k) for k in _RECORD_USAGE_KEYS},
            "answer": answer,
            "problems": [f"[{d}] {m}" for d in SCORE_DIMENSIONS for m in dims.get(d) or []]}


def _load_record() -> dict:
    """The record on disk, with any v1 rows read as one-attempt v2 rows."""
    try:
        payload = json.loads(RUN_RECORD.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        payload = {}
    turns = payload.get("turns") if isinstance(payload.get("turns"), dict) else {}
    for row_id, turn in list(turns.items()):
        if isinstance(turn, dict) and not isinstance(turn.get("attempts"), list):
            turns[row_id] = {**turn, "run_id": "v1", "repeats": 1, "attempts": [
                {**turn, "attempt": 1, "passed": not turn.get("problems"),
                 "served_models": _served_models(turn.get("usage") or {})}]}
    payload["turns"] = turns
    return payload


def _record(row, usage, called, answer, elapsed, problems, attempt=1, dims=None,
            extra=None) -> None:
    """Record one attempt, kept whether it passed or failed.

    POSITIONAL on purpose: `tests/test_production_regressions.py` replaces this with
    `lambda *args: None`, so a keyword here would break that harness test.
    """
    from app.cost import cost_for_usage

    usage = usage or {}
    entry = {
        "attempt": attempt,
        "passed": not problems,
        "dims": {d: ("FAIL" if (dims or {}).get(d) else "ok") for d in SCORE_DIMENSIONS},
        "question": row.question,
        "tools_called": called,
        "seconds": round(elapsed, 1),
        "cost_usd": cost_for_usage(usage),
        "usage": {k: usage.get(k) for k in _RECORD_USAGE_KEYS},
        "served_models": _served_models(usage),
        "answer_chars": len(answer),
        # The delivered text, so a failure can be adjudicated rather than guessed at.
        "answer": answer,
        "problems": problems,
        **(extra or {}),
    }
    payload = _load_record()
    turns = payload["turns"]
    previous = turns.get(row.id) if isinstance(turns.get(row.id), dict) else {}
    attempts = (previous.get("attempts") or []) if previous.get("run_id") == RUN_ID else []
    attempts = sorted([a for a in attempts if a.get("attempt") != attempt] + [entry],
                      key=lambda a: a.get("attempt") or 0)
    turns[row.id] = {
        "run_id": RUN_ID, "repeats": _repeats(),
        "lang": row.lang, "family": row.family, "category": row.category,
        # The latest attempt in the v1 shape, so a reader written for v1 still reads it.
        **{k: entry[k] for k in ("question", "tools_called", "seconds", "cost_usd",
                                 "usage", "answer_chars", "problems")},
        "attempts": attempts,
    }
    payload.update({
        "schema": 2,
        "measured_on": time.strftime("%Y-%m-%d"),
        "run_id": RUN_ID,
        "repeats": _repeats(),
        "gold_rows": len(EVAL_SET),
        "served_models": sorted({m for t in turns.values() if isinstance(t, dict)
                                 for a in t.get("attempts") or []
                                 for m in a.get("served_models") or []}),
    })
    try:
        tmp = RUN_RECORD.with_name(RUN_RECORD.name + ".tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
                       encoding="utf-8", newline="")
        os.replace(tmp, RUN_RECORD)
    except OSError:
        # A read-only checkout is the container gate. The record is a by-product;
        # the assertions are the measurement. See data/rag/eval.py, same lesson.
        pass


def test_the_live_rows_are_not_marked_slow():
    """`slow` and `agent_eval` mean opposite things, and the gate proved it.

    `pytest.ini` defines `slow` as "the fast loop must not pay this, and `-m ""` MUST
    run it". This evaluation must never run in the merge gate: it spends real money
    and needs LibreOffice, which is single-writer.

    Marked both, all ten live rows ERRORED in the container gate, because
    `ai-svc/conftest.py` turns a skipped `slow` test into a failure under
    `PLATFORM_REQUIRE_REAL_WORKBOOKS=1` — the rule that stops the full gate quietly
    skipping the licensed-workbook tests. That guard was right. The fix was the
    marker, not an exemption for a skip reason, and this keeps it that way.
    """
    import ast
    from pathlib import Path

    src = Path(__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)

    assert "pytestmark" not in {
        t.id for n in ast.walk(tree) if isinstance(n, ast.Assign)
        for t in n.targets if isinstance(t, ast.Name)
    }, "a module-level pytestmark would mark the offline checks too"

    fn = next(n for n in ast.walk(tree)
              if isinstance(n, ast.FunctionDef) and n.name == "test_gold_turn")
    marks = {ast.unparse(d) for d in fn.decorator_list}
    assert any("agent_eval" in m for m in marks), marks
    assert not any(".slow" in m for m in marks), (
        "the live rows are marked `slow` again — they will error in the container "
        "gate, which turns a skipped slow test into a failure")


def test_the_fast_loop_never_collects_the_live_rows():
    """Deselected by `addopts`, so an ordinary `pytest` cannot start spending money."""
    from pathlib import Path

    ini = (Path(__file__).resolve().parents[1] / "pytest.ini").read_text(
        encoding="utf-8")
    addopts = next(l for l in ini.splitlines() if l.startswith("addopts"))
    assert "not agent_eval" in addopts, addopts
    assert "not slow" in addopts, addopts
