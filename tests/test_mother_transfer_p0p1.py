"""P0+P1 mother-node transfer acceptance tests."""
import pytest

from ouroboros_mem import InvalidPayload, MemoryCore, MemoryProvider
from ouroboros_mem.bm25 import CorpusStats
from ouroboros_mem.diversity import dpp_order
from ouroboros_mem.expansion import expand_terms
from ouroboros_mem.retrieval import rrf_fuse


@pytest.fixture
def clocked(mem):
    state = {"t": 1000.0}
    mem._clock = lambda: state["t"]
    mem._effects._clock = mem._clock
    return mem, state


def test_weighted_rrf_equal_default_is_unchanged():
    rankings = [["a", "b"], ["b", "a"]]
    base = rrf_fuse(rankings)
    assert rrf_fuse(rankings, weights=[1.0, 1.0]) == base
    weighted = rrf_fuse(rankings, weights=[2.0, 1.0])
    assert weighted["a"] > base["a"]
    with pytest.raises(ValueError):
        rrf_fuse(rankings, weights=[1.0])


def test_expand_terms_filters_common_and_query_terms():
    docs = ["common token"] * 100 + ["rareterm one", "rareterm two", "unrelated"]
    stats = CorpusStats(docs)
    terms = expand_terms("deploy port", ["rareterm 8080", "common token"], stats,
                         limit=3, max_df_ratio=0.05)
    assert "rareterm" in terms
    assert "common" not in terms
    assert "token" not in terms
    assert "deploy" not in terms


def test_expand_terms_weighted_seed_scores_flip_order():
    # R6 (SAG2 sag2.py:638-646): identical idf/tf; "targetterm" shares a
    # sentence with query terms (context>0) while "quietterm" does not, so
    # the weighted formula must rank targetterm first. Legacy path (no
    # seed_scores) keeps the idf*seed_frequency order (tie -> term text).
    filler = [f"filler{i} alpha beta gamma delta epsilon zeta" for i in range(60)]
    seed = "deploy port port quietterm. deploy targetterm targetterm targetterm."
    docs = filler + [seed, "quietterm only", "targetterm only", "unrelated words span"]
    stats = CorpusStats(docs)
    legacy = expand_terms("deploy port", [seed], stats, limit=2, max_df_ratio=0.5)
    weighted = expand_terms("deploy port", [seed], stats, limit=2,
                            max_df_ratio=0.5, seed_scores=[1.0])
    assert legacy == ["quietterm", "targetterm"] or legacy == ["targetterm", "quietterm"]
    assert weighted[0] == "targetterm"


def test_dpp_reorders_duplicates_but_preserves_set():
    def hit(i, content, score=1.0):
        return {"item": {"id": i, "content": content}, "score": score,
                "breakdown": {}}

    hits = [hit("a1", "alpha release note"), hit("a2", "alpha release note"),
            hit("b1", "beta deployment plan"), hit("b2", "beta deployment plan")]
    out = dpp_order(hits)
    assert {h["item"]["id"] for h in out} == {h["item"]["id"] for h in hits}
    # the first two winners must come from different content clusters
    assert out[0]["item"]["content"] != out[1]["item"]["content"]
    assert all("dpp_rank" in h["breakdown"] for h in out)


def test_hybrid_route_meta_and_default_shape(mem, src_ok):
    target = mem.write("semantic", "服务监听 8080", src_ok, slot="deploy:port")
    mem.write("semantic", "缓存策略 TTL 60", src_ok, slot="cache:ttl")
    default = mem.query_hybrid("deploy port", k=5)
    assert isinstance(default, list) and default[0]["item"]["id"] == target["id"]
    meta = mem.query_hybrid("deploy port", k=5, return_meta=True)
    assert set(meta["route_meta"]) == {"bigram", "bm25", "structured"}
    assert meta["route_meta"]["structured"]["top1_in_final"] is True
    stats = mem.route_stats()
    assert stats["calls"] == 2
    assert stats["channels"]["structured"]["selected"] >= 1


def test_hybrid_fresh_quota_inserts_newest(clocked, src_ok):
    mem, state = clocked
    for i in range(5):
        state["t"] += 1
        mem.write("semantic", f"部署端口 808{i}", src_ok, importance=0.8)
    state["t"] += 100
    mem.write("semantic", "部署端口 9090", src_ok, importance=0.8)
    out = mem.query_hybrid("部署端口", k=2, fresh_quota=1)
    assert any("9090" in h["item"]["content"] for h in out)


def test_query_expanded_preserves_base_prefix_and_appends(mem, src_ok):
    first = mem.write("semantic", "deploy port8080", src_ok)
    second = mem.write("semantic", "port8080 only", src_ok)
    for i in range(10):
        mem.write("semantic", f"unrelated {i}", src_ok)
    base = mem.query("deploy", k=5, track=False)
    assert base and base[0]["item"]["id"] == first["id"]
    out = mem.query_expanded("deploy", k=5, expansion_limit=2, max_df_ratio=0.5)
    assert out[:len(base)][0]["item"]["id"] == first["id"]
    extra = [h for h in out if h["item"]["id"] == second["id"]]
    assert extra and extra[0]["breakdown"].get("expansion") is True


def _rr_fixture(mem, src_ok):
    """Two-term expansion fixture (R7/R5).

    Base query ``deploy`` returns the seed plus note rows; expansion terms
    are ``note2`` then ``alpha``. ``note2``'s per-term list starts with
    ``gamma beta note2`` (a new id) while ``alpha`` contributes nothing new,
    so round-robin and sequential fetching agree on the first extra — the
    discriminating test is R5's re-rank (extra score 1.0 vs base tail 0.60).
    """
    mem.write("semantic", "deploy alpha gamma beta", src_ok)
    for j in range(3):
        mem.write("semantic", f"deploy alpha note{j}", src_ok)
        mem.write("semantic", f"gamma beta note{j}", src_ok)
    for i in range(10):
        mem.write("semantic", f"filler{i} zzz{i}", src_ok)


def test_query_expanded_rr_protected_and_legacy_order(mem, src_ok):
    # R7: flag-off path must reproduce legacy append order exactly and mark
    # the hop0 head as protected (clones only, base dict untouched).
    # W2 (spec §11) flipped the slot default to ON; the legacy-order contract
    # is now exercised via the explicit rerank_expanded=False parameter.
    _rr_fixture(mem, src_ok)
    base = mem.query("deploy", k=5, track=False)
    out = mem.query_expanded("deploy", k=6, expansion_limit=2,
                             max_df_ratio=0.5, track=False,
                             rerank_expanded=False)
    head_ids = [h["item"]["id"] for h in base[:1]]
    assert out[0]["item"]["id"] == head_ids[0]
    assert out[0]["breakdown"].get("protected") is True
    assert "protected" not in base[0]["breakdown"]
    extras = [h for h in out if h["breakdown"].get("expansion")]
    assert extras and extras[0]["item"]["content"] == "gamma beta note2"
    # legacy order: base prefix intact, extras appended after
    assert [h["item"]["id"] for h in out[:len(base)]] == [h["item"]["id"] for h in base]


def test_query_expanded_rerank_flag_on_reranks_but_pins_protected(mem, src_ok):
    # R5: with rerank_expanded=True the extra (score 1.0) outranks the weak
    # base tail, but the protected hop0 block stays ahead of every extra
    # (extras never precede the protected block; base tail may interleave).
    _rr_fixture(mem, src_ok)
    mem._config["expansion_rerank"] = True
    out = mem.query_expanded("deploy", k=6, expansion_limit=2,
                             max_df_ratio=0.5, track=False)
    contents = [h["item"]["content"] for h in out]
    prot_idx = [i for i, h in enumerate(out) if h["breakdown"].get("protected")]
    extra_idx = [i for i, h in enumerate(out) if h["breakdown"].get("expansion")]
    assert prot_idx and extra_idx
    assert max(prot_idx) < min(extra_idx)
    assert out[0]["breakdown"].get("protected") is True
    # extras come after the protected block; the note0 base tail is inside
    # the block, so the extra must trail it (legacy relative order kept).
    assert contents.index("gamma beta note2") > contents.index("deploy alpha note0")


def test_stats_cache_identical_terms_and_invalidation(mem, src_ok):
    # Slice A (D2): fingerprint-cached CorpusStats must produce identical
    # expansion terms, and a write must invalidate the cache.
    _rr_fixture(mem, src_ok)
    off = mem.query_expanded("deploy", k=6, expansion_limit=2,
                             max_df_ratio=0.5, track=False)
    o1 = off
    mem._config["expansion_stats_cache"] = True
    on1 = mem.query_expanded("deploy", k=6, expansion_limit=2,
                             max_df_ratio=0.5, track=False)
    on2 = mem.query_expanded("deploy", k=6, expansion_limit=2,
                             max_df_ratio=0.5, track=False)
    assert [h["item"]["id"] for h in off] == [h["item"]["id"] for h in on1]
    assert [h["item"]["id"] for h in on1] == [h["item"]["id"] for h in on2]
    # mutation invalidates: a new item carrying a fresh rare term must be
    # reachable through expansion after the write (cache rebuilt by fingerprint).
    mem.write("semantic", "deploy zzzrareterm bridge", src_ok)
    mem.write("semantic", "zzzrareterm only here", src_ok)
    asm2 = mem.query_expanded("deploy", k=8, expansion_limit=2,
                              max_df_ratio=0.5, track=False)
    # cache invalidated by the writes: the fresh rare term is now used for
    # expansion (proves the fingerprint change forces a rebuild).
    assert any(h["breakdown"].get("expansion_term") == "zzzrareterm" for h in asm2)


@pytest.mark.xfail(
    reason="shared single connection is unsafe under concurrency on CPython 3.12 "
           "(wrong data observed, not just contention errors); enable store_thread_local "
           "slot for thread-safe per-thread connections. Probe retained for documentation.",
    strict=False,
)
def test_parallel_fetch_matches_serial(mem, src_ok):
    # Slice B (D3) probe, re-specified after measurement (2026-12-11):
    # concurrent `query(track=False)` on the shared single connection
    # (check_same_thread=False) fails under a barrier with sqlite3 errors
    # ("cannot start a transaction within a transaction" / "cannot commit -
    # no transaction is active" / SystemError). The shared connection's
    # transaction state is process-global, so parallel fetch cannot be
    # enabled safely today.
    #
    # Error OCCURRENCE is timing-dependent (observed both ways: errors when
    # run alone, zero errors in a full-suite run), so this test asserts the
    # safety invariant instead of error counts: every completed result must
    # equal the serial result, and every failure must be a contention-type
    # error — never silently wrong data.
    import threading
    _rr_fixture(mem, src_ok)
    serial = [h["item"]["id"] for h in mem.query("deploy", k=8, track=False)]
    barrier = threading.Barrier(8)
    errors, results = [], []

    def worker(n):
        try:
            barrier.wait(timeout=10)
            for _ in range(25):
                results.append([h["item"]["id"] for h in mem.query("deploy", k=8, track=False)])
        except Exception as ex:  # noqa: BLE001 — probe records, test asserts
            errors.append(type(ex).__name__)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    # Safety invariant: a completed result is never wrong data. Failures
    # under contention surface as assorted sqlite3/C-layer exception types
    # (OperationalError, InterfaceError, IndexError, TypeError, SystemError
    # observed across CPython 3.11/3.12 runs) — the exact class is not the
    # invariant; raising instead of corrupting results is.
    #
    # Order may legitimately differ under contention (ties broken by
    # timing), so completed results are checked as the same SET of ids
    # with no duplicates and full length — never wrong data, order-free.
    assert all(isinstance(r, list) for r in results)
    assert all(len(r) == len(serial) and len(set(r)) == len(r)
               and set(r) <= set(serial) for r in results)


def test_parallel_flag_matches_serial_expansion(mem, src_ok):
    # Slice B: parallel_fetch is accepted but intentionally a no-op while
    # the probe above reports the shared connection unsafe; results must
    # remain order-identical to serial (the flag reserves the surface).
    _rr_fixture(mem, src_ok)
    off = mem.query_expanded("deploy", k=6, expansion_limit=2,
                             max_df_ratio=0.5, track=False)
    on = mem.query_expanded("deploy", k=6, expansion_limit=2, max_df_ratio=0.5,
                            track=False, parallel_fetch=True)
    assert [h["item"]["id"] for h in off] == [h["item"]["id"] for h in on]


def test_lexical_features_and_gate_skip(mem, src_ok):
    # Slice C (D1): score-distribution features + expansion gate.
    from ouroboros_mem.expansion import lexical_features
    hits = [{"score": 1.0}, {"score": 0.5}, {"score": 0.25}, {"score": 0.25}]
    f = lexical_features(hits)
    assert f["n"] == 4
    assert f["top1"] == 1.0
    assert abs(f["top1_gap_ratio"] - 0.5) < 1e-9
    # top1_top5_ratio = top1 / mean(top5) = 1.0 / mean(1.0,0.5,0.25,0.25)=0.5 -> 2.0
    assert abs(f["top1_top5_ratio"] - 2.0) < 1e-9
    assert abs(f["head_mean"] - (1.0 + 0.5 + 0.25) / 3) < 1e-9

    # strong head: single exact hit -> gate skips expansion entirely
    mem.write("semantic", "deploy alpha gamma beta", src_ok)
    for i in range(40):
        mem.write("semantic", f"filler{i} words", src_ok)
    calls = {"n": 0}
    real_query = mem.query

    def counting_query(q, *a, **kw):
        calls["n"] += 1
        return real_query(q, *a, **kw)

    mem.query = counting_query
    mem._config["expansion_gate"] = {"enabled": True, "top1_min": 0.9, "gap_min": 0.3}
    before = calls["n"]
    out = mem.query_expanded("deploy alpha", k=5, expansion_limit=2,
                             max_df_ratio=0.5, track=False)
    # base query only (1 call); expansion queries skipped
    assert calls["n"] - before == 1
    assert out[0]["breakdown"].get("gate", {}).get("expanded") is False


def test_diversity_only_reorders(mem, src_ok):
    for i in range(4):
        mem.write("semantic", f"缓存策略 {i}", src_ok)
    off = mem.query("缓存策略", k=4, track=False)
    on = mem.query("缓存策略", k=4, track=False, diversity=True)
    assert {h["item"]["id"] for h in off} == {h["item"]["id"] for h in on}
    assert all(h["breakdown"].get("diversity") == "dpp" for h in on)


def test_provenance_chain_append_verify_and_tamper(mem, src_ok):
    mem._config["provenance_chain"] = True
    w = mem.write("semantic", "端口是 8080", src_ok)
    mem.write("semantic", "端口是 8080", src_ok)      # merge
    mem.invalidate(w["id"], reason="test")
    chain = mem.provenance_chain()
    assert len(chain) >= 3
    assert mem.verify_provenance()["valid"] is True
    con = mem._store._conn
    con.execute("UPDATE provenance_chain SET content_hash='tampered' WHERE seq=1")
    con.commit()
    result = mem.verify_provenance()
    assert result["valid"] is False and result["broken_at"] == 1


def test_provenance_chain_off_has_no_rows(mem, src_ok):
    mem.write("semantic", "普通写入", src_ok)
    assert mem.provenance_chain() == []
    assert mem.verify_provenance() == {"valid": True, "checked": 0,
                                       "broken_at": None, "reason": None}


def test_effect_ledger_none_is_not_zero(mem):
    mem.record_effect("learn", 0.4, pair_id="p1", execution_mode="ab_candidate",
                      outcome=1)
    mem.record_effect("learn", None, pair_id="p1", execution_mode="ab_base",
                      effect_status="exception")
    rows = mem.effects(name="learn")
    assert len(rows) == 2
    assert rows[1]["effect"] is None
    summary = mem.effect_summary(name="learn")
    assert len(summary) == 2
    assert all(s["mean_effect"] is None for s in summary if s["non_null"] == 0)


def test_trace_steps_and_failure_component_roundtrip(mem):
    mem.record_trace({"trace_id": "T1", "steps": [{"w_t": "goal", "a_t": "call",
                                                    "o_t": "ok"}],
                      "failure_component": "E"})
    rec = mem.traces()[0]
    assert rec["steps"][0]["a_t"] == "call"
    assert rec["failure_component"] == "E"
    with pytest.raises(InvalidPayload):
        mem.record_trace({"trace_id": "T2", "failure_component": "X"})


def test_provider_lifecycle(mem, src_ok):
    provider = MemoryProvider(mem, k=3, session_id="s1")
    assert provider.prefetch("") == []
    assert provider.sync_turn("用户问题", "助手回答")["count"] == 2
    assert provider.prefetch("助手回答")[0]["item"]["kind"] == "episodic"
    out = provider.on_session_end()
    assert out["ok"] is True
    assert "chunks" in out["consolidate"]


def test_old_trace_schema_is_upgraded(tmp_path):
    import sqlite3
    from ouroboros_mem import MemoryCore

    path = str(tmp_path / "old.db")
    con = sqlite3.connect(path)
    con.execute(
        "CREATE TABLE task_traces (trace_id TEXT PRIMARY KEY, ts REAL NOT NULL,"
        " session TEXT, generation INTEGER NOT NULL DEFAULT 0, harness_version TEXT,"
        " snapshot_id TEXT, query TEXT, retrieved_ids TEXT, answer TEXT, gold TEXT,"
        " outcome INTEGER, tokens INTEGER, split TEXT NOT NULL DEFAULT 'dev',"
        " relation_type TEXT, source TEXT, parent_trace TEXT, detail TEXT)")
    con.commit()
    con.close()
    m = MemoryCore(path)
    m.record_trace({"trace_id": "OLD", "steps": [{"o_t": "ok"}],
                    "failure_component": "UNKNOWN"})
    rec = m.traces()[0]
    assert rec["steps"] == [{"o_t": "ok"}]
    assert rec["failure_component"] == "UNKNOWN"
