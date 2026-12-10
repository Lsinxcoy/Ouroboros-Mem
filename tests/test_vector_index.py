"""E3-1: brute-force vector index and hybrid v2 channel behavior."""

import pytest

from ouroboros_mem import MemoryCore
from ouroboros_mem.intelligence import EmbeddingSpec
from ouroboros_mem.intelligence.vector_index import SqliteBruteForceIndex


class StaticEmbedder:
    spec = EmbeddingSpec(model_id="static-4", dim=4)

    def embed(self, texts):
        return [[1.0, 0.0, 0.0, 0.0] if "target" in str(t)
                else [0.0, 0.0, 0.0, 1.0] for t in texts]


class TimeoutEmbedder(StaticEmbedder):
    def embed(self, texts):
        raise TimeoutError("embedding timeout")


def _core(tmp_path, embedder=None):
    return MemoryCore(str(tmp_path / "m.db"),
                      config={"intelligence_enabled": True},
                      embedder=embedder)


def test_upsert_search(mem):
    idx = SqliteBruteForceIndex(mem._store, dim=4, model_id="m")
    idx.upsert("a", [1.0, 0.0, 0.0, 0.0], model_id="m", content_hash="h", ts=0.0)
    idx.upsert("b", [0.0, 0.0, 0.0, 1.0], model_id="m", content_hash="h", ts=0.0)
    hits = idx.search([1.0, 0.0, 0.0, 0.0], k=1, model_id="m")
    assert hits[0].item_id == "a"
    assert hits[0].score == 1.0


def test_cache_invalidated_on_upsert_and_remove(mem):
    idx = SqliteBruteForceIndex(mem._store, dim=4, model_id="m")
    idx.upsert("a", [1.0, 0.0, 0.0, 0.0], model_id="m", content_hash="h", ts=0.0)
    assert [h.item_id for h in idx.search([0.0, 0.0, 0.0, 1.0], k=5, model_id="m")] == ["a"]
    idx.upsert("c", [0.0, 0.0, 0.0, 1.0], model_id="m", content_hash="h", ts=0.0)
    assert [h.item_id for h in idx.search([0.0, 0.0, 0.0, 1.0], k=5, model_id="m")] == ["c", "a"]
    idx.remove("c")
    assert [h.item_id for h in idx.search([0.0, 0.0, 0.0, 1.0], k=5, model_id="m")] == ["a"]


def test_model_isolation(mem):
    idx = SqliteBruteForceIndex(mem._store, dim=4, model_id="m1")
    idx.upsert("a", [1.0, 0.0, 0.0, 0.0], model_id="m1", content_hash="h", ts=0.0)
    idx.upsert("b", [1.0, 0.0, 0.0, 0.0], model_id="m2", content_hash="h", ts=0.0)
    hits = idx.search([1.0, 0.0, 0.0, 0.0], k=5, model_id="m1")
    assert [h.item_id for h in hits] == ["a"]


def test_search_allowed_ids_and_exact_topk_tie_break(mem):
    idx = SqliteBruteForceIndex(mem._store, dim=4, model_id="m")
    for item_id in ("z", "a", "m", "b"):
        idx.upsert(item_id, [1.0, 0.0, 0.0, 0.0], model_id="m",
                   content_hash="h", ts=0.0)
    idx.upsert("best", [1.0, 0.0, 0.0, 0.0], model_id="m",
               content_hash="h", ts=0.0)
    hits = idx.search([1.0, 0.0, 0.0, 0.0], k=3, model_id="m",
                      allowed_item_ids={"z", "a", "m"})
    assert [h.item_id for h in hits] == ["a", "m", "z"]
    assert all(h.score == 1.0 for h in hits)
    assert idx.search([1.0, 0.0, 0.0, 0.0], k=0, model_id="m") == []


def test_content_hash_stale_skipped(tmp_path, src_ok):
    core = _core(tmp_path, StaticEmbedder())
    r = core.write("semantic", "target alpha", src_ok)
    core.index_items()
    core._store.invalidate(r["id"], core._clock(), reason="edit")
    hits = core.query_hybrid_v2("target", k=3)
    assert r["id"] not in [h["item"]["id"] for h in hits]


def test_hybrid_vector_channel_contributes(tmp_path, src_ok):
    core = _core(tmp_path, StaticEmbedder())
    core.write("semantic", "other material", src_ok)
    core.index_items()
    hits = core.query_hybrid_v2("zzz", k=3, return_meta=True)
    assert "vector" in hits["channels"]
    assert hits["hits"]


def test_default_delegates_without_embedder(tmp_path, src_ok):
    core = MemoryCore(str(tmp_path / "m.db"))
    core.write("semantic", "alpha beta", src_ok)
    base = [h["item"]["id"] for h in core.query("alpha", k=3, track=False)]
    hyb = [h["item"]["id"] for h in core.query_hybrid_v2("alpha", k=3)]
    assert base == hyb


def test_hybrid_deterministic(tmp_path, src_ok):
    core = _core(tmp_path, StaticEmbedder())
    for i in range(3):
        core.write("semantic", f"target item {i}", src_ok)
    core.index_items()
    runs = [[h["item"]["id"] for h in core.query_hybrid_v2("target", k=3)]
            for _ in range(3)]
    assert runs[0] == runs[1] == runs[2]


def test_embedder_timeout_falls_back(tmp_path, src_ok):
    core = _core(tmp_path, TimeoutEmbedder())
    core.write("semantic", "alpha beta", src_ok)
    hits = core.query_hybrid_v2("alpha", k=3)
    assert [h["item"]["id"] for h in hits]
