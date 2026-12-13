"""N2: network 写入面标签——强 experience 信号词优先于 node_type 分发落到 experience 系。

不覆盖 procedure（步骤/流程仍走 procedural）；显式 network 参数仍优先。
"""
from ouroboros_mem import MemoryCore


def _src():
    return {"type": "interaction", "trust": 0.9, "session": "n2"}


def _net(m, content, kind="episodic"):
    r = m.write(kind, content, _src())
    row = m._store._conn.execute(
        "SELECT network FROM items WHERE id=?", (r["id"],)).fetchone()
    return row[0] if row else None


def test_experience_signal_wins_over_episode_node(tmp_path):
    m = MemoryCore(str(tmp_path / "n2.db"))
    # 含强 experience 信号的经历类内容 → working（W7 改名，原 experience；修复前被 episode node 截胡到 episodic）
    net = _net(m, "经历了一次部署故障，当时系统报警了")
    assert net == "working", net


def test_procedure_still_procedural(tmp_path):
    m = MemoryCore(str(tmp_path / "n2b.db"))
    # 纯步骤型（无强 experience 信号词）仍走 procedural
    net = _net(m, "部署步骤：先停母巢再启动，验证后上线", kind="procedural")
    assert net == "procedural", net


def test_semantic_fact_unchanged(tmp_path):
    m = MemoryCore(str(tmp_path / "n2c.db"))
    net = _net(m, "端口配置是 8080", kind="semantic")
    assert net == "semantic", net
