"""S1 写入门（强化方案第 1 项）：EVAF 双因子 + matched-random 对照 + provider 三过滤。

论文依据（deep-read 核实，卡片/笔记为准）：
- EVAF 2606.26806 §3.1/§6：g_t = σ(k_s(s−τ_s))·σ(k_v(v−τ_v)) 乘法双因子；
  per-user median warmup；matched random gate 对照；写入率 ~1% 须单独报；
  低于随机 = 主动破坏（harmful 档）；不对称反馈（弱执行→写入反增）；
  选择与强度可分离；Memora p=0.57 只在合成协议成立（证据自限）。
- Mnemosyne 2607.00269：提案不是真理；准入层在 ACID 之前（fail-closed）；
  准入读有效态投影；修复不得销毁证据；准入成本 5.2–6.6%。
工程代理（明示，非论文口径）：
- surprise = 1 − max bigram Jaccard（同 kind 最近条目，有效态集）；
- valence = 与同 session 最近 user 内容的 bigram 重叠率，无上下文取 0.5（τ_v 同源）；
- tau_s = 同 session surprise 历史中位数（<5 条取 0.5）；
- 槽位 `write_admission_enabled` 默认关，关时旧行为逐字不变。
"""
import pytest

from ouroboros_mem import MemoryCore
from ouroboros_mem.admission import admission_score, matched_random_gate


@pytest.fixture()
def mem(tmp_path):
    return MemoryCore(str(tmp_path / "admit.db"))


def _mem_on(tmp_path):
    return MemoryCore(str(tmp_path / "admit.db"),
                      config={"write_admission_enabled": True})


def _src(**kw):
    d = {"type": "interaction", "trust": 0.9, "session": "s1"}
    d.update(kw)
    return d


# ---------- EVAF 双因子公式（纯函数）----------

def test_admission_double_factor_zero_kills_gate():
    # valence=0 → 门≈0（sigmoid 渐近：σ(1)·σ(−5)≈0.004，不是数学零）
    assert admission_score(1.0, 0.0, tau_s=0.5) == pytest.approx(0.0042, abs=0.002)


def test_admission_both_high_passes():
    g = admission_score(1.0, 1.0, tau_s=0.5)
    assert g > 0.5


def test_admission_below_thresholds_low():
    g = admission_score(0.1, 0.1, tau_s=0.5)
    assert g < 0.1


# ---------- matched-random 对照（纯函数）----------

def test_matched_random_same_write_count_deterministic():
    events = list(range(50))
    a = matched_random_gate(events, 5, seed=42)
    b = matched_random_gate(events, 5, seed=42)
    assert a == b                      # 同种子确定性
    assert len(a) == 5                 # 同写入次数
    assert set(a) <= set(events)


# ---------- core.write 槽位行为 ----------

def test_admission_off_is_byte_identical(mem):
    # 关槽（默认）：重复内容与正常内容行为与改动前一致（accepted）
    r1 = mem.write("semantic", "deploy completes on friday evening", _src())
    r2 = mem.write("semantic", "deploy completes on friday evening", _src())
    assert r1["status"] == "accepted"
    assert r2["status"] == "accepted"


def test_admission_on_shadow_low_novelty(tmp_path):
    mem = _mem_on(tmp_path)
    # 先写 6 条同 session 历史建立 surprise 基线（热身 ≥5），再写近重复内容
    for i in range(6):
        mem.write("semantic", f"deploy note batch number {i} completes friday", _src())
    # 与历史字面几乎相同（J≈0.975，surprise≈0.025 → g<0.2）但标点差异避开精确 dedupe
    r = mem.write("semantic", "deploy note batch number 0 completes friday.", _src())
    assert r.get("status") == "shadow"
    assert r.get("admission") == "admission_below_threshold"
    hits = mem.query("deploy note batch friday", k=10)
    ids = [h["item"]["id"] for h in hits]
    assert r.get("id") not in ids
    rows = mem._store._conn.execute(
        "SELECT detail FROM audit WHERE action='write_shadow'").fetchall()
    assert rows, "write_shadow audit row missing"
    import json
    d = json.loads(rows[-1][0])
    assert "score" in d and "reason" in d


def test_admission_off_is_byte_identical(mem):
    # 关槽（默认）：首条 accepted 无 admission；精确重复走既有 dedupe（merged），行为不变
    r1 = mem.write("semantic", "deploy completes on friday evening", _src())
    r2 = mem.write("semantic", "deploy completes on friday evening", _src())
    assert r1["status"] == "accepted"
    assert r2["status"] == "merged"   # 既有去重合同，非准入层
    assert r1.get("admission") is None
    assert r2.get("admission") is None


def test_admission_on_high_novelty_accepted(tmp_path):
    mem = _mem_on(tmp_path)
    mem.write("semantic", "alpha bravo charlie delta echo", _src())
    r = mem.write("semantic", "zebra quantum nebula violin octopus", _src())
    assert r.get("status") == "accepted"
    assert r.get("admission") in (None, "accepted", "pass")


# ---------- provider 三过滤 ----------

def test_provider_filters_short_receipt():
    from integrations.hermes_memory_provider import OuroborosMemoryProvider
    assert OuroborosMemoryProvider._is_short_receipt("EXIT=0 ok") is True
    assert OuroborosMemoryProvider._is_short_receipt('{"status": "done"}') is True
    assert OuroborosMemoryProvider._is_short_receipt(
        "The deployment completed on Friday and we rolled back the canary.") is False


def test_provider_filters_empty_and_punct():
    from integrations.hermes_memory_provider import OuroborosMemoryProvider
    assert OuroborosMemoryProvider._is_junk_turn("") is True
    assert OuroborosMemoryProvider._is_junk_turn("!!! ...") is True
    assert OuroborosMemoryProvider._is_junk_turn("正常事实一句话。") is False
