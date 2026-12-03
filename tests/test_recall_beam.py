"""beam 权重 0.5/0.3/0.2（bigram 代理，无 embedding）。"""
from ouroboros_mem import MemoryCore
from ouroboros_mem.recall.beam import BeamRecall
from ouroboros_mem.recall.contracts import RecallRequest


def _src():
    return {"type": "interaction", "trust": 0.9, "session": "s"}


def test_beam_weights_and_proxy(tmp_path):
    mem = MemoryCore(str(tmp_path / "b.db"))
    a = mem.write("semantic", "beam target alpha", _src(), importance=0.2)
    mem.write("semantic", "unrelated beta", _src(), importance=0.9)
    res = BeamRecall().run(mem, RecallRequest(q="beam target", k=3))
    assert res.hits[0]["item"]["id"] == a["id"]
    assert res.meta["proxy"] is True
    assert res.meta["weights"] == [0.5, 0.3, 0.2]
