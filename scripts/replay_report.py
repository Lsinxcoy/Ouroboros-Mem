"""DREAMING 只读周报：台账回放聚合（照 library_health 形态，不写库）。"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from ouroboros_mem import MemoryCore  # noqa: E402


def main() -> None:
    db = os.environ.get("OURO_MEM_DB") or os.path.expanduser(
        "~/.hermes/memories/ouroboros_mem.db")
    m = MemoryCore(db, config={"replay_sweep_enabled": True})
    rep = m.replay_sweep()
    print(json.dumps(rep, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
