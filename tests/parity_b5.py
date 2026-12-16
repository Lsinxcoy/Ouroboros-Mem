"""PORT47 B5 对拍（副本库）：maintain(dry)/dream(dry)/consolidate_episodic/
jobs_enqueue+jobs_list+jobs_stats+jobs_pump/reflect/graph/reload_config。

纪律：副本库；maintain/dream 只验 dry_run；jobs_pump 只在 jobs_disabled
或空队列口径下对拍（不触发真实消费循环的不可逆路径外）；reflect 用已知
trigger 模板（topic 缺参时两侧应同为 queued/error 口径，只比键集）。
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
                for t in ("items", "audit", "jobs", "tombstones")}
    finally:
        c.close()


def scenario(core, db_path):
    before = counts(db_path)
    out = {}
    # maintain dry
    m = core.maintain(dry_run=True)
    out["maintain_keys"] = sorted(m.keys()) if isinstance(m, dict) else type(m).__name__
    out["maintain_dry"] = m.get("dry_run") if isinstance(m, dict) else None
    out["maintain_counts"] = m.get("counts") if isinstance(m, dict) else None
    # dream dry
    d = core.dream(window=50, dry_run=True, min_cluster=3)
    out["dream_keys"] = sorted(d.keys()) if isinstance(d, dict) else type(d).__name__
    # consolidate_episodic（默认关 → disabled 口径）
    try:
        ce = core.consolidate_episodic(session="")
        out["consep"] = ce if isinstance(ce, dict) else str(ce)[:80]
    except Exception as e:  # noqa: BLE001
        out["consep"] = f"ERR {type(e).__name__}"
    # jobs: enqueue -> list -> stats -> pump
    try:
        j = core.jobs_enqueue("parity_probe_job", {"note": "b5"})
        out["enqueue_keys"] = sorted(j.keys()) if isinstance(j, dict) else type(j).__name__
    except Exception as e:  # noqa: BLE001
        out["enqueue"] = f"ERR {type(e).__name__}: {e}"
    jl = core.jobs_list()
    out["jobs_list_n"] = len(jl) if isinstance(jl, list) else type(jl).__name__
    js = core.jobs_stats()
    out["jobs_stats_keys"] = sorted(js.keys()) if isinstance(js, dict) else type(js).__name__
    pump = core.jobs_pump(budget_ms=50, max_jobs=8)
    out["pump_keys"] = sorted(pump.keys()) if isinstance(pump, dict) else type(pump).__name__
    out["pump_skipped_or_done"] = pump.get("skipped") if isinstance(pump, dict) else None
    # reflect（未知 trigger 应抛错，两侧同口径）
    try:
        r = core.reflect("parity_unknown_trigger_xyz", {})
        out["reflect_unknown"] = sorted(r.keys()) if isinstance(r, dict) else str(r)[:60]
    except Exception as e:  # noqa: BLE001
        out["reflect_unknown"] = f"ERR {type(e).__name__}"
    # graph（键集+计数；as_of=None）
    g = core.graph()
    out["graph_keys"] = sorted(g.keys()) if isinstance(g, dict) else type(g).__name__
    out["graph_nodes"] = len(g.get("nodes", [])) if isinstance(g, dict) else None
    out["graph_edges"] = len(g.get("edges", [])) if isinstance(g, dict) else None
    # reload_config：合法行 -> True；非法行 -> False
    out["reload_ok"] = bool(core.reload_config('{"reflect_budget": 7}'))
    out["reload_bad"] = bool(core.reload_config('not-json'))
    out["reload_list"] = bool(core.reload_config('[1,2]'))
    after = counts(db_path)
    out["delta"] = {k: after[k] - before[k] for k in before}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=r"C:/Users/41228/AppData/Local/hermes/memories/ouroboros_mem.db")
    ap.add_argument("--bridge-dir", required=True)
    args = ap.parse_args()

    tmp = tempfile.mkdtemp(prefix="parityb5_")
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
    chk("maintain_keys", ro["maintain_keys"] == po["maintain_keys"], f"rs={ro['maintain_keys']} py={po['maintain_keys']}")
    chk("maintain_counts", ro["maintain_counts"] == po["maintain_counts"], f"rs={ro['maintain_counts']} py={po['maintain_counts']}")
    chk("dream_keys", ro["dream_keys"] == po["dream_keys"], f"rs={ro['dream_keys']} py={po['dream_keys']}")
    chk("consep_eq", ro["consep"] == po["consep"], f"rs={ro['consep']} py={po['consep']}")
    chk("enqueue_keys", ro.get("enqueue_keys") == po.get("enqueue_keys"), f"rs={ro.get('enqueue_keys') or ro.get('enqueue')} py={po.get('enqueue_keys') or po.get('enqueue')}")
    chk("jobs_list_n", ro["jobs_list_n"] == po["jobs_list_n"], f"rs={ro['jobs_list_n']} py={po['jobs_list_n']}")
    chk("jobs_stats_keys", ro["jobs_stats_keys"] == po["jobs_stats_keys"], f"rs={ro['jobs_stats_keys']} py={po['jobs_stats_keys']}")
    chk("pump_keys", ro["pump_keys"] == po["pump_keys"], f"rs={ro['pump_keys']} py={po['pump_keys']}")
    chk("reflect_unknown_is_error", str(ro["reflect_unknown"]).startswith("ERR") and str(po["reflect_unknown"]).startswith("ERR"), "both raise")
    chk("graph_keys", ro["graph_keys"] == po["graph_keys"], f"rs={ro['graph_keys']} py={po['graph_keys']}")
    chk("graph_counts", ro["graph_nodes"] == po["graph_nodes"] and ro["graph_edges"] == po["graph_edges"], f"rs=({ro['graph_nodes']},{ro['graph_edges']}) py=({po['graph_nodes']},{po['graph_edges']})")
    chk("reload_trio", (ro["reload_ok"], ro["reload_bad"], ro["reload_list"]) == (po["reload_ok"], po["reload_bad"], po["reload_list"]), f"rs=({ro['reload_ok']},{ro['reload_bad']},{ro['reload_list']}) py=({po['reload_ok']},{po['reload_bad']},{po['reload_list']})")
    chk("delta_jobs", ro["delta"]["jobs"] == po["delta"]["jobs"], f"rs={ro['delta']} py={po['delta']}")
    print(f"B5_DONE fails={fails}")
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
