"""Zero-dependency adapter for OpenAI-compatible embedding endpoints.

The core never imports this module. A host constructs it, passes it to
``MemoryCore(..., embedder=...)`` or ``bind_intelligence()``, and the core
validates every vector before use. The adapter only performs HTTP; it does not
touch the memory database and does not know about recall.
"""
from __future__ import annotations

import json
import math
import os
import time
from typing import Mapping, Sequence
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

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
        self.spec = EmbeddingSpec(
            model_id=self.model, dim=int(dim), normalize=bool(normalize)
        )
        self._endpoint = base if base.endswith("/embeddings") else base + "/embeddings"

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "OpenAIEmbedder":
        """Build from environment variables; defaults target local Ollama."""
        values = dict(os.environ if env is None else env)
        normalize = str(values.get("OURO_EMBED_NORMALIZE", "1")).lower() not in {
            "0", "false", "no", "off",
        }
        return cls(
            base_url=values.get("OURO_EMBED_BASE_URL", "http://127.0.0.1:11434/v1"),
            model=values.get("OURO_EMBED_MODEL", "nomic-embed-text"),
            dim=int(values.get("OURO_EMBED_DIM", "768")),
            api_key=values.get("OURO_EMBED_API_KEY") or None,
            timeout=float(values.get("OURO_EMBED_TIMEOUT", "30")),
            batch_size=int(values.get("OURO_EMBED_BATCH_SIZE", "32")),
            normalize=normalize,
            max_retries=int(values.get("OURO_EMBED_MAX_RETRIES", "2")),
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
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        req = Request(self._endpoint, data=body, headers=headers, method="POST")

        for attempt in range(self.max_retries + 1):
            try:
                with urlopen(req, timeout=self.timeout) as response:
                    raw = response.read().decode("utf-8")
                return self._parse(raw, expected=len(batch))
            except HTTPError as exc:
                retryable = exc.code == 429 or 500 <= int(exc.code) < 600
                if retryable and attempt < self.max_retries:
                    self._sleep(attempt)
                    continue
                raise EmbeddingError(
                    f"embedding endpoint returned HTTP {exc.code}"
                ) from None
            except (URLError, TimeoutError, OSError) as exc:
                if attempt < self.max_retries:
                    self._sleep(attempt)
                    continue
                raise EmbeddingError(
                    f"embedding endpoint unavailable: {type(exc).__name__}"
                ) from None
        raise EmbeddingError("embedding endpoint failed after retries")  # pragma: no cover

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
