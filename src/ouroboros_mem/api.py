"""记忆核心 API（唯一对外入口）。"""
import hashlib
import json
import math
import os
import time
import uuid

# 被取代的正面陈述在检索里降权到这个倍数。**拍的数**（E-17 ❌）：
# 依据只给了方向（`2603.14517` supersede、`2601.02553` 反纯累加），没给幅度。
SUPERSEDE_FACTOR = 0.5  # P8: E-17

from .consolidate import is_key, summarize, window_chunks
from .hash import content_hash, normalize
from .queue import ImportanceQueue
from .retrieval import score_items, violation_of
from .store import HEBBIAN_ETA, HEBBIAN_LAMBDA, EDGE_W_CAP
from .guards import safe_context, write_guard
from .rules import (
    AUTHORITY_BY_RANK, AUTHORITY_RANK, KIND_DECAY, VALID_KINDS, authority_of, conflict_with,
    decay_rate, depth_of, forgetting_score, importance_rule, polarity, superseded_by,
    retention, should_archive,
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
}  # paper:2303.11366 §3


from .errors import InvalidPayload, OuroError, Unauthorized, UnknownKind



# dev = 驱动进化用的样本；heldout = 只用于兑现的样本。
# 依据 `2605.11882`：「self-evolution is performed only on Bdev, while all in-domain
# results are reported on a held-out Btest」；依据 `2610.26770`：「partition tasks into
# **training, validation, and test sets**」——**val 是候选选择用的第三块**。
# `2609.26457`：「private grades ... cannot by themselves establish generalization
# beyond **candidate selection**」⇒ 选候选与报泛化必须用不同的块，否则 val 评价会
# 变成 heldout 的预演。
SPLITS = ("dev", "val", "heldout")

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


class MemoryCore:
    def __init__(self, db_path: str, *, clock=None, event_sink=None,
                 trust_threshold: float = 0.5, config: dict | None = None) -> None:
        self.db_path = db_path
        self._clock = clock or time.time
        self._sink = event_sink
        self._trust_threshold = float(trust_threshold)
        self._config = dict(config or {})
        self._slots_read: set[str] = set()
        self._store = Store(db_path)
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

    # ---------------------------------------------------------------- 槽位
    def _slot(self, key: str, default):
        """读一个配置槽位并登记 —— 没被读过 = 假配置。"""
        self._slots_read.add(key)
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

    # ---------------------------------------------------------------- write
    def write(self, kind: str, content: str, source: dict,
              refs: list[str] | None = None,
              importance: float | None = None,
              structured: dict | None = None,
              compiled_at: float | None = None,
              split: str | None = None) -> dict:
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

        now = self._clock()
        trust = float(source["trust"])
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
        digest = content_hash(content)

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
            return {"id": dup["id"], "status": "merged", "audit_id": dup["id"],
                    "importance": dup["importance"], "split": dup.get("split"),
                    "authority": merged, "tainted": int(dup.get("tainted") or 0) or tainted}

        # ⑤ 冲突：新建负知识，不改旧条目  # paper:2602.00415 §3
        contradict_id = None
        entity = (structured or {}).get("entity")
        if entity:
            contradict_id = conflict_with(
                content, structured,
                self._store.by_entity(entity, self._slot("conflict_window", 1)))
        conflicted = contradict_id is not None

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

        # 6 位 hex = 24 bit；批量写入 10k 条时碰撞概率约 3%（生日问题），
        # 实测在 10k 规模上真的撞了 `UNIQUE constraint failed: items.id`。
        # 提到 8 位（32 bit）后同规模碰撞概率降到 0.01% 以下。
        item_id = f"M-{int(now)}-{uuid.uuid4().hex[:8]}"
        self._store.insert({
            "id": item_id, "kind": kind, "content": content, "structured": structured,
            "source_type": source["type"], "source_ref": source.get("ref"),
            "source_trust": trust, "authority": authority, "provenance": provenance,
            "tainted": tainted, "tier": tier, "importance": imp,
            "importance_llm": None, "confidence": confidence,
            "created_at": now, "last_access": now, "access_count": 1,
            "decay_rate": decay_rate(kind, self._slot("decay_profile", "kind-layered")),
            "negative": conflicted, "hash": digest,
            # 预存二元组：检索侧省掉 10k 次 normalize（内含 re.sub）
            "content_bg": Store.encode_bigrams(content),
            "compiled_at": compiled_at or now,   # I4：信号编译时间（默认同写入时间）
            "split": split,                      # dev 驱动进化 / heldout 只做兑现
            "depth": depth_of(kind, content, source_type=str(source["type"])),
        }, token=self._writer_token)
        for ref_id in (refs or []):
            self._store.add_ref(item_id, ref_id, "cites")
        if conflicted:
            self._store.add_ref(item_id, contradict_id, "contradicts")
            self._store.add_ref(contradict_id, item_id, "contradicts")

        if conflicted:
            status = "conflicted"
        # 注意：**不在写入时入队**。边界样本改由 `query()` 按排序边际决定
        # （见 `_enqueue_rank_critical`）。写入时还没有候选集，算不出"复核能不能
        # 改变顺序"，那时入队只能是拍一个绝对分数带 —— 而 `2607.25018` 明说
        # 「no setting yields a formal bound」。
        self._store.log(now, "write", item_id, {
            "status": status, "importance": imp, "tier": tier,
            "conflict_with": contradict_id,
        })
        self._emit("memory.write", {"id": item_id, "kind": kind, "status": status})
        return {"id": item_id, "status": status, "audit_id": item_id,
                "importance": imp, "split": split,
                "authority": authority, "tainted": tainted}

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

    def record_utility(self, item_ids: list[str], *, helpful: bool = True) -> dict:
        """回填「被检索后是否有用」。消费方在任务结束后调用。  # paper:2611.21478 §3"""
        data = self._load_utility()
        items = data.setdefault("items", {})
        for iid in item_ids:
            rec = items.setdefault(iid, {"retrieved": 0, "helpful": 0})
            rec["retrieved"] = int(rec.get("retrieved") or 0) + 1
            if helpful:
                rec["helpful"] = int(rec.get("helpful") or 0) + 1
        self._save_utility(data)
        return {"updated": len(item_ids), "helpful": bool(helpful)}

    def chunks(self) -> list[dict]:
        """巩固产出的 chunk 行（只读）。给 `core_evolution.profile` 的召回口径用。"""
        return self._store.all_chunks()

    def query(self, q: str, k: int = 8, filters: dict | None = None,
              levels: tuple[str, ...] | None = None,
              review_budget: int = 3, track: bool = True,
              as_of: float | None = None,
              include_invalid: bool = False,
              expand: int = 0,
              reserve_slots: int | None = None) -> list[dict]:
        """`track=False` = **只读查询**：不写 last_access / access_count / 复核队列。

        评测必须只读（T27 ⑤）：实测同一 cfg、同一库连跑两次得 1.0 与 0.923 ——
        不是评测不稳定，是**评测自己在改动被评测对象**（touch 改了 recency 因子）。
        """
        now = self._clock()
        rows = []
        if levels is None:
            # 配置槽位（P3 §3.2c T1：索引/检索策略是可进化对象）。
            # 显式传参优先 —— 默认值只在调用方省略时生效，这样进化改 config
            # 不会悄悄覆盖审计脚本里显式指定的 levels（那样 check 就测不到真东西）。
            _lv = str(self._slot("retrieval_levels", "item+chunk"))
            levels = ("item", "chunk") if _lv == "item+chunk" else ("item",)
        if "item" in levels:
            # 归档过滤下推到 SQL，走 ix_items_tier
            rows.extend(self._store.all_items(include_metric=False,
                                              exclude_archived=True,
                                              as_of=as_of if as_of is not None else now,
                                              include_invalid=include_invalid))
        # 巩固把原 item 降为 archived（P2 §M5 ③），所以摘要必须可检索，
        # 否则「压完就查不到」——那是删记忆，不是巩固。
        if "chunk" in levels:
            rows.extend(self._store.all_chunks())
        f = filters or {}
        if f.get("kind") is not None:
            rows = [r for r in rows if r["kind"] == f["kind"]]
        if f.get("tier") is not None:
            rows = [r for r in rows if r["tier"] == f["tier"]]
        if f.get("source_type") is not None:
            rows = [r for r in rows if r["source_type"] == f["source_type"]]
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

        # 效用证据注入（`2611.21478`）：检索前把 `<db>.utility.json` 的统计挂到行上。
        # 只读、不改库；track=False 的评测因此完全不受影响。
        util = self._load_utility().get("items") or {}
        if util:
            for r in rows:
                rec = util.get(r["id"])
                if rec:
                    r["utility"] = rec

        # T89：词法层可切换（默认 bigram；bm25 需先过 A/B，判据见 spec/T89.md）
        mode = str(self._slot("relevance_mode", "bigram"))
        stats = None
        if mode == "bm25":
            from .bm25 import CorpusStats
            stats = CorpusStats([r["content"] for r in rows])
        hits = score_items(q, rows, now=now, include_levels=levels,
                           relevance_mode=mode, stats=stats)
        # 取代语义：被同 entity 负知识否决的正面陈述退场（`2603.14517` + `2601.02553`）。
        # 只降权不删除 —— 负知识要「可用于否决」，不是「抹掉历史」。
        for h in hits:
            sup = superseded_by(h["item"], rows)
            if sup:
                h["superseded_by"] = sup
            if sup:
                h["breakdown"]["violation"] = "superseded"
                h["score"] = round(h["score"] * SUPERSEDE_FACTOR, 4)
        hits.sort(key=lambda x: (-x["score"], x["item"]["id"]))
        util_dirty = False
        for h in hits[:k]:
            if track:
                self._store.touch(h["item"]["id"], now, float(h["item"]["importance"]))
                # 检索次数计入效用分母；有用性由 record_utility 回填。
                rec = util.setdefault(h["item"]["id"], {"retrieved": 0, "helpful": 0})
                rec["retrieved"] = int(rec.get("retrieved") or 0) + 1
                util_dirty = True
        if util_dirty:
            # 节流：每 20 次查询落一次盘。每次查询都写 JSON 会把 P95 抬高，
            # 让「+20ms 的退化 patch」过不了副指标门（实测过一次假 PASS）。
            self._util_pending += 1
            if self._util_pending >= 20:
                self._save_utility({"items": util})
        # 复核预算花在**能改变排序**的候选上（`2210.03822` 的 margin）。
        # 只在返回的 k 条里挑 —— 排在第 k 名之外的条目翻不上来，复核也没有意义。
        if review_budget and review_budget > 0 and track:
            self._enqueue_rank_critical(hits[:k], budget=review_budget)
        self._store.log(now, "query", None,
                        {"q": q[:80], "k": k, "hits": len(hits[:k]),
                         "levels": list(levels)})
        self._emit("memory.query", {"q": q[:80], "hits": len(hits[:k])})
        # T90（`2610.22588` §3.4）：沿关系边做 hop-1 扩展。
        # 历史视图下，边有效期也必须按 as_of 判定（不能按-wall clock）。
        view_now = float(as_of) if as_of is not None else now
        if expand > 0:
            hits = self._expand_hits(hits, q, view_now, hops=int(expand),
                                     include_invalid=include_invalid)
        # T91：矛盾边入判定 —— 同时返回的互斥条目互相标记（`2605.09033` 的暴露面）。
        hits = self._mark_conflicts(hits, view_now)
        # 被取代的条目也按字典序降级（`2602.00415` 的同一原则）；
        # hop-1 永远排在 hop-0 之后；冲突项排在无冲突项之后。
        hits.sort(key=lambda h: (h.get("breakdown", {}).get("violation") is not None,
                                 h.get("breakdown", {}).get("conflict") is not None,
                                 int(h.get("breakdown", {}).get("hop", 0)),
                                 -h.get("score", 0.0), h["item"]["id"]))
        out = self._assemble(hits, k, reserve_slots)
        # Hebbian 更新只在**图参与了本次检索**时发生（expand>0）：否则每条普通查询都要
        # 多一次 UPDATE，侧指标门（S-9 分配 1.1）会把它判成退化。
        if track and expand > 0:
            self._store.reinforce_refs([h["item"]["id"] for h in out],
                                       eta=HEBBIAN_ETA, lam=HEBBIAN_LAMBDA, cap=EDGE_W_CAP)
        return out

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
        """给同时出现的互斥条目打 `breakdown.conflict = 对端 id`。"""
        ids = {h["item"]["id"] for h in hits}
        for h in hits:
            for f, t, rel, _w in self._store.refs_of(h["item"]["id"], now=now):
                if rel != "contradicts":
                    continue
                peer = t if f == h["item"]["id"] else f
                if peer in ids and peer != h["item"]["id"]:
                    h.setdefault("breakdown", {})["conflict"] = peer
                    break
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
        return {"invalidated": hit, "at": now, "cascaded": len(hit) - (1 if hit else 0)}

    def series(self, metric: str, from_tick: int = 0, to_tick: int | None = None) -> list[dict]:
        rows = self._store.metrics(metric)
        return rows[from_tick:to_tick]

    def metric_names(self, prefix: str = "") -> list[str]:
        return self._store.metric_names(prefix)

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
    def forget(self, policy: str = "retention", dry_run: bool = True) -> dict:
        now = self._clock()
        candidates: list[dict] = []
        archived: list[str] = []
        purged: list[str] = []

        if policy == "retention":
            for it in self._store.all_items():
                if it["tier"] == "archived":
                    continue
                age = now - it["created_at"]
                ret = retention(float(it["importance"]), float(it["decay_rate"]), age)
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
            rows = [it for it in self._store.all_items()
                    if it["tier"] != "archived" and it["kind"] != "metric"]
            scored = [(it, forgetting_score(it, now=now)) for it in rows]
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
    def consolidate(self, episode_id: str | None = None,
                    window: int = 20, overlap: int = 4) -> dict:
        ep = episode_id or "default"
        items = [r for r in self._store.all_items()
                 if r["kind"] == "episodic" and r["tier"] != "archived"]
        items.sort(key=lambda r: float(r["created_at"]))

        n_chunks = 0
        orig_total = sum_total = 0
        key_total = key_kept = 0
        archived = 0
        now = self._clock()
        for _idx, seg in window_chunks(items, window=window, overlap=overlap):
            start_ts = float(seg[0]["created_at"])
            end_ts = float(seg[-1]["created_at"])
            if self._store.chunk_exists(ep, start_ts):
                continue
            orig = sum(len(it["content"]) for it in seg)
            summary = summarize(seg, max(1, orig // 3))
            keys = [it for it in seg if is_key(it["content"])]
            key_total += len(keys)
            key_kept += sum(1 for it in keys if it["content"] in summary)
            # 摘要继承被摘要条目的最高重要度/可信度/衰减 —— 不是拍默认分。
            imp = max(float(it["importance"]) for it in seg)
            trust = max(float(it["source_trust"]) for it in seg)
            decay = min(float(it["decay_rate"]) for it in seg)
            self._store.insert_chunk(f"C-{ep}-{int(start_ts)}-{n_chunks}",
                                     ep, start_ts, end_ts, summary,
                                     importance=imp, source_trust=trust,
                                     decay_rate=decay, tier="long")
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
                if it.get("tier") == "archived":
                    continue
                age = now - float(it["created_at"])
                ret = retention(float(it["importance"]), float(it["decay_rate"]), age)
                if should_archive(it["tier"], it["kind"], ret,
                                  age_days=age / 86400,
                                  purge_after_days=self._slot("purge_after_days", 90)):
                    self._store.archive(it["id"], now)
                    archived += 1

        ratio = round(orig_total / max(1, sum_total), 3)
        retention_rate = round(key_kept / key_total, 3) if key_total else 1.0
        self._store.log(self._clock(), "consolidate", None,
                        {"episode": ep, "chunks": n_chunks, "archived": archived,
                         "compression_ratio": ratio, "retention": retention_rate})
        self._emit("memory.consolidate", {"episode": ep, "chunks": n_chunks,
                                          "archived": archived,
                                          "compression_ratio": ratio})
        return {"chunks": n_chunks, "compression_ratio": ratio,
                "retention": retention_rate, "archived": archived, "dropped": 0}

    # -------------------------------------------------------------- reflect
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
        r = self.write("reflective", text,
                       {"type": "system", "ref": "reflect", "trust": 0.8},
                       structured={"episode": ep, "trigger": trigger})
        self._store.log(self._clock(), "reflect", r["id"],
                        {"trigger": trigger, "episode": ep})
        self._emit("memory.reflect", {"trigger": trigger, "episode": ep})
        return {"id": r["id"], "status": "written", "count": count + 1}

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

    def stats(self) -> dict:
        rows = self._store.all_items()
        by_kind, by_tier = {}, {}
        for it in rows:
            by_kind[it["kind"]] = by_kind.get(it["kind"], 0) + 1
            by_tier[it["tier"]] = by_tier.get(it["tier"], 0) + 1
        return {"count": len(rows), "by_kind": by_kind, "by_tier": by_tier}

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
