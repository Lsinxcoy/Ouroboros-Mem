"""Performance probe for the Rust PyO3 bridge (copy-DB, read-mostly).

Usage:
  python tests/perf_probe.py --bridge-dir <dir with ouroboros_mem_rust.cp314-win_amd64.pyd>
                             [--db <prod db>] [--n 3] [--json out.json]

Always exits 0 (not a gate; it records before/after). Timing: warmup 1 + n rounds,
reports min/med/max in ms.
"""
from __future__ import annotations

import argparse
import importlib.machinery
import importlib.util
import json
import os
import shutil
import statistics
import sys
import tempfile
import time


def load_rs(bridge_dir, db):
    pyd = os.path.join(bridge_dir, "ouroboros_mem_rust.cp314-win_amd64.pyd")
    loader = importlib.machinery.ExtensionFileLoader("ouroboros_mem_rust", pyd)
    spec = importlib.util.spec_from_loader("ouroboros_mem_rust", loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["ouroboros_mem_rust"] = mod
    spec.loader.exec_module(mod)
    return mod.MemoryCore(db)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=r"C:/Users/41228/AppData/Local/hermes/memories/ouroboros_mem.db")
    ap.add_argument("--bridge-dir", required=True)
    ap.add_argument("--n", type=int, default=3)
    ap.add_argument("--json", default="")
    args = ap.parse_args()

    tmp = tempfile.mkdtemp(prefix="perfprobe_")
    db = os.path.join(tmp, "copy.db")
    shutil.copyfile(args.db, db)
    for suf in ("-wal", "-shm"):
        s = args.db + suf
        if os.path.exists(s):
            shutil.copyfile(s, db + suf)

    t0 = time.perf_counter()
    core = load_rs(args.bridge_dir, db)
    open_ms = round((time.perf_counter() - t0) * 1000, 1)

    q = "部署 记忆"
    cases = [
        ("get_item", lambda: core.get_item("M-1796447237-a733e5e0")),
        ("query_default", lambda: core.query(q, k=5)),
        ("query_item_only", lambda: core.query(q, k=5, levels=("item",))),
        ("query_chunk_only", lambda: core.query(q, k=5, levels=("chunk",))),
        ("query_nocount", lambda: core.query(q, k=5, track=False, record_event=False)),
        ("recall_by_query", lambda: core.recall(q, k=5, mode="by_query")),
        ("query_hybrid_v2", lambda: core.query_hybrid_v2(q, k=5, return_meta=True)),
        ("query_expanded", lambda: core.query_expanded(q, k=5)),
        ("list_items", lambda: core.list_items()),
    ]
    out = {"open_ms": open_ms, "bridge_dir": args.bridge_dir, "n": args.n}
    for name, fn in cases:
        try:
            fn()  # warmup
        except Exception as exc:  # noqa: BLE001
            out[name] = {"error": f"{type(exc).__name__}: {exc}"}
            continue
        xs = []
        for _ in range(args.n):
            t = time.perf_counter()
            fn()
            xs.append((time.perf_counter() - t) * 1000)
        out[name] = {"min": round(min(xs), 1), "med": round(statistics.median(xs), 1),
                     "max": round(max(xs), 1)}

    for name, fn in cases:
        v = out.get(name) or {}
        if "error" in v:
            print(f"{name:18s} ERROR {v['error']}")
        elif "min" in v:
            print(f"{name:18s} min={v['min']:8.1f} med={v['med']:8.1f} max={v['max']:8.1f} ms")
    print(f"open={open_ms} ms")
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(out, fh, ensure_ascii=False, indent=2)
        print("wrote", args.json)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
