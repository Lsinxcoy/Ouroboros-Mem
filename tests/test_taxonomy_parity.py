"""legacy core四套分类轴的契约测试（P0 Task 1）。"""
import pytest

from ouroboros_mem.errors import InvalidPayload
from ouroboros_mem import taxonomy


def test_counts_are_16_5_4_8():
    # 13 mother-node types + E2 extension: identity / preference / belief.
    assert len(taxonomy.NODE_TYPES) == 16
    assert len(taxonomy.MEMORY_TYPES) == 5
    assert len(taxonomy.NETWORKS) == 4
    assert len(taxonomy.MEMORY_TIERS) == 8


def test_invalid_node_type_raises():
    with pytest.raises(InvalidPayload):
        taxonomy.validate_taxonomy(node_type="bogus")


def test_valid_node_type_accepts_contract_value():
    assert taxonomy.validate_taxonomy(node_type="concept")["node_type"] == "concept"


def test_default_map_for_five_kinds():
    assert taxonomy.KIND_MAP["episodic"] == ("episode", "normal", "episodic", "episodic")
    assert taxonomy.KIND_MAP["semantic"] == ("fact", "core", "semantic", "semantic")
    assert taxonomy.KIND_MAP["procedural"] == ("procedure", "procedural", "procedural", "procedural")
    assert taxonomy.KIND_MAP["reflective"][0] in taxonomy.NODE_TYPES
    assert taxonomy.KIND_MAP["metric"][0] in taxonomy.NODE_TYPES


def test_classify_node_type_never_leaves_whitelist():
    for kind in ("episodic", "semantic", "procedural", "reflective", "metric"):
        node_type = taxonomy.classify_node_type(kind, "普通内容")
        assert node_type in taxonomy.NODE_TYPES, (kind, node_type)


def test_classify_node_type_content_rules():
    assert taxonomy.classify_node_type("semantic", "部署步骤：先安装再启动") == "procedure"
    assert taxonomy.classify_node_type("semantic", "必须始终保留审计日志") == "rule"
    assert taxonomy.classify_node_type("semantic", "目标是降低延迟") == "goal"
    assert taxonomy.classify_node_type("semantic", "假设缓存命中率会上升") == "hypothesis"


def test_memory_type_rules():
    assert taxonomy.classify_memory_type("procedural", "procedure", "runbook 步骤") == "procedural"
    assert taxonomy.classify_memory_type("semantic", "rule", "security invariant") == "critical"
    assert taxonomy.classify_memory_type("semantic", "fact", "用户偏好简洁") == "core"
    assert taxonomy.classify_memory_type("episodic", "episode", "debug trace") == "background"
    assert taxonomy.classify_memory_type("semantic", "fact", "普通事实") == "core"


def test_decay_weight_procedural_is_one():
    assert taxonomy.decay_weight("procedural", 36000.0) == 1.0


def test_background_decays_faster_than_critical():
    age = 10 * 3600.0
    assert taxonomy.decay_weight("background", age) < taxonomy.decay_weight("critical", age)
