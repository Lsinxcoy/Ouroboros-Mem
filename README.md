<div align="center">
  <img src="assets/hero.svg" alt="Ouroboros Mem — governed memory for agents" width="100%">
</div>

<div align="center">

**Governed memory for agents that need to remember.**

[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-5EEAD4?style=flat-square&labelColor=0B1422)](https://www.python.org/)
[![Zero runtime dependencies](https://img.shields.io/badge/runtime%20deps-0-A78BFA?style=flat-square&labelColor=0B1422)](#design-invariants)
[![Tests](https://img.shields.io/badge/tests-570%20collected-34D399?style=flat-square&labelColor=0B1422)](#development)
[![CI](https://github.com/Lsinxcoy/Ouroboros-Mem/actions/workflows/tests.yml/badge.svg)](https://github.com/Lsinxcoy/Ouroboros-Mem/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-34D399?style=flat-square&labelColor=0B1422)](LICENSE)
[![MCP](https://img.shields.io/badge/MCP-stdio-60A5FA?style=flat-square&labelColor=0B1422)](#mcp-server)
[![SQLite](https://img.shields.io/badge/storage-SQLite-FBBF24?style=flat-square&labelColor=0B1422)](#architecture)

[English](README.md) · [中文](README.zh-CN.md) · [Design](docs/DESIGN.md) · [Benchmark](docs/BENCH_REPORT.md)

</div>

---

## Memory is not a vector bucket

Most "agent memory" projects start with embeddings and stop there. Ouroboros Mem
starts with the part that makes memory usable over time:

- **What is allowed in** — channel trust, derived-write admission, quarantine.
- **What is true** — authority, taint, conflict handling, version chains, provenance.
- **What comes back** — deterministic ranking, budgeted context assembly, measured recall.
- **What survives** — protected identity, preference/belief state, lifecycle receipts.

Semantic retrieval is an optional layer on top, not the foundation.

## Why Ouroboros Mem

|                     | Typical memory layer                | Ouroboros Mem                                                   |
| ------------------- | ----------------------------------- | --------------------------------------------------------------- |
| Write path          | append everything                   | governed write gate + channel trust + quarantine                 |
| Identity            | one more row                        | protected SELF zone, version-chain only                          |
| Conflicts           | last write wins                     | authority / taint / valid-time / supersedes chain                |
| Retrieval           | cosine top-k                        | lexical + vector + structured + entity graph, fused with RRF     |
| Measurement         | hit count                           | recall ledger, delivered attribution, heldout benchmark gate     |
| New capabilities    | on by default                       | opt-in, default-off, fail-open to lexical                        |
| Dependencies        | vector DB + framework + cloud SDK   | Python 3.11 stdlib + SQLite only                                 |

## Architecture

<div align="center">
  <img src="assets/architecture.svg" alt="Ouroboros Mem architecture — host, core, storage, surfaces" width="100%">
</div>

The host supplies understanding (embeddings, extraction, reranking). The core
supplies governance and determinism. SQLite is the only store. Surfaces expose
the same governed store through MCP, REST, a host provider, or a read-only
dashboard.

## What is implemented

| Layer | Capabilities |
| --- | --- |
| **Write governance** | channel trust caps, derived-write gate (`I(U≥τ)×[U×(S+β)]`), quarantine receipts, procedure admission, success-only method capture |
| **Structure & lifecycle** | protected identity zone, preference/belief counters, tier promotion, gravity ordering, host-driven job pump, dream consolidation, pre-retrieval skip receipts |
| **Semantic (opt-in)** | host-injected embedder/extractor, float32 SQLite vectors, hybrid retrieval, raw-first turn ingestion, entity graph, evidence-backed pages |
| **Measurement** | recall event ledger, delivered/used attribution, retrieval/write stats, benchmark adapter with a heldout gate |
| **Product surface** | MCP CRUD/schema/ingest/graph/export, loopback REST, JSONL/Markdown export, PII/secret redaction |

Every capability has a consumer, a test, a failure semantic, and a rollback.
New behavior is off unless explicitly enabled.

**Expansion retrieval (opt-in, SAG2-derived).** `query_expanded()` takes
first-pass hits, derives expansion terms, and recalls new ids without
replacing the first-pass order. Three borrowed mechanisms, all default-off
or backward-compatible:

- **Weighted expansion terms** (`expand_terms(..., seed_scores=...)`): SAG2's
  `(1+log tf)·idf·(1+context)·(0.5+0.5·seed/max)` weighting; `seed_scores=None`
  keeps the legacy `idf × seed_frequency` ranking.
- **Round-robin fetching + protected head**: multiple expansion terms are
  interleaved one hit at a time (a hot term cannot swallow every slot), and
  the first-pass head is stamped `breakdown["protected"]`.
- **Opt-in re-ranking** (`rerank_expanded=True` or slot `expansion_rerank`):
  the merged pool is re-sorted by fused score with the protected block pinned
  as a prefix and DPP diversity applied to the top 10 only. No second recall
  round, so the p95 gate methodology is unchanged.

The lexical-only path (`query(..., relevance_mode="bm25")`, no embedder
required) serves as the diagnostic comparison arm for those channels; it is
measured, not gated.

**Efficiency slots (opt-in, default off).** Three measured directions:

- `expansion_stats_cache`: fingerprint-invalidated `CorpusStats` cache for
  expansion (exact invalidation, measured −21% p50 on a 281-item fixture).
- `expansion_gate` (`{"enabled": true, "top1_min": …, "gap_min": …}`):
  skips the expansion stage only when the first-pass head is confident
  (score-distribution features recorded in `breakdown["gate"]` and an
  `expansion.gate` audit effect). The base query always runs; no fitted
  weights are shipped.
- `parallel_fetch`: reserved no-op. A barrier-start thread probe measured
  `sqlite3` contention errors on the shared single connection, so parallel
  per-term fetching stays disabled until the store gains per-thread
  connections (see `test_parallel_fetch_matches_serial`).

## Quickstart

```bash
git clone https://github.com/Lsinxcoy/Ouroboros-Mem.git
cd Ouroboros-Mem
python -m pip install -e .
python scripts/smoke.py
```

```python
from ouroboros_mem import MemoryCore

core = MemoryCore("data/memory.db")
core.write("semantic", "User prefers Python type hints",
           {"type": "interaction", "ref": "user:1", "trust": 0.9})

hits = core.query("Python type hints", k=3)
print(hits[0]["item"]["content"])
print(hits[0]["breakdown"])       # relevance / recency / importance / ...
```

### MCP server

```bash
OURO_MEM_DB=data/memory.db python -m ouroboros_mem.mcp_server
```

```jsonc
{
  "mcpServers": {
    "ouroboros-memory": {
      "command": "python",
      "args": ["-m", "ouroboros_mem.mcp_server"],
      "env": {"OURO_MEM_DB": "data/memory.db"}
    }
  }
}
```

Tools: `memory_write`, `memory_query`, `memory_recall`, `memory_update`,
`memory_delete`, `memory_list`, `memory_schema`, `memory_ingest`,
`memory_graph`, `memory_export`, `memory_forget`, `memory_stats`, plus
provenance and mechanism-effect tools.

### REST API

```bash
OURO_MEM_DB=data/memory.db python -m ouroboros_mem.rest --port 8765
```

Loopback only by default. Non-loopback binds require `OURO_MEM_REST_TOKEN`.

```text
GET    /healthz
GET    /v1/search?q=...
POST   /v1/ingest
POST   /v1/write
GET    /v1/items/{id}
PATCH  /v1/items/{id}
DELETE /v1/items/{id}
GET    /v1/jobs
GET    /v1/schema
GET    /v1/export?format=jsonl|markdown
```

## Design invariants

1. **Zero runtime dependencies.** Python 3.11 stdlib + `sqlite3`; no vector
   database, no framework, no cloud SDK.
2. **The core never calls an LLM or the network.** Embeddings, extraction and
   reranking are injected by the host; all semantic failures fail open to lexical.
3. **Single writer + transactions.** Every write goes through `MemoryCore.write()`;
   a bare `Store` cannot write without the writer token.
4. **Deterministic ordering.** Tie-break is always `score desc, item_id asc`.
5. **New capabilities default off.** Feature flags gate writes, jobs, extraction,
   vectors, pages and fusion.
6. **Deletion needs evidence.** No age-based eviction; SELF is never evicted;
   maintenance decisions are receipted.
7. **Measurement before capability.** A mechanism is not "landed" until a
   consumer, a test and an effect receipt exist.

## Measured, not claimed

The recall path writes a receipt per query: mode, hits, selected IDs, scores,
budget drops, and whether the delivered context was used. `retrieval_stats()`
returns `None` when the denominator is zero — never a fabricated zero.

The benchmark adapter compares `query()` with `query_hybrid_v2()` on a heldout
split and gates on a 95% bootstrap CI plus p95 latency. An internal sanity run
with a deterministic hash embedder produced:

| baseline recall@5 | hybrid v2 recall@5 | gate |
| ---: | ---: | :--- |
| 0.750 | 0.725 | **not eligible** |

So hybrid retrieval stays **opt-in**. A real embedding model plus a standard
heldout set is required before the default changes. See
[the benchmark report](docs/BENCH_REPORT.md).

## Status

| Milestone | Status |
| --- | --- |
| E0 measurement | implemented — recall ledger + delivered attribution |
| E1 write governance | implemented — trust, gate, quarantine, admission, receipts |
| E2 structure & lifecycle | implemented — SELF, belief, promotion, jobs, dream, pre-retrieval |
| E3 semantic line | implemented — opt-in vectors, extraction, entities, pages |
| E4 benchmark gate | implemented — heldout adapter; default switch rejected |
| E5 product surface | implemented — MCP CRUD, REST, export, redaction |
| E6 real embedding benchmark | implemented — +18.8 recall@5 on LoCoMo; p95 gate passed at 1.97×; staged rollout at 10% |
| E6.2 Schema-Mem borrowing | implemented — fact units, auditable links, opt-in channel, versioned updates, ablation harness; default off |

Not included yet: multi-tenant ACL, multimodal artifacts, graph page in the
dashboard.

## Docs

- [Design](docs/DESIGN.md)
- [Semantic layer architecture](docs/MEMORY_INTELLIGENCE_ARCHITECTURE.md)
- [Benchmark report](docs/BENCH_REPORT.md)
- [E6 real embedding benchmark](docs/E6_REAL_EMBEDDING_BENCH.md)
- [E6 results](docs/E6_RESULTS.md)
- [Schema-Mem borrowing results](docs/SCHEMA_MEM_RESULTS.md)
- [Hermes provider runbook](docs/HERMES_MEMORY_PROVIDER_RUNBOOK.md)
- [Boundary solutions](docs/BOUNDARY_PAPER_SOLUTIONS.md)
- [Enhancement roadmap](docs/ENHANCEMENT_ROADMAP.md)

## Development

```bash
PYTHONPATH="src;.;integrations" python -m pytest tests -q
```

On Windows use `;` in `PYTHONPATH` (not `:`), and include `.` + `integrations`:
tests import the host-injected adapters under `integrations/`, so `PYTHONPATH=src`
alone fails collection with `ModuleNotFoundError: integrations`. CI (3.11/3.12)
is authoritative for the badge count when local collection differs.

Concurrency probes assert the safety invariant only (no wrong data: completed
results are a full-length, duplicate-free subset of the serial result, order
free) — never error occurrence, exception-class allowlists, or strict order
equality, because timing and failure modes vary by runtime load and CPython version.

Rust-port parity: the Rust port (`E:/Ouroboros Mem pro`, PyO3 bridge) is checked
against this Python reference by `tests/parity_*.py` — each copies the DB twice
and calls the same method on both cores, comparing returned keys/ids/counts
(readonly 24, query 7, write-mutation 7, maintenance 8, C-group 52; all green).

```text
570 collected (567 passed, 3 skipped, 1 xpassed)
```

Repository layout:

```text
src/ouroboros_mem/
  api.py              MemoryCore — the only write/query entry point
  store.py            SQLite storage, writer token, transactions
  schema.py           additive DDL
  rules.py            authority, conflict, decay, retention
  retrieval.py        deterministic ranking and RRF
  measure.py          recall ledger
  writegate.py        channel trust, quarantine, derived gate
  lifecycle.py        gravity, SELF protection, maintenance
  jobs.py             idempotent job queue
  intelligence/       optional embedder/extractor/vector/entity/page layer
  recall/             16 recall modes
  mcp_server.py       MCP stdio server
  rest.py             loopback REST API
integrations/embeddings/  optional OpenAI-compatible embedder (host-side)
scripts/bench_standard.py standard LoCoMo/LongMemEval benchmark
tests/                570 tests
tests/parity_*.py     Rust-port parity probes (dual-copy, side-by-side compare)
assets/               hero, architecture, social preview
```

## Scope

This repository contains only the memory core. It does not include the runtime,
orchestration, connectors or UI of any host agent. Embeddings, extraction and
reranking are host responsibilities; the core remains deterministic, local-first
and auditable.

## License

MIT. See [LICENSE](LICENSE).
