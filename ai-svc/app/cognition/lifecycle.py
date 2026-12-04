"""Lifecycle operations for the cognition stores.

The stores own process-local SQLite connections. Stop accepting work and wait for
in-flight jobs before closing them; this module is called from the app lifespan.
"""
from __future__ import annotations

import logging

from . import (bindings, causal, consolidation, context_shadow, event_memory,
               experience, meta_graph, optimization, research, supervisor,
               task_graph, temporal)

log = logging.getLogger(__name__)

_CLOSERS = (
    ("cognition.bindings", bindings.close),
    ("cognition.causal", causal.close),
    ("cognition.consolidation", consolidation.close),
    ("cognition.context_shadow", context_shadow.close),
    ("cognition.event_memory", event_memory.close),
    ("cognition.experience", experience.close),
    ("cognition.meta_graph", meta_graph.close),
    ("cognition.optimization", optimization.close),
    ("cognition.research", research.close),
    ("cognition.supervisor", supervisor.close),
    ("cognition.task_graph", task_graph.close),
    ("cognition.temporal", temporal.close),
)


def close_stores(*, jobs_quiesced: bool) -> bool:
    """Close each store after jobs quiesce; one broken connection cannot skip peers."""
    if not jobs_quiesced:
        log.warning("leaving cognitive stores open because jobs did not quiesce")
        return False
    for name, close in _CLOSERS:
        try:
            close()
        except Exception:  # noqa: BLE001 — shutdown must keep going
            log.warning("could not close cognitive store %s", name, exc_info=True)
    return True
