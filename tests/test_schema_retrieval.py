"""Schema retrieval channel tests: off by default, opt-in fifth channel."""
from ouroboros_mem import MemoryCore
from ouroboros_mem.intelligence import FakeEmbedder


SRC = {"type": "interaction", "trust": 0.9, "ref": "test:retrieval"}


def _core(tmp_path, *, enabled=False):
    core = MemoryCore(str(tmp_path / "m.db"),
                      config={"intelligence_enabled": True,
                              "schema_units_enabled": True,
                              "schema_retrieval_enabled": enabled},
                      clock=lambda: 1000.0)
    core.bind_intelligence(embedder=FakeEmbedder(dim=8))
    return core


def _unit(core, content, keywords=("keys",), scope="default"):
    return core.write("semantic", content, SRC,
                      structured={"schema_unit": True,
                                  "schema": {"keywords": list(keywords),
                                             "tags": ["test"]}},
                      schema_unit=True, scope=scope)


def test_schema_channel_is_absent_when_disabled(tmp_path):
    core = _core(tmp_path, enabled=False)
    _unit(core, "Evan loses keys")
    meta = core.query_hybrid_v2("keys", k=3, return_meta=True)
    assert "schema" not in meta["channels"]


def test_schema_channel_is_present_when_enabled_and_expands_links(tmp_path):
    core = _core(tmp_path, enabled=True)
    a = _unit(core, "Evan loses keys")
    b = _unit(core, "Evan misplaced keys again", keywords=("keys", "again"))
    core.link_schema_units([
        __import__("ouroboros_mem.intelligence.contracts", fromlist=["SchemaLinkCandidate"])
        .SchemaLinkCandidate(from_id=a["id"], to_id=b["id"], confidence=0.9,
                             reason="same entity")
    ], model_id="fake", prompt_version="v1")
    meta = core.query_hybrid_v2("keys", k=5, return_meta=True)
    assert "schema" in meta["channels"]
    assert any(h["breakdown"].get("via_schema_link") for h in meta["hits"])


def test_schema_channel_does_not_leak_cross_scope(tmp_path):
    core = _core(tmp_path, enabled=True)
    a = _unit(core, "Evan loses keys", scope="team-a")
    b = _unit(core, "Evan misplaced keys", keywords=("keys",), scope="team-b")
    core.link_schema_units([
        __import__("ouroboros_mem.intelligence.contracts", fromlist=["SchemaLinkCandidate"])
        .SchemaLinkCandidate(from_id=a["id"], to_id=b["id"], confidence=0.9,
                             reason="bad scope")
    ], model_id="fake", prompt_version="v1")
    meta = core.query_hybrid_v2("keys", k=5, scope="team-a", return_meta=True)
    ids = {h["item"]["id"] for h in meta["hits"]}
    assert b["id"] not in ids


def test_schema_channel_prefilter_caps_scored_candidates(tmp_path, monkeypatch):
    core = MemoryCore(str(tmp_path / "m.db"),
                      config={"intelligence_enabled": True,
                              "schema_units_enabled": True,
                              "schema_retrieval_enabled": True,
                              "schema_scan_max": 2},
                      clock=lambda: 1000.0)
    core.bind_intelligence(embedder=FakeEmbedder(dim=8))
    for index in range(10):
        _unit(core, f"target fact {index}", keywords=("target",))

    import ouroboros_mem.api as api
    seen = []
    real_score_items = api.score_items

    def spy(query, items, **kwargs):
        seen.append(len(items))
        return real_score_items(query, items, **kwargs)

    monkeypatch.setattr(api, "score_items", spy)
    hits = core._schema_channel("target fact", k=2, as_of=None, scope=None,
                                safe=True, use_schema=True)
    assert seen, "schema channel never scored a candidate set"
    assert max(seen) <= 2
    assert hits
