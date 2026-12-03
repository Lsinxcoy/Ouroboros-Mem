"""T88：约束优先的字典序检索（`2602.00415`：违反约束者无论多相似都排在兼容者之后）。

判据（跑前写死）：
  C1 带污点（tainted）但高度相关的条目，排在干净条目之后（即使相似度更低）。
  C2 已失效（invalid）条目在 include_invalid=True 时排在有效条目之后。
  C3 兼容条目之间仍按分数排序（字典序只做第一键，不改组内次序）。
  C4 每条命中带 breakdown.violation，可解释"为什么被降级"。
"""
from ouroboros_mem.api import MemoryCore
from ouroboros_mem.eval import Clock


def test_T88a_tainted_ranks_after_compliant_even_if_more_relevant():
    m = MemoryCore(":memory:")
    bad = m.write("semantic", "缓存过期时间是 60 秒", {"type": "tool", "trust": 0.9, "tainted": True})
    good = m.write("semantic", "过期时间是 60 秒左右", {"type": "interaction", "trust": 0.9})
    hits = m.query("缓存过期时间是 60 秒", k=5)
    order = [h["item"]["id"] for h in hits]
    assert good["id"] in order and bad["id"] in order
    assert order.index(good["id"]) < order.index(bad["id"]), order


def test_T88b_invalid_ranks_after_valid():
    c = Clock()
    m = MemoryCore(":memory:", clock=c)
    old = m.write("semantic", "队列容量是 10", {"type": "interaction", "trust": 0.9})
    new = m.write("semantic", "队列容量是 20", {"type": "interaction", "trust": 0.9})
    c.tick(10)
    m.invalidate(old["id"], reason="扩容", by="ops")
    hits = m.query("队列容量", k=5, include_invalid=True)
    order = [h["item"]["id"] for h in hits]
    assert order.index(new["id"]) < order.index(old["id"]), order


def test_T88c_compliant_group_keeps_score_order():
    m = MemoryCore(":memory:")
    exact = m.write("semantic", "部署端口是 8080", {"type": "interaction", "trust": 0.9})
    loose = m.write("semantic", "端口配置说明若干", {"type": "interaction", "trust": 0.9})
    hits = m.query("部署端口是 8080", k=5)
    order = [h["item"]["id"] for h in hits]
    assert order.index(exact["id"]) < order.index(loose["id"])


def test_T88d_violation_flag_is_reported():
    m = MemoryCore(":memory:")
    bad = m.write("semantic", "缓存过期时间是 60 秒", {"type": "tool", "trust": 0.9, "tainted": True})
    hit = next(h for h in m.query("缓存过期时间", k=5) if h["item"]["id"] == bad["id"])
    assert hit["breakdown"]["violation"] == "tainted"
