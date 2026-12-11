"""Host-side schema adapters for OpenAI-compatible endpoints.

The memory core never imports this module. The host constructs an adapter and
calls ``bind_intelligence(schema_linker=...)``; every proposal is validated by
the core before it becomes a schema unit or link.
"""
from __future__ import annotations

import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Mapping, Sequence
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from ouroboros_mem.intelligence.contracts import (
    IngestTurn,
    MemoryCandidate,
    Proposition,
    SchemaLinkCandidate,
    SchemaUnitView,
)


class SchemaAdapterError(RuntimeError):
    """Host-side schema call failed; core treats it as a skipped proposal."""


def _strip_fence(text: str) -> str:
    value = str(text or "").strip()
    if value.startswith("```"):
        value = value.split("\n", 1)[-1]
    if value.endswith("```"):
        value = value.rsplit("```", 1)[0]
    return value.strip()


def _count(adapter, key: str, n: int = 1) -> None:
    """Increment a host-adapter counter; no-op for adapters without stats."""
    stats = getattr(adapter, "_stats", None)
    if stats is None:
        return
    lock = getattr(adapter, "_stats_lock", None)
    if lock is None:
        stats[key] = stats.get(key, 0) + n
    else:
        with lock:
            stats[key] = stats.get(key, 0) + n


def _chat_json(adapter, messages: list[dict]):
    """Chat then parse; a malformed reply gets one repair turn per retry budget."""
    repair_attempts = 0
    while True:
        _count(adapter, "calls")
        raw = adapter._chat(messages)
        try:
            return json.loads(_strip_fence(raw))
        except json.JSONDecodeError as exc:
            if repair_attempts >= adapter.max_retries:
                _count(adapter, "parse_failures")
                raise SchemaAdapterError(f"malformed JSON: {exc.msg}") from None
            repair_attempts += 1
            _count(adapter, "json_retries")
            messages = list(messages) + [
                {"role": "assistant", "content": raw},
                {"role": "user", "content": (
                    "Your previous reply was not valid JSON. Reply with ONLY "
                    "the required JSON object; no prose and no code fences.")},
            ]


class OpenAISchemaExtractor:
    """Chat-completions proposition extractor; no third-party dependency."""

    def __init__(self, *, base_url: str, model: str, api_key: str | None = None,
                 timeout: float = 45.0, max_retries: int = 2,
                 backoff: float = 0.25, prompt_version: str = "schema-v1",
                 concurrency: int = 1) -> None:
        base = str(base_url or "").strip().rstrip("/")
        if not base:
            raise ValueError("base_url is required")
        if not str(model or "").strip():
            raise ValueError("model is required")
        self.base_url = base
        self.model_id = str(model).strip()
        self.api_key = str(api_key) if api_key else None
        self.timeout = float(timeout)
        self.max_retries = max(0, int(max_retries))
        self.backoff = max(0.0, float(backoff))
        self.prompt_version = str(prompt_version or "schema-v1")
        self.concurrency = max(1, int(concurrency))
        self._endpoint = base if base.endswith("/chat/completions") else base + "/chat/completions"
        self.last_error = ""
        self._stats_lock = threading.Lock()
        self._stats = {"calls": 0, "json_retries": 0, "parse_failures": 0,
                       "errors": 0, "turns": 0, "batches": 0, "units": 0}

    def stats(self) -> dict:
        """Snapshot of host-call and extraction counters (thread-safe)."""
        with self._stats_lock:
            return dict(self._stats)

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "OpenAISchemaExtractor":
        values = dict(os.environ if env is None else env)
        return cls(
            base_url=values.get("OURO_SCHEMA_BASE_URL", "http://127.0.0.1:11434/v1"),
            model=values.get("OURO_SCHEMA_MODEL", ""),
            api_key=values.get("OURO_SCHEMA_API_KEY") or None,
            timeout=float(values.get("OURO_SCHEMA_TIMEOUT", "45")),
            max_retries=int(values.get("OURO_SCHEMA_MAX_RETRIES", "2")),
            prompt_version=values.get("OURO_SCHEMA_PROMPT_VERSION", "schema-v1"),
            concurrency=int(values.get("OURO_SCHEMA_CONCURRENCY", "1")),
        )

    def _chat(self, messages: list[dict]) -> str:
        payload = {"model": self.model_id, "messages": messages,
                   "temperature": 0.0}
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        req = Request(self._endpoint, data=body, headers=headers, method="POST")
        for attempt in range(self.max_retries + 1):
            try:
                with urlopen(req, timeout=self.timeout) as response:
                    raw = response.read().decode("utf-8")
                obj = json.loads(_strip_fence(raw))
                choices = obj.get("choices") if isinstance(obj, dict) else None
                if not isinstance(choices, list) or not choices:
                    raise SchemaAdapterError("chat response missing choices")
                message = choices[0].get("message") if isinstance(choices[0], dict) else None
                content = message.get("content") if isinstance(message, dict) else None
                if not isinstance(content, str):
                    raise SchemaAdapterError("chat response missing message.content")
                return content
            except HTTPError as exc:
                retryable = exc.code == 429 or 500 <= int(exc.code) < 600
                if retryable and attempt < self.max_retries:
                    self._sleep(attempt)
                    continue
                raise SchemaAdapterError(f"schema endpoint HTTP {exc.code}") from None
            except (URLError, TimeoutError, OSError) as exc:
                if attempt < self.max_retries:
                    self._sleep(attempt)
                    continue
                raise SchemaAdapterError(
                    f"schema endpoint unavailable: {type(exc).__name__}") from None
        raise SchemaAdapterError("schema endpoint failed after retries")  # pragma: no cover

    def _sleep(self, attempt: int) -> None:
        if self.backoff > 0:
            time.sleep(self.backoff * (2 ** attempt))

    def _candidates_from_rows(self, rows) -> list[MemoryCandidate]:
        if not isinstance(rows, list):
            self.last_error = "propositions-not-list"
            return []
        out = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            content = str(row.get("content") or "").strip()
            evidence = str(row.get("evidence") or "").strip()
            if not content or not evidence:
                self.last_error = "missing-content-or-evidence"
                continue
            try:
                confidence = float(row.get("confidence", 0.0))
            except (TypeError, ValueError):
                confidence = 0.0
            keywords = tuple(str(x) for x in (row.get("keywords") or []) if str(x).strip())
            tags = tuple(str(x) for x in (row.get("tags") or []) if str(x).strip())
            arguments = tuple(str(x) for x in (row.get("arguments") or []) if str(x).strip())
            span = row.get("source_span")
            source_span = None
            if isinstance(span, list) and len(span) == 2:
                try:
                    source_span = (int(span[0]), int(span[1]))
                except (TypeError, ValueError):
                    source_span = None
            predicate = row.get("predicate")
            out.append(MemoryCandidate(
                kind="semantic", content=content, evidence=evidence,
                confidence=confidence,
                proposition=Proposition(
                    content=content, keywords=keywords, tags=tags,
                    predicate=(str(predicate) if predicate is not None else None),
                    arguments=arguments, source_span=source_span)))
        return out

    def extract_many(self, turns: Sequence[IngestTurn],
                     *, batch_size: int = 10,
                     concurrency: int | None = None) -> dict[int, list[MemoryCandidate]]:
        """Batch extraction for benchmark runs; returns index -> candidates."""
        if not turns:
            return {}
        size = max(1, int(batch_size))
        workers = max(1, int(concurrency if concurrency is not None
                          else getattr(self, "concurrency", 1)))

        def one(start: int, batch: Sequence[IngestTurn]) -> dict[int, list[MemoryCandidate]]:
            rows = [{"id": start + i, "user": str(t.user_text or ""),
                     "assistant": str(t.assistant_text or "")}
                    for i, t in enumerate(batch)]
            messages = [
                {"role": "system", "content": (
                    "Extract fact-level propositions from each turn. Return JSON only: "
                    '{"turns":[{"id":int,"propositions":[{"content":str,'
                    '"evidence":str,"confidence":0-1,"keywords":[str],'
                    '"tags":[str],"predicate":str|null,"arguments":[str],'
                    '"source_span":[start,end]|null}]}]}. '
                    "Evidence must be a verbatim substring of that turn.")},
                {"role": "user", "content": json.dumps({"turns": rows}, ensure_ascii=False)},
            ]
            batch_out: dict[int, list[MemoryCandidate]] = {}
            try:
                obj = _chat_json(self, messages)
                groups = (obj.get("turns") if isinstance(obj, dict) else obj)
            except Exception as exc:  # noqa: BLE001
                _count(self, "errors")
                self.last_error = f"{type(exc).__name__}: {exc}"
                return batch_out
            if not isinstance(groups, list):
                self.last_error = "turns-not-list"
                return batch_out
            _count(self, "batches")
            _count(self, "turns", len(batch))
            for group in groups:
                if not isinstance(group, dict):
                    continue
                try:
                    idx = int(group.get("id"))
                except (TypeError, ValueError):
                    continue
                if start <= idx < start + len(batch):
                    rows = group.get("propositions") or []
                    batch_out[idx] = self._candidates_from_rows(rows)
            for candidates in batch_out.values():
                _count(self, "units", len(candidates))
            return batch_out

        out: dict[int, list[MemoryCandidate]] = {}
        batches = [(start, turns[start:start + size])
                   for start in range(0, len(turns), size)]
        if workers <= 1 or len(batches) <= 1:
            for start, batch in batches:
                out.update(one(start, batch))
            return out
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(one, start, batch) for start, batch in batches]
            for future in futures:
                try:
                    out.update(future.result())
                except Exception as exc:  # noqa: BLE001
                    self.last_error = f"{type(exc).__name__}: {exc}"
        return out

    def extract(self, turn: IngestTurn) -> list[MemoryCandidate]:
        prompt = (
            "Extract fact-level propositions from the dialogue. Return JSON only: "
            '{"propositions":[{"content":str,"evidence":str,"confidence":0-1,'
            '"keywords":[str],"tags":[str],"predicate":str|null,'
            '"arguments":[str],"source_span":[start,end]|null}]}. '
            "content must be a normalized fact; evidence must be a verbatim substring "
            "of the dialogue; keep keywords as noun phrases/time expressions."
        )
        messages = [{"role": "system", "content": prompt},
                    {"role": "user", "content": f"timestamp={turn.ts}\n"
                                                f"user: {turn.user_text}\n"
                                                f"assistant: {turn.assistant_text}"}]
        try:
            obj = _chat_json(self, messages)
            rows = (obj.get("propositions") if isinstance(obj, dict) else obj)
        except Exception as exc:  # noqa: BLE001 — malformed host output is a skip
            _count(self, "errors")
            self.last_error = f"{type(exc).__name__}: {exc}"
            return []
        out = self._candidates_from_rows(rows)
        _count(self, "turns")
        _count(self, "units", len(out))
        return out



class OpenAISchemaLinker:
    """Batched link verifier; returns only candidate IDs supplied by the core."""

    def __init__(self, *, base_url: str, model: str, api_key: str | None = None,
                 timeout: float = 45.0, max_retries: int = 2,
                 backoff: float = 0.25, prompt_version: str = "link-v1") -> None:
        base = str(base_url or "").strip().rstrip("/")
        if not base:
            raise ValueError("base_url is required")
        if not str(model or "").strip():
            raise ValueError("model is required")
        self.base_url = base
        self.model_id = str(model).strip()
        self.api_key = str(api_key) if api_key else None
        self.timeout = float(timeout)
        self.max_retries = max(0, int(max_retries))
        self.backoff = max(0.0, float(backoff))
        self.prompt_version = str(prompt_version or "link-v1")
        self._endpoint = base if base.endswith("/chat/completions") else base + "/chat/completions"
        self.last_error = ""
        self._stats_lock = threading.Lock()
        self._stats = {"calls": 0, "json_retries": 0, "parse_failures": 0,
                       "errors": 0, "links": 0}

    def stats(self) -> dict:
        """Snapshot of host-call and link counters (thread-safe)."""
        with self._stats_lock:
            return dict(self._stats)

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "OpenAISchemaLinker":
        values = dict(os.environ if env is None else env)
        return cls(
            base_url=values.get("OURO_SCHEMA_BASE_URL", "http://127.0.0.1:11434/v1"),
            model=values.get("OURO_SCHEMA_MODEL", ""),
            api_key=values.get("OURO_SCHEMA_API_KEY") or None,
            timeout=float(values.get("OURO_SCHEMA_TIMEOUT", "45")),
            max_retries=int(values.get("OURO_SCHEMA_MAX_RETRIES", "2")),
            prompt_version=values.get("OURO_SCHEMA_LINK_PROMPT_VERSION", "link-v1"),
        )

    def _chat(self, messages: list[dict]) -> str:
        payload = {"model": self.model_id, "messages": messages,
                   "temperature": 0.0}
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        req = Request(self._endpoint, data=body, headers=headers, method="POST")
        for attempt in range(self.max_retries + 1):
            try:
                with urlopen(req, timeout=self.timeout) as response:
                    raw = response.read().decode("utf-8")
                obj = json.loads(_strip_fence(raw))
                choices = obj.get("choices") if isinstance(obj, dict) else None
                if not isinstance(choices, list) or not choices:
                    raise SchemaAdapterError("chat response missing choices")
                message = choices[0].get("message") if isinstance(choices[0], dict) else None
                content = message.get("content") if isinstance(message, dict) else None
                if not isinstance(content, str):
                    raise SchemaAdapterError("chat response missing message.content")
                return content
            except HTTPError as exc:
                retryable = exc.code == 429 or 500 <= int(exc.code) < 600
                if retryable and attempt < self.max_retries:
                    self._sleep(attempt)
                    continue
                raise SchemaAdapterError(f"schema endpoint HTTP {exc.code}") from None
            except (URLError, TimeoutError, OSError) as exc:
                if attempt < self.max_retries:
                    self._sleep(attempt)
                    continue
                raise SchemaAdapterError(
                    f"schema endpoint unavailable: {type(exc).__name__}") from None
        raise SchemaAdapterError("schema endpoint failed after retries")  # pragma: no cover

    def _sleep(self, attempt: int) -> None:
        if self.backoff > 0:
            time.sleep(self.backoff * (2 ** attempt))

    def link(self, units: Sequence[SchemaUnitView],
             candidates: Sequence[SchemaUnitView]) -> list[SchemaLinkCandidate]:
        allowed = {c.item_id for c in candidates}
        payload = {"units": [{"id": u.item_id, "content": u.content,
                               "keywords": list(u.keywords)} for u in units],
                   "candidates": [{"id": c.item_id, "content": c.content,
                                   "keywords": list(c.keywords)} for c in candidates]}
        messages = [
            {"role": "system", "content": (
                "Verify fact links. Return JSON only: "
                '{"links":[{"from_id":str,"to_id":str,"relation":'
                '"schema_link|supports|contradicts|updates|elaborates",'
                '"confidence":0-1,"reason":str}]}')},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ]
        try:
            obj = _chat_json(self, messages)
            rows = (obj.get("links") if isinstance(obj, dict) else obj)
        except Exception as exc:  # noqa: BLE001
            _count(self, "errors")
            self.last_error = f"{type(exc).__name__}: {exc}"
            return []
        if not isinstance(rows, list):
            self.last_error = "links-not-list"
            return []
        out = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            to_id = str(row.get("to_id") or "")
            if to_id not in allowed:
                continue
            out.append(SchemaLinkCandidate(
                from_id=str(row.get("from_id") or ""), to_id=to_id,
                relation=str(row.get("relation") or "schema_link"),
                confidence=float(row.get("confidence", 0.0) or 0.0),
                reason=str(row.get("reason") or "")))
        _count(self, "links", len(out))
        return out
