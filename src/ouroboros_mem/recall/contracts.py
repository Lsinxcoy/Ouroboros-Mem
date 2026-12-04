"""召回策略协议与结果对象。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, TYPE_CHECKING

if TYPE_CHECKING:
    from ..api import MemoryCore


@dataclass(frozen=True)
class RecallRequest:
    q: str = ""
    k: int = 8
    mode: str = "global"
    filters: dict | None = None
    as_of: float | None = None
    safe: bool = True
    levels: tuple[str, ...] | None = None
    unit: str = "item"
    track: bool = False
    goal: str | None = None
    session: str | None = None
    scope: str | None = None
    working_state: dict | None = None
    budget: int = 32
    extras: dict = field(default_factory=dict)


@dataclass
class RecallResult:
    hits: list[dict] = field(default_factory=list)
    meta: dict = field(default_factory=dict)
    text: str | None = None


class RecallStrategy(Protocol):
    name: str
    def run(self, core: "MemoryCore", req: RecallRequest) -> RecallResult: ...
