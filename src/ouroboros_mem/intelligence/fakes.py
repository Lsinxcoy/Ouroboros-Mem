"""Deterministic fakes for contract and integration tests."""
from __future__ import annotations

import hashlib
import math

from .contracts import EmbeddingSpec, IngestTurn, MemoryCandidate


class FakeEmbedder:
    def __init__(self, dim: int = 16, model_id: str = "fake-embedder-v1") -> None:
        self.spec = EmbeddingSpec(model_id=model_id, dim=int(dim))

    def embed(self, texts):
        out = []
        for text in texts:
            raw = hashlib.sha256(str(text).encode("utf-8")).digest()
            vals = []
            for i in range(self.spec.dim):
                b = raw[i % len(raw)]
                vals.append((b / 255.0) - 0.5)
            norm = math.sqrt(sum(v * v for v in vals)) or 1.0
            out.append([v / norm for v in vals])
        return out


class FakeExtractor:
    model_id = "fake-extractor-v1"
    prompt_version = "p1"

    def __init__(self, candidates=None) -> None:
        self._candidates = list(candidates or [])

    def extract(self, turn: IngestTurn) -> list[MemoryCandidate]:
        return list(self._candidates)
