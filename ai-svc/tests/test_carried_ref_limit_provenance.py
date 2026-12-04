"""A carried limit says where it came from, as this turn's payloads already do.

THE GAP
-------
``brain._compact_ref`` shows a limit's ``limit_source`` / ``limit_exactness``
wherever they distinguish — a BODYE constant, or a workbook limit whose exactness is
qualified — but only in THIS turn's tool payloads. Every later turn reads a ref
through ``brain._ref_line`` (the carry, settled and landed notices, the settled
refusal, and the closing brief), which printed label, place, value and
``claim_id`` and no provenance at all. So one turn later a
``toolkit._PH_CRITERIA`` constant and the workbook's own limit looked alike to
the model, except for their labels' wording.

THE CONTRACT THESE TESTS PIN
----------------------------
* ``_ref_line`` prints the provenance ``_compact_ref`` shows, through ONE helper
  (``brain._shown_limit_provenance``), so the two surfaces cannot disagree;
* a carried BODYE-constant record — minted today, or saved before #197 and
  normalised on read — and a ``selector_dependent`` workbook limit show it, on the
  carry, landed and closing-brief paths;
* an exact workbook limit and every non-limit ref read byte-for-byte as they did
  before, against a frozen copy of the old ``_ref_line``.

Every ref here comes from the real producer (``check_compliance`` over the
reference file's criteria cells, or 9569135's literal rows through the store);
none is hand-built. Each case was run red against the reverted change — see the
PR record for the messages.
"""
from __future__ import annotations

import copy

import pytest

from app import brain, claim_binding, conversations, criteria_standards as cs

from .test_compliance_limit_refs import _run, workbook  # noqa: F401 — the producer's harness
from .test_legacy_bodye_constant_refs import CONTEXT, LEGACY_N50, LEGACY_PEAK


BODYE = "(limit_source=bodye_constant, limit_exactness=not_from_workbook)"
SELECTOR = "(limit_source=workbook, limit_exactness=selector_dependent)"


def _before(ref: dict, descriptors: dict) -> str:
    """``brain._ref_line`` as it was before provenance, frozen — what "byte-identical
    to today" means for every ref the new rule leaves alone."""
    where = ref.get("coordinate") or ref.get("section") or ref.get("record_id") or ""
    doc = ref.get("document") or ref.get("dataset") or ref.get("sheet") or ""
    value = ref.get("value")
    unit = ref.get("unit") or ""
    bits = [str(ref.get("label") or ref.get("kind") or "evidence")]
    place = " ".join(p for p in (doc, where) if p).strip()
    if place:
        bits.append(f"({place})")
    if value not in (None, ""):
        bits.append(f"= {value} {unit}".rstrip())
    descriptor = descriptors.get(ref.get("ref_id"))
    selection = f" (claim_id={descriptor['claim_id']})" if descriptor else ""
    return f"- [{ref.get('ref_id')}] " + " ".join(bits) + selection


def _lines(text: str) -> dict[str, str]:
    """Every ``- [id] …`` line of a notice or brief, by id, indentation stripped."""
    out = {}
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("- ["):
            out[line[3:].split("]")[0]] = line
    return out


def _limit(rows: list[dict], refs: dict, criterion: str) -> dict:
    return refs[{r["criterion"]: r for r in rows}[criterion]["ref_ids"]["limit"]]


@pytest.fixture
def selector_dependent(workbook):
    """The reference file with mechanical cooling and a Passive House n50 limit, so
    ``exactness_predicate`` fails and EnerPHit's path-1 limits are read from this
    workbook but are NOT exact for it (tests/test_criteria_standards.py's own
    failure mode)."""
    workbook.nodes[cs.ACTIVE_N50_LIMIT_CELL]["value"] = 0.6
    workbook.nodes[cs.MECHANICAL_COOLING_FLAG_CELL]["value"] = True
    _, rows, refs = _run(workbook, "enerphit")
    ref = _limit(rows, refs, "per_demand")
    assert (ref["kind"], ref["limit_source"], ref["limit_exactness"]) == \
        ("cell", "workbook", "selector_dependent"), "the fixture no longer produces the case"
    return ref, refs


# ── the provenance is shown where it distinguishes ───────────────────────────

def test_a_carried_bodye_constant_says_it_is_one(workbook):
    _, rows, refs = _run(workbook)
    constant = _limit(rows, refs, "peak_heating_load")
    assert constant["kind"] == "record" and constant["limit_source"] == "bodye_constant"
    notice = brain._carry_notice(refs)
    line = _lines(notice).get(constant["ref_id"])
    assert line, f"the carry notice does not name the constant:\n{notice}"
    assert BODYE in line, line
    assert line.index("= 10") < line.index(BODYE) < line.index("(claim_id="), \
        "provenance belongs after the figure and before the claim_id"


def test_a_carried_selector_dependent_workbook_limit_says_so(selector_dependent):
    ref, refs = selector_dependent
    line = _lines(brain._carry_notice(refs)).get(ref["ref_id"])
    assert line and SELECTOR in line, line


def test_a_constant_saved_before_197_says_it_is_one_after_a_restart():
    """The J-01 legacy row, stored bare, normalised on read and rebuilt into a cold
    carry — the only way such a ref reaches a later turn."""
    conversations.init_db()
    brain.forget_conversation()
    try:
        cid = conversations.create("pre-#197 answer")["id"]
        conversations.append(cid, "user", "Does the peak load pass?")
        conversations.append(cid, "assistant", "The limit is 10 W/m2 [rabcca69415].",
                             ledger=copy.deepcopy([LEGACY_PEAK, LEGACY_N50]))
        brain.forget_conversation(cid)
        carried = claim_binding.filter_carried(brain.carried_refs(cid), CONTEXT)
        lines = _lines(brain._carry_notice(carried))
        for legacy in (LEGACY_PEAK, LEGACY_N50):
            assert "limit_source" not in legacy
            assert BODYE in lines[legacy["ref_id"]], lines[legacy["ref_id"]]
    finally:
        brain.forget_conversation()


def test_a_landed_result_and_the_closing_brief_show_it_too(workbook):
    """The other two restatements a limit ref can travel through: ``check_compliance``
    landing from the background, and this turn's own closing brief."""
    out, rows, refs = _run(workbook)
    constant = _limit(rows, refs, "peak_heating_load")
    landed = [{"name": "check_compliance", "args": {"standard": "file"}, "ok": True,
               "summary": brain._summarise("check_compliance", out),
               "refs": list(refs.values()), "at": 0.0}]
    brief = brain._brief(refs, brain._FailureLog())
    for text in (brain._landed_notice(landed), brief):
        assert BODYE in _lines(text)[constant["ref_id"]], text


# ── and nowhere else ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("standard", ["file", "passive_house", "enerphit_component"])
def test_an_exact_workbook_limit_and_every_non_limit_ref_read_as_before(workbook, standard):
    _, _, refs = _run(workbook, standard)
    descriptors = brain._material_descriptors(list(refs.values()))
    unchanged = [r for r in refs.values() if not brain._shown_limit_provenance(r)]
    shapes = {(r["kind"], r.get("limit_source"), r.get("limit_exactness")) for r in unchanged}
    assert ("cell", "workbook", "exact") in shapes, "no exact workbook limit was checked"
    assert ("cell", None, None) in shapes and ("computed", None, None) in shapes
    for ref in unchanged:
        assert brain._ref_line(ref, descriptors) == _before(ref, descriptors)
    notice = _lines(brain._carry_notice(refs))
    for ref in unchanged:
        if ref["ref_id"] in notice:
            assert notice[ref["ref_id"]] == _before(ref, descriptors)


# ── one rule, two surfaces ───────────────────────────────────────────────────

def test_the_carry_line_and_the_payload_show_the_same_provenance(workbook, selector_dependent):
    """``_compact_ref`` is what the model reads THIS turn and ``_ref_line`` what it
    reads next turn; they print one helper's output, so a BODYE constant cannot turn
    into a plain figure between the two."""
    _, selector_refs = selector_dependent
    rows = [*_run(workbook, "file")[2].values(), *selector_refs.values()]
    shown = {"bodye_constant": 0, "selector_dependent": 0}
    for ref in rows:
        compact = brain._compact_ref(ref)
        payload = {k: compact[k] for k in ("limit_source", "limit_exactness") if k in compact}
        assert payload == brain._shown_limit_provenance(ref)
        line = brain._ref_line(ref, {})
        if payload:
            shown[payload["limit_exactness"] if payload["limit_source"] == "workbook"
                  else payload["limit_source"]] += 1
            assert "(" + ", ".join(f"{k}={v}" for k, v in payload.items()) + ")" in line
        else:
            assert "limit_source" not in line and "limit_exactness" not in line
    assert all(shown.values()), f"a provenance case was not exercised: {shown}"


@pytest.mark.parametrize("source, exactness, shown", [
    (None, None, {}),
    ("workbook", "exact", {}),
    ("workbook", None, {}),
    ("workbook", "selector_dependent",
     {"limit_source": "workbook", "limit_exactness": "selector_dependent"}),
    ("workbook", "zone_dependent",
     {"limit_source": "workbook", "limit_exactness": "zone_dependent"}),
    ("bodye_constant", "not_from_workbook",
     {"limit_source": "bodye_constant", "limit_exactness": "not_from_workbook"}),
])
def test_the_rule_is_spent_only_where_it_distinguishes(source, exactness, shown):
    ref = {"ref_id": "c0", "label": "x", "limit_source": source, "limit_exactness": exactness}
    assert brain._shown_limit_provenance(ref) == shown

