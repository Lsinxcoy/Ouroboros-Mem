"""Host-side schema adapters for OpenAI-compatible endpoints.

The memory core never imports this module. The host constructs an adapter and
calls ``bind_intelligence(schema_linker=...)``; every proposal is validated by
the core before it becomes a schema unit or link.
"""
from __future__ import annotations

import json
import os
import time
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


class OpenAISchemaExtractor:
    """Chat-completions proposition extractor; no third-party dependency."""

    def __init__(self, *, base_url: str, model: str, api_key: str | None = None,
                 timeout: float = 45.0, max_retries: int = 2,
                 backoff: float = 0.25, prompt_version: str = "schema-v1") -> None:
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
        self._endpoint = base if base.endswith("/chat/completions") else base + "/chat/completions"
        self.last_error = ""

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
                     *, batch_size: int = 10) -> dict[int, list[MemoryCandidate]]:
        """Batch extraction for benchmark runs; returns index -> candidates."""
        if not turns:
            return {}
        size = max(1, int(batch_size))
        out: dict[int, list[MemoryCandidate]] = {}
        for start in range(0, len(turns), size):
            batch = turns[start:start + size]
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
            try:
                raw = self._chat(messages)
                obj = json.loads(_strip_fence(raw))
                groups = (obj.get("turns") if isinstance(obj, dict) else obj)
            except Exception as exc:  # noqa: BLE001
                self.last_error = f"{type(exc).__name__}: {exc}"
                continue
            if not isinstance(groups, list):
                self.last_error = "turns-not-list"
                continue
            for group in groups:
                if not isinstance(group, dict):
                    continue
                try:
                    idx = int(group.get("id"))
                except (TypeError, ValueError):
                    continue
                if start <= idx < start + len(batch):
                    out[idx] = self._candidates_from_rows(group.get("propositions") or [])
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
            raw = self._chat(messages)
            obj = json.loads(_strip_fence(raw))
            rows = (obj.get("propositions") if isinstance(obj, dict) else obj)
        except Exception as exc:  # noqa: BLE001 — malformed host output is a skip
            self.last_error = f"{type(exc).__name__}: {exc}"
            return []
        return self._candidates_from_rows(rows)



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
            raw = self._chat(messages)
            obj = json.loads(_strip_fence(raw))
            rows = (obj.get("links") if isinstance(obj, dict) else obj)
        except Exception as exc:  # noqa: BLE001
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
        return out
