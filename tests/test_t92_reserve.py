"""T92：hop 名额预留（解决 k 截断把 hop 条目全挤掉）。

判据：
  C1 reserve_slots=0 且 hop-0 池 ≥ k 时，C 不可见（复现基线）。
  C2 reserve_slots=2 时，C 可见；且同一颗种子的后代优先（先补满一条链）。
  C3 预留不得改动 hop-0 的相对顺序：返回里的 hop-0 前 (k-r) 条 == 不带扩展时的前 (k-r) 条。
"""
from ouroboros_mem.api import MemoryCore

RARE = ["琥珀", "玄武", "潮汐", "极光", "砂岩", "松脂", "青瓷", "冰芯", "铜绿", "星砂"]
ENT = ["ALFA", "BRAV", "CHAR", "DELT", "ECHO", "FOXT", "GOLF", "HOTL", "INDI", "JULI"]


def _build(m, n=10):
    chains = []
    for i in range(n):
        tok = f"{RARE[i % 10]}{chr(65 + i % 26)}{i:02d}"
        ent = f"ENT{ENT[i % 10]}{chr(65 + i % 26)}"
        a = m.write("semantic", f"{tok} 的部署结论，实体 {ent}。",
                    {"type": "interaction", "trust": 0.9}, structured={"entity": ent})
        b = m.write("semantic", f"实体 {ent} 的环境切换说明。",
                    {"type": "interaction", "trust": 0.9}, structured={"entity": ent})
        c = m.write("semantic", f"实体 {ent} 的最终值为第{chr(65 + i % 26)}档。",
                    {"type": "interaction", "trust": 0.9}, structured={"entity": ent})
        m.link_derived(b["id"], a["id"])
        m.link_derived(c["id"], b["id"])
        chains.append({"q": f"{tok} 部署结论", "a": a["id"], "b": b["id"], "c": c["id"]})
    return chains


def test_T92a_without_reserve_hop_entries_are_starved():
    m = MemoryCore(":memory:")
    ch = _build(m)[0]
    hits = m.query(ch["q"], k=8, expand=2, reserve_slots=0, track=False)
    ids = [h["item"]["id"] for h in hits]
    assert ch["c"] not in ids
    assert not any(h["breakdown"].get("hop", 0) > 0 for h in hits)


def test_T92b_reserve_surfaces_two_hop_target():
    m = MemoryCore(":memory:")
    ch = _build(m)[0]
    hits = m.query(ch["q"], k=8, expand=2, reserve_slots=2, track=False)
    ids = [h["item"]["id"] for h in hits]
    assert ch["c"] in ids
    hops = [h["breakdown"].get("hop") for h in hits]
    assert hops.count(2) >= 1 and hops.count(1) >= 1


def test_T92c_reserve_keeps_hop0_prefix_order():
    m = MemoryCore(":memory:")
    ch = _build(m)[0]
    plain = m.query(ch["q"], k=8, track=False)
    reserved = m.query(ch["q"], k=8, expand=2, reserve_slots=2, track=False)
    r = 2
    assert [h["item"]["id"] for h in reserved if h["breakdown"].get("hop", 0) == 0][:8 - r] == \
           [h["item"]["id"] for h in plain][:8 - r]
