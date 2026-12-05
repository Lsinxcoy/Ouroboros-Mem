"""E2-5: offline dream consolidation — originals untouched, evidence required."""

import hashlib


def _hash(content):
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def _seed(mem):
    src = {"type": "interaction", "trust": 0.9}
    ids = []
    for i in range(4):
        r = mem.write("semantic", f"alpha beta gamma delta item {i}", src)
        ids.append(r["id"])
    return ids


def test_dry_run_no_write(mem):
    _seed(mem)
    before = len(mem._store.all_items())
    res = mem.dream(window=50)
    assert res["dry_run"]
    assert res["candidates"]
    assert len(mem._store.all_items()) == before


def test_originals_hash_unchanged(mem):
    ids = _seed(mem)
    before = {i: _hash(mem._store.get(i)["content"]) for i in ids}
    res = mem.dream(window=50, dry_run=False)
    assert res["written"]
    after = {i: _hash(mem._store.get(i)["content"]) for i in ids}
    assert before == after


def test_only_new_items(mem):
    _seed(mem)
    before = {it["id"] for it in mem._store.all_items()}
    res = mem.dream(window=50, dry_run=False)
    new_ids = {it["id"] for it in mem._store.all_items()} - before
    assert set(res["written"]) == new_ids
    assert len(new_ids) >= 1


def test_evidence_ref_required(mem):
    res = mem.dream(window=50, dry_run=False)
    for cand in res["candidates"]:
        assert cand["evidence_ids"]
    for wid in res["written"]:
        item = mem._store.get(wid)
        assert item["structured"]["evidence_ids"]
