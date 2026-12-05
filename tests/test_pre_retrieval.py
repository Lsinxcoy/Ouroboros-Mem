"""E2-6: deterministic pre-retrieval skip, with its own receipt."""

from ouroboros_mem import MemoryCore
from ouroboros_mem.provider import MemoryProvider, should_retrieve


def test_should_retrieve_rules():
    assert should_retrieve("你好")[0] is False
    assert should_retrieve("之前说过什么")[0] is True


def test_greeting_skipped(tmp_path, src_ok):
    core = MemoryCore(str(tmp_path / "m.db"), config={"prefetch_decision": True})
    provider = MemoryProvider(core, k=3)
    assert provider.prefetch("你好") == []
    ev = core.retrieval_events(limit=1)[0]
    assert ev["mode"] == "prefetch.skip"
    assert ev["skipped"] == 1


def test_history_query_retrieved(tmp_path, src_ok):
    core = MemoryCore(str(tmp_path / "m.db"), config={"prefetch_decision": True})
    core.write("semantic", "之前说过 alpha", src_ok)
    provider = MemoryProvider(core, k=3)
    hits = provider.prefetch("之前说过什么")
    assert hits
    assert core.retrieval_events(limit=1)[0]["mode"] == "query"


def test_skip_does_not_pollute_hit_rate(tmp_path, src_ok):
    core = MemoryCore(str(tmp_path / "m.db"), config={"prefetch_decision": True})
    core.write("semantic", "alpha beta", src_ok)
    provider = MemoryProvider(core, k=3)
    provider.prefetch("你好")          # skip
    provider.prefetch("alpha")         # hit
    s = core.retrieval_stats()
    assert s["n_skipped"] == 1
    assert s["n_effective"] == 1
    assert s["hit_rate"] == 1.0
