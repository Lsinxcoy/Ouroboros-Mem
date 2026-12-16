"""Minimal host lifecycle adapter for MemoryCore (P1-3).

The mother-node's strongest operational lesson was that a memory core is only
used when it is wired into the host's turn lifecycle. This adapter does not
belong to the storage core: it is a thin, dependency-free convenience layer
that a host can call at prefetch / turn end / session end.
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

NO_RETRIEVE_PATTERNS = ("你好", "谢谢", "在吗", "收到", "ok", "继续")
RETRIEVE_PATTERNS = ("之前", "上次", "记得", "历史", "偏好", "我说过", "recall")


def should_retrieve(query: str, *, history_tokens: int = 0) -> tuple[bool, str]:
    """Deterministic pre-retrieval decision; no LLM and no network."""
    q = str(query or "").strip()
    if not q:
        return False, "empty"
    low = q.lower()
    if any(p in q or p in low for p in RETRIEVE_PATTERNS):
        return True, "history-pattern"
    if len(q) < 12 and any(p in q or p in low for p in NO_RETRIEVE_PATTERNS):
        return False, "greeting"
    return True, "default"


class MemoryProvider:
    def __init__(self, core, *, k: int = 5, session_id: str | None = None,
                 source_type: str = "interaction", trust: float = 0.9,
                 attribute: bool = True, extractor=None,
                 use_hybrid_v2: bool = False) -> None:
        self.core = core
        self.k = int(k)
        self.session_id = session_id
        self.source_type = str(source_type)
        self.trust = float(trust)
        # E0-2: prefetch content is injected into the host context, so the
        # delivered ids count as used. Actual usefulness is still recorded via
        # core.record_utility(query_id=...).
        self.attribute = bool(attribute)
        # E3: optional host-injected extraction / hybrid retrieval.
        self.extractor = extractor
        self.use_hybrid_v2 = bool(use_hybrid_v2)

    def _source(self, override: dict | None = None) -> dict:
        base = {"type": self.source_type, "trust": self.trust,
                "session": self.session_id,
                "tool": "memory_provider"}
        if override:
            base.update(override)
        return base

    def prefetch(self, query: str, k: int | None = None, **kwargs) -> list[dict]:
        """Return context candidates for the next turn. Empty query => [].

        E0-2: query without touching candidates, then attribute exactly the
        delivered ids. One prefetch = one recall event.
        """
        q = str(query or "").strip()
        if not q:
            return []
        if bool(self.core._slot("prefetch_decision", False)):
            ok, reason = should_retrieve(q)
            if not ok:
                self.core.record_skip(q, reason)
                return []
        kwargs.pop("return_meta", None)
        kwargs.pop("track", None)
        kwargs.setdefault("safe", True)
        kwargs.setdefault("review_budget", 0)
        if self.use_hybrid_v2 and getattr(self.core, "_embedder", None) is not None:
            res = self.core.query_hybrid_v2(q, k=int(k or self.k),
                                            return_meta=True, **kwargs)
        else:
            res = self.core.query(q, k=int(k or self.k), track=False,
                                  return_meta=True, **kwargs)
        hits = res["hits"]
        if self.attribute:
            _rid = res.get("recall_id") or res.get("query_id")
            _ids = [h["item"]["id"] for h in hits]
            self.core.attribute_recall(_rid, _ids)
            # W4 (spec §11): 暂存本轮投递，回合正常结束时由 sync_turn 回填效用。
            self._pending_utility = (_rid, list(_ids))
        return hits

    def sync_turn(self, user_text: str | None = None,
                  assistant_text: str | None = None, *,
                  source: dict | None = None) -> dict:
        """Persist the visible parts of one turn; core dedupe handles repeats."""
        # W4 (spec §11): 回合结束=上一轮投递已注入且未异常，回填效用（fail-open）。
        _pend = getattr(self, "_pending_utility", None)
        if _pend:
            try:
                _rid, _ids = _pend
                if _rid and _ids:
                    self.core.record_utility(list(_ids), helpful=True,
                                             query_id=str(_rid))
            except Exception as _ex:  # noqa: BLE001 — 回填是测量，不阻断回合
                logger.debug("utility backfill failed (%s): %r", _pend[0] if _pend else None, _ex)
            self._pending_utility = None
        if self.extractor is not None:
            return self.core.ingest_turn(
                user_text, assistant_text, extractor=self.extractor,
                source=self._source(source), session_id=self.session_id,
                inline=False)
        src = self._source(source)
        written, merged = [], []
        for text in (user_text, assistant_text):
            text = str(text or "").strip()
            if not text:
                continue
            res = self.core.write("episodic", text, src)
            (merged if res.get("status") == "merged" else written).append(res.get("id"))
        return {"written": written, "merged": merged,
                "count": len(written) + len(merged)}

    def maintenance(self, *, budget_ms: int = 50, max_jobs: int = 8) -> dict:
        """Host-driven job pump. Disabled unless `jobs_enabled` is true."""
        if not bool(self.core._slot("jobs_enabled", False)):
            return {"skipped": True, "reason": "jobs-disabled"}
        return self.core.jobs_pump(budget_ms=budget_ms, max_jobs=max_jobs)

    def on_session_end(self, *, consolidate: bool = True,
                       episode_id: str | None = None) -> dict:
        """Run end-of-session consolidation; a failure is logged, not raised."""
        if not consolidate:
            return {"ok": True, "consolidate": None}
        try:
            res = self.core.consolidate(episode_id or self.session_id or "default")
            return {"ok": True, "consolidate": res}
        except Exception as ex:
            try:
                self.core.record_effect("provider.session_end", None,
                                        execution_mode="lifecycle",
                                        effect_status="exception",
                                        detail={"error": f"{type(ex).__name__}: {ex}"})
            except Exception as _ex:
                logger.debug("session_end effect record failed: %r", _ex)
            return {"ok": False, "error": f"{type(ex).__name__}: {ex}"}
