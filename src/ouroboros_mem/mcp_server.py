"""MCP stdio server for the Ouroboros memory core.

Transport: one JSON-RPC 2.0 message per line on stdin/stdout (MCP stdio spec).
Logs go to stderr; stdout is protocol-only.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from . import MemoryCore
from .errors import OuroError

SERVER_NAME = "ouroboros-mem"
SERVER_VERSION = "0.1.0"
PROTOCOL_VERSION = "2024-11-05"


def _db_path() -> str:
    p = os.environ.get("OURO_MEM_DB")
    if p:
        return str(Path(p).expanduser())
    return str(Path(__file__).resolve().parents[2] / "data" / "memory.db")


def _config() -> dict:
    raw = os.environ.get("OURO_MEM_CONFIG")
    if not raw:
        return {}
    try:
        cfg = json.loads(raw)
    except ValueError:
        return {}
    return cfg if isinstance(cfg, dict) else {}


TOOLS = [
    {
        "name": "memory_write",
        "description": "写入一条记忆。同内容会自动合并；冲突会按规则记录。",
        "inputSchema": {
            "type": "object",
            "required": ["kind", "content", "source"],
            "properties": {
                "kind": {"type": "string",
                         "enum": ["episodic", "semantic", "procedural", "reflective", "metric"]},
                "content": {"type": "string"},
                "source": {
                    "type": "object",
                    "required": ["type", "trust"],
                    "properties": {
                        "type": {"type": "string"},
                        "trust": {"type": "number", "minimum": 0, "maximum": 1},
                        "ref": {"type": "string"},
                        "session": {"type": "string"},
                        "tool": {"type": "string"},
                        "parents": {"type": "array", "items": {"type": "string"}},
                        "tainted": {"type": "boolean"},
                    },
                },
                "importance": {"type": "number", "minimum": 0, "maximum": 1},
                "structured": {"type": "object"},
                "split": {"type": "string", "enum": ["dev", "val", "heldout"]},
                "slot": {"type": "string"},
                "scope": {"type": "string", "default": "default"},
                "support": {"type": "integer", "minimum": 1},
                "polarity": {"type": "integer", "enum": [-1, 0, 1]},
                "node_type": {"type": "string"},
                "memory_type": {"type": "string"},
                "network": {"type": "string"},
                "memory_tier": {"type": "string"},
                "redact": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "memory_query",
        "description": "检索记忆，返回命中条目与分数分解（relevance/recency/importance）。safe 默认 true：污点/未知权威不会进入上下文，只留在审计面。",
        "inputSchema": {
            "type": "object",
            "required": ["q"],
            "properties": {
                "q": {"type": "string"},
                "k": {"type": "integer", "minimum": 1, "maximum": 50, "default": 8},
                "filters": {"type": "object"},
                "levels": {"type": "array", "items": {"type": "string"}},
                "track": {"type": "boolean", "default": True},
                "as_of": {"type": "number"},
                "include_invalid": {"type": "boolean", "default": False},
                "expand": {"type": "integer", "minimum": 0, "default": 0},
                "safe": {"type": "boolean", "default": True},
                "scope": {"type": "string"},
                "unit": {"type": "string", "enum": ["item", "segment", "raw", "chunk"],
                         "default": "item"},
                "fusion": {"type": "string", "enum": ["rrf"]},
                "negative_only": {"type": "boolean", "default": False},
                "diversity": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "memory_recall",
        "description": "统一召回入口：16 种 mode（global/by_query/.../four_network），异常自动回退旧 query。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "q": {"type": "string", "default": ""},
                "k": {"type": "integer", "minimum": 1, "maximum": 50, "default": 8},
                "mode": {"type": "string", "default": ""},
                "filters": {"type": "object"},
                "session": {"type": "string"},
                "goal": {"type": "string"},
                "budget": {"type": "integer", "minimum": 1, "maximum": 256, "default": 32},
                "safe": {"type": "boolean", "default": True},
                "unit": {"type": "string", "enum": ["item", "segment", "raw", "chunk"],
                         "default": "item"},
            },
        },
    },
    {
        "name": "memory_query_ex",
        "description": "检索并返回隔离面：hits / quarantine / negative_evidence / vetoed / query_id。",
        "inputSchema": {
            "type": "object",
            "required": ["q"],
            "properties": {
                "q": {"type": "string"},
                "k": {"type": "integer", "minimum": 1, "maximum": 50, "default": 8},
                "safe": {"type": "boolean", "default": True},
                "scope": {"type": "string"},
                "as_of": {"type": "number"},
            },
        },
    },
    {
        "name": "memory_query_expanded",
        "description": "首轮检索 + 受控词项扩展；只追加新 id，不重排首轮。",
        "inputSchema": {
            "type": "object",
            "required": ["q"],
            "properties": {
                "q": {"type": "string"},
                "k": {"type": "integer", "minimum": 1, "maximum": 50, "default": 8},
                "expansion_limit": {"type": "integer", "minimum": 1, "maximum": 5,
                                    "default": 3},
                "max_df_ratio": {"type": "number", "minimum": 0.0, "maximum": 1.0,
                                 "default": 0.05},
            },
        },
    },
    {
        "name": "memory_query_hybrid",
        "description": "三路 RRF 融合检索；可返回各路赢家与新鲜度配额。",
        "inputSchema": {
            "type": "object",
            "required": ["q"],
            "properties": {
                "q": {"type": "string"},
                "k": {"type": "integer", "minimum": 1, "maximum": 50, "default": 8},
                "fresh_quota": {"type": "integer", "minimum": 0, "maximum": 10,
                                "default": 0},
                "return_meta": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "memory_effect_record",
        "description": "记录一条机制效果；effect 可为 null（未测，不补 0）。",
        "inputSchema": {
            "type": "object",
            "required": ["name"],
            "properties": {
                "name": {"type": "string"},
                "effect": {"type": ["number", "null"]},
                "pair_id": {"type": "string"},
                "execution_mode": {"type": "string", "default": "regular"},
                "effect_status": {"type": "string",
                                  "enum": ["recorded", "exception"]},
                "outcome": {"type": ["number", "null"]},
                "detail": {"type": "object"},
            },
        },
    },
    {
        "name": "memory_effect_list",
        "description": "按 name/pair_id 读取机制效果账本。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "pair_id": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 5000,
                          "default": 1000},
            },
        },
    },
    {
        "name": "memory_effect_summary",
        "description": "按机制/执行模式聚合效果；未测均值返回 null。",
        "inputSchema": {
            "type": "object",
            "properties": {"name": {"type": "string"}},
        },
    },
    {
        "name": "memory_provenance_verify",
        "description": "校验 SHA-256 来源链；开关关闭时返回空链 valid=true。",
        "inputSchema": {
            "type": "object",
            "properties": {"memory_id": {"type": "string"}},
        },
    },
    {
        "name": "memory_provenance_chain",
        "description": "读取来源链（可按 memory_id 过滤）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "memory_id": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 5000,
                          "default": 1000},
            },
        },
    },
    {
        "name": "memory_forget",
        "description": "按保留度策略归档/清除；dry_run=true 时只报告候选，不动数据。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "policy": {"type": "string", "default": "retention"},
                "dry_run": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "memory_stats",
        "description": "库里条目总数、按 kind / tier 的分布。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "memory_audit",
        "description": "自 since_ts 起的写入/归档/清除审计流水。",
        "inputSchema": {
            "type": "object",
            "properties": {"since_ts": {"type": "number", "default": 0.0}},
        },
    },
    {
        "name": "memory_restore",
        "description": "恢复归档/失效条目为当前有效（淘汰可逆）。",
        "inputSchema": {
            "type": "object", "required": ["id"],
            "properties": {"id": {"type": "string"}},
        },
    },
    {
        "name": "memory_purge",
        "description": "默认只写墓碑；hard=true 才物理删除（需已归档）。",
        "inputSchema": {
            "type": "object", "required": ["id"],
            "properties": {"id": {"type": "string"},
                           "hard": {"type": "boolean", "default": False},
                           "reason": {"type": "string"}},
        },
    },
    {
        "name": "memory_benchmark",
        "description": "跑 P3-4 基准套件（临时库，返回 metrics/baseline/delta/checks）。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "memory_update",
        "description": "更新一条记忆：旧条失效，新条写入；历史仍可查。",
        "inputSchema": {
            "type": "object", "required": ["id", "content", "source"],
            "properties": {
                "id": {"type": "string"}, "content": {"type": "string"},
                "source": {"type": "object"},
                "reason": {"type": "string", "default": "update"},
                "redact": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "memory_delete",
        "description": "软删除一条记忆（写失效区间，不删正文）；SELF 保护区拒绝。",
        "inputSchema": {
            "type": "object", "required": ["id"],
            "properties": {"id": {"type": "string"},
                           "reason": {"type": "string", "default": "delete"}},
        },
    },
    {
        "name": "memory_list",
        "description": "列出当前有效记忆，可按 scope/kind 过滤。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "scope": {"type": "string"},
                "kind": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 500,
                          "default": 100},
            },
        },
    },
    {
        "name": "memory_schema",
        "description": "返回表、列、行数与 scope 列表（只读）。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "memory_ingest",
        "description": "raw-first 写入一轮 user/assistant 对话；无 extractor 时只写原文。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "user_text": {"type": "string"},
                "assistant_text": {"type": "string"},
                "session": {"type": "string"},
                "redact": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "memory_graph",
        "description": "读取双时间轴图；传 name 时按实体名查实体与提及。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "as_of": {"type": "number"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 1000,
                          "default": 200},
            },
        },
    },
    {
        "name": "memory_export",
        "description": "导出 JSONL 或 Markdown（可选 PII redaction）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "format": {"type": "string", "enum": ["jsonl", "markdown"],
                           "default": "jsonl"},
                "scope": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 5000},
                "redact": {"type": "boolean", "default": False},
            },
        },
    },
]


class Server:
    def __init__(self) -> None:
        db = _db_path()
        Path(db).parent.mkdir(parents=True, exist_ok=True)
        self.core = MemoryCore(
            db,
            trust_threshold=float(os.environ.get("OURO_TRUST_THRESHOLD", "0.5")),
            config=_config(),
        )

    def handle(self, name: str, args: dict) -> object:
        if name == "memory_write":
            content = str(args["content"])
            if args.get("redact"):
                from .redact import redact
                content = redact(content)
            return self.core.write(
                kind=str(args["kind"]),
                content=content,
                source=args["source"],
                importance=args.get("importance"),
                structured=args.get("structured"),
                split=args.get("split"),
                slot=args.get("slot"),
                scope=args.get("scope"),
                support=args.get("support"),
                polarity=args.get("polarity"),
                node_type=args.get("node_type"),
                memory_type=args.get("memory_type"),
                network=args.get("network"),
                memory_tier=args.get("memory_tier"),
            )
        if name == "memory_recall":
            res = self.core.recall(
                q=str(args.get("q") or ""),
                k=int(args.get("k", 8)),
                mode=(str(args["mode"]) if args.get("mode") else None),
                filters=args.get("filters"),
                session=args.get("session"),
                goal=args.get("goal"),
                budget=int(args.get("budget", 32)),
                safe=bool(args.get("safe", True)),
                unit=str(args.get("unit", "item")),
            )
            return {"hits": res.hits, "meta": res.meta, "text": res.text}
        if name == "memory_query":
            return self.core.query(
                q=str(args["q"]),
                k=int(args.get("k", 8)),
                filters=args.get("filters"),
                levels=tuple(args["levels"]) if args.get("levels") else None,
                track=bool(args.get("track", True)),
                as_of=args.get("as_of"),
                include_invalid=bool(args.get("include_invalid", False)),
                expand=int(args.get("expand", 0)),
                safe=bool(args.get("safe", True)),
                scope=args.get("scope"),
                unit=str(args.get("unit", "item")),
                fusion=args.get("fusion"),
                negative_only=bool(args.get("negative_only", False)),
                diversity=bool(args.get("diversity", False)),
            )
        if name == "memory_query_expanded":
            return self.core.query_expanded(
                q=str(args["q"]),
                k=int(args.get("k", 8)),
                expansion_limit=int(args.get("expansion_limit", 3)),
                max_df_ratio=float(args.get("max_df_ratio", 0.05)),
            )
        if name == "memory_query_hybrid":
            return self.core.query_hybrid(
                q=str(args["q"]),
                k=int(args.get("k", 8)),
                fresh_quota=int(args.get("fresh_quota", 0)),
                return_meta=bool(args.get("return_meta", False)),
            )
        if name == "memory_effect_record":
            return self.core.record_effect(
                str(args["name"]),
                args.get("effect"),
                pair_id=args.get("pair_id"),
                execution_mode=str(args.get("execution_mode", "regular")),
                effect_status=args.get("effect_status"),
                outcome=args.get("outcome"),
                detail=args.get("detail"),
            )
        if name == "memory_effect_list":
            return self.core.effects(
                name=args.get("name"),
                pair_id=args.get("pair_id"),
                limit=int(args.get("limit", 1000)),
            )
        if name == "memory_effect_summary":
            return self.core.effect_summary(name=args.get("name"))
        if name == "memory_provenance_verify":
            return self.core.verify_provenance(memory_id=args.get("memory_id"))
        if name == "memory_provenance_chain":
            return self.core.provenance_chain(
                memory_id=args.get("memory_id"),
                limit=int(args.get("limit", 1000)),
            )
        if name == "memory_query_ex":
            return self.core.query_ex(
                q=str(args["q"]),
                k=int(args.get("k", 8)),
                safe=bool(args.get("safe", True)),
                scope=args.get("scope"),
                as_of=args.get("as_of"),
                track=False,
                review_budget=0,
            )
        if name == "memory_forget":
            return self.core.forget(
                policy=str(args.get("policy", "retention")),
                dry_run=bool(args.get("dry_run", True)),
            )
        if name == "memory_stats":
            return self.core.stats()
        if name == "memory_audit":
            return self.core.audit(float(args.get("since_ts", 0.0)))
        if name == "memory_restore":
            return self.core.restore(str(args["id"]))
        if name == "memory_purge":
            return self.core.purge(str(args["id"]), hard=bool(args.get("hard", False)),
                                   reason=str(args.get("reason", "")))
        if name == "memory_benchmark":
            from .eval import run_memory_benchmark
            return run_memory_benchmark()
        if name == "memory_update":
            content = str(args["content"])
            if args.get("redact"):
                from .redact import redact
                content = redact(content)
            return self.core.update_item(
                str(args["id"]), content, source=args["source"],
                reason=str(args.get("reason", "update")))
        if name == "memory_delete":
            return self.core.delete_item(
                str(args["id"]), reason=str(args.get("reason", "delete")),
                by="mcp")
        if name == "memory_list":
            rows = self.core.list_items(
                scope=args.get("scope"), limit=int(args.get("limit", 100)))
            kind = args.get("kind")
            if kind:
                rows = [r for r in rows if str(r.get("kind")) == str(kind)]
            return rows
        if name == "memory_schema":
            return self.core.schema_info()
        if name == "memory_ingest":
            user = str(args.get("user_text") or "")
            assistant = str(args.get("assistant_text") or "")
            if args.get("redact"):
                from .redact import redact
                user, assistant = redact(user), redact(assistant)
            return self.core.ingest_turn(
                user, assistant, session_id=args.get("session"), inline=True)
        if name == "memory_graph":
            if args.get("name"):
                return self.core.entity_lookup(
                    str(args["name"]), as_of=args.get("as_of"))
            g = self.core.graph(as_of=args.get("as_of"))
            lim = int(args.get("limit", 200))
            return {"as_of": g["as_of"], "nodes": g["nodes"][:lim],
                    "edges": g["edges"][:lim]}
        if name == "memory_export":
            from .export import export_jsonl, export_markdown
            fmt = str(args.get("format", "jsonl"))
            fn = export_markdown if fmt == "markdown" else export_jsonl
            return fn(self.core, scope=args.get("scope"),
                      limit=args.get("limit"), redact=bool(args.get("redact")))
        raise ValueError(f"unknown tool: {name}")


def _reply(msg_id, result=None, error=None) -> dict:
    out = {"jsonrpc": "2.0", "id": msg_id}
    if error is not None:
        out["error"] = error
    else:
        out["result"] = result
    return out


def main() -> int:
    server = Server()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            sys.stderr.write("invalid json line\n")
            continue
        method = msg.get("method")
        msg_id = msg.get("id")
        if method is None:
            continue
        # 通知（无 id）不需要响应
        if method in ("notifications/initialized", "initialized"):
            continue
        if method == "initialize":
            res = {"protocolVersion": PROTOCOL_VERSION,
                   "capabilities": {"tools": {"listChanged": False}},
                   "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION}}
        elif method == "ping":
            res = {}
        elif method == "tools/list":
            res = {"tools": TOOLS}
        elif method == "tools/call":
            params = msg.get("params") or {}
            name = str(params.get("name") or "")
            try:
                value = server.handle(name, params.get("arguments") or {})
                res = {"content": [{"type": "text",
                                    "text": json.dumps(value, ensure_ascii=False, default=str)}],
                       "isError": False}
            except (OuroError, KeyError, TypeError, ValueError) as ex:
                res = {"content": [{"type": "text", "text": f"{type(ex).__name__}: {ex}"}],
                       "isError": True}
        else:
            if msg_id is None:
                continue
            sys.stdout.write(json.dumps(_reply(msg_id, error={
                "code": -32601, "message": f"method not found: {method}"})) + "\n")
            sys.stdout.flush()
            continue
        if msg_id is not None:
            sys.stdout.write(json.dumps(_reply(msg_id, res), ensure_ascii=False) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
