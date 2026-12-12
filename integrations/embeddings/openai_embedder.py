"""Zero-dependency adapter for OpenAI-compatible embedding endpoints.

The core never imports this module. A host constructs it, passes it to
``MemoryCore(..., embedder=...)`` or ``bind_intelligence()``, and the core
validates every vector before use. The adapter only performs HTTP; it does not
touch the memory database and does not know about recall.
"""
from __future__ import annotations

import http.client
import json
import math
import os
import ssl
import threading
import time
from typing import Mapping, Sequence
from urllib.parse import urlsplit

from ouroboros_mem.intelligence.contracts import EmbeddingSpec


class EmbeddingError(RuntimeError):
    """A host-side embedding call failed; the core must treat this as a skip."""


def _l2_normalize(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vector))
    if norm <= 1e-12:
        raise EmbeddingError("embedding response contains a zero vector")
    return [v / norm for v in vector]


class OpenAIEmbedder:
    """Minimal OpenAI-compatible ``/embeddings`` client.

    Parameters are explicit so a misconfigured model cannot silently pass:
    ``dim`` is checked against every returned vector, and ``model_id`` is the
    key written to ``item_vectors``.
    """

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        dim: int,
        api_key: str | None = None,
        timeout: float = 30.0,
        batch_size: int = 32,
        normalize: bool = True,
        max_retries: int = 2,
        backoff: float = 0.25,
        keep_alive: str | int | None = None,
    ) -> None:
        base = str(base_url or "").strip().rstrip("/")
        if not base:
            raise ValueError("base_url is required")
        if not str(model or "").strip():
            raise ValueError("model is required")
        if int(dim) <= 0:
            raise ValueError("dim must be positive")
        if float(timeout) <= 0:
            raise ValueError("timeout must be positive")
        if int(batch_size) <= 0:
            raise ValueError("batch_size must be positive")
        if int(max_retries) < 0:
            raise ValueError("max_retries must be >= 0")
        self.base_url = base
        self.model = str(model).strip()
        self.api_key = str(api_key) if api_key else None
        self.timeout = float(timeout)
        self.batch_size = int(batch_size)
        self.max_retries = int(max_retries)
        self.backoff = max(0.0, float(backoff))
        # Ollama keep_alive: sent only when the caller opts in. "-1" pins
        # the model in memory (no unload/reload latency spikes); a duration
        # string ("10m") or seconds int bounds it. None keeps the OpenAI
        # wire shape untouched for non-Ollama endpoints.
        # E1: normalize a numeric string ("-1", "300") to int here so every
        # construction path pins — Ollama rejects the string form ("time:
        # missing unit in duration \"-1\""), which otherwise silently
        # disables the pin that the p95 gate depends on.
        if isinstance(keep_alive, str) and keep_alive.strip().lstrip("+-").isdigit():
            keep_alive = int(keep_alive.strip())
        self.keep_alive = keep_alive
        self.spec = EmbeddingSpec(
            model_id=self.model, dim=int(dim), normalize=bool(normalize)
        )
        self._endpoint = base if base.endswith("/embeddings") else base + "/embeddings"
        parsed = urlsplit(self._endpoint)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise ValueError(f"invalid embedding base_url: {base_url!r}")
        self._scheme = parsed.scheme
        self._host = parsed.hostname
        self._port = int(parsed.port or (443 if parsed.scheme == "https" else 80))
        self._path = parsed.path or "/embeddings"
        query = parsed.query
        self._path = f"{self._path}?{query}" if query else self._path
        self._ssl_context = ssl.create_default_context() if parsed.scheme == "https" else None
        # One persistent keep-alive connection per (host, port), reused
        # across embed() calls. Per-request connection setup otherwise
        # lands in the hybrid query p95 tail. Guarded by a lock because
        # hybrid runs embed() on a worker thread while the caller may
        # also embed() (indexing) — a single connection must never be
        # used concurrently.
        self._conn: http.client.HTTPConnection | None = None
        self._conn_lock = threading.Lock()

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "OpenAIEmbedder":
        """Build from environment variables; defaults target local Ollama."""
        values = dict(os.environ if env is None else env)
        normalize = str(values.get("OURO_EMBED_NORMALIZE", "1")).lower() not in {
            "0", "false", "no", "off",
        }
        keep_alive_raw = values.get("OURO_EMBED_KEEP_ALIVE")
        keep_alive: str | int | None = None
        if keep_alive_raw is not None and str(keep_alive_raw).strip() != "":
            raw = str(keep_alive_raw).strip()
            try:
                keep_alive = int(raw)
            except ValueError:
                keep_alive = raw
        return cls(
            base_url=values.get("OURO_EMBED_BASE_URL", "http://127.0.0.1:11434/v1"),
            model=values.get("OURO_EMBED_MODEL", "nomic-embed-text"),
            dim=int(values.get("OURO_EMBED_DIM", "768")),
            api_key=values.get("OURO_EMBED_API_KEY") or None,
            timeout=float(values.get("OURO_EMBED_TIMEOUT", "30")),
            batch_size=int(values.get("OURO_EMBED_BATCH_SIZE", "32")),
            normalize=normalize,
            max_retries=int(values.get("OURO_EMBED_MAX_RETRIES", "2")),
            keep_alive=keep_alive,
        )

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Embed texts in batches; returns vectors in input order."""
        if isinstance(texts, str):
            texts = [texts]
        items = [str(t) for t in texts]
        if not items:
            return []
        out: list[list[float]] = []
        for start in range(0, len(items), self.batch_size):
            out.extend(self._request(items[start:start + self.batch_size]))
        return out

    def _request(self, batch: list[str]) -> list[list[float]]:
        payload = {"model": self.model, "input": batch}
        if self.keep_alive is not None:
            payload["keep_alive"] = self.keep_alive
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        for attempt in range(self.max_retries + 1):
            try:
                raw, status = self._post_once(body, headers)
            except (OSError, http.client.HTTPException) as exc:
                # A stale keep-alive connection (server closed it between
                # requests) surfaces here as BrokenPipe/RemoteDisconnected.
                # Drop it and retry on a fresh connection instead of
                # failing the whole embed call.
                self._drop_connection()
                if attempt < self.max_retries:
                    self._sleep(attempt)
                    continue
                raise EmbeddingError(
                    f"embedding endpoint unavailable: {type(exc).__name__}"
                ) from None
            if 200 <= status < 300:
                return self._parse(raw, expected=len(batch))
            retryable = status == 429 or 500 <= status < 600
            if retryable and attempt < self.max_retries:
                self._sleep(attempt)
                continue
            raise EmbeddingError(
                f"embedding endpoint returned HTTP {status}"
            )
        raise EmbeddingError("embedding endpoint failed after retries")  # pragma: no cover

    def _post_once(self, body: bytes, headers: dict) -> tuple[str, int]:
        """Send one POST on the persistent connection; return (text, status).

        Caller holds no lock contract beyond thread-safety of the
        connection itself: the lock serializes concurrent callers so the
        single connection is never interleaved.
        """
        with self._conn_lock:
            conn = self._conn
            if conn is None:
                conn = self._new_connection()
                self._conn = conn
            try:
                conn.request("POST", self._path, body=body, headers=headers)
                response = conn.getresponse()
                raw = response.read().decode("utf-8")
                status = int(response.status)
            except (OSError, http.client.HTTPException):
                self._drop_connection_locked()
                raise
            return raw, status

    def _new_connection(self) -> http.client.HTTPConnection:
        if self._scheme == "https":
            return http.client.HTTPSConnection(
                self._host, self._port, timeout=self.timeout,
                context=self._ssl_context)
        return http.client.HTTPConnection(
            self._host, self._port, timeout=self.timeout)

    def _drop_connection(self) -> None:
        with self._conn_lock:
            self._drop_connection_locked()

    def _drop_connection_locked(self) -> None:
        conn, self._conn = self._conn, None
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass

    def close(self) -> None:
        """Close the persistent connection. Idempotent; the next embed()
        transparently reopens it. Safe to call from any thread."""
        self._drop_connection()

    def __enter__(self) -> "OpenAIEmbedder":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def _sleep(self, attempt: int) -> None:
        if self.backoff > 0:
            time.sleep(self.backoff * (2 ** attempt))

    def _parse(self, raw: str, *, expected: int) -> list[list[float]]:
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            raise EmbeddingError("embedding endpoint returned non-JSON") from None
        if isinstance(obj, dict) and obj.get("error"):
            raise EmbeddingError("embedding endpoint returned an error object")
        rows = obj.get("data") if isinstance(obj, dict) else None
        if not isinstance(rows, list):
            raise EmbeddingError("embedding response is missing data[]")
        if len(rows) != int(expected):
            raise EmbeddingError(
                f"embedding count mismatch: {len(rows)} != {expected}"
            )

        vectors: list[list[float] | None] = [None] * int(expected)
        for position, row in enumerate(rows):
            if not isinstance(row, dict):
                raise EmbeddingError("embedding data[] item is not an object")
            index = row.get("index", position)
            if not isinstance(index, int) or isinstance(index, bool):
                raise EmbeddingError("embedding index is not an integer")
            if index < 0 or index >= int(expected) or vectors[index] is not None:
                raise EmbeddingError(f"invalid or duplicate embedding index: {index}")
            values = row.get("embedding")
            if not isinstance(values, list):
                raise EmbeddingError("embedding vector is not a list")
            vector: list[float] = []
            for value in values:
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise EmbeddingError("embedding vector contains a non-number")
                number = float(value)
                if not math.isfinite(number):
                    raise EmbeddingError("embedding vector contains NaN/Inf")
                vector.append(number)
            if len(vector) != int(self.spec.dim):
                raise EmbeddingError(
                    f"embedding dim mismatch: {len(vector)} != {self.spec.dim}"
                )
            if self.spec.normalize:
                vector = _l2_normalize(vector)
            vectors[index] = vector

        if any(vector is None for vector in vectors):
            raise EmbeddingError("embedding response is missing an index")
        return [vector for vector in vectors if vector is not None]
