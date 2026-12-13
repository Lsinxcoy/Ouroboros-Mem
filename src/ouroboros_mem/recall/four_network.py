"""FourNetwork：按 taxonomy.NETWORKS 分类轴（experience/semantic/procedural/episodic）分层视图。

F9 视图语义钉死：四值是 ``taxonomy.NETWORKS`` 分类轴，不是 CoALA 的
working/episodic/semantic/procedural 四记忆模块（2309.02427 §4.1）——本实现无 working
视图、无 query 相关性（meta.view_only=True、activation.query_ignored=True），
禁止拿 recall@5 与 by_query 竞速评价，禁止在文档中称其为四模块实现。
"""
from __future__ import annotations

from dataclasses import replace

from ..retrieval import rrf_fuse
from .contracts import RecallResult
from .global_recall import GlobalRecall
from .registry import register

NETWORKS = ("experience", "semantic", "procedural", "episodic")


@register
class FourNetworkRecall:
    name = "four_network"

    def run(self, core, req) -> RecallResult:
        rankings, by_id, per_net = [], {}, {}
        for net in NETWORKS:
            f = dict(req.filters or {})
            f["network"] = net
            sub = replace(req, filters=f, k=max(int(req.k), 8))
            res = GlobalRecall().run(core, sub)
            hits = res.hits
            per_net[net] = len(hits)
            rankings.append([h["item"]["id"] for h in hits])
            for h in hits:
                h["breakdown"] = dict(h.get("breakdown") or {})
                h["breakdown"]["network"] = net
                by_id.setdefault(h["item"]["id"], h)
        fused = rrf_fuse(rankings)
        out = []
        for iid, score in fused.items():
            h = by_id.get(iid)
            if h is None:
                continue
            h = dict(h)
            h["score"] = round(float(score), 6)
            h["breakdown"] = dict(h.get("breakdown") or {})
            h["breakdown"]["fusion"] = "rrf"
            h["breakdown"]["channels"] = list(NETWORKS)
            out.append(h)
        out.sort(key=lambda h: (-h["score"], h["item"]["id"]))
        return RecallResult(hits=out[:int(req.k)], meta={
            "mode": "four_network", "networks": per_net,
            "view_only": True, "actual_source": "four_network_view",
            "activation": {"query_ignored": True, "networks": dict(per_net)},
        })
