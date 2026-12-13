"""Evidence 召回：基础结果 + evidence_ids/negative_evidence 只追加。"""
from __future__ import annotations

import json

from .by_query import ByQuery
from .contracts import RecallResult
from .global_recall import GlobalRecall
from .registry import register


def _st(item: dict) -> dict:
    st = item.get("structured")
    if isinstance(st, str):
        try:
            return json.loads(st) or {}
        except Exception:
            return {}
    return st if isinstance(st, dict) else {}


def _merge_list(dst: list, src) -> None:
    for x in src or []:
        s = str(x)
        if s and s not in dst:
            dst.append(s)


@register
class EvidenceRecall:
    name = "evidence"

    def run(self, core, req) -> RecallResult:
        base = ByQuery().run(core, req) if str(req.q or "").strip() \
            else GlobalRecall().run(core, req)
        ids, neg, refs = [], [], []
        for h in base.hits:
            st = _st(h["item"])
            _merge_list(ids, st.get("evidence_ids"))
            _merge_list(neg, st.get("negative_evidence"))
            _merge_list(refs, st.get("evidence_refs"))
            if ids or neg:
                h["breakdown"] = dict(h.get("breakdown") or {})
                h["breakdown"]["evidence"] = {
                    "ids": list(ids), "negative": list(neg)}
        has_ev = bool(ids or neg)
        meta = {
            "mode": "evidence", "appended": has_ev,
            "evidence": {"ids": ids, "negative": neg, "refs": refs,
                         "appended": has_ev},
            "routes": base.meta.get("routes"),
            "actual_source": str(base.meta.get("actual_source") or "by_query"),
            "activation": {"transform_applied": has_ev, "evidence_n": len(ids)},
        }
        if not has_ev:
            meta.update({"degraded": True,
                         "degraded_reason": "no_evidence_fields"})
        return RecallResult(hits=base.hits, meta=meta)
