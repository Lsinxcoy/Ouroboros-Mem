#!/usr/bin/env python
"""Verify the Ouroboros Hermes provider against a real HERMES_HOME."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_DEFAULT_HERMES_SRC = Path("$HERMES_HOME/hermes-agent")
_SOURCE = _ROOT / "integrations" / "hermes_memory_provider"


def _load(hesrc: Path):
    if str(hesrc) not in sys.path:
        sys.path.insert(0, str(hesrc))
    from plugins.memory import load_memory_provider
    return load_memory_provider


def verify(hermes_home: Path, *, hesrc: Path, install_if_temp: bool = False) -> dict:
    home = Path(hermes_home)
    if install_if_temp:
        plugins = home / "plugins"
        plugins.mkdir(parents=True, exist_ok=True)
        dest = plugins / "ouroboros-mem"
        if not dest.exists():
            shutil.copytree(_SOURCE, dest)
    else:
        dest = home / "plugins" / "ouroboros-mem"
        if not dest.exists():
            return {"provider_loaded": False, "error": f"missing plugin: {dest}"}

    os.environ["HERMES_HOME"] = str(home)
    os.environ.pop("OURO_MEM_DB", None)
    loader = _load(hesrc)
    provider = loader("ouroboros-mem", register_skills=False)
    if provider is None:
        return {"provider_loaded": False, "error": "loader returned None"}

    result = {"provider_loaded": True, "db_path": "", "prefetch_hit": False,
              "restart_persisted": False, "isolation_ok": False}
    provider.initialize("s1", hermes_home=str(home), platform="cli",
                        agent_context="primary")
    result["db_path"] = str(getattr(provider, "_db_path", ""))
    provider.sync_turn("verify token 18080", "")
    result["prefetch_hit"] = "18080" in provider.prefetch("18080")
    provider.shutdown()

    second = loader("ouroboros-mem", register_skills=False)
    assert second is not None
    second.initialize("s1", hermes_home=str(home), platform="cli",
                      agent_context="primary")
    result["restart_persisted"] = "18080" in second.prefetch("18080")
    second.shutdown()

    other_home = Path(tempfile.mkdtemp(prefix="ouro-hermes-isolation-"))
    other_dest = other_home / "plugins" / "ouroboros-mem"
    shutil.copytree(_SOURCE, other_dest)
    os.environ["HERMES_HOME"] = str(other_home)
    other = loader("ouroboros-mem", register_skills=False)
    if other is not None:
        other.initialize("s1", hermes_home=str(other_home), platform="cli",
                         agent_context="primary")
        result["isolation_ok"] = "18080" not in other.prefetch("18080")
        other.shutdown()
    os.environ["HERMES_HOME"] = str(home)
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--home", type=Path,
                        default=Path(os.environ.get("HERMES_HOME", "")) if os.environ.get("HERMES_HOME") else None)
    parser.add_argument("--hermes-src", type=Path, default=_DEFAULT_HERMES_SRC)
    parser.add_argument("--temp", action="store_true")
    args = parser.parse_args()
    temp_dir = None
    if args.temp or args.home is None:
        temp_dir = tempfile.mkdtemp(prefix="ouro-hermes-verify-")
        home = Path(temp_dir)
        result = verify(home, hesrc=args.hermes_src, install_if_temp=True)
        result["temp_home"] = str(home)
    else:
        result = verify(args.home, hesrc=args.hermes_src, install_if_temp=False)
        result["home"] = str(args.home)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if all(result.get(k) is True for k in
                    ("provider_loaded", "prefetch_hit", "restart_persisted", "isolation_ok")
                    ) else 1


if __name__ == "__main__":
    raise SystemExit(main())
