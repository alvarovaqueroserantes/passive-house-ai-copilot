"""The production-database tripwire, tested in BOTH directions.

Direction 1 — a test or a probe must be refused. ``tests/conftest.py`` repoints
every writable path at a tmp directory, but a conftest only protects what pytest
loads a conftest for: on 2026-08-24 a reviewer ran a scratch pytest module from
outside ``ai-svc/`` and put 2 rows into ``uploads``, 2 into ``conversations`` and
one into ``projects`` in the LIVE ``data/arx.sqlite3``. Nothing noticed.

Direction 2 — and this is the half that matters more, because a guard that
blocks the real server is worse than the bug it prevents — a normal uvicorn
process must open that same file without complaint. That direction is tested in
a SUBPROCESS with the test signals scrubbed from the environment, because inside
pytest they cannot be scrubbed from ``sys.modules``.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from app import conversations

AI_SVC = str(Path(conversations.__file__).resolve().parents[1])
PROD = conversations.PRODUCTION_DB_PATH


# ── direction 1: a test or a probe is refused ───────────────────────────────────

class TestRefusesInATestProcess:
    def test_the_production_path_is_the_one_the_server_uses(self):
        """Not a literal in this file: the same expression settings.DB_PATH
        defaults to. If that default moves, this guard moves with it."""
        from app.settings import REPO_DIR
        assert PROD == os.path.realpath(str(REPO_DIR / "data" / "arx.sqlite3"))

    def test_guard_refuses_the_production_database(self):
        with pytest.raises(RuntimeError) as exc:
            conversations.guard_production_db(PROD)
        msg = str(exc.value)
        assert PROD in msg                      # says WHICH file
        assert "PLATFORM_DB_PATH" in msg             # says how to fix it
        assert "PLATFORM_ALLOW_PRODUCTION_DB" in msg  # says how to override it

    def test_signal_names_itself(self):
        assert conversations.production_db_probe_signal() is not None

    def test_connect_refuses_before_it_opens_anything(self, monkeypatch, tmp_path):
        """The refusal happens before sqlite3.connect and before the parent
        mkdir — a refusal that has already created a WAL file is not a refusal."""
        fake = tmp_path / "nested" / "arx.sqlite3"
        monkeypatch.setattr(conversations, "PRODUCTION_DB_PATH",
                            os.path.realpath(str(fake)))
        from app.settings import settings
        monkeypatch.setattr(settings, "DB_PATH", str(fake))
        monkeypatch.setattr(conversations, "_conn", None, raising=False)
        with pytest.raises(RuntimeError):
            conversations._connect()
        assert not fake.parent.exists()
        assert conversations._conn is None

    def test_a_scratch_database_is_not_refused(self, tmp_path):
        conversations.guard_production_db(str(tmp_path / "arx.sqlite3"))

    def test_symlinks_and_dots_do_not_get_past_it(self, tmp_path):
        """``data/../data/arx.sqlite3`` is the same file."""
        sneaky = str(Path(PROD).parent / ".." / "data" / "arx.sqlite3")
        with pytest.raises(RuntimeError):
            conversations.guard_production_db(sneaky)

    def test_the_escape_hatch_has_to_be_typed_out_loud(self, monkeypatch):
        monkeypatch.setenv("PLATFORM_ALLOW_PRODUCTION_DB", "1")
        conversations.guard_production_db(PROD)   # does not raise


# ── direction 2: the real server is NOT refused ─────────────────────────────────

_SERVER_PROBE = """
import os, sys
sys.path.insert(0, %r)
from app import conversations
assert "pytest" not in sys.modules, "probe imported pytest"
assert "starlette.testclient" not in sys.modules
assert conversations.production_db_probe_signal() is None, \\
    conversations.production_db_probe_signal()
conversations.guard_production_db(conversations.PRODUCTION_DB_PATH)
print("SERVER-OK")
""" % AI_SVC

_ROUNDTRIP_PROBE = """
import os, sys
sys.path.insert(0, %r)
from app import conversations
row = conversations.create("guard roundtrip")
assert conversations.get(row["id"])["title"] == "guard roundtrip"
print("ROUNDTRIP-OK", conversations.settings.DB_PATH)
"""


def _server_env(**extra: str) -> dict:
    """os.environ minus everything that says 'this is a test'."""
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("PYTEST_") and k not in (
               "PLATFORM_TESTING", "PLATFORM_ALLOW_PRODUCTION_DB")}
    env.update(extra)
    return env


def _as_a_script(probe: str, tmp_path, **env: str) -> subprocess.CompletedProcess:
    """Run a probe the way a server runs: from a FILE, not from ``-c``.

    Both of these tests used ``python -c`` until the hand-run signal was added,
    and that was never a faithful simulation — it was simply the easiest thing to
    write. A server has a script path in ``sys.argv[0]``; uvicorn, ``python -m
    uvicorn`` and ``python app.py`` all do. A one-liner is the one shape that does
    not, which is exactly why it is now a signal.

    So the fix went toward the more accurate simulation rather than toward the
    more convenient one: had these run as scripts from the start, adding the
    signal would have changed nothing here.
    """
    script = tmp_path / "server_like.py"
    script.write_text(probe, encoding="utf-8")
    return subprocess.run([sys.executable, str(script)], capture_output=True,
                          text=True, timeout=120, env=_server_env(**env))


def test_a_server_like_process_may_open_the_production_database(tmp_path):
    """The guard's decision, in a process with no test signal at all.

    It only asks the guard — it does not connect — so this test never touches
    the live database.
    """
    r = _as_a_script(_SERVER_PROBE, tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "SERVER-OK" in r.stdout


def test_a_server_like_process_still_reads_and_writes_normally(tmp_path):
    """Same environment, a real create/get roundtrip, against a scratch file —
    proving the guard has not broken the store for a non-test process."""
    db = tmp_path / "arx.sqlite3"
    r = _as_a_script(_ROUNDTRIP_PROBE % AI_SVC, tmp_path, PLATFORM_DB_PATH=str(db))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "ROUNDTRIP-OK" in r.stdout
    assert db.exists()


def test_a_pytest_process_outside_this_tree_is_refused(tmp_path):
    """The exact incident: a test module in a directory none of our conftests
    reach. It is refused by the store, not by a fixture."""
    mod = tmp_path / "test_scratch_probe.py"
    mod.write_text(
        "import sys\n"
        f"sys.path.insert(0, {AI_SVC!r})\n"
        "from app import conversations\n"
        "def test_writes_into_production():\n"
        "    conversations.create('scratch probe')\n"
    )
    env = _server_env()          # no PLATFORM_TESTING: pytest supplies the signal
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", str(mod),
                        "-p", "no:cacheprovider"],
                       capture_output=True, text=True, timeout=300,
                       cwd=str(tmp_path), env=env)
    assert r.returncode != 0, r.stdout + r.stderr
    assert "REFUSING to open the production database" in r.stdout + r.stderr


# ── direction 3: a hand-run interpreter, which is what actually happened ───────
#
# Seven empty tables — `cognitive_bundles`, `cognitive_experiments`,
# `experience_items`, `experience_provenance`, `experience_evaluations`, `skills`,
# `decision_promotions` — were found in the live `data/arx.sqlite3`. The obvious
# reading is that those stores bypass the guard. **They do not.** Measured: every
# module in `app/` that opens sqlite calls `guard_production_db`, twenty of them
# directly and `telemetry` at its `_db_path` chokepoint, with three deliberate
# exemptions named below.
#
# The guard was asked and correctly said nothing, because a hand-run `python -c`
# carries none of the signals above and is indistinguishable from a server. That
# is the case CLAUDE.md warns about in prose — *neither protects a plain `python
# script.py`* — and a warning that depends on somebody remembering is the kind
# this repository keeps turning into a check.


def test_a_one_liner_is_refused_because_a_server_is_never_one():
    """The exact shape that made the seven tables.

    Run as `-c` on purpose: this is the one test in the file where the
    invocation style *is* the thing under test.
    """
    probe = ("import sys; sys.path.insert(0, %r)\n"
             "from app import conversations\n"
             "conversations.guard_production_db(conversations.PRODUCTION_DB_PATH)\n"
             "print('NOT-REFUSED')\n") % AI_SVC
    r = subprocess.run([sys.executable, "-c", probe], capture_output=True,
                       text=True, timeout=120, env=_server_env())
    assert r.returncode != 0, r.stdout
    assert "sys.argv[0] is '-c'" in r.stderr
    assert "NOT-REFUSED" not in r.stdout


def test_the_override_still_works_for_a_deliberate_one_liner():
    """A hand-run migration against the live database is a real thing to want.

    The refusal names the way to do it, and the way is the ceremony: saying so
    out loud, once, in the command.
    """
    probe = ("import sys; sys.path.insert(0, %r)\n"
             "from app import conversations\n"
             "conversations.guard_production_db(conversations.PRODUCTION_DB_PATH)\n"
             "print('ALLOWED')\n") % AI_SVC
    r = subprocess.run([sys.executable, "-c", probe], capture_output=True,
                       text=True, timeout=120,
                       env=_server_env(PLATFORM_ALLOW_PRODUCTION_DB="1"))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "ALLOWED" in r.stdout


def test_the_ci_smoke_import_opens_no_connection():
    """`.github/workflows/ci.yml` runs `python -c "from app import brain, …"`.

    With `-c` now a signal, that job would break the moment any module opened the
    database at import — so the property it depends on is pinned here rather than
    assumed. It is not hypothetical: `telemetry` used to do exactly that, and the
    comment above its `_TABLE` records the one connection a spy found.
    """
    probe = ("import sqlite3, sys\n"
             "sys.path.insert(0, %r)\n"
             "_opened = []\n"
             "_real = sqlite3.connect\n"
             "sqlite3.connect = lambda *a, **k: (_opened.append(1), _real(*a, **k))[1]\n"
             "from app import brain, toolkit, main, rag, phpp_bridge, file_processing\n"
             "print('OPENED', len(_opened))\n") % AI_SVC
    r = subprocess.run([sys.executable, "-c", probe], capture_output=True,
                       text=True, timeout=300, env=_server_env())
    assert r.returncode == 0, r.stdout + r.stderr
    assert "OPENED 0" in r.stdout, (
        "importing the app now opens a database connection, which breaks CI's "
        "smoke import and re-creates the import-time write telemetry once had")


# ── the coverage the guard never had: does every store call it? ────────────────


#: The three modules that open sqlite and do **not** guard, each with the reason.
#: A dict rather than a set, so adding a fourth means writing a justification.
EXEMPT: dict[str, str] = {
    "sqlite_store.py":
        "the shared connect helper. Its own docstring says the guard stays at "
        "each call site, and it is right: a guard here would fire for scratch "
        "paths too, since it cannot see which store is asking",
    "phpp_graph_store.py":
        "deliberate and documented in the module and in conftest: refusing here "
        "turns five real assertions in `test_phpp_graph_levers.py` into skips, "
        "because their module-scoped `reference_session` reads a real "
        "`phpp_imports` row. CLAUDE.md records the cost — 2 212 named-range rows "
        "and 31 MB of artefacts already went into the live database this way",
    "backup.py":
        "its job is to snapshot the production database. A guard would refuse the "
        "one process that is supposed to open it",
}


def _modules_that_open_sqlite() -> dict[str, bool]:
    """Every module under `app/` that opens a connection, and whether it guards.

    PARSED, not grepped. Three modules in this tree discuss `guard_production_db`
    at length in comments without calling it — `sqlite_store`, `phpp_graph_store`
    and `conversations` itself — so a text search reports the opposite of the
    truth for two of them. This programme has hit that species nine times.
    """
    import ast
    from pathlib import Path as _Path

    app = _Path(AI_SVC) / "app"
    out: dict[str, bool] = {}
    for path in sorted(app.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        opens = guards = False
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if getattr(func, "attr", getattr(func, "id", "")) == "guard_production_db":
                guards = True
            if (getattr(func, "attr", "") == "connect"
                    and getattr(getattr(func, "value", None), "id", "")
                    in ("sqlite_store", "sqlite3")):
                opens = True
        if opens:
            # The guard runs on Windows as well as CI's Linux worker. Keep the
            # evidence key stable so path-prefix assertions mean the same thing.
            out[path.relative_to(app).as_posix()] = guards
    return out


def test_every_store_that_opens_the_database_calls_the_guard():
    """The check the guard never had, and the one the seven tables sent me looking
    for.

    It is not what was wrong — every store already calls it — but nothing said so,
    and a store added tomorrow that forgets would look exactly like today. The
    twelve cognition stores and both decision-model stores are in here by
    construction rather than by name, so a fifteenth is covered on the day it
    lands.
    """
    found = _modules_that_open_sqlite()
    assert len(found) >= 20, (
        f"only {len(found)} modules were found opening sqlite; the detector has "
        "stopped seeing them, which reads as a clean result and is not one")

    unguarded = sorted(name for name, guards in found.items() if not guards)
    assert unguarded == sorted(EXEMPT), (
        f"modules opening the production database without the guard: "
        f"{sorted(set(unguarded) - set(EXEMPT))}. Add "
        "`conversations.guard_production_db(settings.DB_PATH)` to the connect "
        "path, or add the module to EXEMPT with the reason it may not have one.")


def test_the_cognition_and_decision_stores_are_actually_in_that_population():
    """The other side of the check above: it must be covering what it claims.

    Without this, a detector that silently found nothing would pass by finding
    nothing unguarded — and every store in this package would be unprotected and
    invisible at the same time.
    """
    found = _modules_that_open_sqlite()
    cognition = {n for n in found if n.startswith("cognition/")}
    decisions = {n for n in found if n.startswith("decision_models/")}
    assert len(cognition) >= 12, sorted(cognition)
    assert decisions == {"decision_models/promotion.py",
                         "decision_models/shadow.py"}, sorted(decisions)
    assert all(found[n] for n in cognition | decisions), (
        "a cognition or decision store stopped guarding")


def test_every_exemption_is_a_module_that_exists_and_still_opens_a_connection():
    """An exemption for a module that no longer opens anything is a licence
    nobody revoked. Same hidden-vocabulary species as an untrusted-features list
    carrying a name no policy declares."""
    found = _modules_that_open_sqlite()
    stale = sorted(set(EXEMPT) - set(found))
    assert stale == [], (
        f"{stale} are exempt from the guard and no longer open a connection — "
        "delete the exemption rather than leaving the permission behind")
