"""边界样本的 LLM 打标队列（P2 §M1b）。

**为什么要有它**：`set_importance_llm()` 建好了，但**没有任何地方调用** —— 又一个
「接线好了但没电流」。P2 说得很清楚：

> LLM 复核（异步，只对边界样本）
> - 队列消费 `importance ∈ [0.30, 0.70]` 的条目
> - LLM 分写入 `importance_llm` 字段，**不覆盖** `importance`
> - 最终检索权重用 `max(rule, llm * 0.9)`；衰减用 `importance`
>
> 理由：写入路径不能有 LLM 调用（延迟 + 不可复现）；边界样本才值得花 LLM 预算。

**边界在哪**：`[0.30, 0.70]` 之外的分是"显然不重要"或"显然重要"，LLM 复核改变不了
排序；只有中间带才值得花预算。所以队列**只收**这一段。

**这里不调模型**：`core_memory` 保持纯确定性。打分者从外部注入
（脚本 / 人工 / 未来的 LLM 通道），队列只负责"谁还没打标"。

依据 `2606.27009`：「the cascade is implemented **once as a pure function** and
reused by (i) the live loop, (ii) the post-hoc reason derivation, and (iii) the
offline policy replay, **so they cannot disagree**」—— 边界判定只能有一处，
否则队列和检索会对"什么算边界"给出不同答案。
"""
from __future__ import annotations

import time

# P2 §M1b 的边界带。**这两个数是 P2 定的，不是我拍的**。
BOUNDARY_LO = 0.30  # P8: E-19
BOUNDARY_HI = 0.70  # P8: E-19

DDL = """
CREATE TABLE IF NOT EXISTS importance_queue (
    item_id     TEXT PRIMARY KEY,
    importance  REAL NOT NULL,
    enqueued_at REAL NOT NULL,
    labeled     INTEGER NOT NULL DEFAULT 0,
    labeled_at  REAL
);
"""


def is_boundary(importance: float) -> bool:
    """这条是否需要 LLM 复核 —— **唯一判定处**（`2606.27009`）。

    下界是**开区间**：`0.30` 就是 `importance_rule` 的裸基线，代表"没有拿到任何
    加分信号"。那是**显然不重要**，不是"边界" —— 复核它只会把队列变成全量队列，
    P2 §M1b「边界样本才值得花 LLM 预算」就不成立了。
    """
    return BOUNDARY_LO < float(importance) <= BOUNDARY_HI


class ImportanceQueue:
    """待打标队列。只存状态，不做打分。"""

    def __init__(self, conn, *, clock=None) -> None:
        self._conn = conn
        self._clock = clock or time.time
        self._conn.executescript(DDL)
        self._conn.commit()

    def enqueue(self, item_id: str, importance: float) -> bool:
        """入队。

        **不再做 `is_boundary` 过滤** —— 边界禁不起复核的判据换了：现在由
        `MemoryCore._enqueue_rank_critical` 按**排序边际**决定（`2210.03822`
        「classical margin sampling matches or outperforms all others」、
        「hyper-parameter-free margin may often be all they need」）。
        绝对分数带（`is_boundary`）保留给 P2 §M1b 的兼容判定，但**不再是入队条件**。
        """
        self._conn.execute(
            "INSERT OR IGNORE INTO importance_queue(item_id, importance, enqueued_at) "
            "VALUES (?,?,?)", (str(item_id), float(importance), self._clock()))
        self._conn.commit()
        return True

    def pending(self, limit: int = 20) -> list[dict]:
        """还没打标的条目，按入队时间排（先来先处理）。"""
        rows = self._conn.execute(
            "SELECT item_id, importance, enqueued_at FROM importance_queue "
            "WHERE labeled=0 ORDER BY enqueued_at LIMIT ?", (int(limit),)).fetchall()
        return [{"item_id": r[0], "importance": r[1], "enqueued_at": r[2]} for r in rows]

    def mark_labeled(self, item_id: str) -> bool:
        """标记已打标（分本身由 `MemoryCore.set_importance_llm` 写入，两者分开记账）。"""
        cur = self._conn.execute(
            "UPDATE importance_queue SET labeled=1, labeled_at=? WHERE item_id=?",
            (self._clock(), str(item_id)))
        self._conn.commit()
        return cur.rowcount > 0

    def stats(self) -> dict:
        total = self._conn.execute("SELECT COUNT(*) FROM importance_queue").fetchone()[0]
        labeled = self._conn.execute(
            "SELECT COUNT(*) FROM importance_queue WHERE labeled=1").fetchone()[0]
        return {"queued": int(total), "labeled": int(labeled),
                "pending": int(total - labeled),
                "boundary": [BOUNDARY_LO, BOUNDARY_HI]}
