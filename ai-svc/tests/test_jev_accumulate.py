"""Smoke test for the replay accumulator — dry-run reconstructs state, spends nothing.

Seeds one real-shaped user turn and confirms the harness reconstructs its `turn.route`
state (intent signals from the question, has_workbook from the bound project) without
calling the provider.
"""
from __future__ import annotations

from app import conversations
from scripts import jev_accumulate as acc


def _seed_user_turn(question: str, *, project_id: str = "proj-acc") -> None:
    conn = conversations._connect()
    conn.execute(
        "INSERT INTO conversations (id, title, created_at, updated_at, owner, project_id) "
        "VALUES (?,?,?,?,?,?)", ("conv-acc", "t", 0.0, 0.0, "", project_id))
    conn.execute(
        "INSERT INTO messages (conversation_id, role, content, created_at) "
        "VALUES (?,?,?,?)", ("conv-acc", "user", question, 0.0))
    conn.commit()


def test_dry_run_reconstructs_state_without_spending(capsys):
    _seed_user_turn("How do I certify my Passivhaus and optimize heating demand?")
    assert acc.main(["--dry-run", "--limit", "10"]) == 0
    out = capsys.readouterr().out
    assert "replay-" in out
    assert "wb=True" in out                      # a bound project -> has_workbook
    assert "certification_intent" in out or "optimization" in out


def test_no_turns_is_a_clean_no_op(capsys):
    assert acc.main(["--dry-run", "--limit", "5"]) == 0
    assert "no un-replayed user turns" in capsys.readouterr().out
