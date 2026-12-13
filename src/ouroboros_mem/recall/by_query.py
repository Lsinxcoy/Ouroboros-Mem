"""legacy core ``recall_by_query``：FTS/BM25 + 全局 RRF。"""
from __future__ import annotations

from ..retrieval import rrf_fuse
from .contracts import RecallResult
from ..fts import _bm25_search, ensure_fts, fts_search
from .global_recall import GlobalRecall
from .registry import register
from .views import rows_for


@register
class ByQuery:
    name = "by_query"

    def run(self, core, req) -> RecallResult:
        has_fts = ensure_fts(core._store)
        wide = max(int(req.k) * 4, 32)
        # W4 治本 (spec §11): 透传外层 event_id 使 consume 审计 query_id
        # 与 recall() 台账 recall_id 同 id。
        bigram = core.query(req.q, k=wide, filters=req.filters,
                            track=False, review_budget=0,
                            event_id=req.extras.get("event_id"))
        lexical = fts_search(core._store, req.q, k=wide) \
            if has_fts else _bm25_search(core._store, req.q, k=wide)
        # F6: Global 只在词法零命中时兜底；命中分支不再空跑五路视图（排序逐字不变）。
        allowed = {r["id"] for r in rows_for(core, req)}
        bigram = [h for h in bigram if h["item"]["id"] in allowed]
        lexical = [h for h in lexical if h["item"]["id"] in allowed]
        if not lexical and not bigram:
            global_res = GlobalRecall().run(core, req)
            ghits = global_res.hits
            return RecallResult(hits=ghits, meta={
                "mode": "by_query", "has_fts": has_fts,
                "routes": global_res.meta.get("routes"), "degraded": True,
                "reason": "no-lexical-hit",
                "degraded_reason": "no-lexical-hit",
                "actual_source": "global_fallback",
                "activation": {"bigram_n": 0, "fts_n": 0},
            })
        # 论文口径是 FTS + bigram 的 RRF；global 只做无词法命中时的兜底，不参与稀释。
        rankings = [
            [h["item"]["id"] for h in bigram],
            [h["item"]["id"] for h in lexical],
        ]
        fused = rrf_fuse(rankings, weights=[3.0, 1.0])
        by_id = {}
        for h in bigram + lexical:
            by_id.setdefault(h["item"]["id"], h)
        out = []
        for iid, score in fused.items():
            h = by_id.get(iid)
            if h is None:
                continue
            h = dict(h)
            h["score"] = round(float(score), 6)
            h["breakdown"] = dict(h.get("breakdown") or {})
            h["breakdown"]["fusion"] = "rrf"
            h["breakdown"]["channels"] = ["bigram", "fts"]
            out.append(h)
        out.sort(key=lambda h: (-h["score"], h["item"]["id"]))
        out = out[:int(req.k)]
        route_meta = core._record_routes(["bigram", "fts"], rankings,
                                         {h["item"]["id"] for h in out})
        return RecallResult(hits=out, meta={
            "mode": "by_query", "has_fts": has_fts, "routes": route_meta,
            "candidates": len(by_id),
            "actual_source": "by_query_lexical",
            "activation": {"bigram_n": len(bigram), "fts_n": len(lexical)},
        })
