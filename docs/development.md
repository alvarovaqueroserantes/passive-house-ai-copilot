# Development

How to get the stack running, which gates exist, and the conventions this repository holds
you to. For production operations and the deploy pipeline see [deployment.md](deployment.md).

## Prerequisites

| Tool | Version | Where it is pinned | Why |
|---|---|---|---|
| Python | 3.11 | `infra/ai-svc.Dockerfile` (`python:3.11-slim`), `.github/workflows/ci.yml`, `ai-svc/requirements.txt` header | The backend and the PHPP graph library |
| Node.js | 22 | `infra/web.Dockerfile` (`node:22-slim`), `.github/workflows/ci.yml`, `web/package.json` (`engines.node >=22`) | Next.js frontend. The runtime image is `output: "standalone"` — `node server.js`, not `next start` |
| LibreOffice | any recent headless build with Calc | `infra/ai-svc.Dockerfile` installs `libreoffice-calc` + `libreoffice-core` + `default-jre-headless` | The recalculation engine. Without a `soffice` binary every `evaluate_change` refuses and `/ready` reports `libreoffice_missing` |
| Docker | with Compose v2 | `infra/gate.compose.yml` | The canonical full backend gate runs in a container |

LibreOffice is located by `PLATFORM_PHPP_SOFFICE_BIN` (`ai-svc/app/settings.py`). Leave it
**absent** to search `PATH` for `soffice`; set it only when the binary is somewhere `PATH`
does not reach.

## First-time setup

```bash
git clone user-fac2de@example.com:alvarovaqueroserantes/phcopilot.git
cd phcopilot

# backend
cd ai-svc
python -m venv .venv
.venv/bin/pip install --upgrade pip          # Windows: .venv/Scripts/python.exe -m pip
.venv/bin/pip install -r requirements.txt
cp .env.example .env

# frontend
cd ../web
npm install
```

### `requirements.txt` versus `requirements.lock.txt`

`ai-svc/requirements.txt` carries **floors** (`fastapi>=0.110`), so two checkouts a week
apart resolve different builds — including different encoder and reranker versions, which
the retrieval numbers in `data/knowledge/retrieval_env.json` were measured against.
`ai-svc/requirements.lock.txt` carries **72 exact pins**. CI, the container image and the
gate all install the lock; use it whenever you need to reproduce a measured number.

### The lock is universal

`requirements.lock.txt` is compiled with environment markers, so ONE file installs on
Linux and on Windows:

```bash
uv pip compile requirements.txt --universal --python-version 3.11 --no-upgrade -o requirements.lock.txt
```

`--no-upgrade` is load-bearing. Without it a fresh resolve moved 15 transitive pins —
`openai` 3.2.0 → 3.10.0 under the LLM client, `huggingface-hub` 1.27 → 1.30 under the
retrieval stack whose recall is a measured number. With it the recompile changes markers
and nothing else: measured 2026-09-09 over what actually installs on cp311/linux, **0
versions moved**, `fastembed 0.8.0` and `qdrant-client 1.19.0` (pinned by
`retrieval_env.json`) untouched, and the only difference is `execnet`, which `pytest-xdist`
brings. `uv` is a developer tool: it is not in the image, there is no `pyproject.toml`, and
CI, the gate and the Dockerfile all still run `pip install -r`.

It used to say a Windows install **cannot complete**, because `uvloop` is Linux-only and its
build failure aborted the whole file. `uvloop` now carries
`; platform_python_implementation != 'PyPy' and sys_platform != 'cygwin' and sys_platform !=
'win32'`, and nine other packages carry markers of their own. Measured on this machine: a
clean `python -m venv` plus `pip install -r requirements.lock.txt` **exits 0**, every module
the CI guard imports loads, the PDF library is present, and `GET /health` returns 200.

Two packages were in the lock and **not** in `requirements.txt`, so the file could not be
recompiled from itself without losing them — found by doing exactly that: the PDF library,
whose import in `file_processing.py` is guarded and therefore degrades silently, and
`pytest-xdist`, which is what the full gate's two-worker offline phase needs. Both are declared now.

The PDF library is **`pypdfium2`** (BSD-3-Clause/Apache-2.0) since X7.4 on 2026-09-11, not
`pymupdf` (AGPL-or-commercial), because `ai-svc/` is the artefact that gets distributed.
Measured over eleven real PDFs before the swap: 11/11 identical page counts, 99.0% of the
words, the same metadata fields, 0.91 s against 1.07 s. `pymupdf` is still required by
`data/rag/requirements-ingest.txt` — `ingest_criteria_tables.py` needs its `find_tables()`
and the course ingests need `get_text("blocks")`, neither of which pypdfium2 has — and that
pipeline runs offline and is not distributed. The swap was caught as incomplete by the CI
import guard above, which was the last place in the repository still naming `fitz`.

When checking whether a venv is satisfied, **compare package names, not counts**. A venv can
report the same total while holding a different set — the symptom is a `ModuleNotFoundError`
at boot, not a mismatched number.

### What a developer must set in `.env`

Read `ai-svc/.env.example` — never `ai-svc/.env`, which is gitignored and holds real keys.
On a laptop only one value matters: **`DEEPSEEK_API_KEY`**, the agent loop's LLM. Without it
the copilot degrades with a clear message and the rest of the backend works unaffected.
`ANTHROPIC_API_KEY` is offline corpus ingestion only, never used at request time.
Everything else in `.env.example` is commented out on purpose; leave it that way unless you
are changing behaviour deliberately (see the `NAME=` rule under
[Code conventions](#code-conventions)).

## Running the stack

Two processes, two terminals:

```bash
# backend — http://127.0.0.1:8011
cd ai-svc && .venv/bin/python -m uvicorn app.main:app \
  --host 127.0.0.1 --port 8011 --reload --reload-dir app
#   Windows: .venv/Scripts/python.exe -m uvicorn app.main:app ...

# frontend — http://127.0.0.1:3001
cd web && npm run dev
```

Ports are `:3001` (web) and `:8011` (API) because an unrelated PHPP checkout occupies
`:3000`/`:8010`. `npm run dev` hard-codes `-p 3001 -H 127.0.0.1`.

`--reload-dir app` is **required**, not a nicety: bare `--reload` also watches `.venv`, and
a spurious filesystem event under `site-packages` reloads the worker into a state whose
outbound HTTP resolver fails every LLM call while a fresh process works.

**Never edit `ai-svc/app/` while a test or a live probe is running.** The worker reloads on
every save and wipes in-process state — compiled graph sessions, the carry cache — mid-run.

## Repository layout

| Path | What it is | Doc |
|---|---|---|
| `ai-svc/app/` | FastAPI backend: routes, settings, identity, stores | [backend.md](backend.md), [api.md](api.md) |
| `ai-svc/app/brain.py`, `tool_schemas.py`, `toolkit.py`, `tool_spec.py` | The agent loop and its tool catalogue | [ai-agent.md](ai-agent.md) |
| `ai-svc/app/cognition/` | The cognitive control plane: typed tasks, evidence contracts, the operator algebra | [cognitive-contracts.md](cognitive-contracts.md) |
| `ai-svc/app/rag.py`, `data/rag/`, `data/knowledge/` | Retrieval, corpus, vector index | [rag.md](rag.md) |
| `ai-svc/phpp-graph/` | The workbook formula-DAG library and recalculation | [phpp-graph.md](phpp-graph.md) |
| `ai-svc/app/engine.py` | ISO 52016-1 engine — live behind four REST routes, but no agent tool reaches it | [physics-engine.md](physics-engine.md) |
| `body_e_extracted_data/`, `data/` | Datasets, corpus, migrations | [data.md](data.md) |
| `web/src/` | Next.js frontend (`app/`, `components/`, `lib/`) | [frontend.md](frontend.md) |
| `infra/` | Dockerfiles, compose files, Caddy, gate | [deployment.md](deployment.md) |
| `ai-svc/scripts/` | Operator and maintenance scripts | — |

Tests live in four places:

| Path | Runner |
|---|---|
| `ai-svc/tests/` | pytest — the platform's own suite |
| `ai-svc/phpp-graph/tests/` | pytest — the graph sub-project, including the only end-to-end exercise of `recalc.recalc_and_merge` |
| `web/src/**/*.test.{ts,tsx}` | vitest — unit tests, colocated with the modules |
| `web/tests/smoke.spec.ts` | Playwright — browser smoke against live servers |

## Test suites

### Backend fast loop

```bash
cd ai-svc && .venv/bin/python -m pytest -q -n 4 --dist=loadgroup
#   Windows: .venv/Scripts/python.exe -m pytest -q -n 4 --dist=loadgroup
```

`ai-svc/pytest.ini` excludes `slow`, `agent_eval` and `serial_perf` from the fast loop. The
`slow` tests re-extract a real PHPP workbook or drive a LibreOffice recalculation; they account
for the large majority of the suite's wall clock and **must** run before a merge. The `agent_eval` tests spend real money
against a real provider and must **not** run in a gate at all. Strict wall-clock guards use
`serial_perf` so xdist workers do not distort their timing; the canonical gate runs them in
an isolated process before the broader tests.

Counted 2026-09-25 with `pytest --collect-only -q -m ""` from `ai-svc/`: **7,685** tests
collected across both test roots. The split changes as tests are added; do not hard-code a
fast/slow breakdown into another workflow or document.

Use the fast loop for prompt, tool and agent iteration. **A green fast run is not a pass.**
The ordinary fast suite can use four xdist workers. The licensed-workbook gate runs
its grouped workbook cases in one fresh process, then runs the broad offline tests with
two xdist workers. Retrieval is not a gate phase; it runs in its own lane (see below). Four
workers previously OOM-killed;
both three-worker and two-worker monolithic offline runs were controlled-stopped as
memory approached the 12 GiB cgroup limit. The latest two-worker stop was near 39%
and 11.5 GiB, with no test failure and no OOM event. The implicated modules passed
**36/36 in 6:18** with two workers at about **5.8 GiB peak**. The isolated real-workbook
KPI group passed **10/10 in 3:40** at about **1.8 GiB peak**. These focused results support
the new process boundary, but the complete gate still must measure the broad phase's
runtime and memory before its schedule is called green.

Also from `pytest.ini`:

- `testpaths = tests phpp-graph/tests` — both suites, always. Adding a testpath and
  forgetting to mark its slow modules is a known way to lose the fast loop.
- `pythonpath = . phpp-graph` — supplies the import roots from any rootdir, so
  `from phpp import ...` works without running pytest from inside `phpp-graph/`.
- `markers` — `slow` means "minutes, not seconds": a real-workbook extraction, a
  LibreOffice recalculation, or the retrieval evaluation. `serial_perf` keeps strict timing
  checks out of xdist runs and executes them in the isolated full-gate phase.

### Impact-selected inner loop

GitHub Actions uses `pytest-testmon` to select tests for changes confined to production Python
modules under `ai-svc/app/` or `ai-svc/phpp-graph/phpp/`. Tests, fixtures, configuration modules,
and other non-production paths are excluded from that safe set. Its coverage map is cached by
Linux runner, Python version, and locked test dependencies. A map is valid only when its
metadata matches the Python/Testmon/Coverage versions and current `dev` base revision, and is
at most eight days old. The first run without a valid map runs the full fast suite and builds
one. The map is data about test-to-source execution, not a replacement for test code.

Frontend/documentation-only diffs skip backend pytest because the frontend and documentation
checks still run. The selector falls back to the full fast suite when a diff changes tests,
fixtures, pytest configuration, dependencies, data, CI, or any other path; when Git cannot
produce a trusted diff; when the cache is unreadable or stale; or when impact analysis finds no tests.
Only trusted pushes to `dev` and the scheduled full-fast workflow write the shared cache; PR
jobs can read the base map but cannot replace it. Both run with the repo's existing four-worker
cap. A weekly workflow runs the complete fast suite without deselection, prints the 30 slowest
tests, refreshes that map, and catches selection drift. The per-change job prints the 20 slowest
selected tests. Both paths keep the existing fast markers, so neither claims to cover the
licensed-workbook `slow` tests or paid provider evaluations.

Every pytest invocation from `scripts/test_impact.py` uses `-x`: after the first failure,
pytest stops scheduling more tests (xdist workers already running an item may finish that item).
The CI job then fails before saving the test-impact cache. It writes
`ai-svc/phpp-graph/build/gate-reports/fast-suite.xml`; failed Actions runs retain that JUnit report
as a downloadable artifact for 14 days, alongside the step log and traceback. The local canonical
gate also writes a separate report per stage and stops before later stages when one fails.

For a local inner loop, install the test-only dependency after `requirements.lock.txt` and run
the helper from `ai-svc/`:

```bash
.venv/bin/pip install -r requirements-test-impact.txt
.venv/bin/python scripts/test_impact.py local --base origin/dev
# Windows PowerShell:
.venv/Scripts/python.exe scripts/test_impact.py local --base origin/dev
```

The helper's first run without a baseline intentionally runs the fast suite and records one.
The canonical release gate remains the container command below; it includes the licensed
workbook tests and must still pass before release.

The selector only changes the fast backend job; it does not shorten the licensed-workbook
gate or the hosted retrieval benchmark. It follows pytest's default exclusions, including
`serial_perf`; those timing guards remain in the isolated canonical gate. On 2026-09-25, the
first full-fast fallback on the
new selector took 9:59 and exposed one slow-route rate-limit test failure, so it saved no
time and produced no reusable coverage map. That failure and its focused repair are recorded
in [HANDOFF.md](HANDOFF.md). The selector can first show a reduction after a successful
full-fast run writes its baseline and a later change is confined to safe application modules.

### Local GPU retrieval lane

CUDA only accelerates the RAG encoder and cross-encoder. Workbook parsing, LibreOffice
recalculation, Python assertions and most of the full suite stay CPU-bound, so the full
workbook gate remains a CPU/xdist run. The GPU lane is a separate local retrieval check;
the application and production lock continue to default to CPU.

On the Windows NVIDIA development machine, create the isolated GPU environment from
`ai-svc/` (the script installs the locked backend dependencies and replaces the CPU
FastEmbed/ONNX Runtime pair with the GPU pair):

```powershell
cd ai-svc
.\scripts\setup_gpu_test_env.ps1
$env:PLATFORM_RAG_DEVICE = "cuda"
$env:FASTEMBED_CACHE_PATH = Join-Path $env:TEMP "platform-fastembed-cache"
New-Item -ItemType Directory -Path $env:FASTEMBED_CACHE_PATH -Force | Out-Null
$env:PLATFORM_RAG_EVAL_OUTPUT = Join-Path $env:TEMP "platform-rag-gpu-hits.json"
.\.venv-gpu\Scripts\python.exe -m pytest tests/test_retrieval_gate.py -m "" -s -q
```

The dedicated environment pins FastEmbed GPU 0.8.0 and ONNX Runtime GPU 1.29.0, whose
CUDA 13 build matches the RTX 5070 machine's CUDA 13.1-capable driver. CUDA mode checks
that ONNX Runtime exposes the CUDA provider and that both initialized inference sessions
actually activate it; a missing runtime or CPU fallback fails loudly. The hits output
goes to the temp directory, leaving the committed CPU retrieval baseline unchanged.
The first run may still download the model weights. Do not run multiple GPU retrieval
gates concurrently on this 8 GiB card.

The isolated `ai-svc/.venv-gpu` is local test tooling and must not enter Docker images.
The Docker context now excludes `**/.venv-*`: a local build context fell from 2.24 GB
to 67.34 MB after this correction. The runtime image still contains its intentional
1.2 GB CPU model cache, but not the developer's CUDA wheels or virtual environment.

On Windows, point `FASTEMBED_CACHE_PATH` at a short writable path as above. The default
cache is under `data/knowledge/.fastembed_cache`; a long worktree path can prevent the
Hub from creating download staging files. Without Windows Developer Mode, Hugging Face
may warn that it cannot create symlinks and store duplicate model files instead; this is
a disk-space warning, not a CPU fallback. CUDA mode still fails if either initialized
inference session does not report `CUDAExecutionProvider`.

Measured on 2026-09-26 with the RTX 5070: the complete GPU retrieval gate passed 9 tests
in 3:20, scoring 109 queries at recall@6 0.81 and MRR 0.645 with every category and
per-question rank unchanged from the frozen reranked reference. A CPU diagnostic of the first 18
certification queries took 8:14 and returned the same ranks and category score (14/18,
MRR 0.430); it was intentionally stopped after that category, so it is not a full CPU
gate result. The GPU completed those 18 in 1:27 including its first-query CUDA/model
initialization (the remaining 17 averaged 1.05 s each). This confirms the local retrieval
lane benefits from GPU after warm-up; it does not shorten the workbook gate.

To measure the dev host's current **first-stage-only** profile, set
`PLATFORM_RAG_RERANK=0` and keep CUDA enabled:

```powershell
$env:PLATFORM_RAG_RERANK = "0"
$env:PLATFORM_RAG_DEVICE = "cuda"
$env:FASTEMBED_CACHE_PATH = Join-Path $env:TEMP "platform-fastembed-cache"
$env:PLATFORM_RAG_EVAL_OUTPUT = Join-Path $env:TEMP "platform-rag-gpu-first-stage-hits.json"
.\.venv-gpu\Scripts\python.exe -m pytest tests/test_retrieval_gate.py -m "" -s -q
```

Measured on 2026-09-26 against the same 109 scored queries: first-stage only returned
recall@6 **75/109 (0.6881)** and MRR **0.5102** in 59 seconds. This just meets its
configured aggregate floors (75/109 and 0.50). Seven gate assertions passed and two
comparison assertions failed: the per-question and per-category checks compare against
`retrieval_hits.json`, which records the reranked run. Against that reranked reference
(88/109, MRR 0.6446), first-stage only fixed 5 misses, lost 18 previously retrieved
answers and demoted 24 more; net recall fell by 13 questions and MRR by 0.134, while
seven categories lost answers. On these paired GPU runs the reranker-off pass took 59 s
vs 3:20 with reranking (about 3.4x faster); this is a single measured comparison, not a
stable latency budget. This is not a regression in
the default reranked CI lane, but it is measured evidence that the current dev setting
serves materially weaker retrieval with almost no aggregate margin. Do not overwrite the
reranked frozen vector to make the first-stage run green. If both profiles remain
supported, give each a separately frozen rank vector and keep the no-swap checks within
its own profile; keep the weaker dev profile out of production until the reranker is
enabled under a measured memory limit or its quality trade-off is explicitly accepted.

To run the same retrieval gate on CPU, use the regular `.venv` and leave
`PLATFORM_RAG_DEVICE` unset (or set it to `cpu`). Compare the gate duration and per-query
times before treating the GPU as a speedup; the GPU path preserves the same recall,
MRR, category and per-question assertions.

### Backend full gate

The full gate includes the `slow` workbook and recalc tests, excludes serial timing probes from
parallel workers, and omits the provider-live `agent_eval` and `jev_live` tests. The **canonical way
to run it is the container**:

```bash
docker compose -f infra/gate.compose.yml run --rm --build gate
```

On Windows, run `infra/run-gate.ps1` from a Git worktree. Docker cannot follow the
Windows absolute path stored in that worktree's `.git` pointer, so the wrapper mounts
the worktree-specific and shared Git directories read-only and points Git at their
Linux container paths. The full gate refreshes its image. After a failure, rerun only
the affected test or module against the same licensed-workbook and Git setup:

```powershell
.\infra\run-gate.ps1 -PytestArgs @(
  "tests/test_infra_deploy_guards.py::test_every_infra_script_is_executable_in_git"
)
```

Focused runs add `-x`, override the fast-loop default to include `slow` tests while excluding
the paid `agent_eval` and `jev_live` markers, disable pytest's cache on the read-only source
mount, and write captured output to the ignored `ai-svc/phpp-graph/build/gate-reports/focused.xml`.
Pass `-Build` only if Python/test dependencies in the gate image changed. Fix the first
reported failure, prove it with the focused run, then restart the full gate once; do not
wait for later tests to report their own symptoms.

It mounts the whole working tree read-only at `/repo` (so there is no hand-maintained list
of paths to keep in sync), mounts the licensed workbook directory explicitly
(`PLATFORM_WORKBOOK_DIR`, default `../testdata`), and sets `PLATFORM_REQUIRE_REAL_WORKBOOKS=1`.
The project AKTUELL workbook is required: its absence aborts collection. The empty template
and Flora workbook are optional; when absent, only tests that explicitly identify the
missing optional workbook may skip. Any other `slow` skip fails the gate. Adding the
optional files restores their coverage without changing the command. The gate also sets
`PLATFORM_IGNORE_DOTENV=1` so the container does not load the developer's `ai-svc/.env`. That
last flag is what makes the gate hermetic: a gate that inherits a laptop is not a gate.
The two real-template export tests resolve workbooks from `PLATFORM_PHPP_WORKBOOK_DIR` and carry the
`slow` marker. They run when their optional template is present and report identified skips in
reduced mode. They share the serial `phpp_export` group because exporting recalculates the saved workbook through
LibreOffice, a single-writer resource.
The full gate has four ordered phases: the deploy/environment guard module runs first,
then `serial_perf` without xdist,
then grouped non-retrieval `xdist_group` tests in a fresh process, the broad offline suite with two
`pytest-xdist` workers and `--dist=loadgroup`. The `retrieval_eval` 109-query CPU evaluation is not
a gate phase; it runs in its own lane (`.github/workflows/retrieval-nightly.yml` on
matching `dev` pushes and on demand). This checks cheap infrastructure assumptions before workbook
compilation and the long suite, keeps strict latency guards isolated, releases workbook caches before
the broad phase. Each phase uses `-x`, and the shell uses `set -e`:
the first failure prints its traceback and captured logs, then prevents every later phase from
starting. The grouped and broad phases print each test name and result as it completes, leaving a
last-progress marker in the console log if a resource stop interrupts the phase. With xdist, at most two already-running tests may finish
before pytest stops scheduling work. JUnit reports with failure details and captured logs go to the ignored
`ai-svc/phpp-graph/build/gate-reports/preflight.xml`, `serial.xml`, `grouped.xml` and `offline.xml`;
the next canonical run clears those four reports at startup. Inspect the failure report and
rerun that test or module in isolation before another full gate.

### Historical timing and resource stops before the exact-head completion

On 2026-09-27 the three non-serial offline selectors collected **10 grouped non-retrieval tests**,
**7,673 broad tests** and **9 retrieval tests** (7,692 total); the `serial_perf` checks run in their
own earlier phase, and provider-live tests remain outside the gate by design. Actual phase reports
also include documented collection skips, so their JUnit test totals differ slightly from these
selector counts.
The real-workbook KPI subset passed **10/10 in 3:40**, at about **1.8 GiB peak**. Before the marker
split, the combined grouped phase passed those 10 KPI cases, then spent about 36 minutes on its first
retrieval assertion while CPU-active, at about **5.5 GiB peak** and with cgroup OOM counters at zero.
It was deliberately stopped without a test result or final grouped JUnit; this is a scheduling stop,
neither a pass nor a test failure. Under the new ordering the retrieval assertions run after the
broad suite, so a broad regression fails earlier and retrieval writes `retrieval.xml` when reached.
The two-worker monolithic offline phase had separately been stopped near **39% and 11.5 GiB** with no
test failure or OOM event. The isolated process boundary is intended to release these caches before
the broad phase. The later exact-head completion below supersedes these incomplete runs.
Any memory-limit intervention is a resource stop, not a test failure.

On 2026-09-26 the parallel run completed in 2:10:57 without OOM (7,642 passed, 28 skipped,
sampled peak 10.65 GiB); three timing probes failed there and the isolated phase passed
7 tests with 1 skip in 6:00. That run was not the canonical ordered gate and its timing failures
were subsequently isolated into the serial phase.

On `dev` SHA `1ae12d0`, push CI and the dev deployment succeeded; CI reported **7,393 passed,
40 skipped, 0 failed in 12:49**. The canonical preflight passed **57/57 in 5.43 s**, and
`serial_perf` passed **9 tests, 1 skipped in 508.84 s**. The two-worker monolithic offline attempt
was deliberately stopped near **39% and 11.5 GiB of 12 GiB**; it had no reported test failure,
and cgroup OOM counters were zero. The real-workbook KPI group passed **10/10 in 3:40** when run
alone, at about **1.8 GiB peak**. The complete grouped and broad offline phases were pending at this
historical checkpoint; the exact-head result below closes that status for SHA `56ad069`.

The first local attempt on `39332f0` plus uncommitted review changes used the old command without
fail-fast and was manually interrupted after its first reported failure. The change-plan call
measured 2,426 ms against its 2,000 ms ceiling while that worker logged a 705 s PHPP compile; the
run ended after 52:22 with 1 failure, 848 passed and 13 skipped. A later serial-first attempt used
`-x` and stopped before the parallel phase, at 2,099 ms (1 failed, 1 skipped, 7,671 deselected in
429 s). That showed the timing failure was not explained solely by parallel workers.

Profiling located the cold cost in `resolve_input.build_protection_model`: the plan reads only a
few cells, but the old builder indexed every unlocked cell in all 42 workbook sheets first. The
model now indexes a sheet's unlocked cells when a verdict needs that sheet; `summary()` still
materializes the complete map. On the licensed project workbook, the builder plus four cell checks
took 0.447 s and the full summary still counted 150,681 unlocked cells. The targeted
`change_plan` guard passed 1/1 in 3:23 including session compilation, and the fast tests in
`test_resolve_input.py` plus `test_change_plan.py` passed 48/48. The matching `kpi_breakdown` probe
also passed in the post-fix serial phase. That complete phase finished **9 passed, 1 skipped,
0 failed in 10:41**; its JUnit report is `ai-svc/phpp-graph/build/gate-reports/serial.xml`.
Additional post-fix workbook checks passed **3/3 in 6:56**: the 50-target no-formula-write fuzz
gate, real-workbook N50 resolution and template-workbook refusal. The offline parallel phase then
ran once and stopped as designed at its first failure: after **59:43**, it reported **1 failed,
2,555 passed, 1 skipped** (32% complete). `test_every_infra_script_is_executable_in_git` could
not read the checkout's tracked modes because the Windows worktree's `.git` pointer names an
absolute Windows path that the Linux container cannot resolve. This is a local Git-metadata mount
issue, not evidence of a production-code regression. `infra/run-gate.ps1` now mounts both Git
directories read-only; the four Git-inspection guards passed **4/4 in 5.02s** through that wrapper.
The corrected mount resolved this local Git-metadata issue. The exact-head canonical result below
includes the full offline phase; this stopped attempt is retained as history, not current status.

### Historical five-phase result — `56ad069` (2026-09-27)

The full five-phase Linux gate ran once with `PLATFORM_REQUIRE_REAL_WORKBOOKS=1` and the licensed workbook
mount visible. All phases passed: preflight **57/57**; isolated performance **10 passed, 1 skipped**;
grouped **12 passed, 1 skipped**; broad offline **7,660 passed, 11 skipped**; retrieval **9 passed,
1 skipped**. Total: **7,748 passed, 14 skipped, 0 failed**. The broad phase took **1:13:02** and
retrieval **39:37**. JUnit for each phase and captured logs are in the ignored
`ai-svc/phpp-graph/build/gate-reports/` directory. The 14 skips are reported by name and reason in
those XML files; the real-workbook requirement was active.

The retrieval phase used the reranker on CPU and scored **88/109 recall@6 = 0.81** (95% CI
**0.72–0.87**), MRR **0.645**, with one documented Dutch corpus gap excluded. All retrieval
regression checks passed. The full gate is on `56ad069`; the review follow-up is `4de26f7` and tightens
the public TLS posture check while updating operational documentation. The focused deploy-guard suite
passed **58/58**, current-head PR CI passed (**7,393 passed, 38 skipped, 0 failed**), documentation
references passed (**262 checked, 0 broken**), and the `4de26f7` dev deployment passed its strict
public certificate posture check. See [deployment.md](deployment.md) for the exact run links and the
remaining authenticated-flow and restore evidence gaps.

The container command above is canonical. A direct run from `ai-svc/` must use the same
four phases and licensed-workbook environment; run these selectors in order:

```bash
.venv/bin/python -m pytest -q -x tests/test_infra_deploy_guards.py
.venv/bin/python -m pytest -q -x -m "serial_perf"
.venv/bin/python -m pytest -v -x -m "xdist_group and not retrieval_eval and not serial_perf and not agent_eval and not jev_live"
.venv/bin/python -m pytest -v -x -m "not serial_perf and not agent_eval and not jev_live and not xdist_group" -n 2 --dist=loadgroup
# Windows: .venv/Scripts/python.exe with the same arguments.
```

The retrieval check is a separate run after changes that can move corpus recall:
`.venv/bin/python -m pytest -q tests/test_retrieval_gate.py -m "" -s`.

**Its floor of false failures is zero, and it was seven.** Until 2026-09-07 a run reported three
failures and four errors that were nothing to do with the code, so a reader had to diff the result
against a remembered list before a real regression was visible — the same disease as a green tick
nobody asked a question. What each was, and what closed it:

| Was | Why | Closed by |
|---|---|---|
| 2 failures in `test_notify_and_offsite.py` | `infra/backup-push.sh` was CRLF in the working tree. Git stores LF, the gate mounts the *working tree*, and the container's bash dies on `$'
'` | The file restored to LF, plus a guard that no tracked `.sh` may be CRLF |
| 3 errors on the `git ls-files` guards | The runtime image has no `git`, so three guards raised `FileNotFoundError` rather than running — including the one that exists because an executable bit slipped once | A `gate` build stage: the production image plus `git`, selected with `build.target` |
| 4 errors on `slow` tests needing the compiled graph | `ai-svc/phpp-graph/build/compiled_graph.json.gz` is gitignored, so a fresh checkout does not have it, and nothing said so | The gate builds it (~73 s) into a bind-mounted `build/` — the only writable path in the read-only tree — whenever its manifest does not match (below) |

The build directory is a **bind**, not a tmpfs, and that was a correction: a tmpfs hides an artefact
the developer's tree already has, so a machine that had paid the 73 s once would pay it again every
run.

**A bind reuses only what its manifest vouches for.** Until 2026-10-01 the step ran only when
`compiled_graph.json.gz` was missing, so the host's copy was trusted on existence: a checkout gating
the dev→main promotion held one compiled on 2026-08-13 (13,362,547 bytes; a fresh build is
13,537,610) from a `phpp/` package last changed on 2026-09-28. The gate now runs
`python -m phpp.build --if-stale` on every run. It compares `build/build_manifest.json` — the sha256
of every `.py` file in `ai-svc/phpp-graph/phpp/`, the reference workbook's sha256, the `openpyxl`
version and `build_manifest.SCHEMA` — with what a build would read now, and checks each artefact's
recorded sha256, so a hand-copied or recalculated graph beside an old manifest is refused too. Any
mismatch rebuilds **both** `compiled_graph.json.gz` and `knowledge.json.gz` and rewrites the
manifest; a match costs the hashing, not the 73 s. A forced build (`python -m phpp.build`, no flag)
also writes the manifest, so a graph built by hand is reused by the next gate. Bump `SCHEMA` when
something outside `phpp/*.py` changes what the build writes. `test_infra_deploy_guards.py` (the
preflight) fails if the gate can reach its suite without that check.

Run it on Linux or inside the container, **not on a Windows host**. A Windows run produces
a floor of failures from filesystem and pid semantics rather than defects, and a real
regression cannot be distinguished from that floor without a known-good failure list.

If you run it directly instead:

```bash
cd ai-svc && .venv/bin/python -m pytest -q -x -m "serial_perf"
cd ai-svc && .venv/bin/python -m pytest -v -x -m "xdist_group and not retrieval_eval and not serial_perf and not agent_eval and not jev_live"
cd ai-svc && .venv/bin/python -m pytest -v -x -m "not serial_perf and not agent_eval and not jev_live and not xdist_group" -n 2 --dist=loadgroup
cd ai-svc && .venv/bin/python -m pytest -v -x -m "retrieval_eval and not agent_eval and not jev_live"
```

The grouped phase is serial so related module-scoped fixtures share one expensive evaluation;
the broad remainder uses `-n 2` within the measured container limit (`mem_limit: 12g` in
`infra/gate.compose.yml`). Four workers OOM-killed on the 2026-09-25 full gate. Do not raise
fan-out until a complete current-head run measures safe headroom.

### Jev provider check

The offline decision suites run in the ordinary backend gate. A paid provider
check is separate and requires the SDK's exact `TYPESAFE_API_KEY` environment
name plus `PLATFORM_JEV_LIVE=1`:

```bash
cd ai-svc
PLATFORM_JEV_LIVE=1 .venv/bin/python -m pytest -q tests/test_jev_live.py -m "" -s
```

On Windows PowerShell, set those process variables and use
`ai-svc/.venv/Scripts/python.exe`. The probe calls the pinned model ten times,
writes the gitignored `ai-svc/jev_live_run.json`, and reports provider
availability, rule agreement, confidence and latency. It does not establish
accuracy; human labels and a representative shadow population are separate
gates in [HANDOFF.md](HANDOFF.md). `PLATFORM_JEV_ENABLED` is not required for the
probe. Production shadow requires that flag and an explicit Compose mapping of
the key and settings; see [deployment.md](deployment.md).

### Frontend

```bash
cd web
npx tsc --noEmit && npx next build && npx vitest run
npx vitest run --coverage        # coverage table
```

All three are the unit gate and CI runs all three. `web/vitest.config.mts` supplies the
`@` → `./src` alias, the `jsdom` environment and `vitest.setup.ts`; it must stay a `.mts`
file, and `setupFiles` must keep calling React Testing Library's `cleanup` — without it
queries find nodes rendered by earlier tests and fail without an error. Test-story detail
belongs to [frontend.md](frontend.md).

```bash
cd web && npx playwright test
```

The Playwright smoke suite needs **both servers already running** (`:3001` and `:8011`) and
a compiled workbook; `web/playwright.config.ts` deliberately starts no servers and sets
`retries: 0`. It drives the live backend, so **it writes into the live database** — there
is a single local instance, and row counts move when you run it.

#### Isolated browser run with Docker Desktop

For a reproducible run on Windows, use the disposable E2E target instead of the two-process
setup above:

```powershell
./infra/run-e2e.ps1
```

`infra/docker-compose.e2e.yml` builds the same backend/frontend images used by the shipped
stack, exposes only `localhost:8011` and `localhost:3001`, disables OAuth only inside this
loopback target, and seeds **named disposable volumes** from read-only copies of the local
registry, compiled graphs and workbook blobs. It never reads `infra/.env.dev`, joins the
production Docker network, or writes the host database. `-Keep` leaves the target running
for inspection; otherwise the script removes only the E2E containers and volumes when the
suite finishes. If `ai-svc/.env` exists, its provider credentials are injected at runtime
for the real reasoning/search checks; they are never copied into an image. The shared VPS
target remains `infra/docker-compose.dev.yml` and still requires its own OAuth credentials.

### RAG retrieval evaluation

```bash
cd ai-svc && .venv/bin/python ../data/rag/eval.py
```

**Stop the backend first**: the Qdrant store is single-writer, and a second process sees
`store_available: false`. The harness prints its own gate verdict
(`gate (recall@k>=…, MRR>=…): PASS|FAIL`); the current thresholds and measured scores are
in [rag.md](rag.md). It needs the encoder and reranker (~1.2 GB, not in the repo), which is
why CI cannot run it.

### Documentation gate

```bash
python ai-svc/scripts/check_doc_references.py
python ai-svc/scripts/check_doc_references.py --list-fragile
```

CI runs it. It is the only gate that reads prose, and it checks four things:

1. Every path under `docs/`, `infra/`, `.claude/`, `body_e_extracted_data/` or
   `data/knowledge/` ending in `.md` or `.json`, referenced from any tracked file, resolves
   to a file that exists.
2. Line-number citations are within the cited file's actual range — a citation is falsified
   by an *edit*, not only by a move.
3. Prose-label references (a document named by what it is rather than where it is) are
   inventoried and printed, never enforced.
4. Every live Markdown document that says what `PLATFORM_OWNER_HEADER` equals names the value
   the production deployment sets. The expected value is read out of
   `infra/docker-compose.prod.yml`, so a proxy migration moves the target instead of
   falsifying the gate. A document that opens with a SUPERSEDED heading declares itself
   history and is exempt; every exemption taken is printed rather than applied silently.

The accepted citation syntax is the house format, listed in the module docstring under
`ACCEPTED SYNTAX`:

```
path/to/doc.md, line 875
path/to/doc.md, lines 1743-1863      (hyphen, en-dash, em-dash, or "to"/"through")
path/to/doc.md, lines 5, 9, 20-30    (comma / semicolon / "and" lists)
path/to/doc.md:875
path/to/doc.md:1743-1863
```

Forms such as `line 875 of x.md`, `x.md#L1743` and `x.md (lines 1-10)` are deliberately not
checked. **Prefer a path with no line number**: it cannot go stale. If you need a citation
shape that is not on the list, add it to the gate first.

## Test conventions

**Isolation is enforced, not hoped for.** `ai-svc/conftest.py` sits at the rootdir so it
covers both entries of `testpaths` and any ad-hoc `pytest <path>`. An autouse
function-scoped fixture repoints the database, the uploads directory, the graph cache
(`phpp_brain._CACHE_DIR`) and the lazily-pinned async engine per test. A second, independent
defence closes the case a conftest cannot reach: `conversations.guard_production_db` refuses
to open the live database once `PLATFORM_TESTING` or `PYTEST_CURRENT_TEST` is set, or once
`sys.argv[0]` says the interpreter was hand-run (`python -c`, a pipe, a REPL). Neither
defence sees a plain `python script.py`, and neither should — that is the server's own
path, so **export `PLATFORM_DB_PATH` before running a script by hand.**

**A test must be able to fail.** Break the behaviour on purpose, confirm the test goes red
for the right reason, then restore it. A green test that was never asked a question looks
identical to a passing one.

**Never build an object the production path cannot produce.** A hand-assembled SDK exception
envelope, a payload shape no route emits, a fixture with a field the wire never carries —
such a test cannot fail. Construct inputs through the same code production uses.

**Tests named `DEFECT:` assert current wrong behaviour deliberately.** When you fix the
behaviour, **invert the assertion; never delete the test**. They live in
`web/src/components/conversation/citation-parse.test.tsx` and, in Python,
`ai-svc/tests/test_harness_graph_tools_total.py`, `ai-svc/tests/test_mediated_continuation.py`
and `ai-svc/tests/test_derivation.py`. Count them rather than trusting prose:
`grep -rc 'it("DEFECT' web/src/components/conversation/citation-parse.test.tsx` and
`grep -rn DEFECT ai-svc/tests/`.

**Single-writer resources.** Qdrant takes one writer; LibreOffice recalculations contend the
same way. Do not run the full gate and live `/ask` probes at once, and stop the backend
before the RAG evaluation.

**When you mark a test `slow`,** check that nothing in the fast suite depended on a cache it
warmed — the `verified_baseline` LRU in `app/phpp_graph_eval.py` is the known trap. The fast
test must pass standalone.

## Code conventions

- **`ai-svc/app/settings.py` is where the environment should be read.** Add a knob there with
  the reason in the comment above it; never call `os.environ` from a route or a tool. It is a
  rule rather than a description: thirteen modules read `os.environ` directly today, and
  [backend.md](backend.md) lists them and the variables they own.
- **`NAME=` is not the same as omitting `NAME`.** python-dotenv puts the key in the
  environment with the value `""`, and a bare `os.environ.get(name, default)` fires its
  default only when the key is *absent*. A blank assignment therefore means "use the empty
  string", which for several variables is a working, silent, wrong configuration. `settings.py`
  normalises blank to absent for the variables it declares; the modules above get no such
  protection. Comment a variable out instead of blanking it. The
  same asymmetry runs the other way in `infra/`: Compose's `${VAR:-}` fires on unset *or*
  empty and therefore sets the key, while Caddy's `{$VAR:default}` fires only when the
  variable is absent — so a default belongs where it survives being set.
- **A new agent tool needs four things:** a schema in `app/tool_schemas.py`, an executor in
  `app/toolkit.py`, a spec in the matching group module under `app/tool_specs/`, and the
  wiring assertion in
  `ai-svc/tests/test_wave2_wiring.py`, which pins the registry count as a literal *and* as
  an identity across all three — `n == n` stays green when a tool vanishes from both sides
  at once. See [ai-agent.md](ai-agent.md).
- **One writer per file.** Concurrent sessions share this working tree. Say which files you
  are touching, and never run `git reset`, `git checkout .` or `git stash` over files you
  did not create; run `git status` first. For genuinely parallel write-work use
  `git worktree add`.
- **Never commit `*.xlsx`.** `.gitignore` excludes workbooks (with a narrow exception under
  `body_e_extracted_data/`) and `.gitattributes` marks them binary. Licensed PHPP workbooks
  live in the gitignored `testdata/` directory and must never reach an image or the remote.
- **`.gitattributes` forces LF** (`* text=auto eol=lf`) on every clone and every OS. Shell
  scripts checked out CRLF are unrunnable on the server they are copied to, and a CRLF
  corpus file breaks the byte-identity the tracked index depends on. Do not override it with
  a local `core.autocrlf`. Tracked `infra/**/*.sh` must also keep its executable bit.

## Branching and shipping

Work on a branch, open a PR into `dev`, validate the integrated `dev` commit, then create a
short-lived `release/*` branch at that commit and open its PR into `main`. Do not make `dev`
the PR head: automatic head-branch deletion could remove the long-lived branch. The main
push runs the same-SHA CI prerequisite before images are built or published.

- **A push to `main` deploys production automatically** — see [deployment.md](deployment.md).
  Treat it as the human checkpoint it is.
- **Never force-push.** History carries client PII and stays as it is.
- Run `gh auth switch --user alvarovaqueroserantes` before pushing. Several accounts may be logged in
  and `gh` serves git whichever one is active; pushing under the wrong one 404s as
  "repo not found".
- **Commit and push only when asked.** If you are on `main`, branch first.
- Scan every diff for keys before committing, including in innocuous-looking files. CI runs
  a gitleaks secret scan, but it is the second line of defence, not the first.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `ModuleNotFoundError` after a lock change | The venv drifted from `requirements.lock.txt`. A matching package *count* proves nothing — diff the names. `pip install -r requirements.lock.txt` completes on Windows since the lock became universal (§ The lock is universal) |
| `/ready` returns 503 with `libreoffice_missing` | No `soffice` on `PATH`, or `PLATFORM_PHPP_SOFFICE_BIN` is set to a path that does not exist — or set to empty, which is not the default. The `exact_recalc` lane is unavailable until it resolves |
| `/ready` returns 503 with `rag_store_unavailable` | The shipped `data/knowledge/vectors.npz` is missing or rejected; if the service falls back to an on-disk Qdrant store, check `data/knowledge/vectors/` for absence or a lock held by another process |
| `store_available: false` in a script | Contention, not corruption — a second process (usually the running backend) holds the single-writer store. Stop it, or set `PLATFORM_RAG_VECTORS_PRIVATE_COPY` to read from a per-process copy |
| A workbook answers from stale numbers, or a graph looks wrong after an upgrade | Stale compiled graph. Clear the cache directories (`ai-svc/data/graph_cache/`, `data/phpp_graphs/`) and let the next request recompile — expect a cold compile measured in tens of seconds |
| Port already in use on `:8011` or `:3001` | An orphaned worker from an earlier run or another worktree. Find and stop it; a leftover uvicorn also holds `arx.sqlite3-wal` and the Qdrant `.lock`, which blocks deletes and reports nothing useful in its command line |
| `git worktree remove` or `rm -rf` fails on `node_modules` (Windows) | Paths over `MAX_PATH`, reported misleadingly as "used by another process". Empty the tree first (`robocopy <empty-dir> <target> /MIR`), then delete the root — and stop any server running from that worktree |
| `/health` is green but requests 400 | `PLATFORM_ALLOWED_HOSTS` does not cover the `Host:` header being sent. IP hosts are always allowed, so a loopback probe stays green while a named host fails |
