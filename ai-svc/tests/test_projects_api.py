"""Projects over HTTP: attach a workbook once, then just ask.

Alvaro, 2026-08-24: "when they attach a PHPP workbook the system recognises it
and a PROJECT appears… re-attaching a workbook that ALREADY has a project must
NOT create a second one." ``test_phpp_projects.py`` pins that rule in the store;
this file pins it at the only layer a user can actually reach — two callers, two
browsers, an identity header of the kind the authenticating proxy stamps in
production, and nothing shared between them.

What is under test here is the endpoint's own job: recognising a workbook on the
way in, scoping every project read to its owner (a 404, never a filtered row),
and resolving the grounding of ``/ask`` in the contract's precedence order —
explicit ``file_ids`` > explicit ``file_id`` > the files of the conversation's
project. The agent loop itself is replaced by a scripted stream, exactly as in
``test_ask_endpoint.py``: what a real DeepSeek turn would say is not the point,
which workbook it was handed is.
"""
from __future__ import annotations

import io

import pytest
from fastapi.testclient import TestClient

from app import brain, chunked_upload, conversations, events, main, phpp_projects
from app.settings import settings


def _workbook_bytes(marker: str) -> bytes:
    """A real .xlsx — openpyxl has to be able to open it, or the upload path is
    right to refuse it a project (see ``main._is_phpp_workbook``)."""
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Verification"
    ws["A1"] = marker
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


#: Built ONCE, at import, and reused. openpyxl stamps every zip entry with the
#: current second, so two saves either side of a tick are different bytes — and
#: "the same workbook re-uploaded" has to mean the same bytes or this file would
#: be measuring the clock instead of the dedup rule.
WB_A = _workbook_bytes("Casa Alvaro")
WB_B = _workbook_bytes("Casa Client")

ALVARO = "alvaro@example.com"
CLIENT = "other@example.com"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _as(who: str) -> dict:
    return {"Cf-Access-Authenticated-User-Email": who}


@pytest.fixture()
def api(tmp_path, monkeypatch):
    """A client behind the proxy, with its own database and its own upload dir."""
    monkeypatch.setattr(settings, "DB_PATH", str(tmp_path / "t.sqlite3"))
    conversations._conn = None
    phpp_projects._conn = None
    phpp_projects.init_db()          # which also runs conversations.init_db()

    monkeypatch.setattr(settings, "OWNER_HEADER", "Cf-Access-Authenticated-User-Email")
    monkeypatch.setattr(main, "_UPLOAD_DIR", tmp_path / "uploads")
    monkeypatch.setattr(chunked_upload, "_CHUNK_DIR", tmp_path / "uploads" / "chunks")
    # The ~35 s graph compile is not what these tests measure, and it would run in
    # a daemon thread that outlives tmp_path.
    monkeypatch.setattr(main, "_warm_graph_bg", lambda dest: None)
    # The rate limiter's window is global and keyed on the client IP, which is
    # "testclient" for every suite in this process. Clearing it can only make
    # another test less likely to meet a 429, never more.
    main._rl_hits.clear()

    yield TestClient(main.app)

    for mod in (phpp_projects, conversations):
        if mod._conn is not None:
            mod._conn.close()
        mod._conn = None


def _upload(api, who: str, name: str, data: bytes) -> dict:
    r = api.post("/files/upload", files={"file": (name, data, XLSX)}, headers=_as(who))
    assert r.status_code == 200, r.text
    return r.json()


def _script(monkeypatch, stream):
    """Replace the agent loop with a fixed event sequence, capturing its ctx."""
    seen: dict = {}

    async def fake(history, ctx=None, *, request_id=None):
        seen["history"] = history
        seen["ctx"] = ctx
        for event in stream:
            yield event

    monkeypatch.setattr(brain, "stream_reply", fake)
    return seen


# ── the headline requirement: attaching once ─────────────────────────────────

def test_uploading_a_workbook_creates_a_project_named_after_it(api):
    up = _upload(api, ALVARO, "Casa Alvaro.xlsx", WB_A)

    assert up["project_created"] is True
    assert up["project_id"]

    got = api.get(f"/phpp-projects/{up['project_id']}", headers=_as(ALVARO))
    assert got.status_code == 200
    body = got.json()
    assert body["name"] == "Casa Alvaro"          # the workbook filename, stem only
    assert [f["filename"] for f in body["files"]] == ["Casa Alvaro.xlsx"]
    assert [f["file_id"] for f in body["files"]] == [up["file_id"]]


def test_the_same_bytes_uploaded_again_join_the_same_project(api):
    """The measured shape of the problem: 26 copies of one workbook in
    ``data/uploads``, each a fresh file_id nothing could connect to the last."""
    first = _upload(api, ALVARO, "Casa Alvaro.xlsx", WB_A)
    again = _upload(api, ALVARO, "Casa Alvaro (1).xlsx", WB_A)   # same bytes, new name

    assert again["file_id"] != first["file_id"]                  # a genuinely new upload
    assert again["project_id"] == first["project_id"]
    assert again["project_created"] is False
    assert len(api.get("/phpp-projects", headers=_as(ALVARO)).json()) == 1


def test_a_different_workbook_is_a_different_project(api):
    a = _upload(api, ALVARO, "Casa Alvaro.xlsx", WB_A)
    b = _upload(api, ALVARO, "Casa Client.xlsx", WB_B)

    assert a["project_id"] != b["project_id"]
    assert {p["name"] for p in api.get("/phpp-projects", headers=_as(ALVARO)).json()} == {
        "Casa Alvaro", "Casa Client"}


def test_a_text_note_is_uploaded_but_never_becomes_a_project(api):
    """A project is a building you can ask a question about — not everything the
    user ever attached. The upload itself must still succeed."""
    r = api.post("/files/upload",
                 files={"file": ("note.txt", b"blower door booked for Tuesday", "text/plain")},
                 headers=_as(ALVARO))

    assert r.status_code == 200
    assert r.json()["file_id"]                       # the upload stands …
    assert r.json()["project_id"] is None            # … it just is not a building
    assert r.json()["project_created"] is False
    assert api.get("/phpp-projects", headers=_as(ALVARO)).json() == []


def test_a_file_that_claims_xlsx_but_does_not_open_gets_no_project(api):
    """The extension is a claim the uploader makes; the preview is what happened
    when openpyxl opened the bytes. A file with no graph to compile must not
    appear as a building in the sidebar."""
    r = api.post("/files/upload",
                 files={"file": ("Casa.xlsx", b"PK\x03\x04 not really a workbook", XLSX)},
                 headers=_as(ALVARO))

    assert r.status_code in (200, 415)
    if r.status_code == 200:
        assert r.json()["project_id"] is None
        assert api.get("/phpp-projects", headers=_as(ALVARO)).json() == []


def test_the_chunked_path_recognises_a_workbook_too(api):
    """Every real PHPP workbook is over the 10 MB single-shot limit and arrives
    HERE, so leaving projects out of this path would have meant they only ever
    worked for the files nobody uploads."""
    init = api.post("/files/chunked-upload/init",
                    json={"file_name": "Casa grande.xlsx", "total_size": len(WB_A)},
                    headers=_as(ALVARO)).json()
    size = init["chunk_size"]
    for i in range(init["total_chunks"]):
        r = api.post(f"/files/chunked-upload/{init['session_id']}/chunk?chunk_index={i}",
                     files={"file": ("chunk", WB_A[i * size:(i + 1) * size],
                                     "application/octet-stream")},
                     headers=_as(ALVARO))
        assert r.status_code == 200, r.text

    done = api.post(f"/files/chunked-upload/{init['session_id']}/complete",
                    headers=_as(ALVARO))
    assert done.status_code == 200, done.text
    assert done.json()["project_id"]
    assert done.json()["project_created"] is True


# ── users never see each other's projects ────────────────────────────────────

def test_the_project_list_is_only_your_own(api):
    mine = _upload(api, ALVARO, "Casa Alvaro.xlsx", WB_A)["project_id"]
    theirs = _upload(api, CLIENT, "Casa Client.xlsx", WB_B)["project_id"]

    assert [p["id"] for p in api.get("/phpp-projects", headers=_as(ALVARO)).json()] == [mine]
    assert [p["id"] for p in api.get("/phpp-projects", headers=_as(CLIENT)).json()] == [theirs]


def test_another_owners_project_cannot_be_read_renamed_or_deleted(api):
    """404, not a filtered row: "it is not yours" and "it does not exist" must
    look identical from outside, or the id space itself leaks."""
    theirs = _upload(api, CLIENT, "Casa Client.xlsx", WB_B)["project_id"]

    assert api.get(f"/phpp-projects/{theirs}", headers=_as(ALVARO)).status_code == 404
    assert api.patch(f"/phpp-projects/{theirs}", json={"name": "Secuestrada"},
                     headers=_as(ALVARO)).status_code == 404
    assert api.delete(f"/phpp-projects/{theirs}", headers=_as(ALVARO)).status_code == 404

    still = api.get(f"/phpp-projects/{theirs}", headers=_as(CLIENT))
    assert still.status_code == 200 and still.json()["name"] == "Casa Client"


def test_the_same_workbook_owned_by_two_people_is_two_projects(api):
    """``UNIQUE(owner, fingerprint)``, not ``UNIQUE(fingerprint)``. Two firms may
    hold the same reference file; neither may see the other's work on it."""
    mine = _upload(api, ALVARO, "Casa.xlsx", WB_A)
    theirs = _upload(api, CLIENT, "Casa.xlsx", WB_A)

    assert theirs["project_created"] is True
    assert mine["project_id"] != theirs["project_id"]


# ── /ask: the grounding a project supplies ───────────────────────────────────

def test_a_thread_joins_the_project_and_then_needs_no_file(api, monkeypatch):
    """The whole point: attach once, ask forever. The second question names no
    file and is still answered about the same building."""
    up = _upload(api, ALVARO, "Casa Alvaro.xlsx", WB_A)
    seen = _script(monkeypatch, [events.text("15.2 kWh/(m²a)"), events.done()])

    first = api.post("/ask", json={"message": "what is the heating demand?",
                                   "file_id": up["file_id"]}, headers=_as(ALVARO))
    assert first.status_code == 200
    cid = first.headers["X-Conversation-Id"]
    assert first.headers.get("X-Project-Id") == up["project_id"]
    assert seen["ctx"]["project_id"] == up["project_id"]

    second = api.post("/ask", json={"message": "and the cooling?", "conversation_id": cid},
                      headers=_as(ALVARO))

    assert second.status_code == 200
    assert seen["ctx"]["file_id"] == up["file_id"]
    assert seen["ctx"]["file_path"].endswith("Casa Alvaro.xlsx")
    assert seen["ctx"]["project_id"] == up["project_id"]


def test_a_loose_conversation_stays_loose(api, monkeypatch):
    """No workbook attached is a supported first-class mode, not a degraded one."""
    seen = _script(monkeypatch, [events.text("A PHPP is…"), events.done()])

    res = api.post("/ask", json={"message": "what is a PHPP?"}, headers=_as(ALVARO))

    assert res.status_code == 200
    assert "X-Project-Id" not in res.headers
    assert seen["ctx"]["file_path"] is None
    assert seen["ctx"]["project_id"] is None
    assert seen["ctx"]["project_files"] == []


def test_an_explicit_file_ids_set_outranks_file_id(api, monkeypatch):
    """Precedence, and the deliberate scope limit: the first named workbook is the
    primary the loop grounds on; the rest are reachable in ``project_files``."""
    a = _upload(api, ALVARO, "Casa Alvaro.xlsx", WB_A)
    b = _upload(api, ALVARO, "Casa Client.xlsx", WB_B)
    seen = _script(monkeypatch, [events.text("ok"), events.done()])

    res = api.post("/ask", json={"message": "compare them",
                                 "file_id": a["file_id"],
                                 "file_ids": [b["file_id"], a["file_id"]]},
                   headers=_as(ALVARO))

    assert res.status_code == 200
    assert seen["ctx"]["file_id"] == b["file_id"]
    assert [f["file_id"] for f in seen["ctx"]["project_files"]] == [b["file_id"], a["file_id"]]
    # Asking about a set does NOT mint a project — only an upload or an explicit
    # /phpp-projects/resolve does, or the sidebar fills with things nobody chose.
    assert len(api.get("/phpp-projects", headers=_as(ALVARO)).json()) == 2


def test_asking_about_someone_elses_workbook_is_still_refused(api, monkeypatch):
    theirs = _upload(api, CLIENT, "Casa Client.xlsx", WB_B)["file_id"]
    _script(monkeypatch, [events.text("ok"), events.done()])

    for payload in ({"message": "¿cuánto calienta?", "file_id": theirs},
                    {"message": "¿cuánto calienta?", "file_ids": [theirs]}):
        r = api.post("/ask", json=payload, headers=_as(ALVARO))
        assert r.status_code == 404, payload
        assert "not available to you" in r.text


# ── POST /phpp-projects/resolve — a set of workbooks is one project ──────────

def test_two_workbooks_resolve_to_one_set_project_in_either_order(api):
    a = _upload(api, ALVARO, "Casa A.xlsx", WB_A)
    b = _upload(api, ALVARO, "Casa B.xlsx", WB_B)

    made = api.post("/phpp-projects/resolve",
                    json={"file_ids": [a["file_id"], b["file_id"]], "name_hint": "Terraza"},
                    headers=_as(ALVARO))
    assert made.status_code == 200, made.text
    body = made.json()
    assert body["created"] is True
    assert body["project"]["name"] == "Terraza"
    assert {f["file_id"] for f in body["project"]["files"]} == {a["file_id"], b["file_id"]}

    # [B, A] sorts to the same fingerprint as [A, B]: a set is a set.
    again = api.post("/phpp-projects/resolve",
                     json={"file_ids": [b["file_id"], a["file_id"]]},
                     headers=_as(ALVARO)).json()
    assert again["created"] is False
    assert again["project"]["id"] == body["project"]["id"]


def test_resolve_cannot_pull_in_someone_elses_workbook(api):
    mine = _upload(api, ALVARO, "Casa A.xlsx", WB_A)["file_id"]
    theirs = _upload(api, CLIENT, "Casa B.xlsx", WB_B)["file_id"]

    r = api.post("/phpp-projects/resolve", json={"file_ids": [mine, theirs]},
                 headers=_as(ALVARO))

    assert r.status_code == 404
    assert "not available to you" in r.text


def test_resolve_refuses_a_file_that_is_not_a_workbook(api):
    note = api.post("/files/upload",
                    files={"file": ("note.txt", b"blower door on Tuesday", "text/plain")},
                    headers=_as(ALVARO)).json()["file_id"]

    r = api.post("/phpp-projects/resolve", json={"file_ids": [note]}, headers=_as(ALVARO))

    assert r.status_code == 400
    assert "not a PHPP workbook" in r.text


# ── rename and delete ────────────────────────────────────────────────────────

def test_renaming_survives_a_re_upload(api):
    """``resolve`` never renames: the name is the user's, and a filename that
    happens to differ on the second upload must not overwrite what they called it."""
    up = _upload(api, ALVARO, "Casa Alvaro.xlsx", WB_A)

    r = api.patch(f"/phpp-projects/{up['project_id']}", json={"name": "Vivienda modular 3"},
                  headers=_as(ALVARO))
    assert r.status_code == 200 and r.json() == {"id": up["project_id"],
                                                 "name": "Vivienda modular 3"}

    _upload(api, ALVARO, "Casa Alvaro v2.xlsx", WB_A)   # same bytes, different name
    assert api.get(f"/phpp-projects/{up['project_id']}",
                   headers=_as(ALVARO)).json()["name"] == "Vivienda modular 3"


def test_deleting_a_project_detaches_its_threads_and_keeps_them(api, monkeypatch):
    """The thread is the user's own work; the project is only what it was about."""
    up = _upload(api, ALVARO, "Casa Alvaro.xlsx", WB_A)
    _script(monkeypatch, [events.text("ok"), events.done()])
    cid = api.post("/ask", json={"message": "hola", "file_id": up["file_id"]},
                   headers=_as(ALVARO)).headers["X-Conversation-Id"]

    detail = api.get(f"/phpp-projects/{up['project_id']}", headers=_as(ALVARO)).json()
    assert [c["id"] for c in detail["conversations"]] == [cid]
    assert detail["conversation_count"] == 1

    gone = api.delete(f"/phpp-projects/{up['project_id']}", headers=_as(ALVARO))
    assert gone.status_code == 200
    assert gone.json() == {"deleted": up["project_id"], "detached_conversations": 1}

    kept = api.get(f"/conversations/{cid}", headers=_as(ALVARO))
    assert kept.status_code == 200
    assert kept.json()["project_id"] is None
    assert api.get("/phpp-projects", headers=_as(ALVARO)).json() == []
