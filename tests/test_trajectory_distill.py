"""W4: 轨迹蒸馏落 procedural 条（distill.py，槽 trajectory_distill 默认关）。

判据：2609.21423 #1/#2/#4（同目标连续前缀切分；成功/失败/未决三类证据）、
2609.09153 #8/#12（对比轨迹提炼；拒绝记忆作负证据）。
产物走既有 write_procedure（status/outcome 双库），不新建写入通道。
"""
from ouroboros_mem import MemoryCore


def _src(session="distill-s"):
    return {"type": "interaction", "trust": 0.9, "session": session}


def _seed(m):
    # 成功段：部署三步顺次完成（同 session 连续前缀）
    m.write("episodic", "部署流程先停母巢", _src())
    m.write("episodic", "部署流程再启动服务", _src())
    m.write("episodic", "部署流程最后验证三项检查清单全部通过", _src())
    # 失败段
    m.write("episodic", "回滚流程先备份数据库", _src())
    m.write("episodic", "回滚流程恢复时服务未启动报错", _src())
    m.write("episodic", "回滚流程排查发现备份文件损坏", _src())
    # 未决段：只有需求无终局
    m.write("episodic", "迁移流程需要先导出全量数据", _src())
    m.write("episodic", "迁移流程观察到磁盘空间不足", _src())


def test_distill_off_no_procedural_writes(tmp_path):
    m = MemoryCore(str(tmp_path / "w4.db"))
    _seed(m)
    out = m.distill_trajectories("distill-s")
    assert out.get("status") == "slot_off", out
    n = m._store._conn.execute(
        "SELECT COUNT(*) FROM items WHERE kind='procedural'").fetchone()[0]
    assert n == 0


def test_distill_on_writes_three_kinds(tmp_path):
    m = MemoryCore(str(tmp_path / "w4b.db"))
    _seed(m)
    m._config.update({"trajectory_distill": True})
    out = m.distill_trajectories("distill-s")
    assert out.get("status") == "distilled", out
    rows = m._store._conn.execute(
        "SELECT structured FROM items WHERE kind='procedural'").fetchall()
    assert rows, "procedural rows must exist"
    import json as _json
    kinds = set()
    for (st,) in rows:
        d = _json.loads(st or "{}")
        ms = str(d.get("m_source") or "")
        kinds.add(ms.split(":", 1)[-1] if ms.startswith("distill:") else
                  d.get("distill_kind"))
        assert d.get("evidence_ids"), d
    assert {"success", "failure", "unresolved"} <= kinds, kinds


def test_distill_daily_cap(tmp_path):
    m = MemoryCore(str(tmp_path / "w4c.db"))
    _seed(m)
    m._config.update({"trajectory_distill": True, "distill_daily_cap": 2})
    out = m.distill_trajectories("distill-s")
    n = m._store._conn.execute(
        "SELECT COUNT(*) FROM items WHERE kind='procedural'").fetchone()[0]
    assert n <= 2, n
