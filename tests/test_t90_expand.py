"""T90：hop-1 关系扩展（`2610.22588` §3.4 protected / 证据不跨条借用）。

判据（跑前写死）：
  C1 expand=0 时只返回直接命中（默认行为不变）。
  C2 expand=1 时，与命中条目有边、**共享实体但自己不含查询词**的桥接条目被加入，
     标 hop=1，且排在 hop=0 之后；expand=0 时它根本不在结果里。
  C3 与命中条目有边、但自己不含查询词且无共享实体的邻居不得加入（不借父条证据）。
  C4 已失效的桥接条目在「现在」不加入，在历史时点（include_invalid）可加入。
"""
from ouroboros_mem.api import MemoryCore
from ouroboros_mem.eval import Clock


def _setup(c):
    m = MemoryCore(":memory:", clock=c)
    a = m.write("semantic", "部署端口的配置结论是 8080", {"type": "interaction", "trust": 0.9},
                structured={"entity": "deploy"})
    bridge = m.write("semantic", "灰度批次划分为 5 组，按环境切换", {"type": "interaction", "trust": 0.9},
                     structured={"entity": "deploy"})
    orphan = m.write("semantic", "证书轮换每 30 天一次", {"type": "interaction", "trust": 0.9})
    m.link_derived(bridge["id"], a["id"])
    m.link_derived(orphan["id"], a["id"])
    return m, a, bridge, orphan


def test_T90a_no_expansion_by_default():
    c = Clock()
    m, a, bridge, orphan = _setup(c)
    hits = m.query("部署端口", k=8)
    ids = [h["item"]["id"] for h in hits]
    assert a["id"] in ids
    assert bridge["id"] not in ids, "默认不应把桥接条目拉进来"
    assert all(h["breakdown"].get("hop", 0) == 0 for h in hits)


def test_T90b_expansion_adds_shared_entity_bridge():
    c = Clock()
    m, a, bridge, orphan = _setup(c)
    hits = m.query("部署端口", k=8, expand=1)
    ids = [h["item"]["id"] for h in hits]
    assert bridge["id"] in ids, ids
    hb = next(h for h in hits if h["item"]["id"] == bridge["id"])
    assert hb["breakdown"]["hop"] == 1
    assert ids.index(a["id"]) < ids.index(bridge["id"]), "hop-0 必须排在 hop-1 之前"


def test_T90c_no_borrowed_evidence():
    c = Clock()
    m, a, bridge, orphan = _setup(c)
    hits = m.query("部署端口", k=8, expand=1)
    ids = [h["item"]["id"] for h in hits]
    assert orphan["id"] not in ids, "无查询词且无共享实体的邻居不得借证据进场"


def test_T90d_invalid_bridge_not_expanded_now_but_visible_in_history():
    c = Clock()
    m, a, bridge, orphan = _setup(c)
    c.tick(10)
    m.invalidate(bridge["id"], reason="批次规则作废", by="ops")
    now_ids = [h["item"]["id"] for h in m.query("部署端口", k=8, expand=1)]
    assert bridge["id"] not in now_ids
    hist_ids = [h["item"]["id"] for h in
                m.query("部署端口", k=8, expand=1, as_of=c.t - 1, include_invalid=True)]
    assert bridge["id"] in hist_ids
