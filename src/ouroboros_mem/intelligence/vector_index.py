"""E3-1: zero-dependency float32 brute-force vector index (<=20k items)."""
from __future__ import annotations

import heapq
import math
from array import array
from operator import mul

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
    dot = 0.0
    na = 0.0
    nb = 0.0
    for x, y in zip(a, b):
        dot += x * y
        na += x * x
        nb += y * y
    denom = math.sqrt(na) * math.sqrt(nb)
    return dot / denom if denom > 1e-12 else 0.0


class SqliteBruteForceIndex:
    def __init__(self, store, dim: int = 0, model_id: str = "") -> None:
        self._store = store
        self._dim = int(dim)
        self._model_id = str(model_id)
        # Repeated hybrid queries hit the same model; loading and unpacking every
        # float32 row per query dominated E6 latency. The cache is process-local;
        # any write through this index invalidates it.
        self._cache: dict[str, list[tuple[str, list[float], float]]] = {}

    @property
    def _conn(self):
        return self._store._conn

    def _load(self, model_id: str) -> list[tuple[str, list[float], float]]:
        rows = self._conn.execute(
            "SELECT item_id, vector FROM item_vectors WHERE model_id=?",
            (str(model_id),)).fetchall()
        out = []
        for row in rows:
            vec = _unpack(row["vector"])
            norm = math.sqrt(sum(v * v for v in vec))
            out.append((str(row["item_id"]), vec, norm))
        self._cache[str(model_id)] = out
        return out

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
        self._cache.pop(str(model_id), None)

    def remove(self, item_id: str) -> None:
        self._conn.execute("DELETE FROM item_vectors WHERE item_id=?", (str(item_id),))
        self._store._commit()
        self._cache.clear()

    def search(self, vector: list[float], *, k: int, model_id: str,
               allowed_item_ids=None) -> list[VectorHit]:
        qv = _unpack(_pack(vector, int(self._dim or len(vector))))
        qnorm = math.sqrt(sum(v * v for v in qv))
        rows = self._cache.get(str(model_id))
        if rows is None:
            rows = self._load(str(model_id))
        allowed = {str(x) for x in allowed_item_ids} if allowed_item_ids is not None else None
        limit = max(0, int(k))
        if limit == 0:
            return []
        # Bounded exact top-k. The heap key is the reverse of the public
        # ordering (score desc, item_id asc): Python's min-heap root must be
        # the worst retained hit, so compare (score, ReverseItemId).
        heap = []

        class _RevStr(str):
            __slots__ = ()

            def __lt__(self, other):
                return str(self) > str(other)

        for iid, vec, norm in rows:
            if allowed is not None and iid not in allowed:
                continue
            dot = sum(map(mul, qv, vec))
            denom = qnorm * norm
            score = round(dot / denom if denom > 1e-12 else 0.0, 6)
            entry = (score, _RevStr(iid), iid)
            if len(heap) < limit:
                heapq.heappush(heap, entry)
            elif entry[:2] > heap[0][:2]:
                heapq.heapreplace(heap, entry)
        ranked = sorted(heap, key=lambda e: (-e[0], e[2]))
        return [VectorHit(item_id=iid, score=score, model_id=str(model_id))
                for score, _rev, iid in ranked]

    def rebuild(self, rows) -> None:
        """rows = iterable of (item_id, vector, content_hash)."""
        for item_id, vector, content_hash in rows:
            self.upsert(str(item_id), list(vector), model_id=self._model_id or "rebuild",
                        content_hash=str(content_hash), ts=0.0)
