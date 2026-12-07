#!/usr/bin/env python
"""Sync the repo copy of the Hermes provider into the user plugin directory."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
from pathlib import Path

_FILES = {
    "__init__.py": "__init__.py",
    "plugin.yaml": "plugin.yaml",
    "config_schema.py": "config_schema.py",
    # Host adapter is copied into the plugin dir so the installed plugin does
    # not depend on the repository root being importable.
    "openai_embedder.py": "../embeddings/openai_embedder.py",
}


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def sync_hermes_provider(src: Path, dest: Path, *, check: bool = False) -> dict:
    src = Path(src)
    dest = Path(dest)
    missing: list[str] = []
    changed: list[str] = []
    for name, relative in _FILES.items():
        source = src / relative
        target = dest / name
        if not source.exists():
            continue
        if not target.exists():
            missing.append(name)
        elif _sha(source) != _sha(target):
            changed.append(name)
    details = []
    if missing:
        details.append("missing: " + ", ".join(missing))
    if changed:
        details.append("changed: " + ", ".join(changed))
    clean = not missing and not changed

    if check:
        return {"clean": clean, "missing": missing, "changed": changed,
                "details": details, "dest": str(dest)}

    dest.mkdir(parents=True, exist_ok=True)
    for name, relative in _FILES.items():
        source = src / relative
        if source.exists():
            shutil.copy2(source, dest / name)
    return {"clean": True, "missing": [], "changed": [], "details": [],
            "dest": str(dest)}


def _default_dest() -> Path:
    local = os.environ.get("LOCALAPPDATA")
    root = Path(local) / "hermes" if local else Path.home() / ".hermes"
    return root / "plugins" / "ouroboros-mem"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--src", type=Path,
                        default=Path(__file__).resolve().parents[1]
                        / "integrations" / "hermes_memory_provider")
    parser.add_argument("--dest", type=Path, default=_default_dest())
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    result = sync_hermes_provider(args.src, args.dest, check=args.check)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["clean"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
