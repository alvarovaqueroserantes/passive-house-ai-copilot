"""Every "not yours / not there" 404, pinned to the sentence it says today.

``tests/test_owner_scoping.py`` asserts the STATUS of these refusals — 404 and
never 403, because "it is not yours" and "it does not exist" must be
indistinguishable from outside or the id space itself leaks. It asserts nothing
whatever about the TEXT, and the text does not keep that promise: a probe can
tell ``/files/{id}/upload-progress`` from ``/files/{id}/briefing`` **by
capitalisation alone**, and both from ``/files/{id}/download`` by whether the id
is quoted.

That is not fixed here, on purpose. Normalising the wording is a user-visible
change and it must be made deliberately, with a test that says out loud what
moved — not smuggled into a commit whose whole claim is that nothing moved. So
this module does the half that has to come first: it makes each sentence
CHECKABLE. Every assertion below is an equality against the exact string the
route returns at the commit that introduced ``app/deps.py``, so the day somebody
normalises them, this file is the list of what they are changing and the diff is
the record.

Two of them are deliberately NOT shared with the rest and have their own tests
at the bottom: the fresh-deployment ``"no uploaded files found"``, which only a
box that has never received an upload can reach, and
``"…is not available to you"``, which is worded as an authorisation statement
because the caller has just asserted a set of ids is theirs.
"""
from __future__ import annotations

import uuid
from collections import defaultdict, deque

import pytest
from fastapi.testclient import TestClient

from app import conversations, deps, main, projects, uploads_store
from app.settings import settings

#: A well-formed upload id (32 hex) that names nothing. Well-formed matters:
#: ``/files/{id}/download`` and ``/files/graph-status`` validate the SHAPE first
#: and answer 400, so a malformed id never reaches the 404 under test.
ABSENT = "0" * 32


@pytest.fixture(autouse=True)
def _reset_rate_limiter(monkeypatch):
    """The in-memory limiter buckets every TestClient request under one client
    id, so a module asking ~30 questions trips 90/min and starts answering 429 —
    a failure that looks like a wording change and is not."""
    monkeypatch.setattr(main, "_rl_hits", defaultdict(deque), raising=False)
    monkeypatch.setattr(main, "_loopback_breach", None, raising=False)


@pytest.fixture()
def client(monkeypatch):
    """The platform on a laptop: one owner, no header, no refusal to authenticate.

    Identity is not what is under test here — the wording of a 404 is — and
    single-owner mode is the shortest path to a real request reaching the raise.
    """
    monkeypatch.setattr(settings, "OWNER_HEADER", "")
    monkeypatch.setattr(settings, "DEFAULT_OWNER", "local")
    conversations.init_db()
    # `_uploaded_path` returns None when the upload directory does not exist,
    # which routes ONE case — /files/{id}/preview — into a different sentence.
    # Every test but that one needs the directory to be there.
    main._UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    return TestClient(main.app)


def _detail(res) -> str:
    assert res.status_code == 404, (res.status_code, res.text[:300])
    return res.json()["detail"]


# ── the upload family: five spellings of one sentence ────────────────────────

#: The wording four of the ten upload sites use: lower-case "file", quoted id,
#: and a remedy appended.
UPLOAD_HINT = f"file '{ABSENT}' not found — upload it first via /files/upload"

#: The same fact, no quotes and no remedy.
UPLOAD_BARE = f"file {ABSENT} not found"

#: The same fact again, capital F.
UPLOAD_CAPITALISED = f"File '{ABSENT}' not found"


@pytest.mark.parametrize("method,path,body", [
    ("GET", f"/files/graph-status?file_id={ABSENT}", None),
    ("GET", f"/files/{ABSENT}/briefing", None),
    ("GET", f"/files/{ABSENT}/cell?coordinate=Verification!I36", None),
    ("GET", f"/files/{ABSENT}/energy-balance", None),
    ("POST", "/scan-errors", {"file_id": ABSENT}),
])
def test_the_upload_hint_wording(client, method, path, body):
    """Five routes, one sentence, quoted id and a remedy."""
    assert _detail(client.request(method, path, json=body)) == UPLOAD_HINT


@pytest.mark.parametrize("method,path", [
    ("GET", f"/files/{ABSENT}/preview"),
    ("GET", f"/files/{ABSENT}/download"),
    ("DELETE", f"/files/{ABSENT}"),
])
def test_the_bare_upload_wording(client, method, path):
    """Three routes say the same thing with the id UNQUOTED and no remedy.

    ``/download`` reaches it only after the export directory has been searched
    and found empty — an export is a separate namespace with no owner column.
    """
    assert _detail(client.request(method, path)) == UPLOAD_BARE


def test_the_capitalised_upload_wording(client):
    """``/upload-progress`` is the only route that capitalises "File"."""
    res = client.get(f"/files/{ABSENT}/upload-progress")
    assert _detail(res) == UPLOAD_CAPITALISED


def test_the_upload_wordings_are_mutually_distinguishable(client):
    """The property ``test_owner_scoping`` asserts, asked of the TEXT.

    404-and-never-403 makes the status uninformative on purpose. The sentences
    then give back what the status withheld: three routes, three spellings of
    one fact, so a prober who is told "no" three times learns which route said
    it. This is recorded rather than repaired — see the module docstring — and
    the day it is repaired, THIS is the assertion that has to change, which is
    the whole point of writing it down.
    """
    said = {
        "briefing": _detail(client.get(f"/files/{ABSENT}/briefing")),
        "download": _detail(client.get(f"/files/{ABSENT}/download")),
        "upload-progress": _detail(client.get(f"/files/{ABSENT}/upload-progress")),
    }
    assert len(set(said.values())) == 3, said
    # …and the sharpest pair, stated as MEASURED and not as remembered: the R2
    # brief said /upload-progress and /download differ "by capitalisation
    # alone". They do not — they differ by a capital letter AND a pair of
    # quotes, two edits rather than one:
    #     File '00000000000000000000000000000000' not found   (upload-progress)
    #     file 00000000000000000000000000000000 not found     (download)
    # Strip both and the sentence is the same one, which is the actual finding
    # and is if anything worse: two routes disagree about a fact neither of
    # them is supposed to be revealing.
    assert said["upload-progress"] != said["download"]
    assert (said["upload-progress"].lower().replace("'", "")
            == said["download"].lower().replace("'", ""))
    # No two of the three differ by ONE property, so nothing here is a typo
    # somebody can fix without deciding what the sentence should be.
    assert said["upload-progress"].lower() != said["download"].lower()


def test_the_diff_workbooks_wordings_name_which_side_is_missing(client):
    """``POST /diff-workbooks`` takes two ids and its 404 says which one failed.

    Role-prefixed, and NOT collapsed into one sentence: a caller who sent two
    ids and gets "file not found" has to guess, and both may be theirs.
    """
    other = "1" * 32
    res = client.post("/diff-workbooks",
                      json={"before_file_id": ABSENT, "after_file_id": other})
    assert _detail(res) == f"before file '{ABSENT}' not found"

    # The "after" half is reachable only once "before" resolves, so give it a
    # real file to get past the first check.
    fid = uuid.uuid4().hex
    body = b"PK\x03\x04a real upload"
    (main._UPLOAD_DIR / f"{fid}_book.xlsx").write_bytes(body)
    conversations.register_upload(fid, "local", "book.xlsx",
                                  content_sha=uploads_store.sha256_bytes(body),
                                  size_bytes=len(body))
    res = client.post("/diff-workbooks",
                      json={"before_file_id": fid, "after_file_id": ABSENT})
    assert _detail(res) == f"after file '{ABSENT}' not found"


# ── conversations, memory scopes, projects ───────────────────────────────────

@pytest.mark.parametrize("method,path,body", [
    ("GET", f"/conversations/{ABSENT}", None),
    ("PATCH", f"/conversations/{ABSENT}", {"title": "renamed"}),
    ("DELETE", f"/conversations/{ABSENT}", None),
    # …and through `_require_own_conversation`, which is the other raise site.
    ("GET", f"/conversations/{ABSENT}/snapshots", None),
    ("POST", f"/conversations/{ABSENT}/feedback", {"value": "up"}),
])
def test_a_conversation_that_is_not_yours_says_exactly_this(client, method, path, body):
    assert _detail(client.request(method, path, json=body)) == "conversation not found"


@pytest.mark.parametrize("method,path,body", [
    ("GET", f"/memory/{ABSENT}", None),
    ("PUT", f"/memory/{ABSENT}", {"label": "budget", "value": "x"}),
    ("DELETE", f"/memory/{ABSENT}/budget", None),
])
def test_a_memory_scope_that_is_not_yours_says_exactly_this(client, method, path, body):
    """A scope is a conversation id or a project id; one that is neither is
    REFUSED rather than created, because these blocks are read straight into
    another user's agent context."""
    assert _detail(client.request(method, path, json=body)) == "memory scope not found"


@pytest.mark.parametrize("method,path,body", [
    ("GET", f"/phpp-projects/{ABSENT}", None),
    ("PATCH", f"/phpp-projects/{ABSENT}", {"name": "renamed"}),
    ("DELETE", f"/phpp-projects/{ABSENT}", None),
    # the pre-rebuild studio's table, reached by a different rule entirely
    ("GET", f"/projects/{ABSENT}", None),
    ("DELETE", f"/projects/{ABSENT}", None),
])
def test_a_project_that_is_not_yours_says_exactly_this(client, method, path, body):
    """Two tables, two rules, one sentence — and that is the property.

    ``/phpp-projects`` is owner-scoped; ``/projects`` has no owner column at all
    and is closed outright once a header is configured. A stranger learns the
    same thing from both.
    """
    assert _detail(client.request(method, path, json=body)) == "project not found"


def test_patching_a_legacy_project_says_something_else_and_should(client):
    """``PATCH /projects/{pid}`` is NOT the shared sentence, and must not become
    it: "or nothing to update" is a fact about the BODY, not about the id."""
    res = client.patch(f"/projects/{ABSENT}", json={"name": "renamed"})
    assert _detail(res) == "project not found or nothing to update"


# ── the two that keep their own wording, and why ─────────────────────────────

def test_a_fresh_deployment_says_no_uploaded_files_found(client, tmp_path, monkeypatch):
    """``GET /files/{id}/preview`` before anybody has uploaded anything.

    Reachable ONLY while the upload directory does not exist — i.e. on a box on
    its first day — so a probe run against a working deployment never sees it
    and would report the shared constructor as covering every path. It says
    something true and DIFFERENT: the question is not about this id at all. A
    test is the only witness this sentence can have.
    """
    # via monkeypatch, not a bare assignment: the root conftest repoints this
    # same attribute for isolation, and a raw write here would leave the next
    # test looking at a directory this one invented.
    monkeypatch.setattr(main, "_UPLOAD_DIR", tmp_path / "never-created")
    assert not main._UPLOAD_DIR.exists()
    assert _detail(client.get(f"/files/{ABSENT}/preview")) == "no uploaded files found"


def test_resolving_a_project_says_the_file_is_not_available_to_you(client):
    """``POST /phpp-projects/resolve`` is worded as an authorisation statement.

    On purpose: the caller has just named a set of ids they believe are theirs,
    and the useful answer to "build me a project out of these five files" is
    WHICH of them this platform will not give them. Collapsing it into "file not
    found" would lose the id.
    """
    res = client.post("/phpp-projects/resolve", json={"file_ids": [ABSENT]})
    assert _detail(res) == f"uploaded file {ABSENT} is not available to you"


# ── the constructors themselves ──────────────────────────────────────────────

def test_every_declared_wording_is_exercised_by_a_route_above():
    """The table in ``deps`` and the assertions here cannot drift apart.

    A wording added to ``_UPLOAD_WORDINGS`` with no test is a sentence nobody
    checks, which is the state this whole module exists to leave behind.
    """
    pinned = {
        "upload-hint": UPLOAD_HINT,
        "bare": UPLOAD_BARE,
        "capitalised": UPLOAD_CAPITALISED,
        "before": f"before file '{ABSENT}' not found",
        "after": f"after file '{ABSENT}' not found",
    }
    assert set(pinned) == set(deps._UPLOAD_WORDINGS)
    for key, expected in pinned.items():
        assert deps.no_such_upload(ABSENT, wording=key).detail == expected


def test_an_unknown_wording_raises_rather_than_inventing_a_sentence():
    """A typo at a call site must not mint a refusal nobody wrote."""
    with pytest.raises(KeyError):
        deps.no_such_upload(ABSENT, wording="polite")


def test_the_three_bodyless_constructors_return_their_sentence():
    assert deps.no_such_conversation().status_code == 404
    assert deps.no_such_conversation().detail == "conversation not found"
    assert deps.no_such_memory_scope().detail == "memory scope not found"
    assert deps.no_such_project().detail == "project not found"


def test_a_project_row_makes_the_legacy_route_answer(client):
    """The refusals above must be about the ID, not about the route being dead.

    Without this, every assertion in this module would pass just as well against
    a ``/projects`` that 404s unconditionally — which is how a wording test
    quietly becomes an outage test.
    """
    pid = projects.create("a real project", {}, None)["id"]
    assert client.get(f"/projects/{pid}").status_code == 200
