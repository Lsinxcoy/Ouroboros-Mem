"""Beam-style 重排：0.5 词法相关 + 0.3 FTS 命中 + 0.2 重要性（手写代理，非校准权重）。

F7：权重可经 ``req.extras["beam_weights"]`` 注入；未传走本模块常量，逐字不变。
"""
from __future__ import annotations

from dataclasses import replace

from ..retrieval import effective_importance
from .by_query import ByQuery
from .contracts import RecallResult
from .registry import register

WEIGHTS = (0.5, 0.3, 0.2)


@register
class BeamRecall:
    name = "beam"

    def run(self, core, req) -> RecallResult:
        # F7: 权重可注入（extras["beam_weights"] 三元组）；未传/非法走默认常量。
        weights = WEIGHTS
        injected = req.extras.get("beam_weights")
        if isinstance(injected, (list, tuple)) and len(injected) == 3:
            try:
                weights = tuple(float(x) for x in injected)
            except (TypeError, ValueError):
                weights = WEIGHTS
        # 候选池先放宽；否则“先截 k 再重排”会丢掉 beam 需要比较的长尾。
        wide = replace(req, k=max(int(req.k), 32))
        res = ByQuery().run(core, wide)
        out = []
        for h in res.hits[:max(int(req.k), 32)]:
            b = dict(h.get("breakdown") or {})
            relevance = float(b.get("relevance") or 0.0)
            fts = 1.0 if b.get("fts") else 0.0
            imp = float(effective_importance(h["item"]))
            score = weights[0] * relevance + weights[1] * fts + weights[2] * imp
            h = dict(h)
            h["score"] = round(score, 6)
            b.update({"beam_relevance": round(relevance, 4),
                      "beam_fts": fts, "beam_importance": round(imp, 4),
                      "beam_proxy": True})
            h["breakdown"] = b
            out.append(h)
        out.sort(key=lambda h: (-h["score"], h["item"]["id"]))
        out = out[:int(req.k)]
        return RecallResult(hits=out, meta={
            "mode": "beam", "weights": list(weights), "proxy": True,
            "routes": res.meta.get("routes"),
            "actual_source": str(res.meta.get("actual_source") or "by_query"),
            "activation": {"transform_applied": True,
                           "wide_k": max(int(req.k), 32)},
        })
