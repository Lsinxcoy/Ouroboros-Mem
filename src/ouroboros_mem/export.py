"""E5: JSONL / Markdown export. Read-only; never mutates the store."""
from __future__ import annotations

import json

from .redact import redact as _redact


def _rows(core, *, scope=None, limit=None):
    rows = core.list_items(scope=scope, limit=limit, exclude_archived=False)
    return rows


def export_jsonl(core, *, scope: str | None = None, limit: int | None = None,
                 redact: bool = False) -> str:
    lines = []
    for it in _rows(core, scope=scope, limit=limit):
        content = str(it.get("content") or "")
        if redact:
            content = _redact(content)
        lines.append(json.dumps({
            "id": it["id"], "kind": it["kind"], "content": content,
            "scope": it.get("scope") or "default",
            "importance": it.get("importance"),
            "created_at": it.get("created_at"),
            "valid_to": it.get("valid_to"),
            "structured": it.get("structured") or {},
        }, ensure_ascii=False, sort_keys=True))
    return "\n".join(lines) + ("\n" if lines else "")


def export_markdown(core, *, scope: str | None = None, limit: int | None = None,
                    redact: bool = False, title: str = "Ouroboros Mem") -> str:
    lines = [f"# {title}", ""]
    rows = _rows(core, scope=scope, limit=limit)
    groups: dict[str, list[dict]] = {}
    for it in rows:
        groups.setdefault(str(it.get("scope") or "default"), []).append(it)
    for sc in sorted(groups):
        lines += [f"## scope: {sc}", ""]
        for it in sorted(groups[sc], key=lambda x: str(x["id"])):
            content = str(it.get("content") or "")
            if redact:
                content = _redact(content)
            lines.append(f"- **{it['kind']}** `{it['id']}` — {content}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def write_export(core, path: str, *, fmt: str = "jsonl",
                 scope: str | None = None, limit: int | None = None,
                 redact: bool = False) -> dict:
    if fmt not in ("jsonl", "markdown", "md"):
        raise ValueError(f"unknown export format: {fmt}")
    text = (export_markdown(core, scope=scope, limit=limit, redact=redact)
            if fmt in ("markdown", "md")
            else export_jsonl(core, scope=scope, limit=limit, redact=redact))
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    return {"path": path, "format": "markdown" if fmt in ("markdown", "md") else "jsonl",
            "bytes": len(text.encode("utf-8"))}
