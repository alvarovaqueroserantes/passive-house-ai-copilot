"""Project store — CRUD + partial update (SQLite)."""
import importlib

import pytest


@pytest.fixture()
def store(tmp_path, monkeypatch):
    from app import settings as s
    monkeypatch.setattr(s.settings, "DB_PATH", str(tmp_path / "p.sqlite3"))
    from app import projects as pj
    importlib.reload(pj)
    pj._conn = None
    pj.init_db()
    return pj


def test_create_get_list(store):
    p = store.create("Villa A", {"n50": 0.6}, "ES:0001c")
    assert store.exists(p["id"])
    got = store.get(p["id"])
    assert got["building"]["n50"] == 0.6 and got["climate_uid"] == "ES:0001c"
    listed = store.list_all()
    assert listed[0]["id"] == p["id"] and "building" not in listed[0]  # list view omits payload


def test_partial_update(store):
    p = store.create("X", {"n50": 0.6}, "NL:1")
    assert store.update(p["id"], building={"n50": 0.3}) is True
    assert store.get(p["id"])["building"]["n50"] == 0.3
    assert store.update(p["id"], name="Renamed") is True
    assert store.get(p["id"])["name"] == "Renamed"
    assert store.get(p["id"])["climate_uid"] == "NL:1"  # untouched


def test_delete_and_missing(store):
    p = store.create("Y", {}, None)
    assert store.delete(p["id"]) is True
    assert store.exists(p["id"]) is False
    assert store.update("nope", name="z") is False
    assert store.get("nope") is None
