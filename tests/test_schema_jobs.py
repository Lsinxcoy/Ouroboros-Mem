"""Schema-Mem batched link job tests."""
import pytest

from ouroboros_mem import MemoryCore
from ouroboros_mem.intelligence.fakes import FakeSchemaExtractor, FakeSchemaLinker
from ouroboros_mem.provider import MemoryProvider

SRC = {"type": "interaction", "trust": 0.9, "ref": "test:update"}


@pytest.fixture
def core(tmp_path):
    return MemoryCore(str(tmp_path / "m.db"),
                      config={"intelligence_enabled": True,
                              "schema_units_enabled": True,
                              "schema_links_enabled": True,
                              "jobs_enabled": True})


def test_link_job_enqueued_once_per_turn(core):
    core.bind_intelligence(schema_linker=FakeSchemaLinker())
    provider = MemoryProvider(core, extractor=FakeSchemaExtractor())
    provider.sync_turn("我住在上海", "记住")
    core.jobs_pump(budget_ms=500, max_jobs=1)  # run extract; enqueue link
    jobs = core._store._conn.execute(
        "SELECT * FROM jobs WHERE kind='schema_link_turn'").fetchall()
    assert len(jobs) == 1
    assert jobs[0]["idempotency_key"].endswith(":schema_link")


def test_link_job_writes_only_valid_links(core):
    core.bind_intelligence(schema_linker=FakeSchemaLinker())
    provider = MemoryProvider(core, extractor=FakeSchemaExtractor())
    provider.sync_turn("我住在上海", "记住")
    provider.sync_turn("我喜欢上海", "记住")
    core.jobs_pump(budget_ms=500)
    units = [it for it in core._store.all_items() if it.get("schema_unit")]
    assert len(units) == 2
    assert any(core.schema_links(unit["id"]) for unit in units)


def test_linker_failure_keeps_raw_and_units(core):
    class BadLinker:
        model_id = "bad"
        prompt_version = "v1"

        def link(self, units, candidates):
            raise RuntimeError("boom")

    core.bind_intelligence(schema_linker=BadLinker())
    provider = MemoryProvider(core, extractor=FakeSchemaExtractor())
    provider.sync_turn("我住在上海", "记住")
    provider.sync_turn("我喜欢上海", "记住")
    core.jobs_pump(budget_ms=500)
    raws = [it for it in core._store.all_items() if it["kind"] == "episodic"]
    units = [it for it in core._store.all_items() if it.get("schema_unit")]
    assert raws and units
    failed = core._store._conn.execute(
        "SELECT * FROM jobs WHERE kind='schema_link_turn' "
        "AND (status='failed' OR last_error LIKE '%boom%')"
    ).fetchall()
    assert failed


def test_schema_patch_creates_successor_and_never_rewrites_old(tmp_path):
    from ouroboros_mem.intelligence.contracts import SchemaPatchCandidate

    core = MemoryCore(str(tmp_path / "m.db"),
                      config={"schema_units_enabled": True,
                              "schema_update_enabled": True}, clock=lambda: 1000.0)
    old = core.write("semantic", "Evan loses keys", SRC,
                     structured={"schema_unit": True,
                                 "schema": {"keywords": ["keys"]}},
                     schema_unit=True)
    result = core.apply_schema_patches([SchemaPatchCandidate(
        target_id=old["id"], content="Evan lost his keys again",
        keywords=("keys", "again"), tags=("event",), confidence=0.9,
        reason="new detail")], model_id="fake", prompt_version="v1")
    assert result["written"] == 1
    old_after = core._store.get(old["id"])
    assert old_after["content"] == "Evan loses keys"
    assert old_after["valid_to"] is not None
    new_id = result["new_ids"][0]
    new = core._store.get(new_id)
    assert new["structured"]["schema"]["supersedes"] == old["id"]
    assert new["structured"]["schema"]["keywords"] == ["keys", "again"]


def test_schema_patch_rejects_low_confidence_and_raw_target(tmp_path):
    from ouroboros_mem.intelligence.contracts import SchemaPatchCandidate

    core = MemoryCore(str(tmp_path / "m.db"),
                      config={"schema_units_enabled": True,
                              "schema_update_enabled": True}, clock=lambda: 1000.0)
    raw = core.write("episodic", "raw", SRC)
    unit = core.write("semantic", "fact", SRC,
                      structured={"schema_unit": True}, schema_unit=True)
    result = core.apply_schema_patches([
        SchemaPatchCandidate(target_id=raw["id"], content="更新的内容", confidence=0.9),
        SchemaPatchCandidate(target_id=unit["id"], content="另一条内容", confidence=0.1),
    ], model_id="fake", prompt_version="v1")
    assert result["written"] == 0
    assert {r["reason"] for r in result["rejected"]} == {
        "target-not-schema-unit", "low-confidence"}


def test_schema_update_job_runs_through_jobs_pump(tmp_path):
    from ouroboros_mem.intelligence.fakes import FakeSchemaUpdater

    core = MemoryCore(str(tmp_path / "m.db"), config={
        "intelligence_enabled": True, "schema_units_enabled": True,
        "schema_links_enabled": True, "schema_update_enabled": True,
        "jobs_enabled": True}, clock=lambda: 1000.0)
    core.bind_intelligence(schema_linker=FakeSchemaLinker(),
                           schema_updater=FakeSchemaUpdater())
    provider = MemoryProvider(core, extractor=FakeSchemaExtractor())
    provider.sync_turn("我住在上海", "记住")
    core.jobs_pump(budget_ms=500)
    updates = core._store._conn.execute(
        "SELECT * FROM jobs WHERE kind='schema_update_turn'").fetchall()
    assert updates
    units = [it for it in core._store.all_items(include_invalid=True)
             if it.get("schema_unit")]
    assert len(units) >= 2
    assert any(it.get("valid_to") is not None for it in units)


