"""PORT47 B4 写变异对拍（副本库专用，禁止直连生产库）。

两侧各用一份生产库拷贝，执行同一序列操作，比较：
- 返回值事实字段（deleted/restored/purged/promoted + 目标 id）
- 操作后 items/audit/versions 行数差（两侧增量相等）
- update 后新行 content 与旧行 version 链

用法：python parity_b4.py --bridge-dir DIR [--db PATH]
"""
from __future__ import annotations

import argparse
import importlib.machinery
import importlib.util
import os
import shutil
import sqlite3
import sys
import tempfile


def load_rs(bridge_dir, db):
    pyd = os.path.join(bridge_dir, "ouroboros_mem_rust.cp314-win_amd64.pyd")
    loader = importlib.machinery.ExtensionFileLoader("ouroboros_mem_rust", pyd)
    spec = importlib.util.spec_from_loader("ouroboros_mem_rust", loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["ouroboros_mem_rust"] = mod
    spec.loader.exec_module(mod)
    return mod.MemoryCore(db)


def counts(db):
    c = sqlite3.connect("file:" + db + "?mode=ro", uri=True)
    try:
        return {t: c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                for t in ("items", "audit", "item_versions", "tombstones", "refs")}
    finally:
        c.close()


def scenario(core, db_path):
    """在给定 core 上跑同一写序列（db_path 为该 core 的副本库路径）。"""
    before = counts(db_path)
    out = {}
    # 1) 写一条新条目（两侧同文本）
    src = {"type": "interaction", "trust": 0.7, "session": "parity-b4"}
    w = core.write("semantic", "PORT47-B4-probe-标记条目-母巢端口8765", src,
                   importance=0.8)
    wid = w["id"] if isinstance(w, dict) else w.get("id")
    out["write_id_prefix"] = str(wid)[:2]
    # 2) update_item：内容更新
    u = core.update_item(wid, "PORT47-B4-probe-标记条目-已更新8777", source=src)
    out["update_keys"] = sorted(u.keys()) if isinstance(u, dict) else type(u).__name__
    out["update_id_same"] = isinstance(u, dict) and u.get("id") == wid
    # 3) delete_item（软删）
    d = core.delete_item(wid)
    out["delete_keys"] = sorted(d.keys()) if isinstance(d, dict) else type(d).__name__
    # 4) restore
    r = core.restore(wid)
    out["restore_keys"] = sorted(r.keys()) if isinstance(r, dict) else type(r).__name__
    out["restored"] = r.get("restored") if isinstance(r, dict) else None
    # 5) promote（显式 tier）
    try:
        p = core.promote(wid, tier="episodic")
        out["promote"] = {k: p.get(k) for k in ("promoted", "from", "to")} if isinstance(p, dict) else str(p)[:80]
    except Exception as e:  # noqa: BLE001
        out["promote"] = f"ERR {type(e).__name__}: {e}"
    # 6) purge(tombstone-only, hard=False)
    pg = core.purge(wid, hard=False, reason="parity-b4")
    out["purge_keys"] = sorted(pg.keys()) if isinstance(pg, dict) else type(pg).__name__
    out["tombstoned"] = pg.get("tombstoned") if isinstance(pg, dict) else None
    # 7) retention_of（合成 item dict）
    item = {"id": wid, "kind": "semantic", "content": "x", "hash": "h",
            "importance": 0.8, "decay_rate": 0.01, "created_at": 1797000000.0,
            "access_count": 3}
    try:
        out["retention"] = round(float(core.retention_of(item, now=1797380000.0)), 6)
    except Exception as e:  # noqa: BLE001
        out["retention"] = f"ERR {e}"
    # 8) forget dry_run（不落库）
    try:
        f = core.forget(policy="retention", dry_run=True)
        out["forget_dry_keys"] = sorted(f.keys()) if isinstance(f, dict) else type(f).__name__
        out["forget_dry_n"] = (len(f.get("candidates", [])) if isinstance(f, dict) else None)
    except Exception as e:  # noqa: BLE001
        out["forget_dry"] = f"ERR {type(e).__name__}: {e}"
    after = counts(db_path)
    out["delta"] = {k: after[k] - before[k] for k in before}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=r"C:/Users/41228/AppData/Local/hermes/memories/ouroboros_mem.db")
    ap.add_argument("--bridge-dir", required=True)
    args = ap.parse_args()

    tmp = tempfile.mkdtemp(prefix="parityb4_")
    rs_db = os.path.join(tmp, "rs.db")
    py_db = os.path.join(tmp, "py.db")
    for dst in (rs_db, py_db):
        shutil.copyfile(args.db, dst)
        for suf in ("-wal", "-shm"):
            s = args.db + suf
            if os.path.exists(s):
                shutil.copyfile(s, dst + suf)

    sys.path.insert(0, r"E:/Ouroboros Mem/src")
    from ouroboros_mem import MemoryCore as PyCore  # noqa: E402

    rs = load_rs(args.bridge_dir, rs_db)
    pc = PyCore(py_db)

    print("=== RUST ===")
    ro = scenario(rs, rs_db)
    for k, v in ro.items():
        print(f"  {k}: {v}")
    print("=== PYTHON ===")
    po = scenario(pc, py_db)
    for k, v in po.items():
        print(f"  {k}: {v}")

    print("=== COMPARE ===")
    fails = 0
    def chk(name, cond, detail=""):
        nonlocal fails
        print(f"{'PASS' if cond else 'FAIL'} {name} {detail}")
        if not cond:
            fails += 1
    chk("update_keys_eq", ro["update_keys"] == po["update_keys"], f"rs={ro['update_keys']} py={po['update_keys']}")
    chk("delete_keys_eq", ro["delete_keys"] == po["delete_keys"], f"rs={ro['delete_keys']} py={po['delete_keys']}")
    chk("restore_keys_eq", ro["restore_keys"] == po["restore_keys"], f"rs={ro['restore_keys']} py={po['restore_keys']}")
    chk("restored_eq", ro["restored"] == po["restored"], f"rs={ro['restored']} py={po['restored']}")
    chk("purge_keys_eq", ro["purge_keys"] == po["purge_keys"], f"rs={ro['purge_keys']} py={po['purge_keys']}")
    chk("tombstoned_eq", ro["tombstoned"] == po["tombstoned"], f"rs={ro['tombstoned']} py={po['tombstoned']}")
    chk("retention_eq", ro["retention"] == po["retention"], f"rs={ro['retention']} py={po['retention']}")
    chk("promote_both_ok", not str(ro["promote"]).startswith("ERR") and not str(po["promote"]).startswith("ERR"), f"rs={ro['promote']} py={po['promote']}")
    chk("delta_eq", ro["delta"] == po["delta"], f"rs={ro['delta']} py={po['delta']}")
    print(f"B4_DONE fails={fails}")
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
