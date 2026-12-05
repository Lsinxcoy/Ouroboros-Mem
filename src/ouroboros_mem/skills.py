"""E1-3: deterministic skill classification and procedure admission.

No LLM. Ambiguity resolves to ``factual`` (conservative): a wrong factual label
keeps a note retrievable, while a wrong procedural label puts a non-procedure
into the procedure prompt.
"""
from __future__ import annotations

PROCEDURAL_MARKERS = (
    "先", "然后", "接着", "步骤", "读取", "定位", "修改", "运行", "执行",
    "验证", "检查", "测试", "回滚", "diff", "test", "pytest", "run",
    "read", "edit", "write", "verify", "check",
)
CHAT_MARKERS = ("我认为", "你可以", "建议", "感觉", "或许", "聊天", "谢谢")
FACTUAL_MARKERS = ("等于", "公式", "定义", "是指", "=", "为", "表示")


def _hits(text: str, markers: tuple[str, ...]) -> int:
    low = str(text or "").lower()
    return sum(1 for m in markers if m.lower() in low)


def classify_skill_kind(content: str, structured: dict | None = None) -> str:
    st = dict(structured or {})
    steps = [s for s in (st.get("steps") or []) if str(s).strip()]
    if len(steps) >= 2:
        return "procedural"
    proc = _hits(content, PROCEDURAL_MARKERS)
    if proc >= 2:
        return "procedural"
    if _hits(content, CHAT_MARKERS) >= 2 and not steps:
        return "chat"
    return "factual"


def procedure_admission(structured: dict, *, min_steps: int = 3,
                        min_verification: int = 1,
                        min_failure_modes: int = 1) -> tuple[bool, list[str]]:
    st = dict(structured or {})
    steps = [s for s in (st.get("steps") or []) if str(s).strip()]
    missing: list[str] = []
    if len(steps) < int(min_steps):
        missing.append(f"steps<{int(min_steps)}")
    verification = st.get("verification")
    if not verification:
        missing.append("verification")
    failures = st.get("failure_modes") or st.get("pitfalls") or []
    if len([f for f in failures if str(f).strip()]) < int(min_failure_modes):
        missing.append("failure_modes")
    return (not missing, missing)
