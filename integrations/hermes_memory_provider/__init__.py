"""Hermes memory provider for Ouroboros Mem.

This module is intentionally import-light: the provider object is created by
``register(ctx)`` and binds its own ``MemoryCore`` during ``initialize()``.
"""
from __future__ import annotations

import importlib.util
import hashlib
import json
import logging
import os
import time
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger(__name__)


class OuroborosMemoryProvider:
    """Hermes MemoryProvider implementation for Ouroboros Mem."""

    @property
    def name(self) -> str:
        return "ouroboros-mem"

    def is_available(self) -> bool:
        return importlib.util.find_spec("ouroboros_mem") is not None

    def initialize(self, session_id: str, **kwargs) -> None:
        from ouroboros_mem import MemoryCore

        self._session_id = session_id
        self._home = Path(
            kwargs.get("hermes_home")
            or os.environ.get("HERMES_HOME")
            or "~/.hermes"
        ).expanduser()
        db_override = os.environ.get("OURO_MEM_DB", "").strip()
        self._db_path = (
            Path(db_override).expanduser()
            if db_override
            else self._home / "memories" / "ouroboros_mem.db"
        )
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._core = MemoryCore(str(self._db_path))
        self._primary = str(kwargs.get("agent_context") or "primary") == "primary"
        self._user_char_limit = int(
            os.environ.get("OURO_MEM_USER_CHAR_LIMIT", "1375")
        )
        self._last_recall_count = None
        metrics_override = os.environ.get("OURO_MEM_METRICS", "").strip()
        self._metrics_path = (
            Path(metrics_override).expanduser()
            if metrics_override
            else self._home / "memories" / "ouroboros_mem_metrics.jsonl"
        )
        try:
            self._metrics_path.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            self._metrics_path = None

    def _fingerprint(self, value) -> str:
        raw = str(value or "").encode("utf-8", "replace")
        return hashlib.sha256(raw).hexdigest()[:16]

    def _record(self, event: str, **fields) -> None:
        """Append one content-free observability event; never break the provider."""
        path = getattr(self, "_metrics_path", None)
        if path is None:
            return
        payload = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "event": event,
            "session": self._fingerprint(getattr(self, "_session_id", "")),
        }
        payload.update(fields)
        try:
            with path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n")
        except OSError as exc:
            logger.debug("ouroboros metrics write failed: %s", exc)

    def system_prompt_block(self) -> str:
        header = "Ouroboros Mem 已激活；记忆由本机 Ouroboros 记忆库统一治理。"
        core = getattr(self, "_core", None)
        if core is None:
            return header
        rows = core.list_items(scope="user")
        if not rows:
            return header
        lines = ["", "## USER PROFILE（Ouroboros）"]
        used = 0
        for row in rows:
            text = str(row.get("content") or "").strip()
            if not text:
                continue
            if used + len(text) > self._user_char_limit:
                break
            lines.append(f"- {text}")
            used += len(text)
        return "\n".join(lines) if len(lines) > 2 else header

    def get_tool_schemas(self):
        return [
            {
                "name": "ouro_memory_recall",
                "description": "Recall memories from the local Ouroboros memory base.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "q": {"type": "string", "description": "query text"},
                        "k": {"type": "integer", "minimum": 1, "maximum": 50},
                        "scope": {"type": "string", "description": "optional memory scope"},
                    },
                    "required": ["q"],
                },
            },
            {
                "name": "ouro_memory_write",
                "description": "Write one memory to the local Ouroboros memory base.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "content": {"type": "string"},
                        "kind": {"type": "string"},
                        "memory_type": {"type": "string"},
                        "scope": {"type": "string"},
                        "importance": {"type": "number", "minimum": 0, "maximum": 1},
                    },
                    "required": ["content"],
                },
            },
            {
                "name": "ouro_memory_forget",
                "description": "Invalidate one memory by id (soft delete).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "memory_id": {"type": "string"},
                    },
                    "required": ["memory_id"],
                },
            },
            {
                "name": "ouro_memory_stats",
                "description": "Show Ouroboros memory-base statistics.",
                "parameters": {"type": "object", "properties": {}},
            },
        ]

    def handle_tool_call(self, tool_name: str, args, **kwargs) -> str:
        core = getattr(self, "_core", None)
        if core is None:
            return json.dumps({"error": "provider is not initialized"}, ensure_ascii=False)
        args = dict(args or {})
        try:
            if tool_name == "ouro_memory_recall":
                result = core.recall(
                    str(args.get("q") or ""),
                    k=int(args.get("k") or 5),
                    mode=str(args.get("mode") or "by_query"),
                    scope=args.get("scope"),
                )
                return json.dumps(
                    {"hits": result.hits, "meta": result.meta},
                    ensure_ascii=False, default=str,
                )
            if tool_name == "ouro_memory_write":
                source = {
                    "type": "tool",
                    "trust": 0.9,
                    "tool": "ouro_memory_write",
                    "session": self._session_id,
                }
                result = core.write(
                    str(args.get("kind") or "semantic"),
                    str(args.get("content") or ""),
                    source=source,
                    importance=args.get("importance"),
                    scope=args.get("scope"),
                    memory_type=args.get("memory_type"),
                )
                return json.dumps(result, ensure_ascii=False, default=str)
            if tool_name == "ouro_memory_forget":
                memory_id = str(args.get("memory_id") or "")
                if not memory_id:
                    return json.dumps({"error": "memory_id is required"}, ensure_ascii=False)
                result = core.invalidate(
                    memory_id, reason="ouro_memory_forget",
                    by="hermes", cascade=False,
                )
                return json.dumps(
                    {"invalidated": result.get("invalidated", [])},
                    ensure_ascii=False, default=str,
                )
            if tool_name == "ouro_memory_stats":
                return json.dumps(core.stats(), ensure_ascii=False, default=str)
        except Exception as exc:  # noqa: BLE001 — tool callers get JSON errors
            return json.dumps(
                {"error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False
            )
        return json.dumps({"error": f"unknown tool: {tool_name}"}, ensure_ascii=False)

    def prefetch(self, query: str, *, session_id: str = "") -> str:
        core = getattr(self, "_core", None)
        q = str(query or "").strip()
        started = time.perf_counter()
        if core is None or not q:
            self._last_recall_count = None
            self._record(
                "prefetch", status="skipped",
                reason="no_core" if core is None else "empty_query",
                hits=0, injected_chars=0,
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
            )
            return ""
        try:
            from agent.memory_provider import is_trivial_prompt
            if is_trivial_prompt(q):
                self._last_recall_count = None
                self._record(
                    "prefetch", status="skipped", reason="trivial_prompt",
                    hits=0, injected_chars=0,
                    latency_ms=round((time.perf_counter() - started) * 1000, 2),
                )
                return ""
        except Exception:
            pass
        try:
            result = core.recall(q, k=5, mode="by_query")
            hits = list(result.hits or [])
        except Exception as exc:  # noqa: BLE001 — fail-open is the provider contract
            logger.debug("ouroboros prefetch failed: %s", exc)
            self._last_recall_count = None
            self._record(
                "prefetch", status="error", fail_open=True,
                error_type=type(exc).__name__, hits=0, injected_chars=0,
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
            )
            return ""
        self._last_recall_count = len(hits)
        lines = []
        for hit in hits:
            item = hit.get("item") or {}
            content = str(item.get("content") or "").strip()
            if not content:
                continue
            content = content.replace("\n", " ")[:500]
            lines.append(f"[{item.get('id')}|{hit.get('score')}] {content}")
        injected = "\n".join(lines)
        top = hits[0] if hits else {}
        self._record(
            "prefetch",
            status="hit" if hits else "empty",
            hits=len(hits),
            injected_chars=len(injected),
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
            query_len=len(q),
            query_sha256=self._fingerprint(q),
            top_id=(top.get("item") or {}).get("id"),
            top_score=top.get("score"),
        )
        return injected

    def recall_status(self):
        count = getattr(self, "_last_recall_count", None)
        if count is None:
            return None
        from agent.memory_provider import RecallStatus
        return RecallStatus(provider_label="Ouroboros Mem", count=int(count), glyph="🧠")

    def sync_turn(self, user_content: str, assistant_content: str, *,
                  session_id: str = "", messages=None, turn_author=None) -> None:
        core = getattr(self, "_core", None)
        started = time.perf_counter()
        if core is None or not getattr(self, "_primary", False):
            self._record(
                "sync_turn", status="skipped",
                reason="no_core" if core is None else "not_primary",
                written=0, failed=0, chars=0,
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
            )
            return
        session = str(session_id or self._session_id or "")
        written = 0
        failed = 0
        chars = 0
        roles = []
        for role, text in (("user", user_content), ("assistant", assistant_content)):
            text = str(text or "").strip()
            if not text:
                continue
            roles.append(role)
            chars += len(text)
            source_type = "interaction" if role == "user" else "model"
            try:
                core.write(
                    "episodic",
                    text,
                    source={
                        "type": source_type,
                        "trust": 0.9 if role == "user" else 0.7,
                        "session": session,
                        "tool": "hermes",
                    },
                    structured={"session": session, "role": role},
                )
                written += 1
            except Exception as exc:  # noqa: BLE001 — turn writes must not break Hermes
                failed += 1
                logger.debug("ouroboros sync_turn write failed: %s", exc)
        self._record(
            "sync_turn",
            status="ok" if not failed else "partial",
            written=written, failed=failed, chars=chars, roles=roles,
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
        )

    def on_memory_write(self, action: str, target: str, content: str,
                        metadata=None) -> None:
        core = getattr(self, "_core", None)
        started = time.perf_counter()
        action = str(action or "").strip().lower()
        scope = "user" if str(target or "") == "user" else "default"
        if core is None or not getattr(self, "_primary", False):
            self._record(
                "memory_write", action=action or "unknown", scope=scope,
                status="skipped",
                reason="no_core" if core is None else "not_primary",
                chars=len(str(content or "")), invalidated=0,
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
            )
            return
        source = {
            "type": "hermes_memory_tool",
            "trust": 0.9,
            "session": self._session_id,
            "tool": "memory",
            "scope": scope,
        }
        structured = {"hermes_target": str(target or "memory")}
        status = "ok"
        invalidated = 0
        try:
            if action in ("add", "replace"):
                if action == "replace":
                    previous = str((metadata or {}).get("previous_content") or "")
                    if previous:
                        old = core.find_by_content(previous, scope=scope)
                        if old is not None:
                            core.invalidate(
                                old["id"], reason="hermes-memory-replace",
                                by="hermes", cascade=False,
                            )
                            invalidated += 1
                        else:
                            logger.debug("ouroboros replace old content not found")
                core.write(
                    "semantic", str(content or ""), source=source,
                    scope=scope, structured=structured,
                )
            elif action == "remove":
                previous = str((metadata or {}).get("previous_content") or content or "")
                if previous:
                    old = core.find_by_content(previous, scope=scope)
                    if old is not None:
                        core.invalidate(
                            old["id"], reason="hermes-memory-remove",
                            by="hermes", cascade=False,
                        )
                        invalidated += 1
                    else:
                        logger.debug("ouroboros remove old content not found")
            else:
                status = "ignored"
        except Exception as exc:  # noqa: BLE001
            status = "error"
            logger.debug("ouroboros on_memory_write failed: %s", exc)
        self._record(
            "memory_write", action=action or "unknown", scope=scope,
            status=status, chars=len(str(content or "")), invalidated=invalidated,
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
        )

    def on_session_end(self, messages) -> None:
        core = getattr(self, "_core", None)
        if core is None or not getattr(self, "_primary", False):
            return
        try:
            core.consolidate(self._session_id or "default")
        except Exception as exc:  # noqa: BLE001
            logger.debug("ouroboros consolidate failed: %s", exc)

    def on_session_switch(self, new_session_id: str, *, parent_session_id: str = "",
                          reset: bool = False, rewound: bool = False, **kwargs) -> None:
        self._session_id = str(new_session_id or self._session_id or "")

    def on_pre_compress(self, messages) -> str:
        return ""

    def on_turn_start(self, turn_number: int, message: str, **kwargs) -> None:
        self._last_recall_count = None

    def queue_prefetch(self, query: str, *, session_id: str = "") -> None:
        # The synchronous prefetch already runs this turn; no next-turn speculative
        # recall until there is a measured benefit for a second query.
        return None

    def on_delegation(self, task: str, result: str, *,
                      child_session_id: str = "", **kwargs) -> None:
        core = getattr(self, "_core", None)
        if core is None or not getattr(self, "_primary", False):
            return
        text = f"委派任务：{str(task or '')[:500]}\n结果：{str(result or '')[:1000]}"
        try:
            core.write(
                "episodic", text,
                source={"type": "model", "trust": 0.8,
                        "session": child_session_id or self._session_id,
                        "tool": "hermes_delegation"},
                structured={"role": "delegation", "child_session_id": child_session_id},
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("ouroboros on_delegation failed: %s", exc)

    def backup_paths(self) -> list[str]:
        db = getattr(self, "_db_path", None)
        if db is None:
            return []
        paths = [str(db)]
        for suffix in ("-wal", "-shm"):
            candidate = Path(str(db) + suffix)
            if candidate.exists():
                paths.append(str(candidate))
        return paths

    def identity_signature(self) -> dict:
        db = getattr(self, "_db_path", None)
        return {"ouroboros": {"db_path": "" if db is None else str(db),
                              "schema_version": "0.1.0"}}

    def shutdown(self) -> None:
        core = getattr(self, "_core", None)
        if core is not None:
            try:
                core.close()
            except Exception as exc:  # noqa: BLE001
                logger.debug("ouroboros shutdown failed: %s", exc)
            self._core = None


def register(ctx) -> None:
    ctx.register_memory_provider(OuroborosMemoryProvider())
