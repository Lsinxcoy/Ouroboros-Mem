"""六个记忆原语（T85）。  # paper:2601.01885 §3 Table 1

论文把记忆管理拆成 2×3 的最小完备操作集：

    LTM：ADD（增）  UPDATE（改）  DELETE（删）
    STM：RETRIEVE（取）SUMMARY（压）FILTER（滤）

本仓已有 write/query/consolidate/invalidate/forget，本模块只是把它们**按论文的六个名字**
收敛成一个门面 —— 不新增第二套存储逻辑，避免"两个入口写同一张表"。
"""
from __future__ import annotations


class MemoryTools:
    def __init__(self, core) -> None:
        self.core = core

    # ---- LTM ----
    def ADD(self, content: str, source: dict, *, kind: str = "semantic",
            importance: float | None = None, structured: dict | None = None,
            slot: str | None = None, scope: str | None = None,
            support: int | None = None) -> dict:
        return self.core.write(kind, content, source, importance=importance,
                               structured=structured, slot=slot, scope=scope,
                               support=support)

    def UPDATE(self, old_id: str, content: str, source: dict, *,
               kind: str = "semantic", reason: str = "update") -> dict:
        """改 = 旧条失效（关区间）+ 新条写入；**历史仍可查**，不是覆盖。"""
        self.core.invalidate(old_id, reason=reason, by=str(source.get("ref") or "update"))
        return self.core.write(kind, content, source)

    def DELETE(self, item_id: str, *, reason: str = "delete", by: str = "tool") -> dict:
        """删 = 显式失效（不删正文）。物理清除只走 `forget(policy="purge")`。"""
        return self.core.invalidate(item_id, reason=reason, by=by)

    # ---- STM ----
    def RETRIEVE(self, q: str, k: int = 8, *, filters: dict | None = None,
                 as_of: float | None = None, expand: int = 0,
                 safe: bool = True, scope: str | None = None) -> list[dict]:
        """默认 `safe=True`：原语层是自动上下文路径，不能默认把污点带进去。"""
        return self.core.query(q, k=k, filters=filters, as_of=as_of, expand=expand,
                               safe=safe, scope=scope)

    def SUMMARY(self, episode_id: str | None = None, *,
                window: int = 20, overlap: int = 4) -> dict:
        return self.core.consolidate(episode_id, window=window, overlap=overlap)

    def FILTER(self, messages: list[dict], criterion: str | None,
               *, threshold: float = 0.5) -> dict:
        """滤掉与 criterion 相似度 **超过** threshold 的上下文消息（抑制干扰项）。

        与 RETRIEVE 的分工：RETRIEVE 决定"进什么"，FILTER 决定"已进来的去掉哪些"。
        """
        from .retrieval import relevance
        kept, dropped = [], []
        for m in messages or []:
            text = str((m or {}).get("content") or m or "")
            sim = relevance(criterion or "", text) if criterion else 0.0
            (dropped if sim > float(threshold) else kept).append(
                {"message": m, "similarity": round(sim, 4)})
        return {"kept": [x["message"] for x in kept], "dropped": dropped,
                "threshold": float(threshold)}
