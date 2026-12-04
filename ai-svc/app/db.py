"""
Postgres/PostGIS/pgvector + Redis database layer (production target).

When ``settings.DATABASE_URL`` is set, this module provides:
- Async SQLAlchemy engine + session for Postgres (asyncpg).
- PostGIS geography queries (nearest-climate via ST_Distance).
- pgvector similarity search on knowledge_chunks.
- Alembic migration runner (``init_db`` applies pending migrations).

When ``settings.DATABASE_URL`` is empty, everything degrades gracefully to
the existing in-memory Store + SQLite backend — no breakage.

Redis follows the same pattern: use it when ``settings.REDIS_URL`` is set,
fall back to in-memory dicts otherwise.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import AsyncGenerator, Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from .settings import settings

_log = logging.getLogger("arx.db")

# ── Postgres / SQLite engine ────────────────────────────────────────────────────
_async_engine = None
_async_session_factory = None

USE_POSTGRES: bool = bool(settings.DATABASE_URL and settings.DATABASE_URL.strip())


def _build_async_url() -> str:
    """Return an async-compatible database URL.

    If DATABASE_URL is set (Postgres), ensure it uses the asyncpg driver.
    Otherwise, build a SQLite+aiosqlite URL from DB_PATH.
    """
    if USE_POSTGRES:
        url = settings.DATABASE_URL.strip()
        # Normalise: ensure asyncpg driver is present.
        if "asyncpg" not in url:
            url = url.replace("postgresql://", "postgresql+asyncpg://", 1)
        return url
    # SQLite fallback
    db_path = settings.DB_PATH
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    return f"sqlite+aiosqlite:///{db_path}"


def get_async_engine():
    """Return the module-level async SQLAlchemy engine (lazy init)."""
    global _async_engine
    if _async_engine is None:
        url = _build_async_url()
        _async_engine = create_async_engine(
            url,
            echo=False,
            pool_size=5 if USE_POSTGRES else 1,
            max_overflow=10 if USE_POSTGRES else 0,
            pool_pre_ping=USE_POSTGRES,
        )
        _log.info("Database engine created: %s", "postgres" if USE_POSTGRES else "sqlite")
    return _async_engine


def get_session_factory() -> async_sessionmaker:
    """Return the module-level async session factory (lazy init)."""
    global _async_session_factory
    if _async_session_factory is None:
        _async_session_factory = async_sessionmaker(
            get_async_engine(),
            class_=AsyncSession,
            expire_on_commit=False,
        )
    return _async_session_factory


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency — yields an async DB session and closes it on teardown."""
    factory = get_session_factory()
    async with factory() as session:
        try:
            yield session
        finally:
            await session.close()


# ── Migration runner ────────────────────────────────────────────────────────────
def _alembic_cfg():
    """Return an Alembic Config pointed at our migration directory."""
    from alembic.config import Config

    alembic_dir = Path(__file__).resolve().parent.parent / "migrations"
    ini_path = alembic_dir / "alembic.ini"
    cfg = Config(str(ini_path))
    cfg.set_main_option("script_location", str(alembic_dir))
    # Override sqlalchemy.url for offline mode
    if USE_POSTGRES:
        cfg.set_main_option("sqlalchemy.url", settings.DATABASE_URL.strip())
    else:
        cfg.set_main_option("sqlalchemy.url", f"sqlite:///{settings.DB_PATH}")
    return cfg


#: Why the Postgres path did not engage, if it was asked to and could not.
#:
#: A module-level string rather than a log line, because a log line in a
#: container nobody tails is the same as no line at all — and this is precisely
#: the state an operator is most likely to be wrong about. Read by
#: `main._degradations`, so it reaches `/health`.
_PARKED_DB_FAILURE: "str | None" = None


def _record_parked_db_failure(reason: str) -> None:
    global _PARKED_DB_FAILURE
    _PARKED_DB_FAILURE = reason
    _log.error("parked database path: %s", reason)


def parked_db_failure() -> "str | None":
    """The reason PLATFORM_DATABASE_URL did not take effect, or None."""
    return _PARKED_DB_FAILURE


def run_migrations() -> None:
    """Apply pending Alembic migrations.  Idempotent — safe to call at every startup.

    When not using Postgres (SQLite fallback), the migration is a no-op — the
    SQLite schema is self-healing via conversations.py / projects.py.
    """
    if not USE_POSTGRES:
        _log.info("Skipping Alembic migrations (SQLite fallback).")
        return

    # `import alembic.command` USED TO SIT OUTSIDE THIS TRY, and the caller in
    # `main.lifespan` wrapped the whole thing in `except Exception: pass`. So on
    # the shipped image — which has neither `alembic` nor a Postgres driver in
    # `requirements.lock.txt` — setting PLATFORM_DATABASE_URL raised ImportError, the
    # lifespan swallowed it, and the platform kept running on SQLite while an
    # operator had every reason to believe it had switched. That is the
    # `NAME=`-shaped trap CLAUDE.md warns about, in a different costume: a
    # configuration that reads as applied and is not.
    #
    # It is inside the try now, and the failure is RECORDED rather than logged
    # and forgotten, so `/health` can say it out loud.
    try:
        import alembic.command
    except ImportError as exc:
        _record_parked_db_failure(
            f"PLATFORM_DATABASE_URL is set but alembic is not installed ({exc}). "
            "The image ships neither alembic nor a Postgres driver, so this "
            "process is running on SQLite regardless of that variable.")
        return

    cfg = _alembic_cfg()
    try:
        alembic.command.upgrade(cfg, "head")
        _log.info("Alembic migrations applied successfully.")
    except Exception as exc:  # noqa: BLE001
        _record_parked_db_failure(f"Alembic migration failed: {exc}")
        _log.exception("Alembic migration failed — continuing on SQLite.")


def init_db() -> None:
    """Startup hook: warm the engine + run any pending migrations."""
    get_async_engine()  # warm
    run_migrations()


# ── PostGIS queries ─────────────────────────────────────────────────────────────
async def pg_nearest_climate(lat: float, lon: float) -> Optional[dict]:
    """Three-tier climate lookup using PostGIS ST_Distance.

    Returns the nearest climate dataset within the tier thresholds, or None.
    Uses the ``bodye.climate_datasets`` table with its ``geom geography(Point,4326)`` column.

    Tier 1:  BODYE certified  (<= 50 km)
    Tier 2:  EPW           (<= 100 km)
    Tier 3:  ERA5          (always available — handled by caller)
    """
    if not USE_POSTGRES:
        return None

    point_wkt = f"SRID=4326;POINT({lon} {lat})"
    factory = get_session_factory()
    async with factory() as session:
        # Tier 1 — BODYE within 50 km
        result = await session.execute(
            text("""
                SELECT uid, name, country, lat, lon, source,
                       ST_Distance(geom, ST_GeogFromText(:pt)) / 1000.0 AS distance_km
                FROM bodye.climate_datasets
                WHERE source = 'bodye'
                  AND ST_DWithin(geom, ST_GeogFromText(:pt), 50000)
                ORDER BY geom <-> ST_GeogFromText(:pt)
                LIMIT 1
            """),
            {"pt": point_wkt},
        )
        row = result.fetchone()
        if row:
            return _row_to_climate(row)

        # Tier 2 — EPW within 100 km
        result = await session.execute(
            text("""
                SELECT uid, name, country, lat, lon, source,
                       ST_Distance(geom, ST_GeogFromText(:pt)) / 1000.0 AS distance_km
                FROM bodye.climate_datasets
                WHERE source = 'epw'
                  AND ST_DWithin(geom, ST_GeogFromText(:pt), 100000)
                ORDER BY geom <-> ST_GeogFromText(:pt)
                LIMIT 1
            """),
            {"pt": point_wkt},
        )
        row = result.fetchone()
        if row:
            return _row_to_climate(row)

    return None


def _row_to_climate(row) -> dict:
    """Convert a climate_datasets row to the same summary dict shape as Store."""
    return {
        "uid": row.uid,
        "name": row.name,
        "country": row.country,
        "lat": row.lat,
        "lon": row.lon,
        "source": row.source if hasattr(row, "source") and row.source else "bodye",
        "distance_km": round(float(row.distance_km), 1),
    }


# ── pgvector similarity search ──────────────────────────────────────────────────
async def pg_vector_search(
    query_embedding: list[float],
    top_k: int = 10,
    min_score: float = 0.0,
) -> list[dict]:
    """Search knowledge_chunks via pgvector <=> cosine distance.

    Returns chunks sorted by cosine similarity (highest first), with scores
    converted to similarity = 1 - cosine_distance.
    """
    if not USE_POSTGRES:
        return []

    factory = get_session_factory()
    # Build the vector literal — pgvector accepts array syntax
    vec_str = "[" + ",".join(str(v) for v in query_embedding) + "]"

    async with factory() as session:
        try:
            result = await session.execute(
                text(f"""
                    SELECT chunk_id, doc_id, title, source, url, section, licence, text,
                           1.0 - (embedding <=> :vec::vector) AS similarity
                    FROM bodye.knowledge_chunks
                    WHERE embedding IS NOT NULL
                    ORDER BY embedding <=> :vec::vector
                    LIMIT :k
                """),
                {"vec": vec_str, "k": top_k},
            )
            rows = result.fetchall()
            out = []
            for r in rows:
                sim = float(r.similarity) if r.similarity is not None else 0.0
                if sim < min_score:
                    continue
                out.append({
                    "chunk_id": r.chunk_id,
                    "doc_id": r.doc_id,
                    "title": r.title,
                    "source": r.source,
                    "url": r.url,
                    "section": r.section,
                    "licence": r.licence,
                    "text": r.text,
                    "score": round(sim, 4),
                })
            return out
        except Exception:
            _log.exception("pgvector search failed")
            return []


# ── Redis rate-limit / cache ────────────────────────────────────────────────────
_redis_client: Optional[object] = None
_redis_available: bool = False


def _get_redis():
    """Lazy-init Redis client. Returns None if Redis is not configured or unreachable."""
    global _redis_client, _redis_available
    if _redis_client is not None:
        return _redis_client
    if not settings.REDIS_URL or not settings.REDIS_URL.strip():
        _redis_available = False
        return None
    try:
        import redis as _redis

        _redis_client = _redis.from_url(
            settings.REDIS_URL.strip(),
            socket_connect_timeout=2,
            socket_timeout=2,
            decode_responses=True,
        )
        _redis_client.ping()
        _redis_available = True
        _log.info("Redis connected: %s", settings.REDIS_URL)
    except Exception:
        _log.warning("Redis unavailable at %s — falling back to in-memory.", settings.REDIS_URL)
        _redis_client = None
        _redis_available = False
    return _redis_client


def redis_available() -> bool:
    """Return True if Redis is configured *and* reachable."""
    _get_redis()
    return _redis_available


def rate_limit_check(client_ip: str, max_per_min: int = 90) -> bool:
    """Redis-backed sliding-window rate limiter.  Returns True if the request is allowed.

    Uses a simple fixed-window approach: INCR a per-minute key, EXPIRE on first set.
    Falls back to returning True (allow) if Redis is unavailable — the caller
    should maintain its own in-memory fallback in that case.
    """
    r = _get_redis()
    if r is None:
        return True  # caller must fall back to in-memory
    import time

    window_ts = int(time.time() // 60)
    key = f"rl:{client_ip}:{window_ts}"
    try:
        count = r.incr(key)
        if count == 1:
            r.expire(key, 90)  # TTL slightly longer than window for safety
        return count <= max_per_min
    except Exception:
        return True  # Redis error → allow (caller's in-memory limiter catches)


def redis_cache_get(key: str) -> Optional[str]:
    """Get a cached value from Redis. Returns None on miss or error."""
    r = _get_redis()
    if r is None:
        return None
    try:
        return r.get(f"cache:{key}")
    except Exception:
        return None


def redis_cache_set(key: str, value: str, ttl: int = 3600) -> bool:
    """Set a cached value in Redis with TTL in seconds."""
    r = _get_redis()
    if r is None:
        return False
    try:
        r.setex(f"cache:{key}", ttl, value)
        return True
    except Exception:
        return False
