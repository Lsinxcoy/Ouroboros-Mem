"""Recall 契约、注册表和 fail-open（P1 Task 5）。"""
import pytest

from ouroboros_mem import MemoryCore
from ouroboros_mem.errors import InvalidPayload
from ouroboros_mem.recall import RecallRequest, RecallResult
from ouroboros_mem.recall import contracts, registry


def _src():
    return {"type": "interaction", "trust": 0.9, "session": "s"}


class _Echo:
    name = "by_query"
    def run(self, core, req):
        return RecallResult(hits=core.query(req.q, req.k),
                            meta={"mode": req.mode, "strategy": "echo"})

class _GlobalEcho:
    name = "global"
    def run(self, core, req):
        return RecallResult(hits=core.query(req.q, req.k),
                            meta={"mode": req.mode, "strategy": "global-echo"})


def test_unknown_mode_raises(tmp_path):
    mem = MemoryCore(str(tmp_path / "r.db"))
    with pytest.raises(InvalidPayload):
        mem.recall("x", mode="not-a-mode")


def test_default_mode_by_query_when_q(tmp_path, monkeypatch):
    mem = MemoryCore(str(tmp_path / "r2.db"))
    registry.register(_Echo)
    try:
        res = mem.recall("hello")
        assert res.meta["mode"] == "by_query"
        assert res.meta["strategy"] == "echo"
    finally:
        # 还原真策略：registry 是进程级单例，桩会污染同进程其它文件
        from ouroboros_mem.recall.by_query import ByQuery
        registry.register(ByQuery)
    assert res.meta["mode"] == "by_query"


def test_default_mode_global_when_empty_q(tmp_path, monkeypatch):
    mem = MemoryCore(str(tmp_path / "r3.db"))
    registry.register(_GlobalEcho)
    try:
        res = mem.recall("")
        assert res.meta["mode"] == "global"
        assert res.meta["strategy"] == "global-echo"
    finally:
        from ouroboros_mem.recall.global_recall import GlobalRecall
        registry.register(GlobalRecall)
    assert res.meta["mode"] == "global"


def test_strategy_exception_falls_back_to_query(tmp_path):
    mem = MemoryCore(str(tmp_path / "r4.db"))
    mem.write("semantic", "fallback query content", _src())

    class _Boom:
        name = "global"
        def run(self, core, req):
            raise RuntimeError("boom")

    registry.register(_Boom)
    try:
        res = mem.recall("fallback", mode="global")
        assert res.meta["degraded"] is True
        assert any(h["item"]["content"] == "fallback query content" for h in res.hits)
    finally:
        from ouroboros_mem.recall.global_recall import GlobalRecall
        registry.register(GlobalRecall)


def test_aliases_map_mother_names():
    for name in ("recall", "recall_by_query", "query_memory_v2", "recall_with_hela",
                 "recall_with_decay", "recall_adaptive", "recall_diverse",
                 "recall_causal", "recall_confident", "recall_beam",
                 "recall_state_grounded", "recall_generative",
                 "recall_with_evidence", "recall_goal_directed", "recall_iterative"):
        assert registry.canonical_mode(name) in {
            "global", "by_query", "memory_v2", "hela", "decay", "adaptive",
            "diverse", "causal", "confident", "beam", "state_grounded",
            "generative", "evidence", "goal_directed", "iterative",
        }
