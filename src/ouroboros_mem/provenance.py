"""Append-only SHA-256 provenance chain (P0-4).

This is an integrity ledger, not a replacement for the coarse `audit` table.
Every mutation gets a row whose hash commits to the previous row, so a later
edit/deletion inside the chain is detectable. Chain writes are opt-in via the
`provenance_chain` config slot; the default path is byte-for-byte unchanged.
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import hashlib
import json

GENESIS = "0" * 64


def _hash(prev: str, memory_id: str, op: str, content_hash: str | None,
          ts: float) -> str:
    payload = "|".join([str(prev), str(memory_id), str(op),
                        str(content_hash or ""), format(float(ts), ".6f")])
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class ProvenanceLedger:
    def __init__(self, store) -> None:
        self._store = store

    def append(self, memory_id: str, op: str, *, ts: float,
               content_hash: str | None = None, actor: str | None = None,
               detail: dict | None = None) -> dict:
        conn = self._store._conn
        row = conn.execute(
            "SELECT current_hash FROM provenance_chain ORDER BY seq DESC LIMIT 1"
        ).fetchone()
        prev = str(row[0]) if row is not None else GENESIS
        current = _hash(prev, memory_id, op, content_hash, ts)
        conn.execute(
            "INSERT INTO provenance_chain"
            " (ts, memory_id, op, actor, content_hash, prev_hash, current_hash, detail)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (float(ts), str(memory_id), str(op), actor, content_hash, prev, current,
             json.dumps(detail, ensure_ascii=False) if detail is not None else None))
        self._store._commit()
        return {"memory_id": str(memory_id), "op": str(op), "prev_hash": prev,
                "current_hash": current, "ts": float(ts)}

    def entries(self, *, memory_id: str | None = None, limit: int = 1000) -> list[dict]:
        sql = "SELECT * FROM provenance_chain"
        params: list = []
        if memory_id is not None:
            sql += " WHERE memory_id=?"
            params.append(str(memory_id))
        sql += " ORDER BY seq ASC"
        if limit is not None:
            sql += " LIMIT ?"
            params.append(int(limit))
        out = []
        for row in self._store._conn.execute(sql, params).fetchall():
            d = dict(row)
            try:
                d["detail"] = json.loads(d["detail"]) if d.get("detail") else None
            except (TypeError, ValueError) as _ex:
                logger.debug("provenance detail json decode failed, keeping raw: %r", _ex)
            out.append(d)
        return out

    def verify(self, *, memory_id: str | None = None) -> dict:
        rows = self.entries(memory_id=None, limit=None)
        prev = GENESIS
        last_seq = None
        for row in rows:
            if last_seq is not None and int(row["seq"]) != int(last_seq) + 1:
                return {"valid": False, "checked": len(rows),
                        "broken_at": int(row["seq"]), "reason": "seq-gap"}
            expected = _hash(prev, row["memory_id"], row["op"],
                             row.get("content_hash"), float(row["ts"]))
            if str(row["prev_hash"]) != prev:
                return {"valid": False, "checked": len(rows),
                        "broken_at": int(row["seq"]), "reason": "prev-mismatch"}
            if str(row["current_hash"]) != expected:
                return {"valid": False, "checked": len(rows),
                        "broken_at": int(row["seq"]), "reason": "hash-mismatch"}
            prev = str(row["current_hash"])
            last_seq = int(row["seq"])
        checked = len([r for r in rows if memory_id is None
                       or str(r["memory_id"]) == str(memory_id)])
        return {"valid": True, "checked": checked, "broken_at": None, "reason": None}
