"""DPP 多样性重排：只重排候选，不前置粗筛。

注：与 ``query(diversity=True)`` 不等价——后者按 violation/conflict/hop 分组后组内 DPP
（api.py），本 mode 是全池 DPP。两条路径并存，理由见修复方案 §4-F3（强并会改语义）。
"""
from __future__ import annotations

from dataclasses import replace

from ..diversity import dpp_order
from .contracts import RecallResult
from .global_recall import GlobalRecall
from .registry import register


@register
class DiverseRecall:
    name = "diverse"

    def run(self, core, req) -> RecallResult:
        # 候选池比 k 更宽，避免“先截断再 DPP”丢掉长尾（2611.21478 陷阱）。
        wide = replace(req, k=max(int(req.k), 32))
        if str(req.q or "").strip():
            from .by_query import ByQuery
            res = ByQuery().run(core, wide)
        else:
            res = GlobalRecall().run(core, wide)
        hits = dpp_order(list(res.hits), top_n=len(res.hits))
        hits = hits[:int(req.k)]
        meta = {
            "mode": "diverse", "diversity_applied": len(res.hits) >= 3,
            "candidates": len(res.hits), "routes": res.meta.get("routes"),
            "actual_source": str(res.meta.get("actual_source") or "by_query"),
            "activation": {"transform_applied": len(res.hits) >= 3,
                           "candidates_n": len(res.hits)},
        }
        if len(res.hits) < 3:
            meta.update({"degraded": True,
                         "degraded_reason": "too_few_candidates_for_dpp"})
        return RecallResult(hits=hits, meta=meta)
