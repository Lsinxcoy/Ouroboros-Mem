"""R4: execute_plan 真实落档状态机（pending→executing→done）+ 重规划（P4）。"""
from ouroboros_mem import MemoryCore


def _src():
    return {"type": "interaction", "trust": 0.9, "session": "r4"}


def _seed_and_plan(m, session="sess-r4"):
    m.write("episodic", "部署流程必须先停母巢再启动服务", _src())
    m.write("episodic", "部署窗口统一在周五晚上八点", _src())
    m.write("semantic", "部署端口配置为 8080，请记录在案", _src())
    m._config.update({"reflect_network_enabled": True, "plan_enabled": True})
    r = m.reflect_network("部署", session=session)
    assert r.get("status") == "written", r
    return m.plan_from_reflections(session, goal="完成周五部署")


def test_execute_no_plan_no_fake(tmp_path):
    m = MemoryCore(str(tmp_path / "ra.db"))
    m._config.update({"plan_execute_enabled": True})
    out = m.execute_plan("sess-none")
    assert out.get("status") == "no_plan", out


def test_execute_slot_off_no_side_effects(tmp_path):
    m = MemoryCore(str(tmp_path / "rb.db"))
    _seed_and_plan(m)
    before = m._store._conn.execute(
        "SELECT COUNT(*) FROM items WHERE kind='episodic'").fetchone()[0]
    out = m.execute_plan("sess-r4")
    assert out.get("status") == "disabled", out
    after = m._store._conn.execute(
        "SELECT COUNT(*) FROM items WHERE kind='episodic'").fetchone()[0]
    assert after == before


def test_execute_writes_actions_as_episodic_only(tmp_path):
    m = MemoryCore(str(tmp_path / "rc.db"))
    p = _seed_and_plan(m)
    assert p.get("status") == "planned", p
    n_actions = len(p["plan"]["actions"])
    before_proc = m._store._conn.execute(
        "SELECT COUNT(*) FROM items WHERE kind='procedural'").fetchone()[0]
    m._config.update({"plan_execute_enabled": True})
    out = m.execute_plan("sess-r4")
    assert out.get("status") == "done", out
    assert out.get("actions_taken") == n_actions
    # 证据条带 plan_execute 标记，kind 全 episodic；procedure 无新增（P8 守卫）
    rows = m._store._conn.execute(
        "SELECT kind FROM items WHERE content LIKE '%计划执行%'").fetchall()
    assert len(rows) == n_actions
    assert all(r[0] == "episodic" for r in rows)
    after_proc = m._store._conn.execute(
        "SELECT COUNT(*) FROM items WHERE kind='procedural'").fetchone()[0]
    assert after_proc == before_proc
    ws = m.get_working_state("sess-r4")
    plan = (ws.get("state") or {}).get("plans", [])[-1]
    assert plan["status"] == "done"


def test_execute_replans_unfinished_when_new_reflection(tmp_path):
    m = MemoryCore(str(tmp_path / "rd.db"))
    p = _seed_and_plan(m)
    assert p.get("status") == "planned", p
    total0 = p["plan"]["actions"]
    m._config.update({"plan_execute_enabled": True})
    out = m.execute_plan("sess-r4", max_steps=1)
    assert out.get("status") == "executing", out
    # 注入新反思（reflect_version 变化）→ 再调 execute 时剩余步重规划、已执行步不重写
    m.reflect_network("端口配置", session="sess-r4")
    out2 = m.execute_plan("sess-r4")
    rows = m._store._conn.execute(
        "SELECT content FROM items WHERE content LIKE '%计划执行%'").fetchall()
    first_content = rows[0][0] if rows else ""
    assert out2.get("status") == "done", out2
    assert len(rows) == len(total0), (len(rows), len(total0))
    assert rows[0][0] == first_content  # 第 1 步内容未被重写
