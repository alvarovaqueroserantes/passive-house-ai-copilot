# Backend

`ai-svc/` is the FastAPI service. It owns everything that is not the browser: the agent loop and
its tool surface, the compiled workbook brain, retrieval over the knowledge corpus, identity and
authorisation, persistence, background jobs and operations. It is described here *as a service*;
the layers it hosts have their own documents — [ai-agent.md](ai-agent.md),
[phpp-graph.md](phpp-graph.md), [rag.md](rag.md), [physics-engine.md](physics-engine.md),
[data.md](data.md) — and the routes and event contract are in [api.md](api.md).

---

## 1. Running it

```bash
cd ai-svc
.venv/Scripts/python.exe -m uvicorn app.main:app \
  --host 127.0.0.1 --port 8011 --reload --reload-dir app     # .venv/bin/python on macOS/Linux
```

`--reload-dir app` is load-bearing: a bare `--reload` also watches `.venv`, and a spurious event
under `site-packages` reloads the worker into a state whose HTTP client can fail every LLM call
while a fresh process works. It also means **editing `ai-svc/app/` restarts the worker mid-turn**.

| Fact | Value | Pinned in |
|---|---|---|
| Python | 3.11 | `infra/ai-svc.Dockerfile` (`python:3.11-slim`) |
| Dependencies, reproducible | 72 exact pins | `ai-svc/requirements.lock.txt` — installed by the image, CI and the gate |
| Dependencies, floors | 19 minimums | `ai-svc/requirements.txt` — two checkouts resolve different builds |
| Local port | 8011 | `scripts/dev-local.sh` |
| Workers | 1 — Qdrant is single-writer and the recalculation semaphore is process-local, so the service scales by making the machine bigger | `infra/ai-svc.Dockerfile` |

Setup and test gates: [development.md](development.md); production topology: [deployment.md](deployment.md).

---

## 2. Module map

78 modules in `ai-svc/app/`, plus `cognition/` (33), `tool_specs/` (9) and `harness/` (4), each
count excluding `__init__.py`; layer-owned groups point at the document covering them. **Derived
and asserted** by `ai-svc/tests/test_backend_doc.py` since J4 — these four had drifted three
times by hand, and `cognition/` was reading 25 against 28 when the guard was written. The
enumerated list in the Cognition row is checked against the directory too, because a count and
a list are two places the same fact rots independently.

| Group | Module | Role |
|---|---|---|
| App & routing | `main.py` | The FastAPI app: every route, the middleware stack, the lifespan, the upload path |
| | `deps.py` · `settings.py` | Request-boundary dependencies (who is asking, and the refusals that leak nothing) · the central environment declaration — most variables, but not all: see §3 |
| | `events.py` · `mcp_server.py` | The streaming contract ([api.md](api.md)) · an MCP server over JSON-RPC exposing the toolkit and Body E data |
| Identity & security | `identity.py` | Who is asking, what they may see, and why the proxy header can be believed |
| | `fs_policy.py` | The owner fence over model-supplied workbook paths. `guardrails.py` and `circuit_breaker.py` stood here until 2026-09-08 (A3.6) with **no importer under `app/`**, and were deleted |
| Conversations & persistence | `conversations.py` | Conversations, messages, the upload registry, `turn_events` and `jobs` (SQLite) |
| | `sqlite_store.py` · `db.py` | The one place a connection is opened, so the pragmas are a decision · optional Postgres/PostGIS/pgvector + Redis, inert without `PLATFORM_DATABASE_URL` |
| | `memory.py` · `projects.py` | Memory blocks — still an overwrite, but no longer lossy: since F5 a write with an owner also records its history in `cognition/temporal.py`, and since F7 it is one of five memory **types** with an owner each (`cognition/memory_policy.py`) · the pre-rebuild studio's saved designs. `workspace.py` went with them: one caller, `init_db()` at startup, creating a table with no reader |
| Uploads & projects | `uploads_store.py` · `chunked_upload.py` | Content-addressed storage · chunked upload with resume |
| | `file_processing.py` · `phpp_projects.py` | Previews, text extraction, PII redaction · the workbook a conversation is about, recognised by its content |
| Jobs | `jobs_runner.py` · `job_types.py` | The runner for work that outlives its turn — workbook, housekeeping and shadow lanes, one session gate · the job types a request may ask for, by name |
| Decision fabric (J0–J6) | `decision_models/` (12) | `DOC 18 §5`'s package plus the five files it does not name: `base.py` · `schemas.py` · `policies.py` · `calibration.py` · `rules_adapter.py` · `llm_adapter.py` · `jev_adapter.py` · `shadow.py` (J1, `§12`) · `promotion.py` (J2 — the act of trusting a decision, which `§5` leaves to prose) · `bounds.py` (J2 v2 — what a finite labelled sample **certifies** rather than what it showed: exact Clopper–Pearson bounds, Learn-then-Test threshold selection on a keyed calibration half, exact McNemar; pure Python, checked against scipy as an oracle) · `projection.py` (J3, `§14` — a **whitelist** to `required_features` plus a value-level scan for `§19`'s secrets and PII, which is `§24` criterion 10) · `bundles.py` (J6, `§18` — the nine bundle components, what GEPA may never change, and the **calibration** gate F12's verdict does not have). All five omissions share a shape: `§5` describes how a decision is **asked**, and every missing file is about what happens to one **afterwards**. **`jev_adapter.py` is the only module allowed to import `typesafe_sdk`** (`DOC 18 §5`) and `cognition/turn_tasks.py` is the package's only caller — both asserted. `PLATFORM_JEV_ENABLED` is false by default, so a deployment with the package and the key behaves exactly as it did |
| Cognition (F1–J6) | `cognition/` (33) | The control plane (§6): `types.py` · `task_graph.py` · `turn_tasks.py` · `operators.py` · `planner.py` · `logical_form.py` · `solver.py` · `pure.py` · `recovery.py` · `runner.py` · `shadow.py` · `concepts.py` · `ontology_runtime.py` · `bindings.py` · `semantic_graph.py` · `temporal.py` · `project_history.py` · `research.py` · `memory_policy.py` · `consolidation.py` · `assembler.py` · `experience.py` · `extractor.py` · `agents.py` · `supervisor.py` · `event_memory.py` · `optimization.py` · `meta_graph.py` · `causal.py` · `context_shadow.py` · `lifecycle.py` · `claims.py` · `risk.py`. The Turtle ontology defines the curated vocabulary; RDF snapshots preserve scoped bindings and recorded project context. Decides *what work to do*; produces no numbers. **`cognition/event_memory.py` is not `app/events.py`** — the second is the NDJSON streaming contract, and the names were deliberately kept apart |
| Agent loop & tools → [ai-agent.md](ai-agent.md) | `brain.py` · `toolkit.py` | The loop: one model, one tool catalogue, one ledger · deterministic, evidence-emitting executors |
| | `tool_schemas.py` · `tool_spec.py` · `tool_specs/` | What the model sees · the tool *output* contract · one spec module per tool group (`change_eval`, `compliance`, `file_reading`, `graph_and_compare`, `knowledge`, `psi`, `semantic`, `spill`, `web`) |
| | `prompts.py` · `evidence.py` · `number_proof.py` · `spill.py` | The system prompt as an ordered registry · the Evidence Ledger · every figure in an answer looked up in that ledger under typed rules (telemetry by default, [ai-agent.md](ai-agent.md) §6) · where a result goes when it will not fit in the payload |
| | `unverified_workbook.py` | What a workbook that fails `verified_baseline` may still have cited: its formula results are withdrawn for the rest of the conversation ([ai-agent.md](ai-agent.md) §6) |
| | `token_meter.py` · `cost.py` | Context-window pressure (an estimate, labelled) · USD per 1M tokens, **per model** since 2026-09-08. `routing.py` was here with no importer under `app/` and was deleted |
| | `eval.py` · `harness/` | Trajectory evaluation, **no importer under `app/`** · flag-gated patterns (`prompt_cacher`, `graph_tools`, `patch_engine`, `eval_runner`). `verifier.py` and `harness/prune.py` were deleted on 2026-09-08 |
| Workbook brain → [phpp-graph.md](phpp-graph.md) | `phpp_brain.py` · `phpp_bridge.py` · `phpp_graph_store.py` · `phpp_graph_eval.py` | Session cache and dispatcher · the anti-corruption layer over `phpp-graph` · cross-turn graph persistence · graph-recalc final evaluation, the authoritative exact-PHPP oracle |
| | `resolve_input.py` · `lever_spec.py` · `component_select.py` · `variants.py` | Editability and the write address · the lever vocabulary · the lever that is not a number · the `Variants` manifest |
| | `concept_index.py` · `phpp_concepts.py` · `derivation.py` · `kpi_breakdown.py` | Concept-to-cell navigation · the concept lexicon, **extended by key** rather than replaced by `cognition/concepts.py` · why a number is what it is · a KPI's contributor table |
| | `energy_balance.py` · `criteria_standards.py` | The heating balance from the workbook's own cells · the Body E/EnerPHit criteria as the workbook holds them |
| | `change_plan.py` · `design_search.py` | What to change on a built building · the smallest change set that meets a standard |
| | `workbook_writer.py` · `artefact.py` · `error_scanner.py` | Write cells without rewriting untouched parts · the workbook a customer can open · PHPP error detection |
| | `cert_review.py` · `certification_pack.py` | Submission review · certification pack generation |
| Knowledge & data → [rag.md](rag.md), [data.md](data.md) | `rag.py` · `data.py` · `data_quality.py` | The retriever over the local corpus (Qdrant + fastembed) · in-memory Body E reference data · validation of the extract |
| | `junction_catalog.py` · `geocode.py` | Module-junction ψ/χ library · geocoding for the building corpus |
| Physics & import → [physics-engine.md](physics-engine.md) | `engine.py` · `engine_hourly.py` · `uncertainty.py` | The PHPP-parity monthly method · the ISO 52016-1 hourly engine · Monte-Carlo propagation |
| | `phpp_importer.py` · `phpp_export.py` · `phpp_parity.py` | Import · export · the LibreOffice-vs-engine comparator |
| | `epw.py` · `era5.py` · `shading.py` · `defaults.py` · `report.py` | EPW parsing · ERA5 fallback · auto-shading · climate-aware baselines · the client report |
| Ops | `backup.py` · `notify.py` | Backups of the state only this machine holds, plus the off-site push · stdlib SMTP, inert unless configured |
| | `telemetry.py` · `otel.py` | Upload/import/export/engine failures in SQLite · twelve OTEL span names as a closed vocabulary, three privacy modes, and `otlp` refused rather than silently downgraded (§6) |

Outside `app/`: `ai-svc/conftest.py` (production isolation for every test collected, and the
`PLATFORM_TESTING` tripwire); `ai-svc/migrations/` (Alembic for the **parked** Postgres/PostGIS/pgvector
schema, run only when `PLATFORM_DATABASE_URL` is set); and `ai-svc/scripts/` — `agent_eval_report.py`
(pass^k with exact intervals, and a paired McNemar comparison, over agent-evaluation run records;
see [ai-agent.md](ai-agent.md) §10), `check_doc_references.py`
(the doc gate: code-to-document references and the identity-header name), `doc_evidence.py`
(evidence a document is unused), `migrate_uploads_cas.py` (move uploads onto content-addressed
storage), `remap_owner.py` (re-own every row — the identity cutover) and `restore_drill.py` (prove
a backup restores; read-only, safe against production).

---

## 3. Configuration

`app/settings.py` declares every variable the service reads and exposes a singleton. It loads
`ai-svc/.env` at import unless `PLATFORM_IGNORE_DOTENV` is set — which is how the containerised gate
stays hermetic while mounting the whole repository.

**`NAME=` is not the same as omitting `NAME`.** A present-but-empty key is in the environment with
the value `""`, and `os.environ.get(name, default)` fires its default only when the key is
*absent*. Inside `settings.py` that is decided at the declaration — `_s`, `_b`, `_i` and `_f` strip
and treat blank as absent, so one rule covers that file, and `tests/test_settings.py` checks each
deliberate exception by value.

Several modules read `os.environ` directly, including the TypeSafe SDK boundary in
`decision_models/jev_adapter.py`. The earlier claim that none of the direct readers
normalises was too broad, and the correction matters because it names where the risk actually was.
Of the 13 modules in that earlier audit, nine resolve blank and absent identically on their own: `conversations._env_num`, `spill._env` and
`phpp_graph_eval._i_env` are total parses, and the rest fall back through `or`, a falsiness test, or
a default that *is* `""`. **Four did not, and three of those raised at import** — `int("")` and
`float("")` — which took the whole process down before uvicorn bound a socket, leaving no `/health`
to say why. They are `PLATFORM_BACKUP_DIR`, `PLATFORM_BACKUP_KEEP`, `PLATFORM_BACKUP_INTERVAL_H` (`backup.py`) and
`PLATFORM_DATA_STALE_DAYS` (`data.py`), and they now route through `settings.env_str` / `env_int` /
`env_float`, which are the module's own `_s`/`_i`/`_f` exported so that the rule is *shared* rather
than copied. `tests/test_settings.py` imports both modules in a subprocess with the four blank —
which is the only honest way to test a failure that happens at import.

The layers below the service get no normalisation either, and there a `${VAR:-}` *sets* a key to empty.

**A knob nobody reads is configuration that silently does nothing**, and on 2026-09-07 there were
19 of them: 14 `PLATFORM_COPILOT_*` left behind when `copilot.py` was retired in favour of `brain.py`'s
`PLATFORM_BRAIN_*`, 3 `PLATFORM_CIRCUIT_BREAKER_*` whose module has no importer at all, and
`PLATFORM_TOOL_FILTER_COUNT`. None of the 18 env names appeared anywhere else in the repository, so
nothing could have told an operator that setting one had no effect. They are deleted, and
`tests/test_settings.py::test_every_declaration_is_read_by_something` is what stops them returning:
a declaration must be read under `app/`, or be listed with the reader that consumes it by another
route. `PLATFORM_PHPP_SOFFICE_BIN` is the one such entry — the vendored `phpp-graph` package cannot
import `app.settings`, so `phpp/recalc.py` reads the variable directly. One name, two readers.
`ai-svc/.env.example` comments out every variable whose empty value differs from its default; never
read `ai-svc/.env`, which holds real keys.

**Declared in `settings.py`:** `PLATFORM_LLM_*`, `PLATFORM_JEV_*` and the per-provider `DEEPSEEK_*`/`ANTHROPIC_*`/`OPENAI_*`
keys; `PLATFORM_BRAIN_*` and the surviving `PLATFORM_COPILOT_*` (the loop's rounds, deadlines, payload caps, retries, carry
and token budgets); `PLATFORM_HARNESS_*`; `PLATFORM_RAG_*` (encoder, sparse model, reranker, pool, snippet
budgets, store path); `PLATFORM_OWNER_*`, `PLATFORM_ADMIN_OWNERS`, `PLATFORM_ALLOWED_*` and `PLATFORM_API_KEY` (§4);
`PLATFORM_SMTP_*` and `PLATFORM_NOTIFY_TO`; `PLATFORM_DB_PATH`.

**Read in the module that uses them, not in `settings.py`:** `PLATFORM_BACKUP_*` (`backup.py`),
`PLATFORM_PHPP_MAX_SESSIONS` (`phpp_brain.py`), `PLATFORM_RECALC_MAX_CONCURRENCY` (`phpp_graph_eval.py`),
`PLATFORM_TURN_EVENTS_*` and `PLATFORM_JOBS_*` (`conversations.py`), `PLATFORM_SPILL_*` (`spill.py`). These are the
ones the blank-is-absent rule does not cover.

Most variables are tuning bounds whose rationale sits in the comment above the declaration. A
deployment decides these:

| Variable | Default | Decides |
|---|---|---|
| `DEEPSEEK_API_KEY` | — | The agent loop's LLM. Absent, the copilot degrades with a clear message and the rest works |
| `TYPESAFE_API_KEY` / `PLATFORM_JEV_ENABLED` | absent / `false` | The provider credential and the opt-in post-turn decision shadow. The SDK reads the key directly; Compose must pass it into the backend. A key alone does not enable shadow or active routing |
| `PLATFORM_JEV_MODEL` / `PLATFORM_JEV_SHADOW_SAMPLE` / `PLATFORM_JEV_TIMEOUT_S` | `jev-1.13.0` / `1.0` / `5.0` | Pinned provider version, sample rate when shadow is enabled and timeout per decision |
| `PLATFORM_OWNER_HEADER` / `PLATFORM_DEFAULT_OWNER` | empty / `local` | The proxy header carrying identity (empty means single-owner mode) and who every request then belongs to |
| `PLATFORM_OWNER_REQUIRED` | `bool(PLATFORM_OWNER_HEADER)` | Refuse an identity-less request instead of pooling it into a shared tenant |
| `PLATFORM_OWNER_HEADER_REQUIRES_LOOPBACK` | `true` | Whether the loopback precondition is asserted per request. A container sets `0`: there the proxy is the trust boundary, not the bind address |
| `PLATFORM_ADMIN_OWNERS` | empty | Who may see platform-wide operations data. Empty means nobody |
| `PLATFORM_ALLOWED_HOSTS` / `PLATFORM_ALLOWED_ORIGINS` | `localhost,testserver,*.internal` / the two local dev origins | DNS-rebinding defence (an unlisted name is a 400) and the origins CORS admits |
| `PLATFORM_DB_PATH` | `data/arx.sqlite3` | The application database |
| `PLATFORM_BACKUP_DIR` / `_KEEP` / `_INTERVAL_H` / `_PUSH_CMD` | `data/backups` / `7` / `24` / unset | Where snapshots land, how many are kept, how often, and the command that copies them off the machine |
| `PLATFORM_PHPP_SOFFICE_BIN` | `soffice` | The LibreOffice binary. Leave absent to search `PATH` |
| `PLATFORM_PHPP_MAX_SESSIONS` / `PLATFORM_RECALC_MAX_CONCURRENCY` | `2` / `6`; image and production `1` / `1` | Compiled workbooks resident at once, and concurrent `soffice` recalculations |
| `PLATFORM_RAG_RERANK` | `true` | The cross-encoder reranker — the largest single item in the memory baseline |
| `PLATFORM_API_KEY` | unset | An optional in-app `X-API-Key` in front of the proxy |
| `PLATFORM_LOG_LEVEL` / `PLATFORM_LOG_JSON` | `INFO` / `false` | Application log level and structured-line output |
| `PLATFORM_IGNORE_DOTENV` / `PLATFORM_TESTING` | unset / set by `conftest.py` | Do not load `ai-svc/.env` (one-way: no value loads *more* than the default) · mark a test process, so the production-database guard refuses |

---

## 4. Identity and authorisation

The platform has **no login of its own and deliberately never grows one**. It sits behind a reverse
proxy that authenticates the caller and stamps their address on every request it forwards; that
header *is* the identity — no password store, no session table, no user table. `identity.owner_of`
reads the header named by `PLATFORM_OWNER_HEADER`, lower-cased and trimmed so one person is one owner.
With no header configured the service is in **single-owner mode** and every request belongs to
`PLATFORM_DEFAULT_OWNER` — which is what a laptop is. With a header configured but absent from a
request the owner is `ANONYMOUS`, which `PLATFORM_OWNER_REQUIRED` turns into a refusal rather than a
*shared tenant*.

**The loopback assertion.** The header is believable only because nothing off-machine can reach the
port without traversing the proxy — a *binding*, so it is checked against the socket rather than
asserted in a comment: `loopback_violation` reads the address a request arrived on from the ASGI
`server` scope. `is_loopback` returns `True`, `False` or **`None`**: a UNIX-socket path and a
TestClient's `"testserver"` cannot be *proven* routable, so "cannot judge" is never spelled `False`
and only a demonstrably routable address refuses (500, logged `critical`).

**`OwnerGate`** (`app/main.py`) is deny-by-default middleware over every route except `/health` and
`/ready` — two, and that is the floor, because a probe cannot traverse the proxy that stamps the
header. Three properties are load-bearing. It is **raw ASGI, not `BaseHTTPMiddleware`**: the latter
re-plumbs a streaming response through an internal task group, and `POST /ask` is a long NDJSON
stream whose `finally` is what persists a turn on client disconnect — a gate must not change the
behaviour of the thing it guards. It is **added before CORS**, so CORS stays outermost — a 401
emitted outside CORS reaches the browser stripped of its headers. And it is **middleware, not a
dependency list**: a list is deny-by-enumeration, while the next route added is covered here
without anyone remembering to.

**`HostGate`** sits outside `OwnerGate` and refuses (400) a `Host` this deployment is not reached
by. An IP-literal Host is always allowed — rebinding needs a *name* — one leading `*.` wildcard is
supported, and a request with no `Host` passes, on the same "cannot judge is not unsafe" rule.

**Owner scoping.** Conversations, uploads, `projects_phpp` and `jobs` each carry their own `owner`
column: a row that can outlive its parent carries its own owner, a fragment of its parent joins to
it. Scoping is structural, not a matter of discipline — `main._uploaded_path(file_id, owner)` takes
`owner` as a **required** positional argument, so a route that forgets it raises `TypeError` rather
than leaking, and the deliberate escape is separately named `_uploaded_path_unscoped`, with no
request-path callers. A file id is validated against `^[0-9a-f]{32}$` before touching the
filesystem, and a resource that is not yours is a 404, never a 403 — `app/deps.py` holds every such
refusal in one table so the wording cannot drift into a signal.

**The admin role, and the limiter.** Platform-wide visibility is a role, never a consequence of
authenticating: `/ops/backup`, `/ops/backup/run` and `/telemetry/errors` call `deps.require_admin`
and answer 403 to everyone while `PLATFORM_ADMIN_OWNERS` (comma-separated, case-insensitive) is empty,
while `GET /ops/turns` is owner-scoped by design for non-admins and reports the scope it applied.
`_log_identity_posture` states the identity model once at start, so "header named but not enforced"
cannot be silent. `rate_limit` is a sliding window keyed on `identity.client_ip`, which prefers the
left-most `X-Forwarded-For` entry — behind a proxy `request.client.host` *is* the proxy, turning a
per-IP limit into one global bucket; Redis backs it when `PLATFORM_REDIS_URL` is set, otherwise an
in-process dict. `require_api_key` applies only when `PLATFORM_API_KEY` is set.

---

## 5. Uploads

`app/uploads_store.py` makes the **bytes** the unit of storage and leaves the **name** alone:

```
{root}/{file_id}_{filename}   the visible path — a HARD LINK, and still what every route sees
{root}/blobs/{sha256}         the storage of record: one per distinct content, mode 0444
{root}/.incoming/{uuid}.part  private staging, never shared
```

A hard link *is* the file — same inode, same bytes — so `du` changes and `stat` does not. `0444` is
an inode property and therefore true of every link: nothing may write through an upload path now
that two owners' files can be one inode; every what-if copies first. **Refcounts live in the
database, not in `st_nlink`** (a materialised link inflates the count): `SELECT COUNT(*) FROM
uploads WHERE content_sha = ?`. `delete_upload` opens `BEGIN IMMEDIATE` and queues a `blob_gc` row
rather than unlinking; the claim is re-checked under the write lock, and `main._drain_blob_gc` runs
the sweep.

**Housekeeping is periodic, and it goes on the lane that exists for it.** Until 2026-09-07
`_drain_blob_gc` ran once in the lifespan and never again, so a worker that stayed up — which is
what a worker is for — never collected another expired spill, orphaned blob or crashed upload
staging. Frequent deploys hid it: every deploy was also the garbage collection. The other half of the
same hole was that `jobs_runner`'s `LANE_HOUSEKEEPING` had **no submitter at all**; a lane with no
work and a sweep with no schedule are one defect seen from two ends.

`main._housekeeping_scheduler` now submits one job every `_HOUSEKEEPING_INTERVAL_H` (6 h, first run
300 s after boot) that runs the blob GC, `conversations.prune_jobs` and
`phpp_graph_store.sweep_artifacts`. Through `jobs_runner.submit` rather than a bare thread, which
buys three things a thread does not: the work is serialised against other housekeeping, it is
**visible** as a row in `GET /jobs` with a status and a duration, and the lane is ungated so it never
waits on the session slot or competes with a workbook compile. `PLATFORM_HOUSEKEEPING_AUTO=0` disables
it; it is skipped under pytest for the reason `backup.start_scheduler` is.

**`data/phpp_graphs/` had no bound of any kind.** Compiled-graph artifacts are removed only by
`phpp_graph_store.delete`, reached only from `DELETE /files/{id}` — a route with no caller in
`web/src` — so in practice nothing had ever removed one, and every distinct workbook anybody
uploaded was still on the disk the database and the backups share. `sweep_artifacts` has two halves
with different costs and therefore different switches: **orphans** (a file no `phpp_imports` row
names, unreachable by construction, so removing it is free) always run; the **LRU** over what is
left is capped by `PLATFORM_PHPP_GRAPHS_KEEP` (64, ~900 MB at the reference workbook's 13.5 MB) and can
be switched off with `0`, because evicting a referenced artifact is correct — `load()` treats a
missing file as a miss — but costs the next request the measured 88 s recompile. The refcount rule
`delete` documents is preserved: several `file_id` rows can name one content-hashed artifact, and it
is removed only when none does.

**Filename validation.** `is_safe_filename` requires one path component and nothing else: no
separators, no NUL, no surrounding whitespace, `Path(name).name == name`. It **rejects rather than
sanitises**, because a sanitiser makes the disk name differ from the registry name and the platform
depends on both. The check runs at the route *and* again in `visible_path`. `chunked_upload.py`
accepts 5 MB chunks up to 500 MB, tracks which have arrived so an interrupted upload can resume,
and collects sessions after an hour.

**Projects** (`phpp_projects.py`). A project is a workbook — or a set of them — identified by a
`fingerprint`, the sha256 of its members' *sorted* content hashes, so a workbook re-uploaded under
a new id joins the project it already belongs to and a set is a set. `UNIQUE(owner, fingerprint)`
puts that rule in the **database**: two simultaneous uploads cannot race into two projects, the
loser re-reads the winner, and two people owning the same workbook get two projects.

---

## 6. Persistence and jobs

`conversations.py` is the repository over SQLite (WAL, one shared connection behind a lock; calls
are synchronous and reached from async routes through `anyio.to_thread.run_sync`). Per turn it
writes, **at INSERT time and never by a startup migration**: `messages.ledger_json` (every evidence
ref the answer may cite), `usage_json` and `total_tokens` (cost *and* the integrity record),
`header_json`, and `turn_events` rows — the durable *shape* of the turn, owner-scoped by INNER JOIN
onto `conversations` and subject to retention. A turn that never reaches `done` keeps no verified
ledger, by design: the streaming ledger is a best guess and `done`'s is the record.

`conversations.carry_json` is the **durable carry** — a write-through cache over SQLite rather than
a process cache, so a worker reload does not wipe the previous turn's ledger and a cold start
rebuilds it; `plan_json` and `plan_mode_json` are separate columns rather than folded into it,
because `set_carry` is a wholesale replace that every turn performs. `sqlite_store.connect` is the
single place a connection is opened, with **no default parameter values**: every caller states its
own pragma vector, so an omission has to be typed rather than inherited (five of the seven stores
route through it; `projects` and `telemetry` keep their own bodies because migrating them would
change behaviour). `conversations.guard_production_db` refuses to open the live database from a
process showing any sign of being a test or hand-run — `PLATFORM_TESTING`, `PYTEST_CURRENT_TEST`,
`pytest` or `starlette.testclient` imported, or a `sys.argv[0]` of `-c`, `-` or empty — with
`PLATFORM_ALLOW_PRODUCTION_DB=1` as the explicit escape. It is
the second of two independent defences: `conftest.py`, at the repository rootdir, repoints
`DB_PATH`, the uploads directory, the graph cache and the async engine per test, and the guard
closes the case a conftest cannot reach (a scratch script is its own rootdir). Table-level schema
is in [data.md](data.md).

**Listing a page costs two statements, not one per row.** Every list path —
`list_all`, `search_conversations`, and its `sort="cost"` branch — priced each thread by calling
`messages(cid)` and summing, so a page of 100 fetched every column of every message, `ledger_json`
included, 100 times. Measured 2026-09-09 on 371 threads × 8 messages: **51 statements for 50 rows,
101 for 100**. `_conversation_costs` does it in one `IN (...)` over two columns, chunked at 500 ids
because the cost sort has no page bound (SQLite's oldest host-parameter ceiling is 999). The
arithmetic stays in `cost.total_cost`: pricing in SQL with `json_extract` would be a second
implementation of `cost_for_usage`'s `by_model` split and its pre-2026-09-08 fallback, able to
disagree with the audited rate table. `idx_conversations_owner_updated` is `(owner, updated_at
DESC)` — the sidebar's query in its own order — and lives in `_migrate_project_columns`, never in
`_SCHEMA`, for the reason that script states: `_connect` runs it on every fresh connection, and an
index naming a column only the migration adds takes the connection down with it.

### Jobs

External-source research also runs in the housekeeping lane. Its `web_research`
factory requires a currently owned conversation and derives project authority
from that conversation, both before enqueue and before execution. The crawl is
bounded and observation-only; it does not infer consent to publish reusable
knowledge from permission to search. The observation/confirmation lifecycle is
specified in [api.md](api.md#external-knowledge-consent-and-lifecycle).

`web_knowledge.py` adds observation and save-intent tables without rewriting
legacy sources. Pending observations are bounded to 50,000 characters and expire
after 24 hours. Confirmation atomically writes/deduplicates source, chunk and
receipt with `BEGIN IMMEDIATE`, then verifies actual content/hash/state; repeated
requests reconcile the same outcome. Deletion/rejection revokes linked receipts.
SQLite remains authoritative when vector cleanup is unavailable. A database
backup includes this state; vector storage remains a derived index.

Work that outlives the turn that started it runs through `jobs_runner.py`, on **three lanes of one
worker each**. `workbook` is gate-guarded — it is the lane that can evict a live session — and
`housekeeping` is not, because copying bytes and unlinking blobs never touch the session cache.
`shadow` runs post-turn observations separately, so a slow decision provider cannot delay a
persisted assistant message, the parent job's terminal state or another workbook job. One
shared lane would make a backup or observation wait behind a compile; two workers on the
workbook lane would let two compiles hold two workbooks and defeat the point.

**The serialisation rule**, stated against the knob and not its production value: *the number of
distinct workbooks held at any instant may not exceed `phpp_brain._MAX_SESSIONS`*
(`PLATFORM_PHPP_MAX_SESSIONS`). The claimants are asymmetric on purpose — **a turn never waits** (a
person is on the other end of a stream) and **a job waits**, staying `queued`, until taking its
workbook would no longer exceed capacity; one that waits out `JOB_SLOT_WAIT_S` goes `failed` with
the reason in words. The one shape it cannot prevent — a turn starting while a job is already
compiling — is counted and logged rather than glossed.

**States.** `queued` and `running` are active; `done`, `failed` and `cancelled` are **terminal**.
A sixth word, `stuck`, is a READ-SIDE verdict and never a stored value: `jobs_runner.stuck_for`
turns a `running` row older than `PLATFORM_JOB_MAX_RUN_S` (default 1800 s) into it, and both
`graph_compile_state` and `job_output` report it with the age past the horizon. **It reports, it
never kills** — a job body that hangs holds the single workbook lane until the process restarts,
and the register cannot end that, but it can stop calling it progress. The row keeps saying
`running`, because writing to a row whose worker may still be alive is the one thing that rule
rules out. 1800 is derived rather than measured: the longest legitimate body is a design search,
whose own ceiling is `PLATFORM_SEARCH_MAX_SECONDS` (1200 s) checked *between* calls, so it can overshoot
by one recalculation (30–56 s). The constant's own definition had been in
`conversations.JOB_ACTIVE_STATUSES` since jobs existed — "a `running` row older than the horizon is
a STUCK job, and it is the only evidence that it is stuck" — and nothing read it.
`set_job_status` carries `AND status NOT IN (terminal)` and its return value means *the move
happened*, not *the row exists*; `_execute` uses that as its **admission decision**, so the UPDATE
that would start a job is the same statement deciding whether it may, and a job cancelled while
queued never runs. There is no `force=` escape.

| Route | Behaviour |
|---|---|
| `POST /ask/jobs` | Persists a complete agent-turn request and queues it without holding an HTTP stream open. The worker runs the same brain loop as `POST /ask`, persists the assistant message and returns a durable job view immediately. |
| `POST /jobs` | `{name, args}` against `job_types.REGISTRY`. An unknown name is **400** — the caller sent something wrong, they did not fail to find something. A second unfinished job of the same type over the same workbook **content key** is **409**. A file that is not the caller's is 404, through `_uploaded_path`'s required owner |
| `POST /jobs/{id}/cancel` | Cancels a **queued** job. A running job is refused **out loud with 409** — nothing here can interrupt a body mid-flight, and a cancel that cannot cancel would be believed. A terminal job is 409 too |
| `POST /jobs/{id}/cancel-request` | Sets a persisted cancellation intent for a running durable agent turn. The runner checks it between model/tool events and closes the turn cooperatively; the provider call currently in flight is allowed to finish |
| `GET /jobs`, `/jobs/{id}`, `/jobs/{id}/output` | List, read, and read the output with a bounded wait (30 s default, clamped to 120 s). Detail views expose progress and whether cooperative cancellation was requested |

**Startup reconciliation.** Each process mints a `RUN_ID`; an active row whose `run_id` is not this
process's was left by a process that is gone, and `reconcile_orphans` moves it to `cancelled` —
*cancelled*, not *failed*: it did not fail, it was terminated with its process. That is sound only
because there is one backend worker. **Four types are registered**, and the last two break the
pattern of the first two: `graph_compile`, submitted by the upload path and re-runnable through
`POST /jobs`; `design_search`, submitted by the agent's `search_design` tool and also available by
name — both of these need a workbook — then `web_research`, a bounded same-domain crawl from a seed
URL, and `research_mission` (F6), which takes an **objective** rather than a URL and ends on the
coverage contract of `DOC 06 §10` rather than on a page count. Neither of the last two needs a
caller-supplied workbook: the crawl is grounded in a URL, and a mission resolves its own workbook
from the owned conversation's project, because a caller-supplied coordinate is a caller's claim about
the file. The second element of each `REGISTRY` entry is that flag, and `job_types.needs_file` is
what reads it. `job_types.py` is the smallest thing that can be a
name-to-factory table — there is no plugin system.

`agent_turn` is deliberately **not** in the registry. `async_turns.submit` dispatches it directly, so
`POST /jobs` cannot start one by name and `job_types.active_duplicate` does not see it; `main.py`
carries its own scan for an unfinished turn on the same conversation instead. That asymmetry is a
consequence of the durable-turn route arriving after the registry, not a design intent.
`agent_turn_shadow` is also internal: it records a durable child job after answer persistence,
dispatches only after the parent reaches `done`, and is recovered from its stored envelope after
a restart. It has no caller-startable registry entry and is not listed as a user job.

`app/otel.py` is tracing, and since F2 it is real: twelve span names as a closed vocabulary,
emitted by the agent loop, retrieval and the task recorder. Three promises hold whatever the
configuration — tracing off changes nothing, a span can never break a turn, and no secret, PII or
raw owner reaches an exporter. The default exporter is still `none`: a collector is a resident
process and this host has roughly 1.2 GiB of headroom. `memory` exists so the gate runs in CI, and
`otlp` is refused rather than silently falling back, because its package is not in the lock.

`app/cognition/` is the control plane: typed tasks, evidence contracts and the operator
algebra. It decides *what work to do* and never produces a number — every figure still comes
from a tool, and the Evidence Ledger is still the only authority on what may be cited. It holds
three tables on the shared database (`cognitive_tasks`, `cognitive_task_deps`,
`cognitive_task_evidence`) and one rule worth knowing before you touch it: a task reaching
`grounded` is **gated on its dependencies**, refused by `task_graph.advance` and independently
findable by `task_graph.audit_grounded_without_dependencies`. A non-empty result from that query
is a defect, not a report. The store deleted in September 2026 had a status column anything could
set, and 144 of its 253 completed plans held unfinished steps; see `app/memory.py` for the
measurement. `docs/cognitive-contracts.md` is the canonical naming.

`cognition/concepts.py` and `cognition/bindings.py` are the semantic layer (F4): fifteen
namespaced concepts with a unit family, PHPP's own defined names, corpus vocabulary, and the
user's words in three languages. It **extends** `phpp_concepts.CONCEPT_LEXICON` by key rather
than restating it, so the two cannot drift, and it keeps embeddings out for the reason
`phpp_concepts` first refused them — the runtime encoder is English-only and has no
representation of `Verschattung`. Spanish lives in `user_terms` rather than in the workbook
aliases, because PHPP is English and German and a Spanish word in the alias table would claim a
defined name Body E never shipped. `bindings.resolve` returns one field per brain and **no merged
field**: no `.value`, no `.answer`, no `.best`. That absence is the gate. A convenience property
returning "the answer" would be a workbook cell answering a question about the standard, which is
the failure the four-brain separation exists to prevent, and a relation never widens the workbook
facet either — a prescribed edge is not a licence to substitute one concept's number for another's.

`solver._args_for` is what makes the layer load-bearing: it fills a plan step's coordinate from a
binding and a corpus step's query from the same resolution's Brain B facet — different brains,
one concept, never merged. An absent binding yields an empty argument, never a guessed one, since
a plan carrying an invented coordinate validates and then fails on contact having already spent
the step.

`cognition/temporal.py` is Brain C (F5): episodes, entities, facts and fact relations on the shared
database, **bitemporal**, tenant-scoped and append-only. Two clocks, because one is not enough:
`facts_at(as_of=…, known_at=…)` answers *what held then, as we understood it then*, and a single
`as_of` silently answers *what held then according to everything we know now* — which uses
information that did not exist yet. `valid_to` is itself a datum written at a system time, so the
valid-time predicate is read **through** the system clock; the first version of the module got that
backwards and reported that nothing was true in August.

Nothing is ever deleted. A superseded fact keeps its row and gains a closed window; a contradiction
keeps **both** sides and records which of `DOC 02 §9`'s five causes applies, never a winner — which
side is the higher authority depends on the claim, and `prefers(a, b, claim_kind=…)` says so per
claim rather than as a score. `TEMPORAL_UPDATE` is the one cause the classifier cannot emit: a later
value replacing an earlier one is a supersession, and calling it a contradiction is the conflation
the document warns about. Isolation is one SQL predicate used by every scoped read, with the audit
functions deliberately outside it, and every id-keyed call takes an owner — a fact id is 64 bits of
random hex, and unguessable is not an authorisation model.

`cognition/project_history.py` is the caller that keeps it honest. `memory.upsert_block` is
`ON CONFLICT … DO UPDATE SET value = excluded.value` on a table whose labels include `decisions_log`
and `assumptions`, so a project's previous airtightness target used to vanish with its date. The
block is unchanged — still the current value, still capped, still pinned — and the history it
discards is now recorded, readable at `GET /memory/{scope}/{label}/history`. It cannot cost a memory
write: every entry point is wrapped, because losing a history row is a gap in an audit trail and
losing the note a user asked to keep is a defect.

`cognition/research.py` is the research mission engine (F6), and `DOC 06 §0`'s point is that it is
a **different operation** from a web lookup: `web_search` and `web_open` answer a simple question,
the `web_research` job crawls a seed URL's own site, and a mission takes an **objective**. Nothing
was replaced — all four are registered.

A mission decomposes deterministically into the eight typed question classes, for the reason F3's
planner is deterministic: an LLM decomposition is unverifiable here, `DOC 05 §8` names the research
question generator as an optimisation target that needs a measured predecessor, and the question set
decides what the mission spends. It ends on its **coverage contract** and not on a page count — per
question, one of `met` / `partial` / `missing`, with a mandatory reason for anything not met. A
question declares whether it is answered by a *source* or by a *claim*, which is `DOC 06 §10`'s own
checklist distinguishing *product discovered* from *property extracted*, and it is also what makes a
mission useful before claim extraction exists: discovery questions close, specification questions
report *sources found, no value extracted*.

**Workbook-first is a refusal, not a slogan.** `DOC 06 §3` writes out the anti-pattern — *user says
"better window" → search best windows globally* — so a supplier or product mission with no workbook
anchor is refused, and an anchor needs a coordinate that came from F4's binding table rather than
from the caller. F6 also added the half F4 was missing: `phpp_graph_store._seed_concept_bindings`
binds concepts to a workbook's defined names when an import lands, because nothing in production
called `seed_from_named_ranges` and every concept's Brain A facet was therefore empty on a real
file. Where an anchor's *target number* came from is carried rather than flattened —
`value_source: "workbook" | "caller"` — which is the same doctrine as `limit_source: "body_e_constant"`.

Claims enter Brain C as **candidates** (`DOC 06 §8`), and the citation is the primary source rather
than the mission's own summary (`DOC 06 §13`). A claim whose predicate is outside the closed set is
reported as refused with the predicate named: extraction is a model's judgement, and a coined
predicate must not become schema.

`cognition/memory_policy.py`, `consolidation.py` and `assembler.py` are F7, and
`DOC 09 §0` is the whole design: **types of memory, not a memory**, each with an owner.
Nine write classes route onto five types; `TRANSIENT` maps to no type at all so nothing
can store it; a class whose owner is unbuilt raises and names the phase, because an
`EXPERIENCE` candidate is real work with nowhere to go and dropping it quietly would make
F8 look smaller than it is. A candidate with no salience or no provenance is refused —
*no guardar cada frase*, and a memory nobody can attribute cannot be revoked.

Consolidation is **sleep-time** (`DOC 09 §3`) and **not a resident process**: this host
has roughly 1.2 GiB of headroom, so a nightly daemon would need the scale-out phase
first. A closing durable turn does one cheap thing — it counts an episode — and submits a
job only when one of `DOC 09 §5`'s six windows opens. A job per turn would push
`write_amplification`, one of that document's own metrics, the wrong way for nothing.
`JOB_CONSOLIDATE_MEMORY` is deliberately **not** in `job_types.REGISTRY`, on the
`agent_turn` precedent: nothing a user asks for by name.

Four passes run, all deterministic SQL over rows the owner already has: duplicate open
facts are **merged** (and the merge records a `duplicates` relation, so the closure
explains itself), facts sharing an origin episode are **linked** — `DOC 09 §4`'s
cross-event structure, and the link is *shared provenance* rather than an inferred
topic — and a window closed with no explanation or an unresolved contradiction is
reported as **needs_review**, never repaired by guessing. There is no `updated` outcome,
which is how `DOC 09 §8`'s rule is kept. Summarization and experience extraction need a
model and each run says so rather than omitting them silently.

`assembler.py` holds the context budgets `DOC 09 §9` demands, and where they come from is
the interesting part: **not** a fraction of the context window, because
`token_meter.resolve_context_window` returns `None` here and refuses to invent one. The
anchor is the measured cost of what the answer path already pins — five memory blocks,
1,000 tokens — and a declared window is a cap only. Each source has its own budget with
no shared pool, so a chatty source cannot displace a quiet one, and whatever did not fit
is reported rather than silently cut. `brain.py` still assembles its own context: folding
that in changes the prompt, and the only gate that can tell a better context from a worse
one is the live agent evaluation.

`cognition/experience.py` and `extractor.py` are Brain D (F8), the fourth domain
`DOC 01` did not have: *how Platform learns to solve tasks better*. One rule decides the
shape of all of it — `DOC 04 §19`'s first gate, **an experience cannot satisfy a factual
Evidence Contract** — and it is held structurally rather than by discipline: an
`Experience` has no `value`, no `unit`, no `evidence_refs` and no `lane`, so there is
nothing a contract could read. A skill's steps declare what they must **produce**, never
a lane they may claim to have filled.

Nothing here calls a model, which is the strongest form of `DOC 04 §3`'s eighth
exclusion (*una reflexión de un LLM no validada*). The extractor does not need one:
`DOC 04 §6`'s worked example — *called `web_search` before `inspect_thermal_bridges`; the
tool layer refused; therefore inspect the junction groups first* — is already in F1's
task graph, which records one row per tool call with its outcome and, for a failure, the
evidence error code. A failed operation followed by a successful one **is** the
attribution. The learnings are therefore content-free by construction: they name tools
and error codes, and `content_refusals` refuses a tip carrying a number with a unit, a
price, a coordinate, contact details or anything shaped like a credential.

It rides F7's consolidation job, so Brain D adds no worker and no resident process.
Everything lands as `candidate`, nothing is retrievable until a **held-out benchmark**
approves it (`DOC 04 §8`), any regression flag rejects whatever the mean says, and a
neutral result stays a candidate. Retrieval is capped at three tips inside the module so
a caller cannot widen it (`DOC 04 §10`), and it is ranked **without weights**: the error
signature and tool availability filter, the rest rank by how many facets matched.
`revalidate_for_tool_change` is `DOC 04 §12`'s rule — a skill benchmarked against a
contract that has moved is stale, not approved.

`cognition/agents.py` is the agent plane (F9): `DOC 15 §3`'s six specialists, and the
Evidence Verifier is deliberately not among them — `DOC 01 §23.7` calls it
*principalmente determinista* and says it should not be *simplemente otro LLM opinando*,
so it is trust plane, it is already built, and `VERIFIER_CHECKS` maps its eight checks
onto the code that performs each one (two of the eight say plainly that no single module
owns them yet).

The phase's claim is that `DOC 01 §23`'s per-agent prohibitions are **arithmetic rather
than instructions**. An `AgentProfile.may_claim` is *derived* from the lanes its own
operators mint, so the Standards Agent cannot invent a workbook value — not because it
was told not to, but because no operator it owns mints `file_graph`. The Design Agent
cannot publish a surrogate as exact because the only three operators minting
`exact_recalc` are the ones that pay LibreOffice for it. Synthesis owns **zero**
operators, which is `DOC 15 §3`'s *no hace retrieval ad hoc que el Task Graph no
registre* expressed as a type.

**There is no router.** `DOC 03 §6` makes an agent the specialised executor of a subset
of operators, and once that subset is enumerated — which closes an open design item —
the agent is a lookup on the operator a `CognitiveTask` has carried since F1. Every
recorded operation now puts it on the span F2 already emits, which is what makes
`DOC 08 §11`'s seven trajectory metrics readable per agent; and a tool belonging to no
operator carries no agent, for the same reason F1 refused to guess an `operator_id`.

Nothing here runs an agent. `DOC 14` W9's gate is that specialisation beats the
single-loop baseline on success and efficiency, which is a live comparison on real
turns — so this phase ships the contracts and the routing, and the executors wait for
the machine that can measure them.

`cognition/supervisor.py` is live supervision for long-horizon work (F10), and its
entry cost was paid in PR #130 rather than here: `DOC 11 §4` requires intervention only
at **cooperative checkpoints**, and `jobs_runner.checkpoint()` already stops a worker at
a safe boundary while `cancellation_requested()` already reads intent from SQLite rather
than from an in-process flag. A directive is the same shape — a queued row a worker reads
at its next checkpoint — so it crosses a process and survives a restart for the same
reason cancellation does.

`DOC 11 §14`'s five prohibitions are **five absent fields**. A `Directive` has an
intervention from a closed set of seven, a reason, branch labels to stop pursuing and
obligation names; no `owner`, no `scope`, no `lane`, no `tool`, no `value`. And
`NARROW_SCOPE` narrows the *search*, not the tenant boundary — the words collide, so a
branch label that reads like an owner, a project, a lane or an approval is refused.

`DOC 11 §10`'s four deterministic rules run before any model, and `§6`'s rule makes them
safe: a supervisor may stop a branch and may never supply what the branch would have
produced. A low budget asks for synthesis rather than aborting; a contradiction asks for
resolution rather than picking a side; a run of secondary sources says what to **stop**
spending on, because finding is the worker's job.

Wired into `research.run`, which is `DOC 11 §5`'s own worked example. With no external
supervisor the four rules still apply, so *rules first* is a default rather than a mode —
and a supervision failure never ends work the owner asked for.

`cognition/event_memory.py` is F11's event and evidence bundles. `DOC 12 §0` wants
several modalities aligned **around an entity, an event or a decision** instead of seven
disconnected fragments, and `§7` says why that is worth a schema: a fragment retriever
makes the model reconstruct which pieces belong together, which happened first and which
document was current — and a guess about the last one is how an answer cites a superseded
datasheet. The alignment is done at ingestion, once.

Three of its four rules are **absences**. An `EvidenceItem` has a `locator` and a
`content_hash` and no field a binary could go in, which is `DOC 12 §12`'s *no duplicar
binarios dentro del graph DB*. A `workbook` item carries F4's binding and is refused if
it carries extracted text — that would be a copy of a number which only means something
behind `verified_baseline`. `Bundle.licence` is a **derived property**, the most
restrictive of its items, so `DOC 12 §13`'s *un bundle no puede sortear reglas de
licencias porque mezcle fuentes* has no field to set. And `derived=True` — a model's
reading rather than a parser's — cannot coexist with `modality="workbook"` or with
certainty.

`MODALITY_SUPPORT` is measured against `file_processing.py`, not aspirational: text is
extracted from PDF, DOCX, CSV and TXT; an image is *measured* and never read, so there is
no OCR; audio and video are not supported. The router's default is the cheap route
(`§9`: *no cargar imágenes en cada pregunta*).

Wired to `research.run`: a finished mission becomes a `RESEARCH_FINDING` event, which is
`DOC 12 §4`'s sixth use case verbatim. Each finding becomes an **episode** first, because
`§14` measures provenance accuracy and an item whose origin is a URL string cannot be
re-audited after the page changes — which also means **a mission that only searched
bundles nothing**, since a provider snippet carries no content hash.

`cognition/optimization.py` is the Cognitive Optimization Lab (F12), and one measured
fact shapes it: **seven of `DOC 05 §2`'s nine LM components are deterministic in this
tree today** — F3's planner and solver, F5's contradiction classifier, F6's question
plan, F8's extractor, and the keyword intent classifier that has been in `brain.py` all
along. One is already a model (the answer round) and one does not exist. That is not a
gap: a deterministic component **is** a reproducible baseline, which is the left-hand
side every comparison needs, and `DOC 05 §5` forbids optimising and evaluating on the
same conversations. So the nine module contracts were read off the implementations
rather than invented, and each names its implementation as data so a claim pointing at a
function nobody wrote goes red.

`DOC 05 §3`'s third tier is what the lab may **never** touch: calculation code, Body E
criteria, security, tenant limits, and the logic that turns a result into citable
evidence. `tier()` raises for anything unlisted, because a new surface is a decision and
the default must not be *yes*.

The gate is `DOC 05 §10`'s eight blocking regressions, checked **per slice** — *una
mejora media no puede ocultar un fallo crítico en un slice* — and the objective is a
**Pareto front** rather than a weighted sum, because ten unmeasured weights would decide
every promotion while looking like arithmetic. A candidate that buys latency with
citation integrity does not pass.

Promotion needs a person: `advance` cannot reach `canary` or `promoted`, `approve` takes
a name, and the verdict is **re-read at approval** rather than trusted — a gate that runs
once is the gate a candidate walks past. Rollback is changing a bundle id (`§11`), so
bundles are rows with a walkable parent chain, they hold digests and never text, and
`bundle_now()` reads the **live** configuration rather than F0's frozen snapshot: the two
diverge the moment anything ships. DSPy and GEPA are not installed, and a test says so.

`cognition/meta_graph.py` is the Meta Agent Graph (F13): the architecture of cognition
as a graph, and `DOC 13 §3`'s fifth. It is **derived**, not authored — eight node types
read from `agents.AGENTS`, `tool_schemas.TOOLS`, `prompts.SECTIONS`,
`planner.CONTRACTS`, `job_types.known()`, the `skills` table and F0's benchmark
families — because an authored architecture graph is a second description of the system
and a second description drifts on the next commit.

`DOC 10 §12`'s six architecture invariants are the gate, and five hold. The write-tool
invariant reads **`brain.writes_workbook`** rather than keeping its own copy of the plan
gate's cost classes: the first version hardcoded them and flagged `sweep_changes` (class
`sweep`) and `search_design` (`cheap`, and *asynchronous* — it returns a job handle and
the job writes behind its own gate). Both were the lint being wrong, and
`brain.writes_workbook` exists precisely so *a fourth recalc tool inherits the gate*.

`DOC 10 §5`'s attribution runs in the document's order, deterministically, from counters
the platform already publishes — and the order is the point: the earliest stage that
went wrong is the answer, because fixing a later symptom of an earlier cause is the
*"arreglar con prompts un bug de código"* the document exists to prevent. A turn that
retrieved nothing because the planner never required a corpus obligation is a *planner*
failure.

`blast_radius` answers `§11`: which suites to run, selected by reachability — narrowing a
development loop and never a release, because `DOC 16 §14` keeps the full critical suite
for the release gate. Nothing here writes a prompt or a policy, nothing on the answer
path imports it, and optimisation experience is kept in its own store (`§9`).

`turn_tasks.py` records a durable turn into that graph. It observes events that have already
happened, never gates or delays the stream, and swallows its own failures — losing a task row is
an observability gap, losing a turn is a defect. It is wired to `POST /ask/jobs` and deliberately
**not** to `POST /ask`: the interactive answer path is unchanged.

`async_turns.py` is the restart-safe adapter for `POST /ask/jobs`. It serialises request data rather
than closures or absolute paths, rebuilds the grounding context when a worker starts, and persists
the final assistant message, tool calls, usage and evidence ledger. The optional decision shadow
is queued only after that persistence and runs after the parent job is terminal. Provider
unavailability is recorded as an unavailable decision observation; an unexpected recording error
fails only the internal shadow job, never the answer. `jobs_runner.recover_durable_jobs`
requeues an active registered turn after a process restart; unsupported legacy closure jobs are
left for normal orphan reconciliation instead of being guessed at. The browser can therefore
disconnect, open another conversation, poll later and still read the same terminal result.
Recovery is at least once at the crash boundary: a process lost after provider work but before
the corresponding terminal write can repeat that work. The main turn already had this replay
window between message append and job `done`; the internal shadow can also repeat a provider
call if the process exits before recording its observation. A replay after an INSERT reuses the
first row for that turn/decision/model/policy cohort, and promotion counts one observation per
cohort. Older duplicate rows are also counted once; if a human label exists only on a later
duplicate, review it manually before a Jev promotion because the first row remains canonical.
Neither path claims exactly-once external calls.

---

## 7. Health, readiness and operations

| Route | Contract |
|---|---|
| `GET /health` | **Liveness.** 200 unless the process cannot answer, carrying the full degradation list. It never goes 503 on a degradation: Qdrant is single-writer, so a second process holding the store would flap the probe and take a working service out of rotation for contention that harms nothing |
| `GET /ready` | **Readiness.** 503 when a *blocking* degradation is present, so a container that came up without LibreOffice or without its corpus is never handed a question it can only answer badly. This is the probe a load balancer points at and the container `HEALTHCHECK` curls |

Blocking prefixes are `rag_store_unavailable`, `libreoffice_missing`, `recalc…` and
`identity_precondition_broken`: without LibreOffice there is no exact recalculation and without the
corpus no citable standard, while a missing reranker or a stale dataset is a *worse answer* rather
than *no answer* and so never fails a probe. Both routes are exempt from `OwnerGate` and unblocked
at the proxy, so the list's one free-text arm reports an exception's **type**, never its message. A
loopback breach, once seen, is remembered and turns `/ready` 503 from then on — otherwise the
probe, curled on loopback, stays green over a service answering 500 to every real request.

**Backups** (`backup.py`). A self-contained scheduler thread — no cron, no launchd — snapshots the
three stores nothing can re-derive — the SQLite database, the corpus `chunks.jsonl` with its
manifests, and the uploads — excluding the vectors, graph cache and model cache as rebuildable, as
the README it writes says. Each database snapshot is taken with SQLite's own backup API, then
`PRAGMA integrity_check`'d and row-count-verified against the source; one failing either is deleted
rather than kept. `PLATFORM_BACKUP_KEEP` snapshots are retained at
`PLATFORM_BACKUP_INTERVAL_H` intervals, and the uploads copy walks the **blobs** plus anything not
content-addressed, so identical bytes are stored once. `push_offsite()` runs `PLATFORM_BACKUP_PUSH_CMD`
with the backup directory as its final argument and **without a shell**; it never raises, and
`pushed` is `None` when nothing is configured — distinct from `False`, because "nobody asked" and
"it failed" must never look alike.
Both surface on `/health` as `backup_offsite_unconfigured` and `backup_offsite_failing`, alongside
`backup_disabled`, `backup_never_succeeded`, `backup_stale` and `backup_failing`; none is blocking.
`PLATFORM_BACKUP_DIR` defaults to the same disk it protects, which the module states rather than hides.
`notify.py` is how something reaches a human — stdlib `smtplib`, so nothing is added to the lock
file, inert and non-raising unless `PLATFORM_SMTP_HOST` is set.

**Telemetry.** `telemetry.py` records upload, import, export, engine and optimizer failures into
the same database with 90-day retention. `GET /telemetry/errors` is admin-only: the log is
platform-wide and carries other owners' file ids in its messages, with no owner column to filter
on, so the honest choice is a role rather than a partial scope that would look like one.
`GET /ops/turns` is the per-turn record: cost (`prompt`/`completion`/`cached`, `total_tokens`) and
the integrity counters — `citation_value_mismatches` with the first few `{figure, ref, value}`
details, `unresolved_citations`, `tool_failures`, `refused_calls`, `unaffordable_calls`,
`deadline_hit`, `malformed_tool_args` — plus `tool_ms` per tool from `turn_events`, the parsed
`header_json`, and `pressure_tokens`/`projected_tokens`, which are **composition, not cost** and
say so in `composition_not_cost`. Keys are *absent* rather than zero when there is nothing to
report: an empty breakdown and "no tools ran" are different claims.

**Tracing and logging.** `otel.py` builds a tracer and **nothing creates a span**: measured
2026-09-07, `grep -rn "start_as_current_span\|otel.tracer" app/` returns nothing outside the module
itself, so there is no call site in `brain.py`, `toolkit.py` or `main.py`. This document previously
claimed it emitted `agent.turn`, `chat` and `execute_tool`; it does not. `PLATFORM_OTEL_EXPORTER`
therefore defaults to **`none`** — a no-op tracer at zero overhead, which is what the code actually
does. `console` prints to stdout and `otlp` is not installable today, because
`opentelemetry-exporter-otlp` is not in the lock file and the guarded import falls back to console.
Emitting the three span kinds with `gen_ai.usage.*` attributes is worth doing — it is the one route
to per-turn cost and latency that does not put a second source of truth beside `turn_events` — and
it belongs with the decision about where the spans go. `main._configure_logging` runs at import with
`force=True`, because uvicorn installs its own handlers first and would otherwise win; the root
stays at WARNING and only the `app` package is raised to `PLATFORM_LOG_LEVEL`, so one request does not
drag in pages of third-party chatter. `PLATFORM_LOG_JSON=true` switches to structured lines.

---

## 8. Concurrency limits

| Limit | Default | Why |
|---|---|---|
| `PLATFORM_PHPP_MAX_SESSIONS` | `2`; image and production `1` | A compiled session is the largest object in the process. `phpp_brain.get_session` evicts *before* it compiles, so the peak is one session plus a compile's working set instead of two whole sessions. At capacity 1 the LRU has one slot, which is what the job runner's serialisation rule arbitrates |
| `PLATFORM_RECALC_MAX_CONCURRENCY` | `6`; image and production `2` | LibreOffice is the contended resource and each instance is a process; six was the measured knee. The bound is a process-global `BoundedSemaphore`, not a per-call one, so two concurrent sweeps cannot stack twice the limit |
| uvicorn workers · lane workers | 1 · 1 per lane | Qdrant is single-writer — a second worker silently loses the corpus — and the recalculation semaphore is process-local; `PLATFORM_RAG_VECTORS_PRIVATE_COPY` gives a second *process* a read-only copy of the index instead of a lock error. One worker per lane bounds the runner's footprint on a machine already spending most of its memory on a single session |

---

## 9. Where to change things

| Concern | Entry point |
|---|---|
| Add or change an HTTP route | `app/main.py`; owner and refusal come from `app/deps.py`, and `OwnerGate` covers it automatically |
| A new environment variable, or who may see something | `app/settings.py` (use `_s`/`_b`/`_i`/`_f`) then `ai-svc/.env.example` · `app/identity.py` to derive, `app/deps.py` to refuse, `PLATFORM_ADMIN_OWNERS` for the role |
| A new background job type | `app/job_types.py` — a name and a factory; the runner needs no change |
| How a file is stored, or what a turn persists | `app/uploads_store.py` · `conversations.append` and the `turn_events` writers |
| The agent loop, a tool, the ledger | [ai-agent.md](ai-agent.md) — `app/brain.py`, `app/toolkit.py`, `app/tool_specs/`, `app/evidence.py` |
| Reading or writing the workbook | [phpp-graph.md](phpp-graph.md) — `app/phpp_graph_eval.py`, `app/resolve_input.py`, `app/workbook_writer.py` |
| Retrieval quality | [rag.md](rag.md) — `app/rag.py` and the corpus under `data/` |
| The stream's event shapes | `app/events.py`, mirrored by hand in `web/src/lib/types.ts` ([api.md](api.md)); backups, mail and tracing are `app/backup.py`, `app/notify.py`, `app/otel.py` |
