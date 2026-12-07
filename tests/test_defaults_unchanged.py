"""E4: defaults unchanged when intelligence is off; additive migrations only."""

from ouroboros_mem import MemoryCore


def _fixed_clock():
    return 1000.0


def test_query_snapshot_when_intelligence_off(tmp_path, src_ok):
    p = str(tmp_path / "m.db")
    a = MemoryCore(p, clock=_fixed_clock)
    for i in range(3):
        a.write("semantic", f"alpha beta {i}", src_ok)
    before = [(h["item"]["id"], h["score"])
              for h in a.query("alpha", k=3, track=False)]
    a._store.close()
    b = MemoryCore(p, clock=_fixed_clock)
    after = [(h["item"]["id"], h["score"])
             for h in b.query("alpha", k=3, track=False)]
    assert before == after
    b._store.close()


def test_write_gate_off_by_default(tmp_path, src_ok):
    core = MemoryCore(str(tmp_path / "m.db"))
    assert core._slot("write_gate_enabled", False) is False
    r = core.write("semantic", "derived note", src_ok,
                   source_channel="user_message",
                   gate_utility=0.01, gate_surprise=0.0)
    assert r["status"] not in ("quarantined",)
    assert core.write_stats()["gate_reject"] == 0


def test_schema_additive_and_reopen(tmp_path, src_ok):
    p = str(tmp_path / "m.db")
    core = MemoryCore(p)
    n = core.stats()["count"]
    core._store.close()
    core2 = MemoryCore(p)
    expected = {"item_vectors", "entities", "entity_mentions",
                "entity_relations", "ingest_runs", "jobs", "belief_state",
                "schema_links"}
    got = {r[0] for r in core2._store._conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert expected <= got
    assert core2.stats()["count"] == n
    core2._store.close()


def test_schema_mem_defaults_are_off(tmp_path):
    core = MemoryCore(str(tmp_path / "m.db"))
    assert core._slot("schema_units_enabled", False) is False
    assert core._slot("schema_links_enabled", False) is False
    assert core._slot("schema_retrieval_enabled", False) is False
    assert core._slot("schema_update_enabled", False) is False
    row = core._store._conn.execute(
        "SELECT COUNT(*) AS n FROM schema_links").fetchone()
    assert int(row["n"]) == 0
    core._store.close()
