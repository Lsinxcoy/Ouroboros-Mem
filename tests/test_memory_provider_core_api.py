import sqlite3

from ouroboros_mem.api import MemoryCore


def test_list_items_scope_and_find_by_content(tmp_path):
    core = MemoryCore(str(tmp_path / "m.db"))
    a = core.write(
        "semantic",
        "profile fact",
        source={"type": "interaction", "trust": 0.9},
        scope="user",
    )
    b = core.write(
        "semantic",
        "project fact",
        source={"type": "interaction", "trust": 0.9},
    )

    assert [x["id"] for x in core.list_items(scope="user")] == [a["id"]]
    assert core.find_by_content("profile fact", scope="user")["id"] == a["id"]
    assert core.find_by_content("project fact", scope="user") is None


def test_close_is_idempotent_and_uses_wal(tmp_path):
    db = tmp_path / "m.db"
    core = MemoryCore(str(db))
    mode = core._store._conn.execute("PRAGMA journal_mode").fetchone()[0]
    assert str(mode).lower() == "wal"
    core.close()
    core.close()

    with sqlite3.connect(db) as conn:
        count = conn.execute("SELECT COUNT(*) FROM items").fetchone()[0]
    assert count == 0
