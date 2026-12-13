"""视图层契约：global/four_network 标记齐全、自动路由永不选 four_network、tier 取值域钉住。"""
from ouroboros_mem import MemoryCore


def _src():
    return {"type": "interaction", "trust": 0.9, "session": "view1"}


def _mk(tmp_path):
    m = MemoryCore(str(tmp_path / "view.db"))
    m.write("semantic", "deploy friday alpha", _src())
    m.write("episodic", "deploy friday beta", _src())
    return m


def test_global_meta_view_only_and_routes_activation(tmp_path):
    m = _mk(tmp_path)
    res = m.recall("deploy", k=3, mode="global")
    assert res.meta["view_only"] is True
    assert res.meta["actual_source"] == "global"
    assert res.meta["activation"]["query_ignored"] is True
    assert res.meta["activation"]["routes"] == [
        "active", "long_term", "short_term", "concept", "recent"]


def test_four_network_meta_view_only(tmp_path):
    m = _mk(tmp_path)
    res = m.recall("deploy", k=3, mode="four_network")
    assert res.meta["view_only"] is True
    assert res.meta["actual_source"] == "four_network_view"
    assert res.meta["activation"]["query_ignored"] is True


def test_auto_route_never_selects_four_network(tmp_path):
    """N3: mode=None 五档启发式永不选 four_network（视图层禁令回归）。"""
    import inspect
    from ouroboros_mem import api as api_mod
    src = inspect.getsource(api_mod.MemoryCore.recall)
    assert '"four_network"' not in src
    assert "'four_network'" not in src
    # 且空查询走 global、普通查询不走 four_network
    m = _mk(tmp_path)
    for q, kw in [("", {}), ("deploy", {}), ("deploy", {"goal": "ship"}),
                  ("deploy", {"session": "s", "working_state": {}})]:
        res = m.recall(q, k=3, mode=None, **kw)
        assert (res.meta or {}).get("mode") != "four_network"
        assert (res.meta or {}).get("actual_source") != "four_network_view"


def test_tier_value_domain_contract(tmp_path):
    """G2: items.tier 取值域钉在 {long, short, archived}，与 taxonomy 的 memory_tier 双轨明示。"""
    m = _mk(tmp_path)
    rows = m._store._conn.execute(
        "SELECT DISTINCT tier FROM items").fetchall()
    tiers = {r[0] for r in rows}
    assert tiers <= {"long", "short", "archived"}, tiers
    # global 的 long_term/short_term 路读 tier 列（不是 memory_tier）
    res = m.recall("", k=5, mode="global")
    assert res.meta["candidates"] >= 2
