"""E0-3: write amplification metrics (raw turns vs derived memories)."""

from ouroboros_mem.provider import MemoryProvider


def test_stats_splits_raw_and_derived(mem, src_ok):
    mem.write("semantic", "raw turn", src_ok)
    mem.write("semantic", "extracted fact",
              {"type": "extraction", "trust": 0.4})
    s = mem.write_stats()
    assert s["total"] == 2
    assert s["raw_count"] == 1
    assert s["derived_count"] == 1
    assert s["derived_ratio"] == 0.5
    assert s["by_source_type"] == {"interaction": 1, "extraction": 1}


def test_sync_turn_records_two_raw(mem, src_ok):
    provider = MemoryProvider(mem, session_id="s1", trust=0.9)
    res = provider.sync_turn("user says alpha", "assistant says beta")
    assert res["count"] == 2
    s = mem.write_stats()
    assert s["raw_count"] == 2
    assert s["derived_count"] == 0


def test_writes_per_turn_baseline(mem):
    provider = MemoryProvider(mem, session_id="s1", trust=0.9)
    for i in range(3):
        provider.sync_turn(f"user {i}", f"assistant {i}")
    s = mem.write_stats(hours=1)
    assert s["writes_1h"] >= 6


def test_derived_ratio_none_when_empty(mem):
    s = mem.write_stats()
    assert s["total"] == 0
    assert s["derived_ratio"] is None
    assert s["raw_count"] == 0
    assert s["derived_count"] == 0
