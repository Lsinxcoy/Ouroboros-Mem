"""SQLite FTS5 词法层；不可用时降级 BM25。"""
from __future__ import annotations

import re
import sqlite3
import time

from .retrieval import score_items
from .recall.views import make_hit


_FTS_DDL = """
CREATE VIRTUAL TABLE IF NOT EXISTS items_fts USING fts5(
  item_id UNINDEXED,
  content,
  tokenize='trigram'
);
CREATE TRIGGER IF NOT EXISTS items_fts_ai AFTER INSERT ON items BEGIN
  INSERT INTO items_fts(item_id, content) VALUES (new.id, new.content);
END;
CREATE TRIGGER IF NOT EXISTS items_fts_ad AFTER DELETE ON items BEGIN
  DELETE FROM items_fts WHERE item_id = old.id;
END;
CREATE TRIGGER IF NOT EXISTS items_fts_au AFTER UPDATE OF content ON items BEGIN
  DELETE FROM items_fts WHERE item_id = old.id;
  INSERT INTO items_fts(item_id, content) VALUES (new.id, new.content);
END;
"""


def ensure_fts(store) -> bool:
    if getattr(store, "_fts_ready", None) is not None:
        return bool(store._fts_ready)
    try:
        store._conn.executescript(_FTS_DDL)
        # 老库回填；只补缺失的 id。
        store._conn.execute(
            "INSERT INTO items_fts(item_id, content) "
            "SELECT i.id, i.content FROM items i "
            "WHERE NOT EXISTS (SELECT 1 FROM items_fts f WHERE f.item_id=i.id)")
        store._commit()
        store._fts_ready = True
    except sqlite3.OperationalError:
        store._fts_ready = False
    return bool(store._fts_ready)


def _terms(q: str) -> list[str]:
    parts = re.findall(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]+", str(q or ""))
    # trigram 至少要 3 个字符；短词交给 BM25 兜底。
    return [p for p in parts if len(p) >= 3][:8]


def fts_search(store, query: str, k: int = 32) -> list[dict]:
    if not ensure_fts(store):
        return []
    terms = _terms(query)
    if not terms:
        return []
    match = " OR ".join('"' + t.replace('"', "") + '"' for t in terms)
    try:
        rows = store._conn.execute(
            "SELECT item_id, bm25(items_fts) AS rank FROM items_fts "
            "WHERE items_fts MATCH ? ORDER BY rank LIMIT ?",
            (match, max(1, int(k)))).fetchall()
    except sqlite3.OperationalError:
        return []
    out = []
    now = time.time()
    for r in rows:
        item = store.get(r[0])
        if not item:
            continue
        rank = float(r[1] or 0.0)
        rel = 1.0 / (1.0 + abs(rank))
        out.append(make_hit(store, item, now=now, relevance=rel,
                            extra={"fts": True, "fts_rank": rank}))
    return out


def _bm25_search(store, query: str, k: int = 32) -> list[dict]:
    rows = store.all_items(include_metric=False, exclude_archived=True)
    if not rows:
        return []
    from .bm25 import CorpusStats
    stats = CorpusStats([r["content"] for r in rows])
    hits = score_items(query, rows, now=time.time(), relevance_mode="bm25", stats=stats)
    for h in hits:
        h["breakdown"]["fts"] = True
        h["breakdown"]["bm25_fallback"] = True
    return hits[:max(1, int(k))]
