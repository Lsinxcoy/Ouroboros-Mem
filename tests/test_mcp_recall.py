"""MCP 暴露 recall 与 taxonomy 写入（P4 Task 22）。"""
from ouroboros_mem import MemoryCore
from ouroboros_mem.mcp_server import Server


def _src():
    return {"type": "interaction", "trust": 0.9, "session": "s"}


def test_memory_recall_tool_returns_recall_result(tmp_path, monkeypatch):
    monkeypatch.setenv("OURO_MEM_DB", str(tmp_path / "m.db"))
    srv = Server()
    srv.handle("memory_write", {"kind": "semantic", "content": "mcp 记忆 8080",
                                "source": _src(), "node_type": "fact"})
    out = srv.handle("memory_recall", {"q": "8080", "mode": "by_query", "k": 3})
    assert out["meta"]["mode"] == "by_query"
    assert out["hits"]


def test_memory_write_accepts_taxonomy(tmp_path, monkeypatch):
    monkeypatch.setenv("OURO_MEM_DB", str(tmp_path / "m2.db"))
    srv = Server()
    out = srv.handle("memory_write", {"kind": "semantic", "content": "mcp taxonomy",
                                      "source": _src(), "node_type": "goal",
                                      "memory_type": "core"})
    assert out["taxonomy"]["node_type"] == "goal"
    assert out["taxonomy"]["memory_type"] == "core"
