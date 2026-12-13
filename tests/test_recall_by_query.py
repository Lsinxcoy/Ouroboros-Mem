"""FTS5 + by_query（P1 Task 7）。"""
from ouroboros_mem import MemoryCore
from ouroboros_mem.recall import by_query as by_query_mod
from ouroboros_mem.recall.by_query import ByQuery
from ouroboros_mem.recall.contracts import RecallRequest


def _src():
    return {"type": "interaction", "trust": 0.9, "session": "s"}


def test_fts5_available_and_search(tmp_path):
    mem = MemoryCore(str(tmp_path / "fts.db"))
    mem.write("semantic", "端口配置 port 8080", _src())
    mem.write("semantic", "端口配置 port 9090", _src())
    assert by_query_mod.ensure_fts(mem._store) is True
    hits = by_query_mod.fts_search(mem._store, "8080", k=5)
    assert hits and hits[0]["item"]["content"] == "端口配置 port 8080"


def test_by_query_returns_hits(tmp_path):
    mem = MemoryCore(str(tmp_path / "fts2.db"))
    mem.write("semantic", "端口配置 port 8080", _src())
    mem.write("semantic", "普通内容", _src())
    res = ByQuery().run(mem, RecallRequest(q="8080", k=3))
    assert res.meta["has_fts"] is True
    assert res.hits
    assert res.hits[0]["item"]["content"] == "端口配置 port 8080"


def test_fts5_fallback_to_bm25(tmp_path, monkeypatch):
    mem = MemoryCore(str(tmp_path / "fts3.db"))
    mem.write("semantic", "端口配置 port 8080", _src())
    monkeypatch.setattr(by_query_mod, "ensure_fts", lambda store: False)
    monkeypatch.setattr(by_query_mod, "fts_search",
                        lambda store, q, k=32: by_query_mod._bm25_search(store, q, k))
    res = ByQuery().run(mem, RecallRequest(q="8080", k=3))
    assert res.meta["has_fts"] is False
    assert res.hits


def test_by_query_hit_skips_global_empty_runs(tmp_path, monkeypatch):
    """F6：词法命中分支不得空跑 GlobalRecall；无命中才回退一次。"""
    mem = MemoryCore(str(tmp_path / "fts4.db"))
    mem.write("semantic", "端口配置 port 8080", _src())
    calls = {"n": 0}
    orig = by_query_mod.GlobalRecall

    class CountingGlobal(orig):
        def run(self, core_, req_):
            calls["n"] += 1
            return super().run(core_, req_)

    monkeypatch.setattr(by_query_mod, "GlobalRecall", CountingGlobal)
    res = ByQuery().run(mem, RecallRequest(q="8080", k=3))
    assert res.hits
    assert calls["n"] == 0
    ByQuery().run(mem, RecallRequest(q="zzzqqq-absent", k=3))
    assert calls["n"] == 1
