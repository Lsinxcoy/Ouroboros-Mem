"""R4b: execute 落档条带 structured.goal，goal_directed 的 matching 真发生。

修复灰度对照抓到的断点：计划 goal 只在 working_state，条目 structured 无 goal，
goal_directed 恒 goal_no_match degraded。修写入面（写 evidence 时带计划 goal），
不改召回匹配语义（goal_directed.py:45 整串相等口径不变）。
"""
from ouroboros_mem import MemoryCore


def _src():
    return {"type": "interaction", "trust": 0.9, "session": "r4b"}


def test_execute_evidence_carries_plan_goal(tmp_path):
    m = MemoryCore(str(tmp_path / "r4b.db"))
    m.write("episodic", "部署流程必须先停母巢再启动服务", _src())
    m.write("episodic", "部署窗口统一在周五晚上八点", _src())
    m._config.update({"reflect_network_enabled": True, "plan_enabled": True,
                      "plan_execute_enabled": True})
    r = m.reflect_network("部署", session="sess-r4b")
    assert r.get("status") == "written", r
    p = m.plan_from_reflections("sess-r4b", goal="完成周五部署")
    assert p.get("status") == "planned", p
    out = m.execute_plan("sess-r4b")
    assert out.get("status") == "done", out

    # 证据条 structured.goal == 计划 goal
    rows = m._store._conn.execute(
        "SELECT structured FROM items WHERE content LIKE '%计划执行%'").fetchall()
    assert rows, "no plan evidence rows"
    hit = False
    for (st,) in rows:
        import json as _json
        d = _json.loads(st) if st else {}
        if d.get("goal") == "完成周五部署":
            hit = True
    assert hit, rows

    # goal_directed 带 goal 时 matching 真发生（transform_applied）
    res = m.recall("计划执行", k=8, mode="goal_directed", goal="完成周五部署")
    assert (res.meta or {}).get("activation", {}).get("transform_applied") is True, res.meta
    assert (res.meta or {}).get("matched", 0) >= 1, res.meta
