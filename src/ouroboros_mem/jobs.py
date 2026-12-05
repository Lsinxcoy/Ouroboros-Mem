"""E2-4: host-driven, idempotent maintenance jobs."""
from __future__ import annotations

import json
import uuid


class JobQueue:
    def __init__(self, store, clock=None) -> None:
        self._store = store
        self._clock = clock or (lambda: __import__("time").time())

    @property
    def _conn(self):
        return self._store._conn

    def enqueue(self, kind: str, payload: dict | None = None, *,
                idempotency_key: str | None = None,
                priority: int = 100,
                run_at: float | None = None,
                max_attempts: int = 3) -> dict:
        now = self._clock()
        key = str(idempotency_key or f"{kind}:{uuid.uuid4().hex[:10]}")
        existing = self._conn.execute(
            "SELECT * FROM jobs WHERE kind=? AND idempotency_key=?",
            (str(kind), key)).fetchone()
        if existing is not None:
            return {"id": existing["id"], "status": existing["status"],
                    "deduplicated": True}
        job_id = f"J-{int(now)}-{uuid.uuid4().hex[:8]}"
        self._conn.execute(
            """INSERT INTO jobs(id,kind,payload,status,priority,run_at,attempts,
               max_attempts,lease_until,idempotency_key,created_at,updated_at)
               VALUES(?,?,?,?,?,?,0,?,NULL,?,?,?)""",
            (job_id, str(kind), json.dumps(payload or {}, ensure_ascii=False),
             "pending", int(priority), float(run_at if run_at is not None else now),
             int(max_attempts), key, now, now))
        self._store._commit()
        return {"id": job_id, "status": "pending", "deduplicated": False}

    def claim(self, *, lease_seconds: float = 60) -> dict | None:
        now = self._clock()
        row = self._conn.execute(
            """SELECT * FROM jobs
               WHERE status='pending' AND run_at <= ?
               ORDER BY priority ASC, run_at ASC, created_at ASC LIMIT 1""",
            (now,)).fetchone()
        if row is None:
            return None
        cur = self._conn.execute(
            """UPDATE jobs SET status='running', attempts=attempts+1,
               lease_until=?, updated_at=?
               WHERE id=? AND status='pending'""",
            (now + float(lease_seconds), now, row["id"]))
        self._store._commit()
        if not cur.rowcount:
            return None
        job = dict(row)
        job["attempts"] = int(job.get("attempts") or 0) + 1
        job["payload"] = json.loads(job.get("payload") or "{}")
        return job

    def finish(self, job_id: str, result: dict | None = None) -> dict:
        now = self._clock()
        self._conn.execute(
            "UPDATE jobs SET status='done', lease_until=NULL, updated_at=?, "
            "last_error=? WHERE id=?",
            (now, json.dumps(result or {}, ensure_ascii=False), str(job_id)))
        self._store._commit()
        return {"ok": True, "id": str(job_id), "status": "done"}

    def fail(self, job_id: str, error: str) -> dict:
        now = self._clock()
        row = self._conn.execute("SELECT * FROM jobs WHERE id=?",
                                 (str(job_id),)).fetchone()
        if row is None:
            return {"ok": False, "reason": "unknown-job"}
        attempts = int(row["attempts"] or 0)
        if attempts >= int(row["max_attempts"] or 3):
            status, run_at = "failed", now
        else:
            status = "pending"
            run_at = now + min(3600.0, (2 ** attempts) * 30.0)
        self._conn.execute(
            "UPDATE jobs SET status=?, run_at=?, lease_until=NULL, "
            "last_error=?, updated_at=? WHERE id=?",
            (status, run_at, str(error)[:500], now, str(job_id)))
        self._store._commit()
        return {"ok": True, "id": str(job_id), "status": status,
                "attempts": attempts}

    def list(self, *, status: str | None = None, limit: int = 100) -> list[dict]:
        if status:
            rows = self._conn.execute(
                "SELECT * FROM jobs WHERE status=? ORDER BY created_at DESC LIMIT ?",
                (str(status), int(limit))).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?",
                (int(limit),)).fetchall()
        return [dict(r) for r in rows]

    def stats(self) -> dict:
        rows = self._conn.execute(
            "SELECT status, COUNT(*) n FROM jobs GROUP BY status").fetchall()
        return {r["status"]: int(r["n"]) for r in rows} or {}
