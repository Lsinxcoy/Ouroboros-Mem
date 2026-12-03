"""MCP stdio 协议测试：initialize → tools/list → write → query → stats。"""
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _run(lines: list[dict], db: str) -> list[dict]:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.path.join(ROOT, "src")
    env["OURO_MEM_DB"] = db
    proc = subprocess.run(
        [sys.executable, "-m", "ouroboros_mem.mcp_server"],
        input="\n".join(json.dumps(x) for x in lines) + "\n",
        capture_output=True, text=True, env=env, cwd=ROOT, timeout=60)
    assert proc.returncode == 0, proc.stderr
    return [json.loads(x) for x in proc.stdout.splitlines() if x.strip()]


def test_mcp_roundtrip(tmp_path):
    db = str(tmp_path / "mem.db")
    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
            "name": "memory_write",
            "arguments": {"kind": "semantic", "content": "MCP 测试：记住蓝色",
                          "source": {"type": "interaction", "ref": "t:1", "trust": 0.9}}}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {
            "name": "memory_query", "arguments": {"q": "蓝色", "k": 3}}},
        {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {
            "name": "memory_stats", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {
            "name": "memory_query_expanded", "arguments": {"q": "蓝色", "k": 3}}},
        {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {
            "name": "memory_query_hybrid", "arguments": {"q": "蓝色", "k": 3,
                                                         "return_meta": True}}},
        {"jsonrpc": "2.0", "id": 8, "method": "tools/call", "params": {
            "name": "memory_effect_record", "arguments": {
                "name": "mcp", "effect": None, "effect_status": "exception"}}},
        {"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {
            "name": "memory_effect_list", "arguments": {"name": "mcp"}}},
        {"jsonrpc": "2.0", "id": 10, "method": "tools/call", "params": {
            "name": "memory_provenance_verify", "arguments": {}}},
    ]
    out = _run(reqs, db)
    assert len(out) == 10, out
    by_id = {m["id"]: m for m in out}
    assert by_id[1]["result"]["serverInfo"]["name"] == "ouroboros-mem"
    assert {t["name"] for t in by_id[2]["result"]["tools"]} >= {
        "memory_write", "memory_query", "memory_forget", "memory_stats", "memory_audit",
        "memory_query_ex", "memory_restore", "memory_purge", "memory_benchmark",
        "memory_query_expanded", "memory_query_hybrid", "memory_effect_record",
        "memory_effect_list", "memory_provenance_verify"}
    write = by_id[3]["result"]
    assert write["isError"] is False and "accepted" in write["content"][0]["text"]
    query = json.loads(by_id[4]["result"]["content"][0]["text"])
    assert query[0]["item"]["content"] == "MCP 测试：记住蓝色"
    stats = json.loads(by_id[5]["result"]["content"][0]["text"])
    assert stats["count"] == 1
    expanded = json.loads(by_id[6]["result"]["content"][0]["text"])
    assert expanded[0]["item"]["content"] == "MCP 测试：记住蓝色"
    hybrid = json.loads(by_id[7]["result"]["content"][0]["text"])
    assert hybrid["hits"][0]["item"]["content"] == "MCP 测试：记住蓝色"
    assert "route_meta" in hybrid
    effect = json.loads(by_id[8]["result"]["content"][0]["text"])
    assert effect["effect"] is None
    effects = json.loads(by_id[9]["result"]["content"][0]["text"])
    assert effects[0]["effect_status"] == "exception"
    prov = json.loads(by_id[10]["result"]["content"][0]["text"])
    assert prov["valid"] is True and prov["checked"] == 0
