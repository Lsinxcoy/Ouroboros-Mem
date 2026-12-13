"""规则层：kind 白名单、importance 规则分、冲突判定、衰减与保留度。"""
import math
import re

# kind → 每小时衰减率（P2 D1）
KIND_DECAY = {  # P8: M-1
    "episodic": 0.010,
    "semantic": 0.001,
    "procedural": 0.0005,
    "reflective": 0.002,
    "metric": 0.0005,
}
VALID_KINDS = frozenset(KIND_DECAY)

_NUM = re.compile(r"\d+(?:\.\d+)?\s*[%％]?|≥|≤|>|<|=|\b\d+\b")
_CAUSAL = re.compile(r"结论|因此|所以|导致|因为|由于|意味着|conclusion|therefore|because|thus|hence")
# 否定词（极性 -1）。**否定优先**：`不支持` 里含 `支持`，先判否定再判肯定才能对。
# 旧表只有 9 个词，真实数据里「不可用/失败/异常/故障/关闭」全漏 —— 实测这一条
# 让 `conflict_rate` 结构上不存在，四层缺陷里有两层是它造成的。
# 依据 `2606.08457`：矛盾判定应给 {-1, 0, +1} 三分类，而不是二元的"有没有否定词"。
_NEG = re.compile(
    "不是|不会|不能|不可|无法|没有|不支持|不兼容|未能|未完成|未设置|未就绪"
    "|禁用|禁止|关闭|拒绝|排除"
    "|缺失|缺少|失败|异常|错误|故障|崩溃|超时|丢失|损坏|过期|无效|失效"
    "|never|not\\b|no\\b|n't|disabled|forbidden|failed|error|invalid|unable|missing",
    re.I)

# 肯定词（极性 +1）。只在**没有**否定词时才看它 —— 否定优先。
_POS = re.compile(
    "支持|可用|正常|成功|启用|允许|开启|存在|有效|通过|一致|完成|就绪|在线"
    "|supported|enabled|available|ok\\b|success|valid|works?|healthy",
    re.I)


def polarity(text: str) -> int:
    """返回 {-1, 0, +1}：-1 否定 / 0 无极性 / +1 肯定。  # paper:2606.08457

    **0 是关键**：没有极性的文本不能与任何东西冲突。旧实现是二元的
    （`bool(_NEG.search(...))`），把"条目 5：端口状态"这种中性文本一律算成
    **肯定** —— 于是每一条中性记录都会和真正的否定记录"冲突"，
    `conflict_rate` 变成噪声，`conflict_window` 也就失去了读数。

    否定优先：`不支持 TLS` 同时含 `支持`，必须判 -1。
    """
    t = text or ""
    if _NEG.search(t):
        return -1
    if _POS.search(t):
        return 1
    return 0


def slot_of(structured) -> str | None:
    """规范化槽位：显式 slot，或 entity:attribute。没有则 None。"""
    if not isinstance(structured, dict):
        return None
    explicit = structured.get("slot")
    if explicit:
        return str(explicit)
    entity = structured.get("entity")
    attr = structured.get("attribute") or structured.get("key")
    if entity and attr:
        return f"{entity}:{attr}"
    return None


_VALUE = re.compile(r"(?:是|为|=|:|：)\s*([^\s，。；,;]+)")


def value_of(text: str) -> str | None:
    """抽取「是/为/:/=」后面的值；用于同槽位不同值的判定。"""
    m = _VALUE.search(str(text or ""))
    if m:
        return m.group(1).strip().strip("。；;，,")
    m = re.search(r"\b(\d+(?:\.\d+)?)\b", str(text or ""))
    return m.group(1) if m else None


def _sim(a: str, b: str) -> float:
    ga, gb = _topic_grams(a), _topic_grams(b)
    if not ga or not gb:
        return 0.0
    return len(ga & gb) / len(ga | gb)


def relation_of(content: str, structured, other: dict, *, slot: str | None = None) -> str:
    """同槽位关系：compatible / contradictory / general / specific / uncertain。

    P0-3（`2603.00270` 同键旧值侵入、`2601.18642` 四类关系）：
    不再只看极性词；同 slot 下「值不同」也算矛盾（端口 8080 vs 9090 是典型）。
    """
    text = str(content or "")
    old = str(other.get("content") or "")
    p_new = polarity(text)
    p_old = polarity(old)
    # 显式否定/肯定相反
    if p_new * p_old == -1:
        return "contradictory"
    # 同槽位不同值：即便都无极性词，也判矛盾
    v_new, v_old = value_of(text), value_of(old)
    if v_new is not None and v_old is not None and v_new != v_old:
        return "contradictory"
    # 更一般/更具体：槽位相同，但一方覆盖另一方的主题
    topic_new, topic_old = _topic_grams(text), _topic_grams(old)
    if topic_new and topic_old:
        if topic_new < topic_old:
            return "general"
        if topic_old < topic_new:
            return "specific"
    if p_new == 0 or p_old == 0:
        return "uncertain" if p_new != p_old else "compatible"
    return "compatible"


def slot_conflicts(content: str, structured, slot: str,
                   existing_items: list[dict]) -> list[tuple[dict, str]]:
    """同 slot 的全部存量条目逐个分类，返回 [(item, relation)]。"""
    out: list[tuple[dict, str]] = []
    for it in existing_items:
        if (it.get("structured") or {}).get("slot") != slot and it.get("slot") != slot:
            continue
        out.append((it, relation_of(content, structured, it, slot=slot)))
    return out


def conflict_with(content: str, structured, existing_items) -> str | None:
    """确定性冲突判定：同 entity 且极性**相反** → 返回被冲突条目 id。  # paper:2606.04329 §4

    `polarity` 给 {-1, 0, +1}（`2606.08457`），但这里的判定是**二元**：
    `0`（没有极性词）按**肯定**处理 —— 「端口是 8080」 vs 「端口不是 8080」
    是真冲突，不能因为前者没有"支持/可用"这类词就放过。

    **没有做到**：论文的 NLI 三分类（contradiction/neutral/entailment）。
    真三分类需要语义理解，而约束是不训练模型；当前是词表 + 否定优先的确定性近似。
    `0` 只在 `polarity()` 的返回值里保留，供未来替换判定器时使用。
    """
    entity = (structured or {}).get("entity")
    if not entity:
        return None
    p_new = polarity(content)
    if p_new == 0:
        p_new = 1                        # 无极性词 ⇒ 当作肯定陈述（与旧行为一致）
    for it in existing_items:
        if (it.get("structured") or {}).get("entity") != entity:
            continue
        p_old = polarity(it.get("content") or "")
        if p_old == 0:
            p_old = 1
        if p_new * p_old == -1:
            return it["id"]
    return None

ARCHIVE_RETENTION = 0.10  # P8: M-2
LONG_TIER_RETENTION = 0.02  # P8: M-3


def importance_rule(content: str, *, structured=None, conflict: bool = False,
                    source_trust: float = 0.5, refs_count: int = 0) -> float:
    """规则分（同步、确定性）。LLM 复核走异步，不覆盖本值。  # paper:2304.03442 §4"""
    score = 0.30
    if _NUM.search(content or ""):
        score += 0.20
    if _CAUSAL.search(content or ""):
        score += 0.20
    if conflict:
        score += 0.30
    if source_trust >= 0.9:
        score += 0.20
    if refs_count >= 2:
        score += 0.10
    if len(content or "") < 20 and not structured:
        score -= 0.25
    return round(min(1.0, max(0.0, score)), 4)


_TOPIC_STOP = re.compile(
    _NEG.pattern + "|" + _POS.pattern + r"|\d+|[^\w\u4e00-\u9fff]+", re.I)


def _topic_grams(text: str) -> set[str]:
    """去掉极性词与数字后剩下的字符二元组 —— 用来判断"是不是在说同一件事"。"""
    t = _TOPIC_STOP.sub(" ", text or "")
    ch = "".join(t.split())
    return {ch[i:i + 2] for i in range(len(ch) - 1)} if len(ch) > 1 else ({ch} if ch else set())


def superseded_by(item: dict, others: list[dict]) -> str | None:
    """这条**正面**陈述是否被同 entity 的负知识取代 → 返回负知识 id。  # paper:2603.14517

    依据 `2603.14517`「many of which **conflict with or supersede** earlier ones」
    —— 新知识不只是与旧知识并列，它**取代**旧的。
    依据 `2601.02553`「naively accumulating raw extractions leads to fragmentation,
    growing in a **purely additive and unregulated** manner that **fails to adapt**」
    —— 只累加、不取代，记忆就只是越堆越多，从不适应。

    与 `importance_rule(conflict=True) +0.30` 的分工（P2 §M1b「冲突必须高重要，
    **否则被静默覆盖**」）：
    - `+0.30` 让**冲突条目自己被看见**（防静默）
    - 本函数让**被取代的旧条目退场**（防纯累加）
    两者作用于不同对象，不互相抵消。

    **必须同时满足三条**（实测教训：只判 entity + 极性会把无关事实误伤）：
    ① 同 entity ② 极性相反 ③ **说的是同一件事**（去掉极性词后仍有共同词）。
    例：「端口 8080 支持 TLS」 vs 「端口 8080 不支持 TLS」→ TLS 共同 ⇒ 取代；
        「端口 8080 已启用访问日志」 vs 「端口 8080 不支持 TLS」→ 无共同 ⇒ 不动。
    """
    if item.get("negative"):
        return None
    entity = (item.get("structured") or {}).get("entity")
    if not entity:
        return None
    p = polarity(item.get("content") or "")
    if p == 0:
        return None                       # 无极性，谈不上被取代
    topic = _topic_grams(item.get("content") or "")
    if not topic:
        return None
    for other in others:
        if not other.get("negative"):
            continue
        # P0-3：负知识只能取代**它之后**写入的正面陈述；旧负知识不得
        # 永久压制新的事实（否则一条早期 negative 会把后续所有更新封死）。
        if float(other.get("created_at") or 0.0) < float(item.get("created_at") or 0.0):
            continue
        if (other.get("structured") or {}).get("entity") != entity:
            continue
        if polarity(other.get("content") or "") * p != -1:
            continue
        overlap = topic & _topic_grams(other.get("content") or "")
        # 至少要 2 个共同二元组：只共 1 个通常是实体词（如「端口」），
        # 那是 entity 已在上面匹配过的东西，不该再当作"同一件事"的证据。
        # 「支持 TLS」vs「不支持 TLS」→ 交集 4；「已启用访问日志」→ 交集 1，正确放过。
        if len(overlap) >= 2:
            # 写入权威：推断来源不得取代直接来源（`2606.04329` §4 的三分法）。
            # 取代者的权威必须 ≥ 被取代者。
            if AUTHORITY_RANK.get(str(other.get("authority") or "unknown"), 0) < \
                    AUTHORITY_RANK.get(str(item.get("authority") or "unknown"), 0):
                continue
            return other.get("id")
    return None


AUTHORITY_RANK = {"unknown": 0, "inferred": 1, "tool": 2, "direct": 3}  # P8: M-12
AUTHORITY_BY_RANK = {v: k for k, v in AUTHORITY_RANK.items()}
_DIRECT_TYPES = {"user", "human", "operator", "owner", "direct", "interaction",
                 "chat", "api", "rest"}
_TOOL_TYPES = {"tool", "env", "environment", "file", "code", "test", "sandbox",
               "measure", "hermes_legacy", "hermes_memory_tool"}
_INFERRED_TYPES = {"model", "llm", "inference", "reflection", "genesis", "evolution",
                   "agent", "self", "derived", "web", "document", "external", "tentacle",
                   "extraction", "consolidation", "dream", "page_rebuild",
                   # R4 计划执行落档条：系统自生成证据，语义上属推断类（不加则落 unknown，
                   # 被 recall safe 过滤全滤、计划证据永远召不回——灰度对照抓到的真断点）
                   "plan_execution",
                   # W3 边生成器产物标记：确定性规则推断出的边（2606.04329 判据 1）
                   "edge_inference",
                   # W4 蒸馏器来源：轨迹蒸馏产物（系统自生成，非直接声明）
                   "distiller"}


def authority_of(source_type: str, trust: float = 0.5) -> str:
    """写入权威三分：direct / tool / inferred（未知归 unknown）。

    `2606.04329`：C1 直接声明与 C2/C3/C4 推断必须分开记；推断来源**不得**获得直接权威。
    低可信（<0.5）的直接/工具声明降级为 unknown —— 声明者是谁，不等于它可信。
    """
    t = str(source_type or "").strip().lower()
    if t in _DIRECT_TYPES:
        a = "direct"
    elif t in _TOOL_TYPES:
        a = "tool"
    elif t in _INFERRED_TYPES:
        a = "inferred"
    else:
        a = "unknown"
    if float(trust) < 0.5 and a in ("direct", "tool"):
        return "unknown"
    return a


def decay_rate(kind: str, profile: str = "kind-layered") -> float:
    """按 `decay_profile` 槽位取衰减率（槽位必须真的影响行为）。

    - `kind-layered`（默认）：按 kind 分层（KIND_DECAY）
    - `flat`：所有 kind 用同一个中间值（取 semantic 的 λ）
    - `none`：不衰减（0.0）
    """
    if profile == "none":
        return 0.0
    if profile == "flat":
        return KIND_DECAY["semantic"]
    if profile == "kind-layered":
        return KIND_DECAY[kind]
    raise ValueError(f"unknown-decay-profile: {profile}")


DECAY_PROFILES = ("kind-layered", "flat", "none")


def retention(importance: float, decay_rate: float, age_seconds: float) -> float:
    """保留度 = importance × exp(-λ × 小时数)。  # paper:2601.18642 §3"""
    hours = max(0.0, age_seconds) / 3600.0
    return importance * math.exp(-decay_rate * hours)


# Weibull 形状参数（`2601.18642`：长期 β<1 亚线性，短期 β>1 超线性）
WEIBULL_BETA = {
    "episodic": 1.2,
    "semantic": 0.8,
    "procedural": 0.8,
    "reflective": 0.9,
    "metric": 0.8,
}


def half_life_hours(decay_rate: float) -> float:
    """指数衰减的半衰期（小时）：ln2/λ。"""
    return math.log(2) / decay_rate if decay_rate > 0 else float("inf")


def retention_weibull(importance: float, decay_rate: float, age_seconds: float,
                      *, kind: str = "semantic", access_count: int = 0) -> float:
    """Weibull 保留度 + 访问频率饱和调制（P2-1，`2601.18642`）。

    S(t) = exp(-(t/η)^β)，β 按 kind；η 由指数半衰期反推，保证同一 λ 下
    t=半衰期 时 S=0.5。访问频率项 f/(1+f) 是乘性调制：频繁访问提升，
    但不会线性刷分（论文要求频率项饱和）。
    """
    import math
    hours = max(0.0, age_seconds) / 3600.0
    beta = float(WEIBULL_BETA.get(str(kind), 0.9))
    hl = half_life_hours(float(decay_rate))
    if hours <= 0 or hl == float("inf"):
        return float(importance)
    eta = hl / (math.log(2) ** (1.0 / beta)) if beta > 0 else hl
    s = math.exp(-((hours / eta) ** beta))
    freq = float(access_count) / (1.0 + float(access_count)) if access_count > 0 else 0.0
    # 0.15 上限是工程判断（论文只要求饱和、未给系数）：访问最多 +15%，不压过重要性
    return float(importance) * s * (1.0 + 0.15 * freq)


def retention_for(kind: str, importance: float, decay_rate: float, age_seconds: float,
                  *, profile: str = "kind-layered", access_count: int = 0) -> float:
    """按 profile 选择保留度模型；`weibull` 是 P2-1 的新档，旧档保持原样。"""
    if profile == "weibull":
        return retention_weibull(importance, decay_rate, age_seconds,
                                 kind=kind, access_count=access_count)
    return retention(importance, decay_rate, age_seconds)


def depth_of(kind: str, content: str, *, source_type: str = "") -> str:
    """记忆深度（`2606.26806`：表层 / 情节 / 语义 / 目标）。

    论文的发现是「记忆深度决定它在什么查询上强」：RAG 近表层事实强、目标层需要
    不同组织方式。这里只做**分类**，不据此调权重（权重仍由 P8 常量管）。
    """
    if str(kind) in ("reflective", "metric"):
        return "goal"
    if str(kind) == "episodic":
        return "episodic"
    if len(str(content or "")) < 20 and str(source_type) in ("interaction", "tool"):
        return "surface"
    return "semantic"


def forgetting_score(item: dict, *, now: float, lam: float = 0.01,
                    weights: tuple[float, float, float, float] = (0.4, 0.3, 0.2, 0.1)) -> dict:
    """四维遗忘打分（`2604.20300` §3.3：CQA/BVE/TRS/SRC）。

    **两处按该文自述的算术缺陷做的修正**（原文 δ=0.1 时 −10 只值 −1.0 分，
    危险内容 1.5 分仍高于普通内容 0.3 分 ⇒ 危险内容不会被优先删掉）：
      ① 危险（tainted）不再靠加权抵消，而是**硬删除**（override）；
      ② 低质条目（cqa=0 且 bve 最低）**硬删除**，避免「纯相对排序永远删 30%」。
    其余按原文加权，权重可配、分项可审计。
    """
    import math
    a, b, g, d = weights
    content = str(item.get("content") or "")
    # CQA 0–3：具体数据点/因果结论越多越高；空泛最低
    cqa = 0
    if len(content) >= 20:
        cqa += 1
    if any(ch.isdigit() for ch in content):
        cqa += 1
    if any(k in content for k in ("因为", "所以", "决定", "结论", "必须", "因此")):
        cqa += 1
    # BVE 1–3：直接用 importance（写入路径已按规则算过）
    imp = float(item.get("importance") or 0.5)
    bve = 3 if imp >= 0.7 else 2 if imp >= 0.4 else 1
    # TRS 0–2：retention × 访问次数（原文 e^{-λt} * usage_frequency）
    age = max(0.0, now - float(item.get("created_at") or now))
    ret = math.exp(-float(lam) * (age / 3600.0))
    usage = 1.0 + math.log1p(float(item.get("access_count") or 0))
    trs = min(2.0, ret * usage)
    # SRC：危险 −10 / 可疑 −2 / 0
    if int(item.get("tainted") or 0):
        src = -10.0
    elif float(item.get("source_trust") or 0.5) < 0.5:
        src = -2.0
    else:
        src = 0.0
    total = a * cqa + b * bve + g * trs + d * src
    hard = bool(int(item.get("tainted") or 0)) or (cqa == 0 and bve == 1)
    return {"cqa": cqa, "bve": bve, "trs": round(trs, 4), "src": src,
            "total": round(total, 4), "hard_delete": hard}


def should_archive(tier: str, kind: str, ret: float, *,
                   age_days: float | None = None,
                   purge_after_days: float = 90.0) -> bool:
    """是否该归档。

    `purge_after_days` 是**归档等待期**：条目年龄不到这个天数就不归档，
    哪怕保留度已经很低。这是"两段式遗忘"的第一段（P2 §M5）。
    """
    if kind == "metric":          # 元指标永不遗忘（RSI 判据需可回溯）  # paper:2603.11768
        return False
    if age_days is not None and age_days < purge_after_days:
        return False               # 等待期未到：不归档
    if kind == "episodic":        # 情节记忆是流：不因 importance 高而永久保留
        return ret < ARCHIVE_RETENTION
    if tier == "long":
        return ret < LONG_TIER_RETENTION
    return ret < ARCHIVE_RETENTION


def intent_of(q: str) -> str:
    """零 LLM 的查询意图分类（P1-2，`2601.02553`）。"""
    t = str(q or "")
    if any(w in t for w in ("不是", "没有", "禁止", "否定", "never", "not ")):
        return "negation"
    if any(w in t for w in ("之前", "之后", "历史", "当时", "as of", "before", "after")):
        return "temporal"
    if any(w in t for w in ("为什么", "如何", "关系", "步骤", "链路", "why", "how", "relate")):
        return "multi_hop"
    if any(w in t for w in ("哪个", "是谁", "哪里", "实体", "entity")):
        return "entity_lookup"
    return "single_hop"


def plan_of(q: str) -> dict:
    """意图 → (levels, expand, k, token_budget)（判据先写在代码里，可审计）。"""
    intent = intent_of(q)
    if intent == "multi_hop":
        return {"intent": intent, "levels": ("item", "chunk"), "expand": 1,
                "k": 12, "token_budget": 1600}
    if intent == "temporal":
        return {"intent": intent, "levels": ("item", "chunk"), "expand": 0,
                "k": 10, "token_budget": 1200}
    if intent == "negation":
        return {"intent": intent, "levels": ("item",), "expand": 0,
                "k": 8, "token_budget": 800}
    if intent == "entity_lookup":
        return {"intent": intent, "levels": ("item",), "expand": 0,
                "k": 6, "token_budget": 600}
    return {"intent": intent, "levels": ("item", "chunk"), "expand": 0,
            "k": 8, "token_budget": 1000}


def numbers_of(text: str) -> list[str]:
    """抽取数值（P2-2 融合验收门 θ_preserve：关键数值必须全部存活）。"""
    return [m.group(0) for m in re.finditer(r"\d+(?:\.\d+)?", str(text or ""))]
