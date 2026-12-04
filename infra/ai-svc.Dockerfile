# Passive House Copilot backend — FastAPI + LibreOffice + the knowledge corpus, baked.
#
# Build context = repo root:  docker build -f infra/ai-svc.Dockerfile -t platform-api .
#
# What the previous version of this file got wrong, all of it measured on
# 2026-08-23: Python 3.12 (the project runs 3.11), `requirements.txt` (the floors)
# instead of `requirements.lock.txt` (the 71 pins the published numbers were
# measured on), port 8010 (the platform moved to 8011), root user, no health
# check — and, decisively, **no LibreOffice**, without which `shutil.which` finds
# nothing, every `evaluate_change` refuses and the whole exact_recalc lane is
# gone. It had never been built, so nothing had ever noticed.
#
# The corpus, the vector index and the two models are copied IN rather than
# fetched at boot. They are read-only and small — 53 MB of index, 17 MB of
# chunks, 1.2 GB of models — so every release carries exactly the corpus its
# recall was measured against. The alternative, a first request that downloads
# 1.2 GB from huggingface.co inside the startup lifespan, is a cold start
# measured in minutes.
#
# WHAT THIS PARAGRAPH USED TO CLAIM, AND WHY IT WAS FALSE. It said
# `retrieval_env.json` "becomes checkable instead of aspirational" and that
# "rolling back the code rolls back the corpus with it". Neither held in
# production: `infra/docker-compose.prod.yml` mounts the named volume `app_data`
# at `/srv/data`, ON TOP of everything copied below it. Docker populates an
# empty named volume from the image exactly once — on the first `up` — and never
# again, so production served the corpus that volume was created with on
# 2026-08-26 through every subsequent deploy, and a re-indexed corpus would have
# deployed NOWHERE with every gate green.
#
# The deploy now copies the four paths a re-index moves out of the image and
# into the volume, with the backend stopped because Qdrant holds an exclusive
# lock on the store. `test_the_deploy_unshadows_the_corpus_the_image_ships`
# keeps the two halves attached to each other.

# THE DEBIAN RELEASE IS NAMED, and that is the whole point of this line (W4.5).
#
# `python:3.11-slim` follows whatever Debian is current. On 2026-09-08 it
# resolved to trixie and LibreOffice 25.2.3.2 — the version every number in
# `docs/gates/libreoffice-vs-excel.md` was measured on. The day that tag rolls to
# the next release, a cache miss silently rebuilds the recalculation engine on a
# different Calc, and the platform's headline agreement figure would describe a
# binary that is no longer in the image. Naming the release makes that a
# deliberate edit instead of a Tuesday.
FROM python:3.11-slim-trixie AS base

# LibreOffice headless is the recalculation engine, not an optional extra.
# `libreoffice-calc` alone pulls the Calc filters; the fonts stop it falling
# back to a metric-incompatible substitute when it re-renders a workbook, and
# `fonts-dejavu` is the smallest set that covers the PHPP sheets.
#
# NO JRE. `default-jre-headless` pulled openjdk-21-jre-headless into every image
# this platform has ever shipped. Calc's formula engine does not use it — Java is
# Base's scripting and JDBC runtime, and nothing here opens a database or runs a
# macro, because macro-enabled workbooks are refused at upload
# (`main._WORKBOOK_EXTS`). Removed and MEASURED, not assumed: the commit that
# made this change carries the recalculation suite's before and after.
#
# THE VERSION IS NOT PINNED HERE, and that is a decision rather than an
# oversight. Debian's mirror keeps only the current point release, so
# `libreoffice-calc=4:25.2.3-2+deb13u6` builds today and fails outright the
# morning a CVE fix lands — trading a silent drift for a hard outage, on the one
# component whose absence takes the whole product down. What the platform needs
# is to KNOW when Calc changed: `phpp_bridge.recalc_canary` reports the running
# version, and `RECALC_BASELINE_VERSION` records the one the published numbers
# were measured against.
RUN apt-get update && apt-get install -y --no-install-recommends \
        libreoffice-calc \
        libreoffice-core \
        fonts-dejavu-core \
        fonts-liberation \
        curl \
    && rm -rf /var/lib/apt/lists/*

# `rclone` is here for ONE reason: `app/backup.py` calls `push_offsite()` on every
# successful pass, and without a tool to run there is nowhere for the copy to go.
# It is ~20 MB and speaks every object store, which is why the alternative — boto3
# in `requirements.lock.txt` — was rejected: that lock file is what makes the
# published retrieval numbers describe a reproducible machine, and a nightly file
# copy is not worth a dependency tree inside it.
#
# NOT `apt-get install rclone`, AND THE REASON IS A DEADLINE.
#
# Debian bookworm and trixie both ship rclone 1.60.1 (2022). On 2026-07-06
# rclone announced that Google is retiring the SHARED OAuth client ID that
# `rclone config` hands out by default — charging begins "later in 2026,
# following 90 days of notice", the ID is disabled before the notice period
# ends, and it is removed the release after. Rclone ships the warning from
# 1.74.0 onward. 1.60.1 predates all of it, so the box would have been told
# nothing: the first symptom would be `rclone sync` failing, `push_offsite`
# reporting `pushed: false`, and `/api/health` showing `backup_offsite_failing`
# — a message that names neither Google nor the deadline.
#
# The fix for the credential itself is an own OAuth client (docs/deployment.md),
# and that is an operator step. This is the other half: a version that can say
# so. Pinned, not `latest`, and verified in the same layer — rclone is Go and
# ships a static binary, but "ships a static binary" is a claim, and a claim
# about a binary is settled by running it. If it cannot run on Debian the build
# fails HERE, which is the only place finding out is cheap.
COPY --from=rclone/rclone:1.75.1 /usr/local/bin/rclone /usr/local/bin/rclone
RUN rclone version

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /srv

# ── dependencies ────────────────────────────────────────────────────────────
# The LOCK, not the floors: `requirements.txt` carries minimums, so two builds a
# week apart resolve different versions of the encoder and the reranker — and the
# retrieval numbers in data/knowledge/retrieval_env.json describe one of them.
COPY ai-svc/requirements.lock.txt ai-svc/requirements.lock.txt
RUN pip install --no-cache-dir -r ai-svc/requirements.lock.txt

# ── the models, ABOVE the source ────────────────────────────────────────────
# The encoder, the reranker and the BM25 vocabulary, warmed into the image at
# the path `settings.py` pins before fastembed is imported. Downloading these on
# first request would put a 1.2 GB fetch inside a user's first question.
#
# HERE, and not after `COPY ai-svc/`, which is where it used to be: this layer
# downloads ~1.2 GB and every edit to any Python file in the service invalidated
# it. `warm_models.py` reads THREE ENVIRONMENT VARIABLES and imports fastembed —
# it touches no file in this repository — so nothing about it needed to be
# downstream of the source. It is downstream of `pip install` because that is
# where fastembed comes from, and of nothing else.
ENV FASTEMBED_CACHE_PATH=/srv/data/knowledge/.fastembed_cache \
    HF_HOME=/srv/data/knowledge/.fastembed_cache
COPY infra/warm_models.py /tmp/warm_models.py
RUN python /tmp/warm_models.py && rm /tmp/warm_models.py \
    && chown -R 10001:10001 /srv/data/knowledge/.fastembed_cache

# ── the application ─────────────────────────────────────────────────────────
# `--chown` on every COPY, never a trailing `chown -R`: the recursive form
# rewrites every file it touches into a fresh layer, so the data half of the
# image was being stored twice.
COPY --chown=10001:10001 ai-svc/ ai-svc/
COPY --chown=10001:10001 bodye_extracted_data/ bodye_extracted_data/
# Executable loader code must NOT live under /srv/data: the production volume
# preserves its first copy and shadows subsequent image updates. Keep the same
# directory depth so the loader still resolves /srv/bodye_extracted_data correctly.
COPY --chown=10001:10001 data/load_bodye_extract.py runtime_data/load_bodye_extract.py

# ── brain B, read-only and versioned with the code ──────────────────────────
# Only what the runtime actually reads: the portable vector index, the corpus it
# was built from, and the two manifests the app reports. NOT data/knowledge/raw
# (1.5 GB of source PDFs, build-time only) and NOT the 8.8 GB of reranker
# variants the licence sweep left in the model cache.
#
# `vectors.npz` REPLACED the on-disk Qdrant directory here on 2026-09-07. The
# directory was 55 MB of tracked binary under an exclusive flock, and the lock is
# why this service could only ever run one worker: `app/rag.py` grew a private-copy
# mechanism, a reaper for abandoned copies and four degradation states to work
# around it. The archive is loaded into an in-process `:memory:` collection at boot
# instead — no lock, no copy, nothing to reap.
#
# THE TWO FILES BELOW MUST TRAVEL TOGETHER. Point `i` of the archive is line `i` of
# `chunks.jsonl`; the archive carries the digest of the corpus it was built from and
# the loader refuses a mismatch, because mismatched vectors return the NEIGHBOURING
# passage with a plausible score and a citation pointing somewhere else.
COPY --chown=10001:10001 data/knowledge/vectors.npz data/knowledge/vectors.npz
COPY --chown=10001:10001 data/knowledge/chunks.jsonl data/knowledge/chunks.jsonl
COPY --chown=10001:10001 data/knowledge/manifest.json data/knowledge/manifest.json
COPY --chown=10001:10001 data/knowledge/retrieval_env.json data/knowledge/retrieval_env.json

# ── mutable state lives on a mounted volume, never in the image ─────────────
# Two roots, because the code derives them from its own location: uploads and the
# graph cache under ai-svc/data, the database and compiled graphs under data.
# A deployment mounts ONE disk and symlinks, or mounts both paths — see
# infra/docker-compose.prod.yml, which does the latter: `app_data` at /srv/data
# and `app_uploads` at /srv/ai-svc/data.
RUN useradd --create-home --uid 10001 arx \
    && mkdir -p /srv/ai-svc/data/uploads /srv/ai-svc/data/exports \
                /srv/ai-svc/data/graph_cache /srv/data/phpp_graphs \
    && chown -R arx:arx /srv/ai-svc/data /srv/data
USER arx

# Docker does NOT derive HOME from /etc/passwd: without this it is `/`, and both
# fontconfig and soffice write caches under $HOME — denied for uid 10001, which
# turns a recalculation into a stall rather than an error.
ENV HOME=/home/arx

WORKDIR /srv/ai-svc

# Offline, ephemeral preflight used by CI and before stopping production.
COPY --chown=10001:10001 infra/checks/image_startup.py /usr/local/bin/platform-image-startup.py

# Readiness, not liveness: /ready answers 503 when LibreOffice or the corpus is
# missing, which is exactly the failure a container build makes easy.
HEALTHCHECK --interval=30s --timeout=5s --start-period=90s --retries=3 \
    CMD curl -fsS "http://127.0.0.1:${PORT:-8011}/ready" || exit 1

EXPOSE 8011

# Memory, measured rather than assumed (2026-08-24): ONE compiled PHPP graph is
# 1.38 GB resident, `phpp_brain._MAX_SESSIONS` keeps two, and the reranker is a
# further 1.04 GB. Against Render's 4 GB Pro plan that is an OOM kill mid-answer,
# so the image ships conservative ceilings and a deployment raises them when its
# machine can pay for them. `PLATFORM_RECALC_MAX_CONCURRENCY` defaulted to 6 parallel
# soffice processes, each of which copies and reopens a 10 MB workbook.
ENV PLATFORM_PHPP_MAX_SESSIONS=1 \
    PLATFORM_RECALC_MAX_CONCURRENCY=2

# One worker, deliberately: the Qdrant store is single-writer (a second worker
# silently loses the corpus) and the recalc semaphore is process-local. Scale by
# making the machine bigger, not by adding workers — see CLAUDE.md.
#
# `--timeout-graceful-shutdown 100`, because a deploy used to be a SIGKILL.
# Docker's default stop grace is 10 seconds and the measured graph compile is
# 88, so every `up -d` killed whatever was in flight: a compile died
# mid-`soffice` and reconciled to `cancelled` at the next boot, a streaming turn
# ended with no `done` event and therefore no persisted ledger. 100 s here sits
# inside the compose file's `stop_grace_period: 120s`, so uvicorn always gets to
# finish first and Docker's kill is the backstop rather than the mechanism.
# The lifespan's shutdown half drains the workbook job lane in the same window.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8011} --workers 1 --timeout-keep-alive 75 --timeout-graceful-shutdown 100"]


# ── the gate stage: the production image, plus the two things a test suite needs ──
#
# `infra/gate.compose.yml` builds THIS target, not the one above, and the
# difference is deliberately as small as it can be: a gate that runs a different
# image from the one that ships is a gate testing something else.
#
# WHY IT EXISTS. The canonical gate had a floor of false failures that had to be
# diffed against a remembered list before a real regression could be seen, which
# is the same disease as a green tick nobody asked a question:
#
#   3 errors  `test_every_infra_script_is_executable_in_git` and two
#             `_tracked_text_files()` guards shell out to `git ls-files`. There
#             is no git in the runtime image, so they raised FileNotFoundError.
#             Not a skip — an ERROR, on guards that exist precisely because the
#             executable bit slipped once and nothing noticed.
#
#   4 errors  four `slow` tests need `ai-svc/phpp-graph/build/compiled_graph.json.gz`,
#             produced by `python -m phpp.build`. It is gitignored, so a fresh
#             checkout does not have it, and nothing said so out loud. The gate
#             command builds it whenever its manifest does not match the current
#             source and workbook (`python -m phpp.build --if-stale`).
#
# `safe.directory` because /repo is mounted from the host and owned by another
# uid; without it git refuses to read the repository it is standing in and the
# three guards fail in a new way instead of the old one.
FROM base AS gate
USER root
RUN apt-get update && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/* \
    && git config --system --add safe.directory /repo \
    && git config --system --add safe.directory '*'
USER arx
