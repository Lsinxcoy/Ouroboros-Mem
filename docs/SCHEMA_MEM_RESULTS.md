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
  "schema_scan_max": 8,
  "schema_expand_seeds": 4,
  "schema_update_enabled": False,
  "schema_update_min_confidence": 0.7,
}
```

The last retrieval optimization adds a bigram inverted index, a unit/index
cache, SQL-side schema exclusion for raw channels, and bounded candidate/link
scanning. It is opt-in with the rest of the schema flags.

## Measured gate

### Full LoCoMo gate — deterministic turn extractor

This is a **full-dataset mechanism gate**, not an LLM-extraction-quality gate:
all 10 LoCoMo conversations, 5,882 turns, 1,986 QA cases (1,982 labeled),
real `all-minilm` embeddings. The schema extractor is a deterministic
one-proposition-per-turn adapter, so the measured delta isolates the schema
channel/units/linking path rather than a host LLM's extraction quality.

| arm | recall@5 | top1 | MRR | p50 | p95 | units |
|---|---:|---:|---:|---:|---:|---:|
| raw baseline | 0.19151 | 0.09637 | 0.13739 | 59.33 ms | 72.56 ms | — |
| schema units | 0.34290 | 0.18920 | 0.25762 | 134.79 ms | 167.39 ms | 5,882 |

Gate result:

```text
delta recall@5 = +0.15139
95% CI         = [0.13252, 0.16823]
n_pairs        = 1,982
p95 ratio      = 2.31×
eligible       = false
reason         = "p95 超过基线 2 倍"
```

This run uses the optimized schema channel (`schema_scan_max=8`,
`schema_expand_seeds=4`, cached index, SQL-side exclusion). It reduced p95
from 446.87 ms to 167.39 ms (~62% lower) and kept a large recall delta, but the
pre-registered p95 rule still fails. The optimization therefore does **not**
authorize a production default switch.

### Real-adapter smoke (LoCoMo, 10 turns)

A real host-side adapter (`qwen2.5-coder:7b` via local Ollama) and a real
`all-minilm` embedder were used on the first 10 turns of LoCoMo `conv-26`:

| arm | recall@5 | top1 | MRR | p50 | p95 | units |
|---|---:|---:|---:|---:|---:|---:|
| raw baseline | 0.50 | 0.00 | 0.25 | 7.53 ms | 8.07 ms | — |
| schema units | 1.00 | 0.50 | 0.625 | 31.98 ms | 53.25 ms | 4 |

This is **not a gate run**: only 4 cases (2 labeled), and the p95 ratio is
~6.6× baseline. The harness returned `eligible=False` with
`recall@5 delta 95% CI 跨 0` and `p95 超过基线 2 倍`.

A remote OpenAI-compatible adapter (`deepseek-v4-flash`) was also validated;
its 10-turn batch extraction took ~50 s, so a full 5,882-turn LLM run was not
feasible in this session.

### LongMemEval

The LongMemEval file was located and its loader is covered by tests. A
10-question deterministic smoke was run, not a full-dataset gate:

| arm | recall@5 | top1 | MRR | p50 | p95 | n |
|---|---:|---:|---:|---:|---:|---:|
| raw baseline | 0.05 | 0.00 | 0.02 | 6.45 ms | 7.75 ms | 10 |
| schema units | 0.25 | 0.00 | 0.145 | 38.55 ms | 48.29 ms | 10 |

```text
delta recall@5 = +0.200
95% CI         = [0.000, 0.400]
n_pairs        = 10
p95 ratio      = 6.23×
eligible       = false
reasons        = ["recall@5 delta 95% CI 跨 0",
                  "p95 超过基线 2 倍"]
```

This is an underpowered smoke, not a LongMemEval gate.

The full-data gate status is therefore:

- **LoCoMo full-data mechanical gate:** measured, `eligible=False` (above)
- **LoCoMo full-data LLM-quality gate:** not run
- **LongMemEval full-data gate:** not run; 10-question smoke only
- **production default switch:** not proposed
- **production flags:** all off

These results prove the harness and mechanics; they are not a production
benchmark claim.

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
