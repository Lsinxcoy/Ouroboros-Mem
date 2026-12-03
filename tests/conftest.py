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
