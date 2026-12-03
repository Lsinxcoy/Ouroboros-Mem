"""DPP 组内重排（P1 Task 12）。"""
from ouroboros_mem import MemoryCore
from ouroboros_mem.recall.contracts import RecallRequest
from ouroboros_mem.recall.diverse import DiverseRecall


def _src():
    return {"type": "interaction", "trust": 0.9, "session": "s"}


def test_diverse_keeps_ids_and_reranks(tmp_path):
    mem = MemoryCore(str(tmp_path / "dv.db"))
    for i in range(8):
        mem.write("semantic", f"diverse content {i} " + ("same" if i % 2 else "diff"),
                  _src(), importance=0.5)
    base = __import__("ouroboros_mem.recall.global_recall",
                      fromlist=["GlobalRecall"]).GlobalRecall().run(
        mem, RecallRequest(k=10))
    res = DiverseRecall().run(mem, RecallRequest(k=10))
    assert {h["item"]["id"] for h in res.hits} == {h["item"]["id"] for h in base.hits}
    assert res.meta["diversity_applied"] is True
