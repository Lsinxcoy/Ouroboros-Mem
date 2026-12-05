"""E1-5: maintenance receipts — value evidence, never age alone."""

import json


def _write_item(mem, content="ordinary note", **kw):
    return mem.write("semantic", content, {"type": "interaction", "trust": 0.9}, **kw)


def _set(mem, item_id, **fields):
    sets = []
    params = []
    for k, v in fields.items():
        sets.append(f"{k}=?")
        params.append(v)
    params.append(item_id)
    mem._store._conn.execute(f"UPDATE items SET {', '.join(sets)} WHERE id=?", params)
    mem._store._commit()


def test_self_never_deleted(mem):
    r = _write_item(mem, "identity statement", structured={"self": True})
    _set(mem, r["id"], access_count=0, created_at=mem._clock() - 100 * 86400)
    plan = mem.maintain()["decisions"]
    d = next(x for x in plan if x["item_id"] == r["id"])
    assert d["action"] == "KEEP"
    assert "self-protected" in d["reasons"]


def test_unique_signature_protected(mem):
    r = mem.write_procedure("p1", ["read", "edit", "test"],
                            {"type": "interaction", "trust": 0.9},
                            verification={"round": 0}, failure_modes=["x"])
    _set(mem, r["id"], access_count=0, created_at=mem._clock() - 100 * 86400)
    plan = mem.maintain()["decisions"]
    d = next(x for x in plan if x["item_id"] == r["id"])
    assert d["action"] == "KEEP"
    assert "unique-signature" in d["reasons"]


def test_delete_requires_zero_access_and_effect(mem):
    r = _write_item(mem, "ordinary note")
    _set(mem, r["id"], access_count=0, created_at=mem._clock() - 100 * 86400)
    plan = mem.maintain()["decisions"]
    d = next(x for x in plan if x["item_id"] == r["id"])
    assert d["action"] == "DELETE"
    assert "zero-access" in d["reasons"] and "zero-effect" in d["reasons"]


def test_every_decision_logged(mem):
    for i in range(3):
        r = _write_item(mem, f"ordinary note {i}")
        _set(mem, r["id"], access_count=0)
    res = mem.maintain(dry_run=False)
    receipts = mem.maintenance_receipts()
    assert len(receipts) == len(res["decisions"])
    assert {x["decision"] for x in receipts} <= {"KEEP", "ARCHIVE", "DELETE", "MERGE"}


def test_dry_run_does_not_touch_db(mem):
    r = _write_item(mem, "ordinary note")
    _set(mem, r["id"], access_count=0)
    res = mem.maintain(dry_run=True)
    assert res["dry_run"]
    assert mem.maintenance_receipts() == []
    assert mem._store.get(r["id"]) is not None


def test_no_age_only_deletion(mem):
    r = _write_item(mem, "ordinary note")
    _set(mem, r["id"], access_count=2, created_at=mem._clock() - 100 * 86400)
    plan = mem.maintain()["decisions"]
    d = next(x for x in plan if x["item_id"] == r["id"])
    assert d["action"] == "ARCHIVE"
    assert "accessed-but-no-effect" in d["reasons"]
