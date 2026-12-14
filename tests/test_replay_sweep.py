"""DREAMING 包：离线回放评测（台账 policy sweep，Dream-RSI 方向二）。

判据：reward 口径只用 effect_status=='helpful'（effect 缺失行权重 0、不入分母）；
used_ratio 为稠密代理，双信号并列报告、禁止合一叙事；样本 <20 标 thin 不参与最优判定；
route_stats 解析失败行单独计 unparsed，不静默丢。槽 replay_sweep_enabled 默认关。
"""
import json

from ouroboros_mem import MemoryCore


def _src():
    return {"type": "interaction", "trust": 0.9, "session": "dream"}


def _seed_rows(m, mode, n, helpful_n, used_frac=1.0):
    for i in range(n):
        rid = f"{mode}-{i}"
        m._recall_ledger.record(
            recall_id=rid, ts=1000.0 + i, query="部署窗口", mode=mode, scope=None,
            k=4, n_hits=4, selected_ids=["a", "b", "c", "d"],
            scores=[0.9, 0.8, 0.7, 0.6],
            used_ids=["a", "b"] if used_frac else None,
            route_stats={"actual_source": "by_query_lexical"})
        if i < helpful_n:
            m._recall_ledger.mark_effect(rid, 1.0, "helpful")
        else:
            # 已标非 helpful 行（分母口径：labeled 含已标行，缺失行不入分母）
            m._recall_ledger.mark_effect(rid, 0.0, "used")


def _core(tmp_path, slot=True):
    cfg = {"replay_sweep_enabled": True} if slot else {}
    m = MemoryCore(str(tmp_path / "dream.db"), config=cfg)
    m.write("episodic", "部署窗口是周五晚上八点", _src())
    return m


def test_sweep_top_is_better_mode(tmp_path):
    m = _core(tmp_path)
    _seed_rows(m, "by_query", 20, 2)
    _seed_rows(m, "iterative", 20, 10)
    out = m.replay_sweep()
    assert out["status"] == "ok", out
    assert out["top_mode"] == "iterative", out["top_mode"]
    assert out["by_mode"]["iterative"]["reward_mean"] == 0.5
    assert out["by_mode"]["by_query"]["reward_mean"] == 0.1
    assert out["by_mode"]["iterative"]["labeled"] == 20
    assert out["by_mode"]["iterative"]["thin"] is False


def test_sweep_thin_group_not_top(tmp_path):
    m = _core(tmp_path)
    _seed_rows(m, "by_query", 20, 10)
    _seed_rows(m, "iterative", 3, 3)  # 全 helpful 但 n=3，thin 不得胜出
    out = m.replay_sweep()
    assert out["by_mode"]["iterative"]["thin"] is True
    assert out["top_mode"] == "by_query", out


def test_sweep_slot_off_no_writes(tmp_path):
    m = _core(tmp_path, slot=False)
    _seed_rows(m, "by_query", 5, 1)
    n0 = m._store._conn.execute("SELECT COUNT(*) FROM recall_events").fetchone()[0]
    out = m.replay_sweep()
    assert out["status"] == "slot_off", out
    n1 = m._store._conn.execute("SELECT COUNT(*) FROM recall_events").fetchone()[0]
    assert n0 == n1


def test_sweep_unparsed_route_stats_disclosed(tmp_path):
    m = _core(tmp_path)
    m._recall_ledger.record(
        recall_id="BAD-1", ts=1.0, query="q", mode="by_query", scope=None, k=4,
        n_hits=0, selected_ids=[], scores=[], used_ids=None,
        route_stats=None)
    # 人为写坏一行 route_stats 走真实解析面
    m._store._conn.execute(
        "UPDATE recall_events SET route_stats='{bad json' WHERE recall_id='BAD-1'")
    m._store._commit()
    _seed_rows(m, "by_query", 20, 5)
    out = m.replay_sweep()
    assert out["unparsed"] >= 1, out
    assert json.loads is not None  # 本测只断言披露面
