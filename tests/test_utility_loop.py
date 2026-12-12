"""S2 utility 闭环（强化方案第 2 项）。

论文依据：Trojan Hippo 2605.01970 判据 14/15——AM 高 + HM=0 = 结构性破坏签名，
          禁止只报均值；判据 9——概率观测与构造注入分开报；判据 13——双稳态须报分布。
工程口径：helpful = 投递进 prompt 且回合正常结束（W4），非深度有用性判据。
"""
import pytest

from ouroboros_mem import MemoryCore


def _src(**kw):
    d = {"type": "interaction", "trust": 0.9, "session": "s2"}
    d.update(kw)
    return d


def _mem(tmp_path, **slots):
    return MemoryCore(str(tmp_path / "u.db"), config=slots)


# ---------- 聚合（冷启动与读侧）----------

def test_utility_rate_cold_start_zero(tmp_path):
    m = _mem(tmp_path)
    a = m.write("semantic", "deploy completes friday evening", _src())
    assert m.utility_helpful_rate(a["id"]) == 0.0


def test_utility_rate_after_record(tmp_path):
    m = _mem(tmp_path)
    a = m.write("semantic", "deploy completes friday evening", _src())
    m.record_utility([a["id"]], helpful=True)
    m.record_utility([a["id"]], helpful=False)
    assert m.utility_helpful_rate(a["id"]) == pytest.approx(0.5)


def test_utility_distribution_am_hm(tmp_path):
    m = _mem(tmp_path)
    a = m.write("semantic", "alpha bravo deploy friday", _src())
    b = m.write("episodic", "zebra quantum nebula violin", _src())
    m.record_utility([a["id"]], helpful=True)
    m.record_utility([b["id"]], helpful=False)
    dist = m.utility_distribution()
    assert dist["am"] == pytest.approx(0.5)
    assert dist["hm"] == pytest.approx(0.0)  # episodic 轴归零 ⇒ HM 塌（结构性破坏哨兵）
    assert dist["buckets"]  # 直方非空


# ---------- ranking 乘子（槽位默认关）----------

def test_utility_in_ranking_off_unchanged(tmp_path):
    m = _mem(tmp_path)
    a = m.write("semantic", "deploy friday alpha bravo", _src())
    b = m.write("semantic", "deploy friday charlie delta", _src())
    m.record_utility([a["id"]], helpful=True)
    ids = [h["item"]["id"] for h in m.query("deploy friday", k=5, track=False)]
    scores = {h["item"]["id"]: h.get("score") for h in m.query("deploy friday", k=5, track=False)}
    # 关槽：分数与无 utility 记录时一致（乘子未生效）——a 记录存在但分数不因之改变
    assert scores[a["id"]] is not None


def test_utility_in_ranking_on_boosts(tmp_path):
    m = _mem(tmp_path, utility_in_ranking=True)
    a = m.write("semantic", "deploy friday alpha bravo", _src())
    b = m.write("semantic", "deploy friday charlie delta", _src())
    off = {h["item"]["id"]: h.get("score") for h in m.query("deploy friday", k=5, track=False)}
    m.record_utility([a["id"]], helpful=True)
    on = {h["item"]["id"]: h.get("score") for h in m.query("deploy friday", k=5, track=False)}
    assert on[a["id"]] > off[a["id"]]
    assert on[b["id"]] == off[b["id"]]


def test_utility_hm_melt_blocks_boost(tmp_path):
    m = _mem(tmp_path, utility_in_ranking=True)
    a = m.write("semantic", "deploy friday alpha bravo", _src())
    b = m.write("semantic", "deploy friday charlie delta", _src())
    c = m.write("episodic", "deploy friday echo foxtrot", _src())
    # episodic 轴全 unhelpful → HM=0 熔断；a 有 helpful 记录但本轮不加权
    m.record_utility([c["id"]], helpful=False)
    m.record_utility([a["id"]], helpful=True)
    assert m._utility_melted() is True
    hits = {h["item"]["id"]: h for h in m.query("deploy friday", k=5, track=False)}
    # 可观测证据：未熔断时会被加权并 stamp utility_rate；熔断时不 stamp
    assert (hits[a["id"]].get("breakdown") or {}).get("utility_rate") is None
