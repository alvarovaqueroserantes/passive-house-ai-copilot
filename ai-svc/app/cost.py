"""Token cost for the copilot's LLM usage, per model.

WHAT THIS FIXES (2026-09-08)
----------------------------
The loop runs research rounds on the LOOP model and the final answering round on the
ANSWER model — flash for the work, pro for the deliverable. Every one of those tokens
landed in one flat bucket, and this module billed the bucket at a single rate,
defaulting to ``deepseek-v4-pro`` whenever the record named no model.

Measured on the live database before the fix: **12 usage records, none carrying a
model name**, 667,083 prompt / 52,396 completion / 425,600 cached tokens. Billed as
pro that is $0.2710; the same tokens at flash rates are $0.0544. So a reported turn
cost could be wrong by **4.98x**, always overstating, and nothing in the record could
show which rounds ran on which model.

``brain._record_usage`` now accumulates ``usage["by_model"]`` and ``cost_for_usage``
below iterates it. The totals are unchanged, so every other reader is untouched.

THE PRICES BELOW ARE MEASURED, 2026-09-10
-----------------------------------------
They used to be July 2026 figures nobody had checked, and this file said so: a
fetch of ``api-docs.deepseek.com/quick_start/pricing`` produced a confident table
on the first read and "not stated" on the second, so **the table was generated,
not read**. The unit's stated remedy was to reconcile a day of ``usage_json``
against the invoice, which needs a console login.

**A program has a better ground truth: the provider billing itself.**
``GET /user/balance`` reports USD to the cent. Spend a known number of tokens of
a known kind, read the balance either side, and the rate is the subtraction.
``ai-svc/scripts/measure_deepseek_rates.py`` does exactly that, isolating one
rate per run — a unique prompt for the miss rate, one repeated prompt for the hit
rate, a tiny prompt with a large ``max_tokens`` for completion.

**AND THE FIRST TWO RUNS WERE WRONG, which is why the script waits for quiet.**
It originally returned as soon as the balance CHANGED and reported a prompt rate
3x BELOW the table. Polled afterwards, the balance sat still for 75 seconds and
then dropped again: the provider settles a burst in stages, so "it moved" and "it
finished moving" are different events. Every number below comes from a run that
held still for 180 s first, and the JSON records ``settled: true``.

Measured on ``deepseek-v4-pro`` and ``deepseek-v4-flash``, USD per 1M tokens.
The +/- is the one-cent balance resolution over that run's token count:

    pro    prompt (miss)   1.321 +/- 0.024    was 0.55    2.40x low
    pro    cached (hit)    0.067 +/- 0.008    was 0.055   1.22x low
    pro    completion      3.902 +/- 0.355    was 2.19    1.78x low
    flash  prompt (miss)   0.297 +/- 0.014    was 0.14    2.12x low
    flash  cached (hit)    0.005 +/- 0.003    was 0.014   2.6x HIGH
    flash  completion      1.240 +/- 0.113    was 0.28    4.43x low

**The old table understated a real turn by about 2.25x.** Against the 15 turns in
this machine's database (802,719 prompt and 65,463 completion tokens), it billed
$0.585 where the measured rates give $1.316. The review that opened this work
called the displayed cost "ficcion"; this is how much.

WHAT IS STILL NOT MEASURED, and the honest version of it is narrower than the
first draft of this paragraph claimed. **Every rate above was measured between
06:00 and 07:00 UTC.** That is the whole of what is known about when.

This file originally said those hours were "outside the published discount
window", which asserted a window nobody here has sourced — the same defect the
paragraph above describes about the prices themselves, committed in the sentence
that describes it. DeepSeek has had discounted hours at various times; what they
are today, and whether 06:00-07:00 falls inside or outside them, is UNKNOWN in
this repository.

So ``OFF_PEAK_MEASURED`` means only "nobody has checked whether the rate varies
by hour", and the table above is "the rate at 06:00-07:00 UTC" rather than "the
peak rate". Do NOT assume a turn is priced at worst case: it might equally be
priced at a discount that does not apply at 14:00.

**How to settle it, and it is not "run it inside the window".** Run
``scripts/measure_deepseek_rates.py`` at several hours spread across a day and
compare. If the derived rate moves, the hours where it moves ARE the window, and
they will have been measured rather than recalled. If it does not move, there is
no window to model and this flag can go.

THE HOUR, MEASURED (2026-09-29, 21:47-22:09 UTC, a Tuesday)
----------------------------------------------------------
The paragraphs above are kept because they say what was not known. What settled
it is the same script, run at an hour far from 06:00:

    flash  prompt (miss)   0.1522 +/- 0.0035   0.512x the 06:00 rate
    pro    prompt (miss)   0.6606 +/- 0.0079   0.500x the 06:00 rate
    flash  completion      0.565  +/- 0.044    0.455x the 06:00 rate

The completion run stopped short (229k of the 480k tokens asked for, $0.13), so
its bar is wide; with the 06:00 run's own +/- 0.113 the ratio spans roughly
0.39-0.54, and the provider's published off-peak output price, 0.60, sits inside
this run's bar. Half is the reading all three runs agree on.

So the rate DOES vary by hour, by one half, on both models. DeepSeek's page
(read 2026-09-29) publishes the same thing: full price 01:00-04:00 and 06:00-10:00
UTC Monday to Friday, half price otherwise, and Chinese public holidays are also
discounted. The page was READ this time, not trusted: two measured hours sit on
the two sides it names — 06:00 full, 21:00 half — and the ratio is the one it
states. What is NOT measured is every other hour; `PEAK_HOURS_UTC` takes the
published boundaries between the two measured points, and the cache-hit discount
is taken from the page's uniform 50 % rather than from a third run (its absolute
size is under a cent per turn).

The 06:00 rows were measured on 2026-09-10 under ``deepseek-v4-flash``, the day
DeepSeek retired V4-Flash and began serving V4.1-Flash under that name, and which
of the two answered that morning is not recorded. So the full-price Flash row was
measured again under the current name, inside the window, the next morning:

    flash  prompt (miss)   0.3009 +/- 0.0035   2026-09-30 06:51 UTC, a Wednesday

1.013x the table, and the 21:47 run is 0.506x of it: the row holds for the model
served today, and the discount is a half measured on one model name at both hours.

The cache-hit price stays a per-model PRICE rather than a hard-coded 10% of the
prompt rate, and the measurement is why that mattered: the real ratios are 5.1%
for pro and 1.8% for flash, so one constant would have been wrong for both.
"""
from __future__ import annotations

from datetime import datetime, timezone

#: The date the price table was last checked against the provider's own accounting.
#: ``None`` means nobody has, and ``rates_are_verified()`` reports that to `/health`
#: rather than letting an unverified figure travel as if it were settled.
#:
#: Set by measurement, not by reading a page: see the module docstring and
#: ``ai-svc/scripts/measure_deepseek_rates.py``. The DeepSeek rows are measured;
#: the Anthropic and OpenAI rows are NOT, and neither provider is configured on
#: any deployment, which is why one date covers the file rather than one per row.
PRICES_VERIFIED_ON: str | None = "2026-09-29"

#: Whether anyone has measured how the rate varies BY HOUR. True since
#: 2026-09-29, and exactly as far as the section "THE HOUR, MEASURED" of the
#: module docstring says: two hours, three rates, and the published window
#: taken as the boundary between them.
OFF_PEAK_MEASURED: bool = True

#: DeepSeek's full-price hours, UTC, as ``[start, end)`` hour pairs, Monday to
#: Friday. Everything else is discounted. The hours are the provider's published
#: window; what was MEASURED is that 06:00 is inside it and 21:00 is not (see
#: the module docstring). Chinese public holidays are also discounted, and they
#: are not modelled: a turn on one is billed at the full rate, which overstates.
PEAK_HOURS_UTC: tuple[tuple[int, int], ...] = ((1, 4), (6, 10))

#: The multiplier applied outside `PEAK_HOURS_UTC`, per model. Only models whose
#: discount was measured are here; any other model is always billed at its table
#: rate, whatever the hour.
OFF_PEAK_FACTOR: dict[str, float] = {
    "deepseek-flash": 0.5,
    "deepseek-v4-flash": 0.5,
    "deepseek-v4-pro": 0.5,
}

#: Pricing in USD per 1M tokens.
#:
#: ``cached`` is the price of an input token that HIT the provider's prefix cache. It
#: used to be modelled as a flat 10% of ``prompt`` for every model, which is a
#: guess wearing the shape of a fact; a cache-hit rate belongs to a model's rate card
#: like any other price. Where a real hit rate is unknown, it is spelled out as the
#: old 10% assumption rather than hidden inside the arithmetic.
#:
#: SOURCE AND DATE: carried forward from the July 2026 table in this file. See the
#: module docstring for why they were not refreshed on 2026-09-08 and what settles it.
_PRICING: dict[str, dict[str, float]] = {
    # DeepSeek — MEASURED 2026-09-10 from the balance, peak hours (06-07 UTC).
    # See the module docstring for the method and the error bars. These are the
    # FULL-PRICE rates; `OFF_PEAK_FACTOR` scales them outside `PEAK_HOURS_UTC`.
    "deepseek-v4-pro": {"prompt": 1.321, "completion": 3.902, "cached": 0.067},
    # `deepseek-flash` is the model name since 2026-09-10 (V4.1-Flash). The old
    # name is still accepted, served by the same model and billed at the same
    # price, so records written under it keep pricing; see the docstring.
    "deepseek-flash": {"prompt": 0.297, "completion": 1.240, "cached": 0.005},
    "deepseek-v4-flash": {"prompt": 0.297, "completion": 1.240, "cached": 0.005},
    # NOT measured, and neither provider is configured anywhere. Carried forward
    # from the July 2026 table so a stray record still prices to something, and
    # named here as unverified so nobody reads the file's `PRICES_VERIFIED_ON`
    # as covering them.
    "claude-sonnet-5-20251001": {"prompt": 3.00, "completion": 15.00, "cached": 0.300},
    "claude-fable-5": {"prompt": 0.50, "completion": 2.50, "cached": 0.050},
    "gpt-4.5": {"prompt": 2.50, "completion": 10.00, "cached": 0.250},
}

#: The models whose rates came from a settled balance measurement rather than
#: from a page. `rates_are_verified()` is file-wide; this is per model, because
#: an answer that says "verified" about an OpenAI record would be false.
MEASURED_MODELS: frozenset[str] = frozenset(
    {"deepseek-v4-pro", "deepseek-flash", "deepseek-v4-flash"})

#: The model a record with no model name is billed as.
#:
#: Named rather than inlined at three call sites, because it is the assumption that
#: made the 4.98x error: the most EXPENSIVE model was the silent default, so every
#: unlabelled record — which was all of them — was billed at the top rate.
LEGACY_MODEL = "deepseek-v4-pro"


def known_models() -> tuple[str, ...]:
    """The models this table can price. Anything else costs 0.0 and says so."""
    return tuple(_PRICING)


def rates_are_verified() -> bool:
    """Whether anyone has checked these prices against the provider's rate card."""
    return PRICES_VERIFIED_ON is not None


def is_peak(at: float | None) -> bool:
    """Whether an epoch second falls in DeepSeek's full-price hours.

    ``None`` — a record that does not say when it ran, which is every record
    written before 2026-09-29 — is treated as full price. That overstates a turn
    that happened to run at night, and it is the only choice that cannot make a
    reported cost smaller than what was billed.
    """
    if at is None:
        return True
    when = datetime.fromtimestamp(float(at), tz=timezone.utc)
    if when.weekday() >= 5:
        return False
    return any(start <= when.hour < end for start, end in PEAK_HOURS_UTC)


def cost_for(model: str, prompt_tokens: int, completion_tokens: int,
             cached_tokens: int = 0, *, at: float | None = None) -> float:
    """USD for one model's tokens. Returns 0.0 for a model not in the table.

    Zero for an unknown model is deliberate and is NOT the same as free: it is "this
    module cannot price that", and `total_cost` reports it separately rather than
    letting an unpriced model silently reduce a total.

    ``at`` is when the tokens were spent (epoch seconds). Outside `PEAK_HOURS_UTC`
    a model in `OFF_PEAK_FACTOR` is billed at that fraction of its table rate;
    ``at=None`` is full price — see `is_peak`.
    """
    tier = _PRICING.get(model)
    if not tier:
        return 0.0
    cached = max(0, min(cached_tokens, prompt_tokens))
    fresh = prompt_tokens - cached
    prompt_cost = (fresh * tier["prompt"] + cached * tier["cached"]) / 1_000_000
    completion_cost = completion_tokens * tier["completion"] / 1_000_000
    factor = 1.0 if is_peak(at) else OFF_PEAK_FACTOR.get(model, 1.0)
    return round((prompt_cost + completion_cost) * factor, 6)


def cost_for_usage(usage: dict) -> float:
    """USD for one turn, priced PER MODEL.

    Prefers ``usage["by_model"]`` — the split `brain._record_usage` records — and
    falls back to the flat totals under ``usage["model"]`` (or `LEGACY_MODEL`) for
    records written before 2026-09-08, which is every record that existed then.

    Priced at the hour in ``usage["priced_at"]`` (epoch seconds, written by
    `brain._record_usage` on a turn's first usage report). A whole turn is priced
    at the hour it began: one that straddles the boundary is off by the share of
    its tokens spent after it, which is the price of keeping ``by_model``'s shape.
    """
    if not isinstance(usage, dict):
        return 0.0
    at = usage.get("priced_at")
    at = float(at) if isinstance(at, (int, float)) and not isinstance(at, bool) else None
    by_model = usage.get("by_model")
    if isinstance(by_model, dict) and by_model:
        return round(sum(
            cost_for(model,
                     int(t.get("prompt", 0) or 0),
                     int(t.get("completion", 0) or 0),
                     int(t.get("cached", 0) or 0), at=at)
            for model, t in by_model.items() if isinstance(t, dict)), 6)
    return cost_for(
        usage.get("model") or LEGACY_MODEL,
        int(usage.get("prompt", 0) or 0),
        int(usage.get("completion", 0) or 0),
        int(usage.get("cached", 0) or 0),
        at=at,
    )


def unpriced_models(usage: dict) -> list[str]:
    """Models in this record that the table cannot price, so a zero is explainable."""
    if not isinstance(usage, dict):
        return []
    by_model = usage.get("by_model")
    names = list(by_model) if isinstance(by_model, dict) and by_model else [
        usage.get("model") or LEGACY_MODEL]
    return sorted({str(n) for n in names if str(n) not in _PRICING})


def total_cost(messages: list[dict]) -> float:
    """Aggregate token cost across all messages in a conversation."""
    total = 0.0
    for m in messages:
        tokens = m.get("tokens")
        if isinstance(tokens, dict):
            # The message's own `model` column is the fallback identity for a record
            # whose token blob predates `by_model`.
            if "by_model" not in tokens and "model" not in tokens and m.get("model"):
                tokens = {**tokens, "model": m["model"]}
            total += cost_for_usage(tokens)
        elif isinstance(tokens, (int, float)) and tokens > 0:
            # legacy: single number = completion tokens for the legacy model
            total += cost_for(LEGACY_MODEL, 0, int(tokens))
    return round(total, 6)
