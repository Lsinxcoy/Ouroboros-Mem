"""E4: adapter, honest metrics, reproducibility, heldout and gate."""

import json

from ouroboros_mem import MemoryCore
from ouroboros_mem.intelligence.bench import compare, load_cases, report, run


def _write_jsonl(tmp_path, rows):
    path = tmp_path / "cases.jsonl"
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows),
                    encoding="utf-8")
    return str(path)


def _seed(core, src_ok, n=3):
    return [core.write("semantic", f"alpha beta item {i}", src_ok)["id"]
            for i in range(n)]


def test_adapter_shape(tmp_path, mem, src_ok):
    ids = _seed(mem, src_ok)
    path = _write_jsonl(tmp_path, [
        {"id": "c1", "question": "alpha", "evidence_ids": [ids[0]],
         "split": "heldout"},
        {"id": "c2", "query": "beta", "gold_evidence_ids": [ids[1]],
         "split": "dev"},
        {"id": "c3", "query": "gamma"},
    ])
    cases = load_cases("internal", path)
    assert len(cases) == 3
    assert cases[0]["query"] == "alpha"
    assert cases[0]["gold_evidence_ids"] == [ids[0]]
    assert cases[2]["split"] == "heldout"


def test_metrics_none_without_labels(mem, src_ok):
    _seed(mem, src_ok)
    cases = [{"case_id": "u1", "query": "alpha", "gold_evidence_ids": [],
              "split": "heldout"}]
    res = run(mem, cases, split="heldout")
    assert res["metrics"]["recall_at_5"] is None
    assert res["metrics"]["mrr"] is None
    assert res["metrics"]["top1"] is None
    assert res["metrics"]["n_unlabeled"] == 1


def test_report_reproducible(mem, src_ok):
    _seed(mem, src_ok)
    ids = [h["item"]["id"] for h in mem.query("alpha", k=3, track=False)]
    cases = [{"case_id": f"c{i}", "query": "alpha",
              "gold_evidence_ids": [iid], "split": "heldout"}
             for i, iid in enumerate(ids)]
    a = run(mem, cases, split="heldout")
    b = run(mem, cases, split="heldout")
    # latency is measured, not deterministic; compare all stable fields.
    stable_a = [{k: v for k, v in row.items() if k != "latency_ms"}
                for row in a["per_case"]]
    stable_b = [{k: v for k, v in row.items() if k != "latency_ms"}
                for row in b["per_case"]]
    assert stable_a == stable_b
    assert a["metrics"]["recall_at_5"] == b["metrics"]["recall_at_5"]


def test_heldout_only(mem, src_ok):
    _seed(mem, src_ok)
    cases = [{"case_id": "d1", "query": "alpha", "gold_evidence_ids": [],
              "split": "dev"},
             {"case_id": "h1", "query": "alpha", "gold_evidence_ids": [],
              "split": "heldout"}]
    res = run(mem, cases, split="heldout")
    assert res["metrics"]["n_cases"] == 1


def test_gate_requires_ci_and_p95():
    base = {"metrics": {"p95_ms": 10.0},
            "per_case": [{"case_id": f"c{i}", "recall_at_5": 0.0} for i in range(10)]}
    exp = {"metrics": {"p95_ms": 12.0},
           "per_case": [{"case_id": f"c{i}", "recall_at_5": 1.0} for i in range(10)]}
    gate = compare(base, exp, n_boot=200, seed=0)
    assert gate["eligible"]
    assert gate["ci95"][0] > 0


def test_gate_rejects_slow_experiment():
    base = {"metrics": {"p95_ms": 10.0},
            "per_case": [{"case_id": f"c{i}", "recall_at_5": 0.0} for i in range(10)]}
    exp = {"metrics": {"p95_ms": 40.0},
           "per_case": [{"case_id": f"c{i}", "recall_at_5": 1.0} for i in range(10)]}
    gate = compare(base, exp, n_boot=200, seed=0)
    assert not gate["eligible"]
    assert gate["p95_ratio"] == 4.0


def test_report_contains_metrics(mem, src_ok):
    _seed(mem, src_ok)
    res = run(mem, [{"case_id": "c", "query": "alpha",
                     "gold_evidence_ids": [], "split": "heldout"}],
              split="heldout")
    text = report(res)["markdown"]
    assert "recall_at_5" in text
    assert "NULL" in text


def test_bench_per_case_records_gold_and_failure_class(mem, src_ok):
    """R1: per-case failure classification is recorded in bench output."""
    from ouroboros_mem.intelligence.bench import classify_failures
    ids = _seed(mem, src_ok)
    cases = [
        # gold in store, query misses it -> ranking_miss
        {"case_id": "miss", "query": "nomatchwordzzz",
         "gold_evidence_ids": [ids[0]], "split": "heldout"},
        # gold id not in store at all -> unreachable
        {"case_id": "gone", "query": "alpha",
         "gold_evidence_ids": ["M-0000000000-deadbeef"], "split": "heldout"},
        # gold retrieved -> ok
        {"case_id": "ok", "query": "alpha",
         "gold_evidence_ids": [ids[0]], "split": "heldout"},
    ]
    res = run(mem, cases, split="heldout")
    rows = {r["case_id"]: r for r in res["per_case"]}
    # gold ids must be persisted (they were absent in old bench output)
    assert rows["miss"]["gold_evidence_ids"] == [ids[0]]
    assert rows["miss"]["failure_class"] == "ranking_miss"
    assert rows["gone"]["failure_class"] == "unreachable"
    assert rows["ok"]["failure_class"] == "ok"
    # standalone classifier: pure, core-free
    out = classify_failures(res["per_case"], existing_ids=set(ids))
    assert out["counts"] == {"unreachable": 1, "ranking_miss": 1,
                             "attribution_missing": 0, "ok": 1,
                             "unlabeled": 0}


def test_bench_run_records_four_hops_w3(mem, src_ok):
    """W3 (spec §11): run() per-case carries hops (extract/link/expand/final)
    computed from hit breakdowns; hop_disagreement over real rows is non-trivial."""
    from ouroboros_mem.intelligence.bench import hop_disagreement
    ids = _seed(mem, src_ok)
    cases = [
        {"case_id": "hit", "query": "alpha",
         "gold_evidence_ids": [ids[0]], "split": "heldout"},
        {"case_id": "miss", "query": "nomatchwordzzz",
         "gold_evidence_ids": [ids[1]], "split": "heldout"},
    ]
    res = run(mem, cases, split="heldout", use_hybrid_v2=True)
    rows = {r["case_id"]: r for r in res["per_case"]}
    for cid in ("hit", "miss"):
        hops = rows[cid].get("hops")
        assert hops is not None, cid
        assert set(hops) == {"extract_hit", "link_hit", "expand_hit",
                             "final_hit"}
        assert all(isinstance(v, bool) for v in hops.values())
    # gold retrieved in final top-k -> final_hit True; missed -> False
    assert rows["hit"]["hops"]["final_hit"] is True
    assert rows["miss"]["hops"]["final_hit"] is False
    # disagreement over real rows: extract/final p=0.5 -> V=0.25 (max);
    # three hops tie at p=0.5 (link/expand are False on both rows here? no—
    # both rows False gives p=0.0, V=0.0), priority groups the p=0.5 hops first.
    out = hop_disagreement(res["per_case"])
    assert out["n"] == 2
    assert out["rates"]["final_hit"] == 0.5
    assert abs(out["variance"]["final_hit"] - 0.25) < 1e-12
    assert out["priority"][:2] == ["extract_hit", "final_hit"]


def test_hop_disagreement_variance(mem):
    """R2: per-hop hit rates and V[p]=p(1-p) disagreement."""
    from ouroboros_mem.intelligence.bench import hop_disagreement
    rows = [
        {"case_id": "a", "hops": {"extract_hit": True, "link_hit": True,
                                  "expand_hit": False, "final_hit": False}},
        {"case_id": "b", "hops": {"extract_hit": True, "link_hit": False,
                                  "expand_hit": False, "final_hit": False}},
        {"case_id": "c", "hops": {"extract_hit": False, "link_hit": False,
                                  "expand_hit": False, "final_hit": True}},
        {"case_id": "d", "hops": {"extract_hit": True, "link_hit": True,
                                  "expand_hit": True, "final_hit": True}},
    ]
    out = hop_disagreement(rows)
    assert out["n"] == 4
    assert out["rates"]["extract_hit"] == 0.75
    assert out["rates"]["final_hit"] == 0.5
    # V[p] = p(1-p): 0.5 -> 0.25 (max disagreement), 0.75 -> 0.1875
    assert abs(out["variance"]["final_hit"] - 0.25) < 1e-12
    assert abs(out["variance"]["extract_hit"] - 0.1875) < 1e-12
    # highest-disagreement hop first (R4 input), deterministic tie by name
    assert out["priority"][0] == "final_hit"
    # empty input: zeros, never raises
    empty = hop_disagreement([])
    assert empty["n"] == 0 and empty["priority"] == []

