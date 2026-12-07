"""Schema-Mem link validation and batch job runners."""
from __future__ import annotations

import math

from ..errors import InvalidPayload
from .contracts import SchemaLinkCandidate, SchemaUnitView

SCHEMA_RELATIONS = frozenset(
    {"schema_link", "supports", "contradicts", "updates", "elaborates"}
)


def _text(value, limit: int) -> str | None:
    if value is None:
        return ""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if len(text) > limit:
        return None
    return text


def validate_schema_links(links, *, units_by_id: dict[str, SchemaUnitView],
                          active_ids: set[str], scopes: dict[str, str],
                          max_per_unit: int = 8, min_confidence: float = 0.6,
                          existing_counts: dict[str, int] | None = None,
                          safe: bool = False) -> tuple[list[dict], list[dict]]:
    """Validate host-proposed links with deterministic, ordered reasons.

    The function does not write. It returns ``(accepted, rejected)`` where each
    accepted row is a small dict consumed by ``MemoryCore.link_schema_units``.
    """
    accepted: list[dict] = []
    rejected: list[dict] = []
    counts = dict(existing_counts or {})
    for idx, link in enumerate(links or []):
        extra = {"index": idx, "from_id": str(getattr(link, "from_id", "") or ""),
                 "to_id": str(getattr(link, "to_id", "") or "")}
        reason = None
        from_id = extra["from_id"]
        to_id = extra["to_id"]
        relation = str(getattr(link, "relation", "schema_link") or "schema_link")
        if not from_id or not to_id:
            reason = "missing-endpoint"
        elif from_id == to_id:
            reason = "self-link"
        elif from_id not in active_ids or to_id not in active_ids:
            reason = "endpoint-inactive"
        elif from_id not in units_by_id:
            reason = "source-not-schema-unit"
        elif to_id not in units_by_id:
            reason = "target-not-schema-unit"
        elif scopes.get(from_id, "default") != scopes.get(to_id, "default"):
            reason = "cross-scope"
        elif relation not in SCHEMA_RELATIONS:
            reason = "relation-not-allowed"
        else:
            try:
                confidence = float(getattr(link, "confidence", 0.0))
            except (TypeError, ValueError):
                confidence = -1.0
            if not math.isfinite(confidence) or confidence < min_confidence or confidence > 1.0:
                reason = "low-confidence"
            elif _text(getattr(link, "reason", ""), 200) is None:
                reason = "reason-too-long"
            elif _text(getattr(link, "evidence", ""), 500) is None:
                reason = "evidence-too-long"
            elif counts.get(from_id, 0) >= int(max_per_unit):
                reason = "over-cap"
            elif safe and (units_by_id[from_id].tainted or units_by_id[to_id].tainted):
                reason = "tainted-endpoint"
        if reason is not None:
            rejected.append({**extra, "reason": reason})
            continue
        accepted.append({
            "from_id": from_id,
            "to_id": to_id,
            "relation": relation,
            "confidence": confidence,
            "reason": _text(getattr(link, "reason", ""), 200) or "",
            "evidence": _text(getattr(link, "evidence", ""), 500) or "",
            "source_rank": getattr(link, "source_rank", None),
            "source_score": getattr(link, "source_score", None),
            "scope": scopes.get(from_id, "default"),
        })
        counts[from_id] = counts.get(from_id, 0) + 1
    return accepted, rejected


def run_schema_link_job(core, payload: dict) -> dict:
    """Batch one turn's units against their historical candidates."""
    unit_ids = [str(x) for x in (payload.get("unit_ids") or []) if str(x)]
    if not unit_ids:
        return {"status": "skipped", "reason": "no-schema-units", "written": 0}
    linker = getattr(core, "_schema_linker", None)
    if linker is None:
        raise InvalidPayload("schema-linker-not-bound")
    units = core.schema_unit_views(unit_ids)
    if not units:
        return {"status": "skipped", "reason": "no-active-schema-units", "written": 0}
    candidates = []
    seen = set()
    k = int(core._slot("schema_link_candidates", 5))
    for unit in units:
        for cand in core.schema_candidates(unit.item_id, k=k):
            if cand.item_id not in seen and cand.item_id not in unit_ids:
                candidates.append(cand)
                seen.add(cand.item_id)
    links = list(linker.link(units, candidates) or [])
    result = core.link_schema_units(
        links, model_id=str(getattr(linker, "model_id", "") or ""),
        prompt_version=str(getattr(linker, "prompt_version", "") or ""),
        turn_hash=payload.get("turn_hash"),
    )
    result["status"] = "ok"
    result["candidates"] = len(candidates)
    return result
