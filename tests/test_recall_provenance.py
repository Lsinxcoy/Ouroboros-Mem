"""F1/F2: recall provenance (requested mode vs actual source) + degraded marks.

修复方案 2026-12-13 §4 F1/F2：台账 route_stats 增 actual_source/
degraded_reason/activation 三件套；恒等回退必须 degraded；统计面双口径。
"""
import json

from ouroboros_mem import MemoryCore


def _src(**kw):
    d = {"type": "interaction", "trust": 0.9, "session": "prov"}
    d.update(kw)
    return d


def _mem(tmp_path):
    return MemoryCore(str(tmp_path / "prov.db"))


def _last_event(m):
    return m.retrieval_events(limit=5)[0]


def test_by_query_ledger_records_actual_source(tmp_path):
    m = _mem(tmp_path)
    m.write("semantic", "deploy friday alpha", _src())
    res = m.recall("deploy", k=3, mode="by_query")
    assert res.hits
    ev = _last_event(m)
    rs = ev["route_stats"]
    assert rs["requested_mode"] == "by_query"
    assert rs["actual_source"] == "by_query_lexical"
    assert rs["activation"]["bigram_n"] >= 0
    assert rs["degraded"] is False
    # 返回 meta 同步带 actual_source（消费者可直读）
    assert res.meta.get("actual_source") == "by_query_lexical"


def test_by_query_no_lexical_fallback_marked(tmp_path):
    m = _mem(tmp_path)
    m.write("semantic", "alpha bravo charlie", _src())
    res = m.recall("zzzqqq-not-present", k=3, mode="by_query")
    ev = _last_event(m)
    rs = ev["route_stats"]
    assert rs["actual_source"] == "global_fallback"
    assert rs["degraded"] is True
    assert rs["degraded_reason"] == "no-lexical-hit"


def test_wrapper_identity_is_marked_degraded(tmp_path):
    m = _mem(tmp_path)
    m.write("semantic", "deploy friday alpha", _src())
    # evidence 无字段 → 恒等，必须显式 degraded，actual_source 透传 base
    res = m.recall("deploy", k=3, mode="evidence")
    assert res.meta.get("degraded") is True
    assert res.meta.get("degraded_reason") == "no_evidence_fields"
    assert res.meta.get("actual_source") in ("by_query_lexical", "global_fallback")
    ev = _last_event(m)
    assert ev["route_stats"]["requested_mode"] == "evidence"
    assert ev["route_stats"]["actual_source"] == res.meta["actual_source"]


def test_generative_no_gist_is_degraded(tmp_path):
    m = _mem(tmp_path)
    m.write("semantic", "deploy friday alpha", _src())
    res = m.recall("deploy", k=3, mode="generative")
    assert res.meta.get("degraded") is True
    assert res.meta.get("degraded_reason") == "no_gist_fields"
    assert res.text == ""


def test_confident_declares_label_semantics(tmp_path):
    m = _mem(tmp_path)
    m.write("semantic", "deploy friday alpha", _src())
    res = m.recall("deploy", k=3, mode="confident")
    assert res.meta.get("confidence_semantics") == "importance_label_not_probability"
    assert res.meta.get("actual_source") in ("by_query_lexical", "global_fallback")


def test_goal_no_goal_marks_reason(tmp_path):
    m = _mem(tmp_path)
    a = m.write("semantic", "deploy friday alpha", _src())
    res = m.recall("deploy", k=3, mode="goal_directed")
    assert res.meta.get("degraded") is True
    assert res.meta.get("degraded_reason") == "no_goal"
    assert a["id"] in {h["item"]["id"] for h in res.hits}


def test_four_network_declares_view_only(tmp_path):
    m = _mem(tmp_path)
    m.write("semantic", "deploy friday alpha", _src())
    res = m.recall("deploy", k=3, mode="four_network")
    assert res.meta.get("view_only") is True
    assert res.meta.get("actual_source") == "four_network_view"
    assert res.meta.get("activation", {}).get("query_ignored") is True


def test_global_declares_actual_source(tmp_path):
    m = _mem(tmp_path)
    m.write("semantic", "deploy friday alpha", _src())
    res = m.recall("", k=3, mode="global")
    assert res.meta.get("actual_source") == "global"


def test_memory_v2_facade_sources(tmp_path):
    m = _mem(tmp_path)
    m.write("semantic", "deploy friday alpha", _src())
    r_empty = m.recall("", k=3, mode="memory_v2")
    assert r_empty.meta.get("actual_source") == "global_fallback"
    r_q = m.recall("deploy", k=3, mode="memory_v2")
    assert r_q.meta.get("actual_source") in ("by_query_lexical", "global_fallback")


def test_stats_split_by_actual_source(tmp_path):
    m = _mem(tmp_path)
    a = m.write("semantic", "deploy friday alpha", _src())
    r1 = m.recall("deploy", k=3, mode="by_query")
    m.record_utility([a["id"]], helpful=True, query_id=r1.meta["recall_id"])
    stats = m.recall_mode_stats()
    assert "by_mode" in stats and "by_actual_source" in stats
    assert stats["by_actual_source"]["by_query_lexical"]["n"] >= 1
    assert stats["by_actual_source"]["by_query_lexical"]["helpful_rate"] > 0
    # 旧顶层按 mode 分组保留（下游 library_health 兼容）
    assert "recall:by_query" in stats


def test_ledger_route_stats_backward_compatible_old_rows(tmp_path):
    m = _mem(tmp_path)
    m.write("semantic", "deploy friday alpha", _src())
    # 写一行旧格式 route_stats（只有 degraded 布尔），统计面不得崩
    m._recall_ledger.record(
        recall_id="Q-old-1", ts=m._clock(), query="deploy", mode="recall:by_query",
        scope=None, k=3, n_hits=1, selected_ids=["x"], scores=[1.0],
        route_stats={"degraded": False},
    )
    stats = m.recall_mode_stats()
    assert "by_actual_source" in stats
