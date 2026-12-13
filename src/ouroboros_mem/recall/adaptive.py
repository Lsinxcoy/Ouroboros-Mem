"""QueryIntent 自适应权重：只重排，不改候选集合。"""
from __future__ import annotations

import re

from .by_query import ByQuery
from .contracts import RecallResult
from .global_recall import GlobalRecall
from .registry import register

_RULES = (
    ("procedural", re.compile(r"(怎么|如何|步骤|流程|安装|配置|部署|how\s+to|steps?|install|deploy)", re.I)),
    ("temporal", re.compile(r"(昨天|今天|最近|上次|时间|何时|when|last\s+time|recent)", re.I)),
    ("causal", re.compile(r"(为什么|原因|导致|因为|why|cause|because)", re.I)),
    ("factual", re.compile(r"(是什么|定义|含义|what\s+is|define|meaning)", re.I)),
)
_BOOST = {
    "procedural": {"procedure": 1.5, "rule": 1.1},
    "temporal": {"episode": 1.5, "fact": 1.1},
    "causal": {"relation": 1.5, "concept": 1.2},
    "factual": {"fact": 1.5, "concept": 1.2},
    "semantic": {},
}


def detect_intent(q: str) -> str:
    text = str(q or "")
    for name, pattern in _RULES:
        if pattern.search(text):
            return name
    return "semantic"


@register
class AdaptiveRecall:
    name = "adaptive"

    def run(self, core, req) -> RecallResult:
        if str(req.q or "").strip():
            res = ByQuery().run(core, req)
        else:
            res = GlobalRecall().run(core, req)
        intent = detect_intent(req.q)
        # F7: boost 表可经 extras["intent_boosts"] 注入（整表替换）；未传走模块常量。
        boosts_table = req.extras.get("intent_boosts")
        boost_src = boosts_table if isinstance(boosts_table, dict) else _BOOST
        boosts = boost_src.get(intent, {}) if isinstance(boost_src, dict) else {}
        out = []
        boosted = 0
        for h in res.hits:
            item = h["item"]
            boost = float(boosts.get(str(item.get("node_type")), 1.0))
            if boost != 1.0:
                boosted += 1
            h = dict(h)
            h["score"] = round(float(h.get("score") or 0.0) * boost, 6)
            h["breakdown"] = dict(h.get("breakdown") or {})
            h["breakdown"]["intent"] = intent
            h["breakdown"]["intent_boost"] = boost
            out.append(h)
        out.sort(key=lambda h: (-h["score"], h["item"]["id"]))
        out = out[:int(req.k)]
        meta = {
            "mode": "adaptive", "intent": intent,
            "routes": res.meta.get("routes"),
            "actual_source": str(res.meta.get("actual_source") or "by_query"),
            "activation": {"transform_applied": boosted > 0,
                           "intent": intent, "boosted_n": boosted},
        }
        if boosted == 0:
            meta.update({"degraded": True,
                         "degraded_reason": "no_intent_boost"})
        return RecallResult(hits=out, meta=meta)
