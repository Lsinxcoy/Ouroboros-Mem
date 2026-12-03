"""iterative query expansion（P1 Task 20）。"""
from ouroboros_mem import MemoryCore
from ouroboros_mem.recall.contracts import RecallRequest
from ouroboros_mem.recall.iterative import IterativeRecall


def _src():
    return {"type": "interaction", "trust": 0.9, "session": "s"}


def test_iterative_expands_terms(tmp_path):
    mem = MemoryCore(str(tmp_path / "it.db"))
    mem.write("semantic", "port 8080 config", _src())
    mem.write("semantic", "port 9090 config", _src())
    res = IterativeRecall().run(mem, RecallRequest(q="port", k=5,
                                                  extras={"rounds": 2}))
    assert res.meta["rounds"] >= 1
    assert res.meta["expanded_terms"]
    assert res.meta["budget_used"] <= 32
