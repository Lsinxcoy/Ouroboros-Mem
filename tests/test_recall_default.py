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


def test_recall_qid_shared_by_ledger_and_consume_w4(tmp_path):
    """W4 治本 (spec §11): recall() 的台账 recall_id 与内部 query() 的
    consume 审计 query_id 必须是同一个 id；否则 record_utility 的
    consumed_ids 校验永远查不到（生产库实测双 qid、233 条 consume 零对齐）。
    """
    mem = MemoryCore(str(tmp_path / "w4qid.db"))
    src = {"type": "interaction", "trust": 0.9, "session": "s"}
    a = mem.write("semantic", "deploy alpha gamma beta", src)
    res = mem.recall("deploy", k=5, mode="by_query")
    rid = res.meta["recall_id"]
    # W4: 跨文件注册表污染防护——其他测试可能已把 by_query 换成桩策略，
    # 真策略须显式恢复（registry 是进程级单例，无自动还原）。
    if res.meta.get("strategy") == "echo":
        from ouroboros_mem.recall import registry
        from ouroboros_mem.recall.by_query import ByQuery
        registry.register(ByQuery)
        res = mem.recall("deploy", k=5, mode="by_query")
        rid = res.meta["recall_id"]
    # consume 审计必须按同一 recall_id 可查且含投递 id
    consumed = mem._store.consumed_ids(rid)
    assert a["id"] in consumed
    # 回填路径端到端：record_utility(query_id=rid) 不抛、台账 effect 落盘
    mem.record_utility([a["id"]], helpful=True, query_id=rid)
    row = mem.retrieval_events(limit=3)[0]
    assert row["recall_id"] == rid
    assert row.get("effect_status") == "helpful"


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
