"""P2 机制验收：源侧融合、数值账本、约束查询、长尾保护、漂移账本。"""
import pytest


@pytest.fixture
def clocked(mem):
    state = {"t": 1000.0}
    mem._clock = lambda: state["t"]
    return mem, state


def test_P2a_fuse_compatible_same_slot(mem, src_ok):
    a = mem.write("semantic", "用户喜欢 Python", src_ok,
                  structured={"entity": "user", "attribute": "lang"})
    b = mem.write("semantic", "用户用类型注解", src_ok,
                  structured={"entity": "user", "attribute": "lang"})
    out = mem.fuse(a["id"], b["id"])
    assert out["fused"] is True
    assert "类型注解" in out["content"]
    assert mem._store.get(b["id"])["valid_to"] is not None
    assert mem.versions(a["id"])
    # 融合后 content_bg 必须同步，否则新正文检索不到
    hits = mem.query("类型注解", k=5, track=False)
    assert any(h["item"]["id"] == a["id"] for h in hits)


def test_P2a_fuse_refuses_contradiction(mem, src_ok):
    a = mem.write("semantic", "端口是 8080", src_ok, slot="server:port")
    b = mem.write("semantic", "端口不是 8080", src_ok, slot="server:port")
    from ouroboros_mem.errors import InvalidPayload
    with pytest.raises(InvalidPayload):
        mem.fuse(a["id"], b["id"])


def test_P2b_metric_ledger_keeps_history(clocked, src_ok):
    mem, state = clocked
    for value in (1.0, 2.0, 3.0):
        state["t"] += 1
        mem.write("metric", f"score={value}", src_ok,
                  structured={"metric": "score", "value": value})
    ledger = mem.metric_ledger("score")
    assert [x["value"] for x in ledger] == [1.0, 2.0, 3.0]
    assert all(x["ts"] for x in ledger)


def test_P2c_negative_only_returns_constraints(mem, src_ok):
    pos = mem.write("semantic", "服务端口是 8080", src_ok,
                    structured={"entity": "server"})
    neg = mem.write("semantic", "服务端口不是 8080", src_ok,
                    structured={"entity": "server"})
    rows = mem.query("服务端口", k=8, negative_only=True, track=False)
    assert rows
    assert all(int(h["item"].get("negative") or 0) or h["item"].get("polarity") == -1
               for h in rows)
    assert any(h["item"]["id"] == neg["id"] for h in rows)


def test_P2d_protected_singleton_survives(clocked, src_ok):
    mem, state = clocked
    state["t"] += 1
    p = mem.write("episodic", "只出现过一次的稀有故障：磁盘序列号 X9", src_ok,
                  structured={"protected": True})
    for i in range(4):
        state["t"] += 1
        mem.write("episodic", f"普通事件 {i}", src_ok)
    state["t"] += 5
    mem.consolidate(window=20, overlap=0)
    chunk = mem.chunks()[0]
    assert "磁盘序列号 X9" in chunk["summary"]
    assert mem._store.get(p["id"])["tier"] != "archived"


def test_P2e_drift_is_measured(clocked, src_ok):
    mem, state = clocked
    for i in range(3):
        state["t"] += 1
        mem.write("episodic", f"事件 {i}：端口 8080 变更", src_ok)
    state["t"] += 5
    mem.consolidate(window=20, overlap=0)
    cid = mem.chunks()[0]["id"]
    d = mem.drift(cid)
    assert d["drift"] is not None
    assert 0.0 <= d["drift"] <= 1.0
