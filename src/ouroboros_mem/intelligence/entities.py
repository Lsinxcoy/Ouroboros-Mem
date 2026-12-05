"""E3-2: minimal entity graph. refs stays item->item; this is entity->entity."""
from __future__ import annotations

import hashlib
import json
import re

from .contracts import RELATIONS

_WS = re.compile(r"\s+")


def normalize_name(name: str) -> str:
    return _WS.sub(" ", str(name or "").strip().lower())


class EntityGraph:
    def __init__(self, core) -> None:
        self._core = core

    @property
    def _conn(self):
        return self._core._store._conn

    def upsert_entity(self, name: str, entity_type: str = "unknown",
                      aliases=()) -> str:
        canon = normalize_name(name)
        if not canon:
            raise ValueError("empty entity name")
        etype = str(entity_type or "unknown").strip() or "unknown"
        now = self._core._clock()
        row = self._conn.execute(
            "SELECT * FROM entities WHERE canonical_name=? AND entity_type=?",
            (canon, etype)).fetchone()
        if row is not None:
            old = set(json.loads(row["aliases"] or "[]"))
            new = sorted(old | {normalize_name(a) for a in aliases if normalize_name(a)})
            self._conn.execute(
                "UPDATE entities SET aliases=?, updated_at=? WHERE id=?",
                (json.dumps(new, ensure_ascii=False), now, row["id"]))
            self._core._store._commit()
            return str(row["id"])
        eid = "E-" + hashlib.sha256(f"{etype}:{canon}".encode("utf-8")).hexdigest()[:12]
        al = sorted({normalize_name(a) for a in aliases if normalize_name(a)})
        self._conn.execute(
            """INSERT INTO entities(id,canonical_name,entity_type,aliases,created_at,updated_at)
               VALUES(?,?,?,?,?,?)""",
            (eid, canon, etype, json.dumps(al, ensure_ascii=False), now, now))
        self._core._store._commit()
        return eid

    def add_mention(self, entity_id: str, item_id: str, surface: str, *,
                    span_start: int | None = None, span_end: int | None = None,
                    confidence: float = 0.5) -> None:
        now = self._core._clock()
        self._conn.execute(
            """INSERT OR IGNORE INTO entity_mentions
               (entity_id,item_id,surface,span_start,span_end,confidence,created_at)
               VALUES(?,?,?,?,?,?,?)""",
            (str(entity_id), str(item_id), str(surface), span_start, span_end,
             float(confidence), now))
        self._core._store._commit()

    def add_relation(self, from_entity: str, to_entity: str, relation: str,
                     *, valid_from=None, valid_to=None, confidence: float = 0.5,
                     source_item_id: str | None = None,
                     provenance: dict | None = None) -> str:
        rel = str(relation or "related_to")
        if rel not in RELATIONS:
            rel = "related_to"
        now = self._core._clock()
        rid = "R-" + hashlib.sha256(
            f"{from_entity}:{to_entity}:{rel}:{now}".encode("utf-8")).hexdigest()[:12]
        self._conn.execute(
            """INSERT OR IGNORE INTO entity_relations
               (id,from_entity,to_entity,relation,valid_from,valid_to,asserted_at,
                confidence,source_item_id,provenance)
               VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (rid, str(from_entity), str(to_entity), rel,
             None if valid_from is None else float(valid_from),
             None if valid_to is None else float(valid_to), now,
             float(confidence), source_item_id,
             json.dumps(provenance or {}, ensure_ascii=False)))
        self._core._store._commit()
        return rid

    def lookup(self, name: str, *, entity_type: str | None = None,
               as_of: float | None = None) -> list[dict]:
        canon = normalize_name(name)
        rows = self._conn.execute("SELECT * FROM entities").fetchall()
        out = []
        for row in rows:
            aliases = set(json.loads(row["aliases"] or "[]"))
            if canon != row["canonical_name"] and canon not in aliases:
                continue
            if entity_type is not None and str(row["entity_type"]) != str(entity_type):
                continue
            mentions = self._conn.execute(
                "SELECT * FROM entity_mentions WHERE entity_id=?", (row["id"],)).fetchall()
            out.append({"id": row["id"], "canonical_name": row["canonical_name"],
                        "entity_type": row["entity_type"],
                        "aliases": sorted(aliases),
                        "mentions": [dict(m) for m in mentions]})
        return out

    def expand(self, item_ids: list[str], *, hops: int = 1,
               as_of: float | None = None) -> list[dict]:
        now = float(as_of if as_of is not None else self._core._clock())
        frontier = {str(i) for i in item_ids}
        seen_entities: set[str] = set()
        seen_items = set(frontier)
        out: list[dict] = []
        for hop in range(1, max(1, int(hops)) + 1):
            ents = self._conn.execute(
                f"""SELECT DISTINCT entity_id FROM entity_mentions
                    WHERE item_id IN ({','.join('?' * len(frontier))})""",
                tuple(frontier)).fetchall() if frontier else []
            eids = {str(r["entity_id"]) for r in ents} - seen_entities
            if not eids: break
            seen_entities |= eids
            rels = []
            for eid in eids:
                rels.extend(self._conn.execute(
                    """SELECT * FROM entity_relations
                       WHERE (from_entity=? OR to_entity=?)
                         AND (valid_from IS NULL OR valid_from <= ?)
                         AND (valid_to IS NULL OR valid_to > ?)""",
                    (eid, eid, now, now)).fetchall())
            nxt = set()
            for rel in rels:
                other = rel["to_entity"] if rel["from_entity"] in eids else rel["from_entity"]
                for m in self._conn.execute(
                        "SELECT item_id FROM entity_mentions WHERE entity_id=?",
                        (other,)).fetchall():
                    iid = str(m["item_id"])
                    if iid in seen_items:
                        continue
                    nxt.add(iid)
                    out.append({"item_id": iid, "via_entity": other,
                                "relation": rel["relation"],
                                "hop": hop, "score": float(rel["confidence"] or 0.5)})
            seen_items |= nxt
            frontier = nxt
            if not frontier: break
        return out
