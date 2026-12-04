"""One-shot, idempotent import of Hermes MEMORY.md / USER.md into Ouroboros Mem."""
from __future__ import annotations

import shutil
import time
from pathlib import Path


def parse_memory_file(path: Path) -> list[str]:
    """Parse the same ``\\n§\\n`` entry format Hermes MemoryStore uses.

    ``utf-8-sig`` handles BOM; CRLF/CR are normalised before splitting so a
    Windows-written file does not collapse into one huge entry.
    """
    raw = Path(path).read_text(encoding="utf-8-sig")
    raw = raw.replace("\r\n", "\n").replace("\r", "\n")
    return [part.strip() for part in raw.split("\n§\n") if part.strip()]


def _backup(path: Path) -> None:
    if not path.exists():
        return
    stamp = int(time.time())
    target = path.with_name(f"{path.name}.bak.{stamp}")
    shutil.copy2(path, target)


def migrate_hermes_memory(hermes_home: Path, db_path: Path, *,
                          dry_run: bool = False, backup: bool = True) -> dict:
    home = Path(hermes_home)
    memories = home / "memories"
    sources = [
        ("memory", memories / "MEMORY.md", "default"),
        ("user", memories / "USER.md", "user"),
    ]
    parsed_counts: dict[str, int] = {}
    for target, path, _scope in sources:
        parsed_counts[target] = len(parse_memory_file(path)) if path.exists() else 0
    total = sum(parsed_counts.values())

    if dry_run:
        return {"parsed": total, "by_source": parsed_counts,
                "written": 0, "merged": 0, "dry_run": True}

    if backup:
        for _target, path, _scope in sources:
            _backup(path)

    from ouroboros_mem import MemoryCore

    core = MemoryCore(str(db_path))
    written = 0
    merged = 0
    try:
        for target, path, scope in sources:
            if not path.exists():
                continue
            for content in parse_memory_file(path):
                result = core.write(
                    "semantic",
                    content,
                    source={
                        "type": "hermes_legacy",
                        "trust": 0.9,
                        "ref": path.name,
                        "tool": "hermes_memory_migration",
                    },
                    scope=scope,
                    memory_type="core",
                    structured={"hermes_target": target},
                )
                if result.get("status") == "merged":
                    merged += 1
                else:
                    written += 1
    finally:
        core.close()

    return {"parsed": total, "by_source": parsed_counts,
            "written": written, "merged": merged, "dry_run": False}
