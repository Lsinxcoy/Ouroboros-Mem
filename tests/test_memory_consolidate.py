"""T10 巩固与反思验收（审计层编写，CC 不得修改）。"""
import sqlite3

KEY_CN = "端口 {i} 的校验规则：启动前必须检查 8080 是否被占用，结论是先确认再启动"
PLAIN = "普通记录{tag}：描述了一些无关紧要的日常细节，既无任何量化信息也无推断性表述"


def _fill(mem, src, n=20, key_positions=()):
    for i in range(n):
        text = KEY_CN.format(i=i) if i in key_positions else PLAIN.format(tag=chr(97 + i % 26))
        mem.write("episodic", text, src)


def test_consolidate_creates_chunks(mem, src_ok):
    _fill(mem, src_ok, 40)
    res = mem.consolidate()
    assert res["chunks"] >= 2
    con = sqlite3.connect(mem.db_path)
    rows = con.execute("SELECT start_ts, end_ts FROM chunks").fetchall()
    con.close()
    assert rows
    for s, e in rows:
        assert s <= e


def test_window_and_overlap(mem, src_ok):
    _fill(mem, src_ok, 40)
    mem.consolidate(window=20, overlap=4)
    con = sqlite3.connect(mem.db_path)
    rows = con.execute(
        "SELECT start_ts, end_ts FROM chunks ORDER BY start_ts").fetchall()
    con.close()
    assert len(rows) >= 2
    assert rows[0][0] <= rows[1][0]
    # 第 2 块起点必须落在第 1 块内部（重叠 4 条 → 起点 = 第 17 条）
    assert rows[1][0] < rows[0][1]


def test_compression_ratio(mem, src_ok):
    _fill(mem, src_ok, 20)          # 全 plain，无关键事实
    res = mem.consolidate()
    assert res["compression_ratio"] >= 3.0, res


def test_key_fact_retention(mem, src_ok):
    _fill(mem, src_ok, 20, key_positions=(0, 3, 6, 9, 12, 15))
    res = mem.consolidate()
    assert res["retention"] >= 0.95, res
    con = sqlite3.connect(mem.db_path)
    summaries = [r[0] for r in con.execute("SELECT summary FROM chunks").fetchall()]
    con.close()
    joined = " ".join(summaries)
    assert "8080" in joined, "关键事实（端口号）未进入摘要"


def test_reflect_episode_end(mem, src_ok):
    r = mem.reflect("episode_end", {"done": "T07", "todo": "T10"}, episode="ep-1")
    assert r["status"] == "written"
    con = sqlite3.connect(mem.db_path)
    n = con.execute("SELECT COUNT(*) FROM items WHERE kind='reflective'").fetchone()[0]
    con.close()
    assert n == 1


def test_reflect_budget(mem, src_ok):
    for i in range(6):
        r = mem.reflect("consecutive_failures",
                        {"n": 3, "cause": f"原因{i}", "next": "重试"},
                        episode="ep-2")
    assert r["status"] == "queued", f"第 6 次应排队，实际 {r['status']}"
    con = sqlite3.connect(mem.db_path)
    n = con.execute("SELECT COUNT(*) FROM items WHERE kind='reflective'").fetchone()[0]
    con.close()
    assert n == 5


def test_consolidate_skips_metric(mem, src_ok):
    for i in range(20):
        mem.write("metric", f"logloss={i}", src_ok,
                  structured={"metric": "logloss", "value": float(i)})
    for i in range(5):
        mem.write("episodic", PLAIN.format(tag=chr(97 + i)), src_ok)
    res = mem.consolidate()
    con = sqlite3.connect(mem.db_path)
    summaries = " ".join(r[0] or "" for r in con.execute("SELECT summary FROM chunks").fetchall())
    con.close()
    assert "logloss" not in summaries, "metric 进入了 chunk"
