"""Alembic environment for Passive House Copilot — Postgres/PostGIS/pgvector target.

Reads DATABASE_URL from app.settings; falls back to an offline (no-DB) mode
when not configured so that ``alembic revision --autogenerate`` works even
without a live database.
"""
import os
import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import engine_from_config, pool

# Ensure the ai-svc/app package is importable.
_ai_svc = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ai_svc))

# Alembic Config object
config = context.config

# Logger
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Target metadata — we use raw SQL migrations (not ORM metadata) because the
# schema includes PostGIS/pgvector DDL that SQLAlchemy ORM cannot autogenerate.
target_metadata = None


def _get_url() -> str:
    """Resolve the database URL from PLATFORM_DATABASE_URL, or use a safe offline default."""
    url = os.environ.get("PLATFORM_DATABASE_URL", "")
    if url and url.strip():
        # Ensure asyncpg driver for online mode
        if "asyncpg" not in url:
            url = url.replace("postgresql://", "postgresql+asyncpg://", 1)
        return url
    # Offline fallback — Alembic can still generate SQL without a live DB.
    return "<REDACTED>localhost/platform_offline"


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode."""
    url = _get_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode."""
    url = _get_url()
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
        url=url,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
