"""反思规划闭环（R1 反思四探针）。

机制源：Generative Agents（2304.03442 §4.2 反思即高层推断）+ SYNTHEX
``FourNetworkMemory.reflect`` 的四探针逻辑（主题词频 / 矛盾检测 / 跨网统计 /
高重要性合成）。本仓只搬机制不搬形态：产物经 ``core.reflect()`` 模板通道
写 ``reflective`` 条（预算与来源链复用），不走内存 list。

确定性规则代码，零 LLM、零新表（spec §9：确定性转换用代码不用模型）。
"""
from __future__ import annotations

import logging
import re

logger = logging.getLogger(__name__)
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

    # 探针 5（RECURSION 包）：策略面回放——台账 sweep 样本达标才产条；
    # thin 时如实不产（不拿噪声立论）。受 sweep 槽管控，关时逐字现行。
    if bool(core._slot("replay_sweep_enabled", False)):
        try:
            from .replay import policy_sweep as _sweep
            sw = _sweep(core)
            by_mode = sw.get("by_mode") or {}
            ranked = [(m, v) for m, v in by_mode.items()
                      if not v.get("thin") and v.get("reward_mean") is not None]
            if len(ranked) >= 2:
                ranked.sort(key=lambda kv: -kv[1]["reward_mean"])
                (m1, v1), (m2, v2) = ranked[0], ranked[1]
                findings.append({
                    "kind": "policy_sweep",
                    "text": (f"策略面回放：{m1} 档 helpful 率 {v1['reward_mean']:.2f} "
                             f"(n={v1['labeled']}) 优于 {m2} 的 "
                             f"{v2['reward_mean']:.2f} (n={v2['labeled']})。"),
                })
                sweep_n = int(v1.get("labeled") or 0) + int(v2.get("labeled") or 0)
                findings[-1]["sweep_n"] = sweep_n
        except Exception as _ex:  # noqa: BLE001 — 探针失败不阻断其余四探针
            logger.debug("reflect sweep probe failed: %r", _ex)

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


# ------------------------------------------------------------------ R2 plan

_GOAL_KW = ("should", "need", "must", "recommend", "suggest", "plan",
            "action", "应", "需", "必须", "建议")


def _extract_key_terms(texts: list[str], top_n: int = 5) -> list[str]:
    counts: Counter = Counter()
    for t in texts:
        for w in set(_tokens(t)):
            if w not in _STOP and len(w) > 1:
                counts[w] += 1
    return [w for w, _ in counts.most_common(top_n)]


def _synthesize_plan(reflections: list[str], goal: str, variant: int,
                     evidence_n: int) -> dict:
    """单变体提案（SYNTHEX _synthesize_plan 结构改写版）。

    priority 不用字符串计数（SYNTHEX 的 "importance" in r 计数不可靠），
    改用证据条覆盖率近似，评估阶段再与可执行性合成。[工程]
    """
    if goal:
        plan_goal = goal
    else:
        picked = ""
        for r in reflections:
            for s in str(r).split("。"):
                s = s.strip()
                if len(s) > 10 and any(kw in s.lower() for kw in _GOAL_KW):
                    picked = s
                    break
            if picked:
                break
        plan_goal = picked or f"应用 {len(reflections)} 条反思的结论"

    key_terms = _extract_key_terms(reflections)
    base = [
        "分析记忆系之间的模式与矛盾",
        "综合跨系洞察（主题/矛盾/重要性）",
        "验证矛盾记忆并记录处理决定",
        f"按证据条数（n={evidence_n}）排序行动优先级",
        f"执行目标导向的检索验证：{plan_goal[:40]}",
    ]
    variants = {
        0: [f"深度反思核心词『{key_terms[0] if key_terms else '主概念'}』", *base,
            "以模拟执行评估计划有效性"],
        1: [*base, f"探索替代解读『{key_terms[1] if len(key_terms) > 1 else '次概念'}』",
            "与既往计划结果对照"],
        2: [f"交叉核验 {len(reflections)} 条反思假设", *base,
            "多系视角合成复合行动"],
    }
    actions = variants.get(variant, base)

    joined = " ".join(reflections)
    prereqs: list[str] = []
    if "跨" in joined and "系" in joined:
        prereqs.append("跨系对齐已验证")
    if "矛盾" in joined:
        prereqs.append("矛盾已处理")
    if not prereqs:
        prereqs.append("记忆检索已完成")

    priority = 0.5 if reflections else 0.2
    if any("矛盾" in r for r in reflections):
        priority = 0.65
    return {"goal": plan_goal, "actions": actions,
            "priority": round(priority, 2), "prerequisites": prereqs,
            "variant": variant, "num_reflections": len(reflections)}


def plan_from_reflections(core, session: str, *, goal: str = "",
                          num_plans: int = 3) -> dict:
    """R2：提案→评估→选择（2309.02427 §4.6），最优 1 条落 working_state。

    槽 ``plan_enabled`` 默认 False；无反思时返回 no_reflections 不伪造计划。
    计划存 ``working_state.state.plans``（P5 跨调用持久；P7 Reasoning 写短时），
    带 ``from_step`` 游标（P4 重规划只动未完成步）与 status=pending。
    """
    if not bool(core._slot("plan_enabled", False)):
        return {"status": "disabled", "plan": None}

    ws = core.get_working_state(session) or {}
    state = dict(ws.get("state") or {})
    reflection_ids = state.get("reflection_ids") or []

    # 最近反思条：直接查 reflective kind（不走 recall，避免台账噪音）
    rows = core._store._conn.execute(
        "SELECT id, content FROM items WHERE kind='reflective' "
        "ORDER BY created_at DESC LIMIT 5").fetchall()
    reflections = [str(r[1] or "") for r in rows]
    if not reflections:
        return {"status": "no_reflections", "plan": None}

    evidence_n = 0
    for rid, _c in rows:
        try:
            evidence_n += int(core._store._conn.execute(
                "SELECT COUNT(*) FROM refs WHERE from_id=? AND relation='cites'",
                (rid,)).fetchone()[0] or 0)
        except Exception as _ex:
            logger.debug("plan evidence count failed: %r", _ex)

    proposals = [_synthesize_plan(reflections, goal, v, evidence_n)
                 for v in range(max(1, num_plans))]

    def _score(p):
        # 评估（P6 Evaluation）：priority + 可执行性 + 证据覆盖率 [工程]
        exec_ok = 1.0 if not p["prerequisites"] else (
            0.8 if "检索已完成" in " ".join(p["prerequisites"]) else 0.5)
        coverage = min(evidence_n / 10.0, 1.0) if evidence_n else 0.2
        return 0.5 * p["priority"] + 0.3 * exec_ok + 0.2 * coverage

    best = max(proposals, key=_score)
    plan = dict(best)
    # RECURSION 包建议通道：sweep 显著占优（样本>=20 且 reward 差 >=0.15，
    # 工程阈值、非论文判据，structured 明标来源）→ 计划首步加模式切换建议条；
    # 只写文本不自动改槽位（部署走人审+生产 config，与全档投产纪律一致）。
    if bool(core._slot("replay_sweep_enabled", False)):
        try:
            from .replay import policy_sweep as _sweep
            sw = _sweep(core)
            by_mode = sw.get("by_mode") or {}
            ranked = [(m, v) for m, v in by_mode.items()
                      if not v.get("thin") and v.get("reward_mean") is not None]
            if len(ranked) >= 2:
                ranked.sort(key=lambda kv: -kv[1]["reward_mean"])
                (m1, v1), (m2, v2) = ranked[0], ranked[1]
                if float(v1["reward_mean"]) - float(v2["reward_mean"]) >= 0.15:
                    plan["actions"] = [
                        f"切换默认模式至 {m1}（依据台账回放 sweep："
                        f"{m1} helpful 率 {v1['reward_mean']:.2f} n={v1['labeled']}，"
                        f"优于 {m2} {v2['reward_mean']:.2f} n={v2['labeled']}）"
                    ] + list(plan.get("actions") or [])
                    plan["sweep_suggestion"] = {
                        "threshold_source": "engineering",
                        "winner": m1, "runner_up": m2,
                        "delta": round(float(v1["reward_mean"]) - float(v2["reward_mean"]), 4),
                    }
        except Exception as _ex:  # noqa: BLE001 — 建议通道失败不阻断计划落盘
            logger.debug("plan sweep suggestion failed: %r", _ex)
    plan["status"] = "pending"
    plan["from_step"] = int(ws.get("step") or 0)
    plan["created_at"] = core._clock()
    plan["score"] = round(_score(best), 3)

    plans = list(state.get("plans") or [])
    plans.append(plan)
    state["plans"] = plans
    state.setdefault("reflection_ids", reflection_ids)
    core.update_working_state(session, goal=goal or ws.get("goal"),
                              state=state)
    core._store.log(core._clock(), "plan_create", str(session),
                    {"goal": plan["goal"], "score": plan["score"],
                     "variant": plan["variant"]})
    return {"status": "planned", "plan": plan}


# ------------------------------------------------------------------ R4 execute

def _reflect_version(core, session: str) -> int:
    """反思版本 = reflective 条总数（单调递增，作重规划变更信号）。"""
    try:
        return int(core._store._conn.execute(
            "SELECT COUNT(*) FROM items WHERE kind='reflective'").fetchone()[0] or 0)
    except Exception:
        return 0


def _save_plans(core, session: str, plans: list, ws_state: dict) -> None:
    state = dict(ws_state or {})
    state["plans"] = plans
    core.update_working_state(session, state=state)


def execute_plan(core, session: str, *, plan_index: int = -1,
                 max_steps: int | None = None) -> dict:
    """R4：计划真实落档状态机（2309.02427 §4.6 Execution 段）。

    pending→executing→done；每步 action 写一条 episodic 证据条
    （“计划执行”前缀标记，structured 带 plan_goal/step），只落 episodic，
    绝不写 procedure（P8 写入面风险排序）。重规划（P4）：执行期间
    reflect 版本变化时，只替换 from_step 之后的未完成步，已落档步不重写。
    槽 ``plan_execute_enabled`` 默认 False。
    """
    if not bool(core._slot("plan_execute_enabled", False)):
        return {"status": "disabled", "actions_taken": 0}

    ws = core.get_working_state(session) or {}
    state = dict(ws.get("state") or {})
    plans = list(state.get("plans") or [])
    if not plans:
        return {"status": "no_plan", "actions_taken": 0}
    idx = plan_index if plan_index >= 0 else len(plans) - 1
    if idx < 0 or idx >= len(plans):
        return {"status": "no_plan", "actions_taken": 0}
    plan = dict(plans[idx])
    actions = list(plan.get("actions") or [])
    if not actions:
        return {"status": "no_plan", "actions_taken": 0}

    start = int(plan.get("executed_steps") or 0)

    # P4 重规划：reflect 版本变化 → 剩余步按新反思重生成（已执行步保留）
    _ver_now = _reflect_version(core, session)
    _ver_at_plan = int(plan.get("reflect_version") or 0)
    if start > 0 and _ver_at_plan and _ver_now != _ver_at_plan:
        rows = core._store._conn.execute(
            "SELECT content FROM items WHERE kind='reflective' "
            "ORDER BY created_at DESC LIMIT 5").fetchall()
        fresh = [str(r[0] or "") for r in rows]
        replanned = _synthesize_plan(
            fresh, plan.get("goal", ""), int(plan.get("variant") or 0),
            len(actions))
        remaining = list(replanned.get("actions") or [])[start:]
        actions = actions[:start] + remaining
        plan["replanned_at"] = core._clock()
        plan["reflect_version"] = _ver_now

    limit = len(actions) if max_steps is None else min(
        len(actions), start + int(max_steps))
    if plan.get("status") != "executing":
        plan["status"] = "executing"
        plan.setdefault("reflect_version", _ver_now)
        plans[idx] = plan
        _save_plans(core, session, plans, state)

    taken = 0
    # RECURSION 包：计划执行上下文——期间任何 record 行 parent_id 指向本计划；
    # 确定性 id 纯函数算出（session+index+reflect 版本），重跑同计划同 id。
    from .measure import plan_context as _plan_ctx
    _plan_id = f"PLAN:{session}:{idx}:v{_ver_now}"
    with _plan_ctx(_plan_id):
        for i in range(start, limit):
            text = f"计划执行[{plan.get('goal', '')[:40]}] step{i}: {actions[i]}"
            r = core.write(
                "episodic", text,
                {"type": "plan_execution", "trust": 0.8, "session": str(session)},
                structured={"plan_goal": plan.get("goal", ""), "step": i,
                            "plan_index": idx, "goal": plan.get("goal", "")},
            )
            core._store.log(core._clock(), "plan_execute", str(r.get("id")),
                            {"session": str(session), "step": i, "plan_index": idx})
            taken += 1

    executed = limit
    done = executed >= len(actions)
    plan["actions"] = actions
    plan["executed_steps"] = executed
    plan["status"] = "done" if done else "executing"
    if done:
        plan["finished_at"] = core._clock()
    plans[idx] = plan
    _save_plans(core, session, plans, state)
    return {"status": plan["status"], "actions_taken": executed,
            "plan_goal": plan.get("goal", ""), "plan_index": idx,
            "actions": actions}
