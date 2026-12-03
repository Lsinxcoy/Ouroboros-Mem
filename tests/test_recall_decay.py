"""类型化 decay 重排（P1 Task 10）。"""
from ouroboros_mem import MemoryCore
from ouroboros_mem.recall.contracts import RecallRequest
from ouroboros_mem.recall.decay import DecayRecall


def _src():
    return {"type": "interaction", "trust": 0.9, "session": "s"}


def test_decay_uses_taxonomy_weights(tmp_path):
    mem = MemoryCore(str(tmp_path / "d.db"))
    mem._clock = lambda: 0.0
    old = mem.write("semantic", "decay old memory", _src(), importance=0.8)
    mem._clock = lambda: 30 * 86400.0
    new = mem.write("semantic", "decay new memory", _src(), importance=0.8)
    res = DecayRecall().run(mem, RecallRequest(k=4))
    order = [h["item"]["id"] for h in res.hits]
    assert new["id"] in order and old["id"] in order
    assert order.index(new["id"]) < order.index(old["id"])
    old_hit = next(h for h in res.hits if h["item"]["id"] == old["id"])
    assert old_hit["breakdown"]["decay"] < 1.0
