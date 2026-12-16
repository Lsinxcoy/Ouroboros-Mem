"""记忆核心 API（唯一对外入口）。"""
import hashlib
import json
import logging
import math
import os
import time
import uuid
from functools import wraps
from concurrent.futures import ThreadPoolExecutor

logger = logging.getLogger(__name__)

# 被取代的正面陈述在检索里降权到这个倍数。**拍的数**（E-17 ❌）：
# 依据只给了方向（`2603.14517` supersede、`2601.02553` 反纯累加），没给幅度。
SUPERSEDE_FACTOR = 0.5  # P8: E-17

from .consolidate import is_key, summarize, window_chunks
from .diversity import dpp_order
from .effects import EffectLedger
from .expansion import expand_terms
from .hash import content_hash, normalize
from .measure import RecallLedger, events_enabled, suppress_events
from .skills import classify_skill_kind, procedure_admission
from .writegate import WriteGate, channel_cap
from .lifecycle import maintenance_plan, gravity, promotion_target
from .jobs import JobQueue
from .procedure_executor import collect_procedure_probes
from .provenance import ProvenanceLedger
from .queue import ImportanceQueue
from .retrieval import score_items, violation_of, rrf_fuse, unit_rows, _bigrams
from .store import HEBBIAN_ETA, HEBBIAN_LAMBDA, EDGE_W_CAP
from .taxonomy import resolve_taxonomy, MEMORY_TIERS
from .guards import safe_context, write_guard
from .rules import (
    AUTHORITY_BY_RANK, AUTHORITY_RANK, KIND_DECAY, VALID_KINDS, authority_of, conflict_with,
    decay_rate, depth_of, forgetting_score, importance_rule, polarity as polarity_of,
    superseded_by, retention, retention_for, should_archive, slot_conflicts, slot_of,
    value_of, intent_of, plan_of, numbers_of, half_life_hours,
)
from .store import Store

PURGE_AFTER_DAYS = 90  # P8: M-8

EXPAND_SEEDS = 3    # P8: R-11
HOP_RESERVE_MAX = 2  # P8: R-16
EDGE_GAIN = 0.25     # P8: R-17
HOP_DECAY = 0.5     # P8: R-12

REFLECT_BUDGET = 5  # P8: M-9
REFLECT_TEMPLATES = {
    "episode_end": "第 {episode} 轮结束：完成 {done}，未完成 {todo}",
    "consecutive_failures": "连续 {n} 次失败：{cause}，下一步应 {next}",
    "memory_conflict": "记忆冲突：{a} 与 {b} 矛盾，暂按 {prefer} 处理",
    # R1 反思规划闭环：跨网规则反思（reflection_loop.py 四探针 findings 文本）
    "network_synthesis": "跨网反思[{query}]：{findings}（证据 {n} 条）",
}  # paper:2303.11366 §3; network_synthesis 见 reflect-plan-loop spec R1

# P3-1：程序记忆验证门（`2611.14326` §4.2/§4.3）。论文实测 falsification
# failures 5.0%、regression damage 1.3%、harmful updates 3.6%；5%/2% 是
# 工程判断（留一档余量），不是论文规定的阈值。`repeat>=2` 来自 `2611.39847` §3，
# matched control 来自 `2611.11342` §3。
PROCEDURE_FALSIFICATION_MAX = 0.05  # P8: E-31
PROCEDURE_REGRESSION_MAX = 0.02     # P8: E-32
PROCEDURE_REPEAT_MIN = 2            # P8: E-33
PROCEDURE_VIOLATION_MAX = 3         # P8: E-34


from .errors import InvalidPayload, OuroError, Unauthorized, UnknownKind



# dev = 驱动进化用的样本；heldout = 只用于兑现的样本。
# 依据 `2605.11882`：「self-evolution is performed only on Bdev, while all in-domain
# results are reported on a held-out Btest」；依据 `2610.26770`：「partition tasks into
# **training, validation, and test sets**」——**val 是候选选择用的第三块**。
# `2609.26457`：「private grades ... cannot by themselves establish generalization
# beyond **candidate selection**」⇒ 选候选与报泛化必须用不同的块，否则 val 评价会
# 变成 heldout 的预演。
SPLITS = ("dev", "val", "heldout")

# P1-2: 失败组件只允许这六类；缺证据时只能写 UNKNOWN，不能猜。
FAILURE_COMPONENTS = frozenset({"E", "W", "RHO", "C", "ENV", "UNKNOWN"})

# 自动划分比例。**三个比例全部无论文依据（反推，见 P8 E-13/E-14）**。
AUTO_HOLDOUT_RATIO = 0.2  # P8: E-13
AUTO_VAL_RATIO = 0.2  # P8: E-14


def _auto_split(group: str, *, ratio_val: float = AUTO_VAL_RATIO,
                ratio_hold: float = AUTO_HOLDOUT_RATIO) -> str:
    """按**分组键**确定性划分：同一分组的所有条目落在同一边。

    依据 `2606.21399`：「Prefixes are split into training, validation, and test sets,
    with **all prefixes from one base trajectory assigned to the same split**」——
    划分的单位是**来源分组**，不是单条样本；否则同一来源的近重复会横跨两边，
    留出集立刻被污染（`2609.08183` 的 decontamination）。

    **确定性散列本身论文库 0 卡**（`hash split` 检索为空），属工程反推：
    同一条来源不能每次重算就换边。
    """
    try:
        bucket = int(hashlib.sha256(str(group).encode("utf-8")).hexdigest()[:8], 16) % 1000
    except (ValueError, TypeError):
        bucket = 0
    hold = int(ratio_hold * 1000)
    val = hold + int(ratio_val * 1000)
    if bucket < hold:
        return "heldout"
    if bucket < val:
        return "val"
    return "dev"


def _transactional(fn):
    """把一次 MemoryCore 写操作包成一个 SQLite 事务（P0-1）。

    `with` 内的 return 也会触发 `__exit__`，因此无需缩进整个方法体。
    """
    @wraps(fn)
    def wrapper(self, *args, **kwargs):
        with self._store.transaction():
            return fn(self, *args, **kwargs)
    return wrapper


def _query_needs_structured(filters: dict, levels, expand: int, rerank, fusion,
                            order: str, negative_only: bool) -> bool:
    """Whether this query path may inspect ``structured`` before scoring.

    Default item queries do not filter on structured fields and do not use
    structured-aware expand/rerank/fusion/order paths, so their candidate
    rows can skip JSON decoding. Any uncertain path keeps full rows.
    """
    if levels and tuple(levels) != ("item",):
        return True
    if expand or rerank is not None or fusion == "rrf" or order == "gravity":
        return True
    if negative_only:
        return True
    if not isinstance(filters, dict):
        return True
    requested = {
        "fresh_only", "kind", "tier", "node_type", "memory_type", "network",
        "memory_tier", "source_type", "skill_kind",
        "include_factual", "min_importance", "min_authority", "depth",
        "exclude_tainted", "since_ts",
    }
    if any(k in filters and filters.get(k) is not None for k in requested):
        return True
    # ``schema_unit`` is a plain column enforced in SQL by all_items()
    # before any row reaches scoring; it must NOT force full-row loading.
    # Hybrid's lexical scan relies on this to stay lightweight while still
    # excluding schema rows from the raw candidate set.
    return False


def mode_needs_light_rows(core, relevance_mode) -> bool:
    """Only the default bigram path scores from columns + content_bg.

    BM25 and other modes may inspect payload-derived text/statistics, so
    they keep the historical full-row behavior.
    """
    mode = str(relevance_mode or core._slot("relevance_mode", "bigram"))
    return mode == "bigram"


class MemoryCore:
    def __init__(self, db_path: str, *, clock=None, event_sink=None,
                 trust_threshold: float = 0.5, config: dict | None = None,
                 embedder=None, extractor=None, vector_index=None,
                 reranker=None) -> None:
        self.db_path = db_path
        self._clock = clock or time.time
        self._sink = event_sink
        self._trust_threshold = float(trust_threshold)
        self._config = dict(config or {})
        # E3: optional host-injected intelligence. Default None = no change.
        self._embedder = embedder
        self._extractor = extractor
        self._vector_index = vector_index
        self._reranker = reranker
        # Schema-Mem: host adapters are optional and never imported by core.
        self._schema_linker = None
        self._schema_updater = None
        self._slots_read: set[str] = set()
        self._store = Store(db_path)
        # W1: 每线程连接开关（槽 store_thread_local 默认关，关时单连接逐字现行）。
        self._store._thread_local_on = bool(
            self._slot("store_thread_local", False))
        # 效用统计的内存缓存：`query` 是最热路径，每次读 JSON + 每次写 JSON
        # 会把 P95 拖到让副指标门失灵（实测：加 20ms 的退化 patch 被判 ALL PASS）。
        # ⇒ 读按 mtime 缓存，写按次数节流；`record_utility` 仍立即落盘。
        self._util_cache: dict | None = None
        self._util_mtime: float | None = None
        self._util_pending = 0
        # 强制托管的写入凭据：只有本实例能把凭据交给 Store.insert。
        # 裸 Store(db) 拿到的是 None，insert 一律抛 Unauthorized（P1 §7 L1 第四条）。
        self._writer_token = object()
        self._store.bind_writer(self._writer_token)
        # P2 §M1b 的边界样本待打标队列。复用同一个连接 —— 队列和条目必须同库，
        # 否则「已打标」与「importance_llm 已写入」会分裂成两份真相。
        self._queue = ImportanceQueue(self._store._conn, clock=self._clock)
        # P2-3：按 episode 累积重要性，达到阈值自动反思一次。
        self._pending_importance: dict[str, float] = {}
        self._pending_parents: dict[str, list[str]] = {}
        self._reflecting = False
        # P0-4/P0-5/P1-1：可观测性与审计账本。默认零行为变化。
        self._provenance = ProvenanceLedger(self._store)
        self._effects = EffectLedger(self._store, clock=self._clock)
        self._route_stats: dict = {"calls": 0, "channels": {}, "last": None}
        # E0-1: recall event ledger. Pure measurement; never changes ranking.
        self._recall_ledger = RecallLedger(self._store, clock=self._clock)
        # E6.1: the structured channel scans every item; skip that scan when no
        # item has structured payloads. None = unknown, True/False = cached.
        self._structured_present: bool | None = None
        # Schema-Mem: one-entry inverted-index cache for the optional schema
        # channel. Keyed by scope/as_of/safe and the item count (any write
        # changes it); the active unit set is fetched once per key.
        self._schema_index_cache = None
        self._schema_units_cache = None
        self._schema_units_key = None
        # E1: channel trust / derived write admission (opt-in per write).
        self._write_gate = WriteGate(self)
        # E2-4: host-driven maintenance jobs.
        self._jobs = JobQueue(self._store, clock=self._clock)

    # ---------------------------------------------------------------- 槽位
    def _long_query(self, q: str) -> bool:
        """S1: 自动路由 iterative 档的中英混排长查询判定。

        槽 `iterative_long_min`（阈值，默认 8）开启时按
        「英文词数 + 中文 2-gram 数」计数（与 `reflection_loop._tokens` 同口径）；
        槽关/未设时逐字现行 `len(q.split()) >= 8`（中文无空格查询恒不触发）。
        """
        min_units = self._slot("iterative_long_min", None)
        if not min_units:
            return len(str(q or "").split()) >= 8
        import re as _re
        words = _re.findall(r"[A-Za-z][\w-]*", str(q or ""))
        cjk = _re.findall(r"[一-鿿]+", str(q or ""))
        units = len(words) + sum(max(1, len(r) - 1) for r in cjk)
        return units >= int(min_units)

    def _slot(self, key: str, default):
        """读一个配置槽位并登记 —— 没被读过 = 假配置。

        W6: 槽 `slot_log_path` 非空时每次读取追加一行 jsonl（跨重启留痕，
        dead_slots 的长期判据）；默认空 = 不落盘、逐字现行。
        """
        self._slots_read.add(key)
        _log = self._config.get("slot_log_path") or ""
        if _log:
            try:
                import json as _json
                with open(str(_log), "a", encoding="utf-8") as _f:
                    _f.write(_json.dumps(
                        {"key": key, "ts": self._clock()},
                        ensure_ascii=False) + "\n")
            except Exception as _ex:  # noqa: BLE001 — 留痕失败不阻断读槽
                logger.debug("slot read trace failed (%s): %r", key, _ex)
        return self._config.get(key, default)

    @property
    def slots_read(self) -> frozenset[str]:
        return frozenset(self._slots_read)

    def dead_slots(self) -> list[str]:
        """配置里有、但代码从未读取的槽位。

        这是「接口存在但没人调用」的结构版（P7 §三 EMPOWERMENT 失败形态）：
        加了槽位而行为不变，等于假进化。
        """
        return sorted(set(self._config) - self._slots_read)

    def _chain(self, memory_id: str, op: str, *, content_hash: str | None,
               actor: str | None = None, detail: dict | None = None) -> None:
        """P0-4：链只在开关开启时写；关闭时零行为变化。"""
        if not bool(self._slot("provenance_chain", False)):
            return
        self._provenance.append(memory_id, op, ts=self._clock(),
                                content_hash=content_hash, actor=actor,
                                detail=detail)

    # ---------------------------------------------------------------- trace
    def record_trace(self, trace: dict) -> dict:
        """P3-4：写入生产轨迹；同一 trace_id 再次写入用于回填 outcome/gold。"""
        now = float(trace.get("ts") or self._clock())
        tid = str(trace.get("trace_id") or f"TR-{int(now)}-{uuid.uuid4().hex[:8]}")
        steps = trace.get("steps")
        if steps is not None and not isinstance(steps, list):
            raise InvalidPayload("steps must be a list of dicts")
        if steps is not None and any(not isinstance(s, dict) for s in steps):
            raise InvalidPayload("each step must be a dict")
        failure = trace.get("failure_component")
        if failure is not None and str(failure) not in FAILURE_COMPONENTS:
            raise InvalidPayload(f"unknown failure_component: {failure}")
        rec = dict(trace)
        rec.update({"trace_id": tid, "ts": now,
                    "split": str(trace.get("split") or "dev"),
                    "generation": int(trace.get("generation") or 0),
                    "source": trace.get("source") or "host",
                    "steps": steps,
                    "failure_component": None if failure is None else str(failure)})
        self._store.record_trace(rec)
        self._store.log(now, "trace", tid,
                        {"query": str(rec.get("query") or "")[:80],
                         "split": rec["split"], "generation": rec["generation"],
                         "outcome": rec.get("outcome")})
        return {"trace_id": tid, "recorded": True, "ts": now}

    def traces(self, *, split: str | None = None, generation: int | None = None,
               session: str | None = None, limit: int | None = None) -> list[dict]:
        return self._store.traces(split=split, generation=generation,
                                  session=session, limit=limit)

    # ---------------------------------------------------------------- write
    @_transactional
    def write(self, kind: str, content: str, source: dict,
              refs: list[str] | None = None,
              importance: float | None = None,
              structured: dict | None = None,
              compiled_at: float | None = None,
              split: str | None = None,
              slot: str | None = None,
              scope: str | None = None,
              support: int | None = None,
              polarity: int | None = None,
              node_type: str | None = None,
              memory_type: str | None = None,
              network: str | None = None,
              memory_tier: str | None = None,
              source_channel: str | None = None,
              gate_utility: float | None = None,
              gate_surprise: float | None = None,
              schema_unit: bool | None = None) -> dict:
        """`split=None` → 自动按内容散列分到 dev/heldout（同一内容永远同一边）。

        显式传 `"dev"` / `"heldout"` 时以调用方为准（审计/测试用）。
        """
        if split is None:
            # 分组键 = 来源标识；没有来源标识才退回到内容散列
            # （`2606.21399`：同一 base trajectory 的全部样本必须同一边）。
            group = str((source or {}).get("ref") or content_hash(normalize(content)))
            split = _auto_split(group)
        if split not in SPLITS:
            raise InvalidPayload(f"unknown split: {split}")
        if kind not in VALID_KINDS:
            raise UnknownKind(f"kind not allowed: {kind}")
        if not isinstance(source, dict) or "type" not in source or "trust" not in source:
            raise InvalidPayload("source requires type/trust")
        if not content or not str(content).strip():
            raise InvalidPayload("content is empty")
        if importance is not None and not (0.0 <= float(importance) <= 1.0):
            raise InvalidPayload("importance must be within [0,1]")
        # P2-4：容量准入（只在显式配置 capacity 时生效；protect_singletons 见 consolidate）
        cap = self._slot("capacity", None)
        if cap is not None and int(cap) > 0:
            scope_key = str(scope or source.get("scope") or "default")
            used = sum(1 for it in self._store.all_items()
                       if str(it.get("scope") or "default") == scope_key
                       and it.get("tier") != "archived")
            if used >= int(cap):
                raise InvalidPayload(f"capacity exceeded for scope {scope_key}: {used}/{cap}")

        now = self._clock()
        trust = float(source["trust"])
        # E1-1: a declared channel caps trust (tool output cannot outrank a user).
        if source_channel is not None:
            trust = min(trust, channel_cap(str(source_channel)))
        st = dict(structured or {})
        schema_flag = (bool(schema_unit) if schema_unit is not None
                       else bool(st.get("schema_unit")))
        if schema_flag and not bool(self._slot("schema_units_enabled", False)):
            schema_flag = False
        # E1-3: classify procedures; admission is shadow-only until enabled.
        if kind == "procedural":
            st.setdefault("skill_kind", classify_skill_kind(content, st))
            if bool(self._slot("skills_admission", False)):
                ok, missing = procedure_admission(st)
                if not ok:
                    st["downgraded_from"] = "procedural"
                    st["skill_kind"] = "factual"
                    st["admission_missing"] = missing
        # W5: annotate 字段供给（槽 annotate_fields 默认关，关时逐字不变）。
        # gist=首句截取（确定性）；evidence 四元组按 2605.00073 判据 6/7/8——
        # regime/strength 是最常缺字段、strength 是序数只存不用（不参与加权平均）。
        if bool(self._slot("annotate_fields", False)):
            _first = str(content or "").split("。")[0].strip()
            st.setdefault("gist", (_first or str(content or ""))[:120])
            from .rules import authority_of as _authority_of
            _auth = _authority_of(str(source.get("type") or ""),
                                  float(source.get("trust") or 0.5))
            _strength = {"direct": 3, "tool": 2, "inferred": 1}.get(_auth, 0)
            st.setdefault("evidence", {
                "task": kind, "regime": str(source.get("session") or
                                             source.get("ref") or "default"),
                "strength": _strength, "timestamp": now})
            _refs = [r for r in (source.get("ref"), source.get("session")) if r]
            if _refs:
                st.setdefault("evidence_refs", [str(x) for x in _refs])
        tax = resolve_taxonomy(
            kind, content, st,
            node_type=node_type, memory_type=memory_type,
            network=network, memory_tier=memory_tier,
        )
        tax_source = "explicit" if any(
            v is not None for v in (node_type, memory_type, network, memory_tier)
        ) else "classified"
        # E2-1: SELF is a protected identity zone. Only user/maintainer channels
        # may write it, and it is never evicted.
        protected = 1 if (str(tax["node_type"]) == "identity"
                          or bool(st.get("self")) or node_type == "identity") else 0
        if protected:
            if str(source.get("type")) not in {"interaction", "user_message", "maintainer"}:
                raise InvalidPayload("SELF requires user channel")
            if source_channel not in (None, "user_message", "maintainer"):
                raise InvalidPayload("SELF requires user channel")
            st["self"] = True
        slot_val = slot or slot_of(st)
        if slot_val:
            st["slot"] = slot_val
        scope_val = str(scope or source.get("scope") or "default")
        # P2-4：support 语义（`2611.26361` Insight 2）：
        #   0 = 未评分/未复现（可压缩）；1 = 明确单例（默认保护）；>=2 = 复现核心（可摘要）。
        # 旧实现默认 1 会把所有条目当成单例，protect_singletons 一开就锁死。
        raw_support = support if support is not None else st.get("support")
        support_val = max(0, int(raw_support)) if raw_support is not None else 0
        polarity_val = int(polarity if polarity is not None else polarity_of(content))
        if polarity is None and polarity_val == 0:
            # P1-4：0 留给「不确定」；无极性词且无 hedge 的普通事实是 positive。
            hedge = any(w in str(content) for w in
                        ("可能", "也许", "或许", "不确定", "unknown", "maybe", "perhaps"))
            polarity_val = 0 if hedge else 1
        if polarity_val not in (-1, 0, 1):
            raise InvalidPayload("polarity must be -1/0/1")
        # 写入权威三分（`2606.04329`）：记在条目上，随条目存活（不是检索时猜）。
        authority = authority_of(source["type"], trust)
        # T39：来源链（session/tool/parents）+ 污点传播。
        # `2606.04329`：派生记忆不得比父条更权威；被污染的父条把污点传下去。
        provenance = {"session": source.get("session"), "tool": source.get("tool"),
                      "ref": source.get("ref"),
                      "parents": [str(p) for p in (source.get("parents") or [])]}
        parents = [p for p in (self._store.get(pid) for pid in provenance["parents"]) if p]
        if parents:
            lowest = min(AUTHORITY_RANK.get(str(p.get("authority") or "unknown"), 0)
                          for p in parents)
            authority = AUTHORITY_BY_RANK[min(AUTHORITY_RANK.get(authority, 0), lowest)]
        tainted = 1 if (source.get("tainted") or
                        any(int(p.get("tainted") or 0) for p in parents)) else 0
        # T84 拦截点 ①（`2605.15338` §3）：外部来源 + 指令式内容 ⇒ 污点。
        # 用户直接交互（interaction）不在此列：用户本来就有权下指令。
        guard = write_guard(content, str(source["type"]), trust)
        if guard["taint"]:
            tainted = 1
        # P0-4：会话级污点 —— 同一 session 任一条被污染，后续写入继承。
        if not tainted and self._store.session_tainted(provenance.get("session")):
            tainted = 1
        digest = content_hash(content)
        # A fact-level schema unit is a different object from the raw turn even
        # when the proposition text happens to equal the raw text. Keep their
        # dedupe hashes separate; raw hashes stay byte-identical.
        if schema_flag:
            digest = content_hash(content + "\x1e[schema]")

        # ④ 去重：同 hash 合并  # paper:2606.04329 §4
        dup = self._store.by_hash(digest)
        if dup:
            if dup.get("split") != split:
                # 同一内容不能同时出现在两个 split：否则留出样本被 dev 内容污染，
                # held-out 度量立刻失效（2605.11882 的 Bdev/Btest 必须真的分开）。
                raise InvalidPayload(
                    f"split-collision: 同一内容已存在于 {dup.get('split')}，"
                    f"不能再写入 {split}")
            imp = importance if importance is not None else dup["importance"]
            self._store.touch(dup["id"], now, imp)
            # 同内容被更高权威来源重写 ⇒ **只升不降**；低权威重写不得把
            # 直接声明降成推断（`2606.04329` 的反向污染）。
            prev = str(dup.get("authority") or "unknown")
            merged = (authority if AUTHORITY_RANK.get(authority, 0) >
                      AUTHORITY_RANK.get(prev, 0) else prev)
            if merged != prev:
                self._store.set_authority(dup["id"], merged)
                self._store.log(now, "write", dup["id"],
                                {"status": "authority-upgraded", "from": prev, "to": merged})
            if tainted and not int(dup.get("tainted") or 0):
                # 污点只置位不清除：同内容被污染来源重写，原条目也变脏
                self._store.set_tainted(dup["id"])
            self._store.log(now, "write", dup["id"], {"status": "merged"})
            self._chain(dup["id"], "merge", content_hash=digest,
                        actor=source.get("tool") or source.get("type"),
                        detail={"status": "merged"})
            return {"id": dup["id"], "status": "merged", "audit_id": dup["id"],
                    "importance": dup["importance"], "split": dup.get("split"),
                    "authority": merged, "tainted": int(dup.get("tainted") or 0) or tainted,
                    "taxonomy": {k: dup.get(k) for k in
                                 ("node_type", "memory_type", "network", "memory_tier")},
                    "taxonomy_source": "merged"}

        # E1-1/E1-2: channel trust + derived admission. Only active when the
        # writer declares `source_channel`; legacy callers stay byte-identical.
        gate = self._write_gate.decide(
            content, source, st, channel=source_channel,
            utility=gate_utility, surprise=gate_surprise)
        if source_channel is not None:
            st["gate"] = {"channel": gate["channel"],
                          "score": gate.get("gate_score"),
                          "surprise": gate.get("surprise"),
                          "shadow": bool(gate.get("shadow"))}
            if gate["status"] == "quarantined":
                self._store._conn.execute(
                    "INSERT OR REPLACE INTO memory_quarantine"
                    "(hash,channel,reason,chars,created_at) VALUES(?,?,?,?,?)",
                    (digest, gate["channel"], ",".join(gate["reasons"]),
                     len(str(content)), now))
                self._store._commit()
                self._store.log(now, "write.gate", digest,
                                {"status": "quarantined",
                                 "channel": gate["channel"],
                                 "reasons": gate["reasons"]})
                if not gate.get("shadow"):
                    self._write_gate.observe(False)
                return {"id": None, "status": "quarantined",
                        "audit_id": digest, "reasons": gate["reasons"],
                        "channel": gate["channel"]}
            if gate["status"] == "gated":
                self._store.log(now, "write.gate", digest,
                                {"status": "gated",
                                 "score": gate.get("gate_score"),
                                 "channel": gate["channel"]})
                self.record_effect("write.gate", gate.get("gate_score"),
                                   execution_mode="write_gate",
                                   effect_status=None,
                                   detail={"channel": gate["channel"],
                                           "status": "gated",
                                           "reasons": gate["reasons"]})
                if not gate.get("shadow"):
                    self._write_gate.observe(False)
                return {"id": None, "status": "gated", "audit_id": digest,
                        "gate_score": gate.get("gate_score"),
                        "reasons": gate["reasons"], "channel": gate["channel"]}
            if gate.get("derived") and not gate.get("shadow"):
                self._write_gate.observe(True)

        # ⑤ 冲突：新建负知识，不改旧条目  # paper:2602.00415 §3
        contradict_id = None
        contradict_ids: list[str] = []
        supersede_ids: list[str] = []
        slot_relations: list[tuple[str, str]] = []
        relation_edges: list[tuple[str, str]] = []
        if slot_val:
            # P0-3：同槽位**全部**存量条目逐个分类（不是 LIMIT 1）。
            existing = self._store.by_slot(slot_val)
            slot_relations = [(it["id"], rel) for it, rel in
                              slot_conflicts(content, st, slot_val, existing)]
            for oid, rel in slot_relations:
                if rel == "general":
                    relation_edges.append((oid, "generalizes"))
                elif rel == "specific":
                    relation_edges.append((oid, "specializes"))
            contradict_ids = [iid for iid, rel in slot_relations if rel == "contradictory"]
            if polarity_val == 1:
                # 新正面陈述在权威不低时取代旧值；旧条保留，只关闭有效期。
                # 不确定（0）不得关闭任何条目（P1-4：Uncertain 不施硬约束）。
                for old in existing:
                    if old["id"] not in contradict_ids:
                        continue
                    if AUTHORITY_RANK.get(authority, 0) >= AUTHORITY_RANK.get(
                            str(old.get("authority") or "unknown"), 0):
                        if self._store.set_valid_to(old["id"], now):
                            supersede_ids.append(old["id"])
            contradicted = bool(contradict_ids)
            conflicted = bool(contradict_ids) and polarity_val == -1
            if contradict_ids:
                contradict_id = contradict_ids[-1]
        else:
            entity = st.get("entity")
            if entity:
                contradict_id = conflict_with(
                    content, st,
                    self._store.by_entity(entity, self._slot("conflict_window", 1)))
            conflicted = contradict_id is not None
            contradicted = conflicted

        imp = (float(importance) if importance is not None
               else importance_rule(content, structured=structured, conflict=conflicted,
                                    source_trust=trust, refs_count=len(refs or [])))

        # ⑥ trust 闸门：低可信 → 置信封顶 0.5 且强制 short
        # 阈值必须**从当前配置读**，否则改了 config/memory.json 也不影响行为
        # （构造参数只是兜底默认值）。
        threshold = float(self._slot("trust_threshold", self._trust_threshold))
        if trust < threshold:
            confidence = min(0.5, max(0.05, trust))
            tier = "short"
            status = "quarantined"
        else:
            confidence = min(0.95, 0.5 + trust / 2)
            tier = "long" if imp >= 0.7 else "short"
            status = "accepted"

        # S1 写入准入（强化方案第 1 项；EVAF 2606.26806 双因子门）。
        # 槽位默认关 → 旧行为逐字不变。开时：surprise×valence < τ_w(0.5)
        # → tier="archived"（复用既有“不进默认检索集”语义：query/query_hybrid_v2
        # 均 exclude_archived；可 restore 恢复）+ audit write_shadow 证据保全。
        # 这是准入层（ACID 之前，Mnemosyne 2607.00269）；fail-closed 到隔离区。
        admission = None
        if bool(self._slot("write_admission_enabled", False)):
            from .admission import (admission_score, bigram_jaccard,
                                    median_warmup_threshold)
            session_key = str(source.get("session") or scope_val or "default")
            def _peer_session(it):
                # session 真相源：provenance.session（write 时落），structured.session 为辅，
                # 皆无则退 scope。structured 单独不可靠（direct write 不写 structured）。
                prov = it.get("provenance") or {}
                if isinstance(prov, dict) and prov.get("session"):
                    return str(prov["session"])
                st_it = it.get("structured") or {}
                if isinstance(st_it, dict) and st_it.get("session"):
                    return str(st_it["session"])
                return str(it.get("scope") or "default")

            peers = [it for it in self._store.all_items(exclude_archived=True)
                     if _peer_session(it) == session_key
                     and it.get("kind") == kind][-10:]
            if peers and len(peers) >= 5:
                # 热身纪律（EVAF per-user median warmup）：同 session 历史 <5 条
                # 不标定、直接放行（τ 未标定不拦，冷启动豁免）；≥5 才用中位数 τ_s。
                # asymp：valence 中性 0.5 时 g 上界 ≈0.36 < τ_w(0.5)——中性 valence
                # 条目必然过不了 EVAF 原门（原文 v=0.5 是 EVAF 的行为相关事件先验，
                # 不是本仓代理的默认值）。本仓工程代理：无 last_user 时 valence 取中性
                # 0.5 ⇒ σ(0)=0.5 只压低上限不直接判死_surprise 高仍可 >0.35；
                # 准入阈值用 slot `write_admission_threshold`（默认 0.30，
                # EVAF τ_w=0.5 为原文参数，本仓阈值为工程标定，须影子数据后回调）。
                surprise = 1.0 - max(bigram_jaccard(content, str(p.get("content") or ""))
                                     for p in peers)
                last_user = next((str(p.get("content") or "") for p in reversed(peers)
                                  if str((p.get("structured") or {}).get("role") or "") == "user"),
                                 None)
                valence = (bigram_jaccard(content, last_user)
                           if last_user else 0.5)
                hist = [float((p.get("structured") or {}).get("_surprise", 0.5))
                        for p in peers]
                tau_s = median_warmup_threshold(hist)
                g = admission_score(surprise, valence, tau_s=tau_s)
                admission = {"score": round(g, 6), "surprise": round(float(surprise), 6),
                             "valence": round(float(valence), 6), "tau_s": round(float(tau_s), 6)}
                if g < float(self._slot("write_admission_threshold", 0.30)):
                    admission["reason"] = "admission_below_threshold"
                    st["_surprise"] = float(surprise)
                    tier = "archived"
                    status = "shadow"
                    self._store.log(now, "write_shadow", None,
                                    {"score": admission["score"],
                                     "surprise": admission["surprise"],
                                     "valence": admission["valence"],
                                     "reason": admission["reason"],
                                     "kind": kind, "session": session_key})
            else:
                admission = {"score": None, "cold_start": True}

        # 6 位 hex = 24 bit；批量写入 10k 条时碰撞概率约 3%（生日问题），
        # 实测在 10k 规模上真的撞了 `UNIQUE constraint failed: items.id`。
        # 提到 8 位（32 bit）后同规模碰撞概率降到 0.01% 以下。
        item_id = f"M-{int(now)}-{uuid.uuid4().hex[:8]}"
        # W5 回填：evidence_ids 在 id 生成后才知，insert 前并入同一 st dict。
        if bool(self._slot("annotate_fields", False)):
            st.setdefault("evidence_ids", [item_id])
        neg_flag = 1 if conflicted else (1 if (slot_val and polarity_val == -1) else 0)
        if st:
            self._structured_present = True
        self._store.insert({
            "id": item_id, "kind": kind, "content": content, "structured": st,
            "source_type": source["type"], "source_ref": source.get("ref"),
            "source_trust": trust, "authority": authority, "provenance": provenance,
            "tainted": tainted, "tier": tier, "importance": imp,
            "importance_llm": None, "confidence": confidence,
            "created_at": now, "last_access": now, "access_count": 1,
            "decay_rate": decay_rate(kind, self._slot("decay_profile", "kind-layered")),
            "negative": neg_flag, "hash": digest,
            # 预存二元组：检索侧省掉 10k 次 normalize（内含 re.sub）
            "content_bg": Store.encode_bigrams(content),
            "compiled_at": compiled_at or now,   # I4：信号编译时间（默认同写入时间）
            "split": split,                      # dev 驱动进化 / heldout 只做兑现
            "depth": depth_of(kind, content, source_type=str(source["type"])),
            "slot": slot_val, "polarity": polarity_val,
            "scope": scope_val, "support": support_val, "version": 0,
            "node_type": tax["node_type"], "memory_type": tax["memory_type"],
            "network": tax["network"], "memory_tier": tax["memory_tier"],
            "skill_kind": st.get("skill_kind"),
            "source_channel": source_channel,
            "gate_score": (st.get("gate") or {}).get("score"),
            "gate_status": (gate["status"] if source_channel is not None else None),
            "m_source": st.get("m_source"), "protected": protected,
            "schema_unit": 1 if schema_flag else 0,
        }, token=self._writer_token)
        # P2-5：内容版本账本（原文 v0）
        self._store.add_version(item_id, 0, content, now, "write", provenance.get("parents"))
        # W3: causal 边生成（槽 causal_edge_gen 默认关，关时零新边）。
        # 新条含强果因标记且与同 session 既有条高重叠 → 中性 `causal` 边，
        # weight=标记强度；方向解析留读侧，本层不猜测因果方向。
        if bool(self._slot("causal_edge_gen", False)) and provenance.get("session"):
            try:
                from .edge_gen import should_link as _should_link
                _sess = str(provenance["session"])
                _others = self._store._conn.execute(
                    "SELECT id, content FROM items WHERE id != ? AND "
                    "json_extract(provenance, '$.session') = ? LIMIT 20",
                    (item_id, _sess)).fetchall()
                for _oid, _ocontent in _others:
                    _w = _should_link(content, str(_ocontent or ""))
                    if _w > 0:
                        self._store.add_ref(_oid, item_id, "causal", weight=_w)
            except Exception as _ex:  # noqa: BLE001 — edge gen must not break writes
                logger.debug("causal edge gen failed: %r", _ex)
        for ref_id in (refs or []):
            self._store.add_ref(item_id, ref_id, "cites")
        if contradict_id and not slot_val:
            self._store.add_ref(item_id, contradict_id, "contradicts")
            self._store.add_ref(contradict_id, item_id, "contradicts")
        if slot_val:
            for old_id in supersede_ids:
                self._store.add_ref(item_id, old_id, "supersedes")
                self._store.add_ref(old_id, item_id, "superseded_by")
                self._store.link_validity_edge(old_id, item_id, "superseded_by", now)
            if conflicted:
                for cid in contradict_ids:
                    self._store.add_ref(item_id, cid, "contradicts")
                    self._store.add_ref(cid, item_id, "contradicts")
            for oid, rel in relation_edges:
                self._store.add_ref(item_id, oid, rel)
                self._store.add_ref(oid, item_id,
                                    "specializes" if rel == "generalizes" else "generalizes")

        if conflicted:
            status = "conflicted"
        # 注意：**不在写入时入队**。边界样本改由 `query()` 按排序边际决定
        # （见 `_enqueue_rank_critical`）。写入时还没有候选集，算不出"复核能不能
        # 改变顺序"，那时入队只能是拍一个绝对分数带 —— 而 `2607.25018` 明说
        # 「no setting yields a formal bound」。
        self._store.log(now, "write", item_id, {
            "status": status, "importance": imp, "tier": tier,
            "conflict_with": contradict_id,
            "superseded": supersede_ids, "slot": slot_val,
            "scope": scope_val, "skill_kind": st.get("skill_kind"),
            "gate": st.get("gate"),
        })
        self._chain(item_id, "write", content_hash=digest,
                    actor=source.get("tool") or source.get("type"),
                    detail={"status": status, "split": split, "slot": slot_val})
        self._maybe_reflect(st, item_id, imp, kind)
        self._emit("memory.write", {"id": item_id, "kind": kind, "status": status})
        return {"id": item_id, "status": status, "audit_id": item_id,
                "importance": imp, "split": split,
                "skill_kind": st.get("skill_kind"),
                "gate_status": (gate["status"] if source_channel is not None else None),
                "admission": (admission or {}).get("reason", "pass" if admission else None),
                "admission_score": (admission or {}).get("score"),
                "protected": protected,
                "authority": authority, "tainted": tainted,
                "superseded": supersede_ids, "slot": slot_val,
                "scope": scope_val, "polarity": polarity_val,
                "taxonomy": tax, "taxonomy_source": tax_source}

    @_transactional
    def apply_operations(self, ops: list[dict], *, source: dict | None = None) -> dict:
        """P0-1 / `2611.36706`：确定性操作执行器（ADD/UPDATE/DELETE/NOOP）。

        不调 LLM、不猜意图；按给定顺序逐条校验并落库。任一条失败整批回滚，
        返回每条操作的 id/status，便于从写入操作追回原始观测。
        """
        if not isinstance(ops, list) or not ops:
            raise InvalidPayload("ops must be a non-empty list")
        default_src = source or {"type": "operator", "trust": 0.9, "ref": "apply_operations"}
        results = []
        for idx, op in enumerate(ops):
            if not isinstance(op, dict):
                raise InvalidPayload(f"op#{idx} is not an object")
            name = str(op.get("op") or "").upper()
            if name == "NOOP":
                results.append({"index": idx, "op": name, "status": "noop"})
                continue
            if name == "ADD":
                r = self.write(str(op.get("kind") or "semantic"),
                               str(op.get("content") or ""),
                               op.get("source") or default_src,
                               importance=op.get("importance"),
                               structured=op.get("structured"),
                               slot=op.get("slot"), scope=op.get("scope"),
                               support=op.get("support"), polarity=op.get("polarity"))
            elif name == "UPDATE":
                old_id = str(op.get("id") or "")
                if not self._store.get(old_id):
                    raise InvalidPayload(f"op#{idx}: update target not found: {old_id}")
                if "content" not in op:
                    raise InvalidPayload(f"op#{idx}: update requires content")
                self.invalidate(old_id, reason="deterministic-update", by="apply_operations")
                r = self.write(str(op.get("kind") or "semantic"),
                               str(op["content"]), op.get("source") or default_src,
                               importance=op.get("importance"),
                               structured=op.get("structured"),
                               slot=op.get("slot"), scope=op.get("scope"),
                               support=op.get("support"), polarity=op.get("polarity"))
                r["updated_from"] = old_id
            elif name == "DELETE":
                old_id = str(op.get("id") or "")
                if not self._store.get(old_id):
                    raise InvalidPayload(f"op#{idx}: delete target not found: {old_id}")
                r = self.invalidate(old_id, reason="deterministic-delete",
                                    by="apply_operations")
                r["status"] = "deleted"
            else:
                raise InvalidPayload(f"op#{idx}: unknown op {name!r}")
            r["index"] = idx
            r["op"] = name
            results.append(r)
        return {"ops": len(results), "results": results,
                "deterministic": True}

    def fuse(self, target_id: str, source_id: str) -> dict:
        """P2-1：同槽位相容记忆融合成一条（`2601.18642` 相容乘法降权、`2601.02553` 写入时合并）。

        只融合**相容**条目；矛盾（极性相反/值不同）必须走版本链，不能合并。
        """
        target = self._store.get(target_id)
        source = self._store.get(source_id)
        if not target or not source:
            return {"fused": False, "reason": "not-found"}
        slot = target.get("slot") or source.get("slot")
        if slot and target.get("slot") != source.get("slot"):
            raise InvalidPayload("cannot fuse different slots")
        # P2-2：跨 authority/split 不融合（防污染与 heldout 泄漏）
        if str(target.get("split")) != str(source.get("split")):
            raise InvalidPayload("cannot fuse across splits")
        if str(target.get("authority")) != str(source.get("authority")):
            raise InvalidPayload("cannot fuse across authority levels")
        pt = int(target.get("polarity") or 0)
        ps = int(source.get("polarity") or 0)
        if (pt == -1) != (ps == -1):
            raise InvalidPayload("cannot fuse contradictory items")
        if value_of(target.get("content")) is not None and value_of(source.get("content")) is not None:
            if value_of(target.get("content")) != value_of(source.get("content")):
                raise InvalidPayload("cannot fuse different slot values")
        content = str(target.get("content") or "")
        extra = str(source.get("content") or "")
        if extra and extra not in content:
            content = (content + "；" + extra).strip("；")
        # P2-2 验收门：两边的关键数值必须都出现在融合结果里，否则拒绝。
        missing = [n for n in (numbers_of(target.get("content"))
                               + numbers_of(source.get("content")))
                   if n not in content]
        if missing:
            raise InvalidPayload(f"fuse would lose numbers: {missing}")
        now = self._clock()
        prov = dict(target.get("provenance") or {})
        parents = list(prov.get("parents") or [])
        parents.extend([source_id] + list((source.get("provenance") or {}).get("parents") or []))
        prov["parents"] = list(dict.fromkeys(parents))
        self._store.update_content(
            target_id, content, content_hash(content),
            importance=max(float(target.get("importance") or 0),
                           float(source.get("importance") or 0)),
            tainted=max(int(target.get("tainted") or 0), int(source.get("tainted") or 0)),
            provenance=prov)
        self._store.add_version(target_id, int(target.get("version") or 0) + 1,
                                content, now, "fuse", [source_id])
        self._store.set_valid_to(source_id, now)
        self._store.add_ref(target_id, source_id, "fused_from")
        self._store.add_ref(source_id, target_id, "fused_into")
        self._store.log(now, "fuse", target_id, {"source": source_id, "slot": slot})
        self._chain(target_id, "fuse", content_hash=content_hash(content),
                    actor="memory.fuse",
                    detail={"absorbed": source_id, "slot": slot})
        return {"fused": True, "id": target_id, "absorbed": source_id,
                "content": content, "version": int(target.get("version") or 0) + 1}

    def metric_ledger(self, metric: str | None = None) -> list[dict]:
        """P2-2：数值账本 —— 每个 metric 保留原始值/时点/来源，不只留最新。"""
        rows = [it for it in self._store.all_items(include_metric=True)
                if it["kind"] == "metric"]
        if metric is not None:
            rows = [it for it in rows
                    if (it.get("structured") or {}).get("metric") == metric]
        rows.sort(key=lambda it: float(it["created_at"]))
        return [{"id": it["id"], "metric": (it.get("structured") or {}).get("metric"),
                "value": (it.get("structured") or {}).get("value"),
                "ts": float(it["created_at"]), "source_ref": it.get("source_ref"),
                "valid_to": it.get("valid_to"), "tainted": int(it.get("tainted") or 0)}
                for it in rows]

    def drift(self, chunk_id: str) -> dict:
        """P2-5：摘要相对原文的漂移（0=无损，1=完全不同），用于「写时损失」度量。"""
        chunk = self._store.get_chunk(chunk_id)
        if not chunk:
            return {"id": chunk_id, "drift": None, "reason": "not-found"}
        raw = str(chunk.get("raw") or "")
        summary = str(chunk.get("summary") or "")
        if not raw:
            return {"id": chunk_id, "drift": None, "reason": "no-raw"}
        return {"id": chunk_id, "drift": round(1.0 - _relevance(summary, raw), 5),
                "summary_len": len(summary), "raw_len": len(raw)}

    def drift_curve(self, item_id: str) -> dict:
        """P2-5：按版本序列报漂移曲线（相对 v0 原文）。"""
        vs = self._store.versions(item_id)
        if not vs:
            return {"id": item_id, "curve": [], "reason": "no-versions"}
        base = str(vs[0].get("content") or "")
        curve = []
        for v in vs:
            text = str(v.get("content") or "")
            curve.append({"version": v["version"], "op": v.get("op"),
                          "drift": round(1.0 - _relevance(text, base), 5),
                          "len": len(text), "ts": v.get("ts")})
        return {"id": item_id, "curve": curve, "versions": len(vs)}

    def reconcile(self, *, mark_stale: bool = True) -> dict:
        """P2-5：对账 —— 找出父条失效但子条仍 live 的孤儿；只标记，不自动删。"""
        orphans = self._store.orphans()
        now = self._clock()
        marked = []
        if mark_stale:
            for o in orphans:
                if self._store.set_valid_to(o["child"], now):
                    marked.append(o["child"])
        self._store.log(now, "reconcile", None,
                        {"orphans": len(orphans), "marked": marked,
                         "receipt": "reconcile"})
        return {"orphans": orphans, "marked": marked, "count": len(orphans)}

    def versions(self, item_id: str) -> list[dict]:
        return self._store.versions(item_id)

    def graph(self, *, as_of: float | None = None) -> dict:
        """P3-1：双时间轴图视图（节点=条目，边=带有效期的关系）。"""
        now = float(as_of if as_of is not None else self._clock())
        nodes = self._store.all_items(as_of=as_of, include_invalid=(as_of is None))
        edges = self._store.all_refs(as_of=as_of)
        return {"as_of": now, "nodes": nodes, "edges": edges}

    def scopes(self) -> list[str]:
        """P3-3：已存在的命名空间。"""
        return self._store.scopes()

    def scope_stats(self, scope: str | None = None) -> dict:
        """P3-2：per-scope 条目/taint/authority 统计。"""
        rows = self._store.all_items()
        if scope is not None:
            rows = [r for r in rows if str(r.get("scope") or "default") == str(scope)]
        by_scope: dict[str, dict] = {}
        for r in rows:
            s = str(r.get("scope") or "default")
            b = by_scope.setdefault(s, {"count": 0, "tainted": 0, "by_authority": {}})
            b["count"] += 1
            b["tainted"] += int(r.get("tainted") or 0)
            a = str(r.get("authority") or "unknown")
            b["by_authority"][a] = b["by_authority"].get(a, 0) + 1
        return {"scope": scope, "scopes": by_scope}

    def write_procedure(self, name: str, steps: list[str], source: dict, *,
                        scope: str = "default", risk: str = "high",
                        pitfalls: list[str] | None = None,
                        checks: list[str] | None = None,
                        conditions: str = "",
                        status: str = "draft",
                        outcome: str = "success",
                        evidence_ids: list[str] | None = None,
                        verification: dict | None = None,
                        preconditions: list[str] | None = None,
                        tools: list[str] | None = None,
                        failure_modes: list[str] | None = None,
                        recovery_strategies: list[str] | None = None,
                        m_source: str | None = None,
                        source_channel: str | None = None,
                        gate_utility: float | None = None,
                        gate_surprise: float | None = None,
                        violation_count: int = 0) -> dict:
        """P3-1：程序记忆页（`2611.04003`：巩固≠存储；成功/失败双库；验证准入）。"""
        steps = [str(s).strip() for s in (steps or []) if str(s).strip()]
        if not steps:
            raise InvalidPayload("procedure requires steps")
        if status not in ("draft", "provisional", "confirmed", "contradicted", "rejected"):
            raise InvalidPayload(f"unknown procedure status: {status}")
        if outcome not in ("success", "failure"):
            raise InvalidPayload(f"unknown procedure outcome: {outcome}")
        verification = dict(verification or {})
        round_no = int(verification.get("round") or 0)
        # round 进正文，保证同一 status 的多次验证/违规记录不会因子同而合并。
        text = f"流程 {name}（{status}/{outcome}·r{round_no}）：" + " -> ".join(steps)
        r = self.write("procedural", text, source,
                       structured={"procedure": str(name), "steps": steps,
                                   "pitfalls": list(pitfalls or []),
                                   "checks": list(checks or []),
                                   "conditions": str(conditions or ""),
                                   "status": status, "outcome": outcome,
                                   "evidence_ids": list(evidence_ids or []),
                                   "risk": str(risk), "requires_approval": True,
                                   "verification": verification,
                                   "preconditions": list(preconditions or []),
                                   "tools": list(tools or []),
                                   "failure_modes": list(failure_modes or []),
                                   "recovery_strategies": list(recovery_strategies or []),
                                   "m_source": m_source,
                                   "violation_count": max(0, int(violation_count))},
                       scope=scope, source_channel=source_channel,
                       gate_utility=gate_utility, gate_surprise=gate_surprise)
        r.update({"procedure": str(name), "steps": steps,
                  "status": status, "outcome": outcome,
                  "requires_approval": True, "risk": str(risk),
                  "verification": verification,
                  "violation_count": max(0, int(violation_count))})
        return r

    def _procedure_verdict(self, probes: dict, *, repeat: int | None = None,
                           sealed: bool | None = None,
                           matched_control: bool | None = None) -> dict:
        """P3-1：FGSE 三探针 + paired/no-edit 的确定性判定（不调 LLM）。"""
        probes = dict(probes or {})

        def _val(key: str, field: str) -> tuple[float, bool]:
            raw = (probes.get(key) or {}).get(field)
            if raw is None:
                return 1.0, False
            try:
                return float(raw), True
            except (TypeError, ValueError):
                return 1.0, False

        source_ok = bool((probes.get("source_replay") or {}).get("passed"))
        gain = float((probes.get("near_transfer") or {}).get("gain") or 0.0)
        fals, fals_present = _val("falsification", "failure_rate")
        reg, reg_present = _val("regression", "damage")
        boundary_ok = bool((probes.get("boundary_contrast") or {}).get("passed"))
        paired = probes.get("paired") or {}
        repairs = int(paired.get("repairs") or 0)
        regressions = int(paired.get("regressions") or 0)
        flips = int(paired.get("no_edit_flips") or 0)
        reps = int(repeat if repeat is not None
                   else probes.get("repeat") or PROCEDURE_REPEAT_MIN)
        sealed_ok = bool(sealed if sealed is not None
                         else probes.get("sealed") or False)
        matched_ok = bool(matched_control if matched_control is not None
                          else probes.get("matched_control") or False)
        paired_ok = (repairs - flips) > regressions
        hard_fail = ((fals_present and fals > PROCEDURE_FALSIFICATION_MAX)
                     or (reg_present and reg > PROCEDURE_REGRESSION_MAX))
        reasons = []
        if not source_ok:
            reasons.append("source-replay-failed")
        if not fals_present:
            reasons.append("missing-falsification-probe")
        if not reg_present:
            reasons.append("missing-regression-probe")
        if hard_fail:
            reasons.append("falsification-or-regression")
        if gain <= 0.0:
            reasons.append("no-near-transfer-gain")
        if not boundary_ok:
            reasons.append("boundary-contrast-failed")
        if not paired_ok:
            reasons.append("paired-repairs-not-greater")
        if reps < PROCEDURE_REPEAT_MIN:
            reasons.append("repeat-too-few")
        if not sealed_ok:
            reasons.append("not-sealed")
        if not matched_ok:
            reasons.append("no-matched-control")
        gates = {"source_replay": source_ok, "near_transfer_gain": gain,
                 "falsification_failure_rate": fals,
                 "regression_damage": reg,
                 "boundary_contrast": boundary_ok,
                 "paired_ok": paired_ok, "repeat": reps,
                 "sealed": sealed_ok, "matched_control": matched_ok,
                 "falsification_ok": fals_present and fals <= PROCEDURE_FALSIFICATION_MAX,
                 "regression_ok": reg_present and reg <= PROCEDURE_REGRESSION_MAX}
        if not source_ok or hard_fail:
            status, verified = "contradicted", False
        elif all(gates[k] for k in ("near_transfer_gain", "boundary_contrast",
                                    "paired_ok", "falsification_ok",
                                    "regression_ok", "sealed", "matched_control")) \
                and reps >= PROCEDURE_REPEAT_MIN:
            status, verified = "confirmed", True
        else:
            status, verified = "provisional", True
        return {"status": status, "verified": verified, "reasons": reasons,
                "gates": gates}

    def verify_procedure(self, name: str, *, passed: bool | None = None,
                         heldout: bool = False, scope: str | None = None,
                         probes: dict | None = None,
                         repeat: int | None = None,
                         sealed: bool | None = None,
                         matched_control: bool | None = None) -> dict:
        """P3-1：draft → provisional（一次 replay）→ confirmed（heldout replay）。

        `probes` 存在时按 FGSE 三探针 + paired/no-edit 自动判定；`passed/heldout`
        仅保留为旧调用兼容路径。
        """
        proc = self.get_procedure(name, scope=scope)
        if not proc:
            return {"verified": False, "reason": "not-found"}
        status = str(proc.get("status") or "draft")
        verification = dict(proc.get("verification") or {})
        if probes is None:
            if passed is None:
                raise InvalidPayload("verify_procedure requires passed or probes")
            if not passed:
                self._store.log(self._clock(), "procedure_verify", proc["id"],
                                {"procedure": name, "passed": False})
                return {"verified": False, "status": status, "reason": "failed"}
            new_status = ("confirmed" if heldout and status in ("provisional", "confirmed")
                          else "provisional")
            verdict = {"verified": True, "status": new_status, "reasons": [],
                       "gates": {"heldout": bool(heldout)}}
        else:
            verdict = self._procedure_verdict(probes, repeat=repeat, sealed=sealed,
                                              matched_control=matched_control)
            new_status = verdict["status"]
        # 用一条新版本页承载状态/探针；旧页仍按 valid_to 保留历史
        verification.update({"round": int(verification.get("round") or 0) + 1,
                             "probes": probes, "verdict": verdict["status"],
                             "reasons": verdict.get("reasons") or [],
                             "gates": verdict.get("gates") or {},
                             "repeat": int(repeat if repeat is not None
                                           else (probes or {}).get("repeat") or 1),
                             "sealed": bool(sealed if sealed is not None
                                            else (probes or {}).get("sealed") or False),
                             "matched_control": bool(matched_control if matched_control is not None
                                                     else (probes or {}).get("matched_control") or False)})
        steps = proc.get("steps") or []
        r = self.write_procedure(name, steps, {"type": "operator", "trust": 0.9,
                                               "ref": "procedure_verify"},
                                 scope=proc.get("scope") or "default",
                                 risk=proc.get("risk") or "high",
                                 status=new_status, outcome=proc.get("outcome") or "success",
                                 pitfalls=proc.get("pitfalls") or [],
                                 checks=proc.get("checks") or [],
                                 conditions=proc.get("conditions") or "",
                                 evidence_ids=proc.get("evidence_ids") or [],
                                 verification=verification,
                                 violation_count=int(proc.get("violation_count") or 0))
        self._store.set_valid_to(proc["id"], self._clock())
        self._store.add_version(r["id"], 0, r.get("content"), self._clock(),
                                "verify", [proc["id"]])
        self._store.log(self._clock(), "procedure_verify", proc["id"],
                        {"procedure": name, "status": new_status,
                         "verified": bool(verdict.get("verified")),
                         "reasons": verdict.get("reasons") or []})
        return {"verified": bool(verdict.get("verified")), "status": new_status,
                "reasons": verdict.get("reasons") or [],
                "gates": verdict.get("gates") or {},
                "id": r["id"], "previous": proc["id"],
                "verification": verification}

    def verify_procedure_with_executor(self, name: str, executor,
                                       cases: list[dict], *,
                                       parent: dict | None = None,
                                       repeat: int = 2,
                                       sealed: bool = True,
                                       scope: str | None = None) -> dict:
        """P3-1 集成边界：把 replay 执行器结果汇成 probes 后走同一验证门。

        `executor` 必须实现 `snapshot/restore/run`。若 no-op 能通过或 source
        oracle 不通过，返回 `environment_insufficient`，**不**把环境缺陷记成
        程序能力缺陷，也不写 confirmed。
        """
        proc = self.get_procedure(name, scope=scope)
        if not proc:
            return {"verified": False, "reason": "not-found"}
        collected = collect_procedure_probes(
            executor, proc, cases, parent=parent, repeat=repeat, sealed=sealed)
        env = collected.get("environment") or {}
        self._store.log(self._clock(), "procedure_executor", proc["id"],
                        {"procedure": name, "environment_ok": bool(env.get("ok")),
                         "reasons": list(env.get("reasons") or [])})
        if not env.get("ok"):
            return {"verified": False, "status": proc.get("status") or "draft",
                    "reason": "environment_insufficient",
                    "reasons": list(env.get("reasons") or []),
                    "probes": collected.get("probes") or {},
                    "records": len(collected.get("records") or [])}
        out = self.verify_procedure(name, probes=collected["probes"],
                                    repeat=repeat, sealed=sealed,
                                    matched_control=bool(parent is not None),
                                    scope=scope)
        out["environment"] = env
        out["records"] = len(collected.get("records") or [])
        out["probes"] = collected.get("probes") or {}
        # P0-5：验证结果进效果账本；环境不足记 exception、effect=None（未测能力）。
        try:
            if out.get("reason") == "environment_insufficient":
                self.record_effect("procedure.verify", None,
                                   pair_id=proc.get("id"),
                                   execution_mode="executor",
                                   effect_status="exception",
                                   outcome=0,
                                   detail={"procedure": name,
                                           "reason": out.get("reason")})
            else:
                self.record_effect("procedure.verify",
                                   1.0 if out.get("verified") else 0.0,
                                   pair_id=proc.get("id"),
                                   execution_mode="executor",
                                   outcome=1 if out.get("verified") else 0,
                                   detail={"procedure": name,
                                           "status": out.get("status")})
        except Exception as ex:
            logger.debug("procedure effect record failed (%s): %r", name, ex)
        return out

    def get_procedure(self, name: str, *, scope: str | None = None) -> dict | None:
        for it in reversed(self._store.all_items(include_metric=True)):
            if it["kind"] != "procedural":
                continue
            st = it.get("structured") or {}
            if st.get("procedure") != name:
                continue
            if scope is not None and str(it.get("scope") or "default") != str(scope):
                continue
            return {"id": it["id"], "procedure": st.get("procedure"),
                    "steps": st.get("steps") or [],
                    "pitfalls": st.get("pitfalls") or [],
                    "checks": st.get("checks") or [],
                    "conditions": st.get("conditions") or "",
                    "status": st.get("status") or "draft",
                    "outcome": st.get("outcome") or "success",
                    "evidence_ids": st.get("evidence_ids") or [],
                    "risk": st.get("risk") or "high",
                    "requires_approval": bool(st.get("requires_approval", True)),
                    "verification": st.get("verification") or {},
                    "violation_count": int(st.get("violation_count") or 0),
                    "scope": it.get("scope") or "default",
                    "valid_to": it.get("valid_to")}
        return None

    def list_procedures(self, *, scope: str | None = None) -> list[dict]:
        out = []
        for it in self._store.all_items():
            if it["kind"] != "procedural" or it.get("valid_to") is not None:
                continue
            st = it.get("structured") or {}
            if scope is not None and str(it.get("scope") or "default") != str(scope):
                continue
            out.append({"id": it["id"], "procedure": st.get("procedure"),
                        "steps": st.get("steps") or [], "risk": st.get("risk") or "high",
                        "status": st.get("status") or "draft",
                        "outcome": st.get("outcome") or "success",
                        "verification": st.get("verification") or {},
                        "violation_count": int(st.get("violation_count") or 0),
                        "requires_approval": bool(st.get("requires_approval", True)),
                        "scope": it.get("scope") or "default"})
        return out

    def apply_procedure(self, name: str, *, approved: bool = False,
                        scope: str | None = None) -> dict:
        """程序性记忆的执行闸：未批准一律返回 `needs_approval`，不执行。"""
        proc = self.get_procedure(name, scope=scope)
        if not proc:
            return {"applied": False, "reason": "not-found", "procedure": name}
        if str(proc.get("status") or "draft") in ("contradicted", "rejected"):
            return {"applied": False, "reason": "contradicted",
                    "procedure": name, "status": proc.get("status")}
        if int(proc.get("violation_count") or 0) >= PROCEDURE_VIOLATION_MAX:
            return {"applied": False, "reason": "violation_limit",
                    "procedure": name,
                    "violation_count": int(proc.get("violation_count") or 0)}
        if proc["requires_approval"] and not approved:
            return {"applied": False, "reason": "needs_approval",
                    "procedure": name, "steps": proc["steps"],
                    "risk": proc["risk"]}
        self._store.log(self._clock(), "procedure_apply", proc["id"],
                        {"procedure": name, "approved": bool(approved),
                         "violation_count": int(proc.get("violation_count") or 0)})
        return {"applied": True, "procedure": name, "steps": proc["steps"]}

    def record_procedure_violation(self, name: str, *, delta: int = 1,
                                   scope: str | None = None) -> dict:
        """P3-1 / `2611.14326` §4.3：运行时违规计数；超阈值后 apply 拒绝。"""
        proc = self.get_procedure(name, scope=scope)
        if not proc:
            return {"recorded": False, "reason": "not-found", "procedure": name}
        delta = max(1, int(delta))
        new_count = int(proc.get("violation_count") or 0) + delta
        verification = dict(proc.get("verification") or {})
        verification.update({"round": int(verification.get("round") or 0) + 1,
                             "violations": new_count})
        r = self.write_procedure(name, proc.get("steps") or [],
                                 {"type": "operator", "trust": 0.9,
                                  "ref": "procedure_violation"},
                                 scope=proc.get("scope") or "default",
                                 risk=proc.get("risk") or "high",
                                 status=proc.get("status") or "draft",
                                 outcome=proc.get("outcome") or "success",
                                 pitfalls=proc.get("pitfalls") or [],
                                 checks=proc.get("checks") or [],
                                 conditions=proc.get("conditions") or "",
                                 evidence_ids=proc.get("evidence_ids") or [],
                                 verification=verification,
                                 violation_count=new_count)
        self._store.set_valid_to(proc["id"], self._clock())
        self._store.add_version(r["id"], 0, r.get("content"), self._clock(),
                                "violation", [proc["id"]])
        return {"recorded": True, "procedure": name, "violation_count": new_count,
                "threshold": PROCEDURE_VIOLATION_MAX, "id": r["id"],
                "previous": proc["id"]}

    # --------------------------------------------------------------- 复核队列
    def _enqueue_rank_critical(self, hits: list[dict], budget: int = 3) -> list[str]:
        """把「复核有可能改变排序」的候选送进打标队列。  # paper:2210.03822

        判据是 **margin**，不是绝对分数带：
        `2607.25018` 明说固定 confidence threshold「no setting yields a formal bound」；
        `2210.03822` 则发现「classical **margin sampling** matches or outperforms all
        others」并且「**hyper-parameter-free** margin may often be all they need」。

        算法：复核能把 `importance` 抬到最高 `1.0`；若**抬高后能超过与相邻候选的
        importance 差**，顺序就可能变，值得复核。判据在**原始 importance 尺度**上做 ——
        `score` 里的 importance 是 min-max 归一化的，会把 0.02 的原始差放大成一个
        满量程的差，用它算边际会得出"永远翻不动"的错误结论。
        """
        cand: list[tuple[float, str]] = []
        for i, h in enumerate(hits):
            it = h["item"]
            if it.get("importance_llm") is not None:
                continue                          # 已复核过，不重复花钱
            imp = float(it.get("importance") or 0.0)
            head_room = 1.0 - imp                 # 复核最多能把它抬到多少
            if head_room <= 1e-9:
                continue                          # 已经是满分，复核涨不动
            nb = hits[i - 1] if i > 0 else (hits[1] if len(hits) > 1 else None)
            if nb is None:
                continue                          # 单条候选，无相对顺序可改变
            gap = abs(float(nb["item"].get("importance") or 0.0) - imp)
            if head_room > gap:
                ratio = gap / head_room
                cand.append((ratio, it["id"]))
        cand.sort()
        queued = []
        for _, item_id in cand[:max(0, int(budget))]:
            it = next(x["item"] for x in hits if x["item"]["id"] == item_id)
            if self._queue.enqueue(item_id, float(it.get("importance") or 0.0)):
                queued.append(item_id)
        return queued

    # ---------------------------------------------------------------- query
    def _utility_file(self) -> str:
        return f"{self.db_path}.utility.json"

    def _load_utility(self) -> dict:
        path = self._utility_file()
        try:
            mtime = os.stat(path).st_mtime
        except OSError:
            return {}
        if self._util_cache is not None and self._util_mtime == mtime:
            return self._util_cache
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            return {}
        if not isinstance(data, dict):
            data = {}
        self._util_cache, self._util_mtime = data, mtime
        return data

    def _save_utility(self, data: dict) -> None:
        tmp = self._utility_file() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        os.replace(tmp, self._utility_file())
        self._util_cache = data
        self._util_mtime = os.stat(self._utility_file()).st_mtime
        self._util_pending = 0

    def record_utility(self, item_ids: list[str], *, helpful: bool = True,
                       query_id: str | None = None,
                       effect: float | None = None,
                       status: str | None = None) -> dict:
        """回填「被检索后是否有用」。消费方在任务结束后调用。  # paper:2611.21478 §3

        P1-3：传 `query_id` 时只允许回填**本次检索真正交付**的 id（否证
        `2606.04329` 的「prompt 注入 ≠ 实际使用」混账）。
        """
        if query_id is not None:
            consumed = self._store.consumed_ids(str(query_id))
            missing = [i for i in item_ids if str(i) not in consumed]
            if missing:
                raise InvalidPayload(f"utility ids not consumed by {query_id}: {missing}")
        data = self._load_utility()
        items = data.setdefault("items", {})
        for iid in item_ids:
            rec = items.setdefault(iid, {"retrieved": 0, "helpful": 0})
            rec["retrieved"] = int(rec.get("retrieved") or 0) + 1
            if helpful:
                rec["helpful"] = int(rec.get("helpful") or 0) + 1
        self._save_utility(data)
        if query_id is not None:
            try:
                self._recall_ledger.mark_effect(
                    str(query_id), effect,
                    str(status or ("helpful" if helpful else "unhelpful")))
            except Exception as _ex:
                logger.debug("ledger mark_effect failed (%s): %r", query_id, _ex)
        return {"updated": len(item_ids), "helpful": bool(helpful)}

    # ------------------------------------------------------------ S2 utility 闭环
    def utility_helpful_rate(self, item_id: str) -> float:
        """该 item 的 helpful 率（冷启动/无记录 → 0.0）。

        helpful 口径 = 投递进 prompt 且回合正常结束（W4），不是深度有用性。
        """
        rec = (self._load_utility().get("items") or {}).get(str(item_id)) or {}
        retrieved = int(rec.get("retrieved") or 0)
        if retrieved <= 0:
            return 0.0
        return int(rec.get("helpful") or 0) / retrieved

    def _utility_melted(self) -> bool:
        """HM 熔断（Trojan Hippo 2605.01970 判据 14/15）：任一 kind 轴有样本
        且 helpful 率 = 0 → HM=0 结构性破坏签名 ⇒ 本轮 ranking 不加权。"""
        items = self._load_utility().get("items") or {}
        if not items:
            return False
        by_kind: dict[str, list[float]] = {}
        kind_of = {}
        for it in self._store.all_items(exclude_archived=True):
            kind_of[it["id"]] = str(it.get("kind") or "semantic")
        for iid, rec in items.items():
            retrieved = int((rec or {}).get("retrieved") or 0)
            if retrieved <= 0:
                continue
            kind = kind_of.get(str(iid), "semantic")
            by_kind.setdefault(kind, []).append(
                int((rec or {}).get("helpful") or 0) / retrieved)
        for rates in by_kind.values():
            if rates and sum(rates) / len(rates) == 0.0:
                return True
        return False

    def utility_distribution(self) -> dict:
        """AM/HM 双线 + helpful 率分桶直方（强化方案第 2 项 ⑩⑪）。

        观测层（概率性 helpful 分布）与注入层（ranking 乘子对照）分开报，
        禁止互相背书。空数据返回全零结构不抛错。
        """
        items = self._load_utility().get("items") or {}
        if not items:
            return {"am": 0.0, "hm": 0.0, "n_items": 0, "buckets": [0, 0, 0, 0, 0]}
        kind_of = {it["id"]: str(it.get("kind") or "semantic")
                   for it in self._store.all_items(exclude_archived=True)}
        by_kind: dict[str, list[float]] = {}
        buckets = [0, 0, 0, 0, 0]
        for iid, rec in items.items():
            retrieved = int((rec or {}).get("retrieved") or 0)
            if retrieved <= 0:
                continue
            rate = int((rec or {}).get("helpful") or 0) / retrieved
            by_kind.setdefault(kind_of.get(str(iid), "semantic"), []).append(rate)
            buckets[min(4, int(rate * 5))] += 1
        axes = [sum(v) / len(v) for v in by_kind.values() if v]
        if not axes:
            return {"am": 0.0, "hm": 0.0, "n_items": 0, "buckets": buckets}
        am = sum(axes) / len(axes)
        hm = 0.0
        if axes:
            prod = 1.0
            for a in axes:
                prod *= a
            hm = prod ** (1.0 / len(axes)) if prod > 0 else 0.0
        return {"am": round(am, 6), "hm": round(hm, 6),
                "n_items": sum(len(v) for v in by_kind.values()),
                "buckets": buckets}

    # ------------------------------------------------------------ E0 measurement
    def attribute_recall(self, recall_id: str, used_ids: list[str]) -> dict:
        """Mark one recall as used; only ``used_ids`` get access. Idempotent."""
        return self._recall_ledger.attribute(str(recall_id), list(used_ids))

    def retrieval_stats(self, *, mode: str | None = None,
                        since: float | None = None) -> dict:
        """Recall-side metrics. Rates are ``None`` when the denominator is 0."""
        return self._recall_ledger.stats(mode=mode, since=since)

    def recall_mode_stats(self) -> dict:
        """S3 策略统计面（F1 双口径，只读测量）。

        顶层键 = 按 recall_events.mode（请求 mode）分组，保留旧结构兼容下游；
        ``by_actual_source`` = 按 route_stats.actual_source 分组（真实来源，
        旧行无此键时归 ``null`` 组）。每组 {n, helpful_rate, am, hm}，am/hm 为单维占位。
        """
        rows = self._store._conn.execute(
            "SELECT mode, COUNT(*) AS n,"
            " SUM(CASE WHEN effect_status='helpful' THEN 1 ELSE 0 END) AS h"
            " FROM recall_events GROUP BY mode").fetchall()
        out: dict = {}
        for mode, n, h in rows:
            n = int(n or 0)
            rate = (int(h or 0) / n) if n else 0.0
            out[str(mode)] = {"n": n, "helpful_rate": round(rate, 6),
                              "am": round(rate, 6), "hm": round(rate, 6)}
        by_mode = {k: dict(v) for k, v in out.items()}
        src_rows = self._store._conn.execute(
            "SELECT COALESCE(json_extract(route_stats, '$.actual_source'), 'null') AS src,"
            " COUNT(*) AS n,"
            " SUM(CASE WHEN effect_status='helpful' THEN 1 ELSE 0 END) AS h"
            " FROM recall_events GROUP BY src").fetchall()
        by_actual: dict[str, dict] = {}
        for src, n, h in src_rows:
            n = int(n or 0)
            rate = (int(h or 0) / n) if n else 0.0
            by_actual[str(src)] = {"n": n, "helpful_rate": round(rate, 6),
                                   "am": round(rate, 6), "hm": round(rate, 6)}
        out["by_mode"] = by_mode
        out["by_actual_source"] = by_actual
        return out

    # ------------------------------------------------------------ S5 库健康
    def _fitness_of(self, item_id: str, content: str) -> float | None:
        """边际效用/token；无 utility 数据 → None（冷启动豁免，禁止退休）。"""
        rec = (self._load_utility().get("items") or {}).get(str(item_id)) or {}
        retrieved = int(rec.get("retrieved") or 0)
        if retrieved <= 0:
            return None
        helpful = int(rec.get("helpful") or 0)
        delta_utility = helpful - (retrieved - helpful)  # 正 - 负 计数差
        tokens = max(1, len(str(content or "")) // 2)
        return delta_utility / tokens

    def retire_by_fitness(self, *, epsilon_rate: float = 0.2,
                          min_retrieved: int = 3) -> dict:
        """概率退休（SkillSmith §3.2/§3.5 工程代理）：

        Pr(f_i>0|data)<ε 的贝叶斯后验在本仓无先验数据时不可得，
        用可观测代理：retrieved≥min_retrieved 且 helpful 率 < epsilon_rate
        （边际效用为负的证据）⇒ 退休。无数据条目永不退休（冷启动豁免）。
        每次退休同写 nogood 三元组 (A, scope, r)（18⑬），scope=kind@version，
        r=恢复条件。过期只收否决权保留诊断权（18⑭）：恢复路径见 restore_retired。
        """
        now = self._clock()
        retired: list[str] = []
        nogoods: list[dict] = []
        items = {it["id"]: it for it in self._store.all_items(
            include_metric=False, exclude_archived=True)}
        util = self._load_utility().get("items") or {}
        for iid, it in items.items():
            rec = util.get(iid) or {}
            retrieved = int(rec.get("retrieved") or 0)
            if retrieved < int(min_retrieved):
                continue
            rate = int(rec.get("helpful") or 0) / retrieved
            if rate >= float(epsilon_rate):
                continue
            fitness = self._fitness_of(iid, str(it.get("content") or ""))
            if fitness is None or fitness >= 0:
                continue
            scope = f"{it.get('kind')}@v{int(it.get('version') or 0)}"
            ng = {"a": [iid], "scope": scope,
                  "r": "restore when helpful_rate recovers above epsilon",
                  "fitness": round(float(fitness), 6),
                  "helpful_rate": round(rate, 6), "retrieved": retrieved}
            nogoods.append(ng)
            self._store.archive(iid, now)
            self._store.log(now, "retire.nogood", iid, ng)
            retired.append(iid)
        return {"retired": retired, "nogoods": nogoods}

    def restore_retired(self, item_id: str) -> dict:
        """恢复退休条目：先查 nogood 作用域——版本已变则否决权失效、
        诊断记录保留（只报告不清账）；作用域未变则恢复检索可见性。"""
        it = self._store.get(str(item_id))
        if it is None:
            return {"restored": False, "reason": "not_found"}
        rows = self._store._conn.execute(
            "SELECT detail FROM audit WHERE action='retire.nogood' AND target=?",
            (str(item_id),)).fetchall()
        scope_now = f"{it.get('kind')}@v{int(it.get('version') or 0)}"
        scope_expired = False
        import json as _json
        for (detail,) in rows:
            try:
                ng = _json.loads(detail)
            except Exception:
                continue
            if str(ng.get("scope") or "") != scope_now:
                scope_expired = True
        if it.get("tier") != "archived":
            return {"restored": False, "reason": "not_archived",
                    "scope_expired": scope_expired}
        # store.restore 存在（tier archived→short + archived_at NULL + valid_to NULL）
        self._store.restore(str(item_id), self._clock())
        return {"restored": True, "scope_expired": scope_expired}

    def consolidate_episodic(self, *, session: str = "") -> dict:
        """同 session episodic 合并前的冲突检（SkillSmith 判据 4：β<0 冲突禁合并）。

        本仓代理：两条 episodic bigram Jaccard 在 [0.3, 0.9) 且含对立词
        （completes/cancelled、success/fail 等）⇒ 判冲突 ⇒ 不合并。
        合并路径（无冲突）写一条 semantic 并 refs 溯源（slot 默认关时不执行）。
        """
        if not bool(self._slot("episodic_consolidation_enabled", False)):
            return {"merged": False, "reason": "disabled"}
        from .admission import bigram_jaccard
        rows = [it for it in self._store.all_items(
            include_metric=False, exclude_archived=True)
            if it.get("kind") == "episodic"
            and str((it.get("provenance") or {}).get("session")
                    or it.get("scope") or "") == str(session or "")]
        if len(rows) < 2:
            return {"merged": False, "reason": "too_few"}
        antonyms = (("completes", "cancelled"), ("success", "fail"),
                    ("succeeded", "failed"), ("done", "aborted"))
        for i in range(len(rows)):
            for j in range(i + 1, len(rows)):
                a = str(rows[i].get("content") or "").lower()
                b = str(rows[j].get("content") or "").lower()
                jac = bigram_jaccard(a, b)
                conflict = any((x in a and y in b) or (y in a and x in b)
                               for x, y in antonyms)
                if conflict and 0.3 <= jac < 0.9:
                    return {"merged": False, "blocked_conflict": True,
                            "pair": [rows[i]["id"], rows[j]["id"]]}
        return {"merged": False, "reason": "no_safe_batch"}

    def library_health(self) -> dict:
        """库健康报表：kind/status 分桶 + 峰值/最终双口径（SkillSmith 弱点 8）。"""
        items = self._store.all_items(include_metric=False, exclude_archived=False)
        by_kind: dict[str, int] = {}
        by_status: dict[str, int] = {}
        for it in items:
            by_kind[str(it.get("kind") or "?")] = by_kind.get(str(it.get("kind") or "?"), 0) + 1
            st = "archived" if it.get("tier") == "archived" else "active"
            by_status[st] = by_status.get(st, 0) + 1
        current = len(items)
        peak = current  # 无历史峰值表时以当前规模为下界峰值（明示口径）
        return {"by_kind": by_kind, "by_status": by_status,
                "current": current, "peak": peak}

    def export_dump(self, path: str, *, include_audit: bool = True) -> dict:
        """S7 导出逃生通道：只读 dump（items + audit + vectors 计数）。

        槽位 `export_enabled` 默认关；关时抛 InvalidPayload。
        只读：不改变库内任何行（用普通 SELECT，写目标文件）。
        """
        if not bool(self._slot("export_enabled", False)):
            from .errors import InvalidPayload
            raise InvalidPayload("export disabled (slot export_enabled=False)")
        import json as _json
        items = self._store.all_items(include_metric=False,
                                      exclude_archived=False)
        n_vectors = 0
        try:
            n_vectors = int(self._store._conn.execute(
                "SELECT COUNT(*) FROM item_vectors").fetchone()[0])
        except Exception:
            n_vectors = 0
        n_audit = 0
        with open(str(path), "w", encoding="utf-8") as fh:
            for it in items:
                rec = {"_table": "items"}
                rec.update({k: it.get(k) for k in
                            ("id", "kind", "content", "tier", "importance",
                             "created_at", "hash", "version")})
                fh.write(_json.dumps(rec, ensure_ascii=False) + "\n")
            if include_audit:
                for (ts, action, target, detail) in self._store._conn.execute(
                        "SELECT ts, action, target, detail FROM audit ORDER BY ts"):
                    n_audit += 1
                    fh.write(_json.dumps(
                        {"_table": "audit", "ts": ts, "action": action,
                         "target": target, "detail": detail},
                        ensure_ascii=False) + "\n")
            fh.write(_json.dumps({"_table": "vectors", "count": n_vectors},
                                 ensure_ascii=False) + "\n")
        return {"items": len(items), "audit": n_audit, "vectors": n_vectors}

    def retrieval_events(self, *, limit: int = 100,
                         mode: str | None = None) -> list[dict]:
        return self._recall_ledger.entries(limit=limit, mode=mode)

    def record_skip(self, query: str, reason: str = "") -> str:
        """E2-6: a pre-retrieval skip is a receipt, not a zero-result query."""
        now = self._clock()
        rid = f"Q-{int(now)}-{uuid.uuid4().hex[:6]}"
        self._recall_ledger.record(
            recall_id=rid, ts=now, query=query, mode="prefetch.skip",
            scope=None, k=0, n_hits=0, selected_ids=[], scores=[],
            zero_result=False, skipped=True,
            route_stats={"reason": str(reason)})
        return rid

    def write_stats(self, *, hours: int = 24) -> dict:
        """Write amplification split: raw turns vs derived memories."""
        rows = self._store.all_items(include_metric=True)
        raw_types = {"interaction", "user_message", "operator", "maintainer"}
        by_source: dict[str, int] = {}
        raw = derived = 0
        for r in rows:
            st = str(r.get("source_type") or "unknown")
            by_source[st] = by_source.get(st, 0) + 1
            if st in raw_types:
                raw += 1
            else:
                derived += 1
        total = len(rows)
        since = self._clock() - float(hours) * 3600.0
        writes = merges = gate_reject = 0
        for a in self._store.audit_since(since):
            action = a.get("action")
            if action == "write.gate":
                gate_reject += 1
                continue
            if action != "write":
                continue
            writes += 1
            try:
                detail = json.loads(a.get("detail") or "{}")
            except Exception:
                detail = {}
            if detail.get("status") == "merged":
                merges += 1
        return {
            "total": total,
            "by_source_type": by_source,
            "raw_count": raw,
            "derived_count": derived,
            "derived_ratio": (derived / total) if total else None,
            f"writes_{int(hours)}h": writes,
            f"merges_{int(hours)}h": merges,
            "gate_accept": sum(1 for r in rows
                               if r.get("source_channel")
                               and r.get("gate_status") == "accepted"),
            "gate_reject": gate_reject,
        }

    # ------------------------------------------------------------ E1 governance
    def record_task_result(self, task: str, method: str, *,
                           passed: bool,
                           evidence_ids: list[str] | None = None,
                           source: dict | None = None,
                           scope: str = "default",
                           gate_utility: float | None = None,
                           gate_surprise: float | None = None) -> dict:
        """Write a *verified* success method (an earlier design). Failure writes nothing."""
        if not passed:
            return {"written": False, "reason": "not-verified"}
        method = str(method or "").strip()
        if not method or len(method) > 2000:
            return {"written": False, "reason": "invalid-method"}
        if not evidence_ids:
            return {"written": False, "reason": "evidence-required"}
        src = dict(source or {"type": "task_trajectory", "trust": 0.6})
        r = self.write_procedure(
            name=str(task or "task")[:120], steps=[method], source=src,
            scope=scope, status="provisional", outcome="success",
            evidence_ids=list(evidence_ids),
            verification={"round": 0, "source": "task_result"},
            failure_modes=[], recovery_strategies=[],
            m_source="llm_self_report", source_channel="task_trajectory",
            gate_utility=gate_utility, gate_surprise=gate_surprise)
        r.update({"written": True, "method": method,
                  "m_source": "llm_self_report"})
        return r

    def maintain(self, *, dry_run: bool = True, scope: str | None = None,
                 purge: bool = False) -> dict:
        """E1-5: explainable maintenance. Age alone never deletes anything."""
        plan = maintenance_plan(self, scope=scope)
        counts: dict[str, int] = {}
        for d in plan:
            counts[d["action"]] = counts.get(d["action"], 0) + 1
        if dry_run:
            return {"dry_run": True, "decisions": plan, "counts": counts,
                    "purged": 0}
        now = self._clock()
        purged = 0
        with self._store.transaction():
            for d in plan:
                iid, action = d["item_id"], d["action"]
                if action == "ARCHIVE":
                    self._store.archive(iid, now)
                elif action == "DELETE":
                    self._store.tombstone(iid, now, reason="maintenance",
                                          detail={"reasons": d["reasons"]})
                    self._store.archive(iid, now)
                    if purge:
                        self._store.purge(iid, ts=now, reason="maintenance",
                                          detail={"reasons": d["reasons"]})
                        purged += 1
                self._store._conn.execute(
                    "INSERT INTO maintenance_log(ts,item_id,decision,reasons,policy,purged) "
                    "VALUES(?,?,?,?,?,?)",
                    (now, iid, action, json.dumps(d["reasons"], ensure_ascii=False),
                     "access-effects-unique-self", 1 if (action == "DELETE" and purge) else 0))
        self._store._commit()
        return {"dry_run": False, "decisions": plan, "counts": counts,
                "purged": purged}

    def maintenance_receipts(self, *, limit: int = 100) -> list[dict]:
        rows = self._store._conn.execute(
            "SELECT * FROM maintenance_log ORDER BY ts DESC, id DESC LIMIT ?",
            (int(limit),)).fetchall()
        out = []
        for row in rows:
            d = dict(row)
            try:
                d["reasons"] = json.loads(d.get("reasons") or "[]")
            except Exception as _ex:
                logger.debug("maintenance reasons json decode failed, keeping raw: %r", _ex)
            out.append(d)
        return out

    # ------------------------------------------------------------ E2 identity/belief
    def write_identity(self, content: str, *, source: dict,
                       slot: str = "self:identity",
                       evidence_ids: list[str] | None = None) -> dict:
        """SELF zone: user/maintainer only, protected, never evicted."""
        if not str(content or "").strip():
            raise InvalidPayload("identity content is empty")
        if str((source or {}).get("type")) not in {"interaction", "user_message", "maintainer"}:
            raise InvalidPayload("SELF requires user channel")
        chan = "maintainer" if str(source.get("type")) == "maintainer" else "user_message"
        return self.write("semantic", content, source,
                          structured={"self": True,
                                      "evidence_ids": list(evidence_ids or [])},
                          slot=slot, node_type="identity", memory_type="critical",
                          network="semantic", memory_tier="semantic",
                          source_channel=chan)

    def revise_identity(self, item_id: str, content: str, *,
                        source: dict) -> dict:
        """Revise SELF by version chain only; never invalidate/evict."""
        item = self._store.get(item_id)
        if item is None or str(item.get("node_type")) != "identity":
            raise InvalidPayload("not an identity item")
        if str((source or {}).get("type")) not in {"interaction", "user_message", "maintainer"}:
            raise InvalidPayload("SELF requires user channel")
        if not str(content or "").strip():
            raise InvalidPayload("identity content is empty")
        now = self._clock()
        digest = content_hash(content)
        version = int(item.get("version") or 0) + 1
        self._store.update_content(
            item_id, content, digest,
            importance=float(item.get("importance") or 0.5),
            provenance={"session": source.get("session"),
                        "tool": source.get("tool"), "ref": source.get("ref"),
                        "parents": [item_id]})
        self._store.add_version(item_id, version, content, now,
                                "revise_identity", [item_id])
        self._store.log(now, "identity.revise", item_id,
                        {"version": version, "actor": source.get("type")})
        return {"id": item_id, "status": "revised", "version": version,
                "protected": 1}

    def _belief_upsert(self, item_id: str, topic: str, stance: str,
                       confidence: float, support: int, contradict: int,
                       source_trust: float, evidence_refs: list[str],
                       last_confirmed: float | None) -> None:
        now = self._clock()
        self._store._conn.execute(
            """INSERT INTO belief_state(item_id,topic,stance,confidence,
               support_count,contradict_count,source_trust,evidence_refs,
               last_confirmed,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(item_id) DO UPDATE SET
               topic=excluded.topic, stance=excluded.stance,
               confidence=excluded.confidence,
               support_count=excluded.support_count,
               contradict_count=excluded.contradict_count,
               source_trust=excluded.source_trust,
               evidence_refs=excluded.evidence_refs,
               last_confirmed=excluded.last_confirmed,
               updated_at=excluded.updated_at""",
            (str(item_id), str(topic), str(stance), float(confidence),
             int(support), int(contradict), float(source_trust),
             json.dumps(list(evidence_refs), ensure_ascii=False),
             last_confirmed, now))
        self._store._commit()

    def observe_preference(self, topic: str, stance: str, *,
                           evidence_refs: list[str], source: dict,
                           confidence: float = 0.5) -> dict:
        if not str(topic or "").strip() or not str(stance or "").strip():
            raise InvalidPayload("preference requires topic/stance")
        if not evidence_refs:
            raise InvalidPayload("preference requires evidence_refs")
        if str((source or {}).get("type")) not in {"interaction", "user_message", "maintainer"}:
            raise InvalidPayload("preference requires user channel")
        slot = f"pref:{str(topic).strip()}"
        existing = [it for it in self._store.by_slot(slot, include_invalid=False)
                    if str(it.get("node_type")) == "preference"]
        if existing:
            old = existing[-1]
            state = self._store._conn.execute(
                "SELECT * FROM belief_state WHERE item_id=?", (old["id"],)).fetchone()
            if state is not None and str(state["stance"]) == str(stance):
                self._belief_upsert(old["id"], topic, stance,
                                    float(state["confidence"]),
                                    int(state["support_count"]) + 1,
                                    int(state["contradict_count"]),
                                    float(old.get("source_trust") or 0.5),
                                    list(json.loads(state["evidence_refs"] or "[]")) + list(evidence_refs),
                                    self._clock())
                return {"written": False, "action": "supported",
                        "item_id": old["id"],
                        "support_count": int(state["support_count"]) + 1,
                        "contradict_count": int(state["contradict_count"])}
            return self.revise_belief(old["id"], stance,
                                      evidence_refs=evidence_refs,
                                      source=source, confidence=confidence)
        chan = "maintainer" if str(source.get("type")) == "maintainer" else "user_message"
        r = self.write("semantic", f"偏好 {topic}：{stance}", source,
                       structured={"topic": topic, "stance": stance,
                                   "evidence_refs": list(evidence_refs),
                                   "preference": True},
                       slot=slot, node_type="preference",
                       network="semantic", memory_type="core",
                       source_channel=chan)
        self._belief_upsert(r["id"], topic, stance, confidence, 1, 0,
                            float(source.get("trust") or 0.5), list(evidence_refs),
                            self._clock())
        return {"written": True, "action": "created", "item_id": r["id"],
                "support_count": 1, "contradict_count": 0}

    def revise_belief(self, item_id: str, new_stance: str, *,
                      evidence_refs: list[str], source: dict,
                      confidence: float = 0.5) -> dict:
        old = self._store.get(item_id)
        if old is None:
            raise InvalidPayload("unknown belief item")
        state = self._store._conn.execute(
            "SELECT * FROM belief_state WHERE item_id=?", (item_id,)).fetchone()
        topic = str((state["topic"] if state else None)
                    or (old.get("structured") or {}).get("topic") or "")
        if not topic:
            raise InvalidPayload("belief has no topic")
        now = self._clock()
        self._store.invalidate(item_id, now, reason="belief-revised")
        chan = "maintainer" if str(source.get("type")) == "maintainer" else "user_message"
        r = self.write("semantic", f"偏好 {topic}：{new_stance}", source,
                       structured={"topic": topic, "stance": new_stance,
                                   "evidence_refs": list(evidence_refs),
                                   "belief": True, "supersedes": item_id},
                       slot=f"pref:{topic}", node_type="belief",
                       network="semantic", memory_type="core",
                       source_channel=chan)
        self._store.add_ref(r["id"], item_id, "supersedes")
        self._store.add_ref(item_id, r["id"], "superseded_by")
        old_contradict = int((state["contradict_count"] if state else 0) or 0) + 1
        self._belief_upsert(r["id"], topic, new_stance, confidence, 0,
                            old_contradict,
                            float(source.get("trust") or 0.5),
                            list(evidence_refs), now)
        if state is not None:
            self._store._conn.execute(
                "UPDATE belief_state SET contradict_count=?, updated_at=? WHERE item_id=?",
                (old_contradict, now, item_id))
            self._store._commit()
        return {"written": True, "action": "revised", "item_id": r["id"],
                "old_id": item_id, "support_count": 0,
                "contradict_count": old_contradict}

    # ------------------------------------------------------------ E2 lifecycle
    def promote(self, item_id: str, tier: str | None = None) -> dict:
        item = self._store.get(item_id)
        if item is None:
            raise InvalidPayload("unknown item")
        target = str(tier) if tier is not None else promotion_target(
            item, self._clock(), self._slot("promotion_thresholds", None))
        if not target:
            return {"promoted": False, "reason": "criteria-not-met"}
        if target not in MEMORY_TIERS:
            raise InvalidPayload(f"unknown memory_tier: {target}")
        prev = str(item.get("memory_tier") or "")
        if prev == target:
            return {"promoted": False, "reason": "already-at-tier"}
        now = self._clock()
        self._store._conn.execute(
            "UPDATE items SET memory_tier=? WHERE id=?", (target, item_id))
        self._store._commit()
        self._store.log(now, "lifecycle.promote", item_id,
                        {"from": prev, "to": target})
        return {"promoted": True, "from": prev, "to": target}

    def dream(self, *, window: int = 200, dry_run: bool = True,
              min_cluster: int = 3) -> dict:
        """E2-5: offline consolidation. Originals are never modified."""
        items = self._store.all_items(include_metric=False,
                                      exclude_archived=True)[-int(window):]
        clusters: list[dict] = []
        for it in items:
            bg = it.get("content_bg") or Store.encode_bigrams(it.get("content") or "")
            grams = {g for g in str(bg).split("\x1f") if g}
            for c in clusters:
                inter = len(grams & c["grams"])
                union = len(grams | c["grams"]) or 1
                if inter / union >= 0.5:
                    c["items"].append(it)
                    c["grams"] |= grams
                    break
            else:
                clusters.append({"items": [it], "grams": grams})
        candidates = []
        for c in clusters:
            if len(c["items"]) < int(min_cluster):
                continue
            text = summarize(c["items"], 400).strip()
            if not text:
                continue
            candidates.append({"text": text,
                               "evidence_ids": [x["id"] for x in c["items"]],
                               "cluster_size": len(c["items"])})
        if dry_run:
            return {"dry_run": True, "clusters": len(clusters),
                    "candidates": candidates, "written": []}
        written = []
        for cand in candidates:
            slot = "dream:" + content_hash(" ".join(cand["evidence_ids"]))[:24]
            if self._store.by_slot(slot, include_invalid=False):
                continue
            r = self.write("semantic", cand["text"],
                           {"type": "consolidation", "trust": 0.5, "tool": "dream"},
                           structured={"dream": True,
                                       "evidence_ids": cand["evidence_ids"]},
                           slot=slot, importance=0.5, node_type="concept",
                           network="semantic", memory_tier="semantic")
            for pid in cand["evidence_ids"]:
                self.link_derived(r["id"], pid, "consolidates_to")
            written.append(r["id"])
        return {"dry_run": False, "clusters": len(clusters),
                "candidates": candidates, "written": written}

    # ------------------------------------------------------------ E2 jobs
    def jobs_enqueue(self, kind: str, payload: dict | None = None, **kwargs) -> dict:
        return self._jobs.enqueue(kind, payload, **kwargs)

    def jobs_stats(self) -> dict:
        return self._jobs.stats()

    def jobs_pump(self, *, budget_ms: int = 50, max_jobs: int = 8) -> dict:
        if not bool(self._slot("jobs_enabled", False)):
            return {"skipped": True, "reason": "jobs-disabled"}
        start = time.monotonic()
        done = failed = 0
        for _ in range(int(max_jobs)):
            if (time.monotonic() - start) * 1000.0 >= float(budget_ms):
                break
            job = self._jobs.claim()
            if job is None:
                break
            try:
                kind = str(job["kind"])
                payload = job.get("payload") or {}
                if kind == "classify_skill":
                    iid = str(payload.get("item_id") or "")
                    it = self._store.get(iid)
                    if it is None:
                        raise InvalidPayload(f"unknown item: {iid}")
                    sk = classify_skill_kind(it["content"], it.get("structured"))
                    self._store._conn.execute(
                        "UPDATE items SET skill_kind=? WHERE id=?", (sk, iid))
                    self._store._commit()
                    self._jobs.finish(job["id"], {"skill_kind": sk})
                elif kind == "rebuild_fts":
                    from .fts import ensure_fts
                    ensure_fts(self._store)
                    self._jobs.finish(job["id"], {"ok": True})
                elif kind == "consolidate":
                    self.consolidate(str(payload.get("episode") or "default"))
                    self._jobs.finish(job["id"], {"ok": True})
                elif kind == "dedupe":
                    self._jobs.finish(job["id"], {"deduped": 0})
                elif kind == "extract_turn":
                    from .intelligence.ingest import run_extract_job
                    res = run_extract_job(self, payload)
                    if res.get("ingest_status") == "failed":
                        raise InvalidPayload(str(res.get("error") or "extract-failed"))
                    self._jobs.finish(job["id"], res)
                elif kind == "schema_link_turn":
                    from .intelligence.schema_links import run_schema_link_job
                    res = run_schema_link_job(self, payload)
                    self._jobs.finish(job["id"], res)
                elif kind == "schema_update_turn":
                    from .intelligence.schema_update import run_schema_update_job
                    res = run_schema_update_job(self, payload)
                    self._jobs.finish(job["id"], res)
                elif kind == "embed_item":
                    res = self.index_items(payload.get("item_ids"))
                    self._jobs.finish(job["id"], res)
                elif kind == "rebuild_page":
                    res = self.rebuild_page(
                        str(payload.get("page_type") or "topic_summary"),
                        str(payload.get("topic") or ""),
                        evidence_ids=payload.get("evidence_ids"))
                    self._jobs.finish(job["id"], res)
                else:
                    raise InvalidPayload(f"unknown job kind: {kind}")
                done += 1
            except Exception as ex:  # noqa: BLE001 — job failure is recorded
                self._jobs.fail(job["id"], f"{type(ex).__name__}: {ex}")
                failed += 1
        return {"done": done, "failed": failed,
                "elapsed_ms": round((time.monotonic() - start) * 1000.0, 1),
                "stats": self._jobs.stats()}

    # ------------------------------------------------------------ E3 intelligence
    def bind_intelligence(self, *, embedder=None, extractor=None,
                          vector_index=None, reranker=None,
                          schema_linker=None, schema_updater=None) -> dict:
        """Host injects the optional semantic components (no network in core)."""
        if embedder is not None:
            self._embedder = embedder
        if extractor is not None:
            self._extractor = extractor
        if vector_index is not None:
            self._vector_index = vector_index
        if reranker is not None:
            self._reranker = reranker
        if schema_linker is not None:
            self._schema_linker = schema_linker
        if schema_updater is not None:
            self._schema_updater = schema_updater
        return {"embedder": self._embedder is not None,
                "extractor": self._extractor is not None,
                "vector_index": self._vector_index is not None,
                "reranker": self._reranker is not None,
                "schema_linker": self._schema_linker is not None,
                "schema_updater": self._schema_updater is not None}

    def schema_unit_views(self, item_ids: list[str] | None = None):
        """Return parsed SchemaUnitView objects for active fact-level items."""
        from .intelligence.schema_units import schema_unit_view
        if item_ids is None:
            items = self._store.schema_unit_items()
        else:
            items = [self._store.get(str(i)) for i in item_ids]
        out = []
        for item in items:
            view = schema_unit_view(item) if item else None
            if view is not None:
                out.append(view)
        return out

    def schema_candidates(self, unit_id: str, k: int = 5):
        """Deterministic lexical candidates for one schema unit (no LLM)."""
        from .intelligence.schema_units import schema_unit_view
        target = self._store.get(str(unit_id))
        view = schema_unit_view(target) if target else None
        if view is None:
            return []
        items = self._store.schema_unit_items(scope=view.scope, as_of=self._clock())
        linked = {row["to_item_id"] for row in
                  self._store.schema_links_of(view.item_id, direction="out")}
        originals = {}
        ranked_inputs = []
        for item in items:
            iid = str(item.get("id") or "")
            if not iid or iid == view.item_id or iid in linked:
                continue
            st = item.get("structured") or {}
            schema = st.get("schema") or {}
            blob = " ".join([str(item.get("content") or ""),
                             " ".join(str(x) for x in (schema.get("keywords") or [])),
                             " ".join(str(x) for x in (schema.get("tags") or []))]).strip()
            if not blob:
                continue
            clone = dict(item)
            clone["content"] = blob
            clone["content_bg"] = None
            originals[iid] = item
            ranked_inputs.append(clone)
        if not ranked_inputs:
            return []
        query = " ".join([view.content, " ".join(view.keywords), " ".join(view.tags)])
        hits = score_items(query, ranked_inputs, now=self._clock())
        out = []
        for hit in hits:
            original = originals.get(str(hit["item"]["id"]))
            parsed = schema_unit_view(original) if original else None
            if parsed is not None:
                out.append(parsed)
            if len(out) >= int(k):
                break
        return out

    def schema_links(self, item_id: str | None = None, *,
                     direction: str = "both") -> list[dict]:
        if item_id is not None:
            return self._store.schema_links_of(
                str(item_id), now=self._clock(), direction=direction)
        rows = self._store._conn.execute(
            "SELECT * FROM schema_links WHERE valid_to IS NULL "
            "ORDER BY confidence DESC, created_at ASC, id ASC").fetchall()
        return [dict(r) for r in rows]

    @_transactional
    def link_schema_units(self, links, *, model_id: str = "",
                          prompt_version: str = "", turn_hash: str | None = None,
                          safe: bool = False) -> dict:
        """Validate already-host-produced links and persist accepted ones."""
        from .intelligence.schema_links import validate_schema_links
        now = self._clock()
        links = list(links or [])
        endpoint_ids = set()
        for link in links:
            endpoint_ids.add(str(getattr(link, "from_id", "") or ""))
            endpoint_ids.add(str(getattr(link, "to_id", "") or ""))
        endpoint_ids.discard("")
        views = {v.item_id: v for v in self.schema_unit_views(list(endpoint_ids))}
        active_ids = set()
        scopes = {}
        for iid in endpoint_ids:
            item = self._store.get(str(iid))
            if item is None:
                continue
            vt = item.get("valid_to")
            if vt is not None and float(vt) <= now:
                continue
            active_ids.add(str(iid))
            scopes[str(iid)] = str(item.get("scope") or "default")
        counts_rows = self._store._conn.execute(
            "SELECT from_item_id, COUNT(*) AS n FROM schema_links "
            "WHERE valid_to IS NULL GROUP BY from_item_id").fetchall()
        existing_counts = {str(r["from_item_id"]): int(r["n"]) for r in counts_rows}
        accepted, rejected = validate_schema_links(
            links, units_by_id=views, active_ids=active_ids, scopes=scopes,
            max_per_unit=int(self._slot("schema_link_max_per_unit", 8)),
            min_confidence=float(self._slot("schema_link_min_confidence", 0.6)),
            existing_counts=existing_counts, safe=bool(safe))
        written_ids = []
        for row in accepted:
            inserted, link_id = self._store.add_schema_link(
                from_item_id=row["from_id"], to_item_id=row["to_id"],
                relation=row["relation"], confidence=row["confidence"],
                reason=row["reason"], evidence=row["evidence"],
                model_id=str(model_id or ""), prompt_version=str(prompt_version or ""),
                scope=row["scope"],
                provenance={"turn_hash": turn_hash, "model_id": model_id,
                            "prompt_version": prompt_version},
                source_rank=row.get("source_rank"), source_score=row.get("source_score"),
                valid_from=now)
            if inserted:
                written_ids.append(link_id)
        self._store.log(now, "schema.link", None,
                        {"written": len(written_ids), "rejected": len(rejected),
                         "model_id": model_id, "prompt_version": prompt_version})
        return {"written": len(written_ids), "link_ids": written_ids,
                "rejected": rejected, "unit_ids": sorted(endpoint_ids)}

    @_transactional
    def apply_schema_patches(self, patches, *, model_id: str = "",
                             prompt_version: str = "", turn_hash: str | None = None) -> dict:
        """Apply host-proposed schema updates as versioned successors.

        The target item's ``content`` is never modified. The new item gets a
        ``supersedes`` edge and the old item is closed with ``valid_to``.
        """
        from .intelligence.schema_units import schema_unit_view
        if not bool(self._slot("schema_update_enabled", False)):
            return {"written": 0, "new_ids": [],
                    "rejected": [{"reason": "schema-update-disabled"}]}
        now = self._clock()
        accepted = []
        rejected = []
        new_ids = []
        min_conf = float(self._slot("schema_update_min_confidence", 0.7))
        for idx, patch in enumerate(patches or []):
            target_id = str(getattr(patch, "target_id", "") or "")
            target = self._store.get(target_id)
            view = schema_unit_view(target) if target else None
            if view is None:
                rejected.append({"index": idx, "target_id": target_id,
                                 "reason": "target-not-schema-unit"})
                continue
            if target.get("valid_to") is not None and float(target["valid_to"]) <= now:
                rejected.append({"index": idx, "target_id": target_id,
                                 "reason": "target-inactive"})
                continue
            try:
                confidence = float(getattr(patch, "confidence", 0.0))
            except (TypeError, ValueError):
                confidence = -1.0
            if not math.isfinite(confidence) or confidence < min_conf:
                rejected.append({"index": idx, "target_id": target_id,
                                 "reason": "low-confidence"})
                continue
            action = str(getattr(patch, "action", "update") or "update")
            if action not in {"update", "strengthen"}:
                rejected.append({"index": idx, "target_id": target_id,
                                 "reason": "action-not-allowed"})
                continue
            content = str(getattr(patch, "content", "") or "").strip()
            if len(content) < 4:
                rejected.append({"index": idx, "target_id": target_id,
                                 "reason": "content-too-short"})
                continue
            if normalize(content) == normalize(target.get("content") or ""):
                rejected.append({"index": idx, "target_id": target_id,
                                 "reason": "no-change"})
                continue
            base_st = dict(target.get("structured") or {})
            schema = dict(base_st.get("schema") or {})
            keywords = getattr(patch, "keywords", ()) or schema.get("keywords") or []
            tags = getattr(patch, "tags", ()) or schema.get("tags") or []
            schema.update({
                "content": content,
                "keywords": [str(x) for x in keywords],
                "tags": [str(x) for x in tags],
                "supersedes": target_id,
                "patch_reason": str(getattr(patch, "reason", "") or ""),
                "source_item_ids": list(base_st.get("source_item_ids") or []),
                "model_id": str(model_id or ""),
                "prompt_version": str(prompt_version or ""),
            })
            base_st["schema_unit"] = True
            base_st["schema"] = schema
            base_st["schema_key"] = "sha256:" + hashlib.sha256(
                content.encode("utf-8")).hexdigest()[:16]
            r = self.write(
                "semantic", content,
                {"type": "inference", "trust": 0.5, "session": None,
                 "parents": [target_id], "tool": "schema_update"},
                refs=[target_id],
                structured=base_st,
                importance=float(target.get("importance") or 0.5),
                slot=target.get("slot"), scope=target.get("scope"),
                node_type=target.get("node_type"), memory_type=target.get("memory_type"),
                network=target.get("network"), memory_tier=target.get("memory_tier"),
                schema_unit=True)
            new_id = str(r.get("id") or "")
            if not new_id or new_id == target_id:
                rejected.append({"index": idx, "target_id": target_id,
                                 "reason": "no-successor"})
                continue
            self._store.add_ref(new_id, target_id, "supersedes")
            self._store.add_ref(target_id, new_id, "superseded_by")
            self._store.set_valid_to(target_id, now)
            self._store.add_schema_link(
                from_item_id=new_id, to_item_id=target_id, relation="updates",
                confidence=confidence, reason=str(getattr(patch, "reason", "") or ""),
                model_id=str(model_id or ""), prompt_version=str(prompt_version or ""),
                scope=str(target.get("scope") or "default"),
                provenance={"turn_hash": turn_hash, "patch": True},
                valid_from=now)
            accepted.append({"target_id": target_id, "new_id": new_id,
                             "confidence": confidence})
            new_ids.append(new_id)
        self._store.log(now, "schema.update", None,
                        {"written": len(new_ids), "rejected": len(rejected),
                         "model_id": model_id, "prompt_version": prompt_version})
        return {"written": len(new_ids), "new_ids": new_ids,
                "accepted": accepted, "rejected": rejected}

    def _vector(self):
        if self._vector_index is not None:
            return self._vector_index
        if self._embedder is None:
            return None
        from .intelligence.vector_index import SqliteBruteForceIndex
        spec = self._embedder.spec
        self._vector_index = SqliteBruteForceIndex(
            self._store, dim=int(spec.dim), model_id=str(spec.model_id),
            nprobe=int(self._slot("ivf_nprobe", 0) or 0))
        return self._vector_index

    def index_items(self, item_ids: list[str] | None = None, *,
                    model_id: str | None = None) -> dict:
        """Embed and upsert item vectors. Explicit opt-in; never on write path."""
        if not bool(self._slot("intelligence_enabled", False)):
            return {"indexed": 0, "reason": "intelligence-disabled"}
        if self._embedder is None:
            return {"indexed": 0, "reason": "no-embedder"}
        spec = self._embedder.spec
        mid = str(model_id or spec.model_id)
        if item_ids is None:
            items = self._store.all_items(include_metric=False, exclude_archived=True)
        else:
            items = [it for it in (self._store.get(str(i)) for i in item_ids) if it]
        indexed = 0
        try:
            for start in range(0, len(items), 32):
                batch = items[start:start + 32]
                vecs = self._embedder.embed([str(it.get("content") or "") for it in batch])
                if len(vecs) != len(batch):
                    raise ValueError("embedder returned wrong batch size")
                for it, vec in zip(batch, vecs):
                    if len(vec) != int(spec.dim):
                        raise ValueError(f"dim mismatch: {len(vec)} != {spec.dim}")
                    self._vector().upsert(str(it["id"]), vec, model_id=mid,
                                          content_hash=str(it.get("hash") or ""),
                                          ts=self._clock())
                    indexed += 1
        except Exception as ex:  # noqa: BLE001 — host failure must not break core
            try:
                self.record_effect("intelligence.embed", None,
                                   execution_mode="batch",
                                   effect_status="exception",
                                   detail={"error": f"{type(ex).__name__}: {ex}"})
            except Exception as _ex:
                logger.debug("embed exception record failed: %r", _ex)
            return {"indexed": indexed, "error": f"{type(ex).__name__}: {ex}"}
        return {"indexed": indexed, "model_id": mid}

    def _hydrate_light_hits(self, hits: list[dict]) -> None:
        """Restore full item payloads for returned hits after light scoring.

        Candidate scoring deliberately skips JSON decoding for every row.
        Only hits that survive conflict marking need their public
        ``structured``/``provenance`` values, so fetch those by ID here.
        Chunk hits are not lightweight item rows and are left untouched.

        Batch the fetches: ``hits`` can be hundreds of scored candidates
        (419 raw rows all pass the lexical relevance gate on this corpus),
        and one ``Store.get`` per hit — each a separate SQL round-trip plus
        full-row JSON decode — cost more than the decode it saved. One
        ``WHERE id IN (...)`` query replaces all of them.
        """
        ids = []
        for hit in hits:
            item = hit.get("item") if isinstance(hit, dict) else None
            if not isinstance(item, dict) or item.get("kind") == "chunk":
                continue
            iid = str(item.get("id") or "")
            if iid:
                ids.append(iid)
        if not ids:
            return
        marks = ",".join("?" * len(ids))
        rows = self._store._conn.execute(
            f"SELECT * FROM items WHERE id IN ({marks})", tuple(ids)).fetchall()
        full_by_id = {str(r["id"]): self._store._row(r) for r in rows}
        for hit in hits:
            item = hit.get("item") if isinstance(hit, dict) else None
            if not isinstance(item, dict) or item.get("kind") == "chunk":
                continue
            full = full_by_id.get(str(item.get("id") or ""))
            if full is not None:
                hit["item"] = full

    def _active(self, item_id: str, *, as_of: float | None, scope: str | None,
                safe: bool) -> dict | None:
        it = self._store.get(str(item_id))
        if it is None or it.get("tier") == "archived":
            return None
        at = float(as_of if as_of is not None else self._clock())
        if it.get("valid_to") is not None and float(it["valid_to"]) <= at:
            return None
        if scope is not None and str(it.get("scope") or "default") != str(scope):
            return None
        if safe and int(it.get("tainted") or 0):
            return None
        return it

    def _schema_channel(self, q: str, *, k: int, as_of: float | None,
                        scope: str | None, safe: bool,
                        use_schema: bool | None = None) -> list[dict]:
        """Optional fifth channel: schema-unit lexical hits + linked units.

        This is deterministic and never calls the host linker; it only reads
        facts and links that were already admitted by ``link_schema_units``.
        """
        flag = (bool(use_schema) if use_schema is not None
                else bool(self._slot("schema_retrieval_enabled", False)))
        if not flag:
            return []
        units_key = (scope, as_of, safe, self._store.count())
        if self._schema_units_key == units_key and self._schema_units_cache is not None:
            units, index, prepared = self._schema_units_cache
        else:
            units = self._store.schema_unit_items(scope=scope, as_of=as_of, safe=safe)
            if not units:
                self._schema_units_key = units_key
                self._schema_units_cache = (units, {}, {})
                return []
            # Candidate prefilter: build a bigram inverted index over the same
            # blob that score_items() sees. A unit can only have relevance > 0
            # if at least one query bigram is in this index, so this is not a
            # heuristic truncation—only units with zero lexical overlap are
            # skipped.
            index: dict[str, list[str]] = {}
            prepared: dict[str, dict] = {}
            for it in units:
                st = it.get("structured") or {}
                schema = st.get("schema") or {}
                blob = " ".join(
                    [
                        str(it.get("content") or ""),
                        " ".join(str(x) for x in (schema.get("keywords") or [])),
                        " ".join(str(x) for x in (schema.get("tags") or [])),
                    ]
                ).strip()
                if not blob:
                    continue
                iid = str(it["id"])
                clone = dict(it)
                clone["content"] = blob
                # Precompute the packed candidate bigrams once. Without this,
                # score_items() calls normalize()+_bigrams() for every unit on
                # every query, which dominated the schema p95.
                clone["content_bg"] = Store.encode_bigrams(blob)
                prepared[iid] = clone
                for term in _bigrams(normalize(blob)):
                    index.setdefault(term, []).append(iid)
            self._schema_units_key = units_key
            self._schema_units_cache = (units, index, prepared)
        if not prepared:
            return []
        q_terms = _bigrams(normalize(q))
        if not q_terms:
            return []
        counts: dict[str, int] = {}
        for term in q_terms:
            for iid in index.get(term, ()):
                counts[iid] = counts.get(iid, 0) + 1
        if not counts:
            return []
        scan_max = int(self._slot("schema_scan_max", 8))
        ranked_ids = sorted(counts, key=lambda iid: (-counts[iid], iid))
        if scan_max > 0:
            ranked_ids = ranked_ids[:scan_max]
        originals = {str(it["id"]): it for it in units}
        scored = [prepared[iid] for iid in ranked_ids if iid in prepared]
        if not scored:
            return []
        hits = score_items(q, scored, now=self._clock())
        seed_ids = [str(h["item"]["id"]) for h in
                    hits[:min(max(int(k), 8), int(self._slot("schema_expand_seeds", 4)))]]
        out = []
        seen = set()
        for hit in hits:
            iid = str(hit["item"]["id"])
            if iid in seen:
                continue
            seen.add(iid)
            out.append({"item": originals[iid],
                        "score": float(hit.get("score") or 0.0),
                        "breakdown": {"schema": float(hit.get("score") or 0.0),
                                      "via_schema_link": False,
                                      "fusion": "rrf"}})
        max_links = int(self._slot("schema_expand_max", 8))
        min_conf = float(self._slot("schema_link_min_confidence", 0.6))
        for seed_id in seed_ids:
            for link in self._store.schema_links_of(seed_id, now=as_of or self._clock()):
                if float(link.get("confidence") or 0.0) < min_conf:
                    continue
                other_id = (str(link["to_item_id"]) if str(link["from_item_id"]) == seed_id
                            else str(link["from_item_id"]))
                if other_id in seen or other_id not in originals:
                    # If the linked unit is already a direct schema hit, mark it
                    # as link-expanded rather than dropping the edge.
                    existing = next((h for h in out
                                     if str(h["item"]["id"]) == other_id), None)
                    if existing is not None:
                        existing["breakdown"]["via_schema_link"] = True
                        existing["breakdown"]["link_from"] = seed_id
                    continue
                item = self._active(other_id, as_of=as_of, scope=scope, safe=safe)
                if item is None:
                    continue
                seen.add(other_id)
                out.append({"item": item, "score": float(link.get("confidence") or 0.0),
                            "breakdown": {"schema": float(link.get("confidence") or 0.0),
                                          "via_schema_link": True,
                                          "link_from": seed_id,
                                          "fusion": "rrf"}})
                if len(out) >= max(int(k), 8) + max_links:
                    return out
        return out

    def query_hybrid_v2(self, q: str, k: int = 8, *, as_of: float | None = None,
                        scope: str | None = None, safe: bool = True,
                        weights: dict | None = None, rerank: bool = False,
                        record_event: bool = True,
                        return_meta: bool = False,
                        use_schema: bool | None = None):
        """Lexical + vector + structured + entity graph, fused with RRF.

        Any optional channel failing is skipped (fail-open); lexical always runs.
        """
        if (not bool(self._slot("intelligence_enabled", False)
                     or self._embedder is not None)
                or self._embedder is None):
            return self.query(q, k=k, as_of=as_of, scope=scope, safe=safe)
        from .retrieval import rrf_fuse
        w = {"lexical": 0.40, "vector": 0.40, "structured": 0.10, "graph": 0.10}
        if isinstance(weights, dict):
            w.update({str(x): float(y) for x, y in weights.items()})
        # When the schema channel is active, schema units are a second view of
        # the same raw turns. Keep them out of the lexical/structured/vector
        # channels so a query does not scan ~2× the rows; the schema channel
        # reads them separately.
        schema_on = (bool(use_schema) if use_schema is not None
                     else bool(self._slot("schema_retrieval_enabled", False)))
        scan_filters = {"schema_unit": 0} if schema_on else None
        channels, rankings, by_id = [], [], {}
        # Embedding is an external HTTP call; run it concurrently with the
        # lexical scan instead of serializing both. Does not change ranking.
        embed_pool = None
        embed_future = None
        if self._embedder is not None:
            embed_pool = ThreadPoolExecutor(max_workers=1)
            embed_future = embed_pool.submit(self._embedder.embed, [str(q or "")])
        lexical = self.query(q, k=max(k, 16), as_of=as_of, scope=scope,
                             safe=safe, track=False, record_event=False,
                             filters=scan_filters)
        if lexical:
            channels.append("lexical")
            rankings.append([h["item"]["id"] for h in lexical])
            for h in lexical:
                by_id.setdefault(h["item"]["id"], h)
        vector_hits = []
        try:
            qv = (embed_future.result()[0] if embed_future is not None
                  else self._embedder.embed([str(q or "")])[0])
            vi = self._vector()
            if vi is not None:
                # Schema units are a second view read by the schema channel.
                # Exclude them before cosine scoring (not after ranking), so
                # they neither consume compute nor occupy vector top-k slots.
                # _active below still enforces time/scope/safety/hash checks.
                allowed_ids = (self._store.item_ids(schema_unit=False)
                               if schema_on else None)
                try:
                    vector_hits = vi.search(
                        qv, k=max(k * 2, 16),
                        model_id=self._embedder.spec.model_id,
                        allowed_item_ids=allowed_ids)
                except TypeError:
                    # Host-injected indexes may implement the older search
                    # signature; fall back to the pre-existing post-filter.
                    vector_hits = vi.search(qv, k=max(k * 2, 16),
                                            model_id=self._embedder.spec.model_id)
        except Exception as ex:  # noqa: BLE001 — vector is optional
            try:
                self.record_effect("intelligence.vector", None,
                                   execution_mode="query",
                                   effect_status="exception",
                                   detail={"error": f"{type(ex).__name__}: {ex}"})
            except Exception as _ex:
                logger.debug("vector exception record failed: %r", _ex)
            vector_hits = []
        finally:
            if embed_pool is not None:
                embed_pool.shutdown(wait=False)
        vrows = []
        for vh in vector_hits:
            it = self._active(vh.item_id, as_of=as_of, scope=scope, safe=safe)
            if it is None:
                continue
            if schema_on and int(it.get("schema_unit") or 0):
                continue
            meta = self._store._conn.execute(
                "SELECT content_hash FROM item_vectors WHERE item_id=? AND model_id=?",
                (vh.item_id, self._embedder.spec.model_id)).fetchone()
            if meta is None or str(meta["content_hash"]) != str(it.get("hash") or ""):
                continue
            hit = {"item": it, "score": float(vh.score),
                   "breakdown": {"vector": float(vh.score), "fusion": "rrf"}}
            vrows.append(hit)
            by_id.setdefault(it["id"], hit)
        if vrows:
            channels.append("vector")
            rankings.append([h["item"]["id"] for h in vrows])
        # structured exact channel (slot / structured text). This scan is skipped
        # when the core has never stored a structured payload; the lexical query
        # already scans the same items.
        toks = [t for t in str(q or "").lower().split() if t]
        srows = []
        if toks and self._structured_present is not False and not schema_on:
            if self._structured_present is None:
                sql = ("SELECT 1 FROM items WHERE (slot IS NOT NULL OR "
                       "(structured IS NOT NULL AND structured NOT IN ('{}','null','')) )")
                if schema_on:
                    sql += " AND schema_unit=0"
                sql += " LIMIT 1"
                row = self._store._conn.execute(sql).fetchone()
                self._structured_present = bool(row)
            if self._structured_present:
                for it in self._store.all_items(include_metric=False, exclude_archived=True,
                                                as_of=as_of, include_invalid=False,
                                                schema_unit=(0 if schema_on else None)):
                    if scope is not None and str(it.get("scope") or "default") != str(scope):
                        continue
                    if schema_on and int(it.get("schema_unit") or 0):
                        continue
                    blob = (str(it.get("slot") or "") + " " +
                            json.dumps(it.get("structured") or {}, ensure_ascii=False)).lower()
                    if any(t in blob for t in toks):
                        hit = {"item": it, "score": 1.0,
                               "breakdown": {"structured": 1.0, "fusion": "rrf"}}
                        srows.append(hit)
                        by_id.setdefault(it["id"], hit)
        if srows:
            channels.append("structured")
            rankings.append([h["item"]["id"] for h in srows[:max(k, 16)]])
        # entity graph channel: expand from lexical seeds
        grows = []
        try:
            from .intelligence.entities import EntityGraph
            seeds = [h["item"]["id"] for h in lexical[:5]]
            for row in EntityGraph(self).expand(seeds, hops=1, as_of=as_of):
                it = self._active(row["item_id"], as_of=as_of, scope=scope, safe=safe)
                if it is None:
                    continue
                hit = {"item": it, "score": float(row.get("score") or 0.5),
                       "breakdown": {"graph": float(row.get("score") or 0.5),
                                     "via_entity": row.get("via_entity"),
                                     "hop": row.get("hop"), "fusion": "rrf"}}
                grows.append(hit)
                by_id.setdefault(it["id"], hit)
        except Exception:
            grows = []
        if grows:
            channels.append("graph")
            rankings.append([h["item"]["id"] for h in grows])
        srows = self._schema_channel(q, k=max(k, 16), as_of=as_of,
                                     scope=scope, safe=safe,
                                     use_schema=use_schema)
        if srows:
            channels.append("schema")
            rankings.append([h["item"]["id"] for h in srows])
            w["schema"] = float(self._slot("schema_retrieval_weight", 0.10))
            for hit in srows:
                iid = str(hit["item"]["id"])
                existing = by_id.get(iid)
                if existing is None:
                    by_id[iid] = hit
                else:
                    bd = dict(existing.get("breakdown") or {})
                    bd.update({k: v for k, v in (hit.get("breakdown") or {}).items()
                               if k in ("schema", "via_schema_link", "link_from")})
                    existing["breakdown"] = bd
        if not channels:
            return self.query(q, k=k, as_of=as_of, scope=scope, safe=safe)
        ws = [w.get(name, 0.0) for name in channels]
        fused = rrf_fuse(rankings, weights=ws)
        out = []
        for iid, score in fused.items():
            h = by_id.get(iid)
            if h is None:
                continue
            h = dict(h)
            h["score"] = round(float(score), 6)
            bd = dict(h.get("breakdown") or {})
            bd["fusion"] = "rrf"
            bd["channels"] = list(channels)
            h["breakdown"] = bd
            out.append(h)
        out.sort(key=lambda h: (-h["score"], h["item"]["id"]))
        if rerank and self._reranker is not None:
            try:
                out = self._reranker.rerank(str(q or ""), out, k=k)
            except Exception as _ex:
                logger.debug("rerank failed, keeping base order: %r", _ex)
        out = out[:int(k)]
        # W2: route_stats 补 F1 三件套（actual_source/degraded/degraded_reason），
        # 与 recall 路同构——旧 weights/channels 键保留兼容历史解析。
        rid = (self._record_event(q, k, out, "hybrid_v2", scope=scope,
                                  route_stats={"weights": w, "channels": channels,
                                               "actual_source": "hybrid_v2",
                                               "degraded": False,
                                               "degraded_reason": ""})
               if record_event else None)
        if return_meta:
            return {"hits": out, "recall_id": rid, "channels": channels,
                    "weights": w}
        return out

    def entity_lookup(self, name: str, *, entity_type: str | None = None,
                      as_of: float | None = None) -> list[dict]:
        from .intelligence.entities import EntityGraph
        return EntityGraph(self).lookup(name, entity_type=entity_type, as_of=as_of)

    def graph_expand(self, item_ids: list[str], *, hops: int = 1,
                     as_of: float | None = None) -> list[dict]:
        from .intelligence.entities import EntityGraph
        out = []
        for row in EntityGraph(self).expand(item_ids, hops=hops, as_of=as_of):
            it = self._active(row["item_id"], as_of=as_of, scope=None, safe=True)
            if it is None:
                continue
            out.append({**row, "item": it})
        return out

    def ingest_turn(self, user_text: str | None, assistant_text: str | None, *,
                    extractor=None, source: dict | None = None,
                    session_id: str | None = None, inline: bool = False) -> dict:
        from .intelligence.ingest import Ingestor
        if extractor is not None:
            self._extractor = extractor
        return Ingestor(self, extractor=extractor or self._extractor).ingest_turn(
            user_text, assistant_text, extractor=extractor or self._extractor,
            source=source, session_id=session_id, inline=inline)

    def rebuild_page(self, page_type: str, topic: str, *,
                     evidence_ids: list[str] | None = None,
                     content: str | None = None) -> dict:
        from .intelligence.pages import rebuild_page as _rebuild
        return _rebuild(self, page_type, topic,
                        evidence_ids=evidence_ids, content=content)

    def chunks(self) -> list[dict]:
        """巩固产出的 chunk 行（只读）。给 `core_evolution.profile` 的召回口径用。"""
        return self._store.all_chunks()

    def update_working_state(self, session: str, *, goal: str | None = None,
                             step: int | None = None, state: dict | None = None) -> dict:
        from .working_state import update
        return update(self, session, goal=goal, step=step, state=state)

    def get_working_state(self, session: str) -> dict | None:
        from .working_state import get
        return get(self, session)

    def recall(self, q: str = "", k: int = 8, *, mode: str | None = None,
               **kwargs):
        """统一召回入口：按 mode 选择策略，异常一律回退旧 ``query``。"""
        from .recall import (RecallRequest, RecallResult, canonical_mode,
                             get_strategy)
        # W1 (spec §11): mode=None 时按纯启发式特征自动选策略；选择写进台账
        # (mode=recall:<canonical>)，策略失败仍 fail-open 回退 query()。
        # 显式 mode 优先，行为不变。无真实分布证据前不自动路由其余 12 策略。
        if mode is None:
            _q = str(q or "").strip()
            if not _q:
                mode = "global"
            elif kwargs.get("goal"):
                mode = "goal_directed"
            elif kwargs.get("session") and kwargs.get("working_state") is not None:
                mode = "state_grounded"
            elif self._long_query(_q):
                mode = "iterative"
            else:
                mode = "by_query"
        requested = mode
        canonical = canonical_mode(requested)
        extras = dict(kwargs)
        req = RecallRequest(
            q=str(q or ""), k=int(k), mode=canonical,
            filters=extras.pop("filters", None),
            as_of=extras.pop("as_of", None),
            safe=bool(extras.pop("safe", True)),
            levels=extras.pop("levels", None),
            unit=str(extras.pop("unit", "item")),
            track=bool(extras.pop("track", False)),
            goal=extras.pop("goal", None),
            session=extras.pop("session", None),
            scope=extras.pop("scope", None),
            working_state=extras.pop("working_state", None),
            budget=int(extras.pop("budget", 32)),
            extras=extras,
        )
        try:
            # E0-1: nested query calls must not write one event per strategy.
            # W4 治本 (spec §11): qid 在此生成并注入 req.extras，策略内部
            # query() 经 extras 白名单透传 event_id，使台账 recall_id 与
            # consume 审计 query_id 同 id（此前双 qid 导致回填永远查不到）。
            _now0 = self._clock()
            _outer_qid = f"Q-{int(_now0)}-{uuid.uuid4().hex[:6]}"
            req.extras["event_id"] = _outer_qid
            with suppress_events():
                strategy = get_strategy(canonical)
                res = strategy.run(self, req)
                if not isinstance(res, RecallResult):
                    res = RecallResult(hits=list(res or []))
        except Exception as exc:  # noqa: BLE001 — fail-open 是契约
            allowed = {"filters", "levels", "review_budget", "track", "as_of",
                       "include_invalid", "expand", "reserve_slots", "safe",
                       "scope", "unit", "fusion", "negative_only",
                       "relevance_mode", "auto_plan", "max_tokens", "rerank",
                       "share", "return_meta", "trace", "trace_meta",
                       "diversity", "diversity_top_n", "event_id"}
            qkw = {key: val for key, val in extras.items() if key in allowed}
            if req.filters is not None:
                qkw["filters"] = req.filters
            if req.levels is not None:
                qkw["levels"] = req.levels
            if req.as_of is not None:
                qkw["as_of"] = req.as_of
            qkw["safe"] = req.safe
            qkw["unit"] = req.unit
            with suppress_events():
                hits = self.query(req.q, req.k, **qkw)
            res = RecallResult(
                hits=hits,
                meta={"mode": canonical, "degraded": True,
                      "error": type(exc).__name__, "detail": str(exc)[:120],
                      "actual_source": "query_fallback",
                      "degraded_reason": f"exception:{type(exc).__name__}",
                      "activation": {"exception": True}},
            )
        res.meta.setdefault("mode", canonical)
        res.meta.setdefault("degraded", False)
        # F1: 请求 mode ≠ 实际来源。策略未自报来源时 meta_source_missing 显式记账。
        if not res.meta.get("actual_source"):
            res.meta["actual_source"] = canonical
            if not res.meta.get("degraded_reason"):
                res.meta["degraded_reason"] = "meta_source_missing"
        if res.meta.get("degraded") and not res.meta.get("degraded_reason"):
            res.meta["degraded_reason"] = str(
                res.meta.get("reason") or "identity_transform")
        now = self._clock()
        # W4 治本: 复用策略调用前生成的 _outer_qid（异常路径也已生成）。
        qid = locals().get("_outer_qid") or f"Q-{int(now)}-{uuid.uuid4().hex[:6]}"
        ids = [h.get("item", {}).get("id") for h in res.hits
               if isinstance(h, dict) and h.get("item")]
        scores = [round(float(h.get("score", 0.0)), 6) for h in res.hits
                  if isinstance(h, dict)]
        try:
            self._recall_ledger.record(
                recall_id=qid, ts=now, query=req.q,
                mode=f"recall:{canonical}", scope=req.scope, k=req.k,
                n_hits=len(res.hits), selected_ids=ids, scores=scores,
                zero_result=(len(res.hits) == 0),
                route_stats={
                    "degraded": bool(res.meta.get("degraded")),
                    "degraded_reason": str(
                        res.meta.get("degraded_reason")
                        or res.meta.get("reason") or ""),
                    "requested_mode": canonical,
                    "actual_source": str(res.meta.get("actual_source") or canonical),
                    "activation": res.meta.get("activation") or {},
                    "candidates_n": int(res.meta.get("candidates") or 0),
                },
            )
        except Exception as ex:  # noqa: BLE001 — measurement fail-open
            try:
                self.record_effect("recall.event", None,
                                   execution_mode="measurement",
                                   effect_status="exception",
                                   detail={"error": f"{type(ex).__name__}: {ex}"})
            except Exception as _ex:
                logger.debug("effect record failed (ignored): %r", _ex)
        res.meta["recall_id"] = qid
        return res

    def query(self, q: str, k: int = 8, filters: dict | None = None,
              levels: tuple[str, ...] | None = None,
              review_budget: int = 3, track: bool = True,
              as_of: float | None = None,
              include_invalid: bool = False,
              expand: int = 0,
              reserve_slots: int | None = None,
              safe: bool = False,
              scope: str | None = None,
              unit: str = "item",
              fusion: str | None = None,
              negative_only: bool = False,
              relevance_mode: str | None = None,
              auto_plan: bool = False,
              max_tokens: int | None = None,
              rerank=None,
              share: bool = False,
              return_meta: bool = False,
              trace: bool = False,
              trace_meta: dict | None = None,
              diversity: bool = False,
              diversity_top_n: int = 32,
              record_event: bool = True,
              event_mode: str | None = None,
              event_id: str | None = None,
              slot_current: bool | None = None,
              order: str = "score"):
        """`track=False` = **只读查询**：不写 last_access / access_count / 复核队列。

        评测必须只读（T27 ⑤）：实测同一 cfg、同一库连跑两次得 1.0 与 0.923 ——
        不是评测不稳定，是**评测自己在改动被评测对象**（touch 改了 recency 因子）。

        P0-4：`safe=True` 是**检索期信任门**：污点条目/未知权威不再进入默认
        上下文，但保留在 `quarantine` 供审计；负知识单列为 `negative_evidence`，
        不会被当成事实。`return_meta=True` 返回 dict（默认仍返回 list，向后兼容）。
        """
        now = self._clock()
        plan = plan_of(q) if auto_plan else None
        if plan:
            levels = tuple(plan["levels"])
            expand = max(int(expand), int(plan["expand"]))
            k = max(int(k), int(plan["k"]))
            if max_tokens is None:
                max_tokens = int(plan["token_budget"])
        rows = []
        light_item_rows = False
        if levels is None:
            # 配置槽位（P3 §3.2c T1：索引/检索策略是可进化对象）。
            # 显式传参优先 —— 默认值只在调用方省略时生效，这样进化改 config
            # 不会悄悄覆盖审计脚本里显式指定的 levels（那样 check 就测不到真东西）。
            _lv = str(self._slot("retrieval_levels", "item+chunk"))
            levels = ("item", "chunk") if _lv == "item+chunk" else ("item",)
        f = filters or {}
        if "item" in levels:
            # 归档过滤下推到 SQL，走 ix_items_tier
            load_light = (
                unit == "item"
                and mode_needs_light_rows(self, relevance_mode)
                and not _query_needs_structured(f, levels, expand, rerank, fusion,
                                                 order, negative_only)
            )
            rows.extend(self._store.all_items(
                include_metric=False,
                exclude_archived=True,
                as_of=as_of if as_of is not None else now,
                include_invalid=include_invalid,
                schema_unit=f.get("schema_unit"),
                include_structured=not load_light,
                include_provenance=not load_light))
            light_item_rows = load_light
        # 巩固把原 item 降为 archived（P2 §M5 ③），所以摘要必须可检索，
        # 否则「压完就查不到」——那是删记忆，不是巩固。
        if "chunk" in levels:
            rows.extend(self._store.all_chunks(
                as_of=as_of if as_of is not None else now,
                include_invalid=include_invalid,
                scope=scope))
        if scope is not None and not share:
            rows = [r for r in rows if str(r.get("scope") or "default") == str(scope)]
        elif scope is not None and share:
            # P3-2：跨 scope 共享只允许 authority>=tool 的条目
            rows = [r for r in rows
                    if str(r.get("scope") or "default") == str(scope)
                    or AUTHORITY_RANK.get(str(r.get("authority") or "unknown"), 0) >= 2]
        if f.get("kind") is not None:
            rows = [r for r in rows if r["kind"] == f["kind"]]
        if f.get("tier") is not None:
            rows = [r for r in rows if r["tier"] == f["tier"]]
        for _tax_key in ("node_type", "memory_type", "network", "memory_tier"):
            _want = f.get(_tax_key)
            if _want is not None:
                if isinstance(_want, (list, tuple, set)):
                    _wants = set(str(x) for x in _want)
                    # W7 双名兼容（query 主路，与 views.rows_for 同口径）
                    if _tax_key == "network" and ("working" in _wants or "experience" in _wants):
                        _wants |= {"working", "experience"}
                    rows = [r for r in rows if str(r.get(_tax_key)) in _wants]
                elif _tax_key == "network" and str(_want) in ("working", "experience"):
                    rows = [r for r in rows
                            if str(r.get(_tax_key)) in ("working", "experience")]
                else:
                    rows = [r for r in rows if str(r.get(_tax_key)) == str(_want)]
        if f.get("source_type") is not None:
            rows = [r for r in rows if str(r["source_type"]) == str(f["source_type"])]
        if f.get("schema_unit") is not None:
            want = bool(f["schema_unit"])
            rows = [r for r in rows if bool(int(r.get("schema_unit") or 0)) == want]
        # E1-3: explicit skill_kind filter; procedure network excludes factual
        # skills by default (legacy NULL rows remain retrievable).
        if f.get("skill_kind") is not None:
            rows = [r for r in rows
                    if str(r.get("skill_kind") or "") == str(f["skill_kind"])]
        if (str(f.get("network") or "") == "procedural"
                and not f.get("include_factual")):
            rows = [r for r in rows if str(r.get("skill_kind") or "") != "factual"]
        if f.get("min_importance") is not None:
            rows = [r for r in rows if r["importance"] >= float(f["min_importance"])]
        if f.get("min_authority") is not None:
            # 权威是**格**，不是布尔：按等级取 ≥ 门槛。
            floor_rank = AUTHORITY_RANK.get(str(f["min_authority"]), 0)
            rows = [r for r in rows
                    if AUTHORITY_RANK.get(str(r.get("authority") or "unknown"), 0) >= floor_rank]
        if f.get("depth") is not None:
            # T86：按记忆深度筛选（`2606.26806` 表层/情节/语义/目标）
            want = f["depth"]
            wants = set(want) if isinstance(want, (list, tuple, set)) else {want}
            rows = [r for r in rows if (r.get("depth") or "semantic") in wants]
        if f.get("exclude_tainted"):
            # 被污染的记忆不得进入决策（`2606.04329` 关系通道投毒）
            rows = [r for r in rows if not int(r.get("tainted") or 0)]
        if f.get("since_ts") is not None:
            rows = [r for r in rows if r["created_at"] >= float(f["since_ts"])]
        # I4 信号保鲜期进**检索门槛**（`2608.01964`）：过期信号只能做审计项。
        # 此前 `fresh()` 存在但 query 一次都没调 —— 判据写在设计里，机制是死的。
        # 例外：没有时间戳的行（chunk 行读不到 created_at）不判过期，
        # 否则巩固后的摘要会被整批排除，那不是"过期"而是"删记忆"。
        # 默认**标记**而不是过滤：过期条目仍是"审计项"，必须能被取出来核对
        # （test_freshness 正是靠 query 取回 200 天前的条目再断言它 stale）。
        # 消费方要"只要新鲜的"就显式传 filters={"fresh_only": True} ——
        # 门槛存在、可判、且有调用者，但不会把审计路径一起关死。
        for r in rows:
            if r.get("created_at") is not None:
                r["fresh"] = self.fresh(r, now=now)
        if f.get("fresh_only"):
            rows = [r for r in rows if r.get("fresh") is not False]
        # P2-3：约束模式只返回负知识（不是降低相关性阈值，而是换一个返回面）。
        if negative_only:
            rows = [r for r in rows if int(r.get("negative") or 0)
                    or int(r.get("polarity") or 0) == -1]

        # P1-2：检索单元粒度（item/segment/raw/chunk）——在**检索期**切换。
        if unit and unit != "item":
            rows = unit_rows(rows, unit)

        # P0-4：检索期信任门。`tainted` / `authority=unknown` 一律隔离，
        # 不再只靠调用方记得传 `exclude_tainted`（`2606.04329` RSR 由检索方式决定）。
        quarantine = [r for r in rows
                      if int(r.get("tainted") or 0)
                      or str(r.get("authority") or "unknown") == "unknown"]
        if safe:
            qids = {r["id"] for r in quarantine}
            rows = [r for r in rows if r["id"] not in qids]

        # 效用证据注入（`2611.21478`）：检索前把 `<db>.utility.json` 的统计挂到行上。
        # 只读、不改库；track=False 的评测因此完全不受影响。
        util = self._load_utility().get("items") or {}
        if util:
            for r in rows:
                rec = util.get(r["id"])
                if rec:
                    r["utility"] = rec

        # T89：词法层可切换（默认 bigram；bm25 需先过 A/B，判据见 spec/T89.md）
        mode = str(relevance_mode or self._slot("relevance_mode", "bigram"))
        stats = None
        if mode == "bm25":
            from .bm25 import CorpusStats
            stats = CorpusStats([r["content"] for r in rows])
        hits = score_items(q, rows, now=now, include_levels=levels,
                           relevance_mode=mode, stats=stats)
        # P1-3：候选级重排（只重排候选，不扩/缩候选集）。
        rerank_meta = None
        if rerank is not None and hits:
            from .rerank import NoopReranker, candidate_set_hash
            impl = NoopReranker() if rerank is True else rerank
            if isinstance(impl, str):
                from .rerank import LexicalUtilityReranker
                impl = LexicalUtilityReranker()
            ranked = dict(impl.rank(q, hits))
            for h in hits:
                h["rerank_score"] = ranked.get(h["item"]["id"], h.get("score", 0.0))
            hits.sort(key=lambda h: (-float(h.get("rerank_score", 0.0)), h["item"]["id"]))
            rerank_meta = {"candidate_set_hash": candidate_set_hash(hits),
                           "reranker": type(impl).__name__, "n": len(hits)}
        # P1-1：RRF 按名次融合（`2606.06473`）——只在不同量纲的通道间做，
        # 不把 relevance 与 importance 的绝对分数直接相加。
        if fusion == "rrf" and hits:
            by_score = [h["item"]["id"] for h in
                        sorted(hits, key=lambda x: (-x["score"], x["item"]["id"]))]
            by_rel = [h["item"]["id"] for h in
                      sorted(hits, key=lambda x: (-x["breakdown"]["relevance"],
                                                  x["item"]["id"]))]
            fused = rrf_fuse([by_score, by_rel])
            for h in hits:
                h["score"] = round(fused.get(h["item"]["id"], 0.0), 6)
            hits.sort(key=lambda x: (-x["score"], x["item"]["id"]))
        # 取代语义：被同 entity 负知识否决的正面陈述退场（`2603.14517` + `2601.02553`）。
        # 只降权不删除 —— 负知识要「可用于否决」，不是「抹掉历史」。
        # Light rows carry structured=None; superseded_by reads
        # structured.entity, so hydrate scored hits first (batched, by id).
        # Hydrating here — not after _mark_conflicts — because this check
        # is the first structured consumer on the query path.
        if light_item_rows:
            self._hydrate_light_hits(hits)
        for h in hits:
            sup = superseded_by(h["item"], rows)
            if sup:
                h["superseded_by"] = sup
            if sup:
                h["breakdown"]["violation"] = "superseded"
                h["score"] = round(h["score"] * SUPERSEDE_FACTOR, 4)
        hits.sort(key=lambda x: (-x["score"], x["item"]["id"]))
        # E0-2: access is attributed to delivered hits after budget/assemble,
        # not to candidates that may never reach the caller.
        # 复核预算花在**能改变排序**的候选上（`2210.03822` 的 margin）。
        # 只在返回的 k 条里挑 —— 排在第 k 名之外的条目翻不上来，复核也没有意义。
        if review_budget and review_budget > 0 and track:
            self._enqueue_rank_critical(hits[:k], budget=review_budget)
        self._emit("memory.query", {"q": q[:80], "hits": len(hits[:k])})
        # T90（`2610.22588` §3.4）：沿关系边做 hop-1 扩展。
        # 历史视图下，边有效期也必须按 as_of 判定（不能按-wall clock）。
        view_now = float(as_of) if as_of is not None else now
        if expand > 0:
            hits = self._expand_hits(hits, q, view_now, hops=int(expand),
                                     include_invalid=include_invalid)
        # T91：矛盾边入判定 —— 同时返回的互斥条目互相标记（`2605.09033` 的暴露面）。
        hits = self._mark_conflicts(hits, view_now)
        # S2 utility 乘子（强化方案第 2 项）：槽位默认关；开时按 helpful 率加权，
        # HM 熔断（任一 kind 轴全 unhelpful）时本轮不加权（Trojan Hippo 2605.01970）。
        if bool(self._slot("utility_in_ranking", False)) and not self._utility_melted():
            for h in hits:
                rate = self.utility_helpful_rate(h["item"]["id"])
                if rate > 0:
                    h["score"] = float(h.get("score") or 0.0) * (1.0 + 0.3 * rate)
                    h.setdefault("breakdown", {})["utility_rate"] = round(rate, 6)
        if light_item_rows:
            self._hydrate_light_hits(hits)
        # 被取代的条目也按字典序降级（`2602.00415` 的同一原则）；
        # hop-1 永远排在 hop-0 之后；冲突项排在无冲突项之后。
        hits.sort(key=lambda h: (h.get("breakdown", {}).get("violation") is not None,
                                 h.get("breakdown", {}).get("conflict") is not None,
                                 int(h.get("breakdown", {}).get("hop", 0)),
                                 -h.get("score", 0.0), h["item"]["id"]))
        if diversity and len(hits) >= 3:
            # P0-3：按约束/冲突/hop 分组，组内 DPP 重排；组间顺序不变。
            groups: dict[tuple, list[dict]] = {}
            for h in hits:
                b = h.get("breakdown", {})
                key = (b.get("violation") is not None,
                       b.get("conflict") is not None,
                       int(b.get("hop", 0)))
                groups.setdefault(key, []).append(h)
            ordered = []
            for key in sorted(groups):
                ordered.extend(dpp_order(groups[key], top_n=diversity_top_n))
            hits = ordered
        # W6: slot_current（同 slot 版本链只留当前版；槽默认关，关时逐字现行）。
        # 当前版=同 slot 里 version 最大者（并列取 created_at 最新）。
        _want_current = (bool(self._slot("slot_current_enabled", False))
                         if slot_current is None else bool(slot_current))
        if _want_current:
            _best: dict = {}
            for _h in hits:
                _it = _h.get("item") or {}
                _s = _it.get("slot")
                if not _s:
                    continue
                _key = (int(_it.get("version") or 0),
                        float(_it.get("created_at") or 0.0))
                _cur = _best.get(str(_s))
                if _cur is None or _key > _cur[0]:
                    _best[str(_s)] = (_key, _h)
            _keep = {id(v[1]) for v in _best.values()}
            hits = [h for h in hits
                    if not (h.get("item") or {}).get("slot")
                    or id(h) in _keep]
        out = self._assemble(hits, k, reserve_slots)
        for h in out:
            if h["item"].get("kind") == "chunk":
                h["evidence_ids"] = list(h["item"].get("parents") or [])
        budget_used = sum(max(1, len(str(h["item"].get("content") or "")) // 2) for h in out)
        dropped_for_budget = 0
        if max_tokens is not None:
            packed, used = [], 0
            for h in out:
                cost = max(1, len(str(h["item"].get("content") or "")) // 2)
                if used + cost > int(max_tokens):
                    dropped_for_budget += 1
                    continue
                packed.append(h)
                used += cost
            out, budget_used = packed, used
        # E2-3: optional gravity ordering. Default "score" is untouched.
        if order == "gravity":
            prof = str(self._slot("decay_profile", "kind-layered"))
            for h in out:
                it = h["item"]
                age = max(0.0, now - float(it.get("created_at") or now))
                ret = retention_for(str(it.get("kind") or "semantic"),
                                    float(it.get("importance") or 0.0),
                                    float(it.get("decay_rate") or 0.0),
                                    age, profile=prof,
                                    access_count=int(it.get("access_count") or 0))
                h["gravity"] = gravity(it, now, ret)
            out.sort(key=lambda h: (-float(h.get("gravity") or 0.0),
                                    h["item"]["id"]))
        # W4 治本 (spec §11): event_id 透传时复用外层 id（recall() 的台账 id），
        # 使 consume 审计与 recall_events 同 id——此前双 qid 导致
        # record_utility 的 consumed_ids 校验永远查不到（生产库零对齐实测）。
        qid = str(event_id) if event_id else f"Q-{int(now)}-{uuid.uuid4().hex[:6]}"
        # E0-1: one event per user-level query. Measurement failure must not
        # break retrieval.
        if (record_event and bool(self._slot("recall_events", True))
                and events_enabled()):
            try:
                self._recall_ledger.record(
                    recall_id=qid, ts=now, query=q,
                    mode=str(event_mode or "query"), scope=scope, k=k,
                    n_hits=len(out),
                    selected_ids=[h["item"]["id"] for h in out],
                    scores=[round(float(h.get("score", 0.0)), 6) for h in out],
                    zero_result=(len(out) == 0),
                    budget_used=budget_used,
                    dropped=dropped_for_budget,
                    route_stats=(self._route_stats.get("last")
                                 if fusion == "rrf" else None),
                )
            except Exception as ex:  # noqa: BLE001 — fail-open by contract
                try:
                    self.record_effect(
                        "recall.event", None, execution_mode="measurement",
                        effect_status="exception",
                        detail={"error": f"{type(ex).__name__}: {ex}"})
                except Exception as _ex:
                    logger.debug("recall.event record failed (ignored): %r", _ex)
        # E0-2: delivered hits get access; candidates that never reached the
        # caller no longer inflate access_count.
        if track:
            for h in out:
                iid = h["item"]["id"]
                self._store.touch(iid, now, float(h["item"]["importance"]))
                rec = util.setdefault(iid, {"retrieved": 0, "helpful": 0})
                rec["retrieved"] = int(rec.get("retrieved") or 0) + 1
            # 节流：每 20 次查询落一次盘。每次查询都写 JSON 会把 P95 抬高。
            self._util_pending += 1
            if self._util_pending >= 20:
                self._save_utility({"items": util})
        trace_id = None
        if trace:
            tmeta = dict(trace_meta or {})
            trace_id = self.record_trace({
                "ts": now, "query": q, "session": tmeta.get("session"),
                "generation": tmeta.get("generation", 0),
                "harness_version": tmeta.get("harness_version"),
                "snapshot_id": tmeta.get("snapshot_id"),
                "retrieved_ids": [h["item"]["id"] for h in out],
                "answer": (str(out[0]["item"].get("content") or "")[:200] if out else None),
                "gold": tmeta.get("gold"), "outcome": tmeta.get("outcome"),
                "tokens": budget_used, "split": tmeta.get("split") or "dev",
                "relation_type": tmeta.get("relation_type"),
                "source": tmeta.get("source") or "host",
                "parent_trace": tmeta.get("parent_trace"),
                "detail": {"query_id": qid, "safe": bool(safe), "scope": scope,
                           "k": k, "levels": list(levels)},
            })["trace_id"]
        self._store.log(now, "query", None,
                        {"q": q[:80], "k": k, "hits": len(hits[:k]),
                         "levels": list(levels), "query_id": qid,
                         "consumed": [h["item"]["id"] for h in out],
                         "safe": bool(safe), "scope": scope})
        self._store.log(now, "consume", None,
                        {"query_id": qid, "ids": [h["item"]["id"] for h in out]})
        # Hebbian 更新只在**图参与了本次检索**时发生（expand>0）：否则每条普通查询都要
        # 多一次 UPDATE，侧指标门（S-9 分配 1.1）会把它判成退化。
        if track and expand > 0:
            self._store.reinforce_refs([h["item"]["id"] for h in out],
                                       eta=HEBBIAN_ETA, lam=HEBBIAN_LAMBDA, cap=EDGE_W_CAP)
        if return_meta:
            return {
                "hits": out,
                "quarantine": quarantine,
                "negative_evidence": [h for h in out
                                      if int(h["item"].get("negative") or 0)
                                      or h["item"].get("polarity") == -1],
                "vetoed": [h for h in out if h.get("superseded_by")],
                "query_id": qid,
                "recall_id": qid,
                "trace_id": trace_id,
                "safe": bool(safe),
                "scope": scope,
                "plan": plan,
                "budget_used": budget_used,
                "dropped_for_budget": dropped_for_budget,
                "rerank": rerank_meta,
            }
        return out

    def query_ex(self, q: str, **kwargs) -> dict:
        """P0-4 的显式返回：`{hits, quarantine, negative_evidence, vetoed, query_id}`。"""
        kwargs["return_meta"] = True
        return self.query(q, **kwargs)

    def _policy_snapshot(self, mode: str) -> str:
        """TREE 包：策略快照串（纯函数，只读现行槽位，确定性口径）。"""
        return (f"{mode}|iter={int(self._slot('iterative_long_min', 8) or 8)}"
                f"|auto={1 if self._slot('recall_auto_context', False) else 0}")

    def _record_event(self, q: str, k: int, out: list[dict], mode: str,
                      *, scope: str | None = None,
                      route_stats: dict | None = None,
                      budget_used: int | None = None,
                      dropped: int = 0,
                      parent_id: str | None = None,
                      policy_id: str | None = None) -> str | None:
        """Record one wrapper-level event; never break the query path."""
        if not bool(self._slot("recall_events", True)) or not events_enabled():
            return None
        # TREE 包：policy_id 缺省组装快照串（显式传入优先）；parent_id 恒缺省 NULL，
        # 真血缘只由 RECURSION 包计划执行上下文写入。
        if policy_id is None:
            policy_id = self._policy_snapshot(str(mode))
        now = self._clock()
        rid = f"Q-{int(now)}-{uuid.uuid4().hex[:6]}"
        ids = [h["item"]["id"] for h in out]
        try:
            self._recall_ledger.record(
                recall_id=rid, ts=now, query=q, mode=str(mode), scope=scope,
                k=int(k), n_hits=len(out), selected_ids=ids,
                scores=[round(float(h.get("score", 0.0)), 6) for h in out],
                zero_result=(len(out) == 0), budget_used=budget_used,
                dropped=dropped, route_stats=route_stats,
                parent_id=parent_id, policy_id=policy_id)
        except Exception as ex:  # noqa: BLE001 — measurement fail-open
            try:
                self.record_effect("recall.event", None,
                                   execution_mode="measurement",
                                   effect_status="exception",
                                   detail={"error": f"{type(ex).__name__}: {ex}"})
            except Exception as _ex:
                logger.debug("effect record failed (ignored): %r", _ex)
            return None
        return rid

    def query_fused(self, q: str, channels: tuple[str, ...] = ("item", "chunk"),
                    k: int = 8, **kwargs) -> list[dict]:
        """P1-5：跨层 RRF 融合（`2606.06473`：按名次，不按分数）。

        每层各自检索，只用名次融合；同一条目在 item/chunk 两层都出现时
        名次相加，避免某一层的量纲压过另一层。返回 hits 带 `breakdown.fusion`。
        """
        rankings: list[list[str]] = []
        by_id: dict[str, dict] = {}
        for level in channels:
            args = dict(kwargs)
            args.pop("levels", None)
            args.pop("record_event", None)
            res = self.query(q, k=max(k, 32), levels=(level,), track=False,
                             return_meta=False, record_event=False, **args)
            rankings.append([h["item"]["id"] for h in res])
            for h in res:
                by_id.setdefault(h["item"]["id"], h)
        fused = rrf_fuse(rankings)
        out = []
        for iid, score in fused.items():
            h = by_id.get(iid)
            if not h:
                continue
            h = dict(h)
            h["score"] = round(score, 6)
            h["breakdown"] = dict(h.get("breakdown") or {})
            h["breakdown"]["fusion"] = "rrf"
            h["breakdown"]["channels"] = list(channels)
            out.append(h)
        out.sort(key=lambda h: (-h["score"], h["item"]["id"]))
        self._record_event(q, k, out[:k], "fused")
        return out[:k]

    def _record_routes(self, channels: list[str], rankings: list[list[str]],
                       selected_ids: set[str]) -> dict:
        """P0-1：记录每路候选/入选/独占/top1，先量再改权重。"""
        selected = {str(x) for x in selected_ids}
        all_sets = {name: {str(x) for x in ranking}
                    for name, ranking in zip(channels, rankings)}
        meta: dict = {}
        for name, ranking in zip(channels, rankings):
            ids = [str(x) for x in ranking]
            mine = selected & all_sets[name]
            others = set().union(*(all_sets[o] for o in channels if o != name)) \
                if len(channels) > 1 else set()
            meta[name] = {
                "candidates": len(ids),
                "selected": len(mine),
                "unique": len(mine - others),
                "top1_in_final": bool(ids and ids[0] in selected),
            }
            acc = self._route_stats["channels"].setdefault(
                name, {"calls": 0, "candidates": 0, "selected": 0,
                       "unique": 0, "top1_in_final": 0})
            acc["calls"] += 1
            acc["candidates"] += meta[name]["candidates"]
            acc["selected"] += meta[name]["selected"]
            acc["unique"] += meta[name]["unique"]
            acc["top1_in_final"] += 1 if meta[name]["top1_in_final"] else 0
        self._route_stats["calls"] += 1
        self._route_stats["last"] = meta
        return meta

    @staticmethod
    def _fresh_quota(hits: list[dict], k: int, quota: int) -> list[dict]:
        """P1-1：保证 top-k 里至少有 quota 条最新条目；默认 quota=0 不启用。"""
        if quota <= 0 or k <= 0 or len(hits) <= k:
            return hits[:k]
        q = min(int(quota), int(k))
        head = list(hits[:k])
        newest = sorted(hits, key=lambda h: (float((h.get("item") or {}).get("created_at") or 0.0),
                                             str((h.get("item") or {}).get("id") or "")),
                        reverse=True)[:q]
        must = {str((h.get("item") or {}).get("id")) for h in newest}
        for cand in newest:
            cid = str((cand.get("item") or {}).get("id"))
            if any(str((h.get("item") or {}).get("id")) == cid for h in head):
                continue
            for idx in range(len(head) - 1, -1, -1):
                hid = str((head[idx].get("item") or {}).get("id"))
                if hid not in must:
                    head[idx] = cand
                    break
        for h in head:
            if str((h.get("item") or {}).get("id")) in must:
                h.setdefault("breakdown", {})["fresh_quota"] = True
        return head

    def query_hybrid(self, q: str, k: int = 8, *, return_meta: bool = False,
                     fresh_quota: int | None = None,
                     route_weights: list[float] | dict | None = None,
                     **kwargs) -> list[dict] | dict:
        """P1-1：三路并行 + RRF（bigram / BM25 / 结构化 exact）。

        P0-1：`return_meta=True` 时返回每路赢家；默认仍返回 list（向后兼容）。
        P1-1：`fresh_quota` / `route_weights` 默认读配置且默认关闭/等权。
        """
        args = dict(kwargs)
        args.pop("relevance_mode", None)
        args.pop("return_meta", None)
        args.setdefault("track", False)
        args.setdefault("review_budget", 0)
        args["record_event"] = False
        n = max(k, 32)
        lexical = self.query(q, k=n, relevance_mode="bigram", **args)
        bm25 = self.query(q, k=n, relevance_mode="bm25", **args)
        # 结构化 exact：q 的 token 命中 structured 的槽/实体/kind
        toks = [t for t in str(q).lower().split() if t]
        rows = self._store.all_items(include_metric=True)
        rows += self._store.all_chunks(as_of=self._clock())
        scored = []
        for r in rows:
            blob = json.dumps(r.get("structured") or {}, ensure_ascii=False).lower()
            slot = str(r.get("slot") or "").lower()
            hit = sum(1 for t in toks if t in blob or t in slot)
            if hit:
                scored.append((hit, str(r["id"])))
        scored.sort(key=lambda x: (-x[0], x[1]))
        structured_ids = [iid for _h, iid in scored]
        channels = ["bigram", "bm25", "structured"]
        rankings = [[h["item"]["id"] for h in lexical],
                    [h["item"]["id"] for h in bm25],
                    structured_ids]
        rw = route_weights if route_weights is not None else \
            self._slot("hybrid_route_weights", None)
        if isinstance(rw, dict):
            weights = [float(rw.get(name, 1.0)) for name in channels]
        elif rw is not None:
            weights = [float(x) for x in rw]
        else:
            weights = None
        fused = rrf_fuse(rankings, weights=weights)
        by_id = {}
        for hits in (lexical, bm25):
            for h in hits:
                by_id.setdefault(h["item"]["id"], h)
        # 结构化通道命中的条目可能没被词法召回：按 id 从存储取回
        for iid in structured_ids:
            if iid in by_id:
                continue
            it = self._store.get(iid)
            if it:
                by_id[iid] = {"item": it, "score": 0.0,
                              "breakdown": {"relevance": 0.0, "recency": 0.0,
                                            "importance": 0.0, "structure": 0.0,
                                            "utility": 0.5, "indirect": False,
                                            "violation": violation_of(it, now=self._clock())}}
        out = []
        for iid, score in fused.items():
            h = by_id.get(iid)
            if not h:
                continue
            h = dict(h)
            h["score"] = round(score, 6)
            h["breakdown"] = dict(h.get("breakdown") or {})
            h["breakdown"]["fusion"] = "rrf"
            h["breakdown"]["channels"] = list(channels)
            out.append(h)
        out.sort(key=lambda h: (-h["score"], h["item"]["id"]))
        fq = self._slot("hybrid_fresh_quota", 0) if fresh_quota is None else fresh_quota
        out = self._fresh_quota(out, k, int(fq or 0))
        meta = self._record_routes(channels, rankings,
                                   {h["item"]["id"] for h in out[:k]})
        self._record_event(q, k, out[:k], "hybrid", route_stats=meta)
        if return_meta:
            return {"hits": out[:k], "route_meta": meta}
        return out[:k]

    def _corpus_fingerprint(self, now: float) -> tuple:
        """指纹覆盖 CorpusStats 的完整输入集（items 非 metric/非 archived + chunks）。

        `all_items(as_of=now)` 的可见集还受 valid_from/valid_to 时点约束；
        `now` 由调用方时钟传入，同一 now 内的指纹可比。为使缓存不返回
        时点漂移的结果，指纹混入 `now` 取整到秒——时钟跨秒即失效，安全降级。
        """
        conn = self._store._conn
        row = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(length(content)),0), "
            "COALESCE(MAX(created_at),0), COALESCE(MAX(version),0), "
            "COALESCE(SUM(length(hash)),0) "
            "FROM items WHERE kind != 'metric' AND tier != 'archived' "
            "AND valid_from <= ? AND (valid_to IS NULL OR valid_to > ?)",
            (float(now), float(now))).fetchone()
        crow = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(length(summary)),0), "
            "COALESCE(MAX(start_ts),0), COALESCE(MAX(end_ts),0) "
            "FROM chunks WHERE (valid_from IS NULL OR valid_from <= ?) "
            "AND (valid_to IS NULL OR valid_to > ?)",
            (float(now), float(now))).fetchone()
        return (int(now), tuple(row), tuple(crow))

    def query_expanded(self, q: str, k: int = 8, *, expansion_limit: int = 3,
                       max_df_ratio: float = 0.05, rerank_expanded: bool | None = None,
                       stats_cache: bool | None = None, parallel_fetch: bool | None = None,
                       expansion_gate: dict | None = None, **kwargs) -> list[dict]:
        """P0-2：首轮结果原样保留，只追加扩展词召回到的新 id。

        这是 recall-side 扩展，不重排首轮；扩展异常时 fail-open 返回首轮。

        R7（SAG2 `2610.22588` §3，bench `sag2.py:732-753/:985`）：多 term 时
        按 term 轮询交错取数防热词吞没；hop0 头部 `min(5,k)` 条标记
        ``breakdown["protected"]``（仅克隆，不改原 hit）。R5：slot
        ``expansion_rerank``（默认 False）开时，`base∪extra` 同池按融合分
        重排、protected 头部钉住、DPP 只动 top10；无二次召回。
        """
        args = dict(kwargs)
        args.pop("track", None)
        args.pop("return_meta", None)
        args.pop("rerank_expanded", None)
        args.pop("stats_cache", None)
        args.pop("parallel_fetch", None)
        args.pop("expansion_gate", None)
        args["record_event"] = False
        base = self.query(q, k=max(k, 32), track=False, **args)
        if not base:
            self._record_event(q, k, [], "expanded")
            return []
        # Slice C (D1): expansion gate. Only the *expansion* stage is gated;
        # the base query always runs, so a confident head can only save
        # expansion cost, never base recall. Decision recorded on clones.
        gate_cfg = expansion_gate if isinstance(expansion_gate, dict) else self._slot("expansion_gate", {})
        gate_features: dict | None = None
        gate_skip = False
        if isinstance(gate_cfg, dict) and gate_cfg.get("enabled"):
            from .expansion import lexical_features as _lex_feats
            gate_features = _lex_feats(base)
            gate_skip = (float(gate_features["top1"]) >= float(gate_cfg.get("top1_min", 0.9))
                         and float(gate_features["top1_gap_ratio"]) >= float(gate_cfg.get("gap_min", 0.3)))
            try:
                self.record_effect("expansion.gate", None, execution_mode="query",
                                   effect_status="skipped" if gate_skip else "expanded",
                                   detail={"features": gate_features})
            except Exception as _ex:  # noqa: BLE001 — audit is best-effort
                logger.debug("expansion.gate effect record failed: %r", _ex)
        if gate_skip:
            out_base: list[dict] = []
            for idx, h in enumerate(base[:min(5, k, len(base))]):
                clone = dict(h)
                clone["breakdown"] = dict(h.get("breakdown") or {})
                clone["breakdown"]["protected"] = True
                clone["breakdown"]["gate"] = {"expanded": False, "features": gate_features}
                out_base.append(clone)
            for h in base[min(5, k, len(base)):]:
                clone = dict(h)
                clone["breakdown"] = dict(h.get("breakdown") or {})
                clone["breakdown"]["gate"] = {"expanded": False, "features": gate_features}
                out_base.append(clone)
            out = out_base[:k]
            self._record_event(q, k, out, "expanded")
            return out
        try:
            from .bm25 import CorpusStats
            now = self._clock()
            # W2 (spec §11): 开箱默认开——D2 实测 −23% p50 且写入即失效有变异验齿。
            use_cache = (bool(stats_cache) if stats_cache is not None
                         else bool(self._slot("expansion_stats_cache", True)))
            stats = None
            if use_cache:
                fp = self._corpus_fingerprint(now)
                cached = getattr(self, "_stats_cache", None)
                if cached is not None and cached[0] == fp:
                    stats = cached[1]
            if stats is None:
                rows = self._store.all_items(include_metric=False, exclude_archived=True,
                                              as_of=now)
                rows += self._store.all_chunks(as_of=now)
                stats = CorpusStats([str(r.get("content") or "") for r in rows])
                if use_cache:
                    try:
                        self._stats_cache = (fp, stats)
                    except Exception as _ex:  # noqa: BLE001 — cache is best-effort
                        logger.debug("stats cache store failed: %r", _ex)
            seed_hits = base[:2]
            seeds = [str((h.get("item") or {}).get("content") or "") for h in seed_hits]
            seed_scores = [float(h.get("score") or 0.0) for h in seed_hits]
            terms = expand_terms(q, seeds, stats, limit=expansion_limit,
                                 max_df_ratio=max_df_ratio, seed_scores=seed_scores)
            seen = {str((h.get("item") or {}).get("id")) for h in base}
            per_term: list[list[dict]] = []
            # Slice B (D3) → W1: 真并行解封。条件=参数/槽开 且 store_thread_local 开
            # （每线程一连接，官方正统解）；任一不满足逐字现行串行、顺序不变。
            _want_par = (bool(parallel_fetch) if parallel_fetch is not None
                         else bool(self._slot("parallel_fetch_enabled", False)))
            if _want_par and bool(getattr(self._store, "_thread_local_on", False)) \
                    and len(terms) > 1:
                _pool = ThreadPoolExecutor(max_workers=min(8, len(terms)))
                per_term = list(_pool.map(
                    lambda t: self.query(t, k=max(k, 32), track=False, **args),
                    terms))
                _pool.shutdown(wait=True)
            else:
                for term in terms:
                    per_term.append(self.query(term, k=max(k, 32), track=False, **args))
            # R7: round-robin interleave across per-term lists (sag2.py:732-753).
            extra: list[dict] = []
            depth = max((len(lst) for lst in per_term), default=0)
            for rank in range(depth):
                for ti, lst in enumerate(per_term):
                    if rank >= len(lst):
                        continue
                    h = lst[rank]
                    iid = str((h.get("item") or {}).get("id"))
                    if iid in seen:
                        continue
                    seen.add(iid)
                    clone = dict(h)
                    clone["breakdown"] = dict(h.get("breakdown") or {})
                    clone["breakdown"]["expansion"] = True
                    clone["breakdown"]["expansion_term"] = terms[ti]
                    extra.append(clone)
            # R7: mark hop0 protected head on clones only (base dicts untouched).
            protected_n = min(5, k, len(base))
            out_base: list[dict] = []
            for idx, h in enumerate(base[:protected_n]):
                clone = dict(h)
                clone["breakdown"] = dict(h.get("breakdown") or {})
                if idx < protected_n:
                    clone["breakdown"]["protected"] = True
                out_base.append(clone)
            out_base += base[protected_n:]
            merged = out_base + extra
            # W2 (spec §11): 开箱默认开——R5 只重排已有命中、无二次召回。
            rerank = (bool(rerank_expanded) if rerank_expanded is not None
                      else bool(self._slot("expansion_rerank", True)))
            if rerank and extra:
                # R5: same-pool re-sort by fused score, protected head pinned.
                head = [h for h in merged if h.get("breakdown", {}).get("protected")]
                rest = [h for h in merged if not h.get("breakdown", {}).get("protected")]
                rest.sort(key=lambda h: (-float(h.get("score") or 0.0),
                                         str((h.get("item") or {}).get("id") or "")))
                pooled = head + rest
                merged = dpp_order(pooled, top_n=10) if len(pooled) >= 3 else pooled
                if head:
                    # Keep the protected block as a contiguous prefix after
                    # DPP (extras may not precede it; tail keeps DPP order).
                    pinned = [h for h in merged if h.get("breakdown", {}).get("protected")]
                    tail = [h for h in merged if not h.get("breakdown", {}).get("protected")]
                    merged = pinned + tail
            out = merged[:k]
            self._record_event(q, k, out, "expanded")
            return out
        except Exception:
            self._record_event(q, k, base[:k], "expanded")
            return base[:k]

    def query_diverse(self, q: str, k: int = 8, **kwargs) -> list[dict]:
        kwargs["diversity"] = True
        return self.query(q, k=k, **kwargs)


    def query_zones(self, q: str, k: int = 8, **kwargs) -> dict:
        """P1-4：三区返回 —— hits / negative_evidence / vetoed（negative 不作答案）。"""
        res = self.query_ex(q, k=k, **kwargs)
        hits = [h for h in res["hits"]
                if not (int(h["item"].get("negative") or 0)
                        or int(h["item"].get("polarity") or 0) == -1)]
        return {"hits": hits,
                "negative_evidence": res.get("negative_evidence") or [],
                "vetoed": res.get("vetoed") or [],
                "quarantine": res.get("quarantine") or [],
                "query_id": res.get("query_id"),
                "plan": res.get("plan")}

    def open(self, chunk_id: str) -> dict:
        """P1-5：摘要链回原文（chunk → parents → item），按需下钻。"""
        chunk = self._store.get_chunk(chunk_id)
        if not chunk:
            return {"chunk": None, "parents": [], "items": [], "reason": "not-found"}
        try:
            import json as _json
            parents = _json.loads(chunk.get("parents") or "[]")
        except (TypeError, ValueError):
            parents = []
        items = [self._store.get(pid) for pid in parents]
        items = [it for it in items if it]
        return {"chunk": {"id": chunk["id"], "summary": chunk.get("summary"),
                          "raw": chunk.get("raw"), "parents": parents,
                          "valid_from": chunk.get("valid_from"),
                          "authority": chunk.get("authority"),
                          "tainted": int(chunk.get("tainted") or 0)},
                "parents": parents, "items": items, "level": "chunk"}

    def assemble_context(self, q: str, *, budget_tokens: int = 1000,
                         fmt: str = "text", attribute: bool = True,
                         **kwargs) -> dict:
        """P3-3：确定性上下文装配器（`2606.17016` 稳定前缀 / `2309.02427` 工作记忆视图）。

        同一状态同一查询 → 字节一致（stable id 排序）；预算按估算 token 打包，
        溢出时返回 dropped 收据，不无声截断。

        E0-2：`attribute=True` 时只对**真正进入上下文**的 id 记 access，
        候选/被预算丢弃的条目不记。
        """
        import hashlib
        kwargs.setdefault("track", False)
        res = self.query_ex(q, k=kwargs.pop("k", 16), **kwargs)
        candidates = sorted(res["hits"], key=lambda h: str(h["item"]["id"]))
        # 分层：先 chunk 摘要，再 item 原文；同层按 id 稳定排序
        chunks = [h for h in candidates if h["item"].get("kind") == "chunk"]
        items = [h for h in candidates if h["item"].get("kind") != "chunk"]
        chosen, used, dropped = [], 0, 0
        for h in chunks + items:
            cost = max(1, len(str(h["item"].get("content") or "")) // 2)
            if used + cost > int(budget_tokens):
                dropped += 1
                continue
            chosen.append(h)
            used += cost
        chosen.sort(key=lambda h: (0 if h["item"].get("kind") == "chunk" else 1,
                                   str(h["item"]["id"])))
        used_ids = [h["item"]["id"] for h in chosen]
        if attribute:
            self.attribute_recall(res.get("query_id"), used_ids)
        lines = [f"[{h['item'].get('kind')}:{h['item']['id']}] {h['item'].get('content')}"
                 for h in chosen]
        text = "\n".join(lines)
        return {"text": text, "ids": used_ids,
                "token_estimate": used, "dropped": dropped,
                "context_key": hashlib.sha256(text.encode("utf-8")).hexdigest()[:16],
                "query_id": res.get("query_id"),
                "recall_id": res.get("recall_id") or res.get("query_id"),
                "used_ids": used_ids}

    @staticmethod
    def _assemble(hits: list[dict], k: int, reserve_slots: int | None) -> list[dict]:
        """T92：给 hop>0 条目预留名额，避免被 hop-0 挤掉（论文 protected 的可执行版）。"""
        hop_n = [h for h in hits if int(h.get("breakdown", {}).get("hop", 0)) > 0]
        if not hop_n:
            return hits[:k]
        r = HOP_RESERVE_MAX if reserve_slots is None else int(reserve_slots)
        r = max(0, min(int(r), k))
        if r == 0:
            return hits[:k]
        hop_0 = [h for h in hits if int(h.get("breakdown", {}).get("hop", 0)) == 0]
        # 同一颗种子的后代优先（先补满一条链，再轮到下一颗种子），否则 2 跳永远轮不到。
        order = {h["item"]["id"]: i for i, h in enumerate(hop_0)}
        hop_n.sort(key=lambda h: (order.get(h["breakdown"].get("root"), 999),
                                  int(h["breakdown"].get("hop", 0)),
                                  -float(h.get("score", 0.0)), h["item"]["id"]))
        picked = hop_0[:k - r] + hop_n[:r]
        if len(picked) < k:
            chosen = {id(h) for h in picked}
            rest = [h for h in hits if id(h) not in chosen]
            picked += rest[:k - len(picked)]
        return picked[:k]

    def _mark_conflicts(self, hits: list[dict], now: float) -> list[dict]:
        """给同时出现的互斥条目打 `breakdown.conflict = 对端 id`。

        Old implementation called ``refs_of`` once per hit (one SQL round-trip
        each, over every relation). ``contradicts_between`` does a single
        indexed query restricted to ``relation='contradicts'`` with both
        endpoints in the hit set, so cost scales with contradict edges
        among hits, not with hit count or total refs.
        """
        if not hits:
            return hits
        by_id = {h["item"]["id"]: h for h in hits}
        for f, t in self._store.contradicts_between(list(by_id), now=now):
            if f == t:
                continue
            for src, peer in ((f, t), (t, f)):
                hit = by_id.get(src)
                if hit is not None:
                    hit.setdefault("breakdown", {}).setdefault("conflict", peer)
        return hits

    def provenance_path(self, from_id: str, to_id: str, *, max_hops: int = 3,
                        now: float | None = None, as_of: float | None = None) -> list[dict]:
        """T91：从 from 到 to 的有向证据链（BFS，最多 max_hops 跳）。

        返回 `[{"from","to","relation"}]`；无路径返回 `[]`。
        边有效期：`now` 缺省取 `as_of`，再缺省取当前时钟。
        """
        ts = float(now if now is not None else (as_of if as_of is not None else self._clock()))
        frontier = [(from_id, [])]
        seen = {from_id}
        for _ in range(int(max_hops)):
            nxt = []
            for node, path in frontier:
                for f, t, rel, _w in self._store.refs_of(node, now=ts):
                    if f != node:
                        continue
                    step = path + [{"from": f, "to": t, "relation": rel}]
                    if t == to_id:
                        return step
                    if t not in seen:
                        seen.add(t)
                        nxt.append((t, step))
            frontier = nxt
            if not frontier:
                break
        return []

    def _expand_hits(self, hits: list[dict], q: str, now: float, *, hops: int,
                     include_invalid: bool = False) -> list[dict]:
        """hop-1 扩展：邻居**必须自己有证据**，不能借父条的证据（`2610.22588` §3.2）。"""
        seen = {h["item"]["id"] for h in hits}
        out = list(hits)
        for h in hits:
            h.setdefault("breakdown", {})["hop"] = 0
        frontier = list(hits[:EXPAND_SEEDS])
        for hop in range(1, hops + 1):
            nxt = []
            for seed in frontier:
                pid = seed["item"]["id"]
                pent = (seed["item"].get("structured") or {}).get("entity")
                for f, t, rel, w_ref in self._store.refs_of(pid, now=now):
                    nid = t if f == pid else f
                    if nid in seen:
                        continue
                    item = self._store.get(nid)
                    if not item or item.get("tier") == "archived":
                        continue
                    if not include_invalid and item.get("valid_to") is not None:
                        if float(item["valid_to"]) <= now:
                            continue
                    own = _relevance(q, item["content"])          # 本条自己的证据
                    ent = (item.get("structured") or {}).get("entity")
                    if own <= 0.0 and not (pent and ent and pent == ent):
                        continue                                   # 不借父条的证据
                    seen.add(nid)
                    # Hebbian 边权作为乘子（`2604.16839`：共激活过的连接更容易再被走）
                    wfac = 1.0 + EDGE_GAIN * (max(0.0, float(w_ref)) - HEBBIAN_ETA) / (EDGE_W_CAP - HEBBIAN_ETA)
                    sc = float(seed["score"]) * (HOP_DECAY ** hop) * wfac
                    entry = {"item": item, "score": round(sc, 4),
                             "breakdown": {"hop": hop, "parent": pid,
                                           "root": seed.get("breakdown", {}).get("root", pid),
                                           "relation": rel,
                                           "edge_weight": round(float(w_ref), 4),
                                           "evidence": round(own, 4),
                                           "violation": violation_of(item, now=now)}}
                    out.append(entry)
                    nxt.append(entry)
            frontier = nxt
            if not frontier:
                break
        return out

    # --------------------------------------------------------------- series
    def link_derived(self, child_id: str, parent_id: str,
                     relation: str = "derived_from") -> dict:
        """登记「派生边」：父失效时，子会被级联失效（T82 的级联路径）。"""
        self._store.add_ref(child_id, parent_id, relation)
        self._store.log(self._clock(), "link", child_id,
                        {"to": parent_id, "relation": relation})
        return {"from": child_id, "to": parent_id, "relation": relation}

    def invalidate(self, item_id: str, *, reason: str = "", by: str = "",
                   at: float | None = None, cascade: bool = True,
                   max_depth: int = 3) -> dict:
        """显式让一条事实失效（`2501.13956`）：不覆盖、不删除，只关闭它的有效期区间。

        与 `superseded_by` 的分工：那是**写入时**的冲突判定（新条 vs 旧条），
        这里是**显式**的失效动作（人/核决定某条不再为真）。失效不删除正文，
        `query(as_of=历史时点)` 仍可取回 —— 「曾经真」是可审计的历史，不是丢失。
        """
        now = self._clock() if at is None else float(at)
        hit: list[str] = []
        stack = [(item_id, 0)]
        seen: set[str] = set()
        while stack:
            iid, depth = stack.pop()
            if iid in seen:
                continue
            seen.add(iid)
            if self._store.invalidate(iid, now, reason=reason or "explicit"):
                hit.append(iid)
            self._store.link_validity_edge(
                f"inv:{by or 'unknown'}", iid, "invalidated_by", now)
            if cascade and depth < max_depth:
                for child in self._store.derived_children(iid):
                    stack.append((child, depth + 1))
        self._store.log(now, "invalidate", item_id,
                        {"by": by or "unknown", "reason": reason or "explicit",
                         "cascade": hit[1:], "depth": max_depth})
        for iid in hit:
            item = self._store.get(iid) or {}
            self._chain(iid, "invalidate", content_hash=item.get("hash"),
                        actor=by or "unknown",
                        detail={"reason": reason or "explicit"})
        return {"invalidated": hit, "at": now, "cascaded": len(hit) - (1 if hit else 0)}

    def series(self, metric: str, from_tick: int = 0, to_tick: int | None = None) -> list[dict]:
        rows = self._store.metrics(metric)
        return rows[from_tick:to_tick]

    def metric_names(self, prefix: str = "") -> list[str]:
        return self._store.metric_names(prefix)

    def retention_of(self, item: dict, *, now: float | None = None) -> float:
        """P1-4：保留度走可切换的 profile（指数 / Weibull）。"""
        current = float(now if now is not None else self._clock())
        age = current - float(item["created_at"])
        return retention_for(
            str(item.get("kind") or "semantic"),
            float(item["importance"]), float(item["decay_rate"]), age,
            profile=str(self._slot("retention_model", "exponential")),
            access_count=int(item.get("access_count") or 0),
        )

    def retention_breakdown(self, item: dict, *, now: float | None = None) -> dict:
        """P2-1：半衰期/保留度/访问饱和/legacy 对照，全部可复算。"""
        current = float(now if now is not None else self._clock())
        age = current - float(item["created_at"])
        profile = str(self._slot("retention_model", "exponential"))
        value = self.retention_of(item, now=current)
        legacy = retention(float(item["importance"]), float(item["decay_rate"]), age)
        freq = int(item.get("access_count") or 0)
        return {
            "kind": item.get("kind"),
            "profile": profile,
            "half_life_hours": round(half_life_hours(float(item["decay_rate"])), 4),
            "half_life_days": round(half_life_hours(float(item["decay_rate"])) / 24, 4),
            "retention": round(value, 6),
            "legacy_exponential": round(legacy, 6),
            "access_saturation": round(freq / (1 + freq), 6) if freq > 0 else 0.0,
            "age_hours": round(age / 3600, 3),
        }

    def fresh(self, item: dict, *, now: float | None = None,
              max_age_days: float = 90) -> bool:
        """I4：信号保鲜期。跨核消费前必须调用；过期信号只能做审计项。

        # paper:2608.01964
        """
        current = float(now if now is not None else self._clock())
        compiled = item.get("compiled_at") or item.get("created_at")
        if compiled is None:
            return False
        return (current - float(compiled)) <= float(max_age_days) * 86400

    # --------------------------------------------------------------- forget
    def restore(self, item_id: str) -> dict:
        """P0-6：把归档/失效条目恢复为当前有效（淘汰可逆，`2607.25380`）。"""
        item = self._store.get(item_id)
        if not item:
            return {"restored": False, "reason": "not-found", "id": item_id}
        now = self._clock()
        ok = self._store.restore(item_id, now)
        if ok:
            self._store.add_version(item_id, int(item.get("version") or 0) + 1,
                                    item.get("content"), now, "restore")
        return {"restored": bool(ok), "id": item_id,
                "tier": "short" if item.get("tier") == "archived" else item.get("tier"),
                "valid_to": None}

    def purge(self, item_id: str, *, hard: bool = False, reason: str = "") -> dict:
        """P0-6：默认只写墓碑、不物理删除；`hard=True` 才删除（需已归档）。

        旧 `forget(policy='purge')` 走的是硬删除通道，保留兼容；新代码应默认
        走墓碑，否则「淘汰不可逆」这条论文判据在 API 上仍然是敞开的。
        """
        item = self._store.get(item_id)
        if not item:
            return {"purged": False, "reason": "not-found", "id": item_id}
        now = self._clock()
        if not hard:
            self._store.tombstone(item_id, now, reason=reason or "tombstone",
                                  detail={"tier": item.get("tier")})
            return {"purged": False, "tombstoned": True, "id": item_id,
                    "reason": "tombstone-only"}
        if item.get("tier") != "archived":
            return {"purged": False, "reason": "not-archived", "id": item_id}
        self._chain(item_id, "purge", content_hash=item.get("hash"),
                    actor="memory.purge",
                    detail={"reason": reason or "hard-purge"})
        self._store.purge(item_id, ts=now, reason=reason or "hard-purge")
        return {"purged": True, "tombstoned": True, "id": item_id}

    def forget(self, policy: str = "retention", dry_run: bool = True) -> dict:
        now = self._clock()
        candidates: list[dict] = []
        archived: list[str] = []
        purged: list[str] = []

        if policy == "retention":
            protect_singletons = bool(self._slot("protect_singletons", True))
            for it in self._store.all_items():
                if int(it.get("protected") or 0):
                    continue
                if it["tier"] == "archived":
                    continue
                # P2-4：`2611.26361` Insight 2 —— 单例不归档，避免长尾被保留度曲线吃掉。
                if protect_singletons and int(it.get("support") or 0) == 1:
                    continue
                age = now - it["created_at"]
                ret = self.retention_of(it, now=now)
                if should_archive(it["tier"], it["kind"], ret,
                                  age_days=age / 86400,
                                  purge_after_days=self._slot("purge_after_days", 90)):
                    candidates.append({"id": it["id"], "kind": it["kind"],
                                       "retention": round(ret, 5)})
                    if not dry_run:
                        self._store.archive(it["id"], now)
                        archived.append(it["id"])
        elif policy == "selective":
            # `2604.20300` §3.3：四维打分 + 容量约束（保留分最高的 capacity_ratio）
            protect_singletons = bool(self._slot("protect_singletons", True))
            rows = [it for it in self._store.all_items()
                    if it["tier"] != "archived" and it["kind"] != "metric"
                    and not int(it.get("protected") or 0)]
            eligible = [it for it in rows
                        if not (protect_singletons
                                and int(it.get("support") or 0) == 1
                                and not int(it.get("tainted") or 0))]
            scored = [(it, forgetting_score(it, now=now)) for it in eligible]
            hard = [it["id"] for it, sc in scored if sc["hard_delete"]]
            soft = sorted([(it["id"], sc) for it, sc in scored if not sc["hard_delete"]],
                          key=lambda x: x[1]["total"])
            keep_n = int(len(scored) * float(self._slot("capacity_ratio", 0.7)))
            need = max(0, len(scored) - keep_n)
            for it, sc in scored:
                if it["id"] in hard:
                    candidates.append({"id": it["id"], "kind": it["kind"],
                                       "reason": "tainted" if int(it.get("tainted") or 0)
                                       else "low-quality", **sc})
                    if not dry_run:
                        self._store.archive(it["id"], now)
                        archived.append(it["id"])
            already = len(hard)
            for iid, sc in soft:
                if already >= need:
                    break
                candidates.append({"id": iid, "kind": "?", "reason": "capacity", **sc})
                candidates[-1]["kind"] = next(it["kind"] for it, _s in scored if it["id"] == iid)
                if not dry_run:
                    self._store.archive(iid, now)
                    archived.append(iid)
                already += 1
        elif policy == "purge":
            cutoff = now - PURGE_AFTER_DAYS * 86400
            for it in self._store.all_items():
                if int(it.get("protected") or 0):
                    continue
                if it["tier"] != "archived" or it["kind"] == "metric":
                    continue
                at = it.get("archived_at")
                if not at or float(at) > cutoff:
                    continue
                # 归档后被检索过 → 保留（证明它仍有价值）
                if float(it.get("last_access") or 0) > float(at):
                    continue
                candidates.append({"id": it["id"], "kind": it["kind"],
                                   "age_days": round((now - float(at)) / 86400, 1)})
                if not dry_run:
                    self._store.purge(it["id"])
                    purged.append(it["id"])
        else:
            raise InvalidPayload(f"unknown policy: {policy}")

        self._store.log(now, "forget", None,
                        {"policy": policy, "dry_run": dry_run,
                         "candidates": len(candidates),
                         "archived": archived, "purged": purged})
        self._emit("memory.forget", {"policy": policy, "dry_run": dry_run,
                                     "candidates": len(candidates)})
        return {"candidates": candidates, "archived": archived, "purged": purged}

    # ----------------------------------------------------------- consolidate
    @_transactional
    def consolidate(self, episode_id: str | None = None,
                    window: int = 20, overlap: int = 4) -> dict:
        ep = episode_id or "default"
        items = [r for r in self._store.all_items()
                 if r["kind"] == "episodic" and r["tier"] != "archived"
                 and not int(r.get("protected") or 0)]
        items.sort(key=lambda r: float(r["created_at"]))

        n_chunks = 0
        orig_total = sum_total = 0
        key_total = key_kept = 0
        archived = 0
        singleton_kept = singleton_total = 0
        protect_singletons = bool(self._slot("protect_singletons", True))
        now = self._clock()
        for _idx, seg in window_chunks(items, window=window, overlap=overlap):
            start_ts = float(seg[0]["created_at"])
            end_ts = float(seg[-1]["created_at"])
            if self._store.chunk_exists(ep, start_ts):
                continue
            # P2-4：`2611.26361` Insight 2「Do not compress」——
            # support=1 单例是边际收益来源，不能进摘要、不能归档。
            # 显式 structured.protected 仍按旧约定写进摘要（调用方声明“必须保留文本”）。
            explicit_protected = {it["id"] for it in seg
                                  if bool((it.get("structured") or {}).get("protected"))}
            singleton_ids = {it["id"] for it in seg
                             if protect_singletons
                             and int(it.get("support") or 0) == 1
                             and it["id"] not in explicit_protected}
            singleton_total += len(singleton_ids)
            summary_items = [it for it in seg if it["id"] not in singleton_ids]
            if not summary_items:
                # 全段都是单例：不压缩，原文保持 live（只记 retention 收据）。
                singleton_kept += len(singleton_ids)
                continue
            orig = sum(len(it["content"]) for it in summary_items)
            summary = summarize(summary_items, max(1, orig // 3))
            if explicit_protected:
                extra = "。".join(it["content"] for it in seg
                                  if it["id"] in explicit_protected)
                if extra and extra not in summary:
                    summary = (summary + "。" + extra).strip("。")
            keys = [it for it in summary_items if is_key(it["content"])]
            key_total += len(keys)
            key_kept += sum(1 for it in keys if it["content"] in summary)
            # 摘要继承被摘要条目的最高重要度/可信度/衰减 —— 不是拍默认分。
            imp = max(float(it["importance"]) for it in summary_items)
            trust = max(float(it["source_trust"]) for it in summary_items)
            decay = min(float(it["decay_rate"]) for it in summary_items)
            # P0-2：来源链/污点/权威必须继承；任何一项都不能被摘要洗白。
            parents = [it["id"] for it in seg]
            tainted = max(int(it.get("tainted") or 0) for it in seg)
            auth_rank = min(AUTHORITY_RANK.get(str(it.get("authority") or "unknown"), 0)
                            for it in seg)
            authority = AUTHORITY_BY_RANK[auth_rank]
            scopes = {str(it.get("scope") or "default") for it in seg}
            scope = scopes.pop() if len(scopes) == 1 else "mixed"
            raw = "\n".join(it["content"] for it in seg)
            cid = f"C-{ep}-{int(start_ts)}-{n_chunks}"
            self._store.insert_chunk(cid, ep, start_ts, end_ts, summary,
                                     importance=imp, source_trust=trust,
                                     decay_rate=decay, tier="long",
                                     parents=parents, tainted=tainted,
                                     authority=authority,
                                     provenance={"kind": "consolidation",
                                                 "episode": ep,
                                                 "parents": parents,
                                                 "singletons": sorted(singleton_ids)},
                                     raw=raw, valid_from=now, scope=scope,
                                     support=len(summary_items))
            for pid in parents:
                self._store.add_ref(cid, pid, "derived_from")
            # P2-5：摘要版本入账（v1 相对原文的漂移可算）
            self._store.add_version(cid, 1, summary, now, "consolidate", parents)
            n_chunks += 1
            orig_total += orig
            sum_total += len(summary)
            # P2 §M5 ③：「原 item **保留但 tier 降为 archived**」。
            #
            # 但不是**无条件**归档：刚写入的 episodic（保留度还高、年龄不到
            # `purge_after_days`）本来就该留着原文，摘要只是额外索引。用
            # `should_archive` 而不是另定一个阈值，是为了让「巩固归档」与
            # 「forget 归档」共用同一套判据 —— 否则同一个 tier 会有两个不同的
            # 归档标准，P2 §M4/M5 的两段式遗忘会在执行上互相打架。
            for it in seg:
                if it["id"] in singleton_ids:
                    singleton_kept += 1
                    continue
                if it.get("tier") == "archived":
                    continue
                if it["id"] in explicit_protected:
                    continue
                age = now - float(it["created_at"])
                ret = self.retention_of(it, now=now)
                if should_archive(it["tier"], it["kind"], ret,
                                  age_days=age / 86400,
                                  purge_after_days=self._slot("purge_after_days", 90)):
                    self._store.archive(it["id"], now)
                    archived += 1

        ratio = round(orig_total / max(1, sum_total), 3) if n_chunks else 1.0
        retention_rate = round(key_kept / key_total, 3) if key_total else 1.0
        singleton_retention = (round(singleton_kept / singleton_total, 3)
                               if singleton_total else 1.0)
        self._store.log(self._clock(), "consolidate", None,
                        {"episode": ep, "chunks": n_chunks, "archived": archived,
                         "compression_ratio": ratio, "retention": retention_rate,
                         "singleton_total": singleton_total,
                         "singleton_kept": singleton_kept,
                         "singleton_retention": singleton_retention})
        self._emit("memory.consolidate", {"episode": ep, "chunks": n_chunks,
                                          "archived": archived,
                                          "compression_ratio": ratio,
                                          "singleton_retention": singleton_retention})
        return {"chunks": n_chunks, "compression_ratio": ratio,
                "retention": retention_rate, "archived": archived, "dropped": 0,
                "singleton_total": singleton_total, "singleton_kept": singleton_kept,
                "singleton_retention": singleton_retention}

    # -------------------------------------------------------------- reflect
    def _maybe_reflect(self, structured: dict, item_id: str, imp: float, kind: str) -> None:
        """P2-3：重要性累积触发（`2304.03442` §4.2）；低于阈值不触发。"""
        if self._reflecting or kind not in ("episodic", "semantic"):
            return
        ep = str((structured or {}).get("episode") or "")
        if not ep:
            return
        self._pending_importance[ep] = self._pending_importance.get(ep, 0.0) + float(imp)
        self._pending_parents.setdefault(ep, []).append(item_id)
        threshold = float(self._slot("reflect_threshold", 150))
        if self._pending_importance[ep] < threshold:
            return
        parents = list(self._pending_parents.get(ep, []))
        self._pending_importance[ep] = 0.0
        self._pending_parents[ep] = []
        self._reflecting = True
        now = self._clock()
        try:
            text = (f"反思（自动触发）：{ep} 的重要性累积超过阈值 "
                    f"{threshold:g}，涉及 {len(parents)} 条证据")
            r = self.write("reflective", text,
                           {"type": "reflection", "ref": "auto_reflect", "trust": 0.8,
                            "parents": parents},
                           refs=parents,
                           structured={"episode": ep, "auto": True,
                                       "parents": parents})
            for pid in parents:
                self._store.add_ref(r["id"], pid, "reflects_on")
            self._store.log(now, "reflect_auto", r["id"],
                            {"episode": ep, "parents": parents,
                             "threshold": threshold})
        finally:
            self._reflecting = False

    @_transactional
    def reflect(self, trigger: str, context: dict, episode: str | None = None) -> dict:
        tmpl = REFLECT_TEMPLATES.get(trigger)
        if tmpl is None:
            raise InvalidPayload(f"unknown trigger: {trigger}")
        ep = episode or (context or {}).get("episode") or "default"
        count = self._store.reflect_count(ep)
        if count >= self._slot("reflect_budget", 5):
            # T51a：预算挡下的**也是一次尝试**，必须留痕 —— 否则
            # `reflection_coverage` 只能看到被服务的那几次，分母恒等于分子。
            self._store.log(self._clock(), "reflect_queue", "",
                            {"trigger": trigger, "episode": ep, "count": count})
            return {"id": None, "status": "queued", "count": count}

        ctx = dict(context or {})
        ctx.setdefault("episode", ep)
        text = tmpl.format(**ctx)
        # P0-2：反思必须带来源链，污点/权威由父条目继承（`2605.15338`）。
        parents = []
        for key in ("evidence_ids", "parents", "source_ids"):
            val = ctx.get(key)
            if isinstance(val, (list, tuple)):
                parents.extend(str(x) for x in val if x)
        parents = list(dict.fromkeys(parents))
        r = self.write("reflective", text,
                       {"type": "reflection", "ref": "reflect", "trust": 0.8,
                        "parents": parents},
                       refs=parents,
                       structured={"episode": ep, "trigger": trigger,
                                   "parents": parents})
        self._store.log(self._clock(), "reflect", r["id"],
                        {"trigger": trigger, "episode": ep, "parents": parents})
        self._emit("memory.reflect", {"trigger": trigger, "episode": ep})
        return {"id": r["id"], "status": "written", "count": count + 1,
                "parents": parents, "authority": r.get("authority"),
                "tainted": r.get("tainted")}

    def reflect_network(self, query: str, *, session: str = "",
                        num_reflections: int = 3, top_k: int = 24) -> dict:
        """R1 委托：规则反思四探针（reflection_loop.reflect_network）。

        槽 ``reflect_network_enabled`` 默认 False，实现全在
        ``reflection_loop`` 模块，此处只做委托（模块拆分约束见 spec §4 R1）。
        """
        from .reflection_loop import reflect_network as _reflect_network
        return _reflect_network(self, query, session=session,
                                num_reflections=num_reflections, top_k=top_k)

    def plan_from_reflections(self, session: str, *, goal: str = "",
                              num_plans: int = 3) -> dict:
        """R2 委托：提案→评估→选择，最优计划落 working_state（槽默认关）。"""
        from .reflection_loop import plan_from_reflections as _plan
        return _plan(self, session, goal=goal, num_plans=num_plans)

    def execute_plan(self, session: str, *, plan_index: int = -1,
                     max_steps: int | None = None) -> dict:
        """R4 委托：计划真实落档状态机（槽 ``plan_execute_enabled`` 默认关）。"""
        from .reflection_loop import execute_plan as _exec
        return _exec(self, session, plan_index=plan_index,
                     max_steps=max_steps)

    def replay_sweep(self, *, since: float | None = None,
                     limit: int = 5000) -> dict:
        """DREAMING 委托：台账离线回放聚合（槽 ``replay_sweep_enabled`` 默认关，只读）。"""
        from .replay import policy_sweep as _sweep
        return _sweep(self, since=since, limit=limit)

    def distill_trajectories(self, session: str) -> dict:
        """W4 委托：轨迹蒸馏（槽 ``trajectory_distill`` 默认关）。"""
        from .distill import distill_trajectories as _distill
        return _distill(self, session)

    # ---------------------------------------------------------------- audit
    @property
    def trust_threshold(self) -> float:
        """当前生效的阈值（来自配置，不是构造参数）。"""
        return float(self._slot_peek("trust_threshold", self._trust_threshold))

    def _slot_peek(self, key: str, default):
        """只读不登记 —— 查询用的读不该算作「接线证据」。"""
        return self._config.get(key, default) if self._config else default

    def apply_label(self, item_id: str, score: float | None) -> dict:
        """**原子**写入复核结果：分与「已打标」在同一个事务里落。  # paper:2611.19264

        为什么要原子（论文原文）：「An update between those reads can **pair an assertion
        with source content from another revision**」；未加保护的默认更新在 12,010 次
        定时召回里产生了 **199 次冲突响应**。We protect the **complete recall**。

        我们这边的"两次独立写"正是那个风险：先 `set_importance_llm`（分已变），
        再 `mark_labeled`（队列还显示未处理）。中间窗口里另一次 `query` 会看到
        "已经有 LLM 分、但队列仍说你没复核过" —— 它会把同一条**再入队一次**，
        于是同一条被复核两遍，预算白花。

        所以分与状态必须一次落。`score=None` 表示显式清空复核分。
        """
        if score is not None:
            s = float(score)
            if not (0.0 <= s <= 1.0):
                raise InvalidPayload(f"importance_llm must be within [0,1], got {score}")
        items = self._store.all_items()
        if not any(it["id"] == item_id for it in items):
            return {"updated": False, "reason": "not-found", "id": item_id}

        now = self._clock()
        conn = self._store._conn
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("UPDATE items SET importance_llm=? WHERE id=?",
                         (None if score is None else float(score), str(item_id)))
            conn.execute(
                "UPDATE importance_queue SET labeled=1, labeled_at=? WHERE item_id=?",
                (now, str(item_id)))
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        return {"updated": True, "id": item_id,
                "importance_llm": None if score is None else float(score),
                "labeled_at": now}

    def set_importance_llm(self, item_id: str, score: float | None) -> dict:
        """写入 LLM 复核分（**不覆盖**规则分 `importance`）。  # paper:2606.08348

        P2 §M1b：LLM 只对边界样本（`importance ∈ [0.30, 0.70]`）异步打分，
        **不覆盖** `importance`；检索用 `max(importance, llm * 0.9)`，
        衰减仍用规则分（保证可复现）。

        这个方法之前**不存在** —— `importance_llm` 建在 schema 里、每次写入、
        永远是 None，`max(rule, llm*0.9)` 一次都没跑过。

        校验：`score` 必须是 `[0,1]` 或 None。越界直接报错，不静默截断。
        """
        if score is not None:
            s = float(score)
            if not (0.0 <= s <= 1.0):
                raise InvalidPayload(f"importance_llm must be within [0,1], got {score}")
        items = self._store.all_items()
        if not any(it["id"] == item_id for it in items):
            return {"updated": False, "reason": "not-found", "id": item_id}
        self._store._conn.execute(
            "UPDATE items SET importance_llm=? WHERE id=?",
            (None if score is None else float(score), str(item_id)))
        self._store._conn.commit()
        return {"updated": True, "id": item_id,
                "importance_llm": None if score is None else float(score)}

    def reload_config(self, line: str) -> bool:
        """从一条 JSON 行重载配置；落地后必须调用，否则改动不影响运行中的实例。"""
        try:
            cfg = json.loads(line)
        except (ValueError, TypeError):
            return False
        if not isinstance(cfg, dict):
            return False
        self._config = cfg
        return True

    def dev_items(self) -> list[dict]:
        """驱动进化用的样本。"""
        return self._store.by_split("dev")

    def heldout_items(self) -> list[dict]:
        """只用于兑现的留出样本 —— 不与驱动集共享任何条目。"""
        return self._store.by_split("heldout")

    @property
    def config_view(self) -> dict:
        """配置的只读副本 —— 给评估/排序用，调用方不得修改。"""
        return dict(self._config or {})

    # ------------------------------------------------- P1 §1 契约面（给其他核用）
    # 进化核心要「用候选配置重算指标」，就必须能读条目与规则。**不能**让它
    # `from ..core_memory.rules import ...`（P1 §1 禁止核心间直接调用），也不能
    # 让它摸 `memory._store.by_split(...)`（那是绕开公开 API 直接读私有状态）。
    # 所以这三个方法 + `items_by_split` 是**契约面**：别的核拿到 memory 对象后
    # 只允许走这里，规则内部怎么改都不会被告到外面。
    def items_by_split(self, split: str) -> list[dict]:
        return self._store.by_split(split)

    def decay_profiles(self) -> tuple[str, ...]:
        from .rules import DECAY_PROFILES
        return tuple(DECAY_PROFILES)

    def decay_rate_for(self, kind: str, profile: str | None = None) -> float:
        from .rules import decay_rate
        return float(decay_rate(kind, profile or str(self._slot("decay_profile",
                                                                "kind-layered"))))

    def should_archive_now(self, tier: str, kind: str, retention: float, *,
                           age_days: float | None = None,
                           purge_after_days: float = 90.0) -> bool:
        from .rules import should_archive
        return bool(should_archive(tier, kind, retention,
                                   age_days=age_days,
                                   purge_after_days=purge_after_days))

    def val_items(self) -> list[dict]:
        """候选选择用的第三块（`2610.26770` / `2609.26457`）。

        它**不参与驱动**、**也不用于兑现** —— 一旦用来报泛化，heldout 就失去意义。
        """
        return self._store.by_split("val")

    def audit(self, since_ts: float = 0.0) -> list[dict]:
        return self._store.audit_since(since_ts)

    # ------------------------------------------------- P0-1/P0-4/P0-5 观测
    def route_stats(self) -> dict:
        """累计的每路召回赢家统计（P0-1）。默认只读，不改变排序。"""
        channels = {name: dict(v) for name, v in self._route_stats["channels"].items()}
        last = self._route_stats.get("last")
        return {"calls": int(self._route_stats["calls"]),
                "channels": channels,
                "last": None if last is None else {k: (dict(v) if isinstance(v, dict) else v)
                                                   for k, v in last.items()}}

    def last_route_meta(self) -> dict | None:
        last = self._route_stats.get("last")
        return None if last is None else {k: (dict(v) if isinstance(v, dict) else v)
                                          for k, v in last.items()}

    def record_effect(self, name: str, effect: float | None = None, *,
                      pair_id: str | None = None, execution_mode: str = "regular",
                      effect_status: str | None = None, outcome: float | None = None,
                      detail: dict | None = None) -> dict:
        """P0-5：写一条机制效果；`effect=None` 表示未测，不用 0 填补。"""
        try:
            return self._effects.record(
                name, effect, pair_id=pair_id, execution_mode=execution_mode,
                effect_status=effect_status, outcome=outcome, detail=detail)
        except ValueError as ex:
            raise InvalidPayload(str(ex))

    def effects(self, *, name: str | None = None, pair_id: str | None = None,
                limit: int = 1000) -> list[dict]:
        return self._effects.entries(name=name, pair_id=pair_id, limit=limit)

    def effect_summary(self, *, name: str | None = None) -> list[dict]:
        return self._effects.summary(name=name)

    # ------------------------------------------------- P0-4 来源链
    def provenance_chain(self, *, memory_id: str | None = None,
                         limit: int = 1000) -> list[dict]:
        return self._provenance.entries(memory_id=memory_id, limit=limit)

    def verify_provenance(self, *, memory_id: str | None = None) -> dict:
        return self._provenance.verify(memory_id=memory_id)


    def stats(self) -> dict:
        rows = self._store.all_items()
        by_kind, by_tier, by_source = {}, {}, {}
        raw_types = {"interaction", "user_message", "operator", "maintainer"}
        raw = derived = 0
        for it in rows:
            by_kind[it["kind"]] = by_kind.get(it["kind"], 0) + 1
            by_tier[it["tier"]] = by_tier.get(it["tier"], 0) + 1
            st = str(it.get("source_type") or "unknown")
            by_source[st] = by_source.get(st, 0) + 1
            if st in raw_types:
                raw += 1
            else:
                derived += 1
        total = len(rows)
        ws = self.write_stats(hours=24)
        return {"count": total, "by_kind": by_kind, "by_tier": by_tier,
                "by_source_type": by_source,
                "raw_count": raw, "derived_count": derived,
                "derived_ratio": (derived / total) if total else None,
                "writes_24h": ws["writes_24h"],
                "merges_24h": ws["merges_24h"],
                "gate_accept": ws["gate_accept"],
                "gate_reject": ws["gate_reject"],
                "retrieval": self.retrieval_stats()}

    # ---------------------------------------------------------------- E5 product API
    def get_item(self, item_id: str) -> dict | None:
        return self._store.get(str(item_id))

    def update_item(self, item_id: str, content: str, *, source: dict,
                    reason: str = "update") -> dict:
        """UPDATE = invalidate old + write a new version (history stays queryable)."""
        item = self._store.get(str(item_id))
        if item is None:
            raise InvalidPayload(f"unknown item: {item_id}")
        if int(item.get("protected") or 0):
            raise InvalidPayload("protected item: use revise_identity()")
        if not str(content or "").strip():
            raise InvalidPayload("content is empty")
        if not source:
            raise InvalidPayload("source is required")
        now = self._clock()
        self._store.invalidate(str(item_id), now, reason=str(reason))
        st = dict(item.get("structured") or {})
        st["supersedes"] = str(item_id)
        r = self.write(str(item.get("kind") or "semantic"), str(content), source,
                       importance=float(item.get("importance") or 0.5),
                       structured=st, slot=item.get("slot"),
                       scope=item.get("scope"),
                       node_type=str(item.get("node_type") or "fact"),
                       memory_type=str(item.get("memory_type") or "normal"),
                       network=str(item.get("network") or "semantic"),
                       memory_tier=str(item.get("memory_tier") or "semantic"))
        try:
            self.link_derived(r["id"], str(item_id), "supersedes")
        except Exception as _ex:
            logger.debug("link_derived supersedes failed (%s): %r", item_id, _ex)
        return {"updated": True, "old_id": str(item_id), "id": r["id"],
                "status": r.get("status")}

    def delete_item(self, item_id: str, *, reason: str = "delete",
                    by: str = "api") -> dict:
        item = self._store.get(str(item_id))
        if item is None:
            return {"deleted": False, "reason": "not-found", "id": str(item_id)}
        if int(item.get("protected") or 0):
            return {"deleted": False, "reason": "protected", "id": str(item_id)}
        ok = self._store.invalidate(str(item_id), self._clock(),
                                    reason=str(reason))
        self._store.log(self._clock(), "item.delete", str(item_id),
                        {"reason": str(reason), "by": str(by)})
        return {"deleted": bool(ok), "id": str(item_id),
                "reason": "soft-delete"}

    def schema_info(self) -> dict:
        names = [r[0] for r in self._store._conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' "
            "ORDER BY name").fetchall()]
        tables = []
        for name in names:
            cols = [dict(r) for r in self._store._conn.execute(
                f"PRAGMA table_info({name})").fetchall()]
            try:
                n = int(self._store._conn.execute(
                    f"SELECT COUNT(*) FROM {name}").fetchone()[0])
            except Exception:
                n = None
            tables.append({"name": name, "rows": n, "columns": cols})
        return {"schema_version": "E5", "tables": tables, "scopes": self.scopes()}

    def jobs_list(self, *, status: str | None = None, limit: int = 100) -> list[dict]:
        return self._jobs.list(status=status, limit=limit)

    # ---------------------------------------------------------------- provider
    def list_items(self, *, scope: str | None = None, limit: int | None = None,
                   exclude_archived: bool = True) -> list[dict]:
        """列出当前有效条目；供宿主 provider 构建用户画像/调试。"""
        rows = self._store.all_items(
            include_metric=False,
            exclude_archived=exclude_archived,
            as_of=self._clock(),
        )
        if scope is not None:
            rows = [r for r in rows
                    if str(r.get("scope") or "default") == str(scope)]
        if limit is not None:
            rows = rows[:int(limit)]
        return rows

    def find_by_content(self, content: str, *, scope: str | None = None) -> dict | None:
        """按内容 hash 找当前条目；找不到返回 None。"""
        row = self._store.by_hash(content_hash(content))
        if row is None:
            return None
        if scope is not None and str(row.get("scope") or "default") != str(scope):
            return None
        return row

    def close(self) -> None:
        """关闭底层连接；重复调用是 no-op。

        Also closes the host embedder's persistent connection if it
        exposes ``close()`` — the embedder is host-owned (may be shared
        across cores/threads), so close is best-effort and never raises;
        a shared embedder simply reopens on its next embed() call.
        """
        self._store.close()
        closer = getattr(self._embedder, "close", None)
        if callable(closer):
            try:
                closer()
            except Exception as _ex:
                logger.debug("embedder close failed: %r", _ex)

    # ---------------------------------------------------------------- 内部
    def _emit(self, type_name: str, payload: dict) -> None:
        if self._sink is not None:
            self._sink(type_name, payload)


def _relevance(q: str, content: str) -> float:
    """字符二元组重叠（第一版确定性检索，不依赖向量）。  # paper:2304.03442 §4"""
    qn, cn = normalize(q), normalize(content)
    if not qn:
        return 0.0
    q2 = {qn[i:i + 2] for i in range(len(qn) - 1)} if len(qn) > 1 else {qn}
    c2 = {cn[i:i + 2] for i in range(len(cn) - 1)} if len(cn) > 1 else {cn}
    if not q2:
        return 0.0
    return len(q2 & c2) / len(q2)
