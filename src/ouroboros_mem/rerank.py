"""P1-3：候选级效用重排接口（默认 Noop，关掉时行为必须与旧路径完全一致）。

`Reranker` 只重排**已召回的候选集**，不改变候选集本身（`2611.21478` 级联陷阱）。
"""
from __future__ import annotations

import hashlib
import json
from typing import Protocol

from .retrieval import relevance


class Reranker(Protocol):
    def rank(self, query: str, candidates: list[dict], context: dict | None = None) -> list[tuple[str, float]]:
        ...


class NoopReranker:
    def rank(self, query: str, candidates: list[dict], context: dict | None = None):
        return [(h["item"]["id"], float(h.get("score", 0.0))) for h in candidates]


class LexicalUtilityReranker:
    """零依赖、确定性的候选效用：当前 query 的逐条重叠 + 权威/污点先验。

    这是 A/B 的**对照实现**，不是 LLM；LLM 重排作为可选 provider 默认关。
    """

    def rank(self, query: str, candidates: list[dict], context: dict | None = None):
        out = []
        for h in candidates:
            item = h.get("item") or {}
            rel = relevance(query, str(item.get("content") or ""))
            auth = {"unknown": 0.0, "inferred": 0.25, "tool": 0.6, "direct": 1.0}.get(
                str(item.get("authority") or "unknown"), 0.0)
            penalty = 1.0 if int(item.get("negative") or 0) or int(item.get("tainted") or 0) else 0.0
            score = float(rel) + 0.15 * auth - 0.5 * penalty
            out.append((str(item.get("id")), round(score, 6)))
        out.sort(key=lambda x: (-x[1], x[0]))
        return out


def candidate_set_hash(candidates: list[dict]) -> str:
    ids = [str((h.get("item") or {}).get("id")) for h in candidates]
    return hashlib.sha256(json.dumps(ids, sort_keys=True).encode()).hexdigest()[:16]
