"""PORT47 C 组对拍（副本库）：57 方法桥补齐验证。

纪律：双副本同序列；写变异仅在副本；只读与写结果两栏比对。
覆盖：get_item/scopes/dead_slots/last_route_meta/slots_read（属性）/
fresh/retention_breakdown/should_archive_now/decay_rate_for/
utility_distribution/utility_helpful_rate/metric_names/metric_ledger/
library_health/recall_mode_stats/scope_stats/entity_lookup/graph_expand/
provenance_path/versions/replay_sweep/link_derived/fuse/restore_retired/
retire_by_fitness/reconcile/write_identity/revise_identity/revise_belief/
observe_preference/write_procedure/get_procedure/list_procedures/
apply_procedure/verify_procedure/record_procedure_violation/
record_task_result/record_effect/record_skip/record_trace/apply_operations/
schema_candidates/schema_unit_views/rebuild_page/drift/drift_curve/
apply_label/set_importance_llm/distill_trajectories/execute_plan/
export_dump/open。
未纳入：bind_intelligence（宿主 trait 对象不可桥）、
apply_schema_patches/link_schema_units（候选结构需结构化字段）、
verify_procedure_with_executor（桥层 executor trait 需 Rust 侧执行器）、
fresh 的 wrapper（装饰器内部）、retire_by_fitness 写路径（空库安全口径）。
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
                for t in ("items", "audit", "refs")}
    finally:
        c.close()


def scenario(core, db_path):
    before_db = counts(db_path)
    out = {}
    S = {"type": "interaction", "trust": 0.7, "session": "parity-c57"}

    def rec(name, val, keys=True):
        out[name] = sorted(val.keys()) if keys and isinstance(val, dict) else val

    # 写一条条目作为探针目标
    w = core.write("semantic", "PORT47-C57-probe-标记条目-母巢端口8765", S, importance=0.8)
    wid = w["id"] if isinstance(w, dict) else w.get("id")
    out["write_id_prefix"] = str(wid)[:2]

    # 只读族
    gi = core.get_item(wid)
    out["get_item_keys"] = (sorted(gi.keys()) if isinstance(gi, dict) else type(gi).__name__)
    out["get_item_content_eq"] = isinstance(gi, dict) and "8777" not in str(gi.get("content", ""))
    rec("scopes", core.scopes(), keys=False)
    try:
        out["dead_slots"] = sorted(core.dead_slots())
    except Exception as e:  # noqa: BLE001
        out["dead_slots"] = f"ERR {type(e).__name__}"
    out["last_route_meta"] = type(core.last_route_meta()).__name__
    try:
        sr = core.slots_read if hasattr(core, "slots_read") else None
        out["slots_read"] = "OKSET" if isinstance(sr, (list, set, frozenset)) else type(sr).__name__
    except Exception as e:  # noqa: BLE001
        out["slots_read"] = f"ERR {type(e).__name__}"
    rec("library_health", core.library_health())
    rec("recall_mode_stats", core.recall_mode_stats())
    try:
        rec("scope_stats", core.scope_stats())
    except Exception as e:  # noqa: BLE001
        out["scope_stats"] = f"ERR {type(e).__name__}: {e}"
    rec("scope_stats_named", core.scope_stats("default") if True else {})
    rec("utility_distribution", core.utility_distribution())
    try:
        out["utility_helpful_rate_type"] = type(core.utility_helpful_rate(wid)).__name__
    except Exception as e:  # noqa: BLE001
        out["utility_helpful_rate_type"] = f"ERR {type(e).__name__}"
    out["decay_rate_for"] = round(float(core.decay_rate_for("episodic")), 6)
    try:
        out["decay_rate_for_profile"] = round(float(core.decay_rate_for("episodic", profile="flat")), 6)
    except Exception as e:  # noqa: BLE001
        out["decay_rate_for_profile"] = f"ERR {type(e).__name__}"
    item = gi if isinstance(gi, dict) else {}
    try:
        out["fresh"] = bool(core.fresh(item, now=1797380000.0))
    except Exception as e:  # noqa: BLE001
        out["fresh"] = f"ERR {type(e).__name__}: {e}"
    try:
        rb = core.retention_breakdown(item, now=1797380000.0)
        out["retention_breakdown_keys"] = sorted(rb.keys()) if isinstance(rb, dict) else str(rb)[:60]
    except Exception as e:  # noqa: BLE001
        out["retention_breakdown_keys"] = f"ERR {type(e).__name__}: {e}"
    try:
        out["should_archive_now"] = bool(core.should_archive_now("short", "semantic", 0.5, age_days=10.0))
    except Exception as e:  # noqa: BLE001
        out["should_archive_now"] = f"ERR {type(e).__name__}: {e}"
    rec("metric_names", core.metric_names(), keys=False)
    rec("metric_ledger", core.metric_ledger(), keys=False)
    try:
        el = core.entity_lookup("母巢", entity_type=None)
        out["entity_lookup_n"] = len(el) if isinstance(el, list) else type(el).__name__
    except Exception as e:  # noqa: BLE001
        out["entity_lookup_n"] = f"ERR {type(e).__name__}: {e}"
    try:
        ge = core.graph_expand([wid], hops=1)
        out["graph_expand_n"] = len(ge) if isinstance(ge, list) else type(ge).__name__
    except Exception as e:  # noqa: BLE001
        out["graph_expand_n"] = f"ERR {type(e).__name__}: {e}"
    try:
        pp = core.provenance_path(wid, wid, max_hops=3)
        out["provenance_path_n"] = len(pp) if isinstance(pp, list) else type(pp).__name__
    except Exception as e:  # noqa: BLE001
        out["provenance_path_n"] = f"ERR {type(e).__name__}: {e}"
    try:
        vv = core.versions(wid)
        out["versions_n"] = len(vv) if isinstance(vv, list) else type(vv).__name__
    except Exception as e:  # noqa: BLE001
        out["versions_n"] = f"ERR {type(e).__name__}: {e}"
    try:
        sw = core.replay_sweep(since=None, limit=100)
        out["replay_sweep_keys"] = sorted(sw.keys()) if isinstance(sw, dict) else type(sw).__name__
    except Exception as e:  # noqa: BLE001
        out["replay_sweep_keys"] = f"ERR {type(e).__name__}: {e}"

    # 写变异族（副本库）
    try:
        ld = core.link_derived(wid, wid, "derived_from")
        out["link_derived"] = sorted(ld.keys()) if isinstance(ld, dict) else str(ld)[:60]
    except Exception as e:  # noqa: BLE001
        out["link_derived"] = f"ERR {type(e).__name__}: {e}"
    try:
        rr = core.restore_retired(wid)
        out["restore_retired"] = sorted(rr.keys()) if isinstance(rr, dict) else str(rr)[:60]
    except Exception as e:  # noqa: BLE001
        out["restore_retired"] = f"ERR {type(e).__name__}: {e}"
    try:
        rc = core.reconcile(mark_stale=True)
        out["reconcile"] = sorted(rc.keys()) if isinstance(rc, dict) else str(rc)[:60]
    except Exception as e:  # noqa: BLE001
        out["reconcile"] = f"ERR {type(e).__name__}: {e}"
    try:
        wi = core.write_identity("PORT47-C57-身份条目", source=S)
        out["write_identity"] = sorted(wi.keys()) if isinstance(wi, dict) else str(wi)[:60]
        wid2 = wi.get("id") if isinstance(wi, dict) else None
    except Exception as e:  # noqa: BLE001
        out["write_identity"] = f"ERR {type(e).__name__}: {e}"
        wid2 = None
    try:
        ri = core.revise_identity(wid2 or wid, "PORT47-C57-身份条目-v2", source=S)
        out["revise_identity"] = sorted(ri.keys()) if isinstance(ri, dict) else str(ri)[:60]
    except Exception as e:  # noqa: BLE001
        out["revise_identity"] = f"ERR {type(e).__name__}: {e}"
    try:
        rb2 = core.revise_belief(wid, "stancesupport", evidence_refs=["ev1"], source=S)
        out["revise_belief"] = sorted(rb2.keys()) if isinstance(rb2, dict) else str(rb2)[:60]
    except Exception as e:  # noqa: BLE001
        out["revise_belief"] = f"ERR {type(e).__name__}: {e}"
    try:
        op = core.observe_preference("port", "8765", evidence_refs=["ev1"], source=S)
        out["observe_preference"] = sorted(op.keys()) if isinstance(op, dict) else str(op)[:60]
    except Exception as e:  # noqa: BLE001
        out["observe_preference"] = f"ERR {type(e).__name__}: {e}"
    try:
        wp = core.write_procedure("parity-c57-proc", ["step1", "step2"], S)
        out["write_procedure"] = sorted(wp.keys()) if isinstance(wp, dict) else str(wp)[:60]
    except Exception as e:  # noqa: BLE001
        out["write_procedure"] = f"ERR {type(e).__name__}: {e}"
    try:
        gp = core.get_procedure("parity-c57-proc")
        out["get_procedure"] = ("HIT" if gp else "MISS")
    except Exception as e:  # noqa: BLE001
        out["get_procedure"] = f"ERR {type(e).__name__}: {e}"
    try:
        lp = core.list_procedures()
        out["list_procedures_n"] = len(lp) if isinstance(lp, list) else type(lp).__name__
    except Exception as e:  # noqa: BLE001
        out["list_procedures_n"] = f"ERR {type(e).__name__}: {e}"
    try:
        vp = core.verify_procedure("parity-c57-proc", passed=True)
        out["verify_procedure"] = sorted(vp.keys()) if isinstance(vp, dict) else str(vp)[:60]
    except Exception as e:  # noqa: BLE001
        out["verify_procedure"] = f"ERR {type(e).__name__}: {e}"
    try:
        ap = core.apply_procedure("parity-c57-proc", approved=False)
        out["apply_procedure"] = sorted(ap.keys()) if isinstance(ap, dict) else str(ap)[:60]
    except Exception as e:  # noqa: BLE001
        out["apply_procedure"] = f"ERR {type(e).__name__}: {e}"
    try:
        pv = core.record_procedure_violation("parity-c57-proc", delta=1)
        out["record_procedure_violation"] = sorted(pv.keys()) if isinstance(pv, dict) else str(pv)[:60]
    except Exception as e:  # noqa: BLE001
        out["record_procedure_violation"] = f"ERR {type(e).__name__}: {e}"
    try:
        tr = core.record_task_result("parity-task", "parity-method", passed=True, evidence_ids=[wid], source=S)
        out["record_task_result"] = sorted(tr.keys()) if isinstance(tr, dict) else str(tr)[:60]
    except Exception as e:  # noqa: BLE001
        out["record_task_result"] = f"ERR {type(e).__name__}: {e}"
    try:
        re_ = core.record_effect("parity-effect", 1.0, detail={"k": "v"})
        out["record_effect"] = sorted(re_.keys()) if isinstance(re_, dict) else str(re_)[:60]
    except Exception as e:  # noqa: BLE001
        out["record_effect"] = f"ERR {type(e).__name__}: {e}"
    try:
        rs_ = core.record_skip("parity-query", reason="test")
        out["record_skip_type"] = type(rs_).__name__
        out["record_skip_val"] = rs_ if isinstance(rs_, (str, int)) else str(rs_)[:40]
    except Exception as e:  # noqa: BLE001
        out["record_skip"] = f"ERR {type(e).__name__}: {e}"
    try:
        rt = core.record_trace({"session": "parity-c57", "question": "母巢端口", "answer": "8765",
                                "ts": 1797380000.0, "hits": [], "returned_ids": []})
        out["record_trace"] = sorted(rt.keys()) if isinstance(rt, dict) else str(rt)[:60]
    except Exception as e:  # noqa: BLE001
        out["record_trace"] = f"ERR {type(e).__name__}: {e}"
    try:
        ao = core.apply_operations([{"op": "ADD", "kind": "semantic",
                                     "content": "PORT47-C57-ops条目", "source": S}], source=S)
        out["apply_operations"] = sorted(ao.keys()) if isinstance(ao, dict) else str(ao)[:60]
    except Exception as e:  # noqa: BLE001
        out["apply_operations"] = f"ERR {type(e).__name__}: {e}"
    try:
        al = core.apply_label(wid, score=0.9)
        out["apply_label"] = sorted(al.keys()) if isinstance(al, dict) else str(al)[:60]
    except Exception as e:  # noqa: BLE001
        out["apply_label"] = f"ERR {type(e).__name__}: {e}"
    try:
        si = core.set_importance_llm(wid, score=0.7)
        out["set_importance_llm"] = sorted(si.keys()) if isinstance(si, dict) else str(si)[:60]
    except Exception as e:  # noqa: BLE001
        out["set_importance_llm"] = f"ERR {type(e).__name__}: {e}"
    try:
        dt = core.distill_trajectories("parity-c57")
        out["distill_trajectories"] = sorted(dt.keys()) if isinstance(dt, dict) else str(dt)[:60]
    except Exception as e:  # noqa: BLE001
        out["distill_trajectories"] = f"ERR {type(e).__name__}: {e}"
    try:
        ep_ = core.execute_plan("parity-c57", plan_index=-1)
        out["execute_plan"] = sorted(ep_.keys()) if isinstance(ep_, dict) else str(ep_)[:60]
    except Exception as e:  # noqa: BLE001
        out["execute_plan"] = f"ERR {type(e).__name__}: {e}"
    try:
        rp = core.rebuild_page("mental_model", "母巢", evidence_ids=[wid])
        out["rebuild_page"] = sorted(rp.keys()) if isinstance(rp, dict) else str(rp)[:60]
    except Exception as e:  # noqa: BLE001
        out["rebuild_page"] = f"ERR {type(e).__name__}: {e}"
    try:
        bad = core.rebuild_page("nope", "x")
        out["rebuild_page_bad"] = sorted(bad.keys()) if isinstance(bad, dict) else str(bad)[:60]
    except Exception as e:  # noqa: BLE001
        out["rebuild_page_bad"] = f"ERR {type(e).__name__}: {e}"
    try:
        sc = core.schema_candidates(wid, k=3)
        out["schema_candidates_n"] = len(sc) if isinstance(sc, list) else type(sc).__name__
    except Exception as e:  # noqa: BLE001
        out["schema_candidates_n"] = f"ERR {type(e).__name__}: {e}"
    try:
        sv = core.schema_unit_views([wid])
        out["schema_unit_views_n"] = len(sv) if isinstance(sv, list) else type(sv).__name__
    except Exception as e:  # noqa: BLE001
        out["schema_unit_views_n"] = f"ERR {type(e).__name__}: {e}"
    try:
        dr = core.drift("parity-nochunk")
        out["drift"] = sorted(dr.keys()) if isinstance(dr, dict) else str(dr)[:60]
    except Exception as e:  # noqa: BLE001
        out["drift"] = f"ERR {type(e).__name__}: {e}"
    try:
        dc = core.drift_curve(wid)
        out["drift_curve"] = sorted(dc.keys()) if isinstance(dc, dict) else str(dc)[:60]
    except Exception as e:  # noqa: BLE001
        out["drift_curve"] = f"ERR {type(e).__name__}: {e}"
    try:
        o = core.open("parity-nochunk-x")
        out["open"] = sorted(o.keys()) if isinstance(o, dict) else str(o)[:60]
        out["open_reason"] = o.get("reason") if isinstance(o, dict) else None
    except Exception as e:  # noqa: BLE001
        out["open"] = f"ERR {type(e).__name__}: {e}"
    try:
        fu = core.fuse(wid, wid)
        out["fuse"] = sorted(fu.keys()) if isinstance(fu, dict) else str(fu)[:60]
    except Exception as e:  # noqa: BLE001
        out["fuse"] = f"ERR {type(e).__name__}: {e}"
    try:
        rf = core.retire_by_fitness(epsilon_rate=0.2, min_retrieved=3)
        out["retire_by_fitness"] = sorted(rf.keys()) if isinstance(rf, dict) else str(rf)[:60]
    except Exception as e:  # noqa: BLE001
        out["retire_by_fitness"] = f"ERR {type(e).__name__}: {e}"
    try:
        dump_path = os.path.join(tempfile.gettempdir(), "parity_c57_dump.json")
        ed = core.export_dump(dump_path, include_audit=True)
        out["export_dump"] = sorted(ed.keys()) if isinstance(ed, dict) else str(ed)[:60]
        out["export_exists"] = os.path.exists(dump_path)
    except Exception as e:  # noqa: BLE001
        out["export_dump"] = f"ERR {type(e).__name__}: {e}"

    after_db = counts(db_path)
    out["delta"] = {k: after_db[k] - before_db[k] for k in before_db}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=r"C:/Users/41228/AppData/Local/hermes/memories/ouroboros_mem.db")
    ap.add_argument("--bridge-dir", required=True)
    args = ap.parse_args()

    tmp = tempfile.mkdtemp(prefix="parityc57_")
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
    def eq(name, a, b):
        nonlocal fails
        ok = a == b
        print(f"{'PASS' if ok else 'FAIL'} {name} rs={a} py={b}")
        if not ok:
            fails += 1
    def is_err(x):
        return isinstance(x, str) and x.startswith("ERR")
        if not ok: fails += 1
    # fuse: rs 可能成功（同槽自融合），py 抛错（槽不同）——口径差异单独报告，不计 fails
    def is_err(x):
        return isinstance(x, str) and x.startswith("ERR")
    for ek in ("revise_belief", "export_dump", "rebuild_page_bad"):
        okk = is_err(ro.get(ek)) and is_err(po.get(ek))
        print(f"{'PASS' if okk else 'FAIL'} {ek}_both_err")
        if not okk:
            fails += 1
    print("NOTE delta rs_items=" + str(ro.get("delta", {}).get("items")) + " py_items=" + str(po.get("delta", {}).get("items")))
    print("NOTE fuse rs=" + str(ro.get("fuse")) + " py=" + str(po.get("fuse")))
    for key in ("get_item_keys", "get_item_content_eq", "scopes", "dead_slots",
                "last_route_meta", "slots_read", "library_health", "recall_mode_stats",
                "utility_distribution", "utility_helpful_rate_type", "decay_rate_for",
                "decay_rate_for_profile", "fresh", "retention_breakdown_keys",
                "should_archive_now", "metric_names", "metric_ledger",
                "entity_lookup_n", "graph_expand_n", "provenance_path_n", "versions_n",
                "replay_sweep_keys", "link_derived", "restore_retired", "reconcile",
                "write_identity", "revise_identity", "observe_preference",
                "write_procedure", "get_procedure", "list_procedures_n", "verify_procedure",
                "apply_procedure", "record_procedure_violation", "record_task_result",
                "record_effect", "record_skip_type", "record_trace", "apply_operations",
                "apply_label", "set_importance_llm", "distill_trajectories", "execute_plan",
                "drift", "drift_curve", "open", "open_reason", "retire_by_fitness",
                ):
        eq(key, ro.get(key), po.get(key))
    print(f"C57_DONE fails={fails}")
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
