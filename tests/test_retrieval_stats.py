"""E0-1: retrieval stats — None when denominator is zero, never fake 0."""


def test_empty_stats_are_none(mem):
    s = mem.retrieval_stats()
    assert s["n_retrievals"] == 0
    assert s["hit_rate"] is None
    assert s["zero_rate"] is None
    assert s["used_rate"] is None
    assert s["avg_k"] is None


def test_hit_rate_and_zero_result(mem, src_ok):
    mem.write("semantic", "alpha beta", src_ok)
    mem.query("alpha")          # hit
    mem.query("nothing-here")   # zero
    s = mem.retrieval_stats()
    assert s["n_retrievals"] == 2
    assert s["n_with_hits"] == 1
    assert s["n_zero"] == 1
    assert s["hit_rate"] == 0.5
    assert s["zero_rate"] == 0.5


def test_by_mode(mem, src_ok):
    mem.write("semantic", "alpha beta", src_ok)
    mem.query("alpha")
    mem.recall("alpha", mode="by_query")
    s = mem.retrieval_stats()
    modes = {m["mode"]: m for m in s["by_mode"]}
    assert modes["query"]["n"] == 1
    assert modes["recall:by_query"]["n"] == 1


def test_used_rate_none_until_attributed(mem, src_ok):
    mem.write("semantic", "alpha beta", src_ok)
    res = mem.query("alpha", k=1, return_meta=True)
    assert mem.retrieval_stats()["used_rate"] is None
    mem.attribute_recall(res["recall_id"], [])
    assert mem.retrieval_stats()["attributed"] == 1
    assert mem.retrieval_stats()["used_rate"] == 0.0
