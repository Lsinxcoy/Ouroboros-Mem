"""四网络分层召回（P1 Task 21）。"""
from ouroboros_mem import MemoryCore
from ouroboros_mem.recall.contracts import RecallRequest
from ouroboros_mem.recall.four_network import FourNetworkRecall


def _src():
    return {"type": "interaction", "trust": 0.9, "session": "s"}


def test_four_network_returns_each_network(tmp_path):
    mem = MemoryCore(str(tmp_path / "fn.db"))
    for i, net in enumerate(("experience", "semantic", "procedural", "episodic")):
        mem.write("semantic", f"network {net} {i}", _src(), network=net)
    res = FourNetworkRecall().run(mem, RecallRequest(k=10))
    counts = res.meta["networks"]
    for net in ("experience", "semantic", "procedural", "episodic"):
        assert counts[net] >= 1
    assert {h["breakdown"]["network"] for h in res.hits} >= {
        "experience", "semantic", "procedural", "episodic"}
