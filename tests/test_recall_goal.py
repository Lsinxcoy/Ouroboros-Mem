"""goal-directed 召回（P1 Task 19）。"""
from ouroboros_mem import MemoryCore
from ouroboros_mem.recall.contracts import RecallRequest
from ouroboros_mem.recall.goal_directed import GoalDirectedRecall


def _src():
    return {"type": "interaction", "trust": 0.9, "session": "s"}


def test_goal_directed_uses_goal(tmp_path):
    mem = MemoryCore(str(tmp_path / "gd.db"))
    a = mem.write("semantic", "goal item alpha", _src(),
                  structured={"goal": "修复端口"})
    b = mem.write("semantic", "goal item beta", _src(),
                  structured={"goal": "另一个目标"})
    res = GoalDirectedRecall().run(mem, RecallRequest(q="goal item", k=5,
                                                      goal="修复端口"))
    ids = [h["item"]["id"] for h in res.hits]
    assert a["id"] in ids and b["id"] not in ids
    assert res.meta["goal"] == "修复端口"
