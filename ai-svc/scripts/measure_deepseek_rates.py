"""A3.1 — derive DeepSeek's rates from the balance, because the rate card cannot be read.

WHY THIS EXISTS. `app/cost.py` carries a July 2026 price table that nobody has
verified, and it says so in its own docstring: a fetch of
`api-docs.deepseek.com/quick_start/pricing` produced a confident table on the
first read and "not stated" on the second, so **the table was generated, not
read**, and a third-party site disagreed with itself by 1.5-2.3x. The unit's
stated remedy is to reconcile a day of `usage_json` against the invoice, which
needs a console login this process does not have.

There is a better ground truth available to a program: **the provider's own
accounting**. `GET /user/balance` reports USD to two decimals. Spend a KNOWN
number of tokens of a KNOWN kind, read the balance either side, and the rate
falls out of the subtraction. That is the provider billing itself, not a web page
about billing.

    python ai-svc/scripts/measure_deepseek_rates.py --model deepseek-v4-pro --mode prompt
    python ai-svc/scripts/measure_deepseek_rates.py --model deepseek-v4-pro --mode cached
    python ai-svc/scripts/measure_deepseek_rates.py --model deepseek-v4-pro --mode completion

THREE MODES, because three rates have to be separated and any run that mixes them
measures a blend nobody can untangle afterwards:

* `prompt`     — a large unique prompt, `max_tokens=1`. Aborts if the provider
                 reports ANY cache hit.
* `cached`     — the SAME large prompt sent repeatedly, so everything after the
                 first request is a hit. The first request is excluded from the
                 arithmetic and its cost is subtracted at the measured miss rate.
* `completion` — a small prompt and a large `max_tokens`, run on several parallel
                 streams because generation is limited by tokens/second and one
                 stream needs forty minutes to spend a readable amount.

WHAT IT CONTROLS FOR:

* **Balance lag** — polled until it moves, not read once and assumed current.
* **Resolution** — the balance has 1-cent granularity, so every result carries
  the USD-per-1M that one cent represents for that run. A ratio of 1.08 means
  nothing if the bar is +/- 0.10, and the bar is printed next to the ratio.
* **The hour** — a rate measured at 02:00 and one measured at 14:00 are allowed
  to differ, so the UTC hour is recorded with every result. What this does NOT
  do is tell you WHICH hours are discounted: that needs runs spread across a day
  and compared. `cost.py` originally claimed its measurements fell "outside the
  published window" while having sourced no window at all — the same defect the
  file exists to prevent, committed in the sentence describing it. The fix was
  to state what is known (the hour) and stop.

SPENDS REAL MONEY, which is the point. `--usd` bounds it.
"""
from __future__ import annotations

import argparse
import concurrent.futures as futures
import json
import os
import random
import string
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "ai-svc"))

BALANCE_URL = "https://api.deepseek.com/user/balance"

#: The balance is reported to the cent, so this is the width of every measurement.
BALANCE_RESOLUTION_USD = 0.01


def _balance() -> float:
    req = urllib.request.Request(
        BALANCE_URL,
        headers={"Authorization": "Bearer " + os.environ["DEEPSEEK_API_KEY"],
                 "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as fh:
        body = json.load(fh)
    for info in body.get("balance_infos", []):
        if info.get("currency") == "USD":
            return float(info["total_balance"])
    raise SystemExit(f"no USD balance in {body}")


#: How long the balance must hold still before a reading is taken as final.
#:
#: THE DEFECT THIS CONSTANT EXISTS TO PREVENT, measured 2026-09-10. The first
#: version of this script returned as soon as the balance CHANGED, and reported a
#: DeepSeek prompt rate 3x below the table — a finding that was simply a partial
#: debit. Polled every 15 s afterwards, the balance sat unchanged for **75
#: seconds** and then dropped another $0.19. The provider settles a burst in
#: stages, so "it moved" and "it finished moving" are different events and only
#: the second one is a measurement.
SETTLE_QUIET_S = 180.0


def _wait_until_settled(before: float, timeout_s: float,
                        quiet_s: float = SETTLE_QUIET_S) -> tuple[float, float, bool]:
    """Poll until the balance has held still for `quiet_s`.

    Returns (balance, seconds waited, settled). `settled` is False when the
    timeout arrived first — the caller must treat that reading as a LOWER BOUND
    on the spend and therefore as a lower bound on the derived rate, never as
    the rate.
    """
    started = time.monotonic()
    current = before
    last_change = time.monotonic()
    while True:
        now = _balance()
        if now != current:
            current = now
            last_change = time.monotonic()
        quiet = time.monotonic() - last_change
        if current != before and quiet >= quiet_s:
            return current, time.monotonic() - started, True
        if time.monotonic() - started > timeout_s:
            return current, time.monotonic() - started, False
        time.sleep(10.0)


def _filler(approx_tokens: int) -> str:
    """Text with no structure a tokenizer can compress, unique on every call.

    Random words rather than a repeated one: a repeated string is far fewer
    tokens than it looks, and the whole measurement is a token count.
    """
    words = ["".join(random.choices(string.ascii_lowercase, k=random.randint(3, 9)))
             for _ in range(int(approx_tokens * 0.8))]
    return " ".join(words)


def _usage(u) -> tuple[int, int, int]:
    return (u.prompt_tokens, u.completion_tokens,
            getattr(u, "prompt_cache_hit_tokens", 0) or 0)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--model", default="deepseek-v4-pro")
    ap.add_argument("--mode", default="prompt",
                    choices=("prompt", "cached", "completion"))
    ap.add_argument("--usd", type=float, default=0.20, help="spend ceiling")
    ap.add_argument("--prompt-tokens", type=int, default=50_000)
    ap.add_argument("--completion-tokens", type=int, default=4_000)
    ap.add_argument("--requests", type=int, default=0,
                    help="0 = size the burst from --usd and the current table")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--timeout", type=float, default=240.0)
    ap.add_argument("--known-prompt-rate", type=float, default=0.0,
                    help="USD/1M for a cache MISS, from a previous `prompt` run. "
                         "The corrections below subtract non-target tokens, and "
                         "subtracting them at the table's rate would carry the "
                         "table's error into the answer — which is the whole "
                         "thing this script exists to remove.")
    ap.add_argument("--known-completion-rate", type=float, default=0.0,
                    help="USD/1M for completion, from a previous `completion` run")
    args = ap.parse_args()

    from app.settings import settings  # noqa: F401 — loads .env
    from app import cost as C
    from openai import OpenAI

    table = C._PRICING.get(args.model)
    if not table:
        raise SystemExit(f"{args.model} is not in cost._PRICING")
    #: The rates used to subtract NON-target tokens. Measured where given.
    correction = {
        "prompt": args.known_prompt_rate or table["prompt"],
        "completion": args.known_completion_rate or table["completion"],
    }
    corrections_measured = bool(args.known_prompt_rate and args.known_completion_rate)

    client = OpenAI(api_key=os.environ["DEEPSEEK_API_KEY"],
                    base_url="https://api.deepseek.com")

    # Sized from the CURRENT table. If the table is wrong the spend is wrong in
    # the same proportion, which is exactly why `--usd` is a ceiling.
    if args.mode == "completion":
        per = args.completion_tokens * table["completion"] / 1e6
    else:
        per = args.prompt_tokens * table["prompt"] / 1e6
    requests = args.requests or max(2, int(args.usd / per))

    print(f"{args.model} | mode={args.mode} | {requests} requests | "
          f"~${requests * per:.3f} at the current (unverified) table", flush=True)

    before = _balance()
    started = datetime.now(timezone.utc)
    print(f"balance before: ${before:.2f}  ({started:%Y-%m-%d %H:%M} UTC)", flush=True)

    prompt_tokens = completion_tokens = cache_hits = 0
    first_request_prompt = 0

    if args.mode == "completion":
        # A SMALL prompt so the completion rate is not swamped, and parallel
        # streams so a readable amount of money is spent this decade.
        def one(_i: int):
            r = client.chat.completions.create(
                model=args.model, max_tokens=args.completion_tokens,
                extra_body={"thinking": {"type": "disabled"}},
                messages=[{"role": "user", "content":
                           "Write a long, plain description of the water cycle. "
                           f"Do not stop early. Seed {random.random()}."}])
            return _usage(r.usage)

        with futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
            for i, (p, c, h) in enumerate(pool.map(one, range(requests))):
                prompt_tokens += p
                completion_tokens += c
                cache_hits += h
                print(f"  {i + 1}/{requests} in={p} out={c}", flush=True)
    else:
        # `cached` reuses ONE body so every request after the first is a hit;
        # `prompt` makes a fresh one each time so none is.
        shared = _filler(args.prompt_tokens)
        for i in range(requests):
            body = shared if args.mode == "cached" else _filler(args.prompt_tokens)
            r = client.chat.completions.create(
                model=args.model, max_tokens=1,
                extra_body={"thinking": {"type": "disabled"}},
                messages=[{"role": "user", "content": f"{body}\n\nReply: x"}])
            p, c, h = _usage(r.usage)
            if i == 0:
                first_request_prompt = p
            prompt_tokens += p
            completion_tokens += c
            cache_hits += h
            print(f"  {i + 1}/{requests} in={p} out={c} cache_hit={h}", flush=True)

    if args.mode == "prompt" and cache_hits:
        raise SystemExit(
            f"{cache_hits} prompt tokens HIT the prefix cache, so this run "
            f"measures a blend of the hit and miss rates and cannot be "
            f"untangled. The preambles are random per call — re-run.")
    if args.mode == "cached" and cache_hits < prompt_tokens * 0.5:
        raise SystemExit(
            f"only {cache_hits} of {prompt_tokens} prompt tokens hit the cache. "
            f"The provider did not cache the shared prefix, so there is no hit "
            f"rate to measure here.")

    after, waited, settled = _wait_until_settled(before, args.timeout)
    spent = round(before - after, 6)
    print(f"balance after: ${after:.2f} (waited {waited:.0f}s, "
          f"settled={settled}) -> ${spent:.2f}", flush=True)

    result = {
        "model": args.model,
        "mode": args.mode,
        "utc_hour": started.hour,
        "measured_at": started.isoformat(timespec="seconds"),
        "requests": requests,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "cache_hit_tokens": cache_hits,
        "usd_spent": spent,
        "settled": settled,
    }
    if not settled:
        result["warning"] = (
            "the balance was still moving when --timeout expired. Every number "
            "below is a LOWER BOUND, not a rate. Raise --timeout and re-run.")
    if spent <= 0:
        result["verdict"] = ("the balance did not move: it lags beyond --timeout, "
                             "or the spend was under a cent. Send more tokens.")
        print(json.dumps(result, indent=2))
        return 1

    if args.mode == "prompt":
        billable = prompt_tokens
        other = completion_tokens * correction["completion"] / 1e6
        key = "prompt"
    elif args.mode == "cached":
        # The first request paid the MISS rate for its whole prompt; only the
        # rest are hits. Subtract that request at the table's miss rate — and
        # report it, because if the miss rate is itself wrong this correction is
        # wrong too, and its size says how much that could matter.
        billable = cache_hits
        other = (first_request_prompt * correction["prompt"] / 1e6
                 + completion_tokens * correction["completion"] / 1e6)
        result["subtracted_first_request_usd"] = round(other, 4)
        key = "cached"
    else:
        billable = completion_tokens
        other = prompt_tokens * correction["prompt"] / 1e6
        result["subtracted_prompt_usd"] = round(other, 4)
        key = "completion"

    derived = (spent - other) / billable * 1e6
    result["derived_usd_per_1m"] = round(derived, 4)
    result["table_usd_per_1m"] = table[key]
    result["ratio_to_table"] = round(derived / table[key], 3) if table[key] else None
    result["resolution_usd_per_1m"] = round(
        BALANCE_RESOLUTION_USD / billable * 1e6, 4)
    result["corrections_from_measured_rates"] = corrections_measured
    if not corrections_measured and other > spent * 0.05:
        result["warning"] = (
            f"${other:.4f} of the ${spent:.2f} was subtracted at the UNVERIFIED "
            f"table rate, which is more than 5 % of the spend. Pass "
            f"--known-prompt-rate/--known-completion-rate from a settled run.")
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
