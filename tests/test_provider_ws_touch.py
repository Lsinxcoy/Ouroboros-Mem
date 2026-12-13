"""S2: working_state 写入路径（ws_touch_on_turn）。

真因：provider 只读 working_state（prefetch :456）从不建行 -> 表恒 0 行
-> state_grounded 前置条件（session+ws 非空）恒假。
修：sync_turn 回填后触碰建行（仅时间戳，不写 goal；goal 只由 R2 计划写）。
槽 `ws_touch_on_turn` 默认关；关时 working_state 逐字不变（空表仍空）。
"""
from ouroboros_mem import MemoryCore
from integrations.hermes_memory_provider import OuroborosMemoryProvider


def _make_provider(db_path, touch=False):
    # 与 test_provider_reflect_plan._prov 同口径的手动装配（initialize 签名为
    # (session_id, **kwargs)，槽位经 _slot_config 注入；被测面是 sync_turn 尾巴）。
    p = OuroborosMemoryProvider()
    p._core = MemoryCore(str(db_path))
    p._session_id = "sess-s2"
    p._primary = True
    p._pending_utility = None
    p._slot_config = {}
    if touch:
        p._slot_config["ws_touch_on_turn"] = True
    return p


def _turn(p, session, user, assistant):
    p.sync_turn(user_content=user, assistant_content=assistant,
                session_id=session)


def test_ws_touch_off_keeps_table_empty(tmp_path):
    p = _make_provider(tmp_path / "s2a.db")
    _turn(p, "sess-s2a", "部署窗口是周五晚上八点", "记住了，周五八点部署")
    core = p._core
    assert core.get_working_state("sess-s2a") is None


def test_ws_touch_on_builds_row_without_goal(tmp_path):
    p = _make_provider(tmp_path / "s2b.db", touch=True)
    _turn(p, "sess-s2b", "部署窗口是周五晚上八点", "记住了，周五八点部署")
    core = p._core
    ws = core.get_working_state("sess-s2b")
    assert ws is not None, "working_state row must exist after touch"
    assert not ws.get("goal"), "touch must not invent a goal"
    assert ws.get("state", {}).get("last_turn_at"), "touch stamps last_turn_at"


def test_ws_touch_on_preserves_existing_goal_and_plans(tmp_path):
    p = _make_provider(tmp_path / "s2c.db", touch=True)
    core = p._core
    core.update_working_state("sess-s2c", goal="完成周五部署",
                              state={"plans": [{"goal": "完成周五部署"}]})
    _turn(p, "sess-s2c", "部署检查清单有三项", "好的，我按清单走")
    ws = core.get_working_state("sess-s2c")
    assert ws.get("goal") == "完成周五部署", ws
    assert ws.get("state", {}).get("plans"), "touch must not clobber plans"
