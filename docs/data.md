# Data

Everything the platform stores and reads that is not code: the structured Body E reference datasets
that are half of Brain B, the application database, the files on disk, and the backups that protect
them. The knowledge corpus — the other half of Brain B — is covered in [rag.md](rag.md); this
document only says where it lives and who governs it.

Two rules run through all of it. **The database is the half that matters** — uploaded bytes without
the registry row that names and owns them are anonymous bytes. And **uploaded workbooks contain
client names and addresses**, which is why history is never rewritten and why nothing derived from a
workbook is tracked.

---

## 1. Structured reference datasets — `body_e_extracted_data/`

An offline extract of the Body E's public databases. It is reference data: a row
here carries the `reference_data` lane and is never a substitute for a number read from the user's
own workbook.

| Path | Rows | What it holds |
|---|---|---|
| `components/master_components.csv` / `.json` | 1,441 | the index: `pk`, `cert_id`, `type`, `name`, `manufacturer`, `manuf_slug`, `detail` URL |
| `components/<category>.csv` | 1,441 across 18 files | per-category certified specs; largest are `window` 502, `ventilationsmall` 366, `ventilationbig` 206, `constructionsystem` 81, `facadeanchor` 41 |
| `components/window_tables.json`, `door_tables.json` | 500 frames | per-frame edge tables (width, U, Ψ, Frsi) |
| `components/SUMMARY.md` | — | generated per-category field lists and examples |
| `buildings/buildings.csv` | 6,388 × 36 cols | location, type, area, units, year; energy KPIs; envelope U-values; systems; build cost |
| `buildings/buildings_full.json` | 6,388 | the same projects with 68 or more fields each, including descriptions and Body E component references |
| `buildings/BUILDINGS_SUMMARY.md` | — | generated distributions by country, build type, decade, KPI |
| `climate/climate_datasets.csv` / `.json` | 1,009 × 139 cols | id, country, name, source, year, lat/lon/altitude; monthly temperature, radiation (N/E/S/W/horizontal), dewpoint and sky temperature; design conditions; PER factors |
| `manufacturers.csv` | 517 × 4 cols | name, slug, component count, per-type breakdown |
| `scripts/` | 5 scripts | `crawl_details.py`, `crawl_buildings.py`, `extract_climate.py`, `structure_components.py`, `structure_buildings.py` |

**Provenance.** Components from the public component detail pages at `database.passivehouse.com`;
buildings from the public `passivehouse-database.org` AJAX API; climates extracted offline from a
PHPP workbook's `CERT_Klima_alle` range, so they are the monthly data PHPP itself calculates with
rather than the coarse zone integer the live endpoint returns. `body_e_extracted_data/README.md` is the
authority on provenance and on the known data-entry outliers in the building records.

### How it is loaded and who reads it

`data/load_body_e_extract.py` is the validated parser. It is stdlib-only and has three modes —
`--dry-run`, `--out load.sql` (batched Postgres INSERTs), `--dsn` (direct load) — but at runtime it
is used as a **parser library**: `ai-svc/app/data.py` imports `parse_components`, `parse_buildings`,
`parse_climate` and `parse_manufacturers` from it directly. No database is involved.

`ai-svc/app/data.py` holds a single `Store`, built once behind an `lru_cache` and warmed at startup
by `ai-svc/app/main.py`. Construction parses all four datasets, geocodes each building against the
climate stations, and builds the lookup indexes (`by_pk`, `by_id`, `climate_by_uid`, a geo list for
nearest-station search). Component text search lazily embeds all 1,441 component names with the same
fastembed model the RAG pipeline uses (`settings.RAG_MODEL`, 384 dimensions, ~2.2 MB) and falls back
to substring matching if that fails. Both sides take their prefix from
`settings.RAG_QUERY_INSTRUCTION` / `RAG_DOC_INSTRUCTION`, which are empty for BGE — until 2026-09-07
this index applied E5's `"passage: "` and `"query: "` to a BGE encoder. An optional
EPW index is layered on top when `PLATFORM_EPW_DIR` (or `data/epw/`) exists.

| Reader | Uses it for |
|---|---|
| `app/toolkit.py` — `lookup_reference_data` | the agent's only door into the datasets: `components`, `buildings`, `climates`, each row minted as a `record` evidence ref |
| `app/harness/graph_tools.py` — `get_thermal_bridge_data` | the junction catalogue (below), not the Body E extract |
| `app/main.py` routes | `/components*`, `/climate*`, `/buildings*`, `/data/freshness`, `/data/quality` |
| `app/cert_review.py`, `app/certification_pack.py` | certified-component and climate lookups for the submission pack |
| `app/error_scanner.py` | resolves a climate record and converts it with `data.climate_to_engine` |
| `app/data_quality.py` | quality counts over the shared `BUILDING_FIELD_BOUNDS` in `data/load_body_e_extract.py` |

The loader normalizes `glazing_g` percentage values in `(1, 100]` to ratios;
already fractional values are retained, and an explicit `%` is honored. Each
conversion carries `data_quality` with its raw value, method and normalized value.
Out-of-bounds numeric fields become `null`, with the original value and screening
bounds retained in `data_quality`. These are screening exceptions, not zeroes or
proof that the source is physically impossible. The same parser feeds SQL exports
and the runtime; original CSVs remain unchanged. SQL stores the screened scalar
columns; the original extract remains its raw provenance. API/tool building rows
include the diagnostic metadata, and missing fields sort last in either direction.

`/data/quality` still counts excluded values as failures. Area/unit-count warnings
are included in totals rather than only logged. Component placeholder `-` is
reported as missing, not a corrupt numeric value. None of these checks certifies
the source dataset or silently repairs suspect values such as `glazing_g=598`.

`get_freshness()` reports per-source age for the three Body E extracts plus the corpus
`manifest.json`, and marks a source stale past `PLATFORM_DATA_STALE_DAYS` (default 90). Since 2026-09-07
the three extract dates come from `body_e_extracted_data/PROVENANCE.json`, written by whoever gathered
the data (`scripts/stamp_provenance.py`), and each entry reports a `basis` saying whether the date
was recorded or fell back to the file's mtime.

The mtime was the whole answer before that, and it is the wrong one: it says when the bytes landed
on this disk, which is the checkout in a clone and the image build in the container. Production
therefore dated a July crawl to whenever it was last deployed and reported it fresh — and reset that
claim on every deploy, so the 90-day check could never fire.

### Standalone JSON data files under `data/`

| File | What it is | Read by |
|---|---|---|
| `data/junction_catalog.json` | 28 module-junction thermal-bridge entries over 6 parametric types; ψ (W/m·K) and χ (W/K), construction applicability, certified-product reference | `app/junction_catalog.py`, `app/harness/graph_tools.py`, `app/error_scanner.py` |
| `data/phpp_integration_map.json` | 66 named-range mappings against PHPP 10, plus 4 reference standards — the canonical map for workbook export | `app/phpp_export.py` |
| `data/epd_database.json` | 20 materials with A1–A3 and biogenic kgCO₂e/kg, density and source | **nothing** — no code, test or config references it |

### Climate acquisition scripts — build-time only

None of these runs inside the service; each is invoked by hand.

| Script | What it does |
|---|---|
| `data/ingest_epw_bulk.py` | downloads `.epw` archives from `climate.onebuilding.org`, parses headers, converts to Platform `Climate` shape, and writes either the Postgres `body_e.climate_datasets` table or a local index; documents the Body E/EPW/ERA5 preference distances |
| `ai-svc/data/acquire_epw.py` | downloads a curated global subset of DOE EnergyPlus `.epw` files into `data/epw/` (gitignored); `--full` takes the whole dataset |
| `ai-svc/data/refresh_components.py` | re-runs the component crawler, diffs against the current extract and updates `body_e_extracted_data/components/` when it differs. It expects the crawler at `data/crawl_details.py`; the crawler in this tree is `body_e_extracted_data/scripts/crawl_details.py`, so the path has to be supplied |

---

## 2. The knowledge corpus — `data/knowledge/`

`chunks.jsonl` (5,998 chunks as of 2026-09-25) and the vector index `vectors.npz` are **tracked in git**, because
the container image copies them and a release must carry exactly the index whose recall was measured;
`manifest.json` records the per-source chunk counts and `retrieval_env.json` records the encoder,
reranker and library versions that score belongs to. The build-time inputs `raw/` and `normalized/`
are gitignored, as is the local `.fastembed_cache/`. **`data/knowledge/SOURCES.md` is the licensing
authority** — it says, per source, whether material may be quoted at all and in what form; tracking a
file changed where it lives, not what the product may do with it. Ingestion, indexing, retrieval and
the evaluation harness are in [rag.md](rag.md).

---

## 3. The application database

One SQLite file, `data/arx.sqlite3`, overridden by **`PLATFORM_DB_PATH`** (`ai-svc/app/settings.py`). It
is opened in **WAL** journal mode with `synchronous=2`; `ai-svc/app/sqlite_store.py` is the single
connect helper and takes every pragma as an explicit argument with no default, so a busy timeout or a
foreign-key setting has to be stated rather than inherited. Five store modules route through it
(`conversations`, `memory`, `workspace`, `phpp_projects`, `phpp_graph_store`); `projects` and
`telemetry` keep their own connect bodies and run with `foreign_keys=0`.

| Table | Declared in | Key columns |
|---|---|---|
| `conversations` | `app/conversations.py` | `id`, `title`, `owner`, `created_at`/`updated_at`, `design_context`, `carry_json`, `project_id`, `plan_json`, `plan_mode_json` |
| `messages` | `app/conversations.py` | `id`, `conversation_id` (FK, CASCADE), `role`, `content`, `tool_calls`, `reasoning`, `tokens`, `usage_json`, `total_tokens`, `ledger_json`, `header_json` |
| `message_feedback` | `app/conversations.py` | `message_id` (PK, FK CASCADE), `value`, `created_at` |
| `turn_events` | `app/conversations.py` | `id`, `conversation_id`, `message_id` (bound at end of turn), `turn_id`, `seq`, `round`, `type`, `name`, `t_start`/`t_end`, `ok`, `code`, `card`, `meta_json`, `refs_json` |
| `uploads` | `app/conversations.py` | `file_id` (PK), `owner`, `filename`, `content_sha`, `size_bytes`, `created_at` — the upload registry, and the refcount over blobs |
| `blob_gc` | `app/conversations.py` | `content_sha` (PK), `queued_at` — durable delete intent for a blob whose last registry row is gone |
| `jobs` | `app/conversations.py` | `id`, `owner`, `conversation_id` (FK, `ON DELETE SET NULL`), `name`, `args_json`, `status`, `started_at`/`ended_at`, `output_path`, `exit_detail` |
| `design_snapshots` | `app/conversations.py` | `id`, `conversation_id` (FK CASCADE), `description`, `building`, `climate`, `result` |
| `memory_blocks` | `app/memory.py` | `(scope, label)` PK, `value` (capped at `BLOCK_CAP`), `updated_at` |
| `projects_phpp` | `app/phpp_projects.py` | `id`, `owner`, `name`, `fingerprint`, **`UNIQUE(owner, fingerprint)`** — a workbook set already known joins its project instead of creating a second |
| `project_files` | `app/phpp_projects.py` | `(project_id, file_id)` PK, `content_sha`, `filename`, `added_at` |
| `phpp_imports` | `app/phpp_graph_store.py` | `file_id` (PK), `source_name`, `content_sha256`, `template_type`, `phpp_version`, `language`, `graph_path`, `knowledge_path`, `meta_json` |
| `phpp_named_ranges` | `app/phpp_graph_store.py` | `id`, `file_id` (FK CASCADE), `name`, `sheet`, `coord`, `cells_json`, `is_range`, `domain`, `size` |
| `projects` | `app/projects.py` | legacy design store: `id`, `name`, `building_json`, `climate_uid`. **No `owner` column** |
| `design_versions` | `app/projects.py` | legacy: `id`, `project_id` (FK CASCADE, unenforced), `version`, `parent_version`, `building_json`, `result_json`, `source`, `rationale_json` |
| `error_telemetry` | `app/telemetry.py` | `id`, `category` (CHECKed against `upload`/`import`/`export`/`engine`/`optimizer`), `file_type`, `error_message`, `error_traceback`, `file_size`, `timestamp` |

A database that predates `turn_events` may still carry an unused `agent_checkpoints` table; it is
left in place rather than dropped.

### How schema changes are applied

**Startup migrations in code are the live mechanism.** Every `_SCHEMA` above is `CREATE TABLE IF NOT
EXISTS` and is re-run on every fresh connection. Column additions are separate `ALTER TABLE`
functions in `app/conversations.py` (`_migrate_usage_columns`, `_migrate_turn_record_columns`,
`_migrate_owner_columns`, `_migrate_project_columns`, `_migrate_upload_storage_columns`,
`_migrate_plan_columns`) and a `_MIGRATIONS` tuple in `app/phpp_graph_store.py`. The ordering
constraint is load-bearing: an index naming a column that only a migration adds must be created
**inside** that migration, not in the schema script, or the `CREATE INDEX` raises `no such column`
on a legacy database and takes the whole connection down.

**Alembic in `ai-svc/migrations/` is parked.** Its single revision `001_initial_schema.py` targets
PostgreSQL with PostGIS and pgvector — the `body_e.*` schema plus platform tables — and is applied only
when `app/db.py` sees a `DATABASE_URL`. With that unset, `db.py` degrades to the in-memory `Store`
plus SQLite and the Alembic runner never fires.

---

## 4. Files on disk

| Path | What it holds | Tracked? |
|---|---|---|
| `ai-svc/data/uploads/{file_id}_{filename}` | the visible name for an uploaded workbook — a **hard link**, not a copy | gitignored |
| `ai-svc/data/uploads/blobs/{sha256}` | the storage of record, one per distinct content, mode **0444** so no link can be written through | gitignored |
| `ai-svc/data/uploads/.incoming/{uuid}.part` | private staging during a single upload | gitignored |
| `ai-svc/data/uploads/chunks/{session}_chunk_NNNNNN` | chunked-upload parts, reassembled by `app/chunked_upload.py` and swept by its session GC | gitignored |
| `ai-svc/data/graph_cache/*.json.gz` | the compiled-graph disk cache, content-keyed; `phpp_brain._prune_disk_cache` keeps the **newest 8** | gitignored |
| `data/phpp_graphs/*.json.gz`, `*.knowledge.json.gz` | the gzipped `GraphModel` and knowledge sidecar named by `phpp_imports.graph_path` / `knowledge_path`; the directory is derived from `PLATFORM_DB_PATH`'s parent | gitignored |
| `ai-svc/data/spills/` | tool results too large for the model payload, written whole and handed back as a locator — a rendered workbook read lands here, so it can carry client PII | gitignored |
| `data/job_outputs/` | job results written under `conversations.job_output_path`, the only constructor; derived and re-runnable, so deliberately not in the backup set | gitignored |
| `data/backups/{db,corpus,uploads}` | backup snapshots, below | gitignored |
| `data/arx.sqlite3` + `-wal` / `-shm` | the application database | gitignored |
| `data/knowledge/vectors.npz`, `chunks.jsonl` | the runtime corpus | **tracked** |
| `body_e_extracted_data/` | the reference datasets | **tracked** |

A hard link *is* the file — same inode, same bytes — so nothing above `app/uploads_store.py` needs to
know. Deleting an upload removes its registry row inside a `BEGIN IMMEDIATE` transaction and queues
`blob_gc`; the sweeper re-checks the refcount (`SELECT COUNT(*) FROM uploads WHERE content_sha = ?`)
under the write lock before unlinking, so a crash between commit and unlink leaks a blob rather than
losing one.

---

## 5. Ownership

Every owner-scoped table carries its own `owner` column rather than joining to one:
`conversations`, `uploads`, `projects_phpp` and `jobs`. A row that can outlive its parent owns its
owner — `jobs.conversation_id` is `ON DELETE SET NULL`, and after that there is nothing left to join
to, so "no owner" must never be able to read as "yours". The legacy `projects` / `design_versions`
pair has no owner column at all.

In **single-owner mode** — `PLATFORM_OWNER_HEADER` unset, which is what a laptop is — `identity.owner_of`
returns `settings.DEFAULT_OWNER`, `"local"` by default (`PLATFORM_DEFAULT_OWNER`). Anonymous is a
distinct value and is never folded into it.

**Switching an identity header on over an existing database requires a remap first.** The moment a
header is configured, `owner_of` starts returning the proxy's email and every row written as `local`
becomes invisible to the person who created it: an empty sidebar, a 404 on every workbook, no error
and nothing in the log. Run

```
ai-svc/.venv/bin/python ai-svc/scripts/remap_owner.py OLD NEW --apply
```

(without `--apply` it prints what it would change) with the service stopped, **before** the header is
set. It is three UPDATEs in one transaction and touches no file.

---

## 6. Backups

`ai-svc/app/backup.py` runs a self-contained scheduler thread — no cron, no launchd — and one pass
writes three things into `PLATFORM_BACKUP_DIR` (default `data/backups/`):

| Subdirectory | Contents | Verification |
|---|---|---|
| `db/platform-<stamp>.sqlite3` | the database, taken with SQLite's online backup API so it is WAL-safe while the backend runs | `PRAGMA integrity_check` must pass **and** the `conversations` and `messages` row counts must equal the source's at snapshot time |
| `corpus/` | `chunks.jsonl`, `manifest.json`, `retrieval_env.json` | size/mtime comparison |
| `uploads/` | the **blobs**, keyed by sha256, plus anything not content-addressed (recognised by its inode not being a blob's) | reports `blobs`, `loose`, `bytes`; nothing is ever deleted |

The visible `{file_id}_{filename}` names are not copied — they are hard links to those blobs, and
`_uploaded_path` re-links a name from its registry row's `content_sha` on demand. **That is why the
database is the half that matters: blobs without the registry are anonymous bytes.** Deliberately
excluded as re-derivable: the vector index (rebuilt by `python -m data.rag.embed_index`), the graph
cache, and the fastembed model cache. The backup writes a `README.txt` stating all of this, including
that snapshots on the same disk protect against corruption and deletion, not against disk failure.

| Setting | Default | Effect |
|---|---|---|
| `PLATFORM_BACKUP_DIR` | `data/backups` | where snapshots land |
| `PLATFORM_BACKUP_KEEP` | `7` | database snapshots retained; the off-site mirror follows it |
| `PLATFORM_BACKUP_INTERVAL_H` | `24` | hours between passes |
| `PLATFORM_BACKUP_AUTO` | `1` | `0`/`false`/`no` disables the scheduler entirely |
| `PLATFORM_BACKUP_PUSH_CMD` | unset | the off-site command; the backup directory is appended as its last argument |
| `PLATFORM_BACKUP_PUSH_TIMEOUT_S` | `900` | kills a hung push |
| `PLATFORM_BACKUP_REMOTE` | unset | read by `infra/backup-push.sh` — an rclone remote such as `gdrive:phcopilot-backups`. **Unset refuses**, it does not guess |

`push_offsite` returns `pushed: None` when no command is configured and `pushed: False` when one ran
and failed — those two must never look alike. `backup.health()` turns that into degradations
`backup_offsite_unconfigured` and `backup_offsite_failing` (plus `backup_disabled`,
`backup_never_succeeded`, `backup_stale`, `backup_failing`), which surface on `/health` and `/status`
alongside the rest. None is blocking: a missing off-site copy is not a reason to stop serving
traffic, so `/ready` stays 200.

`GET /ops/backup` returns status read-only; spending the I/O is `POST /ops/backup/run`, because a
side-effecting GET is forgeable from any page the operator visits. Both are admin-gated by
`PLATFORM_ADMIN_OWNERS`.

**Restore** is: stop the backend, copy the newest `db/` snapshot over `data/arx.sqlite3`, copy
`corpus/*` into `data/knowledge/`, copy `uploads/*` (blobs and all) into `ai-svc/data/uploads/`,
rebuild the vector index, start, check `/ready`. Visible upload names come back on their own.
`ai-svc/scripts/restore_drill.py` proves this without performing it: it finds the newest snapshot
locally or pulls one with `--remote`, opens it read-only, runs `integrity_check`, asserts the
non-re-derivable tables are present, compares row counts against the live database, and prints what a
restore would return. Exit 0 means a restore would work.

`ai-svc/scripts/migrate_uploads_cas.py` moved an existing upload directory onto content-addressed
storage. It has already been run against production and is not part of normal operation; it is kept
because it is the only description of that transition and because it creates blobs with `os.link`
rather than copying, so it never rewrites an original.

---

## 7. Test isolation

`ai-svc/conftest.py` sits at the **rootdir**, so it covers both entries of `testpaths` and any ad-hoc
`pytest <path>`. It sets `PLATFORM_TESTING` at import, and its autouse function-scoped `_isolate_state`
repoints per test: `settings.DB_PATH` and `phpp_graph_store.DB_PATH` at a tmp database,
`main._UPLOAD_DIR` and `chunked_upload._CHUNK_DIR` at a tmp uploads tree, `phpp_brain._CACHE_DIR` at
a tmp graph cache, and the lazily-pinned async engine. Every store module caches one connection in a
module global, so each is closed before monkeypatch restores — repointing a path without resetting
the cached connection does nothing.

`conversations.guard_production_db` is the second, independent defence: it refuses to open the real
`data/arx.sqlite3` when `production_db_probe_signal()` finds `PLATFORM_TESTING`, `PYTEST_CURRENT_TEST`, an
imported `pytest`, an imported `starlette.testclient`, or — since 2026-09-23 — a **hand-run
interpreter**: `sys.argv[0]` of `-c`, `-` or empty, which is `python -c`, a pipe or a REPL and never
a server. `PLATFORM_ALLOW_PRODUCTION_DB=1` is the deliberate override. `phpp_graph_store` deliberately
does not call the guard, so its fixtures can read a real `phpp_imports` row.

**Every store calls the guard**, and that is now checked rather than believed:
`tests/test_production_db_guard.py` parses `app/` for modules that open sqlite and requires each to
call it or to be one of three named exemptions — `sqlite_store` (the shared helper, where a guard
could not tell which store is asking), `phpp_graph_store` and `backup` (whose job is the live file).
The check exists because seven empty cognition tables in `data/arx.sqlite3` looked like a bypass and
were not: every store already called the guard, and the guard correctly said nothing to a `python
-c`, which carried no signal.

**A plain `python script.py` is still not protected** — that is the server's own shape, and it must
keep working. Before running a script by hand against this tree:

```
export PLATFORM_DB_PATH="$(mktemp -d)/arx.sqlite3"
```

---

## 8. Parked

`data/schema.sql` is the PostgreSQL 17 + PostGIS + pgvector target: a `body_e` schema with typed columns
for what the app filters on and JSONB for the heterogeneous per-category component specs, plus
platform tables and a `knowledge_chunks` table with a pgvector embedding column. Its own header says
it is not used at runtime. `ai-svc/migrations/versions/001_initial_schema.py` is its Alembic
equivalent. Nothing activates either unless `DATABASE_URL` is set.

`data/models/` does not exist. `*.pt` is gitignored and no model weights have ever been tracked; the
PINN trainer was deleted on 2026-09-08 (W4.14): nothing imported it, no weights were tracked, and it could not run — it imported an `app.pinn_surrogate` that is not in the tree.

---

## 9. Data hygiene

- **Uploaded workbooks carry client names and addresses.** So does anything rendered from one — spill
  files in particular. **History is never rewritten**, and no force-push is permitted, because a
  commit that reaches history under the no-force-push rule is permanent.
- **Never commit a workbook.** `.gitignore` excludes `*.xlsx` and `*.xlsm` outside
  `body_e_extracted_data/`, and both upload roots, both spill roots, the graph caches, `data/backups/`,
  `data/job_outputs/` and the SQLite files are excluded as well. Two upload entries and two spill
  entries exist because a pattern containing a slash is anchored to the repository root, so
  `data/uploads/` does not cover `ai-svc/data/uploads/`. `PLATFORM_SPILL_DIR` can move the spill store
  outside all of these; an operator who does that must ignore the new path themselves.
- **Line endings are fixed by `.gitattributes`**: `* text=auto eol=lf`, with `*.xlsx`, `*.sqlite3`,
  `*.pt` and the image formats forced binary. This is not optional for the tracked corpus. Git for
  Windows would otherwise check `data/knowledge/chunks.jsonl` out as CRLF, and the image COPYs that
  file in, so the release would stop carrying the byte-identical corpus `retrieval_env.json` states
  its recall was measured on. The same conversion makes every tracked `.sh` unrunnable on the server
  it is copied to. Neither shows up in `git status`, which converts back on the way into the object
  database: only something built from the working tree can notice.

---

## 10. Where to change things

| Change | File |
|---|---|
| a reference dataset's contents | re-run the crawler in `body_e_extracted_data/scripts/`, then the `structure_*.py` pair |
| how a dataset row is parsed or typed | `data/load_body_e_extract.py` — it is the parser both the SQL path and the runtime use |
| how a dataset is searched, filtered or benchmarked | `ai-svc/app/data.py` (`Store`) |
| what the agent can ask of the datasets | `lookup_reference_data` in `ai-svc/app/toolkit.py`, with its schema and spec |
| the junction catalogue | `data/junction_catalog.json` and `ai-svc/app/junction_catalog.py` |
| a new table or column | the owning store module's `_SCHEMA`, plus an `ALTER TABLE` migration function if existing databases need it — and put any index on the new column inside that migration |
| a new store module | `ai-svc/app/sqlite_store.py` for the connection, plus `conftest.py`'s `stores` tuple and the pragma table in `tests/test_sqlite_store.py`, or the suite fails |
| the database location | `PLATFORM_DB_PATH`; `data/phpp_graphs/` and the job-output root follow it automatically |
| what a backup contains or how often | `ai-svc/app/backup.py` and the `PLATFORM_BACKUP_*` variables |
| the off-site destination | `PLATFORM_BACKUP_REMOTE` in the deployment env — see [deployment.md](deployment.md) for the operator procedure |
| the corpus | [rag.md](rag.md); licensing is `data/knowledge/SOURCES.md` |
