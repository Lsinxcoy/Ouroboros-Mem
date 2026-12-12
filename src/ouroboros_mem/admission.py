"""写入准入纯函数（强化方案 S1）。

EVAF（arXiv:2606.26806 §3.1）核心公式：
    g_t = σ(k_s·(s_t−τ_s)) · σ(k_v·(v_t−τ_v))
乘法双因子：任一分量为 0 则整门为 0（乘法而非加权和）。
原文常数 k_s=1、k_v=10、τ_v=0.5、τ_w=0.5；τ_s 用 per-user 中位数热身
("We use a per-user median warmup for the surprise threshold")。

本模块为纯函数，无 IO、无状态：调用方（MemoryCore.write）负责取证
（surprise/valence/tau_s）并落 audit。valence 来源正文未给全定义，
本仓以任务相关度代理（实现侧 docstring 明示），禁止冒充原文口径。
"""
from __future__ import annotations

import math
import random


def _sigmoid(x: float) -> float:
    if x >= 0:
        return 1.0 / (1.0 + math.exp(-x))
    ex = math.exp(x)
    return ex / (1.0 + ex)


def admission_score(surprise: float, valence: float, *,
                    k_s: float = 1.0, k_v: float = 10.0,
                    tau_s: float = 0.5, tau_v: float = 0.5) -> float:
    """EVAF 双因子门：σ(k_s(s−τ_s))·σ(k_v(v−τ_v))，输出 [0,1]。"""
    s = max(0.0, min(1.0, float(surprise)))
    v = max(0.0, min(1.0, float(valence)))
    return _sigmoid(k_s * (s - float(tau_s))) * _sigmoid(k_v * (v - float(tau_v)))


def median_warmup_threshold(history: list[float], *, fallback: float = 0.5,
                            min_n: int = 5) -> float:
    """per-user 中位数热身：样本不足用 fallback，否则取历史中位数。"""
    vals = sorted(float(x) for x in history)
    if len(vals) < int(min_n):
        return float(fallback)
    mid = len(vals) // 2
    if len(vals) % 2:
        return vals[mid]
    return 0.5 * (vals[mid - 1] + vals[mid])


def matched_random_gate(events: list, n_write: int, *, seed: int = 0) -> list:
    """matched random gate 反事实：同写入次数、随机子集（种子确定性）。

    EVAF §6.2：必须用同写入次数的随机门对照，把 selection 与 sparsity 拆开；
    定向门跑不赢随机门 ⇒ 选择无效。返回随机抽到的事件子集，长度 = n_write。
    """
    ev = list(events)
    n = max(0, min(int(n_write), len(ev)))
    if n == 0:
        return []
    rng = random.Random(int(seed))
    return rng.sample(ev, n)


def bigram_jaccard(a: str, b: str) -> float:
    """两段文本的 bigram Jaccard（归一化后字级二元组）。空集约定见下。"""
    def grams(text: str) -> set[str]:
        from .retrieval import _bigrams
        from .hash import normalize
        return set(_bigrams(normalize(text or "")))

    ga, gb = grams(a), grams(b)
    if not ga and not gb:
        return 1.0
    if not ga or not gb:
        return 0.0
    inter = len(ga & gb)
    union = len(ga | gb)
    return inter / union if union else 0.0
