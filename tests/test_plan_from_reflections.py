"""R2: plan_from_reflections 提案→评估→选择，落 working_state.state.plans。"""
import copy

from ouroboros_mem import MemoryCore


def _src():
    return {"type": "interaction", "trust": 0.9, "session": "r2"}


def _seed_reflection(m, session="sess-r2"):
    m.write("episodic", "部署流程必须先停母巢再启动服务", _src())
    m.write("episodic", "部署回滚预案需要先备份数据库", _src())
    m.write("semantic", "部署窗口统一在周五晚上八点", _src())
    m._config.update({"reflect_network_enabled": True})
    return m.reflect_network("部署", session=session)


def test_plan_no_reflections_no_fake_plan(tmp_path):
    m = MemoryCore(str(tmp_path / "pb.db"))
    m._config.update({"plan_enabled": True})
    out = m.plan_from_reflections("sess-x")
    assert out.get("status") == "no_reflections", out
    ws = m.get_working_state("sess-x")
    assert not ws or "plans" not in (ws.get("state") or {})


def test_plan_selects_best_and_persists(tmp_path):
    m = MemoryCore(str(tmp_path / "pc.db"))
    r = _seed_reflection(m)
    assert r.get("status") == "written", r
    m._config.update({"plan_enabled": True})
    out = m.plan_from_reflections("sess-r2", goal="完成周五部署")
    assert out.get("status") == "planned", out
    plan = out["plan"]
    assert plan["goal"]
    assert plan["actions"]
    assert plan["status"] == "pending"
    assert "from_step" in plan
    ws = m.get_working_state("sess-r2")
    plans = (ws.get("state") or {}).get("plans") or []
    assert len(plans) == 1
    assert plans[0]["goal"] == plan["goal"]


def test_plan_slot_off_working_state_unchanged(tmp_path):
    m = MemoryCore(str(tmp_path / "pd.db"))
    _seed_reflection(m)
    before = copy.deepcopy(m.get_working_state("sess-r2"))
    out = m.plan_from_reflections("sess-r2", goal="x")
    assert out.get("status") == "disabled", out
    after = m.get_working_state("sess-r2")
    assert after == before
