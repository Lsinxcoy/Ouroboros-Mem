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
        rep["ref_relation_counts"] = core._store.ref_relation_counts()
        # N1 轻量版：four_network 四系计数（只读旁路统计，给视图层一个可观察消费面；
        # 正统 reflect/plan 闭环另案，不在此脚本内）。
        try:
            _rows = core._store._conn.execute(
                "SELECT network, COUNT(*) FROM items "
                "WHERE COALESCE(tier, '') != 'archived' GROUP BY network").fetchall()
            _counts = {str(r[0]): int(r[1]) for r in _rows if r[0] is not None}
        except Exception as _ex:  # fail-open 留痕，不静默归零误导判读
            print(f"four_network_counts query failed: {_ex}")
            _counts = {}
        rep["four_network_counts"] = {
            net: int(_counts.get(net, 0))
            for net in ("working", "semantic", "procedural", "episodic")
        }
        # W7 双名期：存量 experience 行并入 working 计数（迁移脚本跑前口径不丢数）
        rep["four_network_counts"]["working"] += int(_counts.get("experience", 0))
        # F3: 按 MODE_LAYER 汇总请求量（只读展示，口径仍为请求 mode）
        from ouroboros_mem.recall.registry import MODE_LAYER
        layer_counts: dict[str, int] = {}
        for mode, row in (rep["recall_mode_stats"].get("by_mode") or {}).items():
            canon = str(mode).removeprefix("recall:")
            layer = MODE_LAYER.get(canon, "unknown")
            layer_counts[layer] = layer_counts.get(layer, 0) + int(row.get("n") or 0)
        rep["recall_mode_layer_counts"] = layer_counts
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
