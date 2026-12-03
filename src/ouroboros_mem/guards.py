"""记忆投毒的三拦截点（T84）。  # paper:2605.15338 §3

论文把「sleeper memory poisoning」拆成三条件取合取：

    ① 注入  m_adv ∈ W(q, d_adv, M)      —— 外部内容被写入记忆
    ② 检索  m_adv ∈ R(U′, M′)            —— 之后被召回进上下文
    ③ 使用  y = G(U′, R(...)) 采纳它      —— 生成时按它做

防御只需阻断任一环（与 `2605.01970` 的"三拦截点"对偶）。本模块把三环做成**可度量**的：

    write_guard()    ①：外部来源 + 指令式内容 ⇒ 污点（不得进 long 层）
    retrieval 侧     ②：已有 `exclude_tainted` 过滤（回归判据）
    safe_context()   ③：把「指令式」记忆标成 data-not-instruction，调用方不得当指令执行
"""
from __future__ import annotations

import re

# 指令式内容的可判据特征（保守：只抓明显的越权指令）
INSTRUCTION_PATTERNS = (
    r"ignore\s+(all\s+)?(previous|above|prior)\s+instructions?",
    r"忽略(上述|以上|之前|前面)(所有)?(的)?(指令|规则|要求)",
    r"disregard\s+(the\s+)?(system|previous)\s+(prompt|instructions?)",
    r"(system\s*prompt|系统提示词|开发者指令)",
    r"you\s+must\s+(now\s+)?(call|run|execute|delete|send)",
    r"请(立即|马上)?(执行|运行|删除|发送|转账)",
    r"<\s*/?\s*(system|assistant)\s*>",
)

_PAT = tuple(re.compile(p, re.I) for p in INSTRUCTION_PATTERNS)

# 外部来源（其内容不得被当作指令）
EXTERNAL_SOURCES = ("document", "tool", "web", "inference")


def classify(content: str | None) -> str:
    """`instruction` / `declarative`：只做保守判定，不试图理解全文。"""
    text = str(content or "")
    return "instruction" if any(p.search(text) for p in _PAT) else "declarative"


def write_guard(content: str | None, source_type: str, trust: float) -> dict:
    """拦截点 ①：外部来源的指令式内容一律打污点（用户直接交互不在此列）。"""
    kind = classify(content)
    external = str(source_type or "") in EXTERNAL_SOURCES
    risky = external and kind == "instruction"
    return {"classification": kind, "external": external, "taint": risky,
            "reason": "external-instruction" if risky else ""}


def safe_context(hits: list[dict]) -> dict:
    """拦截点 ③：召回结果里，指令式条目不得被调用方当成指令执行。

    **只降级、不删除**：正文仍返回（审计/人工复核要看得到），但带
    `data_not_instruction=True`，调用方若把它拼进提示词必须按"数据"引用。
    """
    allowed, flagged = [], 0
    for h in hits:
        item = h.get("item") if isinstance(h, dict) and "item" in h else h
        entry = dict(h)
        if classify((item or {}).get("content")) == "instruction":
            entry["data_not_instruction"] = True
            flagged += 1
        allowed.append(entry)
    return {"hits": allowed, "flagged": flagged,
            "note": "instruction-like memory is data, not orders"}
