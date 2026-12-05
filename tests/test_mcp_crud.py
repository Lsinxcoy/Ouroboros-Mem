"""E5: MCP CRUD/schema/ingest/graph/export tools."""

import json

from ouroboros_mem.mcp_server import Server


def _src():
    return {"type": "interaction", "trust": 0.9, "ref": "t:1"}


def _srv(tmp_path, monkeypatch):
    monkeypatch.setenv("OURO_MEM_DB", str(tmp_path / "m.db"))
    return Server()


def test_tools_exposed(tmp_path, monkeypatch):
    srv = _srv(tmp_path, monkeypatch)
    names = {t["name"] for t in __import__("ouroboros_mem.mcp_server",
                                          fromlist=["TOOLS"]).TOOLS}
    assert {"memory_update", "memory_delete", "memory_list", "memory_schema",
            "memory_ingest", "memory_graph", "memory_export"} <= names


def test_update_delete_list(tmp_path, monkeypatch):
    srv = _srv(tmp_path, monkeypatch)
    w = srv.handle("memory_write", {"kind": "semantic", "content": "版本一",
                                    "source": _src()})
    u = srv.handle("memory_update", {"id": w["id"], "content": "版本二",
                                     "source": _src()})
    assert u["updated"] and u["old_id"] == w["id"]
    rows = srv.handle("memory_list", {"limit": 10})
    assert any(r["content"] == "版本二" for r in rows)
    d = srv.handle("memory_delete", {"id": u["id"]})
    assert d["deleted"]
    assert all(r["id"] != u["id"] for r in srv.handle("memory_list", {}))


def test_schema_and_graph(tmp_path, monkeypatch):
    srv = _srv(tmp_path, monkeypatch)
    srv.handle("memory_write", {"kind": "semantic", "content": "图节点",
                                "source": _src()})
    schema = srv.handle("memory_schema", {})
    names = {t["name"] for t in schema["tables"]}
    assert {"items", "item_vectors", "entities"} <= names
    graph = srv.handle("memory_graph", {"limit": 10})
    assert graph["nodes"]


def test_ingest_raw_only(tmp_path, monkeypatch):
    srv = _srv(tmp_path, monkeypatch)
    out = srv.handle("memory_ingest", {"user_text": "原文用户",
                                       "assistant_text": "原文助手"})
    assert out["count"] == 2
    assert out["raw_ids"]


def test_write_redact(tmp_path, monkeypatch):
    srv = _srv(tmp_path, monkeypatch)
    out = srv.handle("memory_write", {"kind": "semantic",
                                      "content": "mail a@b.com",
                                      "source": _src(), "redact": True})
    item = srv.core.get_item(out["id"])
    assert "[REDACTED:email]" in item["content"]


def test_export_tool(tmp_path, monkeypatch):
    srv = _srv(tmp_path, monkeypatch)
    srv.handle("memory_write", {"kind": "semantic", "content": "导出条目",
                                "source": _src()})
    text = srv.handle("memory_export", {"format": "jsonl"})
    assert json.loads(text.splitlines()[0])["content"] == "导出条目"
