"""The data moat has a ceiling, and the bucket is not the caller's to choose (P6.7).

TWO DEFECTS, and the second is what made the first worth fixing.

**No limiter at all.** Twenty routes served the BODYE component, climate and
certified-building datasets with nothing counting them. The comment above
``main._OWNER_EXEMPT`` said otherwise — "requiring identity buys per-user rate
limiting on the data moat for free" — and identity says WHO is calling, it does
not COUNT. Measured 2026-09-09 with ``TestClient`` at ``RATE_LIMIT_PER_MIN=90``:

    GET /components x120  ->  {200: 120}
    GET /status     x120  ->  {200: 90, 429: 30}

**A bucket the caller picks.** ``identity.client_ip`` returned the LEFT-most
``X-Forwarded-For`` entry. That is right only if the edge REPLACES the header;
Caddy appends and the Caddyfile said nothing, so a caller sending
``X-Forwarded-For: 9.9.9.9`` arrived as ``9.9.9.9, <real>`` and owned the entry
the limiter bucketed by. A fresh fake per request is a fresh bucket per request,
and a limit that never counts past one is not a limit.

Both halves are fixed and both are tested here: the app counts from the RIGHT,
which a caller cannot append to, and the Caddyfile replaces the header at the
edge so a forged value never enters the chain at all.

WHAT THIS FILE CANNOT PROVE. The Caddy half is asserted as configuration, not as
behaviour — there is no production edge in this suite. Its effect is stated in
the Caddyfile and the app half is deliberately safe without it.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import identity, main
from app.settings import settings


#: Every route that serves reference data. Written out rather than derived from
#: the app, because a list read off the thing under test agrees with it by
#: construction: a route that quietly lost its limiter would still be "in the
#: list" if the list were the routes that carry one.
REFERENCE_ROUTES = [
    ("/data/freshness", {}), ("/data/quality", {}),
    ("/components/categories", {}), ("/components", {"limit": 1}),
    ("/climate", {"limit": 1}), ("/climate/points", {}), ("/climate/coverage", {}),
    ("/buildings/stats", {}), ("/buildings/by_country", {}),
    ("/buildings/histogram", {"field": "heating_demand"}),
    ("/buildings/by_construction", {}), ("/buildings/search", {"limit": 1}),
    ("/rainwater", {}), ("/defaults/design", {}), ("/export/templates", {}),
]


@pytest.fixture
def client(monkeypatch):
    """A fresh in-memory bucket per test, and a small ceiling so a test is fast."""
    monkeypatch.setattr(main, "_RL_MAX", 5)
    main._rl_hits.clear()
    # Redis short-circuits `rate_limit` when it is available; these tests are
    # about the rule, not about which store holds the counter.
    monkeypatch.setattr("app.db.redis_available", lambda: False)
    yield TestClient(main.app)
    main._rl_hits.clear()


def _hammer(client, path, params, n, xff=None):
    """`n` GETs, returning the status counts."""
    headers = {"X-Forwarded-For": xff} if xff else {}
    codes: dict[int, int] = {}
    for _ in range(n):
        r = client.get(path, params=params, headers=headers)
        codes[r.status_code] = codes.get(r.status_code, 0) + 1
    return codes


@pytest.mark.parametrize("path,params", REFERENCE_ROUTES)
def test_every_reference_route_stops_answering(client, path, params, monkeypatch):
    """One over the ceiling is a 429, on all fifteen.

    Parameterised per route rather than asserted in a loop: a decorator missed on
    one route names that route in the failure, which is the difference between a
    red test and a red test somebody can act on.
    """
    # `/climate/coverage` computes nearest-neighbour distance with an O(n²)
    # scan over every BODYE station. Keep this test about the limiter contract,
    # not the size of the checked-in climate dataset: eight real-sized calls
    # took 98 s, longer than the limiter's 60 s window, so the last requests
    # correctly arrived after the earlier hits had expired.
    if path == "/climate/coverage":
        monkeypatch.setattr(
            main.data,
            "get_store",
            lambda: SimpleNamespace(climate=[], _epw_index=[], _geo=[]),
        )
    codes = _hammer(client, path, params, main._RL_MAX + 3)
    assert codes.get(429, 0) >= 3, f"{path} answered {codes} — no ceiling"


def test_redis_denial_is_not_swallowed_as_a_fallback_error(client, monkeypatch):
    """A real rate-limit refusal must stay 429 instead of reaching memory fallback."""
    monkeypatch.setattr("app.db.redis_available", lambda: True)
    monkeypatch.setattr("app.db.rate_limit_check", lambda _ip, _maximum: False)

    response = client.get("/components", params={"limit": 1})

    assert response.status_code == 429


def test_the_probes_stay_unlimited(client):
    """`/health` and `/ready` are the two `_OWNER_EXEMPT` routes, curled by a
    monitor outside the box on a fixed schedule. A limiter there turns a flapping
    monitor into the alert, which is the failure mode the whole ops phase exists
    to remove."""
    for path in ("/health", "/ready"):
        codes = _hammer(client, path, {}, main._RL_MAX + 10)
        assert 429 not in codes, f"{path} was rate limited: {codes}"


def test_the_reference_bundle_is_the_limiter_and_not_the_api_key():
    """`_REFERENCE_DATA`, not `_GUARDED`.

    `_GUARDED` also carries `require_api_key`; adding it here would change what
    these routes REFUSE rather than how often they answer, and their auth
    contract is not this unit's to move.
    """
    names = {getattr(d.dependency, "__name__", "") for d in main._REFERENCE_DATA}
    assert names == {"rate_limit"}


# ── the bucket the caller cannot choose ──────────────────────────────────────

class _Req:
    def __init__(self, xff: str | None, peer: str = "172.18.0.4"):
        self.headers = {"x-forwarded-for": xff} if xff else {}
        self.client = type("C", (), {"host": peer})()


def test_a_forged_prefix_does_not_change_the_bucket(monkeypatch):
    """THE DEFECT, stated as the attack. `9.9.9.9` is what the caller sent; the
    entry after it is what Caddy recorded. One hop (oauth2-proxy) appended its
    own view of Caddy after that."""
    monkeypatch.setattr(settings, "TRUSTED_PROXY_HOPS", 1)
    real = identity.client_ip(_Req("203.0.113.7, 172.18.0.4"))
    forged = identity.client_ip(_Req("9.9.9.9, 203.0.113.7, 172.18.0.4"))
    assert real == "203.0.113.7"
    assert forged == real, "a prepended entry moved the bucket"


def test_two_different_forgeries_share_one_bucket(monkeypatch):
    """The consequence, rather than the mechanism: the limit only works if every
    request from one caller counts into the same bucket."""
    monkeypatch.setattr(settings, "TRUSTED_PROXY_HOPS", 1)
    seen = {identity.client_ip(_Req(f"{n}.{n}.{n}.{n}, 203.0.113.7, 172.18.0.4"))
            for n in range(1, 20)}
    assert seen == {"203.0.113.7"}


def test_the_left_most_entry_would_have_been_the_forgery(monkeypatch):
    """ANTI-VACUITY, and it is the whole reason this file exists. The two tests
    above pass trivially against a function that returns a constant. This one
    shows the fixture really does carry an attacker-controlled left-most value —
    the thing the previous implementation returned."""
    chain = "9.9.9.9, 203.0.113.7, 172.18.0.4"
    assert chain.split(",")[0].strip() == "9.9.9.9"
    monkeypatch.setattr(settings, "TRUSTED_PROXY_HOPS", 1)
    assert identity.client_ip(_Req(chain)) != "9.9.9.9"


def test_a_chain_shorter_than_the_topology_falls_back_to_the_peer(monkeypatch):
    """A short chain means the request did not come the way this deployment says
    it does. Picking the nearest entry there is picking the caller's own value
    again, so the socket peer — which no caller can set — is the honest answer."""
    monkeypatch.setattr(settings, "TRUSTED_PROXY_HOPS", 1)
    assert identity.client_ip(_Req("9.9.9.9", peer="10.1.2.3")) == "10.1.2.3"


def test_no_header_is_still_the_socket_peer(monkeypatch):
    monkeypatch.setattr(settings, "TRUSTED_PROXY_HOPS", 1)
    assert identity.client_ip(_Req(None, peer="10.1.2.3")) == "10.1.2.3"


def test_zero_hops_reads_the_right_most_entry(monkeypatch):
    """A deployment with the app directly behind the recording edge."""
    monkeypatch.setattr(settings, "TRUSTED_PROXY_HOPS", 0)
    assert identity.client_ip(_Req("9.9.9.9, 203.0.113.7")) == "203.0.113.7"


def test_the_edge_replaces_the_header_rather_than_appending_to_it():
    """The other half, asserted as CONFIGURATION because there is no edge here.

    `reverse_proxy` appends by default. `header_up X-Forwarded-For {remote_host}`
    replaces it with the socket peer Caddy accepted, so a forged value never
    enters the chain — not the bucket, and not the access log either.
    """
    from pathlib import Path
    caddyfile = Path(__file__).resolve().parents[2] / "infra" / "Caddyfile"
    text = caddyfile.read_text(encoding="utf-8")
    # Both stacks: the production site and its dev mirror, which the file's own
    # header says is deliberately duplicated rather than shared.
    assert text.count("header_up X-Forwarded-For {remote_host}") == 2, text.count(
        "header_up X-Forwarded-For")
