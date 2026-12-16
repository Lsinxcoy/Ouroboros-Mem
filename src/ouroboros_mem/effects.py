"""Mechanism effect ledger (P0-5).

The mother-node's `mechanism_effects` table proved the value of per-mechanism
bookkeeping, but its `input_hash`/`output_hash` columns were never populated.
This ledger deliberately stores only fields that callers can fill, and keeps
``None`` as the honest value for "not measured".
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import json
import math
import time

STATUSES = (None, "recorded", "exception")


def _ts(value: float | None) -> float:
    return float(value) if value is not None else time.time()


class EffectLedger:
    def __init__(self, store, clock=None) -> None:
        self._store = store
        self._clock = clock or time.time

    def record(self, name: str, effect: float | None = None, *,
               pair_id: str | None = None, execution_mode: str = "regular",
               effect_status: str | None = None, outcome: float | None = None,
               detail: dict | None = None) -> dict:
        if not str(name or "").strip():
            raise ValueError("effect name is required")
        if effect is not None and not isinstance(effect, (int, float)):
            raise ValueError("effect must be a number or None")
        if outcome is not None and not isinstance(outcome, (int, float)):
            raise ValueError("outcome must be a number or None")
        if effect_status not in STATUSES:
            raise ValueError("effect_status must be recorded/exception/None")
        if effect_status is None and effect is not None:
            effect_status = "recorded"
        ts = float(self._clock())
        cur = self._store._conn.execute(
            "INSERT INTO mechanism_effects"
            " (ts, name, effect, pair_id, execution_mode, effect_status, outcome, detail)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (ts, str(name), None if effect is None else float(effect),
             None if pair_id is None else str(pair_id), str(execution_mode),
             effect_status, None if outcome is None else float(outcome),
             json.dumps(detail, ensure_ascii=False) if detail is not None else None))
        self._store._commit()
        return {"id": int(cur.lastrowid), "name": str(name),
                "effect": None if effect is None else float(effect),
                "pair_id": None if pair_id is None else str(pair_id),
                "execution_mode": str(execution_mode),
                "effect_status": effect_status}

    def entries(self, *, name: str | None = None, pair_id: str | None = None,
                limit: int = 1000) -> list[dict]:
        sql = "SELECT * FROM mechanism_effects"
        conds: list[str] = []
        params: list = []
        if name is not None:
            conds.append("name=?")
            params.append(str(name))
        if pair_id is not None:
            conds.append("pair_id=?")
            params.append(str(pair_id))
        if conds:
            sql += " WHERE " + " AND ".join(conds)
        sql += " ORDER BY id ASC"
        if limit is not None:
            sql += " LIMIT ?"
            params.append(int(limit))
        out = []
        for row in self._store._conn.execute(sql, params).fetchall():
            d = dict(row)
            try:
                d["detail"] = json.loads(d["detail"]) if d.get("detail") else None
            except (TypeError, ValueError) as _ex:
                logger.debug("effect detail json decode failed, keeping raw: %r", _ex)
            out.append(d)
        return out

    def summary(self, *, name: str | None = None) -> list[dict]:
        sql = ("SELECT name, execution_mode, COUNT(*) AS n,"
               " SUM(CASE WHEN effect IS NOT NULL THEN 1 ELSE 0 END) AS non_null,"
               " AVG(effect) AS mean_effect, MIN(effect) AS min_effect,"
               " MAX(effect) AS max_effect,"
               " SUM(CASE WHEN effect_status='exception' THEN 1 ELSE 0 END) AS exceptions"
               " FROM mechanism_effects")
        params: list = []
        if name is not None:
            sql += " WHERE name=?"
            params.append(str(name))
        sql += " GROUP BY name, execution_mode ORDER BY name, execution_mode"
        out = []
        for row in self._store._conn.execute(sql, params).fetchall():
            d = dict(row)
            mean = d.get("mean_effect")
            d["mean_effect"] = None if mean is None else float(mean)
            if isinstance(d["mean_effect"], float) and math.isnan(d["mean_effect"]):
                d["mean_effect"] = None
            out.append(d)
        return out
