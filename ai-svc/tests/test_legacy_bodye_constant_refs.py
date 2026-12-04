"""A Passive House constant saved before #197 is read back saying what it is.

THE GAP
-------
From 9569135 (2026-09-18) until #197, ``read_file`` minted its fallback limit —
the ``toolkit._PH_CRITERIA`` constant applied where the workbook states none — as a
record under ``evidence.BODYE_CONSTANT_DATASET`` with no ``limit_source`` and no
``limit_exactness``. Saved conversations hold those rows in ``messages.ledger_json``
in two eras: the bare producer row, and from b49b333 (2026-09-20) the same row
re-keyed by ``claim_binding.bind_result`` and stored beside a ``publication_json``
built from it. Neither field is in the id seed, so both kept citable ids — and a
carried one advertised the claim ``material_claims`` builds from a bare row: a plain
structured reference with no ``limit``. A new answer citing it published the
platform's constant as reference data.

What the model READS of a carried ref is the carry notice (``brain._ref_line``):
label, place, value, a ``claim_id`` and — since the fix pinned by
``tests/test_carried_ref_limit_provenance.py`` — the limit provenance
``_compact_ref`` shows. On that line normalising changes the ``claim_id``, and
the provenance it prints; the tests below hold the ``claim_id`` to the one that
selects the BODYE-constant descriptor, and follow it into the answer.

THE CONTRACT THESE TESTS PIN
----------------------------
* ``evidence.normalise_stored_ref`` restores the two fields ON READ, under the
  stored ``ref_id``, and returns every other row as the same object;
* ``conversations.messages`` and ``conversation_refs`` serve the normalised row,
  while the stored row stays byte-identical (customer data; a rewrite is a human
  checkpoint);
* a carry rebuilt on a cold process advertises the stored id with the constant's
  ``claim_id``, and a new turn citing it publishes — and words — it as a BODYE
  constant, then replays beside the answer it was carried from;
* a stored publication still validates, because it is checked against the RAW
  ledger it was built from, before the ledger is normalised.

The legacy rows are literals produced by 9569135's own ``evidence.py``
(``git show 9569135:ai-svc/app/evidence.py``), not rebuilt with today's code; the
bound era is made from them through the real ``bind_result`` and
``finalize_answer``. Each case was run red before the change it pins — see the
PR record for the messages.
"""
from __future__ import annotations

import copy
import json
from types import SimpleNamespace

import pytest

from app import brain, claim_binding, conversations, evidence, material_claims, toolkit

from .test_compliance_limit_refs import workbook  # noqa: F401 — read_file's harness


OWNER, PROJECT = "alice", "project-a"
CONTEXT = {"owner": OWNER, "project_id": PROJECT, "workbooks": {}}
PROVENANCE = {"limit_source": "bodye_constant", "limit_exactness": "not_from_workbook"}
LIMIT = {"source": "bodye_constant", "exactness": "not_from_workbook"}

# 9569135's `record_ref(...).to_dict()`, labels and units from phpp/config.py KPI_MAP.
LEGACY_PEAK = {"kind": "record", "lane": "reference_data",
               "label": "Peak Heating Load fallback limit (not from workbook)",
               "dataset": "platform BODYE Classic fallback limits",
               "record_id": "peak_heating_load", "value": 10.0, "unit": "W/m2",
               "ref_id": "rabcca69415"}
LEGACY_N50 = {"kind": "record", "lane": "reference_data",
              "label": "Pressurization Airtightness (n50) fallback limit (not from workbook)",
              "dataset": "platform BODYE Classic fallback limits",
              "record_id": "airtightness_n50", "value": 0.6, "unit": "1/h",
              "ref_id": "r8e8e00c912"}


@pytest.fixture(autouse=True)
def _clean_carry():
    """The carry is process-global; the store is the root conftest's, per test."""
    conversations.init_db()
    brain.forget_conversation()
    yield
    brain.forget_conversation()


def _raw_ledger(mid: int) -> str:
    return conversations._connect().execute(
        "SELECT ledger_json FROM messages WHERE id = ?", (mid,)).fetchone()[0]


def _bound(rows: list[dict]) -> list[dict]:
    """The b49b333 era: one ``read_file`` result through dispatch's real binder."""
    out = claim_binding.bind_result("read_file", {"evidence": copy.deepcopy(rows)},
                                    {"owner": OWNER, "project_id": PROJECT})
    return out["evidence"]


def _publication(refs: list[dict], cited: list[dict] | None = None) -> dict:
    """A validated answer selecting the claims of ``cited`` (default: every ref)."""
    by_ref = {claim["evidence"][0]["ref_id"]: cid
              for cid, claim in material_claims.build_catalog(refs, CONTEXT).items()}
    proposal = json.dumps({"platform_result": 1, "items": [
        {"kind": "fact", "claim_id": by_ref[row["ref_id"]]} for row in cited or refs]})
    publication = material_claims.finalize_answer(proposal, refs, CONTEXT, "", "en")
    assert publication["status"] == "validated", publication
    return publication


@pytest.fixture(params=["9569135", "bound"])
def saved(request):
    """One conversation whose answer was saved with a pre-#197 fallback-limit ledger."""
    if request.param == "9569135":
        ledger, publication = copy.deepcopy([LEGACY_PEAK, LEGACY_N50]), None
        content = "The peak heating load limit is 10 W/m2 [rabcca69415]."
    else:
        ledger = _bound([LEGACY_PEAK, LEGACY_N50])
        assert {r["ref_id"] for r in ledger}.isdisjoint({"rabcca69415", "r8e8e00c912"}), \
            "bind_result re-keys a bound row; the fixture would not be the production shape"
        publication = _publication(ledger)
        content = publication["rendered_text"]
    assert not any("limit_source" in row for row in ledger)
    cid = conversations.create("pre-#197 answer")["id"]
    conversations.append(cid, "user", "Does the peak load pass?")
    mid = conversations.append(cid, "assistant", content, ledger=ledger, publication=publication)
    return SimpleNamespace(cid=cid, mid=mid, ledger=ledger, publication=publication,
                           content=content, raw=_raw_ledger(mid))


def _normalised(ledger: list[dict]) -> list[dict]:
    return [{**row, **PROVENANCE} for row in ledger]


# ── the readers ──────────────────────────────────────────────────────────────

def test_messages_serves_the_saved_constant_with_its_provenance_and_rewrites_nothing(saved):
    served = conversations.messages(saved.cid)[-1]["ledger"]
    assert served == _normalised(saved.ledger)
    conversations.conversation_refs(saved.cid)
    brain.carried_refs(saved.cid)
    assert _raw_ledger(saved.mid) == saved.raw, "a reader rewrote the stored ledger"
    assert json.loads(saved.raw) == saved.ledger


def test_conversation_refs_serves_it_normalised_under_its_stored_id(saved):
    assert conversations.conversation_refs(saved.cid) == {
        row["ref_id"]: row for row in _normalised(saved.ledger)}


def _cold_carry(cid: str) -> dict[str, dict]:
    """What the next turn holds after a restart, filtered as ``stream_reply`` filters it."""
    brain.forget_conversation(cid)                     # ← a restart
    assert cid not in brain._CARRY
    return claim_binding.filter_carried(brain.carried_refs(cid), CONTEXT)


def test_a_cold_carry_advertises_the_stored_id_with_the_constants_claim_id(saved):
    """The carry notice is how a carried ref reaches the model. The claim_id on
    its line is what normalising changes (with the provenance, pinned in
    test_carried_ref_limit_provenance.py), and it must be the one whose
    descriptor carries the BODYE-constant ``limit`` — not the bare row's."""
    carried = _cold_carry(saved.cid)
    notice = brain._carry_notice(carried)
    lines = {line[3:].split("]")[0]: line for line in notice.splitlines()
             if line.startswith("- [")}
    for stored in saved.ledger:
        constant = material_claims.descriptor_for_ref({**stored, **PROVENANCE}, CONTEXT)
        bare = material_claims.descriptor_for_ref(stored, CONTEXT)
        assert constant["limit"] == LIMIT and "limit" not in bare
        line = lines.get(stored["ref_id"])
        assert line, f"the notice does not name {stored['ref_id']}:\n{notice}"
        assert f"(claim_id={constant['claim_id']})" in line
        assert bare["claim_id"] not in notice
    for stored in saved.ledger:
        assert carried[stored["ref_id"]] == {**stored, **PROVENANCE}


def _new_turn(saved):
    """A turn that mints nothing and cites the first carried constant, its refs
    assembled as ``stream_reply`` assembles them (``candidate_refs`` for the
    publication, ``final_ledger`` for ``done`` and the store)."""
    carried = _cold_carry(saved.cid)
    turn: dict[str, dict] = {}
    candidate = list({**carried, **turn}.values())
    rid = saved.ledger[0]["ref_id"]
    publication = _publication(candidate, cited=[carried[rid]])
    final_ledger = list(turn.values()) + [dict(carried[rid], carried=True)]
    return rid, publication, final_ledger


def test_a_new_turn_citing_a_carried_constant_publishes_it_as_one(saved):
    rid, publication, _ = _new_turn(saved)
    [claim] = publication["claims"]
    assert claim["evidence"][0]["ref_id"] == rid
    assert f"[{rid}]" in publication["rendered_text"]   # how the scrub counts it cited
    assert claim.get("limit") == LIMIT
    assert material_claims._TEXT["en"]["bodye_constant_limit"] in publication["rendered_text"]


def test_that_answer_replays_beside_the_one_it_was_carried_from(saved):
    """The store now holds one id with two snapshots: bare in the first answer,
    normalised and carried in the second. Each validates against its own ledger."""
    rid, publication, final_ledger = _new_turn(saved)
    conversations.append(saved.cid, "user", "And the limit it is judged against?")
    conversations.append(saved.cid, "assistant", publication["rendered_text"],
                         ledger=final_ledger, publication=publication)
    answers = [m for m in conversations.messages(saved.cid) if m["role"] == "assistant"]
    assert [m.get("publication_error") for m in answers] == [None, None]
    assert answers[0]["content"] == saved.content
    assert answers[1]["publication"] == publication
    refs = conversations.conversation_refs(saved.cid)
    assert set(refs) == {r["ref_id"] for r in saved.ledger}
    assert refs[rid] == {**saved.ledger[0], **PROVENANCE, "carried": True}
    # Joining the SERVED ledgers is safe only because both readers normalise.
    served = [row for m in answers for row in m["ledger"]]
    admitted = material_claims.build_catalog(served, CONTEXT).values()
    assert {c["evidence"][0]["ref_id"] for c in admitted} == set(refs)


@pytest.mark.parametrize("saved", ["bound"], indirect=True)
def test_a_stored_publication_still_validates_beside_the_normalised_ledger(saved):
    msg = conversations.messages(saved.cid)[-1]
    assert msg.get("publication_error") is None, msg.get("publication_error")
    assert msg["publication"] == saved.publication
    assert msg["content"] == saved.content
    assert msg["ledger"] == _normalised(saved.ledger)
    # A failed validation would `continue` past the row and drop its refs.
    assert set(conversations.conversation_refs(saved.cid)) == {r["ref_id"] for r in saved.ledger}
    for raw, served in zip(saved.ledger, msg["ledger"]):
        assert "limit" not in material_claims.descriptor_for_ref(raw, CONTEXT)
        assert material_claims.descriptor_for_ref(served, CONTEXT)["limit"] == LIMIT


# ── the normaliser against today's producer ─────────────────────────────────

@pytest.mark.parametrize("legacy", [LEGACY_PEAK, LEGACY_N50], ids=["peak", "n50"])
def test_a_normalised_legacy_row_is_todays_producer_id_and_all(legacy):
    """The id seed excludes the fields, so an old id resolves to today's fact."""
    today = evidence.record_ref(
        evidence.BODYE_CONSTANT_DATASET, legacy["record_id"], label=legacy["label"],
        value=legacy["value"], unit=legacy["unit"], **PROVENANCE).to_dict()
    assert evidence.normalise_stored_ref(legacy) == today


def test_read_file_mints_its_fallback_limits_under_the_dataset_the_reader_keys_on(
        workbook, monkeypatch):  # noqa: F811
    monkeypatch.setattr(toolkit.phpp_brain, "query", lambda s, q, **k: {})
    monkeypatch.setattr(toolkit.phpp_bridge, "kpi_criteria", lambda: {
        key: {"label": key, "limit": spec["limit"], "unit": spec["unit"], "compare": "<="}
        for key, spec in toolkit._PH_CRITERIA.items()})
    evidence_rows = toolkit.read_file({}, workbook.ctx)["evidence"]
    constants = [r for r in evidence_rows if r.get("limit_source") == "bodye_constant"]
    assert constants, "the harness no longer reaches read_file's fallback"
    assert all(r.get("limit_source") == "bodye_constant" for r in evidence_rows
               if r.get("dataset") == evidence.BODYE_CONSTANT_DATASET)
    for ref in constants:
        assert ref["dataset"] == evidence.BODYE_CONSTANT_DATASET
        stripped = {k: v for k, v in ref.items() if k not in PROVENANCE}
        assert evidence.normalise_stored_ref(stripped) == ref


# ── what it leaves alone ─────────────────────────────────────────────────────

@pytest.mark.parametrize("row", [
    evidence.record_ref(evidence.BODYE_CONSTANT_DATASET, "peak_heating_load",
                        label="peak_heating_load BODYE constant limit (not from workbook)",
                        value=10.0, unit="W/m²", **PROVENANCE).to_dict(),
    evidence.cell_ref("Verification!K37", label="peak_heating_load passive_house limit",
                      value=10.0, unit="W/m²", sheet="Verification", limit_source="workbook",
                      limit_exactness="selector_dependent").to_dict(),
    evidence.record_ref("BODYE certified components", "window-1", label="Uw", value=0.8,
                        unit="W/(m²K)").to_dict(),
    # A row that STATES a provenance keeps it, even a crossed one: the reader fills
    # a silence and never overrides a statement — `material_claims` refuses this
    # shape, and "correcting" it here would launder it into a publishable one.
    {**LEGACY_PEAK, "limit_source": "workbook", "limit_exactness": "exact"},
    {**LEGACY_PEAK, "lane": "project_context"},
    {**LEGACY_PEAK, "kind": "computed"},
    None,
    "rabcca69415",
], ids=["post-197-constant", "workbook-limit-cell", "other-dataset", "stated-provenance",
        "other-lane", "other-kind", "none", "bare-id"])
def test_every_other_row_comes_back_as_the_same_object(row):
    before = copy.deepcopy(row)
    out = evidence.normalise_stored_ref(row)
    assert out == before
    assert out is row
    assert row == before


def test_normalising_never_mutates_its_input_and_is_idempotent():
    legacy = copy.deepcopy(LEGACY_PEAK)
    once = evidence.normalise_stored_ref(legacy)
    assert legacy == LEGACY_PEAK and once is not legacy
    assert evidence.normalise_stored_ref(once) is once
