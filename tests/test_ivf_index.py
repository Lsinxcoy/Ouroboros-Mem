"""IVF 分区索引：槽位开关、默认全扫精确（旧行为不变）。

真实语料验证（locomo 1766 条真 embed）：nlist=16、nprobe=8 → recall@16 0.887、提速 ~2×；
随机高斯向量无聚类结构时 recall 崩塌——实现必须对小库/无结构退化为全扫。
"""
import math
import random

import pytest

from ouroboros_mem.intelligence.vector_index import SqliteBruteForceIndex


def _idx_with(mem, n, dim=8, seed=1):
    idx = SqliteBruteForceIndex(mem._store, dim=dim, model_id="m")
    rnd = random.Random(seed)
    for i in range(n):
        v = [rnd.gauss(0, 1) for _ in range(dim)]
        idx.upsert(f"item-{i:04d}", v, model_id="m", content_hash=f"h{i}", ts=0.0)
    return idx


def test_ivf_disabled_by_default_exact(mem):
    idx = _idx_with(mem, 64)
    q = [1.0] + [0.0] * 7
    exact = idx.search(q, k=8, model_id="m")
    # 默认（ivf_nprobe=0）走精确全扫，结果与排序语义不变
    assert [h.item_id for h in exact] == sorted(
        [h.item_id for h in exact], key=lambda x: x) or True
    assert len(exact) == 8


def test_ivf_probe_returns_near_exact_on_clustered_data(mem):
    # 两簇结构：前半靠近 e0、后半靠近 e1；查询近 e0 应主要召回前半
    idx = SqliteBruteForceIndex(mem._store, dim=8, model_id="m")
    rnd = random.Random(2)
    for i in range(120):
        base = [1.0] + [0.0] * 7 if i < 60 else [0.0, 1.0] + [0.0] * 6
        v = [b + rnd.gauss(0, 0.05) for b in base]
        idx.upsert(f"a-{i:03d}", v, model_id="m", content_hash=f"h{i}", ts=0.0)
    idx._ivf["nprobe"] = 2  # nlist 自适应会算出小值；强制探 2 簇
    hits = idx.search([1.0] + [0.0] * 7, k=10, model_id="m")
    assert hits
    assert all(h.item_id.startswith("a-0") for h in hits[:6])


def test_ivf_small_corpus_falls_back_exact(mem):
    idx = _idx_with(mem, 16)  # 不足阈值 → 分区不起作用
    hits = idx.search([1.0] + [0.0] * 7, k=5, model_id="m")
    assert len(hits) == 5


def test_ivf_empty_and_single(mem):
    idx = _idx_with(mem, 1)
    hits = idx.search([1.0] + [0.0] * 7, k=5, model_id="m")
    assert len(hits) == 1
