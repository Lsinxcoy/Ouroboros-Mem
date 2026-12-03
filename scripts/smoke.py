"""端到端冒烟：写入 → 查询 → 去重 → 遗忘 dry-run → 统计。"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from ouroboros_mem import MemoryCore  # noqa: E402

db = os.path.join(tempfile.mkdtemp(prefix="ouro-mem-smoke-"), "mem.db")
core = MemoryCore(db)

src = {"type": "interaction", "ref": "smoke:1", "trust": 0.9}
w = core.write("semantic", "冒烟测试：用户偏好简洁回答", src)
hits = core.query("简洁回答", k=3)
w2 = core.write("semantic", "冒烟测试：用户偏好简洁回答", src)
stats = core.stats()
fg = core.forget(dry_run=True)

print("db:", db)
print("write:", w.get("status"))
print("query:", hits[0]["item"]["content"] if hits else None)
print("dedupe:", w2.get("status"))
print("stats:", stats)
print("forget(dry_run):", fg.get("candidates", fg))

assert hits and hits[0]["item"]["content"] == "冒烟测试：用户偏好简洁回答"
assert w2["status"] == "merged"
assert stats["count"] == 1
assert fg.get("dry_run") is True or fg.get("archived") == []
print("SMOKE OK")
