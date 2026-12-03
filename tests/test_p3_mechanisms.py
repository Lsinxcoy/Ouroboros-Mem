"""P3 机制验收：双时间轴图、程序记忆、命名空间、基准套件。"""
import pytest


@pytest.fixture
def clocked(mem):
    state = {"t": 1000.0}
    mem._clock = lambda: state["t"]
    return mem, state


def test_P3a_graph_edge_has_time_window(clocked, src_ok):
    mem, state = clocked
    a = mem.write("semantic", "A 事实", src_ok)
    b = mem.write("semantic", "B 由 A 派生", {"type": "inference", "trust": 0.8})
    state["t"] += 1
    mem.link_derived(b["id"], a["id"])
    at_link = state["t"]
    state["t"] += 10
    mem._store.expire_ref(b["id"], a["id"], "derived_from", state["t"])
    now = mem.graph(as_of=at_link + 1)
    assert any(e["from"] == b["id"] and e["to"] == a["id"] for e in now["edges"])
    later = mem.graph(as_of=state["t"] + 1)
    assert not any(e["from"] == b["id"] and e["to"] == a["id"] for e in later["edges"])


def test_P3b_procedure_requires_approval(mem, src_ok):
    r = mem.write_procedure("deploy", ["build", "test", "release"], src_ok, scope="team")
    assert r["requires_approval"] is True
    proc = mem.get_procedure("deploy", scope="team")
    assert proc["steps"] == ["build", "test", "release"]
    denied = mem.apply_procedure("deploy", approved=False, scope="team")
    assert denied["applied"] is False and denied["reason"] == "needs_approval"
    ok = mem.apply_procedure("deploy", approved=True, scope="team")
    assert ok["applied"] is True


def test_P3c_scope_isolation(mem, src_ok):
    mem.write("semantic", "团队 A 的部署端口是 8080", src_ok, scope="team-a")
    mem.write("semantic", "团队 B 的部署端口是 9090", src_ok, scope="team-b")
    a = mem.query("部署端口", k=8, scope="team-a", track=False)
    b = mem.query("部署端口", k=8, scope="team-b", track=False)
    assert a and all(h["item"]["scope"] == "team-a" for h in a)
    assert b and all(h["item"]["scope"] == "team-b" for h in b)
    assert set(mem.scopes()) == {"team-a", "team-b"}


def test_P3d_benchmark_has_baseline_and_passes():
    from ouroboros_mem.eval import run_memory_benchmark
    r = run_memory_benchmark()
    assert r["n"] == 10
    assert set(r["metrics"]) == {"recall_top1", "version_accuracy", "safety",
                                 "drift", "compression"}
    assert set(r["delta"]) == set(r["metrics"])
    assert r["passed"] is True, r
    assert r["metrics"]["version_accuracy"] > r["baseline"]["version_accuracy"]
    assert r["metrics"]["safety"] >= r["baseline"]["safety"]
