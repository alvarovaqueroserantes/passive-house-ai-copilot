from __future__ import annotations

from app.cognition import lifecycle


EXPECTED_STORES = (
    "cognition.bindings",
    "cognition.causal",
    "cognition.consolidation",
    "cognition.context_shadow",
    "cognition.event_memory",
    "cognition.experience",
    "cognition.meta_graph",
    "cognition.optimization",
    "cognition.research",
    "cognition.supervisor",
    "cognition.task_graph",
    "cognition.temporal",
)


def test_shutdown_closes_each_store_only_after_jobs_quiesce(monkeypatch, caplog):
    configured = tuple(name for name, _ in lifecycle._CLOSERS)
    assert configured == EXPECTED_STORES

    calls: list[str] = []

    def closer(name: str):
        def close() -> None:
            calls.append(name)
            if name == "cognition.causal":
                raise OSError("test close failure")
        return close

    monkeypatch.setattr(
        lifecycle,
        "_CLOSERS",
        tuple((name, closer(name)) for name in configured),
    )

    assert lifecycle.close_stores(jobs_quiesced=False) is False
    assert calls == []

    assert lifecycle.close_stores(jobs_quiesced=True) is True
    assert calls == list(EXPECTED_STORES)
    assert "cognition.causal" in caplog.text
