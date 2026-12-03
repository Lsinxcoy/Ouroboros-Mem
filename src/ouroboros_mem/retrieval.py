"""结构化检索：三因子 + 结构信号 + 候选集内 min-max 归一化。"""
import math

from .bm25 import tokenize
from .hash import normalize

DEFAULT_WEIGHTS = {  # P8: R-1
    "relevance": 0.45,
    "recency": 0.20,
    "importance": 0.25,
    "structure": 0.10,
}

_TIER_SCORE = {"long": 1.0, "short": 0.5}  # P8: R-4

# 效用证据（`2611.21478`）：被检索后的历史有用率，取代"像不像"作入场券。
UTILITY_PRIOR = 0.5   # P8: R-5
UTILITY_K = 5         # P8: R-5
UTILITY_GAIN = 0.4    # P8: R-5
MIN_INDIRECT_EVIDENCE = 2  # P8: R-6


def utility_score(item: dict) -> tuple[float, int]:
    """后验均值收缩：`(helpful + K·prior)/(retrieved + K)`，返回 (效用, 证据数)。

    无证据 ⇒ 中性 0.5（不是 0）—— 未测过不等于没用。
    """
    u = item.get("utility") or {}
    n = int(u.get("retrieved") or 0)
    h = int(u.get("helpful") or 0)
    if n <= 0:
        return UTILITY_PRIOR, 0
    return (h + UTILITY_K * UTILITY_PRIOR) / (n + UTILITY_K), n


def _bigrams(s: str) -> set[str]:
    if len(s) > 1:
        return {s[i:i + 2] for i in range(len(s) - 1)}
    return {s} if s else set()


def relevance(query: str, content: str) -> float:
    """字符二元组重叠率（确定性，不依赖向量）。  # paper:2304.03442 §4"""
    return relevance_pre(_bigrams(normalize(query)), normalize(content))


def relevance_pre(q2: set[str], content: str, bg: str | None = None) -> float:
    """已预算好的 query 二元组 + 原始 content。

    `score_items` 对 10k 条调用 10k 次 relevance，而每一次都在
    `normalize(query)` 并把 query 的二元组集合重建一遍 —— 同一个 query
    被重算了 10k 次。剖析里这项占单次查询 40% 的时间。

    候选侧的二元组同理：`bg` 是写入时预存的（`Store.encode_bigrams`），
    没有才回退到现算（老库/未回填的行）。
    """
    if not q2:
        return 0.0
    if bg:
        c2 = set(bg.split("\x1f"))
    else:
        c2 = _bigrams(normalize(content))
    return len(q2 & c2) / len(q2)


def structure_score(item: dict) -> float:
    """结构信号：出处可信 / 层级 / 被引用次数 / 是否为负知识。  # paper:2606.11680 §3"""
    trust = float(item.get("source_trust") or 0.0)
    tier = _TIER_SCORE.get(item.get("tier") or "short", 0.5)
    access = min(1.0, math.log1p(item.get("access_count") or 0) / math.log1p(10))
    penalty = 0.0 if item.get("negative") else 1.0
    return 0.40 * trust + 0.30 * tier + 0.20 * access + 0.10 * penalty


def effective_importance(item: dict) -> float:
    """检索用的重要度 = `max(rule, llm * 0.9)`。  # paper:2304.03442 §4

    P2 §M1b 的规定：LLM 复核分只对边界样本（`importance ∈ [0.30,0.70]`）异步产生，
    **不覆盖** `importance`；检索用两者较大者（LLM 打折 0.9，避免它单方面压过规则分），
    衰减仍用规则分（保证可复现）。

    实测踩过的坑：`importance_llm` 字段建在 schema 里、每次写入、**永远是 None**，
    `max(rule, llm*0.9)` 从实现过 —— 这正是"建好了但没接线"。
    """
    rule = float(item.get("importance") or 0.0)
    llm = item.get("importance_llm")
    if llm is None:
        return rule
    return max(rule, float(llm) * 0.9)


def violation_of(item: dict, *, now: float | None = None) -> str | None:
    """违反查询约束的证据（`2602.00415`：检索按字典序，违反者无论多相似都排后）。"""
    if int(item.get("negative") or 0):
        return "negative"
    if int(item.get("tainted") or 0):
        return "tainted"
    vt = item.get("valid_to")
    if vt is not None and now is not None and float(vt) <= float(now):
        return "invalid"
    return None


def score_items(query: str, items: list[dict], *, now: float,
                weights: dict | None = None,
                include_levels: tuple[str, ...] = ("item",),
                relevance_mode: str = "bigram",
                stats=None) -> list[dict]:
    """对候选集打分并排序。归一化只在候选集内做（跨查询可比）。"""
    raw = []
    q2 = _bigrams(normalize(query))          # query 只归一化一次
    if not q2:
        return []
    q_tokens = tokenize(query) if relevance_mode == "bm25" else []
    for it in items:
        if relevance_mode == "bm25" and stats is not None:
            # T89（`2610.22588` §3.2）：BM25 词法分；中文用二元组 term。
            rel = stats.score(q_tokens, it["content"])
        else:
            rel = relevance_pre(q2, it["content"], it.get("content_bg"))
        u, evidence = utility_score(it)
        # 词面相似度为 0 的**间接候选**不再一律丢弃：只有拿到效用证据
        # （被检索过 ≥MIN_INDIRECT_EVIDENCE 次）才放行。
        # 依据 `2611.21478`：粗筛会丢掉精排要救的间接候选；但无证据的放行会洪泛。
        if rel <= 0.0 and evidence < MIN_INDIRECT_EVIDENCE:
            continue
        hours = max(0.0, now - float(it["last_access"])) / 3600.0
        raw.append({
            "item": it,
            "relevance": rel,
            "recency": math.exp(-float(it["decay_rate"]) * hours),
            "importance": effective_importance(it),
            "structure": structure_score(it),
            "utility": u,
            "indirect": rel <= 0.0,
        })
    if not raw:
        return []

    # min-max 归一化（候选集内）。max==min 时取 1.0，避免整批被清零。  # paper:2304.03442 §4
    for key in ("relevance", "recency", "importance", "structure"):
        vals = [r[key] for r in raw]
        lo, hi = min(vals), max(vals)
        for r in raw:
            r[key] = (r[key] - lo) / (hi - lo) if hi > lo else 1.0

    w = dict(DEFAULT_WEIGHTS)
    if weights:
        w.update(weights)

    out = []
    for r in raw:
        base = sum(w[k] * r[k] for k in w)
        # 效用作为**乘子**（不改权重表，避免把效用又变成一个拍的权重）：
        # u=0.5 中性 ⇒ 1.0；u=1 ⇒ 1+GAIN/2；u=0 ⇒ 1−GAIN/2。
        factor = 1.0 + UTILITY_GAIN * (r["utility"] - UTILITY_PRIOR)
        breakdown = {
            "relevance": round(r["relevance"], 4),
            "recency": round(r["recency"], 4),
            "importance": round(r["importance"], 4),
            "structure": round(r["structure"], 4),
            "utility": round(r["utility"], 4),
            "indirect": r["indirect"],
            "violation": violation_of(r["item"], now=now),
        }
        breakdown["total"] = round(base * factor, 4)
        out.append({"item": r["item"], "score": breakdown["total"],
                    "breakdown": breakdown})
    # 量化分数下平局是常态（`2611.21478`）：稳定 id 作次级键，保证可复现。
    # `2602.00415`：**先约束、后相似度** —— 违反约束的证据排在所有兼容证据之后。
    out.sort(key=lambda h: (h["breakdown"]["violation"] is not None,
                            -h["score"], h["item"]["id"]))
    return out



def rrf_fuse(rankings: list[list[str]], *, k: int = 60,
             weights: list[float] | None = None) -> dict[str, float]:
    """Reciprocal Rank Fusion（P1-1，`2606.06473`）。

    按**名次**融合，不把量纲不同的分数相加：score(id) = Σ w_c/(k + rank)。
    `rankings` 是若干条已排序的 id 列表；同 id 在不同通道的名次都计分。
    `weights=None` 保持旧等权行为；权重只应来自已观测的路由赢家（不是拍的）。
    """
    if weights is not None:
        if len(weights) != len(rankings):
            raise ValueError("rrf weights length must match rankings")
        ws = [float(w) for w in weights]
    else:
        ws = [1.0] * len(rankings)
    out: dict[str, float] = {}
    for ranking, weight in zip(rankings, ws):
        for rank, iid in enumerate(ranking, start=1):
            out[str(iid)] = out.get(str(iid), 0.0) + weight / (float(k) + rank)
    return out


def unit_rows(rows: list[dict], unit: str) -> list[dict]:
    """检索单元粒度（P1-2，`2611.21478`：单元粒度影响 R@1 而不只是 R@10）。

    - `item`：原样；
    - `segment`：按 structured.segment（或 entity）聚合成一段，内容拼接；
    - `raw`：chunk 的 raw 原文作为独立候选（保真通道）；
    - `chunk`：只保留 chunk 行。
    这是**检索期**选择，不改变存储粒度。
    """
    if unit in ("item", "auto", ""):
        return rows
    if unit == "chunk":
        return [r for r in rows if r.get("kind") == "chunk"]
    if unit == "raw":
        out = []
        for r in rows:
            if r.get("kind") == "chunk" and r.get("raw"):
                clone = dict(r)
                clone.update({"id": f"R-{r['id']}", "kind": "raw",
                              "content": r["raw"], "level": "raw"})
                out.append(clone)
        return out
    if unit == "segment":
        groups: dict[str, list[dict]] = {}
        for r in rows:
            key = str((r.get("structured") or {}).get("segment")
                      or (r.get("structured") or {}).get("entity") or r.get("id"))
            groups.setdefault(key, []).append(r)
        out = []
        for key, members in groups.items():
            if len(members) == 1:
                out.append(members[0])
                continue
            first = dict(members[0])
            first.update({
                "id": f"S-{key}",
                "content": "。".join(str(m.get("content") or "") for m in members),
                "importance": max(float(m.get("importance") or 0) for m in members),
                "source_trust": max(float(m.get("source_trust") or 0) for m in members),
                "created_at": max(float(m.get("created_at") or 0) for m in members),
                "access_count": sum(int(m.get("access_count") or 0) for m in members),
                "tainted": max(int(m.get("tainted") or 0) for m in members),
                "authority": min((str(m.get("authority") or "unknown") for m in members),
                                 key=lambda a: {"unknown": 0, "inferred": 1,
                                                "tool": 2, "direct": 3}.get(a, 0)),
                "members": [m["id"] for m in members], "kind": "segment",
            })
            out.append(first)
        return out
    raise ValueError(f"unknown retrieval unit: {unit}")
