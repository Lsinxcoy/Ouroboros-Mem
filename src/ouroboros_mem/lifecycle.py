"""E1-5: explainable maintenance. No age-based eviction.

Every DELETE needs four independent facts: zero access, zero effect, not a
unique signature, and not SELF. Anything else is KEEP or ARCHIVE. ``dry_run``
is the default; physical purge requires an explicit ``purge=True``.
"""
from __future__ import annotations

import json
import math

UNIQUE_KINDS = frozenset({"procedural", "reflective", "metric"})

# E2-3: promotion is explicit or auto-called; thresholds are engineering
# defaults, not paper-mandated numbers.
PROMOTION = {
    ("raw", "episodic"): {"min_age_s": 60, "min_importance": 0.3, "min_access": 1},
    ("working", "episodic"): {"min_age_s": 60, "min_importance": 0.3, "min_access": 1},
    ("short_term", "episodic"): {"min_age_s": 60, "min_importance": 0.3, "min_access": 1},
    ("episodic", "semantic"): {"min_age_s": 3600, "min_importance": 0.5, "min_access": 3},
    ("semantic", "procedural"): {"min_age_s": 86400, "min_importance": 0.7, "min_access": 5},
}


def promotion_target(item: dict, now: float,
                     thresholds: dict | None = None) -> str | None:
    tier = str(item.get("memory_tier") or "semantic")
    if tier not in ("raw", "working", "short_term", "episodic", "semantic"):
        return None
    if tier == "semantic" and str(item.get("kind") or "") != "procedural":
        return None
    target = {"raw": "episodic", "working": "episodic",
              "short_term": "episodic", "episodic": "semantic",
              "semantic": "procedural"}.get(tier)
    if target is None:
        return None
    need = (thresholds or {}).get(f"{tier}_to_{target}") or PROMOTION[(tier, target)]
    age = max(0.0, float(now) - float(item.get("created_at") or now))
    if age < float(need["min_age_s"]):
        return None
    if float(item.get("importance") or 0.0) < float(need["min_importance"]):
        return None
    if int(item.get("access_count") or 0) < int(need["min_access"]):
        return None
    return target


def gravity(item: dict, now: float, retention: float) -> float:
    """Ranking aid for E2; maintenance never uses gravity to delete."""
    age_days = max(0.0, (float(now) - float(item.get("created_at") or now)) / 86400.0)
    access = int(item.get("access_count") or 0)
    return round(float(item.get("importance") or 0.0)
                 * (1.0 + math.log1p(access))
                 * float(retention) / (1.0 + age_days), 6)


def is_self_item(item: dict) -> bool:
    return (str(item.get("node_type") or "") == "identity"
            or bool((item.get("structured") or {}).get("self")))


def is_unique_signature(item: dict, slot_count: int = 0) -> bool:
    if str(item.get("kind") or "") in UNIQUE_KINDS:
        return True
    if str(item.get("slot") or "").strip():
        return slot_count <= 1
    return float(item.get("importance") or 0.0) >= 0.7


def decide_action(item: dict, *, effect_count: int, access_count: int,
                  unique_signature: bool, is_self: bool,
                  age_days: float) -> dict:
    reasons: list[str] = []
    if is_self:
        return {"action": "KEEP", "reasons": ["self-protected"]}
    if access_count > 0 and effect_count > 0:
        return {"action": "KEEP", "reasons": ["accessed-and-effective"]}
    if access_count > 0 and effect_count == 0 and age_days > 30:
        return {"action": "ARCHIVE", "reasons": ["accessed-but-no-effect"]}
    if access_count == 0 and effect_count == 0:
        if unique_signature:
            return {"action": "KEEP", "reasons": ["unique-signature"]}
        return {"action": "DELETE",
                "reasons": ["zero-access", "zero-effect", "not-unique"]}
    reasons.append("insufficient-evidence")
    return {"action": "KEEP", "reasons": reasons}


def _effect_count(conn, item_id: str) -> int:
    rows = conn.execute(
        "SELECT detail FROM mechanism_effects WHERE detail LIKE ?",
        (f"%{item_id}%",)).fetchall()
    count = 0
    for row in rows:
        try:
            detail = json.loads(row["detail"] or "{}")
        except Exception:
            continue
        if str(detail.get("item_id") or "") == str(item_id):
            count += 1
    return count


def maintenance_plan(core, *, scope: str | None = None) -> list[dict]:
    now = core._clock()
    conn = core._store._conn
    plan: list[dict] = []
    for item in core._store.all_items(include_metric=True, exclude_archived=True):
        if scope is not None and str(item.get("scope") or "default") != str(scope):
            continue
        age_days = max(0.0, (now - float(item.get("created_at") or now)) / 86400.0)
        slot = str(item.get("slot") or "")
        slot_count = len(core._store.by_slot(slot, include_invalid=True)) if slot else 0
        decision = decide_action(
            item, effect_count=_effect_count(conn, item["id"]),
            access_count=int(item.get("access_count") or 0),
            unique_signature=is_unique_signature(item, slot_count),
            is_self=is_self_item(item), age_days=age_days)
        plan.append({"item_id": item["id"], "action": decision["action"],
                     "reasons": decision["reasons"], "age_days": round(age_days, 3)})
    return plan
