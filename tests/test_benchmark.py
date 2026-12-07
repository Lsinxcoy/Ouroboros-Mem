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
