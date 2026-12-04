"""harness — the four (and more) agentic patterns extracted from DeepSeek Harness,
adapted to the Passive House Copilot platform. Each module is self-contained, importable and
unit-tested; the live integration is gated by PLATFORM_HARNESS_* settings — see
docs/ai-agent.md for the contract.

Modules
-------
prompt_cacher   BodyEPromptCacher — prefix-anchored DeepSeek context caching
                (pattern 1: dsh-llm-deepseek usage accounting + KV-cache doctrine).
graph_tools     MCP graph tools — sub-tree access to the PHPP formula graph
                (pattern 2: dsh-tool-fs-search / dsh-tool-fs search-first caps).
patch_engine    deterministic anchored mutations for the graph
                (pattern 3: dsh-tool-str-replace-editor + dsh-fs-observation-policy).
eval_runner     read → act → validate loop with 200-char error feedback
                (pattern 4: dsh-agent-loop + dsh-goal-round-driver discipline),
                plus the propose_change tool adapter (F4).
"""
from __future__ import annotations

from .prompt_cacher import CacheUsage, BodyEPromptCacher
# No ``graph_dispatch``: the graph tools are dispatched by ``toolkit.dispatch``
# like every other tool, because ``graph_tools.EXECUTORS`` is merged into
# ``toolkit.EXECUTORS``. The re-export named a second dispatcher that nothing in
# ``app/`` called and that skipped ``toolkit._observe`` (F3).
from .graph_tools import TOOLS
from .patch_engine import Patch, PatchAction, PatchError, apply_patch, validate_patch
from .eval_runner import (EvalReport, EvalRunner, PROPOSE_CHANGE_SCHEMA,
                          SimulationError, feedback_for_model, propose_change)

__all__ = [
    "CacheUsage", "BodyEPromptCacher",
    "TOOLS",
    "Patch", "PatchAction", "PatchError", "apply_patch", "validate_patch",
    "EvalReport", "EvalRunner", "SimulationError", "feedback_for_model",
    "propose_change", "PROPOSE_CHANGE_SCHEMA",
]
