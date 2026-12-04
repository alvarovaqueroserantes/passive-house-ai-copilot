"""Who is asking, and what they can see.

The 2026-08-23 production-readiness audit found the platform had no user
anywhere: with it behind a proxy that authenticates a whole Workspace domain,
every allowlisted person shared one conversation list and one pool of uploaded
workbooks. Worse, ``file_id`` was interpolated into a glob, so a one-character id
fetched somebody else's PHPP file and the evidence ledger cited it as the
caller's own — reproduced on 51 real uploads.

These tests pin the fix at both ends: the identity the proxy supplies, and the
scoping every read goes through.
"""
from __future__ import annotations

import pytest

from app import conversations, identity
from app.settings import settings


class _Req:
    """The one thing identity needs from a request: its headers."""

    def __init__(self, headers: dict | None = None, host: str = "10.0.0.1"):
        self.headers = {k.lower(): v for k, v in (headers or {}).items()}
        self.client = type("C", (), {"host": host})()


# ── the id must be an id ─────────────────────────────────────────────────────

@pytest.mark.parametrize("bad", [
    "*", "?" * 32, "ab*", "", None, "gone",
    "../../etc/passwd", "abc123", "A" * 32,          # upper case is not uuid4().hex
    "g" * 32,                                        # not hex
    "0" * 31, "0" * 33,
])
def test_only_a_real_upload_id_is_an_upload_id(bad):
    assert not identity.valid_upload_id(bad)


def test_a_uuid4_hex_is_accepted():
    import uuid
    assert identity.valid_upload_id(uuid.uuid4().hex)


# ── the owner comes from the proxy, and only when configured ─────────────────

def test_no_header_configured_means_single_owner_mode(monkeypatch):
    """A laptop has one user. Reading a header nobody set would invent tenants."""
    monkeypatch.setattr(settings, "OWNER_HEADER", "")
    monkeypatch.setattr(settings, "DEFAULT_OWNER", "local")
    req = _Req({"Cf-Access-Authenticated-User-Email": "attacker@evil.com"})
    assert identity.owner_of(req) == "local"


def test_the_configured_header_is_the_identity(monkeypatch):
    monkeypatch.setattr(settings, "OWNER_HEADER", "Cf-Access-Authenticated-User-Email")
    req = _Req({"Cf-Access-Authenticated-User-Email": "Alvaro@Example.COM"})
    assert identity.owner_of(req) == "alvaro@example.com"   # one spelling per person


def test_a_configured_header_that_is_absent_is_anonymous_not_default(monkeypatch):
    """'Nobody said who this is' and 'single-user laptop' must not share a bucket."""
    monkeypatch.setattr(settings, "OWNER_HEADER", "Cf-Access-Authenticated-User-Email")
    monkeypatch.setattr(settings, "DEFAULT_OWNER", "local")
    assert identity.owner_of(_Req({})) == identity.ANONYMOUS
    assert identity.is_anonymous(identity.owner_of(_Req({})))


# ── the rate limiter must see the caller, not the proxy ──────────────────────

def test_the_client_ip_counts_from_the_right_not_the_left(monkeypatch):
    """INVERTED, because the behaviour it used to pin was the defect (P6.7).

    This asserted the LEFT-most entry — "the caller as the edge saw it" — which
    is true only if the edge REPLACES the header. Caddy appends by default and
    the Caddyfile said nothing, so a caller sending their own
    ``X-Forwarded-For`` owned that entry and therefore the rate limiter's bucket.

    The chain below is the shape a forgery makes on this deployment: the caller's
    invented ``203.0.113.7``, then the address Caddy recorded, then Caddy as
    oauth2-proxy saw it. ``TRUSTED_PROXY_HOPS=1`` is that one proxy, so the
    caller is one from the right.
    """
    monkeypatch.setattr(settings, "TRUSTED_PROXY_HOPS", 1)
    req = _Req({"X-Forwarded-For": "203.0.113.7, 70.41.3.18, 150.172.238.178"})
    assert identity.client_ip(req) == "70.41.3.18"
    # …and not the value the caller supplied, which is the whole point.
    assert identity.client_ip(req) != "203.0.113.7"


def test_without_the_header_the_socket_peer_is_the_honest_answer():
    assert identity.client_ip(_Req({}, host="192.168.1.5")) == "192.168.1.5"


# ── scoping: conversations ───────────────────────────────────────────────────

@pytest.fixture()
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DB_PATH", str(tmp_path / "t.sqlite3"))
    conversations._conn = None
    conversations.init_db()
    yield conversations
    conversations._conn = None


def test_each_owner_sees_only_their_own_conversations(db):
    mine = db.create("Mi casa", owner="alvaro@example.com")
    theirs = db.create("Su casa", owner="other@example.com")

    mine_list = [c["id"] for c in db.search_conversations(owner="alvaro@example.com")]
    theirs_list = [c["id"] for c in db.search_conversations(owner="other@example.com")]
    assert mine_list == [mine["id"]]
    assert theirs_list == [theirs["id"]]
    # No owner given → no scoping, which is what every internal caller relies on.
    assert len(db.search_conversations()) == 2


def test_another_owners_conversation_cannot_be_read_renamed_or_deleted(db):
    theirs = db.create("Su casa", owner="other@example.com")["id"]

    assert db.get(theirs, owner="alvaro@example.com") is None
    assert db.rename(theirs, "Secuestrada", owner="alvaro@example.com") is False
    assert db.delete(theirs, owner="alvaro@example.com") is False
    # …and it is still intact for its actual owner.
    assert db.get(theirs, owner="other@example.com")["title"] == "Su casa"


def test_the_owner_is_normalised_on_the_way_in_and_out(db):
    cid = db.create("X", owner="  Alvaro@Example.COM ")["id"]
    assert db.get(cid, owner="alvaro@example.com") is not None
    assert db.get(cid)["owner"] == "alvaro@example.com"


# ── scoping: uploads ─────────────────────────────────────────────────────────

def test_an_upload_remembers_its_owner(db):
    db.register_upload("aa" * 16, "alvaro@example.com", "Casa.xlsx")
    assert db.upload_owner("aa" * 16) == "alvaro@example.com"
    assert db.upload_owner("bb" * 16) is None      # never registered ≠ owned by nobody


def test_re_registering_does_not_transfer_a_file(db):
    fid = "aa" * 16
    db.register_upload(fid, "alvaro@example.com", "Casa.xlsx")
    db.register_upload(fid, "attacker@evil.com", "Casa.xlsx")
    assert db.upload_owner(fid) == "alvaro@example.com"


def test_uploads_are_listed_per_owner(db):
    db.register_upload("aa" * 16, "alvaro@example.com", "Mia.xlsx")
    db.register_upload("bb" * 16, "other@example.com", "Suya.xlsx")
    assert [u["filename"] for u in db.uploads_for("alvaro@example.com")] == ["Mia.xlsx"]
    assert len(db.uploads_for(None)) == 2


def test_legacy_conversations_are_backfilled_to_the_single_owner(db, monkeypatch):
    """Rows that predate the column were all created by the one person using this;
    leaving them blank would make them invisible the moment filtering switches on."""
    conn = db._connect()
    conn.execute("INSERT INTO conversations(id,title,created_at,updated_at,owner) "
                 "VALUES ('old','Vieja',1,1,'')")
    conn.commit()
    monkeypatch.setattr(settings, "DEFAULT_OWNER", "local")
    db._migrate_owner_columns()
    assert db.get("old", owner="local") is not None


# ── over HTTP: two people, two platforms ─────────────────────────────────────

@pytest.fixture()
def api(db, tmp_path, monkeypatch):
    """A test client behind a proxy that stamps the caller's e-mail, exactly as
    oauth2-proxy does in production. The header name here is arbitrary — what is
    under test is that whatever ``OWNER_HEADER`` names is the identity."""
    from fastapi.testclient import TestClient

    from app import main

    monkeypatch.setattr(settings, "OWNER_HEADER", "Cf-Access-Authenticated-User-Email")
    monkeypatch.setattr(main, "_UPLOAD_DIR", tmp_path / "uploads")
    return TestClient(main.app)


def _as(who: str) -> dict:
    return {"Cf-Access-Authenticated-User-Email": who}


def test_two_callers_do_not_see_each_others_threads(api):
    a = api.post("/conversations", json={"title": "Casa de Alvaro"},
                 headers=_as("alvaro@example.com")).json()
    b = api.post("/conversations", json={"title": "Casa de Client"},
                 headers=_as("other@example.com")).json()

    mine = api.get("/conversations", headers=_as("alvaro@example.com")).json()
    theirs = api.get("/conversations", headers=_as("other@example.com")).json()
    assert [c["title"] for c in mine] == ["Casa de Alvaro"]
    assert [c["title"] for c in theirs] == ["Casa de Client"]

    # Reading, renaming and deleting somebody else's thread are all 404 — the
    # thread is not filtered out of a list, it does not exist for this caller.
    assert api.get(f"/conversations/{b['id']}", headers=_as("alvaro@example.com")).status_code == 404
    assert api.patch(f"/conversations/{b['id']}", json={"title": "Secuestrada"},
                     headers=_as("alvaro@example.com")).status_code == 404
    assert api.delete(f"/conversations/{b['id']}",
                      headers=_as("alvaro@example.com")).status_code == 404
    assert api.get(f"/conversations/{b['id']}", headers=_as("other@example.com")).status_code == 200
    assert api.get(f"/conversations/{a['id']}", headers=_as("alvaro@example.com")).status_code == 200


def test_a_wildcard_file_id_is_refused_over_http(api):
    """The audited defect, at the layer a user can actually reach."""
    for bad in ("*", "ab*", "?" * 32, "abc123"):
        r = api.get(f"/files/{bad}/download", headers=_as("alvaro@example.com"))
        assert r.status_code in (400, 404), (bad, r.status_code)


def test_asking_about_someone_elses_workbook_is_refused(api, tmp_path, monkeypatch):
    from app import main

    uploads = tmp_path / "uploads"
    uploads.mkdir(exist_ok=True)
    theirs = "cc" * 16
    (uploads / f"{theirs}_Su casa.xlsx").write_bytes(b"x")
    conversations.register_upload(theirs, "other@example.com", "Su casa.xlsx")

    r = api.post("/ask", json={"message": "¿cuánto calienta?", "file_id": theirs},
                 headers=_as("alvaro@example.com"))
    assert r.status_code == 404
    assert "not available to you" in r.text


# ── the trust boundary, and the one condition it rests on ────────────────────
#
# SEC-1 asked whether the header should be verified. The answer, measured rather
# than assumed: a LOCAL process that could forge it can already read
# ``data/arx.sqlite3`` (0644) and every uploaded workbook (0755) with no HTTP at
# all, so verification machinery would defend a door in the middle of an open
# field — and could not work anyway, because every request arrives from the
# proxy, so the peer address is the proxy's and is the same for an authenticated
# caller and for a local one.
#
# What the header genuinely depends on is the backend being unreachable except
# through that proxy. On a single host that means binding LOOPBACK ONLY, so that
# nothing off-machine reaches it without traversing the proxy that strips
# inbound copies. That is a binding, and a binding is one flag away from
# changing — this platform's own frontend was found listening on ``*:3001``
# while its package.json said ``-H 127.0.0.1``, because the running process
# predated the fix. So it is asserted against the socket, not asserted in prose.

class _Arrived(_Req):
    """A request that came in on a particular local address."""

    def __init__(self, server, headers: dict | None = None):
        super().__init__(headers)
        self.scope = {"server": server}


@pytest.mark.parametrize("addr,expected", [
    ("127.0.0.1", True), ("::1", True), ("127.5.6.7", True),
    ("10.0.0.5", False), ("100.101.102.103", False), ("0.0.0.0", False),
])
def test_an_ip_address_can_be_judged(addr, expected):
    assert identity.is_loopback(addr) is expected


@pytest.mark.parametrize("addr", ["testserver", "/run/arx.sock", "", None])
def test_what_cannot_be_judged_is_not_guessed(addr):
    """A UNIX-socket bind reports a path and a TestClient reports 'testserver'.
    Neither can be PROVEN routable, so neither is refused — only a demonstrably
    routable address fails. 'Cannot judge' must never be spelled 'False'."""
    assert identity.is_loopback(addr) is None


def test_a_routable_arrival_breaks_the_precondition(monkeypatch):
    monkeypatch.setattr(settings, "OWNER_HEADER", "Tailscale-User-Login")
    breach = identity.loopback_violation(_Arrived(("100.64.0.9", 8011)))
    assert breach and "not loopback" in breach and "100.64.0.9" in breach


def test_loopback_and_unjudgeable_arrivals_pass(monkeypatch):
    monkeypatch.setattr(settings, "OWNER_HEADER", "Tailscale-User-Login")
    assert identity.loopback_violation(_Arrived(("127.0.0.1", 8011))) is None
    assert identity.loopback_violation(_Arrived(("testserver", 80))) is None
    assert identity.loopback_violation(_Req({})) is None       # no scope at all


def test_single_owner_mode_has_no_header_to_protect(monkeypatch):
    """Nothing is read, so there is nothing to spoof, so a LAN-bound dev server
    must not be refused its own requests."""
    monkeypatch.setattr(settings, "OWNER_HEADER", "")
    assert identity.loopback_violation(_Arrived(("10.0.0.5", 8011))) is None


# ── the platform-wide view is a role, not a consequence of authenticating ────

def test_a_laptop_owner_is_their_own_operator(monkeypatch):
    monkeypatch.setattr(settings, "OWNER_HEADER", "")
    assert identity.header_configured() is False
    assert identity.is_admin("local") is True


def test_in_multi_user_mode_an_empty_allowlist_means_nobody(monkeypatch):
    """An operations view somebody forgot to grant should go dark, not open."""
    monkeypatch.setattr(settings, "OWNER_HEADER", "Tailscale-User-Login")
    monkeypatch.setattr(settings, "ADMIN_OWNERS", (), raising=False)
    assert identity.is_admin("alvaro@example.com") is False
    assert identity.is_admin(identity.ANONYMOUS) is False


def test_the_allowlist_is_matched_however_the_address_is_spelled(monkeypatch):
    monkeypatch.setattr(settings, "OWNER_HEADER", "Tailscale-User-Login")
    monkeypatch.setattr(settings, "ADMIN_OWNERS", ("  Alvaro@Example.COM ",),
                        raising=False)
    assert identity.is_admin("ALVARO@example.com") is True
    assert identity.is_admin("other@example.com") is False


# ── the misconfiguration that used to be silent ──────────────────────────────

def _settings_module_with(monkeypatch, **env):
    """A FRESH, isolated evaluation of app/settings.py under this environment.

    Loaded outside ``sys.modules`` on purpose: reloading the real module would
    hand this test a different singleton from the one every other module holds,
    and the damage would outlive the test.
    """
    import importlib.util

    from app import settings as real
    for k, v in env.items():
        if v is None:
            monkeypatch.delenv(k, raising=False)
        else:
            monkeypatch.setenv(k, v)
    spec = importlib.util.spec_from_file_location("_settings_probe", real.__file__)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.settings


def test_naming_a_header_turns_enforcement_on_by_itself(monkeypatch):
    """Header read, nobody enforced, is the state this module calls worse than no
    identity at all — and it used to be one forgotten variable away."""
    s = _settings_module_with(monkeypatch,
                              PLATFORM_OWNER_HEADER="Tailscale-User-Login",
                              PLATFORM_OWNER_REQUIRED=None)
    assert s.OWNER_REQUIRED is True


def test_a_laptop_still_requires_nothing(monkeypatch):
    s = _settings_module_with(monkeypatch, PLATFORM_OWNER_HEADER="", PLATFORM_OWNER_REQUIRED=None)
    assert s.OWNER_REQUIRED is False


def test_turning_enforcement_off_has_to_be_typed_out_loud(monkeypatch):
    s = _settings_module_with(monkeypatch,
                              PLATFORM_OWNER_HEADER="Tailscale-User-Login",
                              PLATFORM_OWNER_REQUIRED="false")
    assert s.OWNER_REQUIRED is False


def test_the_admin_allowlist_is_parsed_from_one_comma_separated_variable(monkeypatch):
    s = _settings_module_with(monkeypatch,
                              PLATFORM_ADMIN_OWNERS=" Alvaro@Example.com , ,user-d10b64@example.com ")
    assert s.ADMIN_OWNERS == ("alvaro@example.com", "user-d10b64@example.com")
    assert _settings_module_with(monkeypatch, PLATFORM_ADMIN_OWNERS="").ADMIN_OWNERS == ()


def test_a_container_can_state_that_its_proxy_is_enforced_by_the_network(monkeypatch):
    """A container binds 0.0.0.0 and is fronted by network policy, not by a bind
    address. That is a different — and honest — precondition, so it is a named
    setting rather than a silent exemption or a landmine that 500s every request."""
    monkeypatch.setattr(settings, "OWNER_HEADER", "Cf-Access-Authenticated-User-Email")
    monkeypatch.setattr(settings, "OWNER_HEADER_REQUIRES_LOOPBACK", False,
                        raising=False)
    assert identity.loopback_violation(_Arrived(("10.0.0.5", 8011))) is None


def test_the_loopback_requirement_is_on_unless_a_deployment_turns_it_off(monkeypatch):
    s = _settings_module_with(monkeypatch, PLATFORM_OWNER_HEADER_REQUIRES_LOOPBACK=None)
    assert s.OWNER_HEADER_REQUIRES_LOOPBACK is True
    off = _settings_module_with(monkeypatch, PLATFORM_OWNER_HEADER_REQUIRES_LOOPBACK="0")
    assert off.OWNER_HEADER_REQUIRES_LOOPBACK is False
