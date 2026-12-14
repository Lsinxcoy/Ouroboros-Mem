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
| raw baseline | 0.18924 | 0.09586 | 0.13649 | 57.63 ms | 72.63 ms | — |
| schema units | 0.34454 | 0.18920 | 0.25801 | 111.52 ms | 144.44 ms | 5,882 |

Gate result:

```text
delta recall@5 = +0.15530
95% CI         = [0.13315, 0.17338]
n_pairs        = 1,982
p95 ratio      = 1.99×
eligible       = true
reason         = none
```

This run uses the optimized schema channel (`schema_scan_max=8`,
`schema_expand_seeds=4`, cached index, SQL-side exclusion) and the parallel
embedding/lexical fast path. It reduced p95 from 446.87 ms to 144.44 ms and
meets the pre-registered gates: positive 95% CI lower bound and p95 ≤ 2×
baseline.

**Caveat:** this is a full-dataset **mechanical** gate with a deterministic
one-proposition-per-turn extractor, not an LLM-extraction-quality gate.
Therefore it validates the channel/units/linking path and cost, not a
production-quality recall claim. The schema flags remain default-off; the
real-adapter full gate below is what decides a default switch, and it does
not pass the latency rule.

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
its 10-turn sequential batch extraction took ~50 s. With concurrent batches
(`concurrency=8`), a 419-turn sample completed in ~7.3 minutes.

### Real-adapter sample (LoCoMo conv-26, 419 turns)

Real `deepseek-v4-flash` extraction (`batch_size=10`, `concurrency=8`),
real `all-minilm` embedding, deterministic fake linker:

| arm | recall@5 | top1 | MRR | p50 | p95 | units |
|---|---:|---:|---:|---:|---:|---:|
| raw baseline | 0.17893 | 0.11675 | 0.14814 | 43.34 ms | 49.50 ms | — |
| schema units | 0.38706 | 0.27919 | 0.32124 | 160.26 ms | 266.02 ms | 1,519 |

```text
delta recall@5 = +0.20812
95% CI         = [0.14213, 0.28173]
n_pairs        = 197
p95 ratio      = 5.37×
eligible       = false
reason         = "p95 超过基线 2 倍"
```

The real extractor produces ~3.6 units per turn (1,519 units for 419 turns),
which is the dominant reason p95 rises from ~50 ms to ~266 ms on this sample.
The recall gain is positive and statistically non-trivial, but the pre-
registered latency gate fails; this sample does not authorize a production
switch.

### Real-adapter sample re-run after vector/lexical optimizations (conv-26)

After the vector pre-exclusion and light-hydrate optimizations, the same
real-adapter conv-26 sample was re-run end-to-end (1,527 units, 352 links):

| arm | recall@5 | top1 | MRR | p50 | p95 | units |
|---|---:|---:|---:|---:|---:|---:|
| raw baseline | 0.18401 | 0.11675 | 0.14975 | 40.31 ms | 51.16 ms | — |
| schema units | 0.36802 | 0.19289 | 0.26624 | 65.75 ms | 114.65 ms | 1,527 |

```text
delta recall@5 = +0.18401
95% CI         = [0.12056, 0.24450]
n_pairs        = 197
p95 ratio      = 2.24×
eligible       = false
reason         = "p95 超过基线 2 倍"
```

Component attribution on this corpus (100 warm queries): the schema channel
itself costs ~5–7 ms; the residual latency is the shared lexical/vector path
and first-query cache builds, not the schema channel. Two follow-up attempts
(item-only lexical levels + batched hydrate) were measured and reverted: on
this corpus they were slower than the full-row path because most hits are
raw rows with no `structured` payload, so per-hit hydration cost more than
the decode it saved. The gate still does not pass; no production switch is
authorized, and the full real-adapter gate has not been re-run.

### Real-adapter sample re-run after batched lookups + warmup (conv-26)

After batching conflict/hydrate lookups, keeping the hybrid lexical scan
lightweight, and warming per-core caches before timing, the same persisted
conv-26 corpus was re-evaluated (extraction frozen; 1,527 units):

| arm | recall@5 | top1 | MRR | p50 | p95 | units |
|---|---:|---:|---:|---:|---:|---:|
| raw baseline | 0.18401 | 0.11675 | 0.14975 | 26.98 ms | 43.62 ms | — |
| schema units | 0.36802 | 0.19289 | 0.26624 | 62.58 ms | 116.95 ms | 1,527 |

```text
delta recall@5 = +0.18401
95% CI         = [0.12056, 0.24450]
n_pairs        = 197
p95 ratio      = 2.68×
eligible       = false
reason         = "p95 超过基线 2 倍"
```

Recall is unchanged (the optimizations are ranking-neutral); the ratio stays
above 2× mainly because the warm baseline also got faster. Stage attribution
on the same corpus: lexical ~43 ms/query, embed HTTP ~31 ms (overlapped),
vector search ~11 ms, schema channel ~6 ms steady-state. The remaining
hybrid increment over the lexical baseline is embedding/vector/schema plus
tail variance, not the schema channel alone. Gate still fails; flags stay
off and the full real-adapter gate remains unre-run.

### Persistent embedding connection (conv-26, ranking-neutral)

The host embedder adapter now reuses one keep-alive HTTP connection
across calls (thread-safe; stale connections dropped and retried;
idempotent `close()`). Re-measuring the same persisted corpus:

| arm | recall@5 | top1 | MRR | p50 | p95 | units |
|---|---:|---:|---:|---:|---:|---:|
| raw baseline | 0.17893 | 0.11675 | 0.14729 | 38.71 ms | 48.73 ms | — |
| schema units | 0.37310 | 0.19289 | 0.26751 | 61.87 ms | 111.58 ms | 1,527 |

```text
delta recall@5 = +0.19416
95% CI         = [0.13071, 0.25465]
n_pairs        = 197
p95 ratio      = 2.29×
eligible       = false
reason         = "p95 超过基线 2 倍"
```

Joint per-query attribution: once embedding is overlapped with the
lexical scan, the non-embedding remainder is ~43 ms p50 / ~49 ms p95 —
the schema-channel-visible increment is small; the residual ratio is
dominated by embedding tail variance on the local endpoint, not by
the schema channel. Gate still fails (2.29× > 2×); flags stay off.

### Hybrid floor vs schema channel (conv-26 persisted corpus)

To separate the shared hybrid cost from the schema channel itself, the
same corpus was timed three ways (warm, same 199 queries; note the
schema-off arm scans all 1,946 rows including schema units, so its
p95 of ~373 ms is a full-scan artifact of that arm, not the production
hybrid floor):

| arm | p50 | p95 |
|---|---:|---:|
| lexical `query()` baseline | 34.99 ms | 46.22 ms |
| hybrid, `use_schema=False` (full scan) | 317.72 ms | 372.74 ms |
| hybrid, `use_schema=True` (schema excluded from raw channels) | 57.99 ms | 68.53 ms |

The schema arm is faster than the schema-off hybrid because enabling
the schema channel SQL-excludes schema units from the lexical/structured/
vector scans (`scan_filters={"schema_unit": 0}`) and skips the structured
full scan — the 1,946-row corpus costs less than the full scan it
replaces. The gate re-run on the same persisted corpus confirms this
end-to-end:

| arm | recall@5 | top1 | MRR | p50 | p95 | units |
|---|---:|---:|---:|---:|---:|---:|
| raw baseline | 0.17893 | 0.11675 | 0.14729 | 35.34 ms | 45.38 ms | — |
| schema units | 0.37310 | 0.19289 | 0.26751 | 60.14 ms | 77.92 ms | 1,527 |

```text
delta recall@5 = +0.19416
95% CI         = [0.13071, 0.25465]
n_pairs        = 197
p95 ratio      = 1.72×
eligible       = true
reason         = none
```

This is the persisted-corpus (extraction-frozen) single-sample gate.
It satisfies the pre-registered 2× rule measured under warm conditions,
but it is still one conversation (`conv-26`, n_pairs=197) with a frozen
extraction; the full real-adapter 10-conversation gate has not been
re-run and the production flags remain default-off. Run-to-run
variance exists (2.51× fresh-extraction run vs 1.72× here), so the
full gate must still pass before any default switch is considered.

### Real-adapter full LoCoMo gate — LLM quality

All 10 LoCoMo conversations, 5,882 turns, 1,986 QA cases (1,982 labeled).
Extractor: remote `deepseek-v4-flash` via `OpenAISchemaExtractor`
(`batch_size=10`, `concurrency=8`, timeout 180 s, retries 1). Linker:
deterministic fake linker (shared-keyword linking), 5,192.54 s wall clock
including extraction. Embedder: real `all-minilm` (384d).

| arm | recall@5 | top1 | MRR | p50 | p95 |
|---|---:|---:|---:|---:|---:|
| raw baseline | 0.19126 | 0.09637 | 0.13714 | 56.23 ms | 79.73 ms |
| schema units | 0.38731 | 0.26488 | 0.32310 | 184.88 ms | 283.17 ms |

```text
delta recall@5 = +0.19606
95% CI         = [0.17728, 0.21770]
n_pairs        = 1,982
p95 ratio      = 3.55×
eligible       = false
reason         = "p95 超过基线 2 倍"
```

The real-extractor quality result is therefore a split decision:

- **Recall gate:** pass. `delta recall@5 = +0.19606`, 95% CI lower bound
  0.17728 &gt; 0.
- **Latency gate:** fail. p95 283.17 ms vs 79.73 ms baseline (3.55×), above
  the pre-registered 2× limit.
- **Consequence:** keep all schema flags default-off. This full result does
  **not** authorize a production default switch.

By comparison, the mechanical gate (one proposition per turn) passed with
p95 ratio 1.99×. The difference is extractor multiplicity: the real model
creates several units per turn, so the schema corpus the channel scans is
much larger, and that cost shows up in query p95. Further work would need to
reduce that corpus/query cost without relaxing the 2× rule after the fact.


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

- **LoCoMo full-data mechanical gate:** measured, `eligible=True` (above)
- **LoCoMo full-data LLM-quality gate:** measured, `eligible=False`
  (recall gate pass, p95 gate fail; above)
- **LongMemEval full-data gate:** not run; 10-question smoke only
- **production default switch:** not proposed
- **production flags:** all off

These results prove the harness and mechanics; they are not a production
benchmark claim.

## Full gate — 10 samples, real extraction (eco)

Run finished 2026-12-11 00:14. Corpus: LoCoMo 10 conversations, 5,882
turns, 1,986 QA (1,982 labeled). The earlier `deepseek-v4-flash` quota was
exhausted partway through a prior attempt; the gate was restarted from
scratch under one extraction model, so this run is internally consistent:

```text
extractor     deepseek-v4.1-flash-eco @ amr-link.open-design.ai
linker        FakeSchemaLinker (isolates the extractor variable)
embedder      all-minilm 384d (local)
```

| metric | baseline | schema |
|---|---:|---:|
| top1 | 0.09839 | 0.17608 |
| recall@5 | 0.19126 | 0.34459 |
| MRR | 0.13876 | 0.25076 |
| context_tokens | 700,811 | 503,354 |
| p50 | 43.41 ms | 79.47 ms |
| p95 | 54.86 ms | 109.39 ms |
| db_bytes | 27.1 MB | 95.7 MB |

```text
delta recall@5 = +0.15333
95% CI         = [0.13199, 0.17330]
n_pairs        = 1,982
p95 ratio      = 1.994
eligible       = true
```

- Extraction yield: **15,236 schema units, 3,797 schema links** over 5,882
  turns (2.3–2.9 units/turn; no sample collapsed).
- `extractor_error`: `SchemaAdapterError: schema endpoint HTTP 524` — at
  least one extraction call failed (the adapter exposes only the last
  error, not a count). Failed turns yield fewer units, so the schema
  arm's recall is a **lower bound**; the gate passed carrying that
  handicap.
- The p95 ratio **1.994** sits 0.3% under the pre-registered 2× rule —
  a razor-thin pass inside run-to-run noise. A repeat run could flip it;
  treat it as "passed by a hair", not as a comfortable margin.
- Per-sample: 7/10 eligible. conv-26 (2.61×) and conv-43 (2.33×) fail the
  p95 rule; conv-44 fails the CI rule (`[-0.017, 0.149]`).
- Runtime: 13,590 s (~3.8 h).

Caveats: this full run is eco-extracted; the earlier conv-26 single-sample
numbers used v4-flash extraction and are **not directly comparable**.
Flags stay off; no default switch is proposed.

## Muse repeat runs — two consecutive full gates

Two back-to-back full gates with a different extractor
(`muse-ember-1.1-free` via opencode-go, OpenAI SDK transport with the
`x-opencode-session` header), same corpus, same linker, same embedder.
The launcher is kept out of the repo (measurement scaffolding).

| run | delta recall@5 | 95% CI | p95 ratio | per-sample eligible | units / links | extractor error |
|---|---:|---|---:|---:|---|---|
| eco | +0.15333 | [0.13199, 0.17330] | 1.994 | 7/10 | 15,236 / 3,797 | HTTP 524 |
| muse #1 | +0.15249 | [0.13094, 0.17223] | 1.815 | 7/10 | 16,854 / 4,229 | none |
| muse #2 | +0.15810 | [0.13622, 0.17794] | 1.938 | 3/10 | 15,581 / 3,759 | JSONDecodeError |

Both muse rounds pass the pre-registered gate. The recall gain replicates
across extractor models (delta ≈ 0.152–0.158 in all three runs), so the
effect is not specific to the eco extractor.

What is **not** stable:

- **Per-sample eligibility** swings 7/10 → 3/10 between identical muse
  rounds. The schema-arm recall is nearly identical across rounds
  (e.g. conv-41 0.3914 in both; conv-43 0.4168 in both); the swing is
  driven by retrieval p95 noise (baseline p95 60.2 → 72.8 ms, schema
  109.3 → 141.1 ms). At this latency scale the per-sample gate is too
  noisy to be a decision unit; the aggregate gate is.
- The p95 ratio stays near the 2× line (1.815 / 1.938 / 1.994) and is
  machine-load sensitive. It passes, but not with a stable margin.
- Extraction reliability is not solved: eco lost calls to HTTP 524, muse
  #2 hit one malformed JSON response. In muse #2 conv-42 fell to 433
  units (vs 1,721 in run #1) yet its recall was unchanged (0.3344 vs
  0.3274), so the damage was masked by redundancy — not a reason to
  ignore the failure path.

Conclusion: the mechanism's recall advantage is reproducible across
extractor models; its latency gate passes repeatedly but narrowly. Flags
stay off; a production switch would first need extraction-failure
handling and a latency margin that survives machine noise.

## Latency decomposition — conv-26 persisted corpus

Per-query joint measurement on the persisted conv-26 corpus (199 cases,
`all-minilm` 384d over a warm persistent connection), 2026-12-11. Each
query records total time and the time spent inside `embedder.embed`.

| arm | p50 ms | p95 ms | mean ms |
|---|---:|---:|---:|
| lexical baseline (`query`) | 33.27 | 39.98 | 33.91 |
| schema hybrid total | 58.43 | 96.84 | 62.90 |
| embedding call inside total | 21.71 | 67.62 | 30.11 |
| remainder (total − embed) | 33.37 | 45.26 | 32.78 |

Slowest queries are embed-dominated: 272.06 ms total with 252.98 ms in
embed and 19.08 ms remainder; 142.16 / 122.24 / 19.92; 122.77 / 104.33 /
18.45. Regime split: `embed ≤ 40 ms` (172 queries) p95 69.81 ms;
`embed > 40 ms` (27 queries) p95 142.16 ms.

Reading: the schema channel and fusion add ~5 ms at p95 over the lexical
baseline (45.26 vs 39.98); the ratio is driven by the external embedding
call's tail, not by schema-channel code. There is no schema-code
optimization left that moves the gate materially — the lever is the
embedding endpoint/host (model placement, CPU contention), not another
scan tweak. A `p95 ≤ 1.5×` target is not reachable by code changes on
this host.

## Pre-registered stability protocol — rounds 3–5

Registered **before** the runs, on 2026-12-11, and not changed after
seeing results.

- Question: is the p95 ratio stable under the **same** extractor after
  extraction-failure repair and per-sample checkpointing? (Rounds 1–2
  used the older harness; they are context, not part of the decision.)
- Runs: three additional full LoCoMo gates, extractor
  `muse-ember-1.1-free`, concurrency 6, timeout 180 s, retries 2, same
  corpus/linker/embedder as rounds 1–2. Each run must record
  `extractor_model`, `extractor_stats`, `extractor_error`.
- Decision rule:
  1. all three runs `eligible=true`;
  2. `delta recall@5` 95% CI lower bound > 0 in each run;
  3. median p95 ratio across the three runs ≤ **1.8** and maximum ≤ **2.0**;
  4. failed-call rate `(errors + parse_failures) / calls` ≤ **1%** in each
     run; a run above 1% is reported as `degraded` and cannot count toward
     the three.
- If the rule fails: no production switch; the next step is embedding
  endpoint/host work, not a threshold change or a smaller schema scan cap.

### Outcome — rule **not met** (2026-12-11)

| run | delta | CI low | p95 ratio | eligible | units / links | failed calls |
|---|---:|---:|---:|---|---:|---:|
| #3 | +0.15308 | 0.13232 | 2.0172 | false | 16,816 / 4,190 | 0 / 592 |
| #4 | +0.15854 | 0.13732 | 2.1012 | false | 17,010 / 4,160 | 0 / 593 |
| #5 | +0.15501 | 0.13325 | 1.7560 | true | 16,892 / 4,169 | 0 / 592 |

- Rule 1 **fails**: runs #3 and #4 exceed the 2× p95 line (median 2.0172,
  maximum 2.1012; rule 3 also fails).
- Rules 2 and 4 **pass**: every CI lower bound > 0; failed-call rate 0% in
  all three runs (JSON repair retry kept a malformed reply from dropping
  units; no run is `degraded`).
- The recall gain remains stable (delta 0.153–0.159). The failure is
  latency only, and it straddles the line: ratios across all five muse-era
  measurements are 1.815 / 1.938 / 1.994 (eco) / 2.0172 / 2.1012.
- Per-sample eligibility stays unstable (4/10, 2/10, 5/10), again driven by
  retrieval p95 variance, not recall.

**Decision: no production switch.** The pre-registered path forward is
embedding endpoint/host work; the gate threshold is unchanged. Flags stay
off.

## Endpoint remediation plan — E1/E2/E3 (registered 2026-12-11)

Measured after the rounds 3–5 outcome (same persisted result JSONs):

- All six full-gate rounds used embedder `all-minilm` (dim 384); the
  `smollm3` `keep_alive` rejection seen in probing was a non-embedding
  model residual and is unrelated to the gate rounds.
- Experiment-arm p50 (66.9–92.7 ms) exceeds baseline p50 (37.0–51.2 ms)
  by ~30–40 ms **per query on average** — a steady-state cost, not only
  cold-load tail (cold load explains the >80 ms mass, 28–81%, and the p95
  straddle across 2×).
- Ollama native `/api/embed` with integer `keep_alive: -1` pins the model
  (`ollama ps` → `UNTIL Forever`); the string `"-1"` is rejected
  (`time: missing unit in duration "-1"`). The adapter's `from_env`
  converts numeric strings to int, but direct construction with
  `keep_alive="-1"` sent the string verbatim — a silent no-op pin.

Plan (fixed order, thresholds unchanged):

- **E1**: normalize `keep_alive` in the adapter constructor (numeric
  string → int) so every construction path pins; document the env var.
- **E2**: warm-state decomposition on the persisted conv-26 corpus:
  embed-call time vs remainder for baseline and schema arms; locate the
  steady ~30–40 ms experiment-arm delta.
- **E3**: three fresh full-gate runs under the pre-registered rule above
  (median ≤ 1.8, max ≤ 2.0, CI lower > 0, failed rate ≤ 1%). Pass →
  enable schema flags in production config; fail → flags stay off and
  the next step is host work, not a smaller scan cap.

E2 outcome (warm-state decomposition on the persisted profile pair,
`ourob-profile-1q6fu8gq/sample.db.{baseline,schema}`, 72 queries/arm,
model pinned): baseline arm p50 39.3 ms / p95 47.2 ms; schema arm p50
41.0 ms / p95 53.8 ms; `embed()` alone p50 13.6 ms. **In warm state the
schema channel adds ~2 ms, not ~30–40 ms.** The steady-state delta seen
in the six gate rounds is therefore runtime interference at the endpoint
(cold reloads / contention), the very thing the integer pin removes.
E3 runs under the pin; if interference persists at the same rate the
verdict is unchanged and flags stay off.

E3 outcome (three fresh rounds under the pin, `muse-ember-1.1-free`
extractor, 1982 labeled pairs each, failed rate 0.000 in all rounds):
round1 p95_ratio 2.2053 (delta 0.1560, CI [0.1348, 0.1758]); round2
2.0838 (delta 0.1528, CI [0.1310, 0.1727]); round3 2.4419 (delta
0.1559, CI [0.1340, 0.1763]). **Median 2.2053 > 1.8, max 2.4419 > 2.0 —
rule NOT met.** Recall side is stable (delta ≈ 0.155, CI lower bounds
0.131–0.135); the latency side did not improve under the pin, so the
interference is not cold reload. Flags stay off; no production switch.
Next step is host/gate-runtime diagnosis (concurrent load on the shared
endpoint during extraction), not threshold changes.

Diagnosis (2026-12-12, same persisted profile pair, model pinned, exact
gate config): quiet-state decomposition of the two arms — baseline wall
p50 38.3 ms / p95 48.7 ms, schema arm p50 40.6 ms / p95 51.9 ms; embed
call counts 1.00 per query on both arms; embed p50 identical (15.3 ms).
Endpoint concurrency probe: 1 thread p50 14.7 ms → 3 threads 42.3 ms →
6 threads 84.3 ms, i.e. the shared Ollama instance serializes embedding
work. Gate-side structure rules out the obvious suspects: extraction
(concurrency 6, remote opencode-go chat) and timed queries are strictly
sequential phases; timing is symmetric (`query_hybrid_v2` wall clock).
Per-sample E3 latencies show the experiment-arm delta growing with
sample size (conv-26/30 ratios 1.55–1.77; the largest samples
2.2–3.2), which the quiet-state probes do not reproduce — the gate
environment itself (long-lived process, many samples back to back,
system load during the hours-long run) inflates the experiment arm in
a way isolated probes cannot. **Conclusion: the ~33 ms experiment-arm
delta in E3 is environment, not schema cost; the schema channel costs
~2–5 ms at gate scale.** The gate rule stays unchanged; re-running E3
under a quiet host (or moving the embedder to a dedicated endpoint) is
the remaining path to a pass — not a code change to retrieval.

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

## Strengthening landing S1–S7 (2026-12-12)

Paper-grounded strengthening plan landed in seven slices. Basis split is kept
in `docs/STRENGTHENING_PLAN.md` (paper layer vs engineering layer); plan file
`docs/superpowers/plans/2026-12-12-strengthening-landing.md`.

| Slice | Mechanism | Default | Evidence |
|---|---|---|---|
| S1 | EVAF dual-factor write admission (`admission.py`) + provider junk/receipt filters | `write_admission_enabled=False` | `test_write_admission.py` 9 tests; mutation (threshold→0) red |
| S2 | utility helpful-rate aggregation + ranking multiplier + HM melt + distribution | `utility_in_ranking=False` | `test_utility_loop.py` 6 tests; mutation (melt removed) red |
| S3 | global consume chain (W4-homolog) + `recall_mode_stats` | always-on consume write (fail-open) | `test_global_consume.py` 3 tests; mutation red |
| S4 | schema preflight probe (endpoint gate p50>30ms → defer, three-arm quiet decomposition) | n/a (script, no flags) | `scripts/schema_preflight.py` compiles; no flag flips |
| S5 | fitness probabilistic retirement + nogood `(A,scope,r)` + scope-checked restore + conflict-gated consolidate | `episodic_consolidation_enabled=False` | `test_library_health.py` 5 tests |
| S6 | registry-restore autouse fixture; dev-command/invariant docs | n/a | pollution-order suite green |
| S7 | read-only export dump | `export_enabled=False` | `test_export_dump.py` 2 tests |

Full suite after landing: **455 passed, 3 skipped** (baseline 430; +25 tests).
Gate thresholds and schema flag defaults unchanged. Remaining: regenerate
`assets/social-preview.png` badge count (binary asset, tracked separately).

## E3-preflight batch (2026-12-12, user-stopped after round 1)

Preflight (30 queries, persisted pair):
- endpoint 1-thread p50 20.3ms (gate 30ms pass), p95 153ms (tail = shared-endpoint load);
  concurrency 3→58ms, 6→113ms (Ollama serialization).
- three-arm: lexical p50 30.1/p95 33.2; hybrid-off 30.3/35.1; hybrid-on 33.7/42.8
  → ratio 1.12x (p50) / 1.29x (p95).

E3 round 1 (full, muse-ember-1.1-free, keep_alive=-1):
- baseline recall@5 0.1921, p50 39.3ms, p95 48.4ms, tokens 700090
- experiment recall@5 0.3456, p50 72.4ms, p95 109.5ms, tokens 502416
- gate: delta +0.1535, CI95 [0.1317, 0.1731] (>0 pass), p95_ratio 2.2615, eligible=false

Rounds 2-3 aborted by user (max already >2.0 after round 1; continuing would
burn extractor quota without changing the verdict). Flags remain OFF.
Diagnosis stands: schema channel cost is small (preflight ratio 1.12x);
full-gate ratio is dominated by endpoint contention during the timed window
(extraction concurrency=6 squeezes the shared embed endpoint). Root-cause
hunt continues; no threshold change, no extra rounds.

## Recall repair probe (2026-12-13, gray2)

> 定位：机制探针，非判门。2 个 LoCoMo 样本、302 labeled cases、临时库 840 items、无 schema_links；
> 数字只证明“标记生效 + 候选增益方向”，不可与预注册门数值混比。schema flags 与 ivf_nprobe 维持关停。

| mode | recall@5 | recall@32 | base_outside_gain | p50 (ms) | degraded_n |
|---|---:|---:|---:|---:|---:|
| adaptive | 0.2718 | 0.4781 | 4 | 84.7 | 234 |
| beam | 0.3140 | 0.4781 | 21 | 85.2 | 0 |
| by_query | 0.2850 | 0.4781 | 4 | 84.5 | 0 |
| causal | 0.1244 | 0.3522 | 1 | 59.3 | 302 |
| confident | 0.2850 | 0.4781 | 4 | 86.7 | 0 |
| decay | 0.2850 | 0.4781 | 4 | 86.4 | 0 |
| diverse | 0.2884 | 0.4781 | 25 | 141.4 | 0 |
| evidence | 0.2850 | 0.4781 | 4 | 84.1 | 302 |
| four_network (view) | 0.0044 | 0.0342 | 1 | 113.8 | 0 |
| generative | 0.2850 | 0.4781 | 4 | 87.5 | 302 |
| global (view) | 0.0033 | 0.0585 | 1 | 29.8 | 0 |
| goal_directed | 0.2850 | 0.4781 | 4 | 85.3 | 302 |
| hela | 0.1244 | 0.3522 | 1 | 59.5 | 302 |
| iterative | 0.2850 | 0.4781 | 4 | 86.0 | 302 |
| memory_v2 | 0.2850 | 0.4781 | 4 | 84.5 | 302 |
| state_grounded | 0.2850 | 0.4781 | 4 | 85.5 | 302 |

读法：① `beam`（outside_gain=21）与 `diverse`（25）相对 by_query 有真实候选外增益，recall@5 同步更高；② `causal/hela` 在无图边库上 302/302 degraded，是 F1/F2 标记生效的证据，不是回归；③ `iterative` p50 由 164.9ms 降至 86.0ms（指纹缓存），但 degraded=302 表示该样本上没有新增候选；④ `global/four_network` 为视图行，退出 recall 竞速。

## View-layer repair (2026-12-13, G/N)

> 定位：把 global/four_network 从“同级策略表”纠回视图层。算法本体未动（全局五路 RRF / 四系 Global+RRF 逐字保留）。
> 修复面：契约标记、调用面、写入面。全部新增行为默认关或 fail-open；预注册门阈值与 schema flags 不变。

| 项 | 内容 | 判据 |
|---|---|---|
| G1 | `global` meta 补 `view_only=True` + `activation.routes`，与 four_network 对齐 | `test_recall_view_contract` 绿 |
| G2 | tier 双轨契约钉住（`items.tier` ∈ {long,short,archived}，区别于 `memory_tier`） | 契约测试绿 |
| G3 | provider `prefetch` 空/空白查询显式走 global 视图位；非空路径逐字不变 | `test_provider_global_view` 绿 |
| N1 | `library_health` 周报增 `four_network_counts` 四系只读计数（轻量消费面） | 子进程周报含四系键 |
| N2 | 强 experience 信号词（经历/亲历等）在写入时优先落 experience 系，procedure 短路保留 | `test_network_tagging` 绿 |
| N3 | 自动路由永不选 four_network 回归测试钉死（源码断言 + 四档行为断言） | 绿 |

生产分布复核（修复时点）：`recall_events` by_query 203 / hybrid_v2 19；network 分布 episodic 283 / experience 11 / procedural 66 / semantic 80（N2 后新写入 experience 占比预期上升，存量不回填）。

未做（单独立项见后续讨论）：reflect/plan/execute 正统闭环（SYNTHEX `act_reflect_mixin.py:2447` B7 G01 已有消费端，本仓无）；`NETWORKS.experience` 是否更名 `working` 对齐 CoALA（涉 taxonomy 全量迁移）。

## Reflect-plan loop (2026-12-13, R1–R4)

> 定位：补 reflect→plan→execute 正统闭环（机制移植，不搬 SYNTHEX 形态）。
> 论文判据 P1–P10 见 `docs/superpowers/specs/2026-12-13-reflect-plan-loop-spec.md`；工程判断逐条标 `[工程]`。
> 全部槽默认关、关时逐字不变；零 LLM、零新表；与 schema flags / ivf_nprobe / 预注册门正交。

| 项 | 内容 | 判据 |
|---|---|---|
| R1 | `reflect_network` 四探针（主题词频/矛盾/跨网统计/高重要性合成）经 `reflect()` 模板落 `reflective` 条，来源链与 `reflect_budget` 复用 | `test_reflect_network` 3 夹具绿 |
| R2 | `plan_from_reflections` 提案（3 变体）→评估打分→选最优 1 条落 `working_state.state.plans`，带 `from_step` | `test_plan_from_reflections` 3 夹具绿 |
| R3 | provider `sync_turn` 尾巴开槽触发 reflect+plan，冷却 `reflect_cooldown_s=3600`，fail-open | `test_provider_reflect_plan` 2 夹具绿 |
| R4 | `execute_plan` 状态机 pending→executing→done，逐条落 episodic 证据（不碰 procedure，P8）；新反思到达重规划未完成步（P4） | `test_plan_execute` 4 夹具绿 |

移植中修正的两个真缺陷（本地口径）：
1. 中文主题提取：SYNTHEX 按空格 split 对中文失效（整串一词、词频恒 1），改 2-gram，与既有 bigram 通道同口径。
2. 矛盾探针否定判断：2-gram 吞掉「不必」整词，单字否定集在 token 上恒不匹配，改原文子串匹配。

全量：**528 passed, 3 skipped**（基线 516，新增 12 测）。未做（另案）：LLM 版反思/规划；`NETWORKS.experience` 改名对齐 CoALA 判据 1；开槽灰度（`goal_directed grounded` 对照）——生产槽位维持关停，待分布证据再议。

### R4b goal grounding 回填（灰度对照抓到的真断点）

灰度两臂对照（槽关 vs R1–R4 槽开）抓到 `goal_directed` 恒 `goal_no_match` 的真因（与 spec §5 预期一致，真实信号是 `activation.transform_applied`+`matched`，不是我先前写错的 `grounded` 键名）：
execute 证据条的 `structured.goal` 缺失（只在 `plan_goal` 键下）→ `_goal()` 整串匹配恒空。
修写入面：证据条 structured 补 `goal=计划.goal`，`goal_directed` 匹配逻辑不变（`goal_directed.py:45`）。

深挖又抓到第二个真断点：execute 用 `type="plan_execution"` 写入的条 authority 落 `unknown`（`rules.py authority_of` 三集合都不含该 type），被 `rows_for` 的 safe 过滤（`authority != 'unknown'`）全滤——计划证据永远召不回。修治理层：`plan_execution` 加入 `_INFERRED_TYPES`（系统自生成=推断类，correct use `authority_of` 语义）。

验证：`test_plan_goal_grounding` 绿（证据条 structured.goal 落库 + `matched>=1` + `transform_applied=True`）；全量 **529 passed**。

### 路线②启动（recall_auto_context 开槽攒分布，2026-12-13 晚）

- config 经 `hermes config set memory.ouroboros.recall_auto_context true` 写入（`config.yaml:377`；直接 patch 被 Hermes 安全策略拒绝，走官方 CLI），回读确认。R 四槽（reflect_plan_loop/reflect_network_enabled/plan_enabled/plan_execute_enabled）保持关停、无键。
- gateway 重启验证：新进程 PID 29456 创建 20:33:16（晚于 config 写入 20:15:41），provider pyc 20:40:37 重生成——新代码确已加载。
- 重启后首查台账：total 234（重启前 233）、helpful 17（前 16）、mode 仍 recall:by_query 211 + hybrid_v2 23——自动路由五档中普通查询无 goal/session 时落 by_query 兜底是预期行为，需真实流量积累才分流出 goal_directed/state_grounded 行。
- 后续判据（不变）：helpful ≥20 且 by_actual_source 出现非 by_query 分布稳定后，再开 R 四槽；攒分布期不动生产 config。

### 全档投产 S1–S4（2026-12-13 晚，spec `2026-12-13-all-recall-tiers-production-spec.md`）

| 步 | 内容 | 判据 |
|---|---|---|
| S1 | iterative 触发口径中英混排（`_long_query` + 槽 `iterative_long_min`，关槽逐字现行） | `test_iterative_trigger` 4 夹具绿 |
| S2 | provider `sync_turn` 触碰建行（`ws_touch_on_turn`，只写时间戳不写 goal、state 合并防覆盖） | `test_provider_ws_touch` 3 夹具绿 |
| S3a | 透传补独缺 `plan_execute_enabled` 键（四键齐全断言） | `test_provider_passthrough_loop` 绿 |
| S3b | 生产 config 开五键+`iterative_long_min=8`（用户拍板全部打开，`hermes config set`，待重启生效） | config 回读 377–383 行 |
| S4 | 16 档显式可达性验收（临时库）：零异常、actual_source 非空、degraded 在枚举内（补登记 `no_evidence_fields`/`no_gist_fields`/`facade_fts_identity` 三值） | 16/16 可达 |

同库两臂灰度（S3b 开槽前）：槽关 goal_directed `no_goal` vs 槽开 `matched=3/transform=True`；
自动路由带 goal 选 goal_directed、带 session+ws 选 state_grounded（grounded=True）。
全量：**538 passed, 3 skipped**（基线 529，新增 9 测）。未做：重启后生产分流观察（待 gateway 重启）、
其余 12 策略自动路由（spec 禁令不变，只显式可达）。

### 全档投产重启验证（2026-12-13 23:37）

- 加载面：新 gateway PID 51772（23:27:02）晚于 config 五键写入（20:xx）、pyc 23:37:11 重生成、两副本 SYNCED——新代码确已进进程。
- 污染清理：`working_state` 出现测试夹具行 `sess-s2c`（S2/S3 探针期写入生产库，23:00:17）——已以可写连接删除，回 0 行。教训：探针临时库路径须逐次核对落盘位置，不可在生产库上跑探针脚本。
- 行为面（重启后首查）：台账 246（by_query 221/hybrid_v2 25）、helpful 27 仍涨；requested_mode 全 by_query——prefetch 开槽分支（mode=None+session 透传）代码正确（已核已安装副本 :449-462），普通查询无 goal/ws 时落 by_query 兜底是预期；goal/state/iterative 分流须等真实回合触发（S2 建行、R3 冷却 3600s 后首次 reflect+plan、真实长查询）。
- 待验三项（下一轮对话后复查）：①working_state 出现真实 session 行（S2 触碰生效）；②reflective 条开始产出（R3 尾巴触发）；③长查询走 iterative。

### 全面修复 W1–W7（2026-12-14 凌晨，spec `2026-12-13-comprehensive-fix-plan.md`）

问题总账 13 条（`docs/PROBLEMS_LEDGER.md`）→ 7 包全量落地，全部新槽默认关：

| 包 | 内容 | 判据 |
|---|---|---|
| W2 | hybrid_v2 台账补 F1 三件套（actual_source/degraded/degraded_reason，旧键保留） | `test_hybrid_route_stats` 绿 |
| W5 | annotate 字段供给：gist/evidence 四元组/evidence_ids/refs 于写面，strength 序数只存（2605.00073 #6/#7/#8） | `test_annotate_fields` 2 夹具绿 |
| W3 | causal 边生成面：强果因标记+同 session 高重叠→中性 `causal` 边（2604.16839 #6、2606.04329 #1/2） | `test_causal_edge_gen` 3 夹具绿 |
| W6 | slot_current 版本链过滤（槽关逐字现行）+ slot 读取落盘留痕（slot_log_path） | `test_slot_current` 3 夹具绿 |
| W4 | 轨迹蒸馏：同 session 连续前缀切分→成功/失败双库（write_procedure）+未决条（2609.21423 #1/#2/#4，2609.09153 #8/#12） | `test_trajectory_distill` 3 夹具绿 |
| W1 | Store 每线程连接（autocommit 子连接+取用前清残留）+ parallel_fetch 真并行（须 thread_local 同开） | `test_store_thread_local` 3 夹具 + 母本探针六连绿 |
| W7 | experience→working 改名（NETWORKS/classify/four_network/周报，双名兼容一版）+ 幂等迁移脚本 + PARITY 历史快照入库 | `test_network_working` 4 夹具绿 |

W1 真因链（实测）：初版失败非并发本身，是槽位绑定时序——Store 的 thread_local 开关在
构造时从 config 绑定，探针/夹具构造后改 _config 不回写 → 8 线程共用单连接。改为构造时传参
口径后六连全绿；子连接 autocommit + 取用前清惰性事务残留为最终组合。

全量：**557 passed, 3 skipped**（基线 538，新增 19 测）。未做：生产库迁移脚本执行（待拍板）、
新槽开进生产（annotate_fields/causal_edge_gen/trajectory_distill/store_thread_local 均默认关）、
#10 schema 判门通道重选（另行立项）。

### W1–W7 生产启用（2026-12-14，用户拍板"直接开、同步观察"）

- 生产库迁移 `scripts/migrate_network_name.py` 已执行：18 条 experience→working，`.bak` 已留，库 498→501（迁移后新增条目按新口径）。
- 四槽透传补入 provider（`4aa09ba`）：annotate_fields/causal_edge_gen/trajectory_distill/store_thread_local + parallel_fetch_enabled；生产 config 五键开。
- 副本同步 `plugins/ouroboros-mem/__init__.py`（09:22:05）。
- ⚠️ 新代码未加载：当前 gateway PID 55868 创建于 09:14:05，早于副本同步与 config 改动；须再重启 gateway 才生效。待验面：台账三件套、causal 边数、gist 覆盖、蒸馏产物、working_state 行数、parallel_fetch 行为。

### 加载确认（2026-12-14 10:11 新进程）

- 新 gateway PID 55752 创建 10:11:19，晚于副本同步（09:22:05）与 config 五键写入；两副本 diff 一致（COPIES_SYNCED）。
- 行为面痕迹（只读查生产库）：台账最新行 mode=state_grounded、route_stats 三件套齐（actual_source/degraded/degraded_reason）；gist/evidence_ids 各 3 行（开槽后新写条供给）；reflective 5 条、working_state 3 行、items 507。
- 未触发项：causal 边 0（强标记+同 session 高重叠条件未出现）、轨迹蒸馏产物待连续回合。观察期继续攒分布，不以单日零值判失效。

### Dream-RSI 三方向落地（2026-12-14，spec `docs/DREAM_RSI_APPLY_PLAN.md`）

| 包 | 内容 | 提交 |
|---|---|---|
| TREE | recall_events 加 parent_id/policy_id 两列（纯增量）+ 幂等迁移（store 既有先例）+ record/_record_event 透传 + 策略快照纯函数 | `f5a43e0` |
| DREAMING | `replay.py policy_sweep` 只读聚合（reward=helpful 口径、used_ratio 稠密代理、thin>=20 门、unparsed 披露）+ 周报脚本 | `901ae8d` |
| RECURSION | execute 期 `plan_context` 上下文写真 parent（确定性 id）+ reflect 第五探针（策略面）+ plan 建议通道（工程阈值明标、不自动改槽，五键部署仍人审） | `2d126d1` |

全量：**568 passed, 3 skipped**（基线 557，新增 11 测：tree 3 + sweep 4 + recursion 4）。未做：生产开 replay_sweep（待台账异质性攒够后另行拍板）、策略自动上线（资格条件见对话判定：样本与标签密度达标前不自动化）。
