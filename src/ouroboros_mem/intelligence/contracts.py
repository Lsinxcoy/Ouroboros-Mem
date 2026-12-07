"""E3 contracts: host-injected embeddings, extraction, vector index, rerank.

The core never imports an SDK. These are plain Protocols/dataclasses; the host
supplies implementations and the core validates everything they return.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Protocol, Sequence

RELATIONS = frozenset({
    "works_at", "lives_in", "part_of", "owns", "uses", "depends_on",
    "causes", "related_to", "precedes", "contradicts",
})


@dataclass(frozen=True)
class EmbeddingSpec:
    model_id: str
    dim: int
    normalize: bool = True


@dataclass(frozen=True)
class VectorHit:
    item_id: str
    score: float
    model_id: str


@dataclass(frozen=True)
class EntityCandidate:
    name: str
    entity_type: str = "unknown"
    aliases: tuple[str, ...] = ()
    span_start: int | None = None
    span_end: int | None = None


@dataclass(frozen=True)
class RelationCandidate:
    from_name: str
    to_name: str
    relation: str
    confidence: float = 0.5
    valid_from: float | None = None
    valid_to: float | None = None


@dataclass(frozen=True)
class Proposition:
    content: str
    keywords: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()
    predicate: str | None = None
    arguments: tuple[str, ...] = ()
    source_span: tuple[int, int] | None = None


@dataclass(frozen=True)
class SchemaUnitView:
    item_id: str
    content: str
    keywords: tuple[str, ...]
    tags: tuple[str, ...]
    predicate: str | None
    arguments: tuple[str, ...]
    source_item_ids: tuple[str, ...]
    scope: str
    tainted: bool


@dataclass(frozen=True)
class SchemaLinkCandidate:
    from_id: str
    to_id: str
    relation: str = "schema_link"
    confidence: float = 0.7
    reason: str = ""
    evidence: str = ""
    source_rank: int | None = None
    source_score: float | None = None


@dataclass(frozen=True)
class SchemaPatchCandidate:
    target_id: str
    content: str
    keywords: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()
    action: str = "update"
    confidence: float = 0.7
    reason: str = ""
    source_rank: int | None = None
    source_score: float | None = None


@dataclass(frozen=True)
class MemoryCandidate:
    kind: str
    content: str
    evidence: str
    confidence: float
    structured: dict | None = None
    entities: tuple[EntityCandidate, ...] = ()
    relations: tuple[RelationCandidate, ...] = ()
    valid_from: float | None = None
    valid_to: float | None = None
    source_span: tuple[int, int] | None = None
    proposition: Proposition | None = None


@dataclass(frozen=True)
class IngestTurn:
    user_text: str
    assistant_text: str
    ts: float
    session: str | None = None
    source: dict = field(default_factory=dict)


class Embedder(Protocol):
    spec: EmbeddingSpec

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class Extractor(Protocol):
    model_id: str
    prompt_version: str

    def extract(self, turn: IngestTurn) -> list[MemoryCandidate]: ...


class SchemaLinker(Protocol):
    model_id: str
    prompt_version: str

    def link(self, units: Sequence["SchemaUnitView"],
             candidates: Sequence["SchemaUnitView"]) -> list[SchemaLinkCandidate]: ...


class SchemaUpdater(Protocol):
    model_id: str
    prompt_version: str

    def update(self, units: Sequence["SchemaUnitView"],
               candidates: Sequence["SchemaUnitView"]) -> list[SchemaPatchCandidate]: ...


class Reranker(Protocol):
    def rerank(self, query: str, hits: list[dict], *, k: int) -> list[dict]: ...


class VectorIndex(Protocol):
    def upsert(self, item_id: str, vector: list[float], *,
               model_id: str, content_hash: str, ts: float) -> None: ...

    def remove(self, item_id: str) -> None: ...

    def search(self, vector: list[float], *, k: int, model_id: str,
               allowed_item_ids: Iterable[str] | None = None) -> list[VectorHit]: ...

    def rebuild(self, items: Iterable[tuple[str, str, str]]) -> None: ...
