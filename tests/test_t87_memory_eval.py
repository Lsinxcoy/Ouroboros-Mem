"""T87：记忆验收探针必须全过，且分数如实报告（`2606.05761` 长程评测协议）。"""
from ouroboros_mem.eval import run_memory_probes


def test_T87a_all_memory_probes_pass():
    r = run_memory_probes()
    assert r["all_pass"], r
    assert r["score"] == f"{r['passed']}/{r['total']}"
    assert r["total"] == 9


def test_T87b_score_is_not_a_boolean():
    r = run_memory_probes()
    # 分数是 "5/5" 字符串 + 数值，不接受 True/"通过" 这种模糊表述
    assert isinstance(r["passed"], int) and isinstance(r["total"], int)
    assert r["score"] == f"{r['passed']}/{r['total']}" and r["passed"] == 9
