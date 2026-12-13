"""因果链召回：只沿 causal relation 的 refs 扩展。

F4 graph_rrf_fuse 槽（默认关）：关时扩展分乘性衰减混排（现行行为逐字不变）；
开时种子保持主排名、扩展以独立排名经 RRF 融合（第二路只补位）。
`0.7**depth` 是本仓工程近似，非论文扩散公式，见修复方案 P8。
预留六词（causes/caused_by/causal/leads_to/because/prevents）当前无写入面，
生产边数为 0 时恒 degraded(no_graph_edges)，属可观察终态非缺陷。
"""
from __future__ import annotations

from ..fts import ensure_fts, fts_search
from .contracts import RecallResult
from .global_recall import GlobalRecall
from .registry import register
from .views import make_hit

CAUSAL_RELATIONS = frozenset({
    "causes", "caused_by", "causal", "leads_to", "because", "prevents",
})


@register
class CausalRecall:
    name = "causal"

    def run(self, core, req) -> RecallResult:
        now = req.as_of if req.as_of is not None else core._clock()
        deep = int(req.extras.get("deep", 3) or 3)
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
        edges = 0
        for depth in range(1, max(1, deep) + 1):
            nxt = []
            for sid in frontier:
                for from_id, to_id, relation, weight in core._store.refs_of(
                        sid, now=now):
                    if str(relation) not in CAUSAL_RELATIONS:
                        continue
                    edges += 1
                    nid = to_id if from_id == sid else from_id
                    if nid in by_id or nid in nxt:
                        continue
                    item = core._store.get(nid)
                    if not item:
                        continue
                    h = make_hit(core, item, now=now,
                                 relevance=0.3 / float(depth),
                                 extra={"indirect": True, "hops": depth,
                                        "via": sid, "relation": relation,
                                        "edge_weight": float(weight)})
                    h["breakdown"]["indirect"] = True
                    h["score"] = round(h["score"] * (0.7 ** depth), 6)
                    by_id[nid] = h
                    nxt.append(nid)
            frontier = nxt
            if not frontier:
                break
        hits = list(by_id.values())
        hits.sort(key=lambda h: (-h["score"], h["item"]["id"]))
        hits = hits[:int(req.k)]
        fuse_mode = "mult_decay"
        if edges and bool(core._slot("graph_rrf_fuse", False)):
            from ..retrieval import rrf_fuse
            seed_rank = [h["item"]["id"] for h in seeds]
            seed_set = set(seed_rank)
            graph_rank = [h["item"]["id"] for h in hits
                          if h["item"]["id"] not in seed_set]
            if graph_rank:
                fused = rrf_fuse([seed_rank, graph_rank])
                by_score = {h["item"]["id"]: h for h in hits}
                merged = []
                for iid, score in sorted(
                        fused.items(), key=lambda kv: (-kv[1], kv[0])):
                    h = dict(by_score[iid])
                    h["score"] = round(float(score), 6)
                    h["breakdown"] = dict(h.get("breakdown") or {})
                    h["breakdown"]["fusion"] = "rrf"
                    h["breakdown"]["graph_rank"] = graph_rank.index(iid) \
                        if iid in graph_rank else -1
                    merged.append(h)
                hits = merged[:int(req.k)]
                fuse_mode = "rrf"
        meta = {
            "mode": "causal", "has_fts": has_fts, "causal_edges": edges,
            "seed_count": len(seeds),
            "actual_source": "causal_graph" if edges else seed_source,
            "activation": {"seeds_n": len(seeds), "edges_seen": edges,
                           "expanded_n": max(0, len(by_id) - len(seeds)),
                           "seed_source": seed_source,
                           "fuse": fuse_mode},
        }
        if not edges:
            meta.update({"degraded": True,
                         "degraded_reason": "no_graph_edges"})
        return RecallResult(hits=hits, meta=meta)
