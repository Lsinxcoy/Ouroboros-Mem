"""T08 结构化检索验收（审计层编写，CC 不得修改）。"""
import pytest

def _hits(mem, q, **kw):
    return mem.query(q, k=10, **kw)


def test_scores_in_unit_range(mem, src_ok):
    for i in range(5):
        mem.write("semantic", f"配置项 {i}：端口 8080 必须校验", src_ok)
    hits = _hits(mem, "端口 8080")
    assert hits
    for h in hits:
        for key in ("relevance", "recency", "importance", "structure", "total"):
            assert 0.0 <= h["breakdown"][key] <= 1.0, f"{key}={h['breakdown'][key]}"


def test_minmax_not_constant(mem, src_ok):
    mem.write("semantic", "端口 8080 必须校验，结论是启动前检查", src_ok)
    mem.write("semantic", "端口相关的一段无关描述，没有具体结论", src_ok)
    hits = _hits(mem, "端口 8080 必须校验")
    assert len(hits) >= 2
    top, second = hits[0], hits[1]
    assert top["item"]["content"].startswith("端口 8080 必须校验")
    assert top["breakdown"]["total"] - second["breakdown"]["total"] >= 0.15


def test_structure_prefers_trusted(mem):
    ok = {"type": "interaction", "ref": "u", "trust": 0.9}
    weak = {"type": "document", "ref": "w", "trust": 0.3}
    mem.write("semantic", "端口 8080 校验规则 A", ok)
    mem.write("semantic", "端口 8080 校验规则 B", weak)
    hits = _hits(mem, "端口 8080 校验规则")
    by_ref = {h["item"]["source_ref"]: h for h in hits if h["item"]["source_ref"] in ("u", "w")}
    assert "u" in by_ref and "w" in by_ref
    assert by_ref["u"]["breakdown"]["structure"] > by_ref["w"]["breakdown"]["structure"]
    assert by_ref["u"]["breakdown"]["total"] > by_ref["w"]["breakdown"]["total"]


def test_structure_penalizes_negative(mem, src_ok):
    mem.write("semantic", "端口是 8080", src_ok, structured={"entity": "port"})
    mem.write("semantic", "端口不是 8080", src_ok, structured={"entity": "port"})
    hits = _hits(mem, "端口 8080")
    neg = [h for h in hits if h["item"]["negative"]]
    pos = [h for h in hits if not h["item"]["negative"]]
    assert neg and pos
    assert neg[0]["breakdown"]["structure"] < pos[0]["breakdown"]["structure"]


def test_metric_still_excluded(mem, src_ok):
    for i in range(3):
        mem.write("metric", f"logloss={i}", src_ok,
                  structured={"metric": "logloss", "value": float(i)})
    mem.write("semantic", "端口配置：8080", src_ok)
    hits = _hits(mem, "端口配置")
    assert hits
    assert all(h["item"]["kind"] != "metric" for h in hits)


def test_archived_excluded(mem, src_ok):
    mem.write("episodic", "过期事件：端口 8080 旧记录", src_ok)
    mem.write("semantic", "端口 8080 当前规则", src_ok)
    mem.forget(policy="retention", dry_run=False)
    hits = _hits(mem, "端口 8080")
    assert all(h["item"]["tier"] != "archived" for h in hits)


def test_filters_apply(mem, src_ok):
    mem.write("semantic", "端口 8080 必须校验，结论是先检查再启动", src_ok)   # 高 importance
    mem.write("semantic", "端口 随手记", src_ok)                              # 低 importance
    hits = mem.query("端口", k=10, filters={"min_importance": 0.7})
    assert hits
    assert all(h["item"]["importance"] >= 0.7 for h in hits)


def test_levels_chunk_empty_ok(mem, src_ok):
    mem.write("semantic", "端口 8080 规则", src_ok)
    hits = mem.query("端口 8080", k=10, levels=("item", "chunk", "episode"))
    assert hits
    assert all("item" in h for h in hits)
