"""query 对四套 taxonomy 轴的过滤（P0 Task 4）。"""
from ouroboros_mem import MemoryCore


def _mem(tmp_path):
    return MemoryCore(str(tmp_path / "f.db"))


def _src():
    return {"type": "interaction", "trust": 0.9, "session": "s"}


def test_filter_node_type(tmp_path):
    mem = _mem(tmp_path)
    a = mem.write("semantic", "taxonomy filter alpha", _src(), node_type="fact")
    b = mem.write("semantic", "taxonomy filter beta", _src(), node_type="goal")
    hits = mem.query("taxonomy filter", k=10, filters={"node_type": "goal"})
    ids = {h["item"]["id"] for h in hits}
    assert b["id"] in ids and a["id"] not in ids


def test_filter_memory_type(tmp_path):
    mem = _mem(tmp_path)
    a = mem.write("semantic", "taxonomy filter gamma", _src(), memory_type="critical")
    b = mem.write("semantic", "taxonomy filter delta", _src(), memory_type="background")
    hits = mem.query("taxonomy filter", k=10, filters={"memory_type": "critical"})
    ids = {h["item"]["id"] for h in hits}
    assert a["id"] in ids and b["id"] not in ids


def test_filter_network(tmp_path):
    mem = _mem(tmp_path)
    a = mem.write("semantic", "taxonomy filter epsilon", _src(), network="procedural")
    b = mem.write("semantic", "taxonomy filter zeta", _src(), network="semantic")
    hits = mem.query("taxonomy filter", k=10, filters={"network": "procedural"})
    ids = {h["item"]["id"] for h in hits}
    assert a["id"] in ids and b["id"] not in ids


def test_filter_memory_tier_and_list(tmp_path):
    mem = _mem(tmp_path)
    a = mem.write("semantic", "taxonomy filter eta", _src(), memory_tier="working")
    b = mem.write("semantic", "taxonomy filter theta", _src(), memory_tier="archive")
    hits = mem.query("taxonomy filter", k=10,
                     filters={"memory_tier": ["working", "long_term"]})
    ids = {h["item"]["id"] for h in hits}
    assert a["id"] in ids and b["id"] not in ids
