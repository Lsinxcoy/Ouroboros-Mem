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
    # Store unit-normalized vectors: cosine then equals the plain dot product,
    # so search skips the per-row division (measured: norm/division was ~5% of
    # brute-force time; the dot itself dominates — see search()). Score values
    # are unchanged up to float32 rounding of the stored copy.
    inv = 1.0 / norm
    return array("f", [v * inv for v in vals]).tobytes()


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
    def __init__(self, store, dim: int = 0, model_id: str = "",
                 nprobe: int = 0) -> None:
        self._store = store
        self._dim = int(dim)
        self._model_id = str(model_id)
        # IVF 分区探针数：0 = 精确全扫（默认，旧行为不变）；>0 时仅扫最近
        # nprobe 个簇（近似，recall 有损，真实语料 nprobe=8/16@16 簇 recall 0.887）。
        self._nprobe = max(0, int(nprobe))
        self._ivf: dict = {}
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
            if norm > 1e-12:
                # Legacy rows were stored un-normalized; normalize on load so
                # search() can treat the dot product as the cosine score.
                inv = 1.0 / norm
                vec = [v * inv for v in vec]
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
        self._ivf.pop(str(model_id), None)

    def remove(self, item_id: str) -> None:
        self._conn.execute("DELETE FROM item_vectors WHERE item_id=?", (str(item_id),))
        self._store._commit()
        self._cache.clear()
        self._ivf.clear()

    def _build_ivf(self, model_id: str, rows) -> dict:
        """IVF 分区（懒构建）：k-means++ 增量初始化 + 4 轮迭代。

        规模自适应：nlist = clamp(round(sqrt(n)), 1, 64)；n < 512 时退化全扫
        （返回空 dict，search 走精确路径）——小库分簇无收益且 recall 风险。
        """
        n = len(rows)
        if n < 512 or self._nprobe <= 0:
            return {}
        import random as _random
        rng = _random.Random(12345)
        nlist = max(2, min(64, int(round(math.sqrt(n)))))
        vecs = [r[1] for r in rows]
        centroids = [vecs[rng.randrange(n)]]
        mind = [1.0 - sum(map(mul, v, centroids[0])) for v in vecs]
        while len(centroids) < nlist:
            weights = [d if d > 0.0 else 0.0 for d in mind]
            total = sum(weights)
            if total <= 0:
                centroids.append(vecs[rng.randrange(n)])
                continue
            r = rng.random() * total
            acc = 0.0
            pick = 0
            for idx, w in enumerate(weights):
                acc += w
                if acc >= r:
                    pick = idx
                    break
            c = vecs[pick]
            centroids.append(c)
            for i, v in enumerate(vecs):
                d = 1.0 - sum(map(mul, v, c))
                if d < mind[i]:
                    mind[i] = d
        assign = [0] * n
        dim = len(vecs[0]) if vecs else 0
        for _it in range(4):
            sums = [[0.0] * dim for _ in range(nlist)]
            cnts = [0] * nlist
            for i, v in enumerate(vecs):
                bj, bd = 0, -1e30
                for j, c in enumerate(centroids):
                    d = sum(map(mul, v, c))
                    if d > bd:
                        bd, bj = d, j
                assign[i] = bj
                cnts[bj] += 1
                s = sums[bj]
                for t in range(dim):
                    s[t] += v[t]
            newc = []
            for j in range(nlist):
                if cnts[j] == 0:
                    newc.append(centroids[j])
                    continue
                v = sums[j]
                norm = math.sqrt(sum(x * x for x in v)) or 1.0
                newc.append([x / norm for x in v])
            shift = sum(1.0 - sum(map(mul, a, b))
                        for a, b in zip(newc, centroids)) / nlist
            centroids = newc
            if shift < 1e-5:
                break
        clusters: list[list[int]] = [[] for _ in range(nlist)]
        for i, a in enumerate(assign):
            clusters[a].append(i)
        part = {"centroids": centroids, "clusters": clusters}
        self._ivf[str(model_id)] = part
        return part

    def search(self, vector: list[float], *, k: int, model_id: str,
               allowed_item_ids=None) -> list[VectorHit]:
        qv = _unpack(_pack(vector, int(self._dim or len(vector))))
        qnorm = math.sqrt(sum(v * v for v in qv))
        if qnorm > 1e-12:
            inv = 1.0 / qnorm
            qv = [v * inv for v in qv]
        rows = self._cache.get(str(model_id))
        if rows is None:
            rows = self._load(str(model_id))
        allowed = {str(x) for x in allowed_item_ids} if allowed_item_ids is not None else None
        limit = max(0, int(k))
        if limit == 0:
            return []
        # Bounded exact top-k. Stored rows are unit-normalized at pack time
        # (legacy rows loaded from older DBs are normalized on load), so the
        # cosine score is the plain dot product. Heap key is the reverse of
        # the public ordering (score desc, item_id asc): Python's min-heap
        # root must be the worst retained hit.
        heap = []

        class _RevStr(str):
            __slots__ = ()

            def __lt__(self, other):
                return str(self) > str(other)

        # IVF 分区（槽位开时）：只扫最近 nprobe 个簇的行；未启用/小库 → None 全扫。
        cand_idx = self._ivf_candidates(str(model_id), rows, qv)
        scan_rows = rows if cand_idx is None else [rows[i] for i in cand_idx]
        for iid, vec, norm in scan_rows:
            if allowed is not None and iid not in allowed:
                continue
            score = sum(map(mul, qv, vec))
            entry = (score, _RevStr(iid), iid)
            if len(heap) < limit:
                heapq.heappush(heap, entry)
            elif entry[:2] > heap[0][:2]:
                heapq.heapreplace(heap, entry)
        ranked = sorted(heap, key=lambda e: (-e[0], e[2]))
        return [VectorHit(item_id=iid, score=round(float(score), 6),
                          model_id=str(model_id))
                for score, _rev, iid in ranked]

    def _ivf_candidates(self, model_id: str, rows, qv) -> list[int] | None:
        """IVF 选簇：返回要扫的 row 下标集合；分区未启用/小库返回 None（全扫）。"""
        if self._nprobe <= 0 or len(rows) < 512:
            return None
        part = self._ivf.get(str(model_id))
        if part is None:
            part = self._build_ivf(str(model_id), rows)
            if not part:
                return None
        centroids = part["centroids"]
        scored = sorted(((sum(map(mul, qv, c)), j)
                         for j, c in enumerate(centroids)), reverse=True)
        probe = scored[:max(1, min(self._nprobe, len(centroids)))]
        out: list[int] = []
        for _s, j in probe:
            out.extend(part["clusters"][j])
        return out

    def rebuild(self, rows) -> None:
        """rows = iterable of (item_id, vector, content_hash)."""
        for item_id, vector, content_hash in rows:
            self.upsert(str(item_id), list(vector), model_id=self._model_id or "rebuild",
                        content_hash=str(content_hash), ts=0.0)
