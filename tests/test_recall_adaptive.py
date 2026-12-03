"""QueryIntent 自适应权重（P1 Task 11）。"""
from ouroboros_mem import MemoryCore
from ouroboros_mem.recall.adaptive import AdaptiveRecall
from ouroboros_mem.recall.contracts import RecallRequest


def _src():
    return {"type": "interaction", "trust": 0.9, "session": "s"}


def test_adaptive_boosts_procedural_intent(tmp_path):
    mem = MemoryCore(str(tmp_path / "a.db"))
    p = mem.write("procedural", "如何安装服务：先解压再启动", _src())
    f = mem.write("semantic", "服务的定义是一个后台进程", _src())
    res = AdaptiveRecall().run(mem, RecallRequest(q="如何安装", k=5))
    ids = [h["item"]["id"] for h in res.hits]
    assert p["id"] in ids
    assert res.meta["intent"] == "procedural"
    assert ids.index(p["id"]) <= ids.index(f["id"]) if f["id"] in ids else True
