"""默认路径裁决：未通过 A/B 前不改旧 query（P5 Task 24）。"""
from ouroboros_mem import MemoryCore
from ouroboros_mem.eval import run_recall_ab


def _src():
    return {"type": "interaction", "trust": 0.9, "session": "s"}


def test_old_query_is_still_default_and_unchanged(tmp_path):
    mem = MemoryCore(str(tmp_path / "def.db"))
    a = mem.write("semantic", "default query alpha 8080", _src())
    b = mem.write("semantic", "default query beta 9090", _src())
    old = mem.query("default query", k=5, track=False, review_budget=0)
    new = mem.recall("default query", k=5)
    assert new.meta["mode"] == "by_query"
    assert {h["item"]["id"] for h in old} >= {a["id"], b["id"]}
    ab = run_recall_ab(mem, [{"q": "default query", "expected": a["id"]}],
                       modes=["by_query"])
    assert ab["changed_default"] is False
