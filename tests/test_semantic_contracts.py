"""E3-0: contracts, fakes, and the no-LLM-in-core invariant."""

import math
import os

import pytest

from ouroboros_mem.intelligence import FakeEmbedder
from ouroboros_mem.intelligence.vector_index import SqliteBruteForceIndex


def test_fake_embedder_shape():
    emb = FakeEmbedder(dim=8)
    vecs = emb.embed(["alpha", "beta"])
    assert len(vecs) == 2
    assert all(len(v) == 8 for v in vecs)
    assert all(abs(sum(x * x for x in v) - 1.0) < 1e-6 for v in vecs)


def test_dim_mismatch_rejected(mem):
    idx = SqliteBruteForceIndex(mem._store, dim=8, model_id="m")
    with pytest.raises(ValueError):
        idx.upsert("x", [1.0, 0.0, 0.0], model_id="m", content_hash="h", ts=0.0)


def test_nan_and_zero_rejected(mem):
    idx = SqliteBruteForceIndex(mem._store, dim=4, model_id="m")
    with pytest.raises(ValueError):
        idx.upsert("x", [float("nan"), 0.0, 0.0, 0.0], model_id="m",
                   content_hash="h", ts=0.0)
    with pytest.raises(ValueError):
        idx.upsert("y", [0.0, 0.0, 0.0, 0.0], model_id="m",
                   content_hash="h", ts=0.0)


def test_core_has_no_llm_or_network_imports():
    root = os.path.join(os.path.dirname(__file__), "..", "src", "ouroboros_mem")
    bad = ("requests", "openai", "httpx", "urllib.request", "aiohttp")
    for dirpath, _, files in os.walk(root):
        for name in files:
            if not name.endswith(".py"):
                continue
            text = open(os.path.join(dirpath, name), encoding="utf-8").read()
            for token in bad:
                assert token not in text, (name, token)
