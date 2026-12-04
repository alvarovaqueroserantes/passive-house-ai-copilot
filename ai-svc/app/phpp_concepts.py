"""Curated PHPP concept lexicon (U5 — concept -> cell).

Text normalisation + a small, hand-written map from human query vocabulary
("shading", "roof", ...) to PHPP's own fixed published vocabulary in both
English and German. This is deliberately NOT an embedding: the runtime
embedding model (``bge-small-en-v1.5``) is English-only and has no
representation of ``Verschattung`` (see ``docs/rag.md``), and a
per-language coordinate/label locator was ruled out because it needs a file
per language x version. A lexicon over PHPP's own closed, versioned vocabulary
does not have that problem — the vocabulary changes only when BODYE ships a new
PHPP version, not per project.

This module owns *tokenisation and expansion only*. Ranking (which surface a
token matched, how a populated cell beats an empty one) lives in
``concept_index.py`` — deliberately kept separate so the lexicon can be
extended without touching the scoring logic.
"""
from __future__ import annotations

import re
import unicodedata

# ── normalisation ────────────────────────────────────────────────────────────

_UMLAUT_MAP = str.maketrans({
    "ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss",
    "Ä": "Ae", "Ö": "Oe", "Ü": "Ue",
})
_TOKEN_RE = re.compile(r"[a-z0-9]+")


def normalize_text(text: str) -> str:
    """Lowercase, umlaut-folded, accent-stripped ASCII form of ``text``."""
    if not text:
        return ""
    text = text.translate(_UMLAUT_MAP)
    text = unicodedata.normalize("NFKD", text)
    text = text.encode("ascii", "ignore").decode("ascii")
    return text.lower()


def tokenize(text: str) -> list[str]:
    """Split ``text`` into normalised tokens on camelCase / snake_case / punctuation.

    Camel-case splitting runs on the ORIGINAL (pre-lowercasing) text so
    ``U_Werte_Bauteil_5_Bezeichnung`` -> ``u werte bauteil 5 bezeichnung`` and
    ``RoofTBC`` -> ``roof tbc``, matching the mixed conventions PHPP's own
    defined names and user-typed designations both use.
    """
    if not text:
        return []
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", str(text))
    spaced = spaced.replace("_", " ").replace("-", " ")
    return _TOKEN_RE.findall(normalize_text(spaced))


# ── the concept lexicon ──────────────────────────────────────────────────────
#
# concept key -> aliases (English + German PHPP vocabulary + common
# abbreviations). Deliberately conservative: e.g. "roof" does NOT expand to
# "dachboden" (attic/loft) — that compound word shares the "dach" root but
# names a different assembly family, and PHPP's own U-values sheet carries
# both "U_Werte_Bauteil_*" (general assembly) and "U_Werte_Dachboden_*"
# (attic-floor) ranges side by side. Blurring them would resurrect exactly the
# false positive this unit exists to avoid (see gate: an empty
# U_Werte_Dachboden_* range must not outrank the populated roof assembly for
# a "roof" query) — a query that really means "attic" should say so.

# The vocabulary is authored once in the versioned Turtle ontology. This module only
# owns text normalisation and query expansion.
from .cognition.ontology_runtime import lexicon_from_ontology

CONCEPT_LEXICON: dict[str, tuple[str, ...]] = lexicon_from_ontology()

# token -> the concept(s) it belongs to (built once, module import time).
ALIAS_TO_CONCEPTS: dict[str, tuple[str, ...]] = {}
# concept -> its aliases, fully tokenised/normalised (so multi-word aliases
# like "heat recovery" contribute both "heat" and "recovery").
_NORMALIZED_LEXICON: dict[str, frozenset[str]] = {}

for _concept, _aliases in CONCEPT_LEXICON.items():
    _toks: set[str] = {_concept}
    for _alias in _aliases:
        _toks.update(tokenize(_alias))
    _NORMALIZED_LEXICON[_concept] = frozenset(_toks)
    for _tok in _toks:
        ALIAS_TO_CONCEPTS.setdefault(_tok, ())
        ALIAS_TO_CONCEPTS[_tok] = ALIAS_TO_CONCEPTS[_tok] + (_concept,)


def expand_query(text: str) -> tuple[list[str], set[str]]:
    """``"shading or materials"`` -> (base tokens, lexicon-expanded token set).

    Every base token is kept verbatim (so an uncurated query term still
    matches a designation/label literally) and, when it names a curated
    concept or one of its aliases, the concept's whole alias set is folded
    in too — this is what lets a German-typed query reach an English-typed
    designation and vice versa.
    """
    base = tokenize(text)
    expanded: set[str] = set(base)
    for tok in base:
        for concept in ALIAS_TO_CONCEPTS.get(tok, ()):
            expanded |= _NORMALIZED_LEXICON[concept]
    return base, expanded
