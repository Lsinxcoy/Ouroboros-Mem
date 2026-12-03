"""generative：只拼 structured.gist（不调用 LLM）。"""
from ouroboros_mem import MemoryCore
from ouroboros_mem.recall.contracts import RecallRequest
from ouroboros_mem.recall.generative import GenerativeRecall


def _src():
    return {"type": "interaction", "trust": 0.9, "session": "s"}


def test_generative_uses_structured_gist(tmp_path):
    mem = MemoryCore(str(tmp_path / "ge.db"))
    mem.write("semantic", "generative raw content", _src(),
              structured={"gist": "这是一条摘要"})
    res = GenerativeRecall().run(mem, RecallRequest(k=3))
    assert res.text == "这是一条摘要"
    assert res.hits and res.meta["generative"] is True
