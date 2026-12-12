#!/usr/bin/env python3
"""S5 库健康周报（强化方案第 5 项）：kind/status 分桶 + 双口径规模 + 增长速率。

用法：
    python scripts/library_health.py --db PATH [--out docs/library_health.json]

峰值/最终双口径（SkillSmith 弱点 8：原文混用两口径）：
  current = 当前 items 总数；peak = 历史快照最大规模（无历史表时以 current 为下界，明示）。
本脚本只读，不改库。
"""
from __future__ import annotations

import argparse
import json
import sys


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="library health weekly report (read-only)")
    ap.add_argument("--db", required=True)
    ap.add_argument("--out", default="")
    args = ap.parse_args(argv)
    try:
        from ouroboros_mem import MemoryCore
    except ImportError:
        print(json.dumps({"error": "ouroboros_mem not importable; set PYTHONPATH=src"}))
        return 1
    core = MemoryCore(args.db)
    try:
        rep = core.library_health()
        rep["utility_distribution"] = core.utility_distribution()
        rep["recall_mode_stats"] = core.recall_mode_stats()
    finally:
        core.close()
    text = json.dumps(rep, ensure_ascii=False, indent=2)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(text)
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
