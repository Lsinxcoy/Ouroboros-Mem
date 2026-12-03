"""session working state（P1 Task 16）。"""
from ouroboros_mem import MemoryCore
from ouroboros_mem.recall.contracts import RecallRequest
from ouroboros_mem.recall.state_grounded import StateGroundedRecall


def _src():
    return {"type": "interaction", "trust": 0.9, "session": "s1"}


def test_working_state_roundtrip(tmp_path):
    mem = MemoryCore(str(tmp_path / "w.db"))
    mem.update_working_state("s1", goal="修复端口", step=2,
                             state={"port": 8080})
    st = mem.get_working_state("s1")
    assert st["goal"] == "修复端口" and st["step"] == 2
    assert st["state"]["port"] == 8080


def test_state_grounded_prefers_session_items(tmp_path):
    mem = MemoryCore(str(tmp_path / "w2.db"))
    a = mem.write("semantic", "session item alpha", _src(),
                  structured={"session": "s1", "goal": "修复端口"})
    b = mem.write("semantic", "other item beta", _src(),
                  structured={"session": "s2"})
    res = StateGroundedRecall().run(mem, RecallRequest(q="item", k=5,
                                                       session="s1"))
    ids = [h["item"]["id"] for h in res.hits]
    assert a["id"] in ids and b["id"] not in ids
    assert res.meta["grounded"] is True
