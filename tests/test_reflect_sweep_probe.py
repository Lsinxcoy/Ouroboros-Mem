"""RECURSION 包：闭环上树（Dream-RSI 方向三）。

1. execute 期 parent 写入：execute_plan 期间 record 的行 parent_id=确定性计划 id；
2. reflect 第五探针：sweep 样本达标才产条，thin 不产，其余四探针照常；
3. plan 建议通道：sweep 占优（>=20 且差 >=0.15）时计划加模式切换建议条（带标记，不自动改槽）；
   不占优时 plan 与现行版逐项等值。
"""
from ouroboros_mem import MemoryCore


def _src(session="rec"):
    return {"type": "interaction", "trust": 0.9, "session": session}


def _core(tmp_path, cfg):
    m = MemoryCore(str(tmp_path / "rec.db"), config=cfg)
    return m


def _seed_ledger(m, mode, n, helpful_n):
    for i in range(n):
        rid = f"{mode}-{i}"
        m._recall_ledger.record(
            recall_id=rid, ts=1000.0 + i, query="部署窗口", mode=mode, scope=None,
            k=4, n_hits=4, selected_ids=["a", "b", "c", "d"],
            scores=[0.9, 0.8, 0.7, 0.6], used_ids=["a", "b"],
            route_stats={"actual_source": "by_query_lexical"})
        m._recall_ledger.mark_effect(
            rid, 1.0 if i < helpful_n else 0.0,
            "helpful" if i < helpful_n else "used")


def test_execute_period_parent_written(tmp_path):
    m = _core(tmp_path, {"plan_enabled": True, "plan_execute_enabled": True,
                         "reflect_network_enabled": True})
    m.write("episodic", "部署窗口是周五晚上八点", _src())
    m.write("reflective", "部署窗口反思：检查清单需要更新，备份要验证",
            {"type": "reflection", "trust": 0.8, "session": "rec"})
    plan_info = m.plan_from_reflections(session="rec", goal="改进部署检查")
    assert plan_info.get("status") == "planned", plan_info
    plan_id = m.execute_plan(session="rec").get("plan_goal")
    # execute 期内任何 record 行应带 parent（execute 本身只写 items 不记账；
    # 这里经同一上下文再触发一次 query 验证上下文生效面）
    from ouroboros_mem.measure import plan_context
    with plan_context("PLAN-TEST-1"):
        hits = m.query("部署窗口", k=4, track=False)
        rid = m._record_event("部署窗口", 4, hits, "by_query")
    row = m._store._conn.execute(
        "SELECT parent_id FROM recall_events WHERE recall_id=?", (rid,)).fetchone()
    assert row[0] == "PLAN-TEST-1", row
    # 上下文外不带 parent
    rid2 = m._record_event("部署窗口", 4, hits, "by_query")
    row2 = m._store._conn.execute(
        "SELECT parent_id FROM recall_events WHERE recall_id=?", (rid2,)).fetchone()
    assert row2[0] is None, row2


def test_reflect_fifth_probe_on_sweep(tmp_path):
    m = _core(tmp_path, {"reflect_network_enabled": True,
                         "replay_sweep_enabled": True})
    m.write("episodic", "部署窗口是周五晚上八点，检查清单已更新", _src())
    m.write("semantic", "部署流程需要先停母巢再验证", _src())
    _seed_ledger(m, "by_query", 20, 2)
    _seed_ledger(m, "iterative", 20, 10)
    out = m.reflect_network("部署窗口", session="rec")
    assert out.get("status") not in (None, "disabled"), out
    kinds = [f.get("kind") for f in out.get("findings") or []]
    assert "policy_sweep" in kinds, kinds


def test_reflect_no_probe_when_thin(tmp_path):
    m = _core(tmp_path, {"reflect_network_enabled": True,
                         "replay_sweep_enabled": True})
    m.write("episodic", "部署窗口是周五晚上八点，检查清单已更新", _src())
    _seed_ledger(m, "by_query", 3, 1)  # 样本不足，不产探针
    out = m.reflect_network("部署窗口", session="rec")
    kinds = [f.get("kind") for f in out.get("findings") or []]
    assert "policy_sweep" not in kinds, kinds


def test_plan_suggestion_channel(tmp_path):
    m = _core(tmp_path, {"plan_enabled": True, "reflect_network_enabled": True,
                         "replay_sweep_enabled": True})
    m.write("reflective", "部署窗口反思：检查清单需要更新，备份要验证",
            {"type": "reflection", "trust": 0.8, "session": "rec"})
    _seed_ledger(m, "by_query", 20, 2)
    _seed_ledger(m, "iterative", 20, 18)  # 差 0.8 >= 0.15 且样本达标
    out = m.plan_from_reflections(session="rec", goal="改进部署检查")
    assert out.get("status") == "planned", out
    plan = (m.get_working_state("rec") or {}).get("state", {}).get("plans", [])[-1]
    acts = " ".join(str(a) for a in plan.get("actions") or [])
    assert "iterative" in acts, acts
    assert plan.get("sweep_suggestion", {}).get("threshold_source") == "engineering", plan
