"""The title a new thread is born with — ``POST /ask``'s first-message cut.

Every assertion here goes through the real endpoint and reads the title back out
of the store, so what is under test is the shipped statement in ``app/main.py``
and not a second copy of the rule living in this file.

**What was wrong, measured.** The line read
``(req.title or req.message)[:60].strip()``, which cuts FIRST and strips AFTER.
Two defects fell out of that order:

1. Leading whitespace was paid for out of the 60-character budget. A 100-char
   question behind ``"  \\n  "`` kept **54** characters, not 60.
2. The knife landed mid-word. Over ``data/rag/gold/gold_queries.py`` (110 real
   questions) **101 are longer than 60 chars, and on 66 of those 101 — 60.0% of
   all 110 — the cut fell inside a word.**

**Why the fix is a word boundary and not an LLM.** The same 110 questions have
**110 distinct prefixes at 60 characters, and 110 distinct at 24** — zero
collisions either way. A prefix already disambiguates perfectly, so the only
thing a generated title would buy is LEGIBILITY, and a word boundary plus an
ellipsis buys that for zero tokens. (The caveat that number carries: the gold
set is 110 deliberately diverse questions, an upper bound on
distinguishability. Real threads about one workbook would collide far more, and
that is not measurable from here.)
"""
from __future__ import annotations

import importlib.util
import sys
from collections import defaultdict, deque
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import brain, conversations, events, main
from app.settings import settings

BUDGET = 60
ELLIPSIS = "…"


@pytest.fixture(autouse=True)
def _reset_rate_limiter(monkeypatch):
    """The in-memory limiter buckets every TestClient request under one client
    id, and the gold-set test below asks 110 questions against a 90/min ceiling.
    Same fixture as `tests/test_404_messages.py`, for the same reason: a 429
    here would look like a titling failure and would not be one."""
    monkeypatch.setattr(main, "_rl_hits", defaultdict(deque), raising=False)
    monkeypatch.setattr(main, "_loopback_breach", None, raising=False)


@pytest.fixture
def db(tmp_path, monkeypatch):
    """A private SQLite file, so a test turn never lands in the dev database."""
    monkeypatch.setattr(settings, "DB_PATH", str(tmp_path / "test.sqlite3"))
    monkeypatch.setattr(conversations, "_conn", None)
    yield
    if conversations._conn is not None:
        conversations._conn.close()
    conversations._conn = None


@pytest.fixture
def client(db, tmp_path, monkeypatch):
    monkeypatch.setattr(main, "_UPLOAD_DIR", tmp_path / "uploads")

    async def fake(history, ctx=None, *, request_id=None):
        yield events.text("ok")
        yield events.done()

    monkeypatch.setattr(brain, "stream_reply", fake)
    return TestClient(main.app)


def title_for(client, message: str, title: str | None = None) -> str:
    """Ask once and return the title the new conversation was actually stored with."""
    body: dict = {"message": message}
    if title is not None:
        body["title"] = title
    main._rl_hits.clear()   # 110 questions in one test, 90/min ceiling — see above
    res = client.post("/ask", json=body)
    assert res.status_code == 200, res.text
    return conversations.get(res.headers["X-Conversation-Id"])["title"]


# ── the two defects, each pinned by the number that found it ─────────────────

def test_the_message_is_stripped_before_it_is_cut_not_after(client):
    """`[:60].strip()` spent budget on whitespace nobody typed on purpose.

    Measured on the real gold question below: behind a 5-character whitespace
    prefix the old order kept 54 of its 60 characters, so the same question
    typed clean got a different title.
    """
    question = ("Can a Passive House Premium building have a higher PER demand "
                "if it generates more renewable energy?")
    assert len(question) == 100

    padded = title_for(client, "  \n  " + question)
    clean = title_for(client, question)

    assert padded == clean, "leading whitespace changed the title"
    assert not padded.startswith((" ", "\n"))
    assert len(padded) == 55        # the word boundary, then the ellipsis

    # The old order, spelled out on literals so the regression is unmistakable:
    # five characters of whitespace cost five characters of question.
    assert len(("  \n  " + question)[:BUDGET].strip()) == 54
    assert len(question[:BUDGET].strip()) == BUDGET


def test_a_long_message_is_cut_on_a_word_boundary_and_marked_with_an_ellipsis(client):
    question = ("How is summer overheating frequency assessed in Passive House "
                "certification?")
    assert len(question) > BUDGET

    got = title_for(client, question)

    assert got.endswith(ELLIPSIS)
    assert len(got) <= BUDGET
    body = got[: -len(ELLIPSIS)]
    assert question.startswith(body), "the title is not a prefix of the question"
    # The character the message continues with must be whitespace — that is what
    # makes the cut a word boundary rather than a knife through a word.
    assert question[len(body)].isspace(), f"cut mid-word: {got!r}"
    # And concretely, so a future reader can see the shape without running it:
    assert got == "How is summer overheating frequency assessed in Passive" + ELLIPSIS


# ── the edges the cut must not break ─────────────────────────────────────────

def test_a_whitespace_only_message_still_gets_the_default_title(client):
    """`message` only has to be 1 character long, so "   " reaches this code."""
    assert title_for(client, "   \n\t  ") == "New conversation"


def test_a_message_shorter_than_the_budget_is_the_title_verbatim(client):
    short = "What is the heating demand?"
    assert len(short) < BUDGET

    got = title_for(client, short)

    assert got == short
    assert ELLIPSIS not in got, "a message that was never cut must not be marked as cut"


def test_a_message_exactly_at_the_budget_is_not_cut(client):
    exact = "a" * BUDGET
    got = title_for(client, exact)
    assert got == exact
    assert ELLIPSIS not in got


def test_a_single_word_longer_than_the_budget_is_cut_not_overflowed(client):
    """There is no word boundary to back off to, so the hard cut must still fire."""
    word = "x" * 200

    got = title_for(client, word)

    assert len(got) == BUDGET
    assert got == "x" * (BUDGET - 1) + ELLIPSIS


def test_a_tiny_first_word_does_not_leave_a_stub_title(client):
    """The floor under the word-boundary back-off.

    Backing off to the *last* boundary is right until the boundary is at index
    1, where "A verylongword..." would become "A…". The cut then falls back to
    the hard cut. Measured: this never fires on the gold set, whose earliest
    boundary is at 42 characters — it is a floor under a pathological message,
    not a change to how real questions are cut.
    """
    got = title_for(client, "A " + "y" * 200)

    assert len(got) == BUDGET
    assert got == "A " + "y" * (BUDGET - 3) + ELLIPSIS


def test_an_explicit_title_is_cut_by_the_same_rule_as_a_message(client):
    """`title` outranks `message`, so it must not be a second, un-cut path in."""
    long_title = "  A very deliberate thread name that runs well past the sixty character budget  "

    got = title_for(client, "short question", title=long_title)

    assert len(got) <= BUDGET
    assert got.endswith(ELLIPSIS)
    assert got.startswith("A very deliberate thread name")


# ── the measurement, made executable over all 110 real questions ─────────────

def _gold_queries() -> list[str]:
    """Load the gold set by path.

    Not `from data.rag.gold import gold_queries`: `ai-svc/data/` is a real,
    different directory that sits earlier on `sys.path` (`pytest.ini` sets
    `pythonpath = . phpp-graph`), so the dotted name is ambiguous from here.
    The file is tracked, so the path is not.
    """
    path = (Path(__file__).resolve().parents[2]
            / "data" / "rag" / "gold" / "gold_queries.py")
    name = "_gold_queries_for_title"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    # Registered BEFORE exec: the file is `from __future__ import annotations`,
    # so `@dataclass` resolves its field types by looking the module up in
    # `sys.modules` — unregistered, it raises AttributeError on None.
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        sys.modules.pop(name, None)
    return [g.query for g in module.GOLD]


def test_no_real_question_is_cut_mid_word_or_past_the_budget(client):
    """The 66-of-101 mid-word rate that motivated this change must now be zero.

    This drives the endpoint 110 times against a scripted loop, which is cheap —
    the point is that the property holds on the corpus that measured the defect,
    not on strings chosen to make it hold.
    """
    questions = _gold_queries()
    assert len(questions) == 110, "the gold set moved; re-measure before trusting this"

    over_budget: list[str] = []
    mid_word: list[str] = []
    unmarked: list[str] = []
    titles: list[str] = []

    for question in questions:
        got = title_for(client, question)
        titles.append(got)
        if len(got) > BUDGET:
            over_budget.append(got)
        if len(question) <= BUDGET:
            continue
        if not got.endswith(ELLIPSIS):
            unmarked.append(got)        # a cut that does not say it was cut
            continue
        body = got[: -len(ELLIPSIS)]
        if not (question.startswith(body) and question[len(body)].isspace()):
            mid_word.append(got)

    # Without this the whole test is vacuous: on the old `[:60].strip()` line no
    # title ever ended in an ellipsis, so the mid-word branch below never ran and
    # the test passed against the very code it exists to reject. Measured: 101 of
    # the 110 gold questions are longer than 60 chars, so 101 titles must be
    # marked as cut.
    assert unmarked == [], f"{len(unmarked)} cut titles carry no ellipsis"
    assert sum(1 for q in questions if len(q) > BUDGET) == 101
    assert sum(1 for t in titles if t.endswith(ELLIPSIS)) == 101

    assert over_budget == [], f"{len(over_budget)} titles exceed {BUDGET} chars"
    assert mid_word == [], f"{len(mid_word)} titles end mid-word: {mid_word[:5]}"
    # 110 of 110 distinct at 60 chars before the change, and still 110 after —
    # cutting on a word boundary costs nothing in distinguishability here.
    assert len(set(titles)) == len(questions)
