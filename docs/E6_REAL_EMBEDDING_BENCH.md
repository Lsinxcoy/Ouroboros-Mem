# E6 — Real embedding benchmark (design)

> Status: implemented. Results are in [E6_RESULTS.md](E6_RESULTS.md). E4 kept
> `query_hybrid_v2` opt-in because the only available embedder was a deterministic
> hash fake. E6 replaces that fake with a real, host-injected embedding model and
> a standard heldout corpus. The core stays network-free; the adapter is injected
> by the host.

## Question

Does a real embedding channel improve retrieval over the lexical baseline, or
does it dilute it? E4 could not answer this: `FakeEmbedder` has no semantic
similarity, so its negative result is a pipeline sanity check, not a model result.

## Scope

In scope:

- A zero-dependency OpenAI-compatible embedding adapter under `integrations/embeddings/`.
- Standard dataset loaders for LoCoMo and LongMemEval (data is never committed).
- A benchmark runner that ingests turns into a fresh per-sample DB, indexes vectors,
  runs baseline vs `query_hybrid_v2`, and applies the existing heldout gate.
- Unit tests for batching, auth, dimensions, retry, dataset parsing and materialization.

Out of scope:

- LLM extraction/answer generation. The gate measures retrieval; adding an answerer
  would change the question and is a separate milestone.
- Changing default behavior. A passing gate only makes the switch eligible; it does
  not auto-enable hybrid for every host.
- Multi-tenant ACL, UI, or new recall modes.

## Adapter contract

`OpenAIEmbedder` implements the existing `Embedder` protocol:

```python
class OpenAIEmbedder:
    spec: EmbeddingSpec          # model_id, dim, normalize
    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...
```

- Uses `urllib.request` only; no SDK, no third-party package.
- Endpoint: `POST {base_url}/embeddings`, OpenAI-compatible response `data[].embedding`.
- Batches at most `batch_size` inputs; validates count, order, dimension and finite values.
- Optional L2 normalization; rejects zero vectors.
- Retries only 429/5xx and transport errors; never retries 4xx validation errors.
- Never logs or echoes the API key.
- `from_env()` reads `OURO_EMBED_BASE_URL`, `OURO_EMBED_MODEL`, `OURO_EMBED_DIM`,
  `OURO_EMBED_API_KEY`, `OURO_EMBED_TIMEOUT`, `OURO_EMBED_BATCH_SIZE`.
- Default local profile: `http://127.0.0.1:11434/v1`, `nomic-embed-text`, dim 768.
  This is a convenience default, not a dependency; remote OpenAI-compatible
  endpoints work with explicit env vars.

The core never imports this module. It remains an optional host adapter.

## Dataset adapters

`load_locomo(path)`:

- LoCoMo top-level list; `conversation` has `session_N` lists and `session_N_date_time`.
- Turn ID is `dia_id` (`D1:1`), with a fallback `session:turn`.
- `qa[].evidence` may be a list or a stringified list; normalize to dialog IDs.
- One sample = one conversation; cases = its QA entries.

`load_longmemeval(path)`:

- Top-level list; each instance has `haystack_sessions`, `haystack_session_ids`,
  `haystack_dates`, `answer_session_ids`, `question`, `question_id`, `question_type`.
- Turn-level gold is `has_answer: true`; fall back to all turns in
  `answer_session_ids` only when no turn flag exists.
- One instance = one sample.

Both loaders return plain dicts so the runner can be tested without network or data.

## Materialization

Each turn is written as:

```text
kind = episodic
content = "[<sample>/<turn-id>] <speaker-or-role>: <text>"
source = {type: "interaction", ref: "<sample>/<turn-id>", trust: 0.9, session: ...}
split = "heldout"
```

The prefix keeps turn identity unique so the dedupe hash cannot merge repeated
utterances across sessions. It is part of the memory content; the benchmark does
not claim literal-string parity with the raw dataset.

Gold dialog IDs are mapped to internal item IDs after writes. Cases with no
mappable gold remain unlabeled; metrics return `None`, never 0.

## Metrics and gate

- top1, recall@5, MRR, abstention precision (only unlabeled cases), context tokens,
  p50/p95 latency, DB bytes.
- Per-case latency is recorded so aggregate p95 is computed over all cases.
- Gate (unchanged from E4): 95% bootstrap CI lower bound > 0 for recall@5 delta,
  and hybrid p95 <= 2× baseline p95.
- The report must include `eligible`, CI, p95 ratio and the model ID. A missing
  model, empty dataset or missing label is an error/`None`, never a fabricated pass.

## Decision rule

- **Pass** → `query_hybrid_v2` becomes eligible for the host default; the provider
  may enable it when a real embedder is configured.
- **Fail** → keep hybrid opt-in; record the negative result; do not add semantic
  features until retrieval quality is fixed. No post-hoc threshold changes.

## Commands

```bash
# Local Ollama (nomic-embed-text, 768 dims)
python scripts/bench_standard.py \
  --dataset locomo \
  --path /path/to/locomo10.json \
  --out bench-artifacts/locomo.json

# Remote OpenAI-compatible endpoint
OURO_EMBED_BASE_URL=https://api.example.com/v1 \
OURO_EMBED_MODEL=text-embedding-3-small \
OURO_EMBED_DIM=1536 \
OURO_EMBED_API_KEY=... \
python scripts/bench_standard.py --dataset locomo --path ...
```

Dataset files are not committed. Use a local path or a temporary download.

## Rollback

- Remove `scripts/bench_standard.py` and `integrations/embeddings/`; no core
  behavior changes.
- The only core edit is an optional `record_event=False` parameter on
  `query_hybrid_v2`, preserving the default `True` path.
- If the gate fails, flip no defaults; hybrid remains opt-in.
