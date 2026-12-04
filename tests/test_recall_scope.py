from ouroboros_mem.api import MemoryCore

import pytest
from ouroboros_mem.recall import registry
from ouroboros_mem.recall.by_query import ByQuery
from ouroboros_mem.recall.global_recall import GlobalRecall


@pytest.fixture(autouse=True)
def _pin_real_strategies():
    before = dict(registry.STRATEGIES)
    registry.STRATEGIES["by_query"] = ByQuery
    registry.STRATEGIES["global"] = GlobalRecall
    try:
        yield
    finally:
        registry.STRATEGIES.clear()
        registry.STRATEGIES.update(before)


def test_recall_scope_filters_candidates(tmp_path):
    core = MemoryCore(str(tmp_path / "m.db"))
    core.write(
        "semantic",
        "user alpha",
        source={"type": "interaction", "trust": 0.9},
        scope="user",
    )
    core.write(
        "semantic",
        "project alpha",
        source={"type": "interaction", "trust": 0.9},
    )

    hits = core.recall("alpha", k=10, scope="user").hits

    assert [h["item"]["content"] for h in hits] == ["user alpha"]


def test_recall_without_scope_still_returns_both(tmp_path):
    core = MemoryCore(str(tmp_path / "m.db"))
    core.write("semantic", "user alpha", source={"type": "interaction", "trust": 0.9}, scope="user")
    core.write("semantic", "project alpha", source={"type": "interaction", "trust": 0.9})

    hits = core.recall("alpha", k=10).hits

    assert {h["item"]["content"] for h in hits} >= {"user alpha", "project alpha"}
