"""W3: causal 边生成器（确定性规则，纯函数）。

语义口径（诚实版）：不猜测边的因果方向——新条含强果因标记词
（因为/由于/源于/导致/引发/造成/使得/因为…导致）且与同 session 既有条
主题高重叠（2-gram Jaccard ≥0.5）时，生成中性关系边 `causal`
（CAUSAL_RELATIONS 六词之一，causal.py 只判集合成员），
weight 按标记强度分档。方向解析留给读侧按内容判，本层不撒谎。
判据：2604.16839 #6（产物必带置信+证据→weight+标记词记录在 structured）；
2606.04329 #1（推断类权威 edge_inference）。
"""
from __future__ import annotations

import re

_STRONG = ("因为", "由于", "源于", "导致", "引发", "造成", "使得", "以致",
           "because", "leads to", "caused by", "resulted in")
_WEAK = ("可能导致", "可能引起", "maybe causes", "might lead to")


def _grams(text: str) -> set[str]:
    cjk = re.findall(r"[一-鿿]+", str(text or ""))
    out: set[str] = set()
    for run in cjk:
        out.update(run[i:i + 2] for i in range(len(run) - 1))
    out.update(w.lower() for w in re.findall(r"[A-Za-z][\w-]*", str(text or "")))
    return out


def marker_strength(content: str) -> float:
    """0=无标记；0.6=弱标记；1.0=强标记。"""
    c = str(content or "")
    if any(w in c for w in _WEAK):
        return 0.6
    if any(w in c for w in _STRONG):
        return 1.0
    return 0.0


def should_link(new_content: str, other_content: str,
                threshold: float = 0.5) -> float:
    """新条与既有条应否建 causal 边。返回 weight（0=不建）。"""
    s = marker_strength(new_content)
    if s <= 0:
        return 0.0
    a, b = _grams(new_content), _grams(other_content)
    if not a or not b:
        return 0.0
    j = len(a & b) / len(a | b)
    return s if j >= threshold else 0.0
