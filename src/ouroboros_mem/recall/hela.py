"""Hela：沿 refs 图做只读 hop 扩展。"""
from __future__ import annotations

from ..fts import ensure_fts, fts_search
from .contracts import RecallResult
from .global_recall import GlobalRecall
from .registry import register
from .views import make_hit


@register
class Hela:
    name = "hela"

    def run(self, core, req) -> RecallResult:
        now = req.as_of if req.as_of is not None else core._clock()
        hop = int(req.extras.get("hop", 2) or 2)
        has_fts = ensure_fts(core._store)
        wide = max(int(req.k) * 3, 24)
        bigram = core.query(req.q, k=wide, filters=req.filters,
                            track=False, review_budget=0,
                            event_id=req.extras.get("event_id")) \
            if str(req.q or "").strip() else []
        lexical = fts_search(core._store, req.q, k=wide) if has_fts else []
        seeds = []
        seen = set()
        for h in bigram + lexical:
            if h["item"]["id"] not in seen:
                seen.add(h["item"]["id"])
                seeds.append(h)
        if not seeds:
            seed_source = "global_fallback"
            seeds = GlobalRecall().run(core, req).hits
        else:
            seed_source = "lexical"
        by_id = {h["item"]["id"]: h for h in seeds}
        frontier = list(by_id)
        expanded = 0
        for depth in range(1, max(1, hop) + 1):
            nxt = []
            for sid in frontier:
                for from_id, to_id, relation, weight in core._store.refs_of(
                        sid, now=now):
                    nid = to_id if from_id == sid else from_id
                    if nid in by_id or nid in nxt:
                        continue
                    item = core._store.get(nid)
                    if not item:
                        continue
                    h = make_hit(core, item, now=now,
                                 relevance=0.25 / float(depth),
                                 extra={"indirect": True, "hops": depth,
                                        "via": sid, "relation": relation,
                                        "edge_weight": float(weight)})
                    h["breakdown"]["indirect"] = True
                    h["score"] = round(h["score"] * (0.6 ** depth), 6)
                    by_id[nid] = h
                    nxt.append(nid)
                    expanded += 1
            frontier = nxt
            if not frontier:
                break
        hits = list(by_id.values())
        hits.sort(key=lambda h: (-h["score"], h["item"]["id"]))
        hits = hits[:int(req.k)]
        meta = {
            "mode": "hela", "has_fts": has_fts, "expanded": expanded,
            "hops": hop, "seed_count": len(seeds),
            "actual_source": "hela_graph" if expanded else seed_source,
            "activation": {"seeds_n": len(seeds),
                           "expanded_n": expanded,
                           "seed_source": seed_source},
        }
        if not expanded:
            meta.update({"degraded": True,
                         "degraded_reason": "no_graph_edges"})
        return RecallResult(hits=hits, meta=meta)
