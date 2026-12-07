"""E3-2: raw-first turn ingestion + extractor candidate writes."""
from __future__ import annotations

import hashlib
import json

from ..errors import InvalidPayload
from .contracts import IngestTurn
from .entities import EntityGraph
from .extractor import validate_candidates
from .schema_units import schema_key, schema_payload


def turn_hash(user_text: str, assistant_text: str, *, extractor: str,
              model_id: str, prompt_version: str, session: str | None) -> str:
    raw = "\x1e".join([str(user_text or ""), str(assistant_text or ""),
                       str(extractor), str(model_id), str(prompt_version),
                       str(session or "")])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


class Ingestor:
    def __init__(self, core, extractor=None) -> None:
        self._core = core
        self._extractor = extractor

    def ingest_turn(self, user_text, assistant_text, *, extractor=None,
                    source=None, session_id=None, inline=False) -> dict:
        text_pair = [(str(user_text or "").strip(), "user"),
                     (str(assistant_text or "").strip(), "assistant")]
        src = dict(source or {"type": "interaction", "trust": 0.9})
        if session_id is not None:
            src.setdefault("session", session_id)
        written, merged, raw_ids = [], [], []
        for text, role in text_pair:
            if not text:
                continue
            s = dict(src)
            s["ref"] = f"turn:{session_id or 'default'}:{role}"
            r = self._core.write("episodic", text, s, memory_tier="raw")
            raw_ids.append(r["id"])
            (merged if r.get("status") in ("merged", "gated", "quarantined")
             else written).append(r["id"])
        result = {"written": written, "merged": merged,
                  "count": len(written) + len(merged), "raw_ids": raw_ids}
        if extractor is None:
            return result
        th = turn_hash(user_text, assistant_text,
                       extractor=getattr(extractor, "model_id", "extractor"),
                       model_id=getattr(extractor, "model_id", "extractor"),
                       prompt_version=getattr(extractor, "prompt_version", "v1"),
                       session=session_id)
        existing = self._core._store._conn.execute(
            "SELECT * FROM ingest_runs WHERE turn_hash=?", (th,)).fetchone()
        if existing is not None:
            result.update({"turn_hash": th, "ingest_status": existing["status"],
                           "deduplicated": True})
            return result
        payload = {"turn_hash": th, "user_text": str(user_text or ""),
                   "assistant_text": str(assistant_text or ""),
                   "ts": self._core._clock(), "session": session_id,
                   "raw_ids": raw_ids,
                   "source": src,
                   "extractor": getattr(extractor, "model_id", "extractor"),
                   "model_id": getattr(extractor, "model_id", "extractor"),
                   "prompt_version": getattr(extractor, "prompt_version", "v1")}
        if not inline:
            job = self._core.jobs_enqueue(
                "extract_turn", payload, idempotency_key=th,
                priority=50 if "docs" in str(user_text or "") else 100)
            result.update({"turn_hash": th, "job_id": job.get("id"),
                           "inline": False})
            return result
        result.update(self.run_payload(payload))
        result["inline"] = True
        return result

    def run_payload(self, payload: dict) -> dict:
        core = self._core
        extractor = self._extractor or getattr(core, "_extractor", None)
        th = str(payload.get("turn_hash") or "")
        if extractor is None:
            self._record_run(payload, "failed", 0, 0, 0,
                             [{"reason": "extractor-not-bound"}])
            return {"ingest_status": "failed", "written": [], "merged": []}
        turn = IngestTurn(user_text=str(payload.get("user_text") or ""),
                          assistant_text=str(payload.get("assistant_text") or ""),
                          ts=float(payload.get("ts") or core._clock()),
                          session=payload.get("session"),
                          source=dict(payload.get("source") or {}))
        try:
            cands = list(extractor.extract(turn) or [])
        except Exception as ex:  # noqa: BLE001 — extraction is untrusted
            self._record_run(payload, "failed", 0, 0, 0,
                             [{"reason": f"extractor-error:{type(ex).__name__}"}])
            return {"ingest_status": "failed", "written": [],
                    "error": f"{type(ex).__name__}: {ex}"}
        raw_text = "\n".join([turn.user_text, turn.assistant_text])
        spec = {"min_confidence": float(core._slot("extraction_min_confidence", 0.5)),
                "max_content_chars": int(core._slot("extraction_max_content_chars", 2000)),
                "max_candidates_per_turn": int(core._slot("extraction_max_candidates", 12)),
                "schema_units_enabled": bool(core._slot("schema_units_enabled", False)),
                "schema_max_keywords": int(core._slot("schema_max_keywords", 12)),
                "schema_max_tags": int(core._slot("schema_max_tags", 8))}
        accepted, rejected = validate_candidates(raw_text, cands, spec)
        cap = float(core._slot("extraction_trust_cap", 0.5))
        raw_trust = float((payload.get("source") or {}).get("trust") or 0.9)
        trust = min(raw_trust, cap)
        tainted = 1 if (payload.get("source") or {}).get("tainted") else 0
        parent_ids = list(payload.get("raw_ids") or [])
        written, merged, schema_ids = [], [], []
        schema_enabled = bool(core._slot("schema_units_enabled", False))
        eg = EntityGraph(core)
        for cand in accepted:
            st = dict(getattr(cand, "structured", None) or {})
            st.update({"evidence": str(cand.evidence),
                        "extractor": str(payload.get("extractor") or ""),
                        "model_id": str(payload.get("model_id") or ""),
                        "prompt_version": str(payload.get("prompt_version") or "")})
            has_schema = bool(schema_enabled and getattr(cand, "proposition", None) is not None)
            if has_schema:
                st["schema_unit"] = True
                st["schema"] = schema_payload(cand)
                st["schema_key"] = schema_key(cand)
                st["source_item_ids"] = list(parent_ids)
                st["source_turn_hash"] = th
            r = core.write(
                cand.kind, str(cand.content),
                {"type": "extraction", "trust": trust, "session": turn.session,
                 "parents": parent_ids, "tainted": tainted,
                 "tool": str(payload.get("extractor") or "extractor")},
                structured=st, importance=0.5, schema_unit=has_schema)
            (merged if r.get("status") in ("merged", "gated", "quarantined")
             else written).append(r["id"])
            iid = r.get("id")
            if not iid:
                continue
            if has_schema:
                schema_ids.append(iid)
            for ent in getattr(cand, "entities", ()) or ():
                eid = eg.upsert_entity(ent.name, ent.entity_type,
                                       tuple(getattr(ent, "aliases", ()) or ()))
                eg.add_mention(eid, iid, ent.name,
                               span_start=getattr(ent, "span_start", None),
                               span_end=getattr(ent, "span_end", None),
                               confidence=float(cand.confidence or 0.5))
            for rel in getattr(cand, "relations", ()) or ():
                f_ent = eg.upsert_entity(rel.from_name)
                t_ent = eg.upsert_entity(rel.to_name)
                eg.add_relation(f_ent, t_ent, rel.relation,
                                valid_from=rel.valid_from,
                                valid_to=rel.valid_to,
                                confidence=rel.confidence,
                                source_item_id=iid,
                                provenance={"extractor": payload.get("extractor")})
        status = "ok" if not rejected else ("partial" if written or merged else "failed")
        link_status = None
        link_job_id = None
        if schema_ids and bool(core._slot("schema_links_enabled", False)):
            if getattr(core, "_schema_linker", None) is None:
                link_status = "not-bound"
            elif bool(core._slot("schema_link_inline", False)):
                try:
                    from .schema_links import run_schema_link_job
                    link_status = run_schema_link_job(core, {
                        "unit_ids": schema_ids, "turn_hash": th})["status"]
                except Exception as ex:  # noqa: BLE001 — linking is best-effort
                    link_status = f"failed:{type(ex).__name__}"
            else:
                job = core.jobs_enqueue(
                    "schema_link_turn", {"unit_ids": schema_ids, "turn_hash": th},
                    idempotency_key=f"{th}:schema_link", priority=80)
                link_job_id = job.get("id")
                link_status = job.get("status")
        if (schema_ids and bool(core._slot("schema_update_enabled", False))
                and getattr(core, "_schema_updater", None) is not None
                and not bool(core._slot("schema_link_inline", False))):
            core.jobs_enqueue(
                "schema_update_turn", {"unit_ids": schema_ids, "turn_hash": th},
                idempotency_key=f"{th}:schema_update", priority=90)
        self._record_run(payload, status, len(cands), len(written),
                         len(merged), rejected, turn_hash_value=th)
        return {"ingest_status": status, "written": written, "merged": merged,
                "rejected": rejected, "candidates": len(cands),
                "schema_ids": schema_ids, "schema_count": len(schema_ids),
                "schema_link_status": link_status,
                "schema_link_job_id": link_job_id}

    def _record_run(self, payload, status, candidates, written, merged,
                    rejected, *, turn_hash_value: str | None = None) -> None:
        th = turn_hash_value or str(payload.get("turn_hash") or "")
        now = self._core._clock()
        rid = "G-" + hashlib.sha256(
            f"{th}:{payload.get('extractor')}:{now}".encode("utf-8")).hexdigest()[:12]
        self._core._store._conn.execute(
            """INSERT OR IGNORE INTO ingest_runs
               (id,turn_hash,extractor,model_id,prompt_version,status,candidates,
                written,merged,rejected,detail,created_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (rid, th, str(payload.get("extractor") or ""),
             str(payload.get("model_id") or ""),
             str(payload.get("prompt_version") or ""), status,
             int(candidates), int(written), int(merged), len(rejected),
             json.dumps(rejected, ensure_ascii=False), now))
        self._core._store._commit()


def run_extract_job(core, payload: dict) -> dict:
    return Ingestor(core).run_payload(payload)
