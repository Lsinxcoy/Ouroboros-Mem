# Schema-Mem Borrowing Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add five opt-in Schema-Mem mechanisms to Ouroboros Mem — fact-level proposition candidates, auditable schema links, a schema-link retrieval channel, batched link/update jobs, and LoCoMo/LongMemEval schema ablations — without changing any default behavior.

**Architecture:** Schema units remain ordinary `items` with a `schema_unit` flag and a structured proposition payload. Links live in a dedicated `schema_links` table. The core validates host-produced proposals; host adapters (extractor/linker/updater) are injected, never imported by the core. Retrieval adds one optional RRF channel. All flags default off and every new behavior has a rollback.

**Tech Stack:** Python 3.11 stdlib, SQLite, existing `MemoryCore`/`Store`, `pytest`, host-injected LLM adapters.

**Spec:** `docs/specs/SCHEMA_MEM_BORROWING_SPEC.md`

## Global Constraints

- Zero runtime dependencies; core must not import `urllib`, `requests`, LLM SDKs, or network modules.
- `schema_units_enabled`, `schema_links_enabled`, `schema_retrieval_enabled`, `schema_update_enabled`: all default `False`.
- Schema schema changes are additive only; no existing table/column is renamed or dropped.
- Raw-first rule: raw user/assistant turns are written before extraction or linking; extraction/link failure never deletes raw.
- No destructive update: never overwrite an existing item's `content`; create a new item and close the old unit with `valid_to`.
- Deterministic ordering remains `score desc, item_id asc`; no new nondeterministic tie-break.
- E4/E6 gate unchanged: `delta recall@5` 95% CI lower > 0 and `p95 ≤ 2× baseline`.
- All new retrieval behavior is default-off; a benchmark result is not a default switch.

## Review Focus

- A proposition lacks verbatim evidence, has an out-of-span source, or exceeds keyword/tag caps: reject with a reason, never silently drop.
- A link points to a raw item, an inactive item, a different scope, itself, or an over-cap/tainted unit: reject; `safe` queries must not surface it.
- A schema-unit hit is scored against raw gold IDs: expand through `structured.source_item_ids`; otherwise recall is artificially low.
- An update proposal has lower authority than its target or tries to rewrite content: create a versioned successor, preserve old content, and record `updates`/`supersedes`.
- Reopening an existing DB must add the new table/column without changing old query output, channel order, or row counts.

---

## File Structure

| Action | File | Responsibility |
|---|---|---|
| Modify | `src/ouroboros_mem/schema.py` | `items.schema_unit` column, `schema_links` DDL/indexes |
| Modify | `src/ouroboros_mem/store.py` | migration, insert column, schema-link CRUD, schema-unit query |
| Modify | `src/ouroboros_mem/intelligence/contracts.py` | `Proposition`, `SchemaUnitView`, `SchemaLinkCandidate`, protocols |
| Create | `src/ouroboros_mem/intelligence/schema_units.py` | proposition validation, payload/view helpers |
| Create | `src/ouroboros_mem/intelligence/schema_links.py` | link validation, batch job runners |
| Modify | `src/ouroboros_mem/intelligence/extractor.py` | candidate validation with optional proposition |
| Modify | `src/ouroboros_mem/intelligence/ingest.py` | write schema payloads, enqueue link job |
| Modify | `src/ouroboros_mem/intelligence/fakes.py` | `FakeSchemaLinker`, optional fake proposition |
| Modify | `src/ouroboros_mem/api.py` | `write` flag, link/update/read APIs, job branch, schema channel |
| Modify | `src/ouroboros_mem/intelligence/bench.py` | evidence-map recall, `use_schema` option |
| Modify | `src/ouroboros_mem/intelligence/standard_bench.py` | schema materialization, variant runner |
| Modify | `scripts/bench_standard.py` | `--schema-variant`, `--schema-extractor` wiring |
| Create | `integrations/schema/__init__.py` | host-side schema adapter package |
| Create | `integrations/schema/openai_schema.py` | optional OpenAI-compatible extractor/linker |
| Modify | `tests/test_defaults_unchanged.py` | additive schema assertions |
| Create | `tests/test_schema_units.py` | contract + persistence tests |
| Create | `tests/test_schema_links.py` | link validation + Store tests |
| Create | `tests/test_schema_jobs.py` | batch link/update job tests |
| Create | `tests/test_schema_retrieval.py` | schema channel tests |
| Create | `tests/test_schema_bench.py` | evidence expansion + ablation tests |
| Modify | `docs/DESIGN.md` / `docs/MEMORY_INTELLIGENCE_ARCHITECTURE.md` | design + rollback notes |
| Create | `docs/SCHEMA_MEM_RESULTS.md` | measured results only after runs |

---

## Task 0: Freeze the spec and default-off configuration

**Files:**
- Create/read: `docs/specs/SCHEMA_MEM_BORROWING_SPEC.md`
- Modify: `tests/test_defaults_unchanged.py`

**Interfaces:**
- Produces: config keys and invariants every later task reads.
- Consumes: existing `_slot` config lookup and `MemoryCore` constructor.

- [ ] **Step 1: Write the additive-schema test**

```python
def test_schema_mem_tables_and_flags_are_additive(tmp_path):
    p = str(tmp_path / "m.db")
    core = MemoryCore(p)
    assert core._slot("schema_units_enabled", False) is False
    assert core._slot("schema_links_enabled", False) is False
    assert core._slot("schema_retrieval_enabled", False) is False
    assert core._slot("schema_update_enabled", False) is False
    core._store.close()

    core2 = MemoryCore(p)
    names = {r[0] for r in core2._store._conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert "schema_links" in names
    core2._store.close()
```

- [ ] **Step 2: Run the test to verify failure**

Run: `PYTHONPATH="src;." python -m pytest tests/test_defaults_unchanged.py::test_schema_mem_tables_and_flags_are_additive -v`
Expected: FAIL because `schema_links` does not exist yet.

- [ ] **Step 3: Add the spec reference to the plan/spec docs**

Use `docs/specs/SCHEMA_MEM_BORROWING_SPEC.md` as the frozen contract. No code in this step.

- [ ] **Step 4: Run the existing defaults suite**

Run: `PYTHONPATH="src;." python -m pytest tests/test_defaults_unchanged.py -q`
Expected: the new test fails; existing tests pass.

- [ ] **Step 5: Commit**

```bash
git add docs/specs/SCHEMA_MEM_BORROWING_SPEC.md tests/test_defaults_unchanged.py
git commit -m "docs: freeze schema-mem borrowing spec"
```

---

## Task 1: Proposition contract and validation

**Files:**
- Modify: `src/ouroboros_mem/intelligence/contracts.py:50-83`
- Create: `src/ouroboros_mem/intelligence/schema_units.py`
- Modify: `src/ouroboros_mem/intelligence/extractor.py:21-59`
- Test: `tests/test_schema_units.py`

**Interfaces:**
- Produces `Proposition`, `SchemaUnitView`, `SchemaLinkCandidate`; `validate_proposition(raw_text, cand, spec) -> str | None`; `schema_payload(cand) -> dict`.
- Consumes existing `MemoryCandidate`, `_norm`, `VALID_KINDS`.

- [ ] **Step 1: Write failing tests for the contract and validation**

```python
from ouroboros_mem.intelligence.contracts import MemoryCandidate, Proposition
from ouroboros_mem.intelligence.schema_units import validate_proposition, schema_payload

def test_proposition_requires_verbatim_content():
    cand = MemoryCandidate(kind="semantic", content="用户住在上海",
                           evidence="我住在上海", confidence=0.9,
                           proposition=Proposition(content="用户住在北京",
                                                   keywords=("上海",)))
    assert validate_proposition("我住在上海", cand, {}) == "schema-content-mismatch"

def test_keywords_and_tags_are_bounded():
    cand = MemoryCandidate(kind="semantic", content="用户住在上海",
                           evidence="我住在上海", confidence=0.9,
                           proposition=Proposition(content="用户住在上海",
                                                   keywords=tuple(f"k{i}" for i in range(20)))
    assert validate_proposition("我住在上海", cand,
                                {"schema_max_keywords": 12}) == "schema-keywords-cap"

def test_valid_proposition_payload_is_json_safe():
    cand = MemoryCandidate(kind="semantic", content="用户住在上海",
                           evidence="我住在上海", confidence=0.9,
                           proposition=Proposition(content="用户住在上海",
                                                   keywords=("上海", "居住"),
                                                   tags=("profile",),
                                                   predicate="live_in",
                                                   arguments=("用户", "上海"),
                                                   source_span=(0, 5)))
    assert validate_proposition("我住在上海", cand, {}) is None
    payload = schema_payload(cand)
    assert payload["keywords"] == ["上海", "居住"]
    assert payload["arguments"] == ["用户", "上海"]
    assert payload["source_span"] == [0, 5]
```

- [ ] **Step 2: Run tests to verify failure**

Run: `PYTHONPATH="src;." python -m pytest tests/test_schema_units.py -q`
Expected: FAIL with import/name errors.

- [ ] **Step 3: Add dataclasses and validation**

Add to `contracts.py` exactly these fields:

```python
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

Add `proposition: Proposition | None = None` to `MemoryCandidate` after `source_span`.

Implement `validate_proposition` in `schema_units.py` with these exact reasons:

- `schema-content-mismatch` — `proposition.content` normalized != candidate content normalized.
- `schema-evidence-missing` — candidate evidence absent from raw text (existing extractor already checks; keep a defensive check).
- `schema-keywords-cap` / `schema-tags-cap` — counts exceed `schema_max_keywords=12` / `schema_max_tags=8`.
- `schema-keyword-invalid` / `schema-tag-invalid` — empty or >64 chars.
- `schema-span-invalid` — span not a 2-tuple of ints inside raw text.
- `schema-predicate-invalid` — predicate not a string or >64 chars.
- `schema-arguments-invalid` — argument not a string or >64 chars.

`schema_payload` returns only JSON-safe primitives; tuple → list; `None` omitted or `None`; no arbitrary objects.

- [ ] **Step 4: Wire validation into `validate_candidates`**

`validate_candidates` reads optional `schema_units_enabled` from `spec`. When true and `getattr(cand, "proposition", None) is not None`, call `validate_proposition(raw_text, cand, spec)` and reject with that reason. When false, ignore the proposition entirely (byte-identical legacy behavior).

- [ ] **Step 5: Run tests and full legacy extractor tests**

Run: `PYTHONPATH="src;." python -m pytest tests/test_schema_units.py tests/test_extractor.py -q`
Expected: all pass; legacy tests unchanged.

- [ ] **Step 6: Commit**

```bash
git add src/ouroboros_mem/intelligence/contracts.py src/ouroboros_mem/intelligence/schema_units.py src/ouroboros_mem/intelligence/extractor.py tests/test_schema_units.py
git commit -m "feat(schema): add proposition contract and host-side validation"
```

---

## Task 2: Persist schema units as ordinary items

**Files:**
- Modify: `src/ouroboros_mem/schema.py` (items DDL, index)
- Modify: `src/ouroboros_mem/store.py` `_ensure_columns`, `insert`
- Modify: `src/ouroboros_mem/api.py` `write`
- Modify: `src/ouroboros_mem/intelligence/ingest.py`
- Test: `tests/test_schema_units.py`

**Interfaces:**
- Produces `items.schema_unit`; `write(..., schema_unit: bool | None = None)`; `Ingestor` writes `structured.schema` and returns `schema_ids`.
- Consumes Task 1 `schema_payload`.

- [ ] **Step 1: Write failing tests**

```python
def test_schema_flag_off_keeps_legacy_shape(tmp_path):
    core = MemoryCore(str(tmp_path / "m.db"),
                      config={"intelligence_enabled": True})
    cand = MemoryCandidate(kind="semantic", content="用户住在上海",
                           evidence="我住在上海", confidence=0.9,
                           proposition=Proposition(content="用户住在上海",
                                                   keywords=("上海",)))
    core.ingest_turn("我住在上海", "", extractor=FakeExtractor([cand]),
                     inline=True)
    item = core._store.get(core._store.all_items()[-1]["id"])
    assert item["schema_unit"] == 0
    assert "schema" not in (item["structured"] or {})

def test_schema_flag_on_persists_payload(tmp_path):
    core = MemoryCore(str(tmp_path / "m.db"),
                      config={"intelligence_enabled": True,
                              "schema_units_enabled": True})
    cand = MemoryCandidate(kind="semantic", content="用户住在上海",
                           evidence="我住在上海", confidence=0.9,
                           proposition=Proposition(content="用户住在上海",
                                                   keywords=("上海",),
                                                   tags=("profile",),
                                                   predicate="live_in",
                                                   arguments=("用户", "上海")))
    r = core.ingest_turn("我住在上海", "", extractor=FakeExtractor([cand]),
                         inline=True)
    assert r["schema_ids"]
    item = core._store.get(r["schema_ids"][0])
    assert item["schema_unit"] == 1
    assert item["structured"]["schema"]["keywords"] == ["上海"]
    assert item["structured"]["source_item_ids"] == r["raw_ids"]
```

- [ ] **Step 2: Run to verify failure**

Run: `PYTHONPATH="src;." python -m pytest tests/test_schema_units.py -q`
Expected: FAIL (`schema_unit` column/key not present, `schema_ids` absent).

- [ ] **Step 3: Add schema and migration**

In `schema.py` items DDL add `schema_unit INTEGER NOT NULL DEFAULT 0` and in the DDL section add:

```sql
CREATE INDEX IF NOT EXISTS ix_items_schema_unit
  ON items(schema_unit, scope, valid_to);
```

In `store.py:_ensure_columns` add:

```python
("schema_unit", "INTEGER NOT NULL DEFAULT 0")
```

At the end of `_ensure_columns`, create `ix_items_schema_unit`.

In `store.py:insert`, add `schema_unit` to the INSERT column list and value:

```python
item.get("schema_unit", 0),
```

- [ ] **Step 4: Add write/schema persistence**

`MemoryCore.write` gains keyword-only `schema_unit: bool | None = None`. Compute:

```python
schema_flag = (bool(schema_unit) if schema_unit is not None
               else bool((structured or {}).get("schema_unit")))
```

Only allow it when `self._slot("schema_units_enabled", False)` is true; otherwise set to 0. Include `"schema_unit": 1 if schema_flag else 0` in the `store.insert` item dict.

In `Ingestor.run_payload`, after `st` is built and before `core.write`:

```python
if cand.proposition is not None and bool(core._slot("schema_units_enabled", False)):
    st["schema_unit"] = True
    st["schema"] = schema_payload(cand)
    st["schema_key"] = schema_key(cand)
    st["source_item_ids"] = list(parent_ids)
    st["source_turn_hash"] = th
```

Collect `schema_ids` from successful schema writes; add `"schema_ids"` and `"schema_count"` to the result. Do not change `written`/`merged` semantics.

- [ ] **Step 5: Run tests + defaults**

Run: `PYTHONPATH="src;." python -m pytest tests/test_schema_units.py tests/test_defaults_unchanged.py tests/test_extractor.py -q`
Expected: pass; flags off behavior unchanged.

- [ ] **Step 6: Commit**

```bash
git add src/ouroboros_mem/schema.py src/ouroboros_mem/store.py src/ouroboros_mem/api.py src/ouroboros_mem/intelligence/ingest.py tests/test_schema_units.py
git commit -m "feat(schema): persist fact-level units on the existing item store"
```

---

## Task 3: Add the `schema_links` table and Store methods

**Files:**
- Modify: `src/ouroboros_mem/schema.py`
- Modify: `src/ouroboros_mem/store.py`
- Test: `tests/test_schema_links.py`

**Interfaces:**
- Produces `Store.add_schema_link(...) -> tuple[bool, str]`, `Store.schema_links_of(...)`, `Store.expire_schema_link(...)`, `Store.schema_unit_items(...)`.
- Consumes Task 2 `items.schema_unit`.

- [ ] **Step 1: Write failing tests**

```python
def test_schema_link_store_roundtrip(tmp_path):
    core = MemoryCore(str(tmp_path / "m.db"),
                      config={"schema_units_enabled": True})
    a = core.write("semantic", "fact a", core_src, structured={"schema_unit": True},
                   schema_unit=True)
    b = core.write("semantic", "fact b", core_src, structured={"schema_unit": True},
                   schema_unit=True)
    inserted, link_id = core._store.add_schema_link(
        from_item_id=a["id"], to_item_id=b["id"],
        relation="schema_link", confidence=0.8, reason="same key",
        evidence="keys", model_id="fake", prompt_version="v1",
        scope="default", valid_from=1000.0)
    assert inserted and link_id.startswith("L-")
    rows = core._store.schema_links_of(a["id"])
    assert rows[0]["to_item_id"] == b["id"]

def test_schema_link_unique_and_expiry(tmp_path):
    core = MemoryCore(str(tmp_path / "m.db"),
                      config={"schema_units_enabled": True})
    ...
    assert core._store.expire_schema_link(link_id, 2000.0) is True
    assert core._store.schema_links_of(a["id"], now=2001.0) == []
```

- [ ] **Step 2: Run to verify failure**

Run: `PYTHONPATH="src;." python -m pytest tests/test_schema_links.py -q`
Expected: FAIL with missing table/method.

- [ ] **Step 3: Add the DDL**

Add the `schema_links` table and indexes from the spec. Include `scope`, `reason`, `evidence`, `model_id`, `prompt_version`, `source_rank`, `source_score`, `provenance`, `valid_from`, `valid_to`, `created_at`.

- [ ] **Step 4: Implement Store methods**

`add_schema_link`:

```python
def add_schema_link(self, *, from_item_id, to_item_id, relation,
                    confidence, reason="", evidence="", model_id="",
                    prompt_version="", scope="default", provenance=None,
                    source_rank=None, source_score=None,
                    valid_from=None) -> tuple[bool, str]:
    link_id = "L-" + hashlib.sha256(
        f"{from_item_id}|{to_item_id}|{relation}".encode("utf-8")).hexdigest()[:12]
    cur = self._conn.execute(
        "INSERT OR IGNORE INTO schema_links(...) VALUES(...)",
        (...),
    )
    self._commit()
    return bool(cur.rowcount), link_id
```

`schema_links_of` filters:

```python
WHERE (from_item_id = :iid OR to_item_id = :iid)
  AND (valid_from IS NULL OR valid_from <= :now)
  AND (valid_to IS NULL OR valid_to > :now)
```

when `now` is given; otherwise ignore time filters. Sort by `confidence DESC, created_at ASC, id ASC`.

`schema_unit_items` query:

```python
SELECT * FROM items
WHERE schema_unit = 1
  AND valid_to IS NULL
  [AND scope = :scope]
  [AND tainted = 0 AND negative = 0 when safe]
ORDER BY created_at ASC, id ASC
```

- [ ] **Step 5: Run tests**

Run: `PYTHONPATH="src;." python -m pytest tests/test_schema_links.py tests/test_defaults_unchanged.py -q`
Expected: pass.

- [ ] **Step 6: Commit**

```bash
git add src/ouroboros_mem/schema.py src/ouroboros_mem/store.py tests/test_schema_links.py
git commit -m "feat(schema): add auditable schema-link storage"
```

---

## Task 4: Validate and apply schema links in `MemoryCore`

**Files:**
- Create: `src/ouroboros_mem/intelligence/schema_links.py`
- Modify: `src/ouroboros_mem/api.py` (after `write` / intelligence section)
- Test: `tests/test_schema_links.py`
- Create: `src/ouroboros_mem/intelligence/schema_units.py` helpers if not already.

**Interfaces:**
- Produces `SCHEMA_RELATIONS`, `validate_schema_links(...) -> (accepted, rejected)`, `MemoryCore.schema_unit_views`, `MemoryCore.schema_candidates`, `MemoryCore.link_schema_units`, `MemoryCore.schema_links`.
- Consumes Task 1 views, Task 3 store methods.

- [ ] **Step 1: Write failing tests**

```python
from ouroboros_mem import MemoryCore
from ouroboros_mem.intelligence.contracts import SchemaLinkCandidate
from ouroboros_mem.intelligence.schema_links import validate_schema_links

def test_link_rejects_raw_or_cross_scope(tmp_path):
    core = MemoryCore(str(tmp_path / "m.db"),
                      config={"schema_units_enabled": True})
    raw = core.write("episodic", "raw", core_src)
    unit = core.write("semantic", "fact", core_src,
                      structured={"schema_unit": True}, schema_unit=True,
                      scope="team-a")
    views = {u.item_id: u for u in core.schema_unit_views([unit["id"]])}
    accepted, rejected = validate_schema_links(
        [SchemaLinkCandidate(from_id=unit["id"], to_id=raw["id"], reason="bad")],
        units_by_id=views,
        active_ids={unit["id"], raw["id"]},
        scopes={unit["id"]: "team-a", raw["id"]: "default"},
        max_per_unit=8, min_confidence=0.6)
    assert not accepted
    assert rejected[0]["reason"] == "target-not-schema-unit"

def test_link_self_and_confidence_rejected(core):
    ...
    assert rejected[0]["reason"] in {"self-link", "low-confidence"}
```

- [ ] **Step 2: Run to verify failure**

Run: `PYTHONPATH="src;." python -m pytest tests/test_schema_links.py -q`
Expected: FAIL with missing names.

- [ ] **Step 3: Implement `schema_links.py`**

Allowed relations:

```python
SCHEMA_RELATIONS = frozenset(
    {"schema_link", "supports", "contradicts", "updates", "elaborates"}
)
```

`validate_schema_links` checks in this order and returns a rejected row with `index`, `reason`, and the candidate's ids:

1. from/to non-empty and `from != to` → `self-link`
2. both in `units_by_id`/`active_ids` → `endpoint-inactive`
3. both are schema units → `target-not-schema-unit` / `source-not-schema-unit`
4. same scope → `cross-scope`
5. relation in allowlist → `relation-not-allowed`
6. confidence finite and within `[min_confidence, 1]` → `low-confidence`
7. reason length ≤ 200; evidence length ≤ 500 → `reason-too-long` / `evidence-too-long`
8. existing count per `from_id` < `max_per_unit` → `over-cap`
9. not `tainted` endpoint when caller asks `safe=True` → `tainted-endpoint`

- [ ] **Step 4: Implement `MemoryCore` APIs**

```python
def schema_unit_views(self, item_ids: list[str] | None = None) -> list[SchemaUnitView]: ...
def schema_candidates(self, unit_id: str, k: int = 5) -> list[SchemaUnitView]: ...
@_transactional
def link_schema_units(self, links, *, model_id="", prompt_version="", turn_hash=None) -> dict: ...
def schema_links(self, item_id: str | None = None, *, direction="both") -> list[dict]: ...
```

`schema_candidates` uses `Store.schema_unit_items` in the unit's scope, excludes self and already-linked targets, scores with existing `retrieval.score_items` against `content + " " + " ".join(keywords) + " " + " ".join(tags)`, and returns top-k views. No LLM/network.

`link_schema_units` builds views/scopes, calls `validate_schema_links`, writes accepted rows through `Store.add_schema_link`, logs one `audit` row with counts, and returns:

```python
{"written": len(written_ids), "link_ids": written_ids,
 "rejected": rejected, "unit_ids": ...}
```

- [ ] **Step 5: Run tests**

Run: `PYTHONPATH="src;." python -m pytest tests/test_schema_links.py tests/test_defaults_unchanged.py -q`
Expected: pass; no link rows when flag off.

- [ ] **Step 6: Commit**

```bash
git add src/ouroboros_mem/intelligence/schema_links.py src/ouroboros_mem/intelligence/schema_units.py src/ouroboros_mem/api.py tests/test_schema_links.py
git commit -m "feat(schema): validate and persist fact-to-fact links"
```

---

## Task 5: Batched link jobs and host linker protocol

**Files:**
- Modify: `src/ouroboros_mem/intelligence/contracts.py` (`SchemaLinker` protocol)
- Modify: `src/ouroboros_mem/intelligence/ingest.py` (enqueue after schema writes)
- Modify: `src/ouroboros_mem/api.py` `jobs_pump` / `bind_intelligence`
- Modify: `src/ouroboros_mem/intelligence/fakes.py`
- Test: `tests/test_schema_jobs.py`

**Interfaces:**
- Produces `SchemaLinker` protocol, `run_schema_link_job(core, payload)`, `FakeSchemaLinker`.
- Consumes Task 4 `link_schema_units` and `schema_candidates`.

- [ ] **Step 1: Write failing tests**

```python
import pytest
from ouroboros_mem import MemoryCore
from ouroboros_mem.intelligence.fakes import FakeSchemaExtractor, FakeSchemaLinker
from ouroboros_mem.provider import MemoryProvider

@pytest.fixture
def core(tmp_path):
    return MemoryCore(str(tmp_path / "m.db"),
                      config={"intelligence_enabled": True,
                              "schema_units_enabled": True,
                              "schema_links_enabled": True,
                              "jobs_enabled": True})

def test_link_job_enqueued_once_per_turn(core):
    core.bind_intelligence(schema_linker=FakeSchemaLinker())
    provider = MemoryProvider(core, extractor=FakeSchemaExtractor())
    provider.sync_turn("我住在上海", "记住")
    core.jobs_pump(budget_ms=500, max_jobs=1)  # run extract; enqueue link
    jobs = core._store._conn.execute(
        "SELECT * FROM jobs WHERE kind='schema_link_turn'").fetchall()
    assert len(jobs) == 1
    assert jobs[0]["idempotency_key"].endswith(":schema_link")

def test_link_job_writes_only_valid_links(core):
    core.bind_intelligence(schema_linker=FakeSchemaLinker())
    provider = MemoryProvider(core, extractor=FakeSchemaExtractor())
    provider.sync_turn("我住在上海", "记住")
    core.jobs_pump(budget_ms=500)
    unit = [it for it in core._store.all_items() if it.get("schema_unit")][0]
    assert core.schema_links(unit["id"])  # returns stored link

def test_linker_failure_keeps_raw_and_units(core):
    class BadLinker:
        model_id = "bad"; prompt_version = "v1"
        def link(self, units, candidates): raise RuntimeError("boom")
    core.bind_intelligence(schema_linker=BadLinker())
    ...
    assert core._store.get(raw_id) is not None
    assert core._store.get(unit_id) is not None
```

- [ ] **Step 2: Run to verify failure**

Run: `PYTHONPATH="src;." python -m pytest tests/test_schema_jobs.py -q`
Expected: FAIL with missing protocol/job kind.

- [ ] **Step 3: Add protocol and binding**

```python
class SchemaLinker(Protocol):
    model_id: str
    prompt_version: str
    def link(self, units: Sequence[SchemaUnitView],
             candidates: Sequence[SchemaUnitView]) -> list[SchemaLinkCandidate]: ...
```

Add `schema_linker=None` to `bind_intelligence`, store as `self._schema_linker`; initialize to `None` in `__init__`. `bind_intelligence` return includes `"schema_linker": ...` but does not add a new required key to callers.

- [ ] **Step 4: Enqueue and run the job**

In `Ingestor.run_payload`, after collecting `schema_ids`:

```python
if schema_ids and bool(core._slot("schema_links_enabled", False)):
    payload = {"unit_ids": schema_ids, "turn_hash": th,
               "model_id": getattr(linker, "model_id", ""),
               "prompt_version": getattr(linker, "prompt_version", "")}
    if bool(core._slot("schema_link_inline", False)):
        from .schema_links import run_schema_link_job
        run_schema_link_job(core, payload)
    else:
        core.jobs_enqueue("schema_link_turn", payload,
                          idempotency_key=f"{th}:schema_link",
                          priority=80)
```

Only enqueue when `getattr(core, "_schema_linker", None)` is not None; otherwise return `schema_link_status="not-bound"` and do not enqueue a job that can only fail.

Add a `jobs_pump` branch:

```python
elif kind == "schema_link_turn":
    from .intelligence.schema_links import run_schema_link_job
    res = run_schema_link_job(self, payload)
    self._jobs.finish(job["id"], res)
```

`run_schema_link_job`:
- loads `core.schema_unit_views(payload["unit_ids"])`;
- builds a candidate set via `core.schema_candidates` for each unit, capped by `schema_link_candidates`;
- calls `linker.link(units, candidates)` once for the whole turn (batch, not per unit);
- calls `core.link_schema_units(links, model_id=..., prompt_version=..., turn_hash=...)`;
- returns `{"status":"ok","written":...,"rejected":...}`; raises `InvalidPayload` only when the linker is not bound.

- [ ] **Step 5: Add fake linker and fake extractor**

`FakeSchemaLinker` in `fakes.py` returns a deterministic link for the first unit/candidate pair when both have a shared keyword, with `model_id="fake-schema-linker"` and `prompt_version="v1"`.

`FakeSchemaExtractor` wraps `FakeExtractor` and returns one `MemoryCandidate` with a `Proposition` whose content equals the candidate content; it is used only in tests, never by production hosts.

- [ ] **Step 6: Run tests + no-LLM scan**

Run: `PYTHONPATH="src;." python -m pytest tests/test_schema_jobs.py tests/test_semantic_contracts.py -q`
Expected: pass; the core import scan sees no network/LLM imports.

- [ ] **Step 7: Commit**

```bash
git add src/ouroboros_mem/intelligence/contracts.py src/ouroboros_mem/intelligence/ingest.py src/ouroboros_mem/api.py src/ouroboros_mem/intelligence/fakes.py src/ouroboros_mem/intelligence/schema_links.py tests/test_schema_jobs.py
git commit -m "feat(schema): batch link jobs through the host linker"
```

---

## Task 6: Optional schema-link retrieval channel

**Files:**
- Modify: `src/ouroboros_mem/api.py` `query_hybrid_v2`
- Modify: `src/ouroboros_mem/intelligence/schema_links.py` expansion helper
- Test: `tests/test_schema_retrieval.py`

**Interfaces:**
- Produces `MemoryCore._schema_channel(q, k, as_of, scope, safe)` and `expand_schema_links`.
- Consumes Task 2 units and Task 4 links.

- [ ] **Step 1: Write failing tests**

```python
def test_schema_channel_off_is_byte_identical(core):
    before = core.query_hybrid_v2("alpha", k=3, return_meta=True)
    assert "schema" not in before["channels"]

def test_schema_channel_adds_links(core):
    core._config["schema_retrieval_enabled"] = True
    ...
    hits = core.query_hybrid_v2("keys", k=5, return_meta=True)
    assert "schema" in hits["channels"]
    assert any(hit["breakdown"].get("via_schema_link") for hit in hits["hits"])

def test_schema_channel_safe_skips_tainted(core):
    ...
    assert not any("schema" in h["breakdown"].get("channels", [])
                   for h in unsafe_hits)
```

- [ ] **Step 2: Run to verify failure**

Run: `PYTHONPATH="src;." python -m pytest tests/test_schema_retrieval.py -q`
Expected: FAIL because no `schema` channel.

- [ ] **Step 3: Implement `_schema_channel`**

Algorithm (deterministic, no LLM):

1. `units = self._store.schema_unit_items(scope=scope, as_of=as_of, safe=safe)`.
2. Clone each unit for scoring with `content = content + " " + keywords + " " + tags`; keep original item in `item`.
3. `ranked = score_items(q, clones, now=self._clock(), weights=None)`; take `k`.
4. For each ranked unit, load `schema_links_of(unit_id, now=as_of or now, direction="out")`, filter `confidence >= schema_link_min_confidence`, cap `schema_expand_max=8`, and add linked items if active/safe/scope.
5. Return `hits` with `breakdown={"schema": score, "via_schema_link": bool, "link_from": ..., "link_confidence": ...}`.

- [ ] **Step 4: Hook into `query_hybrid_v2`**

After the existing entity graph block and before `if not channels`:

```python
if bool(self._slot("schema_retrieval_enabled", False)):
    srows = self._schema_channel(q, k=max(k, 16), as_of=as_of,
                                 scope=scope, safe=safe)
    if srows:
        channels.append("schema")
        rankings.append([h["item"]["id"] for h in srows])
        for h in srows:
            by_id.setdefault(h["item"]["id"], h)
```

Add `w["schema"] = float(self._slot("schema_retrieval_weight", 0.10))` only when the channel exists. Do not change default weights or channel order when the flag is false.

- [ ] **Step 5: Run tests**

Run: `PYTHONPATH="src;." python -m pytest tests/test_schema_retrieval.py tests/test_memory_query.py tests/test_defaults_unchanged.py -q`
Expected: pass; off path identical.

- [ ] **Step 6: Commit**

```bash
git add src/ouroboros_mem/api.py src/ouroboros_mem/intelligence/schema_links.py tests/test_schema_retrieval.py
git commit -m "feat(schema): add opt-in schema-link retrieval channel"
```

---

## Task 7: Versioned schema update (opt-in, no destructive rewrite)

**Files:**
- Modify: `src/ouroboros_mem/intelligence/contracts.py` (`SchemaPatchCandidate`, `SchemaUpdater` protocol)
- Create: `src/ouroboros_mem/intelligence/schema_update.py`
- Modify: `src/ouroboros_mem/api.py` (`apply_schema_patches`, `schema_update_turn` job)
- Modify: `src/ouroboros_mem/intelligence/fakes.py`
- Test: `tests/test_schema_jobs.py`

**Interfaces:**
- Produces `SchemaPatchCandidate`, `SchemaUpdater`, `run_schema_update_job`, `MemoryCore.apply_schema_patches`.
- Consumes Task 4 link/version primitives and existing `write`, `set_valid_to`, `add_ref`.

- [ ] **Step 1: Write failing tests**

```python
def test_patch_creates_successor_and_closes_old(core):
    old = core.write(...)
    core.apply_schema_patches([SchemaPatchCandidate(
        target_id=old["id"], content="updated fact",
        keywords=("updated",), tags=("profile",), confidence=0.9,
        reason="new detail")])
    old_after = core._store.get(old["id"])
    assert old_after["content"] == old["content"]       # never rewritten
    assert old_after["valid_to"] is not None
    new_id = core._store._conn.execute(
        "SELECT from_id FROM refs WHERE to_id=? AND relation='supersedes'",
        (old["id"],)).fetchone()[0]
    new = core._store.get(new_id)
    assert new["structured"]["schema"]["supersedes"] == old["id"]

def test_patch_below_threshold_is_rejected(core):
    ...
    assert result["rejected"][0]["reason"] == "low-confidence"
```

- [ ] **Step 2: Run to verify failure**

Run: `PYTHONPATH="src;." python -m pytest tests/test_schema_jobs.py -q`
Expected: FAIL.

- [ ] **Step 3: Add contracts**

```python
@dataclass(frozen=True)
class SchemaPatchCandidate:
    target_id: str
    content: str
    keywords: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()
    action: str = "update"
    confidence: float = 0.7
    reason: str = ""

class SchemaUpdater(Protocol):
    model_id: str
    prompt_version: str
    def update(self, units: Sequence[SchemaUnitView],
               candidates: Sequence[SchemaUnitView]) -> list[SchemaPatchCandidate]: ...
```

- [ ] **Step 4: Implement safe apply**

`apply_schema_patches` (`@_transactional`):
- load target; require `schema_unit=1` and active;
- require `confidence >= schema_update_min_confidence`; `action in {"update","strengthen"}`;
- call `self.write("semantic", patch.content, source={"type":"inference","trust":0.5,"tool":"schema_update"}, refs=[target_id], structured={...}, schema_unit=True, slot=target.get("slot"), ...)`;
- if the write returns a new id and `new_id != target_id`, add `supersedes`/`superseded_by` refs, `set_valid_to(target_id, now)`, and add a `schema_link` of relation `updates` from new → old;
- never mutate target `content`; log `schema.update` with old/new ids; return accepted/rejected.

- [ ] **Step 5: Add job branch**

`jobs_pump` handles `schema_update_turn` only when `schema_update_enabled` is true. `run_schema_update_job` mirrors the link job; `schema_linker` / `schema_updater` absent → `not-bound`, no job enqueued.

- [ ] **Step 6: Run tests**

Run: `PYTHONPATH="src;." python -m pytest tests/test_schema_jobs.py tests/test_schema_links.py -q`
Expected: pass; no update when flag off.

- [ ] **Step 7: Commit**

```bash
git add src/ouroboros_mem/intelligence/contracts.py src/ouroboros_mem/intelligence/schema_update.py src/ouroboros_mem/api.py src/ouroboros_mem/intelligence/fakes.py tests/test_schema_jobs.py
git commit -m "feat(schema): version host-proposed schema updates"
```

---

## Task 8: Benchmark evidence expansion and schema variants

**Files:**
- Modify: `src/ouroboros_mem/intelligence/bench.py:62-123`
- Modify: `src/ouroboros_mem/intelligence/standard_bench.py:207-342`
- Test: `tests/test_schema_bench.py`

**Interfaces:**
- Produces `bench.run(..., use_schema=False, evidence_map=None)`, `run_sample(..., schema_variant="none")`, `run_standard(..., schema_variants=...)`.
- Consumes Task 6 `query_hybrid_v2`, Task 2 `source_item_ids`.

- [ ] **Step 1: Write failing tests**

```python
def test_schema_hit_is_mapped_to_raw_evidence(tmp_path):
    core = MemoryCore(...)
    raw = core.write("episodic", "keys", src_ok)
    unit = core.write("semantic", "Evan loses keys", src_ok,
                      structured={"schema_unit": True,
                                  "source_item_ids": [raw["id"]]},
                      schema_unit=True)
    hits = [{"item": core._store.get(unit["id"])}]
    m = _case_metrics(hits, {raw["id"]}, 5,
                      evidence_map={unit["id"]: [raw["id"]]})
    assert m["recall_at_5"] == 1.0

def test_schema_variant_keeps_baseline_db_pure(tmp_path):
    ...
    assert baseline_metrics["n_cases"] == schema_metrics["n_cases"]
```

- [ ] **Step 2: Run to verify failure**

Run: `PYTHONPATH="src;." python -m pytest tests/test_schema_bench.py -q`
Expected: FAIL (`evidence_map`/`schema_variant` absent).

- [ ] **Step 3: Extend `_case_metrics` / `run`**

```python
def _hit_evidence(hit, evidence_map):
    sid = str(hit["item"]["id"])
    return set(evidence_map.get(sid, [sid])) if evidence_map else {sid}

def _case_metrics(hits, gold, k, *, evidence_map=None):
    expanded = [_hit_evidence(h, evidence_map) for h in hits[:k]]
    top1 = 1.0 if expanded and any(gold & expanded[0]) else 0.0
    recall = len(set().union(*expanded) & gold) / len(gold) if gold else None
    mrr = next((1.0 / rank for rank, ev in enumerate(expanded, 1)
                if gold & ev), 0.0)
```

`run` gains `use_schema: bool = False`; passes `use_schema=use_schema` to `query_hybrid_v2`; accepts `evidence_map`, adds `evidence_ids` to each per-case row.

- [ ] **Step 4: Extend `standard_bench`**

`run_sample` creates **two independent DBs**:

- `sample-N-baseline.db`: raw turns only (no schema units);
- `sample-N-schema.db`: raw turns + schema units + links when variant != `none`.

For schema materialization, call `core.ingest_turn(turn["text"], "", extractor=schema_extractor, source=..., session=..., inline=True)` and use `raw_ids[0]` for the gold map; run the link job inline or pump before queries. Build `evidence_map` from every schema unit's `structured.source_item_ids`.

Variants:

```python
SCHEMA_VARIANTS = {"none", "schema", "schema_no_links", "schema_no_update"}
```

- `schema`: all mechanisms;
- `schema_no_links`: units, no link job, no link expansion;
- `schema_no_update`: units+links, no updater.

`run_standard` returns per-variant baseline/experiment/gate; baseline always raw-only DB.

- [ ] **Step 5: Run tests**

Run: `PYTHONPATH="src;." python -m pytest tests/test_schema_bench.py tests/test_benchmark.py tests/test_standard_bench.py -q`
Expected: pass; E6 legacy tests unchanged.

- [ ] **Step 6: Commit**

```bash
git add src/ouroboros_mem/intelligence/bench.py src/ouroboros_mem/intelligence/standard_bench.py tests/test_schema_bench.py
git commit -m "feat(bench): map schema units to raw evidence and add ablations"
```

---

## Task 9: CLI, host adapter docs, measured gate

**Files:**
- Modify: `scripts/bench_standard.py:1-72`
- Create: `docs/SCHEMA_MEM_RESULTS.md`
- Modify: `docs/MEMORY_INTELLIGENCE_ARCHITECTURE.md`
- Modify: `docs/DESIGN.md`

**Interfaces:**
- Produces `--schema-variant`, `--schema-extractor` (module path), `--schema-limit`; docs and result table.
- Consumes Tasks 1-8.

- [ ] **Step 1: Add CLI flags**

```python
parser.add_argument("--schema-variant", default="none",
                    choices=("none", "schema", "schema_no_links", "schema_no_update"))
parser.add_argument("--schema-extractor",
                    help="host module:Class for a schema extractor")
parser.add_argument("--schema-linker",
                    help="host module:Class for a schema linker")
```

Load the adapter by dotted path only when a schema variant is requested; otherwise do not import it.

- [ ] **Step 2: Run CLI help and a dry fake sample**

Run: `PYTHONPATH="src;." python scripts/bench_standard.py --help`
Expected: new flags listed.

- [ ] **Step 3: Document the model and rollback**

`docs/MEMORY_INTELLIGENCE_ARCHITECTURE.md` adds:

- schema units are ordinary items with `schema_unit=1`;
- `schema_links` is a separate auditable edge table;
- schema retrieval is a fifth channel, off by default;
- updates are versioned successors, never `UPDATE items SET content=...`;
- rollback is `schema_retrieval_enabled=false` (vectors/links may remain).

`docs/DESIGN.md` adds the same invariants in the design vocabulary.

- [ ] **Step 4: Run the real gate only after adapter exists**

Commands:

```bash
PYTHONPATH="src;." python scripts/bench_standard.py \
  --dataset locomo --path <locomo10.json> \
  --limit 10 --k 5 --n-boot 1000 \
  --schema-variant schema \
  --schema-extractor <module:Class> \
  --schema-linker <module:Class> \
  --out <locomo-schema.json> --report <locomo-schema.md>

PYTHONPATH="src;." python scripts/bench_standard.py \
  --dataset longmemeval --path <longmemeval.json> \
  --limit 100 --k 5 --n-boot 1000 \
  --schema-variant schema \
  --schema-extractor <module:Class> \
  --schema-linker <module:Class> \
  --out <lme-schema.json> --report <lme-schema.md>
```

Required output: baseline/experiment recall@5, CI, p50/p95, `eligible`; schema build token/time; `by_mode`/`schema` channel counts. Never edit thresholds after seeing results.

- [ ] **Step 5: Write `docs/SCHEMA_MEM_RESULTS.md`**

Only measured numbers; sections: setup, LoCoMo, LongMemEval, ablations, cost, decision, rollback. If a variant is underpowered or fails, write `NULL`/`not eligible`; do not fill missing values.

- [ ] **Step 6: Full suite**

Run: `PYTHONPATH="src;." python -m pytest tests -q`
Expected: pass; the exact passed count is whatever pytest prints. Do not hardcode a count in docs until the run is complete.

- [ ] **Step 7: Commit**

```bash
git add scripts/bench_standard.py docs/SCHEMA_MEM_RESULTS.md docs/MEMORY_INTELLIGENCE_ARCHITECTURE.md docs/DESIGN.md
git commit -m "feat(bench): expose schema variants and document rollout"
```

---

## Task 10: Host schema adapter (production path, optional)

**Files:**
- Create: `integrations/schema/__init__.py`
- Create: `integrations/schema/openai_schema.py`
- Test: `tests/test_openai_schema_adapter.py`
- Modify: `scripts/bench_standard.py` (load `--schema-extractor` / `--schema-linker` by dotted path)

**Interfaces:**
- Produces `OpenAISchemaExtractor` (`model_id`, `prompt_version`, `from_env()`, `extract(turn)`) and `OpenAISchemaLinker` (`link(units, candidates)`), both OpenAI-compatible HTTP adapters using stdlib `urllib`.
- Consumes Task 1 contracts and Task 5 protocol; never imported by `src/ouroboros_mem`.

- [ ] **Step 1: Write failing adapter tests**

```python
def test_extractor_rejects_malformed_model_output(monkeypatch):
    adapter = OpenAISchemaExtractor(base_url="http://127.0.0.1:1", model="x",
                                    api_key="")
    monkeypatch.setattr(adapter, "_chat", lambda messages: '{"not": "a list"}')
    assert adapter.extract(IngestTurn("我住在上海", "", 1000.0)) == []
    assert adapter.last_error

def test_linker_only_returns_candidate_ids():
    ...
    links = adapter.link(units, candidates)
    assert all(link.to_id in {c.item_id for c in candidates} for link in links)
```

- [ ] **Step 2: Run to verify failure**

Run: `PYTHONPATH="src;." python -m pytest tests/test_openai_schema_adapter.py -q`
Expected: FAIL with import errors.

- [ ] **Step 3: Implement the adapter**

Exact env keys:

```text
OURO_SCHEMA_BASE_URL   default http://127.0.0.1:11434/v1
OURO_SCHEMA_MODEL      required
OURO_SCHEMA_API_KEY    optional
OURO_SCHEMA_PROMPT_VERSION default schema-v1
```

`OpenAISchemaExtractor.extract(turn)` sends the Appendix-G-style proposition prompt, parses JSON, and returns `MemoryCandidate` objects with `Proposition`; malformed rows are dropped with `last_error`, never invented. `OpenAISchemaLinker.link(units, candidates)` sends a batched verification prompt and returns only `SchemaLinkCandidate`s whose `to_id` is in the supplied candidate set.

- [ ] **Step 4: Wire CLI dotted path**

`--schema-extractor module:Class` and `--schema-linker module:Class` import only when a schema variant is requested; a bad import raises a clear CLI error. The adapter is host-side, so `test_core_has_no_llm_or_network_imports` stays green.

- [ ] **Step 5: Run adapter + contract tests**

Run: `PYTHONPATH="src;." python -m pytest tests/test_openai_schema_adapter.py tests/test_semantic_contracts.py -q`
Expected: pass; no network call in unit tests (stub `_chat`).

- [ ] **Step 6: Commit**

```bash
git add integrations/schema scripts/bench_standard.py tests/test_openai_schema_adapter.py
git commit -m "feat(schema): add optional host-side openai-compatible adapter"
```

---

## Execution Order

1. Task 1 (contracts) → Task 2 (persistence) → Task 3 (link store) → Task 4 (link API) → Task 5 (batch job) → Task 6 (retrieval) → Task 7 (update) → Task 8 (bench) → Task 9 (CLI/docs) → Task 10 (optional host adapter).
2. Tasks 2/3 can be developed in parallel after Task 1; Task 5 depends on 3/4; Task 6 depends on 2/3.
3. Every task ends with its own test command and commit; do not batch tasks.

## Default-Preservation Gates

After each task, run at least:

```bash
PYTHONPATH="src;." python -m pytest tests/test_defaults_unchanged.py tests/test_semantic_contracts.py -q
```

After Task 6, also assert:

```python
assert "schema" not in core.query_hybrid_v2("alpha", k=3, return_meta=True)["channels"]
```

with `schema_retrieval_enabled=False`.

After Task 8, run:

```bash
PYTHONPATH="src;." python -m pytest tests/test_standard_bench.py tests/test_schema_bench.py -q
```

## Risks and Rollbacks

| Risk | Mitigation | Rollback |
|---|---|---|
| LLM extracts false propositions | evidence gate + confidence + per-turn cap; no default | `schema_units_enabled=false` |
| LLM links wrong facts | link confidence/reason/source rank; cap; optional `safe` filter | `schema_links_enabled=false` |
| Destructive update | never overwrite; create successor + `valid_to`; version ledger | `schema_update_enabled=false` |
| Schema units crowd lexical results | optional channel only; RRF; benchmark with raw-only baseline | `schema_retrieval_enabled=false` |
| Latency/cost | batch one job per turn; async `jobs_pump`; record token/time | disable flags |
| Benchmark contamination | raw-only baseline DB vs schema DB; evidence map; same gate | keep existing E6 result; no default switch |
| Migration drift | additive column/table; reopen test; no drop/rename | new columns harmless when flags off |

## Self-Review Checklist

- [ ] Every item in `docs/specs/SCHEMA_MEM_BORROWING_SPEC.md` maps to a task.
- [ ] Every task has a failing test, a pass command, and a commit.
- [ ] No task changes a default flag.
- [ ] No task lets the core call an LLM/network; adapters are host-injected.
- [ ] No task uses `UPDATE items SET content=...` for schema updates.
- [ ] Benchmark tests prove raw→schema evidence expansion.
- [ ] The final plan does not hardcode unmeasured benchmark numbers.
