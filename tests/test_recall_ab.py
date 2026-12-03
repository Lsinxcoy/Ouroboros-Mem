"""A/B 裁决：数据说话，默认不改（P5 Task 23）。"""
from ouroboros_mem import MemoryCore
from ouroboros_mem.eval import run_recall_ab


def _src():
    return {"type": "interaction", "trust": 0.9, "session": "s"}


def test_recall_ab_reports_delta_and_keeps_default(tmp_path):
    mem = MemoryCore(str(tmp_path / "ab.db"))
    facts = []
    for i in range(8):
        r = mem.write("semantic", f"ab 召回标记 {i} 的事实", _src())
        facts.append({"q": f"ab 召回标记 {i}", "expected": r["id"]})
    out = run_recall_ab(mem, cases=facts, modes=["by_query", "global"])
    assert out["n"] == len(facts)
    assert "by_query" in out["modes"] and "global" in out["modes"]
    assert out["decision"] in {"keep-default", "consider-switch"}
    assert out["default_mode"] == "query"
