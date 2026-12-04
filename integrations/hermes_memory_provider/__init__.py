"""Hermes memory provider for Ouroboros Mem.

This module is intentionally import-light: the provider object is created by
``register(ctx)`` and binds its own ``MemoryCore`` during ``initialize()``.
"""
from __future__ import annotations

import importlib.util
import logging
import os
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
        return []

    def prefetch(self, query: str, *, session_id: str = "") -> str:
        core = getattr(self, "_core", None)
        q = str(query or "").strip()
        if core is None or not q:
            self._last_recall_count = None
            return ""
        try:
            from agent.memory_provider import is_trivial_prompt
            if is_trivial_prompt(q):
                self._last_recall_count = None
                return ""
        except Exception:
            pass
        try:
            result = core.recall(q, k=5, mode="by_query")
            hits = list(result.hits or [])
        except Exception as exc:  # noqa: BLE001 — fail-open is the provider contract
            logger.debug("ouroboros prefetch failed: %s", exc)
            self._last_recall_count = None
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
        return "\n".join(lines)

    def recall_status(self):
        count = getattr(self, "_last_recall_count", None)
        if count is None:
            return None
        from agent.memory_provider import RecallStatus
        return RecallStatus(provider_label="Ouroboros Mem", count=int(count), glyph="🧠")


def register(ctx) -> None:
    ctx.register_memory_provider(OuroborosMemoryProvider())
