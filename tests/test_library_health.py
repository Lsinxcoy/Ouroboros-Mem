"""S5 库健康（强化方案第 5 项）：fitness 概率退休 + nogood + 作用域 + 合并冲突检。

论文依据（SkillSmith 2606.01314 笔记核实）：
- fitness = 边际效用/边际 token（判据 8）；退休判据是概率的 Pr(f_i>0|data)<ε（§3.2/§3.5）；
- 退休本身写 nogood 三元组 (A, scope, r)（§3.5）；
- 过期只收否决权、保留诊断权（判据 18）；
- 交互项小样本先验收缩 τ_β<τ_μ（判据 11）；
- 组合价值 ≠ 个体价值之和（判据 4）。
综述 2607.25380 判据 10/11：淘汰不可逆 ⇒ 可诊断可逆；局部不重要 ≠ 以后不重要。
工程口径：Δhelpful 由 utility 侧车计算；无数据禁止退休（冷启动豁免）。
"""
import pytest

from ouroboros_mem import MemoryCore


def _src(**kw):
    d = {"type": "interaction", "trust": 0.9, "session": "s5"}
    d.update(kw)
    return d


def test_no_data_no_retire(tmp_path):
    m = MemoryCore(str(tmp_path / "h.db"))
    a = m.write("episodic", "deploy friday alpha bravo", _src())
    # 无任何 utility 记录 ⇒ 禁止退休（冷启动豁免）
    out = m.retire_by_fitness()
    assert a["id"] not in out["retired"]


def test_retire_writes_nogood(tmp_path):
    m = MemoryCore(str(tmp_path / "h.db"))
    a = m.write("episodic", "deploy friday alpha bravo", _src())
    # a：多条 unhelpful 且 retrieved 多 ⇒ 边际效用为负 → 退休
    for _ in range(5):
        m.record_utility([a["id"]], helpful=False)
    out = m.retire_by_fitness()
    assert a["id"] in out["retired"]
    # nogood 行存在（A, scope, r）
    assert out["nogoods"]
    ng = out["nogoods"][0]
    assert a["id"] in ng["a"] and "scope" in ng and "r" in ng
    # 条目已归档（不进默认检索）
    hits = m.query("deploy friday alpha", k=5, track=False)
    assert a["id"] not in [h["item"]["id"] for h in hits]


def test_restore_checks_scope(tmp_path):
    m = MemoryCore(str(tmp_path / "h.db"))
    a = m.write("episodic", "deploy friday alpha bravo", _src())
    for _ in range(5):
        m.record_utility([a["id"]], helpful=False)
    m.retire_by_fitness()
    # 作用域未变时可恢复（否决权在，恢复须查作用域）
    res = m.restore_retired(a["id"])
    assert res["restored"] is True
    hits = m.query("deploy friday alpha", k=5, track=False)
    assert a["id"] in [h["item"]["id"] for h in hits]


def test_consolidate_conflict_blocked(tmp_path):
    m = MemoryCore(str(tmp_path / "h.db"),
                   config={"episodic_consolidation_enabled": True})
    m.write("episodic", "deploy completes friday evening sharp", _src())
    m.write("episodic", "deploy cancelled friday evening sharp rollback", _src())
    out = m.consolidate_episodic(session="s5")
    # 语义冲突对（completes vs cancelled）禁止合并
    assert out["merged"] is False or out.get("blocked_conflict") is True


def test_library_health_report(tmp_path):
    m = MemoryCore(str(tmp_path / "h.db"))
    m.write("episodic", "deploy friday alpha", _src())
    rep = m.library_health()
    assert "by_kind" in rep and "by_status" in rep
    assert rep["by_kind"].get("episodic", 0) >= 1
    assert "peak" in rep and "current" in rep  # 双口径（SkillSmith 弱点 8）
