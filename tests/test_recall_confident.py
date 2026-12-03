"""四级置信度标签（P1 Task 14）。"""
from ouroboros_mem import MemoryCore
from ouroboros_mem.recall.confident import ConfidentRecall
from ouroboros_mem.recall.contracts import RecallRequest


def _src():
    return {"type": "interaction", "trust": 0.9, "session": "s"}


def test_confident_levels(tmp_path):
    mem = MemoryCore(str(tmp_path / "cf.db"))
    hi = mem.write("semantic", "confident high", _src(), importance=0.95)
    lo = mem.write("semantic", "confident low", _src(), importance=0.1)
    res = ConfidentRecall().run(mem, RecallRequest(k=5))
    labels = {h["item"]["id"]: h["breakdown"]["confidence_level"] for h in res.hits}
    assert labels[hi["id"]] == "high"
    assert labels[lo["id"]] == "abstain"
