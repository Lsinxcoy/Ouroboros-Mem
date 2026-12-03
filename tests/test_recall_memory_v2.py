"""memory_v2 包装（P1 Task 8）。"""
from ouroboros_mem import MemoryCore
from ouroboros_mem.recall import memory_v2 as mv2
from ouroboros_mem.recall.contracts import RecallRequest


def _src():
    return {"type": "interaction", "trust": 0.9, "session": "s"}


def test_memory_v2_has_fts_route(tmp_path):
    mem = MemoryCore(str(tmp_path / "v2.db"))
    mem.write("semantic", "端口配置 port 8080", _src())
    res = mv2.MemoryV2().run(mem, RecallRequest(q="8080", k=3))
    assert res.meta["has_fts"] is True
    assert res.meta["strategy"] == "facade-fts"


def test_memory_v2_no_fts_degrades(tmp_path):
    mem = MemoryCore(str(tmp_path / "v2b.db"))
    mem.write("semantic", "普通内容", _src())
    res = mv2.MemoryV2().run(mem, RecallRequest(q="none-lexical-term", k=3))
    assert res.meta["mode"] == "memory_v2"
    assert res.hits
