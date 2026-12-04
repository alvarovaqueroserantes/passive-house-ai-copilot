# Architecture

Passive House Copilot is an answers platform built on top of the **Passive House Planning Package (PHPP)** — the
Excel workbook that is the industry standard for Passive House energy modelling and certification.
A user uploads their own workbook and asks questions in natural language. The platform answers with
numbers computed from that workbook and with cited passages from a Passive House knowledge corpus.

This document is the system overview: the two live grounding sources, the cognitive stores and
control plane, the path a request takes, the runtime topology and the invariants across them. Each
component has its own document — see [Where to go next](#8-where-to-go-next).

---

## 1. What the product is

The domain problem is that a PHPP workbook is the authority on a building's energy performance, and
it is also unreadable. It spans dozens of sheets and hundreds of thousands of formula cells; the
questions an engineer actually has — *why is my heating demand what it is, what would fix it, does
this pass* — require tracing arithmetic across sheets and cross-referencing the certification
criteria. Passive House Copilot answers those questions directly, and every figure in an answer is traceable to
the cell, recalculation or corpus passage that produced it.

Answers are produced by a single agent loop (`ai-svc/app/brain.py`) over a catalogue of
deterministic tools (`ai-svc/app/toolkit.py`, `ai-svc/app/tool_specs/`). The model orchestrates; it
never computes. Each tool returns a payload plus **typed evidence** (`ai-svc/app/evidence.py`), and
the answer may cite only a `ref_id` that is already on the stream. The model never sees the workbook
itself — only payloads that a tool derived from it.

Asking with **no workbook attached is a supported first-class mode**, not a degraded one: the
knowledge brain answers on its own from the Body E corpus and the reference datasets, and
`ai-svc/app/main.py`'s `AskRequest` treats an absent `file_id` as a valid request. Beyond answers,
the platform also produces objects — a card view per tool result, an exported answer with its
evidence ledger, and the customer's own workbook written back with the changes applied
(`ai-svc/app/workbook_writer.py`, `ai-svc/app/artefact.py`).

---

## 2. Four brains, two live grounding sources

The target design has four brains. Brain A and Brain B ground the default answer path. Brain C and
Brain D have stores and guarded ingestion; PR #169 adds a feature-gated Brain C lane for explicitly
recorded project history, but that lane is disabled by default and does not make general temporal
facts citable. Brain D still does not supply a live answer source. This is a material capability
boundary, not a naming difference: a limit printed by a file tool is never a source *for* that
limit, and only the corpus can cite the standard.

Every evidence ref declares a **lane**. The lane union is defined once in
`ai-svc/app/evidence.py` and mapped to a brain once in `web/src/lib/lanes.ts` (`LANE_BRAIN`, a
`Record<Lane, Brain>`, so a new lane without a brain is a compile error).

| Brain | Lane or state | What it is today |
|---|---|---|
| **A — the file** | `file_graph` | the uploaded workbook's compiled formula DAG and its cached values |
| **A — the file** | `exact_recalc` | a value read back from a LibreOffice recalculation of the workbook |
| **A — the file** | `derived` | a value this platform computed, naming the refs it computed it from |
| **B — the standard** | `corpus` | a chunk of the Passive House knowledge corpus |
| **B — the standard** | `reference_data` | a row of the structured Body E datasets (components, buildings, climates) |
| **C — temporal context** | candidate temporal facts and project episodes | persisted and checked in `ai-svc/app/cognition/temporal.py`; PR #169 adds a feature-gated `project_context` lane for explicitly recorded project history, disabled by default. General temporal retrieval operators remain blocked |
| **D — experience** | candidate trajectories and skills | extracted into `ai-svc/app/cognition/experience.py`; production has no evaluation/promotion caller and retrieval admits only approved rows, so it does not supply an answer |
| neither | `supplied_doc` | a quote from a document the user supplied — the untrusted kind; no stream emits one today |

Evidence kinds (`cell`, `passage`, `record`, `computed`, `document`) are orthogonal to lanes.
`computed` is the only kind that does not point at something pre-existing, so it must name its
`inputs` and its `method`; a `computed` ref with no inputs, or with an input `ref_id` that resolves
to nothing, is rejected rather than shown.

The typed planner, logical solver, six specialist agents, supervisor, research missions, causal
contracts and offline optimization lab are implemented under `ai-svc/app/cognition/`. Their use is
bounded by the task graph and the existing agent loop. The context assembler runs in **shadow after
a turn closes**; its proposed context is not injected into answers. `ai-svc/app/decision_models/`
implements the System 0/1 decision contract. Jev has four shadow call sites: `turn.route`,
`experience.deep_reflection`, `evidence.semantic_support` and `supervisor.intervention`. Each is
gated by the feature flag, provider availability and sampling, and each discards Jev's result. The
`tool.risk_class` policy is declared but has no provider-shadow call site. No Jev decision chooses a
route, evidence ref or tool for a live answer. The flag defaults off; the deployed `dev` flag and
key are not observable from the public health probe. See [HANDOFF.md](HANDOFF.md) for the measured
provider probe and the remaining labelled-cohort gates.

### Target comparison (design corpus `DOC 15` and `DOC 18`)

| Target component | Integrated-code status | What still prevents the full target |
|---|---|---|
| Exact Brain A, authoritative Brain B, typed Evidence Ledger | Serving answers | Real-workbook, retrieval and live-answer gates remain environment-specific |
| PIKE-style planner, KAG-style solver, task graph and specialist registry | Implemented with post-turn shadow and typed assignments | The planner does not replace the live agent loop for every turn |
| Brain C temporal context | Candidate facts, episodes and provenance are stored | A feature-gated `project_context` evidence lane exists for explicit records; it is off by default. General temporal retrieval and the remaining operators are not serving |
| Brain D experience and skills | Candidate extraction and store exist | Evaluation, human promotion and approved retrieval are not wired in production |
| Context assembly and semantic verification | Shadow assembly and bounded unsupported-claim metrics exist | No context injection or inline semantic veto without measured traffic and regression gates |
| System One Jev | Pinned adapter and four discard-only shadow call sites exist | The flag defaults off; no labelled active-control cohort or approved threshold |
| Offline optimization and causal analysis | Versioned lab, policy bundle and causal contracts exist | No deployed bundle baseline, human promotion, longitudinal causal mart or physical scale-out |

These are implementation states, not model-quality scores. A passing unit suite proves the
contracts are executable; the open ledger rows require real workbooks, traffic and labels before
they establish an improvement in the answers users receive.

---

## 3. Request lifecycle

```mermaid
flowchart TB
  USER["Engineer / browser"] --> CADDY["Caddy: TLS and routing"]
  GOOGLE["Google OIDC"] <--> OAUTHWEB["oauth2-proxy: web"]
  GOOGLE <--> OAUTHAPI["oauth2-proxy: API identity header"]
  CADDY -->|"web and sign-in"| OAUTHWEB --> WEB["Next.js frontend"]
  CADDY -->|"/api/*"| OAUTHAPI --> API["FastAPI + OwnerGate"]
  CADDY -->|"/api/health and /api/ready bypass login"| API
  WEB <-->|"API calls and NDJSON via Caddy /api proxy"| API

  API -->|"POST /ask"| LOOP["Current agent loop: brain.py"]
  API -->|"POST /ask/jobs"| JOBS["Durable job runner"] --> LOOP
  LOOP <-->|"generation"| LLM["DeepSeek API"]
  LOOP --> TOOLS["Typed tool catalogue"]
  TOOLS --> A["Brain A: uploaded PHPP workbook"]
  TOOLS --> B["Brain B: corpus and reference data"]
  TOOLS -. "feature flag on" .-> PLAN["Deterministic planner / solver / runner"]
  PLAN -. "existing toolkit dispatch, if enabled" .-> TOOLS
  TOOLS -. "typed query; flag off by default" .-> RDF["Scoped RDF semantic graph"]
  C -. "explicit recorded project facts" .-> RDF
  RDF -.-> SQLITE
  RDF -. "project_context records only" .-> LEDGER
  A --> LEDGER["Typed Evidence Ledger"]
  B --> LEDGER
  LEDGER --> LOOP --> STREAM["NDJSON: answer, evidence and cards"] --> WEB
  API --> PHYS["ISO 52016-1 engine\nseparate REST routes; no agent tool"]

  A --> FILES[("Owner-scoped uploads and graph cache")]
  A --> LO["LibreOffice recalculates a workbook copy"]
  B --> CORPUS[("Local Qdrant hybrid corpus\ndense + BM25")]
  B --> Body E[("Structured Body E rows\ncomponents, buildings, climates")]
  API --> SQLITE[("SQLite\nturns, jobs, cognition and registries")]
  JOBS --> SQLITE
  LOOP --> SQLITE
  SQLITE --> BACKUP["Locally verified snapshots"] -->|"optional off-site push"| OFFSITE["Off-site backup target\nnot configured on dev"]
  API --> OBS["Health, status and OpenTelemetry"]

  LOOP -. "after answer is persisted" .-> TASK["Turn task graph; planner and solver shadow"]
  TASK -.-> CTX["Context assembly shadow\nnot injected into answer"]
  TASK -.-> CLAIMS["Claim support checks\nrecorded after answer"]
  TASK -.-> C["Brain C: temporal facts and episodes\nproject_context lane is feature-gated"]
  TASK -.-> CONS["Guarded consolidation"] -.-> D["Brain D: candidate experiences\napproval/evaluation not serving"]
  RESEARCH["Research and design-search workers"] -.-> SUP["Rule supervision"]
  TASK -.-> S1["Jev decision shadows\n4 discard-only call sites"]
  SUP -.-> S1
  S1 -. "flag + key + sampling" .-> JEV["TypeSafe Jev"]
  S1 -. "comparison only" .-> SHADOW[("Shadow observations in SQLite")]
  SHADOW -. "labelled evaluation and explicit promotion" .-> LAB["Offline evaluation / policy bundles"]
```

Solid arrows are the serving path. Dotted arrows record or evaluate work after the answer, or show
an explicitly gated path. At the default configuration, `PLATFORM_SEMANTIC_GRAPH_ENABLED=false`, so the
planner, solver, runner and RDF query tools are absent from the serving catalogue. If enabled, the
RDF path can return only owner/project-scoped, explicitly recorded Brain C `project_context` refs;
it does not turn arbitrary temporal facts or relations into evidence. Brain D and context assembly
remain non-serving, and Jev remains a discard-only shadow. The `tool.risk_class` Jev policy has no
call site. The ISO engine is reachable through separate API routes, not through the agent's tools.
The source snapshot described below is `dev` SHA `849e991c2190758ca59914e6e6b63645ff79e090`;
runtime observations distinguish deployed state from what the code merely supports.

1. **Upload.** `POST /files/upload` validates the filename as a name and not a path, checks the
   extension and size, scans `.xls`/`.xlsm` for macros and redacts PII from extracted text. Bytes
   are stored content-addressed: `blobs/{sha256}` is the storage of record and the visible
   `{file_id}_{filename}` path is a hard link to it (`ai-svc/app/uploads_store.py`).
2. **Registry and project.** The upload is recorded in the `uploads` registry under the caller's
   owner, and joined to a **PHPP project** — identified by a fingerprint over its members' content
   hashes, with `UNIQUE(owner, fingerprint)` enforced by the database, so re-attaching a workbook
   that already has a project joins it rather than creating a second
   (`ai-svc/app/phpp_projects.py`).
3. **Graph compile.** Compiling a workbook into a formula-dependency DAG is expensive, so it runs as
   a background job on the `workbook` lane — one FIFO worker, gated on the single session slot
   (`ai-svc/app/jobs_runner.py`; job names in `ai-svc/app/job_types.py`, `POST /jobs`). The client polls
   `GET /files/graph-status`. The compiled graph is cached on disk under `data/phpp_graphs/` and held
   in a small content-keyed LRU of live sessions (`ai-svc/app/phpp_brain.py`).
4. **Ask.** `POST /ask` resolves the conversation (creating one if needed), then resolves grounding
   in the order `file_ids` > `file_id` > the conversation's project. Both the thread and the workbook
   are owner-scoped: someone else's thread is not resumed and someone else's workbook is a 404.
5. **The agent loop.** `ai-svc/app/brain.py` runs bounded rounds against the LLM. Each round the
   model may call tools; results are executed in `ai-svc/app/toolkit.py`, their payloads rendered for
   the model by the tool's own `ToolSpec` (`ai-svc/app/tool_spec.py`) rather than by a generic byte
   counter, and their evidence appended to the ledger.
6. **The tools.** File tools read the compiled graph or write levers into a **copy** of the workbook
   and have LibreOffice recalculate it (`ai-svc/app/phpp_graph_eval.py`,
   `ai-svc/phpp-graph/phpp/recalc.py`). Knowledge tools retrieve from the hybrid Qdrant index
   (`ai-svc/app/rag.py`) or read dataset rows (`ai-svc/app/data.py`).
7. **The stream.** The loop emits **eight** NDJSON event types and no ninth — `status`, `reasoning`,
   `text`, `tool_call`, `tool_result`, `evidence`, `error`, `done` (`ai-svc/app/events.py`, mirrored
   by hand in `web/src/lib/types.ts`). A successful `tool_result` may declare a `card` — one of
   twelve view kinds, `generic` being the fallback — so the client routes on a declared view rather
   than on tool names. `done` carries the whole turn's ledger, so the client can resolve any cited
   `ref_id` without another round trip.
8. **Render.** `web/src/components/Conversation.tsx` consumes the stream: prose through
   `AnswerText`, citations parsed and resolved against the ledger (`citation-parse.tsx`,
   `CitationChip.tsx`), tool payloads into cards (`ToolResultView.tsx`), lanes summarised
   (`LaneSummary.tsx`, `EvidenceTable.tsx`).
9. **Persist.** The turn — messages, ledger, per-turn usage and integrity record — is written to
   SQLite in the same `finally` that releases the session lease, so a client disconnect still records
   the turn. A turn that never reaches `done` keeps no verified ledger, by design.
10. **Observe after the turn.** `ai-svc/app/async_turns.py` records the task-graph comparison and
    closes the task root. `ai-svc/app/cognition/turn_tasks.py` runs the optional Jev shadow,
    context-assembly shadow and due consolidation. These observations cannot rewrite the emitted
    answer or mint an EvidenceRef for it.

---

## 4. Runtime topology

**Locally**, two processes: `web/` (Next.js, `127.0.0.1:3001`) talks to `ai-svc/` (FastAPI/uvicorn,
`127.0.0.1:8011`); `scripts/dev-local.sh` brings both up. `infra/docker-compose.local-services.yml` provides
optional Postgres and Redis — neither is required, the default store being SQLite and the default
cache in-process.

**In production**, Caddy is the only listener on 80/443; it proxies the frontend through one
oauth2-proxy instance and `/api/*` through a second, to the backend container on a private network
with no published ports. `/api/health` and `/api/ready` bypass login so a probe does not have to
traverse the proxy that stamps identity. Images, env and pipeline: [deployment.md](deployment.md).

### Historical candidate snapshot and promotion gate (2026-09-28)

At that checkpoint, the candidate application revision was `4de26f79ef11d7778edb30817530ec595519f330`, proposed by
PR #170 into `main` at
`33155a4e90c81a6c236b7accc4883b1cd93e1a05`. The PR is open for review; production remains on the
older main revision and was not deployed during this review.

| Check | Result for the candidate | What it establishes |
|---|---|---|
| PR CI | **Passed**; run 36352667559 | On `4de26f7`: backend **7,393 passed, 38 skipped, 0 failed**; frontend, Rust, images, advisories and secret scan pass. |
| Dev deploy | **Passed**; run 36352663427 | The isolated dev stack runs this candidate; strict TLS posture and public health checks passed. |
| TLS follow-up | Exact SHA `4de26f7` | **58/58 focused deploy-guard tests passed**; certificate validation is enabled in the public posture script. |
| Canonical workbook gate | Exact SHA `56ad069`, immediately preceding application revision: **7,748 passed, 14 skipped, 0 failed** in five phases | Real PHPP mount required; JUnit is under the ignored `ai-svc/phpp-graph/build/gate-reports/`. The offline phase emitted 215 non-failing warnings. |
| Retrieval | CPU reranker used: **88/109 recall@6 = 0.81** (95% CI 0.72–0.87), MRR **0.645** | Regression checks found no rank changes vs. the frozen reranked baseline. One known Dutch corpus gap was excluded. |
| Dev public health | After deployment of `4de26f7`, `/api/ready` and `/api/health` return HTTP 200; `ready: true`, `blocking: []` | Process readiness only. Dev health reports `reranker_unavailable` and `backup_offsite_unconfigured`; workbook session count is zero. |
| Dev OAuth | Google returns `redirect_uri_mismatch` for `https://dev.169.58.239.246.sslip.io/oauth2/callback` | Authenticated acceptance cannot run until the callback is registered or a dev OAuth client is configured. |
| Production baseline | Existing `main` at `33155a4`: health 200 without degradations; Google login reaches sign-in | It does not validate the candidate on production. No production deploy was done. |
| Jev live adapter | **3 passed**, ten calls, pinned `jev-1.13.0`, n=8, agreement **0.75**, unavailable **0**, mean confidence **0.72**, p95 **372.754 ms**, two disagreements | The key was process-only as `TYPESAFE_API_KEY`; the probe proves provider reachability, not accuracy, hosted key configuration or active routing. Shadow remains off. |
| Backup recovery | Production health has no backup degradation; a synthetic local SQLite drill passed | No real off-site restore drill has been completed. |

Dev's Compose profile disables reranking under its **2,560 MiB** backend limit and has no off-site
backup destination. The separate first-stage-only comparison scored **75/109 (0.6881) recall@6**,
MRR **0.5102**, losing 18 answers and demoting 24 against the reranked profile. Production currently
reports no reranker/backup degradation, but a real restore drill and candidate authenticated flow are
still open. The registered `TYPESAFE_API_KEY` environment name is required by the TypeSafe SDK; the
provided label `TYPESAFE_AI_API_KEY` is not an alias. No credential was persisted, and Jev shadow,
semantic-graph activation, Brain C context injection and Brain D remain off or outside the serving
answer path.

**Promotion recommendation: hold full release sign-off** until dev OAuth is corrected and an authenticated
upload → cited workbook answer → recalculation/export run succeeds on this candidate. Complete the
real off-site restore drill before claiming disaster recovery. The service still admits one compiled
workbook session at a time, so production capacity is serialized until measured.

### Historical promotion snapshot — dev `849e991` (2026-09-27)

The observations below belong to fetched `dev` base `849e991c2190758ca59914e6e6b63645ff79e090`;
they are retained as history and do not describe the current candidate.

| Check | Result on `dev` at `849e991` | What it establishes |
|---|---|---|
| PR #169 required CI | **Passed**; run 36305155635 | Six required checks passed for the semantic graph change |
| Push CI on `849e991` | **Passed**; run 36305607719 | Backend fast suite, image builds, frontend, dependency report and secret scan all succeeded |
| Build and deploy to dev | **Succeeded**; deploy run 36305607746 | The dev host was updated and the post-deploy posture checks passed |
| Public `/api/ready` and `/api/health` | HTTP 200; `ready: true`, no blocking checks; health `ok` with `reranker_unavailable` and `backup_offsite_unconfigured` | Process readiness only; it does not prove an answer, workbook recalculation, provider key, restore or loaded-session capacity |
| Hosted retrieval gate | **In progress at last check**; run 36305607731 | No final score is available yet |
| Focused real-workbook checks | **5 passed in 8:13** on the review worktree based on `849e991` | Targeted protection and plan contracts pass; this is not the complete licensed-workbook gate |
| Shared-dev browser sign-in | Google responds `Error 400: redirect_uri_mismatch` for `https://dev.169.58.239.246.sslip.io/oauth2/callback` | Authenticated acceptance is blocked until the Google OAuth client allows this callback |
| Isolated local browser E2E | **6 checks passed**: Conversation surface, real workbook briefing, chunked upload, cell inspector, graph DAG and inspector accessibility. Separately, cold server compilation of the 9.73 MB PHPP produced 589,838 graph nodes in 226.44 s; the browser test can use the warm-cache path. | The disposable profile disables required owner auth and reranking and had no LLM provider key. It does not validate OAuth, live answers, answer-driven recalculation or export. |
| Workbook sessions | `workbook_measurements.count` is **0** during the probe | No live memory or latency measurement for an open workbook |
| Cognitive evidence | The [HANDOFF ledger](HANDOFF.md) has **30 open verification rows** | Real-turn, traffic, labelled-cohort and host measurements remain distinct from passing unit contracts |
| Licensed-workbook full gate | The fail-fast local serial phase and three additional real-workbook safety/plan tests passed after the lazy per-sheet index change | The offline parallel phase and combined gate remain pending; this is not an exact-head `dev` result. The canonical command saves JUnit failure details and captured logs in the ignored build directory. See [HANDOFF.md](HANDOFF.md) and [development.md](development.md). |
| Local CUDA retrieval | Full GPU gate: **9 passed**, 109 scored questions, recall@6 **0.8073**, MRR **0.64465**, no rank changes vs frozen reranked reference; encoder and reranker used CUDA | Confirms the local retrieval lane. It does not accelerate workbook recalculation or establish dev-host GPU support |
| Dev-equivalent first-stage-only retrieval | **75/109 (0.6881)** recall@6, MRR **0.5102** in 59 s. Aggregate floors just pass; per-question/per-category checks against the reranked baseline fail (5 fixed, 18 lost, 24 demoted; 7 categories lose answers). | The same 109-query corpus under dev's disabled-reranker setting. These two comparisons are cross-profile checks, not a default CI regression; the mode remains materially weaker with little margin. Do not replace the reranked baseline with this run. |
| Backup and restore | Synthetic local SQLite restore drill passed integrity and row-count checks; dev has no off-site target | Does not validate actual user data, uploads, off-site copying or production recovery |

The dev Compose profile sets a **2,560 MiB** backend limit and disables the reranker. The hosted
retrieval score therefore measures the reranked code/index configuration, not the first-stage-only
configuration currently reported by the dev host. Its
snapshot process writes to the same disk and has no off-site destination. Both are explicit dev
configuration limits; before production, validate the intended production memory profile with one
real compiled workbook and confirm that the off-site destination and a restore drill work there.

**Promotion recommendation: hold production sign-off.** The build, fast CI and dev deployment pass;
the hosted retrieval run was cancelled without a result, and the local CUDA lane passed. After a
lazy per-sheet protection-index fix, the focused change-plan guard, affected fast modules, real
protection safety checks and full serial phase pass; the offline parallel phase and combined gate
still need to complete with fail-fast enabled. The dev browser
sign-in currently fails at Google OAuth with `redirect_uri_mismatch`, so run an
authenticated acceptance flow covering workbook upload, ask, evidence, recalculation and export
after correcting that host configuration. Measure memory and queue behaviour with one loaded
workbook, and verify a real off-site backup and restore. Dev health reports reranker unavailable and
off-site backups unconfigured, so production needs an explicit reranker decision with matching
live-path quality evidence and a tested off-site restore.
The current service intentionally runs one backend worker and admits one compiled workbook session
at a time, so production capacity must be accepted at that serialized level or measured before any
scaling claim. Keep Jev in shadow with its default-off flag until the labelled comparison gates in
[HANDOFF.md](HANDOFF.md) pass. Brain C/D and the physics engine's separate API routes are present,
but their live scope differs: the Brain C `project_context` lane is gated off by default and limited
to explicitly recorded owner/project facts; Brain D remains outside the serving answer path. Do not
count the disabled lane as a current production capability.

---

## 5. Repository map

| Path | What it is | Status |
|---|---|---|
| `web/` | Next.js client — one page, four surfaces (Conversation, Briefing, Graph, Cell Inspector drawer) | **LIVE** |
| `ai-svc/app/` | FastAPI service: agent loop, tool surface, evidence ledger, workbook brain, RAG, identity, jobs | **LIVE** |
| `ai-svc/app/cognition/` | Task graph, planner/solver, Brain C/D stores, specialist agents, research, supervision and offline evaluation | **PARTLY SERVING** — post-turn shadows and candidate extraction run; C/D retrieval and context injection do not reach answers |
| `ai-svc/app/decision_models/` | System 0/1 policies, rule and Jev adapters, shadow records, calibration and promotion gates | **FLAG GATED** — Jev shadow needs a key and flag; `turn.route` has an `active_threshold` reader in `cognition/turn_tasks.py` only behind `PLATFORM_JEV_ROUTING`. No approved promotion is implied by that wiring |
| `ai-svc/app/harness/` | flag-gated tool extensions (graph tools, `propose_change`) and the patch/eval runner | **LIVE** (flag-gated) |
| `ai-svc/phpp-graph/` | the workbook compiler: extraction, formula parse/eval, compact DAG, LibreOffice recalc | **LIVE** (imported through `app/phpp_bridge.py`) — eleven modules of a parked multi-agent sub-app (`api.py`, `orchestrator.py`, `agents.py`, `optimizer.py`, `physics.py`, `reports.py`, `compliance.py`, `sessions.py`, `schema_gen.py`, `docs_gen.py`, its own `change_plan.py`) were deleted on 2026-09-08 (W4.14); the product imports only `recalc`, `analysis`, `graph_engine`, `extract`, `compact_graph`, `build`, `config` and `validate` |
| `ai-svc/app/engine.py`, `engine_hourly.py` | ISO 52016-1 monthly/hourly building-physics engine in Python | **LIVE but off the answer path** — reached by standalone REST routes (`/calculate`, `/report`, `/certification/generate-pack`, `/scan-errors`); no tool and no agent path reaches it, and the Next.js client does not call those routes |
| `ai-svc/tests/`, `ai-svc/phpp-graph/tests/` | the backend suites; `slow` marks real-workbook and LibreOffice tests | **LIVE** |
| `ai-svc/migrations/` | Alembic migration targeting the Postgres/PostGIS/pgvector schema | **PARKED** |
| `ai-svc/scripts/` | operational scripts (owner remap, CAS migration, restore drill, doc-reference gate) | **LIVE** |
| `data/knowledge/` | the runtime corpus: `chunks.jsonl` (5,998 chunks), portable `vectors.npz`, `manifest.json`, `retrieval_env.json`, `SOURCES.md` | **LIVE** (tracked, baked into the image) |
| `data/rag/` | corpus acquisition, chunking, indexing and the retrieval evaluation harness (`eval.py`, `gold/`) | **LIVE** (build-time) |
| `data/phpp_graphs/`, `data/backups/`, `data/arx.sqlite3` | compiled graph cache, backup snapshots, the application database | **LIVE** (runtime state) |
| `data/schema.sql` | Postgres/PostGIS target schema | **PARKED** |
| `ai-svc/data/` | runtime state inside the service: content-addressed `uploads/`, `graph_cache/` | **LIVE** |
| `data/junction_catalog.json` · `data/epd_database.json` | thermal-bridge junction catalogue (read by `app/junction_catalog.py`) · EPD material data | **LIVE** · **PARKED** (no code reference) |
| `body_e_extracted_data/` | the structured Body E datasets: 1,441 certified components, 6,388 certified buildings, 1,009 climate datasets | **LIVE** (Brain B, loaded by `app/data.py`) |
| `infra/` | Caddyfile, prod/dev/gate compose files, both Dockerfiles, posture checks, backup push | **LIVE** |
| `.github/workflows/` | `ci.yml` (backend fast suite, frontend typecheck/build/unit, secret scan) and `deploy.yml` (build → GHCR → SSH deploy) | **LIVE** |
| `scripts/dev-local.sh` | brings both services up locally | **LIVE** |
| `testdata/` | licensed real PHPP workbooks for the `slow` tests | empty in a clean checkout (`*.xlsx` is gitignored) |
| `.claude/agents/` | agent charters used by the development tooling | development-time only, not runtime |
| `infra/docker-compose.local-services.yml` | optional local Postgres + Redis | optional — moved from the repository root 2026-09-08 (W4.14); the lock file ships no driver for either |
| `CLAUDE.md` | project operating doctrine for AI-assisted development | development-time only |

---

## 6. Technology stack

Backend versions are the pins in `ai-svc/requirements.lock.txt` (which is what the image installs);
`ai-svc/requirements.txt` carries floors. Frontend versions are the ranges in `web/package.json`.

| Layer | Technology | Version |
|---|---|---|
| Frontend framework | Next.js (App Router) | `^16.3.4` |
| UI | React / React DOM | `^19.2.0` |
| Styling | Tailwind CSS + PostCSS | `^4.0.0` |
| Graph / charts | `@xyflow/react`, `d3-sankey`, `d3-shape`, `dagre` | see `web/package.json` |
| Frontend tests | Vitest + Testing Library (unit), Playwright (smoke) | `^4.1.11` / `^1.49.0` |
| Node (image) | `node:22-slim` | 22 |
| Backend framework | FastAPI on uvicorn | `0.141.1` / `0.52.3` |
| Validation | Pydantic | `2.13.4` |
| Python (image) | `python:3.11-slim` | 3.11 |
| Application store | SQLite (stdlib `sqlite3`), `data/arx.sqlite3` | — |
| ORM / optional relational | SQLAlchemy + aiosqlite | `2.0.52` |
| Vector store | Qdrant, local on-disk, hybrid dense + BM25 | `qdrant-client 1.19.0` |
| Embeddings / rerank | fastembed — `BAAI/bge-small-en-v1.5` (384-d), `Qdrant/bm25`, `BAAI/bge-reranker-base` | `fastembed 0.8.0` |
| Workbook I/O | openpyxl (formulas + cached values), python-calamine (exact value read-back) | `3.1.5` / `0.8.2` |
| Formula graph | networkx, plus the columnar `compact_graph` store | `3.6.1` |
| Exact recalculation | LibreOffice Calc headless (`libreoffice-calc` in the backend image) | distro |
| LLM | DeepSeek (`deepseek-v4-pro` reasoning tier) over the OpenAI-compatible SDK | `openai 3.2.0` |
| Bounded decision provider | TypeSafe Jev through `typesafe-sdk`, version pinned in `PLATFORM_JEV_MODEL` | `typesafe-sdk 0.7.1`; disabled by default, shadow only |
| Numerics | scipy | `1.17.1` |
| Tracing | OpenTelemetry API + SDK | see lock file |

The encoder, reranker and library versions the published retrieval score belongs to are recorded in
`data/knowledge/retrieval_env.json`.

---

## 7. Key invariants

- **Numbers come from the engine, never from the model.** A KPI reaches the user only through a tool
  that copied the workbook, wrote the lever into the copy and had LibreOffice recalculate it
  (`evaluate_change`, `sweep_changes` → `ai-svc/app/phpp_graph_eval.py`). The gate is
  `verified_baseline`: the *unmodified* workbook is recalculated first and its KPIs compared against
  the values Excel itself last cached, within 0.5 % relative. If they disagree the status is
  `unverified`, no KPI is reported at all, and the mismatching rows are returned instead. If
  LibreOffice is unavailable the tool refuses rather than substituting an approximation.
- **Limits come from the workbook's own criteria cells or from the corpus.** `check_compliance`
  accepts `file`, `passive_house`, `enerphit`, `enerphit_component` and `body_e_low_energy_building`,
  and reads the criteria the workbook itself holds (`ai-svc/app/criteria_standards.py`, which carries
  no Body E figure as a Python literal, over the Verification sheet's per-standard limit columns and
  selector cells). The one Body E fallback constant lives in `ai-svc/app/toolkit.py` and fires only
  where the workbook states no limit for a KPI; such rows are labelled `limit_source: "body_e_constant"`
  and `limit_exactness: "not_from_workbook"` with no limit cell. A limit printed by a file tool is
  never a citation for that limit — only the corpus can cite the standard.
- **Every claim carries typed evidence.** `ai-svc/app/evidence.py` mints the ref, the ledger holds
  it, and the answer may cite only a `ref_id` already published on the stream. A `computed` ref must
  name its inputs and method.
- **An estimate is never presented as certified.** `toolkit.DISCLAIMER` — "Design-stage estimate from
  the uploaded workbook — not a Passive House certification." — rides the payloads, is mirrored in
  `web/src/components/conversation/replay.ts` and `web/src/lib/i18n.tsx`, and a wiring test asserts
  the two sides are equal and that the wording still says *estimate* and *not a … certification*.
- **The wire contract is frozen.** Eight NDJSON event types and four stages; adding a ninth breaks
  every consumer and the replay path. Optional fields are omitted rather than emitted as `null`.
- **The tool catalogue cannot drift.** `tool_schemas.TOOLS`, `toolkit.EXECUTORS` and
  `tool_spec.load_specs()` must agree. `ai-svc/tests/test_wave2_wiring.py` asserts all three as
  literals *and* as an identity, so a tool vanishing from both sides at once still fails. All three
  currently report **35** in the default configuration, measured by importing all three
  registries in the backend image on 2026-09-25. The six harness registrations remain
  behind `PLATFORM_HARNESS_GRAPH_TOOLS` and `PLATFORM_HARNESS_PROPOSE_CHANGE`, with their executor halves
  under the same flags so the surfaces cannot diverge.
- **Identity is a header, and it is required.** `ai-svc/app/identity.py` derives the caller from a
  proxy header (`PLATFORM_OWNER_HEADER`, `X-Forwarded-Email` in production); there is no login of the
  platform's own, and an unset header means single-owner mode, which is what a laptop is. `OwnerGate`
  in `ai-svc/app/main.py` is deny-by-default raw-ASGI middleware — added before CORS so CORS stays
  outermost — over every route except `/health` and `/ready`; an anonymous caller gets 401 when
  `PLATFORM_OWNER_REQUIRED` is on. Owner scoping is enforced structurally: `_uploaded_path` takes `owner`
  as a required positional argument, so a route that forgets it raises rather than leaking, and the
  unscoped variant is separately named with no request-path callers.
- **Single-writer and bounded resources.** Qdrant is single-writer, so the backend runs exactly one
  worker; `PLATFORM_RAG_VECTORS_PRIVATE_COPY` gives a second process a read-only copy of the index instead
  of a lock error. Compiled-graph sessions are capped by `PLATFORM_PHPP_MAX_SESSIONS`
  (`ai-svc/app/phpp_brain.py`; production runs 1, and a session is evicted before another is
  compiled), and concurrent LibreOffice recalculations by a bounded semaphore,
  `PLATFORM_RECALC_MAX_CONCURRENCY` (production 1). Each `soffice` run gets a throwaway user profile so
  the processes do not contend for one.
- **`NAME=` is not the same as omitting `NAME`**, and the defence against it is local rather than
  universal. `ai-svc/app/settings.py` routes its typed reads through one blankness rule that treats
  present-and-blank as absent, so the trap does not bite there. It still bites wherever a module
  reads `os.environ` directly, and in the deployment layer, where Compose and Caddy disagree about
  what an empty variable means. See [deployment.md](deployment.md).
- **No lost features.** A view, endpoint or tool that stops working is a gate failure, not a
  refactor.

---

## 8. Where to go next

| Document | What it covers |
|---|---|
| [README.md](README.md) | index and quick start |
| [frontend.md](frontend.md) | `web/` — surfaces, streaming client, cards, citations, i18n, web tests |
| [backend.md](backend.md) | `ai-svc/` — service layout, settings, persistence, jobs, identity, ops |
| [api.md](api.md) | HTTP surface: routes, request/response shapes, the NDJSON event contract |
| [ai-agent.md](ai-agent.md) | the agent loop, tool catalogue, tool specs, evidence ledger, plan mode |
| [rag.md](rag.md) | the knowledge corpus, ingestion, hybrid retrieval, reranking, the eval harness |
| [phpp-graph.md](phpp-graph.md) | workbook extraction, the formula DAG, levers, exact recalculation |
| [data.md](data.md) | the Body E datasets, the application database, content-addressed uploads, backups |
| [physics-engine.md](physics-engine.md) | the ISO 52016-1 engine |
| [deployment.md](deployment.md) | containers, Caddy, oauth2-proxy, CI/CD, the production runbook |
| [development.md](development.md) | local setup, test commands, quality gates, conventions |
