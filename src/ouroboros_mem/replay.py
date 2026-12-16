"""DREAMING 包：离线回放评测面（Dream-RSI 方向二，history-as-simulator 的读侧）。

判据（本地卡，已核）：论文 2609.14858——历史树作回放模拟器、dreaming 选策略再部署；
数字口径为发现调用数非墙钟，同质世界回放收益极小（+0.02% 复现值）。
本实现落点：只读 recall_events 台账，按 mode/policy 双维聚合：
- reward：effect_status=='helpful' 占比（effect 缺失行权重 0、不入分母，labeled 单独报告）；
- used_ratio：|used_ids ∩ selected_ids| / k 的均值（已归因行才计，稠密代理）；
- 双信号并列，禁止合一叙事；样本 <20 标 thin，不参与最优判定；
- route_stats 解析失败行计 unparsed 显式披露，不静默丢。
槽 ``replay_sweep_enabled`` 默认关：关时直接 slot_off、零写入。
"""
from __future__ import annotations

import json

_THIN_N = 20


def _reward_used(row) -> tuple[float | None, float | None]:
    """单行 → (reward, used_ratio)；无标签/未归因返回 None。"""
    reward = 1.0 if row.get("effect_status") == "helpful" else (
        0.0 if row.get("effect_status") else None)
    used_raw = row.get("used_ids")
    if used_raw is None:
        return reward, None
    try:
        used = json.loads(used_raw or "[]")
        sel = json.loads(row.get("selected_ids") or "[]")
    except (ValueError, TypeError):
        return reward, None
    k = int(row.get("k") or 0)
    if k <= 0:
        return reward, None
    inter = len({str(x) for x in used} & {str(x) for x in sel})
    return reward, inter / k


def policy_sweep(core, *, since: float | None = None, limit: int = 5000) -> dict:
    """槽 ``replay_sweep_enabled`` 默认关。读台账聚合，不写任何行。"""
    if not bool(core._slot("replay_sweep_enabled", False)):
        return {"status": "slot_off", "by_mode": {}, "top_mode": None,
                "unparsed": 0, "n_rows": 0}

    where, params = "", []
    if since is not None:
        where, params = " WHERE ts >= ?", [float(since)]
    rows = core._store._conn.execute(
        f"""SELECT mode, policy_id, k, selected_ids, used_ids, effect_status,
                   route_stats FROM recall_events{where}
            ORDER BY ts DESC LIMIT ?""",
        (*params, int(limit))).fetchall()
    rows = [dict(r) for r in rows]

    unparsed = 0
    for r in rows:
        raw = r.get("route_stats")
        if raw:
            try:
                json.loads(raw)
            except (ValueError, TypeError):
                unparsed += 1

    def _agg(key_fn):
        groups: dict[str, dict] = {}
        for r in rows:
            key = key_fn(r)
            g = groups.setdefault(key, {"n": 0, "labeled": 0, "r_sum": 0.0,
                                         "u_n": 0, "u_sum": 0.0})
            g["n"] += 1
            rw, ur = _reward_used(r)
            if rw is not None:
                g["labeled"] += 1
                g["r_sum"] += rw
            if ur is not None:
                g["u_n"] += 1
                g["u_sum"] += ur
        out = {}
        for key, g in sorted(groups.items()):
            out[key] = {
                "n": g["n"],
                "labeled": g["labeled"],
                "reward_mean": (g["r_sum"] / g["labeled"]) if g["labeled"] else None,
                "used_ratio_mean": (g["u_sum"] / g["u_n"]) if g["u_n"] else None,
                "thin": g["n"] < _THIN_N,
            }
        return out

    by_mode = _agg(lambda r: str(r.get("mode") or "?"))
    by_policy = _agg(lambda r: str(r.get("policy_id") or "?"))

    eligible = {m: v for m, v in by_mode.items()
                if not v["thin"] and v["reward_mean"] is not None}
    top_mode = (max(eligible, key=lambda m: eligible[m]["reward_mean"])
                if eligible else None)

    return {
        "status": "ok",
        "n_rows": len(rows),
        # unlabeled 并排报告（P1-1，2026-12-16）：NULL 存量不可回填是设计口径，
        # 分母须诚实——labeled 商之外报总量。
        "unlabeled": sum(1 for r in rows if not r.get("effect_status")),
        "unparsed": unparsed,
        "by_mode": by_mode,
        "by_policy": by_policy,
        "top_mode": top_mode,
    }
