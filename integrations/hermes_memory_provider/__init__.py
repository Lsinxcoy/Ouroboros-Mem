"""Hermes memory provider for Ouroboros Mem.

This module is intentionally import-light: the provider object is created by
``register(ctx)`` and binds its own ``MemoryCore`` during ``initialize()``.
"""
from __future__ import annotations

import importlib.util
import hashlib
import json
import logging
import os
import time
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger(__name__)


def _as_bool(value, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        text = value.strip().lower()
        if text in {"1", "true", "yes", "on"}:
            return True
        if text in {"0", "false", "no", "off", ""}:
            return False
    return bool(default)


def _load_plugin_config(hermes_home=None) -> dict:
    """Read ``memory.ouroboros`` from the Hermes config; env can override it."""
    previous = os.environ.get("HERMES_HOME")
    if hermes_home is not None:
        os.environ["HERMES_HOME"] = str(hermes_home)
    try:
        from hermes_cli.config import load_config
        memory = load_config().get("memory", {})
        block = memory.get("ouroboros", {}) if isinstance(memory, dict) else {}
        return dict(block) if isinstance(block, dict) else {}
    except Exception:
        return {}
    finally:
        if hermes_home is not None:
            if previous is None:
                os.environ.pop("HERMES_HOME", None)
            else:
                os.environ["HERMES_HOME"] = previous


def _cfg(config: dict, key: str, env_key: str, default=None):
    value = os.environ.get(env_key)
    if value is not None and str(value).strip() != "":
        return value
    return config.get(key, default)


class OuroborosMemoryProvider:
    """Hermes MemoryProvider implementation for Ouroboros Mem."""

    @staticmethod
    def _is_junk_turn(text: str) -> bool:
        """S1 三过滤①：空/纯标点/过短 → 垃圾回合（不入库）。"""
        t = str(text or "").strip()
        if not t:
            return True
        # 去标点空白后无字母数字 → 纯符号回合
        if not any(ch.isalnum() for ch in t):
            return True
        return len(t) < 2

    @staticmethod
    def _turn_helpful(user_content: str, assistant_content: str, messages) -> bool:
        """回合质量信号（P0-3，2026-12-16）：框架 sync_turn 签名不传结局，
        故用启发式判本轮投递是否算 helpful——空回复/无工具痕迹的超短回复
        判 False，其余 True。判 False 只影响 effect 计分（侧车 helpful 率
        不再恒 1.0），不影响回合写入本身。"""
        resp = str(assistant_content or "")
        if not resp.strip():
            return False
        if len(resp.strip()) < 20:
            # 有工具调用痕迹的短回复仍算正常交付
            if messages:
                try:
                    if any(isinstance(m, dict) and m.get("role") == "tool"
                           for m in messages):
                        return True
                except Exception:
                    pass
            return False
        return True

    @staticmethod
    def _is_short_receipt(text: str) -> bool:
        """S1 三过滤③：短回执形态（工具回执/状态行）且无完整自然句。

        以 `[`/`{`/`EXIT=`/`ok ` 等开头且长度短、无 ≥1 句完整自然句时判回执。
        这是经典形态过滤（Mnemosyne：经典护栏挡不住语义危害，语义层靠效用闭环）。
        """
        t = str(text or "").strip()
        if not t:
            return False
        stripped = t.lstrip()
        head = stripped[:6].lower()
        receipt_head = (stripped.startswith(("[", "{"))
                        or head.startswith("exit=")
                        or head.startswith("ok ")
                        or head.startswith("ok:"))
        if not receipt_head:
            return False
        if len(t) > 120:
            return False
        # 完整自然句：以句末标点结尾且中间有 ≥1 个停用词级功能词
        funcs = (" the ", " and ", " was ", " is ", " were ", " to ", " on ")
        low = " " + t.lower() + " "
        has_sentence = any(f in low for f in funcs) and t[-1:] in ".!?"
        return not has_sentence

    @property
    def name(self) -> str:
        return "ouroboros-mem"

    def is_available(self) -> bool:
        if importlib.util.find_spec("ouroboros_mem") is not None:
            return True
        return importlib.util.find_spec("ouroboros_mem_rust") is not None

    def initialize(self, session_id: str, **kwargs) -> None:
        _pre_home = Path(
            kwargs.get("hermes_home")
            or os.environ.get("HERMES_HOME")
            or "~/.hermes"
        ).expanduser()
        _pre_cfg = _load_plugin_config(_pre_home)
        _engine = str(os.environ.get("OURO_MEM_ENGINE") or _cfg(_pre_cfg, "engine", "OURO_MEM_ENGINE", "python") or "python").strip().lower()
        self._engine = _engine
        _RustCore = None
        if _engine == "rust":
            try:
                import sys as _sys
                from pathlib import Path as _P
                _here = str(_P(__file__).resolve().parent)
                _sub = str(_P(__file__).resolve().parent / "rust_engine")
                for _cand in (_sub, _here):
                    if _cand not in _sys.path:
                        _sys.path.insert(0, _cand)
                from ouroboros_mem_rust import MemoryCore as _RustCore
            except Exception as _ex:
                logger.debug("ouroboros rust bridge unavailable, fallback python: %s", _ex)
                _RustCore = None
                self._engine = "python"
        if _RustCore is not None:
            MemoryCore = _RustCore
        else:
            from ouroboros_mem import MemoryCore

        self._session_id = session_id
        self._home = Path(
            kwargs.get("hermes_home")
            or os.environ.get("HERMES_HOME")
            or "~/.hermes"
        ).expanduser()
        config = _load_plugin_config(self._home)
        self._use_hybrid_v2 = _as_bool(
            _cfg(config, "use_hybrid_v2", "OURO_MEM_USE_HYBRID_V2", False))
        try:
            self._hybrid_sample_rate = float(
                _cfg(config, "hybrid_sample_rate",
                     "OURO_MEM_HYBRID_SAMPLE_RATE", 1.0) or 1.0)
        except (TypeError, ValueError):
            self._hybrid_sample_rate = 1.0
        self._hybrid_sample_rate = max(0.0, min(1.0, self._hybrid_sample_rate))
        db_override = os.environ.get("OURO_MEM_DB", "").strip()
        self._db_path = (
            Path(db_override).expanduser()
            if db_override
            else self._home / "memories" / "ouroboros_mem.db"
        )
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._embedder = (self._build_embedder(config)
                          if self._use_hybrid_v2 else None)
        # S1/S2 槽位（生产 config key：memory.ouroboros.*）。只传显式开启的，
        # 未配置时 core 走默认关（旧行为逐字不变）。
        # F8 recall_auto_context 同样只透传显式真值（开 config 不传参=没开的历史坑）。
        self._slot_config = {}
        for _key in ("write_admission_enabled", "utility_in_ranking",
                     "recall_auto_context", "reflect_plan_loop",
                     "reflect_network_enabled", "plan_enabled",
                     "plan_execute_enabled", "ws_touch_on_turn",
                     "annotate_fields", "causal_edge_gen",
                     "trajectory_distill", "store_thread_local",
                     "parallel_fetch_enabled"):
            if _as_bool(_cfg(config, _key, "", False)):
                self._slot_config[_key] = True
        if getattr(self, "_engine", "python") == "rust":
            _ec = None
            if self._use_hybrid_v2 and self._embedder is not None:
                _ec = {
                    "model": str(getattr(self._embedder.spec, "model_id", "") or ""),
                    "base_url": str(getattr(self._embedder, "base_url", "") or "http://127.0.0.1:11434/v1"),
                    "dim": int(getattr(self._embedder.spec, "dim", 384) or 384),
                }
            self._core = MemoryCore(
                str(self._db_path),
                config={"intelligence_enabled": bool(self._use_hybrid_v2),
                        **self._slot_config},
                embedder_config=_ec,
            )
        else:
            self._core = MemoryCore(
                str(self._db_path), embedder=self._embedder,
                config={"intelligence_enabled": bool(self._use_hybrid_v2),
                        **self._slot_config},
            )
        self._primary = str(kwargs.get("agent_context") or "primary") == "primary"
        self._user_char_limit = int(
            os.environ.get("OURO_MEM_USER_CHAR_LIMIT", "1375")
        )
        self._last_recall_count = None
        metrics_override = os.environ.get("OURO_MEM_METRICS", "").strip()
        self._metrics_path = (
            Path(metrics_override).expanduser()
            if metrics_override
            else self._home / "memories" / "ouroboros_mem_metrics.jsonl"
        )
        try:
            self._metrics_path.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            self._metrics_path = None
        if self._use_hybrid_v2 and self._embedder is not None:
            self._index_ids(None)

    def _build_embedder(self, config: dict):
        """Build the optional host-side adapter; failures are fail-open."""
        model = str(_cfg(config, "embed_model", "OURO_MEM_EMBED_MODEL", "") or "").strip()
        if not model:
            logger.debug("ouroboros hybrid requested but embed_model is empty")
            return None
        try:
            try:
                from .openai_embedder import OpenAIEmbedder
            except ImportError:
                # The plugin is loaded without a package context in production
                # (relative import fails) and `integrations` is not on sys.path,
                # so load the sibling module by its file path instead.
                _sibling = Path(__file__).resolve().parent / "openai_embedder.py"
                _spec = importlib.util.spec_from_file_location(
                    "_ouroboros_openai_embedder", _sibling
                )
                _mod = importlib.util.module_from_spec(_spec)
                _spec.loader.exec_module(_mod)
                OpenAIEmbedder = _mod.OpenAIEmbedder
            return OpenAIEmbedder(
                base_url=str(_cfg(config, "embed_base_url",
                                  "OURO_MEM_EMBED_BASE_URL",
                                  "http://127.0.0.1:11434/v1")),
                model=model,
                dim=int(_cfg(config, "embed_dim", "OURO_MEM_EMBED_DIM", 384) or 384),
                api_key=str(_cfg(config, "embed_api_key",
                                 "OURO_MEM_EMBED_API_KEY", "") or "") or None,
                timeout=float(_cfg(config, "embed_timeout",
                                   "OURO_MEM_EMBED_TIMEOUT", 30) or 30),
                batch_size=int(_cfg(config, "embed_batch_size",
                                    "OURO_MEM_EMBED_BATCH_SIZE", 32) or 32),
            )
        except Exception as exc:  # noqa: BLE001 — optional adapter must not break init
            logger.debug("ouroboros embedder unavailable: %s", exc)
            return None

    def _index_ids(self, item_ids=None) -> None:
        """Index new/changed items when hybrid is enabled; never raise."""
        embedder = getattr(self, "_embedder", None)
        core = getattr(self, "_core", None)
        if not getattr(self, "_use_hybrid_v2", False) or embedder is None or core is None:
            return
        try:
            result = core.index_items(
                item_ids=item_ids,
                model_id=embedder.spec.model_id,
            )
            if result.get("error"):
                logger.debug("ouroboros index failed: %s", result["error"])
            self._record("index", status="ok" if not result.get("error") else "error",
                         indexed=int(result.get("indexed") or 0),
                         error_type=("" if not result.get("error")
                                     else "IndexError"))
        except Exception as exc:  # noqa: BLE001 — indexing is best-effort
            logger.debug("ouroboros index exception: %s", exc)


    def _fingerprint(self, value) -> str:
        raw = str(value or "").encode("utf-8", "replace")
        return hashlib.sha256(raw).hexdigest()[:16]

    def _record(self, event: str, **fields) -> None:
        """Append one content-free observability event; never break the provider."""
        path = getattr(self, "_metrics_path", None)
        if path is None:
            return
        payload = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "event": event,
            "session": self._fingerprint(getattr(self, "_session_id", "")),
        }
        payload.update(fields)
        try:
            with path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n")
        except OSError as exc:
            logger.debug("ouroboros metrics write failed: %s", exc)

    def system_prompt_block(self) -> str:
        header = "Ouroboros Mem 已激活；记忆由本机 Ouroboros 记忆库统一治理。"
        core = getattr(self, "_core", None)
        if core is None:
            return header
        rows = core.list_items(scope="user")
        if not rows:
            return header
        lines = ["", "## USER PROFILE（Ouroboros）"]
        used = 0
        for row in rows:
            text = str(row.get("content") or "").strip()
            if not text:
                continue
            if used + len(text) > self._user_char_limit:
                break
            lines.append(f"- {text}")
            used += len(text)
        return "\n".join(lines) if len(lines) > 2 else header

    def get_tool_schemas(self):
        return [
            {
                "name": "ouro_memory_recall",
                "description": "Recall memories from the local Ouroboros memory base.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "q": {"type": "string", "description": "query text"},
                        "k": {"type": "integer", "minimum": 1, "maximum": 50},
                        "scope": {"type": "string", "description": "optional memory scope"},
                    },
                    "required": ["q"],
                },
            },
            {
                "name": "ouro_memory_write",
                "description": "Write one memory to the local Ouroboros memory base.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "content": {"type": "string"},
                        "kind": {"type": "string"},
                        "memory_type": {"type": "string"},
                        "scope": {"type": "string"},
                        "importance": {"type": "number", "minimum": 0, "maximum": 1},
                    },
                    "required": ["content"],
                },
            },
            {
                "name": "ouro_memory_forget",
                "description": "Invalidate one memory by id (soft delete).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "memory_id": {"type": "string"},
                    },
                    "required": ["memory_id"],
                },
            },
            {
                "name": "ouro_memory_stats",
                "description": "Show Ouroboros memory-base statistics.",
                "parameters": {"type": "object", "properties": {}},
            },
        ]

    def handle_tool_call(self, tool_name: str, args, **kwargs) -> str:
        core = getattr(self, "_core", None)
        if core is None:
            return json.dumps({"error": "provider is not initialized"}, ensure_ascii=False)
        args = dict(args or {})
        try:
            if tool_name == "ouro_memory_recall":
                # F8: 开槽时透传调用方给的 goal/session/working_state 并允许 mode=None 自动路由；
                # 关槽保持 mode 默认 by_query 逐字现行（args 不含 mode 时）。
                _kw: dict = {"scope": args.get("scope")}
                if getattr(self, "_slot_config", {}).get("recall_auto_context"):
                    for _k in ("goal", "session", "working_state"):
                        if args.get(_k):
                            _kw[_k] = args.get(_k)
                    _mode = args.get("mode")  # None 时走 core 自动路由
                    result = core.recall(
                        str(args.get("q") or ""),
                        k=int(args.get("k") or 5),
                        mode=_mode, **_kw)
                else:
                    result = core.recall(
                        str(args.get("q") or ""),
                        k=int(args.get("k") or 5),
                        mode=str(args.get("mode") or "by_query"),
                        scope=args.get("scope"),
                    )
                return json.dumps(
                    {"hits": result.hits, "meta": result.meta},
                    ensure_ascii=False, default=str,
                )
            if tool_name == "ouro_memory_write":
                source = {
                    "type": "tool",
                    "trust": 0.9,
                    "tool": "ouro_memory_write",
                    "session": self._session_id,
                }
                result = core.write(
                    str(args.get("kind") or "semantic"),
                    str(args.get("content") or ""),
                    source=source,
                    importance=args.get("importance"),
                    scope=args.get("scope"),
                    memory_type=args.get("memory_type"),
                )
                if result.get("id"):
                    self._index_ids([result["id"]])
                return json.dumps(result, ensure_ascii=False, default=str)
            if tool_name == "ouro_memory_forget":
                memory_id = str(args.get("memory_id") or "")
                if not memory_id:
                    return json.dumps({"error": "memory_id is required"}, ensure_ascii=False)
                result = core.invalidate(
                    memory_id, reason="ouro_memory_forget",
                    by="hermes", cascade=False,
                )
                return json.dumps(
                    {"invalidated": result.get("invalidated", [])},
                    ensure_ascii=False, default=str,
                )
            if tool_name == "ouro_memory_stats":
                return json.dumps(core.stats(), ensure_ascii=False, default=str)
        except Exception as exc:  # noqa: BLE001 — tool callers get JSON errors
            return json.dumps(
                {"error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False
            )
        return json.dumps({"error": f"unknown tool: {tool_name}"}, ensure_ascii=False)

    def _should_hybrid(self, query: str) -> bool:
        if not (getattr(self, "_use_hybrid_v2", False)
                and getattr(self, "_embedder", None) is not None):
            return False
        rate = float(getattr(self, "_hybrid_sample_rate", 1.0))
        if rate >= 1.0:
            return True
        if rate <= 0.0:
            return False
        # Deterministic sampling: the same query goes to the same arm for the
        # life of the process (hash() is salted, sha256 is not).
        bucket = int(self._fingerprint(query), 16) % 10000
        return bucket < int(rate * 10000)

    def prefetch(self, query: str, *, session_id: str = "") -> str:
        core = getattr(self, "_core", None)
        q = str(query or "").strip()
        started = time.perf_counter()
        if core is None:
            self._last_recall_count = None
            self._record(
                "prefetch", status="skipped", reason="no_core",
                hits=0, injected_chars=0,
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
            )
            return ""
        if not q:
            # G3: 纯空/空白查询走 global 视图位（会话开场视图，显式分支）；
            # 非空查询路径逐字不变。global 无命中/异常时 fail-open 返回空串。
            try:
                _vres = core.recall("", k=5, mode="global")
                _vh = list(getattr(_vres, "hits", []) or [])
                _lines = []
                for _h in _vh:
                    _it = _h.get("item") or {}
                    _c = str(_it.get("content") or "").strip().replace("\n", " ")[:500]
                    if _c:
                        _lines.append(f"[{_it.get('id')}|{_h.get('score')}] {_c}")
                if _lines:
                    self._record(
                        "prefetch", status="hit", mode="global",
                        hits=len(_vh), injected_chars=len("\n".join(_lines)),
                        latency_ms=round((time.perf_counter() - started) * 1000, 2),
                    )
                    return "\n".join(_lines)
            except Exception:
                pass
            self._record(
                "prefetch", status="skipped", reason="empty_query",
                hits=0, injected_chars=0,
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
            )
            return ""
        try:
            from agent.memory_provider import is_trivial_prompt
            if is_trivial_prompt(q):
                self._last_recall_count = None
                self._record(
                    "prefetch", status="skipped", reason="trivial_prompt",
                    hits=0, injected_chars=0,
                    latency_ms=round((time.perf_counter() - started) * 1000, 2),
                )
                return ""
        except Exception:
            pass
        # D6.2：prefetch 短缓存（TTL 30s；item 计数漂移即失效；命中不重发 attribute_recall）。
        _qkey = self._fingerprint(q)
        _sess = str(session_id or getattr(self, "_session_id", "") or "")
        _cache = getattr(self, "_prefetch_cache", None)
        if _cache is None:
            from collections import OrderedDict
            _cache = OrderedDict()
            self._prefetch_cache = _cache
        try:
            _pmode = "hybrid_v2" if self._should_hybrid(q) else "lexical"
        except Exception:  # noqa: BLE001 — cache must never break prefetch
            _pmode = None
        _ent = _cache.get(_qkey) if _pmode is not None else None
        if _ent is not None:
            if (time.monotonic() - float(_ent.get("ts", 0.0)) > 30.0
                    or _ent.get("mode") != _pmode or _ent.get("session") != _sess):
                _cache.pop(_qkey, None)
                _ent = None
            else:
                try:
                    _cnt_now = core.stats().get("count")
                except Exception:  # noqa: BLE001
                    _cnt_now = None
                if _cnt_now is None:
                    _cache.pop(_qkey, None)
                    _ent = None
                elif _ent.get("count") is None:
                    _ent["count"] = _cnt_now
                elif _ent.get("count") != _cnt_now:
                    _cache.pop(_qkey, None)
                    _ent = None
        if _ent is not None:
            _cache.move_to_end(_qkey)
            self._last_recall_count = int(_ent.get("hits_n") or 0)
            self._record(
                "prefetch", status="hit" if _ent.get("hits_n") else "empty",
                mode=_ent.get("mode"), hits=_ent.get("hits_n") or 0,
                injected_chars=len(_ent.get("text") or ""),
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
                cache="hit", query_len=len(q), query_sha256=_qkey,
                top_id=_ent.get("top_id"), top_score=_ent.get("top_score"),
            )
            return _ent.get("text") or ""
        recall_id = None
        mode = "lexical"
        _t_q = time.perf_counter()
        try:
            if self._should_hybrid(q):
                mode = "hybrid_v2"
                result = core.query_hybrid_v2(
                    q, k=5, safe=True, return_meta=True)
                hits = list(result.get("hits") or [])
                recall_id = result.get("recall_id")
            else:
                # F8: recall_auto_context 开槽时读当前 working_state 并走自动路由
                # （mode=None + goal/session/working_state 透传）；关槽逐字现行硬编码。
                _ctx_kw: dict = {}
                if getattr(self, "_slot_config", {}).get("recall_auto_context"):
                    _sess = str(session_id or getattr(self, "_session_id", "") or "")
                    _ws = None
                    try:
                        if getattr(self, "_engine", "python") == "rust":
                            _ws = core.get_working_state(_sess) if _sess else None
                        else:
                            from ouroboros_mem.working_state import get as _ws_get
                            _ws = _ws_get(core, _sess) if _sess else None
                    except Exception:
                        _ws = None
                    _ctx_kw = {"mode": None, "session": _sess}
                    if _ws:
                        _ctx_kw["working_state"] = _ws
                        if _ws.get("goal"):
                            _ctx_kw["goal"] = _ws["goal"]
                    result = core.recall(q, k=5, **_ctx_kw)
                else:
                    result = core.recall(q, k=5, mode="by_query")
                hits = list(result.hits or [])
                recall_id = (result.meta or {}).get("recall_id")
            _query_ms = round((time.perf_counter() - _t_q) * 1000, 2)
            if recall_id:
                _delivered = [h.get("item", {}).get("id") for h in hits
                              if isinstance(h, dict) and h.get("item")]
                core.attribute_recall(recall_id, _delivered)
                # W4 (spec §11): 暂存本轮投递，sync_turn 回合结束时回填效用。
                # (queue, 2026-12-15: 单槽会被同轮多次 prefetch 覆盖，前份永失回填)
                _q = getattr(self, "_pending_utility", None)
                if not isinstance(_q, list):
                    _q = []
                _q.append((str(recall_id), list(_delivered)))
                self._pending_utility = _q
        except Exception as exc:  # noqa: BLE001 — fail-open is the provider contract
            logger.debug("ouroboros prefetch failed: %s", exc)
            self._last_recall_count = None
            self._record(
                "prefetch", status="error", fail_open=True,
                mode=mode, error_type=type(exc).__name__, hits=0, injected_chars=0,
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
            )
            return ""
        self._last_recall_count = len(hits)
        lines = []
        for hit in hits:
            item = hit.get("item") or {}
            content = str(item.get("content") or "").strip()
            if not content:
                continue
            content = content.replace("\n", " ")[:500]
            lines.append(f"[{item.get('id')}|{hit.get('score')}] {content}")
        injected = "\n".join(lines)
        top = hits[0] if hits else {}
        self._record(
            "prefetch",
            status="hit" if hits else "empty",
            mode=mode,
            hits=len(hits),
            injected_chars=len(injected),
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
            query_len=len(q),
            query_sha256=_qkey,
            top_id=(top.get("item") or {}).get("id"),
            top_score=top.get("score"),
            query_ms=_query_ms,
        )
        if _pmode is not None:
            _cache[_qkey] = {
                "ts": time.monotonic(), "text": injected, "mode": _pmode,
                "session": _sess, "hits_n": len(hits), "count": None,
                "top_id": (top.get("item") or {}).get("id"),
                "top_score": top.get("score"),
            }
            _cache.move_to_end(_qkey)
            while len(_cache) > 64:
                _cache.popitem(last=False)
        return injected

    def recall_status(self):
        count = getattr(self, "_last_recall_count", None)
        if count is None:
            return None
        from agent.memory_provider import RecallStatus
        return RecallStatus(provider_label="Ouroboros Mem", count=int(count), glyph="🧠")

    def sync_turn(self, user_content: str, assistant_content: str, *,
                  session_id: str = "", messages=None, turn_author=None) -> None:
        core = getattr(self, "_core", None)
        started = time.perf_counter()
        if core is None or not getattr(self, "_primary", False):
            self._record(
                "sync_turn", status="skipped",
                reason="no_core" if core is None else "not_primary",
                written=0, failed=0, chars=0,
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
            )
            return
        session = str(session_id or self._session_id or "")
        _t_util = time.perf_counter()
        # W4 (spec §11): 回合结束回填上一轮投递效用（fail-open，不阻断写回合）。
        # (queue, 2026-12-15: 旧单槽 tuple 兼容；队列排空全部回填再清空)
        _pend = getattr(self, "_pending_utility", None)
        if _pend:
            try:
                _items = [_pend] if isinstance(_pend, tuple) else list(_pend)
                _helpful = self._turn_helpful(user_content, assistant_content, messages)
                for _rid, _ids in _items:
                    if _rid and _ids:
                        core.record_utility(list(_ids), helpful=_helpful,
                                            query_id=str(_rid),
                                            effect=1.0 if _helpful else 0.0)
            except Exception:  # noqa: BLE001 — measurement must not break turns
                pass
            self._pending_utility = None
        _utility_ms = round((time.perf_counter() - _t_util) * 1000, 2)
        # S2 working_state 触碰（槽 ws_touch_on_turn 默认关）：每回合建行/更新时间戳，
        # 不写 goal（goal 只由 R2 计划写）、state 合并不覆盖（update 的 state 是整替）。
        # fail-open：异常只跳过本轮触碰，不阻断写回合。
        if session and getattr(self, "_slot_config", {}).get("ws_touch_on_turn"):
            try:
                _ws0 = core.get_working_state(session) or {}
                _st0 = dict(_ws0.get("state") or {})
                _st0["last_turn_at"] = core._clock()
                core.update_working_state(session, state=_st0)
            except Exception:  # noqa: BLE001 — touch must not break turns
                pass
        # R3 反思规划闭环尾巴（槽 reflect_plan_loop 默认关，关时逐字不变）：
        # 开槽时在回合写入后做 reflect+plan（core 侧槽再gate、冷却在本层）。
        # fail-open：任何异常只跳过本轮闭环，不阻断写回合。
        _r3_done = False
        if getattr(self, "_slot_config", {}).get("reflect_plan_loop"):
            try:
                _ws = core.get_working_state(session) or {}
                _st = dict(_ws.get("state") or {})
                _last = float(_st.get("_last_reflect_plan_at") or 0)
                _cool = float(core._slot("reflect_cooldown_s", 3600))
                if core._clock() - _last >= _cool:
                    core.reflect_network(str(user_content or "")[:200],
                                       session=session)
                    core.plan_from_reflections(session)
                    # plan 已写入 plans；重读 state 再合并冷却戳（勿用旧 _st 覆盖）
                    _ws2 = core.get_working_state(session) or {}
                    _st2 = dict(_ws2.get("state") or {})
                    _st2["_last_reflect_plan_at"] = core._clock()
                    core.update_working_state(session, state=_st2)
                    _r3_done = True
            except Exception:  # noqa: BLE001 — loop must not break turns
                pass
        written = 0
        written_ids = []
        failed = 0
        chars = 0
        roles = []
        _t_write = time.perf_counter()
        for role, text in (("user", user_content), ("assistant", assistant_content)):
            text = str(text or "").strip()
            if not text:
                continue
            # S1 三过滤：垃圾回合/短回执不入库，只记 skipped 指标（默认开，纯本地）。
            if self._is_junk_turn(text) or self._is_short_receipt(text):
                continue
            roles.append(role)
            chars += len(text)
            source_type = "interaction" if role == "user" else "model"
            try:
                result = core.write(
                    "episodic",
                    text,
                    source={
                        "type": source_type,
                        "trust": 0.9 if role == "user" else 0.7,
                        "session": session,
                        "tool": "hermes",
                    },
                    structured={"session": session, "role": role},
                )
                written += 1
                if result.get("id"):
                    written_ids.append(result["id"])
            except Exception as exc:  # noqa: BLE001 — turn writes must not break Hermes
                failed += 1
        _write_ms = round((time.perf_counter() - _t_write) * 1000, 2)
        _t_index = time.perf_counter()
        if written_ids:
            self._index_ids(written_ids)
        _index_ms = round((time.perf_counter() - _t_index) * 1000, 2)
        self._record(
            "sync_turn",
            status="ok" if not failed else "partial",
            written=written, failed=failed, chars=chars, roles=roles,
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
            phases={"write_ms": _write_ms, "index_ms": _index_ms,
                    "utility_ms": _utility_ms},
        )

    def on_memory_write(self, action: str, target: str, content: str,
                        metadata=None) -> None:
        core = getattr(self, "_core", None)
        started = time.perf_counter()
        action = str(action or "").strip().lower()
        scope = "user" if str(target or "") == "user" else "default"
        if core is None or not getattr(self, "_primary", False):
            self._record(
                "memory_write", action=action or "unknown", scope=scope,
                status="skipped",
                reason="no_core" if core is None else "not_primary",
                chars=len(str(content or "")), invalidated=0,
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
            )
            return
        source = {
            "type": "hermes_memory_tool",
            "trust": 0.9,
            "session": self._session_id,
            "tool": "memory",
            "scope": scope,
        }
        structured = {"hermes_target": str(target or "memory")}
        status = "ok"
        invalidated = 0
        try:
            if action in ("add", "replace"):
                if action == "replace":
                    previous = str((metadata or {}).get("previous_content") or "")
                    if previous:
                        old = core.find_by_content(previous, scope=scope)
                        if old is not None:
                            core.invalidate(
                                old["id"], reason="hermes-memory-replace",
                                by="hermes", cascade=False,
                            )
                            invalidated += 1
                        else:
                            logger.debug("ouroboros replace old content not found")
                result = core.write(
                    "semantic", str(content or ""), source=source,
                    scope=scope, structured=structured,
                )
                if result.get("id"):
                    self._index_ids([result["id"]])
            elif action == "remove":
                previous = str((metadata or {}).get("previous_content") or content or "")
                if previous:
                    old = core.find_by_content(previous, scope=scope)
                    if old is not None:
                        core.invalidate(
                            old["id"], reason="hermes-memory-remove",
                            by="hermes", cascade=False,
                        )
                        invalidated += 1
                    else:
                        logger.debug("ouroboros remove old content not found")
            else:
                status = "ignored"
        except Exception as exc:  # noqa: BLE001
            status = "error"
            logger.debug("ouroboros on_memory_write failed: %s", exc)
        self._record(
            "memory_write", action=action or "unknown", scope=scope,
            status=status, chars=len(str(content or "")), invalidated=invalidated,
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
        )

    def on_session_end(self, messages) -> None:
        core = getattr(self, "_core", None)
        if core is None or not getattr(self, "_primary", False):
            return
        try:
            core.consolidate(self._session_id or "default")
        except Exception as exc:  # noqa: BLE001
            logger.debug("ouroboros consolidate failed: %s", exc)

    def on_session_switch(self, new_session_id: str, *, parent_session_id: str = "",
                          reset: bool = False, rewound: bool = False, **kwargs) -> None:
        self._session_id = str(new_session_id or self._session_id or "")

    def on_pre_compress(self, messages) -> str:
        return ""

    def on_turn_start(self, turn_number: int, message: str, **kwargs) -> None:
        self._last_recall_count = None

    def queue_prefetch(self, query: str, *, session_id: str = "") -> None:
        # The synchronous prefetch already runs this turn; no next-turn speculative
        # recall until there is a measured benefit for a second query.
        return None

    def on_delegation(self, task: str, result: str, *,
                      child_session_id: str = "", **kwargs) -> None:
        core = getattr(self, "_core", None)
        if core is None or not getattr(self, "_primary", False):
            return
        text = f"委派任务：{str(task or '')[:500]}\n结果：{str(result or '')[:1000]}"
        try:
            write_result = core.write(
                "episodic", text,
                source={"type": "model", "trust": 0.8,
                        "session": child_session_id or self._session_id,
                        "tool": "hermes_delegation"},
                structured={"role": "delegation", "child_session_id": child_session_id},
            )
            if write_result.get("id"):
                self._index_ids([write_result["id"]])
        except Exception as exc:  # noqa: BLE001
            logger.debug("ouroboros on_delegation failed: %s", exc)

    def backup_paths(self) -> list[str]:
        db = getattr(self, "_db_path", None)
        if db is None:
            return []
        paths = [str(db)]
        for suffix in ("-wal", "-shm"):
            candidate = Path(str(db) + suffix)
            if candidate.exists():
                paths.append(str(candidate))
        return paths

    def identity_signature(self) -> dict:
        db = getattr(self, "_db_path", None)
        return {"ouroboros": {"db_path": "" if db is None else str(db),
                              "schema_version": "0.1.0"}}

    def shutdown(self) -> None:
        core = getattr(self, "_core", None)
        if core is not None:
            try:
                core.close()
            except Exception as exc:  # noqa: BLE001
                logger.debug("ouroboros shutdown failed: %s", exc)
            self._core = None


def register(ctx) -> None:
    ctx.register_memory_provider(OuroborosMemoryProvider())
