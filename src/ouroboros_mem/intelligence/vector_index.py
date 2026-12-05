"""E3-1: zero-dependency float32 brute-force vector index (<=20k items)."""
from __future__ import annotations

import math
from array import array

from .contracts import VectorHit


def _pack(vector: list[float], dim: int) -> bytes:
    if len(vector) != int(dim):
        raise ValueError(f"dim mismatch: {len(vector)} != {dim}")
    vals = [float(v) for v in vector]
    if not all(math.isfinite(v) for v in vals):
        raise ValueError("vector contains NaN/Inf")
    norm = math.sqrt(sum(v * v for v in vals))
    if norm <= 1e-12:
        raise ValueError("zero vector")
    return array("f", vals).tobytes()


def _unpack(blob: bytes) -> list[float]:
    arr = array("f")
    arr.frombytes(blob)
    return list(arr)


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a)) or 1.0
    nb = math.sqrt(sum(y * y for y in b)) or 1.0
    return dot / (na * nb)


class SqliteBruteForceIndex:
    def __init__(self, store, dim: int = 0, model_id: str = "") -> None:
        self._store = store
        self._dim = int(dim)
        self._model_id = str(model_id)

    @property
    def _conn(self):
        return self._store._conn

    def upsert(self, item_id: str, vector: list[float], *,
               model_id: str, content_hash: str, ts: float) -> None:
        dim = int(self._dim or len(vector))
        blob = _pack(vector, dim)
        self._conn.execute(
            """INSERT INTO item_vectors(item_id,model_id,dim,vector,content_hash,created_at)
               VALUES(?,?,?,?,?,?)
               ON CONFLICT(item_id,model_id) DO UPDATE SET
               dim=excluded.dim, vector=excluded.vector,
               content_hash=excluded.content_hash, created_at=excluded.created_at""",
            (str(item_id), str(model_id), dim, blob, str(content_hash), float(ts)))
        self._store._commit()

    def remove(self, item_id: str) -> None:
        self._conn.execute("DELETE FROM item_vectors WHERE item_id=?", (str(item_id),))
        self._store._commit()

    def search(self, vector: list[float], *, k: int, model_id: str,
               allowed_item_ids=None) -> list[VectorHit]:
        qv = _unpack(_pack(vector, int(self._dim or len(vector))))
        rows = self._conn.execute(
            "SELECT item_id, vector FROM item_vectors WHERE model_id=?",
            (str(model_id),)).fetchall()
        allowed = {str(x) for x in allowed_item_ids} if allowed_item_ids is not None else None
        hits = []
        for row in rows:
            iid = str(row["item_id"])
            if allowed is not None and iid not in allowed:
                continue
            score = _cosine(qv, _unpack(row["vector"]))
            hits.append(VectorHit(item_id=iid, score=round(score, 6),
                                  model_id=str(model_id)))
        hits.sort(key=lambda h: (-h.score, h.item_id))
        return hits[:int(k)]

    def rebuild(self, rows) -> None:
        """rows = iterable of (item_id, vector, content_hash)."""
        for item_id, vector, content_hash in rows:
            self.upsert(str(item_id), list(vector), model_id=self._model_id or "rebuild",
                        content_hash=str(content_hash), ts=0.0)
