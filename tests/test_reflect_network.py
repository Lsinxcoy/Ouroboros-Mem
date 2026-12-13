"""R1: reflect_network 四探针（2304.03442 §4.2 机制移植），槽默认关。"""
from ouroboros_mem import MemoryCore


def _src():
    return {"type": "interaction", "trust": 0.9, "session": "r1"}


def _seed(m):
    m.write("episodic", "部署流程必须先停母巢再启动服务", _src())
    m.write("episodic", "部署流程不必停母巢直接启动服务", _src())
    m.write("episodic", "部署窗口统一在周五晚上八点", _src())
    m.write("semantic", "部署端口配置为 8080", _src())
    m.write("episodic", "部署检查清单包括停机验证三项", _src())
    m.write("episodic", "部署回滚预案需要先备份数据库", _src())
    # 多系数据（跨网探针需要 ≥2 系）：一条 experience 信号、一条纯语义事实
    m.write("episodic", "亲历了一次部署窗口的故障复盘", _src())
    m.write("semantic", "部署服务器的 IP 地址是内网地址", _src())


def test_reflect_network_slot_off_no_side_effects(tmp_path):
    m = MemoryCore(str(tmp_path / "r1off.db"))
    _seed(m)
    before_ref = m._store._conn.execute(
        "SELECT COUNT(*) FROM items WHERE kind='reflective'").fetchone()[0]
    before_ev = m._store._conn.execute(
        "SELECT COUNT(*) FROM recall_events").fetchone()[0]
    out = m.reflect_network("部署")
    assert out.get("status") == "disabled", out
    after_ref = m._store._conn.execute(
        "SELECT COUNT(*) FROM items WHERE kind='reflective'").fetchone()[0]
    after_ev = m._store._conn.execute(
        "SELECT COUNT(*) FROM recall_events").fetchone()[0]
    assert after_ref == before_ref
    assert after_ev == before_ev


def test_reflect_network_slot_on_four_probes(tmp_path):
    m = MemoryCore(str(tmp_path / "r1on.db"))
    _seed(m)
    m._config.update({"reflect_network_enabled": True})
    out = m.reflect_network("部署")
    assert out.get("status") == "written", out
    kinds = {f["kind"] for f in out["findings"]}
    assert "theme" in kinds and "contradiction" in kinds, kinds
    assert "cross_net" in kinds, kinds
    rid = out["id"]
    assert rid
    row = m._store._conn.execute(
        "SELECT kind FROM items WHERE id=?", (rid,)).fetchone()
    assert row and row[0] == "reflective"
    # 边：手动 reflect() 走 refs=parents 建 cites 边（reflects_on 是自动反思路径专用）
    edges = m._store._conn.execute(
        "SELECT COUNT(*) FROM refs WHERE from_id=? AND relation='cites'",
        (rid,)).fetchone()[0]
    assert edges >= 1


def test_reflect_network_budget_queues_with_audit(tmp_path):
    m = MemoryCore(str(tmp_path / "r1b.db"))
    _seed(m)
    m._config.update({"reflect_network_enabled": True, "reflect_budget": 2})
    outs = [m.reflect_network("部署", session="sess-b") for _ in range(3)]
    assert outs[0]["status"] == "written"
    assert outs[1]["status"] == "written"
    assert outs[2]["status"] == "queued", outs[2]
    aud = m._store._conn.execute(
        "SELECT COUNT(*) FROM audit WHERE action='reflect_queue'").fetchone()[0]
    assert aud >= 1
