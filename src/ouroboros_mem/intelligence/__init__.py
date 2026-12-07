"""Optional semantic production line (E3). Host-injected, default-off."""
from .contracts import (EmbeddingSpec, EntityCandidate, IngestTurn, MemoryCandidate,
                        Proposition, RelationCandidate, RELATIONS, Reranker,
                        SchemaLinkCandidate, SchemaUnitView, VectorHit)
from .fakes import FakeEmbedder, FakeExtractor
from .vector_index import SqliteBruteForceIndex

__all__ = ["EmbeddingSpec", "EntityCandidate", "IngestTurn", "MemoryCandidate",
           "Proposition", "SchemaLinkCandidate", "SchemaUnitView",
           "RelationCandidate", "RELATIONS", "Reranker", "VectorHit",
           "FakeEmbedder", "FakeExtractor", "SqliteBruteForceIndex"]
