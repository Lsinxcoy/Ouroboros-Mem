"""Taxonomy 四列的旧库平滑迁移（P0 Task 2）。"""
import re
import sqlite3

import pytest

from ouroboros_mem import MemoryCore
from ouroboros_mem import schema


def _old_ddl() -> str:
    """当前 DDL 去掉 taxonomy 四列与对应索引，模拟老库。"""
    drop = re.compile(r"(node_type|memory_type|network|memory_tier|ix_items_node_type|"
                      r"ix_items_memory_type|ix_items_network|ix_items_memory_tier)")
    text = "\n".join(line for line in schema.DDL.splitlines() if not drop.search(line))
    # 去掉被删列后可能留下的尾逗号
    return re.sub(r",\s*\n\s*\)", "\n)", text)


def test_old_schema_gets_four_columns(tmp_path):
    db = tmp_path / "old.db"
    conn = sqlite3.connect(db)
    conn.executescript(_old_ddl())
    conn.execute(
        "INSERT INTO items (id, kind, content, source_type, source_trust, tier, "
        "importance, confidence, created_at, last_access, decay_rate, hash) "
        "VALUES ('old', 'semantic', '旧条目', 'interaction', 0.9, 'long', 0.5, "
        "0.8, 1.0, 1.0, 0.001, 'h-old')"
    )
    conn.commit()
    conn.close()

    mem = MemoryCore(str(db))
    cols = {r[1] for r in mem._store._conn.execute("PRAGMA table_info(items)")}
    assert {"node_type", "memory_type", "network", "memory_tier"} <= cols
    ccols = {r[1] for r in mem._store._conn.execute("PRAGMA table_info(chunks)")}
    assert {"node_type", "memory_type", "network", "memory_tier"} <= ccols
    row = mem._store.get("old")
    assert row["node_type"] == "concept"
    assert row["memory_type"] == "normal"
    assert row["network"] == "semantic"
    assert row["memory_tier"] == "long_term"
