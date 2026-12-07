"""Schema-unit contract tests: proposition validation and payload shapes."""
from ouroboros_mem.intelligence.contracts import MemoryCandidate, Proposition
from ouroboros_mem.intelligence.schema_units import schema_payload, validate_proposition


def _cand(**kwargs):
    base = dict(kind="semantic", content="用户住在上海",
                evidence="我住在上海", confidence=0.9)
    base.update(kwargs)
    return MemoryCandidate(**base)


def test_proposition_content_must_match_candidate_content():
    cand = _cand(proposition=Proposition(content="用户住在北京",
                                         keywords=("上海",)))
    assert validate_proposition("我住在上海", cand, {}) == "schema-content-mismatch"


def test_keywords_cap_is_enforced():
    cand = _cand(proposition=Proposition(
        content="用户住在上海",
        keywords=tuple(f"k{i}" for i in range(20))))
    assert validate_proposition("我住在上海", cand,
                                {"schema_max_keywords": 12}) == "schema-keywords-cap"


def test_tags_cap_is_enforced():
    cand = _cand(proposition=Proposition(
        content="用户住在上海",
        tags=tuple(f"t{i}" for i in range(20))))
    assert validate_proposition("我住在上海", cand,
                                {"schema_max_tags": 8}) == "schema-tags-cap"


def test_invalid_source_span_is_rejected():
    cand = _cand(proposition=Proposition(content="用户住在上海",
                                         source_span=(0, 99)))
    assert validate_proposition("我住在上海", cand, {}) == "schema-span-invalid"


def test_non_string_argument_is_rejected():
    cand = _cand(proposition=Proposition(content="用户住在上海",
                                         arguments=("用户", 3)))  # type: ignore[arg-type]
    assert validate_proposition("我住在上海", cand, {}) == "schema-arguments-invalid"


def test_valid_proposition_payload_is_json_safe():
    cand = _cand(proposition=Proposition(
        content="用户住在上海",
        keywords=("上海", "居住"),
        tags=("profile",),
        predicate="live_in",
        arguments=("用户", "上海"),
        source_span=(0, 5)))
    assert validate_proposition("我住在上海", cand, {}) is None
    payload = schema_payload(cand)
    assert payload["content"] == "用户住在上海"
    assert payload["keywords"] == ["上海", "居住"]
    assert payload["tags"] == ["profile"]
    assert payload["predicate"] == "live_in"
    assert payload["arguments"] == ["用户", "上海"]
    assert payload["source_span"] == [0, 5]


def test_empty_proposition_is_ignored_when_schema_disabled():
    """A candidate without a proposition stays a normal candidate."""
    cand = _cand(proposition=None)
    payload = schema_payload(cand)
    assert payload == {}


def test_schema_flag_off_keeps_legacy_shape(tmp_path):
    from ouroboros_mem import MemoryCore
    from ouroboros_mem.intelligence import FakeExtractor

    core = MemoryCore(str(tmp_path / "m.db"),
                      config={"intelligence_enabled": True})
    cand = _cand(proposition=Proposition(content="用户住在上海",
                                         keywords=("上海",)))
    core.ingest_turn("我住在上海", "", extractor=FakeExtractor([cand]),
                     inline=True)
    item = core._store.get(core._store.all_items()[-1]["id"])
    assert item["schema_unit"] == 0
    assert "schema" not in (item["structured"] or {})


def test_schema_flag_on_persists_payload(tmp_path):
    from ouroboros_mem import MemoryCore
    from ouroboros_mem.intelligence import FakeExtractor

    core = MemoryCore(str(tmp_path / "m.db"),
                      config={"intelligence_enabled": True,
                              "schema_units_enabled": True})
    cand = _cand(proposition=Proposition(
        content="用户住在上海",
        keywords=("上海",),
        tags=("profile",),
        predicate="live_in",
        arguments=("用户", "上海")))
    result = core.ingest_turn("我住在上海", "", extractor=FakeExtractor([cand]),
                              inline=True)
    assert result["schema_ids"]
    item = core._store.get(result["schema_ids"][0])
    assert item["schema_unit"] == 1
    assert item["structured"]["schema"]["keywords"] == ["上海"]
    assert item["structured"]["source_item_ids"] == result["raw_ids"]
