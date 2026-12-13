"""目标引导召回：按 structured.goal 过滤/加权。"""
from __future__ import annotations

import json

from .by_query import ByQuery
from .contracts import RecallResult
from .global_recall import GlobalRecall
from .registry import register


def _goal(item: dict) -> str:
    st = item.get("structured")
    if isinstance(st, str):
        try:
            st = json.loads(st) or {}
        except Exception:
            st = {}
    return str((st or {}).get("goal") or "") if isinstance(st, dict) else ""


@register
class GoalDirectedRecall:
    name = "goal_directed"

    def run(self, core, req) -> RecallResult:
        goal = req.goal
        if not goal and req.session:
            try:
                from ..working_state import get
                ws = get(core, req.session)
                goal = (ws or {}).get("goal")
            except Exception:
                goal = None
        base = ByQuery().run(core, req) if str(req.q or "").strip() \
            else GlobalRecall().run(core, req)
        if not goal:
            base.meta.update({
                "mode": "goal_directed", "goal": None,
                "degraded": True, "degraded_reason": "no_goal",
                "actual_source": str(base.meta.get("actual_source") or "by_query"),
                "activation": {"transform_applied": False, "goal_present": False},
            })
            return base
        matching = [h for h in base.hits if _goal(h["item"]) == str(goal)]
        hits = matching if matching else base.hits
        for h in hits:
            if _goal(h["item"]) == str(goal):
                h["breakdown"] = dict(h.get("breakdown") or {})
                h["breakdown"]["goal_match"] = True
        meta = {
            "mode": "goal_directed", "goal": str(goal),
            "matched": len(matching), "routes": base.meta.get("routes"),
            "actual_source": str(base.meta.get("actual_source") or "by_query"),
            "activation": {"transform_applied": bool(matching),
                           "goal_present": True},
        }
        if not matching:
            meta.update({"degraded": True,
                         "degraded_reason": "goal_no_match"})
        return RecallResult(hits=hits[:int(req.k)], meta=meta)
