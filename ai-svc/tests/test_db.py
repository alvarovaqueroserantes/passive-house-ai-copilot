"""Tests for the Postgres/PostGIS/pgvector + Redis database layer (S9-T01).

These tests exercise the db module with and without a real Postgres/Redis backend.
All tests must pass in CI where neither Postgres nor Redis is running — the module
must degrade gracefully and never crash the application.
"""
from __future__ import annotations

import asyncio
import json
import math
import subprocess
import sys
import os
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


# ── helpers ──────────────────────────────────────────────────────────────────────
from app import data as _bodye_data  # noqa: E402
import pytest
pytestmark = pytest.mark.skipif(
    not _bodye_data.BODYE_LOADER_AVAILABLE,
    reason="needs the BODYE reference loader, which is not part of the public copy",
)

def _make_embedding(dim: int = 384) -> list[float]:
    """Return a normalised random embedding of the given dimension."""
    import random

    random.seed(42)
    vec = [random.random() for _ in range(dim)]
    norm = math.sqrt(sum(v * v for v in vec))
    return [v / norm for v in vec]


# ── settings ─────────────────────────────────────────────────────────────────────
class TestSettings:
    def test_datatabase_url_defaults_empty(self):
        """DATABASE_URL must default to empty (backward compat — no Postgres)."""
        from app.settings import settings

        assert settings.DATABASE_URL == ""

    def test_redis_url_defaults_empty(self):
        """REDIS_URL must default to empty (backward compat — no Redis)."""
        from app.settings import settings

        assert settings.REDIS_URL == ""

    def test_db_path_still_exists(self):
        """DB_PATH must still point to SQLite for backward compat."""
        from app.settings import settings

        assert "arx.sqlite3" in settings.DB_PATH or settings.DB_PATH.endswith(".db")


# ── db module — SQLite fallback (no Postgres configured) ─────────────────────────
class TestDbModuleNoPostgres:
    """When DATABASE_URL is empty, the db module must initialise cleanly
    without a crash and all Postgres-specific functions must degrade gracefully."""

    def test_use_postgres_is_false(self):
        from app import db

        assert db.USE_POSTGRES is False

    def test_get_async_engine_creates_sqlite(self):
        from app import db

        engine = db.get_async_engine()
        assert engine is not None
        url_str = str(engine.url)
        assert "sqlite" in url_str or "aiosqlite" in url_str

    def test_session_factory_works(self):
        from app import db

        factory = db.get_session_factory()
        assert factory is not None

    def test_run_migrations_is_noop_without_postgres(self, caplog):
        from app import db

        db.run_migrations()
        assert True  # no crash is the test

    def test_init_db_does_not_crash(self):
        from app import db

        db.init_db()  # must not raise

    def test_pg_nearest_climate_returns_none_without_postgres(self):
        from app import db

        result = asyncio.run(db.pg_nearest_climate(52.0, 13.0))
        assert result is None  # no Postgres → no result

    def test_pg_vector_search_returns_empty_without_postgres(self):
        from app import db

        emb = _make_embedding(384)
        results = asyncio.run(db.pg_vector_search(emb, top_k=5))
        assert results == []

    def test_get_db_dependency_yields_session(self):
        """Verify the get_db async generator yields a session (requires greenlet)."""
        from app import db

        async def _run():
            gen = db.get_db()
            session = await gen.__anext__()
            assert session is not None
            try:
                await gen.aclose()
            except (StopAsyncIteration, RuntimeError):
                pass  # SQLAlchemy may raise RuntimeError on close in test env

        asyncio.run(_run())


# ── Redis fallback (no Redis configured) ─────────────────────────────────────────
class TestRedisFallback:
    """When REDIS_URL is empty, Redis functions must return safe defaults."""

    def test_redis_available_is_false(self):
        from app import db

        assert db.redis_available() is False

    def test_rate_limit_check_returns_true(self):
        """When Redis is unavailable, rate_limit_check returns True (allow)."""
        from app import db

        assert db.rate_limit_check("127.0.0.1", 90) is True

    def test_redis_cache_get_returns_none(self):
        from app import db

        assert db.redis_cache_get("test-key") is None

    def test_redis_cache_set_returns_false(self):
        from app import db

        assert db.redis_cache_set("test-key", "value") is False


# ── pg_nearest_climate with mocked Postgres ──────────────────────────────────────
class TestPgNearestClimateMock:
    """Test PostGIS nearest_climate logic with a mocked database session."""

    def test_returns_bodye_within_50km(self):
        """When a BODYE station is within 50 km, it should be returned."""
        from app import db

        mock_row = MagicMock()
        mock_row.uid = "DE:0001c"
        mock_row.name = "Berlin"
        mock_row.country = "DE"
        mock_row.lat = 52.5
        mock_row.lon = 13.4
        mock_row.source = "bodye"
        mock_row.distance_km = "3.2"

        mock_result = MagicMock()
        mock_result.fetchone = MagicMock(return_value=mock_row)

        mock_session = AsyncMock()
        mock_session.execute = AsyncMock(return_value=mock_result)

        # Build an async context manager that yields the mock session
        class _AsyncCtxMgr:
            def __init__(self, sess):
                self._sess = sess

            async def __aenter__(self):
                return self._sess

            async def __aexit__(self, *args):
                pass

        mock_factory = MagicMock()
        mock_factory.return_value = _AsyncCtxMgr(mock_session)

        async def _run():
            with patch.object(db, "USE_POSTGRES", True), patch.object(
                db, "get_session_factory", return_value=mock_factory
            ):
                return await db.pg_nearest_climate(52.5, 13.4)

        result = asyncio.run(_run())
        assert result is not None
        assert result["uid"] == "DE:0001c"
        assert result["source"] == "bodye"
        assert result["distance_km"] <= 50.0

    def test_falls_back_when_outside_threshold(self):
        """When nearest BODYE is >50 km and no EPW within 100 km, return None."""
        from app import db

        mock_result = MagicMock()
        mock_result.fetchone = MagicMock(return_value=None)

        mock_session = AsyncMock()
        mock_session.execute = AsyncMock(return_value=mock_result)

        class _AsyncCtxMgr:
            def __init__(self, sess):
                self._sess = sess

            async def __aenter__(self):
                return self._sess

            async def __aexit__(self, *args):
                pass

        mock_factory = MagicMock()
        mock_factory.return_value = _AsyncCtxMgr(mock_session)

        async def _run():
            with patch.object(db, "USE_POSTGRES", True), patch.object(
                db, "get_session_factory", return_value=mock_factory
            ):
                return await db.pg_nearest_climate(0.0, 0.0)

        result = asyncio.run(_run())
        assert result is None


# ── Migration structure (parse source file, no import) ───────────────────────────
class TestMigrationStructure:
    """Verify the Alembic migration tree is well-formed by parsing the source."""

    @staticmethod
    def _migration_source() -> str:
        mig_path = (
            Path(__file__).resolve().parents[1]
            / "migrations"
            / "versions"
            / "001_initial_schema.py"
        )
        return mig_path.read_text()

    def test_migration_file_exists(self):
        source = self._migration_source()
        assert "def upgrade" in source
        assert "def downgrade" in source

    def test_revision_is_001(self):
        source = self._migration_source()
        assert 'revision = "001"' in source

    def test_down_revision_is_none(self):
        source = self._migration_source()
        assert "down_revision = None" in source

    def test_upgrade_creates_tables(self):
        source = self._migration_source()
        assert "CREATE TABLE" in source


# ── PostGIS SQL correctness (compile-time checks) ────────────────────────────────
class TestPostgisSqlCorrectness:
    """Verify the PostGIS SQL strings in db.py contain the correct operators."""

    def test_st_distance_used_in_query(self):
        """The PostGIS nearest-climate query must use ST_Distance, not haversine."""
        from app import db
        import inspect

        source = inspect.getsource(db.pg_nearest_climate)
        assert "ST_Distance" in source
        assert "ST_DWithin" in source
        # PostGIS kNN operator
        assert "<->" in source

    def test_pgvector_cosine_operator_used(self):
        """pgvector search must use the <=> cosine distance operator."""
        from app import db
        import inspect

        source = inspect.getsource(db.pg_vector_search)
        assert "<=>" in source  # pgvector cosine distance


# ── Migration DDL contains required tables ───────────────────────────────────────
class TestMigrationDdl:
    """Verify the initial migration creates all required tables and indexes."""

    @staticmethod
    def _migration_source() -> str:
        mig_path = (
            Path(__file__).resolve().parents[1]
            / "migrations"
            / "versions"
            / "001_initial_schema.py"
        )
        return mig_path.read_text()

    def test_knowledge_chunks_table_in_migration(self):
        source = self._migration_source()
        assert "knowledge_chunks" in source
        assert "vector(384)" in source

    def test_hnsw_index_in_migration(self):
        source = self._migration_source()
        assert "hnsw" in source.lower()

    def test_postgis_extension_in_migration(self):
        source = self._migration_source()
        assert "postgis" in source.lower()

    def test_pgvector_extension_in_migration(self):
        source = self._migration_source()
        assert "CREATE EXTENSION IF NOT EXISTS vector" in source

    def test_climate_geom_column(self):
        source = self._migration_source()
        assert "geography(Point, 4326)" in source

    def test_climate_gist_index(self):
        source = self._migration_source()
        assert "climate_geom_idx" in source
        assert "gist" in source.lower()

    def test_platform_tables(self):
        source = self._migration_source()
        assert "platform.projects" in source
        assert "platform.conversations" in source


# ── Store.nearest_climate with PostGIS fallback ──────────────────────────────────
class TestStoreNearestClimateWithPostgres:
    """Verify Store.nearest_climate can fall back to PostGIS and still work."""

    def test_nearest_climate_returns_result_without_postgres(self):
        """Without Postgres configured, nearest_climate must still return a BODYE
        station (Berlin ~ lat 52.5, lon 13.4 is close to many German stations)."""
        from app.data import get_store

        store = get_store()
        result = store.nearest_climate(52.5, 13.4)
        assert result is not None
        assert "uid" in result
        assert "distance_km" in result
        assert result["distance_km"] <= 200  # must find something nearby

    def test_nearest_climate_returns_era5_for_ocean(self):
        """For a coordinate in the middle of the ocean, ERA5 fallback should work."""
        from app.data import get_store

        store = get_store()
        # Middle of the Pacific — no BODYE/EPW stations nearby
        result = store.nearest_climate(-40.0, -120.0)
        assert result is not None
        # May be ERA5 or distant station; just verify it doesn't crash
        assert "uid" in result


# ── Climate coverage endpoint ────────────────────────────────────────────────────
class TestClimateCoverage:
    """Tests for GET /climate/coverage."""

    def test_coverage_returns_expected_keys(self):
        from app.main import climate_coverage

        result = climate_coverage()
        assert "bodye_stations" in result
        assert "epw_stations" in result
        assert "era5_coverage" in result
        assert "by_country" in result
        assert "total_countries_with_stations" in result

    def test_coverage_counts_match_store(self):
        from app.data import get_store
        from app.main import climate_coverage

        store = get_store()
        result = climate_coverage()
        assert result["bodye_stations"] == len(store.climate)
        assert result["epw_stations"] == len(store._epw_index)
        assert result["total_countries_with_stations"] > 0


# ── Schema.sql consistency with migration ────────────────────────────────────────
class TestSchemaSqlConsistency:
    """Verify data/schema.sql is consistent with the Alembic migration."""

    def test_schema_sql_has_knowledge_chunks(self):
        """The parked schema.sql must now include knowledge_chunks."""
        schema_path = Path(__file__).resolve().parents[2] / "data" / "schema.sql"
        content = schema_path.read_text()
        assert "knowledge_chunks" in content
        assert "vector(384)" in content
        assert "hnsw" in content.lower()


# ── Redis wiring in main.py ──────────────────────────────────────────────────────
class TestMainRedisWiring:
    """Verify main.py rate_limit and cache functions wire Redis correctly."""

    def test_rate_limit_function_exists_and_uses_redis(self):
        import inspect
        from app.main import rate_limit

        source = inspect.getsource(rate_limit)
        assert "redis" in source.lower()

    def test_cache_get_uses_redis(self):
        import inspect
        from app.main import _cache_get

        source = inspect.getsource(_cache_get)
        assert "redis" in source.lower()

    def test_cache_put_uses_redis(self):
        import inspect
        from app.main import _cache_put

        source = inspect.getsource(_cache_put)
        assert "redis" in source.lower()


# ── Alembic env.py structure ─────────────────────────────────────────────────────
class TestAlembicEnv:
    """Verify migrations/env.py is well-formed."""

    def test_env_py_exists_and_has_run_migrations(self):
        env_path = (
            Path(__file__).resolve().parents[1] / "migrations" / "env.py"
        )
        source = env_path.read_text()
        assert "run_migrations_online" in source
        assert "run_migrations_offline" in source


# ── EPW bulk ingestion (S9-T02) ──────────────────────────────────────────────────
class TestEpwIngest:
    """Tests for data/ingest_epw_bulk.py — EPW header parsing and deduplication."""

    def test_ingest_script_is_syntax_valid(self):
        """The ingest script must be valid Python."""
        ingest_path = (
            Path(__file__).resolve().parents[2] / "data" / "ingest_epw_bulk.py"
        )
        source = ingest_path.read_text()
        import ast
        ast.parse(source)  # raises SyntaxError on failure
        assert True

    def test_ingest_script_has_download_command(self):
        ingest_path = (
            Path(__file__).resolve().parents[2] / "data" / "ingest_epw_bulk.py"
        )
        source = ingest_path.read_text()
        assert "--download" in source
        assert "--parse" in source
        assert "--pg-load" in source

    def test_ingest_script_has_dedup_logic(self):
        """Deduplication rules must be present in the script."""
        ingest_path = (
            Path(__file__).resolve().parents[2] / "data" / "ingest_epw_bulk.py"
        )
        source = ingest_path.read_text()
        assert "30" in source  # 30 km BODYE proximity threshold
        assert "haversine" in source.lower() or "_haversine_km" in source

    def test_regions_dict_has_entries(self):
        """The REGIONS dict must have at least the major WMO regions."""
        import importlib.util
        ingest_path = (
            Path(__file__).resolve().parents[2] / "data" / "ingest_epw_bulk.py"
        )
        spec = importlib.util.spec_from_file_location("ingest_epw_bulk", ingest_path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        assert len(mod.REGIONS) >= 5
        assert "WMO_Region_6_Europe" in mod.REGIONS
        assert "WMO_Region_4_North_and_Central_America" in mod.REGIONS

    def test_climate_one_building_base_url(self):
        ingest_path = (
            Path(__file__).resolve().parents[2] / "data" / "ingest_epw_bulk.py"
        )
        source = ingest_path.read_text()
        assert "climate.onebuilding.org" in source

    def test_epw_header_parser_handles_missing_file(self):
        """_parse_epw_header must return None for a nonexistent file."""
        import importlib.util
        ingest_path = (
            Path(__file__).resolve().parents[2] / "data" / "ingest_epw_bulk.py"
        )
        spec = importlib.util.spec_from_file_location("ingest_epw_bulk", ingest_path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        result = mod._parse_epw_header(Path("/nonexistent/epw/file.epw"))
        assert result is None

    def test_haversine_km_is_correct(self):
        """_haversine_km should return ~0 for identical points and a known distance."""
        import importlib.util
        ingest_path = (
            Path(__file__).resolve().parents[2] / "data" / "ingest_epw_bulk.py"
        )
        spec = importlib.util.spec_from_file_location("ingest_epw_bulk", ingest_path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        # Same point → 0 km
        d = mod._haversine_km(52.5, 13.4, 52.5, 13.4)
        assert d < 0.01

        # Berlin (52.52, 13.40) to London (51.51, -0.12) ~ 930 km
        d = mod._haversine_km(52.52, 13.40, 51.51, -0.12)
        assert 900 < d < 1000


# ── Climate coverage endpoint with EPW data ──────────────────────────────────────
class TestClimateCoverageDetail:
    """Detailed tests for GET /climate/coverage endpoint."""

    def test_coverage_by_country_format(self):
        from app.main import climate_coverage

        result = climate_coverage()
        by_country = result["by_country"]
        assert isinstance(by_country, list)
        if by_country:
            entry = by_country[0]
            assert "country" in entry
            assert "bodye_stations" in entry
            assert "epw_stations" in entry

    def test_coverage_avg_gap_is_numeric_or_none(self):
        from app.main import climate_coverage

        result = climate_coverage()
        avg_gap = result.get("avg_nearest_bodye_gap_km")
        assert avg_gap is None or isinstance(avg_gap, (int, float))


# ── Existing climate tests still pass (gate check) ───────────────────────────────
class TestExistingClimateApiUnaffected:
    """Verify existing climate endpoints are not broken by the S9 changes."""

    def test_climate_search_works(self):
        """GET /climate should still return results."""
        from app.data import get_store

        store = get_store()
        results = store.search_climate(q="Berlin", limit=10)
        assert isinstance(results, list)

    def test_climate_nearest_returns_berlin(self):
        """GET /climate/nearest for Berlin must find a station."""
        from app.data import get_store

        store = get_store()
        result = store.nearest_climate(52.5, 13.4)
        assert result is not None
        assert "uid" in result
        assert "distance_km" in result

    def test_climate_get_by_uid(self):
        """GET /climate/{uid} should find a known station."""
        from app.data import get_store

        store = get_store()
        # Use the first BODYE climate UID
        first_uid = store.climate[0]["uid"] if store.climate else None
        if first_uid:
            result = store.get_climate(first_uid)
            assert result is not None
            assert result["uid"] == first_uid


# ══ the parked Postgres path must fail LOUDLY ═════════════════════════════════
#
# `db.run_migrations()` did `import alembic.command` OUTSIDE its try, and
# `main.lifespan` wrapped the whole call in `except Exception: pass`. The shipped
# image has neither `alembic` nor a Postgres driver in `requirements.lock.txt`
# (checked: `grep -ci "psycopg|asyncpg" ai-svc/requirements.lock.txt` -> 0), so
# setting PLATFORM_DATABASE_URL on production raised ImportError, the lifespan
# swallowed it, and the platform carried on serving from SQLite while an
# operator had every reason to believe it had switched.
#
# That is the shape CLAUDE.md names for `NAME=`, wearing a different costume:
# configuration that reads as applied and is not. The parked path is allowed to
# be parked; it is not allowed to be parked SILENTLY.

_MIGRATION_PROBE = (
    "from app import db; db.run_migrations(); print('REASON:', db.parked_db_failure())"
)


def _run_migrations_under(url: str) -> subprocess.CompletedProcess:
    """A fresh process, because USE_POSTGRES is decided at import."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("PLATFORM_")}
    env["PLATFORM_DATABASE_URL"] = url
    env["PLATFORM_IGNORE_DOTENV"] = "1"
    env.setdefault("PATH", os.environ.get("PATH", ""))
    env.setdefault("SYSTEMROOT", os.environ.get("SYSTEMROOT", ""))
    return subprocess.run(
        [sys.executable, "-c", _MIGRATION_PROBE],
        cwd=str(Path(__file__).resolve().parents[1]), env=env,
        capture_output=True, text=True, timeout=180)


def test_a_database_url_that_cannot_work_says_so_instead_of_being_ignored():
    """Setting PLATFORM_DATABASE_URL on the shipped image must not look successful."""
    proc = _run_migrations_under("<REDACTED>localhost:5432/arx")
    assert proc.returncode == 0, (
        "run_migrations must not raise — a database that will not migrate is a "
        f"reason to degrade, not to refuse traffic.\n{proc.stderr[-600:]}")
    assert "REASON: None" not in proc.stdout, (
        "PLATFORM_DATABASE_URL was set, alembic is not installed, and "
        "parked_db_failure() is None — so the platform is on SQLite with "
        "nothing anywhere saying why. That is the defect this guards.")
    assert "alembic" in proc.stdout, (
        f"the recorded reason does not name what is missing: {proc.stdout!r}")


def test_no_database_url_records_no_failure():
    """The other direction: the ordinary case must stay quiet.

    A degradation that fires when nothing is wrong is read exactly as often as
    one that never fires, which is never.
    """
    env = {k: v for k, v in os.environ.items() if not k.startswith("PLATFORM_")}
    env["PLATFORM_IGNORE_DOTENV"] = "1"
    env.setdefault("PATH", os.environ.get("PATH", ""))
    env.setdefault("SYSTEMROOT", os.environ.get("SYSTEMROOT", ""))
    proc = subprocess.run(
        [sys.executable, "-c", _MIGRATION_PROBE],
        cwd=str(Path(__file__).resolve().parents[1]), env=env,
        capture_output=True, text=True, timeout=180)
    assert proc.returncode == 0, proc.stderr[-400:]
    assert "REASON: None" in proc.stdout, (
        f"a plain SQLite start recorded a failure: {proc.stdout!r}")


def test_the_reason_reaches_the_health_probe():
    """A module-level string nobody reads is the state this replaced.

    `main._degradations` is what turns it into something an operator sees, so
    the wiring is asserted rather than assumed — the same reason `backup.health`
    had to reach `/health` before the off-site push counted as fixed.
    """
    import inspect

    from app import main as main_module

    src = inspect.getsource(main_module._degradations)
    assert "parked_db_failure" in src, (
        "_degradations does not read db.parked_db_failure(), so the reason is "
        "recorded where only a log reader would find it.")
    assert "database_url_ignored" in src, (
        "the degradation has no name a monitor can match on.")
