# Efficiency directions D1–D3 — Implementation Plan

> **For agentic workers:** Follow TDD (RED → GREEN → REFACTOR) per slice. Behavior default-off; fail-open; deviations from spec are recorded here, not silently absorbed.

**Goal:** Land the three retrieval-efficiency directions mined from the agent-memory paper sweep (arXiv API, newest-first, 216 papers) as three independently-shippable slices, each with measured before/after latency on a fixed fixture.

**Spec anchors:** MemRx arXiv:2612.10320 (per-query view routing, evidence-organization features); RegimeAbstain arXiv:2609.22056 (score-distribution confidence, abstention); "Per-Query Gating" arXiv:2609.22880 (gate the expensive stage per query); GuardMem arXiv:2612.12439 (write-path offloaded to background maintenance — adopted here only in its query-side form: stat caching); ROPE arXiv:2612.15038 (parallel evidence fetching — adopted as per-term parallel fetch).

**Baseline (measured 2026-12-11):** 419 passed, 3 skipped. Fixture latency for `query_expanded` (281 items, n=200): p50 38.8ms / p95 43.5ms flag-off.

## Code facts established by reading (not assumed)

1. `Store._conn` is a single connection with `check_same_thread=False` (store.py:20); concurrent `query()` from thread-pool workers shares it. WAL + busy_timeout=5000 are set. **But** `query()` with `track=True` mutates (`touch` api.py:2804, `_util_pending` throttle, effects) — parallel fetch is safe only with `track=False`, which `query_expanded` already forces on its internal calls. A concurrency probe must prove read-safety before parallelizing (Slice B gate).
2. `query_expanded` rebuilds `CorpusStats` from all items+chunks on **every** call (api.py ~3084); `expand_terms` only needs df/idf — a fingerprint-invalidated cache is exact, not approximate.
3. `query_hybrid_v2` already runs the embedder on a 1-worker pool concurrently with the lexical scan (api.py:2203-2205) — the established concurrency pattern in this codebase.
4. `query()` hit dicts expose `breakdown` with per-term relevance (api.py docstring: relevance/recency/importance) and fused `score`; score-distribution features (top1 gap, top1/top5 ratio) are computable without new channels. `query_ex`/`query_zones` already return vetoed/quarantine zones — the abstention surface exists; what's missing is a calibrated, recorded decision.

## Slice A (D2): CorpusStats fingerprint cache

**Files:** Modify `src/ouroboros_mem/api.py` (`query_expanded` only). Test `tests/test_mother_transfer_p0p1.py`.

- Cache key: `(count_items, count_chunks, max_updated_at_items, max_updated_at_chunks)` — computed from one indexed aggregate query; any write changes it → rebuild. Exactness: `CorpusStats` is a pure function of the visible (non-archived, as_of) doc set; the fingerprint must cover archived flips and as_of visibility → include `COUNT(*) WHERE archived=0` + `MAX(updated_at)`; if as_of != now, bypass cache (bench path).
- Flag: parameter `stats_cache: bool | None = None` → slot `expansion_stats_cache`, default **False** in this slice's first landing; flip decision recorded in results doc after latency measurement. (Spec discipline: measure, then decide default.)
- Tests: (a) cache hit path returns identical terms to uncached; (b) write invalidates (new term appears in expansion); (c) slot off = legacy behavior byte-identical.
- Measure: fixture p50/p95 before/after, n=200.

## Slice B (D3): parallel per-term fetch

**Files:** Modify `src/ouroboros_mem/api.py` (`query_expanded`). Test same file.

- **Gate (no guessing):** a concurrency probe test — N threads calling `query(track=False)` concurrently on a ≥200-item fixture; assert results equal serial results and no exceptions. If probe fails → record in plan results, skip parallelization with stated reason (honest no-op, not a silent pass).
- Implementation only if probe passes: `ThreadPoolExecutor(max_workers=min(4, len(terms)))` mapping the existing per-term `query()` calls; results reassembled in term order → round-robin interleave unchanged (order-identical to serial). Flag: slot `expansion_parallel_fetch`, default False; param override `parallel_fetch: bool | None`.
- Tests: probe; flag-on results ≡ flag-off results (ids + order); flag-off legacy.
- Measure: multi-term fixture latency serial vs parallel.

## Slice C (D1): lexical confidence features + expansion gating

**Files:** Modify `src/ouroboros_mem/api.py` (`query_expanded`). Pure helper in `expansion.py`: `lexical_features(hits) -> dict` (top1_score, top1_gap_ratio, top5_mean, head_concentration). Test same file.

- Gate decision (expansion only, never gates the base query — base recall is never sacrificed): skip expansion when features indicate a confident head (all three: top1 strong vs query-length-normalized floor, gap ratio high, head concentration high). Thresholds are slot-configurable (`expansion_gate`: {"enabled": bool, "top1_min": float, "gap_min": float}) — **no fitted weights, no claim of calibration**; MemRx/RegimeAbstain learn weights from labeled data, we ship the feature surface + decision record and defer fitting to bench data (recorded deviation).
- Decision recorded: `breakdown["gate"] = {"expanded": bool, "features": {...}}` on returned hits + `record_effect("expansion.gate", ...)` audit row. Flag default False.
- Tests: (a) features computed correctly on hand-built hit lists; (b) gate-on + weak head → expansion runs; (c) gate-on + strong head → expansion skipped (query call count unchanged for base, zero expansion queries — counted via wrapper); (d) flag-off legacy.

## Verification (all slices)

- Per-slice target tests; then full suite (`python -m pytest tests -q`, EXIT code judged, never a pipe).
- Latency: same fixture protocol as baseline (n=200, p50/p95 reported); claim only measured deltas.
- Mutation check per slice: flip one behavioral constant, confirm a test goes red, restore.
- Commit per slice; push; CI watched to completion (`gh run watch --exit-status`).
