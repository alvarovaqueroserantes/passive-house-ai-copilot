"""Server-owned evidence identity at the real tool dispatch boundary."""
from __future__ import annotations

import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import evidence, toolkit


def context(tmp_path):
    files = []
    for fid, content in (("a" * 32, b"workbook A"), ("b" * 32, b"workbook B")):
        path = tmp_path / f"{fid}_book.xlsx"
        path.write_bytes(content)
        files.append({"file_id": fid, "file_path": str(path), "filename": path.name})
    return {"owner": "alice", "project_id": "project-a", "file_id": files[0]["file_id"],
            "file_path": files[0]["file_path"], "project_files": files,
            "material_context": {"owner": "alice", "project_id": "project-a",
                                 "workbooks": {f["file_id"]: hashlib.sha256(
                                     Path(f["file_path"]).read_bytes()).hexdigest() for f in files}}}


def reading(value=12.5):
    return evidence.cell_ref("Verification!I36", label="Heating demand", value=value,
                             unit="kWh/(m²a)")


def test_real_dispatch_binds_the_actual_secondary_workbook(tmp_path, monkeypatch):
    ctx = context(tmp_path)
    monkeypatch.setitem(toolkit.EXECUTORS, "read_file", lambda args, ctx: evidence.result({}, [reading()]))
    out = toolkit.dispatch("read_file", {"file_path": ctx["project_files"][1]["file_path"]}, ctx)
    ref = out["evidence"][0]
    assert ref["material_binding"]["file_id"] == "b" * 32
    assert ref["material_binding"]["workbook_hash"] == ctx["material_context"]["workbooks"]["b" * 32]
    assert ref["material_binding"]["owner"] == "alice"
    assert ref["material_binding"]["scenario_id"] == "baseline"
    assert ref["ref_id"] != reading().ref_id


def test_ids_do_not_collapse_same_coordinate_across_workbook_or_value(tmp_path, monkeypatch):
    ctx = context(tmp_path)
    value = [12.5]
    monkeypatch.setitem(toolkit.EXECUTORS, "read_file", lambda args, ctx: evidence.result({}, [reading(value[0])]))
    a = toolkit.dispatch("read_file", {}, ctx)["evidence"][0]
    b = toolkit.dispatch("read_file", {"file_path": ctx["project_files"][1]["file_path"]}, ctx)["evidence"][0]
    value[0] = 13.0
    changed = toolkit.dispatch("read_file", {}, ctx)["evidence"][0]
    assert len({a["ref_id"], b["ref_id"], changed["ref_id"]}) == 3


def test_binding_rewrites_derived_inputs_and_nested_payload_pointers(tmp_path, monkeypatch):
    ctx = context(tmp_path)
    source = reading()
    derived = evidence.computed_ref("identity", label="Derived demand", inputs=[source], value=12.5,
                                    unit="kWh/(m²a)")
    monkeypatch.setitem(toolkit.EXECUTORS, "read_file", lambda args, ctx: evidence.result(
        {"nested": {"ref_id": source.ref_id}, "refs": [derived.ref_id]}, [source, derived]))
    out = toolkit.dispatch("read_file", {}, ctx)
    source_row, derived_row = out["evidence"]
    assert derived_row["inputs"] == [source_row["ref_id"]]
    assert out["data"]["nested"]["ref_id"] == source_row["ref_id"]
    assert out["data"]["refs"] == [derived_row["ref_id"]]


def test_a_workbook_changed_during_execution_cannot_receive_verified_binding(tmp_path, monkeypatch):
    ctx = context(tmp_path)

    def execute(args, context):
        from pathlib import Path
        Path(context["file_path"]).write_bytes(b"changed during the measurement")
        return evidence.result({}, [reading()])

    monkeypatch.setitem(toolkit.EXECUTORS, "read_file", execute)
    out = toolkit.dispatch("read_file", {}, ctx)
    assert not out["evidence"][0].get("material_binding")
    assert out["evidence"][0].get("material_binding_error") == "workbook_changed"


def test_recalculated_after_and_before_never_share_a_scenario(tmp_path, monkeypatch):
    ctx = context(tmp_path)
    before = evidence.cell_ref("Verification!I36", label="Heating before", value=30,
                               unit="kWh/(m²a)", exact=True, field="before")
    after = evidence.cell_ref("Verification!I36", label="Heating after the change", value=20,
                              unit="kWh/(m²a)", exact=True)
    monkeypatch.setitem(toolkit.EXECUTORS, "evaluate_change", lambda args, ctx: evidence.result(
        {"file_id": ctx["file_id"], "changes": {"n50": 0.4}, "applied": ["n50"],
         "partial_write": {}, "verification": {"status": "verified"}}, [before, after]))
    out = toolkit.dispatch("evaluate_change", {"changes": {"n50": 0.4}}, ctx)
    b, a = out["evidence"]
    assert b["material_binding"]["scenario_id"] == "baseline"
    assert a["material_binding"]["scenario_id"] != "baseline"
    assert a["material_binding"]["calculation_id"] == b["material_binding"]["calculation_id"]


def test_filter_drops_stale_and_legacy_workbook_evidence_and_its_derivations(tmp_path, monkeypatch):
    from app import claim_binding
    ctx = context(tmp_path)
    monkeypatch.setitem(toolkit.EXECUTORS, "read_file", lambda args, ctx: evidence.result({}, [reading()]))
    bound = toolkit.dispatch("read_file", {}, ctx)["evidence"][0]
    derived = evidence.computed_ref("identity", label="carried derived", inputs=[bound["ref_id"]], value=12.5).to_dict()
    refs = {r["ref_id"]: r for r in [bound, derived, reading(99).to_dict()]}
    assert bound["ref_id"] in claim_binding.filter_carried(refs, ctx["material_context"])
    ctx["material_context"]["workbooks"][ctx["file_id"]] = "f" * 64
    assert claim_binding.filter_carried(refs, ctx["material_context"]) == {}


def test_revoked_web_candidates_are_not_reused_from_a_past_turn():
    from app import claim_binding
    web = evidence.web_ref("https://example.org", label="External", text="old source", content_hash="a" * 64).to_dict()
    assert claim_binding.filter_carried({web["ref_id"]: web}, {"owner": "alice", "workbooks": {}}) == {}


def test_compare_files_binds_scalar_readings_to_both_real_workbooks(tmp_path, monkeypatch):
    ctx = context(tmp_path)
    monkeypatch.setattr(toolkit.phpp_brain, "get_session", lambda path: SimpleNamespace(graph={}))
    monkeypatch.setattr(toolkit.derivation, "diff_graphs", lambda a, b: {
        "changed": [{"coordinate": "Verification!I36", "value_a": 12.5, "value_b": 9.1,
                     "sheet": "Verification"}]})
    out = toolkit.dispatch("compare_files", {"file_a": ctx["project_files"][0]["file_path"],
                                             "file_b": ctx["project_files"][1]["file_path"]}, ctx)
    a, b = out["evidence"]
    assert a["material_binding"]["file_id"] == "a" * 32
    assert b["material_binding"]["file_id"] == "b" * 32
    assert (a["value"], b["value"]) == (12.5, 9.1)
    assert a["ref_id"] != b["ref_id"]


def test_context_mismatch_cannot_be_overridden_by_executor_binding(tmp_path, monkeypatch):
    ctx = context(tmp_path)
    ctx["material_context"]["owner"] = "mallory"
    row = reading().to_dict()
    row["material_binding"] = {"owner": "alice", "file_id": ctx["file_id"],
                               "workbook_hash": "a" * 64, "scenario_id": "baseline"}
    monkeypatch.setitem(toolkit.EXECUTORS, "read_file", lambda args, ctx: {"data": {}, "evidence": [row]})
    out = toolkit.dispatch("read_file", {}, ctx)
    assert "material_binding" not in out["evidence"][0]
    assert out["evidence"][0]["material_binding_error"] == "context_mismatch"


def test_duplicate_legacy_id_keeps_both_readings_without_guessing_input(tmp_path, monkeypatch):
    from app import material_claims
    ctx = context(tmp_path)
    first, second = reading(12.5), reading(21.0)
    assert first.ref_id == second.ref_id
    derived = evidence.computed_ref("identity", label="Ambiguous demand", inputs=[first], value=12.5)
    monkeypatch.setitem(toolkit.EXECUTORS, "read_file", lambda args, ctx: evidence.result(
        {"ref_id": first.ref_id}, [first, second, derived]))
    out = toolkit.dispatch("read_file", {}, ctx)
    a, b, total = out["evidence"]
    assert a["ref_id"] != b["ref_id"]
    assert (a["value"], b["value"]) == (12.5, 21.0)
    assert out["data"]["ref_id"] == first.ref_id, "an ambiguous pointer cannot select either reading"
    assert total["material_binding_error"] == "ambiguous_evidence_input"
    assert "material_binding" not in total
    catalog = material_claims.build_catalog(out["evidence"], ctx["material_context"])
    assert {c["value"] for c in catalog.values()} == {"12.5", "21"}


@pytest.mark.parametrize("invalid", [float("nan"), float("inf"), -float("inf")])
def test_nonfinite_observation_does_not_invalidate_valid_sibling(tmp_path, monkeypatch, invalid):
    import json
    from app import material_claims
    ctx = context(tmp_path)
    monkeypatch.setitem(toolkit.EXECUTORS, "read_file", lambda args, ctx: evidence.result(
        {}, [reading(12.5), evidence.cell_ref("Verification!I37", label="Invalid demand", value=invalid)]))
    out = toolkit.dispatch("read_file", {}, ctx)
    assert not out.get("error")
    valid, bad = out["evidence"]
    assert valid.get("material_binding")
    assert "material_binding" not in bad
    assert bad["material_binding_error"] == "invalid_evidence_snapshot"
    json.dumps(out, allow_nan=False)
    assert len(material_claims.build_catalog(out["evidence"], ctx["material_context"])) == 1


def test_carry_rejects_prior_calculation_contract_version(tmp_path, monkeypatch):
    from app import claim_binding
    ctx = context(tmp_path)
    monkeypatch.setitem(toolkit.EXECUTORS, "read_file", lambda args, ctx: evidence.result({}, [reading()]))
    row = toolkit.dispatch("read_file", {}, ctx)["evidence"][0]
    row["material_binding"]["calculation_version"] = "prior-contract"
    assert claim_binding.filter_carried({row["ref_id"]: row}, ctx["material_context"]) == {}
