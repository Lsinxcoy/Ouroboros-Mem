#!/usr/bin/env python
"""CLI wrapper for the Hermes memory-file migration."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(_ROOT / "src"))

from integrations.hermes_memory_provider.migrate import migrate_hermes_memory


def _default_home() -> Path:
    local = os.environ.get("LOCALAPPDATA")
    return Path(local) / "hermes" if local else Path.home() / ".hermes"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--hermes-home", type=Path, default=_default_home())
    parser.add_argument("--db", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--no-backup", action="store_true")
    args = parser.parse_args()
    db = args.db or args.hermes_home / "memories" / "ouroboros_mem.db"
    result = migrate_hermes_memory(
        args.hermes_home, db,
        dry_run=args.dry_run, backup=not args.no_backup,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
