"""PORT47 对拍探针（B1 样板 → B2-B6 复用）。

同库拷贝两份（rs/py 各一份，避免互相写污染）→ 两侧 MemoryCore 同调一方法
→ 比较结果（id 集 / 键集 / 计数 / 序列）。只读方法可直连生产库副本；
写方法须用副本库且两侧各一份。

用法：
    python parity_probe.py [--db PATH] [--bridge-dir DIR] [--methods a,b,c]
默认：生产库拷贝；bridge 默认取 rust_new_7d0b900 暂存（最新隔离桥），
可用 --bridge-dir 指向 pybridge_pkg314 或 rust_engine。
"""
from __future__ import annotations

import argparse
import importlib.machinery
import importlib.util
import json
import os
import shutil
import sys
import tempfile


def load_rs_bridge(bridge_dir: str, db: str):
    pyd = os.path.join(bridge_dir, "ouroboros_mem_rust.cp314-win_amd64.pyd")
    if not os.path.exists(pyd):
        alt = os.path.join(bridge_dir, "ouroboros_mem_rust.cp311-win_amd64.pyd")
        pyd = alt
    loader = importlib.machinery.ExtensionFileLoader("ouroboros_mem_rust", pyd)
    spec = importlib.util.spec_from_loader("ouroboros_mem_rust", loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["ouroboros_mem_rust"] = mod
    spec.loader.exec_module(mod)
    return mod.MemoryCore(db)


def ids_of(rows):
    if not isinstance(rows, list):
        return None
    out = []
    for r in rows:
        if isinstance(r, dict):
            out.append(r.get("id") or r.get("item_id"))
        else:
            out.append(str(r))
    return out


def keys_of(v):
    if isinstance(v, dict):
        return sorted(v.keys())
    if isinstance(v, list):
        return f"list[{len(v)}]"
    return type(v).__name__


def compare(name, a, b):
    """返回 (ok, detail)。a=Rust, b=Python。"""
    if name in ("val_items", "dev_items", "heldout_items", "items_by_split"):
        ia, ib = ids_of(a), ids_of(b)
        if ia is None or ib is None:
            return False, f"not list: {type(a).__name__} vs {type(b).__name__}"
        return sorted(ia) == sorted(ib), f"rs={len(ia)} py={len(ib)}"
    if name == "config_view":
        ka, kb = keys_of(a), keys_of(b)
        return ka == kb, f"rs keys={ka[:8]} py keys={kb[:8]}"
    if name == "decay_profiles":
        la = list(a) if isinstance(a, (list, tuple)) else a
        lb = list(b) if isinstance(b, (list, tuple)) else b
        return la == lb, f"rs={la} py={lb}"
    if name in LIST_ID:
        ia, ib = ids_of(a), ids_of(b)
        if ia is None or ib is None:
            return False, f"not list: {type(a).__name__} vs {type(b).__name__}"
        if name in LIST_LEN and ia != ib:
            # 键集粗比兜底：长度+首元素键集
            ka = sorted(a[0].keys()) if a and isinstance(a[0], dict) else []
            kb = sorted(b[0].keys()) if b and isinstance(b[0], dict) else []
            return (len(ia) == len(ib) and ka == kb), f"len rs={len(ia)} py={len(ib)} keys_eq={ka == kb}"
        sa = sorted(x for x in ia if x is not None)
        sb = sorted(x for x in ib if x is not None)
        return sa == sb, f"rs={len(ia)} py={len(ib)} (none-id rs={sum(1 for x in ia if x is None)} py={sum(1 for x in ib if x is None)})"
    if name in DICT_KEYS:
        ka, kb = keys_of(a), keys_of(b)
        return ka == kb, f"rs keys={ka} py keys={kb}"
    if name == "trust_threshold":
        try:
            return abs(float(a) - float(b)) < 1e-9, f"rs={a} py={b}"
        except Exception:
            return False, f"rs={a!r} py={b!r}"
    # 默认：键集/计数粗比
    return keys_of(a) == keys_of(b), f"rs={keys_of(a)} py={keys_of(b)}"


READONLY = ["val_items", "dev_items", "heldout_items", "items_by_split",
            "config_view", "decay_profiles",
            "traces", "retrieval_stats", "retrieval_events", "write_stats",
            "route_stats", "audit", "effects", "effect_summary",
            "provenance_chain", "verify_provenance", "schema_info", "chunks",
            "series", "schema_links", "maintenance_receipts", "jobs_list",
            "jobs_stats", "trust_threshold"]

LIST_ID = {"val_items", "dev_items", "heldout_items", "items_by_split",
           "traces", "retrieval_events", "audit", "effects", "effect_summary",
           "provenance_chain", "chunks", "series", "schema_links",
           "maintenance_receipts", "jobs_list"}
DICT_KEYS = {"config_view", "retrieval_stats", "write_stats", "route_stats",
             "verify_provenance", "schema_info", "jobs_stats"}
LIST_LEN = {"retrieval_events", "audit", "effects", "provenance_chain",
            "chunks", "maintenance_receipts", "jobs_list"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=r"C:/Users/41228/AppData/Local/hermes/memories/ouroboros_mem.db")
    ap.add_argument("--bridge-dir", default=r"C:/Users/41228/AppData/Local/hermes/cache/scratch/rust_new_7d0b900")
    ap.add_argument("--methods", default=",".join(READONLY))
    args = ap.parse_args()

    tmp = tempfile.mkdtemp(prefix="parity47_")
    rs_db = os.path.join(tmp, "rs.db")
    py_db = os.path.join(tmp, "py.db")
    for dst in (rs_db, py_db):
        shutil.copyfile(args.db, dst)
        for suf in ("-wal", "-shm"):
            src = args.db + suf
            if os.path.exists(src):
                shutil.copyfile(src, dst + suf)

    sys.path.insert(0, r"E:/Ouroboros Mem/src")
    from ouroboros_mem import MemoryCore as PyCore  # noqa: E402

    rs = load_rs_bridge(args.bridge_dir, rs_db)
    pc = PyCore(py_db)

    Q = "母巢端口是多少"
    QUERY_METHODS = ["query_ex", "query_hybrid", "query_hybrid_meta", "query_expanded",
                     "query_fused", "query_diverse", "query_zones", "assemble_context"]
    print(f"parity probe: db={args.db} bridge={args.bridge_dir} tmp={tmp}")
    fails = 0
    for name in [m for m in args.methods.split(",") if m]:
        try:
            if name == "items_by_split":
                a, b = rs.items_by_split("val"), pc.items_by_split("val")
            elif name == "config_view":
                a, b = rs.config_view, pc.config_view
            elif name == "decay_profiles":
                a, b = rs.decay_profiles(), pc.decay_profiles()
            elif name == "trust_threshold":
                a, b = rs.trust_threshold, pc.trust_threshold
            elif name == "series":
                a, b = rs.series("write"), pc.series("write")
            elif name == "schema_links":
                a, b = rs.schema_links(), pc.schema_links()
            elif name == "traces":
                a, b = rs.traces(), pc.traces()
            elif name == "audit":
                a, b = rs.audit(), pc.audit()
            elif name == "route_stats":
                a, b = rs.route_stats(), pc.route_stats()
            elif name == "schema_info":
                a, b = rs.schema_info(), pc.schema_info()
            elif name == "jobs_stats":
                a, b = rs.jobs_stats(), pc.jobs_stats()
            elif name == "chunks":
                a, b = rs.chunks(), pc.chunks()
            elif name == "query_ex":
                a, b = rs.query_ex(Q, 8), pc.query_ex(Q, k=8)
            elif name == "query_hybrid":
                a, b = rs.query_hybrid(Q, 8), pc.query_hybrid(Q, k=8)
            elif name == "query_hybrid_meta":
                rm = rs.query_hybrid(Q, 8, return_meta=True)
                rm_py = pc.query_hybrid(Q, k=8, return_meta=True)
                a = rm.get("hits") if isinstance(rm, dict) else rm
                b = rm_py.get("hits") if isinstance(rm_py, dict) else rm_py
            elif name == "query_expanded":
                a, b = rs.query_expanded(Q, 8), pc.query_expanded(Q, k=8)
            elif name == "query_fused":
                a, b = rs.query_fused(Q, ("item", "chunk"), 8), pc.query_fused(Q, ("item", "chunk"), k=8)
            elif name == "query_diverse":
                a, b = rs.query_diverse(Q, 8), pc.query_diverse(Q, k=8)
            elif name == "query_zones":
                a, b = rs.query_zones(Q, 8), pc.query_zones(Q, k=8)
            elif name == "assemble_context":
                a, b = rs.assemble_context(Q, budget_tokens=1000), pc.assemble_context(Q, budget_tokens=1000)
                a = a.get("hits", []) if isinstance(a, dict) else a
                b = b.get("hits", []) if isinstance(b, dict) else b
            elif name == "verify_provenance":
                a, b = rs.verify_provenance(), pc.verify_provenance()
            else:
                a, b = getattr(rs, name)(), getattr(pc, name)()
        except Exception as e:  # noqa: BLE001
            print(f"FAIL {name}: EXC {type(e).__name__}: {e}")
            fails += 1
            continue
        ok, detail = compare(name, a, b)
        print(f"{'PASS' if ok else 'FAIL'} {name}: {detail}")
        if not ok:
            fails += 1
    print(f"PARITY_DONE fails={fails}")
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
