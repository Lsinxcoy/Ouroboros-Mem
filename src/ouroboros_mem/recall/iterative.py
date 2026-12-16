"""Iterative 召回：基于首轮种子做确定性的 term expansion。

F5：CorpusStats 走 core 指纹缓存（与 query_expanded 同口径的
``_corpus_fingerprint(now)`` + ``_stats_cache``，写入即失效、求值时刻入 key 防历史查询串台）；
多 term 命中 round-robin interleave（单 term 内序不变，防热点词整段吞候选）。
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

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
            # F5: 指纹缓存命中则复用 CorpusStats（与 query_expanded 同口径）；
            # 探针求值时刻 now 入 key，历史 as_of 查询自动绕过缓存。
            _now = req.as_of if req.as_of is not None else core._clock()
            stats = None
            _fp = None
            try:
                _fp = core._corpus_fingerprint(_now)
                cached = getattr(core, "_stats_cache", None)
                if cached is not None and cached[0] == _fp:
                    stats = cached[1]
            except Exception:
                stats = None
            if stats is None:
                rows = core._store.all_items(include_metric=False,
                                             exclude_archived=True)
                stats = CorpusStats([r["content"] for r in rows])
                if _fp is not None:
                    try:
                        core._stats_cache = (_fp, stats)
                    except Exception as _ex:
                        logger.debug("stats cache store failed: %r", _ex)
            seeds = [h["item"]["content"] for h in out[:3]]
            terms = expand_terms(req.q, seeds, stats, limit=3,
                                 max_df_ratio=1.0)
            terms = [t for t in terms if t not in terms_all]
            if not terms:
                break
            terms_all.extend(terms)
            has_fts = ensure_fts(core._store)
            added = 0
            # F5: 多 term 命中轮询 interleave（单 term 内序不变），达预算即停。
            per_term: list[list[dict]] = []
            for term in terms:
                hits = fts_search(core._store, term, k=max(8, int(req.k))) \
                    if has_fts else _bm25_search(core._store, term, k=max(8, int(req.k)))
                per_term.append(hits)
            cursors = [0] * len(per_term)
            progress = True
            while progress and len(out) < budget:
                progress = False
                for ti, term in enumerate(terms):
                    if len(out) >= budget:
                        break
                    lst = per_term[ti]
                    while cursors[ti] < len(lst):
                        h = lst[cursors[ti]]
                        cursors[ti] += 1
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
                        progress = True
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
