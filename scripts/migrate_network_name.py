"""W7: items.network experience→working 幂等迁移（CoALA 原名对齐）。

用法：python scripts/migrate_network_name.py [db_path]
默认生产库路径；跑前自动备份 .bak；可重跑（已迁移行零触碰）。
"""
import shutil
import sqlite3
import sys
from pathlib import Path

DEFAULT_DB = Path.home() / "AppData" / "Local" / "hermes" / "memories" / "ouroboros_mem.db"


def migrate(db_path: str) -> dict:
    bak = str(db_path) + ".bak"
    shutil.copy2(db_path, bak)
    c = sqlite3.connect(db_path)
    try:
        before = c.execute(
            "SELECT COUNT(*) FROM items WHERE network='experience'").fetchone()[0]
        c.execute("UPDATE items SET network='working' WHERE network='experience'")
        c.commit()
        after = c.execute(
            "SELECT COUNT(*) FROM items WHERE network='working'").fetchone()[0]
        return {"migrated_from_experience": int(before),
                "working_total_after": int(after), "backup": bak}
    finally:
        c.close()


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else str(DEFAULT_DB)
    print(migrate(target))
