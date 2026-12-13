"""legacy core facade 的 memory_v2 包装：无 query 时回全局，有 query 走 FTS。"""
from __future__ import annotations

from .by_query import ByQuery
from .contracts import RecallResult
from .global_recall import GlobalRecall
from .registry import register


@register
class MemoryV2:
    name = "memory_v2"

    def run(self, core, req) -> RecallResult:
        if not str(req.q or "").strip():
            res = GlobalRecall().run(core, req)
            res.meta.update({
                "mode": "memory_v2", "strategy": "facade-global",
                "degraded": True, "degraded_reason": "facade_global",
                "actual_source": "global_fallback",
                "activation": {"facade": True, "transform_applied": False},
            })
            return res
        res = ByQuery().run(core, req)
        base_src = str(res.meta.get("actual_source") or "by_query_lexical")
        res.meta.update({
            "mode": "memory_v2", "strategy": "facade-fts",
            "actual_source": base_src,
            "activation": {"facade": True, "transform_applied": False},
        })
        if res.meta.get("degraded"):
            res.meta.update({"degraded_reason":
                             str(res.meta.get("degraded_reason") or "facade_fts_base_degraded")})
        else:
            res.meta.update({"degraded": True,
                             "degraded_reason": "facade_fts_identity"})
        return res
