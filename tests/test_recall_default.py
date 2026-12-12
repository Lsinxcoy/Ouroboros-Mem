"""默认路径裁决：未通过 A/B 前不改旧 query（P5 Task 24）。"""
from ouroboros_mem import MemoryCore
from ouroboros_mem.eval import run_recall_ab


def _src():
    return {"type": "interaction", "trust": 0.9, "session": "s"}


def test_recall_auto_routing_w1(tmp_path):
    """W1 (spec §11): mode=None 自动路由——空 q→global，有 goal→goal_directed，
    有 session+working_state→state_grounded，长 query→iterative，否则 by_query。
    显式 mode 优先。选择结果可观测（res.meta mode）。"""
    mem = MemoryCore(str(tmp_path / "w1.db"))
    a = mem.write("semantic", "deploy alpha gamma beta", _src())
    assert mem.recall("", mode=None).meta["mode"] == "global"
    assert mem.recall("deploy", mode=None, goal="ship it").meta["mode"] == "goal_directed"
    ws = {"session": "s"}
    assert mem.recall("deploy", mode=None, session="s",
                      working_state=ws).meta["mode"] == "state_grounded"
    long_q = " ".join(["word%d" % i for i in range(9)])
    assert mem.recall(long_q, mode=None).meta["mode"] == "iterative"
    assert mem.recall("deploy", mode=None).meta["mode"] == "by_query"
    # explicit mode always wins (behavior unchanged)
    assert mem.recall("deploy", mode="global").meta["mode"] == "global"
    assert a["id"]


def test_old_query_is_still_default_and_unchanged(tmp_path):
    mem = MemoryCore(str(tmp_path / "def.db"))
    a = mem.write("semantic", "default query alpha 8080", _src())
    b = mem.write("semantic", "default query beta 9090", _src())
    old = mem.query("default query", k=5, track=False, review_budget=0)
    new = mem.recall("default query", k=5)
    assert new.meta["mode"] == "by_query"
    assert {h["item"]["id"] for h in old} >= {a["id"], b["id"]}
    ab = run_recall_ab(mem, [{"q": "default query", "expected": a["id"]}],
                       modes=["by_query"])
    assert ab["changed_default"] is False
