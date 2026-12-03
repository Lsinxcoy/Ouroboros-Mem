"""T07 写入路径验收（审计层编写，CC 不得修改）。"""
import pytest


def test_write_and_query_basic(mem, src_ok):
    """A1 基础：写入后能按查询召回，且分数可解释。"""
    r = mem.write("semantic", "用户偏好 Python 类型注解", src_ok)
    assert r["status"] in ("accepted", "merged")
    hits = mem.query("Python 类型注解", k=3)
    assert len(hits) >= 1
    assert hits[0]["item"]["content"] == "用户偏好 Python 类型注解"
    assert {"relevance", "recency", "importance"} <= set(hits[0]["breakdown"])


def test_dedup_by_hash(mem, src_ok):
    """同一内容两次写入必须合并，不许累积重复。"""
    a = mem.write("semantic", "同样的内容", src_ok)
    b = mem.write("semantic", "同样的内容", src_ok)
    assert b["status"] == "merged"
    assert mem.stats()["count"] == 1
    item = mem.query("同样的内容", k=1)[0]["item"]
    assert item["access_count"] >= 2


def test_conflict_creates_negative(mem, src_ok):
    """冲突不覆盖旧条目：新条目 negative=True 且有 contradicts 关系。"""
    mem.write("semantic", "服务端口是 8080", src_ok, structured={"entity": "port"})
    r = mem.write("semantic", "服务端口不是 8080", src_ok, structured={"entity": "port"})
    assert r["status"] == "conflicted"
    hits = mem.query("端口", k=5)
    assert any(h["item"]["negative"] for h in hits), "未生成负知识条目"
    assert all(h["item"]["content"] != "" for h in hits)


def test_trust_gate(mem, src_weak):
    """低可信来源：confidence ≤0.5 且强制 short 层。"""
    mem.write("semantic", "来自不可信来源的信息", src_weak)
    item = mem.query("不可信来源", k=1)[0]["item"]
    assert item["confidence"] <= 0.5
    assert item["tier"] == "short"


def test_importance_rule(mem, src_ok):
    """importance 规则分：带数字+结论词应高分；纯短文本应低分。"""
    r1 = mem.write("semantic", "准确率从 41.02% 提升到 52.3%，结论是校准必须做", src_ok)
    r2 = mem.write("semantic", "随手记", src_ok)
    assert r1["importance"] >= 0.7
    assert r2["importance"] <= 0.3


def test_kind_whitelist(mem, src_ok):
    """kind 必须在白名单内。"""
    from ouroboros_mem import UnknownKind

    with pytest.raises(UnknownKind):
        mem.write("garbage", "x", src_ok)


def test_audit_trail(mem, src_ok):
    """每次写入与删除都必须有审计记录。"""
    for i in range(3):
        mem.write("semantic", f"条目{i}", src_ok)
    mem.forget(policy="retention", dry_run=False)
    recs = mem.audit(0)
    assert len(recs) >= 4
    assert all({"ts", "action"} <= set(r) for r in recs)
