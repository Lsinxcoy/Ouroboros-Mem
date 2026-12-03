"""session 级 working_state 持久化。"""
from __future__ import annotations

import json
import time


_DDL = """
CREATE TABLE IF NOT EXISTS working_state (
  session TEXT PRIMARY KEY,
  goal TEXT,
  step INTEGER NOT NULL DEFAULT 0,
  state TEXT NOT NULL DEFAULT '{}',
  updated_at REAL NOT NULL
)
"""


def _ensure(core) -> None:
    core._store._conn.executescript(_DDL)
    core._store._commit()


def update(core, session: str, *, goal: str | None = None, step: int | None = None,
           state: dict | None = None) -> dict:
    _ensure(core)
    old = get(core, session) or {}
    goal = old.get("goal") if goal is None else goal
    step = int(old.get("step") or 0) if step is None else int(step)
    state = dict(old.get("state") or {}) if state is None else dict(state)
    now = core._clock()
    core._store._conn.execute(
        "INSERT INTO working_state(session, goal, step, state, updated_at) "
        "VALUES (?,?,?,?,?) ON CONFLICT(session) DO UPDATE SET "
        "goal=excluded.goal, step=excluded.step, state=excluded.state, "
        "updated_at=excluded.updated_at",
        (str(session), goal, step, json.dumps(state, ensure_ascii=False), now))
    core._store._commit()
    return {"session": str(session), "goal": goal, "step": step,
            "state": state, "updated_at": now}


def get(core, session: str) -> dict | None:
    _ensure(core)
    row = core._store._conn.execute(
        "SELECT session, goal, step, state, updated_at FROM working_state "
        "WHERE session=?", (str(session),)).fetchone()
    if row is None:
        return None
    try:
        state = json.loads(row[3] or "{}")
    except Exception:
        state = {}
    return {"session": row[0], "goal": row[1], "step": int(row[2] or 0),
            "state": state, "updated_at": float(row[4] or 0.0)}
