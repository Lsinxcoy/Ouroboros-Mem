"""E2-4: idempotent job pump, lease, retry, budget."""

import pytest

from ouroboros_mem import MemoryCore


@pytest.fixture
def core(tmp_path):
    return MemoryCore(str(tmp_path / "m.db"), config={"jobs_enabled": True})


def test_idempotent_enqueue(core):
    a = core.jobs_enqueue("classify_skill", {"item_id": "x"}, idempotency_key="k1")
    b = core.jobs_enqueue("classify_skill", {"item_id": "x"}, idempotency_key="k1")
    assert a["id"] == b["id"]
    assert b["deduplicated"]


def test_claim_lease_prevents_double(core):
    core.jobs_enqueue("dedupe", {}, idempotency_key="k2")
    first = core._jobs.claim()
    second = core._jobs.claim()
    assert first is not None
    assert second is None


def test_retry_backoff(core):
    core.jobs_enqueue("dedupe", {}, idempotency_key="k3")
    job = core._jobs.claim()
    res = core._jobs.fail(job["id"], "boom")
    assert res["status"] == "pending"
    row = core._store._conn.execute("SELECT * FROM jobs WHERE id=?",
                                    (job["id"],)).fetchone()
    assert row["run_at"] > core._clock()


def test_budget_stops(core):
    for i in range(3):
        core.jobs_enqueue("dedupe", {}, idempotency_key=f"b{i}")
    res = core.jobs_pump(budget_ms=0)
    assert res["done"] == 0


def test_job_stats_after_pump(core, src_ok):
    r = core.write("semantic", "alpha beta", src_ok)
    core.jobs_enqueue("classify_skill", {"item_id": r["id"]},
                      idempotency_key="c1")
    res = core.jobs_pump(budget_ms=200)
    assert res["done"] == 1
    assert core.jobs_stats().get("done", 0) >= 1


@pytest.mark.parametrize("enabled", [False, True])
def test_jobs_switch(tmp_path, enabled):
    core = MemoryCore(str(tmp_path / "m.db"), config={"jobs_enabled": enabled})
    if not enabled:
        assert core.jobs_pump()["skipped"]
    else:
        assert "done" in core.jobs_pump()
