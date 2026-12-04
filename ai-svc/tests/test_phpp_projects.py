"""A project is the workbook a conversation is about — recognised, not re-uploaded.

Alvaro, 2026-08-24: "when they attach a PHPP workbook the system recognises it
and a PROJECT appears… re-attaching a workbook that ALREADY has a project must
NOT create a second one." The evidence that this was missing is in his own
``ai-svc/data/uploads``: 26 copies of
``034_PHPP_EN_V10.6_easyPH_New2.2_FloraWindows.xlsx`` and 20 of
``PHPP_EN_V10.6_Variants_AKTUELL.xlsx``, each one a fresh ``file_id`` that the
platform had no way to connect to the last.

What makes recognition possible is that the sha256 of the file bytes is already
the key ``phpp_brain._content_key`` and ``phpp_graph_store`` compile under. These
tests pin the rules that follow from it: same bytes → same project, a set is a
set, order is not identity, and one owner's projects are invisible to another.
"""
from __future__ import annotations

import sqlite3

import pytest

from app import conversations, identity, phpp_projects
from app.settings import settings

#: Two workbooks, by content. Real shas are 64 hex chars; nothing here depends on
#: that, only on two files being two files.
SHA_A = "a" * 64
SHA_B = "b" * 64


@pytest.fixture()
def db(tmp_path, monkeypatch):
    """A private database — never ``data/arx.sqlite3``. Both modules hold their own
    singleton connection to the same file, so both are reset around the test."""
    monkeypatch.setattr(settings, "DB_PATH", str(tmp_path / "t.sqlite3"))
    conversations._conn = None
    phpp_projects._conn = None
    phpp_projects.init_db()          # which also runs conversations.init_db()
    yield phpp_projects
    for mod in (phpp_projects, conversations):
        if mod._conn is not None:
            mod._conn.close()
        mod._conn = None


def _file(file_id: str, sha: str, name: str = "Casa.xlsx") -> dict:
    return {"file_id": file_id, "content_sha": sha, "filename": name}


# ── the headline requirement: re-attaching is joining ────────────────────────

def test_the_same_workbook_uploaded_again_joins_its_project(db):
    """Same bytes, a NEW file_id — which is exactly what a re-upload produces."""
    first = db.resolve("alvaro@example.com", [_file("f" * 32, SHA_A, "Casa Alvaro.xlsx")])
    assert first["created"] is True

    again = db.resolve("alvaro@example.com", [_file("e" * 32, SHA_A, "Casa Alvaro.xlsx")])

    assert again["created"] is False
    assert again["project"]["id"] == first["project"]["id"]
    assert len(db.list_for("alvaro@example.com")) == 1


def test_twenty_six_uploads_of_one_workbook_are_one_project_with_one_file(db):
    """The measured shape of the problem: 26 files on disk, one building.
    The project lists the workbook ONCE, pointing at the newest upload — the row
    has to name a file that is still on disk."""
    ids = [f"{i:032x}" for i in range(26)]
    for fid in ids:
        db.resolve("alvaro@example.com", [_file(fid, SHA_A, "Casa Alvaro.xlsx")])

    projects = db.list_for("alvaro@example.com")
    assert len(projects) == 1
    files = projects[0]["files"]
    assert len(files) == 1
    assert files[0]["file_id"] == ids[-1]          # the newest upload, not the first
    assert files[0]["content_sha"] == SHA_A


def test_a_project_is_named_after_its_workbook_unless_told_otherwise(db):
    unnamed = db.resolve("alvaro@example.com", [_file("f" * 32, SHA_A, "Casa Alvaro.xlsx")])
    assert unnamed["project"]["name"] == "Casa Alvaro"        # the stem, not the path
    hinted = db.resolve("alvaro@example.com", [_file("d" * 32, SHA_B, "x.xlsx")],
                        name_hint="La casa de Client")
    assert hinted["project"]["name"] == "La casa de Client"


# ── a set of workbooks is its own project ────────────────────────────────────

def test_a_pair_of_workbooks_is_a_different_project_from_either_alone(db):
    a = db.resolve("alvaro@example.com", [_file("1" * 32, SHA_A, "A.xlsx")])["project"]
    b = db.resolve("alvaro@example.com", [_file("2" * 32, SHA_B, "B.xlsx")])["project"]
    both = db.resolve("alvaro@example.com",
                      [_file("3" * 32, SHA_A, "A.xlsx"), _file("4" * 32, SHA_B, "B.xlsx")])

    assert both["created"] is True
    assert both["project"]["id"] not in (a["id"], b["id"])
    assert {f["content_sha"] for f in both["project"]["files"]} == {SHA_A, SHA_B}
    assert len(db.list_for("alvaro@example.com")) == 3


def test_the_order_of_a_set_is_not_its_identity(db):
    ab = db.resolve("alvaro@example.com",
                    [_file("1" * 32, SHA_A, "A.xlsx"), _file("2" * 32, SHA_B, "B.xlsx")])
    ba = db.resolve("alvaro@example.com",
                    [_file("2" * 32, SHA_B, "B.xlsx"), _file("1" * 32, SHA_A, "A.xlsx")])

    assert ba["created"] is False
    assert ba["project"]["id"] == ab["project"]["id"]
    assert phpp_projects.fingerprint_of([SHA_A, SHA_B]) == phpp_projects.fingerprint_of([SHA_B, SHA_A])


def test_the_same_workbook_twice_in_one_attach_is_still_one_workbook(db):
    """Two file_ids, one file. It must not become a two-workbook project."""
    one = db.resolve("alvaro@example.com", [_file("1" * 32, SHA_A, "A.xlsx")])
    twice = db.resolve("alvaro@example.com",
                       [_file("2" * 32, SHA_A, "A.xlsx"), _file("3" * 32, SHA_A, "A copy.xlsx")])
    assert twice["created"] is False
    assert twice["project"]["id"] == one["project"]["id"]
    assert len(twice["project"]["files"]) == 1


def test_a_project_needs_a_content_sha_to_be_findable_again(db):
    """A file we could not hash cannot be recognised on re-upload, so it is not a
    project — the caller must treat this as "no project", never as a failed upload."""
    with pytest.raises(ValueError):
        db.resolve("alvaro@example.com", [{"file_id": "1" * 32, "content_sha": "", "filename": "A.xlsx"}])
    with pytest.raises(ValueError):
        db.resolve("alvaro@example.com", [])
    assert db.list_for("alvaro@example.com") == []


# ── the dedup rule lives in the database, not in the lookup ──────────────────

def test_the_unique_constraint_is_what_stops_two_simultaneous_uploads(db):
    mine = db.resolve("alvaro@example.com", [_file("1" * 32, SHA_A)])["project"]
    conn = db._connect()
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO projects_phpp(id, owner, name, fingerprint, created_at, "
                     "updated_at) VALUES (?,?,?,?,?,?)",
                     ("dup", mine["owner"], "Second", mine["fingerprint"], 1.0, 1.0))
    conn.rollback()


def test_a_racing_writer_wins_and_the_loser_joins_it(db, monkeypatch):
    """Simulates the cross-process race the constraint exists for: the SELECT
    misses, so ``resolve`` tries to INSERT and the UNIQUE fires. It must re-read
    the winner and return it with ``created: False`` — never raise, never a
    second project."""
    winner = db.resolve("alvaro@example.com", [_file("1" * 32, SHA_A)])["project"]

    real_find = phpp_projects._find
    calls = {"n": 0}

    def stale_once(conn, owner, fingerprint):
        calls["n"] += 1
        if calls["n"] == 1:
            return None                      # our read happened before the winner committed
        return real_find(conn, owner, fingerprint)

    monkeypatch.setattr(phpp_projects, "_find", stale_once)
    loser = db.resolve("alvaro@example.com", [_file("2" * 32, SHA_A)])

    assert loser["created"] is False
    assert loser["project"]["id"] == winner["id"]
    assert len(db.list_for("alvaro@example.com")) == 1


# ── two owners, two platforms ────────────────────────────────────────────────

def test_two_owners_with_the_identical_workbook_get_two_projects(db):
    mine = db.resolve("alvaro@example.com", [_file("1" * 32, SHA_A, "Casa.xlsx")])
    theirs = db.resolve("other@example.com", [_file("2" * 32, SHA_A, "Casa.xlsx")])

    assert theirs["created"] is True
    assert theirs["project"]["id"] != mine["project"]["id"]
    assert [p["id"] for p in db.list_for("alvaro@example.com")] == [mine["project"]["id"]]
    assert [p["id"] for p in db.list_for("other@example.com")] == [theirs["project"]["id"]]
    assert len(db.list_for(None)) == 2          # unscoped, for internal use only


def test_another_owners_project_cannot_be_read_renamed_or_deleted(db):
    theirs = db.resolve("other@example.com", [_file("2" * 32, SHA_A, "Su casa.xlsx")])["project"]["id"]

    assert db.get(theirs, owner="alvaro@example.com") is None
    assert db.files_of(theirs, owner="alvaro@example.com") == []
    assert db.rename(theirs, "Secuestrada", owner="alvaro@example.com") is False
    assert db.delete(theirs, owner="alvaro@example.com") is False
    assert db.get(theirs, owner="other@example.com")["name"] == "Su casa"


def test_the_owner_is_normalised_so_one_person_is_one_owner(db):
    first = db.resolve("  Alvaro@Example.COM ", [_file("1" * 32, SHA_A)])
    again = db.resolve("alvaro@example.com", [_file("2" * 32, SHA_A)])
    assert again["created"] is False and again["project"]["id"] == first["project"]["id"]
    assert first["project"]["owner"] == "alvaro@example.com"
    assert identity.normalise("  Alvaro@Example.COM ") == "alvaro@example.com"


# ── conversations join a project, and survive its deletion ───────────────────

def test_a_conversation_joins_a_project_and_can_be_found_through_it(db):
    pid = db.resolve("alvaro@example.com", [_file("1" * 32, SHA_A, "Casa.xlsx")])["project"]["id"]
    joined = conversations.create("¿Cuánto calienta?", owner="alvaro@example.com", project_id=pid)
    loose = conversations.create("Sin fichero", owner="alvaro@example.com")

    assert conversations.get(joined["id"])["project_id"] == pid
    assert conversations.get(loose["id"])["project_id"] is None
    assert db.project_of_conversation(joined["id"])["id"] == pid
    assert db.project_of_conversation(loose["id"]) is None

    threads = conversations.search_conversations(owner="alvaro@example.com", project_id=pid)
    assert [c["id"] for c in threads] == [joined["id"]]
    assert len(conversations.search_conversations(owner="alvaro@example.com")) == 2
    assert db.get(pid)["conversation_count"] == 1


def test_attach_moves_an_existing_conversation_and_refuses_a_stranger(db):
    pid = db.resolve("alvaro@example.com", [_file("1" * 32, SHA_A)])["project"]["id"]
    mine = conversations.create("Mía", owner="alvaro@example.com")["id"]
    theirs = conversations.create("Suya", owner="other@example.com")["id"]

    assert db.attach_conversation(mine, pid, owner="alvaro@example.com") is True
    assert conversations.get(mine)["project_id"] == pid
    # somebody else's thread, and somebody else's project: neither attaches
    assert db.attach_conversation(theirs, pid, owner="alvaro@example.com") is False
    assert conversations.get(theirs)["project_id"] is None
    assert db.attach_conversation(mine, "nosuchproject", owner="alvaro@example.com") is False


def test_deleting_a_project_detaches_its_conversations_and_keeps_them(db):
    """The thread is the user's work; the project is only what it was about."""
    pid = db.resolve("alvaro@example.com", [_file("1" * 32, SHA_A)])["project"]["id"]
    a = conversations.create("Primera", owner="alvaro@example.com", project_id=pid)["id"]
    b = conversations.create("Segunda", owner="alvaro@example.com", project_id=pid)["id"]
    conversations.append(a, "user", "¿cuánto calienta?")

    detaching = conversations.search_conversations(owner="alvaro@example.com", project_id=pid)
    assert len(detaching) == 2                       # what the route reports as detached_conversations
    assert db.delete(pid, owner="alvaro@example.com") is True

    for cid in (a, b):
        row = conversations.get(cid)
        assert row is not None and row["project_id"] is None
    assert [m["content"] for m in conversations.messages(a)] == ["¿cuánto calienta?"]
    assert db.get(pid) is None
    assert db.files_of(pid) == []                     # project_files rode the CASCADE
    assert db.project_of_conversation(a) is None


def test_rename_touches_only_the_label(db):
    res = db.resolve("alvaro@example.com", [_file("1" * 32, SHA_A, "Casa.xlsx")])
    pid, fingerprint = res["project"]["id"], res["project"]["fingerprint"]
    assert db.rename(pid, "Casa de Alvaro", owner="alvaro@example.com") is True
    after = db.get(pid)
    assert after["name"] == "Casa de Alvaro"
    assert after["fingerprint"] == fingerprint        # renaming is not re-identifying
    # …and re-attaching the workbook joins it WITHOUT taking the name back: the
    # name is the user's, the filename is only where it started.
    rejoined = db.resolve("alvaro@example.com", [_file("2" * 32, SHA_A, "Casa.xlsx")])
    assert rejoined["project"]["id"] == pid
    assert rejoined["project"]["name"] == "Casa de Alvaro"
    assert db.rename("nosuchproject", "X") is False


# ── the upload registry carries the sha that finds the project ───────────────

def test_an_upload_records_the_sha_that_will_recognise_it_later(db):
    conversations.register_upload("1" * 32, "alvaro@example.com", "Casa.xlsx", content_sha=SHA_A)
    assert conversations.upload_content_sha("1" * 32) == SHA_A
    assert conversations.uploads_for("alvaro@example.com")[0]["content_sha"] == SHA_A
    # never registered ≠ registered without a hash
    assert conversations.upload_content_sha("9" * 32) is None
    conversations.register_upload("2" * 32, "alvaro@example.com", "Sin hash.xlsx")
    assert conversations.upload_content_sha("2" * 32) == ""


def test_a_sha_is_filled_in_but_never_overwritten(db):
    fid = "1" * 32
    conversations.register_upload(fid, "alvaro@example.com", "Casa.xlsx")
    conversations.register_upload(fid, "alvaro@example.com", "Casa.xlsx", content_sha=SHA_A)
    assert conversations.upload_content_sha(fid) == SHA_A     # blank filled in
    conversations.register_upload(fid, "attacker@evil.com", "Otra.xlsx", content_sha=SHA_B)
    assert conversations.upload_content_sha(fid) == SHA_A     # different bytes never re-point it
    assert conversations.upload_owner(fid) == "alvaro@example.com"


# ── a database from before any of this ───────────────────────────────────────

_LEGACY = """
    CREATE TABLE conversations (
        id TEXT PRIMARY KEY, title TEXT NOT NULL, created_at REAL NOT NULL,
        updated_at REAL NOT NULL, design_context TEXT);
    CREATE TABLE uploads (
        file_id TEXT PRIMARY KEY, owner TEXT NOT NULL DEFAULT '',
        filename TEXT NOT NULL DEFAULT '', created_at REAL NOT NULL);
    INSERT INTO conversations VALUES ('old1', 'Vieja', 1.0, 2.0, '{}');
    INSERT INTO uploads VALUES ('aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa', '', 'Casa.xlsx', 1.0);
"""


@pytest.fixture()
def legacy(tmp_path, monkeypatch):
    """Neither ``conversations.project_id`` nor ``uploads.content_sha`` exists, and
    ``CREATE TABLE IF NOT EXISTS`` will not add them — only the migration will."""
    path = tmp_path / "legacy.sqlite3"
    raw = sqlite3.connect(str(path))
    raw.executescript(_LEGACY)
    raw.commit()
    raw.close()
    monkeypatch.setattr(settings, "DB_PATH", str(path))
    monkeypatch.setattr(settings, "DEFAULT_OWNER", "local")
    conversations._conn = None
    phpp_projects._conn = None
    yield path
    for mod in (phpp_projects, conversations):
        if mod._conn is not None:
            mod._conn.close()
        mod._conn = None


def test_a_legacy_database_migrates_and_keeps_working(legacy):
    phpp_projects.init_db()

    conv_cols = {r[1] for r in conversations._connect().execute("PRAGMA table_info(conversations)")}
    up_cols = {r[1] for r in conversations._connect().execute("PRAGMA table_info(uploads)")}
    assert "project_id" in conv_cols and "content_sha" in up_cols

    # the row that predates all of it is intact, loose, and still readable
    old = conversations.get("old1")
    assert old["title"] == "Vieja" and old["project_id"] is None
    assert conversations.upload_content_sha("a" * 32) == ""
    assert phpp_projects.project_of_conversation("old1") is None

    # …and a project works on the same file from here on
    res = phpp_projects.resolve("local", [_file("1" * 32, SHA_A, "Casa.xlsx")])
    assert phpp_projects.attach_conversation("old1", res["project"]["id"]) is True
    assert conversations.get("old1")["project_id"] == res["project"]["id"]
    phpp_projects.init_db()                       # idempotent on the migrated shape


def test_without_the_migration_a_project_still_resolves_and_says_why_it_cannot_attach(
        legacy, caplog):
    """``phpp_projects`` tables are created by its own connect; the conversations
    column is not. Resolving a workbook must still work — losing the project layer
    is not worth losing the upload — and the attach must fail loudly, not silently."""
    phpp_projects._connect()                      # no init_db: no migration runs

    res = phpp_projects.resolve("local", [_file("1" * 32, SHA_A, "Casa.xlsx")])
    assert res["created"] is True
    assert res["project"]["conversation_count"] == 0
    assert phpp_projects.project_of_conversation("old1") is None

    with caplog.at_level("ERROR"):
        assert phpp_projects.attach_conversation("old1", res["project"]["id"]) is False
    assert any("init_db" in r.getMessage() for r in caplog.records if r.levelname == "ERROR")

    # deleting it still removes the project rather than stalling on the detach
    with caplog.at_level("ERROR"):
        assert phpp_projects.delete(res["project"]["id"]) is True
    assert phpp_projects.get(res["project"]["id"]) is None


def test_a_legacy_uploads_table_still_registers_the_owner(legacy, caplog):
    """The sha is expendable; the owner is not.

    On a database whose ``uploads`` has no ``content_sha`` — init_db never ran, or
    `_migrate_project_columns` failed and logged it — the sha-carrying INSERT is
    illegal. SQLite reports that as "table uploads has no column named content_sha",
    NOT the "no such column:" an UPDATE reports, so the first version of
    `register_upload` re-raised past its own fallback and wrote no row at all.
    An upload with no row is one `main.py` adopts for whoever asks for it
    (`registered is None` → "this file predates the registry"), which is exactly
    the cross-tenant read closed on 2026-08-23. So: row written, owner recorded,
    sha absent and said out loud.
    """
    conversations._connect()                      # no init_db: uploads stays legacy
    fid = "1" * 32

    with caplog.at_level("ERROR"):
        conversations.register_upload(fid, "alvaro@example.com", "Casa.xlsx",
                                      content_sha=SHA_A)

    assert conversations.upload_owner(fid) == "alvaro@example.com"
    assert conversations.upload_content_sha(fid) is None       # the column is not there
    assert [u["file_id"] for u in conversations.uploads_for("alvaro@example.com")] == [fid]
    assert any("content_sha" in r.getMessage() for r in caplog.records
               if r.levelname == "ERROR")

    # and a stranger still cannot claim it
    assert conversations.upload_owner(fid) != "attacker@evil.com"
