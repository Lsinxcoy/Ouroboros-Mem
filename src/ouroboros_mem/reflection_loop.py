"""反思规划闭环（R1 反思四探针）。

机制源：Generative Agents（2304.03442 §4.2 反思即高层推断）+ SYNTHEX
``FourNetworkMemory.reflect`` 的四探针逻辑（主题词频 / 矛盾检测 / 跨网统计 /
高重要性合成）。本仓只搬机制不搬形态：产物经 ``core.reflect()`` 模板通道
写 ``reflective`` 条（预算与来源链复用），不走内存 list。

确定性规则代码，零 LLM、零新表（spec §9：确定性转换用代码不用模型）。
"""
from __future__ import annotations

import re
from collections import Counter

from .retrieval import effective_importance

_WORD_RE = re.compile(r"[\w一-鿿]{2,}")
_STOP = {
    "the", "a", "an", "is", "was", "were", "are", "be", "been", "being",
    "have", "has", "had", "do", "does", "did", "will", "would", "could",
    "should", "may", "might", "can", "shall", "to", "of", "in", "for",
    "on", "with", "at", "by", "from", "as", "into", "through", "during",
    "before", "after", "above", "below", "between", "about", "up", "out",
    "off", "over", "and", "but", "or", "nor", "not", "so", "yet", "both",
    "either", "neither", "this", "that", "these", "those", "very", "just",
    "too", "also", "only", "more", "most", "any", "each", "every", "all",
    "both", "few", "own", "same", "other", "another", "such", "which",
    "what", "who", "whom", "whose", "it", "its", "i", "we", "you", "he",
    "she", "they", "me", "him", "her", "us", "them",
    # 中文停用词（避免主题被“需要/进行/为了”类虚词占据）[工程]
    "需要", "进行", "为了", "一个", "这个", "那个", "已经", "可以", "应该",
    "我们", "他们", "你们", "什么", "怎么", "然后", "因为", "所以", "但是",
}
_NEG_MARKERS = frozenset({
    "不", "未", "无", "非", "没",
    "not", "never", "no", "cannot", "can't", "doesn't", "doesnt",
    "isn't", "isnt", "won't", "wont", "don't", "dont", "didn't", "didnt",
})


def _tokens(text: str) -> list[str]:
    """中英混排分词：英文按词、中文按 2-gram。

    SYNTHEX 原生按空格 split 只对英文成立；中文内容无空格，
    整串当一个 token 会让主题词频恒为 1、探针失效。[工程]
    2-gram 与既有 bigram 召回通道同口径。
    """
    text = str(text or "")
    words = [w.lower() for w in re.findall(r"[A-Za-z][\w-]*", text)]
    cjk = re.findall(r"[一-鿿]+", text)
    grams: list[str] = []
    for run in cjk:
        if len(run) == 1:
            grams.append(run)
        else:
            grams.extend(run[i:i + 2] for i in range(len(run) - 1))
    return words + grams


def _extract_themes(contents: list[str], top_n: int = 3) -> list[dict]:
    """主题词频（SYNTHEX _extract_themes 改写版）：≥20% 记忆覆盖才算主题（P10）。"""
    counts: Counter = Counter()
    for c in contents:
        for w in set(_tokens(c)):
            if w not in _STOP:
                counts[w] += 1
    if not counts:
        return []
    n = max(len(contents), 1)
    floor = max(2, int(n * 0.2))
    out = []
    for word, cnt in counts.most_common(top_n * 3):
        if cnt >= floor:
            out.append({"word": word, "count": cnt})
            if len(out) >= top_n:
                break
    return out


def _detect_contradictions(items: list[dict]) -> list[dict]:
    """否定标记对检测（SYNTHEX _detect_contradictions 改写版，扩中文否定词）。

    两条内容共享核心词但否定标记相反 → 记一对矛盾（截 60 字供模板）。
    否定判断直接对原文做子串匹配：2-gram 分词会把「不必」吞成整词，
    单字否定集在 token 上永远匹配不到。[工程]
    """
    def core_words(it):
        return {w for w in _tokens(it.get("content", "")) if w not in _STOP}

    def negated(it):
        text = str(it.get("content", "") or "").lower()
        if any(m in text for m in ("不", "未", "无", "非", "没")):
            return True
        return bool(_NEG_MARKERS & set(_tokens(text)))

    out = []
    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            a, b = items[i], items[j]
            if negated(a) == negated(b):
                continue
            if len(core_words(a) & core_words(b)) >= 2:
                out.append({
                    "a": a.get("id", ""), "b": b.get("id", ""),
                    "mem_a": str(a.get("content", ""))[:60],
                    "mem_b": str(b.get("content", ""))[:60],
                })
                if len(out) >= 3:
                    return out
    return out


def reflect_network(core, query: str, *, session: str = "",
                    num_reflections: int = 3, top_k: int = 24) -> dict:
    """R1：规则反思四探针 → 经 core.reflect() 落 reflective 条。

    槽 ``reflect_network_enabled`` 默认 False；关时零副作用直接返回 disabled，
    且在调用 recall 之前短路（无台账噪音）。预算/来源链/留痕全部复用
    ``reflect()`` 既有逻辑（``reflect_budget`` 默认 5/episode）。
    """
    if not bool(core._slot("reflect_network_enabled", False)):
        return {"status": "disabled", "id": None, "findings": [], "evidence_n": 0}

    res = core.recall(query, k=top_k, mode="by_query")
    hits = list(getattr(res, "hits", []) or [])
    items = [h.get("item") or {} for h in hits if h.get("item")]
    evidence_ids = [it.get("id") for it in items if it.get("id")]
    if not items:
        return {"status": "no_evidence", "id": None, "findings": [],
                "evidence_n": 0, "actual_source": "reflect_network"}

    findings: list[dict] = []

    # 探针 1：主题
    for t in _extract_themes([it.get("content", "") for it in items]):
        findings.append({
            "kind": "theme",
            "text": (f"反复出现的主题『{t['word']}』出现在 {t['count']}/{len(items)} "
                     f"条与当前查询相关的记忆中。"),
        })

    # 探针 2：矛盾
    for c in _detect_contradictions(items):
        findings.append({
            "kind": "contradiction",
            "text": f"检测到矛盾：『{c['mem_a']}』与『{c['mem_b']}』互相冲突。",
        })

    # 探针 3：跨网统计（按 items.network 分组，avg 用 effective_importance，P3）
    nets: dict[str, list[float]] = {}
    for it in items:
        nets.setdefault(str(it.get("network") or "semantic"), []).append(
            float(effective_importance(it)))
    if len(nets) > 1:
        parts = "; ".join(
            f"{net}(avg_imp={sum(v) / len(v):.2f},n={len(v)})"
            for net, v in sorted(nets.items()))
        top_net = max(nets, key=lambda n: len(nets[n]))
        findings.append({
            "kind": "cross_net",
            "text": (f"跨 {len(nets)} 个记忆系综合：{parts}。"
                     f"当前查询主要来自 {top_net} 系。"),
        })

    # 探针 4：高重要性合成
    high = [it for it in items if float(effective_importance(it)) > 0.7]
    if high:
        tops = "; ".join(str(it.get("content", ""))[:80] for it in high[:3])
        findings.append({
            "kind": "high_importance",
            "text": (f"{len(high)} 条高重要性记忆收敛于核心：{tops}"),
        })

    if not findings:
        findings.append({
            "kind": "single",
            "text": (f"查询『{query}』相关记忆 {len(items)} 条，"
                     f"未检出主题/矛盾/跨网结构信号。"),
        })

    findings_text = " ".join(f["text"] for f in findings[:num_reflections + 2])
    ep = str(session or "default")
    out = core.reflect(
        trigger="network_synthesis",
        context={"query": query, "findings": findings_text,
                 "n": len(items), "evidence_ids": evidence_ids,
                 "episode": ep},
        episode=ep,
    )
    result = {
        "status": out.get("status"), "id": out.get("id"),
        "findings": findings, "evidence_n": len(items),
        "actual_source": "reflect_network",
        "parents": out.get("parents") or [],
    }
    return result
