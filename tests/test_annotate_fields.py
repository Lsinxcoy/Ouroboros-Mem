"""W5: annotate 字段供给（evidence/gist 写入面）。

evidence 档找 structured.evidence_ids/negative_evidence/evidence_refs，
generative 找 structured.gist——两键无人写导致两档恒 degraded。
槽 `annotate_fields` 开时写入面补：gist（首句截取）、evidence 四元组
（task/regime/strength/timestamp，判据 2605.00073 #6/#7/#8：strength 序数按 authority 映射，
只存不用）、evidence_ids=[自身id]、evidence_refs=[source_ref/session]。
关槽时 structured 逐字不变。
"""
from ouroboros_mem import MemoryCore


def _get_st(m, item_id):
    import json as _json
    row = m._store._conn.execute(
        "SELECT structured FROM items WHERE id=?", (item_id,)).fetchone()
    return _json.loads(row[0] or "{}") if row else {}


def test_annotate_fields_on_supplies_evidence_and_gist(tmp_path):
    m = MemoryCore(str(tmp_path / "w5.db"))
    m._config.update({"annotate_fields": True})
    r = m.write("episodic", "部署流程必须先停母巢再启动服务，验证三项检查清单。",
                {"type": "interaction", "trust": 0.9, "session": "s-w5",
                 "ref": "turn-42"})
    st = _get_st(m, r["id"])
    assert st.get("gist"), st
    assert st.get("evidence_ids") == [r["id"]], st
    ev = st.get("evidence") or {}
    assert {"task", "regime", "strength", "timestamp"} <= set(ev), ev
    assert st.get("evidence_refs"), st
    # evidence 档不再降级
    res = m.recall("部署", k=5, mode="evidence")
    assert (res.meta or {}).get("degraded") is not True, res.meta
    assert (res.meta or {}).get("activation", {}).get("transform_applied") is True
    # generative 档不再降级
    res2 = m.recall("部署", k=5, mode="generative")
    assert (res2.meta or {}).get("degraded") is not True, res2.meta


def test_annotate_fields_off_keeps_structured_clean(tmp_path):
    m = MemoryCore(str(tmp_path / "w5b.db"))
    r = m.write("episodic", "部署流程必须先停母巢再启动服务。",
                {"type": "interaction", "trust": 0.9, "session": "s-w5b"})
    st = _get_st(m, r["id"])
    assert "gist" not in st and "evidence_ids" not in st and "evidence" not in st, st
