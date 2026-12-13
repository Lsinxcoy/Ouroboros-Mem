"""S1: iterative 触发口径修正（中英混排）。

现行触发 `len(_q.split()) >= 8` 对中文无空格查询恒不成立（spec S1）。
新口径（槽 `iterative_long_min` 开时）：英文词数 + 中文 2-gram 数 >= 8；
关槽时逐字现行（split()>=8）。阈值经槽位可调，默认 8。
"""
from ouroboros_mem import MemoryCore


def _src():
    return {"type": "interaction", "trust": 0.9, "session": "s1"}


def _core(tmp_path, name, slots=None):
    m = MemoryCore(str(tmp_path / name))
    m.write("episodic", "部署流程必须先停母巢再启动服务", _src())
    m.write("episodic", "部署窗口统一在周五晚上八点", _src())
    if slots:
        m._config.update(slots)
    return m


def test_long_chinese_query_routes_iterative_when_slot_on(tmp_path):
    m = _core(tmp_path, "s1a.db", {"iterative_long_min": 8})
    q = "部署流程必须先停母巢再启动服务然后验证三项检查清单内容"
    r = m.recall(q, k=5, mode=None)
    meta = r.meta or {}
    # 自动路由选中 iterative 档：canonical mode 记 iterative、台账 mode=recall:iterative
    assert meta.get("mode") == "iterative", meta


def test_short_chinese_query_stays_by_query_when_slot_on(tmp_path):
    m = _core(tmp_path, "s1b.db", {"iterative_long_min": 8})
    r = m.recall("部署流程", k=5, mode=None)
    assert (r.meta or {}).get("mode") == "by_query", r.meta


def test_slot_off_keeps_legacy_split_rule(tmp_path):
    # 槽关（默认）: 中文长串 split() 只有 1 个词 -> 不走 iterative（现行行为逐字不变）
    m = _core(tmp_path, "s1c.db")
    q = "部署流程必须先停母巢再启动服务然后验证三项检查清单内容"
    r = m.recall(q, k=5, mode=None)
    assert (r.meta or {}).get("mode") == "by_query", r.meta


def test_long_english_query_still_iterative_when_slot_on(tmp_path):
    m = _core(tmp_path, "s1d.db", {"iterative_long_min": 8})
    q = "how to deploy the service safely after stopping the old process"
    r = m.recall(q, k=5, mode=None)
    assert (r.meta or {}).get("mode") == "iterative", r.meta
