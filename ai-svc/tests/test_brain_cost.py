"""What a turn cost, per model (A3.1, 2026-09-08).

THE DEFECT, MEASURED BEFORE THE FIX
------------------------------------
The agent loop runs research rounds on the LOOP model and the final answering round
on the ANSWER model — flash for the work, pro for the deliverable
(``brain.py``: ``model=answer_model if last_round else model``). Every one of those
tokens landed in one flat ``usage`` dict, and ``cost.py`` billed the whole thing at a
single rate, defaulting to ``deepseek-v4-pro`` when the record named no model.

Read off the live database: **12 usage records, none carrying a model name**,
667,083 prompt / 52,396 completion / 425,600 cached tokens. Priced as pro that is
$0.2710; the same tokens at flash rates are $0.0544. A reported turn cost could be
wrong by **4.98x**, always overstating, and the record could not even say which
rounds ran on which model.

WHAT IS NOT FIXED HERE, AND WHY
--------------------------------
The RATES — SETTLED 2026-09-10, and the note above is kept because it says what
was wrong. They were July 2026 figures nobody had checked, and a fetch of
DeepSeek's pricing URL returned a confident table on one read and "not stated" on
the next: generated, not read. The remedy in the plan was to reconcile a day of
usage against the console, which needs a login.

`ai-svc/scripts/measure_deepseek_rates.py` found a ground truth a program can
reach — `GET /user/balance`, to the cent — and derived all six DeepSeek rates
from spending a known number of tokens of a known kind. The old table
**understated a real turn by 2.25x**. Its first two runs were themselves wrong,
reading a partial debit as the whole; the balance settles in stages and the
script now waits for 180 s of quiet.

So these tests pin the ARITHMETIC and the ACCOUNTING, never a price: every assertion
computes its expectation from `cost._PRICING` rather than from a literal, so a
corrected rate card makes them agree instead of making them fail.
"""
from __future__ import annotations

import inspect

import pytest

from app import cost
from app.brain import _record_usage


class _Usage:
    """The shape the provider streams back on a usage chunk."""

    def __init__(self, prompt=0, completion=0, cached=0):
        self.prompt_tokens = prompt
        self.completion_tokens = completion
        self.prompt_cache_hit_tokens = cached


FLASH = "deepseek-flash"
PRO = "deepseek-v4-pro"


# ── the accounting ────────────────────────────────────────────────────────────

def test_two_flash_rounds_and_one_pro_round_bill_as_two_flash_and_one_pro():
    """The gate the plan names, and the one the old code could not pass.

    A turn with research on flash and the answer on pro must cost the sum of its
    parts. Before `by_model`, all of it was priced as pro.
    """
    usage = {"prompt": 0, "completion": 0, "cached": 0, "by_model": {}}
    _record_usage(usage, _Usage(1000, 200, 400), FLASH)   # research round 1
    _record_usage(usage, _Usage(1500, 250, 900), FLASH)   # research round 2
    _record_usage(usage, _Usage(2000, 800, 1800), PRO)    # the answering round

    # At the hour the turn recorded, not the hour the test happens to run: off
    # peak the whole turn is half price, and an expectation computed at full price
    # made this test pass by day and fail by night.
    at = usage["priced_at"]
    expected = (cost.cost_for(FLASH, 2500, 450, 1300, at=at)
                + cost.cost_for(PRO, 2000, 800, 1800, at=at))
    assert cost.cost_for_usage(usage) == pytest.approx(expected, rel=1e-9)

    # And it is genuinely cheaper than the old behaviour, which is the whole point.
    everything_as_pro = cost.cost_for(PRO, 4500, 1250, 3100, at=at)
    assert cost.cost_for_usage(usage) < everything_as_pro


def test_the_totals_are_unchanged_so_every_other_reader_is_untouched():
    """`by_model` is additive. `usage["prompt"]` still means what it always did."""
    usage = {"prompt": 0, "completion": 0, "cached": 0, "by_model": {}}
    _record_usage(usage, _Usage(1000, 200, 400), FLASH)
    _record_usage(usage, _Usage(2000, 800, 1800), PRO)

    assert usage["prompt"] == 3000
    assert usage["completion"] == 1000
    assert usage["cached"] == 2200
    assert usage["by_model"][FLASH] == {"prompt": 1000, "completion": 200, "cached": 400}
    assert usage["by_model"][PRO] == {"prompt": 2000, "completion": 800, "cached": 1800}


def test_a_usage_dict_written_before_by_model_existed_still_prices():
    """Every record in the database on 2026-09-08 was this shape."""
    legacy = {"prompt": 1000, "completion": 200, "cached": 400}
    assert cost.cost_for_usage(legacy) == cost.cost_for(cost.LEGACY_MODEL, 1000, 200, 400)

    named = {**legacy, "model": FLASH}
    assert cost.cost_for_usage(named) == cost.cost_for(FLASH, 1000, 200, 400)


def test_the_silent_default_is_the_expensive_model_and_is_named():
    """The assumption that produced the 4.98x, kept explicit rather than inlined.

    It stays the expensive model on purpose — understating a bill is worse than
    overstating one — but it is now a named constant a reader can find.
    """
    assert cost.LEGACY_MODEL == PRO
    assert cost.cost_for(PRO, 1000, 100) > cost.cost_for(FLASH, 1000, 100)


# ── the cache-hit rate is a price, not a magic fraction ───────────────────────

def test_a_cache_hit_is_priced_from_the_rate_card_not_a_hard_coded_tenth():
    """`cached` used to be `prompt * 0.10` for every model, inline in the sum.

    A cache-hit rate belongs to a model's rate card like any other price. Modelling
    it as a fixed fraction of the miss rate is a guess wearing the shape of a fact,
    and it is invisible at the call site.
    """
    src = inspect.getsource(cost.cost_for)
    assert "0.10" not in src and "* 0.1" not in src, (
        "the cache-hit discount is hard-coded again; put it in _PRICING")
    for model, tier in cost._PRICING.items():
        assert "cached" in tier, f"{model} has no cache-hit price"
        assert 0 < tier["cached"] <= tier["prompt"], (
            f"{model}: a cache hit priced at {tier['cached']} against a miss at "
            f"{tier['prompt']} — a hit must cost something and must not cost more")


def test_an_all_cached_prompt_costs_the_hit_rate():
    tier = cost._PRICING[FLASH]
    got = cost.cost_for(FLASH, 1_000_000, 0, 1_000_000)
    assert got == pytest.approx(tier["cached"], rel=1e-9)


# ── zero is "cannot price", never "free" ──────────────────────────────────────

def test_an_unknown_model_costs_zero_and_says_which_one():
    usage = {"by_model": {"some-new-model": {"prompt": 1_000_000, "completion": 1_000_000}}}
    assert cost.cost_for_usage(usage) == 0.0
    assert cost.unpriced_models(usage) == ["some-new-model"]


def test_a_priced_and_an_unpriced_model_in_one_turn_do_not_hide_each_other():
    """The dangerous case: a real cost, plus a model nobody priced, summing to a
    number that looks complete."""
    usage = {"by_model": {FLASH: {"prompt": 1000, "completion": 200, "cached": 0},
                          "mystery": {"prompt": 9_000_000, "completion": 9_000_000}}}
    assert cost.cost_for_usage(usage) == cost.cost_for(FLASH, 1000, 200, 0)
    assert cost.unpriced_models(usage) == ["mystery"]


# ── the rates are unverified, and that is recorded rather than implied ────────

def test_the_price_table_declares_whether_anyone_has_checked_it():
    """A published cost figure whose rate card nobody verified is a number with an
    unstated confidence, which is exactly what this repository keeps paying for."""
    assert hasattr(cost, "PRICES_VERIFIED_ON")
    assert cost.rates_are_verified() is (cost.PRICES_VERIFIED_ON is not None)


def test_every_model_the_loop_can_run_is_in_the_table():
    """A model the loop selects and the table cannot price bills as zero, silently."""
    from app.settings import settings

    for model in (settings.provider_model("deepseek"), settings.answer_model("deepseek")):
        assert model in cost.known_models(), (
            f"the loop can run {model} and cost.py cannot price it — that turn would "
            "report $0.00")


# ── the capture sites ─────────────────────────────────────────────────────────

def test_no_capture_site_increments_the_totals_by_hand():
    """Three sites accumulate provider usage, and a fourth must not go back to
    doing it inline — that is how the model split was lost in the first place.

    Parsed, not grepped: the words appear in this module's own prose and in the
    explanatory comments around the call sites.
    """
    import ast as _ast
    from pathlib import Path

    src = (Path(__file__).resolve().parents[1] / "app" / "brain.py").read_text(
        encoding="utf-8")
    tree = _ast.parse(src)

    # `_record_usage` is the ONE function allowed to touch the totals — it is the
    # helper this guard exists to funnel everything through — so its own body is
    # excluded by node identity rather than by line number, which would rot.
    helper = next(n for n in _ast.walk(tree)
                  if isinstance(n, _ast.FunctionDef) and n.name == "_record_usage")
    allowed = {id(n) for n in _ast.walk(helper)}

    inline = []
    for node in _ast.walk(tree):
        if not isinstance(node, _ast.AugAssign) or id(node) in allowed:
            continue
        target = node.target
        if (isinstance(target, _ast.Subscript)
                and isinstance(target.value, _ast.Name) and target.value.id == "usage"
                and isinstance(target.slice, _ast.Constant)
                and target.slice.value in {"prompt", "completion", "cached"}):
            inline.append(node.lineno)
    assert not inline, (
        f"brain.py increments usage totals inline at line(s) {inline}; route it "
        "through _record_usage so the model split cannot be dropped")

    calls = [n for n in _ast.walk(tree)
             if isinstance(n, _ast.Call) and isinstance(n.func, _ast.Name)
             and n.func.id == "_record_usage"]
    assert len(calls) == 4, (
        f"{len(calls)} call(s) to _record_usage; there are four capture sites "
        "(closing pass, language pass, citation-only repair, main loop)")


# ---------------------------------------------------------------------------
# The rate card has a reader now.
# ---------------------------------------------------------------------------

def test_the_price_table_is_reported_to_health_when_it_is_not_settled():
    """`rates_are_verified()` HAD NO CALLER, while its docstring said it reported
    to `/health`.

    That is this codebase's recurring defect — a producer publishing something no
    consumer reads — sitting on the number a customer is billed from. `_degradations`
    reads it now, and this test is what keeps it read.

    Driven through `_degradations` with the real flags monkeypatched, rather than
    by asserting the string appears in `main.py`: a source-text assertion would
    pass on a comment, which this repository has five recorded instances of.
    """
    from app import cost, main

    rag_health = {"store_available": True, "hybrid_sparse_available": True,
                  "reranker_available": True, "model_matches_index": True}

    def slugs(**flags) -> list[str]:
        saved = {k: getattr(cost, k) for k in flags}
        try:
            for k, v in flags.items():
                setattr(cost, k, v)
            return [d.split(":", 1)[0]
                    for d in main._degradations(_StubStore(), dict(rag_health))]
        finally:
            for k, v in saved.items():
                setattr(cost, k, v)

    unverified = slugs(PRICES_VERIFIED_ON=None, OFF_PEAK_MEASURED=False)
    assert "cost_rates_unverified" in unverified, (
        "nothing tells an operator the prices are guesses")
    assert "cost_rates_peak_only" not in unverified, (
        "an unverified table should report ONE problem, not two — the peak "
        "caveat is meaningless when no rate has been measured at all")

    # A VERIFIED TABLE REPORTS NOTHING, EVEN WITH THE DISCOUNT WINDOW UNTESTED.
    # The first version added `cost_rates_peak_only` whenever OFF_PEAK_MEASURED
    # was False — which is always, until someone measures inside the window. A
    # degradation that is permanently on teaches an operator to skim the list,
    # and `test_wiring_invariants` caught it by asserting a healthy system says
    # nothing. Peak-only is a known limit of a verified table, not a degradation.
    for off_peak in (False, True):
        settled = slugs(PRICES_VERIFIED_ON="2026-09-10",
                        OFF_PEAK_MEASURED=off_peak)
        assert not [s for s in settled if s.startswith("cost_rates")], (
            f"a verified table reports a problem with OFF_PEAK_MEASURED="
            f"{off_peak}: {settled}")


def test_neither_cost_slug_can_take_a_worker_out_of_rotation():
    """A wrong price is not an outage.

    `/ready` answers 503 on a BLOCKING degradation. A rate card belongs nowhere
    near that list: the workbook lanes do not price anything, and trading a
    cosmetic defect for a refused deployment is the wrong direction.
    """
    from app import main
    for slug in ("cost_rates_unverified", "cost_rates_peak_only"):
        assert not any(slug.startswith(b) for b in main.BLOCKING_DEGRADATIONS), \
            f"{slug} would turn /ready into a 503"


def test_the_measured_models_are_the_ones_the_platform_actually_uses():
    """`PRICES_VERIFIED_ON` is file-wide and the file prices six models.

    Only the DeepSeek rows were measured (three since 2026-09-30: V4-Pro, and
    V4.1-Flash under its current and its retired name). Saying "verified" about an OpenAI
    record would be false, so the claim is narrowed by name — and the two named
    must be the two this deployment can actually run, or the narrowing is
    decoration.
    """
    from app import cost
    from app.settings import settings

    assert cost.MEASURED_MODELS <= set(cost.known_models())
    for model in (settings.provider_model("deepseek"),
                  settings.answer_model("deepseek")):
        assert model in cost.MEASURED_MODELS, (
            f"{model} is what this deployment bills against and its rate was "
            f"never measured")


class _StubStore:
    """Just enough store for `_degradations`; it never reaches the RAG branches."""
    components: list = []
    climate: dict = {}
    buildings: list = []
    manufacturers: list = []


# ---------------------------------------------------------------------------
# The hour (2026-09-29): DeepSeek bills half outside its peak window.
# ---------------------------------------------------------------------------

# Tuesday 2026-09-29, UTC. The two hours the discount was measured at are 06 and 21.
_TUE = 1790640000.0            # 2026-09-29 00:00:00 UTC
_HOUR = 3600.0


def _at(hour: float, day_offset: int = 0) -> float:
    return _TUE + day_offset * 86400.0 + hour * _HOUR


def test_the_epoch_constant_is_the_tuesday_it_claims():
    """Every test below leans on `_TUE`; a wrong constant would make them all pass
    on the wrong weekday."""
    from datetime import datetime, timezone
    when = datetime.fromtimestamp(_TUE, tz=timezone.utc)
    assert (when.year, when.month, when.day, when.hour, when.weekday()) == (
        2026, 9, 29, 0, 1)


@pytest.mark.parametrize("hour, peak", [
    (0.5, False), (1.0, True), (3.99, True), (4.0, False), (5.5, False),
    (6.0, True), (7.0, True), (9.99, True), (10.0, False), (21.0, False),
])
def test_the_peak_window_is_half_open_on_each_boundary(hour, peak):
    assert cost.is_peak(_at(hour)) is peak


def test_a_weekend_is_off_peak_at_every_hour():
    saturday, sunday = 4, 5
    for day in (saturday, sunday):
        assert not any(cost.is_peak(_at(h, day)) for h in range(24))


def test_a_record_that_does_not_say_when_is_billed_at_full_price():
    """The one choice that cannot report less than was billed."""
    assert cost.is_peak(None) is True
    assert cost.cost_for(FLASH, 10_000, 1_000) == cost.cost_for(
        FLASH, 10_000, 1_000, at=_at(7))


def test_off_peak_bills_the_measured_fraction_of_the_table():
    for model in (FLASH, PRO):
        peak = cost.cost_for(model, 100_000, 10_000, 40_000, at=_at(7))
        night = cost.cost_for(model, 100_000, 10_000, 40_000, at=_at(21))
        assert night == pytest.approx(peak * cost.OFF_PEAK_FACTOR[model], abs=1e-6)
        assert night < peak


def test_a_model_whose_discount_was_not_measured_is_never_discounted():
    model = "claude-sonnet-5-20251001"
    assert model not in cost.OFF_PEAK_FACTOR
    assert cost.cost_for(model, 1000, 100, at=_at(21)) == cost.cost_for(model, 1000, 100)


def test_the_retired_flash_name_still_prices_as_the_model_that_serves_it():
    """DeepSeek routes `deepseek-v4-flash` to V4.1-Flash and bills it at the Flash
    price, so a record written under the old name must not change its cost."""
    for at in (None, _at(7), _at(21)):
        assert cost.cost_for("deepseek-v4-flash", 5000, 500, 1000, at=at) == \
            cost.cost_for("deepseek-flash", 5000, 500, 1000, at=at)


def test_a_turn_is_priced_at_the_hour_its_first_round_reported(monkeypatch):
    import app.brain as brain_mod

    clock = iter([_at(21), _at(7)])
    monkeypatch.setattr(brain_mod.time, "time", lambda: next(clock))
    usage = {"prompt": 0, "completion": 0, "cached": 0, "by_model": {}}
    _record_usage(usage, _Usage(1000, 200, 400), FLASH)
    _record_usage(usage, _Usage(2000, 800, 1800), PRO)   # would read 07:00

    assert usage["priced_at"] == _at(21), "the second report must not move the hour"
    expected = (cost.cost_for(FLASH, 1000, 200, 400, at=_at(21))
                + cost.cost_for(PRO, 2000, 800, 1800, at=_at(21)))
    assert cost.cost_for_usage(usage) == pytest.approx(expected, abs=1e-6)
    assert cost.cost_for_usage({**usage, "priced_at": None}) > cost.cost_for_usage(usage)
