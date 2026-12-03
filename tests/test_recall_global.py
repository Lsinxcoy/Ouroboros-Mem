"""Global 5 路 RRF 召回（P1 Task 6）。"""
from ouroboros_mem import MemoryCore
from ouroboros_mem.recall.global_recall import GlobalRecall


def _src():
    return {"type": "interaction", "trust": 0.9, "session": "s"}


def test_global_routes_are_five(tmp_path):
    mem = MemoryCore(str(tmp_path / "g.db"))
    for i in range(12):
        mem.write("semantic", f"global route content {i}", _src(),
                  node_type="concept" if i % 2 == 0 else "fact",
                  importance=0.1 + i / 20.0)
    res = GlobalRecall().run(mem, __import__("ouroboros_mem.recall.contracts",
                                             fromlist=["RecallRequest"]).RecallRequest(k=5))
    assert set(res.meta["routes"]) == {"active", "long_term", "short_term",
                                       "concept", "recent"}
    assert len(res.hits) == 5


def test_global_weight_r1_wins(tmp_path):
    mem = MemoryCore(str(tmp_path / "g2.db"))
    for i in range(10):
        mem.write("semantic", f"weighted content {i}", _src(),
                  importance=0.1 + i / 10.0)
    from ouroboros_mem.recall.contracts import RecallRequest
    res = GlobalRecall().run(mem, RecallRequest(k=8,
                                                extras={"route_weights": [3.0, 1.0, 1.0, 1.0, 1.0]}))
    top_active = res.meta["routes"]["active"]["top1_in_final"]
    assert top_active is True
    assert res.meta["routes"]["active"]["candidates"] > 0
