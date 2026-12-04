"""The improved workbook: what the customer gets back, and what they never get.

The platform has produced a modified workbook on every `evaluate_change` since
the rebuild and handed it to nobody. This module is about the difference between
that copy and a DELIVERABLE — and the difference is not small: an openpyxl round
trip drops 321 of the reference workbook's 551 zip parts, every chart among them.

Two of these tests exist because a measurement contradicted the obvious design:

* `test_the_diff_ignores_what_the_round_trip_invented` — a plain openpyxl
  load-and-save with TWO cells changed produced **9,764 differing cells**. Writing
  those into a customer's workbook to deliver two would be a worse artefact than
  not delivering one.
* `test_the_recalc_payload_carries_what_the_download_needs` — the button, the
  route, the surgical writer and the registry were all finished before anyone
  asked whether the payload the button reads carries the file id and the change
  set. It did not. This asserts it does.
"""
from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from app import artefact

REFERENCE = (Path(__file__).resolve().parents[2]
             / "testdata" / "phpp" / "PHPP_EN_V10.6_Variants_AKTUELL.xlsx")
needs_reference = pytest.mark.skipif(
    not REFERENCE.is_file(),
    reason="needs the real PHPP EN V10.6 workbook (gitignored: *.xlsx)")


# ── the materiality filter, which is the whole of the diff's correctness ──────

@pytest.mark.parametrize("old,new", [
    ("", None),                      # openpyxl normalises an empty string away
    (None, ""),
    (30.562706289131157, 30.56270628913116),   # the same double, two spellings
    (1.0, 1.0),
    (5, 5.0),
])
def test_serialisation_noise_is_not_a_change(old, new):
    assert artefact._same(old, new)


@pytest.mark.parametrize("old,new", [
    (0.039, 0.022),                  # a real lambda change
    (100, 250),                       # a real thickness change
    ("a unit", "another unit"),       # a component swap
    (None, 0.4),                      # a cell that was empty
    (0.4, None),
    (0.6, 0.5999),                    # 0.02% — far outside the 1e-9 tolerance
])
def test_a_real_change_survives_the_filter(old, new):
    assert not artefact._same(old, new)


def test_a_bool_is_never_compared_as_a_number():
    """`True == 1` in Python, and a checkbox flipping is a real change.

    `math.isclose(True, 1)` is True, so a numeric path that did not exclude bools
    would silently drop a lever that turns something on."""
    assert not artefact._same(True, 1)
    assert not artefact._same(False, 0)


@pytest.mark.parametrize("v", ["=SUM(A1:A2)", "=IF(X,1,0)"])
def test_a_formula_string_is_a_formula(v):
    assert artefact._is_formula(v)


def test_anything_starting_with_equals_is_treated_as_a_formula():
    """Deliberately generous, and the generosity is the safe direction.

    A cell whose text merely begins with `=` will be skipped rather than written.
    The cost is one cell not carried into the artefact; the cost of the other
    error is writing a derived value into the customer's workbook, which is the
    one thing this module exists not to do.
    """
    assert artefact._is_formula("== not really a formula")
    assert not artefact._is_formula("0.4")
    assert not artefact._is_formula(None)
    assert not artefact._is_formula("no equals here")


# ── refusals ─────────────────────────────────────────────────────────────────

def test_an_unverified_recalculation_yields_no_file(tmp_path):
    """A file is a stronger claim than a number.

    The platform already refuses to report a KPI it could not verify; refusing the
    artefact on the same condition is the same rule applied to a stronger claim.
    """
    with pytest.raises(artefact.ArtefactError) as exc:
        artefact.build_workbook_artefact(
            original=tmp_path / "a.xlsx", modified=tmp_path / "b.xlsx",
            owner="o", uploads_root=tmp_path, verification_status="unverified")
    assert "not verified" in str(exc.value)


def test_an_ownerless_artefact_is_refused(tmp_path):
    with pytest.raises(artefact.ArtefactError) as exc:
        artefact.build_workbook_artefact(
            original=tmp_path / "a.xlsx", modified=tmp_path / "b.xlsx",
            owner="", uploads_root=tmp_path, verification_status="verified")
    assert "owner" in str(exc.value)


# ── against the real workbook ────────────────────────────────────────────────

@pytest.fixture(scope="module")
def evaluated(tmp_path_factory):
    """The evaluator's copy, stood in for: an openpyxl round trip with two writes.

    Deliberately produced the way the evaluator produces it, round-trip losses and
    all — that IS the input this module has to cope with.
    """
    if not REFERENCE.is_file():
        pytest.skip("needs the real PHPP EN V10.6 workbook")
    openpyxl = pytest.importorskip("openpyxl")
    dest = tmp_path_factory.mktemp("evaluated") / "evaluated.xlsx"
    wb = openpyxl.load_workbook(REFERENCE, data_only=False, keep_vba=False)
    try:
        wb["Variants"]["G376"] = 0.022
        wb["Variants"]["G377"] = 250
        wb.save(dest)
    finally:
        wb.close()
    return dest


@needs_reference
def test_the_diff_ignores_what_the_round_trip_invented(evaluated):
    """9,764 differences in, 2 out.

    Measured on this workbook: the round trip alone produces 8,082 `'' -> None`
    and 1,682 last-digit float differences, plus 1,993 formula objects that
    compare unequal by identity. None of it is anything the customer asked for.
    """
    changes = artefact.changed_input_cells(REFERENCE, evaluated)
    assert changes == {"Variants!G376": 0.022, "Variants!G377": 250}


@needs_reference
def test_the_deliverable_is_the_customers_own_file(evaluated, tmp_path):
    """THE POINT. The evaluator's copy drops 321 of 551 parts; this drops one.

    `xl/calcChain.xml` is the only part missing, and it is a cached evaluation
    ORDER that Excel rebuilds. Everything a consultant would notice — 149 chart
    parts, 210 drawings, 13 images, 42 printer settings — is byte-identical.
    """
    from app import conversations
    conversations.init_db()
    out = artefact.build_workbook_artefact(
        original=REFERENCE, modified=evaluated, owner="o@example",
        uploads_root=tmp_path, verification_status="verified")

    assert out["parts_copied"] == 547
    assert out["parts_total"] == 551
    assert out["full_calc_on_load"] is True
    assert [w["ref"] for w in out["written"]] == ["Variants!G376", "Variants!G377"]
    assert out["written"][0]["before"] == 0.039
    assert out["written"][0]["after"] == 0.022

    served = Path(tmp_path) / f"{out['file_id']}_{out['filename']}"
    assert served.is_file(), "the visible path the download route resolves must exist"
    with zipfile.ZipFile(served) as z:
        names = z.namelist()
        assert z.testzip() is None
        for group, count in (("xl/charts/", 149), ("xl/drawings/", 210),
                             ("xl/media/", 13), ("xl/printerSettings/", 42)):
            assert sum(1 for n in names if n.startswith(group)) == count, group


@needs_reference
def test_the_artefact_is_registered_to_its_owner(evaluated, tmp_path):
    """A derived file inherits the SOURCE's owner, and is never adopted on read.

    It contains the source's data. A workbook whose owner had to be guessed is a
    workbook that can be served to the wrong person — which this repository has
    already done once, and read a client's name and address out of.
    """
    from app import conversations
    conversations.init_db()
    out = artefact.build_workbook_artefact(
        original=REFERENCE, modified=evaluated, owner="o@example",
        uploads_root=tmp_path, verification_status="verified")
    assert conversations.upload_owner(out["file_id"]) == "o@example"


@needs_reference
def test_an_unchanged_copy_is_refused_rather_than_renamed(tmp_path):
    """"Your file, improved" for a file that is not improved is a false claim."""
    from app import conversations
    conversations.init_db()
    same = tmp_path / "same.xlsx"
    same.write_bytes(REFERENCE.read_bytes())
    with pytest.raises(artefact.ArtefactError) as exc:
        artefact.build_workbook_artefact(
            original=REFERENCE, modified=same, owner="o@example",
            uploads_root=tmp_path, verification_status="verified")
    assert "no improved workbook" in str(exc.value)


# ── the reachability check the whole feature nearly failed ───────────────────

def test_the_recalc_payload_carries_what_the_download_needs():
    """The button reads `file_id` and `changes`. Neither was on the payload.

    Everything else was finished — the route, the surgical writer, the registry,
    the component — and the control would simply never have rendered. That is the
    fifth time this repository would have shipped a mechanism nobody could reach,
    and the only reason it did not is that someone checked the schema instead of
    assuming it.
    """
    import app.tool_specs  # noqa: F401 — registers
    from app import tool_spec

    props = tool_spec.REGISTRY.get("evaluate_change").output_schema["properties"]
    assert "file_id" in props
    assert "changes" in props


def test_the_route_exists_and_is_guarded():
    """`/files/{id}/artefact` is owner-scoped like every other file route.

    `OwnerGate` is deny-by-default over every route but `/health` and `/ready`, so
    the assertion here is that the path is REGISTERED — a route that does not
    exist cannot be guarded, and a client calling it would get a 404 that reads
    like a missing file rather than a missing feature.
    """
    from app.main import app as fastapi_app

    paths = {getattr(r, "path", "") for r in fastapi_app.routes}
    assert "/files/{file_id}/artefact" in paths


# ── the build gate, and the blob that must hash to its own name ──────────────

def test_only_one_build_runs_at_a_time():
    """Two concurrent builds exceed the production box.

    `changed_input_cells` alone was measured at ~2.5 GB RSS on the reference
    workbook, and production is a 4 vCPU / 8 GB VPS sitting at ~4.0 GiB at rest.
    One build fits; two do not, and an OOM-kill takes the whole backend down —
    every other owner's in-flight turn with it. The platform already caps its
    other expensive path (`PLATFORM_PHPP_MAX_SESSIONS=1`) for exactly this reason.
    """
    assert artefact.ARTEFACT_MAX_CONCURRENCY == 1
    assert artefact._BUILD_GATE._initial_value == 1


def test_the_gate_is_not_held_while_refusing():
    """A refusal must not queue behind somebody's 70-second build.

    The verification and owner guards run BEFORE the semaphore, so an unverified
    request is refused immediately even while a build is in flight.
    """
    artefact._BUILD_GATE.acquire()
    try:
        with pytest.raises(artefact.ArtefactError) as exc:
            artefact.build_workbook_artefact(
                original="a.xlsx", modified="b.xlsx", owner="o",
                uploads_root=".", verification_status="unverified")
        assert "not verified" in str(exc.value)
    finally:
        artefact._BUILD_GATE.release()


@needs_reference
def test_a_blob_that_does_not_hash_to_its_own_name_is_rewritten(evaluated, tmp_path):
    """Existence is not enough, and the store is content-addressed so it need not be.

    A blob truncated by an interrupted earlier write — a redeploy mid-copy, a full
    disk, an OOM-kill — would have been SERVED as the artefact while the response
    and the registry reported a sha and a size it does not have. The reader would
    open a corrupt workbook whose own provenance line says 547 of 551 parts are
    intact.
    """
    from app import conversations, uploads_store
    conversations.init_db()

    first = artefact.build_workbook_artefact(
        original=REFERENCE, modified=evaluated, owner="o@example",
        uploads_root=tmp_path, verification_status="verified")
    blob = uploads_store.blob_path(tmp_path, first["content_sha"])
    assert blob.is_file()

    # Truncate it, the way an interrupted write would.
    blob.chmod(0o644)
    blob.write_bytes(b"not a workbook")

    second = artefact.build_workbook_artefact(
        original=REFERENCE, modified=evaluated, owner="o@example",
        uploads_root=tmp_path, verification_status="verified")
    assert second["content_sha"] == first["content_sha"]
    import hashlib as _h
    assert _h.sha256(blob.read_bytes()).hexdigest() == first["content_sha"], (
        "the corrupt blob was served instead of being rewritten")
    with zipfile.ZipFile(blob) as z:
        assert z.testzip() is None


# ===========================================================================
# The ROUTE, not just the builder. An adversarial review measured that every
# change this batch made to `POST /files/{id}/artefact` — the slot memory it
# passes, the `partial_write` it now returns, and the `WorkbookWriteError` -> 422
# mapping — was covered by no test at all. The one artefact case in
# `test_owner_scoping.py` stubs the whole write path and sends `{"n50": 0.5}`,
# which reaches none of it.
# ===========================================================================

import app.main as _main
import app.artefact as _art
import app.phpp_graph_eval as _pge
import app.workbook_writer as _ww
from fastapi.testclient import TestClient


def _route_client(monkeypatch, tmp_path, *, write=None, build=None,
                  snapshot=None, partial=None):
    """The real route, with the workbook work stubbed and the OWNER check real.

    Everything under test here is what `main.build_artefact` DOES with the
    writer's answers — which slot memory it hands over, what it puts in the
    response, and which exceptions it turns into a 422. The 90-second openpyxl
    write itself has its own tests above.
    """
    upload = tmp_path / "uploads"
    upload.mkdir()
    fid = "a" * 32
    src = upload / f"{fid}_Casa.xlsx"
    src.write_bytes(b"PK\x03\x04not-really-a-workbook")

    monkeypatch.setattr(_main, "_UPLOAD_DIR", str(upload))
    monkeypatch.setattr(_main, "_uploaded_path", lambda f, owner=None: str(src))
    monkeypatch.setattr(_main, "_original_name", lambda p, f: "Casa.xlsx")
    monkeypatch.setattr(_pge, "breaking_snapshot",
                        snapshot if snapshot is not None else (lambda s: {"lists": {}}))
    monkeypatch.setattr(_pge, "_partial_write",
                        partial if partial is not None else (lambda w: {}))
    monkeypatch.setattr(
        _pge, "_write_variant_worker",
        write if write is not None else
        (lambda s, c, d, **kw: ([{"lever": k} for k in c], [], {}, {})))
    monkeypatch.setattr(
        _art, "build_workbook_artefact",
        build if build is not None else
        (lambda **kw: {"file_id": "b" * 32, "filename": "Casa_copilot.xlsx",
                       "parts_copied": 547, "parts_total": 551}))
    return TestClient(_main.app), fid


class TestTheArtefactRouteItself:
    def test_a_component_change_builds_on_a_COLD_process(self, monkeypatch, tmp_path):
        """The blocker this batch shipped and then removed.

        `_BREAKING_SLOTS` is written from exactly one place — the slot-by-slot
        diagnosis — and only when a write BROKE the model. A workbook on which
        every slot writes cleanly therefore leaves it empty, so "nothing has
        broken" and "this process never looked" are the same value. Refusing on
        that emptiness refused CLAUDE.md's own flagship case, the quadruple-glazing
        swap, on every fresh process — measured 422 against the real EN V10.6
        workbook.
        """
        client, fid = _route_client(monkeypatch, tmp_path)
        r = client.post(f"/files/{fid}/artefact", json={
            "changes": {"glazing_component": "95ud-Quadruple low-E glazing 12mm Krypton"},
            "skip_targets": []})
        assert r.status_code == 200, r.text
        assert r.json()["filename"] == "Casa_copilot.xlsx"

    def test_the_slot_memory_this_process_holds_is_handed_to_the_writer(
            self, monkeypatch, tmp_path):
        """It is a MODULE GLOBAL and the writer may run in another process, so a
        verdict has to travel explicitly or the writer has none."""
        seen = {}

        def _write(src, changes, dst, **kw):
            seen["known_breaking"] = kw.get("known_breaking")
            seen["skip_targets"] = kw.get("skip_targets")
            return ([{"lever": k} for k in changes], [], {}, {})

        client, fid = _route_client(
            monkeypatch, tmp_path, write=_write,
            snapshot=lambda s: {"signature": [1, 2], "lists": {"L": {"Variants!G614": {}}}})
        r = client.post(f"/files/{fid}/artefact", json={
            "changes": {"window_frame_component": "Enersign"},
            "skip_targets": ["Variants!G614"]})
        assert r.status_code == 200, r.text
        assert seen["known_breaking"]["lists"], "the memory did not travel"
        assert seen["skip_targets"] == ["Variants!G614"], (
            "the measurement's own excluded slot must reach the writer — it is a "
            "per-REQUEST verdict and stronger than any process global")

    def test_what_the_write_left_alone_reaches_the_caller(self, monkeypatch, tmp_path):
        """`writes` was assigned to `_writes` and dropped, and that is where
        `skipped` lives. A customer whose card said "one slot left unchanged" could
        not tell whether their file had three slots written or four."""
        client, fid = _route_client(
            monkeypatch, tmp_path,
            partial=lambda w: {"window_frame_component": {
                "written": ["Variants!G605"], "skipped": ["Variants!G614"],
                "note": "1 of 2 slots"}})
        r = client.post(f"/files/{fid}/artefact",
                        json={"changes": {"window_frame_component": "Enersign"},
                              "skip_targets": []})
        assert r.status_code == 200, r.text
        assert r.json()["partial_write"]["window_frame_component"]["skipped"] \
            == ["Variants!G614"]

    def test_a_writer_refusal_is_a_422_that_names_what_is_wrong(
            self, monkeypatch, tmp_path):
        """`WorkbookWriteError` — "these references name sheets this workbook does
        not have", "nothing to write" — reached the client as a bare 500 with no
        text, while `SaveWorkbook` renders a refusal's message verbatim so the
        reader learns what to do instead."""
        def _boom(**kw):
            raise _ww.WorkbookWriteError(
                "these references name sheets this workbook does not have: Nope!A1")

        client, fid = _route_client(monkeypatch, tmp_path, build=_boom)
        r = client.post(f"/files/{fid}/artefact",
                        json={"changes": {"n50": 0.4}, "skip_targets": []})
        assert r.status_code == 422, r.status_code
        assert "Nope!A1" in r.text

    def test_an_artefact_refusal_is_also_a_422(self, monkeypatch, tmp_path):
        client, fid = _route_client(
            monkeypatch, tmp_path,
            write=lambda s, c, d, **kw: ([], [{"lever": "n50", "action": "no such cell"}],
                                         {}, {}))
        r = client.post(f"/files/{fid}/artefact",
                        json={"changes": {"n50": 0.4}, "skip_targets": []})
        assert r.status_code == 422, r.status_code
        assert "no such cell" in r.text
