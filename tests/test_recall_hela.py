"""Hela 图 hop 扩展（P1 Task 9）。"""
from ouroboros_mem import MemoryCore
from ouroboros_mem.recall.contracts import RecallRequest
from ouroboros_mem.recall.hela import Hela


def _src():
    return {"type": "interaction", "trust": 0.9, "session": "s"}


def test_hela_expands_one_hop(tmp_path):
    mem = MemoryCore(str(tmp_path / "h.db"))
    a = mem.write("semantic", "seed alpha unique", _src())
    b = mem.write("semantic", "neighbor beta", _src())
    c = mem.write("semantic", "far gamma", _src())
    mem._store.add_ref(a["id"], b["id"], "related", weight=0.9)
    mem._store.add_ref(b["id"], c["id"], "related", weight=0.9)
    res = Hela().run(mem, RecallRequest(q="seed alpha", k=5,
                                       extras={"hop": 1}))
    ids = {h["item"]["id"] for h in res.hits}
    assert b["id"] in ids
    b_hit = next(h for h in res.hits if h["item"]["id"] == b["id"])
    assert b_hit["breakdown"]["indirect"] is True
    assert res.meta["expanded"] >= 1


def test_hela_does_not_write_edges(tmp_path):
    mem = MemoryCore(str(tmp_path / "h2.db"))
    a = mem.write("semantic", "seed alpha unique", _src())
    b = mem.write("semantic", "neighbor beta", _src())
    mem._store.add_ref(a["id"], b["id"], "related")
    before = len(mem._store.refs_of(a["id"]))
    Hela().run(mem, RecallRequest(q="seed alpha", k=5))
    assert len(mem._store.refs_of(a["id"])) == before
