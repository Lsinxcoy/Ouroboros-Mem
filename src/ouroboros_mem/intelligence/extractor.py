"""E3-2: core-side validation of extractor output. The extractor is untrusted."""
from __future__ import annotations

import re

from ..errors import InvalidPayload
from ..rules import VALID_KINDS
from ..taxonomy import resolve_taxonomy
from .schema_units import validate_proposition

_SECRET = re.compile(
    r"(-----BEGIN (RSA|OPENSSH|EC|DSA) PRIVATE KEY-----"
    r"|AKIA[0-9A-Z]{16}"
    r"|ghp_[0-9A-Za-z]{20,}"
    r"|sk-[0-9A-Za-z]{20,})")


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def validate_candidates(raw_text: str, candidates, spec: dict | None = None):
    """Return (accepted, rejected); rejected rows carry a reason, not a silent drop."""
    cfg = dict(spec or {})
    min_conf = float(cfg.get("min_confidence", 0.5))
    max_chars = int(cfg.get("max_content_chars", 2000))
    max_n = int(cfg.get("max_candidates_per_turn", 12))
    raw_norm = _norm(raw_text)
    accepted, rejected = [], []
    for idx, cand in enumerate(candidates or []):
        reason = None
        content = str(getattr(cand, "content", "") or "").strip()
        evidence = str(getattr(cand, "evidence", "") or "").strip()
        kind = str(getattr(cand, "kind", "") or "")
        conf = float(getattr(cand, "confidence", 0.0) or 0.0)
        if not evidence:
            reason = "evidence-missing"
        elif _norm(evidence) not in raw_norm:
            reason = "evidence-not-verbatim"
        elif conf < min_conf:
            reason = "low-confidence"
        elif kind not in VALID_KINDS:
            reason = "kind-not-allowed"
        elif len(content) < 4 or len(content) > max_chars:
            reason = "content-length"
        elif _SECRET.search(content) or _SECRET.search(evidence):
            reason = "secret"
        else:
            try:
                resolve_taxonomy(kind, content, dict(getattr(cand, "structured", None) or {}))
            except InvalidPayload:
                reason = "taxonomy-invalid"
            if reason is None and bool(cfg.get("schema_units_enabled", False)):
                reason = validate_proposition(raw_text, cand, cfg)
        if reason is None and len(accepted) >= max_n:
            reason = "over-cap"
        if reason is not None:
            rejected.append({"index": idx, "reason": reason,
                             "content": content[:80]})
            continue
        accepted.append(cand)
    return accepted, rejected
