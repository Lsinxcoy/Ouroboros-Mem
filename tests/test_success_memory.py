"""E1-4: success methods are written only when verified."""

import pytest

from ouroboros_mem import MemoryCore


@pytest.fixture
def core(tmp_path):
    return MemoryCore(str(tmp_path / "m.db"), config={"trust_threshold": 0.2})


def _items(core):
    return core._store.all_items(include_metric=True)


def test_only_passed_writes(core):
    r = core.record_task_result("task", "do x", passed=False,
                               evidence_ids=["trace-1"])
    assert not r["written"]
    assert len(_items(core)) == 0


def test_method_source_label(core):
    r = core.record_task_result("task", "sum = (a+b)*(b-a+1)/2",
                               passed=True, evidence_ids=["trace-1"])
    assert r["written"]
    it = core._store.get(r["id"])
    assert it["m_source"] == "llm_self_report"
    assert it["structured"]["m_source"] == "llm_self_report"
    assert it["structured"]["evidence_ids"] == ["trace-1"]


def test_failed_does_not_write(core):
    core.record_task_result("task", "wrong method", passed=False,
                            evidence_ids=["trace-1"])
    assert len(_items(core)) == 0


def test_empty_method_rejected(core):
    r = core.record_task_result("task", "   ", passed=True,
                               evidence_ids=["trace-1"])
    assert not r["written"]
    assert r["reason"] == "invalid-method"


def test_evidence_required(core):
    r = core.record_task_result("task", "do x", passed=True, evidence_ids=[])
    assert not r["written"]
    assert r["reason"] == "evidence-required"


def test_recall_next_turn(core):
    r = core.record_task_result("fib task", "F(n)=F(n-1)+F(n-2)",
                               passed=True, evidence_ids=["trace-1"])
    hits = core.query("fib task", k=5)
    assert r["id"] in [h["item"]["id"] for h in hits]
