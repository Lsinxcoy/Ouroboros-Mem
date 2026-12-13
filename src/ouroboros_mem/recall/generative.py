"""Generative 召回：只拼接已有 structured.gist，不生成新文本。"""
from __future__ import annotations

import json

from .by_query import ByQuery
from .contracts import RecallResult
from .global_recall import GlobalRecall
from .registry import register


def _gist(item: dict) -> str:
    st = item.get("structured")
    if isinstance(st, str):
        try:
            st = json.loads(st) or {}
        except Exception:
            st = {}
    return str((st or {}).get("gist") or "").strip() if isinstance(st, dict) else ""


@register
class GenerativeRecall:
    name = "generative"

    def run(self, core, req) -> RecallResult:
        base = ByQuery().run(core, req) if str(req.q or "").strip() \
            else GlobalRecall().run(core, req)
        gists = []
        for h in base.hits:
            g = _gist(h["item"])
            if g:
                gists.append(g)
                h["breakdown"] = dict(h.get("breakdown") or {})
                h["breakdown"]["gist"] = g
        meta = {
            "mode": "generative", "generative": bool(gists), "gists": len(gists),
            "llm_calls": 0, "routes": base.meta.get("routes"),
            "actual_source": str(base.meta.get("actual_source") or "by_query"),
            "activation": {"transform_applied": bool(gists),
                           "gist_n": len(gists)},
        }
        if not gists:
            meta.update({"degraded": True,
                         "degraded_reason": "no_gist_fields"})
        return RecallResult(hits=base.hits, meta=meta,
                            text="\n".join(gists[:int(req.k)]))
