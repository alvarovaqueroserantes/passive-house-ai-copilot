# ai-svc — Passive House Copilot backend (FastAPI)

The backend serves the whole platform: it ingests a customer's PHPP workbook, compiles its
formula graph, runs the agent loop that answers questions about it, and retrieves from the Body E
knowledge corpus. Every reported KPI comes from recalculating the user's own workbook or from a
cited corpus passage — the service computes nothing it cannot attribute.

## Run

```bash
cd ai-svc
python3 -m venv .venv
.venv/bin/pip install -r requirements.lock.txt      # macOS / Linux
cp .env.example .env                                # then set DEEPSEEK_API_KEY

# macOS / Linux
.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8011 --reload --reload-dir app
# Windows
.venv/Scripts/python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8011 --reload --reload-dir app
```

`--reload-dir app` is required. A bare `--reload` also watches `.venv`, and a filesystem event on
an installed package reloads the worker into a state whose HTTP client can fail every outbound LLM
call while a fresh process works.

`requirements.lock.txt` is the pinned set; `requirements.txt` carries floors only, so two checkouts
installed from it resolve different builds. **The lock file cannot be installed on Windows** —
`uvloop` is Linux-only and its build failure aborts the whole install before anything is written.
On Windows install `requirements.txt`, then add anything missing individually at its pinned version,
comparing package *names* rather than counts. See
[../docs/development.md](../docs/development.md).

Interactive API docs: <http://127.0.0.1:8011/docs> (OpenAPI at `/openapi.json`). Every route except
`/health` and `/ready` requires a resolved owner; with no `PLATFORM_OWNER_HEADER` configured the service
runs in single-owner mode, which is the local default.

## Test

```bash
.venv/bin/python -m pytest -q                # fast inner loop (excludes the `slow` marker)
.venv/bin/python -m pytest -q -m "" -n 4     # full suite, directly — Linux or macOS only
```

The canonical full gate is the container, and it is the one to run before merging:

```bash
docker compose -f ../infra/gate.compose.yml run --rm --build gate
```

It is hermetic: it ignores a developer's `.env`, and it runs on Linux. A Windows host produces a
floor of failures from filesystem and pid semantics rather than defects, so a direct `-m ""` run
there cannot distinguish a real regression from that floor.

The `slow` marker means a test re-extracts a real PHPP workbook or drives a LibreOffice recalc. A
green fast run is not a pass.

## Where to read more

| Topic | Document |
|---|---|
| Service layout, modules, storage, jobs | [`../docs/backend.md`](../docs/backend.md) |
| HTTP routes, request/response shapes, NDJSON events | [`../docs/api.md`](../docs/api.md) |
| The agent loop, tools, evidence ledger, prompts | [`../docs/ai-agent.md`](../docs/ai-agent.md) |
| Environment setup, gates, conventions | [`../docs/development.md`](../docs/development.md) |
