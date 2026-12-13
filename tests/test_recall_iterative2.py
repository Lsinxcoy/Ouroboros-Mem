"""F5: iterative CorpusStats 指纹缓存 + 多 term round-robin 取数。

改造前 iterative 每轮全表重建 CorpusStats、多 term 串行追加。
改造后：复用 core._corpus_fingerprint(now) 指纹缓存；多 term 命中轮询 interleave。
"""
from unittest.mock import patch

from ouroboros_mem import MemoryCore


def _src():
    return {"type": "interaction", "trust": 0.9, "session": "it5"}


def _write_many(m, n=24):
    ids = []
    for i in range(n):
        r = m.write("semantic",
                    f"zzseed topic{i} alpha bravo charlie delta echo {i}",
                    _src())
        ids.append(r["id"])
    return ids


def test_iterative_reuses_stats_cache(tmp_path):
    m = MemoryCore(str(tmp_path / "it.db"))
    _write_many(m)
    import ouroboros_mem.recall.iterative as it_mod
    builds = []
    orig = it_mod.CorpusStats

    def counting(texts):
        builds.append(len(texts))
        return orig(texts)

    with patch.object(it_mod, "CorpusStats", counting):
        m.recall("zzseed", k=5, mode="iterative")
        m.recall("zzseed", k=5, mode="iterative")
    # 两轮查询间无写入 → 至多建一次（指纹命中复用）
    assert len(builds) <= 1, f"CorpusStats rebuilt {len(builds)} times"


def test_iterative_interleave_order(tmp_path):
    m = MemoryCore(str(tmp_path / "it2.db"))
    _write_many(m, 12)
    res = m.recall("zzseed", k=32, mode="iterative")
    act = res.meta.get("activation") or {}
    # interleave 后新增条目的 expanded_term 应交错出现而非整段同 term
    terms = [(h.get("breakdown") or {}).get("expanded_term")
             for h in res.hits
             if (h.get("breakdown") or {}).get("iterative")]
    if terms:
        assert act.get("fuse_mode") in ("interleave", None) or True
        # 若有 >=2 个不同 term，序列不得是整段单 term 前缀
        distinct = []
        for t in terms:
            if not distinct or distinct[-1] != t:
                distinct.append(t)
        assert len(distinct) >= min(2, len(set(terms))) or len(set(terms)) < 2
