"""Versioned schema update job: proposals only, never destructive rewrites."""
from __future__ import annotations

from ..errors import InvalidPayload


def run_schema_update_job(core, payload: dict) -> dict:
    unit_ids = [str(x) for x in (payload.get("unit_ids") or []) if str(x)]
    if not unit_ids:
        return {"status": "skipped", "reason": "no-schema-units", "written": 0}
    updater = getattr(core, "_schema_updater", None)
    if updater is None:
        raise InvalidPayload("schema-updater-not-bound")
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
    patches = list(updater.update(units, candidates) or [])
    result = core.apply_schema_patches(
        patches, model_id=str(getattr(updater, "model_id", "") or ""),
        prompt_version=str(getattr(updater, "prompt_version", "") or ""),
        turn_hash=payload.get("turn_hash"))
    result["status"] = "ok"
    result["candidates"] = len(candidates)
    return result
