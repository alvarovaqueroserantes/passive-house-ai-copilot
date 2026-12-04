"""BodyEPromptCacher — prefix-anchored DeepSeek context caching for the agent loop.

Pattern source: DeepSeek Harness
dsh-llm-deepseek/lib/index.js (DeepSeek chat-completions adapter),
dsh-llm/lib/index.js (call-config / request-header identity),
dsh-token-meter/lib/index.js (disjoint usage buckets).

The finding that shapes this module
----------------------------------
DeepSeek's context cache is PREFIX-BASED and AUTOMATIC: the API serves a cache
hit for any request whose leading tokens match a previously seen prefix, and
reports the saving as prompt_cache_hit_tokens in the usage block
of every streamed chunk. There is **no cache-control/anchor header to send** — the
harness adapter sends none (grep for prompt_cache|anchor|cache_control finds
only the usage mapping at index.js:932-941::

    cacheRead = usage.prompt_tokens_details?.cached_tokens
                ?? usage.prompt_cache_hit_tokens
    inputTokens = usage.prompt_tokens - cacheRead        # DISJOINT buckets

so the whole discipline is structural, and that is what this module embodies:

1. **Byte-stable envelope** — the system prompt and the catalogue's IDENTITY are
   serialized first, once, and reused verbatim while nothing in the config
   changed. Byte-identity IS the cache key; any re-order/re-format/re-emit of an
   early message silently kills the hit for the entire tail. The tool SCHEMAS
   are not in that text: they already travel as the request's own ``tools=``
   parameter, ahead of message[0] in the provider's own prefix, so inlining a
   second copy bought a duplicate and no cache (see ``build_anchor``).
2. **Append-only history** — every round appends; nothing earlier is rewritten in
   place. (The harness compacts by *range-replace with a summary*, which is the
   only sanctioned mutation — dsh-compaction.)
3. **Disjoint usage accounting** — input = prompt - cached, plus cached, output
   and reasoning as separate integers, recorded twice per turn (once when the
   usage chunk streams, once on the finalised message) so a crash cannot lose or
   double-count a turn's cost.
4. **Measurement, not hope** — the turn reports its cache-hit ratio and warns
   below a threshold (mirrors settings.COPILOT_CACHE_WARN_THRESHOLD; the live
   loop already sums prompt_cache_hit_tokens into usage["cached"], this
   module makes the prefix that produces that number observable).

What this module is NOT: it does not call the API. app/brain.py owns the
streaming call (client.chat.completions.create with
stream_options={"include_usage": True}); this module owns the envelope
identity, the drift detector, and the accounting — the pieces brain.py and the
telemetry surface consume.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

# DeepSeek documents prefix caching for prompts of at least this many tokens.
#: The prompt size below which a low cache ratio is not worth warning about.
#:
#: IT AFFECTS ONLY THE WARNING (`report()`: `warn = prompt >= min_cacheable_tokens
#: and ratio < warn_threshold`). Nothing about a request changes with it, which is
#: why it is still 1024 after the measurement below rather than adjusted to fit it.
#:
#: MEASURED 2026-09-08 on this platform's own usage records — 12 turns carrying a
#: `cached` count: 10112, 13440, 13440, 13824, 18432, 32000, 32256, 32256, 32384,
#: 40832, 92032, 94592. **One of the twelve is a multiple of 1024; all twelve are
#: multiples of 128.** So the cache's GRANULARITY is at most 128 tokens, and the
#: "1024" this file used to state as the unit is falsified by the platform's own
#: data.
#:
#: What the measurement does NOT settle is the MINIMUM prefix that can hit at all,
#: which is what this constant is about: every observed hit was over 10,000 tokens,
#: so the sample says nothing about small prompts. Lowering it on the strength of a
#: granularity measurement would be answering a different question — and the vendor
#: figure could not be read (a fetch of the pricing and cache docs returned a
#: confidently fabricated table, see `app/cost.py` for the same episode).
#:
#: To settle it: issue two requests with a shared prefix of a few hundred tokens and
#: read `prompt_cache_hit_tokens` on the second.
MIN_CACHEABLE_PREFIX_TOKENS = 1024

# Heuristic chars-per-token used only for estimating envelope size BEFORE the
# provider reports real numbers (harness estimator: CHARS_PER_TOKEN = 4).
_CHARS_PER_TOKEN = 4


# ── usage accounting (disjoint buckets) ───────────────────────────────────────

@dataclass(frozen=True)
class CacheUsage:
    """One call's usage in DISJOINT buckets (harness TokenUsage).

    input_tokens excludes cache reads, so input_tokens + cached_tokens is
    the prompt side and + output_tokens is the billing total. The provider's
    prompt_tokens INCLUDES cache hits, so the two spellings must be
    reconciled at the boundary (see from_usage).
    """

    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    reasoning_tokens: int = 0

    @property
    def prompt_tokens(self) -> int:
        """Provider-style prompt total (input + cache reads)."""
        return self.input_tokens + self.cached_tokens

    @property
    def billed_tokens(self) -> int:
        """Everything billed: input + cache reads + output."""
        return self.input_tokens + self.cached_tokens + self.output_tokens

    @property
    def hit_ratio(self) -> float:
        """Cache-hit share of the prompt side; 0.0 when there was no prompt."""
        prompt = self.prompt_tokens
        if prompt <= 0:
            return 0.0
        return self.cached_tokens / prompt

    @classmethod
    def from_usage(cls, usage: dict) -> "CacheUsage":
        """Parse an OpenAI-style usage dict, accepting both cache spellings.

        Harness adapter mapUsage() reads
        prompt_tokens_details.cached_tokens first (Anthropic-style), then
        prompt_cache_hit_tokens (DeepSeek's wire name). app/brain.py feeds it
        the per-chunk chunk.usage; this method is the single place the two
        spellings meet.
        """
        details = usage.get("prompt_tokens_details") or {}
        cached = details.get("cached_tokens")
        if cached is None:
            cached = usage.get("prompt_cache_hit_tokens") or 0
        prompt = int(usage.get("prompt_tokens") or 0)
        completion = int(usage.get("completion_tokens") or 0)
        comp_details = usage.get("completion_tokens_details") or {}
        reasoning = int(comp_details.get("reasoning_tokens") or 0)
        return cls(
            input_tokens=max(0, prompt - int(cached or 0)),
            output_tokens=completion,
            cached_tokens=int(cached or 0),
            reasoning_tokens=reasoning,
        )

    def __add__(self, other: "CacheUsage") -> "CacheUsage":
        return CacheUsage(
            input_tokens=self.input_tokens + other.input_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
            cached_tokens=self.cached_tokens + other.cached_tokens,
            reasoning_tokens=self.reasoning_tokens + other.reasoning_tokens,
        )


# ── the byte-stable envelope ──────────────────────────────────────────────────

@dataclass(frozen=True)
class AnchorHeader:
    """The request envelope that MUST stay byte-identical across rounds.

    text is the serialized envelope (system prompt, then the catalogue's
    fingerprint, then the graph brief) — the literal content of message[0] on
    every request. fingerprint is its sha256: DeepSeek's cache key in practice,
    and the value BodyEPromptCacher uses to detect drift.

    tools_hash is the sha256 of the canonical catalogue JSON, computed from the
    schemas themselves and NOT from `text`. It is the change-detector: a
    catalogue edit moves it, it is written into `text` as one line, and
    `_request_header` reports it on `done` beside the anchor fingerprint.
    """

    version: str
    text: str
    tools_hash: str
    graph_brief_hash: str = ""
    fingerprint: str = field(default="")

    @property
    def token_estimate(self) -> int:
        """Heuristic envelope size (chars/4), pre-provider sanity check."""
        return max(1, len(self.text) // _CHARS_PER_TOKEN)

    def __post_init__(self) -> None:
        if not self.fingerprint:
            object.__setattr__(self, "fingerprint", _sha256(self.text))


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _canonical(data: Any) -> str:
    """Deterministic serialization — same input always yields the same bytes."""
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


class BodyEPromptCacher:
    """Envelope identity + drift detection + per-turn cache accounting.

    Usage
    -----
    cacher = BodyEPromptCacher()
    anchor = cacher.build_anchor(tools=TOOLS, graph_brief=brief)   # once/turn
    ... brain appends rounds to messages; nothing earlier is mutated ...
    usage = cacher.record(round_usage_dict)                        # per round
    cacher.report()  # -> {"prompt": ..., "cached": ..., "hit_ratio": ...,
                     #     "warn": bool, "advice": str}
    """

    def __init__(
        self,
        *,
        anchor_version: str = "phcopilot-v1",
        warn_threshold: Optional[float] = None,
        min_cacheable_tokens: int = MIN_CACHEABLE_PREFIX_TOKENS,
    ) -> None:
        self.anchor_version = anchor_version
        # Mirror of settings.COPILOT_CACHE_WARN_THRESHOLD (0.3); overridable so
        # tests and the A/B battery can tune it without touching the process env.
        if warn_threshold is None:
            try:
                from ..settings import settings

                warn_threshold = settings.COPILOT_CACHE_WARN_THRESHOLD
            except Exception:  # pragma: no cover - settings is importable in the app
                warn_threshold = 0.3
        self.warn_threshold = float(warn_threshold)
        self.min_cacheable_tokens = int(min_cacheable_tokens)
        self._anchor: Optional[AnchorHeader] = None
        self._total = CacheUsage()

    # ── envelope ────────────────────────────────────────────────────────────

    def build_anchor(self, *, tools: Iterable[dict], graph_brief: str = "",
                     system_text: str = "") -> AnchorHeader:
        """Serialize the byte-stable envelope: system, catalogue id, then the brief.

        graph_brief is the per-file, per-turn summary (KPI values, sheet
        structure) — constant for the whole turn, and hash-tagged so a graph
        recompile changes the prefix DELIBERATELY, never accidentally.
        system_text is the platform's own system prompt, embedded verbatim
        under a stable versioned header — so enabling the anchor never rewrites
        the doctrine the prompt already carries (brain.py SYSTEM stays intact).

        THE CATALOGUE IS NAMED HERE, NEVER INLINED — and this used to be the
        other way round. Measured on 2026-09-17 with the full 35-schema, web-on
        file-mode catalogue: the canonical tool JSON was 32,438 characters
        (~8,110 tokens) of a 38,995-character anchor, i.e. **83 % of message[0]
        was tool JSON**. The SAME catalogue already goes on the wire as the
        request's own `tools=` parameter, which sits ahead of message[0] in the
        provider's prefix and is measurably part of what it caches: removing
        `tools=` in an earlier experiment made DeepSeek emit its raw chat
        template AND dropped the final round's cache hit to 7.5 % against
        99.7 % mid-turn (see the comment on the `tools=` argument in
        `brain.py`). A second copy inside the system text therefore bought a
        duplicated 8 k tokens per request, re-sent every round, and no cache
        that the first copy was not already providing.

        What survives is the catalogue's IDENTITY: `tools_hash`, computed from
        the same canonical JSON, written as one line. So a catalogue change
        still moves the anchor fingerprint — a deliberate, one-line, one-hash
        invalidation, exactly like `graph_brief_hash` and the version header —
        and the 8 k tokens it used to cost are gone.
        """
        system = system_text or _SYSTEM_ANCHOR.format(version=self.anchor_version)
        tool_list = list(tools)
        tools_json = _canonical(tool_list)
        tools_hash = _sha256(tools_json)
        graph_brief_hash = _sha256(graph_brief) if graph_brief else ""
        text = "\n".join(
            (
                system,
                f"# TOOLS: {len(tool_list)} declared for this turn, catalog "
                f"{tools_hash} — the schemas are on the request itself, in "
                "canonical order; they are not repeated here.",
                "# GRAPH BRIEF (per-file, per-turn)",
                graph_brief or "(none)",
            )
        )
        self._anchor = AnchorHeader(
            version=self.anchor_version,
            text=text,
            tools_hash=tools_hash,
            graph_brief_hash=graph_brief_hash,
        )
        return self._anchor

    def anchor(self) -> AnchorHeader:
        if self._anchor is None:
            raise RuntimeError("BodyEPromptCacher.build_anchor() must run before anchor()")
        return self._anchor

    def prefix_fingerprint(self, messages: list[dict]) -> str:
        """sha256 of the request prefix = envelope + every message before the last.

        Used for drift detection: the LAST message is the new content of this
        round, so the cacheable prefix is everything before it. Two consecutive
        rounds must produce fingerprints where round N's prefix is a strict
        ancestor of round N+1's — anything else means an earlier message was
        rewritten and the cache was invalidated.
        """
        if not messages:
            return self.anchor().fingerprint
        prefix = [m for m in messages[:-1]]
        return _sha256(self.anchor().fingerprint + "|" + _canonical(prefix))

    def full_fingerprint(self, messages: list[dict]) -> str:
        """sha256 of the envelope + the ENTIRE message list.

        The append-stability invariant: round N+1's prefix_fingerprint
        (everything before its new last message) must equal round N's
        full_fingerprint (everything round N had). This is the exact
        condition DeepSeek's prefix cache needs to hit.
        """
        return _sha256(self.anchor().fingerprint + "|" + _canonical(messages))

    def check_drift(self, prev_prefix: str, cur_prefix: str) -> Optional[str]:
        """One-line warning when the cacheable prefix changed between rounds.

        A changed prefix is almost always a rewritten earlier message (a tool
        result edited in place, a system prompt rebuilt with a timestamp, a
        reordered history). It is not an error — DeepSeek will simply miss the
        cache — but it is exactly the silent cost this module exists to surface.
        """
        if prev_prefix == cur_prefix:
            return None
        return (
            "prefix drift: the cacheable prefix changed between rounds — "
            "DeepSeek will treat this request as a cache miss. Mutate history "
            "only by appending; never rewrite an earlier message."
        )

    # ── accounting ──────────────────────────────────────────────────────────

    def record(self, usage: dict | CacheUsage) -> CacheUsage:
        """Add one round's usage.

        Callers record twice per turn when the provider streams a usage chunk
        AND reports it on the finalised message — replacing, never adding, for
        the same round (the harness replaces per turn/step; this accumulator is
        additive by design, so callers that observe the same round twice must
        swap, not add).
        """
        cu = usage if isinstance(usage, CacheUsage) else CacheUsage.from_usage(usage)
        self._total = self._total + cu
        return cu

    def report(self) -> dict:
        """Turn-level totals + hit ratio + warning/advice for the done event."""
        ratio = self._total.hit_ratio
        prompt = self._total.prompt_tokens
        warn = prompt >= self.min_cacheable_tokens and ratio < self.warn_threshold
        out: dict[str, Any] = {
            "prompt": prompt,
            "input": self._total.input_tokens,
            "completion": self._total.output_tokens,
            "cached": self._total.cached_tokens,
            "reasoning": self._total.reasoning_tokens,
            "cache_hit_ratio": round(ratio, 4),
            "warn": warn,
        }
        if warn:
            out["advice"] = self.advice(ratio)
        return out

    def advice(self, ratio: float) -> str:
        """The one-line advice the telemetry surface shows when hits are low."""
        if ratio >= self.warn_threshold:
            return ""
        return (
            f"cache hit ratio {ratio:.0%} below the {self.warn_threshold:.0%} threshold — "
            "keep the system prompt, tool schemas and graph brief byte-stable and "
            "append-only across rounds; check BodyEPromptCacher.check_drift() output."
        )


#  The system anchor header. Versioned so a deliberate change of doctrine is a
#  deliberate cache invalidation — one line, one hash flip.
_SYSTEM_ANCHOR = (
    "Passive House Copilot — Passive House engineering copilot (anchor {version}).\n"
    "Numbers come from the engine, never invented: every figure must resolve to "
    "an Evidence Ref already published on the stream. Answer in the language of "
    "the user's question. Do not restate tool payloads; reason from them."
)
