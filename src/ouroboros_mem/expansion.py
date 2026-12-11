"""Query term expansion with IDF filtering (P0-2).

The mechanism is borrowed from the mother-node's production query path
(`query_expansion.py`), but reimplemented against this core's tokenizer:
character bigrams for CJK and ASCII words for Latin. It is deliberately a
recall-side helper: callers append new ids after the first pass and never
replace the first pass's ordering.

R6 (SAG2, arXiv `2610.22588` §3, bench `sag2.py:585-663`): when the caller
passes ``seed_scores`` (the first-pass fused scores of the seed hits), terms
are ranked by the SAG2 weighting

    score(term) = (1 + log tf) * idf(term) * (1 + context(term))
                  * (0.5 + 0.5 * seed_score / max_seed_score)

where ``context(term)`` is the sum of IDF of query terms co-occurring in
the same sentence as the term (sentences split on CJK/Latin punctuation).
``seed_scores=None`` keeps the legacy ``idf * seed_frequency`` ranking.
Both paths are deterministic: ties break by term text ascending.
"""
from __future__ import annotations

import math
import re
from collections import Counter

from .bm25 import CorpusStats, tokenize

_SENTENCES = re.compile(r"(?<!\b[A-Z])[.!?]\s+|[。！？]+\s*|\n+")


def _sentences(text: str) -> list[str]:
    return [s for s in _SENTENCES.split(str(text or "")) if s.strip()]


def lexical_features(hits: list[dict] | None) -> dict:
    """Score-distribution features of a hit list (Slice C / D1).

    Borrowed surface from RegimeAbstain (arXiv `2609.22056`): features of
    the ANN score distribution that carry mutual information about
    retrieval success, computable with no extra model call. This core
    ships the features and recording only — no fitted weights, no
    calibration claim (fitting needs labeled bench data, deferred).

    ``top1_gap_ratio`` = (top1 - top2) / top1 (1.0 when only one hit);
    ``top1_top5_ratio`` = top1 / mean(top5); ``head_mean`` = mean of top3.
    Empty input returns zeros (n=0) — never raises.
    """
    scores = [float(h.get("score") or 0.0) for h in (hits or [])
              if isinstance(h, dict)]
    scores.sort(reverse=True)
    n = len(scores)
    if n == 0:
        return {"n": 0, "top1": 0.0, "top1_gap_ratio": 0.0,
                "top1_top5_ratio": 0.0, "head_mean": 0.0}
    top1 = scores[0]
    gap = 1.0 if n == 1 else (top1 - scores[1]) / top1 if top1 > 0 else 0.0
    head = scores[:3]
    top5 = scores[:5]
    return {
        "n": n,
        "top1": float(top1),
        "top1_gap_ratio": float(gap),
        "top1_top5_ratio": float(top1 / (sum(top5) / len(top5))) if top5 and sum(top5) > 0 else 0.0,
        "head_mean": float(sum(head) / len(head)),
    }


def expand_terms(query: str, seeds: list[str] | None, stats: CorpusStats | None,
                 *, limit: int = 3, max_df_ratio: float = 0.05,
                 seed_scores: list[float] | None = None) -> list[str]:
    """Return up to ``limit`` expansion terms.

    Rules (all deterministic):
    - candidate terms come from the first-pass seed contents;
    - drop terms already in the query, single characters, and terms with
      ``df/N > max_df_ratio``;
    - with ``seed_scores``: SAG2 weighting (see module docstring), missing
      or non-positive entries degrade to weight 0.5 (never raise);
    - without: rank by ``idf * seed_frequency`` then term text.
    """
    if stats is None or getattr(stats, "N", 0) <= 0:
        return []
    seed_texts = [str(s or "") for s in (seeds or [])]
    qterms = set(tokenize(query))
    counts: Counter[str] = Counter()
    for text in seed_texts:
        for term in set(tokenize(text)):
            if len(term) >= 2:
                counts[term] += 1

    def _eligible(term: str) -> bool:
        if term in qterms:
            return False
        df = int(stats.df.get(term, 0))
        return 0 < df and (df / float(stats.N)) <= float(max_df_ratio)

    if seed_scores is None:
        ranked: list[tuple[float, int, str]] = []
        for term, seed_hits in counts.items():
            if not _eligible(term):
                continue
            ranked.append((float(stats.idf(term)), int(seed_hits), term))
        ranked.sort(key=lambda x: (-x[0], -x[1], x[2]))
        return [term for _idf, _hits, term in ranked[:max(0, int(limit))]]

    # R6: SAG2 weighting. tf counts raw occurrences across seeds; context is
    # the max over sentences of sum(idf(query term in sentence)).
    tf_counts: Counter[str] = Counter()
    context_scores: dict[str, float] = {}
    for text in seed_texts:
        for term in tokenize(text):
            if len(term) >= 2:
                tf_counts[term] += 1
        for sentence in _sentences(text):
            ctx = sum(float(stats.idf(t)) for t in set(tokenize(sentence)) & qterms)
            for term in set(tokenize(sentence)):
                if len(term) >= 2 and ctx > context_scores.get(term, 0.0):
                    context_scores[term] = ctx
    scores = [float(s) for s in (seed_scores or [])]
    max_seed = max([0.0] + [s for s in scores if s > 0])
    # per-term best seed weight: a term inherits the strongest seed containing it.
    seed_weight: dict[str, float] = {}
    for idx, text in enumerate(seed_texts):
        raw = scores[idx] if idx < len(scores) else 0.0
        w = 0.5 + 0.5 * (raw / max_seed if max_seed > 0 and raw > 0 else 0.0)
        for term in set(tokenize(text)):
            if len(term) >= 2 and w > seed_weight.get(term, 0.5):
                seed_weight[term] = w
    weighted: list[tuple[float, str]] = []
    for term in counts:
        if not _eligible(term):
            continue
        idf = float(stats.idf(term))
        score = ((1.0 + math.log(tf_counts.get(term, 1))) * idf
                 * (1.0 + context_scores.get(term, 0.0))
                 * seed_weight.get(term, 0.5))
        weighted.append((score, term))
    weighted.sort(key=lambda x: (-x[0], x[1]))
    return [term for _s, term in weighted[:max(0, int(limit))]]
