"""E1-3: skill_kind classification, procedure admission, recall filtering."""

import pytest

from ouroboros_mem import MemoryCore
from ouroboros_mem.skills import classify_skill_kind, procedure_admission


def test_procedural_classification():
    assert classify_skill_kind("先读取文件，然后修改，最后运行测试") == "procedural"


def test_procedural_from_steps():
    assert classify_skill_kind("流程", {"steps": ["read", "edit"]}) == "procedural"


def test_factual_classification():
    assert classify_skill_kind("定义：x 等于 1") == "factual"


def test_chat_classification():
    assert classify_skill_kind("我认为你可以先试试，建议保持简单") == "chat"


def test_uncertain_defaults_to_factual():
    assert classify_skill_kind("一条普通记录") == "factual"


def test_admission_requires_three_fields():
    ok, missing = procedure_admission(
        {"steps": ["a", "b"], "verification": None, "failure_modes": []})
    assert not ok
    assert "steps<3" in missing and "verification" in missing and "failure_modes" in missing


def test_factual_excluded_from_procedure_query(mem, src_ok):
    f = mem.write("procedural", "这是一个定义：x = 1", src_ok,
                  network="procedural")
    assert mem._store.get(f["id"])["skill_kind"] == "factual"
    hits = mem.query("定义", filters={"network": "procedural"}, k=5)
    assert f["id"] not in [h["item"]["id"] for h in hits]


def test_legacy_null_still_retrievable(mem, src_ok):
    r = mem.write("procedural", "流程 alpha 记录", src_ok, network="procedural")
    mem._store._conn.execute("UPDATE items SET skill_kind=NULL WHERE id=?", (r["id"],))
    mem._store._commit()
    hits = mem.query("alpha", filters={"network": "procedural"}, k=5)
    assert r["id"] in [h["item"]["id"] for h in hits]


def test_shadow_mode_does_not_reject(tmp_path, src_ok):
    mem = MemoryCore(str(tmp_path / "m.db"))
    r = mem.write_procedure("p2", ["read", "edit"], src_ok,
                            verification={"round": 0}, failure_modes=["x"])
    assert r["skill_kind"] == "procedural"
    assert mem._store.get(r["id"])["tier"] in ("short", "long")


def test_admission_downgrades_when_enabled(tmp_path, src_ok):
    mem = MemoryCore(str(tmp_path / "m.db"), config={"skills_admission": True})
    r = mem.write_procedure("p2", ["read", "edit"], src_ok,
                            verification={"round": 0}, failure_modes=["x"])
    assert r["skill_kind"] == "factual"
    assert mem._store.get(r["id"])["structured"]["downgraded_from"] == "procedural"
