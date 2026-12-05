"""E2-1: SELF zone — user channel only, protected, version-chain only."""

import pytest

from ouroboros_mem.errors import InvalidPayload


def test_identity_requires_user_channel(mem):
    with pytest.raises(InvalidPayload):
        mem.write_identity("identity text",
                           source={"type": "tool_output", "trust": 0.9})


def test_identity_protected(mem, src_ok):
    r = mem.write_identity("用户要求：先给结论", source=src_ok)
    assert r["protected"] == 1
    assert int(mem._store.get(r["id"])["protected"]) == 1


def test_identity_not_forgotten(mem, src_ok):
    r = mem.write_identity("用户要求：先给结论", source=src_ok)
    mem._store._conn.execute(
        "UPDATE items SET access_count=0, created_at=? WHERE id=?",
        (mem._clock() - 365 * 86400, r["id"]))
    mem._store._commit()
    mem.forget("retention", dry_run=False)
    assert mem._store.get(r["id"])["tier"] != "archived"
    plan = mem.maintain()["decisions"]
    d = next(x for x in plan if x["item_id"] == r["id"])
    assert d["action"] == "KEEP"


def test_identity_version_chain_only(mem, src_ok):
    r = mem.write_identity("版本一", source=src_ok)
    mem.revise_identity(r["id"], "版本二", source=src_ok)
    mem.revise_identity(r["id"], "版本三", source=src_ok)
    item = mem._store.get(r["id"])
    assert item["content"] == "版本三"
    assert item["version"] >= 2
    assert len(mem.versions(r["id"])) >= 3
    assert int(item["protected"]) == 1


def test_identity_read_counts_access(mem, src_ok):
    r = mem.write_identity("用户要求：先给结论", source=src_ok)
    before = int(mem._store.get(r["id"])["access_count"])
    mem.query("用户要求", k=3)
    assert int(mem._store.get(r["id"])["access_count"]) == before + 1
