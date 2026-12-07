# E6 results — real embedding on LoCoMo

> Run date: 2026-12-07. Dataset: LoCoMo `locomo10.json` (10 conversations,
> 1,986 QA; 1,982 labeled, 4 unlabeled). Dataset is not committed.
> Measurement: retrieval-only, `k=5`; no answer generation. The same item
> database is used for baseline and hybrid in each sample, so the comparison is
> paired. Hybrid event recording is disabled (`record_event=False`).

## Protocol

- Each conversation is ingested into a fresh SQLite database; one turn = one item.
- Turn content is prefixed with a stable dialog ID to prevent content-hash dedupe
  from merging repeated utterances across sessions.
- Gold dialog IDs are mapped to internal item IDs after ingestion.
- Baseline: `MemoryCore.query()`. Experiment: `MemoryCore.query_hybrid_v2()`
  with a host-injected real embedder.
- Gate: 95% bootstrap CI lower bound > 0 for recall@5 delta, and hybrid p95
  <= 2× baseline p95. The gate is unchanged from E4.
- Latency includes the embedding HTTP call. A discarded warmup call loads the
  model before measurement; the first-call model load is not part of a case latency.

## Results

| model | dim | baseline recall@5 | hybrid recall@5 | delta | 95% CI | baseline p95 | hybrid p95 | p95 ratio | eligible |
|---|---:|---:|---:|---:|---|---:|---:|---:|:---:|
| `all-minilm` | 384 | 0.1924 | 0.3805 | +0.1881 | [0.1684, 0.2067] | 59.2 ms | 237.1 ms | 4.00 | **false** |
| `nomic-embed-text` (1-sample pilot, old runner) | 768 | 0.1815 | 0.4772 | +0.2957 | [0.2356, 0.3608] | 35.3 ms | 1301.6 ms | 36.8 | **false** |

Primary run: `all-minilm`, 10 samples / 1,982 labeled cases.

## Interpretation

The quality signal is real: the vector channel raises recall@5 by ~18 points
with a CI that does not cross zero. This is the first E6 evidence that the
semantic layer is useful rather than decorative.

The latency gate fails. `all-minilm` p95 is ~4× the lexical baseline; nomic is
much slower on this CPU-only local endpoint. A 2× p95 gate is stricter than the
current deployment path can satisfy, even with the faster model.

## Decision

**Keep `query_hybrid_v2` opt-in. Do not change the default.** The quality gain
does not override the latency gate, and changing the gate after seeing the
result would be a post-hoc threshold move.

Next options, in order:

1. **E6.1 performance:** reduce hybrid query latency (skip the structured scan
   when its channel is empty, cache per-query embeddings only where the host
   guarantees determinism, add an ANN index) and rerun the unchanged gate.
2. **Explicit latency budget:** if the product requirement is p95 <= 250 ms,
   write a new gate that includes an absolute budget, approve it before the next
   run, and report both old and new gates.
3. **Accept opt-in:** keep semantic retrieval as a per-host choice and do not
   make it the default.

The model comparison also shows a quality/speed trade-off: nomic has higher
recall on the one-sample pilot but is not deployable at this latency. A full
nomic run was not completed; the primary decision uses the full `all-minilm`
run.

## Reproduce

```bash
# Local Ollama; no dataset is committed
OURO_EMBED_MODEL=all-minilm OURO_EMBED_DIM=384 \
python scripts/bench_standard.py \
  --dataset locomo --path /path/to/locomo10.json \
  --limit 10 --k 5 --n-boot 1000 \
  --out /tmp/e6-locomo.json
```
