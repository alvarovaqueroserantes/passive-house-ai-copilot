"""API-level tests — input validation, error handling, and the compute endpoints."""
import pytest
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def _valid_building():
    return {
        "treated_floor_area": 100, "n50": 0.6, "net_volume": 250, "hrv_effective": 0.8,
        "opaque_components": [
            {"name": "Walls", "area": 150, "u_value": 0.13},
            {"name": "Roof", "area": 100, "u_value": 0.11},
            {"name": "Floor", "area": 100, "u_value": 0.14, "boundary": "ground"},
        ],
        "windows": [{"name": "S", "area": 20, "u_installed": 0.85, "g_value": 0.5,
                     "frame_fraction": 0.3, "orientation": "south", "shading_factor": 0.9}],
        "thermal_bridges": [{"name": "J", "psi": 0.01, "length": 60}],
    }


def _uid():
    # pick any real climate uid from the health-warmed store
    from app import data
    return data.get_store().climate[0]["uid"]


def test_health_ok():
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_health_reports_web_search_configuration_without_credentials():
    web = client.get("/health").json()["web_search"]
    assert set(web) == {"enabled", "provider", "configured"}
    assert isinstance(web["enabled"], bool)
    assert isinstance(web["configured"], bool)


def test_status_reports_web_search_capability_without_credentials():
    body = client.get("/status").json()
    assert set(body["web_search"]) == {"enabled", "provider", "configured"}
    assert isinstance(body["web_search"]["enabled"], bool)
    assert isinstance(body["web_search"]["configured"], bool)


def test_explicit_supplier_request_enables_configured_web_search(monkeypatch):
    from app import main

    monkeypatch.setattr(main.web_search, "configured_provider", lambda: object())
    assert main._effective_web_mode(
        "Find suppliers online for the best roof insulation", None) == "search"


def test_explicit_supplier_request_overrides_an_off_ui_level_when_configured(monkeypatch):
    from app import main

    monkeypatch.setattr(main.web_search, "configured_provider", lambda: object())
    assert main._effective_web_mode(
        "Search in the internet for window manufacturers", "off") == "search"


@pytest.mark.parametrize("message", [
    "find the material of the wall",
    "encuentra el material de la pared",
])
def test_a_workbook_question_does_not_get_promoted_into_web_mode(monkeypatch,
                                                                 message):
    """THE HARM the supplier-precedence bug did, at the layer that does it.

    ``brain.classify_turn_intent``'s ``supplier_research`` was
    ``A or B and C`` — grouped ``A or (B and C)`` by Python, unparenthesised and
    unchecked — over a noun list containing ``material``. "find the material of
    the wall" is a question about the uploaded workbook, and it set
    ``web_requested``; this function then turned a turn the reader left at "off"
    into a web search, with a configured provider and a bill.
    """
    from app import main

    monkeypatch.setattr(main.web_search, "configured_provider", lambda: object())

    assert main._effective_web_mode(message, "off") == "off", (
        "a pure workbook question was promoted into web mode")
    assert main._effective_web_mode(message, None) == "off"


def test_calculate_returns_per_and_certification():
    r = client.post("/calculate", json={"building": _valid_building(), "climate_uid": _uid()})
    assert r.status_code == 200
    body = r.json()
    assert "primary_energy" in body
    assert "per_class" in body["certification"]
    assert "passive_house" in body["certification"]


def test_negative_u_value_rejected():
    b = _valid_building()
    b["opaque_components"][0]["u_value"] = -1
    r = client.post("/calculate", json={"building": b, "climate_uid": _uid()})
    assert r.status_code == 422


def test_bad_orientation_rejected():
    b = _valid_building()
    b["windows"][0]["orientation"] = "sideways"
    r = client.post("/calculate", json={"building": b, "climate_uid": _uid()})
    assert r.status_code == 422


def test_unknown_climate_404():
    r = client.post("/calculate", json={"building": _valid_building(), "climate_uid": "ZZ:9999"})
    assert r.status_code == 404


def test_inspection_endpoints_reject_unknown_file():
    # The briefing and cell views are grounded in an uploaded workbook and have no
    # meaning without one, so an unknown id must 404 rather than return an empty shell.
    assert client.get("/files/__no_such_file__/briefing").status_code == 404
    assert client.get("/files/__no_such_file__/cell?coordinate=Verification!I36").status_code == 404


def test_cell_inspection_requires_a_coordinate():
    assert client.get("/files/__no_such_file__/cell").status_code == 422


def test_buildings_search_and_detail():
    r = client.get("/buildings/search?limit=5&sort=heating_demand_kwh_m2a")
    assert r.status_code == 200
    body = r.json()
    assert body["total"] > 0 and 0 < len(body["buildings"]) <= 5
    bid = body["buildings"][0]["id"]
    d = client.get(f"/buildings/{bid}")
    assert d.status_code == 200 and str(d.json().get("id")) == bid
    # the {id} route must not shadow the literal /buildings/* routes
    assert client.get("/buildings/stats").status_code == 200
    assert client.get("/buildings/__no_such_id__").status_code == 404


# ── no request leaves a transaction open (R2.12, 2026-09-07) ───────────────────
#
# The stores keep ONE connection per module for the life of the process, shared by
# every request. A route that opens a transaction and returns without committing or
# rolling back does not fail: it leaves the shared handle in a transaction, and the
# NEXT request's writes join it. In WAL that also pins the write lock, so a second
# writer waits out `busy_timeout` and then errors — a failure that appears on a
# request which did nothing wrong, minutes after the one that caused it.
#
# It is also what makes `PRAGMA optimize` (R2.12) safe to schedule: `sqlite_store.
# optimize` declines inside a transaction, so a leaked one would silently turn the
# six-hourly maintenance into a no-op.

def _stores_in_a_transaction() -> list[str]:
    from app import conversations, memory, phpp_graph_store, phpp_projects

    out = []
    for name, mod in (("conversations", conversations), ("memory", memory),
                      ("phpp_projects", phpp_projects),
                      ("phpp_graph_store", phpp_graph_store)):
        try:
            conn = mod._connect()
        except Exception:          # a store this deployment does not open
            continue
        if conn.in_transaction:
            out.append(name)
    return out


@pytest.mark.parametrize("method,path,body", [
    ("GET", "/health", None),
    ("GET", "/ready", None),
    ("GET", "/conversations", None),
    ("POST", "/conversations", {"title": "transaction probe"}),
    ("GET", "/climate", None),
    ("GET", "/components", None),
])
def test_no_route_leaves_a_shared_connection_inside_a_transaction(method, path, body):
    assert not _stores_in_a_transaction(), (
        "a store was already in a transaction BEFORE this request — an earlier test "
        "leaked it, and this assertion would otherwise blame the wrong route")
    r = client.request(method, path, json=body)
    # 500 SPECIFICALLY, not "anything over 499". `/ready` answers 503 BY DESIGN when a
    # lane is down, and CI has no LibreOffice — so the first version of this line
    # failed in GitHub Actions on a readiness probe that was working exactly as
    # specified, while passing here where soffice is installed. A 503 is a route that
    # returned; the invariant below applies to it just the same. A 500 is an exception
    # that escaped, which is worth failing on for its own sake.
    assert r.status_code != 500, f"{method} {path} -> 500: {r.text[:200]}"
    left_open = _stores_in_a_transaction()
    assert not left_open, (
        f"{method} {path} returned with {left_open} still inside a transaction. The "
        "connection is shared by every later request, so the next writer joins this "
        "transaction and the WAL write lock is held until something commits.")
