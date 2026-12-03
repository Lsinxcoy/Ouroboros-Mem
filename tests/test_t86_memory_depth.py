"""T86：记忆深度（`2606.26806`：表层 / 情节 / 语义 / 目标）。

判据（跑前写死）：
  C1 四档可判：surface / episodic / semantic / goal。
  C2 写入即分类（不是检索时猜）。
  C3 检索可按深度过滤（单档或多档）。
  C4 默认长事实归 semantic。
"""
from ouroboros_mem.api import MemoryCore
from ouroboros_mem.rules import depth_of


def _core():
    return MemoryCore(":memory:")


def test_T86a_depth_classification():
    assert depth_of("semantic", "短", source_type="interaction") == "surface"
    assert depth_of("episodic", "一次会话复盘", source_type="interaction") == "episodic"
    assert depth_of("reflective", "应该先做结构再做功能", source_type="inference") == "goal"
    assert depth_of("metric", "吞吐 87", source_type="system") == "goal"


def test_T86b_write_stores_depth():
    m = _core()
    a = m.write("episodic", "第 3 轮会话：完成了挂载", {"type": "interaction", "trust": 0.9})
    assert m._store.get(a["id"])["depth"] == "episodic"


def test_T86c_query_filters_by_depth():
    m = _core()
    ep = m.write("episodic", "第 3 轮会话：完成了挂载", {"type": "interaction", "trust": 0.9})
    se = m.write("semantic", "挂载流程是 先 spec 再 attach", {"type": "interaction", "trust": 0.9})
    goals = m.write("reflective", "挂载之后才允许进入循环", {"type": "interference", "trust": 0.8})
    hits = m.query("挂载", k=5, filters={"depth": "episodic"})
    ids = [h["item"]["id"] for h in hits]
    assert ep["id"] in ids and se["id"] not in ids and goals["id"] not in ids
    multi = m.query("挂载", k=5, filters={"depth": ["episodic", "goal"]})
    ids2 = [h["item"]["id"] for h in multi]
    assert ep["id"] in ids2 and goals["id"] in ids2 and se["id"] not in ids2


def test_T86d_long_fact_defaults_to_semantic():
    m = _core()
    w = m.write("semantic", "挂载流程是 先 spec 再 attach，最后跑回归", {"type": "interaction", "trust": 0.9})
    assert m._store.get(w["id"])["depth"] == "semantic"
