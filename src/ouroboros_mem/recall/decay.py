"""按legacy core MemoryType 的 Weibull 衰减重排全局结果。"""
from __future__ import annotations

from ..taxonomy import decay_weight
from .contracts import RecallResult
from .global_recall import GlobalRecall
from .registry import register


@register
class DecayRecall:
    name = "decay"

    def run(self, core, req) -> RecallResult:
        now = req.as_of if req.as_of is not None else core._clock()
        if str(req.q or "").strip():
            from .by_query import ByQuery
            res = ByQuery().run(core, req)
        else:
            res = GlobalRecall().run(core, req)
        out = []
        for h in res.hits:
            item = h["item"]
            created = item.get("created_at")
            if created is None:
                created = now
            age = max(0.0, now - float(created))
            w = decay_weight(str(item.get("memory_type") or "normal"), age)
            h = dict(h)
            h["score"] = round(float(h.get("score") or 0.0) * w, 6)
            h["breakdown"] = dict(h.get("breakdown") or {})
            h["breakdown"]["decay"] = round(w, 4)
            out.append(h)
        out.sort(key=lambda h: (-h["score"], h["item"]["id"]))
        out = out[:int(req.k)]
        return RecallResult(hits=out, meta={
            "mode": "decay", "decayed": len(out),
            "routes": res.meta.get("routes"),
            "actual_source": str(res.meta.get("actual_source") or "by_query"),
            "activation": {"transform_applied": True, "decayed_n": len(out)},
        })
