# Schema-Mem Borrowing — Results and Rollout

**Status:** implementation complete behind default-off flags. No production
default has changed.

**Source:** `arXiv:2612.03541`, *Schema-Mem: Structured and Evolving Memory for
Long-term Conversational Knowledge*.

## What landed

- fact-level `items.schema_unit` units with a host-supplied `Proposition` payload;
- auditable `schema_links` edges (`schema_link` / `supports` / `contradicts` /
  `updates` / `elaborates`);
- optional fifth retrieval channel (`schema_retrieval_enabled=False` by default);
- batched `schema_link_turn` / `schema_update_turn` jobs behind host adapters;
- versioned schema updates (successor + `valid_to`, never in-place content rewrite);
- LoCoMo/LongMemEval runner variants and schema-unit → raw evidence mapping;
- optional host-side OpenAI-compatible extractor/linker in `integrations/schema/`.

## Flags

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

## Measured gate

### Real-adapter smoke (LoCoMo, 10 turns)

A real host-side adapter (`qwen2.5-coder:7b` via local Ollama) and a real
`all-minilm` embedder were used on the first 10 turns of LoCoMo `conv-26`:

| arm | recall@5 | top1 | MRR | p50 | p95 | units |
|---|---:|---:|---:|---:|---:|---:|
| raw baseline | 0.50 | 0.00 | 0.25 | 7.53 ms | 8.07 ms | — |
| schema units | 1.00 | 0.50 | 0.625 | 31.98 ms | 53.25 ms | 4 |

This is **not a gate run**: only 4 cases (2 labeled), and the p95 ratio is
~6.6× baseline. The harness therefore returned `eligible=False` with
`recall@5 delta 95% CI 跨 0` and `p95 超过基线 2 倍`.

No standard-dataset full gate has been run in this workspace: the repository
does not contain LoCoMo or LongMemEval data, and a real schema adapter needs a
configured LLM endpoint. Therefore:

- **full-dataset recall@5 / p95 / eligible:** `NULL`
- **production default switch:** not proposed
- **production flags:** all off

The tests below prove the harness and mechanics; they are not a benchmark result.

## Commands

```bash
# all deterministic tests
PYTHONPATH="src;." python -m pytest tests -q

# LoCoMo schema arm (requires dataset + host adapter)
PYTHONPATH="src;." python scripts/bench_standard.py \
  --dataset locomo --path <locomo10.json> \
  --limit 10 --k 5 --n-boot 1000 \
  --schema-variant schema \
  --schema-extractor integrations.schema.openai_schema:OpenAISchemaExtractor \
  --schema-linker integrations.schema.openai_schema:OpenAISchemaLinker \
  --out locomo-schema.json --report locomo-schema.md

# LongMemEval schema arm
PYTHONPATH="src;." python scripts/bench_standard.py \
  --dataset longmemeval --path <longmemeval.json> \
  --limit 100 --k 5 --n-boot 1000 \
  --schema-variant schema \
  --schema-extractor integrations.schema.openai_schema:OpenAISchemaExtractor \
  --schema-linker integrations.schema.openai_schema:OpenAISchemaLinker \
  --out lme-schema.json --report lme-schema.md
```

Required environment for the adapter:

```text
OURO_SCHEMA_BASE_URL       default http://127.0.0.1:11434/v1
OURO_SCHEMA_MODEL          required
OURO_SCHEMA_API_KEY        optional
OURO_SCHEMA_PROMPT_VERSION default schema-v1
```

## Rollback

- Disable `schema_retrieval_enabled` to remove the fifth channel.
- Disable `schema_links_enabled` to stop new link jobs.
- Disable `schema_units_enabled` to stop new fact units.
- Disable `schema_update_enabled` to stop versioned update jobs.
- Existing `schema_units` and `schema_links` rows may remain; they are inert when
  the flags are off. No destructive migration is required.
