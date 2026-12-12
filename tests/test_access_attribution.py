"""E0-2: access is attributed to delivered/used ids, not candidates."""

from ouroboros_mem.provider import MemoryProvider


def _access(mem, item_id):
    return int(mem._store.get(item_id)["access_count"])


def test_assemble_touches_only_used(mem, src_ok):
    ids = [mem.write("semantic", "alpha " + ("x" * 120) + f" {i}", src_ok)["id"]
           for i in range(3)]
    before = {i: _access(mem, i) for i in ids}
    res = mem.assemble_context("alpha", budget_tokens=140)
    used = set(res["used_ids"])
    assert used
    for i in ids:
        assert _access(mem, i) == before[i] + (1 if i in used else 0)
    assert res["recall_id"]
    assert res["dropped"] >= 1


def test_dropped_ids_untouched(mem, src_ok):
    ids = [mem.write("semantic", "alpha " + ("y" * 100) + f" {i}", src_ok)["id"]
           for i in range(3)]
    res = mem.assemble_context("alpha", budget_tokens=20)
    assert res["dropped"] >= 1
    for i in ids:
        if i not in res["used_ids"]:
            assert _access(mem, i) == 1  # write() starts access_count at 1


def test_provider_prefetch_attributes_delivered(mem, src_ok):
    ids = [mem.write("semantic", "alpha " + ("z" * 60) + f" {i}", src_ok)["id"]
           for i in range(3)]
    provider = MemoryProvider(mem, k=2)
    hits = provider.prefetch("alpha")
    returned = {h["item"]["id"] for h in hits}
    assert returned
    for i in ids:
        assert _access(mem, i) == (2 if i in returned else 1)


def test_provider_sync_turn_backfills_utility_w4(mem, src_ok):
    """W4 (spec §11): prefetch 投递后，回合结束 sync_turn 回填 record_utility——
    台账 effect_status='helpful'，utility 计数只增被投递的 id。"""
    ids = [mem.write("semantic", "alpha " + ("q" * 60) + f" {i}", src_ok)["id"]
           for i in range(3)]
    provider = MemoryProvider(mem, k=2)
    hits = provider.prefetch("alpha")
    delivered = [h["item"]["id"] for h in hits]
    assert delivered
    # prefetch 之后尚未回填：台账 effect 为空
    rid = mem._store._conn.execute(
        "SELECT recall_id FROM recall_events ORDER BY ts DESC LIMIT 1"
    ).fetchone()[0]
    row = mem.retrieval_events(limit=5)[0]
    assert row.get("effect_status") in (None, "")
    provider.sync_turn("user alpha turn", "assistant reply turn")
    row = mem.retrieval_events(limit=5)[0]
    assert row["recall_id"] == rid
    assert row.get("effect_status") == "helpful"
    util = mem._load_utility().get("items", {})
    for i in delivered:
        assert int(util[i]["helpful"]) >= 1
        assert int(util[i]["retrieved"]) >= 1
    # 未被投递的 id 不得有 utility 记录
    for i in ids:
        if i not in delivered:
            assert i not in util or int(util[i].get("helpful") or 0) == 0


def test_track_true_touches_delivered_not_candidates(mem, src_ok):
    ids = [mem.write("semantic", "alpha " + ("w" * 40) + f" {i}", src_ok)["id"]
           for i in range(5)]
    hits = mem.query("alpha", k=1)
    assert len(hits) == 1
    delivered = hits[0]["item"]["id"]
    for i in ids:
        assert _access(mem, i) == (2 if i == delivered else 1)


def test_attribution_idempotent(mem, src_ok):
    mem.write("semantic", "alpha beta", src_ok)
    res = mem.query("alpha", k=1, track=False, return_meta=True)
    first = mem.attribute_recall(res["recall_id"], [res["hits"][0]["item"]["id"]])
    second = mem.attribute_recall(res["recall_id"], [res["hits"][0]["item"]["id"]])
    assert first["ok"] and not first["already"]
    assert second["already"]
    assert _access(mem, res["hits"][0]["item"]["id"]) == 2
