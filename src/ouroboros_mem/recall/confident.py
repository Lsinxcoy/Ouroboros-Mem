"""四级重要性分档标签：0.9/0.7/0.4，低于 0.4 标 abstain。

F7 注：阈值是 effective_importance 的分档常量，不是校准概率；abstain 只是标签名，
mode 层不据此弃权（弃权归调用方），见 meta["confidence_semantics"]。
"""
from __future__ import annotations

from ..retrieval import effective_importance
from .contracts import RecallResult
from .global_recall import GlobalRecall
from .registry import register

THRESHOLDS = (0.9, 0.7, 0.4)


def label_for(conf: float) -> str:
    if conf >= THRESHOLDS[0]:
        return "high"
    if conf >= THRESHOLDS[1]:
        return "medium"
    if conf >= THRESHOLDS[2]:
        return "low"
    return "abstain"


@register
class ConfidentRecall:
    name = "confident"

    def run(self, core, req) -> RecallResult:
        from .by_query import ByQuery
        res = ByQuery().run(core, req) if str(req.q or "").strip() \
            else GlobalRecall().run(core, req)
        out = []
        counts = {"high": 0, "medium": 0, "low": 0, "abstain": 0}
        for h in res.hits:
            conf = float(effective_importance(h["item"]))
            h = dict(h)
            h["breakdown"] = dict(h.get("breakdown") or {})
            h["breakdown"]["confidence"] = round(conf, 4)
            h["breakdown"]["confidence_level"] = label_for(conf)
            counts[h["breakdown"]["confidence_level"]] += 1
            out.append(h)
        out = out[:int(req.k)]
        all_abstain = bool(out) and all(
            (h.get("breakdown") or {}).get("confidence_level") == "abstain"
            for h in out)
        meta = {
            "mode": "confident", "levels": counts,
            "thresholds": list(THRESHOLDS),
            "routes": res.meta.get("routes"),
            "confidence_semantics": "importance_label_not_probability",
            "actual_source": str(res.meta.get("actual_source") or "by_query"),
            "activation": {"transform_applied": True, "label_counts": dict(counts)},
        }
        if all_abstain:
            meta.update({"degraded": True,
                         "degraded_reason": "all_abstain_labels"})
        return RecallResult(hits=out, meta=meta)
