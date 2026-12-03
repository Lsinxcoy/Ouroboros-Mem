"""P1/P2/P3 路线图条目验收（对齐 docs/ENHANCEMENT_ROADMAP.md 的编号）。"""
import pytest


@pytest.fixture
def clocked(mem):
    state = {"t": 1000.0}
    mem._clock = lambda: state["t"]
    return mem, state


def test_P1_1_hybrid_has_three_channels(mem, src_ok):
    mem.write("semantic", "部署端口 8080", src_ok,
              structured={"entity": "deploy", "attribute": "port"})
    mem.write("semantic", "缓存策略 TTL 60", src_ok,
              structured={"entity": "cache"})
    hits = mem.query_hybrid("deploy port", k=5)
    assert hits
    assert hits[0]["breakdown"]["channels"] == ["bigram", "bm25", "structured"]
    assert hits[0]["item"]["id"]


def test_P1_1b_hybrid_beats_single_path_on_structured_lookup(mem, src_ok):
    """P1-1 A/B：词面不一致但槽位精确时，三路 RRF 能救回单路漏掉的候选。"""
    target = mem.write("semantic", "服务监听 8080", src_ok, slot="deploy:port")
    for i in range(4):
        mem.write("semantic", f"无关背景 {i}", src_ok, slot=f"x:{i}")
    single = mem.query("deploy port", k=10, track=False)
    hybrid = mem.query_hybrid("deploy port", k=10)
    assert all(h["item"]["id"] != target["id"] for h in single)   # 单路 R@1/R@10 = 0
    assert hybrid and hybrid[0]["item"]["id"] == target["id"]      # RRF R@1 = 1


def test_P1_2_intent_plan_and_budget(mem, src_ok):
    mem.write("semantic", "部署步骤：先灰度再切流", src_ok)
    mem.write("semantic", "部署端口 8080", src_ok)
    multi = mem.query_ex("部署 关系 步骤 如何", k=8, auto_plan=True, track=False)
    assert multi["plan"]["intent"] == "multi_hop"
    assert multi["plan"]["expand"] >= 1
    small = mem.query_ex("部署 关系 步骤 如何", k=8, auto_plan=True,
                         max_tokens=1, track=False)
    assert small["dropped_for_budget"] > 0
    assert small["budget_used"] <= 1


def test_P1_3_rerank_candidate_hash_is_stable(mem, src_ok):
    mem.write("semantic", "A 缓存策略", src_ok)
    mem.write("semantic", "B 缓存策略", src_ok)
    a = mem.query_ex("缓存策略", k=5, rerank="lexical", track=False)
    b = mem.query_ex("缓存策略", k=5, rerank="lexical", track=False)
    assert a["rerank"]["candidate_set_hash"] == b["rerank"]["candidate_set_hash"]
    assert a["rerank"]["reranker"] == "LexicalUtilityReranker"
    off = mem.query_ex("缓存策略", k=5, track=False)
    assert off["rerank"] is None


def test_P1_4_zones_exclude_negative_and_keep_uncertain(mem, src_ok):
    pos = mem.write("semantic", "端口是 8080", src_ok, slot="s:port")
    neg = mem.write("semantic", "端口不是 8080", src_ok, slot="s:port")
    unc = mem.write("semantic", "端口可能是 7070", src_ok, slot="s:port")
    z = mem.query_zones("端口", k=8, track=False)
    ids = {h["item"]["id"] for h in z["hits"]}
    assert neg["id"] not in ids
    assert unc["id"] in ids
    assert neg["id"] in {h["item"]["id"] for h in z["negative_evidence"]}


def test_P1_5_open_chunk_returns_parents(clocked, src_ok):
    mem, state = clocked
    for i in range(3):
        state["t"] += 1
        mem.write("episodic", f"事件{i}：端口 8080", src_ok)
    state["t"] += 5
    mem.consolidate(window=20, overlap=0)
    cid = mem.chunks()[0]["id"]
    opened = mem.open(cid)
    assert opened["chunk"]["id"] == cid
    assert len(opened["items"]) == 3
    assert all(it["content"] for it in opened["items"])


def test_P2_1_retention_breakdown(mem, src_ok):
    mem.write("semantic", "长期事实", src_ok, importance=0.8)
    item = mem._store.all_items()[0]
    b = mem.retention_breakdown(item)
    assert b["half_life_hours"] > 0
    assert b["retention"] > 0
    assert b["access_saturation"] >= 0


def test_P2_2_relation_edges_and_theta(mem, src_ok):
    a = mem.write("semantic", "端口", src_ok, slot="s:thing")
    b = mem.write("semantic", "端口 8080 安全", src_ok, slot="s:thing")
    refs = mem._store.refs_of(b["id"])
    assert any(rel in ("generalizes", "specializes") for _f, _t, rel, _w in refs)
    # theta_preserve：数值不丢
    x = mem.write("semantic", "上限 100", src_ok, slot="s:num")
    y = mem.write("semantic", "下限 10", src_ok, slot="s:num")
    from ouroboros_mem.errors import InvalidPayload
    with pytest.raises(InvalidPayload):
        mem.fuse(x["id"], y["id"])


def test_P2_3_reflection_auto_trigger(mem, src_ok):
    mem._config["reflect_threshold"] = 0.5
    a = mem.write("semantic", "事件一", src_ok, importance=0.4, structured={"episode": "e1"})
    b = mem.write("semantic", "事件二", src_ok, importance=0.4, structured={"episode": "e1"})
    refs = [it for it in mem._store.all_items() if it["kind"] == "reflective"]
    assert len(refs) == 1
    assert refs[0]["provenance"]["parents"] == [a["id"], b["id"]]


def test_P2_4_capacity_admission(mem, src_ok):
    mem._config["capacity"] = 2
    mem.write("semantic", "一", src_ok)
    mem.write("semantic", "二", src_ok)
    from ouroboros_mem.errors import InvalidPayload
    with pytest.raises(InvalidPayload):
        mem.write("semantic", "三", src_ok)


def test_P2_5_reconcile_finds_orphan(clocked, src_ok):
    mem, state = clocked
    p = mem.write("semantic", "父事实", src_ok)
    c = mem.write("semantic", "子事实", {"type": "inference", "trust": 0.8})
    mem.link_derived(c["id"], p["id"])
    mem.invalidate(p["id"], cascade=False)
    out = mem.reconcile()
    assert out["count"] >= 1
    assert c["id"] in out["marked"]


def test_P3_1_procedure_page_verification(mem, src_ok, clocked):
    r = mem.write_procedure("deploy", ["build", "test"], src_ok,
                            pitfalls=["别跳过测试"], checks=["health"],
                            status="draft")
    mem._clock = lambda: 1000.0
    v = mem.verify_procedure("deploy", passed=True)
    assert v["verified"] and v["status"] == "provisional"
    v2 = mem.verify_procedure("deploy", passed=True, heldout=True)
    assert v2["status"] == "confirmed"
    proc = mem.get_procedure("deploy")
    assert proc["status"] == "confirmed"
    assert "别跳过测试" in proc["pitfalls"]


def test_P3_2_scope_stats_and_share(mem, src_ok):
    mem.write("semantic", "团队 A 端口", src_ok, scope="a")
    mem.write("semantic", "团队 B 端口", src_ok, scope="b")
    st = mem.scope_stats()
    assert st["scopes"]["a"]["count"] == 1
    a = mem.query("端口", k=8, scope="a", track=False)
    assert all(h["item"]["scope"] == "a" for h in a)
    shared = mem.query("端口", k=8, scope="a", share=True, track=False)
    assert any(h["item"]["scope"] == "b" for h in shared)


def test_P3_3_context_assembler_is_deterministic(mem, src_ok):
    mem.write("semantic", "上下文事实 1", src_ok)
    mem.write("semantic", "上下文事实 2", src_ok)
    a = mem.assemble_context("上下文事实", budget_tokens=1000)
    b = mem.assemble_context("上下文事实", budget_tokens=1000)
    assert a["text"] == b["text"]
    assert a["context_key"] == b["context_key"]
    tiny = mem.assemble_context("上下文事实", budget_tokens=1)
    assert tiny["token_estimate"] <= 1
    assert tiny["dropped"] >= 1


def test_P3_4_depth_benchmark_separates_memory_from_use():
    from ouroboros_mem.eval import run_depth_benchmark
    r = run_depth_benchmark()
    assert r["metrics"]["P_preserve"] > 0
    assert r["metrics"]["P_retrieve"] == 1.0
    assert r["metrics"]["goal_behavior"] > r["metrics"]["random_gate"]
    assert r["passed"] is True, r
