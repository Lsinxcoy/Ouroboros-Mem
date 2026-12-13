"""FourNetwork：按 experience/semantic/procedural/episodic 分层召回。"""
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
