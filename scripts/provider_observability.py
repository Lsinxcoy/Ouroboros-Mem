"""Content-free production observability for the Ouroboros Hermes provider.

Reads the JSONL metrics emitted by ``OuroborosMemoryProvider`` and reports
recall writes/injection, fail-open, turn-write, and database growth without
exposing user or assistant text.
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import mean


def _read_events(path: Path, days: float | None = None) -> tuple[list[dict], int]:
    if not path.exists():
        return [], 0
    cutoff = None
    if days is not None and days > 0:
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    events: list[dict] = []
    malformed = 0
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                malformed += 1
                continue
            if not isinstance(event, dict):
                malformed += 1
                continue
            if cutoff is not None:
                raw = str(event.get("ts") or "")
                try:
                    ts = datetime.fromisoformat(raw.replace("Z", "+00:00"))
                except ValueError:
                    malformed += 1
                    continue
                if ts < cutoff:
                    continue
            events.append(event)
    return events, malformed


def _p95(values: list[float]) -> float | None:
    if not values:
        return None
    values = sorted(values)
    return round(values[int(0.95 * (len(values) - 1))], 2)


def _db_snapshot(path: Path) -> dict:
    result = {"path": str(path), "exists": path.exists(), "bytes": 0,
              "wal_bytes": 0, "shm_bytes": 0, "rows": None}
    for suffix in ("", "-wal", "-shm"):
        candidate = Path(str(path) + suffix)
        if candidate.exists():
            result["bytes" if suffix == "" else f"{suffix[1:]}_bytes"] = candidate.stat().st_size
    if not path.exists():
        return result
    try:
        uri = f"file:{path.as_posix()}?mode=ro"
        con = sqlite3.connect(uri, uri=True)
        try:
            row = con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='items'").fetchone()
            if row:
                result["rows"] = int(con.execute("SELECT COUNT(*) FROM items").fetchone()[0])
        finally:
            con.close()
    except sqlite3.Error:
        pass
    return result


def summarize(metrics_path: str | Path, db_path: str | Path, days: float | None = None) -> dict:
    metrics_path = Path(metrics_path).expanduser()
    db_path = Path(db_path).expanduser()
    events, malformed = _read_events(metrics_path, days=days)
    prefetch = [e for e in events if e.get("event") == "prefetch"]
    sync = [e for e in events if e.get("event") == "sync_turn"]
    memory_writes = [e for e in events if e.get("event") == "memory_write"]

    latency = [float(e["latency_ms"]) for e in prefetch if isinstance(e.get("latency_ms"), (int, float))]
    hit_count = sum(1 for e in prefetch if e.get("status") == "hit")
    empty_count = sum(1 for e in prefetch if e.get("status") == "empty")
    skipped_count = sum(1 for e in prefetch if e.get("status") == "skipped")
    error_count = sum(1 for e in prefetch if e.get("status") == "error")
    fail_open_count = sum(1 for e in prefetch if e.get("fail_open") is True)
    hit_events = hit_count + empty_count

    sync_written = sum(int(e.get("written") or 0) for e in sync)
    sync_failed = sum(int(e.get("failed") or 0) for e in sync)
    sync_chars = sum(int(e.get("chars") or 0) for e in sync)

    by_mode = {}
    for mode in sorted({str(e.get("mode") or "unknown") for e in prefetch}):
        subset = [e for e in prefetch if str(e.get("mode") or "unknown") == mode]
        mode_latency = [float(e["latency_ms"]) for e in subset
                        if isinstance(e.get("latency_ms"), (int, float))]
        mode_hit = sum(1 for e in subset if e.get("status") == "hit")
        mode_empty = sum(1 for e in subset if e.get("status") == "empty")
        by_mode[mode] = {
            "count": len(subset),
            "hit": mode_hit,
            "empty": mode_empty,
            "hit_rate": round(mode_hit / (mode_hit + mode_empty), 4)
            if (mode_hit + mode_empty) else None,
            "latency_ms_p95": _p95(mode_latency),
        }

    return {
        "window_days": days,
        "events": len(events),
        "malformed_lines": malformed,
        "prefetch": {
            "count": len(prefetch),
            "hit": hit_count,
            "empty": empty_count,
            "skipped": skipped_count,
            "error": error_count,
            "fail_open": fail_open_count,
            "hit_rate": round(hit_count / hit_events, 4) if hit_events else None,
            "hits_sum": sum(int(e.get("hits") or 0) for e in prefetch),
            "injected_chars_sum": sum(int(e.get("injected_chars") or 0) for e in prefetch),
            "avg_injected_chars": round(mean([int(e.get("injected_chars") or 0) for e in prefetch]), 2) if prefetch else 0,
            "latency_ms_p50": round(sorted(latency)[len(latency) // 2], 2) if latency else None,
            "latency_ms_p95": _p95(latency),
            "by_mode": by_mode,
        },
        "sync_turn": {
            "count": len(sync),
            "written": sync_written,
            "failed": sync_failed,
            "chars": sync_chars,
            "chars_per_turn": round(sync_chars / len(sync), 2) if sync else None,
        },
        "memory_write": {
            "count": len(memory_writes),
            "by_action": {
                action: sum(1 for e in memory_writes if e.get("action") == action)
                for action in sorted({str(e.get("action") or "unknown") for e in memory_writes})
            },
        },
        "db": _db_snapshot(db_path),
        "metrics_path": str(metrics_path),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    home = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local")) / "hermes"
    parser.add_argument("--metrics", default=str(home / "memories" / "ouroboros_mem_metrics.jsonl"))
    parser.add_argument("--db", default=str(home / "memories" / "ouroboros_mem.db"))
    parser.add_argument("--days", type=float, default=None, help="only include events newer than N days")
    args = parser.parse_args(argv)
    print(json.dumps(summarize(args.metrics, args.db, args.days), ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
