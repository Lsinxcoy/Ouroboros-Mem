"""Query term expansion with IDF filtering (P0-2).

The mechanism is borrowed from the mother-node's production query path
(`query_expansion.py`), but reimplemented against this core's tokenizer:
character bigrams for CJK and ASCII words for Latin. It is deliberately a
recall-side helper: callers append new ids after the first pass and never
replace the first pass's ordering.
"""
from __future__ import annotations

from collections import Counter

from .bm25 import CorpusStats, tokenize


def expand_terms(query: str, seeds: list[str] | None, stats: CorpusStats | None,
                 *, limit: int = 3, max_df_ratio: float = 0.05) -> list[str]:
    """Return up to ``limit`` expansion terms.

    Rules (all deterministic):
    - candidate terms come from the first-pass seed contents;
    - drop terms already in the query, single characters, and terms with
      ``df/N > max_df_ratio``;
    - rank by ``idf * seed_frequency`` then term text.
    """
    if stats is None or getattr(stats, "N", 0) <= 0:
        return []
    qterms = set(tokenize(query))
    counts: Counter[str] = Counter()
    for text in seeds or []:
        for term in set(tokenize(str(text or ""))):
            if len(term) >= 2:
                counts[term] += 1
    ranked: list[tuple[float, int, str]] = []
    for term, seed_hits in counts.items():
        if term in qterms:
            continue
        df = int(stats.df.get(term, 0))
        if df <= 0 or (df / float(stats.N)) > float(max_df_ratio):
            continue
        ranked.append((float(stats.idf(term)), int(seed_hits), term))
    ranked.sort(key=lambda x: (-x[0], -x[1], x[2]))
    return [term for _idf, _hits, term in ranked[:max(0, int(limit))]]
