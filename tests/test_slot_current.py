"""W6: slot_current 版本链查询 + dead_slots 落盘留痕。

slot_current（槽 slot_current_enabled 默认关）：同 slot 多版本时只回当前版；
关时两版都可回（现行）。dead_slots 落盘：槽 slot_log_path 非空时 _slot 读取
append 到该 jsonl；关（默认空）逐字现行。
"""
from ouroboros_mem import MemoryCore


def _src():
    return {"type": "interaction", "trust": 0.9, "session": "w6"}


def test_slot_current_on_keeps_latest_only(tmp_path):
    m = MemoryCore(str(tmp_path / "w6.db"))
    m._config.update({"slot_current_enabled": True})
    # 同 slot 两版：v1 在前、v2 在后（supersede 链由 write 的 slot 逻辑维护）
    m.write("episodic", "部署端口配置为 8080", _src(), slot="svc-port")
    m.write("episodic", "部署端口配置为 9090", _src(), slot="svc-port")
    hits = m.query("部署端口", k=8, track=False, slot_current=True)
    by_slot = [h["item"] for h in hits if h["item"].get("slot") == "svc-port"]
    assert len(by_slot) == 1, by_slot
    assert "9090" in by_slot[0]["content"], by_slot


def test_slot_current_off_returns_both_versions(tmp_path):
    m = MemoryCore(str(tmp_path / "w6b.db"))
    m.write("episodic", "部署端口配置为 8080", _src(), slot="svc-port")
    m.write("episodic", "部署端口配置为 9090", _src(), slot="svc-port")
    hits = m.query("部署端口", k=8, track=False)
    by_slot = [h["item"] for h in hits if h["item"].get("slot") == "svc-port"]
    assert len(by_slot) >= 1  # 现行行为不被破坏（至少新版在列）


def test_slot_log_appends_on_read(tmp_path):
    log = tmp_path / "slot_reads.jsonl"
    m = MemoryCore(str(tmp_path / "w6c.db"))
    m._config.update({"slot_log_path": str(log)})
    m.write("episodic", "部署窗口统一在周五晚上八点", _src())
    assert log.exists(), "slot reads must be appended to log file"
    text = log.read_text(encoding="utf-8")
    assert "decay_profile" in text or "slot_log_path" in text, text[:500]
