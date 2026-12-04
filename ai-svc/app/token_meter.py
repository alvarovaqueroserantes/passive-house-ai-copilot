"""token_meter — how full is the context window, and with what.

WHAT THIS MODULE PRODUCES IS AN ESTIMATE. It counts characters and divides by
four. It is not a tokenizer, it is not the provider's count, and it is not a
billing figure. Every public name that leaves this module carries either the
``_est`` suffix or the ``estimated_`` prefix for that reason, and the two keys
whose names are frozen by the Wave 0 ``usage_json`` contract — ``pressure_tokens``
and ``projected_tokens`` — travel with ``COMPOSITION_NOTE``, which says the same
thing in a sentence a UI can print. This repository has been burned by an
unmeasured number written down as a fact; the defence is to label the estimate at
every exit, not to hope the reader remembers.

WHY IT EXISTS. Nothing in this platform compares the assembled prompt to a
context window. The loop's whole affordability gate is wall-clock constants —
``BRAIN_RECALC_COST_S`` 55.0, ``BRAIN_COMPILE_COST_S`` 40.0,
``BRAIN_SWEEP_COST_S`` 60.0 (``app/settings.py:292,294,327``) checked against
``COPILOT_DEADLINE_S`` 600.0 minus ``BRAIN_ANSWER_RESERVE_S`` 60.0
(``:209,258``) — so a turn can be refused for being slow but never for being
too large to send. This module is the instrument the later tuning is measured
against; Wave 0 only reads what the loop was going to send anyway and changes
no answer.

THE TWO NUMBERS.
  pressure_tokens   the PROMPT side as it stands: system messages + the tool
                    schema block + the rest of the message list. What is in the
                    window right now.
  projected_tokens  pressure + the generation allowance the caller reserved for
                    the reply (``BRAIN_ROUND_MAX_TOKENS`` 4096 for a loop round,
                    ``BRAIN_ANSWER_MAX_TOKENS`` 8192 for the answering round —
                    ``app/settings.py:238-239``). The projected PEAK, which is
                    the quantity a context window is actually compared against.
Neither is a cost. The reserve in particular is an allowance, not a spend: a
round that answers in 200 tokens still reserved 4096.

DISJOINTNESS, AND WHY IT MATTERS HERE. ``app/harness/prompt_cacher.py`` keeps the
MEASURED buckets disjoint on purpose — ``CacheUsage.input_tokens`` is
``prompt_tokens - cached_tokens``, so ``input + cached`` is the prompt side and
``+ output`` is the billing total. This module's buckets partition the same
prompt side along a different axis (what filled it, not who paid for it):
``system_tokens_est + tools_tokens_est + history_tokens_est == pressure_tokens_est``,
exactly, with every message in exactly one bucket. The two axes meet at one
number and only one: ``pressure_tokens_est`` estimates what the provider later
reports as ``prompt_tokens`` — that is, ``CacheUsage.input_tokens +
CacheUsage.cached_tokens``. A cache hit does not shrink the window, it only
shrinks the bill, so cached tokens are a SUBSET of pressure and must never be
subtracted from it or added to it. ``reconcile()`` is where the estimate and the
measurement are put side by side; it compares and never combines them.

NO TOKENIZER DEPENDENCY. Deliberate: ``ai-svc/requirements.lock.txt`` pins all 71
packages, and one backend worker already holds ~1.65 GB per graph session with
the reranker's 1.04 GB beside it. A vocabulary file to make this estimate
slightly better is not worth a lock-file entry or a resident megabyte. The
constant 4 is the one already used in two places in this tree —
``app/harness/prompt_cacher.py:57`` (``_CHARS_PER_TOKEN``) and ``app/brain.py:128``
(``REASONING_CHARS_PER_TOKEN``) — so the three agree rather than each carrying a
private guess.

KNOWN BIAS, both directions, stated so nobody reports it as a discovery:
  * counting the JSON WIRE FORM over-counts — ``"``, ``{``, key names and every
    ``\\n`` escaped to two characters are all charged;
  * counting CHARACTERS rather than UTF-8 bytes under-counts non-English text,
    and this platform answers in the language of the question, over a German
    PHPP vocabulary.
They do not cancel, and the module does not pretend they do. Use it to compare
turns with each other, not to predict an invoice.

PURITY. Nothing here writes, opens, connects or caches. ``app.settings`` is
imported LAZILY, inside the one function that needs it, so importing this module
touches no disk — ``settings`` reads ``ai-svc/.env`` through python-dotenv at
import time, and an instrument that drags configuration in behind it cannot be
tested in isolation. Every function is a pure function of its arguments once the
window is passed explicitly.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Optional, Sequence

__all__ = [
    "CHARS_PER_TOKEN",
    "ESTIMATOR",
    "COMPOSITION_NOTE",
    "ContextEstimate",
    "estimate_text_tokens",
    "estimate_json_tokens",
    "estimate_message_tokens",
    "estimate_messages_tokens",
    "estimate_tools_tokens",
    "resolve_context_window",
    "measure",
    "reconcile",
]

# Characters per token. Matches app/harness/prompt_cacher.py:57 and
# app/brain.py:128 so the three estimates in this tree are the same estimate.
CHARS_PER_TOKEN = 4

# The method, in one line, for anywhere a number of ours is shown.
ESTIMATOR = "chars/4 (ceil) over the JSON wire form — an estimate, not a tokenizer"

# The sentence that must accompany pressure_tokens / projected_tokens wherever
# they surface. Their names are frozen by the usage_json contract and cannot
# carry the `_est` suffix the rest of this module uses, so the label travels
# beside them instead. Exported as a constant so /ops/turns, the done event and
# any future UI print the SAME words rather than three paraphrases that drift.
COMPOSITION_NOTE = (
    "pressure_tokens and projected_tokens are chars/4 ESTIMATES of context "
    "COMPOSITION — what filled the window — not cost. Nothing is billed for "
    "them and they are not the provider's token count."
)

# Distinguishes "the caller did not pass a window" from "the caller passed None,
# meaning unknown". The first resolves from config; the second is already an
# answer and is respected. `None` cannot do both jobs, and conflating them is
# how a guessed default gets in.
_UNSET = object()

# The roles whose messages are counted as the standing instruction block rather
# than as conversation. Everything else — user, assistant, tool, and anything a
# provider adds later — falls to `history`, so the partition stays exhaustive by
# construction: an unknown role is counted somewhere, never dropped.
_SYSTEM_ROLES = frozenset({"system", "developer"})


# ── the primitive: characters in, estimated tokens out ────────────────────────

def estimate_text_tokens(text: str) -> int:
    """ESTIMATE the tokens in a string: ceil(len / 4). Empty text is 0.

    Monotonic in len(text) by construction — ceil-division is non-decreasing —
    which is the one property every caller here relies on and the reason this is
    a separate function rather than an inline expression. Ceil, not floor: a
    short string that is genuinely one token should not estimate as zero.
    (`prompt_cacher.AnchorHeader.token_estimate` floors and clamps to 1 instead;
    the two differ by at most one token per string. Stated rather than glossed —
    they are two estimates, not one shared implementation.)
    """
    if not text:
        return 0
    return math.ceil(len(text) / CHARS_PER_TOKEN)


def estimate_json_tokens(obj: Any) -> int:
    """ESTIMATE the tokens of an object as the request would carry it.

    Serialized the way `prompt_cacher._canonical` serializes — sorted keys,
    no whitespace, non-ASCII kept as characters — so this module measures the
    same bytes the cacher fingerprints. `default=str` keeps the function total:
    an unserializable object in a tool payload must not raise inside a meter.
    """
    try:
        blob = json.dumps(obj, sort_keys=True, separators=(",", ":"),
                          ensure_ascii=False, default=str)
    except (TypeError, ValueError):  # pragma: no cover - default=str covers ~all
        blob = str(obj)
    return estimate_text_tokens(blob)


def estimate_message_tokens(message: Mapping[str, Any]) -> int:
    """ESTIMATE one chat message, framing included.

    The whole message dict is serialized, not just `content`: `tool_calls`
    arguments, `reasoning_content` replayed into history
    (BRAIN_REASONING_HISTORY_CHARS, settings.py:363) and `tool_call_id` are all
    real characters in the request. Counting only `content` was how the 73K-char
    turn in audit finding 5 looked small.
    """
    return estimate_json_tokens(message)


def estimate_messages_tokens(messages: Iterable[Mapping[str, Any]]) -> int:
    """ESTIMATE an assembled message list. Sum of the parts — no list overhead."""
    return sum(estimate_message_tokens(m) for m in messages)


def estimate_tools_tokens(tools: Iterable[Mapping[str, Any]]) -> int:
    """ESTIMATE the tool-schema block sent alongside the messages.

    One serialization of the whole list, not a sum per tool: the block goes on
    the wire as one JSON array, and the array's own punctuation is part of it.
    The 12 tool schemas are re-sent on EVERY round, which is exactly why this is
    its own bucket — a schema edit is paid once per round, not once per turn.
    """
    tools = list(tools)
    if not tools:
        return 0
    return estimate_json_tokens(tools)


# ── the context window: declared, or None ─────────────────────────────────────

def resolve_context_window(
    model: Optional[str] = None,
    *,
    provider: Optional[str] = None,
    config: Optional[Mapping[str, Any]] = None,
    settings_obj: Any = _UNSET,
) -> Optional[int]:
    """The model's context window in tokens, or **None when nobody declared it**.

    None is a real answer here and the only honest one when the window is not
    configured. There is deliberately NO built-in table of model → window: this
    tree's model ids (`deepseek-v4-flash`, `deepseek-v4-pro`, `claude-opus-5`,
    `gpt-4.5` — every entry of `settings.PROVIDER_CONFIG`) have no window
    recorded anywhere in the repository, and writing a plausible 128000 here
    would be precisely the unmeasured-number-as-fact failure CLAUDE.md
    documents. A caller that gets None must show "unknown", never substitute a
    default.

    Sources, in order, all of them EXPLICIT declarations:
      1. `config` — a mapping the caller passes, either {model: window} or a
         provider-config entry carrying "context_window". Tests use this; so can
         a caller that already knows.
      2. `settings.LLM_CONTEXT_WINDOW`, when that attribute exists and is > 0.
      3. `settings.PROVIDER_CONFIG[provider]["context_window"]`, when declared.
         The provider is the given one, else the one whose "model"/"model_fast"
         equals `model`, else `settings.LLM_PROVIDERS[0]`.
      4. None.

    Steps 2 and 3 read attributes that do NOT exist in settings.py today — by
    design, not by oversight. This function is written so that declaring either
    one is the whole change needed; until someone does, it returns None and the
    telemetry says "unknown", which is true.
    """
    if config is not None:
        win = _window_from_mapping(config, model)
        if win is not None:
            return win

    if settings_obj is _UNSET:
        # Lazy, and failure-tolerant: a meter must never be the reason a turn
        # cannot start. Importing settings at module scope would also read
        # ai-svc/.env at import time and cost this module its purity.
        try:
            from .settings import settings as settings_obj  # noqa: PLC0415
        except Exception:  # noqa: BLE001 - config is a convenience here
            return None
    if settings_obj is None:
        return None

    declared = _positive_int(getattr(settings_obj, "LLM_CONTEXT_WINDOW", None))
    if declared is not None:
        return declared

    providers = getattr(settings_obj, "PROVIDER_CONFIG", None)
    if not isinstance(providers, Mapping):
        return None

    name = provider or _provider_for_model(providers, model)
    if name is None:
        chain = getattr(settings_obj, "LLM_PROVIDERS", None) or []
        name = chain[0] if chain else None
    if name is None:
        return None
    entry = providers.get(name)
    if not isinstance(entry, Mapping):
        return None
    return _positive_int(entry.get("context_window"))


def _provider_for_model(providers: Mapping[str, Any], model: Optional[str]) -> Optional[str]:
    """Which provider declares this model id, by exact match on model/model_fast."""
    if not model:
        return None
    for name, cfg in providers.items():
        if not isinstance(cfg, Mapping):
            continue
        if model in (cfg.get("model"), cfg.get("model_fast")):
            return name
    return None


def _window_from_mapping(config: Mapping[str, Any], model: Optional[str]) -> Optional[int]:
    """Read a window out of a caller-supplied mapping, either shape."""
    direct = _positive_int(config.get("context_window"))
    if direct is not None:
        return direct
    if model:
        return _positive_int(config.get(model))
    return None


def _positive_int(value: Any) -> Optional[int]:
    """A window is a positive integer or it is not a window.

    0 and "" are rejected on purpose: `NAME=` in a .env yields "" rather than an
    absent key (CLAUDE.md, measured — it cost four variables), so an empty
    string must read as "not declared", never as a window of zero.
    """
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


# ── the turn-level reading ────────────────────────────────────────────────────

@dataclass(frozen=True)
class ContextEstimate:
    """One reading of the context window's composition. All token counts ESTIMATED.

    The bucket invariant, asserted by the test suite and relied on by every
    consumer: system + tools + history == pressure, with each message in exactly
    one of system/history. Nothing here overlaps anything else, and nothing here
    is a bill.
    """

    system_tokens_est: int = 0
    tools_tokens_est: int = 0
    history_tokens_est: int = 0
    reserve_tokens: int = 0          # an allowance, not an estimate and not a spend
    context_window: Optional[int] = None
    message_count: int = 0
    tool_count: int = 0
    by_role_tokens_est: Mapping[str, int] = field(default_factory=dict)
    method: str = ESTIMATOR

    @property
    def pressure_tokens_est(self) -> int:
        """The prompt side as assembled: the three buckets, and nothing else."""
        return self.system_tokens_est + self.tools_tokens_est + self.history_tokens_est

    @property
    def projected_tokens_est(self) -> int:
        """Projected peak: what is in the window plus what the reply may add."""
        return self.pressure_tokens_est + self.reserve_tokens

    @property
    def headroom_tokens_est(self) -> Optional[int]:
        """Window minus projected, or None when the window is undeclared.

        Deliberately NOT clamped at zero: a negative headroom is the single most
        useful thing this module can report, and clamping it would hide the
        turn that is about to be refused for CONTEXT_WINDOW (settings.py:366 —
        the one error class the retry ladder never retries).
        """
        if self.context_window is None:
            return None
        return self.context_window - self.projected_tokens_est

    @property
    def fill_ratio_est(self) -> Optional[float]:
        """Projected share of the window, or None when the window is undeclared."""
        if not self.context_window:
            return None
        return round(self.projected_tokens_est / self.context_window, 4)

    def as_usage_keys(self, *, include_method: bool = False) -> dict[str, Any]:
        """The three additive `usage_json` keys, spelled exactly as frozen.

        `pressure_tokens` / `projected_tokens` / `context_window` — the Wave 0
        contract fixes these names, so the `_est` suffix used everywhere else in
        this module cannot travel with them. `include_method=True` adds
        `token_estimate_method`; it is opt-in because a surprise fourth key
        would break a consumer written against the contract. Whoever surfaces
        these must print COMPOSITION_NOTE beside them.
        """
        out: dict[str, Any] = {
            "pressure_tokens": self.pressure_tokens_est,
            "projected_tokens": self.projected_tokens_est,
            "context_window": self.context_window,
        }
        if include_method:
            out["token_estimate_method"] = self.method
        return out

    def as_dict(self) -> dict[str, Any]:
        """Everything, honestly named — for a turn event or a debug surface."""
        return {
            "system_tokens_est": self.system_tokens_est,
            "tools_tokens_est": self.tools_tokens_est,
            "history_tokens_est": self.history_tokens_est,
            "pressure_tokens_est": self.pressure_tokens_est,
            "reserve_tokens": self.reserve_tokens,
            "projected_tokens_est": self.projected_tokens_est,
            "context_window": self.context_window,
            "headroom_tokens_est": self.headroom_tokens_est,
            "fill_ratio_est": self.fill_ratio_est,
            "message_count": self.message_count,
            "tool_count": self.tool_count,
            "by_role_tokens_est": dict(self.by_role_tokens_est),
            "method": self.method,
        }


def measure(
    messages: Sequence[Mapping[str, Any]],
    tools: Iterable[Mapping[str, Any]] = (),
    *,
    reserve_tokens: int = 0,
    model: Optional[str] = None,
    context_window_tokens: Any = _UNSET,
    settings_obj: Any = _UNSET,
) -> ContextEstimate:
    """Read the assembled request. Pure: nothing is sent, stored or mutated.

    `reserve_tokens` is the generation allowance for the reply — pass
    `settings.BRAIN_ROUND_MAX_TOKENS` on a loop round and
    `settings.BRAIN_ANSWER_MAX_TOKENS` on the answering round. It defaults to 0,
    which makes projected == pressure: with no allowance stated this module will
    not invent one.

    `context_window_tokens` accepts an explicit value (including None, meaning
    "unknown, and I already know that") and otherwise resolves through
    `resolve_context_window`. Passing it is what keeps a test pure.
    """
    system_tokens = 0
    history_tokens = 0
    by_role: dict[str, int] = {}
    count = 0
    for msg in messages:
        count += 1
        est = estimate_message_tokens(msg)
        role = str(msg.get("role") or "unknown")
        by_role[role] = by_role.get(role, 0) + est
        if role in _SYSTEM_ROLES:
            system_tokens += est
        else:
            history_tokens += est

    tool_list = list(tools)
    window = (
        resolve_context_window(model, settings_obj=settings_obj)
        if context_window_tokens is _UNSET
        else _positive_int(context_window_tokens)
    )

    return ContextEstimate(
        system_tokens_est=system_tokens,
        tools_tokens_est=estimate_tools_tokens(tool_list),
        history_tokens_est=history_tokens,
        reserve_tokens=max(0, int(reserve_tokens or 0)),
        context_window=window,
        message_count=count,
        tool_count=len(tool_list),
        by_role_tokens_est=by_role,
    )


# ── estimate vs measurement, side by side and never combined ──────────────────

def reconcile(estimate: ContextEstimate, usage: Any) -> dict[str, Any]:
    """Put this module's ESTIMATE next to the provider's MEASUREMENT.

    `usage` may be a `harness.prompt_cacher.CacheUsage` (read by attribute) or a
    raw provider usage dict (read by key, both cache spellings). CacheUsage is
    NOT imported — duck typing keeps this module dependency-light and its import
    clean, and `tests/test_token_meter.py` passes a real CacheUsage through to
    prove the two shapes actually agree.

    The comparison is against `prompt_tokens` — `input_tokens + cached_tokens` —
    because that is the same quantity `pressure_tokens_est` estimates. Cache
    hits do not shrink the window, only the bill, so cached tokens are inside
    this number, never beside it. `output_tokens` is absent on purpose: it is
    what the reply cost, and `reserve_tokens` is what the reply was ALLOWED, so
    comparing them would be comparing a spend to a budget.

    Returns a report. It never mutates the estimate and never averages the two:
    an estimate and a measurement do not combine into a better number.
    """
    measured_input = _int_of(usage, "input_tokens")
    measured_cached = _int_of(usage, "cached_tokens", "prompt_cache_hit_tokens")
    measured_prompt = _int_of(usage, "prompt_tokens")
    if measured_prompt is None:
        measured_prompt = (measured_input or 0) + (measured_cached or 0)
    elif measured_input is None:
        # A raw provider dict spells prompt_tokens INCLUSIVE of cache hits;
        # CacheUsage spells it exclusive. Reconstruct the disjoint pair the way
        # CacheUsage.from_usage does, so the two inputs report identically.
        measured_input = max(0, measured_prompt - (measured_cached or 0))

    estimated = estimate.pressure_tokens_est
    error = estimated - measured_prompt
    return {
        "estimated_prompt_tokens": estimated,
        "measured_prompt_tokens": measured_prompt,
        "measured_input_tokens": measured_input or 0,
        "measured_cached_tokens": measured_cached or 0,
        "error_tokens": error,
        "error_ratio": round(error / measured_prompt, 4) if measured_prompt else None,
        "method": estimate.method,
        "note": COMPOSITION_NOTE,
    }


def _int_of(usage: Any, *names: str) -> Optional[int]:
    """First of `names` present as an attribute or a key, as an int, else None.

    None means absent, and absent is not zero: `reconcile` distinguishes "the
    provider did not report a prompt total" from "it reported nothing in it".
    """
    for name in names:
        value = getattr(usage, name, None)
        if value is None and isinstance(usage, Mapping):
            value = usage.get(name)
        if value is None and isinstance(usage, Mapping):
            details = usage.get("prompt_tokens_details")
            if isinstance(details, Mapping) and name in ("cached_tokens",):
                value = details.get("cached_tokens")
        if value is not None:
            try:
                return int(value)
            except (TypeError, ValueError):
                return None
    return None
