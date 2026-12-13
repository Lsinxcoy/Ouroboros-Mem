"""R3: provider sync_turn 尾巴反思规划触发（槽 reflect_plan_loop 默认关）。"""
from ouroboros_mem import MemoryCore
from integrations.hermes_memory_provider import OuroborosMemoryProvider


def _prov(db_path, loop_on=False, core_slots=None):
    p = OuroborosMemoryProvider()
    core = MemoryCore(db_path)
    if core_slots:
        core._config.update(core_slots)
    p._core = core
    p._session_id = "sess-r3"
    p._primary = True
    p._pending_utility = None
    p._slot_config = {}
    if loop_on:
        p._slot_config["reflect_plan_loop"] = True
    return p


def _cnt_reflective(core):
    return core._store._conn.execute(
        "SELECT COUNT(*) FROM items WHERE kind='reflective'").fetchone()[0]


def test_sync_turn_slot_off_no_loop_writes(tmp_path):
    p = _prov(str(tmp_path / "off.db"))
    p._core.write("episodic", "部署流程必须先停母巢再启动服务",
                  {"type": "interaction", "trust": 0.9, "session": "s"})
    before = _cnt_reflective(p._core)
    p.sync_turn("部署流程必须先停母巢再启动服务", "收到，记下了",
                session_id="sess-r3")
    assert _cnt_reflective(p._core) == before
    ws = p._core.get_working_state("sess-r3")
    assert not ws or "plans" not in (ws.get("state") or {})


def test_sync_turn_slot_on_triggers_loop(tmp_path):
    p = _prov(str(tmp_path / "on.db"), loop_on=True,
              core_slots={"reflect_network_enabled": True,
                          "plan_enabled": True,
                          "reflect_threshold": 1})
    # reflect 取证需要库里先有内容：seed 两条部署相关条目
    p._core.write("episodic", "部署流程必须先停母巢再启动服务",
                  {"type": "interaction", "trust": 0.9, "session": "s"})
    p._core.write("episodic", "部署窗口统一在周五晚上八点",
                  {"type": "interaction", "trust": 0.9, "session": "s"})
    p.sync_turn("部署流程必须先停母巢再启动服务，部署窗口统一在周五晚上八点",
                "已记录部署流程与窗口", session_id="sess-r3")
    # 尾巴触发：至少产生 1 条 reflective，或 working_state 里有 plans
    ws = p._core.get_working_state("sess-r3")
    plans = (ws.get("state") or {}).get("plans") if ws else None
    assert _cnt_reflective(p._core) >= 1 or plans, (_cnt_reflective(p._core), plans)
