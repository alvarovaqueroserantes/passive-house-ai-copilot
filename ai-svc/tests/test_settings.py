"""The coercion contract of ``app/settings.py`` — and the gate that keeps it.

`NAME=` in a `.env` is NOT the same as omitting `NAME`. python-dotenv puts the
key in the environment with the value ``""``, and ``os.environ.get(name,
default)`` fires its default only when the key is ABSENT. This repository has
paid for that four times: ``PLATFORM_DB_PATH=`` opened an anonymous TEMPORARY SQLite
database that worked entirely and vanished with the process; ``PLATFORM_ALLOWED_ORIGINS=``
allowed no origin while the server answered 200 and the browser blocked every
read; ``PLATFORM_PHPP_SOFFICE_BIN=`` emptied the recalculation binary;
``PLATFORM_BACKUP_DIR=`` became ``Path(".")``.

MEASURED in this worktree on 2026-08-28, *before* the fix, by resolving the whole
module twice per variable — absent, then set to ``""`` — and diffing every value
it produces: of the **116** environment names ``settings.py`` reads by literal
name, **36 resolved differently when blank**, moving **42 resolved values (32
declarations + 10 derived properties and calls)**. Run against the pre-C1 source,
this module's gate fails **71 of its 232 cases**; it passes on all 232 now. Three
of the 36 are the platform's hardest promises: ``PLATFORM_PHPP_RECALC=`` turned exact
LibreOffice recalculation off, ``PLATFORM_RAG_RERANK=`` turned off the judge worth
11 of 109 gold questions, and ``PLATFORM_OWNER_REQUIRED=`` next to a configured header turned identity
enforcement off. ``PLATFORM_LLM_PROVIDER=`` was worse than merely wrong: it emptied
``LLM_PROVIDERS`` and ``settings.MODEL_LABEL`` then raised ``IndexError``.

The trap was defended by a paragraph at the top of ``.env.example``. **A paragraph
cannot fail.** So the decision moved into the declaration (``_s``), and this module
is what stops it drifting back out:

  * half one pins ``_s``/``_b``/``_i``/``_f`` on five input classes — absent,
    present-and-blank, whitespace-only, valid, garbage;
  * half two DERIVES the property from the class with ``ast`` rather than from a
    hand-written list, because a gate that enumerates by hand is exactly how
    nineteen routes came to be unguarded. Every declaration, and every environment
    name under it, is resolved twice and compared. A declaration added tomorrow is
    covered without anybody remembering this file exists.

Everything here reads source and re-executes it in a throwaway namespace: no
workbook, no LibreOffice, no corpus, no network. It belongs in the fast suite.
"""
from __future__ import annotations

import ast
import re
import subprocess
import os
import sys
import types
from pathlib import Path

import pytest

SETTINGS_PY = Path(__file__).resolve().parents[1] / "app" / "settings.py"
SOURCE = SETTINGS_PY.read_text(encoding="utf-8")
CODE = compile(SOURCE, str(SETTINGS_PY), "exec")

# The readers whose contract is "present-and-blank reads as absent".
READERS = ("_s", "_b", "_i", "_f")

# Environment names whose value is read with a NON-literal argument, so no value
# comparison is possible and none is wanted. One entry per site, each with the
# reason blank is genuinely meaningful there:
#
#   LLM_KEY               reads the variable NAMED by LLM_KEY_ENV. An API key that
#                         is present and blank IS unset, and every consumer passes
#                         it through `bool()` — `brain.py` and
#                         `provider_is_configured` both. Defaulting it would invent
#                         a credential.
#   provider_is_configured  same, for `cfg["api_key_env"]` — the whole point of the
#                         function is that a blank key means "this provider is not
#                         configured".
#   _s                    the reader itself. This is the one site that is ALLOWED
#                         to take a computed name, because it is where the rule
#                         being tested is implemented.
#   _b / _f / _i          each forwards its own `name` argument to `_s`. That
#                         delegation is the fix — one blankness rule — so it is
#                         listed rather than special-cased away.
DYNAMIC_READS_ALLOWED = {
    ("LLM_KEY", "os.environ.get"),
    ("provider_is_configured", "os.environ.get"),
    ("_s", "os.environ.get"),
    ("_b", "_s"),
    ("_f", "_s"),
    ("_i", "_s"),
}

# Declarations where a BLANK value must resolve differently from an absent one.
# It is empty, and that is the finding rather than an omission: after the fix
# there is no declaration in this class for which blank is meaningful. The two
# places where blank IS meaningful are the API-key reads above, and neither takes
# a literal name, so neither reaches the value comparison. An entry added here
# needs a comment saying why — an allowlist without one is where unsafe
# declarations hide.
BLANK_IS_MEANINGFUL: dict[str, str] = {}


# ── resolving the module in a throwaway namespace ────────────────────────────
#
# `importlib.reload(app.settings)` would rebind the singleton that 24 modules and
# `conftest._isolate_state` hold references to, so the source is exec'd into a
# fresh dict instead: the real `app.settings` is never touched by anything here.
# `load_dotenv` is stubbed for the same reason `conftest` isolates the database —
# a developer with a real `ai-svc/.env` must not get different results from CI.

def _bath(extra: dict[str, str]) -> dict[str, str]:
    """A process environment with every variable this module decides removed.

    `PLATFORM_TESTING` goes with them — it is an `PLATFORM_` name — so for the ~1 ms of the
    exec, `conversations.guard_production_db`'s first tripwire is down. Its second
    is `PYTEST_CURRENT_TEST` (`app/conversations.py:299-302`), which pytest sets
    for the whole call phase and which this deliberately does NOT strip, so the
    live database stays refused for the entire window.
    """
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("PLATFORM_", "DEEPSEEK_", "ANTHROPIC_", "OPENAI_", "FASTEMBED_"))}
    env.update(extra)
    return env


def _resolve(env: dict[str, str]) -> dict[str, object]:
    """Execute settings.py under `env` and return its module namespace."""
    stub = types.ModuleType("dotenv")
    stub.load_dotenv = lambda *a, **k: False  # type: ignore[attr-defined]
    saved_env = os.environ.copy()
    saved_dotenv = sys.modules.get("dotenv")
    sys.modules["dotenv"] = stub
    try:
        os.environ.clear()
        os.environ.update(env)
        namespace: dict[str, object] = {
            "__name__": "platform_settings_probe", "__file__": str(SETTINGS_PY)}
        exec(CODE, namespace)  # noqa: S102 - our own source, compiled above
        namespace["_probe_fastembed"] = os.environ.get("FASTEMBED_CACHE_PATH")
        return namespace
    finally:
        os.environ.clear()
        os.environ.update(saved_env)
        if saved_dotenv is None:
            sys.modules.pop("dotenv", None)
        else:
            sys.modules["dotenv"] = saved_dotenv


def _snapshot(env: dict[str, str]) -> dict[str, str]:
    """Every resolved setting, as text, so a comparison names what moved.

    A property that RAISES is recorded as its exception: `PLATFORM_LLM_PROVIDER=` used
    to make `MODEL_LABEL` raise IndexError, and "it crashes now" is a difference
    this gate has to see, not one it may swallow.
    """
    namespace = _resolve(env)
    settings_cls = namespace["Settings"]
    instance = namespace["settings"]
    out: dict[str, str] = {}
    for name in dir(settings_cls):
        if name.startswith("__"):
            continue
        try:
            value = getattr(instance, name)
        except Exception as exc:  # noqa: BLE001 - the exception IS the observation
            out[name] = f"<raises {type(exc).__name__}: {exc}>"
            continue
        if callable(value) and not isinstance(value, (str, bytes)):
            continue
        out[name] = repr(value)
    # Derived values a consumer actually sees, which no attribute exposes.
    out["answer_model(deepseek)"] = repr(instance.answer_model("deepseek"))
    out["provider_model(deepseek)"] = repr(instance.provider_model("deepseek"))
    out["provider_model(deepseek,fast)"] = repr(instance.provider_model("deepseek", fast=True))
    for provider in ("deepseek", "anthropic", "openai"):
        out[f"provider_api_base({provider})"] = repr(instance.provider_api_base(provider))
    out["reasoning_effort()"] = repr(instance.reasoning_effort())
    out["FASTEMBED_CACHE_PATH"] = repr(namespace["_probe_fastembed"])
    return out


# ── half one: the four helpers, on five classes of input ─────────────────────

@pytest.fixture()
def helpers():
    """The helper functions, from a namespace whose environment we control."""
    return _resolve(_bath({}))


@pytest.mark.parametrize("value", ["", "   ", "\t\n"])
def test_a_blank_value_reads_as_absent_for_every_helper(helpers, monkeypatch, value):
    """The contract, stated once. Whitespace-only counts as blank because `_b`
    already stripped before comparing, and because there is no setting in this
    file for which "   " is a usable value."""
    _s, _b, _i, _f = (helpers[n] for n in READERS)
    monkeypatch.delenv("PLATFORM_PROBE", raising=False)
    assert _s("PLATFORM_PROBE", "fallback") == "fallback"
    assert _b("PLATFORM_PROBE", True) is True
    assert _b("PLATFORM_PROBE", False) is False
    assert _i("PLATFORM_PROBE", 42) == 42
    assert _f("PLATFORM_PROBE", 1.5) == 1.5

    monkeypatch.setenv("PLATFORM_PROBE", value)
    assert _s("PLATFORM_PROBE", "fallback") == "fallback", (
        "a set-but-blank variable must resolve to the declared default")
    assert _b("PLATFORM_PROBE", True) is True, (
        "this is the regression that turned PLATFORM_PHPP_RECALC and PLATFORM_RAG_RERANK OFF")
    assert _b("PLATFORM_PROBE", False) is False
    assert _i("PLATFORM_PROBE", 42) == 42
    assert _f("PLATFORM_PROBE", 1.5) == 1.5


def test_a_real_value_is_returned_unchanged(helpers, monkeypatch):
    """The other half of the promise: nothing about a NON-blank value moved.

    `_s` decides blankness after `.strip()` but returns the RAW string, which is
    what makes the fix byte-identical for every environment that was already
    valid — including one with padding somebody meant to keep.
    """
    _s, _b, _i, _f = (helpers[n] for n in READERS)
    monkeypatch.setenv("PLATFORM_PROBE", "  spaced value  ")
    assert _s("PLATFORM_PROBE", "fallback") == "  spaced value  "
    monkeypatch.setenv("PLATFORM_PROBE", "BAAI/bge-small-en-v1.5")
    assert _s("PLATFORM_PROBE", "fallback") == "BAAI/bge-small-en-v1.5"
    monkeypatch.setenv("PLATFORM_PROBE", "7")
    assert _i("PLATFORM_PROBE", 42) == 7
    assert _f("PLATFORM_PROBE", 1.5) == 7.0
    for truthy in ("1", "true", "TRUE", "yes", "on", " 1 "):
        monkeypatch.setenv("PLATFORM_PROBE", truthy)
        assert _b("PLATFORM_PROBE", False) is True, truthy
    for falsy in ("0", "false", "no", "off", "anything-else"):
        monkeypatch.setenv("PLATFORM_PROBE", falsy)
        assert _b("PLATFORM_PROBE", True) is False, falsy


def test_garbage_falls_back_instead_of_raising(helpers, monkeypatch):
    """`_i`/`_f` keep their `except` clause, and it still has a job.

    Blankness is no longer what it guards — `_s` handles that — but a typo'd
    number must not take the process down at import, which is when this class
    body runs. Pinned so a later "the try/except is dead now" cleanup fails here.
    """
    _i, _f = helpers["_i"], helpers["_f"]
    # not "٣": `int("٣")` is 3 — Python parses Arabic-Indic digits, which is a
    # fact about `int`, not a defect here, and asserting 42 for it would be wrong.
    for garbage in ("abc", "12abc", "1.2.3", "--", "0x10"):
        monkeypatch.setenv("PLATFORM_PROBE", garbage)
        assert _i("PLATFORM_PROBE", 42) == 42, garbage
        assert _f("PLATFORM_PROBE", 1.5) == 1.5, garbage


def test_a_blank_variable_is_recorded_and_a_real_one_is_not(helpers, monkeypatch):
    """A blank assignment is harmless now, but it is still an operator mistake,
    and what made this trap cost four incidents is that nothing ever said it had
    happened. `BLANK_ENV_VARS` is what `settings.py` warns from at import."""
    _s, blank = helpers["_s"], helpers["BLANK_ENV_VARS"]
    blank.clear()
    monkeypatch.setenv("PLATFORM_PROBE_REAL", "value")
    _s("PLATFORM_PROBE_REAL", "d")
    assert blank == []
    monkeypatch.setenv("PLATFORM_PROBE_BLANK", "")
    _s("PLATFORM_PROBE_BLANK", "d")
    _s("PLATFORM_PROBE_BLANK", "d")  # recorded once, not once per read
    assert blank == ["PLATFORM_PROBE_BLANK"]


# ── half two: the property, derived from the class ───────────────────────────

def _class_def() -> ast.ClassDef:
    tree = ast.parse(SOURCE)
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == "Settings":
            return node
    raise AssertionError(
        "app/settings.py no longer declares `class Settings` — update this test")


def _env_reads(node: ast.AST) -> tuple[list[tuple[str, int]], list[tuple[str, int]]]:
    """Return (literal names, unclassifiable sites) for every env read under `node`.

    Anything this cannot classify is REPORTED, never silently skipped: a shape the
    gate does not understand is a shape the gate does not cover.
    """
    literal: list[tuple[str, int]] = []
    unknown: list[tuple[str, int]] = []
    for sub in ast.walk(node):
        # `os.environ["X"]`, load or store — a literal index resolves like any
        # other read and the value comparison covers it; a computed one does not.
        if isinstance(sub, ast.Subscript) and _is_environ(sub.value):
            index = sub.slice
            if isinstance(index, ast.Constant) and isinstance(index.value, str):
                literal.append((index.value, sub.lineno))
            else:
                unknown.append(("os.environ[...] subscript", sub.lineno))
            continue
        if not isinstance(sub, ast.Call):
            continue
        func = sub.func
        reader = None
        if isinstance(func, ast.Name) and func.id in READERS:
            reader = func.id
        elif isinstance(func, ast.Attribute) and _is_environ(func.value):
            reader = f"os.environ.{func.attr}"
        elif isinstance(func, ast.Attribute) and func.attr == "getenv" and _is_os(func.value):
            reader = "os.getenv"
        if reader is None:
            continue
        if sub.args and isinstance(sub.args[0], ast.Constant) and isinstance(sub.args[0].value, str):
            literal.append((sub.args[0].value, sub.lineno))
        else:
            unknown.append((reader, sub.lineno))
    return literal, unknown


def _is_environ(node: ast.AST) -> bool:
    return isinstance(node, ast.Attribute) and node.attr == "environ" and _is_os(node.value)


def _is_os(node: ast.AST) -> bool:
    return isinstance(node, ast.Name) and node.id == "os"


def _module_sites() -> list[tuple[str, int, list[tuple[str, int]], list[tuple[str, int]]]]:
    """Env reads OUTSIDE the class body.

    This is not symmetry for its own sake. `os.environ.setdefault(
    "FASTEMBED_CACHE_PATH", ...)` lives up there, and it carried exactly the same
    defect in a shape the plan's inventory — which grepped for `os.environ.get` —
    never saw: `setdefault` writes only when the key is ABSENT, so a blank
    assignment kept the blank. Walking the whole module is what makes the gate
    cover the file rather than the class.
    """
    out = []
    for stmt in ast.parse(SOURCE).body:
        if isinstance(stmt, ast.ClassDef) and stmt.name == "Settings":
            continue
        label = stmt.name if isinstance(stmt, ast.FunctionDef) else f"<module>:{stmt.lineno}"
        literal, unknown = _env_reads(stmt)
        if literal or unknown:
            out.append((label, stmt.lineno, literal, unknown))
    return out


def _declarations() -> list[tuple[str, int, list[tuple[str, int]], list[tuple[str, int]]]]:
    """(attribute, line, literal env names, unclassifiable sites) per declaration."""
    out = []
    for stmt in _class_def().body:
        if isinstance(stmt, (ast.Assign, ast.AnnAssign)):
            targets = [stmt.target] if isinstance(stmt, ast.AnnAssign) else stmt.targets
            name = getattr(targets[0], "id", "<expr>")
        elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            name = stmt.name
        else:
            continue
        literal, unknown = _env_reads(stmt)
        out.append((name, stmt.lineno, literal, unknown))
    return out


def test_the_gate_still_finds_the_declarations_it_claims_to_cover():
    """An anchor, so a reformat or a rename produces a legible failure instead of
    a gate that quietly covers nothing. The counts are measured, not guessed."""
    declarations = _declarations()
    with_reads = [d for d in declarations if d[2]]
    names = {n for _, _, lits, _ in declarations for n, _ in lits}
    # The floors moved on 2026-09-07, and the movement is the point rather than
    # an inconvenience: 18 declarations were deleted after measuring that nothing
    # under `app/` read them — 14 `PLATFORM_COPILOT_*` belonging to the retired
    # `copilot.py` loop, 3 `PLATFORM_CIRCUIT_BREAKER_*` whose module has no importer,
    # and `PLATFORM_TOOL_FILTER_COUNT`. 113 -> 95 declarations, 111 -> 93 with reads.
    # These are an anchor against a broken `ast` walk, not a target: they move
    # DOWN only deliberately, and `test_every_declaration_is_read_by_something`
    # is what stops them growing again with knobs nobody consumes.
    assert len(declarations) >= 90, (
        f"only {len(declarations)} declarations parsed out of app/settings.py — "
        "the `ast` walk has stopped seeing the class body")
    assert len(with_reads) >= 85, (
        f"only {len(with_reads)} declarations read the environment; measured 93 "
        "on 2026-09-07, down from 111 on 2026-08-28 by deleting 18 unread knobs")
    # The three the plan calls the platform's hardest promises, by name, so that
    # deleting one of them fails HERE rather than silently shrinking the gate.
    for required in ("PLATFORM_PHPP_RECALC", "PLATFORM_RAG_RERANK", "PLATFORM_OWNER_REQUIRED",
                     "PLATFORM_DB_PATH", "PLATFORM_ALLOWED_ORIGINS", "PLATFORM_PHPP_SOFFICE_BIN"):
        assert required in names, f"{required} is no longer read by app/settings.py"


def test_no_declaration_reads_the_environment_in_a_shape_this_gate_cannot_check():
    """Skip-and-REPORT, not skip-and-pass.

    Everything with a literal name is value-checked below. Everything else has to
    be justified once, in `DYNAMIC_READS_ALLOWED`, with the reason blank is
    meaningful there — otherwise a `os.getenv(x)` or an `os.environ[x]` added
    tomorrow would enter this file completely uncovered.
    """
    unclassified = [
        (attr, reader, line)
        for attr, _, _, unknown in _declarations() + _module_sites()
        for reader, line in unknown
        if (attr, reader) not in DYNAMIC_READS_ALLOWED
    ]
    assert not unclassified, (
        "environment reads this gate cannot resolve, and which are not in "
        f"DYNAMIC_READS_ALLOWED: {unclassified}")


# Two baths, and the second is not decoration. `OWNER_REQUIRED`'s default is
# `bool(OWNER_HEADER.strip())`, read from the same class body — so in an empty
# environment blank and absent agree trivially (both False) and the measurement
# sees nothing. In the environment that production actually runs
# (`infra/docker-compose.prod.yml` sets PLATFORM_OWNER_HEADER=X-Forwarded-Email) the
# same variable moved True -> False, which is identity enforcement switching off.
BATHS = {
    "empty": {},
    "identity-configured": {"PLATFORM_OWNER_HEADER": "X-Forwarded-Email"},
}

# Derived from the file, not listed by hand — a gate that enumerates by hand is
# how nineteen routes came to be unguarded. Module-level reads are included, which
# is what puts FASTEMBED_CACHE_PATH under the same gate as everything else.
_ALL_NAMES = sorted({n for _, _, lits, _ in _declarations() + _module_sites()
                     for n, _ in lits})


@pytest.mark.parametrize("bath", sorted(BATHS))
@pytest.mark.parametrize("name", _ALL_NAMES)
def test_a_blank_variable_resolves_exactly_as_an_absent_one(name, bath):
    """THE gate. For every environment name `settings.py` reads, resolving the
    whole class with it absent and with it set to "" must give the same answer —
    every attribute, every property, every derived call.

    This failed on 36 of the 116 names before C1 — 71 of the 232 (name, bath)
    cases — and the three worst are named in this
    module's docstring. It is written per-name rather than per-declaration on
    purpose: `LLM_PROVIDERS` moves on two different variables, and PROVIDER_CONFIG
    on five.
    """
    if name in BLANK_IS_MEANINGFUL:
        pytest.skip(f"blank is meaningful: {BLANK_IS_MEANINGFUL[name]}")
    # The bath must never supply the variable under test, or "absent" would mean
    # "the bath's value" and the comparison would answer a different question —
    # which is exactly what it did for PLATFORM_OWNER_HEADER on the first run.
    context = {k: v for k, v in BATHS[bath].items() if k != name}
    absent = _snapshot(_bath(context))
    blank = _snapshot(_bath({**context, name: ""}))
    moved = {k: (absent[k], blank.get(k)) for k in absent if absent[k] != blank.get(k)}
    assert not moved, (
        f"`{name}=` does not resolve as an absent {name}. python-dotenv turns a "
        f"blank assignment into \"\", so these settings moved: {moved}. Read it "
        f"through `_s` (or, for a `setdefault`, test the value first).")


def test_the_three_promises_by_name_and_by_consequence():
    """The same property, spelled out for the three settings whose failure mode is
    not "a wrong string" but a silently different product. A generic gate says
    "PLATFORM_RAG_RERANK moved"; this one says what that costs, so nobody weakens it
    to make something pass."""
    identity = _bath({"PLATFORM_OWNER_HEADER": "X-Forwarded-Email"})

    recalc = _snapshot(_bath({"PLATFORM_PHPP_RECALC": ""}))
    assert recalc["PHPP_RECALC"] == "True", (
        "PLATFORM_PHPP_RECALC= turned exact LibreOffice recalculation off, which is the "
        "difference between a measured number and a cached one")

    rerank = _snapshot(_bath({"PLATFORM_RAG_RERANK": ""}))
    assert rerank["RAG_RERANK"] == "True", (
        "PLATFORM_RAG_RERANK= turned off the reranker: measured, that is 11 of 109 gold "
        "questions (recall@6 0.79 -> 0.69) — CLAUDE.md")

    required = _snapshot({**identity, "PLATFORM_OWNER_REQUIRED": ""})
    assert required["OWNER_REQUIRED"] == "True", (
        "PLATFORM_OWNER_REQUIRED= next to a configured header is the state .env.example "
        "says must never ship: the header read, nobody enforced, and ANONYMOUS "
        "acting as a shared tenant that either caller can delete the other from")

    provider = _snapshot(_bath({"PLATFORM_LLM_PROVIDER": ""}))
    assert provider["LLM_PROVIDERS"] == "['deepseek']", (
        "PLATFORM_LLM_PROVIDER= emptied the provider chain, and MODEL_LABEL then raised "
        "IndexError — a blank variable that took a page down, not just a default")
    assert "raises" not in provider["MODEL_LABEL"]


def test_the_fastembed_pin_survives_a_blank_assignment():
    """`os.environ.setdefault` is the same trap in a different shape, and the
    plan's inventory — which grepped for `os.environ.get` — did not see it.
    Measured 2026-08-28: `FASTEMBED_CACHE_PATH=` left the value "", losing the pin
    whose whole purpose is that the ~1.1 GB embedding model is not re-downloaded
    into a directory the OS purges."""
    absent = _snapshot(_bath({}))["FASTEMBED_CACHE_PATH"]
    blank = _snapshot(_bath({"FASTEMBED_CACHE_PATH": ""}))["FASTEMBED_CACHE_PATH"]
    assert ".fastembed_cache" in absent
    assert blank == absent
    # and an operator's own choice is still left alone
    chosen = _snapshot(_bath({"FASTEMBED_CACHE_PATH": "/var/cache/fe"}))
    assert chosen["FASTEMBED_CACHE_PATH"] == repr("/var/cache/fe")


def test_the_allowlist_carries_a_reason_per_entry():
    """An allowlist without a reason per entry is where unsafe declarations hide.
    It is empty today — every literal-named declaration is genuinely blank-safe —
    and this keeps it honest if that ever stops being true."""
    for name, reason in BLANK_IS_MEANINGFUL.items():
        assert reason.strip(), f"{name} is allowlisted with no reason given"
        assert name in _ALL_NAMES, f"{name} is allowlisted but no longer read"


# ══ half three: the rule does not stop at this file's boundary ════════════════
#
# `settings.py` decides blankness once, and everything it declares is safe. Four
# reads OUTSIDE it had the exact shape this module exists to prevent, and three
# were worse than the ones in the docstring above, because they RAISE:
#
#     backup.py   PLATFORM_BACKUP_DIR=        -> Path("") == the process's cwd
#     backup.py   PLATFORM_BACKUP_KEEP=       -> int("")   -> ValueError at import
#     backup.py   PLATFORM_BACKUP_INTERVAL_H= -> float("") -> ValueError at import
#     data.py     PLATFORM_DATA_STALE_DAYS=   -> int("")   -> ValueError at import
#
# `app.main` imports both at module scope, so one blank line in a `.env` did not
# degrade the platform — it stopped the process before uvicorn bound a socket.
# No `/health` to say why, and `restart: unless-stopped` makes it a loop behind a
# 502. Measured on 2026-09-07 by reverting one line: exit 1, `ValueError: invalid
# literal for int() with base 10: ''`.
#
# THIS RUNS IN A SUBPROCESS, and it has to. The failure is at IMPORT, and by the
# time pytest evaluates anything both modules are already imported — a test in
# this process would be asking a question that can no longer be wrong.

_BLANK_EXPOSED = {
    "PLATFORM_BACKUP_DIR": "backup.BACKUP_DIR",
    "PLATFORM_BACKUP_KEEP": "backup.KEEP_DB_SNAPSHOTS",
    "PLATFORM_BACKUP_INTERVAL_H": "backup.INTERVAL_H",
    "PLATFORM_DATA_STALE_DAYS": "data.FRESHNESS_STALE_DAYS",
}

_IMPORT_PROBE = (
    "from app import backup, data;"
    "print(backup.BACKUP_DIR.name, backup.KEEP_DB_SNAPSHOTS,"
    " backup.INTERVAL_H, data.FRESHNESS_STALE_DAYS)"
)


def _import_under(extra: dict[str, str],
                  probe: str = _IMPORT_PROBE) -> subprocess.CompletedProcess:
    env = _bath(extra)
    env["PLATFORM_IGNORE_DOTENV"] = "1"   # the box's own .env must not decide this
    env.setdefault("PATH", os.environ.get("PATH", ""))
    env.setdefault("SYSTEMROOT", os.environ.get("SYSTEMROOT", ""))
    return subprocess.run(
        [sys.executable, "-c", probe],
        cwd=str(SETTINGS_PY.parents[1]), env=env,
        capture_output=True, text=True, timeout=180)


def test_the_modules_that_read_their_own_environment_survive_a_blank_value():
    """All four blank at once: the service must still start, on the defaults."""
    proc = _import_under({name: "" for name in _BLANK_EXPOSED})
    assert proc.returncode == 0, (
        f"importing app.backup and app.data with {sorted(_BLANK_EXPOSED)} set to "
        f"'' failed with exit {proc.returncode}. app.main imports both at module "
        f"scope, so this is the whole service refusing to boot over a blank line "
        f"in a .env, with no /health to say so.\n{proc.stderr[-800:]}")
    assert proc.stdout.split() == ["backups", "7", "24.0", "90"], (
        f"blank did not resolve to the declared defaults: {proc.stdout!r}")


@pytest.mark.parametrize("name", sorted(_BLANK_EXPOSED))
def test_each_blank_exposed_read_is_covered_on_its_own(name):
    """One at a time, so a regression names the variable that caused it."""
    proc = _import_under({name: ""})
    assert proc.returncode == 0, (
        f"{name}= (blank) stops {_BLANK_EXPOSED[name]} from being importable: "
        f"exit {proc.returncode}.\n{proc.stderr[-500:]}")


# The fifth read of the same shape, found 2026-09-17 and fixed in the same
# commit as this test: `brain.py` had
#
#     PLAN_MODE_MAX_REDIRECTS = int(os.environ.get(
#         "PLATFORM_BRAIN_PLAN_MODE_MAX_REDIRECTS") or 4)
#
# at module scope. `or 4` made BLANK safe, so the half-two gate above could never
# have seen it — but `int("x")` and `int("  ")` both raise, and `app.main` imports
# `app.brain` at module scope. A typo in a `.env` therefore stopped the service
# before uvicorn bound a socket, which is the `backup.py` / `data.py` failure
# exactly. Pinned by VALUE here, on the three inputs that separate the readers:
# garbage and whitespace must fall back, a real value must be honoured.
_REDIRECTS_PROBE = "import app.brain as b; print(b.PLAN_MODE_MAX_REDIRECTS)"


@pytest.mark.parametrize("value,expected", [
    ("x", "4"),         # the one that raised: int('x')
    ("   ", "4"),       # whitespace-only: `or` does not catch it, int('  ') raises
    ("", "4"),          # blank: the only one the old form already survived
    ("7", "7"),         # …and an operator's real choice is still honoured
])
def test_the_plan_mode_redirect_bound_is_read_through_the_typed_reader(value, expected):
    proc = _import_under({"PLATFORM_BRAIN_PLAN_MODE_MAX_REDIRECTS": value},
                         probe=_REDIRECTS_PROBE)
    assert proc.returncode == 0, (
        f"PLATFORM_BRAIN_PLAN_MODE_MAX_REDIRECTS={value!r} stops app.brain importing: "
        f"exit {proc.returncode}. app.main imports brain at module scope, so this "
        f"is the whole service refusing to boot over one .env line.\n"
        f"{proc.stderr[-600:]}")
    assert proc.stdout.split()[-1] == expected, (
        f"PLATFORM_BRAIN_PLAN_MODE_MAX_REDIRECTS={value!r} resolved to "
        f"{proc.stdout.split()[-1:]!r}, not {expected!r}")


def test_the_shared_blankness_helpers_are_exported_for_them():
    """The rule is shared, not copied. A second rule is a second bug.

    `env_str`/`env_int`/`env_float` are `_s`/`_i`/`_f`. If they ever stop being
    the same objects there are two blankness rules in the codebase, and the one
    nobody is looking at is the one that will be wrong.
    """
    import app.settings as s
    assert s.env_str is s._s and s.env_int is s._i and s.env_float is s._f, (
        "the exported helpers are no longer the module's own rule")
    assert s.env_int("PLATFORM_A_NAME_NOTHING_SETS", 7) == 7
    os.environ["PLATFORM_A_NAME_NOTHING_SETS"] = "   "
    try:
        assert s.env_int("PLATFORM_A_NAME_NOTHING_SETS", 7) == 7, (
            "whitespace-only must resolve as absent, like blank")
    finally:
        os.environ.pop("PLATFORM_A_NAME_NOTHING_SETS", None)


# ══ half four: a knob nobody reads is a silent wrong configuration ═════════════

#: Declarations that exist to be READ ELSEWHERE, by name, and are therefore
#: legitimately unreferenced as `settings.X` under `app/`. Each needs a reason.
#:
#: The bar is deliberately high. A declaration nobody consumes is not neutral:
#: an operator sets it in `.env.prod`, nothing happens, and the platform behaves
#: exactly as if the value had been accepted. That is the same failure shape as a
#: blank value — configuration that reads as applied and is not.
DECLARED_FOR_ANOTHER_READER: dict[str, str] = {
    "PHPP_SOFFICE_BIN":
        "PLATFORM_PHPP_SOFFICE_BIN is live, but its consumer is the vendored "
        "phpp-graph package, which cannot import app.settings. "
        "`phpp/recalc.py::_soffice_bin` reads the env var directly and its "
        "docstring records the arrangement: one name, two readers. The "
        "declaration here is what documents the variable and what the blankness "
        "gate above checks it against.",
}


def _settings_attributes() -> set[str]:
    """Every KNOB in the Settings class body.

    Upper-case only, deliberately. A knob is a name an operator can set in a
    `.env`, and that is what makes an unread one dangerous: the setting reads as
    applied and is not. Derived properties and helper methods are a different
    question with a different owner.

    Restricting it here is not tidiness. The first version included private
    properties and immediately found a real second defect, recorded rather than
    fixed in this branch: `_resolved_base_url` and `_resolved_model_fast` have no
    reader under `app/`; `_resolved_base_url` is the only consumer of
    `provider_api_base`, which is the only consumer of `LLM_BASE_URL` — and
    `brain.py` builds the client from `PROVIDER_CONFIG`'s `api_base` directly,
    never through any of them. So **PLATFORM_LLM_BASE_URL has no effect on the client
    the platform actually uses.** That is a live defect on the LLM path, it
    belongs to `ai-copilot`, and settling it means settling whether the
    provider-fallback chain stays at all. See PLAN-AFINADO-2026-09 (a record in docs-vault).
    """
    return {name for name, _lineno, _lits, _unknown in _declarations()
            if name.isupper()}


def test_every_declaration_is_read_by_something():
    """A knob nobody reads is configuration that silently does nothing.

    Measured on 2026-09-07: 19 of 113 declarations were referenced nowhere under
    `app/` — 14 `PLATFORM_COPILOT_*` left behind when `copilot.py` was retired in
    favour of `brain.py`'s `PLATFORM_BRAIN_*`, 3 `PLATFORM_CIRCUIT_BREAKER_*` whose module
    has no importer at all, and `PLATFORM_TOOL_FILTER_COUNT`. None of the 18 env names
    appeared anywhere else in the repository — not in `.env.example`, not in a
    compose file, not in a document — so nothing could have told an operator that
    setting one had no effect.

    They are gone. This is what stops them coming back: a declaration must be
    read by `app/` (as `settings.X`, or via `getattr(settings, "X", …)`), or be
    listed above with the reader that consumes it by another route.

    NOT asserted against `tests/`, and that is the whole discipline: a knob read
    only by a test is a knob the platform does not use, which is exactly the
    state this ends.
    """
    app_dir = SETTINGS_PY.parent
    blob = "\n".join(
        p.read_text(encoding="utf-8", errors="replace")
        for p in sorted(app_dir.rglob("*.py")) if p.name != "settings.py")
    own = SETTINGS_PY.read_text(encoding="utf-8")

    unread = []
    for attr in sorted(_settings_attributes()):
        if attr in DECLARED_FOR_ANOTHER_READER:
            continue
        pattern = re.compile(rf"\b{re.escape(attr)}\b")
        if pattern.search(blob):
            continue
        if len(pattern.findall(own)) > 1:   # declaration + at least one use here
            continue
        unread.append(attr)

    assert not unread, (
        f"these settings are declared and read by nothing under app/: {unread}. "
        "An operator can set the matching PLATFORM_* variable and the platform will "
        "behave exactly as if they had not — which is worse than not offering it. "
        "Delete the declaration, wire it up, or add it to "
        "DECLARED_FOR_ANOTHER_READER with the reader that consumes it.")


def test_the_exemption_list_names_only_live_declarations():
    """An allowlist that outlives what it exempts hides the next dead knob."""
    attrs = _settings_attributes()
    for name, reason in DECLARED_FOR_ANOTHER_READER.items():
        assert name in attrs, (
            f"{name} is exempted but no longer declared — drop the exemption")
        assert len(reason.strip()) > 40, (
            f"{name} is exempted without a real reason; name the reader")


def test_web_search_defaults_to_the_supported_provider():
    resolved = _snapshot(_bath({}))
    assert resolved["WEB_SEARCH_PROVIDER"] == "'brave'"
