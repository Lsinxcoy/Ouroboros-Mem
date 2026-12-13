"""Working state 引导的召回：session/目标作为过滤与加权。"""
from __future__ import annotations

import json

from .by_query import ByQuery
from .contracts import RecallResult
from .global_recall import GlobalRecall
from .registry import register


def _structured(item: dict) -> dict:
    st = item.get("structured")
    if isinstance(st, str):
        try:
            return json.loads(st) or {}
        except Exception:
            return {}
    return st if isinstance(st, dict) else {}


@register
class StateGroundedRecall:
    name = "state_grounded"

    def run(self, core, req) -> RecallResult:
        ws = None
        if req.session:
            try:
                from ..working_state import get
                ws = get(core, req.session)
            except Exception:
                ws = None
        if not req.session and not req.working_state:
            if str(req.q or "").strip():
                res = ByQuery().run(core, req)
            else:
                res = GlobalRecall().run(core, req)
            res.meta.update({
                "mode": "state_grounded", "grounded": False,
                "degraded": True, "degraded_reason": "no_working_state",
                "actual_source": str(res.meta.get("actual_source") or "by_query"),
                "activation": {"transform_applied": False,
                               "state_present": False},
            })
            return res
        base = ByQuery().run(core, req) if str(req.q or "").strip() \
            else GlobalRecall().run(core, req)
        out = []
        for h in base.hits:
            st = _structured(h["item"])
            if req.session and str(st.get("session")) != str(req.session):
                continue
            goal = (ws or {}).get("goal") if ws else (req.working_state or {}).get("goal")
            boost = 1.0
            if goal and str(st.get("goal")) == str(goal):
                boost = 1.3
            h = dict(h)
            h["score"] = round(float(h.get("score") or 0.0) * boost, 6)
            h["breakdown"] = dict(h.get("breakdown") or {})
            h["breakdown"]["grounded"] = True
            h["breakdown"]["state_boost"] = boost
            out.append(h)
        out.sort(key=lambda h: (-h["score"], h["item"]["id"]))
        return RecallResult(hits=out[:int(req.k)], meta={
            "mode": "state_grounded", "grounded": True,
            "session": req.session, "goal": (ws or {}).get("goal"),
            "routes": base.meta.get("routes"),
            "actual_source": str(base.meta.get("actual_source") or "by_query"),
            "activation": {"transform_applied": True, "state_present": True,
                           "state_hits": len(out)},
        })
