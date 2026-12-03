"""写入路径接受四套 taxonomy（P0 Task 3）。"""
from ouroboros_mem import MemoryCore, taxonomy


def _src():
    return {"type": "interaction", "trust": 0.9, "session": "s1"}


def test_write_all_thirteen_node_types(tmp_path):
    mem = MemoryCore(str(tmp_path / "write.db"))
    for i, node_type in enumerate(sorted(taxonomy.NODE_TYPES)):
        out = mem.write("semantic", f"内容-{node_type}-{i}", _src(),
                        node_type=node_type)
        row = mem._store.get(out["id"])
        assert row["node_type"] == node_type, out


def test_write_explicit_memory_type_wins(tmp_path):
    mem = MemoryCore(str(tmp_path / "write2.db"))
    out = mem.write("semantic", "显式 critical", _src(),
                    memory_type="critical")
    row = mem._store.get(out["id"])
    assert row["memory_type"] == "critical"
    assert out["taxonomy"]["memory_type"] == "critical"


def test_write_default_taxonomy_uses_kind_map(tmp_path):
    mem = MemoryCore(str(tmp_path / "write3.db"))
    out = mem.write("procedural", "步骤：安装后启动", _src())
    row = mem._store.get(out["id"])
    assert row["node_type"] == "procedure"
    assert row["memory_type"] == "procedural"
    assert row["network"] == "procedural"
    assert row["memory_tier"] == "procedural"
