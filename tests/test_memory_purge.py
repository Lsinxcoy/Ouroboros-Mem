"""T09 两段式遗忘验收（审计层编写，CC 不得修改）。"""
import sqlite3


def _age(mem, days):
    con = sqlite3.connect(mem.db_path)
    con.execute("UPDATE items SET created_at = created_at - ?, last_access = last_access - ?",
                (86400 * days, 86400 * days))
    con.commit(); con.close()


def _set_archived(mem, days_ago, last_access_after=None):
    import time
    base = time.time() - 86400 * days_ago
    con = sqlite3.connect(mem.db_path)
    con.execute("UPDATE items SET archived_at = ?, last_access = ? WHERE tier = 'archived'",
                (base, base))
    if last_access_after is not None:
        con.execute("UPDATE items SET last_access = archived_at + ? WHERE tier = 'archived'",
                    (86400 * last_access_after,))
    con.commit(); con.close()


def test_archive_sets_timestamp(mem, src_ok):
    mem.write("episodic", "过期事件：旧端口配置 8080", src_ok)
    _age(mem, 100)
    mem.forget(policy="retention", dry_run=False)
    con = sqlite3.connect(mem.db_path)
    row = con.execute("SELECT tier, archived_at FROM items LIMIT 1").fetchone()
    con.close()
    assert row[0] == "archived"
    assert row[1] is not None


def test_purge_after_90_days(mem, src_ok):
    mem.write("episodic", "过期事件：旧端口配置 8080", src_ok)
    _age(mem, 100)
    mem.forget(policy="retention", dry_run=False)
    _set_archived(mem, 100)
    res = mem.forget(policy="purge", dry_run=False)
    assert res["purged"]
    assert mem.stats()["count"] == 0


def test_purge_keeps_recently_accessed(mem, src_ok):
    mem.write("episodic", "过期事件：旧端口配置 8080", src_ok)
    _age(mem, 100)
    mem.forget(policy="retention", dry_run=False)
    _set_archived(mem, 100, last_access_after=1)   # 归档后第 1 天被检索过
    res = mem.forget(policy="purge", dry_run=False)
    assert not res["purged"]
    assert mem.stats()["count"] == 1


def test_purge_dry_run(mem, src_ok):
    mem.write("episodic", "过期事件：旧端口配置 8080", src_ok)
    _age(mem, 100)
    mem.forget(policy="retention", dry_run=False)
    _set_archived(mem, 100)
    plan = mem.forget(policy="purge", dry_run=True)
    assert plan["candidates"]
    assert mem.stats()["count"] == 1


def test_metric_never_purged(mem, src_ok):
    for i in range(3):
        mem.write("metric", f"capability_yield={i}", src_ok,
                  structured={"metric": "capability_yield", "value": float(i)})
    _age(mem, 3650)
    mem.forget(policy="retention", dry_run=False)
    res = mem.forget(policy="purge", dry_run=False)
    assert not res["purged"]
    assert len(mem.series("capability_yield", 0, 10)) == 3
