"""E2-2: preference/belief counters — support, contradiction, evidence."""

import pytest

from ouroboros_mem.errors import InvalidPayload


def _pref(mem, stance, evidence):
    return mem.observe_preference(
        "输出风格", stance, evidence_refs=[evidence],
        source={"type": "interaction", "trust": 0.9, "ref": "u1"})


def test_preference_support(mem):
    r1 = _pref(mem, "先结论", "M1")
    r2 = _pref(mem, "先结论", "M2")
    assert r1["action"] == "created"
    assert r2["action"] == "supported"
    assert r2["support_count"] == 2
    rows = mem._store._conn.execute(
        "SELECT * FROM belief_state WHERE topic='输出风格'").fetchall()
    assert len(rows) == 1


def test_preference_contradiction_revises(mem):
    old = _pref(mem, "先结论", "M1")
    new = _pref(mem, "先铺垫", "M2")
    assert new["action"] == "revised"
    assert new["contradict_count"] == 1
    old_item = mem._store.get(old["item_id"])
    assert old_item["valid_to"] is not None
    assert mem._store.get(new["item_id"])["valid_to"] is None


def test_belief_requires_evidence(mem):
    with pytest.raises(InvalidPayload):
        mem.observe_preference("输出风格", "先结论", evidence_refs=[],
                               source={"type": "interaction", "trust": 0.9})


def test_belief_history_preserved(mem):
    old = _pref(mem, "先结论", "M1")
    new = _pref(mem, "先铺垫", "M2")
    versions_old = mem.versions(old["item_id"])
    assert versions_old
    assert mem._store.get(old["item_id"])["content"].startswith("偏好 输出风格")
    refs = mem._store.refs_of(new["item_id"], now=mem._clock())
    assert any(r[2] == "supersedes" for r in refs)
