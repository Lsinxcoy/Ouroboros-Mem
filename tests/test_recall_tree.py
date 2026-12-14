"""TREE 包：recall_events parent_id/policy_id（Dream-RSI 方向一地基）。

三夹具：新库两列可查回；旧库（缺列 schema）打开幂等补列且旧行 NULL；
不传两参时与现行行逐列等值（关面不破坏）。
"""
import sqlite3

from ouroboros_mem import MemoryCore


def _src():
    return {"type": "interaction", "trust": 0.9, "session": "tree"}


def _seed(m):
    m.write("episodic", "部署窗口是周五晚上八点", _src())


def test_tree_columns_written_when_passed(tmp_path):
    m = MemoryCore(str(tmp_path / "tree.db"))
    _seed(m)
    hits = m.query("部署窗口", k=4, track=False)
    # 显式经 _record_event 走一遍（带 parent/policy）
    rid = m._record_event("部署窗口", 4, hits, "by_query",
                          parent_id="PLAN-1", policy_id="by_query|iter=8|auto=1")
    row = m._store._conn.execute(
        "SELECT parent_id, policy_id FROM recall_events WHERE recall_id=?",
        (rid,)).fetchone()
    assert row is not None
    assert row[0] == "PLAN-1", row
    assert row[1] == "by_query|iter=8|auto=1", row


def test_tree_columns_default_null(tmp_path):
    m = MemoryCore(str(tmp_path / "tree2.db"))
    _seed(m)
    hits = m.query("部署窗口", k=4, track=False)
    rid = m._record_event("部署窗口", 4, hits, "by_query")
    row = m._store._conn.execute(
        "SELECT parent_id, policy_id FROM recall_events WHERE recall_id=?",
        (rid,)).fetchone()
    # parent 仍 NULL（真血缘待 RECURSION 包）；policy 缺省组装快照串（方案 §1.2）
    assert row[0] is None, row
    assert row[1] == "by_query|iter=8|auto=0", row


def test_old_db_idempotent_migration(tmp_path):
    db = str(tmp_path / "old.db")
    c = sqlite3.connect(db)
    c.execute("""CREATE TABLE recall_events (
      recall_id TEXT PRIMARY KEY, ts REAL NOT NULL, query TEXT NOT NULL,
      query_hash TEXT NOT NULL, mode TEXT NOT NULL DEFAULT 'query', scope TEXT,
      k INTEGER NOT NULL, n_hits INTEGER NOT NULL,
      selected_ids TEXT NOT NULL DEFAULT '[]', scores TEXT NOT NULL DEFAULT '[]',
      used_ids TEXT, zero_result INTEGER NOT NULL DEFAULT 0, budget_used INTEGER,
      dropped_for_budget INTEGER NOT NULL DEFAULT 0,
      skipped INTEGER NOT NULL DEFAULT 0, route_stats TEXT, later_effect REAL,
      effect_status TEXT, created_at REAL NOT NULL)""")
    c.execute("INSERT INTO recall_events (recall_id, ts, query, query_hash, k, n_hits, created_at)"
              " VALUES ('OLD-1', 1.0, 'q', 'h', 4, 0, 1.0)")
    c.commit(); c.close()
    # 打开两次：补列且幂等，旧行两列 NULL
    for _ in range(2):
        m = MemoryCore(db)
        cols = {r[1] for r in m._store._conn.execute(
            "PRAGMA table_info(recall_events)").fetchall()}
        assert {"parent_id", "policy_id"} <= cols, cols
    row = m._store._conn.execute(
        "SELECT parent_id, policy_id FROM recall_events WHERE recall_id='OLD-1'").fetchone()
    assert row[0] is None and row[1] is None, row
