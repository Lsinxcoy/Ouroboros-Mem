"""T11 强制托管五条断言（审计层编写，CC 不得修改）。"""
import ast
import json
import pathlib
import sqlite3
import time

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1] / "src" / "ouroboros_mem"


def test_store_not_exported():
    """A1：Store 不经包入口导出。"""
    import ouroboros_mem as core_memory

    assert "Store" not in getattr(core_memory, "__all__", [])
    with pytest.raises(ImportError):
        from ouroboros_mem import Store  # noqa: F401


def test_core_has_no_conn(mem):
    """A1：MemoryCore 自身不持有连接句柄。"""
    assert not hasattr(mem, "_conn"), "MemoryCore 直接暴露了数据库连接"


def test_core_write_still_works(mem, src_ok):
    """A2 的反向保护：正常路径不被误伤。"""
    r = mem.write("semantic", "端口 8080 校验规则", src_ok)
    assert r["status"] in ("accepted", "merged")
    assert mem.stats()["count"] == 1


def test_query_audited_even_when_empty(mem):
    """A3：0 命中也要有审计记录。"""
    hits = mem.query("完全不存在的关键词zzzz")
    assert hits == []
    recs = mem.audit(0)
    q = [r for r in recs if r["action"] == "query"]
    assert q, "空查询没有写审计"
    d = json.loads(q[-1]["detail"])
    assert d["hits"] == 0


def test_no_cross_core_import():
    """A4：core_memory 不得 import 其他 core_*（AST 静态扫描）。"""
    violations = []
    for f in ROOT.glob("*.py"):
        tree = ast.parse(f.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            mod = None
            if isinstance(node, ast.ImportFrom) and node.level == 0:
                mod = node.module or ""
            elif isinstance(node, ast.Import):
                mod = ",".join(a.name for a in node.names)
            if not mod:
                continue
            for part in mod.split(","):
                part = part.strip()
                if part == "ouroboros" or part.startswith("ouroboros."):
                    violations.append(f"{f.name}: {part}")
    assert not violations, f"跨核 import: {violations}"


def test_purge_audited_with_target(mem, src_ok):
    """A5：purge 的审计 detail 必须能定位到具体条目。"""
    mem.write("episodic", "过期事件：旧端口配置 8080", src_ok)
    con = sqlite3.connect(mem.db_path)
    con.execute("UPDATE items SET created_at = created_at - ?, last_access = last_access - ?",
                (86400 * 100, 86400 * 100))
    con.commit()
    con.close()
    mem.forget(policy="retention", dry_run=False)

    base = time.time() - 86400 * 100
    con = sqlite3.connect(mem.db_path)
    con.execute("UPDATE items SET archived_at=?, last_access=? WHERE tier='archived'", (base, base))
    con.commit()
    con.close()

    res = mem.forget(policy="purge", dry_run=False)
    assert res["purged"], "到期归档未被清除"
    recs = mem.audit(0)
    fr = [r for r in recs if r["action"] == "forget"]
    assert fr
    d = json.loads(fr[-1]["detail"])
    assert d["purged"] and isinstance(d["purged"], list)
