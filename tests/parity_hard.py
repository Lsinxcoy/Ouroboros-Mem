"""PORT47 未验路径对拍：purge(hard=True) 与 forget(dry_run=False)（副本库）。

安全纪律：只在临时副本上执行破坏性操作；id 选择用 SQL 确定性取一条 archived。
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


def pick_archived(db):
    c = sqlite3.connect("file:" + db + "?mode=ro", uri=True)
    try:
        row = c.execute(
            "SELECT id FROM items WHERE tier='archived' ORDER BY id LIMIT 1").fetchone()
        return row[0] if row else None
    finally:
        c.close()


def scenario(core, archived_id, fresh_id):
    out = {}
    # 1) 非归档条目 hard purge -> not-archived
    r0 = core.purge(fresh_id, hard=True, reason="parity-hard")
    out["purge_nonarchived"] = {k: r0.get(k) for k in ("purged", "reason")}
    # 2) 归档条目 hard purge -> purged True
    r1 = core.purge(archived_id, hard=True, reason="parity-hard")
    out["purge_archived"] = {k: r1.get(k) for k in ("purged", "tombstoned", "reason")}
    out["archived_gone"] = core.get_item(archived_id) is None
    # 3) forget(retention, dry_run=False)
    fr = core.forget(policy="retention", dry_run=False)
    out["forget_keys"] = sorted(fr.keys())
    out["forget_candidates_n"] = len(fr.get("candidates") or [])
    out["forget_archived_n"] = len(fr.get("archived") or [])
    out["forget_purged_n"] = len(fr.get("purged") or [])
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=r"C:/Users/41228/AppData/Local/hermes/memories/ouroboros_mem.db")
    ap.add_argument("--bridge-dir", required=True)
    args = ap.parse_args()

    tmp = tempfile.mkdtemp(prefix="parityhard_")
    rs_db = os.path.join(tmp, "rs.db")
    py_db = os.path.join(tmp, "py.db")
    for dst in (rs_db, py_db):
        shutil.copyfile(args.db, dst)
        for suf in ("-wal", "-shm"):
            s = args.db + suf
            if os.path.exists(s):
                shutil.copyfile(s, dst + suf)

    archived_id = pick_archived(rs_db)
    sys.path.insert(0, r"E:/Ouroboros Mem/src")
    from ouroboros_mem import MemoryCore as PyCore  # noqa: E402

    rs = load_rs(args.bridge_dir, rs_db)
    pc = PyCore(py_db)
    SRC = {"type": "interaction", "trust": 0.9, "ref": "test:hard"}
    a = rs.write("semantic", "parity-hard-fresh-probe", SRC)
    b = pc.write("semantic", "parity-hard-fresh-probe", SRC)
    fresh_rs = a["id"] if isinstance(a, dict) else a.get("id")
    fresh_py = b["id"] if isinstance(b, dict) else b.get("id")
    # 两侧新写的 id 若不同（时间戳随机），各自用各自的 fresh id
    ro = scenario(rs, archived_id, fresh_rs)
    po = scenario(pc, archived_id, fresh_py)
    print("ARCHIVED_ID:", archived_id)
    print("RUST  :", ro)
    print("PYTHON:", po)
    fails = 0
    for k in sorted(set(ro) | set(po)):
        ok = ro.get(k) == po.get(k)
        print(f"{'PASS' if ok else 'FAIL'} {k} rs={ro.get(k)} py={po.get(k)}")
        if not ok:
            fails += 1
    print(f"HARD_DONE fails={fails}")
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
