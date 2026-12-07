# Schema-Mem Borrowing Spec

**Status:** proposed; no implementation in this change.
**Source paper:** `arXiv:2612.03541`, *Schema-Mem: Structured and Evolving Memory for Long-term Conversational Knowledge* (v1, 2026-12-02).
**Scope:** Ouroboros Mem, host-injected semantic layer. The core remains deterministic, local-first, and network-free.

## 1. Goal

Borrow five mechanisms without turning the core into an LLM application:

1. a host-side **proposition candidate contract** for fact-level memory units;
2. an auditable **fact-to-fact schema-link edge**;
3. an optional **schema-link retrieval channel**;
4. **batched link/update jobs** that run off the user-facing path;
5. **LoCoMo + LongMemEval schema ablation** with the existing E4/E6 gate.

## 2. Non-goals

- Do not adopt Schema-Mem's destructive “update the old unit in place” behavior.
- Do not add a second memory store or a new `kind` / taxonomy axis.
- Do not make schema extraction, linking, or retrieval default-on.
- Do not let the core import an LLM SDK, HTTP client, or network library.
- Do not claim production benefit before a heldout gate passes.

## 3. Invariants

- **Single truth store:** schema units are ordinary `items`; the existing governance,
  version chain, validity, provenance, vectors, and recall ledger still apply.
- **Default-off:** `schema_units_enabled`, `schema_links_enabled`,
  `schema_retrieval_enabled`, and `schema_update_enabled` all default to `False`.
- **Host owns understanding:** extraction, link verification, and update proposals
  are host-side adapters behind `Extractor` / `SchemaLinker` / `SchemaUpdater`.
- **Core owns admission:** every host result is validated by deterministic core
  code (evidence, confidence, scope, relation, caps, active state).
- **Versioned update:** a proposed update creates a new item and marks the old
  unit `valid_to`, with `supersedes` / `updates` links. Historical content is
  never rewritten.
- **No fabricated measurement:** the benchmark records `None` for missing data;
  the E4 gate (`CI lower > 0`, `p95 ≤ 2× baseline`) is not moved after seeing results.

## 4. Data model

### 4.1 `items`

Add one additive column:

```sql
ALTER TABLE items ADD COLUMN schema_unit INTEGER NOT NULL DEFAULT 0;
CREATE INDEX IF NOT EXISTS ix_items_schema_unit ON items(schema_unit, scope, valid_to);
```

`schema_unit=1` means the item is a fact-level schema unit. The item remains
`kind='semantic'` (or the host's existing kind), so taxonomy, recall, versions,
and export are unchanged.

The proposition payload lives in `structured.schema`:

```json
{
  "schema_unit": true,
  "schema_key": "sha256:...",
  "content": "Evan repeatedly loses his keys",
  "keywords": ["Evan", "keys", "lose", "again"],
  "tags": ["person", "event", "recurring"],
  "predicate": "lose",
  "arguments": ["Evan", "keys"],
  "source_item_ids": ["M-...user", "M-...assistant"],
  "source_turn_hash": "...",
  "extractor": "host-model-id",
  "prompt_version": "schema-v1"
}
```

### 4.2 `schema_links`

```sql
CREATE TABLE IF NOT EXISTS schema_links (
  id             TEXT PRIMARY KEY,
  from_item_id   TEXT NOT NULL,
  to_item_id     TEXT NOT NULL,
  relation       TEXT NOT NULL,
  confidence     REAL NOT NULL,
  reason         TEXT NOT NULL DEFAULT '',
  evidence       TEXT NOT NULL DEFAULT '',
  model_id       TEXT NOT NULL DEFAULT '',
  prompt_version TEXT NOT NULL DEFAULT '',
  source_rank    INTEGER,
  source_score   REAL,
  scope          TEXT NOT NULL DEFAULT 'default',
  provenance     TEXT,
  valid_from     REAL,
  valid_to       REAL,
  created_at     REAL NOT NULL,
  UNIQUE(from_item_id, to_item_id, relation)
);
CREATE INDEX IF NOT EXISTS ix_schema_links_from
  ON schema_links(from_item_id, valid_to);
CREATE INDEX IF NOT EXISTS ix_schema_links_to
  ON schema_links(to_item_id, valid_to);
```

Allowed relations: `schema_link`, `supports`, `contradicts`, `updates`, `elaborates`.
`from_item_id` is the newly observed unit; `to_item_id` is the historical unit.
Links are scoped and never cross scopes unless an explicit future config allows it.

## 5. Interfaces

```python
# intelligence/contracts.py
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
```

`MemoryCandidate` gains `proposition: Proposition | None = None` (additive, keyword-only in practice).

## 6. Configuration (all default off)

```python
{
  "schema_units_enabled": False,
  "schema_links_enabled": False,
  "schema_link_candidates": 5,
  "schema_link_max_per_unit": 8,
  "schema_link_min_confidence": 0.6,
  "schema_retrieval_enabled": False,
  "schema_retrieval_weight": 0.10,
  "schema_update_enabled": False,
  "schema_update_min_confidence": 0.7,
}
```

## 7. Acceptance

- Existing full suite remains green with every flag off.
- `query_hybrid_v2` produces the exact same channel set and ordering when
  `schema_retrieval_enabled=False`.
- Schema units are only written when explicitly enabled; raw turns never depend
  on extraction success.
- A failed linker leaves raw + schema units intact and records a job failure.
- A schema link is rejected if either endpoint is not a schema unit, inactive,
  cross-scope, self-referential, over-cap, or below confidence.
- `schema_update` never changes old content; it creates a new version and sets
  `valid_to` on the old unit.
- The benchmark can map a schema-unit hit back to its `source_item_ids` before
  computing recall; otherwise the ablation is invalid.
