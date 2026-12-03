"""T91 图记忆最小可用集（边有效期 / 冲突边 / 路径溯源）。

C1 边有效期：过期边在「现在」不参与扩展，历史时点可参与。
C2 冲突边：同时返回的互斥条目互相标注 conflict，且排在无冲突条目之后。
C3 路径：derived 链 A→B→C 能查出两跳；无路/超 hop/过期边返回 []。
"""
from ouroboros_mem.api import MemoryCore
from ouroboros_mem.eval import Clock


def _ids(hits):
    return [h["item"]["id"] for h in hits]


def test_T91a_expired_edge_not_traversed_now_but_visible_in_history():
    c = Clock()
    m = MemoryCore(":memory:", clock=c)
    a = m.write("semantic", "部署端口的配置结论是 8080", {"type": "interaction", "trust": 0.9},
                structured={"entity": "deploy"})
    br = m.write("semantic", "灰度批次按环境切换", {"type": "interaction", "trust": 0.9},
                 structured={"entity": "deploy"})
    m.link_derived(br["id"], a["id"])
    now_hits = m.query("部署端口", k=8, expand=1, track=False)
    assert br["id"] in _ids(now_hits), "边未过期时应可扩展"
    c.tick(10)
    m._store.expire_ref(br["id"], a["id"], "derived_from", at=c.t)
    after = m.query("部署端口", k=8, expand=1, track=False)
    assert br["id"] not in _ids(after), "过期边不得再扩展"
    hist = m.query("部署端口", k=8, expand=1, as_of=c.t - 1, include_invalid=True, track=False)
    assert br["id"] in _ids(hist), "历史时点应仍可沿边扩展"


def test_T91b_conflicting_items_are_flagged_and_demoted():
    c = Clock()
    m = MemoryCore(":memory:", clock=c)
    a = m.write("semantic", "端口必须是 8080", {"type": "interaction", "trust": 0.9},
                structured={"entity": "port"})
    b = m.write("semantic", "端口不能是 8080", {"type": "interaction", "trust": 0.9},
                structured={"entity": "port"})
    ok = m.write("semantic", "端口必须是 8080", {"type": "interaction", "trust": 0.9},
                 structured={"entity": "port"}, split="dev")
    hits = m.query("端口 8080", k=8, track=False)
    a_h = next(h for h in hits if h["item"]["id"] == a["id"])
    b_h = next(h for h in hits if h["item"]["id"] == b["id"])
    assert a_h["breakdown"].get("conflict") == b["id"]
    assert b_h["breakdown"].get("conflict") == a["id"]
    idx_a, idx_b = _ids(hits).index(a["id"]), _ids(hits).index(b["id"])
    others = [i for i, h in enumerate(hits) if h["item"]["id"] not in (a["id"], b["id"])]
    assert all(i < min(idx_a, idx_b) for i in others), "冲突项应排在无冲突项之后"


def test_T91c_provenance_path_two_hops():
    c = Clock()
    m = MemoryCore(":memory:", clock=c)
    a = m.write("semantic", "A 事实", {"type": "interaction", "trust": 0.9})
    b = m.write("semantic", "B 由 A 派生", {"type": "inference", "trust": 0.8})
    d = m.write("semantic", "C 由 B 派生", {"type": "inference", "trust": 0.8})
    m.link_derived(b["id"], a["id"])
    m.link_derived(d["id"], b["id"])
    path = m.provenance_path(d["id"], a["id"])
    assert len(path) == 2
    assert path[0]["to"] == b["id"] and path[1]["to"] == a["id"]
    assert m.provenance_path(a["id"], d["id"]) == [], "方向性：子→父"
    assert m.provenance_path(d["id"], a["id"], max_hops=1) == []
    c.tick(10)
    m._store.expire_ref(b["id"], a["id"], "derived_from", at=c.t)
    assert m.provenance_path(d["id"], a["id"]) == [], "过期边不参与路径"
    assert len(m.provenance_path(d["id"], a["id"], as_of=c.t - 1)) == 2
