"""模式注册表与legacy core别名。"""
from __future__ import annotations

from ..errors import InvalidPayload

STRATEGIES: dict[str, type] = {}
ALIASES = {
    "recall": "global",
    "recall_by_query": "by_query",
    "query_memory_v2": "memory_v2",
    "recall_with_hela": "hela",
    "recall_with_decay": "decay",
    "recall_adaptive": "adaptive",
    "recall_diverse": "diverse",
    "recall_causal": "causal",
    "recall_confident": "confident",
    "recall_beam": "beam",
    "recall_state_grounded": "state_grounded",
    "recall_generative": "generative",
    "recall_with_evidence": "evidence",
    "recall_goal_directed": "goal_directed",
    "recall_iterative": "iterative",
    "four_network": "four_network",
}
CANONICAL = frozenset({
    "global", "by_query", "memory_v2", "hela", "decay", "adaptive",
    "diverse", "causal", "confident", "beam", "state_grounded",
    "generative", "evidence", "goal_directed", "iterative", "four_network",
})


def register(cls) -> type:
    name = str(getattr(cls, "name", ""))
    if not name:
        raise ValueError("strategy class requires .name")
    STRATEGIES[name] = cls
    return cls


def canonical_mode(mode: str) -> str:
    key = str(mode or "").strip()
    key = ALIASES.get(key, key)
    if key not in CANONICAL:
        raise InvalidPayload(f"unknown recall mode: {mode}")
    return key


def get_strategy(mode: str):
    key = canonical_mode(mode)
    cls = STRATEGIES.get(key)
    if cls is None:
        raise InvalidPayload(f"recall mode not registered: {key}")
    return cls()
