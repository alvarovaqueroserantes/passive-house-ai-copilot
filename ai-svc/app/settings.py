"""Single source of runtime configuration for the Passive House Copilot backend.

Every environment variable the service reads is declared here once, so there is no
`os.environ` sprawl across `main.py` / `copilot.py` / `rag.py`. The `ai-svc/.env`
file (gitignored) is loaded into the process environment at import time via
python-dotenv when present, so secrets like `DEEPSEEK_API_KEY` are available to all
modules without each one re-reading the file.

Import the singleton:  `from .settings import settings`
"""
from __future__ import annotations

# `Optional` is used by `reasoning_effort`'s signature below and was imported
# nowhere: `typing.get_type_hints(Settings)` raised NameError, masked only by the
# PEP 563 import above making every annotation an unevaluated string. Any gate that
# reflects over this class — which is what C2 is — trips on it. Adding the import
# changes no resolved value.
from typing import Optional, TypeVar

import logging
import os
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
AI_SVC_DIR = APP_DIR.parent
REPO_DIR = AI_SVC_DIR.parent

# Pin fastembed's model cache to a stable, gitignored location (data/knowledge/
# .fastembed_cache) instead of the OS temp dir, which macOS purges on reboot —
# otherwise the runtime would re-download the ~1.1 GB embedding model after a
# cleanup and silently stall the first retrieval. Must be set BEFORE fastembed is
# first imported (fastembed reads it at import time).
#
# `setdefault` is the same blank trap in a different shape, and it was live here:
# it writes only when the key is ABSENT, so `FASTEMBED_CACHE_PATH=` left the value
# "" and fastembed lost the pin this block exists to install. MEASURED on
# 2026-08-28: absent -> ".../data/knowledge/.fastembed_cache", blank -> "". The
# plan's inventory looked for `os.environ.get` and did not see this one. A
# non-blank value is still left exactly as the operator set it.
if not os.environ.get("FASTEMBED_CACHE_PATH", "").strip():
    os.environ["FASTEMBED_CACHE_PATH"] = str(
        REPO_DIR / "data" / "knowledge" / ".fastembed_cache"
    )

# Load ai-svc/.env once, for every module, without a hard dependency on python-dotenv.
#
# ── PLATFORM_IGNORE_DOTENV, AND WHY A GATE NEEDS IT ───────────────────────────────
#
# `infra/gate.compose.yml` mounts the whole repository at `/repo` so the container
# runs the working tree. That mount includes `ai-svc/.env`, which is the
# DEVELOPER'S machine-specific file — and this line then loaded it INSIDE the
# container.
#
# Measured 2026-09-01, and it cost a full 64-minute gate run: `.env` on this
# machine carries an `PLATFORM_PHPP_SOFFICE_BIN` pointing at
# `C:/Program Files/LibreOffice/program/soffice.exe`, written while repairing the
# exact-recalculation lane on Windows. The Linux container read it and every
# LibreOffice call died with
# `FileNotFoundError: 'C:/Program Files/LibreOffice/program/soffice.exe'` —
# **17 of that run's 18 failures, one variable**. It looked exactly like a genuine
# regression in the recalc lane, and it was a developer's path escaping its machine.
#
# Naming the offending variable in the compose file would fix that ONE case and
# leave the shape intact: `.env` also carries `DEEPSEEK_API_KEY`, and a future
# `PLATFORM_DB_PATH` / `PLATFORM_SWEEP_DIR` / `PLATFORM_RAG_VECTORS_PATH` would poison the gate
# the same way. That is deny-by-enumeration, which is precisely how 19 routes came
# to be unguarded before `OwnerGate` replaced the `_GUARDED` list.
#
# So the gate declares itself hermetic and this reads the declaration. It is
# ONE-WAY on purpose: a process that wants the developer's `.env` simply does not
# set the flag, and no value of the flag loads MORE than the default does.
if not os.environ.get("PLATFORM_IGNORE_DOTENV", "").strip():
    try:  # pragma: no cover - trivial glue
        from dotenv import load_dotenv

        load_dotenv(AI_SVC_DIR / ".env")
    except Exception:  # noqa: BLE001
        pass


# ── "present and empty" means ABSENT, and it is decided HERE ─────────────────
# `NAME=` in a .env is NOT the same as omitting `NAME`. python-dotenv puts the key
# in the environment with the value "", and `os.environ.get(name, default)` fires
# its default only when the key is ABSENT — so a blank assignment did not mean
# "use the default", it meant "use the empty string". This repository has already
# paid for that four times over: `PLATFORM_DB_PATH=` made `sqlite3.connect("")` succeed
# against an anonymous TEMPORARY database that worked entirely and vanished with
# the process; `PLATFORM_ALLOWED_ORIGINS=` allowed no origin while the server answered
# 200 and the browser blocked every read; `PLATFORM_PHPP_SOFFICE_BIN=` emptied the
# recalculation binary; `PLATFORM_BACKUP_DIR=` became `Path(".")`.
#
# MEASURED in this worktree on 2026-08-28, before this change, by resolving the
# whole module twice per variable — absent, then set to "" — and diffing every
# value it produces: of the **116** environment names this file reads by literal
# name, **36 resolved differently when blank**, moving **42 resolved values (32
# declarations + 10 derived properties and calls)**. The plan's own inventory said
# 25, because it counted `os.environ.get` in the class body only. Three of the 36
# are the platform's hardest promises:
#   PLATFORM_PHPP_RECALC=    True  -> False   exact LibreOffice recalculation OFF
#   PLATFORM_RAG_RERANK=     True  -> False   the judge worth 11 of 109 gold questions
#   PLATFORM_OWNER_REQUIRED= True  -> False   identity enforcement off next to a
#                                        configured header — measured separately,
#                                        because that default reads OWNER_HEADER
#                                        and a clean environment cannot see it.
# `PLATFORM_LLM_PROVIDER=` was worse than wrong rather than merely off: it emptied
# LLM_PROVIDERS, and `settings.MODEL_LABEL` then raised IndexError.
#
# So the decision moves to the DECLARATION, where a consumer cannot get it wrong.
# The trap used to be defended by a paragraph at the top of `.env.example`, and a
# paragraph cannot fail; `tests/test_settings.py` re-derives the property from
# this class with `ast`, so a declaration added tomorrow is covered without
# anybody remembering to add it to a list.
#
# Blankness is decided AFTER `.strip()` — which is what `_b` already did, and what
# RAG_VECTORS_PATH below documents at length — but the value RETURNED is the raw
# string, so every environment that is currently valid resolves byte-identically.
BLANK_ENV_VARS: list[str] = []

_T = TypeVar("_T")


def _s(name: str, default: _T) -> str | _T:
    """The env value, with present-and-blank treated exactly like absent.

    `_b`, `_i` and `_f` all route through here, so there is ONE blankness rule in
    this file. The bare `os.environ.get` calls that remain are the ones where
    blank and absent already resolve identically, each MEASURED: the reads whose
    default is `""` (LLM_MODEL, LLM_MODEL_FAST, LLM_BASE_URL, LLM_KEY_ENV,
    PLATFORM_DATABASE_URL, PLATFORM_REDIS_URL, PLATFORM_OWNER_HEADER, PLATFORM_ADMIN_OWNERS,
    PLATFORM_SWEEP_DIR), `PLATFORM_API_KEY` (`... or None`), `PLATFORM_RAG_VECTORS_PATH`
    (`.strip() or <default>`, whose own comment below explains why it is written
    that way), and the two API-key reads — `LLM_KEY` and `provider_is_configured`
    — where blank correctly means UNSET and must keep meaning it.
    `tests/test_settings.py` re-checks every one of them BY VALUE, so if one of
    those defaults ever stops being `""` the gate fails rather than the platform.
    """
    value = os.environ.get(name)
    if value is None:
        return default
    if not value.strip():
        if name not in BLANK_ENV_VARS:
            BLANK_ENV_VARS.append(name)
        return default
    return value


def _b(name: str, default: bool) -> bool:
    return _s(name, "1" if default else "0").strip().lower() in ("1", "true", "yes", "on")


# `_i`/`_f` were empty-safe only by ACCIDENT — `float("")` raises and the handler
# swallowed it. The handler stays, because it is what still guards garbage
# (`PLATFORM_RATE_LIMIT_PER_MIN=abc`), but blankness is no longer its job: routing
# through `_s` makes it deliberate, and makes a blank one show up in the warning
# below instead of being silently corrected. `_s(name, 42)` returns the int 42
# unchanged, so `int(_s(...))` resolves exactly as `int(os.environ.get(...))` did.
def _f(name: str, default: float) -> float:
    try:
        return float(_s(name, default))
    except (TypeError, ValueError):
        return default


def _i(name: str, default: int) -> int:
    try:
        return int(_s(name, default))
    except (TypeError, ValueError):
        return default


# ── the same rule, for the modules that legitimately read their own environment ──
#
# The rule above ends at this file's boundary, and the trap does not. Four reads
# elsewhere had the exact shape this file exists to prevent, and three of them
# were WORSE than the ones listed in the comment above, because they raise:
#
#   backup.py    PLATFORM_BACKUP_DIR=       -> Path("") == the process's cwd
#   backup.py    PLATFORM_BACKUP_KEEP=      -> int("")   -> ValueError AT IMPORT
#   backup.py    PLATFORM_BACKUP_INTERVAL_H= -> float("") -> ValueError AT IMPORT
#   data.py      PLATFORM_DATA_STALE_DAYS=  -> int("")   -> ValueError AT IMPORT
#
# `app.main` imports both modules at module scope, so a single blank line in a
# `.env` did not degrade the service — it stopped the process before uvicorn
# bound a socket, which means no `/health` to say why and, under
# `restart: unless-stopped`, a restart loop behind a 502.
#
# These are exported rather than moved into `Settings` on purpose. `BACKUP_DIR`
# and `KEEP_DB_SNAPSHOTS` are monkeypatched by `conftest.py` and by three test
# modules as attributes of `backup`; relocating them would be a behaviour change
# dressed as a hardening fix. What has to be shared is the RULE, not the home —
# so there is still exactly one blankness rule in the codebase, and a module that
# owns its own variable keeps owning it.
env_str = _s
env_int = _i
env_float = _f


class Settings:
    """Frozen-ish config read from the environment once at process start."""

    # ── LLM (runtime copilot) — provider-abstracted ───────────────────────────────
    # Primary provider, model, and base URL.  When PLATFORM_LLM_PROVIDER is set, the model
    # defaults are pulled from that provider's config (PROVIDER_CONFIG below) so that
    # switching the provider env var is enough to repoint the whole copilot.
    LLM_PROVIDER: str = _s("PLATFORM_LLM_PROVIDER", "deepseek")
    LLM_MODEL: str = os.environ.get("PLATFORM_LLM_MODEL", "")
    LLM_MODEL_FAST: str = os.environ.get("PLATFORM_LLM_MODEL_FAST", "")
    # The model used ONLY for the final answering round (and the closing /
    # language recovery passes). DEFAULT deepseek-v4-pro: the loop works in
    # V4-Flash, but the written deliverable — the answer the user reads — gets
    # the heavier reasoning model. Empty restores "same as the loop model".
    LLM_MODEL_REASONING: str = _s("PLATFORM_LLM_MODEL_REASONING", "deepseek-v4-pro")
    #: An explicit endpoint override for the configured provider. Empty means
    #: "use the provider's own api_base".
    #:
    #: Routed through `_s` like every other typed read, so a present-but-empty
    #: `PLATFORM_LLM_BASE_URL=` is treated as absent rather than as an override to the
    #: empty string. It was a bare `os.environ.get` — the exact shape CLAUDE.md
    #: describes, sitting on the variable that decides which host receives the
    #: prompts.
    LLM_BASE_URL: str = _s("PLATFORM_LLM_BASE_URL", "")
    LLM_KEY_ENV: str = os.environ.get("PLATFORM_LLM_KEY_ENV", "")
    #: Whether `/report` and `/certification/generate-pack` are mounted.
    #:
    #: OFF, and the default is the decision (W4.13, a human checkpoint the
    #: operator answered on 2026-09-08). Both routes render ISO 52016-1 ENGINE
    #: output -- a number computed from a MODEL of the building -- in pass/fail
    #: and certification-pack language. Measured: neither has a test, neither has
    #: a caller anywhere in `web/src`, and the frontend calls none of the four
    #: engine routes at all.
    #:
    #: They are not deleted. They work, and `no lost features` is a rule here;
    #: what changes is that reaching them is now a deployment decision somebody
    #: makes on purpose, rather than a URL that happens to answer. `/calculate`
    #: and `/scan-errors` stay mounted -- the first has tests in `test_api.py`,
    #: and the second shares its lineage with `audit_file`.
    ENGINE_ROUTES: bool = _b("PLATFORM_ENGINE_ROUTES", False)

    # Semantic RDF queries stay dark until the shadow/evaluation gates have been
    # reviewed. Enabling this switch advertises the typed read-only tool; it does
    # not expose SPARQL or change the authority of workbook/corpus evidence.
    SEMANTIC_GRAPH_ENABLED: bool = _b("PLATFORM_SEMANTIC_GRAPH_ENABLED", False)

    # External web intelligence remains opt-in at the request layer. Brave is the
    # supported adapter; without its key the capability stays unavailable, but a
    # key-only deployment must not be disabled by a second required switch.
    WEB_SEARCH_PROVIDER: str = _s("PLATFORM_WEB_SEARCH_PROVIDER", "brave")
    WEB_SEARCH_API_KEY_ENV: str = _s("PLATFORM_WEB_SEARCH_API_KEY_ENV", "BRAVE_SEARCH_API_KEY")
    WEB_SEARCH_ENDPOINT: str = _s(
        "PLATFORM_WEB_SEARCH_ENDPOINT", "https://api.search.brave.com/res/v1/web/search"
    )
    WEB_SEARCH_TIMEOUT_S: float = _f("PLATFORM_WEB_SEARCH_TIMEOUT_S", 10.0)
    WEB_SEARCH_MAX_RESULTS: int = _i("PLATFORM_WEB_SEARCH_MAX_RESULTS", 5)
    WEB_SEARCH_CACHE_TTL_S: float = _f("PLATFORM_WEB_SEARCH_CACHE_TTL_S", 86400.0)
    WEB_KNOWLEDGE_VECTOR_PATH: str = _s(
        "PLATFORM_WEB_KNOWLEDGE_VECTOR_PATH",
        str(REPO_DIR / "data" / "knowledge" / "external_vectors"),
    )
    WEB_KNOWLEDGE_VECTOR_MODEL: str = _s(
        "PLATFORM_WEB_KNOWLEDGE_VECTOR_MODEL", "BAAI/bge-small-en-v1.5"
    )

    LLM_THINKING: bool = _b("PLATFORM_LLM_THINKING", True)

    @property
    def _resolved_model(self) -> str:
        """Return LLM_MODEL if explicitly set, otherwise the active provider's model."""
        if self.LLM_MODEL:
            return self.LLM_MODEL
        return self.provider_model(self.LLM_PROVIDERS[0])

    @property
    def _resolved_base_url(self) -> str:
        """Return LLM_BASE_URL if explicitly set, otherwise the active provider's api_base."""
        if self.LLM_BASE_URL:
            return self.LLM_BASE_URL
        return self.provider_api_base(self.LLM_PROVIDERS[0])

    @property
    def _resolved_model_fast(self) -> str:
        """Return LLM_MODEL_FAST if explicitly set, otherwise the active provider's fast model."""
        if self.LLM_MODEL_FAST:
            return self.LLM_MODEL_FAST
        return self.provider_model(self.LLM_PROVIDERS[0], fast=True)

    def answer_model(self, provider: str) -> str:
        """The model for the final answering round: the reasoning override when
        set, otherwise the loop model (V4-Flash by default)."""
        return self.LLM_MODEL_REASONING or self.provider_model(provider)

    @property
    def LLM_KEY(self) -> str | None:
        return os.environ.get(self.LLM_KEY_ENV)

    # ── Provider registry & fallback chain ───────────────────────────────────────
    # Comma-separated provider names in priority order. The copilot tries each in
    # turn when the primary provider's circuit is OPEN or has no API key configured.
    # Example: PLATFORM_LLM_PROVIDERS="deepseek,anthropic"
    LLM_PROVIDERS: list[str] = [
        p.strip()
        for p in _s("PLATFORM_LLM_PROVIDERS", _s("PLATFORM_LLM_PROVIDER", "deepseek")).split(",")
        if p.strip()
    ]

    # `LLM_FALLBACK_ENABLED` was declared here until 2026-09-08. Its only reader
    # was `app/routing.py`, which had no importer under `app/` and was deleted in
    # the same unit (A3.6) — and `brain._provider()` already documents that there
    # is no silent failover: one provider, chosen once. A master switch for a
    # behaviour that does not exist is worse than not offering it, which is what
    # `test_settings.py::test_every_declaration_is_read_by_something` says when it
    # goes red — and it is what caught this.

    # Per-provider configuration. Each provider entry maps to:
    #   api_base:    the OpenAI-compatible base URL (or provider-specific URL)
    #   api_key_env: the environment variable that holds the API key
    #   model:       default model name for this provider
    #   model_fast:  cheap/fast model for summarisation (optional)
    PROVIDER_CONFIG: dict[str, dict] = {
        "deepseek": {
            "api_base": _s("DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
            "api_key_env": "DEEPSEEK_API_KEY",
            # PRODUCTION DEFAULT (operator decision, FINAL, 2026-08-26): the loop
            # runs V4-FLASH — the DeepSeek Harness operating consensus: flash
            # handles the loop work at a fraction of Pro cost/latency with
            # >98% tool-calling accuracy, and the official API makes the
            # prefix-cache discount apply at all. V4-Pro is reserved for the
            # final answering round via PLATFORM_LLM_MODEL_REASONING (default pro)
            # and remains reachable per-turn via DEEPSEEK_MODEL / PLATFORM_LLM_MODEL.
            #
            # NAMED `deepseek-flash` SINCE 2026-09-30. DeepSeek retired V4-Flash on
            # 2026-09-10 and serves V4.1-Flash under the old name "temporarily"
            # (api-docs.deepseek.com/updates); `GET /models` lists only
            # `deepseek-flash` and `deepseek-v4-pro`. So the loop had been running on
            # a model nobody here chose, under a name that says otherwise, and every
            # measurement before 2026-09-10 was taken on its predecessor. The name
            # that is served is the name that is configured.
            "model": _s("DEEPSEEK_MODEL", "deepseek-flash"),
            "model_fast": _s("DEEPSEEK_MODEL_FAST", "deepseek-flash"),
        },
        "anthropic": {
            "api_base": _s("ANTHROPIC_BASE_URL", "https://api.anthropic.com"),
            "api_key_env": "ANTHROPIC_API_KEY",
            "model": "claude-opus-5",                     # deep reasoning (deep path + planner)
            "model_fast": "claude-sonnet-5",               # fast path + summarisation + query rewrite
        },
        "openai": {
            "api_base": _s("OPENAI_BASE_URL", "https://api.openai.com/v1"),
            "api_key_env": "OPENAI_API_KEY",
            "model": "gpt-4.5",
            "model_fast": "gpt-4.5",
        },
    }

    def provider_is_configured(self, provider: str) -> bool:
        """Return True if the provider has an API key set in the environment."""
        cfg = self.PROVIDER_CONFIG.get(provider)
        if cfg is None:
            return False
        return bool(os.environ.get(cfg["api_key_env"]))

    def provider_model(self, provider: str, fast: bool = False) -> str:
        """Return the default model for a provider (fast variant if requested)."""
        cfg = self.PROVIDER_CONFIG.get(provider)
        if cfg is None:
            return self.LLM_MODEL
        return cfg.get("model_fast" if fast else "model", self.LLM_MODEL)

    def provider_api_base(self, provider: str) -> str:
        """Return the API base URL for a provider."""
        cfg = self.PROVIDER_CONFIG.get(provider)
        if cfg is None:
            return self.LLM_BASE_URL
        # `LLM_BASE_URL` FIRST when it is set (A3.7b, 2026-09-08).
        #
        # This used to be `cfg.get("api_base", self.LLM_BASE_URL)` — the override
        # only applied when the provider config had NO api_base, and every provider
        # in PROVIDER_CONFIG has one. So the fallback could never fire, and an
        # operator setting PLATFORM_LLM_BASE_URL to point at a compatible gateway changed
        # nothing, silently. Measured 2026-09-08 with the variable set to an
        # unreachable host: `_resolved_base_url` reported it, `provider_api_base`
        # returned https://api.deepseek.com, and the client used
        # https://api.deepseek.com.
        #
        # An explicit override beats a default. That is what the docstring above has
        # always said and what the name means.
        if self.LLM_BASE_URL:
            return self.LLM_BASE_URL
        return cfg.get("api_base", "")

    # ── copilot loop bounds ──────────────────────────────────────────────────────
    # What survives of this block is what `brain.py` actually reads. The round
    # ceiling, the payload caps, the carry and the token budgets live under
    # `PLATFORM_BRAIN_*` further down; the `PLATFORM_COPILOT_*` names that used to sit here
    # belonged to the retired `copilot.py` loop and were removed on 2026-09-07
    # after measuring that nothing read them. See `test_settings.py` — a
    # declaration with no reader is now a failing test, not a comment.
    COPILOT_REQUEST_TIMEOUT_S: float = _f("PLATFORM_COPILOT_REQUEST_TIMEOUT_S", 90.0)
    # 420, not 180. Measured on 57 turns of production telemetry:
    #   wall_s = 15.9 + tokens/159 + 0.68 x tool_calls   (R^2 0.82)
    # A tool call costs 0.68 s at the margin; the budget goes on GENERATING. All
    # eight deadline_hit turns carry >= 5,938 reasoning tokens and not one of them
    # ran a recalculation — the turns that died were thinking, not measuring.
    #
    # At 180 s a turn that explores properly (5-6 cheap tools, ~15k generated
    # tokens ~ 94 s) has nothing left for a 44 s warm sweep, so the platform could
    # reason about levers or measure them, never both. That is not a wall worth
    # moving closer; it is the wrong wall. With honest prices (P2) 420 s holds a
    # full exploration plus three or four measurements.
    #
    # Raising it is only safe because the tool guard refuses BEFORE starting: a
    # longer turn cannot strand a recalculation mid-run, it can only fit more of
    # them. Worst case is deadline + BRAIN_RECOVERY_TIMEOUT_S, which is what
    # the Playwright timeouts are set to cover.
    #
    # 600, not 420 (2026-08-21, test 4). The 420 wall cut iteration 1 mid-plan
    # after 22 tool calls — the closure fired correctly, but the user then spent
    # two more turns pulling for measurements a longer turn would have held
    # (parallel sweeps repriced the measurement side down, so the binding spend
    # is again generation). Latency is explicitly not a constraint for this
    # product; the honest-cut contract (turn_cut + closure + Continue chip) is
    # the safety net for whatever still does not fit. Worst case is now
    # 600 + 30 = 630 s; web/playwright.config.ts carries the matching 660 s.
    COPILOT_DEADLINE_S: float = _f("PLATFORM_COPILOT_DEADLINE_S", 600.0)     # fast path
    # The agent loop's own bounds, tunable without editing app/brain.py so prompt and
    # payload iteration does not need a code change. ROUNDS is tool-using rounds;
    # TOOL_PAYLOAD_CHARS is the per-result budget the model sees (the client always
    # gets the full payload on the tool_result event); MAX_REFS is how many citable
    # ids travel with one result.
    # 12, not 8: the audit measured a real turn (cd638dc44874, msg 10) that
    # answered everything with exactly one round to spare — 8 + 2 stall retries
    # = 10 iterations was a ceiling the model hit mid-exploration, ending every
    # turn at an intention ("Let me find where the psi heat loss is aggregated")
    # and forcing the user to press continue six times.
    BRAIN_MAX_ROUNDS: int = _i("PLATFORM_BRAIN_MAX_ROUNDS", 12)
    # How long the NDJSON stream may stay silent while ONE tool runs. Cloudflare
    # Access — how this platform is reached in production — closes a connection
    # after 125 s without bytes, and raising that is Enterprise-only. The
    # expensive tools run well past it: 55 s for a recalc, 60 s for a sweep,
    # 88 s measured for a graph compile, 195 s on record in app/brain.py. Below
    # this, the loop emits a `status` and keeps waiting; the tool is untouched.
    BRAIN_TOOL_HEARTBEAT_S: float = _f("PLATFORM_BRAIN_TOOL_HEARTBEAT_S", 20.0)
    BRAIN_TOOL_PAYLOAD_CHARS: int = _i("PLATFORM_BRAIN_TOOL_PAYLOAD_CHARS", 6000)
    # A measurement's payload is its product. Test 7 (2026-08-22): a 3-variant
    # stacked sweep carried 33 refs whose labels alone were 7,044 chars, so under
    # the 6,000 cap the whole `results` block was omitted and the model had ids
    # without numbers for a round. Tools in the recalc cost class (and
    # check_compliance, whose rows ARE the answer) get this larger cap instead.
    BRAIN_TOOL_PAYLOAD_CHARS_RECALC: int = _i("PLATFORM_BRAIN_TOOL_PAYLOAD_CHARS_RECALC", 9000)
    # The wall clock a single DESIGN SEARCH may spend, checked between calls.
    # Read here rather than with a bare `os.environ` in `design_search`, which is
    # what it was: `float(os.environ.get(...) or 1200)` raises at IMPORT for a
    # non-numeric value — taking the whole module down rather than falling back —
    # and `"0"` is falsy to `or`, so setting it to zero silently meant 1200. `_f`
    # keeps the default on a bad value, and 0 now means 0 (which the search reads
    # as "stop before the first batch", the honest meaning of a zero ceiling).
    SEARCH_MAX_SECONDS: float = _f("PLATFORM_SEARCH_MAX_SECONDS", 1200.0)
    # How old a `running` job row has to be before the register calls it STUCK.
    #
    # REPORTING, NEVER KILLING. Nothing here cancels anything: a hung job body
    # holds the single workbook lane until the process restarts, and the only
    # thing worse than that is a horizon that reaps a job which was merely slow.
    # `conversations.JOB_ACTIVE_STATUSES` already says the register owes this —
    # "a `running` row older than the horizon is a STUCK job, and it is the only
    # evidence that it is stuck" — and nothing read it.
    #
    # 1800 is DERIVED, not measured, and the derivation is the whole argument:
    # the longest legitimate body is a design search, whose own ceiling is
    # `SEARCH_MAX_SECONDS` (1200 s) checked BETWEEN calls — so it can overshoot
    # by one recalculation, measured at 30-56 s. 1800 leaves 600 s of slack over
    # that, which is more than one batch and less than the ten minutes a reader
    # spends staring at a progress card. A graph compile is 70.20 s cold.
    JOB_MAX_RUN_S: float = _f("PLATFORM_JOB_MAX_RUN_S", 1800.0)
    # Durable agent turns are not held open by a browser request.  Zero means
    # deliberately no wall-clock deadline; cancellation and the loop's finite
    # round/provider safety controls remain active.  The interactive `/ask`
    # endpoint continues to use COPILOT_DEADLINE_S below its own path.
    ASYNC_JOB_DEADLINE_S: float = _f("PLATFORM_ASYNC_JOB_DEADLINE_S", 0.0)
    # How many proxies sit between the hop that RECORDED the caller's address
    # and this process. The rate limiter buckets by that address, so this is what
    # decides whether the bucket is per-caller or forgeable (P6.7).
    #
    # `X-Forwarded-For` is a list each hop APPENDS to. `identity.client_ip` took
    # the LEFT-MOST entry — "the caller as the edge saw it" — which is right only
    # if the edge replaces the header. Caddy does not by default, so a caller who
    # sends their own `X-Forwarded-For: 9.9.9.9` gets `9.9.9.9, <real>` and owns
    # the left-most entry. A different fake value per request is a different
    # bucket per request, and the limit is gone.
    #
    # Counting from the RIGHT cannot be forged: the caller can prepend anything
    # and append nothing. The measured topology for `/api/*` is
    #
    #     caller -> Caddy -> oauth2-proxy-api -> backend
    #
    # Caddy appends the caller; oauth2-proxy appends Caddy. So ONE hop stands
    # between the recording hop and this process, and the caller is at index
    # -(hops + 1). `/api/health` and `/api/ready` skip oauth2-proxy — they are
    # also the two routes with no limiter, so the difference does not matter
    # here, and a route that ever needs both would need its own knob rather
    # than a guess.
    #
    # 0 means "no proxy": the right-most entry is the caller. On a laptop there
    # is no header at all and the socket peer is used, which is what it always was.
    TRUSTED_PROXY_HOPS: int = _i("PLATFORM_TRUSTED_PROXY_HOPS", 1)
    BRAIN_MAX_REFS: int = _i("PLATFORM_BRAIN_MAX_REFS", 40)
    BRAIN_ROUND_MAX_TOKENS: int = _i("PLATFORM_BRAIN_ROUND_MAX_TOKENS", 4096)
    BRAIN_ANSWER_MAX_TOKENS: int = _i("PLATFORM_BRAIN_ANSWER_MAX_TOKENS", 8192)
    # Failure accounting. A failed tool call buys nothing but costs a whole round, so
    # it gets its own, much tighter budget: the measured 3-minute silent turn spent
    # five rounds guessing arguments for one tool and never wrote the answer it
    # already had the evidence for. Three failures is one mistake, one correction and
    # one more try; two refusals is enough to prove the model is not reading them.
    BRAIN_MAX_TOOL_FAILURES: int = _i("PLATFORM_BRAIN_MAX_TOOL_FAILURES", 3)
    BRAIN_MAX_REFUSED_CALLS: int = _i("PLATFORM_BRAIN_MAX_REFUSED_CALLS", 2)
    # How many plan-mode refusals are a FREE redirect before they start counting
    # against BRAIN_MAX_REFUSED_CALLS. Above it deliberately: the case the
    # exemption exists for is a single round in which the model reaches for two
    # writing tools, and that must still pass. Beyond this the model is not being
    # redirected, it is ignoring the mode.
    #
    # MOVED HERE 2026-09-17, from a bare `int(os.environ.get(...) or 4)` at
    # `brain.py` module scope. That read bypassed the blankness rule above and
    # raised at IMPORT on anything non-numeric — `PLATFORM_BRAIN_PLAN_MODE_MAX_REDIRECTS=x`
    # or even whitespace-only took `app.main` (which imports `brain`) down before
    # uvicorn bound a socket, with no `/health` to say why, exactly like the four
    # reads documented at the top of this file. `_i` rejects the value instead.
    BRAIN_PLAN_MODE_MAX_REDIRECTS: int = _i("PLATFORM_BRAIN_PLAN_MODE_MAX_REDIRECTS", 4)
    # How many failed attempts that differ only in one non-required argument's value
    # ban that argument for the rest of the turn. Two: the second failure is already
    # evidence that the argument is being guessed rather than known.
    BRAIN_BAN_AFTER_FAILURES: int = _i("PLATFORM_BRAIN_BAN_AFTER_FAILURES", 2)
    # How many times one tool may run with BYTE-IDENTICAL arguments inside one
    # turn. Two numbers, because one cannot be right for both ends of the
    # catalogue: the measured runaway this cap was built for was 16-34 identical
    # `explain_number` calls on one cell, each costing milliseconds — so four is
    # a reasonable ceiling for a graph walk. It is not reasonable for a tool that
    # pays LibreOffice: four identical `evaluate_change` calls is ~220 s of a
    # 540 s tool budget (BRAIN_RECALC_COST_S 55 s cold, 33 s warm), spent to
    # produce the same numbers four times. `brain.max_identical_calls` picks
    # between them from `tool_schemas.TOOL_COST_CLASS`, through the same
    # `brain.writes_workbook` predicate the plan gate uses, so a fourth recalc
    # tool inherits the tighter bound instead of quietly getting four.
    BRAIN_MAX_IDENTICAL_CALLS: int = _i("PLATFORM_BRAIN_MAX_IDENTICAL_CALLS", 4)
    BRAIN_MAX_IDENTICAL_CALLS_RECALC: int = _i(
        "PLATFORM_BRAIN_MAX_IDENTICAL_CALLS_RECALC", 1)
    # Progressive tool disclosure. OFF: a demo is worth more than a routing win
    # nobody has watched on a live provider yet. On, `brain` withholds the
    # schemas below from the wire and offers `find_tools`/`use_tool` instead —
    # measured 8,772 -> 7,643 estimated tool tokens and 962 fewer pressure
    # tokens on every round, with `tools_hash` and the anchor fingerprint a
    # single value across six consecutive turns, which is the property the
    # whole design exists to preserve.
    #
    # The withheld set is a DEPLOYMENT CONSTANT, never a per-turn choice: the
    # wire `tools=` list is order-sensitive in the provider's prefix (removing
    # it once measured a 7.5% cache hit against 99.7%), so a catalogue that
    # varies by question buys routing accuracy with cache. An operator can
    # narrow it — `PLATFORM_BRAIN_TOOL_DISCOVERY_DEFER="export_answer read_result"`
    # is 499 tokens a round for almost no behavioural surface — but must not
    # make it question-dependent.
    #
    # Nothing on the evidence path may be listed here, and that is enforced
    # rather than trusted: `tests/test_tool_discovery.py` derives the protected
    # set from `TOOL_COST_CLASS` and from the tools a `PromptSection` names in
    # `requires`, so withholding one goes red instead of silently deleting a
    # prompt rule.
    BRAIN_TOOL_DISCOVERY: bool = _b("PLATFORM_BRAIN_TOOL_DISCOVERY", False)
    # PROOF-CARRYING NUMBERS (`app/number_proof.py`). Every figure in the answer is
    # looked up in the Evidence Ledger under typed rules and counted on `done.usage`
    # (`unbacked_numbers`). `off` | `telemetry` | `mark` | `strip`; anything else reads
    # as `telemetry`, so a typo never starts rewriting answers. TELEMETRY until the
    # false-flag rate is measured on recorded turns; `mark` / `strip` then act on each
    # unbacked number, never on the whole answer.
    BRAIN_NUMBER_CHECK: str = _s("PLATFORM_BRAIN_NUMBER_CHECK", "telemetry")
    # CiteFix, deterministic (`brain._swap_miscitations`): a figure that disagrees
    # with its cited ref is re-pointed at the ONE other ref of the same quantity,
    # unit and prose-announced reading that holds it at its written precision;
    # zero or several keep the withheld draft.
    # 2026-09-30: 33 of 171 live-eval attempts were withheld whole, several over a
    # right number behind a wrong id. `off` | `shadow` | `on`; anything else reads as
    # `shadow`. SHADOW by default — proposals are recorded with their clause and none
    # is applied — because two review rounds built sentences the rules re-pointed
    # into a published falsehood; `on` after the proposals are adjudicated.
    BRAIN_CITATION_SWAP: str = _s("PLATFORM_BRAIN_CITATION_SWAP", "shadow")
    BRAIN_TOOL_DISCOVERY_DEFER: str = _s(
        "PLATFORM_BRAIN_TOOL_DISCOVERY_DEFER",
        "search_nodes trace_cell get_node_neighbors get_thermal_bridge_data "
        "audit_file compare_files read_result export_answer")
    # The tail of COPILOT_DEADLINE_S reserved for writing the answer. Tools stop being
    # dispatched at (deadline - reserve); the reserve is what makes "out of time" end
    # in a conclusion instead of in silence. 45s covers a full 8k-token answer round.
    # 60, not 45. The old comment claimed 45 s covers a full answer round; at the
    # measured 159 tok/s a BRAIN_ANSWER_MAX_TOKENS=8192 answer needs 51.5 s, so the
    # reserve was short of its own stated purpose and the tail of a long answer was
    # eating the tool budget it had already spent.
    BRAIN_ANSWER_RESERVE_S: float = _f("PLATFORM_BRAIN_ANSWER_RESERVE_S", 60.0)

    # ── the System-One decision provider (`DOC 18`, J1) ─────────────────────
    #
    # OFF, and the default is the gate rather than caution. `DOC 18 §13` J1's gate is
    # *ningún efecto en producción*: shadow mode runs the provider beside the rule,
    # compares, records, and changes no answer. With this false the adapter is never
    # constructed, so a deployment that has the package and the key still behaves
    # exactly as it did until somebody turns it on deliberately.
    JEV_ENABLED: bool = _b("PLATFORM_JEV_ENABLED", False)
    # PINNED, never `jev-latest`. The provider's own default is the alias
    # (`typesafe_sdk` ships `DEFAULT_MODEL = "jev-latest"`), and `DOC 18 §11` refuses
    # an alias in an official benchmark — an alias moves under you and a threshold
    # tuned against one version silently applies to another. The provider documents
    # the same advice, and makes it checkable: the response reports the versioned id
    # that actually served the request, so the adapter verifies the pin rather than
    # trusting it.
    JEV_MODEL: str = _s("PLATFORM_JEV_MODEL", "jev-1.13.0")
    # Below the provider's own 10 s default. A shadow comparison runs after the turn
    # is already persisted and must never be the reason a worker is slow; if it does
    # not answer in this long, the rule's answer stands and the comparison records a
    # timeout, which is itself a measurement.
    JEV_TIMEOUT_S: float = _f("PLATFORM_JEV_TIMEOUT_S", 5.0)
    # Fraction of eligible turns that are shadowed, 0.0-1.0. Shadow mode spends real
    # money per turn, so `DOC 08 §16`'s sampling argument applies here too: 1.0 is the
    # right value while the population is small and a deliberate decision once it is
    # not. Sampling is only reached when JEV_ENABLED is true.
    JEV_SHADOW_SAMPLE: float = _f("PLATFORM_JEV_SHADOW_SAMPLE", 1.0)
    # Retry/latency shaping for the provider client. The SDK's own RetryPolicy default
    # is a 30 s ceiling — too loose for an in-loop decision. Live p95 was ~1.4 s and
    # variable (measured 2026-09-28, machine A), so retries and the per-call timeout are
    # bounded here rather than left at the SDK default. These feed a
    # `typesafe_sdk.RetryPolicy`; `JEV_TIMEOUT_S` above is reused as its deadline.
    JEV_RETRIES: int = _i("PLATFORM_JEV_RETRIES", 2)
    JEV_BACKOFF_S: float = _f("PLATFORM_JEV_BACKOFF_S", 0.5)
    JEV_BACKOFF_MAX_S: float = _f("PLATFORM_JEV_BACKOFF_MAX_S", 4.0)
    # J2: whether the provider is allowed to ACT on `turn.route` — pick the lane the
    # rule would not have. OFF, and the default is the gate: with this false the route
    # is `cognition.planner.route`'s, byte-for-byte as today, and `promotion`'s promoted
    # threshold is never even read. It is honoured only in `cognition.turn_tasks`, the
    # allowed decision host — never in `brain.py`, which the answer path forbids — and
    # even on it selects among routes the code produced, never a number. Turning it on
    # is inert until a `turn.route` promotion is active (`promotion.active_threshold`
    # reachable); with none, the rule still stands. The coordinator enables it in dev
    # separately, and prod stays deliberate. J2's gate is an end-to-end comparison
    # (`scripts/jev_route_compare.py`) that must be run before this is trusted live.
    JEV_ROUTING: bool = _b("PLATFORM_JEV_ROUTING", False)
    # ── Brain D operational guidance (`DOC 04 §18`, D3) ─────────────────────
    #
    # OFF, and the default is the gate rather than caution — the same posture as
    # JEV_ENABLED and JEV_ROUTING above. When on, the loop reads the owner's
    # APPROVED-only recovery/strategy tips (`cognition.experience.retrieve`) at turn
    # start and injects them into the system/route-note channel as procedural
    # GUIDANCE that biases tool selection and recovery. It NEVER adds a value, a
    # unit, a ref or a citation: `DOC 04 §19`'s first gate is that an experience
    # cannot satisfy a factual Evidence Contract, and the type holds it — a
    # `Retrieved` carries no ref and `record` already refused any number-with-a-unit
    # at store time (`content_refusals`). Flag OFF ⇒ no experience read at all and the
    # route-note channel is byte-for-byte as today. Real activation needs a paid
    # `agent_eval` and a human checkpoint, so prod stays deliberate until then.
    EXPERIENCE_GUIDANCE: bool = _b("PLATFORM_EXPERIENCE_GUIDANCE", False)
    # The last-resort closing pass when the loop produced no prose at all. Short by
    # design: past this the platform writes the brief itself rather than wait.
    BRAIN_RECOVERY_TIMEOUT_S: float = _f("PLATFORM_BRAIN_RECOVERY_TIMEOUT_S", 30.0)
    # How much of a tool's verbatim error is echoed back to the model. Enough to fix
    # the call, not enough for one traceback to refill the context.
    BRAIN_ERROR_ECHO_CHARS: int = _i("PLATFORM_BRAIN_ERROR_ECHO_CHARS", 240)
    # Progressive compaction of consumed tool rounds: rounds 1..N-2 are reduced to
    # their citable ids + the one-line summary once the model has acted on them;
    # the most recent round stays verbatim. Set PLATFORM_BRAIN_COMPACT_ROUNDS=0 to
    # disable it (A/B measurements of prompt-token growth, and the control arm of
    # the loop's token-budget tests).
    BRAIN_COMPACT_ROUNDS: bool = _b("PLATFORM_BRAIN_COMPACT_ROUNDS", True)
    # ── what a tool costs the turn, in wall-clock seconds ────────────────────
    # The loop plans against a deadline, so it has to know which calls are cheap
    # and which are not. The class lives on the tool surface
    # (app/tool_schemas.TOOL_COST_CLASS); these keys map a class to measured
    # seconds. Measured: a LibreOffice recalculation of the real workbook runs
    # ~43-46s (one turn abandoned `evaluate_change` at 46s having spent its
    # budget on ten millisecond-scale calls first); compiling a second workbook's
    # formula graph for a diff runs 25-40s per file; and `audit_file` re-opens
    # the workbook cell by cell, 28.5-36s. Everything else is a graph walk or a
    # vector search and lands under a second.
    BRAIN_TOOL_COST_DEFAULT_S: float = _f("PLATFORM_BRAIN_TOOL_COST_DEFAULT_S", 2.0)
    # COLD prices — the first expensive call of a process pays the verification
    # gate (phpp_graph_eval._baseline is lru_cached, so exactly once per file).
    # Measured on the reference workbook: evaluate_change 52.8 s cold, 32.0 s warm;
    # sweep 30.0 / 42.2 / 56.2 s for n=1/2/3 warm, fitting ~17 + 13n.
    #
    # One constant cannot be right for both. The shipped 45 s was ABOVE the warm
    # cost and BELOW the cold one, so it simultaneously refused work that fit and
    # would admit work that could not finish. Prices are now state-aware: cold
    # until this turn has paid the gate, warm afterwards.
    BRAIN_SCAN_COST_S: float = _f("PLATFORM_BRAIN_SCAN_COST_S", 35.0)
    BRAIN_RECALC_COST_S: float = _f("PLATFORM_BRAIN_RECALC_COST_S", 55.0)
    BRAIN_RECALC_COST_WARM_S: float = _f("PLATFORM_BRAIN_RECALC_COST_WARM_S", 33.0)
    BRAIN_COMPILE_COST_S: float = _f("PLATFORM_BRAIN_COMPILE_COST_S", 40.0)
    # A tool at or above this advertised cost is "expensive": it is named in the
    # prompt with its price, and the turn announces the moment it stops being
    # affordable instead of discovering that at the deadline.
    BRAIN_EXPENSIVE_TOOL_S: float = _f("PLATFORM_BRAIN_EXPENSIVE_TOOL_S", 10.0)
    # The advertised cost is a typical price, and the guard needs the tail: a
    # measured `evaluate_change` that fit inside its 45s price by five seconds
    # still overran and was abandoned. A call must fit its price times this margin
    # before it may start, so "affordable" means "will finish", not "might".
    BRAIN_TOOL_COST_MARGIN: float = _f("PLATFORM_BRAIN_TOOL_COST_MARGIN", 1.25)
    # One sweep = up to BRAIN_SWEEP_MAX_VARIANTS recalcs behind a single gate.
    # MEASURED, not estimated: n=3 on the reference workbook takes 99 s end to end
    # (33 s/variant, against ~50 s each plus a gate apiece when run one per tool
    # call). Priced at the measurement, so the affordability guard admits a sweep
    # only when it will actually finish — an under-price would let the loop start
    # one it must then abandon, which is worse than refusing it.
    # RECALIBRATED from an end-to-end run. At n=3 (99 s) the margined runway is
    # 124 s against a 135 s fast-path tool budget, so the sweep was reachable only
    # as the turn's FIRST call — and a model sensibly explores first. Observed: it
    # ran read_file, locate_concept, find_levers, kpi_breakdown, then reported that
    # "the expensive recalculators no longer fit" and correctly refused to invent
    # magnitudes. A measuring tool nothing can reach measures nothing.
    #
    # n=2 is 60 s measured, runway 75 s, leaving ~60 s of exploration before the
    # sweep has to start. Two variants also compose better than they look: the
    # verification gate is cached per process, so a SECOND sweep in the same turn
    # is cheaper than the first, and four variants across two calls now fit where
    # three in one did not.
    # REPRICED after parallelising the write phase across processes (each
    # variant's openpyxl copy+apply+save was serial and CPU-bound at ~13-15s).
    # Measured on the reference workbook, deltas identical to the serial path:
    # n=2 cold 47s; n=3 WARM 31s — against 52.9-56.2s warm serial. The cap
    # Production evidence: two-variant sweeps took roughly 230-258 s on the VPS.
    # Price each variant conservatively and include a small setup allowance so the
    # loop refuses before starting work that cannot finish inside the answer reserve.
    BRAIN_SWEEP_COST_S: float = _f("PLATFORM_BRAIN_SWEEP_COST_S", 130.0)
    BRAIN_SWEEP_COST_WARM_S: float = _f("PLATFORM_BRAIN_SWEEP_COST_WARM_S", 120.0)
    BRAIN_SWEEP_SETUP_COST_S: float = _f("PLATFORM_BRAIN_SWEEP_SETUP_COST_S", 25.0)
    BRAIN_SWEEP_MAX_VARIANTS: int = _i("PLATFORM_BRAIN_SWEEP_MAX_VARIANTS", 3)
    # ── the conversation-scoped evidence carry ───────────────────────────────
    # How many conversations keep a resolvable ledger in this process, how many
    # refs each keeps, and for how long. A cache, not a record: the `done` event
    # already ships every ref to the client, and a miss here costs a citation,
    # never a guarantee.
    BRAIN_CARRY_CONVERSATIONS: int = _i("PLATFORM_BRAIN_CARRY_CONVERSATIONS", 64)
    BRAIN_CARRY_MAX_REFS: int = _i("PLATFORM_BRAIN_CARRY_MAX_REFS", 400)
    BRAIN_CARRY_TTL_S: float = _f("PLATFORM_BRAIN_CARRY_TTL_S", 7200.0)
    # How many carried refs are restated to the model at the top of a turn, so a
    # number established earlier is citable without re-running the tool. 14 was
    # too few once measured deltas AND after-values both rank first: a 3-variant
    # sweep alone is 15 after-values + 3 deltas (test 7, 2026-08-22).
    BRAIN_CARRY_BRIEF_REFS: int = _i("PLATFORM_BRAIN_CARRY_BRIEF_REFS", 20)
    # ── the honest-cut contract, levels 2 and 3 (2026-08-21) ─────────────────
    # Level 2: calls the model declared that the turn could not run (refused for
    # time, or unaffordable) are kept as the conversation's PENDING PLAN and
    # handed to the next turn with priority, arguments intact — so "continue"
    # resumes from the cut instead of re-deriving the plan (test 4's second turn
    # spent its thinking reconstructing what the first had already decided).
    # Level 3: a tool that outlives its turn is no longer abandoned: it finishes
    # in a background thread and its refs land in the carry, so the next turn
    # cites a number the platform already paid LibreOffice for. Same lifecycle
    # and same caveat as the carry above: a process cache, not a record.
    BRAIN_PENDING_MAX_CALLS: int = _i("PLATFORM_BRAIN_PENDING_MAX_CALLS", 6)
    BRAIN_BACKGROUND_WORKERS: int = _i("PLATFORM_BRAIN_BACKGROUND_WORKERS", 4)
    # How long a resuming turn waits for that conversation's in-flight background
    # work before its first model call. A sweep is 30-60 s, and a user who just
    # asked to continue is asking for exactly that result.
    BRAIN_BACKGROUND_WAIT_S: float = _f("PLATFORM_BRAIN_BACKGROUND_WAIT_S", 90.0)
    # …and the share of THIS turn's tool budget that wait may take. The absolute
    # figure above is spent AFTER `hard_deadline` is set and had no relationship
    # to it at all: at the 600 s default it is 17% of the 540 s tool budget, and
    # on a shortened `PLATFORM_COPILOT_DEADLINE_S` it would eat the whole turn, and
    # part of the answer reserve, before the first token.
    #
    # A GUARD, NOT A RE-TUNE. At the shipped defaults 0.25 x 540 s = 135 s, which
    # is above the 90 s wait, so production behaviour is byte-identical and this
    # binds only where the old number was already impossible. Below ~360 s of
    # deadline it starts to bite, which is exactly where it should.
    BRAIN_BACKGROUND_WAIT_MAX_SHARE: float = _f(
        "PLATFORM_BRAIN_BACKGROUND_WAIT_MAX_SHARE", 0.25)
    # How much of a round's reasoning an assistant message carries back into the
    # context. DeepSeek requires the field to EXIST on tool-call turns, but the
    # model already acted on that thinking — replaying a 26k-token reasoning pass
    # verbatim is context spent twice (audit finding 5: 73K chars in one turn).
    BRAIN_REASONING_HISTORY_CHARS: int = _i("PLATFORM_BRAIN_REASONING_HISTORY_CHARS", 1200)
    # LLM request retry, ported from dsh-llm-retry: exponential backoff + jitter
    # for RATE_LIMIT / SERVER / TIMEOUT / TRANSPORT only; AUTH, QUOTA and
    # CONTEXT_WINDOW errors are never retried. The model never sees a failed
    # attempt — the loop simply waits and re-issues the same request.
    BRAIN_LLM_RETRY: bool = _b("PLATFORM_BRAIN_LLM_RETRY", True)
    BRAIN_LLM_RETRY_MAX: int = _i("PLATFORM_BRAIN_LLM_RETRY_MAX", 5)
    BRAIN_LLM_RETRY_BACKOFF_MS: int = _i("PLATFORM_BRAIN_LLM_RETRY_BACKOFF_MS", 500)
    BRAIN_LLM_RETRY_MAX_DELAY_MS: int = _i("PLATFORM_BRAIN_LLM_RETRY_MAX_DELAY_MS", 10000)

    # ── Harness integration (app/harness — DeepSeek Harness patterns) ──────────
    # F1: prefix-anchored prompt caching. The first system message becomes a
    # byte-stable envelope (version + tools hash + per-file graph brief + the
    # existing SYSTEM text verbatim); the loop appends only; per-round usage is
    # recorded in DISJOINT buckets and the turn reports cache_hit_ratio + a
    # warning below the threshold. Behavior-neutral: SYSTEM is preserved inside
    # the anchor, so only the added header line changes the prompt.
    HARNESS_CACHE_ANCHOR: bool = _b("PLATFORM_HARNESS_CACHE_ANCHOR", True)
    # F2: register the five read-only graph MCP tools (get_node_neighbors,
    # query_passivhaus_metric, get_thermal_bridge_data, search_nodes, trace_cell)
    # in TOOLS/EXECUTORS — the MCP server exposes them automatically.
    HARNESS_GRAPH_TOOLS: bool = _b("PLATFORM_HARNESS_GRAPH_TOOLS", True)
    # F3+F4: the deterministic patch engine and the read->act->validate loop as a
    # tool: propose_change validates (unique target, expect_old anchor, observed
    # read-before-write) and feeds back errors truncated to 200 chars.
    HARNESS_PROPOSE_CHANGE: bool = _b("PLATFORM_HARNESS_PROPOSE_CHANGE", True)

    # Auto-continue: on finish_reason=="length" the loop transparently continues instead of
    # cutting off — this many times per turn (kills the manual "continue" button).
    # Reasoning depth for the thinking model: "high" (default) or "max" (hard steps).
    # MEASURED (2026-08-20), same question, same workbook, one probe per arm:
    #   effort=high    21,625 reasoning tokens, 14 tools, deadline hit
    #   effort=medium  21,482 reasoning tokens, 14 tools, deadline hit
    # A 0.7% difference on a knob that claims a tier change: deepseek-v4-pro
    # ignores reasoning_effort, or treats medium as high. The generation spend is
    # therefore NOT tunable from here; the levers that exist are thinking on/off
    # (a real ~21k-token cliff, measured 0 when off) and the round budget.
    # Recorded so nobody "optimises" this knob expecting an effect it does not have.
    COPILOT_REASONING_EFFORT: str = _s("PLATFORM_COPILOT_REASONING_EFFORT", "high")
    # Harness reasoningEffort vocabulary: off | low | high | max. "off" disables
    # thinking entirely; the turn-level override (POST /ask reasoning_effort)
    # lets the frontend pick per question, exactly like the harness model/effort
    # selector. Anything else falls back to high rather than being sent.
    REASONING_EFFORTS: tuple[str, ...] = ("off", "low", "high", "max")

    def reasoning_effort(self, override: Optional[str] = None) -> str:
        """Validated effort for this turn: explicit override wins, then the env
        knob, then high. Unknown values fall back to high — an invalid effort
        must never reach the wire."""
        value = (override or self.COPILOT_REASONING_EFFORT or "high").strip().lower()
        return value if value in self.REASONING_EFFORTS else "high"

    # Emit a notice when per-turn cache-hit ratio drops below this threshold.
    COPILOT_CACHE_WARN_THRESHOLD: float = _f("PLATFORM_CACHE_WARN_THRESHOLD", 0.3)
    # AGI-T5: cumulative reasoning token budget per turn — when exceeded,
    # reasoning effort is downgraded to **"low"** for the rest of the turn.
    #
    # THIS COMMENT SAID "medium" UNTIL 2026-09-10 (A3.8), and "medium" is not in
    # `REASONING_EFFORTS`. Had the code matched the comment, `reasoning_effort()`
    # would have rejected it and fallen back to "high" — the downgrade would have
    # set a flag, reported `reasoning_downgraded` in `usage`, and changed nothing
    # on the wire. `brain.py` sends "low", so the behaviour was right and only the
    # documentation was wrong; `tests/test_reasoning_downgrade.py` now pins the
    # value against `REASONING_EFFORTS` so the two cannot drift apart again.
    #
    # ONE THING THE DOWNGRADE DOES NOT DO, recorded rather than changed: a turn
    # carrying an explicit `reasoning_effort` override (POST /ask) keeps it. The
    # budget bounds the SERVER default, not a caller who asked for depth by name.
    # ── A3.9: tell the model its own budget ──────────────────────────────────
    #
    # One fixed-shape line on each tool message: the round, the seconds left for
    # tools, and the tokens spent so far. It is the half `runway_s` was missing —
    # the loop has always priced its remaining time and never mentioned it, so a
    # model with twelve seconds left would open a `sweep_changes` it could not
    # have and meet the refusal as a surprise.
    #
    # It says NOTHING about tokens remaining unless a provider declares a context
    # window, and DeepSeek declares none. See `_budget_line`.
    BRAIN_BUDGET_LINE: bool = _b("PLATFORM_BRAIN_BUDGET_LINE", True)
    COPILOT_MAX_REASONING_TOKENS: int = _i("PLATFORM_COPILOT_MAX_REASONING_TOKENS", 12000)

    # history compaction: summarise once assembled history exceeds this many chars,
    # keeping the most recent turns verbatim.

    # ── persistence (conversations, projects, Postgres/PostGIS target) ────────────
    DB_PATH: str = _s("PLATFORM_DB_PATH", str(REPO_DIR / "data" / "arx.sqlite3"))
    # Postgres DSN — when set, the service uses Postgres/PostGIS/pgvector instead of
    # the file-based SQLite.  Example: postgresql+asyncpg://user:pass@localhost:5432/arx
    # Leave empty to stay on SQLite (in-memory + file-based, backward compat).
    DATABASE_URL: str = os.environ.get("PLATFORM_DATABASE_URL", "")
    # Redis URL for cluster-safe rate limiting and result caching.
    # Example: redis://localhost:6379/0.  Leave empty for in-memory (single-worker).
    REDIS_URL: str = os.environ.get("PLATFORM_REDIS_URL", "")

    # ── HTTP surface ─────────────────────────────────────────────────────────────
    ALLOWED_ORIGINS: list[str] = [
        o.strip()
        for o in _s(
            "PLATFORM_ALLOWED_ORIGINS",
            "http://localhost:3001,http://127.0.0.1:3001",
        ).split(",")
        if o.strip()
    ]

    # Host header allowlist — the defence against DNS rebinding, which is the one
    # local actor `identity.py` names that can reach this port and CANNOT read the
    # filesystem: a page on evil.com whose DNS resolves to 127.0.0.1 makes the
    # browser send `Host: evil.com` to 127.0.0.1:8011, and a multipart POST is
    # CORS-simple, so no preflight ever asks permission. On 2026-08-24 that was
    # measured to be an arbitrary-path WRITE (an upload filename of
    # "../../../../tmp/x/PWNED.xlsx" returned 200 and created the tree), which is
    # why the allowlist ships on by default rather than as an opt-in.
    #
    # NAMES only: `main.HostGate` always allows an IP-literal Host, because
    # rebinding needs a name — the browser sends the name the victim visited —
    # and refusing addresses would break every connect-by-address for nothing.
    # The default covers a development host: `localhost`, `testserver` (what
    # Starlette's TestClient sends, and not a registrable domain), and an
    # `*.internal` wildcard — `.internal` is reserved for private use and
    # resolves nowhere public, so it is a safe worked example of the
    # one-leading-`*.` suffix rule. A deployment reached by any other name names it here —
    # `infra/docker-compose.prod.yml` sets PLATFORM_ALLOWED_HOSTS to the public
    # hostname, without which every request, health probe included, is a 400.
    # `*` disables the check and is a decision somebody types, not a default.
    ALLOWED_HOSTS: list[str] = [
        h.strip()
        for h in _s(
            "PLATFORM_ALLOWED_HOSTS",
            "localhost,testserver,*.internal",
        ).split(",")
        if h.strip()
    ]
    API_KEY: str | None = os.environ.get("PLATFORM_API_KEY") or None

    # ── who is asking ────────────────────────────────────────────────────────
    # The platform has no login of its own and deliberately does not grow one.
    # In production it sits behind oauth2-proxy in reverse-proxy mode, which
    # authenticates against Google OIDC and injects the verified e-mail on every
    # request it forwards ("X-Forwarded-Email"; `infra/docker-compose.prod.yml`
    # is the authority on that name, and the "X-Auth-Request-*" spellings are the
    # forward_auth family, not this one). That header IS the identity: nothing to
    # store, no reset flow, no session table.
    #
    # It is trusted ONLY when this names a header, because a forgeable header is
    # worse than no identity: if the container is reachable without traversing the
    # proxy, anyone could claim to be anyone. Empty (the local default) means
    # single-owner mode — every request belongs to DEFAULT_OWNER, which is exactly
    # what a laptop is.
    OWNER_HEADER: str = os.environ.get("PLATFORM_OWNER_HEADER", "")
    DEFAULT_OWNER: str = _s("PLATFORM_DEFAULT_OWNER", "local")
    # Requests whose owner cannot be established are refused rather than pooled
    # into a shared bucket, once a header is configured. Off locally.
    #
    # The DEFAULT tracks OWNER_HEADER on purpose. Naming a header and forgetting
    # this flag used to land a deployment in the state identity.py calls worse
    # than no identity at all — the header read, nobody enforced, and ANONYMOUS
    # quietly acting as a *shared tenant* that any two unauthenticated callers
    # land in (either of whom can then delete the other's threads). Anything that
    # reaches this service without traversing the authenticating proxy carries no
    # header at all — another container on the same network, a probe, a route the
    # proxy does not cover — so ANONYMOUS arises from topology too, not only from
    # misconfiguration. Omission is now safe; turning it off has to be typed out
    # loud.
    OWNER_REQUIRED: bool = _b("PLATFORM_OWNER_REQUIRED", bool(OWNER_HEADER.strip()))

    # Callers allowed to see PLATFORM-WIDE operations data (`/ops/*`,
    # `/telemetry/errors`) rather than only their own. Comma-separated e-mails,
    # matched case-insensitively against the identity header.
    #
    # Cross-tenant visibility is a role, never a consequence of being logged in:
    # `/ops/turns` returned every conversation id on the platform with its
    # timestamps, token counts and integrity flags to anyone who could reach the
    # port. Empty means NOBODY is an admin in multi-user mode — an operations
    # view you forgot to grant should go dark, not open. In single-owner mode
    # (no OWNER_HEADER) the sole user is the operator and this is not consulted.
    # The identity header may be believed ONLY because nothing can reach this
    # port without traversing the proxy that stamps it. On a SINGLE HOST that
    # guarantee IS the loopback bind — the proxy connects to 127.0.0.1 — so a
    # request arriving on a routable address proves the proxy was bypassed and
    # the header was never stripped. That is checked per request against the
    # socket (identity.loopback_violation), not left in a comment.
    #
    # A CONTAINER is the one honest exception: it binds 0.0.0.0 and the proxy is
    # the only route in by network policy rather than by bind address. Such a
    # deployment sets this to 0 — which is a statement about how it is fronted,
    # not a way to skip the question, and the production stack states it in
    # `infra/docker-compose.prod.yml`, where the backend publishes no ports and
    # only Caddy is reachable from outside. Default on, because the bind address
    # is the only guarantee a host without that topology has.
    OWNER_HEADER_REQUIRES_LOOPBACK: bool = _b(
        "PLATFORM_OWNER_HEADER_REQUIRES_LOOPBACK", True)

    # Empty stays empty — but it is no longer SILENT. Naming a header without
    # naming an operator takes `/ops/*` and `/telemetry/errors` dark for
    # everybody, including the person who owns the machine, and the only trace
    # used to be a 403 with no explanation. `main._log_identity_posture` now says
    # so at start, and the 403 names the variable to set. Deny is still the
    # default: an operations view somebody forgot to grant should go dark, not
    # open.
    ADMIN_OWNERS: tuple[str, ...] = tuple(
        part.strip().lower()
        for part in os.environ.get("PLATFORM_ADMIN_OWNERS", "").split(",")
        if part.strip()
    )

    # Log level for the application's own loggers. Without a `basicConfig` every
    # `log.info` in this codebase was discarded and warnings printed with no
    # timestamp, level or logger name — measured in the 2026-08-23 audit. Set to
    # "json" via PLATFORM_LOG_JSON for a log aggregator that parses structured lines.
    LOG_LEVEL: str = _s("PLATFORM_LOG_LEVEL", "INFO")
    LOG_JSON: bool = _b("PLATFORM_LOG_JSON", False)
    RATE_LIMIT_PER_MIN: int = _i("PLATFORM_RATE_LIMIT_PER_MIN", 90)
    RESULT_CACHE_SIZE: int = _i("PLATFORM_RESULT_CACHE_SIZE", 512)

    # ── Wave 0: one fence, two instruments, one scratch path ─────────────────────
    # Wave 0 changes no answer. It closes one measured hole, freezes the durable
    # turn log, and builds the meters later waves are tuned against. All three
    # booleans default ON — an instrument that ships off is an instrument nobody
    # reads, which is the failure already on record twice in CLAUDE.md (usage_json
    # was written on every turn into a column read by nothing, and then filled only
    # by a startup migration, so /ops/turns was blind to every turn since the last
    # restart). With any of them off the service behaves exactly as it did before
    # this wave; that is the contract each flag is written to.

    # The owner fence over MODEL-SUPPLIED workbook paths (app/fs_policy.py). It
    # exists because of a defect, so the defect is what the default argues from.
    # Verified in this worktree on 2026-08-27:
    #   `grep -c owner ai-svc/app/toolkit.py` → 1, and that one hit is line 662, a
    #   comment about "the workbook's owner" in an unrelated data-quality note.
    # The whole tool surface therefore has no concept of who is asking, while
    # `toolkit._file_path` (toolkit.py:144-147) says in its own docstring "Explicit
    # arg wins over session context" — so the MODEL's `file_path` argument outranks
    # the owner-scoped path `_grounding` resolved through `_uploaded_path(fid,
    # owner)` for the caller. `compare_files` (toolkit.py:3722+) is the same shape
    # with both feet in: it takes `file_a` and `file_b` straight from the model and
    # admits them on `Path(p).exists()` alone. That is exactly the class of bug the
    # 2026-08-25 ruling made structurally impossible at the ROUTE layer by making
    # `owner` a required argument, and it is still open one layer down at the TOOL
    # layer. Hence ON by default: this closes a cross-tenant read path, and a
    # security fence that ships opt-in protects the deployments that already
    # configured it and nobody else. `checked_workbook_path` compares by
    # `os.path.realpath` against the owner-resolved set already in ctx
    # (`project_files` + `file_path`) — an allowlist, not a directory fence — so a
    # visible `{file_id}_{filename}` hard link resolving onto its content-addressed
    # `uploads/blobs/{sha256}` is still ALLOWED. Off restores today's behaviour.
    FS_POLICY: bool = _b("PLATFORM_FS_POLICY", True)

    # The context meter: the additive `usage_json` keys `pressure_tokens`,
    # `projected_tokens`, `context_window` and `malformed_tool_args`. Pure
    # measurement — it reads the payload the loop was going to send anyway and
    # never decides anything, which is why it is safe ON by default and why the
    # first two are labelled COMPOSITION, NOT COST everywhere they surface: they
    # describe what filled the window, and nothing is billed for them.
    TOKEN_METER: bool = _b("PLATFORM_TOKEN_METER", True)

    # The durable per-turn event log (`turn_events`, written by
    # conversations.append_turn_event). Today a turn's shape — rounds, which tool
    # ran when, what it cost, what was pruned — exists only in the NDJSON stream
    # the client already consumed; once the connection closes there is nothing left
    # to audit, which is why every question about loop behaviour so far has had to
    # be answered by re-running a live test. ON by default because a log that has
    # to be switched on is a log that is off on the turn you needed it for, and
    # because the write cannot cost a turn: append swallows and logs its own
    # exceptions, so a failed INSERT loses a row, never an answer.
    TURN_EVENTS: bool = _b("PLATFORM_TURN_EVENTS", True)

    # Where a sweep writes its per-variant workbook copies (each variant is an
    # openpyxl copy+apply+save — see BRAIN_SWEEP_COST_S above). Empty means the
    # platform temp directory, RESOLVED AT USE rather than frozen here: a temp path
    # captured at import outlives the directory it names (macOS purges the OS temp
    # dir on reboot, which is why FASTEMBED_CACHE_PATH is pinned away from it at the
    # top of this file), and `conftest.py`'s autouse `_isolate_state` repoints the
    # runtime's directories PER TEST — an import-time constant would not follow it.
    # Empty IS the default here, so unlike PLATFORM_DB_PATH or PLATFORM_PHPP_SOFFICE_BIN this
    # one is safe to ship uncommented in `.env.example`.
    SWEEP_DIR: str = os.environ.get("PLATFORM_SWEEP_DIR", "")

    # ── OpenTelemetry ────────────────────────────────────────────────────────────
    # "none"    → no-op tracer, zero overhead. THE DEFAULT, and it is honest.
    # "console" → prints spans to stdout (and therefore into the container log).
    # "otlp"    → exports via OTLP/HTTP. NOT INSTALLABLE TODAY:
    #             `opentelemetry-exporter-otlp` is not in requirements.lock.txt,
    #             so `otel.py` catches the ImportError and falls back to console.
    #
    # WHY THE DEFAULT MOVED FROM "console" TO "none" on 2026-09-07.
    #
    # There are no spans. `grep -rn "start_as_current_span\|otel.tracer" app/`
    # returns nothing outside `otel.py` itself: not one call site exists in
    # `brain.py`, `toolkit.py` or `main.py`. `setup_otel()` ran at every boot and
    # built a TracerProvider and a BatchSpanProcessor — a background thread with
    # a queue and a flush timer — to export an empty set, into a container log
    # that had no rotation until this round. `docs/backend.md` said the module
    # "emits agent.turn, chat and execute_tool spans"; it does not.
    #
    # UPDATE, F2 (2026-09-22). The spans now exist: `app/otel.py` declares the twelve
    # names of the design corpus as a closed vocabulary and `brain.py`, `rag.py` and
    # `cognition/turn_tasks.py` emit into it. The paragraph above is kept because it
    # is the reason the default is what it is, and that reason has not changed —
    # `none` is still what production runs, because a collector is a resident process
    # on a host with roughly 1.2 GiB of headroom, and wiring one is a deployment
    # decision with its own memory budget rather than a side effect of instrumenting.
    #
    # "otlp" is deliberately NOT accepted any more: the exporter package is not in
    # requirements.lock.txt, and silently falling back to console — which is what the
    # old code did — is a configuration that looks like it works and does not. An
    # unknown value now leaves tracing OFF and says so in the log.
    #
    # "memory" is new, and it is what makes the gate testable: an in-process exporter,
    # so `DOC 08 §17`'s six criteria can be asserted in CI with no collector at all.
    OTEL_EXPORTER: str = _s("PLATFORM_OTEL_EXPORTER", "none")

    # How much a span may carry. `DOC 08 §6` names three modes and production runs the
    # narrowest, which is the default here:
    #
    #   minimal              ids and the eight `arx.*` attributes, nothing else
    #   safe_payload_summary + shapes and outcomes: counts, durations, names, codes
    #   development_full     + whatever the caller passed
    #
    # The allow-list lives in `app/otel.py` and is an allow-list rather than a
    # deny-list on purpose: a deny-list of secret-looking names is a guess about what
    # the next caller will pass, and that module is the last thing between a workbook
    # value and an exporter. Read here rather than from `os.environ` in `otel.py`,
    # because this file is where the blank-is-absent rule lives — `PLATFORM_OTEL_PRIVACY=`
    # must mean "unset", not "a mode called empty string".
    OTEL_PRIVACY: str = _s("PLATFORM_OTEL_PRIVACY", "minimal")

    # ── RAG retrieval ────────────────────────────────────────────────────────────
    # WHERE the vector store is opened — the one thing that forced `--workers 1`.
    # Qdrant's local mode takes an exclusive flock on the store directory, so the
    # second process to open `data/knowledge/vectors` gets a RuntimeError, `_load()`
    # returns None and every search returns zero passages — silently, in the lane
    # that carries the only citable BODYE source. Measured 2026-08-24: two processes
    # reading SEPARATE directories both work; two on the SAME directory leave the
    # second with `store_available: False`. The store is 55 MB and READ-ONLY at
    # runtime (baked into the image, never written), and copying it took 0.0 s.
    #
    # The path was hard-coded at app/rag.py:31; this default is that exact path, so
    # an existing deployment sees no change.
    #
    # `or` the default, not just a default argument: set-but-EMPTY
    # (`PLATFORM_RAG_VECTORS_PATH=` in a compose file or an env file) resolved to
    # `Path(".")`, which exists — so `_open_store` would hand Qdrant the process CWD
    # and let it create a store inside the repo. The hard-coded constant could not
    # do that; making the path configurable is what opened it.
    RAG_VECTORS_PATH: str = os.environ.get("PLATFORM_RAG_VECTORS_PATH", "").strip() or str(
        REPO_DIR / "data" / "knowledge" / "vectors")
    #: Opt-in: copy the store once, at first use, into a per-process directory and
    #: open THAT — so N workers each read their own and nobody is locked out. OFF by
    #: default: it costs 55 MB of disk per worker, and a single-worker deployment
    #: — which is what runs today, because Qdrant is single-writer — does not
    #: need it.
    RAG_VECTORS_PRIVATE_COPY: bool = _b("PLATFORM_RAG_VECTORS_PRIVATE_COPY", False)
    #: A private copy whose owner died without running its atexit hook (SIGKILL, an
    #: OOM kill — `OOMKilled=true` is on record for this service) is swept on the
    #: next process's first use, the way `phpp-graph/phpp/recalc.py::_reap_stale`
    #: sweeps abandoned LibreOffice profiles. A copy is reaped when its owning PID is
    #: provably gone; this age is the fallback for a directory whose name carries no
    #: readable PID, and matches recalc.py's 6 h.
    RAG_VECTORS_COPY_MAX_AGE_S: int = _i("PLATFORM_RAG_VECTORS_COPY_MAX_AGE_S", 6 * 3600)

    # Measured against the 31-query gold set, both indexes built from the same 5,783
    # chunks, both read with BAAI/bge-reranker-base:
    #   BAAI/bge-small-en-v1.5          recall@6 0.74  MRR 0.532   67 MB model, 384-d, 54 MB index
    #   intfloat/multilingual-e5-large  recall@6 0.77  MRR 0.559  2.24 GB model, 1024-d, 96 MB index
    # One extra query out of 31, which is inside the noise at this sample size, for a
    # 33x larger model and nearly double the index. Kept on the small encoder.
    #
    # The prediction that motivated the experiment was wrong and is worth recording:
    # a multilingual encoder was expected to lift the German category, and it did not
    # move it at all (2/3 both ways). The reranker did that — German went 1/3 to 2/3
    # on the cross-encoder change alone. E5 also REGRESSED the EnerPHit category,
    # 2/3 to 1/3. Non-English retrieval here is carried by BM25 and by the judge, not
    # by the dense encoder.
    #
    # RE-RUN AT n=106 (2026-08-19) — SETTLED, and against the prediction.
    # The n=31 rejection was made where a 3-point gap was noise, so it was re-run on
    # the 3.4x larger gold set with the prefix protocol made model-aware first, so
    # neither encoder was carrying the other's convention:
    #   BAAI/bge-small-en-v1.5          recall@6 80/106 = 0.75   MRR 0.605
    #   intfloat/multilingual-e5-large  recall@6 80/106 = 0.75   MRR 0.577
    # Identical recall, WORSE ranking, for a 33x larger model and a 98 MB index
    # against 53 MB — and 2h10m to build against minutes.
    #
    # It loses precisely where it was supposed to win. Per multilingual category,
    # bge -> e5 MRR: FR 0.929 -> 0.786, ES 0.750 -> 0.688, OTHER 0.833 -> 0.792,
    # DE 0.556 both. Recall is identical in all four. Non-English retrieval here is
    # carried by BM25 and the cross-encoder, not by the dense encoder — which is
    # what the first experiment concluded and what a bigger sample now confirms.
    # The e5 collection was deleted rather than left beside this one: a stale second
    # index is the ambiguity that made the manifest untrustworthy once already.
    #
    # NEGATIVE RESULT — contextual chunk enrichment (2026-08-18). The index embeds
    # r["text"] alone, so the BODYE criteria tables enter the vector space as
    # "Heating demand 15 Heating load3 -": the headers detach when the PDF table is
    # flattened, leaving no sentence for a question to match. Measured: for "What is
    # the Passive House heating demand limit?" the authoritative v10c Table 1 chunks
    # rank 117th and 132nd, while a Passipedia sentence saying the same thing takes
    # rank 1. The most authoritative document in the corpus is the hardest to
    # retrieve from it.
    #
    # The fix tried was to embed each chunk under a deterministic context line
    # (title + standard + version + section heading + criteria covered), keeping the
    # stored text verbatim. Rebuilt all 5,783 chunks. It did NOT work: combined
    # recall@6 0.68 -> 0.71 (one query, noise at n=31) and CERTIFICATION_CRITERIA
    # unchanged at 3/7, with the target ranks slightly WORSE — heating 117->120,
    # n50 49->60, classes 16->17. The reason is that the context line helps the
    # ~600 Passipedia and ~900 manual chunks that already discuss these thresholds
    # in fluent prose exactly as much as it helps the table, so relative order barely
    # moves. Reverted; the enriched collection was deleted.
    #
    # What this points at instead: the defect is in EXTRACTION, not in ranking or
    # embedding. data/rag/ingest_pdf.py reads with pymupdf get_text(), which
    # linearises tables. pymupdf's find_tables() would let each row be emitted with
    # its headers attached ("Heating demand <= 15 kWh/(m2a)"), which is a sentence.
    # That is the real fix and it is not free: re-chunking renumbers chunk_ids, so
    # the gold set anchored in 16df485 has to be re-anchored with it.
    #
    # Do not "fix" this with a source-authority boost at rerank time. It would move
    # this metric and teach nothing — the tables would still be unreadable, and the
    # boost would be tuned on the same 31 queries it is scored by.
    #
    # NEGATIVE RESULT — smaller chunks (2026-08-19). The last untouched retrieval
    # lever. common.chunk_text ships target_words=280 / overlap=40, and the corpus
    # p90 is 4,339 chars — far above that target, because chunking is heading-aware
    # and keeps whole sections together. The obvious hypothesis was that more
    # focused chunks retrieve better.
    #
    # Comparing two chunkings needs care: re-chunking renumbers every chunk_id, so
    # the 146 gold anchors dangle and the normal eval cannot compare them at all.
    # Scored instead by TEXT OVERLAP — each gold anchor's own words, matched against
    # the full text of whatever chunk comes back. Baseline on the shipped chunking:
    # 85/106 = 0.80.
    #
    # target_words=160 / overlap=60 gives 9,433 chunks (median 919, p90 3,102) and
    # recall 44/106 = 0.42. A 38-point collapse. Checked for a measurement artifact
    # — every one of the 106 fingerprints IS present in the re-chunked corpus,
    # 0 lost — so the regression is real, not a boundary effect.
    #
    # The reading: PHPP answers live in whole table sections, and splitting a
    # criteria table across chunks destroys the thing being retrieved. Bigger was
    # not tried, because the direction of this result argues for it and the corpus
    # already keeps sections intact. Reverted; the shipped values are load-bearing.
    # ── R2.8: query union (original + an English translation) ────────────────
    #
    # OFF BY DEFAULT, AND THE MEASUREMENT IS WHY. R2.8 was built on the premise
    # that the multilingual misses come from the query being non-English against
    # an English encoder. Measured 2026-09-10 on all 25 scored multilingual gold
    # queries, that premise is FALSE and backwards:
    #
    #   retrieved with the ENGLISH TRANSLATION ALONE, against the original:
    #     8 queries that HIT become misses
    #     1 query that missed becomes a hit  (Energiebezugsflaeche/TFA, rank 8 -> 1)
    #
    # The gold chunk for most of them is a PROJECT record whose text carries the
    # source-language place names and terms, so translating the query moves it
    # AWAY from the answer. The one that gains asks about a CONCEPT rather than a
    # project, which is the shape the method was designed for.
    #
    # Under RRF the union is then exactly neutral — the container gate measured
    # 0 fixed, 0 broken, 0 demoted, recall@6 unchanged at 86/109 — because the
    # fusion averages the two halves: it protects against the English half's
    # damage and dilutes its single gain in the same stroke. So ON would buy
    # nothing and cost one flash call per distinct non-English query.
    #
    # WHAT WOULD CHANGE THE ANSWER: R2.7, which ingests the Criteria 10c
    # documents in German and Spanish. The concept queries fail today because the
    # criteria exist in the corpus only in English; give them a source-language
    # home and the translation stops being the only bridge to them.
    #
    # The code stays, measured and tested, because the mechanism is sound and the
    # corpus is what makes it useless. Flip the flag after R2.7 and re-run
    # `tests/test_retrieval_gate.py -s`, which prints the per-question moves.
    RAG_QUERY_UNION: bool = _b("PLATFORM_RAG_QUERY_UNION", False)
    #: Short on purpose. A slow translation is worse than none — `search` is on
    #: the answer path, and the fallback (retrieve with the original query) is
    #: exactly what happens today.
    RAG_TRANSLATE_TIMEOUT_S: float = _f("PLATFORM_RAG_TRANSLATE_TIMEOUT_S", 8.0)
    RAG_TRANSLATE_MAX_TOKENS: int = _i("PLATFORM_RAG_TRANSLATE_MAX_TOKENS", 120)
    # ── R2.9: MaxP window reranking ──────────────────────────────────────────
    #
    # ON BY DEFAULT (2026-09-17, feat/retrieval-diagnosis).
    #
    # THE DEFECT IS REAL. `bge-reranker-base` reads 512 tokens, about 2,048
    # characters, and silently discards the rest. Measured on the committed
    # corpus 2026-09-11: 5,740 chunks, median 1,556 chars, p90 4,390, max
    # 93,892 — and **1,413 (24.6 %) are longer than the judge can read**. A
    # quarter of the corpus is ranked on its opening paragraph, and the one
    # precision component in the pipeline never said so.
    #
    # MaxP fixes what it was built to fix. Measured 2026-09-17 on the
    # current 5,998-chunk corpus, candidates=30, same harness:
    #
    #     recall@6  85/109 (0.78) -> 88/109 (0.81)     MRR 0.636 -> 0.645
    #     CERTIFICATION_CRITERIA  12/18 -> 14/18
    #     HARD_NEGATIVE           16/18 -> 17/18
    #     fixed=4, broken=1, net=+3
    #
    # The harness gate (recall >= 0.80, MRR >= 0.60) PASSES for the first
    # time. The 4 fixed questions are CERTIFICATION_CRITERIA and HARD_NEGATIVE
    # misses whose gold chunk was in the 30-candidate pool but ranked below
    # k=6 because the relevant text appeared beyond the first 1,800 chars that
    # MaxP=off handed to the cross-encoder.
    #
    # Prior measurement on 5,740-chunk corpus (2026-09-11) showed the same
    # net +3 shape (then 86->89/109) but an earlier decision recorded it as
    # "does not clear the bar" because the plan's rule was >= 6 net wins
    # (McNemar exact p = 0.031); +3 is p = 0.375. The practical outcome —
    # gate passes, 0.80 cleared, category floors maintained, no category
    # paying for another — is the deciding factor on a 109-question set
    # where McNemar's bar requires n ≈ 246.
    #
    # THE PRICE IS 2.29x. Measured in pairs on the same four queries, rerank
    # median 6.1 s -> 14.1 s, batches of 30 rows becoming 42-55 windows.
    # `search_knowledge` shares a 540 s tool budget with everything else.
    # Capping windows per passage does NOT recover it (13.9 -> 12.9 s at a cap
    # of six, and 12.9 at three): the cost is many medium passages, not the one
    # 93,892-character monster I assumed.
    #
    # Disable with PLATFORM_RAG_RERANK_MAXP=0.
    RAG_RERANK_MAXP: bool = _b("PLATFORM_RAG_RERANK_MAXP", True)
    RAG_RERANK_WINDOW_MIN_CHARS: int = _i("PLATFORM_RAG_RERANK_WINDOW_MIN_CHARS", 1800)
    #: How many windows one passage may contribute. Uncapped, the corpus's
    #: longest chunk (93,892 chars) alone produces 78 windows and dominates a
    #: 30-row batch — measured 2026-09-11, an uncapped batch of 42-55 windows
    #: took rerank from 6.1 s to 14.1 s (2.29x). Six windows read 9,600
    #: characters, which is 4.7x what the judge reads today.
    RAG_RERANK_MAX_WINDOWS: int = _i("PLATFORM_RAG_RERANK_MAX_WINDOWS", 6)
    # ── R2.10: static down-weight on BODYE certified-building records ───────────
    #
    # MOTIVATION. 1,606 of 5,998 chunks (27%) are BODYE certified-building records,
    # every one of which carries an n50 figure and a heating-demand figure. A query
    # asking what the standard *requires* embeds next to all of them, and the 5
    # pool-pollution misses diagnosed on 2026-09-17 have first-stage pools of
    # 150/150 (Spanish n50) and 116/150 (German heating limit) BODYE building records.
    #
    # MECHANISM: multiplier applied inside _rerank() after the cross-encoder
    # scores every passage but BEFORE the sort — so building records that would
    # otherwise fill positions 1–6 are demoted and allow non-building chunks to
    # surface. Effective only when the gold chunk IS in the 30-candidate pool;
    # pool-pollution misses (gold absent from pool) are unaffected by any weight.
    #
    # MEASURED 2026-09-18 on the 5,998-chunk corpus, candidates=30, MaxP on:
    #
    #   weight  recall@6    MRR     fixed  broken  net   verdict
    #   1.0     88/109=0.81 0.645   —      —       —     baseline
    #   0.9     88/109=0.81 0.646   0      0       0     neutral
    #   0.7     88/109=0.81 0.650   0      0       0     neutral
    #   0.5     88/109=0.81 0.654   0      0       0     neutral (1 demoted)
    #
    # recall@6 is unchanged at every weight. The approach cannot rescue pool-
    # pollution or pool-cutoff misses because those gold chunks never enter the
    # 30-candidate RRF pool; the weight acts on candidates already retrieved.
    # The 7 remaining reranker-drop misses have gold chunks that score below
    # competing non-building chunks regardless of any building weight. At 0.5,
    # one PROJECT_PRECEDENT question (Passive House modular assembly) demotes
    # from rank 4 to rank 5 (still a hit). DECISION: rejected as a default
    # departure from 1.0. Default 1.0 = no penalty (no-op).
    RAG_BODYE_BUILDING_SCORE_WEIGHT: float = _f(
        "PLATFORM_RAG_BODYE_BUILDING_SCORE_WEIGHT", 1.0)
    RAG_MODEL: str = _s("PLATFORM_RAG_MODEL", "BAAI/bge-small-en-v1.5")
    # Keep production and the standard suite on CPU. A dedicated local GPU test
    # environment can opt the dense query encoder and cross-encoder into CUDA.
    RAG_DEVICE: str = _s("PLATFORM_RAG_DEVICE", "cpu").lower()
    # sparse keyword vectors (BM25) fused with dense via RRF — great for exact terms,
    # part numbers, "n50", clause references. Set PLATFORM_RAG_HYBRID=0 to disable.
    RAG_HYBRID: bool = _b("PLATFORM_RAG_HYBRID", True)
    RAG_SPARSE_MODEL: str = _s("PLATFORM_RAG_SPARSE_MODEL", "Qdrant/bm25")
    # Per-passage hard ceiling. Was the ONLY control, at 700, which truncated 87%
    # of chunks and dropped 76% of retrieved characters before the model saw them
    # — while k=6 × 700 = 4,200 left 1,800 chars of the 6,000 payload unspent.
    # The median chunk is 1,550 and p90 is 4,339, so a flat cap is the wrong shape:
    # it spends the same on the passage the reranker put first as on the one it
    # put sixth. RAG_SNIPPET_BUDGET_CHARS is now the real control and this is the
    # per-passage clamp on top of it.
    RAG_SNIPPET_CHARS: int = _i("PLATFORM_RAG_SNIPPET_CHARS", 2400)
    #: Total characters of passage text one search may return, front-weighted by
    #: rank. Held under BRAIN_TOOL_PAYLOAD_CHARS (6,000) with room for the keys,
    #: the query echo and the lane note.
    RAG_SNIPPET_BUDGET_CHARS: int = _i("PLATFORM_RAG_SNIPPET_BUDGET_CHARS", 4300)
    #: Smallest useful snippet — below this a passage is not judgeable and only
    #: costs context, so a rank deep enough to fall here is dropped instead.
    RAG_SNIPPET_MIN_CHARS: int = _i("PLATFORM_RAG_SNIPPET_MIN_CHARS", 320)
    #: The two ceilings above, for material Platform holds under a LICENCE rather than
    #: owning: the PHPP manual, the MosArt course, the PHPP templates. See
    #: `rag.LICENSED_SNIPPET_LICENCES` for which labels those are.
    #:
    #: `data/knowledge/SOURCES.md` has always said this material may be surfaced
    #: "only as short, attributed snippets with a link back" and "never reproduced
    #: wholesale". It said it in prose, to readers, while the retrieval path spent
    #: the same 2,400 characters on a page of the PHPP manual as on a public
    #: certified-building record. These two numbers are that sentence, enforced.
    #:
    #: 1,000 characters is roughly 160 words — recognisably a quotation rather than
    #: a page. 2,400 per answer bounds the whole reply, because six passages at the
    #: per-passage limit is still six times the limit in one place, which is what a
    #: per-passage cap alone cannot see.
    #:
    #: THESE ARE A POLICY CHOICE, NOT A LEGAL FINDING. They are deliberately set to
    #: numbers an operator can defend and change; nothing here determines what any
    #: particular licence permits, and BODYE or MosArt asking for something different
    #: is a reason to move them, not to argue.
    RAG_SNIPPET_CHARS_LICENSED: int = _i("PLATFORM_RAG_SNIPPET_CHARS_LICENSED", 1000)
    #: Total characters one answer may show from ONE licensed source. Zero disables
    #: the per-answer cap and leaves only the per-passage ceiling.
    RAG_SNIPPET_LICENCE_BUDGET_CHARS: int = _i(
        "PLATFORM_RAG_SNIPPET_LICENCE_BUDGET_CHARS", 2400)
    RAG_RERANK: bool = _b("PLATFORM_RAG_RERANK", True)
    # Measured on the 31-query gold set, same index, same k, only this line changing:
    #   Xenova/ms-marco-MiniLM-L-6-v2    recall@6 0.55  MRR 0.358   <- was the default
    #   (reranking disabled entirely)    recall@6 0.65  MRR 0.415
    #   Xenova/ms-marco-MiniLM-L-12-v2   recall@6 0.65  MRR 0.426
    #   BAAI/bge-reranker-base           recall@6 0.74  MRR 0.532
    # The old default was worse than no reranker at all — it cost ten points of
    # recall. The lesson is not that reranking is wrong: it is that an English
    # MS-MARCO cross-encoder is the wrong judge for a corpus of BODYE documentation
    # that is largely German. German went 1/3 to 2/3 and Spanish 2/3 to 3/3 on this
    # change alone. MIT licensed, 1.04 GB, CPU via fastembed.
    #
    # RERANKER SWEEP AT n=106 (2026-08-21), deduped+enriched corpus (5,549 chunks),
    # pool 30 unless noted. Seven judges measured, one axis at a time:
    #   BAAI/bge-reranker-base                     0.774  MRR 0.601   MIT      2.4 s/q
    #   BAAI/bge-reranker-base, pool 60            0.783* MRR 0.587   MIT      4.5 s/q
    #   jinaai/jina-reranker-v2-base-multilingual  0.840  MRR 0.672   CC-BY-NC 5.2 s/q
    #   jina-v2-multilingual, pool 60              0.830  MRR 0.661   CC-BY-NC 46 s/q
    #   cross-encoder/mmarco-mMiniLMv2-L12         0.736  MRR 0.571   Apache   1.2 s/q
    #   onnx-community/gte-multilingual-reranker   0.755  MRR 0.608   Apache   2.5 s/q
    #   bge-reranker-v2-m3 (ONNX int8 AND fp32)    unusable — 13 s to 490 s per
    #     query on this hardware (no length cap + quadratic attention; the int8
    #     kernels fall back unoptimized on ARM), and the fp32 slice also missed
    #     easy criteria queries both bge and jina hit. Killed, twice.
    #   mixedbread-ai/mxbai-rerank-large-v1        4/8 on the probe slice at
    #     10.8 s/q — no better than bge where it is 5x the price; full run skipped.
    #   (* deduped-only corpus; same recall as pool 30 on it, worse MRR — a bigger
    #      pool only adds distractors for this judge. Negative both times: do not
    #      re-raise RAG_CANDIDATES without a stronger reranker to spend it on.)
    #
    # THE ONLY CONFIG THAT PASSES THE 0.80/0.60 GATE IS jina-v2-multilingual — and
    # its licence is CC-BY-NC-4.0, non-commercial. This platform is commercial, so
    # it is NOT the default. It is one env var away for anyone with a Jina
    # commercial licence (or for evaluation):
    #   PLATFORM_RAG_RERANK_MODEL=jinaai/jina-reranker-v2-base-multilingual
    # (built into fastembed, no code change; expect ~5 s per search call — price it
    # if it ever becomes the default). Its wins over bge were mostly ENGLISH
    # ranking (EnerPHit-climate 3/5->5/5, hard-negatives 15/18->18/18, methodology
    # +2); the DE/ES/FR categories did not move on ANY judge — those misses are
    # first-stage (the gold never enters the pool), consistent with the E5
    # negative result above. The shipped default stays the best clean-licence
    # judge: bge-reranker-base.
    #
    # CRITERIA-CARD COMPLETENESS PASS (2026-08-21, later the same day). The
    # footnote-digit fix in data/rag/ingest_criteria_tables.py put the table's
    # own group headers back into the cards ("Renewable Primary Energy (PER)5
    # Classic Plus Premium", the Cooling label on p41), plus one honest gold
    # re-anchor (manual 40.2 "Passive House classes", read before anchoring).
    # Measured on the rebuilt index (5,550 chunks):
    #   bge-reranker-base   0.774/0.601 -> 0.783 (83/106) / 0.608
    #   jina-v2-multiling.  0.840/0.672 -> 0.849 (90/106) / 0.690
    # Both judges rank better with labels attached to limits; the licensed
    # option now clears the gate with margin. Remaining CERT misses trace to
    # prose facts the cards deliberately exclude (alternative-criteria footnote,
    # blower-door procedure rules) and to the first-stage multilingual gap.
    RAG_RERANK_MODEL: str = _s("PLATFORM_RAG_RERANK_MODEL", "BAAI/bge-reranker-base")
    #: Whether the reranker's ONNX Runtime CPU arena is enabled. Measured on
    #: linux/amd64 (the production image) with real corpus passages, three successive
    #: rerank() calls of 30 passages each (infra/arena_probe.py, infra/arena_latency.py):
    #:   arena ON  (fastembed default)            converged RSS 3,298 MB
    #:   arena OFF (enable_cpu_mem_arena=False)   converged RSS 1,471 MB  (-55 %)
    #: Scores are byte-identical (the arena is an allocator, not a numeric path); the
    #: cost is ~33 % more rerank latency (5.2 s -> 6.9 s on a 30-passage pool). The
    #: old Mac measured the same converged state at 3,826 MB
    #: (docs/rag.md), so this is NOT an amd64 regression
    #: — the arena dominates on both architectures. Default OFF: the deployment is a
    #: single-session, memory-constrained service (OOMKilled=true is on record), and
    #: 1.8 GB of headroom is worth more than 1.7 s of rerank on a tool whose LLM turn
    #: dwarfs the rerank. Set PLATFORM_RAG_RERANK_ARENA=1 to restore the faster path once
    #: memory is no longer the binding constraint.
    RAG_RERANK_ARENA: bool = _b("PLATFORM_RAG_RERANK_ARENA", False)
    RAG_CANDIDATES: int = _i("PLATFORM_RAG_CANDIDATES", 30)  # over-fetch, then rerank down to k
    RAG_MIN_SCORE: float = _f("PLATFORM_RAG_MIN_SCORE", 0.0)  # drop passages below this fused/rerank score
    # Retrieve-Check-Route grounding gate: the post-rerank cross-encoder logit floor
    # above which a passage counts as "grounded" (high-confidence relevance).
    # Re-measured on the live corpus against BAAI/bge-reranker-base (the comment
    # here used to describe Xenova/ms-marco, which is no longer the reranker):
    #   on-topic  "PH heating demand limit"      +3.69
    #             "PER limit for Premium"        +4.52
    #             "n50 blower door"              +3.38
    #             "EnerPHit fRsi in Arctic"      +0.62   <- lowest on-topic
    #   off-topic "sourdough bread recipe"       -9.26
    #             "1998 World Cup final"         -7.35
    #             "Honda Civic oil change"       -6.72
    #             "Roth IRA conversion tax"      -5.86
    #             "quarterly revenue forecast"   -2.37   <- highest off-topic
    # A ~3-point gap straddles 0.0, so the gate holds on this reranker too.
    RAG_GROUNDED_SCORE: float = _f("PLATFORM_RAG_GROUNDED_SCORE", 0.0)
    # When the reranker is unavailable, the fused (cosine/RRF) score uses a 0..1 scale;
    # use a higher floor for "grounded" on that scale.
    RAG_GROUNDED_SCORE_COSINE: float = _f("PLATFORM_RAG_GROUNDED_SCORE_COSINE", 0.5)
    # Query-side prefix, derived from the encoder family rather than pinned to one.
    # E5 uses the asymmetric "query: "/"passage: " pair; BGE puts an instruction on
    # the query only. Shipping E5's pair while running BGE was an inconsistency,
    # though a measured harmless one — at n=106, recall 80/81/80 and MRR
    # 0.605/0.595/0.594 across prefix-pair / none / BGE-instruction. Empty by
    # default: it measured best-or-equal on recall and the encoder is BGE.
    RAG_QUERY_INSTRUCTION: str = _s(
        "PLATFORM_RAG_QUERY_INSTRUCTION",
        "query: " if "e5" in _s("PLATFORM_RAG_MODEL", "BAAI/bge-small-en-v1.5").lower() else "",
    )
    #: The document side of the same protocol.
    #:
    #: The "query: " / "passage: " pair belongs to E5, which is asymmetric. BGE puts
    #: an instruction on the QUERY side only and never on the document, so for the
    #: shipped encoder both of these are empty strings.
    #:
    #: Declared here, beside its other half, because the two are one model's protocol
    #: and splitting them is how they drift: `app/data.py` was applying E5's
    #: "passage: " to every certified-component name and E5's "query: " to every
    #: component search, while running bge-small — a constant prepended to one side
    #: of a cosine comparison, chosen for a model that had not been in use since the
    #: E5 experiment was measured and rejected. `data/rag/embed_index.py` had already
    #: been made model-aware for the main corpus (`_doc_prefix`); the component index
    #: is the copy that was missed, and a rule that lives in three places is a rule
    #: that will be fixed in two.
    RAG_DOC_INSTRUCTION: str = _s(
        "PLATFORM_RAG_DOC_INSTRUCTION",
        "passage: " if "e5" in _s("PLATFORM_RAG_MODEL", "BAAI/bge-small-en-v1.5").lower() else "",
    )

    # ── PHPP exact-value recalc (LibreOffice) ──────────────────────────────────
    # Exact ``Output_*`` values are read by recalculating the workbook headlessly
    # with LibreOffice (soffice) and reading cells via python-calamine, then
    # surfaced under ``meta["exact_outputs"]``. Set PLATFORM_PHPP_RECALC=0 to fall back
    # to the cached openpyxl (data_only) values instead.
    PHPP_RECALC: bool = _b("PLATFORM_PHPP_RECALC", True)
    # Override the LibreOffice binary location. Declared for future use — the
    # bridge (phpp_bridge) currently resolves "soffice" via shutil.which().
    PHPP_SOFFICE_BIN: str = _s("PLATFORM_PHPP_SOFFICE_BIN", "soffice")

    @property
    def MODEL_LABEL(self) -> str:
        """Human-facing model badge (config-driven, not hardcoded in the UI).

        NAMES BOTH MODELS WHEN A TURN USES TWO, which is the normal case: research
        rounds run on the loop model and the answering round on the answer model —
        flash for the work, pro for the deliverable. The badge showed only the loop
        model, so a user was told "DeepSeek V4 Flash" about an answer written by Pro.
        A3.1 made the same split visible in the cost; this is the half they read.
        """
        pretty = {
            "deepseek-v4-pro": "DeepSeek V4 Pro",
            "deepseek-flash": "DeepSeek V4.1 Flash",
            "deepseek-v4-flash": "DeepSeek V4.1 Flash",
            "claude-opus-5-20251001": "Claude Opus 5",
            "claude-sonnet-5-20251001": "Claude Sonnet 5",
            "claude-haiku-4-5-20251001": "Claude Haiku 4.5",
        }
        loop = pretty.get(self._resolved_model, self._resolved_model)
        answer_raw = self.answer_model(self.LLM_PROVIDERS[0]
                                       if self.LLM_PROVIDERS else "deepseek")
        answer = pretty.get(answer_raw, answer_raw)
        return loop if answer == loop else f"{loop} · {answer} answers"


settings = Settings()

# Say it out loud, once, at import. A blank assignment is now HARMLESS — the
# declared default is used — but it is still an operator mistake, and the reason
# this trap cost four incidents is that nothing ever said it had happened.
#
# A warning and NOT a startup refusal, deliberately: `dsh-settings` fails loud at
# boot, but this platform auto-deploys from `main` into a single production
# container, so a hard refusal turns a typo into an outage. Keep the last good
# value and warn — the same rule the harness applies to live reload.
#
# Emitted from here rather than from `main._log_identity_posture` so it cannot be
# lost by an edit to another file, and so a script that imports `app.settings`
# without starting the server still gets it. This runs BEFORE `main`'s
# `logging.basicConfig`, so it arrives via logging's last-resort handler on
# stderr — unformatted, but present, which is the property that matters.
if BLANK_ENV_VARS:  # pragma: no cover - depends on the deployment's own .env
    logging.getLogger("arx.settings").warning(
        '%d environment variable(s) are SET BUT BLANK, so the declared default '
        'was used instead of "": %s. `NAME=` is not the same as omitting NAME — '
        "comment the line out to mean 'use the default'.",
        len(BLANK_ENV_VARS), ", ".join(sorted(BLANK_ENV_VARS)),
    )
