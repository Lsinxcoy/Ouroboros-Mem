"""S3 global consume 链 + 策略统计面（强化方案第 3 项）。

取证结论：global_recall 走 rows_for（store 直读）不调 core.query()，
不写 consume 审计行 ⇒ W4 回填查 consumed_ids 必空（与双 qid 同类断点）。
修法与 W4 同构：返回前写 audit consume（query_id=req.extras.event_id，fail-open）。
"""
import pytest

from ouroboros_mem import MemoryCore


def _src(**kw):
    d = {"type": "interaction", "trust": 0.9, "session": "s3"}
    d.update(kw)
    return d


def test_global_consume_chain_written(tmp_path):
    m = MemoryCore(str(tmp_path / "g.db"))
    a = m.write("semantic", "deploy friday alpha", _src())
    res = m.recall("", k=5, mode="global")
    rid = res.meta["recall_id"]
    consumed = m._store.consumed_ids(rid)
    assert a["id"] in consumed
    # 回填端到端：record_utility(query_id=rid) 不抛
    m.record_utility([a["id"]], helpful=True, query_id=rid)
    row = m.retrieval_events(limit=3)[0]
    assert row.get("effect_status") == "helpful"


def test_global_consume_missing_event_id_no_crash(tmp_path):
    # 无 event_id（直调 GlobalRecall.run）时不写 consume、不抛错
    from ouroboros_mem.recall.contracts import RecallRequest
    from ouroboros_mem.recall.global_recall import GlobalRecall
    m = MemoryCore(str(tmp_path / "g2.db"))
    m.write("semantic", "alpha bravo", _src())
    res = GlobalRecall().run(m, RecallRequest(q="", k=3, mode="global"))
    assert res.hits


def test_recall_mode_stats_grouped(tmp_path):
    m = MemoryCore(str(tmp_path / "g3.db"))
    a = m.write("semantic", "deploy friday alpha", _src())
    r1 = m.recall("deploy", k=3, mode="by_query")
    r2 = m.recall("", k=3, mode="global")
    m.record_utility([a["id"]], helpful=True, query_id=r1.meta["recall_id"])
    stats = m.recall_mode_stats()
    assert "recall:by_query" in stats or "by_query" in stats
    # 每条模式一行：含 n 与 helpful_rate（by_mode/by_actual_source 为 F1 汇总键，跳过行形检查）
    for mode, row in stats.items():
        if mode in ("by_mode", "by_actual_source"):
            continue
        assert "n" in row and "helpful_rate" in row
