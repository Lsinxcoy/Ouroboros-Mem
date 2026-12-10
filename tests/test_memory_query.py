"""T07 检索与指标验收（审计层编写，CC 不得修改）。"""
import sqlite3


def test_default_query_hydrates_structured_and_provenance(mem, src_ok):
    """Light candidate scoring must not leak placeholder payloads."""
    result = mem.write(
        "semantic",
        "target fact with structured payload",
        src_ok,
        structured={"entity": "target", "kind_note": "keep-me"},
    )
    hits = mem.query("target fact", k=3, track=False)
    assert hits
    assert hits[0]["item"]["id"] == result["id"]
    assert hits[0]["item"]["structured"] == {
        "entity": "target",
        "kind_note": "keep-me",
    }
    assert isinstance(hits[0]["item"]["provenance"], dict)


def test_hybrid_lexical_hydrates_when_schema_units_excluded(mem, src_ok):
    """Regression: schema_unit=0 must not force light rows without hydration.

    ``_query_needs_structured`` previously treated ``schema_unit`` as forcing
    full rows; the light path now handles it (SQL enforces the column), so
    hybrid's lexical hits must still carry real structured/provenance.
    """
    result = mem.write(
        "semantic",
        "hybrid target fact with payload",
        src_ok,
        structured={"entity": "hybrid-target", "kind_note": "keep-me"},
    )
    hits = mem.query(
        "hybrid target fact", k=3, track=False,
        filters={"schema_unit": 0}, levels=("item",),
    )
    assert hits
    assert hits[0]["item"]["id"] == result["id"]
    assert hits[0]["item"]["structured"] == {
        "entity": "hybrid-target",
        "kind_note": "keep-me",
    }
    assert isinstance(hits[0]["item"]["provenance"], dict)


def test_superseded_by_still_fires_with_light_rows(mem, src_ok):
    """BehaviOR-PRESERVING: light-row hydration must happen before supersede.

    ``superseded_by`` reads ``structured.entity``; if light rows reached it
    unhydrated the check silently became a no-op. The query path must
    still mark the contradicted positive statement as superseded.

    Fixture shape (verified against the rules): the negative counterpart
    must not be lower-authority than the positive statement (``direct``
    outranks ``unknown`` and blocks supersession), so both use trust 0.9.
    """
    newer = mem.write(
        "semantic",
        "port 8080 supports TLS enabled",
        src_ok,
        structured={"entity": "port"},
    )
    older = mem.write(
        "semantic",
        "port 8080 does not support TLS",
        src_ok,
        structured={"entity": "port"},
    )
    hits = mem.query("port TLS", k=10, track=False)
    by_id = {h["item"]["id"]: h for h in hits}
    # The positive statement is demoted (violation=superseded) by the later
    # negative counterpart, and its score carries the supersede factor.
    assert by_id[newer["id"]]["breakdown"].get("violation") == "superseded"
    assert by_id[newer["id"]].get("superseded_by") == older["id"]
    assert by_id[older["id"]]["breakdown"].get("violation") != "superseded"


def test_metric_excluded_from_query(mem, src_ok):
    """kind=metric 不得进入普通检索结果（否则每次查询都返回一堆指标）。"""
    for i in range(3):
        mem.write("metric", f"logloss={i}", src_ok,
                  structured={"metric": "logloss", "value": float(i)})
    mem.write("semantic", "语义条目：端口配置", src_ok)
    hits = mem.query("端口配置", k=10)
    assert hits, "语义条目未被召回"
    assert all(h["item"]["kind"] != "metric" for h in hits)


def test_series_ordered(mem, src_ok):
    """元指标时序查询：按时间升序，值正确，不走普通检索。"""
    for i in range(10):
        mem.write("metric", f"improvement_productivity={i}", src_ok,
                  structured={"metric": "improvement_productivity", "value": float(i)})
    pts = mem.series("improvement_productivity", 0, 10)
    assert len(pts) == 10
    assert [p["structured"]["value"] for p in pts] == [float(i) for i in range(10)]


def test_recency_decay(mem, src_ok, tmp_path):
    """30 天前的条目 recency 分应显著低于刚写入的同类条目。"""
    mem.write("semantic", "旧记忆：数据库连接串", src_ok)
    mem.write("semantic", "新记忆：数据库连接串", src_ok)
    con = sqlite3.connect(mem.db_path)
    con.execute(
        "UPDATE items SET created_at = created_at - ?, last_access = last_access - ? "
        "WHERE content LIKE '旧记忆%'", (86400 * 30, 86400 * 30))
    con.commit()
    con.close()
    hits = mem.query("数据库连接串", k=5)
    old = [h for h in hits if h["item"]["content"].startswith("旧记忆")]
    new = [h for h in hits if h["item"]["content"].startswith("新记忆")]
    assert old and new
    assert new[0]["breakdown"]["recency"] > old[0]["breakdown"]["recency"]
