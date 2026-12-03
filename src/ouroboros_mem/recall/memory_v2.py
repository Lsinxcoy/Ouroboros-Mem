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
            res.meta.update({"mode": "memory_v2", "strategy": "facade-global",
                             "degraded": True})
            return res
        res = ByQuery().run(core, req)
        res.meta.update({"mode": "memory_v2", "strategy": "facade-fts"})
        return res
