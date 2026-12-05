"""E3-4: provider raw-first ingestion and job pump wiring."""

import pytest

from ouroboros_mem import MemoryCore
from ouroboros_mem.intelligence import FakeExtractor, MemoryCandidate
from ouroboros_mem.provider import MemoryProvider


def _candidate():
    return MemoryCandidate(kind="semantic", content="用户住在上海",
                           evidence="我住在上海", confidence=0.9)


@pytest.fixture
def core(tmp_path):
    return MemoryCore(str(tmp_path / "m.db"),
                      config={"intelligence_enabled": True, "jobs_enabled": True})


def test_raw_turn_written_before_extract(core):
    provider = MemoryProvider(core, extractor=FakeExtractor([_candidate()]))
    res = provider.sync_turn("我住在上海", "记住")
    assert res["count"] == 2
    raws = [it for it in core._store.all_items() if it["kind"] == "episodic"]
    assert len(raws) == 2
    assert res["job_id"]


def test_extract_job_enqueued(core):
    provider = MemoryProvider(core, extractor=FakeExtractor([_candidate()]))
    provider.sync_turn("我住在上海", "记住")
    jobs = core._store._conn.execute(
        "SELECT * FROM jobs WHERE kind='extract_turn'").fetchall()
    assert len(jobs) == 1
    assert jobs[0]["status"] == "pending"


def test_pump_writes_candidate(core):
    provider = MemoryProvider(core, extractor=FakeExtractor([_candidate()]))
    provider.sync_turn("我住在上海", "记住")
    res = core.jobs_pump(budget_ms=500)
    assert res["done"] >= 1
    run = core._store._conn.execute("SELECT * FROM ingest_runs").fetchone()
    assert run["status"] == "ok"
    assert run["written"] == 1


def test_extract_failure_keeps_raw(core):
    class BadExtractor:
        model_id = "bad"
        prompt_version = "p1"

        def extract(self, turn):
            raise RuntimeError("boom")

    provider = MemoryProvider(core, extractor=BadExtractor())
    res = provider.sync_turn("我住在上海", "记住")
    assert res["count"] == 2
    core.jobs_pump(budget_ms=500)
    raws = [it for it in core._store.all_items() if it["kind"] == "episodic"]
    assert len(raws) == 2
    run = core._store._conn.execute("SELECT * FROM ingest_runs").fetchone()
    assert run["status"] == "failed"
