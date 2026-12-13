"""Iterative 召回：基于首轮种子做确定性的 term expansion。"""
from __future__ import annotations

from ..bm25 import CorpusStats
from ..expansion import expand_terms
from ..fts import _bm25_search, ensure_fts, fts_search
from .by_query import ByQuery
from .contracts import RecallResult
from .global_recall import GlobalRecall
from .registry import register


@register
class IterativeRecall:
    name = "iterative"

    def run(self, core, req) -> RecallResult:
        base = ByQuery().run(core, req) if str(req.q or "").strip() \
            else GlobalRecall().run(core, req)
        rounds = int(req.extras.get("rounds", 2) or 2)
        budget = int(req.extras.get("budget", req.budget or 32) or 32)
        ids = {h["item"]["id"] for h in base.hits}
        out = list(base.hits)
        terms_all = []
        used_rounds = 0
        for _ in range(max(1, rounds)):
            if len(out) >= budget:
                break
            rows = core._store.all_items(include_metric=False,
                                         exclude_archived=True)
            stats = CorpusStats([r["content"] for r in rows])
            seeds = [h["item"]["content"] for h in out[:3]]
            terms = expand_terms(req.q, seeds, stats, limit=3,
                                 max_df_ratio=1.0)
            terms = [t for t in terms if t not in terms_all]
            if not terms:
                break
            terms_all.extend(terms)
            has_fts = ensure_fts(core._store)
            added = 0
            for term in terms:
                hits = fts_search(core._store, term, k=max(8, int(req.k))) \
                    if has_fts else _bm25_search(core._store, term, k=max(8, int(req.k)))
                for h in hits:
                    iid = h["item"]["id"]
                    if iid in ids:
                        continue
                    ids.add(iid)
                    h = dict(h)
                    h["breakdown"] = dict(h.get("breakdown") or {})
                    h["breakdown"]["iterative"] = True
                    h["breakdown"]["expanded_term"] = term
                    out.append(h)
                    added += 1
                    if len(out) >= budget:
                        break
                if len(out) >= budget:
                    break
            used_rounds += 1
            if not added:
                break
        out.sort(key=lambda h: (-float(h.get("score") or 0.0),
                                h["item"]["id"]))
        added_n = len(out) - len(base.hits)
        meta = {
            "mode": "iterative", "rounds": used_rounds,
            "expanded_terms": terms_all, "budget_used": len(out),
            "budget": budget, "routes": base.meta.get("routes"),
            "actual_source": ("iterative_expand" if added_n
                              else str(base.meta.get("actual_source") or "by_query")),
            "activation": {"rounds_used": used_rounds,
                           "terms": list(terms_all), "added_n": added_n},
        }
        if not added_n:
            meta.update({"degraded": True,
                         "degraded_reason": "no_expansion_added"})
        return RecallResult(hits=out[:int(req.k)], meta=meta)
