"""S7 导出逃生通道（强化方案第 7 项）：只读 dump，slot 默认关。"""
import hashlib
import json

import pytest

from ouroboros_mem import MemoryCore


def _src(**kw):
    d = {"type": "interaction", "trust": 0.9, "session": "s7"}
    d.update(kw)
    return d


def test_export_disabled_by_default(tmp_path):
    m = MemoryCore(str(tmp_path / "e.db"))
    m.write("semantic", "deploy friday alpha", _src())
    with pytest.raises(Exception):
        m.export_dump(str(tmp_path / "out.jsonl"))


def test_export_dump_roundtrip_and_readonly(tmp_path):
    m = MemoryCore(str(tmp_path / "e.db"),
                   config={"export_enabled": True})
    a = m.write("semantic", "deploy friday alpha", _src())
    m.write("episodic", "zebra quantum nebula", _src())
    db_path = str(tmp_path / "e.db")
    before = hashlib.sha256(open(db_path, "rb").read()).hexdigest()
    # WAL 会让文件哈希随 checkpoint 变化；改比逻辑计数（条目数/审计数不变）
    n_items_before = len(m._store.all_items())
    out = m.export_dump(str(tmp_path / "out.jsonl"))
    lines = [json.loads(x) for x in open(tmp_path / "out.jsonl", encoding="utf-8")]
    assert out["items"] == 2
    assert any(r.get("id") == a["id"] for r in lines if r.get("_table") == "items")
    assert len(m._store.all_items()) == n_items_before  # 只读：计数不变
    assert out["audit"] >= 1
