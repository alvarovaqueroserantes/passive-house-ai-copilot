"""Listing a page of threads costs a fixed number of statements (P6.6).

THE N+1, measured 2026-09-09 on a store of 371 threads x 8 messages — the shape
production had:

    50 rows  -> 51 statements
    100 rows -> 101 statements

One list query, then one ``SELECT * FROM messages WHERE conversation_id = ?`` per
row, each fetching every column of every message — ``ledger_json`` included — to
read one token blob out of it. A page of 100 threads read 800 ledgers to ignore
them.

The fix is a single ``IN (...)`` over two columns, priced by
``cost.total_cost`` — the same function, so the number cannot drift from the
audited rate table. The plan offered ``json_extract`` against those rates in SQL
instead; that is a second pricing implementation, and `cost_for_usage` has a
`by_model` split and a pre-2026-09-08 fallback that would have to be mirrored in
it.

THE ASSERTIONS ARE STATEMENT COUNTS, NOT DURATIONS. On a warm SQLite file with
371 rows the wall clock moved 6 ms -> 4 ms, which is noise; the count is the
claim, and it is the one that scales with the page.
"""
import importlib

import pytest


#: A model the rate table can actually price. `deepseek-chat` is not in
#: `cost._PRICING`, and a fixture using it makes every cost 0.0 — which is what
#: the first draft of this file measured, and a test that cannot tell a working
#: cost from a broken one is not measuring the thing it names.
PRICED_MODEL = "deepseek-v4-pro"
USAGE = {"model": PRICED_MODEL, "prompt": 4000, "completion": 900, "cached": 1200}


@pytest.fixture()
def store(tmp_path, monkeypatch):
    from app import settings as s
    monkeypatch.setattr(s.settings, "DB_PATH", str(tmp_path / "t.sqlite3"))
    from app import conversations as cv
    importlib.reload(cv)
    cv._conn = None
    cv.init_db()
    return cv


def _seed(store, threads: int, msgs: int = 8, owner: str = "probe@example.com"):
    for i in range(threads):
        c = store.create(f"thread {i}", owner=owner)
        for j in range(msgs):
            store.append(c["id"], "user" if j % 2 == 0 else "assistant",
                         f"m{j}", tokens=USAGE)


class _Counter:
    """Statements executed on the store's connection, by `set_trace_callback`."""

    def __init__(self, conn):
        self.conn = conn
        self.statements: list[str] = []

    def __enter__(self):
        self.conn.set_trace_callback(self.statements.append)
        return self

    def __exit__(self, *exc):
        self.conn.set_trace_callback(None)
        return False

    def __len__(self):
        return len(self.statements)


@pytest.mark.parametrize("limit", [10, 50])
def test_a_page_costs_two_statements_however_many_rows_it_has(store, limit):
    """The point of the fix: constant, not linear.

    Parameterised over two page sizes rather than asserting one number, because
    "2 for 50 rows" is also true of a function that runs `rows // 25` queries.
    """
    _seed(store, 60)
    with _Counter(store._connect()) as counted:
        rows = store.search_conversations(owner="probe@example.com", limit=limit)
    assert len(rows) == limit
    assert len(counted) <= 2, "\n".join(counted.statements)


def test_list_all_is_two_statements_too(store):
    _seed(store, 30)
    with _Counter(store._connect()) as counted:
        rows = store.list_all(limit=25)
    assert len(rows) == 25
    assert len(counted) <= 2, "\n".join(counted.statements)


def test_the_cost_sort_prices_every_match_before_it_can_drop_any(store):
    """`sort="cost"` is the one list path with no page bound.

    The key is not a column, so every matching row must be priced before any can
    be dropped — which is why `_conversation_costs` chunks its `IN (...)`. Still
    two statements, over 60 rows, to return 5.
    """
    _seed(store, 60)
    with _Counter(store._connect()) as counted:
        rows = store.search_conversations(owner="probe@example.com", limit=5, sort="cost")
    assert len(rows) == 5
    assert len(counted) <= 2, "\n".join(counted.statements)


def test_the_number_is_the_same_number(store):
    """ANTI-VACUITY, and the assertion that matters most.

    Two statements is trivially achievable by not computing the cost at all.
    This prices one thread through the batched path and through `cost.total_cost`
    over the real message rows, and requires them to agree exactly.
    """
    from app.cost import total_cost
    _seed(store, 3)
    listed = store.search_conversations(owner="probe@example.com", limit=3)
    for row in listed:
        expected = total_cost(store.messages(row["id"]))
        assert expected > 0, "the fixture must produce a priced cost, or this proves nothing"
        assert row["total_cost_usd"] == expected


def test_a_thread_with_no_messages_is_zero_and_not_missing(store):
    # `_conversation_costs` seeds every id with 0.0 before the query, so a thread
    # the `IN (...)` returns no rows for reads as zero rather than as absent.
    store.create("empty", owner="probe@example.com")
    row = store.search_conversations(owner="probe@example.com", limit=1)[0]
    assert row["total_cost_usd"] == 0.0


def test_batching_survives_more_ids_than_one_IN_can_take(store, monkeypatch):
    """SQLite's default host-parameter ceiling is 999.

    `search_conversations(sort="cost")` passes every matching id, so the chunk
    size is not decoration. Driven by shrinking `_COST_BATCH` rather than by
    seeding a thousand threads: the behaviour under test is the chunking, and a
    test that takes a minute to prove it is one nobody runs.
    """
    monkeypatch.setattr(store, "_COST_BATCH", 3)
    _seed(store, 10)
    with _Counter(store._connect()) as counted:
        rows = store.search_conversations(owner="probe@example.com", limit=10, sort="cost")
    assert len(rows) == 10
    assert all(r["total_cost_usd"] > 0 for r in rows), "a chunk was dropped"
    # 1 list + ceil(10 / 3) = 4 message fetches.
    assert len(counted) == 5, "\n".join(counted.statements)


def test_the_owner_index_exists_and_the_planner_uses_it(store):
    """`idx_conversations_owner_updated`, created in the MIGRATION and never in
    `_SCHEMA` — the schema's own note says why: `_connect` runs that script on
    every fresh connection, and an index naming a column only the migration adds
    raises `no such column` and takes the connection down with it.

    `(owner, updated_at DESC)` in that order, because that is the sidebar's query:
    an index on owner alone still leaves the sort.
    """
    conn = store._connect()
    names = {r[1] for r in conn.execute(
        "SELECT * FROM sqlite_master WHERE type='index' AND tbl_name='conversations'")}
    assert "idx_conversations_owner_updated" in names

    plan = "\n".join(str(tuple(r)) for r in conn.execute(
        "EXPLAIN QUERY PLAN SELECT * FROM conversations "
        "WHERE owner=? ORDER BY updated_at DESC LIMIT 50", ("x",)))
    assert "idx_conversations_owner_updated" in plan, plan
    # …and no sort step, which is the half an owner-only index would not buy.
    assert "TEMP B-TREE" not in plan, plan
