"""E0-1: recall event ledger (query-level, delivered ids, zero-result)."""


def _events(mem):
    return mem.retrieval_events(limit=50)


def test_query_records_event(mem, src_ok):
    mem.write("semantic", "alpha beta gamma", src_ok)
    hits = mem.query("alpha")
    ev = _events(mem)
    assert len(ev) == 1
    assert ev[0]["n_hits"] == len(hits)
    assert ev[0]["selected_ids"] == [h["item"]["id"] for h in hits]
    assert ev[0]["scores"] == [round(float(h["score"]), 6) for h in hits]
    assert ev[0]["mode"] == "query"
    assert ev[0]["used_ids"] is None


def test_zero_result_event(mem, src_ok):
    mem.write("semantic", "alpha beta", src_ok)
    mem.query("zzz-not-present")
    ev = _events(mem)[0]
    assert ev["n_hits"] == 0
    assert ev["zero_result"] == 1
    assert ev["selected_ids"] == []


def test_event_selected_is_delivered_not_candidates(mem, src_ok):
    for i in range(4):
        mem.write("semantic", f"alpha alpha item {i}", src_ok)
    hits = mem.query("alpha", k=2)
    ev = _events(mem)[0]
    assert len(ev["selected_ids"]) <= 2
    assert len(ev["selected_ids"]) == len(hits)


def test_recall_records_mode_once(mem, src_ok):
    mem.write("semantic", "alpha beta gamma", src_ok)
    mem.recall("alpha", mode="by_query")
    ev = _events(mem)
    assert len(ev) == 1
    assert ev[0]["mode"] == "recall:by_query"
    assert ev[0]["n_hits"] >= 1


def test_budget_dropped_not_selected(mem, src_ok):
    for i in range(5):
        mem.write("semantic", "alpha " + ("x" * 80) + f" {i}", src_ok)
    res = mem.query("alpha", k=5, max_tokens=30, return_meta=True)
    ev = _events(mem)[0]
    assert res["dropped_for_budget"] > 0
    assert ev["dropped_for_budget"] == res["dropped_for_budget"]
    assert len(ev["selected_ids"]) == len(res["hits"])


def test_event_used_ids_null_before_attribution(mem, src_ok):
    mem.write("semantic", "alpha beta", src_ok)
    mem.query("alpha")
    assert _events(mem)[0]["used_ids"] is None


def test_events_can_be_disabled(tmp_path):
    from ouroboros_mem import MemoryCore

    core = MemoryCore(str(tmp_path / "m.db"), config={"recall_events": False})
    core.write("semantic", "alpha beta", {"type": "interaction", "trust": 0.9})
    core.query("alpha")
    assert core.retrieval_events() == []
    assert core.dead_slots() == []
