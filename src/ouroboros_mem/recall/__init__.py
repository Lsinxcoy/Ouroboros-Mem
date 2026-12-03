"""可插拔召回策略包。"""
from .contracts import RecallRequest, RecallResult, RecallStrategy
from .registry import ALIASES, CANONICAL, canonical_mode, get_strategy, register

__all__ = [
    "RecallRequest", "RecallResult", "RecallStrategy",
    "ALIASES", "CANONICAL", "canonical_mode", "get_strategy", "register",
]

# 默认导入即注册全部 16 个策略；否则 MCP/直接调用会因未注册而 fail-open。
from . import (adaptive, beam, by_query, causal, confident, decay, diverse,
               evidence, four_network, generative, global_recall, goal_directed,
               hela, iterative, memory_v2, state_grounded)  # noqa: E402,F401
