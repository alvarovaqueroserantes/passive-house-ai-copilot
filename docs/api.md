# API Reference

The HTTP surface of `ai-svc/app/main.py` — application routes — and the NDJSON event
protocol `POST /ask` streams (`ai-svc/app/events.py`). Service internals are in
[backend.md](backend.md), and the tool catalogue in [ai-agent.md](ai-agent.md).

## 1. Conventions

**Base URL.** Locally the service listens on `http://127.0.0.1:8011` and every path below is
absolute against it. In production Caddy proxies `/api/*` to the backend **with the `/api` prefix
stripped** (`infra/Caddyfile`), so `POST /ask` is reached as `POST https://<host>/api/ask`. The
client does not hard-code this: `web/src/lib/api.ts` reads `window.__PLATFORM_API_BASE__` (injected per
request by the root layout), then `NEXT_PUBLIC_API_BASE`, then `http://127.0.0.1:8011`.

**Identity.** There is no login of the platform's own. The caller is read from a request header
named by `PLATFORM_OWNER_HEADER`; production sets it to `X-Forwarded-Email`
(`infra/docker-compose.prod.yml`), which the oauth2-proxy in front of the backend injects after
Google OIDC. The header is trusted **only when configured** — unset means single-owner mode
(`ai-svc/app/identity.py`). `OwnerGate` is raw-ASGI deny-by-default middleware over every route
except `/health` and `/ready`, which are probed without traversing the proxy that stamps identity.
Authenticating is not authorising:

| Situation | Answer |
|---|---|
| No identity on a guarded route, with `PLATFORM_OWNER_REQUIRED` on (its default is `bool(PLATFORM_OWNER_HEADER)`) | **401** `{"detail":"this request carries no authenticated identity"}` |
| Another owner's conversation, upload, project or job | **404** — never 403; a 403 confirms the id names something |
| Non-admin on an admin route, or `PLATFORM_ADMIN_OWNERS` empty | **403** |
| Legacy `/projects/*` once an identity header is configured | **404** — that table has no owner column |

**Host, origin and rate limiting.** `HostGate` runs outside `OwnerGate` and refuses **400** when
`Host` carries a *name* not in `PLATFORM_ALLOWED_HOSTS` (one leading `*.` wildcard supported; `*`
disables the check); IP literals and an absent `Host` are always allowed, because DNS rebinding
needs a name. CORS is outermost, pinned to `PLATFORM_ALLOWED_ORIGINS`, allows `GET POST PATCH DELETE
OPTIONS` with `Content-Type` and `X-API-Key`, and exposes `X-Conversation-Id` and `X-Project-Id`.
Rate limiting is a sliding 60-second window per client IP, `PLATFORM_RATE_LIMIT_PER_MIN` requests
(default 90), Redis-backed when available and in-process otherwise; over the limit is **429**. It
reaches routes two ways: `_GUARDED`, which also enforces `X-API-Key` when `PLATFORM_API_KEY` is set, and
`_REFERENCE_DATA`, which is the limiter **alone** — the twenty reference-data reads are not behind
the API key and this was not the unit to move them.

**The client IP is read from the RIGHT of `X-Forwarded-For`, not the left.** That header is a list
each hop appends to, so the left-most entry is the *caller's* to write: Caddy appends rather than
replaces, and a request carrying its own `X-Forwarded-For: 9.9.9.9` reached the backend as
`9.9.9.9, <real>`. A fresh fake per request is a fresh bucket per request.
`identity.client_ip` takes the entry at `-(PLATFORM_TRUSTED_PROXY_HOPS + 1)`, which a caller can
prepend to but not append to; a chain shorter than that falls back to the socket peer rather than
to whatever entry is left. `PLATFORM_TRUSTED_PROXY_HOPS` is **1** for the measured `/api/*` topology
(caller → Caddy → oauth2-proxy-api → backend). The Caddyfile now also sets
`header_up X-Forwarded-For {remote_host}`, so a forged value never enters the chain at all — the
two fixes are independent and either alone closes it.

Until 2026-09-09 the twenty reference-data routes had **no limiter at all**, while the comment
above `main._OWNER_EXEMPT` claimed identity bought it "for free". Identity says *who*; it does not
count. Measured: `GET /components` ×120 → `{200: 120}`; `GET /status` ×120 → `{200: 90, 429: 30}`.
`/health` and `/ready` stay unlimited on purpose — a limiter on the probe an external monitor
curls turns a flapping monitor into the alert.

**Streaming, uploads, errors.** `POST /ask` returns `application/x-ndjson` with
`Cache-Control: no-cache` and `X-Accel-Buffering: no`, so no intermediary buffers it. Upload ids are
32 lower-case hex characters (`^[0-9a-f]{32}$`, `identity.UPLOAD_ID_RE`), validated before the id
reaches the filesystem; simple uploads are capped at **10 MiB**, larger files go through the chunked
routes at **5 MiB** per chunk, the allowed extensions are `.pdf .xlsx .xls .xlsm .ifc .png .jpg
.jpeg .csv .txt .docx`, and a filename must be a name, not a path. Errors use FastAPI's shape:
`{"detail": "<message>"}` for a refusal, and a list of `{loc, msg, type}` under `detail` for a 422.
Dependencies resolve before body validation, so a request that is both unauthorised and malformed
answers 422. FastAPI also serves `/openapi.json`, `/docs` and `/redoc`; they are not among the 84.

## 2. Route reference

**O** = owner-scoped · **A** = admin-only (`PLATFORM_ADMIN_OWNERS`) · **G** = `_GUARDED` (rate limit + API key).

### Health, readiness and ask (4)

| Method | Path | | Purpose |
|---|---|---|---|
| GET | `/health` | — | Liveness. Always 200; `status`, `degradations`, `inflight_turns`, dataset counts. Never flaps on a degradation. |
| GET | `/ready` | — | Readiness. **503** with `{ready:false, blocking:[…]}` on a blocking degradation (no LibreOffice, no corpus, broken identity precondition). |
| GET | `/status` | — | Extended health: degradations, RAG subsystem flags, recalc-engine breaker. `?canary=1` runs a real recalculation inline. Rate-limited, but not behind `PLATFORM_API_KEY`. |
| POST | `/ask` | O G | One question; streams the NDJSON turn. See §3. |

### Conversations and memory (14)

| Method | Path | | Purpose |
|---|---|---|---|
| GET | `/conversations` | O G | List threads. `q`, `before`, `after`, `sort` (`updated\|created\|tokens\|cost`), `limit` ≤ 500. |
| POST | `/conversations` | O G | Create (`title`, `design_context`). |
| GET | `/conversations/{cid}` | O G | The thread with its `messages` (each with `cost` and its stored `ledger`), plus `plan_mode` and `plan_status`. |
| PATCH | `/conversations/{cid}` | O G | Rename (`title`). |
| DELETE | `/conversations/{cid}` | O G | Delete the thread. |
| GET | `/conversations/{cid}/snapshots` | O G | Design snapshots, newest first. |
| POST | `/conversations/{cid}/snapshots` | O G | Save a named snapshot (`description`). |
| POST | `/conversations/{cid}/snapshots/restore` | O G | Restore one (`snapshot_id`). |
| GET | `/conversations/{cid}/trace` | O G | One turn's boundaries off disk — rounds, calls, results, compactions. `turn_id`, `whole`. |
| POST | `/conversations/{cid}/feedback` | O G | Thumbs `up`/`down` on the latest assistant turn. |
| GET | `/memory/{scope}` | O G | Durable memory blocks for a scope (a conversation id, or a project id). A scope the caller owns as neither is a 404: these blocks are read into the agent's context, so a writable un-owned scope is an injection vector. |
| PUT | `/memory/{scope}` | O G | Write one block (`label`, `value`). The request model rejects a `value` over 4,000 characters, and `memory.upsert_block` then truncates to its own `BLOCK_CAP` of 800 — so a 3,000-character write returns 200 and stores 800. Treat 800 as the real limit. |
| DELETE | `/memory/{scope}/{label}` | O G | Delete one block. |
| GET | `/memory/{scope}/{label}/history` | O G | Every value this block has held, oldest first, each with `valid_from`, `valid_to`, whether it is `current`, and a followable `source` (URI and content hash). The block itself is one value; this is the history the overwrite used to discard, recorded since F5 by `cognition/project_history.py`. **Empty for anything written before F5 or without an owner** — a timeline that starts when the recording starts, rather than one back-filled from dates nobody kept. |

### External-knowledge consent and lifecycle

These routes supplement conversation memory; they do not change the NDJSON protocol.

| Method | Path | | Purpose |
|---|---|---|---|
| GET | `/conversations/{cid}/knowledge-saves` | O G | `{intents: [...]}`: bounded pending decisions and current terminal receipts, scoped to the conversation's current project. |
| POST | `/conversations/{cid}/knowledge-saves/{intent_id}/confirm` | O G | Commit the exact observed text after explicit user confirmation; body contains only `intent_version`. Returns `{intent: ...}` after persisted-state verification. |
| POST | `/conversations/{cid}/knowledge-saves/{intent_id}/cancel` | O G | Cancel the versioned pending decision; the same observation cannot resurrect it. Same request/response wrappers as confirm. |
| DELETE | `/web-knowledge/{source_id}` | O G | Owner deletion; revokes prior receipts and removes searchable content. |
| POST | `/ops/web-knowledge/{source_id}/reject` | A G | Operator rejection; source is no longer retrievable, including by its owner. Requires `application/json`. |

Confirmation/cancellation require `Content-Type: application/json` and reject extra body
fields. Neither `text`, `url`, `scope`, `owner`, `project_id` nor an agent assertion of
consent is accepted. The server rechecks the authenticated owner, conversation and current
project. Unknown, foreign, expired, revoked and stale-version intents return the same 404.
A repeated successful confirmation returns the same persisted source/chunk identities,
not a second write. An intent is `pending`, `confirmed`, `cancelled`, `expired` or `revoked`.

An intent view contains `intent_id`, `intent_version`, `observation_id`, `state`, `scope`,
`project_id`, `url`, `title`, `text`, `content_hash`, `retrieved_at` (ISO string), `expires_at`
(Unix seconds), `source_type`, `terms_status`, `truncated` and nullable `receipt`. A verified
receipt contains `source_id`, `chunk_id`, actual `status` and `scope`, `content_hash`,
`verification: "persisted"`, `created` and `replayed`. Candidate global scope is not public
until the existing admin approval route explicitly promotes it. External knowledge remains
untrusted material, never Body E normative authority.
For observed sources the operator cannot widen an owner/project confirmation into
global publication. Only a source explicitly confirmed for global scope is eligible.
Historical trusted-internal sources without an observation/intent retain their legacy
promotion path; they are not retroactively labelled observed or user-confirmed.

### Files and uploads (15)

| Method | Path | | Purpose |
|---|---|---|---|
| POST | `/files/upload` | O G | Upload ≤ 10 MiB. Returns `file_id`, `size_bytes`, `mime_type`, `preview`, `macros_warning`, `pii_redactions`, `phpp_graph_status`, `project_id`, `project_created`. |
| POST | `/files/chunked-upload/init` | O G | Start a session (`file_name`, `total_size`) → `session_id`, `total_chunks`, `chunk_size`. |
| POST | `/files/chunked-upload/{sid}/chunk` | O G | One chunk (`chunk_index` query, multipart `file`), ≤ 5 MiB. |
| POST | `/files/chunked-upload/{sid}/complete` | O G | Reassemble; same body as `/files/upload`. |
| GET | `/files/chunked-upload/{sid}/missing` | O G | Chunk indices not yet received. |
| GET | `/files/{file_id}/upload-progress` | O G | Progress for an in-flight upload. |
| GET | `/uploads` | O G | This caller's uploads, newest first. |
| DELETE | `/files/{file_id}` | O G | Delete one upload; the blob is refcounted and GC'd, not unlinked inline. |
| GET | `/files/{file_id}/preview` | O G | The stored preview. |
| GET | `/files/{file_id}/download` | O G | The bytes, by id. Never globs the upload directory. |
| GET | `/files/graph-status` | O G | `?file_id=` → `{ready, node_count, compile}`; `compile.status` ∈ `queued\|running\|done\|failed\|cancelled\|absent`, with `detail`. Triggers no compile. |
| GET | `/files/{file_id}/briefing` | O G | What the workbook is: KPIs, sheets, structural integrity. |
| GET | `/files/{file_id}/cell` | O G | `?coordinate=&depth=` → the backward derivation chain for one cell. |
| GET | `/files/{file_id}/energy-balance` | O G | The annual heating balance as Sankey flows. |
| POST | `/files/{file_id}/artefact` | O G | The customer's workbook with `changes` applied, written surgically into the original bytes. Returns `file_id`, `download_url`, `parts_copied`/`parts_total`, `partial_write`; a refusal is **422** with its reason. |

### PHPP projects and jobs (12)

| Method | Path | | Purpose |
|---|---|---|---|
| GET | `/phpp-projects` | O G | This caller's projects, most recently touched first. |
| GET | `/phpp-projects/{pid}` | O G | One project: its workbooks and the conversations about them. |
| PATCH | `/phpp-projects/{pid}` | O G | Rename (`name`). |
| DELETE | `/phpp-projects/{pid}` | O G | Delete; its conversations are detached, never deleted. |
| POST | `/phpp-projects/resolve` | O G | The project these `file_ids` form — found if it exists, created if not. |
| POST | `/ask/jobs` | O G | Start a complete agent turn as a durable background job. The request is acknowledged with `conversation_id` and a job view; the worker persists the assistant turn after the HTTP request has returned. |
| GET | `/jobs` | O G | The caller's jobs plus what the runner is doing. `status`, `conversation_id`, `limit`. |
| GET | `/jobs/{job_id}` | O G | One owner-scoped job: `id`, `name`, `status` (`queued\|running\|done\|failed\|cancelled`), `conversation_id`, `started_at`, `ended_at`, `exit_detail`; detail responses also include `progress` and `cancel_requested`. |
| POST | `/jobs` | O G | Start one job by `name` with `args`. Names come from `app/job_types.py`: `graph_compile`, `design_search`, `web_research` and `research_mission` — the last two need no caller-supplied workbook. `research_mission` takes `objective`, `kind` (`supplier`/`regulation`/`product`/`technical`), optional `concepts`, `targets` (each `[value, unit]`), `geography` and `high_impact`; it resolves the workbook and every coordinate itself, and **refuses with no search provider configured** rather than returning an empty report. Unknown name → **400**; a second job for the same workbook → **409**. `agent_turn` is not startable here; use `POST /ask/jobs`. |
| POST | `/jobs/{job_id}/cancel` | O G | Cancel a **queued** job. A running job is **409** — nothing can interrupt a job body, and a cancel that cannot cancel would be believed. A terminal job is 409 too. |
| POST | `/jobs/{job_id}/cancel-request` | O G | Request cooperative cancellation of a running durable agent turn. The worker stops at its next safe model/tool event boundary; an in-flight provider call is not force-killed. |
| GET | `/jobs/{job_id}/output` | O G | The job's output as text, always ending `[status: …]`. `timeout_ms` clamped to [0, 120000], 30 s default. A `running` row older than `PLATFORM_JOB_MAX_RUN_S` ends `[status: stuck]` and says how far past the horizon it is — see [backend.md](backend.md#jobs). |

`POST /ask/jobs` is the durable companion to the ordinary streaming `POST /ask` route. It persists
only request data (message, conversation id and upload ids), reconstructs provider clients and
filesystem paths at execution time, and can recover an active registered job after a backend
restart. The job is owner-scoped and a second unfinished agent turn for the same conversation is
rejected with **409**. This removes the browser connection's wall-clock ceiling, but it does not
make a provider call interruptible: cancellation is cooperative and terminal state is persisted.
After the assistant message and parent job are `done`, an internal `agent_turn_shadow` job may
record the decision comparison on a separate lane. It is not startable through `POST /jobs`,
does not appear in the caller's job list, and cannot delay or fail the caller's answer.

### Ops, telemetry and MCP (6)

| Method | Path | | Purpose |
|---|---|---|---|
| GET | `/ops/turns` | O G | Per-turn cost and integrity record — §5. Owner-scoped for everyone; an admin gets the platform-wide view and `scope` says which. |
| GET | `/ops/backup` | A G | Backup status, read-only. `?run=1` is refused **400**: spending a backup is a POST. |
| POST | `/ops/backup/run` | A G | Run a full backup pass inline. Body `{"confirm": true}` — the JSON body is what forces a preflight. |
| GET | `/telemetry/errors` | A G | `{total, by_category, period_hours, recent}`. `category` ∈ upload/import/export/engine/optimizer, `hours` ≤ 720, `limit` ≤ 500. |
| GET | `/mcp/sse` | O G | Discovery: protocol version, `serverInfo`, `tools`, `resources`. |
| POST | `/mcp/message` | O G | One JSON-RPC 2.0 message. See §6. |

### Engine, workbook analysis and export (10)

These reach the ISO 52016-1 Python engine ([physics-engine.md](physics-engine.md)) and the
standalone workbook utilities. No tool and no agent path calls them, and `web/` does not use them.

**`/report` and `/certification/generate-pack` are NOT mounted by default.** Both render engine
output — a number computed from a *model* of the building, not from the customer's own workbook —
in pass/fail and certification-pack language, and measured on 2026-09-08 neither had a test nor a
caller. Set `PLATFORM_ENGINE_ROUTES=1` to mount them; with the flag off the paths are absent from the
OpenAPI schema too, so `/docs` does not offer a route that will not answer. They are a design-stage
estimation engine and are not customer-facing. See W4.13 of the PLAN-AFINADO-2026-09 record in docs-vault.

| Method | Path | | Purpose |
|---|---|---|---|
| POST | `/calculate` | G | Run the engine over a `building` + `climate_uid`; `method` selects monthly or hourly, `?uncertainty=true` adds the band. |
| POST | `/report` | G | **`PLATFORM_ENGINE_ROUTES=1` only.** A formatted report for `building` + `climate_uid` + `project`. |
| POST | `/certification/generate-pack` | G | **`PLATFORM_ENGINE_ROUTES=1` only.** A certification submission pack as a `.zip`. |
| POST | `/scan-errors` | O G | Scan an uploaded workbook (`file_id`) or a `building` design for common error patterns. |
| POST | `/diff-workbooks` | O G | Diff two uploaded workbooks (`before_file_id`, `after_file_id`) into correction patterns. |
| GET | `/rainwater` | — | Rainwater / stormwater estimate (outside ISO 52016 scope). |
| GET | `/defaults/design` | — | A starting `Building` dict for a `lat`/`lon`. |
| GET | `/export/templates` | — | Available PHPP export templates. |
| POST | `/export/phpp` | G | Export a `building` into a filled PHPP workbook. |
| POST | `/export/variants` | G | Export a `pareto_front` into a PHPP Variants workbook. |

### Reference data (17) and legacy projects (8)

The reference-data routes are read-only over the Body E datasets (`ai-svc/app/data.py`,
[data.md](data.md)) and are not owner-scoped, because the data belongs to nobody in particular. The
legacy `/projects/*` routes are the pre-rebuild studio's saved designs (table `projects`, not
`projects_phpp`); that table has no owner column, so all eight answer **404** once an identity header
is configured, and nothing under `web/src` calls them.

| Method | Paths | Purpose |
|---|---|---|
| GET | `/data/freshness`, `/data/quality` | per-source count, last-updated timestamp and stale flag; on-demand quality checks |
| GET | `/components/categories`, `/components`, `/components/{pk}` | certified components; list filters `type`, `q`, `manufacturer`, `limit` |
| GET | `/climate`, `/climate/nearest`, `/climate/points`, `/climate/coverage`, `/climate/{uid}` | climate datasets: search (`q`, `country`), nearest to `lat`/`lon`, map points, station density by source and country, one dataset |
| GET | `/buildings/stats`, `/buildings/by_country`, `/buildings/histogram`, `/buildings/benchmark`, `/buildings/by_construction`, `/buildings/search`, `/buildings/{bid}` | the certified-building corpus: aggregates, per-country and per-construction counts, a distribution of `field` over `bins`, where a `heating` figure sits, search (`q`, `country`, `construction_type`, `sort`, `order`, `limit`, `offset`), one building |
| GET, POST | `/projects` | legacy: list; create (`name`, `building`, `climate_uid`) |
| GET, PATCH, DELETE | `/projects/{pid}` | legacy: read, update, delete |
| GET, POST | `/projects/{pid}/versions`, `/projects/{pid}/versions/{version}/restore` | legacy: version history; restore a version |
| GET | `/projects/{pid}/decision_graph` | legacy: a DAG of design decisions with rationale |

## 3. `POST /ask`

Request body (`AskRequest`):

| Field | Type | Meaning |
|---|---|---|
| `message` | string, min length 1 | the question |
| `conversation_id` | string \| null | resume a thread; `null`, or a thread the caller does not own, creates a new one |
| `file_ids` | string[] \| null | an explicit set of workbooks — highest precedence |
| `file_id` | string \| null | the single-workbook form |
| `title` | string \| null | seeds a new thread's title instead of the message |
| `reasoning_effort` | `off\|low\|high\|max` \| null | per-turn override of `PLATFORM_COPILOT_REASONING_EFFORT` |
| `plan_mode` | bool \| null | the "show me the change first" switch, as a level. `null` means the client said nothing and the stored value stands; `false` is a real instruction |
| `web_mode` | `off\|search\|research` \| null | web-search policy for this turn. It is independent of `plan_mode`; `search` and `research` are explicit requests, while `null` lets the server apply its configured intent detection |

Grounding resolves in the order `file_ids` > `file_id` > the conversation's project. All three may
be absent with no project attached — answering with no workbook is a first-class mode. A named file
the caller does not own is **404**, not a silent fallback. The loop grounds on one primary workbook
per turn; the rest ride along as `project_files`.

**Response:** `200 application/x-ndjson`, one JSON object per line, terminated by `done`; headers
`X-Conversation-Id`, `X-Project-Id` (when grounded on a project) plus the two streaming headers
above. **Stopping a turn:** there is no stop route — the client aborts the fetch (an
`AbortController` signal in `web/src/lib/api.ts`) and the generator's `finally` still runs, so the
turn is persisted. **A turn that never reaches `done` keeps no verified ledger:** the ledger is
captured only in the `done` branch, so an errored, aborted or cut turn persists `NULL` there and
replays from an empty map. Its text, tool calls, reasoning and usage are still written, and a turn
that produced neither text nor tool calls but did record usage is persisted with a visible marker
rather than vanishing.

## 4. The NDJSON event protocol

`ai-svc/app/events.py` is the single definition of the wire format, mirrored by hand in
`web/src/lib/types.ts`. **Eight types, frozen** — there is no version negotiation to hang a ninth
off. Optional fields are *omitted* when not supplied, never `null`, so adding one is
backward-compatible by construction.

| `type` | Fields | Meaning |
|---|---|---|
| `status` | `stage`, `detail` | coarse progress; `stage` ∈ `reading`, `thinking`, `working`, `answering` |
| `reasoning` | `text` | model thinking delta — never the answer |
| `text` | `text` | answer delta; the only channel prose is written into |
| `tool_call` | `id`, `name`, `args`, `round?`, `t?` | announced *before* execution |
| `tool_result` | `id`, `name`, `ok`, `data?`, `evidence?`, `summary?`, `error_message?`, `guidance?`, `round?`, `t?`, `ms?`, `code?`, `card?` | the outcome. A failure carries no evidence but does carry `guidance` and, when classified, `code` |
| `evidence` | `refs[]` | ledger **delta** — refs newly citable from here. Clients must *merge*, never replace |
| `error` | `message`, `guidance?` | this turn failed |
| `done` | `ledger[]`, `lanes`, `usage`, `disclaimer`, `header?`, `review?`, `publication?` | terminal; see below |

`publication` is the versioned [material result](material-publication.md): canonical
text, typed claims, unresolved items, limitations and content hash. The same optional
object is stored atomically in `messages.publication_json` and returned by the
conversation API. A corrupt stored record returns a withheld body and
`publication_error: "invalid_stored_publication"`, not a validated or legacy answer.
The existing event vocabulary is unchanged.

### Card views

A successful `tool_result` may declare `card` — the tool's own name for the view its payload belongs
in, so the client routes on a declared view rather than on tool names. Thirteen kinds; **17 of the 28
tools declare one** and the rest get `generic` by absence.

| `card` | What it renders | Tools |
|---|---|---|
| `kpis` | one KPI decomposed into the groups that add up to it | `kpi_breakdown` |
| `recalc` | a measured before/after from a real recalculation | `evaluate_change`, `sweep_changes` |
| `options` | certified components the workbook offers for one lever | `list_component_options` |
| `graph` | which KPIs a cell reaches, and how far its forward cone spreads | `trace_impact` |
| `text` | one long recovered string, paged | `read_result` |
| `compliance` | criteria, limits and pass/fail against a **named** standard | `check_compliance` |
| `plan` | an ordered set of proposed changes, not yet measured | `change_plan` |
| `cells` | workbook cells a search or walk returned, with what was scanned and cut | `search_nodes`, `trace_cell`, `get_node_neighbors`, `find_cells`, `locate_concept` |
| `passages` | corpus passages with source, licence and grounding | `search_knowledge` |
| `findings` | defects in the **file**, each with a severity and a fix | `audit_file` |
| `run` | long work that has started: what it measures, how far it got | `search_design` |
| `submission` | requirement by requirement, whether the workbook carries the **evidence** a certifier will ask for — never whether its numbers meet the limits | `review_certification_submission` |
| `generic` | no declared view — render the payload plainly | the remaining eleven |

`generic` is a **debugging aid, not a card**: the client renders the payload as pretty-printed JSON,
clipped at 2,000 characters — and says so, with the shown and total lengths. It did not use to say
so, and `cert_review.review_submission` had begun ordering its own return dict around that silent
cut; the tool it belongs to now declares `submission`.

### Evidence refs, lanes and the ledger

Every citable fact is an `EvidenceRef` (`ai-svc/app/evidence.py`). `ref_id` is content-derived — a
kind initial plus a truncated sha1 over `kind|lane|coordinate|document|section|dataset|record_id|
method|label` — so identical facts dedupe; `value` is deliberately **not** in that seed, which is why
citation checking compares the value as well as the id. Fields: `kind`, `lane`, `label`, `value`,
`unit`, `ref_id`, plus per-kind `coordinate`, `sheet`, `formula`, `named_range` (cell); `document`,
`section`, `score`, `text` (passage); `dataset`, `record_id` (record); `page`, `confirmed`
(document); `method`, `inputs` (computed). Empty values are omitted. Kinds are `cell`, `passage`,
`record`, `computed`, `document`; lanes are `file_graph`, `exact_recalc`, `derived` (Brain A — the
file), `corpus`, `reference_data` (Brain B — the standard) and `supplied_doc`. A `computed` ref must
name its `inputs` and `method`, and one whose inputs do not resolve is rejected rather than shown.

On the terminal `done` event, `ledger` is the whole turn's refs, so the client can resolve any
cited `ref_id` without another round trip; `lanes` counts refs per lane; `disclaimer` is set by the
loop, not the model, whenever the answer rests on the workbook; `header` records what the turn was
*run with* (loop and answering model, reasoning effort, the tool names offered and their anchor
hash, the round ceiling, the deadline, `turn_id`); and `review` (`"plan"`) means the turn stopped
**awaiting the reader's decision** rather than concluding.

`usage` is the turn's account of itself. Cost: `prompt`, `completion`, `cached`. Integrity:
`unresolved_citations`, `citation_value_mismatches`, `citation_value_mismatch_details` (up to 8
`{figure, ref, value, label}` pairs), `computed_input_refusals` and
`computed_input_refusal_details` (up to 8 `{tool, ref, missing[, unconfirmed][, background]}` rows —
refs the loop declined to admit because a derived number named inputs nothing could open; the tool
name is there because that is what you open to investigate, and no `label`, which is workbook
content. `background: true` marks a refusal that happened to a result landing after its own turn:
it is reported by the turn that **collected** that result, the same attribution `landed_results`
uses, so the turn carrying the row is not the turn the refusal occurred in),
`tool_failures`, `refused_calls`, `malformed_tool_args`.
Behaviour: `answer_source` (`model`, `model+ledger_close`, `recovery`, `ledger_fallback`,
`integrity_fallback`, `knowledge_confirmation`, `none`),
`rounds_used`, `tool_calls`, `burned_rounds`, `deadline_hit`, `turn_cut`, `pending_calls`,
`background_tasks`, `landed_results`, `intention_nudged`, `dead_ends_known`, `dead_ends_learned`;
Non-model sources identify controlled closure or recovery, not necessarily a failure:
`knowledge_confirmation` explains a pending save without claiming it has completed.

**Citations.** The model cites by writing a bare bracket holding a ref id and nothing else —
`[a1b2c3d4e5f]`, matching `\[[a-z][0-9a-f]{8,15}\]`. `brain.py`'s `_CitationScrub` resolves every
bracket against the ledger *as it streams*, holding an open bracket back until it closes so a
citation split across two chunks still resolves. An id the ledger cannot resolve becomes a visible
**`[?]`** and is counted into `unresolved_citations` — never silently dropped, never passed through
as a dead id; a *wrapped* bracket (`[ref …]`, `[id / value at …]`) holding any unresolvable id
becomes `[?]` whole, because a bracket carrying a fabrication cannot be trusted in part. Brackets
that are not citation-shaped pass through untouched, and refs established in earlier turns of the
same conversation resolve identically and are announced as they are accepted.

## 5. `GET /ops/turns`

Owner-scoped by design — an `INNER JOIN` from `messages` to `conversations`, so a message whose
conversation row is gone has no owner and never reads as yours. An operator in `PLATFORM_ADMIN_OWNERS`
gets the platform-wide view; `scope` (`owner`\|`platform`) and `owner` say which was served, and
`limit` is clamped to [1, 500]. Response: `returned`, `scope`, `owner`, `all_time`
(`turns_with_tokens`, `total_tokens`), `integrity_totals_in_window`, `note`, `composition_not_cost`,
`turns[]`, and `context_meter_in_window` when any turn in the window carries the meter.
`integrity_totals_in_window` aggregates `citation_value_mismatches`, `unresolved_citations`,
`computed_input_refusals`, `boundary_computed_input_gaps`, `tool_failures`, `refused_calls`, `unaffordable_calls`,
`deadline_hit`, `malformed_tool_args`. The two computed-input counters are **not** duplicates and
neither can replace the other: `computed_input_refusals` counts refs the loop **declined to admit**
at publication, cited or not, which is the enforcement acting; `boundary_computed_input_gaps` is the
storage-boundary second opinion over refs the answer actually **cited** in the stored ledger. After
enforcement a refused ref never reaches `ledger_json`, so the boundary counter is structurally blind
to exactly the events the first one records — which is why the loop reports its own rather than
writing into a dimension it just blinded. Each
`turns[]` entry carries `message_id`, `conversation_id`, `created_at`, `total_tokens`, every `usage`
key from §4, the boundary re-check keys (prefixed `boundary_`, a deliberate second opinion on the
loop's own counters), and — absent rather than zero when there is nothing to report — `header_json`
and `tool_ms` (`{tool_name: milliseconds}`).

`pressure_tokens` and `projected_tokens` are **composition, not cost**: they describe what the
context window was made of and nothing was billed for them. Only `prompt`/`completion`/`cached` and
`total_tokens` feed `all_time`; the response says so in `composition_not_cost`.

## 6. MCP server

`ai-svc/app/mcp_server.py` is a dependency-free JSON-RPC 2.0 server, protocol version `2025-11-25`,
server name `phcopilot`, running over stdio (`python -m app.mcp_server`) and over HTTP through the two
routes above. `POST /mcp/message` takes `{"jsonrpc":"2.0","id":…,"method":…,"params":{…}}` and answers
`{"jsonrpc":"2.0","id":…,"result":{…}}` or `{…,"error":{"code":…,"message":…}}`. Methods: `initialize`,
`tools/list`, `tools/call`, `resources/list`, `resources/read`, `ping`; an unknown method is `-32601`
and an unknown resource URI `-32602`. `tools/list` translates the canonical catalogue — all 28 tools —
into MCP shape (`name`, `description`, `inputSchema`, `annotations.readOnlyHint`). `resources/list`
exposes the Body E datasets under `body_e://` URIs: `body_e://components/count`, `body_e://buildings/count`,
`body_e://climate/count`, `body_e://manufacturers/count`, and one `body_e://components/category/{type}` per
category. `tools/call` dispatches with an **empty context**, so no owner and no workbook reach the
executor and tools needing either refuse constructively rather than reading under a shared identity; the
dispatch runs off the event loop, because a tool call can take a minute and there is one worker.

## 7. Error shapes

| Status | When |
|---|---|
| 400 | malformed id, a `Host` this deployment is not reached at, an unknown job name, a GET that would spend a backup |
| 401 | no authenticated identity (`OwnerGate`), or a missing/invalid `X-API-Key` |
| 403 | non-admin on `/ops/backup*` or `/telemetry/errors`; also when `PLATFORM_ADMIN_OWNERS` is empty |
| 404 | not yours, or not there — deliberately indistinguishable |
| 409 | a duplicate job, or a cancel on a running or finished job |
| 413 / 415 | upload over 10 MiB or a chunk over 5 MiB / unsupported file extension |
| 422 | request validation, or a constructive refusal from the artefact writer |
| 429 | rate limit exceeded |
| 500 | the identity precondition is broken (the loopback assertion) |
| 503 | `/ready` with a blocking degradation; a job the runner cannot accept |

On a stream, a failure that ends the turn arrives as an `error` event (`message`, optional
`guidance`) rather than as a status code — the headers were sent long before. A failure of one
*tool* is a `tool_result` with `ok: false`, and the turn continues.

## 8. Examples

```bash
# upload a workbook
curl -sS -X POST http://127.0.0.1:8011/files/upload -F "file=@/path/to/Project.xlsx"
# {"file_id":"3f2a…","preview":{…},"phpp_graph_status":"building","project_id":"…"}

# readiness
curl -sS -i http://127.0.0.1:8011/ready
# HTTP/1.1 200 OK
# {"ready":true,"blocking":[],"degradations":[]}

# ask, reading the stream unbuffered
curl -sS -N -X POST http://127.0.0.1:8011/ask \
  -H 'Content-Type: application/json' \
  -d '{"message":"Why is the heating demand what it is?","file_id":"3f2a…"}'
# {"type":"status","stage":"reading","detail":""}
# {"type":"tool_call","id":"c1","name":"read_file","args":{…},"round":0}
# {"type":"tool_result","id":"c1","name":"read_file","ok":true,"data":{…}}
# {"type":"evidence","refs":[{"ref_id":"c9f3a1b2c7d","kind":"cell","lane":"file_graph",…}]}
# {"type":"text","text":"The heating demand is 80.99 kWh/(m²a) [c9f3a1b2c7d] …"}
# {"type":"done","ledger":[…],"lanes":{"file_graph":4},"usage":{…}}
```

Related: [architecture.md](architecture.md) · [backend.md](backend.md) ·
[ai-agent.md](ai-agent.md) · [frontend.md](frontend.md) · [deployment.md](deployment.md)
