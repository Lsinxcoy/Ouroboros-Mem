"""W2: hybrid_v2 台账 route_stats 补新三件套（总账 #2）。

query_hybrid_v2 的 _record_event 只写 weights/channels 旧键，
by_actual_source 解析不到（25 行 None）。补 actual_source/degraded/degraded_reason
三键（与 recall 路同构），旧键保留兼容。
"""
import json

from ouroboros_mem import MemoryCore
from ouroboros_mem.intelligence import FakeEmbedder


def test_hybrid_v2_route_stats_carries_trio(tmp_path):
    m = MemoryCore(str(tmp_path / "w2.db"))
    m.write("episodic", "部署流程必须先停母巢再启动服务",
            {"type": "interaction", "trust": 0.9, "session": "w2"})
    m.bind_intelligence(embedder=FakeEmbedder(dim=8))
    res = m.query_hybrid_v2("部署", k=5, record_event=True, return_meta=True)
    rid = res.get("recall_id")
    row = m._store._conn.execute(
        "SELECT route_stats FROM recall_events WHERE recall_id=?",
        (rid,)).fetchone() if rid else None
    assert row is not None, "hybrid_v2 must record an event"
    d = json.loads(row[0] or "{}")
    assert d.get("actual_source") == "hybrid_v2", d
    assert d.get("degraded") is False, d
    assert "degraded_reason" in d, d
    # 旧键保留（兼容历史解析）
    assert "weights" in d and "channels" in d, d
