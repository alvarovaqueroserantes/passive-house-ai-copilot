"""The path fence: which workbook a tool may open, and whose it has to be.

What is pinned here is one defect and the shape of its closure. Before Wave 0 the
tool layer had no concept of an owner — ``grep -c owner app/toolkit.py`` returned
1, and that hit was an unrelated comment — while ``toolkit._file_path`` said in
its docstring "Explicit arg wins over session context". A model-supplied
``file_path`` therefore outranked the path ``main._grounding`` had resolved
through ``_uploaded_path(fid, owner)``, and ``compare_files`` took ``file_a`` and
``file_b`` straight from the model and admitted them on ``Path(p).exists()``.

:func:`test_a_crafted_file_b_serves_another_owners_workbook_without_the_fence` is
the reproduction and it runs with ``FS_POLICY`` off: it shows the stranger's
client name arriving inside the caller's answer. The test directly above it makes
the same call with the flag on and shows the refusal. The pair is the argument for
the flag's default, and neither is worth much alone.

The upload store here is the real one in miniature — a blob under
``blobs/{sha256}`` with the visible ``{file_id}_{filename}`` hard-linked onto it —
because the fence compares by ``realpath`` and hard links are exactly where a
naive path comparison would go wrong.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import fs_policy, toolkit
from app.fs_policy import FsPolicyError


ALVARO = "alvaro@example.com"
CLIENT = "client@example.org"

#: What a leaked diff would put in front of the caller. The reviewer who proved
#: the route-layer version of this defect on 2026-08-24 did it by reading
#: "CLIENT NAME: Jane Doe, 12 Privet Drive" out of another owner's workbook; this
#: is the same evidence, one layer down.
SECRET = "CLIENT NAME: Jane Doe, 12 Privet Drive"


# ── a miniature of the real, content-addressed upload store ───────────────────

def _store(tmp_path: Path) -> Path:
    root = tmp_path / "uploads"
    (root / "blobs").mkdir(parents=True)
    return root


def _upload(root: Path, file_id: str, filename: str, body: bytes) -> SimpleNamespace:
    """One upload, stored the way ``uploads_store`` stores it.

    ``{root}/blobs/{sha256}`` holds the bytes; ``{root}/{file_id}_{filename}`` is a
    HARD LINK to it and is the only path anything above the store ever sees.
    """
    blob = root / "blobs" / hashlib.sha256(body).hexdigest()
    if not blob.exists():
        blob.write_bytes(body)
    visible = root / f"{file_id}_{filename}"
    try:
        os.link(blob, visible)
    except (OSError, NotImplementedError) as exc:  # pragma: no cover — FS without links
        pytest.skip(f"filesystem does not support hard links: {exc}")
    return SimpleNamespace(visible=visible, blob=blob)


@pytest.fixture
def store(tmp_path):
    """Two owners, one upload each, in one store — the shape the leak needs."""
    root = _store(tmp_path)
    mine = _upload(root, "a" * 32, "my-project.xlsx", b"PK\x03\x04 mine")
    theirs = _upload(root, "b" * 32, "their-project.xlsx", b"PK\x03\x04 theirs")
    second = _upload(root, "c" * 32, "my-variant.xlsx", b"PK\x03\x04 variant")
    return SimpleNamespace(
        root=root,
        mine=str(mine.visible),
        mine_blob=str(mine.blob),
        theirs=str(theirs.visible),
        second=str(second.visible),
        # What `main._grounding(file_ids, file_id, cid, owner)` builds: every entry
        # already resolved through `_uploaded_path(fid, owner)`, primary first.
        ctx={
            "owner": ALVARO,
            "conversation_id": "c1",
            "file_id": "a" * 32,
            "file_path": str(mine.visible),
            "project_files": [
                {"file_id": "a" * 32, "file_path": str(mine.visible),
                 "filename": "my-project.xlsx"},
                {"file_id": "c" * 32, "file_path": str(second.visible),
                 "filename": "my-variant.xlsx"},
            ],
        },
    )


@pytest.fixture
def compiles(monkeypatch):
    """Stub the two expensive halves of ``compare_files`` and record what they saw.

    A real compile is ~88 s and needs a real workbook; what this test is about is
    which PATH reaches them. The fake diff carries each file's own bytes into the
    payload, so a fence that fails does not merely mis-route — it serves the
    stranger's content, which is what the assertions look for.
    """
    seen: list[str] = []

    def _get_session(path, *args, **kwargs):
        seen.append(str(path))
        body = Path(path).read_bytes().decode("latin-1")
        marker = SECRET if "theirs" in body else f"mine:{Path(path).name}"
        return SimpleNamespace(graph=SimpleNamespace(marker=marker))

    def _diff(ga, gb):
        return {"added": [], "removed": [],
                "changed": [{"coordinate": "Verification!I36", "sheet": "Verification",
                             "value_a": ga.marker, "value_b": gb.marker}]}

    monkeypatch.setattr(toolkit.phpp_brain, "get_session", _get_session)
    monkeypatch.setattr(toolkit.derivation, "diff_graphs", _diff)
    return seen


# ── (i) the defect, and its closure ───────────────────────────────────────────

def test_a_cross_owner_file_b_is_refused_not_served(store, compiles):
    """THE test. A crafted ``file_b`` naming another owner's upload is refused."""
    out = toolkit.compare_files({"file_b": store.theirs}, store.ctx)

    assert out["error"], "a stranger's workbook was accepted"
    assert out["data"] is None and out["evidence"] == []
    # Refused, not merely mis-handled: nothing compiled it, and nothing of it
    # reached the payload.
    assert compiles == [], f"the refused workbook was still opened: {compiles}"
    assert SECRET not in json.dumps(out)
    # And not silently swapped for the loaded file either — a swap would return a
    # cheerful "nothing differs" about a building nobody looked at.
    assert "changed" not in (out.get("data") or {})
    assert "Omit the path argument" in out["guidance"]


def test_a_crafted_file_b_serves_another_owners_workbook_without_the_fence(
        store, compiles, monkeypatch):
    """The same call with ``FS_POLICY`` off — this is what the flag defaults ON for.

    Kept as an executable record of the defect rather than a sentence about it. If
    this test ever stops leaking, the fence is no longer the thing holding the
    line and the test above is passing for some other reason.
    """
    monkeypatch.setattr(fs_policy.settings, "FS_POLICY", False)

    out = toolkit.compare_files({"file_b": store.theirs}, store.ctx)

    assert out.get("error") is None
    assert SECRET in json.dumps(out), "the pre-Wave-0 leak no longer reproduces"
    assert store.theirs in compiles


def test_compare_files_still_diffs_two_workbooks_of_the_same_project(store, compiles):
    """No lost feature: both sides of the caller's own project are still served."""
    out = toolkit.compare_files({"file_b": store.second}, store.ctx)

    assert out.get("error") is None
    assert out["data"]["file_a"] == "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa_my-project.xlsx"
    assert out["data"]["file_b"] == "cccccccccccccccccccccccccccccccc_my-variant.xlsx"
    assert compiles == [store.mine, store.second]


def test_a_model_supplied_path_no_longer_outranks_the_owner_scoped_one(store):
    """The precedence that was the defect, at the helper every file tool shares."""
    with pytest.raises(FsPolicyError) as caught:
        toolkit._file_path({"file_path": store.theirs}, store.ctx)

    assert caught.value.code == fs_policy.OWNER_SCOPE
    # The loaded file is still what an omitted argument resolves to.
    assert toolkit._file_path({}, store.ctx) == store.mine


def test_every_file_tool_refuses_a_stranger_through_dispatch(store, monkeypatch):
    """``dispatch`` turns the refusal into a tool error rather than a crash.

    It is caught before the generic handler, so a policy decision is not logged as
    a failed tool with a stack trace and the model is not told to retry around it.
    """
    monkeypatch.setattr(toolkit, "_session", lambda args, ctx: None)
    for name in ("read_file", "audit_file", "check_compliance", "compare_files"):
        out = toolkit.dispatch(name, {"file_path": store.theirs, "file_b": store.theirs},
                               store.ctx)
        assert out["error"], name
        assert "failed" not in out["error"], name
        assert out["data"] is None and out["evidence"] == [], name


# ── (ii) content-addressed storage must not read as a different file ──────────

def test_a_hard_linked_upload_is_allowed_although_its_bytes_live_in_blobs(store):
    """The visible name is admitted even though the store is content-addressed.

    Measured here rather than assumed: ``os.path.samefile`` says the visible name
    and the blob are one file, and ``os.path.realpath`` of the visible name is
    still the visible name — a hard link has no target to resolve. So the entry
    the fence compares against IS the spelling every caller uses, and the
    content-addressed layout changes nothing about the comparison.
    """
    visible = Path(store.mine)
    assert os.path.samefile(visible, store.mine_blob)
    assert os.path.realpath(visible) == str(visible)

    allowed = fs_policy.checked_workbook_path(store.mine, store.ctx, owner=ALVARO)

    assert str(allowed) == store.mine


def test_a_differently_spelled_path_to_an_owned_workbook_is_allowed(store):
    """``..``-spelled and slash-flipped forms of an owned path are the same file."""
    detour = str(Path(store.root) / "blobs" / ".." / Path(store.mine).name)

    allowed = fs_policy.checked_workbook_path(detour, store.ctx, owner=ALVARO)

    # Canonicalised back to the spelling `_grounding` resolved, because
    # `phpp_brain._resolve_file_id` reads the file id off the front of that name.
    assert str(allowed) == store.mine


def test_the_bare_blob_path_is_refused(store):
    """Deliberate: nothing hands out blob paths, and admitting one would re-key.

    ``uploads_store`` states the cost — a bare blob path makes
    ``phpp_brain._resolve_file_id`` fall back to the content key and silently
    recompile the workbook. Admitting the blob would also admit another owner's
    identical upload, whose ``{file_id}_`` prefix is not the caller's.
    """
    with pytest.raises(FsPolicyError) as caught:
        fs_policy.checked_workbook_path(store.mine_blob, store.ctx, owner=ALVARO)

    assert caught.value.code == fs_policy.OWNER_SCOPE


# ── (iii) forgetting the owner is a crash, never a widening ───────────────────

def test_owner_is_a_required_keyword_argument(store):
    """The 2026-08-25 ruling, one layer down: a caller that forgets raises."""
    with pytest.raises(TypeError):
        fs_policy.checked_workbook_path(store.mine, store.ctx)  # type: ignore[call-arg]

    with pytest.raises(TypeError):
        fs_policy.checked_workbook_path(store.mine, store.ctx, ALVARO)  # type: ignore[misc]


def test_an_allowlist_resolved_for_one_owner_is_not_spent_under_another(store):
    """``ctx`` and the passed identity disagreeing is a refusal, not a shrug."""
    with pytest.raises(FsPolicyError) as caught:
        fs_policy.checked_workbook_path(store.mine, store.ctx, owner=CLIENT)

    assert caught.value.code == fs_policy.OWNER_SCOPE


# ── (iv) an omitted argument still means "the loaded file" ────────────────────

def test_candidate_none_falls_back_to_the_loaded_workbook(store):
    assert str(fs_policy.checked_workbook_path(None, store.ctx, owner=ALVARO)) == store.mine
    assert str(fs_policy.checked_workbook_path("", store.ctx, owner=ALVARO)) == store.mine
    assert toolkit._file_path({}, store.ctx) == store.mine


def test_the_legacy_phpp_path_key_is_still_honoured(tmp_path):
    """``_file_path`` read ``ctx["phpp_path"]`` before the fence; it still does."""
    wb = tmp_path / "legacy.xlsx"
    wb.write_bytes(b"PK\x03\x04")
    ctx = {"phpp_path": str(wb), "owner": ALVARO}

    assert toolkit._file_path({}, ctx) == str(wb)
    assert toolkit._file_path({"file_path": str(wb)}, ctx) == str(wb)


def test_a_turn_with_no_workbook_is_unchanged():
    """Knowledge mode is a supported first-class mode, not a refusal."""
    assert toolkit._file_path({}, {}) is None
    assert toolkit._file_path({}, {"owner": ALVARO}) is None
    out = toolkit.dispatch("read_file", {}, {})
    assert "Upload" in out["guidance"]


def test_a_vanished_workbook_is_still_named_not_refused(tmp_path):
    """The fence must not intercept the message ``_need_file`` owns.

    ``realpath`` does not require the path to exist, which is what keeps
    "File not found: gone.xlsx" reachable for a workbook that was deleted under a
    live conversation.
    """
    ctx = {"file_path": str(tmp_path / "gone.xlsx"), "owner": ALVARO}

    assert toolkit.dispatch("read_file", {}, ctx)["error"] == "File not found: gone.xlsx"


# ── (v) with the flag off, the platform is exactly what it was ────────────────

def test_with_the_flag_off_todays_behaviour_is_restored(store, monkeypatch):
    monkeypatch.setattr(fs_policy.settings, "FS_POLICY", False)

    # The old line, verbatim: args > ctx["file_path"] > ctx["phpp_path"], no check.
    assert toolkit._file_path({"file_path": store.theirs}, store.ctx) == store.theirs
    assert toolkit._file_path({}, store.ctx) == store.mine
    assert toolkit._file_path({"file_path": "anything.xlsx"}, {}) == "anything.xlsx"
    # Byte for byte, including a spelling `Path` would have normalised: a
    # differently-spelled path is a different `phpp_brain` session cache key, so
    # "off behaves as today" has to hold for the string and not only for the file.
    forward = store.mine.replace("\\", "/")
    assert toolkit._file_path({"file_path": forward}, store.ctx) == forward
    # And no canonicalisation of a candidate onto the allowlist's spelling.
    detour = str(Path(store.root) / "blobs" / ".." / Path(store.mine).name)
    assert str(fs_policy.checked_workbook_path(detour, store.ctx, owner=ALVARO)) == detour


# ── the refusal itself ────────────────────────────────────────────────────────

def test_the_refusal_says_the_same_thing_whichever_code_fired(store, tmp_path):
    """Two codes for the log, one sentence for the model.

    The codes differ because "somebody named another tenant's upload" and
    "somebody named a file outside the store" are different things to an operator.
    The MESSAGE does not differ, and neither branch stats the candidate — so a
    refusal confirms no file's existence, which is the same ruling that makes
    ``main`` answer 404 rather than 403.
    """
    outside = tmp_path / "not-a-workbook" / "passwd"

    with pytest.raises(FsPolicyError) as sandbox:
        fs_policy.checked_workbook_path(str(outside), store.ctx, owner=ALVARO)
    with pytest.raises(FsPolicyError) as scope:
        fs_policy.checked_workbook_path(store.theirs, store.ctx, owner=ALVARO)

    assert sandbox.value.code == fs_policy.FS_SANDBOX_DENIED
    assert scope.value.code == fs_policy.OWNER_SCOPE
    assert str(sandbox.value) == str(scope.value)
    # A path that does not exist and one that does are refused identically.
    assert not outside.exists() and Path(store.theirs).exists()


def test_an_ungrounded_turn_admits_no_path_at_all(tmp_path):
    """MCP mode passes ``ctx = {}``. An empty allowlist admits nothing.

    ``mcp_server`` says "no file context in MCP mode — tools that need it error
    gracefully"; before the fence, a ``file_path`` argument there opened whatever
    the process could read.
    """
    wb = tmp_path / "someone-elses.xlsx"
    wb.write_bytes(b"PK\x03\x04")

    with pytest.raises(FsPolicyError) as caught:
        fs_policy.checked_workbook_path(str(wb), {}, owner="anonymous")

    assert caught.value.code == fs_policy.FS_SANDBOX_DENIED


# ── is_path_under ─────────────────────────────────────────────────────────────

def test_is_path_under_is_not_a_string_prefix_test(tmp_path):
    root = tmp_path / "uploads"
    (root / "blobs").mkdir(parents=True)
    sibling = tmp_path / "uploads-backup"
    sibling.mkdir()

    assert fs_policy.is_path_under(root / "blobs" / "abc", root)
    assert fs_policy.is_path_under(root, root)          # equal counts as under
    assert not fs_policy.is_path_under(sibling / "x", root)   # "uploads-backup"
    assert not fs_policy.is_path_under(root / ".." / "x", root)
    assert not fs_policy.is_path_under("", root)
    assert not fs_policy.is_path_under(root, "")
