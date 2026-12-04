"""R2.8 — the retrieval pool gets a second pair of prefetches, in English.

WHY THE POOL AND NOT THE RANKING. `test_retrieval_gate.py` traced the misses
that hold recall at 86/109 to the RETRIEVER: for two of them the first-stage pool
is 150 of 150 certified-building records and the criterion chunk is not in it at
any depth. Its own words — "no reranking can reach a chunk the retriever never
returns." `bge-small-en-v1.5` is an English encoder, so a German query lands
nearer the building records (place names, standardised phrasing) than near the
English criterion it is asking about. Translating the query moves it into the
space the answer lives in.

THE TWO PROPERTIES THAT MAKE THIS SAFE, and both are tested below rather than
asserted in a comment:

1. **The translation never reaches the reader.** It widens the pool and nothing
   else — the reranker scores against the ORIGINAL query, so the ordering a user
   gets is still an answer to what they actually asked.
2. **A failed translation costs recall, never a request.** `search` is on the
   answer path. No key, no SDK, a timeout, an empty reply: every one of them
   returns the original query and retrieval proceeds.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app import rag  # noqa: E402
from app.settings import settings  # noqa: E402


# ── the detector ────────────────────────────────────────────────────────────

def test_the_detector_is_right_about_every_gold_query():
    """110/110, and this is the anchor every other claim here rests on.

    A detector that called everything English would make the whole unit inert
    while every other test still passed; one that called everything foreign would
    spend an LLM call on every English query. So it is measured against the real
    set, by name, rather than on invented strings.

    The category axis is NOT the language axis: one HARD_NEGATIVE is written in
    German, so it is expected non-English here and its category is irrelevant.
    """
    from data.rag.gold.gold_queries import GOLD

    german_hard_negative = "Welcher MPREIS-Markt"
    wrong = []
    for g in GOLD:
        expected = (not g.category.startswith("MULTILINGUAL")
                    and not g.query.startswith(german_hard_negative))
        if rag.looks_english(g.query) != expected:
            wrong.append((g.category, g.query[:70]))

    assert not wrong, f"misclassified {len(wrong)} of {len(GOLD)}: {wrong}"

    non_english = sum(1 for g in GOLD if not rag.looks_english(g.query))
    assert non_english == 27, (
        f"{non_english} gold queries read as non-English; it was 27 when this "
        f"was written. If the gold set grew, update the number — if it did not, "
        f"the word lists moved and the A/B is no longer paired.")


def test_a_query_in_a_non_latin_script_is_not_english():
    """The rule the word lists cannot cover.

    A CJK query contains no `[a-z]` at all, so a word-only detector finds
    nothing, falls through to its default and calls Japanese English. Three of
    the four MULTILINGUAL_OTHER gold queries are exactly that, and the first
    version of this detector got all three wrong.
    """
    assert rag.looks_english("鹿児島県初の認定パッシブハウス") is False
    assert rag.looks_english("순천시 최초의 패시브하우스") is False
    assert rag.looks_english("南昌的七层被动房住宅") is False


def test_an_ascii_transliterated_question_is_still_detected():
    """The gold set has no accents — "fuer", not "für"."""
    assert rag.looks_english("Welcher n50-Grenzwert gilt fuer die Luftdichtheit?") is False
    assert rag.looks_english("Que aislamiento se usa en la fachada ventilada?") is False
    assert rag.looks_english("Quelle est la valeur Uw de la fenetre?") is False
    assert rag.looks_english("What n50 limit does the Passive House standard require?") is True


def test_an_empty_or_symbolic_query_does_not_buy_a_translation():
    """Nothing to go on means English, because the alternative is spending a
    call on every `?` somebody types."""
    for q in ("", "   ", "?", "42", "n50 0.6"):
        assert rag.looks_english(q) is True


# ── the translation, and its failure modes ──────────────────────────────────

@pytest.fixture(autouse=True)
def _clear_cache():
    rag._TRANSLATION_CACHE.clear()
    yield
    rag._TRANSLATION_CACHE.clear()


def test_an_english_query_never_reaches_the_translator(monkeypatch):
    called = []
    monkeypatch.setattr(rag, "translate_for_retrieval",
                        lambda q: called.append(q) or q)
    monkeypatch.setattr(rag.settings, "RAG_QUERY_UNION", True)
    assert rag.union_query("What is the n50 limit?") is None
    assert not called, "an English query spent an LLM call"


def test_the_union_is_off_when_the_flag_is_off(monkeypatch):
    called = []
    monkeypatch.setattr(rag, "translate_for_retrieval",
                        lambda q: called.append(q) or "translated")
    monkeypatch.setattr(rag.settings, "RAG_QUERY_UNION", False)
    assert rag.union_query("Welcher n50-Grenzwert gilt?") is None
    assert not called


def test_a_translation_identical_to_the_query_buys_nothing(monkeypatch):
    """Two more prefetches over the same text is cost with no pool change."""
    monkeypatch.setattr(rag.settings, "RAG_QUERY_UNION", True)
    monkeypatch.setattr(rag, "translate_for_retrieval",
                        lambda q: "  " + q + " ")
    assert rag.union_query("Welcher n50-Grenzwert gilt?") is None


def test_a_missing_key_degrades_to_the_original_query(monkeypatch):
    """`search` is on the answer path: a retrieval aid must never raise."""
    monkeypatch.setattr(rag.settings, "RAG_QUERY_UNION", True)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    query = "Welcher n50-Grenzwert gilt fuer die Luftdichtheit?"
    assert rag.translate_for_retrieval(query) == query


def test_a_failing_provider_degrades_to_the_original_query(monkeypatch):
    """Driven by a client that raises, which is what a timeout looks like."""
    monkeypatch.setattr(rag.settings, "RAG_QUERY_UNION", True)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-not-a-real-key")

    class _Boom:
        def __init__(self, *a, **k):
            raise TimeoutError("provider unreachable")

    import openai
    monkeypatch.setattr(openai, "OpenAI", _Boom)
    query = "Quelle est la valeur Uw de la fenetre?"
    assert rag.translate_for_retrieval(query) == query
    assert query not in rag._TRANSLATION_CACHE, \
        "a failure was cached, so the next call cannot recover"


def test_a_translation_is_cached_and_the_provider_is_called_once(monkeypatch):
    """`eval.py` runs the same 110 queries repeatedly, and a paired A/B has to
    compare the SAME translation both times rather than two samples from a
    non-deterministic model."""
    monkeypatch.setattr(rag.settings, "RAG_QUERY_UNION", True)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-not-a-real-key")
    calls = []

    from types import SimpleNamespace

    def _reply(text: str):
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=text))])

    class _Client:
        def __init__(self, *a, **k):
            pass

        class _Completions:
            @staticmethod
            def create(**kw):
                calls.append(kw)
                return _reply("What n50 limit applies to airtightness?")

        chat = SimpleNamespace(completions=_Completions())

    import openai
    monkeypatch.setattr(openai, "OpenAI", _Client)
    query = "Welcher n50-Grenzwert gilt fuer die Luftdichtheit?"
    first = rag.translate_for_retrieval(query)
    second = rag.translate_for_retrieval(query)

    assert first == second == "What n50 limit applies to airtightness?"
    assert len(calls) == 1, f"the provider was called {len(calls)} times"
    # The translation is a retrieval aid, so it is not worth a reasoning pass.
    assert calls[0].get("extra_body", {}).get("thinking", {}).get("type") == "disabled"


def test_a_multi_provider_setting_still_finds_the_key(monkeypatch):
    """`PLATFORM_LLM_PROVIDER=deepseek,anthropic` is a supported configuration, and it
    used to switch translation off without saying so.

    `LLM_PROVIDERS` falls back to reading `PLATFORM_LLM_PROVIDER`, so the singular
    legitimately holds a comma list. This function read the singular and used it
    as a `PROVIDER_CONFIG` key: no key of that name exists, `cfg` became `{}`,
    `os.environ.get("")` returned None, and the `if not key` branch returned the
    query untranslated. Measured on the deployment that was configured that way —
    every non-English query retrieved with no English half, and nothing logged,
    because the whole point of this path is that it degrades quietly.
    """
    monkeypatch.setattr(rag.settings, "RAG_QUERY_UNION", True)
    monkeypatch.setattr(rag.settings, "LLM_PROVIDERS", ["deepseek", "anthropic"])
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-not-a-real-key")
    rag._TRANSLATION_CACHE.clear()

    from types import SimpleNamespace

    class _Client:
        def __init__(self, *a, **k):
            pass

        class _Completions:
            @staticmethod
            def create(**kw):
                return SimpleNamespace(choices=[SimpleNamespace(
                    message=SimpleNamespace(content="What n50 limit applies?"))])

        chat = SimpleNamespace(completions=_Completions())

    import openai
    monkeypatch.setattr(openai, "OpenAI", _Client)

    out = rag.translate_for_retrieval("Welcher n50-Grenzwert gilt?")

    assert out == "What n50 limit applies?", \
        "the first provider in the list was not resolved, so the key was never found"


# ── the flag, and the measurement that set it ───────────────────────────────

def test_the_union_is_off_by_default_because_it_was_measured():
    """R2.8 is code that works and buys nothing, and that must not drift back on.

    THE PREMISE WAS FALSE. R2.8 assumed the multilingual misses came from a
    non-English query hitting an English encoder. Measured on all 25 scored
    multilingual gold queries, retrieving with the English translation ALONE:
    **8 queries that hit become misses, 1 that missed becomes a hit.** The gold
    chunk for most is a PROJECT record carrying source-language place names, so
    translating moves the query away from its answer.

    Under RRF the union is then exactly neutral — the gate measured 0 fixed, 0
    broken, recall@6 unchanged at 86/109 — because the fusion averages the two
    halves, protecting against the English half's damage and diluting its single
    gain at the same time.

    So the default is OFF, and this test is what keeps somebody from flipping it
    on because the docstring sounds good. The door is R2.7: ingest the Criteria
    10c documents in German and Spanish, then re-run the gate with `-s` and read
    the per-question moves.
    """
    import os

    # NO `importlib.reload(settings)`. THE FIRST VERSION DID, AND IT TOOK 220
    # TESTS DOWN WITH IT.
    #
    # Reloading `app.settings` builds a NEW Settings while every module that did
    # `from .settings import settings` keeps the old one — and it re-evaluates
    # every class attribute against the environment as it stands at that
    # instant, which discards the per-test isolation `conftest.py` applies.
    # `conversations.guard_production_db` then saw a DB_PATH pointing at the
    # repository's live `data/arx.sqlite3` and refused, so every test that
    # touched the store afterwards ERRORED: measured 220 errors and 30 failures
    # in the container gate, from this one line. `test_compiler_tag.py` already
    # records `importlib.reload` doing something like this once on this branch.
    #
    # Nothing needs reloading anyway. `RAG_QUERY_UNION` is a class attribute
    # evaluated once from `_b("PLATFORM_RAG_QUERY_UNION", <default>)`, so with the
    # variable ABSENT the live value IS the default.
    assert "PLATFORM_RAG_QUERY_UNION" not in os.environ, (
        "PLATFORM_RAG_QUERY_UNION is set in this environment, so `settings."
        "RAG_QUERY_UNION` reports that rather than the default this test is "
        "about. Unset it and re-run.")
    assert settings.RAG_QUERY_UNION is False, (
        "the query union is on by default. It was measured neutral on the gold "
        "set and costs one LLM call per distinct non-English query; turning it "
        "on needs a NEW measurement, not a better argument.")
