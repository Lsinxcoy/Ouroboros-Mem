"""Hermes memory provider for Ouroboros Mem.

This module is intentionally import-light: the provider object is created by
``register(ctx)`` and binds its own ``MemoryCore`` during ``initialize()``.
"""
from __future__ import annotations

import importlib.util


class OuroborosMemoryProvider:
    """Hermes MemoryProvider implementation for Ouroboros Mem."""

    @property
    def name(self) -> str:
        return "ouroboros-mem"

    def is_available(self) -> bool:
        return importlib.util.find_spec("ouroboros_mem") is not None

    def initialize(self, session_id: str, **kwargs) -> None:
        self._session_id = session_id

    def get_tool_schemas(self):
        return []


def register(ctx) -> None:
    ctx.register_memory_provider(OuroborosMemoryProvider())
