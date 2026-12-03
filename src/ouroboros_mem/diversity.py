"""Deterministic DPP-style diversity reranking (P0-3).

Only reorders candidates; never adds or removes them. The implementation is
pure Python and uses character-bigram Jaccard similarity, so it stays
dependency-free like the rest of the core. If anything is malformed, callers
fall back to the original order.
"""
from __future__ import annotations

from .hash import normalize

DEFAULT_TOP_N = 32
RIDGE = 1e-6


def _bigrams(text: str) -> set[str]:
    s = normalize(text)
    if len(s) <= 1:
        return {s} if s else set()
    return {s[i:i + 2] for i in range(len(s) - 1)}


def _similarity(a: dict, b: dict) -> float:
    ga = _bigrams(str((a.get("item") or {}).get("content") or ""))
    gb = _bigrams(str((b.get("item") or {}).get("content") or ""))
    if not ga or not gb:
        return 0.0
    return len(ga & gb) / len(ga | gb)


def dpp_order(hits: list[dict], *, top_n: int = DEFAULT_TOP_N,
              ridge: float = RIDGE) -> list[dict]:
    """Greedy DPP over the first ``top_n`` hits; tail keeps its order.

    Quality is ``1 + max(0, score)``; the kernel diagonal is ``q_i^2 + ridge``.
    Conditional variance is computed by Cholesky-style elimination:
    ``v_i = L_ii - Σ_j L_ij^2 / d_j`` for already selected j.
    """
    n = min(len(hits), max(0, int(top_n)))
    if n < 3:
        return hits
    quality = [1.0 + max(0.0, float(h.get("score") or 0.0)) for h in hits[:n]]
    L = [[0.0] * n for _ in range(n)]
    for i in range(n):
        L[i][i] = quality[i] * quality[i] + ridge
        for j in range(i + 1, n):
            sim = _similarity(hits[i], hits[j])
            L[i][j] = L[j][i] = quality[i] * quality[j] * sim
    selected: list[int] = []
    d: list[float] = []
    while len(selected) < n:
        best, best_var = None, -1.0
        for i in range(n):
            if i in selected:
                continue
            var = L[i][i]
            for k, j in enumerate(selected):
                denom = d[k] if d[k] > ridge else ridge
                var -= (L[i][j] * L[i][j]) / denom
            var = max(0.0, float(var))
            if var > best_var:
                best, best_var = i, var
        if best is None:
            break
        selected.append(best)
        d.append(best_var)
    ordered = [hits[i] for i in selected]
    ordered.extend(hits[n:])
    for rank, hit in enumerate(ordered):
        breakdown = hit.setdefault("breakdown", {})
        breakdown["dpp_rank"] = rank
        breakdown["diversity"] = "dpp"
    return ordered
