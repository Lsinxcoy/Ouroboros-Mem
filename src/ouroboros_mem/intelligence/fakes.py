"""Deterministic fakes for contract and integration tests."""
from __future__ import annotations

import hashlib
import math

from .contracts import (EmbeddingSpec, IngestTurn, MemoryCandidate,
                        Proposition, SchemaLinkCandidate, SchemaUnitView)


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


class FakeSchemaExtractor:
    """Deterministic host-side proposition extractor for tests."""
    model_id = "fake-schema-extractor-v1"
    prompt_version = "schema-p1"

    def extract(self, turn: IngestTurn) -> list[MemoryCandidate]:
        content = str(turn.user_text or "").strip()
        if not content:
            return []
        return [MemoryCandidate(
            kind="semantic", content=content, evidence=content, confidence=0.9,
            proposition=Proposition(content=content,
                                    keywords=("shared", "test"),
                                    tags=("test",)))]


class FakeSchemaLinker:
    """Links a unit to a candidate when they share a keyword."""
    model_id = "fake-schema-linker-v1"
    prompt_version = "link-p1"

    def link(self, units, candidates) -> list[SchemaLinkCandidate]:
        for unit in units:
            for cand in candidates:
                if set(unit.keywords) & set(cand.keywords):
                    return [SchemaLinkCandidate(
                        from_id=unit.item_id, to_id=cand.item_id,
                        relation="schema_link", confidence=0.9,
                        reason="shared keyword")]
        return []


class FakeSchemaUpdater:
    """Produces one harmless versioned patch for the first unit."""
    model_id = "fake-schema-updater-v1"
    prompt_version = "update-p1"

    def update(self, units, candidates):
        from .contracts import SchemaPatchCandidate
        if not units:
            return []
        unit = units[0]
        return [SchemaPatchCandidate(
            target_id=unit.item_id,
            content=unit.content + " (updated)",
            keywords=unit.keywords, tags=unit.tags,
            confidence=0.9, reason="fake update")]
