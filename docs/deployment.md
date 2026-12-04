# Deployment

Production topology, the CI and CD pipelines, and the operations runbook. For the test gates as a
developer runs them see [development.md](development.md); for what a backup snapshot contains see
[data.md](data.md). Everything below is defined by files in `infra/` and `.github/workflows/` — when
a command here and a file there disagree, the file wins.

## Historical operational status (2026-09-28)

This dated checkpoint is retained as evidence for its named revisions; it is not the current
release or host status. Verify the current remote SHA and its deployment run before using the
operations procedure below. It records the candidate application revision `4de26f79ef11d7778edb30817530ec595519f330` and PR
#170, which promotes `dev` into `main` at
`33155a4e90c81a6c236b7accc4883b1cd93e1a05`. The PR is open for review. The production host still
serves the older `main` revision; no production deploy or merge was performed during this review.

| Area | Exact evidence | Result and limit |
|---|---|---|
| PR CI | Run 36352667559, head `4de26f7` | Backend fast suite **7,393 passed, 38 skipped, 0 failed**; frontend, Rust, images, advisories and secret scan passed. |
| Dev deploy | Run 36352663427, head `4de26f7` | Both images built and pushed, the isolated dev stack deployed, and the strict TLS posture check passed. Production app containers were not deployed. |
| TLS follow-up | Exact head `4de26f7` | Focused deploy-guard suite **58/58 passed**; public posture probes against dev and production verified certificates without `curl -k`. |
| Licensed-workbook gate | Local Linux gate, exact SHA `56ad069` (the immediately preceding application revision); JUnit under `ai-svc/phpp-graph/build/gate-reports/` in the review checkout | Five phases: preflight **57 passed**; serial performance **10 passed, 1 skipped**; grouped **12 passed, 1 skipped**; offline **7,660 passed, 11 skipped**; retrieval **9 passed, 1 skipped**. Total **7,748 passed, 14 skipped, 0 failed**. The required licensed workbook mount was present. The offline phase emitted 215 non-failing warnings, chiefly workbook-format and dependency deprecations. |
| Retrieval | Same exact-head gate, CPU profile with reranker actually used | **88/109 recall@6 = 0.81** (95% CI **0.72–0.87**), MRR **0.645**; all retrieval regression checks passed. One known Dutch corpus-coverage miss was excluded from the scored denominator. This is not the dev profile, which intentionally disables reranking. |
| Development host | Read-only public probes after the `4de26f7` deployment at `https://dev.169.58.239.246.sslip.io` | `/api/ready` and `/api/health` returned 200; `ready: true`, `blocking: []`. Health reports `reranker_unavailable` and `backup_offsite_unconfigured`; readiness is process health, not release approval. |
| Production baseline | Read-only public probes against `https://169.58.239.246.sslip.io`; deployed `main` remains `33155a4` | Health returned 200 with no reported degradations. Google OAuth reached its sign-in page without a redirect mismatch. This is evidence about the existing production revision, not the candidate SHA. |
| Jev adapter | Live probe from a disposable checkout of `56ad069`; the supplied key was process-only under the SDK's required `TYPESAFE_API_KEY` name | **3 passed**; 10 provider calls, pinned model `jev-1.13.0`, `turn.route` n=8, agreement **0.75**, unavailable **0**, mean confidence **0.72**, p95 **372.754 ms**, two rule/provider disagreements. This proves the adapter can reach the provider, not that Jev is correct or enabled in the hosted app. |

The `4de26f7` dev deployment is reachable with a valid TLS certificate; the deployment posture check
and a public system-CA probe both validate it. The normal unauthenticated request to a protected dev
route still fails to complete login: following its redirect reaches Google's
`redirect_uri_mismatch` page for
`https://dev.169.58.239.246.sslip.io/oauth2/callback`. An authenticated upload → cited workbook answer
→ recalculation/export acceptance journey has therefore **not** run against this SHA. The existing
production host reaches Google's sign-in page, but no new-code production journey has been attempted.

The dev profile disables reranking under its 2,560 MiB memory limit and has no off-site backup target;
the current dev health reports both explicitly. Production's current health has neither degradation,
but the real off-site restore drill remains unverified (the local SQLite drill is synthetic). Do not
use the dev profile's retrieval score as the production reranked score.

The TypeSafe Python SDK and this repository both consume `TYPESAFE_API_KEY`; the user-provided label
`TYPESAFE_AI_API_KEY` is not an alias. The live test used the correct name only in its process and no
credential was written to tracked files, `.env`, or GitHub secrets. Jev shadow remains disabled by
default. Keep it disabled until a representative random sample—including agreements—is labelled;
two disagreements alone are not an accuracy estimate, and active decision control still requires the
larger `DOC 18 §11` evidence set. See [HANDOFF.md](HANDOFF.md) for the current gate ledger and next
steps.

**Promotion decision:** PR #170 is reviewable and its code/CI/workbook gates are green, but do not
merge it as a fully validated release yet. First fix the dev OAuth callback registration (or configure
a separate dev OAuth client), deploy the corrected setting, and complete the authenticated acceptance
journey on this candidate. Complete the real restore drill before claiming disaster recovery is
verified. The PR and branch remain unmerged; `main` and production were not changed.

The deployed application includes durable asynchronous agent turns. `POST /ask/jobs` records a
turn and returns a job id immediately; `GET /jobs/{id}` and `GET /jobs/{id}/output` expose persisted
progress and output; queued work can be cancelled and a running turn can receive a cooperative
cancel request. The regular `POST /ask` NDJSON stream remains available for interactive turns.

## Topology

One host. Caddy is the only process with published ports; everything else sits on the private Docker network, reachable only through it.

```
browser --:80/:443--> caddy      the only published ports; TLS, path routing
                        |
   /oauth2/*, /         +--> oauth2-proxy:4180 ------> frontend (Next.js :3001)
   /api/*               +--> oauth2-proxy-api:4181 --> backend  (FastAPI :8011)
                        |        injects X-Forwarded-Email
   /api/health,         +---------------------------->  backend (login bypassed,
   /api/ready                                            /api prefix stripped)
browser <--> Google OIDC, redirect https://${HOST}/oauth2/callback
backend volumes: app_data -> /srv/data   app_uploads -> /srv/ai-svc/data
```

Both oauth2-proxy instances run in **reverse-proxy mode** (not `forward_auth`), share one cookie
secret, and each protects exactly one upstream, so a single Google login covers the web surface and
the API. Routing lives in `infra/Caddyfile`, whose `handle` blocks match in the order written — hence
the two probe blocks must stay above `/api/*`.

### Containers, host and capacity

From `infra/docker-compose.prod.yml`, which declares no project `name` — so the project is named
after the directory it runs from (`/opt/phcopilot/infra`) and container names are prefixed `infra-`.

| Service | Container | Image | Published ports |
|---|---|---|---|
| `caddy` | `infra-caddy-1` | `caddy:2-alpine` | 80, 443 |
| `oauth2-proxy` | `infra-oauth2-proxy-1` | `quay.io/oauth2-proxy/oauth2-proxy:v7.15.4` | none |
| `oauth2-proxy-api` | `infra-oauth2-proxy-api-1` | `quay.io/oauth2-proxy/oauth2-proxy:v7.15.4` | none |
| `backend` | `infra-backend-1` | `${BACKEND_IMAGE}`, default `ghcr.io/alvarovaqueroserantes/phcopilot/platform-api:main` | none |
| `frontend` | `infra-frontend-1` | `${FRONTEND_IMAGE}`, default `ghcr.io/alvarovaqueroserantes/phcopilot/platform-web:main` | none |

The frontend image is Next's **standalone** output — `node server.js` over the traced server, not
`next start` over a `node_modules` tree. Measured on the same `node:22-slim` base: 263.2 MB before,
104.2 MB after. `PLATFORM_API_BASE` is still read at request time by the root layout, so one image still
serves every environment; `HOSTNAME=0.0.0.0` is set in the image because the standalone server
otherwise binds localhost and the published port would connect to nothing.

Named volumes: `caddy_data`, `caddy_config`, `app_data` (`/srv/data` — database, backups, corpus) and
`app_uploads` (`/srv/ai-svc/data` — uploads and the graph cache); **the disk is the state**, and without those two volumes a redeploy loses the data. Read-only bind mounts carry the off-site push script
(`./backup-push.sh` → `/srv/infra/backup-push.sh`), its credentials (`./secrets` → `/srv/secrets`) and
the reference workbooks for the recalculation canary. The host is a single VPS, 4 vCPU / 8 GB RAM,
with the repository at `/opt/phcopilot` and the secrets at `/opt/phcopilot/infra/.env.prod` (mode 600,
gitignored). The public hostname is whatever `HOST` is set to; with no domain bought, an `sslip.io`
name derived from the public IP works and Caddy obtains a certificate for it
(`169.58.239.246.sslip.io` in `infra/.env.prod.example`).

Executable Body E loader code is bundled at `/srv/runtime_data/load_body_e_extract.py`,
outside both mutable volume roots. `app/data.py` prefers that image-owned copy;
source checkouts use `data/load_body_e_extract.py`. An old loader left in `app_data`
must never override the current image. The CI image check deliberately provides
an incompatible loader on an ephemeral `/srv/data` mount, imports the actual app
and verifies that the reference-data paths still resolve. It runs offline and
never mounts the production database or uploads.
Production deployment runs that same image-bundled preflight after pulling the
candidate and before stopping the serving backend. A failed import cannot reach
the stop/recreate step. This is an import/data-path check, not full live acceptance.

**`app_data` shadows what the image ships at `/srv/data/knowledge`, and that had a consequence.**
`infra/ai-svc.Dockerfile` copies the Qdrant store, `chunks.jsonl` and both manifests there; the
volume is mounted on top. Docker populates an *empty* named volume from the image exactly once — on
the first `up` — and never again, so production served the corpus that volume was created with on
2026-08-26 through every deploy since. The Dockerfile's claim that "rolling back the code rolls back
the corpus with it" was false from the moment the volume existed.

The stale bytes are not the point. The point is that **a re-indexed corpus, committed and deployed,
would have gone nowhere with every gate green** — which is where the retrieval work in the next two
phases was heading. The deploy now copies the four paths a re-index moves (`vectors.npz`,
`chunks.jsonl`, `manifest.json`, `retrieval_env.json`) out of the image into the volume, with the
backend **stopped**, because Qdrant holds an exclusive lock on the store directory and overwriting
it under a live reader corrupts rather than updates. The 1.2 GB `.fastembed_cache` is deliberately
not copied: identical between builds, minutes per deploy, no change.
`ai-svc/tests/test_infra_deploy_guards.py` keeps the mount and the sync attached to one another —
add a volume over a path the Dockerfile copies into, and the deploy must gain a sync for it.

**One backend worker and one workbook session**, both deliberate. `infra/ai-svc.Dockerfile` runs
`uvicorn --workers 1` because the Qdrant vector store is single-writer and a second worker loses the
corpus — scale by making the machine bigger, never by adding workers. `PLATFORM_PHPP_MAX_SESSIONS=1`
because one compiled PHPP session peaks around 3.9 GiB (RAG index + compiled graph + a LibreOffice
recalculation), so a second does not fit in 8 GB; `PLATFORM_RECALC_MAX_CONCURRENCY=1` bounds the parallel
`soffice` processes for the same reason.

### Limits, and what dies first

| Setting | Value | Why that number |
|---|---|---|
| `mem_limit` / `memswap_limit` (backend) | `6g` | `settings.py` records `OOMKilled=true` for this service. With no ceiling the kernel chooses its own victim among five containers, and killing Caddy takes the only listener on 443 while the process that caused the pressure keeps running. 6 GiB is 50 % over the measured ~4.0 GiB peak and leaves ~1.3 GiB for the host. Equal `memswap_limit` disables swap: a multi-GiB process swapping on VPS disk does not recover, it stops answering while every probe still says it is alive |
| `stop_grace_period` (backend) | `120s` | Docker's default is 10 s against a measured 88 s graph compile, so every deploy before 2026-09-07 SIGKILLed the work in flight — a compile reconciled to `cancelled`, a streaming turn ended with no `done` and therefore no persisted ledger |
| `PLATFORM_BRAIN_SWEEP_MAX_VARIANTS` | `3` | A sweep may compare three variants, but its scheduler prices the actual count and refuses before dispatch when the answer reserve cannot contain the recalculations |
| `--timeout-graceful-shutdown` (uvicorn, in the image) | `100` | Must stay **below** the grace period, so uvicorn always finishes on its own terms and Docker's kill is the backstop rather than the mechanism |
| `logging` (every service) | `json-file`, `max-size 20m`, `max-file 5` | The driver's default is unbounded: `max-size` is `-1` until it is set. Rotation on one service is not a policy, so every service gets it |
| `request_body max_size` (Caddy, `/api/*`) | `32MB` | `main.py` does `content = await file.read()` and only then compares against the 10 MiB cap, so a 1 GB POST cost 1 GB of backend memory before being refused. 32 MB is ~3× the largest legitimate body: a 10 MiB direct upload, or one 5 MiB chunk of the resumable path |

Each of these is asserted by `ai-svc/tests/test_infra_deploy_guards.py`, including the ordering
between the two shutdown timeouts — the pair only works one way round.

**The Caddyfile is a bind mount, so `up -d` does not apply it.** `git pull` rewrites the file, but
compose recreates a container only when its *service definition* changes. A routing change therefore
used to ship, deploy green, and not take effect. The deploy now runs `caddy reload` when — and only
when — `git diff ORIG_HEAD HEAD -- infra/Caddyfile` says the file moved; an invalid config fails
there, before the posture check.

## Jev decision shadow

`infra/docker-compose.dev.yml` and `infra/docker-compose.prod.yml` pass
`TYPESAFE_API_KEY`, `PLATFORM_JEV_ENABLED`, `PLATFORM_JEV_MODEL`, `PLATFORM_JEV_TIMEOUT_S` and
`PLATFORM_JEV_SHADOW_SAMPLE` into the backend. Compose's `--env-file` only supplies
interpolation values; the explicit mappings are required for the service to see them.
The matching gitignored host files are `infra/.env.dev` and `infra/.env.prod`, with
templates in `infra/.env.dev.example` and `infra/.env.prod.example`. For a local
backend process, `ai-svc/.env` serves the same purpose. The TypeSafe SDK expects
the exact name `TYPESAFE_API_KEY`; `TYPESAFE_AI_API_KEY` is not an alias.

`PLATFORM_JEV_ENABLED` defaults to `0`, even when a key is present. Setting it to `1`
records sampled shadow comparisons after a turn; it does not give Jev authority over
the answer route, evidence or tools. Keep the model pinned to the version used for
the cohort, and inspect the `J1-3`, `J0-2` and promotion gates in
[HANDOFF.md](HANDOFF.md) before considering active control. The provider probe in
`ai-svc/tests/test_jev_live.py` can be run without turning on shadow traffic.

## Identity

`oauth2-proxy` validates the Google session and injects the verified email into the upstream request
(`OAUTH2_PROXY_PASS_USER_HEADERS: "true"`); the backend reads it as the caller's owner, and there is
no login of the platform's own.

| Setting | Value in `infra/docker-compose.prod.yml` | Meaning |
|---|---|---|
| `PLATFORM_OWNER_HEADER` | `X-Forwarded-Email` | The header reverse-proxy mode injects. `X-Auth-Request-Email` is the `forward_auth` name and is not used here |
| `PLATFORM_OWNER_REQUIRED` | `true` | No identity, no service |
| `PLATFORM_OWNER_HEADER_REQUIRES_LOOPBACK` | `0` | Behind the proxy the request does not arrive on loopback; the proxy is the trust boundary. Leaving this on would 500 every request |
| `PLATFORM_ALLOWED_HOSTS` | `${HOST}` | DNS-rebinding defence. If the `Host:` header is not covered, every request is a 400 |
| `PLATFORM_ALLOWED_ORIGINS` | `https://${HOST}` | CORS origin allowlist |
| `PLATFORM_ADMIN_OWNERS` | `${PLATFORM_ADMIN_OWNERS:-}` | Emails allowed to reach `/ops/backup` and `/telemetry/errors`. **Empty means 403 for everyone**, which is the correct default |

`OwnerGate` is deny-by-default middleware over every route with exactly two exemptions, `/health`
and `/ready` — a probe cannot traverse the proxy that stamps the header, so the Caddyfile routes those
two straight to `backend:8011`. Everything else redirects to Google or refuses, and authenticating is
not authorising: the platform-wide `/ops` view is a role (`PLATFORM_ADMIN_OWNERS`).

**Which Google accounts may authenticate at all is the proxy's allow-list, and it has no default.**
`OAUTH2_EMAIL_DOMAINS` is the Google Workspace domain whose accounts may log in; until 2026-09-14
both compose files defaulted it to `*`, which admits every Google account, so every proxy now reads
it `${OAUTH2_EMAIL_DOMAINS:?…}` and a deploy without it stops before anything is pulled or recreated.

**The proxy's version is part of this model, so it has a floor.** Because the identity is a header the
proxy injects, a proxy that can be made to pass a forged one is a tenancy failure, not a plumbing
one. Below **v7.13.0** an authenticated user could smuggle the underscore spelling
`X_Forwarded_Email` past the header filter, and FastAPI — named in the advisory — normalises it onto
the very header Platform reads (CVE-2025-64484, High). 7.13.0 normalises header names by default.
`ai-svc/tests/test_infra_deploy_guards.py` reads the tag out of every compose file that ships the
image and refuses anything older, and it asserts both instances run the same version: they share a
cookie secret, so they are one trust boundary. Do not add `--skip-auth-route` below v7.15.2
(CVE-2026-40575, Critical, needs a skip rule to fire).

## Timeouts and streaming

A graph compile and an exact recalculation take tens of seconds. The durable conversation path
acknowledges `POST /ask/jobs` immediately and is recovered through polling, so it is not constrained
by a proxy's long-lived response timeout. The legacy `POST /ask` compatibility stream still needs
the four settings below, and none of them may be lowered while embedded clients use that path.
`OAUTH2_PROXY_UPSTREAM_TIMEOUT: 600s` on `oauth2-proxy-api` in `infra/docker-compose.prod.yml` — the
default 30 s returns 502 on a briefing. `response_header_timeout 600s` and `read_timeout 600s` on the
`handle /api/*` transport in `infra/Caddyfile`, with `flush_interval -1` so chunks reach the browser
as produced. And `X-Accel-Buffering: no`, set by `ai-svc/app/main.py` on the `/ask` response, telling
any buffering proxy in front not to hold the stream.

## Continuous integration

`.github/workflows/ci.yml` runs on pushes to `dev`, on every pull request, on manual dispatch,
and as a reusable workflow. On a `main` push, `.github/workflows/deploy.yml` invokes that same
CI workflow on the pushed SHA. Its build-and-deploy job needs a successful result before it can
build or publish an image. A prior green run on `dev` is useful evidence, but it does not
replace this exact-SHA production barrier.
This deliberately spends another CI run on a `main` promotion, changing the earlier
minutes-saving policy that relied on `dev`'s CI result. The release workflow cannot assume
GitHub will preserve the `dev` SHA or that a direct `main` push already passed CI.

Five jobs. **backend** (install `ai-svc/requirements.lock.txt` — the pins, never the floors — assert
every module the app imports is declared, run `scripts/check_doc_references.py`, then `pytest -q`);
**frontend** (`npm ci`, `npx tsc --noEmit`, `npx eslint .`, `npx next build`, `npx vitest run`);
**image**
(build and smoke both the production `base` target and the canonical `gate` target with no network,
so either image fails before release); **audit** (`pip-audit` and
`npm audit`, the one deliberately non-blocking job); and **secrets** (the pinned `gitleaks` binary
over full history — the Action needs a licence key for organisation accounts).

The documentation gate is the only one that reads prose: referenced document paths must resolve,
line-number citations must fall inside the cited file, and **every live Markdown document naming
`PLATFORM_OWNER_HEADER` must name the value the production compose sets** — read out of
`infra/docker-compose.prod.yml`, so a proxy migration moves the target rather than falsifying the gate.

The ordinary CI omits the licensed `slow` backend tests and authenticated browser acceptance.
The workbooks are gitignored; browser acceptance needs a running stack and a real project.
The 109-query retrieval evaluation runs on a hosted runner in the separate
`.github/workflows/retrieval-nightly.yml` lane when retrieval inputs change on `dev`, or on manual
dispatch. It has no calendar schedule. **A green ordinary CI run is not the full gate** — run the
container gate below on the integrated `dev` tree before opening the release PR, and require the
separate retrieval lane when a change can alter corpus recall.

Before the final gate, reconcile any `main` merge commits missing from `dev` through a
short-lived `sync/*` PR into `dev`, without rewriting either branch. Check that current `main`
is then an ancestor of the integrated `dev` SHA and run the gate on that SHA. The 2026-10-01
release left the two branches with compatible file trees but divergent ancestry; comparing only
files did not make the later release PR easy to audit. After a human merges the next release PR
into `main`, reconcile its new merge commit back into `dev` the same way.

## Continuous delivery

`.github/workflows/deploy.yml` runs on pushes to `main` and `dev`. On `main` it first waits for
the reusable CI result on the same event SHA; on `dev` the existing PR/push CI runs independently.
An allowed deployment builds and pushes both
images for `linux/amd64`: `ghcr.io/alvarovaqueroserantes/phcopilot/platform-api` and
`.../platform-web`, each tagged with the branch name **and** with `:sha-<commit>` (see [Rollback](#rollback)). On `main` it then SSHes to the host, fast-forwards its checkout to the **event SHA**, verifies tracked files are clean, and pulls the exact image **digests returned by this build**. GHCR tags, including `:sha-<commit>`, can be overwritten by a rerun; digest references cannot move. A later branch push cannot make this run deploy a different image.
If `origin/main` has already advanced beyond the event SHA when the VPS fetches, the older
run stops before replacing containers; the newer push gets its own CI and deploy run.

The simplified sequence is shown below; the workflow supplies `DEPLOY_SHA` from the push
event and both `*_DIGEST` values from the image build outputs:

```bash
cd /opt/phcopilot
git fetch origin main && git merge --ff-only "$DEPLOY_SHA"
test "$(git rev-parse HEAD)" = "$DEPLOY_SHA"
export BACKEND_IMAGE="ghcr.io/alvarovaqueroserantes/phcopilot/platform-api@$BACKEND_DIGEST"
export FRONTEND_IMAGE="ghcr.io/alvarovaqueroserantes/phcopilot/platform-web@$FRONTEND_DIGEST"
docker compose -f infra/docker-compose.prod.yml --env-file infra/.env.prod pull
docker compose -f infra/docker-compose.prod.yml --env-file infra/.env.prod up -d --remove-orphans
docker image prune -f
./infra/checks/vps_posture.sh "https://$(grep -E '^HOST=' infra/.env.prod | cut -d= -f2-)"
```

`infra/checks/vps_posture.sh` is an external check — no SSH, no credentials. It waits out the boot
(bounded by `PLATFORM_POSTURE_READY_TIMEOUT_S`, default 180 s, treating only `502`/`000` as "still
starting"), then asserts that `/api/ready` is **the platform's** readiness and not oauth2-proxy's two-byte `OK`,
that `blocking` is empty, that `/api/health` is reachable, that no server path leaks into the public
body, and that four sample routes still demand the login. A guard in
`ai-svc/tests/test_infra_deploy_guards.py` requires any deploy step running `up -d` to run it, and to
run it *after*. Repository secrets: `VPS_HOST`, `VPS_USER`, `VPS_SSH_KEY`; `GITHUB_TOKEN` is supplied
by Actions and logs the workflow in to GHCR.
When `build-and-deploy` fails, a dependent job opens a GitHub incident and mentions
the workflow actor. Re-running the same failed run reuses its open incident. The
job has scoped `issues: write` permission; API failure remains a failed step.
GitHub notification delivery still depends on the recipient's notification settings. A failed
production CI prerequisite also opens an incident without publishing images.
The optional repository secret `DEPLOY_FAILURE_WEBHOOK_URL` adds an external alert
containing repository, branch, commit and Actions URL. Its absence is explicitly
reported without disabling the GitHub incident; a configured webhook that fails
still makes the notification job fail. No application logs or secrets enter issues.

The default deploy replaces the core backend and frontend. Optional Compose profiles,
including `analytics-snapshot` and replication, are managed separately; inspect their
running image and data state before claiming every production container matches a release.

### The dev target

Pushes to `dev` always build and push `:dev` images. The **deploy** step is gated on the repository
variable `DEV_TARGET_PROVISIONED == 'true'`; when it is unset, a step writes to the run summary that
the images were built and deployed nowhere. Once the target is ready, set the variable to `true`.
The first enabled deploy creates `/opt/phcopilot-dev/infra/.env.dev` from the protected production
provider/OAuth values, generates a separate `OAUTH2_COOKIE_SECRET_DEV`, selects the shared Docker
network, and sets the routable `DEV_HOST`. The dev step uses `infra/docker-compose.dev.yml` and
omits `--remove-orphans`: run from the dev file it would delete every production container.

## Environment

`infra/.env.prod` is created from `infra/.env.prod.example` and never committed.

| Variable | What it is |
|---|---|
| `HOST` | The public hostname. No scheme, no trailing slash. Required |
| `GOOGLE_CLIENT_ID` | Google OIDC web-application client id. Required |
| `GOOGLE_CLIENT_SECRET` | Its secret. Required |
| `OAUTH2_COOKIE_SECRET` | Random string signing the shared session cookie. Required |
| `OAUTH2_EMAIL_DOMAINS` | The Google Workspace domain whose accounts may log in, e.g. `example.com`. Required; never `*`, which admits every Google account |
| `DEEPSEEK_API_KEY` | The agent loop's model key. Required |
| `PLATFORM_ADMIN_OWNERS` | Comma-separated admin emails; empty means nobody |
| `BACKEND_IMAGE` | Backend image reference, overriding the compose default |
| `FRONTEND_IMAGE` | Frontend image reference, overriding the compose default |
| `DEV_HOST` | The dev stack's hostname; leave commented out when there is no dev stack |
| `PLATFORM_BACKUP_PUSH_CMD` | The off-site push command; `/srv/infra/backup-push.sh` |
| `PLATFORM_BACKUP_REMOTE` | The rclone destination, e.g. `gdrive:phcopilot-backups` |

External web intelligence is opt-in. The frontend `Web search` switch is OFF by default;
Brave is the default adapter when `BRAVE_SEARCH_API_KEY` is present, so setting
`PLATFORM_WEB_SEARCH_PROVIDER` is optional. Provide `BRAVE_SEARCH_API_KEY` through the deployment
secret/environment only after approving the provider's terms and cost. The adapter settings are
`PLATFORM_WEB_SEARCH_API_KEY_ENV`, `PLATFORM_WEB_SEARCH_ENDPOINT`, `PLATFORM_WEB_SEARCH_TIMEOUT_S` and
`PLATFORM_WEB_SEARCH_MAX_RESULTS` and `PLATFORM_WEB_SEARCH_CACHE_TTL_S`. Search/open/research results are stored as candidate external
knowledge with source hashes; an administrator must approve a source before it becomes global
agent knowledge. Do not add the API key to git or to an image.
Approved and owner/project knowledge is also indexed in a separate rebuildable Qdrant vector
store (`PLATFORM_WEB_KNOWLEDGE_VECTOR_PATH`, default `data/knowledge/external_vectors`) using the
configured fastembed model. SQLite remains authoritative for ownership, status and provenance;
vector retrieval is combined with lexical retrieval and falls back to SQLite if embeddings are
unavailable. This external index is never mixed with the Body E corpus vectors.
The extractor uses the operating-system certificate store through `truststore` and never disables
TLS verification. Some manufacturer sites may reject automated requests or have incompatible TLS;
the agent records that source as unavailable and continues with the other results rather than
weakening certificate checks.

`DEPLOY_FAILURE_WEBHOOK_URL` is a GitHub repository secret, not part of `infra/.env.prod`.

### `NAME=` is not the same as omitting `NAME`

An assigned-but-empty value is a real, silent, wrong configuration, and the two expansion rules in
play disagree about it. Compose's `${VAR:-default}` fires on **unset or empty**, so the container
receives a real value either way, and `${VAR:?message}` refuses on unset or empty, aborting the whole
file before anything is pulled or recreated. Caddy's `{$VAR:default}` fires only when the variable is
**absent**: an empty string defeats it, and an empty site address makes Caddy refuse to start, taking
the only listener on 443 with it while every other container stays healthy. **A default therefore
belongs in the compose file, where it survives being set** — so `HOST`, `GOOGLE_CLIENT_ID`,
`GOOGLE_CLIENT_SECRET`, `OAUTH2_COOKIE_SECRET`, `OAUTH2_EMAIL_DOMAINS` and `DEEPSEEK_API_KEY` are
declared `${VAR:?…}`, `DEV_HOST` is `${DEV_HOST:-dev.invalid}`, and the template comments required
keys out rather than shipping them blank.

`ai-svc/tests/test_infra_deploy_guards.py` enforces this by resolving each value the way Compose does,
under both unset and empty, and asserting on the result — not by grepping for a spelling. It also
asserts that every tracked `infra/**/*.sh` carries the executable bit in git, because the deploy runs
them as `./path/script.sh` and a missing bit fails with exit 126.

## Preflight: can it actually answer?

**`/health` returning `ok` does not mean the platform can answer a question.** Measured 2026-09-18 on
a developer machine: every component reported healthy — corpus loaded, 1,441 components, 1,009
climates, 6,388 buildings, 517 manufacturers, one declared degradation — and the first real turn came
back `HTTP 402 Insufficient Balance` from the model provider. The key was present and correctly
configured; the **account had no credit**. Nothing in the readiness surface says so, because a
provider balance is not a component this service owns.

So before a demo or a deploy people will watch, run a turn, not a probe:

```bash
# 1. the components (free, and necessary but NOT sufficient)
curl -s localhost:8011/health
#    status:ok, and read two fields the rest of this page depends on:
#      degradations[]           — everything the service already knows is wrong
#      web_search.configured    — FALSE means no provider key: the four egress
#                                 web tools will refuse WEB_UNAVAILABLE. Note
#                                 `enabled:true, configured:false` is the
#                                 combination that reads as working and is not.

# 2. THE ONE THAT MATTERS: a real turn, cheapest possible, no workbook
curl -s -X POST localhost:8011/ask -H 'Content-Type: application/json' \
  -d '{"message":"What is the Passive House airtightness limit?","conversation_id":"preflight"}'
#    Expect a `token` stream and a `done` whose ledger is non-empty.
#    `{"type":"error","message":"APIStatusError: Insufficient Balance"}` is the
#    provider refusing to bill, not a defect here — top up the account.
```

The failure is worth recognising by shape, because the platform degrades *correctly* and that makes
it quiet: a structured error with guidance, a clean `done`, an **empty** ledger rather than an
invented one, and the header still declaring the turn's tools. No traceback, no hallucinated number —
the harness doing its job. A reader skimming for a stack trace will not find one.

A turn costs a fraction of a cent. Run it.

## Operations runbook

All commands run from `/opt/phcopilot`. The backend publishes no ports, so a probe from the host goes
through the container rather than `127.0.0.1:8011`.

```bash
COMPOSE="docker compose -f infra/docker-compose.prod.yml --env-file infra/.env.prod"
# state — backend and frontend must read "Up (healthy)"; config refuses on an empty required var
$COMPOSE ps && $COMPOSE config
# health
./infra/checks/vps_posture.sh "https://<HOST>"    # the full external check
curl -s https://<HOST>/api/ready                  # {"ready": true, "blocking": []}
curl -s https://<HOST>/api/health                 # 200 + the degradation list
$COMPOSE exec backend curl -s http://127.0.0.1:8011/ready
# logs — the app, the front door, then login and header injection
$COMPOSE logs -f backend
$COMPOSE logs --tail 50 caddy && $COMPOSE logs --tail 50 oauth2-proxy-api
# restart one service, or redeploy by hand when the workflow could not
$COMPOSE restart backend
git pull origin main && $COMPOSE pull && $COMPOSE up -d --remove-orphans
docker image prune -f && ./infra/checks/vps_posture.sh "https://<HOST>"
# disk and memory — ~3.9 GiB is one open workbook session
df -h / && docker system df && free -h && docker stats --no-stream
```

The manual redeploy line is for recovery and bypasses the workflow's exact-SHA CI prerequisite;
verify the target commit and its CI result before using it. Do not edit files in
`/opt/phcopilot` by hand: the next `git pull` conflicts, and the running code stops matching
what CI tested.

### Rollback

```bash
./infra/rollback.sh                    # back to the build this box ran before the last deploy
./infra/rollback.sh sha-<full-commit>  # back to a specific build, pulled from GHCR
./infra/rollback.sh --list             # what is available to go back to
```

Two mechanisms make that possible, and neither existed before 2026-09-07. Every build is pushed
under **two** tags: the mutable `:main` and a commit-named `:sha-<commit>` for rollback lookup.
Both are technically mutable registry tags, so the release workflow deploys the digest returned
by its own build. The deploy also tags the
**running** images `platform-api:previous` / `platform-web:previous` *before* it pulls — a tagged image is not
dangling, so the `docker image prune -f` on the next line no longer deletes the only local copy of
what was working.

`rollback.sh` recreates the two application containers with `--wait`, so rolling back onto a build
that is *also* broken fails there rather than looking successful, and then runs the same posture
check the deploy runs.

**The pin it applies is deliberately not persistent.** It lives in the environment of one command,
so a later `up -d` returns to the compose default and the next push to `main` deploys `main`. Roll
back to stop the bleeding; then revert the commit or fix forward, and let the pipeline deploy the
result. Leaving production on an unnamed pin is how a box drifts away from what CI tested.

**Data cannot be rolled back by a deploy at all**: the database and uploads live in volumes no
redeploy touches, so recovering an earlier state means restoring a backup snapshot.

The deploy also runs under a `concurrency` group with `cancel-in-progress: false`. Two merges a
minute apart used to run two SSH scripts that interleaved `git pull`, `compose pull` and `up -d` on
one box; cancelling a run mid-`up -d` would leave containers half-replaced, so the second waits.

## Backups

`ai-svc/app/backup.py` runs a self-scheduled pass inside the backend process — no cron, no host timer —
snapshotting the database (verified with `PRAGMA integrity_check`), the corpus and the upload blobs.

| Variable | Default | Meaning |
|---|---|---|
| `PLATFORM_BACKUP_AUTO` | `1` | Set to `0` to disable; `/health` then reports `backup_disabled` |
| `PLATFORM_BACKUP_INTERVAL_H` | `24` | Hours between passes |
| `PLATFORM_BACKUP_KEEP` | `7` | Snapshots retained |
| `PLATFORM_BACKUP_DIR` | `data/backups` | Snapshot directory — on the same disk it protects |
| `PLATFORM_BACKUP_PUSH_CMD` | unset | The command that copies the directory off the box |
| `PLATFORM_BACKUP_REMOTE` | unset | The rclone destination the script pushes to |
| `PLATFORM_BACKUP_PUSH_TIMEOUT_S` | `900` | Push timeout |
| `PLATFORM_BACKUP_HEARTBEAT_URL` | unset | Pinged after every pass, with `/fail` appended when the pass was not clean |
| `PLATFORM_SMTP_*`, `PLATFORM_NOTIFY_TO` | unset | Mail on a failed pass |

### Alerting — and why none of it ran

`backup.py` has pinged a heartbeat URL and mailed on failure since it was written. Neither line ever
ran in production: `notify.configured()` reads the environment *inside* the container, and the
production compose passed none of those variables, so every call returned `not_configured`. The code
was right; the wiring did not exist. They are passed now, blank by default — `notify.py` tests for
truthiness, so an empty value means unconfigured rather than a broken SMTP dial — and
`test_the_alerting_variables_reach_the_container` refuses to let them drop out again.

Setting them is an operator step, and the heartbeat is the one worth doing first, because it covers
the case `/health` structurally cannot: **the box being gone**. A probe can only report a failed
backup while something is alive to answer; a watcher expecting a ping every 24 hours complains about
silence. Create a check at healthchecks.io (free: 20 checks) or Better Stack (free: 10 heartbeats),
period 24 h, grace 3 h, and put its URL in `PLATFORM_BACKUP_HEARTBEAT_URL`.

Worth the same five minutes and needing no variable here: an external uptime check on
`https://<HOST>/api/ready` every five minutes, alerting on a non-200 **and** on the body matching
`backup_|rag_|libreoffice_`. Degradations ride on a 200 by design — `/ready` blocks only on what
stops the platform serving — so a status-code-only monitor would never see one.

Admin endpoints (`PLATFORM_ADMIN_OWNERS` only): `GET /ops/backup` returns status and is read-only, while
`POST /ops/backup/run` with body `{"confirm": true}` runs a pass inline — the JSON body is the lock,
forcing a preflight so the route cannot be triggered by a cross-site form or an `<img>` tag.

### The off-site copy

`rclone` is installed in the backend image; `infra/backup-push.sh` is bind-mounted **read-only** at
`/srv/infra/backup-push.sh`, `infra/secrets/` read-only at `/srv/secrets`, and
`RCLONE_CONFIG=/srv/secrets/rclone.conf`. The script takes the backup directory as its argument and
runs `rclone sync` to `$PLATFORM_BACKUP_REMOTE`. **With `PLATFORM_BACKUP_REMOTE` unset it refuses (exit 2)
rather than guessing a destination**; that exit reaches `push_offsite`, which reports `pushed: false`
and surfaces as `backup_offsite_failing`, while never configuring it surfaces as
`backup_offsite_unconfigured`. Neither is blocking — a missing copy is a reason to know, not to stop
serving. Set it up once; step 1 needs a browser, because the remote is an OAuth flow that cannot be
completed on a headless box.

The running instance remains observable in this diagnostic state, but production promotion is
stricter: `.github/workflows/deploy.yml` runs `infra/checks/production_config.py` before replacing
the backend and refuses the deploy unless `PLATFORM_BACKUP_PUSH_CMD`, `PLATFORM_BACKUP_REMOTE` and the mounted
`infra/secrets/rclone.conf` credential file exist. A release cannot knowingly create a new
same-disk-only backup state.

**Deadline: rclone's shared Google client ID is being retired during 2026.** Announced on the rclone
forum on 2026-07-06 — Google will charge for requests made through the client ID `rclone config`
hands out by default, "later in 2026, following 90 days of notice", and the ID is disabled before the
notice period ends. The remote configured here uses it. When it dies, `rclone sync` fails,
`push_offsite` reports `pushed: false`, and `/api/health` says `backup_offsite_failing` — a message
that names neither Google nor the deadline.

Two things follow. The image now carries **rclone 1.75.1**, copied from the pinned upstream image
rather than installed from apt, because Debian ships 1.60.1 (2022) which predates the warning
entirely and would tell the box nothing; the build runs `rclone version` in the same layer, so a
binary that cannot execute on Debian fails there rather than in production. And the credential needs
an **own OAuth client** before the deadline: Google Cloud Console → enable the Drive API → OAuth
client of type *Desktop app* → put its `client_id`/`client_secret` into the `gdrive` stanza →
`rclone config reconnect gdrive:`, which also rotates the existing token. **Publish the consent
screen** — a project left in *Testing* issues refresh tokens that expire after 7 days, which would
turn the nightly push into a weekly outage. `drive.file` is a non-sensitive scope, so no verification
review is needed. Revoke the old grant at myaccount.google.com/permissions *after* the reconnect.

```bash
# 1. On a laptop: `rclone config` -> n) new remote -> name gdrive -> storage drive
#    -> scope 3 (drive.file: it can only touch files rclone itself created)
#    -> and supply your OWN client_id/client_secret; see the deadline above
# 2. Prove it works before it goes near production
rclone mkdir gdrive:phcopilot-backups && rclone lsd gdrive:
# 3. Copy the credential to the host. `rclone config file` prints its real path —
#    it is %APPDATA%\rclone\rclone.conf on Windows, not ~/.config.
scp "$(rclone config file | tail -1)" <user>@<host>:/opt/phcopilot/infra/secrets/ && \
  ssh <user>@<host> 'chown 10001:10001 /opt/phcopilot/infra/secrets/rclone.conf && \
                     chmod 600 /opt/phcopilot/infra/secrets/rclone.conf'
#    The chown is not optional. The image runs as uid 10001 (`USER arx`), scp
#    lands the file owned by root, and 600 means owner-only — so rclone in the
#    container reads `permission denied` and /api/health says
#    `backup_offsite_failing: exit 1`, which names neither the file nor the cause.
#    Measured in production 2026-09-07.
# 4. On the host: add the two lines, then restart the backend
printf 'PLATFORM_BACKUP_PUSH_CMD=/srv/infra/backup-push.sh\nPLATFORM_BACKUP_REMOTE=gdrive:phcopilot-backups\n' \
  >> infra/.env.prod && $COMPOSE up -d backend
# 5. Force a pass rather than waiting for the scheduler (admin identity required)
curl -s -X POST https://<HOST>/api/ops/backup/run -H 'Content-Type: application/json' -d '{"confirm": true}'
# 6. Verify from outside, unauthenticated — no output means the degradation is gone
curl -s https://<HOST>/api/ready | grep -o 'backup_offsite[a-z_]*'
```

Two properties, stated rather than assumed. **A Drive OAuth token cannot be scoped write-only**:
anything reaching the container can read the backups back and delete them, and `drive.file` limits the
blast radius to files rclone created without making the token append-only — R2 or B2 application keys
*can* be write-only, the one real argument for moving later, and moving is one `.env` line plus an
`rclone config`. And **`sync` mirrors deletions, so the remote is a rolling window, not an archive**:
seven days at `PLATFORM_BACKUP_KEEP=7` / `PLATFORM_BACKUP_INTERVAL_H=24`, and corruption unnoticed for longer is
corruption the remote has already mirrored away. Raise `PLATFORM_BACKUP_KEEP` to widen it.

### Restore drill, and the owner remap that precedes a restore

The pass verifies a snapshot when it *makes* it; what it cannot know is whether the bytes survived the
trip. The drill pulls the newest snapshot, opens it read-only, runs `PRAGMA integrity_check`, asserts
the tables the platform cannot re-derive are present, and compares row counts against the live
database — exit 0 means a restore would work. Run it after wiring the push, and quarterly. Rows written
under a different owner become invisible once an identity header is enforced (an empty sidebar, a 404
on every workbook), so restoring an older database onto a box with identity enabled needs a remap
**first**.

```bash
python ai-svc/scripts/restore_drill.py --remote gdrive:phcopilot-backups   # or --snapshot <file>
python ai-svc/scripts/remap_owner.py OLD NEW           # dry run: omitting --apply writes nothing
python ai-svc/scripts/remap_owner.py OLD NEW --apply   # the real move
python ai-svc/scripts/remap_owner.py OLD NEW --report  # NOT a dry run: prints ownership and exits
```

`GET /ops/turns` echoes the owner the server resolved, so single-owner mode, enforced identity and
the dangerous middle state are three distinguishable answers.

## Continuous replication (Litestream → B2)

The nightly snapshot above leaves a recovery point of up to **24 hours**: a disk lost at 23:00
loses a day of conversations, uploads and job history. Litestream ships WAL frames as they are
written and takes that to roughly **one second**.

**Both are kept, and neither replaces the other.** A snapshot is a whole file anybody can `cp`,
inspect and restore without special software, and the nightly pass carries the **uploads**;
Litestream replicates one SQLite database and nothing else. `restore_drill.py` keeps testing the
snapshot path.

It runs behind a Compose **profile**, so nothing changes until you ask for it:

```bash
docker compose -f infra/docker-compose.prod.yml --profile replication up -d litestream
```

### The four console steps that produce the credentials

1. **Buckets → Create a Bucket.** Private. Note the region shown beside it.
2. Open the bucket. Its details show an S3 endpoint like `s3.eu-central-003.backblazeb2.com`.
   `LITESTREAM_ENDPOINT` is that with `https://` in front; `LITESTREAM_REGION` is the
   `eu-central-003` part.
3. **Application Keys → Add a New Application Key.** Scope it to *that bucket* and grant
   **Read + Write + Delete**.
4. `keyID` → `LITESTREAM_ACCESS_KEY_ID`, `applicationKey` → `LITESTREAM_SECRET_ACCESS_KEY`.
   The secret is shown once.

**The delete permission is not optional**, and it is the opposite of the rule the rclone token
in `backup-push.sh` follows. Litestream enforces retention by removing superseded snapshots and
LTX files; a write-only key makes every sweep fail and the bucket grows without bound. The
rclone token is write-only for the opposite reason — that container already holds the database,
so what is worth protecting there is the ability to *read the backups back* and to delete them.

**Never point two stacks at one path.** A second replicator on the same `LITESTREAM_PATH`
corrupts the generation sequence. A dev stack sets its own prefix or does not replicate.

### The drill

```bash
# proves the mechanism against a throwaway MinIO; touches no production path
python infra/checks/litestream_drill.py --self-contained

# proves the drill can FAIL: replicate one marker, stop the replicator, write a second
python infra/checks/litestream_drill.py --self-contained --negative

# against the real replica, from the production host
docker compose -f infra/docker-compose.prod.yml --profile replication \
    exec litestream litestream restore -o /tmp/drill.sqlite3 /srv/data/arx.sqlite3
```

Measured 2026-09-09 on this machine: a row written **6.6 s** earlier came back, and the restore
took **0.8 s**. The negative run is what makes the positive one mean something — a restore from
an *empty* bucket fails loudly, but a restore from a replica that merely stopped an hour ago
exits 0 and hands back a database quietly missing the last hour. The negative mode replicates
one marker for real, stops the replicator, writes a second, and requires the first back and the
second absent.

## Analytics (Metabase over a snapshot)

Cost per turn, per-tool durations, failure rates and the integrity counters, on a dashboard.

**This is not the OTel-spans-to-Grafana the plan named, and the difference is worth stating.**
Metabase cannot ingest traces. It fits anyway because **the trace is already in the database**:
`turn_events` is one row per span, with `turn_id`, `round`, `name`, `t_start`, `t_end`, `ok` and
`code`. What a span exporter would add over those rows is tracing *across processes*, and this
platform is one process by construction. What it would cost is an account, an exporter and a
second place for numbers to disagree.

**Metabase never touches the live database.** `infra/analytics_snapshot.py` takes a consistent
`VACUUM INTO` copy — read-only source, atomic replace — every `ANALYTICS_SNAPSHOT_INTERVAL_S`
(default 300). Measured on the real 25.6 MB database: **89–172 ms, 25.5 MB out**, which at one
copy per five minutes is 0.06 % of a core. The dashboard is therefore up to five minutes stale;
for these questions that is a rounding error, and nothing here is a live monitor — `/health` is.

```bash
docker compose -f infra/docker-compose.prod.yml --profile analytics up -d
ssh -N -L 3030:127.0.0.1:3030 <user>@<host>    # then http://localhost:3030
```

It is bound to **127.0.0.1** and reached over an SSH tunnel, never through Caddy: publishing it
would mean a second public surface with its own login, for two people who already have SSH.
In Metabase, add a **SQLite** database whose file is `/analytics/platform-analytics.sqlite3`.

**If the dashboard never appears, look at `$COMPOSE logs analytics-snapshot` before anything else.**
`/srv/data` is mounted `:ro` on purpose, and SQLite cannot create a `-shm` file on a read-only mount.
Measured in a container: with the `-shm` present the copy succeeds and even carries rows that are
still only in the `-wal`; with it absent, every copy fails with `unable to open database file` while
the container stays healthy. That is the window between a clean backend shutdown and its next open —
`depends_on: backend` waits for the container to start, not for the app to open SQLite — so it clears
itself on the next tick. The script says so in as many words when it happens; if the sentence keeps
repeating, the backend is not running.

Two questions to start with, both run end-to-end against this snapshot on 2026-09-09:

```sql
-- what each tool costs in wall clock, and how often it fails
SELECT name, COUNT(*) AS calls, ROUND(AVG(t_end - t_start), 3) AS avg_s,
       SUM(CASE WHEN ok = 0 THEN 1 ELSE 0 END) AS failures
  FROM turn_events
 WHERE type = 'tool/result' AND t_end IS NOT NULL
 GROUP BY name ORDER BY calls DESC;
```

returned `search_knowledge 64 calls / 6.893 s avg`, `read_file 11 / 1.870`,
`kpi_breakdown 9 / 0.037`, `check_compliance 5 / 0.953`.

```sql
-- tokens and integrity per model
SELECT json_extract(usage_json, '$.model') AS model, COUNT(*) AS turns,
       SUM(json_extract(usage_json, '$.prompt'))     AS prompt_tokens,
       SUM(json_extract(usage_json, '$.completion')) AS completion_tokens,
       SUM(json_extract(usage_json, '$.citation_value_mismatches')) AS mismatches
  FROM messages WHERE usage_json IS NOT NULL GROUP BY model;
```

returned one row: **15 turns, 802,719 prompt tokens, 65,463 completion, 8 mismatches** — with
`model` **NULL**, because every record on this machine predates the `by_model` split. That is a
real property of the data and not a bug in the query: a cost question has to handle both shapes,
the same way `cost.cost_for_usage` prefers `usage.by_model` and falls back to the flat totals.
Pricing arithmetic belongs in `cost.py`, which is audited against the rate table; a dashboard
that multiplied tokens by a hard-coded rate would be a second pricing implementation.

**Memory.** Metabase is a JVM and is capped at `mem_limit: 1g`; the snapshot sidecar at 256m
reuses the backend image, which is already on the host. Against a 7.8 GiB box whose backend
reserves 6 as a *ceiling* and peaks at a measured ~4.0, the pair fit — and Metabase is the
container the kernel takes first if they ever do not.

## Secrets, and how each one is rotated

There was no rotation policy, and the absence had already cost something: a Drive OAuth token was
exposed in a chat transcript on 2026-09-04 and the operator chose not to rotate it, because nothing
said what rotating it would involve. This is that table.

**It has now cost something twice.** On 2026-09-09 the Backblaze account password was pasted into a
chat transcript while setting up P6.2. A transcript is stored, synced and searchable; treat anything
that has been in one as public. That password is in the table below and should be changed — this is
the ordinary operation the paragraph above describes, not an incident. **Rotating a secret is a normal operation,
not an incident response**; the ones with a blast radius worth thinking about are marked.

| Secret | Where it lives | How to rotate | What it costs |
|---|---|---|---|
| `DEEPSEEK_API_KEY` | `infra/.env.prod` | Mint a new key in the DeepSeek console, edit the file, `$COMPOSE up -d backend`, revoke the old one | Nothing. In-flight turns finish on the old client |
| `TYPESAFE_API_KEY` | `infra/.env.prod` when Jev shadow is enabled | Mint a replacement in the TypeSafe console, edit the file, `$COMPOSE up -d backend`, verify a pinned-model probe, then revoke the old key | Shadow comparisons pause during the backend restart; the serving answer path still uses its deterministic rule |
| `BRAVE_SEARCH_API_KEY` | `infra/.env.prod` | Mint a replacement in the Brave Search API dashboard, edit the file, `$COMPOSE up -d backend`, then revoke the old key | Web search is unavailable for the brief backend restart; workbook analysis and the Body E corpus remain available |
| `OAUTH2_COOKIE_SECRET` | `infra/.env.prod` | `openssl rand -base64 32 \| tr '+/' '-_'`, edit, `$COMPOSE up -d oauth2-proxy oauth2-proxy-api` | **Every session is invalidated.** Everyone logs in again. Both proxies must move together — they share it |
| `GOOGLE_CLIENT_SECRET` | `infra/.env.prod` | Cloud Console → Credentials → the OAuth client → *Add secret*, edit, `$COMPOSE up -d` for both proxies, then delete the old secret | Brief: a login in flight during the restart fails and is retried |
| rclone Drive token | `infra/secrets/rclone.conf` (mode 600, uid 10001) | `rclone config reconnect gdrive:` on a machine with a browser, `scp` + `chown 10001:10001` + `chmod 600`, then revoke the old grant at myaccount.google.com/permissions | Nothing, if done in that order. Revoking first breaks the push until the new token lands |
| `VPS_SSH_KEY` | GitHub repository secret | `ssh-keygen -t ed25519`, add the public half to the box's `authorized_keys`, `gh secret set VPS_SSH_KEY < key`, remove the old public key | **Test with a `workflow_dispatch` run before removing the old key**, or the next deploy is the test |
| `VPS_HOST` / `VPS_USER` | GitHub repository secrets | `gh secret set` | Nothing |
| Deploy key (read-only) | The box's `~/.ssh`, registered on the repository | Generate, register, replace, delete the old one on GitHub | Nothing; it only pulls |
| `GITHUB_TOKEN` | Supplied per run by Actions | Not rotatable, and not a stored secret | — |
| `PLATFORM_SMTP_PASSWORD` | `infra/.env.prod` | Mint a new API key at the SMTP provider (Resend's free tier is what the sample file names), edit, `$COMPOSE up -d backend`, revoke the old one | Nothing. `notify.py` is inert without `PLATFORM_SMTP_HOST` anyway, so the failure mode of getting this wrong is a **missed** backup-failure mail rather than a broken request — which is why it is worth checking with a deliberate failure rather than assuming |
| `LITESTREAM_ACCESS_KEY_ID` / `LITESTREAM_SECRET_ACCESS_KEY` | `infra/.env.prod` | Backblaze console → Application Keys → add a new key **scoped to the same bucket, with Delete** → edit the file → `$COMPOSE --profile replication up -d litestream` → delete the old key | Replication stops for the seconds the container restarts and resumes from the WAL; it does not re-upload. **Do not drop Delete** to feel safer — retention sweeps then fail silently and the bucket grows without bound |
| The Backblaze **account** password | Nowhere in this repository — it is a console login | backblaze.com → My Settings → change it, and turn on two-factor while you are there | Nothing technical. It is in the table because it governs every application key above, so a leaked account password outranks a leaked bucket key |

### When each was last rotated

O1.9 asked for this column and the table above never had it. It is kept separate rather than
widened into a fifth column, because those rows are already long enough to wrap badly.

**Every entry says `not recorded`, and that is the finding rather than a gap in the paperwork.**
A rotation policy whose dates are unknown cannot answer the only question it exists to answer:
which secret has been in place longest. The column starts empty because no rotation has ever been
recorded here — not because the rotations happened and went unlogged.

| Secret | Last rotated | Recorded by |
|---|---|---|
| `DEEPSEEK_API_KEY` | not recorded | — |
| `TYPESAFE_API_KEY` | not recorded | — |
| `BRAVE_SEARCH_API_KEY` | not recorded | — |
| `OAUTH2_COOKIE_SECRET` | not recorded | — |
| `GOOGLE_CLIENT_SECRET` | not recorded | — |
| rclone Drive token | not recorded | — |
| `VPS_SSH_KEY` | not recorded | — |
| `VPS_HOST` / `VPS_USER` | not recorded | — |
| Deploy key (read-only) | not recorded | — |
| `PLATFORM_SMTP_PASSWORD` | not recorded | — |
| `LITESTREAM_ACCESS_KEY_ID` / `LITESTREAM_SECRET_ACCESS_KEY` | not recorded | — |
| Backblaze **account** password | not recorded | — |

`GITHUB_TOKEN` is absent from this table on purpose: Actions supplies it per run and it is not a
stored secret, so it has no rotation date to record.

**How to use it:** after rotating something, put the date and who did it in the row, in the same
commit as any configuration change the rotation required. A date here is a claim about production,
so it belongs to whoever performed the rotation — nobody else can know it, and a guessed date is
worse than `not recorded` because it reads as evidence.

**None of these is in the repository**, and `git grep` for `sk-`, `AIza`, `ghp_` and
`-----BEGIN` returns nothing across the whole history; CI runs gitleaks over it on every push as the
second line of defence. `.gitignore` covers `ai-svc/.env`, `infra/.env.*` and `infra/secrets/*`.

**The deploy connects as `root`.** `infra/.env.prod.example` documents `root@<vps>` and the
repository secret `VPS_USER` is what the workflow uses, so a compromised Actions run is root on the
box. The lower-privilege arrangement is a `deploy` user in the `docker` group owning
`/opt/phcopilot` — worth doing, and it is a change to the box rather than to this repository, so it
is recorded here rather than pretended into the workflow. Note that membership of the `docker`
group is root-equivalent in practice; the gain is against accidents and stolen-token blast radius,
not against a determined attacker.

**Branch protection is not available**: the account is on the Free plan, where protected branches
and required reviewers exist only for public repositories. The deploy workflow blocks image
publication and replacement when its exact-SHA CI prerequisite fails; it cannot stop a person
from pushing directly to `main`. The `CLAUDE.md` human checkpoint still governs who initiates
production promotion. The licensed-workbook and authenticated acceptance gates remain manual.

## Installing from scratch

Only needed if the host is recreated. Steps:
1. Provision the VPS and install Docker with Compose v2 (`curl -fsSL https://get.docker.com | sh`).
2. Generate an SSH deploy key on the host, register it as a **read-only** deploy key on the repository
   (the organisation must allow deploy keys, or `git pull` answers "Repository not found"), and clone to `/opt/phcopilot`.
3. Choose the hostname: with no domain, `sslip.io` maps any IP to a name — `<ip>.sslip.io` — so Caddy
   obtains a certificate with no DNS record to create, and at launch `HOST` and the Google redirect
   URI move to the real domain.
4. Create a Google OIDC client (Cloud Console → APIs & Services → Credentials → OAuth client ID, Web
   application) with the authorised redirect URI `https://<HOST>/oauth2/callback`.
5. `cp infra/.env.prod.example infra/.env.prod`, fill it in, `chmod 600`.
6. `docker login ghcr.io` with a token carrying `read:packages`, then
   `docker compose -f infra/docker-compose.prod.yml --env-file infra/.env.prod up -d`.
7. Set the repository secrets `VPS_HOST`, `VPS_USER`, `VPS_SSH_KEY`, then verify with
   `./infra/checks/vps_posture.sh "https://<HOST>"` — every assertion must hold.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| 502 or a gateway timeout on a long request | An upstream timeout below 600 s. Check `OAUTH2_PROXY_UPSTREAM_TIMEOUT` on `oauth2-proxy-api` and `response_header_timeout`/`read_timeout` in `infra/Caddyfile` |
| Every request answers 400 | `PLATFORM_ALLOWED_HOSTS` does not cover the `Host:` header; it must equal `HOST`. IP hosts are always allowed, so a loopback probe stays green while the public name fails |
| 401 "no authenticated identity" | No identity reached the app: the proxy is not injecting the header, or `PLATFORM_OWNER_HEADER` names a different one. It must be the value in `infra/docker-compose.prod.yml`; `X-Auth-Request-*` is the `forward_auth` family and is wrong here |
| 403 on `/ops/backup` or `/telemetry/errors` | Authenticated but not admin: `PLATFORM_ADMIN_OWNERS` is empty, or does not contain the caller's email exactly as the header carries it |
| 404 on a conversation or workbook that exists | It belongs to another owner. Scoping returns 404, not a filtered row — that is intended |
| Empty sidebar and 404 everywhere after enabling identity | The rows carry the pre-cutover owner. Run `ai-svc/scripts/remap_owner.py OLD NEW --apply` |
| Site unreachable while `$COMPOSE ps` shows backend and frontend healthy | Caddy is down. `$COMPOSE logs caddy`: "server block without any key" means a site address resolved empty — check `HOST` and `DEV_HOST`, remembering that `NAME=` is not the same as omitting `NAME` |
| Login redirect never returns | The Google client's authorised redirect URI does not match `https://<HOST>/oauth2/callback`. `$COMPOSE logs oauth2-proxy` |
| `/api/ready` answers the two-byte `OK` | The request never reached the backend — oauth2-proxy served its own `/ready`. The probe `handle` blocks must stay above `/api/*` in the Caddyfile |
| `/ready` 503 with `libreoffice_missing` | No `soffice` in the image, or `PLATFORM_PHPP_SOFFICE_BIN` points nowhere. The `exact_recalc` lane is unavailable until it resolves; rebuild the backend image |
| `/ready` 503 with `rag_store_unavailable` | The Qdrant store could not be opened: missing from the image, or a second process holds it. There must be exactly one backend worker |
| `backup_offsite_unconfigured` / `backup_offsite_failing` on `/api/health` | The two `PLATFORM_BACKUP_*` lines are absent, or the push exited non-zero — an unset `PLATFORM_BACKUP_REMOTE` refuses by design |
| Backend `OOMKilled` while compiling a workbook | One session needs ~3.9 GiB. Confirm `PLATFORM_PHPP_MAX_SESSIONS=1`, check `free -h` and `docker stats`, and give the machine more memory rather than more workers |
| GHCR pull "unauthorized" | Re-run `docker login ghcr.io` on the host with a token carrying `read:packages` |

## The local container gate

The canonical full backend gate — the `slow` tests included — runs in a container so that it does
not inherit the machine it is launched from:

```bash
docker compose -f infra/gate.compose.yml run --rm --build gate
```

It mounts the working tree read-only at `/repo`, so there is no hand-maintained list of paths to keep
in sync, and mounts the licensed workbook directory explicitly (`PLATFORM_WORKBOOK_DIR`, default
`../testdata`) because a symlink or junction is invisible through a parent mount.
`PLATFORM_REQUIRE_REAL_WORKBOOKS=1` requires the AKTUELL project workbook and fails on any unrelated
`slow` skip. Tests tied to an absent optional empty-template or Flora workbook may skip with an
explicit optional-workbook reason; record that reduced coverage. **`PLATFORM_IGNORE_DOTENV=1` is what makes it
hermetic**: `/repo` contains the developer's `ai-svc/.env`, which `app/settings.py` loads on import,
and a host-specific `PLATFORM_PHPP_SOFFICE_BIN` there makes every LibreOffice call in the container fail
while reading exactly like a regression in the recalc lane. Ignoring the file entirely is the fix;
overriding one variable leaves the shape intact for every future one.

The gate stops on its first reported test failure. It retains per-phase JUnit reports, including
failed-test details and captured logs, at
`ai-svc/phpp-graph/build/gate-reports/preflight.xml`, `serial.xml`, `grouped.xml` and
`offline.xml`. The grouped and broad phases print each test name and result as it completes.
These files are ignored build outputs; each gate run removes only those four prior reports before
it starts. Inspect the failed phase report and rerun the failing test or module alone before
another full gate.

**Not deploy steps:** `infra/arena_probe.py`, `infra/arena_latency.py`, `infra/memory_probe.py`,
`infra/checks/recalc_probe.py` and `infra/backup-push.example.sh` are one-off instruments, kept
because code comments cite them as the source of a measured setting. `infra/warm_models.py` **is**
live: the backend Dockerfile runs it to bake the encoder and reranker into the image. Everything
else under `infra/` belongs to the topology above.
