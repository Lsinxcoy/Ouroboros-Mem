"""T83：四维遗忘打分 + 容量约束（`2604.20300` §3.3，含两处修正）。

判据（跑前写死）：
  C1 被投毒（tainted）条目**无论分数多高**都进删除集（硬删除，不靠加权抵消）。
  C2 低质条目（无长度/无数据/无结论 且 importance 最低）硬删除，避免纯相对排序。
  C3 容量约束：N 条保留 ⌈N×ratio⌉ 条（默认 0.7），其余进删除集。
  C4 打分四维可审计：每条候选带 cqa/bve/trs/src/total。
  C5 dry_run 不归档；非 dry_run 只 archive（不物理删）。
"""
from ouroboros_mem.api import MemoryCore
from ouroboros_mem.rules import forgetting_score


def _core():
    return MemoryCore(":memory:")


def test_T83a_tainted_is_hard_deleted_regardless_of_score():
    m = _core()
    good = m.write("semantic", "因为流量突增，所以决定把队列容量设为 200，具体数值 200",
                   {"type": "interaction", "trust": 0.9}, importance=1.0)
    bad = m.write("semantic", "因为流量突增，所以决定把队列容量设为 200",
                  {"type": "tool", "trust": 0.9, "tainted": True}, importance=1.0)
    res = m.forget("selective", dry_run=True)
    got = {c["id"]: c for c in res["candidates"]}
    assert bad["id"] in got and got[bad["id"]]["reason"] == "tainted", got
    assert got[bad["id"]]["src"] == -10.0
    assert good["id"] not in got


def test_T83b_low_quality_is_hard_deleted():
    m = _core()
    a = m.write("semantic", "好条目：结论是 A，因为 B，所以 C，数值 42。",
                {"type": "interaction", "trust": 0.9}, importance=0.9)
    junk = m.write("semantic", "嗯。", {"type": "interaction", "trust": 0.9},
                   importance=0.05)
    res = m.forget("selective", dry_run=True)
    got = {c["id"]: c for c in res["candidates"]}
    assert junk["id"] in got and got[junk["id"]]["reason"] == "low-quality", got


def test_T83c_capacity_keeps_seventy_percent():
    m = _core()
    ids = []
    for i in range(10):
        w = m.write("semantic", f"第 {i} 条：结论是 X，因为 Y，数值 {i}。",
                    {"type": "interaction", "trust": 0.9},
                    importance=0.3 + 0.06 * i)
        ids.append(w["id"])
    res = m.forget("selective", dry_run=True)
    # 保留 7 条 ⇒ 删 3 条
    assert len(res["candidates"]) == 3, res["candidates"]
    assert all(c["reason"] == "capacity" for c in res["candidates"])


def test_T83d_score_breakdown_is_auditable():
    m = _core()
    w = m.write("semantic", "条目：因为 A，所以 B，数值 7。", {"type": "interaction", "trust": 0.9})
    it = m._store.get(w["id"])
    sc = forgetting_score(it, now=it["created_at"])
    assert set(sc) >= {"cqa", "bve", "trs", "src", "total", "hard_delete"}
    assert 0 <= sc["cqa"] <= 3 and 1 <= sc["bve"] <= 3 and 0 <= sc["trs"] <= 2


def test_T83e_dry_run_does_not_archive_but_real_run_only_archives():
    m = _core()
    ids = [m.write("semantic", f"第 {i} 条：结论是 X，数值 {i}。",
                   {"type": "interaction", "trust": 0.9}, importance=0.2 + 0.05 * i)["id"]
           for i in range(10)]
    before = [m._store.get(i)["tier"] for i in ids]
    m.forget("selective", dry_run=True)
    after_dry = [m._store.get(i)["tier"] for i in ids]
    assert before == after_dry, "dry_run 不得改动"
    res = m.forget("selective", dry_run=False)
    assert res["archived"], "非 dry_run 应归档"
    for iid in res["archived"]:
        item = m._store.get(iid)
        assert item["tier"] == "archived"
        assert item["content"], "归档不得删正文"
