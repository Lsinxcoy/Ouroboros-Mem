"""T07 遗忘验收（审计层编写，CC 不得修改）。"""
import sqlite3


def _age(rec, days):
    """把条目年龄推前 N 天（模拟时间流逝）。"""
    con = sqlite3.connect(rec.db_path)
    con.execute("UPDATE items SET created_at = created_at - ?, last_access = last_access - ?",
                (86400 * days, 86400 * days))
    con.commit()
    con.close()


def test_forget_dry_run(mem, src_ok):
    """dry_run 只出计划不动库；dry_run=False 才归档过期条目且不误删有效条目。"""
    for i in range(30):
        mem.write("episodic", f"过期事件{i}", src_ok)
    for i in range(5):
        mem.write("procedural", f"关键技能{i}：端口 8080 必须校验，结论是先检查再启动", src_ok)
    _age(mem, 100)

    plan = mem.forget(policy="retention", dry_run=True)
    assert len(plan["candidates"]) >= 30
    assert mem.stats()["count"] == 35, "dry_run 不应改变库"

    res = mem.forget(policy="retention", dry_run=False)
    assert len(res["archived"]) >= 30
    remaining = mem.query("端口 8080", k=10)
    assert remaining, "有效条目被误删"


def test_metric_never_forgotten(mem, src_ok):
    """元指标永远不参与遗忘（RSI 判据需要可回溯）。"""
    for i in range(5):
        mem.write("metric", f"capability_yield={i}", src_ok,
                  structured={"metric": "capability_yield", "value": float(i)})
    _age(mem, 3650)
    mem.forget(policy="retention", dry_run=False)
    assert len(mem.series("capability_yield", 0, 10)) == 5, "指标被遗忘了"
