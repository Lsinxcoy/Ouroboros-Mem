"""全局候选视图与统一 hit 构造。"""
from __future__ import annotations

import math

from ..retrieval import (effective_importance, structure_score, utility_score,
                         violation_of)


def rows_for(core, req) -> list[dict]:
    now = req.as_of if req.as_of is not None else core._clock()
    rows = core._store.all_items(include_metric=False, exclude_archived=True,
                                 as_of=now)
    f = req.filters or {}
    if f.get("kind") is not None:
        rows = [r for r in rows if r.get("kind") == f["kind"]]
    if f.get("tier") is not None:
        rows = [r for r in rows if r.get("tier") == f["tier"]]
    for key in ("node_type", "memory_type", "network", "memory_tier"):
        want = f.get(key)
        if want is not None:
            if isinstance(want, (list, tuple, set)):
                wants = {str(x) for x in want}
                # W7 双名兼容：experience 与 working 互通一版（存量未迁移时不丢行）
                if key == "network" and ("working" in wants or "experience" in wants):
                    wants |= {"working", "experience"}
                rows = [r for r in rows if str(r.get(key)) in wants]
            else:
                # W7 双名兼容（单值同上）
                if key == "network" and str(want) in ("working", "experience"):
                    rows = [r for r in rows
                            if str(r.get(key)) in ("working", "experience")]
                else:
                    rows = [r for r in rows if str(r.get(key)) == str(want)]
    if f.get("min_importance") is not None:
        rows = [r for r in rows if float(r.get("importance") or 0.0) >= float(f["min_importance"])]
    if req.scope is not None:
        rows = [r for r in rows
                if str(r.get("scope") or "default") == str(req.scope)]
    if req.safe:
        rows = [r for r in rows
                if not int(r.get("tainted") or 0)
                and str(r.get("authority") or "unknown") != "unknown"]
    return rows


def make_hit(core, item: dict, *, now: float, relevance: float = 0.0,
             extra: dict | None = None) -> dict:
    hours = max(0.0, now - float(item.get("last_access") or now)) / 3600.0
    recency = math.exp(-float(item.get("decay_rate") or 0.0) * hours)
    importance = effective_importance(item)
    structure = structure_score(item)
    utility, _ = utility_score(item)
    b = {
        "relevance": round(float(relevance), 4),
        "recency": round(recency, 4),
        "importance": round(float(importance), 4),
        "structure": round(float(structure), 4),
        "utility": round(float(utility), 4),
        "indirect": False,
        "violation": violation_of(item, now=now),
    }
    if extra:
        b.update(extra)
    score = 0.5 * float(importance) + 0.3 * recency + 0.2 * float(structure)
    b["total"] = round(score, 4)
    return {"item": item, "score": round(score, 6), "breakdown": b}


def dedupe_hits(hits: list[dict], k: int) -> list[dict]:
    seen: set[str] = set()
    out = []
    for h in hits:
        iid = str((h.get("item") or {}).get("id"))
        if iid in seen:
            continue
        seen.add(iid)
        out.append(h)
        if len(out) >= k:
            break
    return out


def selected_ids(hits: list[dict]) -> set[str]:
    return {str((h.get("item") or {}).get("id")) for h in hits}
