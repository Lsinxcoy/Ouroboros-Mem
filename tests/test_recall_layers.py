"""F3: MODE_LAYER 分层映射（candidate/view/rerank/annotate/facade）。

方案 §3 分层：命名保留、旧别名兼容；layer 只是契约标注，不拦截调用。
"""
import pytest

from ouroboros_mem.errors import InvalidPayload
from ouroboros_mem.recall.registry import (
    ALIASES, CANONICAL, MODE_LAYER, canonical_mode, mode_layer,
)


@pytest.mark.parametrize("mode,layer", [
    ("by_query", "candidate"), ("causal", "candidate"),
    ("hela", "candidate"), ("iterative", "candidate"),
    ("global", "view"), ("four_network", "view"),
    ("adaptive", "rerank"), ("beam", "rerank"), ("decay", "rerank"),
    ("diverse", "rerank"), ("goal_directed", "rerank"),
    ("state_grounded", "rerank"),
    ("confident", "annotate"), ("evidence", "annotate"),
    ("generative", "annotate"), ("memory_v2", "facade"),
])
def test_mode_layer_mapping(mode, layer):
    assert mode in CANONICAL
    assert MODE_LAYER[mode] == layer
    assert mode_layer(mode) == layer


def test_all_canonical_modes_have_layer():
    assert set(MODE_LAYER) == set(CANONICAL)


def test_alias_layer_consistent():
    for alias, canon in ALIASES.items():
        assert mode_layer(alias) == MODE_LAYER[canon]


def test_unknown_mode_layer_raises():
    with pytest.raises(InvalidPayload):
        mode_layer("no-such-mode")
