# app/harness — agentic patterns

Self-contained modules implementing agent-loop patterns the platform uses: prompt-cache
anchoring, read-only graph tools, deterministic patching, and a propose→validate eval loop.
Each is unit-tested under `ai-svc/tests/test_harness_*.py`. See
[`../../../docs/ai-agent.md`](../../../docs/ai-agent.md) for how they fit the agent loop.

## Modules

| Module | What it owns |
|---|---|
| `prompt_cacher.py` | `BodyEPromptCacher` — byte-stable prompt envelope, append-only history, disjoint cache-hit accounting, prefix fingerprints |
| `graph_tools.py` | Five read-only workbook-graph tools (`get_node_neighbors`, `query_passivhaus_metric`, `get_thermal_bridge_data`, `search_nodes`, `trace_cell`) with total/truncated reporting; `READ_ONLY` names them all |
| `patch_engine.py` | Deterministic anchored mutations: unique target, `expect_old` anchor, observed apply, verified write, truncated errors |
| `eval_runner.py` | `EvalRunner` — read → act → validate loop (validate → calculate → rules → deterministic feedback); exports `propose_change` and `PROPOSE_CHANGE_SCHEMA` |
| `prune.py` | Deterministic head/tail tool-result pruning (`PRUNE_HEAD_CHARS` 4096, `PRUNE_TAIL_CHARS` 1024, marker), no LLM call |

## Flags and wiring

Each capability is gated by a setting in `app/settings.py`, all defaulting on.

| Flag | Covers | Wired at |
|---|---|---|
| `PLATFORM_HARNESS_CACHE_ANCHOR` | prompt cache anchor | `brain._cache_setup` → `BodyEPromptCacher.build_anchor`; per-round drift via `BodyEPromptCacher.full_fingerprint` in `brain.stream_reply`; ratio reported as `cache_hit_ratio` in the `done` event's usage |
| `PLATFORM_HARNESS_GRAPH_TOOLS` | the five graph tools | `tool_schemas` extends `TOOLS` from `graph_tools.TOOLS`; `toolkit` merges `graph_tools.EXECUTORS`; `mcp_server` reads `graph_tools.READ_ONLY` |
| `PLATFORM_HARNESS_PROPOSE_CHANGE` | patch + eval loop | `toolkit` binds `EXECUTORS["propose_change"]` to `eval_runner.propose_change`; the schema is added in `tool_schemas` under the same flag |

`tests/test_harness_registration.py` asserts the registration by tool name.

## One hard rule

**Nothing in this package may import `app.tool_schemas` at module scope.** `tool_schemas` imports
`harness.graph_tools` under a default-on flag and appends the flag-gated schemas *below* that
import, so at that moment `tool_schemas.TOOLS` holds only part of the catalogue — anything
validating the registry from here would silently check a subset and pass forever.

## Quick start

```python
from app.harness import BodyEPromptCacher, EvalRunner, Patch, PatchAction

cacher = BodyEPromptCacher()
anchor = cacher.build_anchor(tools=TOOLS, graph_brief=brief)   # once per turn
cacher.record(round_usage)
cacher.report()          # {"cached": ..., "cache_hit_ratio": ..., "warn": bool}

runner = EvalRunner()    # calc/rules injectable; defaults use app/toolkit
report = runner.run(Patch(action="SET_LEVER", target="wall_u", value=0.15), session)
report.feedback           # "OK — applied and verified: ...", or
                          # "MEASURED, DOES NOT PASS (...) — applied and verified: ..."
                          # when the recalculation verified and a criterion did not
                          # clear, or "REJECTED — <reason>" when nothing was measured
report.measured           # the line between an answer and a refusal — NOT `ok`
```

## Test

```bash
cd ai-svc && .venv/bin/python -m pytest tests/test_harness_*.py -q   # Windows: .venv\Scripts\python.exe
```
