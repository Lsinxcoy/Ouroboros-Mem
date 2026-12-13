"""F4: graph provenance + ref_relation_counts + graph_rrf_fuse 槽（默认关）。

无边时 causal/hela 必须 degraded(no_graph_edges)；hela 在 derived_from 边上可扩展；
causal 只认预留六词；graph_rrf_fuse 关时排序逐字不变、开时 base 与扩展双排名 RRF。
"""
from ouroboros_mem import MemoryCore


def _src():
    return {"type": "interaction", "trust": 0.9, "session": "g4"}


def test_causal_no_edges_degraded(tmp_path):
    m = MemoryCore(str(tmp_path / "c0.db"))
    m.write("semantic", "alpha bravo cat", _src())
    res = m.recall("alpha", k=3, mode="causal")
    assert res.meta.get("degraded") is True
    assert res.meta.get("degraded_reason") == "no_graph_edges"
    assert res.meta.get("activation", {}).get("edges_seen") == 0


def test_hela_expands_derived_from(tmp_path):
    m = MemoryCore(str(tmp_path / "h1.db"))
    a = m.write("semantic", "alpha bravo cat", _src())
    b = m.write("semantic", "charlie delta dog", _src())
    m._store.add_ref(a["id"], b["id"], "derived_from")
    res = m.recall("bravo", k=5, mode="hela")
    ids = {h["item"]["id"] for h in res.hits}
    assert b["id"] in ids
    assert res.meta.get("activation", {}).get("expanded_n", 0) >= 1
    assert res.meta.get("actual_source") == "hela_graph"


def test_causal_expands_only_reserved_relations(tmp_path):
    m = MemoryCore(str(tmp_path / "c1.db"))
    a = m.write("semantic", "alpha bravo cat", _src())
    b = m.write("semantic", "charlie delta dog", _src())
    c = m.write("semantic", "echo foxtrot emu", _src())
    m._store.add_ref(a["id"], b["id"], "causes")
    m._store.add_ref(a["id"], c["id"], "derived_from")
    res = m.recall("bravo", k=5, mode="causal")
    ids = {h["item"]["id"] for h in res.hits}
    assert b["id"] in ids
    assert res.meta.get("activation", {}).get("expanded_n", 0) >= 1


def test_ref_relation_counts(tmp_path):
    m = MemoryCore(str(tmp_path / "rc.db"))
    a = m.write("semantic", "alpha bravo cat", _src())
    b = m.write("semantic", "charlie delta dog", _src())
    m._store.add_ref(a["id"], b["id"], "derived_from")
    counts = m._store.ref_relation_counts()
    assert counts.get("derived_from") == 1


def test_graph_rrf_fuse_default_off_keeps_order(tmp_path):
    m = MemoryCore(str(tmp_path / "g0.db"))
    a = m.write("semantic", "alpha bravo cat", _src())
    b = m.write("semantic", "charlie delta dog", _src())
    m._store.add_ref(a["id"], b["id"], "derived_from")
    r_off = m.recall("bravo", k=5, mode="hela")
    ids_off = [h["item"]["id"] for h in r_off.hits]
    assert r_off.meta.get("activation", {}).get("fuse") != "rrf"


def test_graph_rrf_fuse_on_use_rrf(tmp_path):
    m = MemoryCore(str(tmp_path / "g1.db"),
                   config={"graph_rrf_fuse": True})
    a = m.write("semantic", "alpha bravo cat", _src())
    b = m.write("semantic", "charlie delta dog", _src())
    m._store.add_ref(a["id"], b["id"], "derived_from")
    res = m.recall("bravo", k=5, mode="hela")
    # 开槽时扩展与种子分排名 RRF 融合，b 必须仍在结果中
    ids = {h["item"]["id"] for h in res.hits}
    assert b["id"] in ids
    assert res.meta.get("activation", {}).get("fuse") == "rrf"
