"""Schema-link storage tests: additive table, time-bounded reads, unit filter."""
from ouroboros_mem import MemoryCore


SRC = {"type": "interaction", "trust": 0.9, "ref": "test:link"}


def _schema_item(core, content, *, scope="default"):
    return core.write("semantic", content, SRC,
                      structured={"schema_unit": True},
                      schema_unit=True, scope=scope)


def test_schema_link_roundtrip_and_expiry(tmp_path):
    core = MemoryCore(str(tmp_path / "m.db"),
                      config={"schema_units_enabled": True}, clock=lambda: 1000.0)
    a = _schema_item(core, "fact a")
    b = _schema_item(core, "fact b")
    inserted, link_id = core._store.add_schema_link(
        from_item_id=a["id"], to_item_id=b["id"], relation="schema_link",
        confidence=0.8, reason="same key", evidence="keys",
        model_id="fake", prompt_version="v1", scope="default",
        valid_from=1000.0)
    assert inserted is True
    assert link_id.startswith("L-")
    rows = core._store.schema_links_of(a["id"])
    assert rows[0]["to_item_id"] == b["id"]
    assert rows[0]["confidence"] == 0.8
    assert core._store.schema_links_of(a["id"], now=1001.0)
    assert core._store.expire_schema_link(link_id, 2000.0) is True
    assert core._store.schema_links_of(a["id"], now=2001.0) == []


def test_schema_link_duplicate_is_idempotent(tmp_path):
    core = MemoryCore(str(tmp_path / "m.db"),
                      config={"schema_units_enabled": True}, clock=lambda: 1000.0)
    a = _schema_item(core, "fact a")
    b = _schema_item(core, "fact b")
    first = core._store.add_schema_link(
        from_item_id=a["id"], to_item_id=b["id"], relation="schema_link",
        confidence=0.8, reason="same", scope="default")
    second = core._store.add_schema_link(
        from_item_id=a["id"], to_item_id=b["id"], relation="schema_link",
        confidence=0.9, reason="again", scope="default")
    assert first[0] is True
    assert second[0] is False
    assert second[1] == first[1]


def test_schema_unit_items_filters_non_units_and_inactive(tmp_path):
    core = MemoryCore(str(tmp_path / "m.db"),
                      config={"schema_units_enabled": True}, clock=lambda: 1000.0)
    raw = core.write("episodic", "raw", SRC)
    a = _schema_item(core, "fact a")
    b = _schema_item(core, "fact b", scope="team")
    core._store.set_valid_to(a["id"], 1500.0)
    rows = core._store.schema_unit_items()
    ids = {r["id"] for r in rows}
    assert a["id"] not in ids
    assert b["id"] in ids
    assert raw["id"] not in ids
    team = core._store.schema_unit_items(scope="team")
    assert {r["id"] for r in team} == {b["id"]}


def test_validate_schema_links_rejects_raw_and_self(tmp_path):
    from ouroboros_mem.intelligence.contracts import SchemaLinkCandidate
    from ouroboros_mem.intelligence.schema_links import validate_schema_links

    core = MemoryCore(str(tmp_path / "m.db"),
                      config={"schema_units_enabled": True}, clock=lambda: 1000.0)
    raw = core.write("episodic", "raw", SRC)
    a = _schema_item(core, "fact a")
    b = _schema_item(core, "fact b")
    views = {v.item_id: v for v in core.schema_unit_views([a["id"], b["id"]])}
    accepted, rejected = validate_schema_links(
        [SchemaLinkCandidate(from_id=a["id"], to_id=raw["id"], reason="bad"),
         SchemaLinkCandidate(from_id=a["id"], to_id=a["id"], reason="self")],
        units_by_id=views,
        active_ids={raw["id"], a["id"], b["id"]},
        scopes={raw["id"]: "default", a["id"]: "default", b["id"]: "default"},
        max_per_unit=8, min_confidence=0.6)
    assert accepted == []
    assert {r["reason"] for r in rejected} == {
        "target-not-schema-unit", "self-link"}


def test_link_schema_units_writes_and_rejects_over_cap(tmp_path):
    from ouroboros_mem.intelligence.contracts import SchemaLinkCandidate

    core = MemoryCore(str(tmp_path / "m.db"),
                      config={"schema_units_enabled": True,
                              "schema_link_max_per_unit": 1}, clock=lambda: 1000.0)
    a = _schema_item(core, "fact a")
    b = _schema_item(core, "fact b")
    c = _schema_item(core, "fact c")
    first = core.link_schema_units(
        [SchemaLinkCandidate(from_id=a["id"], to_id=b["id"],
                             confidence=0.8, reason="ok")],
        model_id="fake", prompt_version="v1")
    assert first["written"] == 1
    second = core.link_schema_units(
        [SchemaLinkCandidate(from_id=a["id"], to_id=c["id"],
                             confidence=0.8, reason="cap")],
        model_id="fake", prompt_version="v1")
    assert second["written"] == 0
    assert second["rejected"][0]["reason"] == "over-cap"
    assert core.schema_links(a["id"])[0]["to_item_id"] == b["id"]


def test_schema_candidates_excludes_self_and_orders_by_overlap(tmp_path):
    core = MemoryCore(str(tmp_path / "m.db"),
                      config={"schema_units_enabled": True}, clock=lambda: 1000.0)
    a = _schema_item(core, "Evan loses keys")
    b = _schema_item(core, "Evan misplaced keys again")
    c = _schema_item(core, "unrelated weather")
    views = core.schema_candidates(a["id"], k=2)
    ids = [v.item_id for v in views]
    assert a["id"] not in ids
    assert b["id"] in ids
    assert c["id"] not in ids

