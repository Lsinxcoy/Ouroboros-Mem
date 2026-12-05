"""E3-3: pages are views over items; evidence must stay active."""

import pytest

from ouroboros_mem.errors import InvalidPayload
from ouroboros_mem.intelligence.pages import page_is_stale


def _seed(mem, src_ok):
    return [mem.write("semantic", f"profile evidence {i}", src_ok)["id"]
            for i in range(2)]


def test_page_reuses_items(mem, src_ok):
    ids = _seed(mem, src_ok)
    r = mem.rebuild_page("profile", "用户", evidence_ids=ids)
    item = mem._store.get(r["id"])
    assert item["node_type"] == "concept"
    assert item["slot"] == "page:profile:用户"
    assert item["structured"]["evidence_ids"] == ids


def test_rebuild_idempotent(mem, src_ok):
    ids = _seed(mem, src_ok)
    a = mem.rebuild_page("profile", "用户", evidence_ids=ids)
    b = mem.rebuild_page("profile", "用户", evidence_ids=ids)
    assert a["id"] == b["id"]
    assert b["unchanged"]


def test_page_stale_after_invalidate(mem, src_ok):
    ids = _seed(mem, src_ok)
    page = mem.rebuild_page("profile", "用户", evidence_ids=ids)
    mem._store.invalidate(ids[0], mem._clock(), reason="gone")
    assert page_is_stale(mem, page["id"])


def test_page_requires_active_evidence(mem, src_ok):
    ids = _seed(mem, src_ok)
    mem._store.set_valid_to(ids[0], mem._clock())
    with pytest.raises(InvalidPayload):
        mem.rebuild_page("profile", "用户", evidence_ids=ids)


def test_page_taint_inherited(mem):
    e = mem.write("semantic", "tainted evidence",
                  {"type": "tool_output", "trust": 0.2, "tainted": 1})
    page = mem.rebuild_page("topic_summary", "安全", evidence_ids=[e["id"]])
    assert int(mem._store.get(page["id"])["tainted"]) == 1
