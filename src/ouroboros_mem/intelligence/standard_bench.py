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

import json
import math
import os
import re
import tempfile
from dataclasses import dataclass
from typing import Iterable, Sequence

from ..api import MemoryCore
from .bench import compare, run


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


def run_sample(sample: Sample, embedder, *, db_path: str, k: int = 5,
               split: str = "heldout", n_boot: int = 1000) -> dict:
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
        baseline = run(core, cases, split=split, k=k)
        experiment = run(core, cases, split=split, k=k, use_hybrid_v2=True)
        gate = compare(baseline, experiment, n_boot=n_boot, seed=0)
        return {
            "sample_id": sample.sample_id,
            "n_turns": len(sample.turns),
            "n_cases": len(cases),
            "indexed": int(index_result.get("indexed") or 0),
            "baseline": baseline,
            "experiment": experiment,
            "gate": gate,
        }
    finally:
        core.close()


def run_standard(dataset: str, path: str, embedder, *, limit: int | None = None,
                 k: int = 5, split: str = "heldout",
                 n_boot: int = 1000, warmup: bool = True) -> dict:
    samples = load_dataset(dataset, path)
    if limit is not None:
        samples = samples[:max(0, int(limit))]
    if not samples:
        raise ValueError("no samples loaded")
    if warmup:
        # Load the model / establish the HTTP path before measuring. The warmup
        # vector is discarded and is never written to a benchmark DB.
        embedder.embed(["ouroboros-benchmark-warmup"])
    results = []
    with tempfile.TemporaryDirectory(prefix="ouroboros-bench-") as tmp:
        for index, sample in enumerate(samples):
            result = run_sample(
                sample, embedder,
                db_path=os.path.join(tmp, f"sample-{index}.db"),
                k=k, split=split, n_boot=n_boot)
            results.append(result)
    baseline = aggregate([r["baseline"] for r in results])
    experiment = aggregate([r["experiment"] for r in results])
    gate = compare(baseline, experiment, n_boot=n_boot, seed=0)
    return {
        "dataset": dataset,
        "model_id": embedder.spec.model_id,
        "dim": int(embedder.spec.dim),
        "k": int(k),
        "split": split,
        "n_samples": len(results),
        "baseline": baseline,
        "experiment": experiment,
        "gate": gate,
        "per_sample": results,
    }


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
