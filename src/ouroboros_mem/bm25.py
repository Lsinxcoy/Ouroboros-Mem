"""BM25 词法层（T89，来源 arXiv `2610.22588` §3.1–§3.3）。  # paper:2610.22588

论文用 SQLite FTS5 + Jieba + BM25（字段权重 2,2,1）。本仓不引分词器依赖：
中文用**字符二元组**当 term（与我们 `content_bg` 同构），拉丁词按 `[a-z0-9_]+` 切。
这是对该文分词方案的可复现近似 —— 不是等价实现，A/B 必须实测（见 scripts/eval_relevance_modes.py）。

BM25 公式按 Robertson & Zaragoza：
    idf(t) = ln(1 + (N - df + 0.5) / (df + 0.5))
    score  = Σ_t idf(t) * tf*(k1+1) / (tf + k1*(1 - b + b*dl/avgdl))
参数 k1=1.5 / b=0.75（论文未给具体值，用 IR 常用默认；若 A/B 不达标即回退）。
"""
from __future__ import annotations

import math
import re
from collections import Counter

LATIN = re.compile(r"[a-z0-9_]+")
CJK = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]+")

K1 = 1.5   # P8: R-9
B = 0.75   # P8: R-10


def tokenize(text: str | None) -> list[str]:
    """中文二元组 + 拉丁词。单字中文串（长度 1）保留单字。"""
    s = str(text or "").lower()
    out: list[str] = []
    for run in CJK.findall(s):
        if len(run) == 1:
            out.append(run)
        else:
            out.extend(run[i:i + 2] for i in range(len(run) - 1))
    out.extend(LATIN.findall(s))
    return out


class CorpusStats:
    """文档频率与平均长度。只为**候选全集**建一次（本仓的候选集就是可见条目集）。"""

    def __init__(self, docs: list[str]) -> None:
        self.N = max(0, len(docs))
        self.df: Counter = Counter()
        total = 0
        for d in docs:
            toks = tokenize(d)
            total += len(toks)
            self.df.update(set(toks))
        self.avgdl = (total / self.N) if self.N else 0.0

    def idf(self, term: str) -> float:
        df = self.df.get(term, 0)
        return math.log(1.0 + (self.N - df + 0.5) / (df + 0.5))

    def score(self, query_tokens: list[str], doc_text: str,
              *, k1: float = K1, b: float = B) -> float:
        if not query_tokens or not self.N:
            return 0.0
        toks = tokenize(doc_text)
        if not toks:
            return 0.0
        dl = len(toks)
        tf = Counter(toks)
        s = 0.0
        for t in set(query_tokens):
            f = tf.get(t, 0)
            if not f:
                continue
            idf = self.idf(t)
            denom = f + k1 * (1.0 - b + b * dl / (self.avgdl or 1.0))
            s += idf * f * (k1 + 1.0) / denom
        return s
