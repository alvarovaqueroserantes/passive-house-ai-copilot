"""The two engine routes nobody calls are a deployment decision (W4.13).

A HUMAN CHECKPOINT, answered on 2026-09-08.

`/report` and `/certification/generate-pack` render ISO 52016-1 ENGINE output —
a number computed from a MODEL of the building, not from the customer's own
workbook — in pass/fail and certification-pack language. Measured before asking:
neither has a test, neither has a caller anywhere in `web/src`, and the frontend
calls none of the four engine routes at all.

They are NOT deleted. They work, and `no lost features` is a rule here. What
changed is that reaching them is now something an operator turns on, rather than
a URL that happens to answer. `/calculate` keeps its tests in `test_api.py` and
`/scan-errors` shares its lineage with `audit_file`; both stay mounted.
"""
from __future__ import annotations

import importlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

from app.settings import settings

REPO = Path(__file__).resolve().parents[2]

#: Mounted whatever the flag says.
ALWAYS = ("/calculate", "/scan-errors")
#: Mounted only when the flag is on.
FLAGGED = ("/report", "/certification/generate-pack")


def _mounted(env: dict) -> set[str]:
    """The app's route paths, in a SUBPROCESS.

    `app.main` reads the flag at import time and FastAPI builds its routing table
    once, so flipping the setting in-process proves nothing — and reloading
    `app.main` inside the suite is the poisoning that `test_brain.py` already
    produced once on this branch.
    """
    script = (
        "import json, os, sys;"
        f"sys.path.insert(0, {str(REPO / 'ai-svc')!r});"
        "from app.main import app;"
        "print(json.dumps(sorted({r.path for r in app.routes})))"
    )
    out = subprocess.run([sys.executable, "-c", script], capture_output=True,
                         text=True, cwd=str(REPO / "ai-svc"),
                         env={**dict(__import__("os").environ), **env})
    assert out.returncode == 0, out.stderr[-2000:]
    return set(json.loads(out.stdout.strip().splitlines()[-1]))


def test_the_flag_is_off_by_default():
    """The DEFAULT is the decision. A flag that ships on has decided nothing."""
    assert settings.ENGINE_ROUTES is False


@pytest.mark.parametrize("path", ALWAYS)
def test_the_two_kept_routes_are_always_mounted(path):
    assert path in _mounted({"PLATFORM_ENGINE_ROUTES": "0"})


@pytest.mark.parametrize("path", FLAGGED)
def test_a_flagged_route_is_absent_by_default(path):
    assert path not in _mounted({"PLATFORM_ENGINE_ROUTES": "0"})


@pytest.mark.parametrize("path", FLAGGED)
def test_a_flagged_route_comes_back_when_the_operator_asks(path):
    """ANTI-VACUITY. A decorator that silently dropped the route in both states
    would pass the test above and delete a feature nobody agreed to delete."""
    assert path in _mounted({"PLATFORM_ENGINE_ROUTES": "1"})


def test_turning_the_flag_on_changes_nothing_else():
    """The flag is about two paths. If it moved a third, that is a feature lost
    or gained by accident."""
    off = _mounted({"PLATFORM_ENGINE_ROUTES": "0"})
    on = _mounted({"PLATFORM_ENGINE_ROUTES": "1"})
    assert on - off == set(FLAGGED), sorted(on - off)
    assert not off - on, sorted(off - on)


def test_an_absent_route_is_absent_from_the_schema_too():
    """A HANDLER THAT RAISES 404 STILL ADVERTISES ITSELF.

    The flag is a conditional decorator rather than a check inside the body, so
    with it off the path is not in the OpenAPI schema and `/docs` does not offer
    it. Nobody builds against a route that is not there.
    """
    script = (
        "import json, sys;"
        f"sys.path.insert(0, {str(REPO / 'ai-svc')!r});"
        "from app.main import app;"
        "print(json.dumps(sorted(app.openapi()['paths'])))"
    )
    import os

    out = subprocess.run([sys.executable, "-c", script], capture_output=True,
                         text=True, cwd=str(REPO / "ai-svc"),
                         env={**dict(os.environ), "PLATFORM_ENGINE_ROUTES": "0"})
    assert out.returncode == 0, out.stderr[-2000:]
    paths = set(json.loads(out.stdout.strip().splitlines()[-1]))
    for path in FLAGGED:
        assert path not in paths, f"{path} is unmounted but still in /docs"


def test_the_documentation_says_they_are_behind_a_flag():
    """`docs/api.md` is what a reader consults before calling a route. A route
    that is documented and absent is worse than one that is neither."""
    api = (REPO / "docs" / "api.md").read_text(encoding="utf-8")
    assert "PLATFORM_ENGINE_ROUTES" in api, (
        "docs/api.md still presents the engine routes as unconditionally live")
