"""E6: load standard memory datasets and run the real-embedding gate.

The core stays deterministic and network-free. This module is a host-side
benchmark harness: it ingests dataset turns into a fresh SQLite database per
sample, binds an injected embedder, and compares ``query()`` with
``query_hybrid_v2()``.

Dataset files are never committed. LoCoMo and LongMemEval use different shapes;
both are normalized into plain ``Sample`` dictionaries so the runner can be
tested without network or data.
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import json
import math
import os
import re
import tempfile
from dataclasses import dataclass
from typing import Iterable, Sequence

from ..api import MemoryCore
from .bench import classify_failures, compare, hop_disagreement, run
from .contracts import IngestTurn


@dataclass
class Sample:
    sample_id: str
    turns: list[dict]
    cases: list[dict]


def _read_json(path: str):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _canonical_dia(value: object) -> str:
    """Normalize ``D1:2`` / ``1_2`` / ``1:2`` to ``1:2``."""
    raw = str(value or "").strip().strip("[]'\" ")
    match = re.search(r"(?:D)?(\d+)[:_](\d+)", raw)
    if match:
        return f"{int(match.group(1))}:{int(match.group(2))}"
    return raw


def _evidence_ids(value: object) -> list[str]:
    """Accept list, JSON-stringified list, or comma-separated evidence."""
    if value is None:
        return []
    if isinstance(value, list):
        return [str(x) for x in value if str(x).strip()]
    text = str(value).strip()
    if not text:
        return []
    try:
        decoded = json.loads(text)
    except json.JSONDecodeError:
        decoded = None
    if isinstance(decoded, list):
        return [str(x) for x in decoded if str(x).strip()]
    found = re.findall(r"(?:D)?\d+[:_]\d+", text)
    if found:
        return found
    return [part.strip() for part in text.split(",") if part.strip()]


def _session_number(key: str) -> int:
    match = re.search(r"\d+", key)
    return int(match.group(0)) if match else 0


def _locomo_session_items(conversation: dict) -> list[tuple[str, list]]:
    items = []
    for key, value in conversation.items():
        if not isinstance(value, list) or not key.startswith("session"):
            continue
        if key.endswith("_date_time"):
            continue
        items.append((key, value))
    items.sort(key=lambda kv: _session_number(kv[0]))
    return items


def load_locomo(path: str) -> list[Sample]:
    """Load LoCoMo (``locomo10.json``); one conversation = one sample."""
    obj = _read_json(path)
    if isinstance(obj, dict):
        raw_samples = obj.get("samples") or obj.get("data") or [obj]
    else:
        raw_samples = obj
    samples: list[Sample] = []
    for index, raw in enumerate(raw_samples or []):
        conversation = raw.get("conversation") or {}
        sample_id = str(raw.get("sample_id") or f"locomo-{index}")
        turns: list[dict] = []
        by_dia: dict[str, str] = {}
        for session_key, session_turns in _locomo_session_items(conversation):
            for turn_index, turn in enumerate(session_turns or []):
                if not isinstance(turn, dict):
                    continue
                dia = _canonical_dia(turn.get("dia_id") or
                                     f"{session_key}:{turn_index + 1}")
                full_id = f"{sample_id}/{dia}"
                speaker = str(turn.get("speaker") or "").strip()
                text = str(turn.get("text") or "").strip()
                if not text:
                    continue
                turns.append({
                    "id": full_id,
                    "dia": dia,
                    "session": session_key,
                    "text": f"{speaker}: {text}" if speaker else text,
                })
                by_dia[dia] = full_id
        cases = []
        for qa_index, qa in enumerate(raw.get("qa") or []):
            if not isinstance(qa, dict):
                continue
            question = str(qa.get("question") or "").strip()
            if not question:
                continue
            gold = []
            for evidence_id in _evidence_ids(qa.get("evidence")):
                canonical = _canonical_dia(evidence_id)
                if canonical in by_dia:
                    gold.append(by_dia[canonical])
            cases.append({
                "case_id": f"{sample_id}/q{qa_index}",
                "query": question,
                "gold": gold,
                "split": "heldout",
                "category": qa.get("category"),
                "gold_answer": qa.get("answer"),
            })
        samples.append(Sample(sample_id=sample_id, turns=turns, cases=cases))
    return samples


def load_longmemeval(path: str) -> list[Sample]:
    """Load LongMemEval; one question instance = one sample."""
    obj = _read_json(path)
    if isinstance(obj, dict):
        instances = obj.get("data") or obj.get("instances") or [obj]
    else:
        instances = obj
    samples: list[Sample] = []
    for index, instance in enumerate(instances or []):
        if not isinstance(instance, dict):
            continue
        sample_id = str(instance.get("question_id") or f"lme-{index}")
        sessions = instance.get("haystack_sessions") or []
        session_ids = list(instance.get("haystack_session_ids") or [])
        answer_sessions = {str(x) for x in (instance.get("answer_session_ids") or [])}
        turns: list[dict] = []
        gold: list[str] = []
        in_answer: dict[str, list[str]] = {}
        for session_index, session in enumerate(sessions):
            session_id = str(session_ids[session_index]
                             if session_index < len(session_ids)
                             else f"s{session_index + 1}")
            in_answer.setdefault(session_id, [])
            for turn_index, turn in enumerate(session or []):
                if not isinstance(turn, dict):
                    continue
                content = str(turn.get("content") or "").strip()
                if not content:
                    continue
                full_id = f"{sample_id}/{session_id}/t{turn_index}"
                role = str(turn.get("role") or "").strip()
                turns.append({
                    "id": full_id,
                    "dia": None,
                    "session": session_id,
                    "text": f"{role}: {content}" if role else content,
                })
                in_answer[session_id].append(full_id)
                if bool(turn.get("has_answer")):
                    gold.append(full_id)
        if not gold:
            for session_id in sorted(answer_sessions):
                gold.extend(in_answer.get(session_id) or [])
        question = str(instance.get("question") or "").strip()
        if not question:
            continue
        cases = [{
            "case_id": f"{sample_id}/q",
            "query": question,
            "gold": gold,
            "split": "heldout",
            "category": instance.get("question_type"),
            "gold_answer": instance.get("answer"),
        }]
        samples.append(Sample(sample_id=sample_id, turns=turns, cases=cases))
    return samples


def load_dataset(dataset: str, path: str) -> list[Sample]:
    key = str(dataset or "").strip().lower()
    if key == "locomo":
        return load_locomo(path)
    if key in {"longmemeval", "long-mem-eval", "lme"}:
        return load_longmemeval(path)
    raise ValueError(f"unknown dataset: {dataset}")


def materialize(core: MemoryCore, sample: Sample, *, split: str = "heldout",
                scope: str | None = None) -> tuple[list[dict], dict[str, str]]:
    """Write sample turns and map external dialog IDs to internal item IDs."""
    id_map: dict[str, str] = {}
    for turn in sample.turns:
        content = f"[{turn['id']}] {turn['text']}"
        source = {
            "type": "interaction",
            "ref": turn["id"],
            "trust": 0.9,
            "session": turn.get("session"),
        }
        result = core.write("episodic", content, source,
                            split=split, scope=scope, importance=0.5)
        if result.get("id"):
            id_map[turn["id"]] = result["id"]
    cases = []
    for case in sample.cases:
        mapped = [id_map[g] for g in case.get("gold") or [] if g in id_map]
        cases.append({
            "case_id": case["case_id"],
            "query": case["query"],
            "gold_evidence_ids": mapped,
            "split": case.get("split") or split,
            "category": case.get("category"),
            "gold_answer": case.get("gold_answer"),
            "scope": scope,
        })
    return cases, id_map


def _mean(values: Iterable[float | None]):
    vals = [float(v) for v in values if v is not None]
    return sum(vals) / len(vals) if vals else None


def _pct(values: Sequence[float], q: float):
    vals = sorted(float(v) for v in values)
    if not vals:
        return None
    index = max(0, min(len(vals) - 1, int(math.ceil(q * len(vals)) - 1)))
    return vals[index]


def aggregate(results: list[dict]) -> dict:
    """Aggregate per-case metrics from one or more per-sample runs."""
    cases: list[dict] = []
    for result in results:
        cases.extend(result.get("per_case") or [])
    labeled = [c for c in cases if c.get("recall_at_5") is not None]
    unlabeled = [c for c in cases if c.get("recall_at_5") is None]
    latencies = [float(c["latency_ms"]) for c in cases
                 if c.get("latency_ms") is not None]
    metrics = {
        "top1": _mean(c.get("top1") for c in labeled),
        "recall_at_5": _mean(c.get("recall_at_5") for c in labeled),
        "mrr": _mean(c.get("mrr") for c in labeled),
        "abstention_precision": _mean(c.get("abstention_correct")
                                      for c in unlabeled),
        "context_tokens": sum(int(c.get("context_chars") or 0)
                              for c in cases) // 4,
        "p50_ms": _pct(latencies, 0.50),
        "p95_ms": _pct(latencies, 0.95),
        "db_bytes": sum(int((r.get("metrics") or {}).get("db_bytes") or 0)
                        for r in results),
        "n_cases": len(cases),
        "n_labeled": len(labeled),
        "n_unlabeled": len(unlabeled),
    }
    return {"metrics": metrics, "per_case": cases}


def _map_cases(sample: Sample, id_map: dict[str, str], *,
               split: str, scope: str | None) -> list[dict]:
    cases = []
    for case in sample.cases:
        mapped = [id_map[g] for g in case.get("gold") or [] if g in id_map]
        cases.append({
            "case_id": case["case_id"], "query": case["query"],
            "gold_evidence_ids": mapped,
            "split": case.get("split") or split,
            "category": case.get("category"), "gold_answer": case.get("gold_answer"),
            "scope": scope,
        })
    return cases


def _schema_evidence_map(core: MemoryCore) -> dict[str, list[str]]:
    out = {}
    for item in core._store.all_items():
        if not item.get("schema_unit"):
            continue
        st = item.get("structured") or {}
        source_ids = st.get("source_item_ids") or []
        if source_ids:
            out[str(item["id"])] = [str(x) for x in source_ids]
    return out


class _StaticExtractor:
    """Replay a pre-computed candidate list for one turn."""
    def __init__(self, candidates, *, model_id: str = "", prompt_version: str = ""):
        self._candidates = list(candidates or [])
        self.model_id = model_id
        self.prompt_version = prompt_version

    def extract(self, turn):
        return list(self._candidates)



def _run_schema_sample(sample: Sample, embedder, *, db_path: str, k: int,
                       split: str, n_boot: int, schema_variant: str,
                       schema_extractor, schema_linker) -> dict:
    if schema_extractor is None:
        raise ValueError("schema variant requires schema_extractor")
    baseline_path = db_path + ".baseline"
    schema_path = db_path + ".schema"
    # IVF 分区探针：默认 0 = 精确全扫（预注册口径不变）；判门时可用环境变量
    # OURO_IVF_NPROBE=8 显式开启（vector 通道近似，recall 有损，需单独判读）。
    import os as _os
    _ivf_nprobe = int(_os.environ.get("OURO_IVF_NPROBE", "0") or "0")
    baseline_core = MemoryCore(baseline_path, embedder=embedder,
                               config={"intelligence_enabled": True,
                                       "ivf_nprobe": _ivf_nprobe})
    schema_core = MemoryCore(schema_path, embedder=embedder, config={
        "intelligence_enabled": True,
        "ivf_nprobe": _ivf_nprobe,
        "schema_units_enabled": True,
        "schema_links_enabled": bool(schema_variant != "schema_no_links"),
        "schema_retrieval_enabled": True,
        "schema_link_inline": True,
        "schema_link_candidates": 5,
    })
    try:
        if schema_linker is not None:
            schema_core.bind_intelligence(schema_linker=schema_linker)
        baseline_cases, baseline_map = materialize(baseline_core, sample, split=split)
        baseline_index = baseline_core.index_items(model_id=embedder.spec.model_id)
        if baseline_index.get("error"):
            raise RuntimeError(f"baseline index failed: {baseline_index['error']}")

        schema_map: dict[str, str] = {}
        stats_fn = getattr(schema_extractor, "stats", None)
        stats_before = stats_fn() if callable(stats_fn) else None
        if hasattr(schema_extractor, "extract_many"):
            batch_turns = [IngestTurn(
                f"[{t['id']}] {t['text']}", "", float(t.get("ts") or 0.0))
                for t in sample.turns]
            precomputed = schema_extractor.extract_many(batch_turns, batch_size=10)
        else:
            precomputed = None
        for index, turn in enumerate(sample.turns):
            content = f"[{turn['id']}] {turn['text']}"
            source = {"type": "interaction", "ref": turn["id"], "trust": 0.9,
                      "session": turn.get("session")}
            extractor = schema_extractor
            if precomputed is not None:
                extractor = _StaticExtractor(
                    precomputed.get(index, []),
                    model_id=str(getattr(schema_extractor, "model_id", "") or ""),
                    prompt_version=str(getattr(schema_extractor, "prompt_version", "") or ""))
            res = schema_core.ingest_turn(content, "", extractor=extractor,
                                          source=source, session_id=turn.get("session"),
                                          inline=True)
            raw_ids = res.get("raw_ids") or []
            if raw_ids:
                schema_map[turn["id"]] = raw_ids[0]
        cases = _map_cases(sample, schema_map, split=split, scope=None)
        schema_index = schema_core.index_items(model_id=embedder.spec.model_id)
        if schema_index.get("error"):
            raise RuntimeError(f"schema index failed: {schema_index['error']}")
        evidence_map = _schema_evidence_map(schema_core)
        # Warm the per-core caches (schema inverted index, vector rows) before
        # timing. The first measured query otherwise absorbs a one-time
        # ~200 ms index build that has nothing to do with steady-state query
        # cost — symmetric for baseline (vector load) via one query() call.
        # Warmup hits are discarded and never counted.
        if cases:
            baseline_core.query(str(baseline_cases[0]["query"]), k=k,
                                track=False, record_event=False)
            schema_core.query_hybrid_v2(str(cases[0]["query"]), k=k,
                                        use_schema=True, record_event=False)
        baseline = run(baseline_core, baseline_cases, split=split, k=k)
        experiment = run(schema_core, cases, split=split, k=k, use_hybrid_v2=True,
                         use_schema=True, evidence_map=evidence_map)
        # R1/R2 (spec §3.7): pure measurement, fail-open — never blocks bench.
        try:
            _cls = classify_failures(experiment.get("per_case") or [])
            _hops = hop_disagreement(experiment.get("per_case") or [])
            schema_core.record_effect(
                "bench.failure_class", None,
                execution_mode="benchmark", effect_status="recorded",
                detail={"counts": _cls["counts"], "hops": _hops,
                        "schema_variant": schema_variant})
        except Exception as _ex:  # noqa: BLE001 — audit must not break the bench
            logger.debug("bench failure-class record failed (ignored): %r", _ex)
        gate = compare(baseline, experiment, n_boot=n_boot, seed=0)
        extractor_stats = None
        stats_after = stats_fn() if callable(stats_fn) else None
        if stats_before is not None and stats_after is not None:
            extractor_stats = {key: stats_after.get(key, 0) - stats_before.get(key, 0)
                               for key in stats_after}
        result = {
            "sample_id": sample.sample_id, "n_turns": len(sample.turns),
            "n_cases": len(cases), "indexed": int(schema_index.get("indexed") or 0),
            "schema_variant": schema_variant,
            "schema_units": int(len(evidence_map)),
            "schema_links": len(schema_core.schema_links()),
            "baseline_indexed": int(baseline_index.get("indexed") or 0),
            "baseline": baseline, "experiment": experiment, "gate": gate,
        }
        if extractor_stats is not None:
            result["extractor_stats"] = extractor_stats
        return result
    finally:
        baseline_core.close()
        schema_core.close()


def run_sample(sample: Sample, embedder, *, db_path: str, k: int = 5,
               split: str = "heldout", n_boot: int = 1000,
               schema_variant: str = "none", schema_extractor=None,
               schema_linker=None) -> dict:
    if schema_variant not in {"none", "schema", "schema_no_links", "schema_no_update"}:
        raise ValueError(f"unknown schema_variant: {schema_variant}")
    if schema_variant != "none":
        return _run_schema_sample(
            sample, embedder, db_path=db_path, k=k, split=split, n_boot=n_boot,
            schema_variant=schema_variant, schema_extractor=schema_extractor,
            schema_linker=schema_linker)
    core = MemoryCore(db_path, embedder=embedder,
                      config={"intelligence_enabled": True})
    try:
        cases, id_map = materialize(core, sample, split=split)
        if sample.turns and not id_map:
            raise RuntimeError("no turns were written")
        index_result = core.index_items(model_id=embedder.spec.model_id)
        if index_result.get("error"):
            raise RuntimeError(f"index failed: {index_result['error']}")
        if sample.turns and not index_result.get("indexed"):
            raise RuntimeError("no vectors were indexed")
        # Warm per-query caches before timing (see schema arm); symmetric
        # warmup keeps the first measured case free of one-time builds.
        if cases:
            core.query(str(cases[0]["query"]), k=k, track=False, record_event=False)
            core.query_hybrid_v2(str(cases[0]["query"]), k=k, record_event=False)
        baseline = run(core, cases, split=split, k=k)
        experiment = run(core, cases, split=split, k=k, use_hybrid_v2=True)
        gate = compare(baseline, experiment, n_boot=n_boot, seed=0)
        return {
            "sample_id": sample.sample_id,
            "n_turns": len(sample.turns),
            "n_cases": len(cases),
            "indexed": int(index_result.get("indexed") or 0),
            "schema_variant": "none",
            "baseline": baseline,
            "experiment": experiment,
            "gate": gate,
        }
    finally:
        core.close()


def _atomic_write_json(path: str, payload: dict) -> None:
    """Write JSON atomically so a killed run never leaves a torn checkpoint."""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(payload, fh, ensure_ascii=False)
    os.replace(tmp, path)


def _checkpoint_manifest(dataset: str, path: str, embedder, *, limit: int | None,
                         k: int, split: str, n_boot: int, schema_variant: str,
                         schema_extractor) -> dict:
    try:
        stat = os.stat(path)
        size, mtime = stat.st_size, int(stat.st_mtime)
    except OSError:
        size = mtime = None
    return {
        "dataset": dataset, "path_size": size, "path_mtime": mtime,
        "model_id": embedder.spec.model_id, "dim": int(embedder.spec.dim),
        "limit": limit, "k": int(k), "split": split, "n_boot": int(n_boot),
        "schema_variant": schema_variant,
        "extractor_model": str(getattr(schema_extractor, "model_id", "") or ""),
    }


def run_standard(dataset: str, path: str, embedder, *, limit: int | None = None,
                 k: int = 5, split: str = "heldout",
                 n_boot: int = 1000, warmup: bool = True,
                 schema_variant: str = "none", schema_extractor=None,
                 schema_linker=None, checkpoint_dir: str | None = None) -> dict:
    samples = load_dataset(dataset, path)
    if limit is not None:
        samples = samples[:max(0, int(limit))]
    if not samples:
        raise ValueError("no samples loaded")
    if warmup:
        # Load the model / establish the HTTP path before measuring. The warmup
        # vector is discarded and is never written to a benchmark DB.
        embedder.embed(["ouroboros-benchmark-warmup"])
    checkpoint_root = None
    if checkpoint_dir:
        checkpoint_root = str(checkpoint_dir)
        os.makedirs(checkpoint_root, exist_ok=True)
        manifest_path = os.path.join(checkpoint_root, "manifest.json")
        manifest = _checkpoint_manifest(
            dataset, path, embedder, limit=limit, k=k, split=split,
            n_boot=n_boot, schema_variant=schema_variant,
            schema_extractor=schema_extractor)
        if os.path.exists(manifest_path):
            try:
                existing = json.load(open(manifest_path, encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                existing = None
            if existing != manifest:
                raise ValueError(
                    f"checkpoint manifest mismatch in {checkpoint_root}; "
                    "use a fresh checkpoint_dir for a different run")
        else:
            _atomic_write_json(manifest_path, manifest)
    results = []
    with tempfile.TemporaryDirectory(prefix="ouroboros-bench-") as tmp:
        for index, sample in enumerate(samples):
            ckpt_path = (os.path.join(checkpoint_root, f"sample-{index}.json")
                         if checkpoint_root else None)
            if ckpt_path and os.path.exists(ckpt_path):
                try:
                    cached = json.load(open(ckpt_path, encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    cached = None
                if isinstance(cached, dict) and cached.get("sample_id") == sample.sample_id:
                    results.append(cached)
                    print(f"[bench] sample {index + 1}/{len(samples)} "
                          f"resumed {sample.sample_id}", flush=True)
                    continue
            print(f"[bench] sample {index + 1}/{len(samples)} "
                  f"start {sample.sample_id}", flush=True)
            result = run_sample(
                sample, embedder,
                db_path=os.path.join(tmp, f"sample-{index}.db"),
                k=k, split=split, n_boot=n_boot,
                schema_variant=schema_variant,
                schema_extractor=schema_extractor,
                schema_linker=schema_linker)
            if ckpt_path:
                _atomic_write_json(ckpt_path, result)
            results.append(result)
            print(f"[bench] sample {index + 1}/{len(samples)} "
                  f"done {sample.sample_id}", flush=True)
    baseline = aggregate([r["baseline"] for r in results])
    experiment = aggregate([r["experiment"] for r in results])
    gate = compare(baseline, experiment, n_boot=n_boot, seed=0)
    payload = {
        "dataset": dataset,
        "model_id": embedder.spec.model_id,
        "dim": int(embedder.spec.dim),
        "k": int(k),
        "split": split,
        "schema_variant": schema_variant,
        "n_samples": len(results),
        "baseline": baseline,
        "experiment": experiment,
        "gate": gate,
        "per_sample": results,
    }
    if schema_extractor is not None:
        payload["extractor_model"] = str(
            getattr(schema_extractor, "model_id", "") or "")
        stats_fn = getattr(schema_extractor, "stats", None)
        if callable(stats_fn):
            payload["extractor_stats"] = stats_fn()
        payload["extractor_error"] = str(
            getattr(schema_extractor, "last_error", "") or "")
    return payload


def render_report(result: dict) -> str:
    base = result["baseline"]["metrics"]
    exp = result["experiment"]["metrics"]
    gate = result["gate"]
    lines = [
        "# Ouroboros Mem — standard embedding benchmark",
        "",
        f"- dataset: `{result['dataset']}`",
        f"- model: `{result['model_id']}` (dim `{result['dim']}`)",
        f"- samples: `{result['n_samples']}`; k: `{result['k']}`; split: `{result['split']}`",
        f"- schema variant: `{result.get('schema_variant', 'none')}`",
        "- answer generation: not run (retrieval-only)",
        "",
        "| metric | baseline | hybrid v2 |",
        "|---|---:|---:|",
    ]
    for key in ("top1", "recall_at_5", "mrr", "abstention_precision",
                "context_tokens", "p50_ms", "p95_ms", "db_bytes"):
        lines.append(f"| {key} | {base.get(key)} | {exp.get(key)} |")
    lines += [
        "",
        "## Gate",
        "",
        f"- delta recall@5: `{gate.get('delta_recall_at_5')}`",
        f"- 95% CI: `{gate.get('ci95')}`",
        f"- p95 ratio: `{gate.get('p95_ratio')}`",
        f"- eligible: `{gate.get('eligible')}`",
        f"- reasons: `{gate.get('reasons')}`",
        "",
    ]
    stats = result.get("extractor_stats")
    if stats:
        lines += [
            "## Extractor",
            "",
            f"- model: `{result.get('extractor_model', '')}`",
            f"- calls: `{stats.get('calls')}`; json retries: `{stats.get('json_retries')}`",
            f"- parse failures: `{stats.get('parse_failures')}`; errors: `{stats.get('errors')}`",
            f"- units: `{stats.get('units')}`; turns: `{stats.get('turns')}`"
            f"; batches: `{stats.get('batches')}`",
            f"- last error: `{result.get('extractor_error', '')}`",
            "",
        ]
    lines += [
        "## Per-sample",
        "",
        "| sample | baseline recall@5 | hybrid recall@5 | eligible |",
        "|---|---:|---:|:---:|",
    ]
    for sample in result.get("per_sample") or []:
        b = sample["baseline"]["metrics"].get("recall_at_5")
        e = sample["experiment"]["metrics"].get("recall_at_5")
        lines.append(f"| {sample['sample_id']} | {b} | {e} | "
                     f"{sample['gate'].get('eligible')} |")
    return "\n".join(lines) + "\n"


def write_report(path: str, result: dict) -> str:
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(render_report(result))
    return path
