"""E3-3: mental-model/profile pages, stored in items (one content store)."""
from __future__ import annotations

import hashlib

from ..consolidate import summarize
from ..errors import InvalidPayload

PAGE_TYPES = ("mental_model", "profile", "topic_summary")


def _content_hash(ids: list[str]) -> str:
    return hashlib.sha256("|".join(sorted(ids)).encode("utf-8")).hexdigest()[:10]


def rebuild_page(core, page_type: str, topic: str, *,
                 evidence_ids: list[str] | None = None,
                 content: str | None = None) -> dict:
    if page_type not in PAGE_TYPES:
        raise InvalidPayload(f"unknown page_type: {page_type}")
    if not str(topic or "").strip():
        raise InvalidPayload("page requires topic")
    ids = [str(i) for i in (evidence_ids or [])]
    if not ids:
        raise InvalidPayload("page requires evidence_ids")
    now = core._clock()
    items = []
    for iid in ids:
        it = core._store.get(iid)
        if it is None:
            raise InvalidPayload(f"page evidence missing: {iid}")
        if it.get("valid_to") is not None and float(it["valid_to"]) <= now:
            raise InvalidPayload(f"page evidence inactive: {iid}")
        items.append(it)
    trust = min(float(it.get("source_trust") or 0.5) for it in items)
    tainted = 1 if any(int(it.get("tainted") or 0) for it in items) else 0
    ev_hash = _content_hash(ids)
    text = content or summarize(items, 600)
    text = f"[page:{page_type}:{topic} #{ev_hash}] {text}"
    slot = f"page:{page_type}:{topic}"
    active = core._store.by_slot(slot, include_invalid=False)
    for old in active:
        if (str(old.get("node_type")) == "concept"
                and set((old.get("structured") or {}).get("evidence_ids") or []) == set(ids)
                and str(old.get("content")) == text):
            return {"id": old["id"], "unchanged": True,
                    "evidence_ids": ids, "stale": False}
    old_ids = []
    for old in active:
        if core._store.invalidate(old["id"], now, reason="page_rebuild"):
            old_ids.append(old["id"])
    r = core.write(
        "semantic", text,
        {"type": "inference", "trust": trust, "tainted": tainted,
         "tool": "page_rebuild"},
        structured={"page_type": page_type, "topic": topic,
                    "evidence_ids": ids, "evidence_hash": ev_hash},
        slot=slot, importance=0.5, node_type="concept",
        memory_type="core", network="semantic", memory_tier="semantic")
    return {"id": r["id"], "unchanged": False, "old_ids": old_ids,
            "evidence_ids": ids, "stale": False}


def page_is_stale(core, page_id: str, *, as_of: float | None = None) -> bool:
    item = core._store.get(page_id)
    if item is None:
        return True
    now = float(as_of if as_of is not None else core._clock())
    for iid in (item.get("structured") or {}).get("evidence_ids") or []:
        ev = core._store.get(iid)
        if ev is None:
            return True
        if ev.get("valid_to") is not None and float(ev["valid_to"]) <= now:
            return True
    return False
