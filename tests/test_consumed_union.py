"""P1-2 consumed_ids 并集口径（2026-12-16）：同 query_id 双 consume 行
（宽 query() 32 条 + 窄策略 5 条）时，旧实现只取 ORDER BY ts DESC LIMIT 1
的最新窄行，交付集消失、record_utility 永失败。c056f53 改全行并集，
本测锁死：两行 ids 并集 = consumed_ids，且回填宽行独有 id 不抛。"""
from ouroboros_mem import MemoryCore


def test_consumed_ids_unions_all_rows(tmp_path):
    m = MemoryCore(str(tmp_path / "u.db"))
    conn = m._store._conn
    conn.execute(
        "INSERT INTO audit (ts, action, target, detail) VALUES (?, 'consume', NULL, ?)",
        (1797000000.0, '{"query_id": "Q-U1", "ids": ["M-a", "M-b", "M-c"]}'))
    conn.execute(
        "INSERT INTO audit (ts, action, target, detail) VALUES (?, 'consume', NULL, ?)",
        (1797000060.0, '{"query_id": "Q-U1", "ids": ["M-d", "M-e"]}'))
    conn.commit()
    got = m._store.consumed_ids("Q-U1")
    assert got == {"M-a", "M-b", "M-c", "M-d", "M-e"}, got


def test_consumed_ids_union_backfill_wide_id(tmp_path):
    m = MemoryCore(str(tmp_path / "u2.db"))
    a = m.write("semantic", "deploy friday alpha union test",
                {"type": "interaction", "trust": 0.9, "session": "su"})
    res = m.query("deploy friday", k=5, track=True)
    qid = res.query_id if hasattr(res, "query_id") else None
    # query 结果对象形态不确定时回退到台账最新 recall_id
    if not qid:
        rows = m.retrieval_events(limit=5)
        qid = rows[0]["recall_id"] if rows else None
    assert qid, "need a tracked recall"
    # 再写一行同 qid 的窄 consume（模拟策略二段）应不盖宽行
    conn = m._store._conn
    conn.execute(
        "INSERT INTO audit (ts, action, target, detail) VALUES (?, 'consume', NULL, ?)",
        (1797001000.0, '{"query_id": "%s", "ids": ["M-narrow"]}' % qid))
    conn.commit()
    consumed = m._store.consumed_ids(qid)
    assert a["id"] in consumed, "wide row id must survive narrow row"
    assert "M-narrow" in consumed
    # 回填宽行独有 id 不抛
    m.record_utility([a["id"]], helpful=True, query_id=qid,
                     effect=1.0)
