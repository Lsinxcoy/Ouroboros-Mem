"""PORT47 hybrid_v2 通道构造对拍（副本库）：

覆盖：plain/k8 × 4 查询、weights、scope、use_schema=True、record_event=False、rerank=True。
比较：命中 id 序列、channels、weights、recall_id 空值。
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

sys.path.insert(0, r"E:/Ouroboros Mem/src")
from ouroboros_mem.intelligence.fakes import FakeEmbedder  # noqa: E402


class FakeVectorIndex:
    def __init__(self):
        self.rows = {}

    def upsert(self, item_id, vector, *, model_id, content_hash, ts):
        self.rows[item_id] = 1

    def remove(self, item_id):
        self.rows.pop(item_id, None)

    def search(self, vector, *, k, model_id, allowed_item_ids=None):
        return []

    def rebuild(self, items):
        pass


class FakeReranker:
    def rerank(self, query, hits, *, k):
        return list(reversed(hits))[:k]


def load_rs(bridge_dir, db, config):
    pyd = os.path.join(bridge_dir, "ouroboros_mem_rust.cp314-win_amd64.pyd")
    loader = importlib.machinery.ExtensionFileLoader("ouroboros_mem_rust", pyd)
    spec = importlib.util.spec_from_loader("ouroboros_mem_rust", loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["ouroboros_mem_rust"] = mod
    spec.loader.exec_module(mod)
    return mod.MemoryCore(db, config=config)


def summarize(res):
    if isinstance(res, list):
        return {"type": "list", "ids": [h["item"]["id"] for h in res]}
    return {"type": "dict", "ids": [h["item"]["id"] for h in res.get("hits", [])],
            "channels": res.get("channels"), "weights": res.get("weights"),
            "rid_empty": res.get("recall_id") in (None, "")}


def scenario(core):
    out = {}
    core.bind_intelligence(embedder=FakeEmbedder(dim=8), vector_index=FakeVectorIndex(), reranker=FakeReranker())
    core.index_items()
    qs = ["部署", "记忆", "deploy", "Ouroboros"]
    for i, q in enumerate(qs):
        out[f"plain_{i}"] = summarize(core.query_hybrid_v2(q, k=3))
        out[f"k8_{i}"] = summarize(core.query_hybrid_v2(q, k=8, return_meta=True))
    out["weights"] = summarize(core.query_hybrid_v2("部署", k=5, weights={"lexical": 0.7, "vector": 0.2}, return_meta=True))
    out["scope"] = summarize(core.query_hybrid_v2("部署", k=5, scope="default", return_meta=True))
    out["scope_other"] = summarize(core.query_hybrid_v2("部署", k=5, scope="work", return_meta=True))
    out["schema_on"] = summarize(core.query_hybrid_v2("部署", k=5, use_schema=True, return_meta=True))
    out["norecord"] = summarize(core.query_hybrid_v2("部署", k=5, record_event=False, return_meta=True))
    out["rerank"] = summarize(core.query_hybrid_v2("部署", k=5, rerank=True, return_meta=True))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=r"C:/Users/41228/AppData/Local/hermes/memories/ouroboros_mem.db")
    ap.add_argument("--bridge-dir", required=True)
    args = ap.parse_args()

    tmp = tempfile.mkdtemp(prefix="parityhyb_")
    rs_db, py_db = os.path.join(tmp, "rs.db"), os.path.join(tmp, "py.db")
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
    ro = scenario(rs)
    po = scenario(pc)
    fails = 0
    for k in sorted(set(ro) | set(po)):
        if ro.get(k) != po.get(k):
            fails += 1
            print("FAIL", k)
            print("  rs=", json.dumps(ro.get(k), ensure_ascii=False)[:500])
            print("  py=", json.dumps(po.get(k), ensure_ascii=False)[:500])
    print("HYB_DONE fails=%d total=%d" % (fails, len(ro)))
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
