"""W3: causal 边生成面（确定性规则，槽 causal_edge_gen 默认关）。

refs 现只三词（derived_from/cites/invalidated_by），causal 预留六词零写入面
→ causal/hela 恒 degraded(no_graph_edges)。生成器：内容含果因标记词时
按连接词位置判向生成边，置信度按词强度，source_type=edge_inference（推断类，
已入 _INFERRED_TYPES，2606.04329 判据 1/2）。关槽零新边、逐字现行。
"""
from ouroboros_mem import MemoryCore


def _refs(m):
    return m._store._conn.execute(
        "SELECT from_id, to_id, relation FROM refs WHERE relation IN "
        "('causes','caused_by','causal','leads_to','because','prevents')").fetchall()


def test_causal_edges_generated_when_slot_on(tmp_path):
    m = MemoryCore(str(tmp_path / "w3.db"))
    m._config.update({"causal_edge_gen": True})
    src = {"type": "interaction", "trust": 0.9, "session": "w3"}
    a = m.write("episodic", "母巢过载导致服务重启", src)
    # 另一条含因果标记的条应与同会话前文建立 causes 边
    b = m.write("episodic", "因为母巢过载导致了服务重启", src)
    edges = _refs(m)
    assert edges, "causal edges must be generated when slot on"
    assert all(e[2] in ("causes", "caused_by", "causal", "leads_to",
                        "because", "prevents") for e in edges)


def test_no_edges_without_marker_when_slot_on(tmp_path):
    m = MemoryCore(str(tmp_path / "w3b.db"))
    m._config.update({"causal_edge_gen": True})
    src = {"type": "interaction", "trust": 0.9, "session": "w3b"}
    m.write("episodic", "部署窗口统一在周五晚上八点", src)
    m.write("episodic", "部署检查清单包括停机验证三项", src)
    assert _refs(m) == []


def test_slot_off_keeps_refs_three_words(tmp_path):
    m = MemoryCore(str(tmp_path / "w3c.db"))
    src = {"type": "interaction", "trust": 0.9, "session": "w3c"}
    m.write("episodic", "因为母巢过载导致了服务重启", src)
    assert _refs(m) == []
