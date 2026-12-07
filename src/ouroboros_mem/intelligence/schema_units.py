"""Schema-unit contract helpers.

The host supplies propositions; the core validates them and never emits LLM
calls from this module.
"""
from __future__ import annotations

import hashlib
import re

from .contracts import MemoryCandidate, Proposition, SchemaUnitView

_WS = re.compile(r"\s+")


def _norm(text: str) -> str:
    return _WS.sub(" ", str(text or "")).strip()


def _bounded_text(value, *, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    text = _norm(value)
    if not text or len(text) > limit:
        return None
    return text


def _bounded_list(values, *, limit: int, text_limit: int) -> tuple[str, ...] | None:
    if values is None:
        return ()
    if not isinstance(values, (tuple, list)):
        return None
    out = []
    for value in values:
        text = _bounded_text(value, limit=text_limit)
        if text is None:
            return None
        out.append(text)
    return tuple(out[:limit])


def validate_proposition(raw_text: str, candidate: MemoryCandidate,
                         spec: dict | None = None) -> str | None:
    """Return a deterministic rejection reason, or None if valid.

    Missing propositions are not errors: the candidate remains a normal item.
    """
    prop = getattr(candidate, "proposition", None)
    if prop is None:
        return None
    if not isinstance(prop, Proposition):
        return "schema-proposition-invalid"
    cfg = dict(spec or {})
    if _norm(prop.content) != _norm(candidate.content):
        return "schema-content-mismatch"
    evidence = _norm(candidate.evidence)
    raw = _norm(raw_text)
    if not evidence or evidence not in raw:
        return "schema-evidence-missing"

    max_keywords = int(cfg.get("schema_max_keywords", 12))
    max_tags = int(cfg.get("schema_max_tags", 8))
    text_limit = int(cfg.get("schema_text_limit", 64))
    keywords = prop.keywords or ()
    tags = prop.tags or ()
    if len(keywords) > max_keywords:
        return "schema-keywords-cap"
    if len(tags) > max_tags:
        return "schema-tags-cap"
    for value in keywords:
        if _bounded_text(value, limit=text_limit) is None:
            return "schema-keyword-invalid"
    for value in tags:
        if _bounded_text(value, limit=text_limit) is None:
            return "schema-tag-invalid"

    if prop.predicate is not None:
        if _bounded_text(prop.predicate, limit=text_limit) is None:
            return "schema-predicate-invalid"
    args = prop.arguments or ()
    if len(args) > int(cfg.get("schema_max_arguments", 8)):
        return "schema-arguments-cap"
    for value in args:
        if _bounded_text(value, limit=text_limit) is None:
            return "schema-arguments-invalid"

    if prop.source_span is not None:
        span = prop.source_span
        if (not isinstance(span, (tuple, list)) or len(span) != 2
                or not all(isinstance(x, int) for x in span)
                or span[0] < 0 or span[1] < span[0]
                or span[1] > len(raw_text)):
            return "schema-span-invalid"
    return None


def schema_payload(candidate: MemoryCandidate) -> dict:
    """JSON-safe proposition payload; empty dict when no proposition exists."""
    prop = getattr(candidate, "proposition", None)
    if not isinstance(prop, Proposition):
        return {}
    payload = {
        "content": _norm(prop.content),
        "keywords": [_norm(x) for x in (prop.keywords or ())],
        "tags": [_norm(x) for x in (prop.tags or ())],
    }
    if prop.predicate is not None:
        payload["predicate"] = _norm(prop.predicate)
    if prop.arguments:
        payload["arguments"] = [_norm(x) for x in prop.arguments]
    if prop.source_span is not None:
        payload["source_span"] = [int(prop.source_span[0]), int(prop.source_span[1])]
    return payload


def schema_key(candidate: MemoryCandidate) -> str:
    prop = candidate.proposition
    if not isinstance(prop, Proposition):
        return ""
    material = "|".join([
        _norm(prop.content),
        _norm(prop.predicate or ""),
        "|".join(_norm(x) for x in (prop.arguments or ())),
    ])
    return "sha256:" + hashlib.sha256(material.encode("utf-8")).hexdigest()[:16]


def schema_unit_view(item: dict) -> SchemaUnitView | None:
    """Parse a stored item into a read-only view; None when not a schema unit."""
    if not item or not int(item.get("schema_unit") or 0):
        return None
    st = item.get("structured") or {}
    schema = st.get("schema") or {}
    if not isinstance(schema, dict):
        schema = {}
    keywords = schema.get("keywords") or st.get("keywords") or []
    tags = schema.get("tags") or st.get("tags") or []
    arguments = schema.get("arguments") or []
    source_item_ids = (schema.get("source_item_ids")
                       or st.get("source_item_ids") or [])
    return SchemaUnitView(
        item_id=str(item["id"]),
        content=str(item.get("content") or ""),
        keywords=tuple(str(x) for x in (keywords or []) if str(x).strip()),
        tags=tuple(str(x) for x in (tags or []) if str(x).strip()),
        predicate=(str(schema["predicate"])
                   if schema.get("predicate") is not None else None),
        arguments=tuple(str(x) for x in (arguments or []) if str(x).strip()),
        source_item_ids=tuple(str(x) for x in (source_item_ids or []) if str(x).strip()),
        scope=str(item.get("scope") or "default"),
        tainted=bool(int(item.get("tainted") or 0)),
    )
