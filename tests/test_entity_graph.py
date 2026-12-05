"""E3-2: entity normalization, relations, as_of expansion, taint filter."""

from ouroboros_mem import MemoryCore
from ouroboros_mem.intelligence.entities import EntityGraph


def _core(tmp_path):
    return MemoryCore(str(tmp_path / "m.db"))


def test_alias_normalization(tmp_path):
    core = _core(tmp_path)
    eg = EntityGraph(core)
    eid = eg.upsert_entity("Acme", "org", aliases=["ACME Inc."])
    hits = eg.lookup("acme inc.")
    assert hits and hits[0]["id"] == eid


def test_mentions_and_expand(tmp_path, src_ok):
    core = _core(tmp_path)
    eg = EntityGraph(core)
    a = core.write("semantic", "Acme 公司", src_ok)["id"]
    c = core.write("semantic", "Bob 在 Acme 工作", src_ok)["id"]
    e1 = eg.upsert_entity("Acme", "org")
    e2 = eg.upsert_entity("Bob", "person")
    eg.add_mention(e1, a, "Acme")
    eg.add_mention(e2, c, "Bob")
    eg.add_relation(e1, e2, "works_at")
    rows = eg.expand([a], hops=1)
    assert any(r["item_id"] == c for r in rows)


def test_as_of_filters_relations(tmp_path, src_ok):
    core = _core(tmp_path)
    eg = EntityGraph(core)
    a = core.write("semantic", "Acme 公司", src_ok)["id"]
    c = core.write("semantic", "Bob 在 Acme 工作", src_ok)["id"]
    e1 = eg.upsert_entity("Acme", "org")
    e2 = eg.upsert_entity("Bob", "person")
    eg.add_mention(e1, a, "Acme")
    eg.add_mention(e2, c, "Bob")
    future = core._clock() + 1000
    eg.add_relation(e1, e2, "works_at", valid_from=future)
    rows = eg.expand([a], hops=1, as_of=core._clock())
    assert not any(r["item_id"] == c for r in rows)


def test_graph_expand_excludes_tainted(tmp_path, src_ok):
    core = _core(tmp_path)
    eg = EntityGraph(core)
    a = core.write("semantic", "Acme 公司", src_ok)["id"]
    c = core.write("semantic", "Bob 在 Acme 工作", src_ok)["id"]
    core._store.set_tainted(c)
    e1 = eg.upsert_entity("Acme", "org")
    e2 = eg.upsert_entity("Bob", "person")
    eg.add_mention(e1, a, "Acme")
    eg.add_mention(e2, c, "Bob")
    eg.add_relation(e1, e2, "works_at")
    rows = core.graph_expand([a])
    assert not any(r["item_id"] == c for r in rows)
