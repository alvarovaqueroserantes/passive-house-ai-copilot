"""``GET /conversations/{cid}/trace`` — the read that makes the turn log a promise
anybody can check.

``turn_events`` has been written on every turn since Wave 0 and, until this route,
read by exactly one consumer: ``/ops/turns``' millisecond breakdown, which sums the
rows and discards the trajectory. CLAUDE.md records what that costs — ``usage_json``
was written into a column declared INTEGER and read by nothing, and once it *was*
read it turned out to be filled only by a startup migration, so the endpoint was
blind to every turn since the last restart. A promise nobody can check is not a
promise, twice. So the tests that matter here are not the round-trip ones. They are:

  * a conversation that is not the caller's is **404, never 403** — and byte for
    byte the same 404 a conversation that does not exist gets, or the id space
    itself is an oracle;
  * ``owner=`` reaches ``turn_events_for``, so the belt behind the dependency is
    real: dropping the check upstream raises ``TypeError`` rather than serving a
    stranger's turns;
  * the default is **one turn** and the whole-conversation form is opt-in and
    bounded — measured on this machine at 116x the wall clock and 100x the
    payload, see ``main.TRACE_MAX_EVENTS``;
  * ``PLATFORM_TURN_EVENTS`` off is **200 and an empty list, never a 500**. An
    instrument being switched off is not an error.

Every event count below is seeded by the test that asserts on it; nothing here
reads a real database.
"""
from __future__ import annotations

import uuid
from collections import defaultdict, deque

import pytest
from fastapi.testclient import TestClient

from app import conversations, identity, main
from app.settings import settings

HEADER = "Tailscale-User-Login"
ALVARO = "alvaro@example.com"
CLIENT = "other@example.com"


def _as(who: str) -> dict:
    return {HEADER: who}


@pytest.fixture(autouse=True)
def _reset_process_state(monkeypatch):
    """Two module globals outlive a test and must not.

    ``_loopback_breach`` is sticky by design, so a test that trips it would turn
    ``/ready`` into a 503 for the rest of the session. And the in-memory rate
    limiter buckets every ``TestClient`` request under one client id, so a module
    that asks a few dozen questions can trip 90/min and start answering 429 — a
    failure that looks like a scoping bug and says nothing about scoping.
    """
    monkeypatch.setattr(main, "_loopback_breach", None, raising=False)
    monkeypatch.setattr(main, "_rl_hits", defaultdict(deque), raising=False)


@pytest.fixture()
def tailnet(monkeypatch):
    """The platform with an identity header configured: two people, one machine.

    The rootdir ``conftest.py``'s autouse ``_isolate_state`` has already repointed
    ``settings.DB_PATH`` into this test's ``tmp_path`` and nulled the cached
    connection. The assertion is the belt to that: if isolation ever silently stops
    applying, this fails loudly instead of writing ``turn_events`` rows into — and
    reading real conversations out of — the production database.
    """
    import os

    assert conversations.PRODUCTION_DB_PATH != os.path.realpath(settings.DB_PATH), (
        "the isolation fixture is not applying — this test was about to read the "
        f"production database at {settings.DB_PATH}")
    monkeypatch.setattr(settings, "OWNER_HEADER", HEADER)
    monkeypatch.setattr(settings, "OWNER_REQUIRED", True, raising=False)
    monkeypatch.setattr(settings, "ADMIN_OWNERS", (), raising=False)
    monkeypatch.setattr(settings, "TURN_EVENTS", True, raising=False)
    conversations.init_db()
    return TestClient(main.app)


def _conversation(owner: str, title: str = "T") -> str:
    return conversations.create(title, owner=owner)["id"]


def _seed(cid: str, turn: str, n: int = 3, *, t0: float = 1000.0) -> None:
    """``n`` events on one turn, seq-contiguous, starting at ``t0``."""
    for i in range(n):
        assert conversations.append_turn_event(
            conversation_id=cid, turn_id=turn, seq=i,
            type="tool/result" if i else "turn/start",
            t_start=t0 + i, t_end=t0 + i + 0.25, round=i,
            name=f"tool_{i}", ok=True, code="OK", card="recalc",
            meta={"call_id": f"{turn}-{i}", "ms": 250.0},
            refs=[f"ref_{turn}_{i}"]) != "", "the seed write was rejected"


# ── authorisation: two belts, and neither is decorative ──────────────────────

def test_a_foreign_conversation_is_404_never_403(tailnet):
    """B holds a perfectly valid identity. That is authentication, not permission."""
    cid = _conversation(ALVARO)
    _seed(cid, "t1")

    r = tailnet.get(f"/conversations/{cid}/trace", headers=_as(CLIENT))
    assert r.status_code == 404
    assert r.json() == {"detail": "conversation not found"}


def test_the_foreign_404_is_byte_identical_to_the_missing_one(tailnet):
    """"It is not yours" and "it does not exist" must be indistinguishable from
    outside, or a prober learns the id space by the shape of the refusal."""
    cid = _conversation(ALVARO)
    _seed(cid, "t1")

    foreign = tailnet.get(f"/conversations/{cid}/trace", headers=_as(CLIENT))
    missing = tailnet.get(f"/conversations/{uuid.uuid4().hex[:12]}/trace",
                          headers=_as(CLIENT))
    assert (foreign.status_code, foreign.text) == (missing.status_code, missing.text)


def test_the_owner_owns_their_own_trace(tailnet):
    cid = _conversation(ALVARO)
    _seed(cid, "t1", 3)

    r = tailnet.get(f"/conversations/{cid}/trace", headers=_as(ALVARO))
    assert r.status_code == 200
    assert [e["seq"] for e in r.json()["events"]] == [0, 1, 2]


def test_an_anonymous_caller_is_refused_by_the_gate(tailnet):
    """No exemption is asked for, so ``OwnerGate``'s deny-by-default covers the
    route without anyone remembering to cover it. The membership assertion is the
    point: the gate is a frozenset of two, and this test fails the day somebody
    "temporarily" adds a third."""
    cid = _conversation(ALVARO)
    _seed(cid, "t1")

    assert "/conversations/{cid}/trace" not in main._OWNER_EXEMPT
    assert main._OWNER_EXEMPT == frozenset({"/health", "/ready"})

    r = tailnet.get(f"/conversations/{cid}/trace")          # no identity header
    assert r.status_code == 401


def test_the_owner_reaches_turn_events_for(tailnet, monkeypatch):
    """The second belt, asserted rather than assumed.

    The dependency above already answered "is it yours". This proves the reader is
    ALSO scoped, so the day a refactor drops the dependency the route raises
    ``TypeError`` instead of serving somebody else's turns — which is exactly the
    failure that let a reviewer read a stranger's client name and address off six
    routes that called a path helper with the owner argument omitted.
    """
    cid = _conversation(ALVARO)
    _seed(cid, "t1")
    seen: list = []

    def spy(conversation_id, *, owner, turn_id=None):
        seen.append({"cid": conversation_id, "owner": owner, "turn_id": turn_id})
        return []

    monkeypatch.setattr(conversations, "turn_events_for", spy)
    r = tailnet.get(f"/conversations/{cid}/trace", headers=_as(ALVARO))

    assert r.status_code == 200
    assert len(seen) == 1
    assert seen[0]["cid"] == cid
    assert identity.normalise(seen[0]["owner"]) == identity.normalise(ALVARO)
    assert seen[0]["turn_id"] == "t1"          # …and it asked for ONE turn


def test_turn_events_for_refuses_a_positional_owner(tailnet):
    """The belt only holds because ``owner`` is keyword-ONLY. If that ever relaxes,
    a caller that forgot it gets somebody's rows instead of a ``TypeError``."""
    cid = _conversation(ALVARO)
    with pytest.raises(TypeError):
        conversations.turn_events_for(cid, ALVARO)         # noqa: — the point


# ── the default is one turn (frozen contract 3) ──────────────────────────────

def test_the_default_is_the_latest_turn_only(tailnet):
    cid = _conversation(ALVARO)
    _seed(cid, "t1", 3, t0=1000.0)
    _seed(cid, "t2", 4, t0=2000.0)

    body = tailnet.get(f"/conversations/{cid}/trace", headers=_as(ALVARO)).json()
    assert body["scope"] == "turn"
    assert body["turn_id"] == "t2"
    assert body["turns"] == 1
    assert {e["turn_id"] for e in body["events"]} == {"t2"}
    assert len(body["events"]) == 4


def test_latest_means_started_last_not_sorted_last(tailnet):
    """A turn id is a uuid: lexicographic order is not chronological order, and
    ``turn_events_for`` orders turns by ``MIN(t_start)`` for exactly that reason.
    The default must resolve to the same turn a whole read would have ended with,
    so the two forms of the route cannot disagree about which turn is newest."""
    cid = _conversation(ALVARO)
    _seed(cid, "zzz-older", 2, t0=1000.0)
    _seed(cid, "aaa-newer", 2, t0=2000.0)

    default = tailnet.get(f"/conversations/{cid}/trace", headers=_as(ALVARO)).json()
    whole = tailnet.get(f"/conversations/{cid}/trace?whole=true",
                        headers=_as(ALVARO)).json()

    assert default["turn_id"] == "aaa-newer"
    assert whole["events"][-1]["turn_id"] == default["turn_id"]


def test_the_whole_conversation_is_opt_in(tailnet):
    cid = _conversation(ALVARO)
    _seed(cid, "t1", 3, t0=1000.0)
    _seed(cid, "t2", 4, t0=2000.0)

    body = tailnet.get(f"/conversations/{cid}/trace?whole=true",
                       headers=_as(ALVARO)).json()
    assert body["scope"] == "conversation"
    assert body["turn_id"] is None
    assert body["turns"] == 2
    assert body["truncated"] is False
    assert [e["turn_id"] for e in body["events"]] == ["t1"] * 3 + ["t2"] * 4


def test_a_named_turn_wins_over_whole_and_says_so(tailnet):
    cid = _conversation(ALVARO)
    _seed(cid, "t1", 3, t0=1000.0)
    _seed(cid, "t2", 4, t0=2000.0)

    body = tailnet.get(f"/conversations/{cid}/trace?whole=true&turn_id=t1",
                       headers=_as(ALVARO)).json()
    assert body["scope"] == "turn"              # reported, not silently applied
    assert body["turn_id"] == "t1"
    assert {e["turn_id"] for e in body["events"]} == {"t1"}


def test_a_named_turn_with_no_rows_is_200_and_empty_not_404(tailnet):
    """Retention deletes old turns by design. A 404 here would also hand a prober a
    membership oracle for the turn-id space — the thing the 404-not-403 rule above
    exists to deny."""
    cid = _conversation(ALVARO)
    _seed(cid, "t1", 3)

    r = tailnet.get(f"/conversations/{cid}/trace?turn_id=pruned-long-ago",
                    headers=_as(ALVARO))
    assert r.status_code == 200
    assert r.json()["events"] == []
    assert r.json()["turn_id"] == "pruned-long-ago"
    assert r.json()["turns"] == 0


def test_a_conversation_with_no_turns_is_200_and_empty(tailnet):
    cid = _conversation(ALVARO)
    r = tailnet.get(f"/conversations/{cid}/trace", headers=_as(ALVARO))
    assert r.status_code == 200
    assert r.json()["events"] == []
    assert r.json()["turn_id"] is None


# ── the envelope, and the bound on the opt-in form ───────────────────────────

def test_the_response_is_an_envelope_never_a_bare_list(tailnet):
    """``{"events": [...]}`` so that ``truncated`` — and a ``next`` cursor, the day
    one is needed — have somewhere to live that does not break every client."""
    cid = _conversation(ALVARO)
    _seed(cid, "t1", 2)

    body = tailnet.get(f"/conversations/{cid}/trace", headers=_as(ALVARO)).json()
    assert isinstance(body, dict)
    assert set(body) == {"conversation_id", "scope", "turn_id", "turns",
                         "truncated", "enabled", "events"}
    assert body["conversation_id"] == cid


def test_the_whole_form_is_bounded_and_cuts_only_at_a_turn_boundary(tailnet,
                                                                    monkeypatch):
    """A trace cut mid-turn reads exactly like a turn that stopped there. So the
    bound drops whole turns, oldest first, and says it did."""
    cid = _conversation(ALVARO)
    _seed(cid, "t1", 4, t0=1000.0)
    _seed(cid, "t2", 4, t0=2000.0)
    _seed(cid, "t3", 4, t0=3000.0)
    monkeypatch.setattr(main, "TRACE_MAX_EVENTS", 9)     # 2 whole turns, not 2.25

    body = tailnet.get(f"/conversations/{cid}/trace?whole=true",
                       headers=_as(ALVARO)).json()
    assert body["truncated"] is True
    assert body["turns"] == 2
    assert [e["turn_id"] for e in body["events"]] == ["t2"] * 4 + ["t3"] * 4
    # every turn present is present WHOLE — 4 of 4, never 3 of 4
    assert len(body["events"]) == 8


def test_the_newest_turn_is_kept_whole_even_when_it_alone_overruns(tailnet,
                                                                  monkeypatch):
    """Returning 2 of a 5-event turn would describe a turn that never happened."""
    cid = _conversation(ALVARO)
    _seed(cid, "t1", 3, t0=1000.0)
    _seed(cid, "t2", 5, t0=2000.0)
    monkeypatch.setattr(main, "TRACE_MAX_EVENTS", 2)

    body = tailnet.get(f"/conversations/{cid}/trace?whole=true",
                       headers=_as(ALVARO)).json()
    assert body["turns"] == 1
    assert body["truncated"] is True
    assert [e["turn_id"] for e in body["events"]] == ["t2"] * 5


def test_the_wire_carries_the_fields_the_panel_reads(tailnet):
    """The trajectory, not just the count: round, name, code, ok, the timestamps and
    the writer's own ``ms``. These already went onto the NDJSON stream and onto
    disk; this asserts the read gives them back rather than a summary of them."""
    cid = _conversation(ALVARO)
    conversations.append_turn_event(
        conversation_id=cid, turn_id="t1", seq=0, type="tool/result",
        t_start=10.0, t_end=12.5, round=3, name="evaluate_change", ok=True,
        code="OK", card="heating 80.99 kWh/(m2a)",
        meta={"ms": 2500, "call_id": "c0"}, refs=["ref_1", "ref_2"])

    e = tailnet.get(f"/conversations/{cid}/trace",
                    headers=_as(ALVARO)).json()["events"][0]
    assert (e["round"], e["name"], e["ok"], e["code"]) == (3, "evaluate_change",
                                                           True, "OK")
    assert (e["t_start"], e["t_end"]) == (10.0, 12.5)
    assert e["card"] == "heating 80.99 kWh/(m2a)"
    assert e["meta"] == {"ms": 2500, "call_id": "c0"}
    assert e["refs"] == ["ref_1", "ref_2"]


# ── the flag: an instrument being off is not an error ────────────────────────

def test_the_flag_off_is_200_and_an_empty_list(tailnet, monkeypatch):
    cid = _conversation(ALVARO)
    monkeypatch.setattr(settings, "TURN_EVENTS", False)

    r = tailnet.get(f"/conversations/{cid}/trace", headers=_as(ALVARO))
    assert r.status_code == 200
    assert r.json()["events"] == []
    assert r.json()["enabled"] is False


def test_the_flag_off_is_200_even_with_rows_already_on_disk(tailnet, monkeypatch):
    """The rows survive the flag going off — ``turn_events_for`` still reads them,
    deliberately. What the route must not do is 500, and what it must not do
    either is report ``enabled: true`` while the log is switched off."""
    cid = _conversation(ALVARO)
    _seed(cid, "t1", 3)
    assert len(conversations.turn_events_for(cid, owner=ALVARO)) == 3

    monkeypatch.setattr(settings, "TURN_EVENTS", False)
    r = tailnet.get(f"/conversations/{cid}/trace?whole=true", headers=_as(ALVARO))
    assert r.status_code == 200
    assert r.json() == {"conversation_id": cid, "scope": "turn", "turn_id": None,
                        "turns": 0, "truncated": False, "enabled": False,
                        "events": []}


def test_the_flag_off_still_refuses_a_foreign_conversation(tailnet, monkeypatch):
    """The short-circuit must sit BEHIND the ownership check, not in front of it:
    a 200 for a stranger's conversation id is a membership oracle even when the
    body is empty."""
    cid = _conversation(ALVARO)
    monkeypatch.setattr(settings, "TURN_EVENTS", False)

    r = tailnet.get(f"/conversations/{cid}/trace", headers=_as(CLIENT))
    assert r.status_code == 404


# ── the single-owner laptop, where there is no header at all ─────────────────

def test_the_laptop_serves_its_only_owner(monkeypatch):
    """No header configured means one owner and no refusals — the mode this repo
    is developed in. The route must not require an identity that does not exist."""
    monkeypatch.setattr(settings, "OWNER_HEADER", "")
    monkeypatch.setattr(settings, "DEFAULT_OWNER", "local")
    monkeypatch.setattr(settings, "TURN_EVENTS", True, raising=False)
    conversations.init_db()
    client = TestClient(main.app)

    cid = _conversation("local")
    _seed(cid, "t1", 2)

    r = client.get(f"/conversations/{cid}/trace")
    assert r.status_code == 200
    assert len(r.json()["events"]) == 2
