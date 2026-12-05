# Ouroboros Mem

A zero-dependency, SQLite-backed memory core for agents: write governance,
conflict/version handling, authority/taint, retrieval ranking,
consolidation/forgetting/reflection, audit, and an optional semantic line.

The core uses only Python 3.11 stdlib + `sqlite3`. It can run as a local
Python library, an MCP stdio server, or a loopback-only REST service.

## Quick start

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
print(hits[0]["item"]["content"], hits[0]["breakdown"])
```

## MCP server

```bash
OURO_MEM_DB=data/memory.db python -m ouroboros_mem.mcp_server
```

MCP client configuration (standard stdio transport):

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

Tools include `memory_write`, `memory_query`, `memory_recall`,
`memory_update`, `memory_delete`, `memory_list`, `memory_schema`,
`memory_ingest`, `memory_graph`, `memory_export`, `memory_forget`,
`memory_stats`, and the provenance/effect tools.

## REST API

```bash
OURO_MEM_DB=data/memory.db python -m ouroboros_mem.rest --port 8765
```

Loopback only by default. For a non-loopback bind, a bearer token is required
via `OURO_MEM_REST_TOKEN`.

Endpoints: `GET /healthz`, `GET /v1/search`, `POST /v1/ingest`,
`POST /v1/write`, `GET/PATCH/DELETE /v1/items/{id}`, `GET /v1/jobs`,
`GET /v1/schema`, `GET /v1/export`.

## What is implemented

- **Write governance:** channel trust caps, derived-write gate (shadow by
  default), quarantine receipts, procedure admission, success-only method
  capture.
- **Structure/lifecycle:** protected identity zone, preference/belief
  counters, tier promotion, gravity ordering, host-driven job pump, dream
  consolidation, pre-retrieval skip receipts.
- **Semantic layer (opt-in):** host-injected embedder/extractor, SQLite
  float32 brute-force vectors, hybrid lexical/vector/structured/entity-graph
  retrieval, raw-first turn ingestion, entity graph, pages.
- **Measurement:** recall event ledger, delivered/used attribution,
  retrieval/write stats; benchmark adapter with a heldout gate.
- **Product surface:** MCP CRUD, loopback REST, JSONL/Markdown export,
  PII/secret scanning and redaction.

All new capabilities are default-off unless explicitly enabled.

## Tests

```bash
PYTHONPATH=src python -m pytest tests -q
```

## Docs

- [Design](docs/DESIGN.md)
- [Semantic layer architecture](docs/MEMORY_INTELLIGENCE_ARCHITECTURE.md)
- [Benchmark report](docs/BENCH_REPORT.md)
- [Hermes provider runbook](docs/HERMES_MEMORY_PROVIDER_RUNBOOK.md)
- [Boundary solutions](docs/BOUNDARY_PAPER_SOLUTIONS.md)
- [Enhancement roadmap](docs/ENHANCEMENT_ROADMAP.md)

## Scope

This repository contains only the memory core. It does not include the
orchestration/runtime of any host agent. Embeddings, extraction, and reranking
are injected by the host; the core never performs network or LLM calls.
