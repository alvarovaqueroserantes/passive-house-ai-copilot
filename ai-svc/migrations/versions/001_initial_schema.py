"""Initial schema — Postgres/PostGIS/pgvector (activates data/schema.sql)

Creates the full production schema: bodye.manufacturers, bodye.components,
bodye.climate_datasets (with PostGIS geom), bodye.buildings, bodye.knowledge_chunks
(with pgvector embedding), plus platform tables (projects, conversations).

Revision ID: 001
Revises: None
Create Date: 2026-08-07
"""
from alembic import op

# revision identifiers
revision = "001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ── Extensions ────────────────────────────────────────────────────────────
    op.execute("CREATE EXTENSION IF NOT EXISTS postgis")
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    # ── Schema ────────────────────────────────────────────────────────────────
    op.execute("CREATE SCHEMA IF NOT EXISTS bodye")

    # ── bodye.manufacturers ─────────────────────────────────────────────────────
    op.execute("""
        CREATE TABLE IF NOT EXISTS bodye.manufacturers (
            slug             text PRIMARY KEY,
            name             text NOT NULL,
            component_count  integer NOT NULL DEFAULT 0,
            component_types  text
        )
    """)

    # ── bodye.components ────────────────────────────────────────────────────────
    op.execute("""
        CREATE TABLE IF NOT EXISTS bodye.components (
            pk               text PRIMARY KEY,
            cert_id          text,
            type             text NOT NULL,
            name             text NOT NULL,
            manufacturer     text,
            manuf_slug       text REFERENCES bodye.manufacturers(slug),
            detail_url       text,
            certified_since  text,
            climate_zone     text,
            specs            jsonb NOT NULL DEFAULT '{}'::jsonb,
            frame_edges      jsonb
        )
    """)
    op.execute(
        "CREATE INDEX IF NOT EXISTS components_type_idx ON bodye.components (type)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS components_manuf_idx ON bodye.components (manuf_slug)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS components_specs_gin_idx ON bodye.components USING gin (specs)"
    )

    # ── bodye.climate_datasets ──────────────────────────────────────────────────
    op.execute("""
        CREATE TABLE IF NOT EXISTS bodye.climate_datasets (
            uid                text PRIMARY KEY,
            id                 text NOT NULL,
            country            text,
            name               text,
            source             text,
            year               text,
            lat                double precision,
            lon                double precision,
            altitude_m         double precision,
            design_value       double precision,
            monthly            jsonb NOT NULL,
            per_factors        jsonb,
            design_conditions  jsonb,
            geom               geography(Point, 4326)
        )
    """)
    op.execute(
        "CREATE INDEX IF NOT EXISTS climate_country_idx ON bodye.climate_datasets (country)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS climate_geom_idx ON bodye.climate_datasets USING gist (geom)"
    )
    # composite index for source-based tier queries
    op.execute(
        "CREATE INDEX IF NOT EXISTS climate_source_idx ON bodye.climate_datasets (source)"
    )

    # ── bodye.buildings ─────────────────────────────────────────────────────────
    op.execute("""
        CREATE TABLE IF NOT EXISTS bodye.buildings (
            id                          text PRIMARY KEY,
            display_id                  text,
            country                     text,
            state                       text,
            zip                         text,
            city                        text,
            object_type                 text,
            build_type                  text,
            construction_type           text,
            area_m2                     double precision,
            units                       double precision,
            year_built                  integer,
            certified                   boolean,
            heating_demand_kwh_m2a      double precision,
            heating_load_w_m2           double precision,
            cooling_load_w_m2           double precision,
            cooling_demand_kwh_m2a      double precision,
            primary_energy_kwh_m2a      double precision,
            per_demand_kwh_m2a          double precision,
            renewable_generation_kwh_m2a double precision,
            n50_ach                     double precision,
            wall_u                      double precision,
            floor_u                     double precision,
            roof_u                      double precision,
            frame_u                     double precision,
            glazing_ug                  double precision,
            glazing_g                   double precision,
            door_u                      double precision,
            climate                     text,
            heating_system              text,
            dhw_system                  text,
            ventilation_system          text,
            frame_product               text,
            glazing_product             text,
            build_cost                  text,
            structure_cost              text
        )
    """)
    op.execute(
        "CREATE INDEX IF NOT EXISTS buildings_country_idx ON bodye.buildings (country)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS buildings_buildtype_idx ON bodye.buildings (build_type)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS buildings_construction_idx ON bodye.buildings (construction_type)"
    )

    # ── bodye.knowledge_chunks (pgvector) ────────────────────────────────────────
    op.execute("""
        CREATE TABLE IF NOT EXISTS bodye.knowledge_chunks (
            chunk_id    text PRIMARY KEY,
            doc_id      text,
            title       text,
            source      text NOT NULL,
            url         text,
            section     text,
            licence     text,
            text        text NOT NULL,
            embedding   vector(384),
            created_at  timestamptz DEFAULT now()
        )
    """)
    op.execute(
        "CREATE INDEX IF NOT EXISTS knowledge_source_idx ON bodye.knowledge_chunks (source)"
    )
    # HNSW index for fast approximate nearest-neighbor cosine search
    op.execute(
        "CREATE INDEX IF NOT EXISTS knowledge_embedding_hnsw_idx ON bodye.knowledge_chunks "
        "USING hnsw (embedding vector_cosine_ops)"
    )

    # ── Platform: projects (mirrors projects.py SQLite schema) ─────────────────
    op.execute("CREATE SCHEMA IF NOT EXISTS platform")
    op.execute("""
        CREATE TABLE IF NOT EXISTS platform.projects (
            id              text PRIMARY KEY,
            name            text NOT NULL,
            building_json   jsonb NOT NULL,
            climate_uid     text,
            created_at      timestamptz NOT NULL DEFAULT now(),
            updated_at      timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("""
        CREATE TABLE IF NOT EXISTS platform.design_versions (
            id              serial PRIMARY KEY,
            project_id      text NOT NULL REFERENCES platform.projects(id) ON DELETE CASCADE,
            version         integer NOT NULL,
            parent_version  integer,
            building_json   jsonb NOT NULL,
            result_json     jsonb,
            source          text NOT NULL,
            rationale_json  jsonb,
            created_at      timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_versions_project ON platform.design_versions (project_id, version)"
    )

    # ── Platform: conversations (mirrors conversations.py SQLite schema) ───────
    op.execute("""
        CREATE TABLE IF NOT EXISTS platform.conversations (
            id              text PRIMARY KEY,
            title           text NOT NULL,
            created_at      timestamptz NOT NULL DEFAULT now(),
            updated_at      timestamptz NOT NULL DEFAULT now(),
            design_context  jsonb
        )
    """)
    op.execute("""
        CREATE TABLE IF NOT EXISTS platform.messages (
            id              serial PRIMARY KEY,
            conversation_id text NOT NULL REFERENCES platform.conversations(id) ON DELETE CASCADE,
            role            text NOT NULL,
            content         text,
            tool_calls      jsonb,
            reasoning       text,
            tokens          integer DEFAULT 0,
            created_at      timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_messages_conv ON platform.messages (conversation_id, id)"
    )
    op.execute("""
        CREATE TABLE IF NOT EXISTS platform.message_feedback (
            message_id  integer PRIMARY KEY REFERENCES platform.messages(id) ON DELETE CASCADE,
            value       text NOT NULL,
            created_at  timestamptz NOT NULL DEFAULT now()
        )
    """)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS platform.message_feedback CASCADE")
    op.execute("DROP TABLE IF EXISTS platform.messages CASCADE")
    op.execute("DROP TABLE IF EXISTS platform.conversations CASCADE")
    op.execute("DROP TABLE IF EXISTS platform.design_versions CASCADE")
    op.execute("DROP TABLE IF EXISTS platform.projects CASCADE")
    op.execute("DROP SCHEMA IF EXISTS platform CASCADE")
    op.execute("DROP TABLE IF EXISTS bodye.knowledge_chunks CASCADE")
    op.execute("DROP TABLE IF EXISTS bodye.buildings CASCADE")
    op.execute("DROP TABLE IF EXISTS bodye.climate_datasets CASCADE")
    op.execute("DROP TABLE IF EXISTS bodye.components CASCADE")
    op.execute("DROP TABLE IF EXISTS bodye.manufacturers CASCADE")
    op.execute("DROP SCHEMA IF EXISTS bodye CASCADE")
