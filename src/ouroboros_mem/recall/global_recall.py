"""legacy core ``recall`` 的 5 路无 query RRF（视图层，不走 query 相关性）。

G1 契约：meta 恒带 ``view_only=True`` + ``activation.query_ignored=True`` +
``activation.routes``（与 four_network 对齐，台账侧单列视图行）。
G2 注：long_term/short_term 两路读 ``items.tier`` 列（取值域 long/short/archived），
不是 ``memory_tier`` 列（taxonomy 的 long_term/short_term）——双轨已由契约测试钉住。
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

from ..retrieval import rrf_fuse
from .contracts import RecallResult
from .registry import register
from .views import dedupe_hits, make_hit, rows_for, selected_ids

ROUTES = ("active", "long_term", "short_term", "concept", "recent")
DEFAULT_WEIGHTS = (3.0, 1.0, 1.0, 1.0, 1.0)


@register
class GlobalRecall:
    name = "global"

    def run(self, core, req) -> RecallResult:
        now = req.as_of if req.as_of is not None else core._clock()
        rows = rows_for(core, req)
        n = max(int(req.k) * 2, 32)
        ranked = {}
        ranked["active"] = sorted(
            rows, key=lambda r: (-float(r.get("importance") or 0.0),
                                 int(r.get("access_count") or 0), str(r.get("id"))))
        ranked["long_term"] = sorted(
            [r for r in rows if str(r.get("tier")) == "long"],
            key=lambda r: (-float(r.get("created_at") or 0.0), str(r.get("id"))))
        ranked["short_term"] = sorted(
            [r for r in rows if str(r.get("tier")) == "short"],
            key=lambda r: (-float(r.get("created_at") or 0.0), str(r.get("id"))))
        ranked["concept"] = sorted(
            [r for r in rows if str(r.get("node_type")) == "concept"],
            key=lambda r: (-float(r.get("importance") or 0.0), str(r.get("id"))))
        ranked["recent"] = sorted(
            rows, key=lambda r: (-float(r.get("created_at") or 0.0), str(r.get("id"))))

        route_hits = {}
        rankings = []
        by_id = {}
        for name in ROUTES:
            hits = [make_hit(core, r, now=now) for r in ranked[name][:n]]
            route_hits[name] = hits
            rankings.append([h["item"]["id"] for h in hits])
            for h in hits:
                by_id.setdefault(h["item"]["id"], h)

        weights = req.extras.get("route_weights")
        if not isinstance(weights, (list, tuple)) or len(weights) != len(ROUTES):
            weights = DEFAULT_WEIGHTS
        fused = rrf_fuse(rankings, weights=list(weights))
        out = []
        for iid, score in fused.items():
            h = by_id.get(iid)
            if h is None:
                continue
            h = dict(h)
            h["score"] = round(float(score), 6)
            h["breakdown"] = dict(h.get("breakdown") or {})
            h["breakdown"]["fusion"] = "rrf"
            h["breakdown"]["channels"] = list(ROUTES)
            out.append(h)
        out.sort(key=lambda h: (-h["score"], h["item"]["id"]))
        out = dedupe_hits(core._assemble(out, req.k, None), req.k)
        # S3 consume 链（强化方案第 3 项）：global 不走 core.query()，故不自动写
        # consume 审计。与 W4 同构：用外层 event_id 写 audit consume（fail-open），
        # 使 record_utility(query_id=recall_id) 的 consumed_ids 校验可查。
        _qid = req.extras.get("event_id")
        if _qid:
            try:
                core._store.log(
                    now, "consume", None,
                    {"query_id": str(_qid),
                     "ids": [h["item"]["id"] for h in out]})
            except Exception as _ex:
                logger.debug("global consume audit write failed (%s): %r", _qid, _ex)
        route_meta = core._record_routes(list(ROUTES), rankings, selected_ids(out))
        return RecallResult(hits=out, meta={
            "mode": "global", "routes": route_meta, "candidates": len(rows),
            "route_weights": list(weights),
            "view_only": True,
            "actual_source": "global",
            "activation": {"query_ignored": True, "routes": list(ROUTES)},
        })
