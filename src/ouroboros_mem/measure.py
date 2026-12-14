"""Recall event ledger (E0-1/E0-2/E0-3).

Pure measurement: records what a recall delivered, then what was actually
attributed/used. It never changes ranking. Missing measurements stay ``NULL``;
they are never filled with zero.
"""
from __future__ import annotations

import hashlib
import json
import time
from contextlib import contextmanager
from contextvars import ContextVar

from .errors import InvalidPayload

_EVENTS_ON = ContextVar("ouroboros_recall_events", default=True)

# RECURSION 包（Dream-RSI 方向三）：计划执行期上下文——execute_plan 期间的
# record 行 parent_id 指向确定性计划 id；上下文外恒 None（不冒充 session 血缘）。
_PLAN_CTX: ContextVar[str | None] = ContextVar("ouroboros_current_plan", default=None)


def current_plan_id() -> str | None:
    return _PLAN_CTX.get()


@contextmanager
def plan_context(plan_id):
    """计划执行上下文：作用域内 record 的 parent_id = plan_id。"""
    token = _PLAN_CTX.set(str(plan_id) if plan_id else None)
    try:
        yield
    finally:
        _PLAN_CTX.reset(token)


def events_enabled() -> bool:
    return bool(_EVENTS_ON.get())


@contextmanager
def suppress_events():
    """Temporarily stop nested ``query`` calls from writing their own events.

    ``recall()`` uses this so one user-level recall produces exactly one event
    instead of one per internal strategy call.
    """
    token = _EVENTS_ON.set(False)
    try:
        yield
    finally:
        _EVENTS_ON.reset(token)


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


class RecallLedger:
    def __init__(self, store, clock=None) -> None:
        self._store = store
        self._clock = clock or time.time

    @property
    def _conn(self):
        return self._store._conn

    def record(self, *, recall_id: str, ts: float, query: str, mode: str,
               scope: str | None, k: int, n_hits: int,
               selected_ids: list[str], scores: list[float],
               used_ids: list[str] | None = None,
               zero_result: bool | None = None,
               budget_used: int | None = None,
               dropped: int = 0,
               skipped: bool = False,
               route_stats: dict | None = None,
               parent_id: str | None = None,
               policy_id: str | None = None) -> str:
        q = str(query or "")[:500]
        zr = bool(len(selected_ids) == 0 if zero_result is None else zero_result)
        # RECURSION 包：显式 parent 优先，缺省读计划执行上下文（无上下文为 None）
        _parent = parent_id if parent_id is not None else _PLAN_CTX.get()
        self._conn.execute(
            """INSERT INTO recall_events
               (recall_id, ts, query, query_hash, mode, scope, k, n_hits,
                selected_ids, scores, used_ids, zero_result, budget_used,
                dropped_for_budget, skipped, route_stats, parent_id, policy_id,
                created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (str(recall_id), float(ts), q,
             hashlib.sha256(q.encode("utf-8")).hexdigest()[:16],
             str(mode or "query"), scope, int(k), int(n_hits),
             _json(list(selected_ids)), _json([float(s) for s in scores]),
             None if used_ids is None else _json(list(used_ids)),
             1 if zr else 0, None if budget_used is None else int(budget_used),
             int(dropped), 1 if skipped else 0,
             _json(route_stats) if route_stats is not None else None,
             None if _parent is None else str(_parent),
             None if policy_id is None else str(policy_id),
             float(ts)),
        )
        self._store._commit()
        return str(recall_id)

    def attribute(self, recall_id: str, used_ids: list[str]) -> dict:
        """Mark a recall as used; only ``used_ids`` get an access increment.

        Idempotent: a second call for the same recall is a no-op. Unknown ids
        outside ``selected_ids`` are rejected rather than silently dropped.
        """
        row = self._conn.execute(
            "SELECT selected_ids, used_ids FROM recall_events WHERE recall_id=?",
            (str(recall_id),)).fetchone()
        if row is None:
            return {"ok": False, "reason": "unknown-recall", "recall_id": str(recall_id)}
        selected = set(json.loads(row["selected_ids"] or "[]"))
        used = [str(i) for i in (used_ids or [])]
        missing = [i for i in used if i not in selected]
        if missing:
            raise InvalidPayload(f"used ids not selected by {recall_id}: {missing}")
        if row["used_ids"] is not None:
            return {"ok": True, "already": True, "recall_id": str(recall_id),
                    "used": len(json.loads(row["used_ids"] or "[]"))}
        ts = self._clock()
        with self._store.transaction():
            self._conn.execute(
                "UPDATE recall_events SET used_ids=? WHERE recall_id=?",
                (_json(used), str(recall_id)))
            for iid in used:
                item = self._store.get(iid)
                if item is None:
                    continue
                self._store.touch(iid, ts, float(item.get("importance") or 0.5))
        return {"ok": True, "already": False, "recall_id": str(recall_id),
                "used": len(used)}

    def mark_effect(self, recall_id: str, effect: float | None,
                    status: str) -> dict:
        cur = self._conn.execute(
            "UPDATE recall_events SET later_effect=?, effect_status=? WHERE recall_id=?",
            (None if effect is None else float(effect), str(status), str(recall_id)))
        self._store._commit()
        return {"ok": bool(cur.rowcount), "recall_id": str(recall_id)}

    def _where(self, mode: str | None, since: float | None) -> tuple[str, list]:
        conds, params = [], []
        if mode:
            conds.append("mode = ?")
            params.append(str(mode))
        if since is not None:
            conds.append("ts >= ?")
            params.append(float(since))
        return (" WHERE " + " AND ".join(conds)) if conds else "", params

    def stats(self, *, mode: str | None = None, since: float | None = None) -> dict:
        where, params = self._where(mode, since)
        row = self._conn.execute(
            f"""SELECT COUNT(*) AS n,
                       COALESCE(SUM(CASE WHEN n_hits > 0 THEN 1 ELSE 0 END), 0) AS with_hits,
                       COALESCE(SUM(CASE WHEN zero_result = 1 THEN 1 ELSE 0 END), 0) AS n_zero,
                       COALESCE(SUM(CASE WHEN skipped = 1 THEN 1 ELSE 0 END), 0) AS n_skipped,
                       COALESCE(SUM(CASE WHEN used_ids IS NOT NULL THEN 1 ELSE 0 END), 0) AS attributed,
                       COALESCE(SUM(CASE WHEN used_ids IS NOT NULL AND used_ids != '[]'
                                         THEN 1 ELSE 0 END), 0) AS used_any,
                       COALESCE(SUM(json_array_length(selected_ids)), 0) AS n_selected,
                       COALESCE(AVG(k), 0) AS avg_k
                FROM recall_events{where}""", params).fetchone()
        n = int(row["n"] or 0)
        skipped = int(row["n_skipped"] or 0)
        effective = n - skipped
        unique = 0
        if n:
            unique = int(self._conn.execute(
                f"""SELECT COUNT(DISTINCT je.value)
                    FROM recall_events, json_each(recall_events.selected_ids) AS je
                    {where}""", params).fetchone()[0] or 0)
        by_mode = []
        for r in self._conn.execute(
                f"""SELECT mode, COUNT(*) AS n,
                           SUM(CASE WHEN n_hits > 0 THEN 1 ELSE 0 END) AS with_hits,
                           SUM(CASE WHEN zero_result = 1 THEN 1 ELSE 0 END) AS n_zero
                    FROM recall_events{where} GROUP BY mode ORDER BY mode""", params):
            m = int(r["n"] or 0)
            by_mode.append({"mode": r["mode"], "n": m,
                            "hit_rate": (int(r["with_hits"] or 0) / m) if m else None,
                            "n_zero": int(r["n_zero"] or 0)})
        attributed = int(row["attributed"] or 0)
        return {
            "n_retrievals": n,
            "n_effective": effective,
            "n_skipped": skipped,
            "n_with_hits": int(row["with_hits"] or 0),
            "n_zero": int(row["n_zero"] or 0),
            "hit_rate": (int(row["with_hits"] or 0) / effective) if effective else None,
            "zero_rate": (int(row["n_zero"] or 0) / effective) if effective else None,
            "n_selected": int(row["n_selected"] or 0),
            "n_unique_selected": unique,
            "attributed": attributed,
            "used_rate": (int(row["used_any"] or 0) / attributed) if attributed else None,
            "avg_k": float(row["avg_k"] or 0) if n else None,
            "by_mode": by_mode,
        }

    def entries(self, *, limit: int = 100, mode: str | None = None) -> list[dict]:
        where, params = self._where(mode, None)
        rows = self._conn.execute(
            f"SELECT * FROM recall_events{where} ORDER BY ts DESC, recall_id DESC LIMIT ?",
            params + [int(limit)]).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            for key in ("selected_ids", "scores", "used_ids", "route_stats"):
                if d.get(key) is not None:
                    d[key] = json.loads(d[key])
            out.append(d)
        return out
