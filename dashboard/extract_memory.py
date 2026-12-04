#!/usr/bin/env python3
"""Read the Ouroboros memory DB and produce a content-rich JSON snapshot.

The dashboard is a read-only artifact. This module never opens a writable DB
connection. It is used by both the static snapshot builder and the live server.
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = Path(
    os.environ.get(
        "OURO_MEM_DB",
        Path.home() / "AppData/Local/a local memory DB",
    )
)
OUT = Path(__file__).resolve().parent / "data.json"


def iso(ts: float | None) -> str | None:
    if not ts:
        return None
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat().replace("+00:00", "Z")


def parse_json(value: str | None):
    if not value:
        return None
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return value


def table_exists(con: sqlite3.Connection, name: str) -> bool:
    return con.execute(
        "select 1 from sqlite_master where type='table' and name=?", (name,)
    ).fetchone() is not None


def build_payload(db: Path) -> dict:
    """Return a fresh read-only payload for the live server and static build."""
    if not db.exists():
        raise FileNotFoundError(f"DB not found: {db}")

    con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True, timeout=2)
    con.row_factory = sqlite3.Row
    try:
        rows = con.execute(
            """
            select id, kind, content, structured, source_type, authority, provenance,
                   tainted, source_ref, source_trust, tier, importance, importance_llm,
                   confidence, created_at, last_access, access_count, decay_rate,
                   negative, hash, archived_at, compiled_at, split, valid_from, valid_to,
                   depth, slot, polarity, scope, support, version, node_type,
                   memory_type, network, memory_tier
            from items
            order by created_at desc, id desc
            """
        ).fetchall()
        items = []
        for r in rows:
            items.append(
                {
                    "id": r["id"],
                    "kind": r["kind"],
                    "content": r["content"],
                    "chars": len(r["content"] or ""),
                    "structured": parse_json(r["structured"]),
                    "source_type": r["source_type"],
                    "authority": r["authority"],
                    "provenance": parse_json(r["provenance"]),
                    "tainted": bool(r["tainted"]),
                    "source_ref": r["source_ref"],
                    "source_trust": r["source_trust"],
                    "tier": r["tier"],
                    "importance": r["importance"],
                    "importance_llm": r["importance_llm"],
                    "confidence": r["confidence"],
                    "created_at": iso(r["created_at"]),
                    "last_access": iso(r["last_access"]),
                    "access_count": r["access_count"],
                    "decay_rate": r["decay_rate"],
                    "negative": bool(r["negative"]),
                    "archived_at": iso(r["archived_at"]),
                    "compiled_at": iso(r["compiled_at"]),
                    "valid_from": iso(r["valid_from"]),
                    "valid_to": iso(r["valid_to"]),
                    "scope": r["scope"],
                    "support": r["support"],
                    "version": r["version"],
                    "node_type": r["node_type"],
                    "memory_type": r["memory_type"],
                    "network": r["network"],
                    "memory_tier": r["memory_tier"],
                    "status": (
                        "invalidated"
                        if r["valid_to"]
                        else ("archived" if r["archived_at"] else "active")
                    ),
                }
            )

        refs = []
        if table_exists(con, "refs"):
            refs = [
                dict(r)
                for r in con.execute(
                    "select from_id, to_id, relation, weight, valid_from, valid_to "
                    "from refs order by valid_from desc"
                ).fetchall()
            ]
            for r in refs:
                r["valid_from"] = iso(r["valid_from"])
                r["valid_to"] = iso(r["valid_to"])

        versions = []
        if table_exists(con, "item_versions"):
            versions = [
                dict(r)
                for r in con.execute(
                    "select id, item_id, version, ts, op "
                    "from item_versions order by ts desc limit 200"
                ).fetchall()
            ]
            for r in versions:
                r["ts"] = iso(r["ts"])

        audit_count = (
            con.execute("select count(*) from audit").fetchone()[0]
            if table_exists(con, "audit")
            else 0
        )
        tombstones = (
            con.execute("select count(*) from tombstones").fetchone()[0]
            if table_exists(con, "tombstones")
            else 0
        )
        db_bytes = db.stat().st_size
        wal = db.with_name(db.name + "-wal")
        shm = db.with_name(db.name + "-shm")
        wal_bytes = wal.stat().st_size if wal.exists() else 0
        shm_bytes = shm.stat().st_size if shm.exists() else 0

        def counts(field: str) -> dict[str, int]:
            return dict(Counter(str(i[field]) for i in items).most_common())

        invalidated = sum(i["status"] == "invalidated" for i in items)
        payload = {
            "generated_at": iso(datetime.now(tz=timezone.utc).timestamp()),
            # Cheap change detection for the live client. It intentionally
            # ignores generated_at so an unchanged DB does not re-render.
            "revision": (
                f"{len(items)}:{items[0]['id'] if items else ''}:"
                f"{len(refs)}:{len(versions)}:{audit_count}:{invalidated}"
            ),
            "db": {
                "path": str(db),
                "bytes": db_bytes,
                "wal_bytes": wal_bytes,
                "shm_bytes": shm_bytes,
                "items": len(items),
                "active": sum(i["status"] == "active" for i in items),
                "invalidated": invalidated,
                "tombstones": tombstones,
                "audit_events": audit_count,
                "versions": len(versions),
            },
            "facets": {
                "kind": counts("kind"),
                "tier": counts("tier"),
                "scope": counts("scope"),
                "authority": counts("authority"),
                "source_type": counts("source_type"),
                "network": counts("network"),
                "memory_type": counts("memory_type"),
                "node_type": counts("node_type"),
                "status": counts("status"),
            },
            "items": items,
            "refs": refs,
            "versions": versions,
        }
        return payload
    finally:
        con.close()


def main() -> int:
    db = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_DB
    try:
        payload = build_payload(db)
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"wrote {OUT} ({OUT.stat().st_size:,} bytes) from {db}")
    print(
        f"items={len(payload['items'])} refs={len(payload['refs'])} "
        f"versions={len(payload['versions'])}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
