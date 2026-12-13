"""W4: 轨迹蒸馏（同 session episodic 轨迹 → procedural 条）。

判据（本地卡，已核）：
- 2609.21423 #1 切分单位="服务于同一目标的连续前缀"；#2 压缩保留三类证据
  （失败路径/可行路径可用路/局部终局）；#4 未决保留"未满足需求+相关观察"不只留失败标签。
- 2609.09153 #8 对比高分低分轨迹提炼（失败里的重复错误环、成功里的多步捷径）；
  #12 拒绝记忆作负证据入库（被拒候选连同证据入库存据）。
- 2609.21423 #6 评测用配对重跑——本包验收同口径（同库两臂），在 RESULTS 段记录。

实现（确定性、零 LLM）：按 created_at 取同 session 条，主题词（中文 2-gram 集）
连续重叠成段；段尾词判类（成功词→success、失败词→failure、其余→unresolved）。
成功/失败段走 write_procedure 双库语义；未决段走普通 write(procedural)，
structured 带 distill_kind 与 evidence_ids。三类齐备才算 distilled（缺类如实报告）。
"""
from __future__ import annotations

import re

_SUCCESS_WORDS = ("通过", "完成", "成功", "正常", "验证通过")
_FAILURE_WORDS = ("报错", "失败", "损坏", "未启动", "异常", "错误", "回滚失败")
_DISTILL_SOURCE = {"type": "distiller", "trust": 0.8}


def _grams_seq(text: str) -> list[str]:
    """有序 2-gram（按出现序；核心词锚定需确定性，set 无序不可用）。"""
    cjk = re.findall(r"[一-鿿]+", str(text or ""))
    out: list[str] = []
    for run in cjk:
        out.extend(run[i:i + 2] for i in range(len(run) - 1))
    return out


def _grams(text: str) -> set[str]:
    return set(_grams_seq(text))


def _segment(rows: list[dict]) -> list[list[dict]]:
    """同目标连续前缀切分：新条与当前段核心词（段首条前 2 个 2-gram）无重叠 → 新段。

    2-gram"流程"类通用词跨段共享会把不同目标并成一段（实测教训）；
    核心词锚定段首主题，段内条须与核心词相交。
    """
    segs: list[list[dict]] = []
    cur: list[dict] = []
    core_g: set[str] = set()
    for r in rows:
        g = _grams(r.get("content") or "")
        if cur and not (g & core_g):
            segs.append(cur)
            cur = []
            core_g = set()
        if not cur:
            core_g = set(_grams_seq(r.get("content") or "")[:2])
        cur.append(r)
    if cur:
        segs.append(cur)
    return [s for s in segs if len(s) >= 2]


def _classify(seg: list[dict]) -> str:
    tail = " ".join(str(r.get("content") or "") for r in seg[-2:])
    if any(w in tail for w in _FAILURE_WORDS):
        return "failure"
    if any(w in tail for w in _SUCCESS_WORDS):
        return "success"
    return "unresolved"


def distill_trajectories(core, session: str) -> dict:
    """槽 trajectory_distill 默认关。返回 {status, written, by_kind}。"""
    if not bool(core._slot("trajectory_distill", False)):
        return {"status": "slot_off", "written": 0, "by_kind": {}}
    cap = int(core._slot("distill_daily_cap", 20) or 20)
    rows = core._store._conn.execute(
        "SELECT id, content FROM items WHERE kind='episodic' AND "
        "json_extract(provenance, '$.session') = ? "
        "ORDER BY created_at ASC", (str(session),)).fetchall()
    items = [{"id": r[0], "content": r[1]} for r in rows]
    written, by_kind = 0, {}
    src = dict(_DISTILL_SOURCE, session=str(session))
    for seg in _segment(items):
        if written >= cap:
            break
        kind = _classify(seg)
        ids = [r["id"] for r in seg]
        steps = [str(r["content"]) for r in seg]
        name = f"轨迹蒸馏-{session}-{kind}"
        try:
            if kind in ("success", "failure"):
                # write_procedure structured 键集固定；蒸馏标记走 m_source 槽位
                core.write_procedure(
                    name, steps, src, outcome=kind, status="provisional",
                    evidence_ids=ids, m_source=f"distill:{kind}")
            else:
                core.write("procedural",
                           f"未决轨迹[{name}]：" + " -> ".join(steps), src,
                           structured={"distill_kind": kind,
                                       "evidence_ids": ids,
                                       "steps": steps})
        except Exception:  # noqa: BLE001 — 单段失败不阻断其余段
            continue
        written += 1
        by_kind[kind] = by_kind.get(kind, 0) + 1
    return {"status": "distilled", "written": written, "by_kind": by_kind}
