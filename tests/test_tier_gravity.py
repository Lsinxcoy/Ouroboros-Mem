"""E2-3: promotion thresholds and gravity ordering."""

from ouroboros_mem.lifecycle import gravity


def _age_and_access(mem, item_id, age_s, access):
    mem._store._conn.execute(
        "UPDATE items SET access_count=?, created_at=? WHERE id=?",
        (access, mem._clock() - age_s, item_id))
    mem._store._commit()


def test_promotion_thresholds(mem, src_ok):
    r = mem.write("semantic", "alpha beta", src_ok,
                  importance=0.5, memory_tier="working")
    _age_and_access(mem, r["id"], 120, 2)
    res = mem.promote(r["id"])
    assert res["promoted"]
    assert res["to"] == "episodic"


def test_promotion_criteria_not_met(mem, src_ok):
    r = mem.write("semantic", "alpha beta", src_ok,
                  importance=0.1, memory_tier="working")
    res = mem.promote(r["id"])
    assert not res["promoted"]
    assert res["reason"] == "criteria-not-met"


def test_gravity_monotonic():
    a = {"importance": 0.5, "access_count": 1, "created_at": 100.0}
    b = {"importance": 0.5, "access_count": 10, "created_at": 100.0}
    assert gravity(b, 200.0, 1.0) > gravity(a, 200.0, 1.0)


def test_default_ranking_unchanged(mem, src_ok):
    for i in range(3):
        mem.write("semantic", f"alpha item {i}", src_ok)
    default = [h["item"]["id"] for h in mem.query("alpha", k=3, track=False)]
    explicit = [h["item"]["id"] for h in mem.query("alpha", k=3, track=False,
                                                   order="score")]
    assert default == explicit
    grav = mem.query("alpha", k=3, track=False, order="gravity")
    assert all("gravity" in h for h in grav)
