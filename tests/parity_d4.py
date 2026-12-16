"""PORT47 D 组对拍（4 方法，副本库）：
  bind_intelligence / apply_schema_patches / link_schema_units /
  verify_procedure_with_executor。

宿主对象（FakeEmbedder/FakeExtractor/FakeSchemaLinker/FakeSchemaUpdater/
FakeExecutor）由两侧各自注入的同一 Python 类提供（Rust 侧走 PyO3 适配器回调）。
"""
from __future__ import annotations

import argparse
import copy
import importlib.machinery
import importlib.util
import os
import shutil
import sqlite3
import sys
import tempfile

SRC = {"type": "interaction", "trust": 0.9, "ref": "test:d4"}


class FakeVectorIndex:
    def __init__(self):
        self.rows = {}
        self.upserts = 0
        self.searches = 0

    def upsert(self, item_id, vector, *, model_id, content_hash, ts):
        self.upserts += 1
        self.rows[item_id] = (len(vector), model_id)

    def remove(self, item_id):
        self.rows.pop(item_id, None)

    def search(self, vector, *, k, model_id, allowed_item_ids=None):
        self.searches += 1
        return []

    def rebuild(self, items):
        pass


class FakeReranker:
    def __init__(self):
        self.calls = 0
        self.last_n = 0

    def rerank(self, query, hits, *, k):
        self.calls += 1
        self.last_n = len(hits)
        return list(reversed(hits))[:k]


class FakeExecutor:
    """最小 replay 环境；确定性 snapshot/restore，按 case 的成功表返回。"""

    def __init__(self):
        self.env = {"state": 0}
        self.calls = {}

    def snapshot(self):
        return copy.deepcopy(self.env)

    def restore(self, token):
        self.env = token

    def run(self, procedure, case, *, apply=True):
        key = (procedure.get("procedure"), case.get("case_id"))
        n = self.calls.get(key, 0)
        self.calls[key] = n + 1
        success = bool(case.get("success_map", {}).get(procedure.get("procedure"), False))
        if (case.get("flip_after") and n >= 1
                and procedure.get("procedure") == case.get("flip_for", "deploy")):
            success = True
        return {"success": success,
                "oracle_success": bool(case.get("oracle_success", True)),
                "noop_success": bool(case.get("noop_success", False)),
                "tokens": 3, "trace_id": f"exec-{case.get('case_id')}-{n}"}


def _cases():
    return [
        {"case_id": "src", "kind": "source_replay",
         "success_map": {"d4-deploy": True, "d4-parent": True}},
        {"case_id": "near", "kind": "near_transfer", "flip_after": True,
         "success_map": {"d4-deploy": False, "d4-parent": False}},
        {"case_id": "fals", "kind": "falsification",
         "success_map": {"d4-deploy": False, "d4-parent": False}},
        {"case_id": "arch", "kind": "archived_regression",
         "success_map": {"d4-deploy": True, "d4-parent": True}},
        {"case_id": "bound", "kind": "boundary_contrast", "expected_success": False,
         "success_map": {"d4-deploy": False, "d4-parent": False}},
    ]


def load_rs(bridge_dir, db, config):
    pyd = os.path.join(bridge_dir, "ouroboros_mem_rust.cp314-win_amd64.pyd")
    loader = importlib.machinery.ExtensionFileLoader("ouroboros_mem_rust", pyd)
    spec = importlib.util.spec_from_loader("ouroboros_mem_rust", loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["ouroboros_mem_rust"] = mod
    spec.loader.exec_module(mod)
    return mod.MemoryCore(db, config=config)


def scenario(core, label):
    sys.path.insert(0, r"E:/Ouroboros Mem/src")
    from ouroboros_mem.intelligence.contracts import (
        SchemaLinkCandidate, SchemaPatchCandidate)
    from ouroboros_mem.intelligence.fakes import (
        FakeEmbedder, FakeExtractor, FakeSchemaLinker, FakeSchemaUpdater)

    out = {}

    # --- 1) bind_intelligence ---
    out["bind_empty"] = core.bind_intelligence()
    out["bind_embed"] = core.bind_intelligence(embedder=FakeEmbedder(dim=8))
    out["bind_more"] = core.bind_intelligence(
        extractor=FakeExtractor([]), schema_linker=FakeSchemaLinker(),
        schema_updater=FakeSchemaUpdater())
    out["bind_rest"] = core.bind_intelligence(
        vector_index=FakeVectorIndex(), reranker=FakeReranker())
    out["bind_keep"] = core.bind_intelligence()

    # --- 2) schema unit 条目 ---
    kw = {"schema_unit": True, "schema": {"keywords": ["keys"], "tags": ["test"]}}
    a = core.write("semantic", "Evan loses keys", SRC, structured=kw, scope="default")
    b = core.write("semantic", "Evan misplaced keys again", SRC,
                   structured={"schema_unit": True,
                               "schema": {"keywords": ["keys", "again"], "tags": ["test"]}},
                   scope="default")
    aid, bid = a["id"], b["id"]

    # --- 3) link_schema_units ---
    link = SchemaLinkCandidate(from_id=aid, to_id=bid, confidence=0.9, reason="same entity")
    lr = core.link_schema_units([link], model_id="fake", prompt_version="v1")
    out["link_keys"] = sorted(lr.keys())
    out["link_written"] = lr.get("written")
    out["link_rejected_n"] = len(lr.get("rejected") or [])
    out["link_count_a"] = len(core.schema_links(aid))

    # --- 4) apply_schema_patches ---
    patch = SchemaPatchCandidate(target_id=aid, content="Evan loses keys (updated)",
                                 keywords=("keys",), tags=("test",),
                                 confidence=0.9, reason="fake update")
    pr = core.apply_schema_patches([patch], model_id="fake", prompt_version="v1")
    out["patch_keys"] = sorted(pr.keys())
    out["patch_written"] = pr.get("written")
    out["patch_rejected_n"] = len(pr.get("rejected") or [])
    ai = core.get_item(aid)
    out["old_valid_to_set"] = ai.get("valid_to") is not None

    # --- 5) verify_procedure_with_executor ---
    wp = core.write_procedure("d4-deploy", ["build", "test"], SRC, status="draft")
    out["wp_keys"] = sorted(wp.keys())
    try:
        vp = core.verify_procedure_with_executor(
            "d4-deploy", FakeExecutor(), _cases(),
            parent={"procedure": "d4-parent"}, repeat=2, sealed=True)
        out["vpe_keys"] = sorted(vp.keys())
        out["vpe_status"] = vp.get("status")
        out["vpe_verified"] = vp.get("verified")
        out["vpe_records"] = vp.get("records")
        probes = vp.get("probes") or {}
        out["vpe_paired"] = probes.get("paired")
        out["vpe_env_ok"] = (vp.get("environment") or {}).get("ok")
    except Exception as e:  # noqa: BLE001
        out["vpe_err"] = f"{type(e).__name__}: {e}"

    # --- 6) 适配器真接线：extractor（ingest_turn）+ embedder（index_items） ---
    from ouroboros_mem.intelligence.fakes import FakeSchemaExtractor
    core.bind_intelligence(extractor=FakeSchemaExtractor(), embedder=FakeEmbedder(dim=8))
    ig = core.ingest_turn("我住在上海", "记住", inline=True)
    out["ingest_keys"] = sorted(ig.keys())
    out["ingest_status"] = ig.get("ingest_status")
    out["ingest_count"] = ig.get("count")
    out["ingest_written_n"] = len(ig.get("written") or [])
    idx = core.index_items()
    out["index_res"] = idx if isinstance(idx, dict) else str(idx)[:80]

    # --- 7) NFKC 对齐：全角/兼容字符 content_hash 应与规范形式同值 ---
    w1 = core.write("semantic", "Ｏｕｒｏｂｏｒｏｓ　ＮＦＫＣ　Ｐｒｏｂｅ", SRC)
    w2 = core.write("semantic", "ouroboros nfkc probe", SRC)
    out["nfkc_status"] = [w1.get("status"), w2.get("status")]
    out["nfkc_ids_same"] = w1.get("id") == w2.get("id")

    # --- 8) 宿主 reranker + vector_index 接线（hybrid_v2 路径） ---
    vi2, rr2 = FakeVectorIndex(), FakeReranker()
    core.bind_intelligence(embedder=FakeEmbedder(dim=8), vector_index=vi2, reranker=rr2)
    out["h_index"] = core.index_items()
    out["h_vi_upserts"] = vi2.upserts
    h1 = core.query_hybrid_v2("部署", k=5, rerank=False, return_meta=True)
    out["h_hits_norerank"] = [h["item"]["id"] for h in h1.get("hits", [])]
    out["h_channels"] = h1.get("channels")
    out["h_weights_keys"] = sorted((h1.get("weights") or {}).keys())
    out["h_vi_searches"] = vi2.searches
    out["h_rr_calls_0"] = rr2.calls
    h2 = core.query_hybrid_v2("部署", k=5, rerank=True, return_meta=True)
    out["h_hit_ids_rerank"] = [h["item"]["id"] for h in h2.get("hits", [])]
    out["h_rr_calls_1"] = rr2.calls
    out["h_rr_last_n"] = rr2.last_n
    out["h_vi_searches_2"] = vi2.searches

    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=r"C:/Users/41228/AppData/Local/hermes/memories/ouroboros_mem.db")
    ap.add_argument("--bridge-dir", required=True)
    args = ap.parse_args()

    tmp = tempfile.mkdtemp(prefix="parityd4_")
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

    cfg = {"intelligence_enabled": True, "schema_units_enabled": True,
           "schema_links_enabled": True, "schema_update_enabled": True}
    rs = load_rs(args.bridge_dir, rs_db, cfg)
    pc = PyCore(py_db, config=cfg)

    print("=== RUST ===")
    ro = scenario(rs, "rs")
    for k, v in ro.items():
        print(f"  {k}: {v}")
    print("=== PYTHON ===")
    po = scenario(pc, "py")
    for k, v in po.items():
        print(f"  {k}: {v}")

    print("=== COMPARE ===")
    fails = 0
    for key in sorted(set(ro) | set(po)):
        a, b = ro.get(key), po.get(key)
        ok = a == b
        print(f"{'PASS' if ok else 'FAIL'} {key} rs={a} py={b}")
        if not ok:
            fails += 1
    print(f"D4_DONE fails={fails}")
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
