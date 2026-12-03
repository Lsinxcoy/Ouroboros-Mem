"""边界解决方案验收：support 单例、procedure probe gate、深度协议。"""
import pytest


@pytest.fixture
def clocked(mem):
    state = {"t": 1000.0}
    mem._clock = lambda: state["t"]
    return mem, state


def test_P2_4_support_zero_is_default_and_one_is_protected(clocked, src_ok):
    mem, state = clocked
    normal = mem.write("semantic", "普通事实", src_ok)
    assert mem._store.get(normal["id"])["support"] == 0
    rare = mem.write("episodic", "只出现一次的稀有故障：磁盘序列号 X9", src_ok, support=1)
    for i in range(4):
        state["t"] += 1
        mem.write("episodic", f"普通事件 {i}", src_ok)
    state["t"] += 5
    res = mem.consolidate(window=20, overlap=0)
    assert res["singleton_total"] == 1
    assert res["singleton_kept"] == 1
    assert res["singleton_retention"] == 1.0
    chunk = mem.chunks()[0]
    assert "X9" not in chunk["summary"], "support=1 单例不得被摘要压缩"
    assert mem._store.get(rare["id"])["tier"] != "archived"
    mem.forget("retention", dry_run=False)
    assert mem._store.get(rare["id"])["tier"] != "archived", "单例不得被 retention 归档"


def test_P2_4_dose_keeps_singletons():
    from ouroboros_mem.eval import run_dose_curve
    r = run_dose_curve((0, 12))
    assert r["all_hit"] is True
    assert r["all_singletons_kept"] is True
    assert r["singleton_retention"] == 1.0
    assert r["claimable"] is False


def test_P3_1_probe_gate_provisional_then_confirmed(mem, src_ok):
    mem.write_procedure("deploy", ["build", "test"], src_ok,
                        pitfalls=["别跳过测试"], checks=["health"], status="draft")
    source_only = {"source_replay": {"passed": True}}
    v1 = mem.verify_procedure("deploy", probes=source_only, repeat=2,
                              sealed=True, matched_control=True)
    assert v1["status"] == "provisional"
    assert v1["verified"] is True
    assert "missing-falsification-probe" in v1["reasons"]

    good = {
        "source_replay": {"passed": True},
        "near_transfer": {"gain": 0.12, "n": 40},
        "falsification": {"failure_rate": 0.02},
        "regression": {"damage": 0.01},
        "boundary_contrast": {"passed": True},
        "paired": {"repairs": 6, "regressions": 1, "no_edit_flips": 1},
        "repeat": 2, "sealed": True, "matched_control": True,
    }
    v2 = mem.verify_procedure("deploy", probes=good)
    assert v2["status"] == "confirmed"
    assert v2["verified"] is True
    proc = mem.get_procedure("deploy")
    assert proc["status"] == "confirmed"
    assert proc["verification"]["sealed"] is True
    assert proc["verification"]["matched_control"] is True


def test_P3_1_probe_gate_rejects_regression(mem, src_ok):
    mem.write_procedure("rollback", ["stop", "restore"], src_ok)
    bad = {
        "source_replay": {"passed": True},
        "near_transfer": {"gain": 0.12},
        "falsification": {"failure_rate": 0.02},
        "regression": {"damage": 0.10},
        "boundary_contrast": {"passed": True},
        "paired": {"repairs": 6, "regressions": 1, "no_edit_flips": 1},
        "repeat": 2, "sealed": True, "matched_control": True,
    }
    v = mem.verify_procedure("rollback", probes=bad)
    assert v["status"] == "contradicted"
    assert v["verified"] is False
    assert "falsification-or-regression" in v["reasons"]
    assert mem.get_procedure("rollback")["status"] == "contradicted"
    assert mem.apply_procedure("rollback", approved=True)["reason"] == "contradicted"


def test_P3_1_violation_limit_blocks_apply(mem, src_ok):
    mem.write_procedure("unsafe", ["run"], src_ok, status="confirmed")
    for _ in range(3):
        mem.record_procedure_violation("unsafe")
    p = mem.get_procedure("unsafe")
    assert p["violation_count"] == 3
    out = mem.apply_procedure("unsafe", approved=True)
    assert out["applied"] is False
    assert out["reason"] == "violation_limit"


def test_P3_4_depth_suite_is_3x3x2x2():
    from ouroboros_mem.eval import run_depth_suite
    r = run_depth_suite()
    assert len(r["cells"]) == 36
    assert set(r["aggregate"]) == {"complementary", "nuanced", "contradictory"}
    for relation, regimes in r["aggregate"].items():
        assert set(regimes) == {"oracle", "perfect", "default"}
        assert regimes["oracle"]["P_preserve"] >= 0.75
        assert regimes["oracle"]["P_retrieve"] >= 0.75
    assert r["noise"]["repeats"] == 2
    assert r["noise"]["pairs"] == 18
    assert r["synthetic"] is True
    assert r["human_validated"] is False
    assert r["passed"] is True


def test_P3_4_depth_from_records_marks_real_input():
    from ouroboros_mem.eval import run_depth_from_records
    records = [
        {"session": "s1", "content": "部署端口是 7070",
         "query": "部署端口", "gold": "7070", "split": "dev"},
        {"session": "s2", "content": "灰度需要 5 组",
         "query": "灰度", "gold": "5 组", "split": "heldout"},
    ]
    r = run_depth_from_records(records)
    assert r["synthetic"] is False
    assert r["records"] == 2
    assert r["metrics"]["P_preserve"] == 1.0
    assert r["metrics"]["P_retrieve"] == 1.0
