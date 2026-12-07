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

| run | baseline recall@5 | hybrid recall@5 | delta | 95% CI | baseline p95 | hybrid p95 | p95 ratio | eligible |
|---|---:|---:|---:|---|---:|---:|---:|:---:|
| E6 pre-optimization | 0.1924 | 0.3805 | +0.1881 | [0.1684, 0.2067] | 59.2 ms | 237.1 ms | 4.00 | **false** |
| E6.1 optimized, run 1 | 0.1915 | 0.3775 | +0.1860 | [0.1665, 0.2048] | 55.6 ms | 109.6 ms | 1.972 | **true** |
| E6.1 optimized, run 2 | 0.1921 | 0.3800 | +0.1879 | [0.1682, 0.2067] | 54.9 ms | 108.4 ms | 1.974 | **true** |
| `nomic-embed-text` (1-sample pilot, old runner) | 0.1815 | 0.4772 | +0.2957 | [0.2356, 0.3608] | 35.3 ms | 1301.6 ms | 36.8 | **false** |

Primary protocol: `all-minilm` (384 dims), 10 samples / 1,982 labeled cases.

## E6.1 performance changes

The pre-optimization hybrid spent ~140 ms of each query in the brute-force
vector search: every query re-fetched every `item_vectors` row, unpacked the
float32 blobs, and computed both vector norms. Three changes, with no ranking
formula change:

1. **Vector-row cache** — load and unpack the model's vectors once per index;
   any `upsert()`/`remove()` invalidates the cache.
2. **Precomputed norms + C-level dot loop** — store each vector's norm once and
   use `sum(map(operator.mul, query, vector))`; cosine math is unchanged.
3. **Structured-channel fast path** — skip the full item scan when the core has
   no structured payloads; the lexical query already scans the same items.
   The flag is `None` until the first query/write and becomes `True` on a
   structured write.

The gate is still `recall@5` CI and `p95 <= 2× baseline`; no threshold was
loosened after seeing the first result.

## Interpretation

The quality signal is real: the vector channel raises recall@5 by ~18.7 points
with a CI that does not cross zero. E6.1 removed most of the latency cost:

| phase | p50 | p95 | p95 ratio |
|---|---:|---:|---:|
| E6 pre-optimization | 169.4 ms | 237.1 ms | 4.00 |
| E6.1 optimized (run 2) | 88.5 ms | 108.4 ms | 1.974 |

The nomic pilot still shows a higher ceiling but is not deployable at this
latency: 0.4772 recall@5 vs 1,301.6 ms p95. A full nomic run was not completed.

## Decision

**Gate result: eligible=true after E6.1**, on two consecutive full LoCoMo runs.
Quality is stable at ~+18.7 recall@5 points with a CI that excludes zero, and
p95 is ~1.97× baseline.

**Provider default is still `use_hybrid_v2=False`.** “Eligible” means the
mechanism may be enabled by a host that has a real embedder; it does not mean
the default is flipped for every installation. Before flipping:

- re-run on the target host (CPU/GPU mix and model endpoint);
- confirm p95 stays under the host's latency budget;
- keep the lexical path as the fail-open fallback.

If the target host cannot reproduce the latency margin, keep hybrid opt-in and
do not change the gate.

## Staged rollout

The target host is configured for a 10% sampled rollout, not a global default:

```yaml
memory:
  ouroboros:
    use_hybrid_v2: true
    hybrid_sample_rate: 0.1
    embed_base_url: http://127.0.0.1:11434/v1
    embed_model: all-minilm
    embed_dim: 384
```

The provider records `mode=lexical|hybrid_v2` per prefetch, so
`provider_observability.py --days 7` can compare hit rate and p95 by arm. A
7-day review is scheduled; no default switch is made until the review has enough
`hybrid_v2` events and the target host confirms the latency budget.

## Reproduce

```bash
# Local Ollama; no dataset is committed
OURO_EMBED_MODEL=all-minilm OURO_EMBED_DIM=384 \
python scripts/bench_standard.py \
  --dataset locomo --path /path/to/locomo10.json \
  --limit 10 --k 5 --n-boot 1000 \
  --out /tmp/e6-locomo.json
```
