"""E4: benchmark adapter, metrics and heldout gate. No fabricated numbers."""
from __future__ import annotations

import json
import math
import os
import random
import time


def load_cases(dataset: str, path: str) -> list[dict]:
    """Load JSON/JSONL. Accepts LoCoMo/LongMemEval-style keys."""
    text = open(path, encoding="utf-8").read().strip()
    if not text:
        return []
    try:
        obj = json.loads(text)
    except json.JSONDecodeError:
        rows = [json.loads(line) for line in text.splitlines() if line.strip()]
    else:
        if isinstance(obj, list):
            rows = obj
        elif isinstance(obj, dict):
            rows = obj.get("cases") or []
        else:
            rows = []
    out = []
    for i, rec in enumerate(rows or []):
        q = rec.get("query") or rec.get("question") or rec.get("prompt")
        if not q:
            raise ValueError(f"case {i} missing query")
        gold = rec.get("gold_evidence_ids")
        if gold is None:
            gold = rec.get("evidence_ids") or rec.get("gold_ids")
        out.append({
            "case_id": str(rec.get("id") or rec.get("case_id") or f"case-{i}"),
            "dataset": dataset,
            "query": str(q),
            "gold_evidence_ids": [str(x) for x in (gold or [])],
            "gold_answer": rec.get("gold_answer") or rec.get("answer"),
            "split": str(rec.get("split") or "heldout"),
            "as_of": rec.get("as_of"),
            "scope": rec.get("scope"),
            "session": rec.get("session"),
        })
    return out


def _mean(values):
    vals = [float(v) for v in values if v is not None]
    return (sum(vals) / len(vals)) if vals else None


def _pct(values, q: float):
    vals = sorted(float(v) for v in values)
    if not vals:
        return None
    idx = max(0, min(len(vals) - 1, int(math.ceil(q * len(vals)) - 1)))
    return vals[idx]


def _hit_evidence(hit: dict, evidence_map: dict[str, list[str]] | None) -> set[str]:
    """Map a hit (possibly a schema unit) back to raw evidence item IDs."""
    item = hit.get("item") or {}
    sid = str(item.get("id") or "")
    if not evidence_map:
        return {sid}
    return set(str(x) for x in evidence_map.get(sid, [sid]))


def _case_metrics(hits: list[dict], gold: set[str], k: int, *,
                  evidence_map: dict[str, list[str]] | None = None) -> dict:
    expanded = [_hit_evidence(h, evidence_map) for h in hits[:k]]
    gold_n = len(gold)
    if gold_n == 0:
        return {"top1": None, "recall_at_5": None, "mrr": None,
                "predicted_abstain": len(hits) == 0,
                "abstention_correct": len(hits) == 0}
    top1 = 1.0 if expanded and bool(gold & expanded[0]) else 0.0
    recall = len(set().union(*expanded) & gold) / gold_n if expanded else 0.0
    mrr = 0.0
    for rank, evidence in enumerate(expanded, 1):
        if gold & evidence:
            mrr = 1.0 / rank
            break
    return {"top1": top1, "recall_at_5": recall, "mrr": mrr,
            "predicted_abstain": False, "abstention_correct": None,
            "evidence_ids": [sorted(e) for e in expanded]}


def _failure_class(recall_at_5, gold: set[str], retrieved: set[str],
                   existing_ids: set[str] | None) -> str:
    """R1 three-column failure attribution (Search-RSI §3.2, spec §3.7).

    ``unreachable``        — a gold id is absent from the store entirely;
    ``ranking_miss``       — gold is in store but none of it was retrieved;
    ``attribution_missing``— gold was retrieved but some gold remained
                             unretrieved (partial recall without full
                             attribution to retrieved ids).
    ``ok``                 — full recall. ``unlabeled`` — no gold.
    When ``existing_ids`` is None the store cannot be consulted, so any
    miss is reported as ``ranking_miss`` (never silently ``unreachable``).
    """
    if not gold:
        return "unlabeled"
    if existing_ids is not None and any(g not in existing_ids for g in gold):
        return "unreachable"
    if not (gold & retrieved):
        return "ranking_miss"
    if recall_at_5 is not None and float(recall_at_5) < 1.0:
        return "attribution_missing"
    return "ok"


def classify_failures(per_case: list[dict], *,
                      existing_ids: set[str] | None = None) -> dict:
    """R1 offline job: classify every bench per-case row (pure, no core).

    Accepts rows produced by ``run()`` (which carry ``gold_evidence_ids``
    and ``evidence_ids``) or legacy rows that only carry ``evidence_ids``
    plus a caller-supplied gold mapping via ``existing_ids`` alone.
    Returns counts plus per-case classes; never raises on missing fields.
    """
    counts = {"unreachable": 0, "ranking_miss": 0, "attribution_missing": 0,
              "ok": 0, "unlabeled": 0}
    classes: dict[str, str] = {}
    for row in per_case or []:
        gold = set(str(g) for g in (row.get("gold_evidence_ids") or []))
        retrieved: set[str] = set()
        for grp in row.get("evidence_ids") or []:
            if isinstance(grp, (list, tuple, set)):
                retrieved.update(str(x) for x in grp)
            elif grp:
                retrieved.add(str(grp))
        cls = _failure_class(row.get("recall_at_5"), gold, retrieved,
                             existing_ids)
        counts[cls] = counts.get(cls, 0) + 1
        if row.get("case_id") is not None:
            classes[str(row["case_id"])] = cls
    return {"counts": counts, "classes": classes}


def hop_disagreement(per_case: list[dict]) -> dict:
    """R2 per-hop disagreement (Search-RSI §4.1 Eq.4, spec §3.7).

    Rows carry a ``hops`` mapping with booleans ``extract_hit``,
    ``link_hit``, ``expand_hit``, ``final_hit`` (any subset; missing hops
    count as not-applicable, excluded from that hop's rate). Returns per-hop
    hit rates, ``V[p] = p(1-p)`` disagreement, and a priority order
    (highest disagreement first, hop name tie-break) for R4. Pure function;
    empty input returns zeros, never raises.
    """
    hops = ("extract_hit", "link_hit", "expand_hit", "final_hit")
    hits = {h: 0 for h in hops}
    seen = {h: 0 for h in hops}
    for row in per_case or []:
        row_hops = (row or {}).get("hops") or {}
        for h in hops:
            if h in row_hops:
                seen[h] += 1
                if row_hops.get(h):
                    hits[h] += 1
    rates = {h: (hits[h] / seen[h] if seen[h] else 0.0) for h in hops}
    variance = {h: rates[h] * (1.0 - rates[h]) for h in hops}
    # Only hops actually observed enter the priority order (empty input
    # yields [], never the full hop list with zero variance).
    priority = sorted((h for h in hops if seen[h]),
                      key=lambda h: (-variance[h], h))
    return {"n": len(per_case or []), "rates": rates,
            "variance": variance, "priority": priority}


def run(core, cases: list[dict], *, mode: str = "query",
        use_hybrid_v2: bool = False, split: str | None = None,
        k: int = 5, use_schema: bool = False,
        evidence_map: dict[str, list[str]] | None = None) -> dict:
    rows = [c for c in cases if split is None or str(c.get("split")) == str(split)]
    per_case, latencies = [], []
    # R1: store membership snapshot taken once (never per-case in the loop).
    try:
        _existing_ids = set(core._store.item_ids())
    except Exception:  # noqa: BLE001 — classification is best-effort
        _existing_ids = None
    for case in rows:
        t0 = time.perf_counter()
        safe = bool(case.get("safe", False))
        if use_hybrid_v2:
            hits = core.query_hybrid_v2(
                str(case["query"]), k=k, as_of=case.get("as_of"),
                scope=case.get("scope"), safe=safe, record_event=False,
                use_schema=use_schema)
        else:
            hits = core.query(str(case["query"]), k=k, as_of=case.get("as_of"),
                              scope=case.get("scope"), safe=safe, track=False,
                              record_event=False)
        latencies.append((time.perf_counter() - t0) * 1000.0)
        gold = set(case.get("gold_evidence_ids") or [])
        m = _case_metrics(hits, gold, k, evidence_map=evidence_map)
        # R1: persist gold ids (absent from legacy output) so the offline
        # classifier can run on saved results without the store.
        retrieved: set[str] = set()
        for grp in m.get("evidence_ids") or []:
            retrieved.update(str(x) for x in grp)
        m["gold_evidence_ids"] = sorted(gold)
        m["failure_class"] = _failure_class(m.get("recall_at_5"), gold,
                                          retrieved, _existing_ids)
        # W3 (spec §11): R2 四跳现场计算（纯测量，不增查询成本）。
        _hit_ids = {str((h.get("item") or {}).get("id")) for h in hits}
        _link_ids, _expand_ids = set(), set()
        for _h in hits:
            _bd = _h.get("breakdown") or {}
            _iid = str((_h.get("item") or {}).get("id"))
            if _bd.get("via_schema_link"):
                _link_ids.add(_iid)
            if _bd.get("expansion"):
                _expand_ids.add(_iid)
        # evidence_map 展开后的源证据命中（schema 臂的 extract 层）。
        _src_hit = bool(gold & retrieved)
        m["hops"] = {
            "extract_hit": _src_hit,
            "link_hit": bool(gold & _link_ids),
            "expand_hit": bool(gold & _expand_ids),
            "final_hit": bool(gold & _hit_ids),
        }
        m.update({"case_id": case["case_id"], "n_hits": len(hits),
                  "latency_ms": round(latencies[-1], 3),
                  "context_chars": sum(len(h["item"].get("content") or "")
                                       for h in hits)})
        per_case.append(m)
    labeled = [r for r in per_case if r["recall_at_5"] is not None]
    unlabeled = [r for r in per_case if r["recall_at_5"] is None]
    metrics = {
        "top1": _mean(r["top1"] for r in labeled),
        "recall_at_5": _mean(r["recall_at_5"] for r in labeled),
        "mrr": _mean(r["mrr"] for r in labeled),
        "abstention_precision": _mean(r["abstention_correct"] for r in unlabeled),
        "context_tokens": (sum(r["context_chars"] for r in per_case) // 4
                           if per_case else 0),
        "p50_ms": _pct(latencies, 0.50),
        "p95_ms": _pct(latencies, 0.95),
        "db_bytes": (os.path.getsize(core.db_path)
                     if os.path.exists(core.db_path) else None),
        "n_cases": len(per_case),
        "n_labeled": len(labeled),
        "n_unlabeled": len(unlabeled),
    }
    return {"mode": mode, "use_hybrid_v2": bool(use_hybrid_v2),
            "use_schema": bool(use_schema), "split": split, "k": int(k),
            "metrics": metrics, "per_case": per_case}


def bootstrap_ci(values, *, n_boot: int = 1000, seed: int = 0):
    vals = [float(v) for v in values]
    if len(vals) < 2:
        return None, None
    rng = random.Random(int(seed))
    n = len(vals)
    means = []
    for _ in range(int(n_boot)):
        means.append(sum(vals[rng.randrange(n)] for _ in range(n)) / n)
    means.sort()
    lo = means[int(0.025 * (len(means) - 1))]
    hi = means[int(0.975 * (len(means) - 1))]
    return lo, hi


def compare(baseline: dict, experiment: dict, *, n_boot: int = 1000,
            seed: int = 0, core=None, pair_id: str | None = None) -> dict:
    base = {r["case_id"]: r for r in baseline.get("per_case", [])}
    exp = {r["case_id"]: r for r in experiment.get("per_case", [])}
    diffs = [float(exp[cid]["recall_at_5"]) - float(base[cid]["recall_at_5"])
             for cid in sorted(base) if cid in exp
             and base[cid]["recall_at_5"] is not None
             and exp[cid]["recall_at_5"] is not None]
    delta = _mean(diffs)
    ci_lo, ci_hi = bootstrap_ci(diffs, n_boot=n_boot, seed=seed)
    base_p95 = baseline.get("metrics", {}).get("p95_ms")
    exp_p95 = experiment.get("metrics", {}).get("p95_ms")
    p95_ratio = (float(exp_p95) / float(base_p95)
                 if base_p95 and exp_p95 is not None and float(base_p95) > 0
                 else None)
    eligible = bool(diffs and ci_lo is not None and ci_lo > 0
                    and p95_ratio is not None and p95_ratio <= 2.0)
    gate = {
        "delta_recall_at_5": delta,
        "ci95": [ci_lo, ci_hi],
        "n_pairs": len(diffs),
        "p95_ratio": p95_ratio,
        "eligible": eligible,
        "reasons": [] if eligible else [
            "recall@5 delta 95% CI 跨 0" if not diffs or ci_lo is None or ci_lo <= 0
            else None,
            "p95 超过基线 2 倍" if p95_ratio is None or p95_ratio > 2.0 else None,
        ],
    }
    gate["reasons"] = [r for r in gate["reasons"] if r]
    if core is not None:
        core.record_effect("intelligence.hybrid_v2", delta,
                           pair_id=pair_id, execution_mode="benchmark",
                           effect_status="recorded",
                           detail={"ci95": [ci_lo, ci_hi],
                                   "p95_ratio": p95_ratio,
                                   "eligible": eligible})
    return gate


def report(result: dict) -> dict:
    metrics = dict(result.get("metrics") or {})
    text = ["# Ouroboros Mem benchmark", "",
            f"- mode: `{result.get('mode')}`",
            f"- hybrid_v2: `{result.get('use_hybrid_v2')}`",
            f"- split: `{result.get('split')}`",
            f"- cases: `{metrics.get('n_cases')}` "
            f"(labeled `{metrics.get('n_labeled')}`, unlabeled `{metrics.get('n_unlabeled')}`)", "",
            "| metric | value |", "|---|---|"]
    for key in ("top1", "recall_at_5", "mrr", "abstention_precision",
                "context_tokens", "p50_ms", "p95_ms", "db_bytes"):
        val = metrics.get(key)
        text.append(f"| {key} | {'NULL' if val is None else val} |")
    if "gate" in result:
        g = result["gate"]
        text += ["", "## Gate", "",
                 f"- delta recall@5: `{g.get('delta_recall_at_5')}`",
                 f"- 95% CI: `{g.get('ci95')}`",
                 f"- p95 ratio: `{g.get('p95_ratio')}`",
                 f"- eligible: `{g.get('eligible')}`",
                 f"- reasons: `{g.get('reasons')}`"]
    return {**result, "markdown": "\n".join(text) + "\n"}


def write_report(path: str, result: dict) -> str:
    text = report(result)["markdown"]
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    return path
