"""G3: provider prefetch 空查询走 global 视图位（显式分支，不靠自动路由顺带命中）。

非空查询路径逐字不变：关槽仍 by_query、开槽仍 mode=None。
"""
from ouroboros_mem import MemoryCore
from integrations.hermes_memory_provider import OuroborosMemoryProvider


def _prov_with_core(db_path, slot_on=False):
    p = OuroborosMemoryProvider()
    p._core = MemoryCore(db_path)
    p._session_id = "sess-g3"
    p._primary = True
    p._use_hybrid_v2 = False
    p._embedder = None
    p._slot_config = {"recall_auto_context": True} if slot_on else {}
    p._pending_utility = None
    p._last_recall_count = None
    p._metrics_path = None
    return p


def _capture(p):
    calls = []
    orig = p._core.recall

    def wrapped(q="", k=8, **kw):
        calls.append((q, k, dict(kw)))
        return orig(q, k=k, **kw)

    p._core.recall = wrapped
    return calls


def test_prefetch_empty_query_uses_global_view(tmp_path):
    p = _prov_with_core(str(tmp_path / "g.db"))
    p._core.write("semantic", "deploy friday alpha",
                  {"type": "interaction", "trust": 0.9, "session": "s"})
    calls = _capture(p)
    p.prefetch("", session_id="sess-g3")
    assert calls, "empty query should still hit the view slot"
    assert calls[0][2].get("mode") == "global"


def test_prefetch_normal_query_unchanged(tmp_path):
    p = _prov_with_core(str(tmp_path / "n.db"))
    p._core.write("semantic", "deploy friday alpha",
                  {"type": "interaction", "trust": 0.9, "session": "s"})
    calls = _capture(p)
    p.prefetch("deploy", session_id="sess-g3")
    assert calls and calls[0][2].get("mode") == "by_query"
