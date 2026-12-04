"""Copilot memory: durable blocks + the task ledger (SQLite)."""
import importlib

import pytest


@pytest.fixture()
def mem(tmp_path, monkeypatch):
    from app import settings as s
    monkeypatch.setattr(s.settings, "DB_PATH", str(tmp_path / "m.sqlite3"))
    from app import memory as m
    importlib.reload(m)          # rebind to the patched settings
    m._conn = None
    m.init_db()
    return m


def test_blocks_upsert_get_cap_delete(mem):
    mem.upsert_block("proj1", "project", "Amsterdam studio, target <15 kWh")
    mem.upsert_block("proj1", "assumptions", "x" * 5000)     # over the cap
    blocks = mem.get_blocks("proj1")
    assert blocks["project"].startswith("Amsterdam")
    assert len(blocks["assumptions"]) == mem.BLOCK_CAP        # truncated
    # scoping: another project is isolated
    assert mem.get_blocks("proj2") == {}
    # upsert replaces
    mem.upsert_block("proj1", "project", "new value")
    assert mem.get_blocks("proj1")["project"] == "new value"
    assert mem.delete_block("proj1", "project") is True
    assert "project" not in mem.get_blocks("proj1")




