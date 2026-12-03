"""refs 因果链召回（P1 Task 13）。"""
from ouroboros_mem import MemoryCore
from ouroboros_mem.recall.causal import CausalRecall
from ouroboros_mem.recall.contracts import RecallRequest


def _src():
    return {"type": "interaction", "trust": 0.9, "session": "s"}


def test_causal_follows_causes_only(tmp_path):
    mem = MemoryCore(str(tmp_path / "c.db"))
    a = mem.write("semantic", "cause alpha unique", _src())
    b = mem.write("semantic", "cause beta", _src())
    c = mem.write("semantic", "cause gamma", _src())
    mem._store.add_ref(a["id"], b["id"], "causes", weight=0.9)
    mem._store.add_ref(b["id"], c["id"], "causes", weight=0.9)
    mem._store.add_ref(a["id"], c["id"], "related", weight=0.9)
    res = CausalRecall().run(mem, RecallRequest(q="cause alpha", k=5,
                                                extras={"deep": 2}))
    ids = {h["item"]["id"] for h in res.hits}
    assert b["id"] in ids and c["id"] in ids
    assert res.meta["causal_edges"] >= 2
