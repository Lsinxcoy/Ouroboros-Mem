"""Hermes memory provider for Ouroboros Mem.

This module is intentionally import-light: the provider object is created by
``register(ctx)`` and binds its own ``MemoryCore`` during ``initialize()``.
"""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path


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
        self._last_recall_count = 0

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


def register(ctx) -> None:
    ctx.register_memory_provider(OuroborosMemoryProvider())
