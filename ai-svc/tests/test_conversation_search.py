"""A `%` the user typed is a `%`.

``GET /conversations`` has accepted ``q=`` since before the rebuild, owner-scoped
and parameterised, and no frontend has ever called it. When the search box that
reads it was written, the first thing it would have surfaced is that the search
underneath is shippable-broken: the pattern is bound safely, but the LIKE
metacharacters *inside the user's own text* were still operators.

Measured on this corpus before the fix (``search_conversations(query=...)``):

    q='%'          -> all 7 of the owner's threads
    q='_'          -> all 7 of the owner's threads
    q='snake_case' -> 'snake_case lever names' AND 'snakeXcase lever names'
    q='100%'       -> '100% of the heating load' AND '1000 of the heating load'

Note that the failure is corpus-dependent, which is why it survived: `100%`
over-matches where a near-miss like `1000` exists and returns *silence* where
none does. Both are the same defect, and `100%` is an ordinary thing to type
about a Passive House result.

Every title below therefore ships with a NEAR-MISS TWIN — `1000` beside `100%`,
`snakeXcase` beside `snake_case`, `backslash` beside `back\\slash` — so that an
over-match is a failure and not a coincidence. The twins are the whole point:
a test corpus with only the exact string would pass against the broken code.

What is NOT changed here, and is asserted so it stays that way: owner scoping.
It was correct before — measured, no wildcard crossed an owner boundary — and
escaping must not be allowed to quietly become the thing that enforces it.
"""
from __future__ import annotations

import pytest

from app import conversations
from app.settings import settings

OWNER = "alvaro@example.com"
OTHER = "other@example.com"

# Each entry pairs a title containing a metacharacter with a twin that a
# mis-read pattern would also match.
PERCENT = "100% of the heating load"
PERCENT_TWIN = "1000 of the heating load"
UNDERSCORE = "snake_case lever names"
UNDERSCORE_TWIN = "snakeXcase lever names"
BACKSLASH = "back\\slash in title"        # one real backslash
BACKSLASH_TWIN = "backslash in title"      # what `\s` collapses to if unescaped

CORPUS = [
    "Ventilation strategy",
    PERCENT,
    PERCENT_TWIN,
    UNDERSCORE,
    UNDERSCORE_TWIN,
    BACKSLASH,
    BACKSLASH_TWIN,
    "plain ascii title",
]

OTHERS_TITLES = [
    "Su casa 100% secret",
    "Su casa snake_case secret",
]


@pytest.fixture()
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DB_PATH", str(tmp_path / "search.sqlite3"))
    conversations._conn = None
    conversations.init_db()
    for title in CORPUS:
        conversations.create(title, owner=OWNER)
    for title in OTHERS_TITLES:
        conversations.create(title, owner=OTHER)
    yield conversations
    conversations._conn = None


def found(db, query, owner=OWNER, **kw):
    """Titles the owner gets back for ``query``, sorted for a stable compare."""
    return sorted(
        c["title"]
        for c in db.search_conversations(query=query, owner=owner, limit=500, **kw)
    )


# ── the pattern builder, on its own ──────────────────────────────────────────

@pytest.mark.parametrize("text, pattern", [
    ("plain", "%plain%"),
    ("100%", "%100\\%%"),
    ("snake_case", "%snake\\_case%"),
    ("a\\b", "%a\\\\b%"),
    ("\\", "%\\\\%"),
    ("%_\\", "%\\%\\_\\\\%"),
    ("", "%%"),
])
def test_the_pattern_escapes_every_metacharacter_and_nothing_else(text, pattern):
    assert conversations._like_contains(text) == pattern


def test_the_backslash_is_doubled_before_the_others_not_after():
    """Order is the bug, not the escaping.

    Escaping `%` first would produce `%100\\%%` and *then* double that backslash
    into `%100\\\\%%` — which matches a literal backslash followed by anything,
    i.e. nothing a user meant. This pins the order, not just the character set.
    """
    assert conversations._like_contains("100%") == "%100\\%%"
    assert conversations._like_contains("a_b") == "%a\\_b%"


# ── the metacharacters, through the real query ───────────────────────────────

def test_a_percent_matches_a_percent_and_not_everything(db):
    """Before: this returned all 7 of the owner's threads on one character."""
    assert found(db, "%") == [PERCENT]


def test_an_underscore_matches_an_underscore_and_not_any_character(db):
    assert found(db, "_") == [UNDERSCORE]


def test_a_hundred_percent_is_not_a_prefix_match_on_a_hundred(db):
    """`100%` is a thing an engineer types about a result. It meant `100*`."""
    hits = found(db, "100%")
    assert hits == [PERCENT]
    assert PERCENT_TWIN not in hits


def test_snake_case_does_not_also_match_snake_anything_case(db):
    hits = found(db, "snake_case")
    assert hits == [UNDERSCORE]
    assert UNDERSCORE_TWIN not in hits


def test_a_backslash_is_a_backslash(db):
    """The escape character itself, typed by a user, is literal text.

    SQLite's LIKE has no default escape character, so this worked by accident
    before `ESCAPE` was declared. Declaring it is exactly what could have broken
    it, which is why it is pinned here rather than assumed.
    """
    assert found(db, "\\") == [BACKSLASH]
    assert found(db, "back\\slash") == [BACKSLASH]


def test_an_escape_before_an_ordinary_character_is_not_an_escape(db):
    """The silent misread that under-escaping produces.

    Measured on SQLite 3.45.1: with `ESCAPE '\\'`, `'ab' LIKE '%a\\b%'` is 1 and
    `'a\\b'` against that same pattern is 0. So a single un-doubled backslash
    would make a search for `back\\slash` return `backslash` — the wrong row,
    with no error anywhere. That is worse than returning nothing.
    """
    hits = found(db, "back\\s")
    assert hits == [BACKSLASH]
    assert BACKSLASH_TWIN not in hits


def test_ordinary_text_still_searches(db):
    assert found(db, "Ventilation") == ["Ventilation strategy"]


def test_the_match_is_a_substring_anywhere_not_a_prefix(db):
    assert found(db, "of the heating") == [PERCENT, PERCENT_TWIN]


def test_matching_still_folds_ascii_case(db):
    """LIKE is case-insensitive for ASCII, and escaping must not change that."""
    assert found(db, "ventilation") == ["Ventilation strategy"]


def test_a_query_matching_nothing_returns_nothing_rather_than_everything(db):
    assert found(db, "no such thread") == []


# ── the empty query is still the plain list ──────────────────────────────────

def test_no_query_returns_the_plain_list(db):
    assert found(db, None) == sorted(CORPUS)


def test_an_empty_string_query_returns_the_plain_list(db):
    """`if query:` treats "" as absent, and an empty search box must list, not
    filter. Escaping "" to "%%" would have been a correct pattern too — this
    pins which of the two the endpoint does."""
    assert found(db, "") == sorted(CORPUS)


# ── owner scoping is unchanged ───────────────────────────────────────────────

def test_each_owner_still_sees_only_their_own(db):
    assert found(db, None) == sorted(CORPUS)
    assert found(db, None, owner=OTHER) == sorted(OTHERS_TITLES)


def test_a_wildcard_query_cannot_cross_an_owner_boundary(db):
    """The pre-fix wildcard leak that never was — pinned so it never becomes one.

    Measured before the fix: `q='%'` returned every thread *the owner had*, and
    none belonging to anyone else. Escaping narrows the result; it must not be
    what keeps the boundary, and removing it must not open one.
    """
    for wildcard in ("%", "_", "%%", "\\", "100%", "snake_case"):
        mine = found(db, wildcard)
        theirs = found(db, wildcard, owner=OTHER)
        assert not any(t in OTHERS_TITLES for t in mine), wildcard
        assert not any(t in CORPUS for t in theirs), wildcard


def test_the_other_owner_can_still_find_their_own_literal_percent(db):
    assert found(db, "100%", owner=OTHER) == ["Su casa 100% secret"]


def test_no_owner_given_is_still_unscoped(db):
    """Every internal caller relies on this; escaping must not change it."""
    assert found(db, None, owner=None) == sorted(CORPUS + OTHERS_TITLES)


# ── the other code path through the same clause ──────────────────────────────

def test_the_cost_sort_shares_the_escaping(db):
    """`sort="cost"` fetches through the same `base_sql` and then sorts in
    Python. It is a second route to the same WHERE clause, so it gets its own
    assertion rather than inheriting one."""
    hits = sorted(c["title"] for c in db.search_conversations(
        query="100%", owner=OWNER, sort="cost", limit=500))
    assert hits == [PERCENT]


# ── the property that was already true, and stays true ───────────────────────

def test_the_query_is_still_bound_not_interpolated(db):
    """Escaping is not a substitute for parameterisation, and did not replace it."""
    hostile = "'; DROP TABLE conversations; --"
    assert found(db, hostile) == []
    assert found(db, None) == sorted(CORPUS)      # the table is still there
