"""测试夹具（从 Ouroboros tests/conftest.py 移植）。"""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))


@pytest.fixture
def mem(tmp_path):
    """每个测试一个独立的临时库。"""
    from ouroboros_mem import MemoryCore

    return MemoryCore(str(tmp_path / "mem.db"))


@pytest.fixture
def src_ok():
    return {"type": "interaction", "ref": "user:1", "trust": 0.9}


@pytest.fixture
def src_weak():
    return {"type": "document", "ref": "web:1", "trust": 0.3}


@pytest.fixture(autouse=True)
def _restore_recall_registry():
    """S6 测试卫生：recall STRATEGIES 是进程级单例；桩策略注册后必须还原。

    背景：test_recall_contract 的 _Echo/_Boom 桩曾污染 by_query/global，
    使同进程后续文件（如 test_recall_default 的 W4 测）单跑绿、全量红。
    本夹具在每个测试前后快照/还原整个注册表，根治同类污染（不依赖各测自觉）。
    """
    try:
        from ouroboros_mem.recall import registry
        snapshot = dict(registry.STRATEGIES)
    except Exception:
        snapshot = None
    yield
    if snapshot is not None:
        try:
            from ouroboros_mem.recall import registry
            registry.STRATEGIES.clear()
            registry.STRATEGIES.update(snapshot)
        except Exception:
            pass
