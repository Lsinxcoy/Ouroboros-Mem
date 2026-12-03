"""T82：事实有效期与级联失效（`2501.13956` 双时间轴 / 边失效）。

判据（跑前写死）：
  C1 失效后默认查询看不到；`as_of=失效前` 能看到；`as_of=失效后` 看不到。
  C2 级联：父失效后，登记了 `derived_from` 的子也失效；历史时点两者都可见。
  C3 幂等：重复失效同一 id 第二次不改状态、返回空列表。
  C4 审计：失效写入 audit（by/reason 可查）。
  C5 显式历史：`include_invalid=True` 能取回失效条目（用于审计）。
"""
from ouroboros_mem.api import MemoryCore


def _core():
    return MemoryCore(":memory:")


def _ids(hits):
    return [h["item"]["id"] for h in hits]


def _item(core, item_id):
    return core._store.get(item_id)


def test_T82a_invalidated_item_disappears_from_default_query():
    from ouroboros_mem.eval import Clock
    c = Clock()
    m = MemoryCore(":memory:", clock=c)
    a = m.write("semantic", "端口 8080 支持 TLS 加密", {"type": "interaction", "trust": 0.9})
    t0 = c.t
    assert a["id"] in _ids(m.query("TLS", k=5))
    c.tick(10)
    out = m.invalidate(a["id"], reason="端口换到 9000", by="ops")   # 失效于「现在」
    assert a["id"] in out["invalidated"]
    assert a["id"] not in _ids(m.query("TLS", k=5))                     # 现在看不到
    assert a["id"] in _ids(m.query("TLS", k=5, as_of=t0 + 1))           # 失效前可见
    assert a["id"] not in _ids(m.query("TLS", k=5, as_of=c.t + 1))      # 之后不可见


def test_T82b_cascade_invalidates_derived_children():
    m = _core()
    parent = m.write("semantic", "服务部署在 8080 端口", {"type": "interaction", "trust": 0.9})
    child = m.write("reflective", "因此健康检查应打 8080 端口", {"type": "inference", "trust": 0.8})
    m.link_derived(child["id"], parent["id"])
    t0 = _item(m, parent["id"])["created_at"]
    out = m.invalidate(parent["id"], reason="迁移", by="ops", at=t0 + 1000)
    assert parent["id"] in _ids(m.query("8080", k=5, as_of=t0 + 100))     # 失效前可见
    assert child["id"] in _ids(m.query("8080", k=5, as_of=t0 + 100))
    assert child["id"] not in _ids(m.query("8080", k=5, as_of=t0 + 2000))  # 失效后不可见
    assert parent["id"] not in _ids(m.query("8080", k=5, as_of=t0 + 2000))
    # 子被级联时也留了审计
    assert any(x["action"] == "invalidate" and x["target"] == child["id"]
               for x in m.audit())


def test_T82c_invalidate_is_idempotent():
    m = _core()
    a = m.write("semantic", "接口版本是 v1", {"type": "interaction", "trust": 0.9})
    first = m.invalidate(a["id"], reason="升 v2", by="ops")
    second = m.invalidate(a["id"], reason="升 v2", by="ops")
    assert first["invalidated"] == [a["id"]]
    assert second["invalidated"] == []


def test_T82d_audit_records_who_and_why():
    m = _core()
    a = m.write("semantic", "缓存过期时间是 60 秒", {"type": "interaction", "trust": 0.9})
    m.invalidate(a["id"], reason="改 30 秒", by="alice")
    rows = [x for x in m.audit() if x["action"] == "invalidate" and x["target"] == a["id"]]
    assert rows, "没有失效审计"
    blob = " ".join(str(x.get("detail")) for x in rows)
    assert "alice" in blob, rows
    assert "30 秒" in blob, rows


def test_T82e_include_invalid_keeps_them_for_audit():
    m = _core()
    a = m.write("semantic", "队列容量是 10", {"type": "interaction", "trust": 0.9})
    m.invalidate(a["id"], reason="改 20", by="ops")
    hits = m.query("队列", k=5, include_invalid=True)
    assert a["id"] in _ids(hits)


def test_T82f_validity_does_not_flip_negative_flag():
    m = _core()
    a = m.write("semantic", "功能 X 已启用", {"type": "interaction", "trust": 0.9},
                structured={"entity": "X"})
    before = bool(int((_item(m, a["id"]) or {}).get("negative") or 0))
    m.invalidate(a["id"], reason="测试", by="ops")
    after = bool(int((_item(m, a["id"]) or {}).get("negative") or 0))
    assert before == after, "失效只能关闭有效期，不得改变 negative 语义"
