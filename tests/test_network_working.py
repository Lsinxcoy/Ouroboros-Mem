"""W7: experience→working 改名（CoALA 原名对齐，2309.02427 §4.1）。

新写强信号条落 working 系；NETWORKS 值域换 working；
读侧双名兼容：explicit network 过滤传 experience 仍命中 working 系条目（一版）。
"""
from ouroboros_mem import MemoryCore
from ouroboros_mem.taxonomy import NETWORKS, classify_network


def _src():
    return {"type": "interaction", "trust": 0.9, "session": "w7"}


def test_networks_value_domain_has_working_not_experience():
    assert "working" in NETWORKS
    assert "experience" not in NETWORKS


def test_strong_signal_writes_to_working(tmp_path):
    m = MemoryCore(str(tmp_path / "w7.db"))
    r = m.write("episodic", "我亲历了一次部署窗口的故障复盘，根因是备份损坏", _src())
    row = m._store._conn.execute(
        "SELECT network FROM items WHERE id=?", (r["id"],)).fetchone()
    assert row[0] == "working", row
    assert classify_network("episodic", "episode", "亲身经历了一次回滚") == "working"


def test_dual_name_filter_reads_working_as_experience(tmp_path):
    m = MemoryCore(str(tmp_path / "w7b.db"))
    m.write("episodic", "我亲历了部署窗口故障，复盘后改进了检查清单", _src())
    hits = m.query("部署窗口", k=8, track=False,
                   filters={"network": "experience"})
    assert hits, "legacy name filter must still reach working rows"
def test_pure_steps_still_procedural(tmp_path):
    m = MemoryCore(str(tmp_path / "w7c.db"))
    m.write("episodic", "部署步骤：先停母巢再启动，验证后上线", _src())
    assert classify_network("episodic", "procedure",
                            "部署步骤：先停母巢再启动，验证后上线") == "procedural"
