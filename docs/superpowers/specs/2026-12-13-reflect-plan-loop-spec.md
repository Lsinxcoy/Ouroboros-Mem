# 正统反思规划闭环 立项 spec（2026-12-13）

> 命题：把 SYNTHEX `FourNetworkMemory` 的 reflect→plan→execute 三段闭环移植到 Ouroboros Mem，
> 但只搬**机制**（规则反思 + 模板计划 + 真实落档），不搬**形态**（内存 list 存储、模拟 execute、英文词表分类器）。
> 全程默认关、零 LLM 调用、零新表，与 schema 四 flags / ivf_nprobe / 预注册门完全正交。

## 1. 论文判据（每条可指到原文节号）

| # | 判据 | 出处 | 对本方案的约束 |
|---|---|---|---|
| P1 | 反思是高层推断不是摘要；反思可作用于反思（递归） | 2304.03442 §4.2（卡片机制行） | 反思产物走 `reflective` kind 写入，允许以反思条为 parent 再反思 |
| P2 | 重要性累积阈值 150 触发反思，不定时 | 2304.03442 §4.2；卡片判据 4 | 复用既有 `_maybe_reflect` 累积器（`api.py:4148`），阈值槽 `reflect_threshold` 默认 150 不变 |
| P3 | importance 写入时定（1–10），读取时只用三因子 | 2304.03442 §4.1；卡片判据 3 | 反思证据分用 `effective_importance`（`retrieval.py:75`），不新算重要性 |
| P4 | 反应即重规划：从反应时刻起重生成剩余计划 | 2304.03442 §4.3.1 | plan 带 `from_step` 游标；新反思到达时只重规划未完成步 |
| P5 | 工作记忆是跨调用持久结构，上下文窗口只是视图 | 2309.02427 §4.1（判据 4） | 计划状态存 `working_state.state`（跨调用），不存进程内存 |
| P6 | Planning 是决策循环内层子过程：提案→评估→选择 | 2309.02427 §4.6（判据 7） | plan 生成走 propose(3 变体)→select(按 priority+可执行性)，不在 recall 层做 |
| P7 | 动作空间：Reasoning 写短时 / Learning 写长时 / Retrieval 读长时 | 2309.02427 §4.3–4.5（判据 5） | reflect=Learning（写长时 reflective 条）；plan 更新=Reasoning（写 working_state 短时）；execute 落档=Learning |
| P8 | 写程序记忆风险最高（bug/颠覆意图），须有门 | 2309.02427 §4.1（判据 3） | plan 只写 `working_state`+普通 items，**不写 procedure kind**；目标类写入走 §7 风险排序，不自动晋升 |
| P9 | LLM 生成候选、代码做搜索与状态管理；代码要克制 | 2309.02427 §6（判据 10/11） | 本期纯规则代码（与 `llm-coding-integrity` 宪法 5 一致：确定性转换用代码不用模型）；LLM 版另案 |
| P10 | “频率最高”≠“最重要”；记忆增长增加选择空间是负债 | 2304.03442 卡片判据 5/6 | 主题提取须 ≥20% 记忆覆盖且报 count；reflect_budget 保持 5/episode 上限 |

两层标注纪律（沿用强化方案）：上表是**论文依据层**；下文每个阈值/权重若是工程判断，逐条标`[工程]`，禁止写“论文证明 X 最优”。

## 2. SYNTHEX 原生三段的真实形态（移植前必须知道）

源：`E:/SYNTHEX Autopoiesis/src/synthex_autopoiesis/memory/four_network.py`（787 行）

| 方法 | 行号 | 真实形态 | 移植处置 |
|---|---|---|---|
| `reflect(query)` | 364–448 | 规则模板：主题词频（≥20% 覆盖）+ 矛盾检测（否定标记）+ 跨网统计 + 高重要性合成；结果进内存 `_reflections` | 搬**四个子探针逻辑**；存储改走 `reflective` 写入（对齐 P7 Learning） |
| `_extract_themes` | 450–492 | 英文停用词表 + 词频 | 移植时换中文分词近似：`re.findall(r"[\w\u4e00-\u9fff]{2,}")` + 中英停用词合并表 `[工程]` |
| `_detect_contradictions` | 494–… | 否定标记对（not/never…） | 移植否定词表扩中文（不/未/无/非）`[工程]` |
| `plan()` | 591–632 | 模板动作 + 3 variant + priority 按 "importance" 字符串计数 | 搬结构；priority 改用证据条 `effective_importance` 均值 `[工程]`，不用字符串计数 |
| `_synthesize_plan` | 653–736 | goal 句提取（should/need/must…）+ prerequisites 推断 | 搬 goal 句提取（关键词扩中文：应/需/必须/建议）；prerequisites 两条保留 |
| `execute_plan()` | 742–759 | **模拟执行**：只返回摘要字典，不落档 | **不搬**。本仓 execute = 状态机落档（§5 R4） |
| 存储 | `_reflections`/`_plans` 内存 list | 重启丢失 | 不搬。反思→items；计划→`working_state.state.plans[]` |

消费链对照：SYNTHEX 在 `act_reflect_mixin.py:2447` 每 tick 尾巴 reflect→plan→execute，计数进 `_tsum`。
本仓等价点：provider `sync_turn` 尾巴（已有 `_pending_utility` 暂存位，`__init__.py:448` 附近）。

## 3. 本地地基现状（全部已存在，立项零新建表）

| 地基 | 位置 | 现状 |
|---|---|---|
| 自动反思累积器 | `api.py:4148 _maybe_reflect` | importance 累积 ≥150（槽 `reflect_threshold`）触发，写 `reflective` 条 + `reflects_on` 边 + `reflect_auto` audit；`_reflecting` 防重入 |
| 手动反思 | `api.py:4182 reflect(trigger, context)` | 3 模板（`REFLECT_TEMPLATES:48`，源 2303.11366 §3）；预算 `reflect_budget` 默认 5/episode，拒绝也写 `reflect_queue` audit（分母不恒等于分子） |
| 来源链 | `reflect()` 内 parents 收集 | evidence_ids/parents/source_ids → refs + structured；trust 0.8；authority/tainted 继承返回值 |
| kind 落点 | `taxonomy.py:29` | `reflective → (concept, core, semantic, semantic)` |
| 工作记忆 | `working_state.py`（表 `working_state(session, goal, step, state, updated_at)`） | `update()` 支持任意 state dict；`get()` 读回。**计划存这里** |
| provider 尾巴位 | `__init__.py` sync_turn 内 `_pending_utility` 回填后 | R3 触发点候选（回合结束、效用回填之后） |
| 目标召回 | `recall/goal_directed.py` | 需 `goal` 输入；无 goal 时 degraded。R2 产出的 plan.goal 正是其输入 |

## 4. 代码级方案（R1–R4，每步独立判据、槽默认关）

### R1 反思升级：`core.reflect_network(query, *, session="")`（api.py 新增，`reflect()` 之后）

签名与落点（函数级）：
```python
def reflect_network(self, query: str, *, session: str = "",
                    num_reflections: int = 3, top_k: int = 24) -> dict:
    """规则反思（2304.03442 §4.2 机制移植）：主题/矛盾/跨网/高重要性四探针。
    产物经既有 reflect() 模板通道写 reflective 条（budget 与来源链复用），
    不走 _maybe_reflect 累积器（那是写入侧自动触发，本方法是查询侧显式触发）。"""
```
实现颗粒：
1. 取证：`res = self.recall(query, k=top_k, mode="by_query")` → 证据条集合（走正常召回台账，自动留下 `actual_source`/`activation`）。
2. 四探针（移植 SYNTHEX 364–448 的逻辑，逐个改写为本仓口径）：
   - 主题：词频（`_extract_themes` 改写版）≥ max(2, n*0.2) → `theme:{word}×{count}/{n}`
   - 矛盾：否定标记对 → `contradiction:{a} vs {b}`（截 60 字）
   - 跨网：按 `item.network` 分组算 `avg_imp`（`effective_importance`）+ n → 一条合成句
   - 高重要性：imp>0.7 的条目取 top3 内容前 80 字拼一条
3. 落档：每条反思文本经 `self.reflect(trigger="network_synthesis", context={...})` 写入——**新增模板** `network_synthesis` 进 `REFLECT_TEMPLATES`（`api.py:48`）：
   ```python
   "network_synthesis": "跨网反思[{query}]：{findings}（证据 {n} 条，来源 {parents}）",
   ```
   parents = 证据条 id 列表（走既有来源链逻辑，trust/authority 继承不变）。
4. 预算：计入既有 `reflect_budget`（5/episode，episode 取 `session or "default"`）；超预算走既有 queued 路径并留痕。
5. 返回：`{"id": 反思条 id 或 None, "status": written|queued, "findings": [...], "evidence_n": n, "actual_source": ...}`。
6. 槽：`reflect_network_enabled`（core `_slot`，默认 **False**）。关时 `reflect_network` 直接返回 `{"status": "disabled"}`，且不调 recall（无台账噪音）。

RED 测试（`tests/test_reflect_network.py`，3 夹具）：
- T-R1a 关槽：`reflect_network("x")` → status disabled，库内无新 reflective 条，`recall_events` 无新行。
- T-R1b 开槽四探针：写入 6 条含共同词 + 1 对矛盾句（“部署必须停机”/“部署不必停机”）+ 高 importance 条 → findings 含 theme/contradiction/cross_net 三类各 ≥1；reflective 条存在且 `reflects_on` 边 ≥1。
- T-R1c 预算：连调 6 次（budget=5）→ 第 6 次 status queued 且 audit 有 `reflect_queue` 行。

### R2 计划生成：`core.plan_from_reflections(session, *, goal="")`（api.py 新增）

```python
def plan_from_reflections(self, session: str, *, goal: str = "",
                          num_plans: int = 3) -> dict:
    """模板计划（2309.02427 §4.6 提案→评估→选择）：读 working_state 最近反思，
    生成 ≤3 变体计划，select 最优 1 条写入 working_state.state.plans（Reasoning 写短时，P7）。"""
```
实现颗粒：
1. 读反思：`working_state.get` 取 session 最近反思条 id 列表；空则返回 `{"status": "no_reflections"}`（不伪造计划）。
2. 提案：移植 `_synthesize_plan`（653–736）结构——goal 句提取（关键词 should/need/must/应/需/必须/建议）、base_actions 5 条 + variant 3 套。
3. 评估/选择（P6 的 Evaluation→Selection，SYNTHEX 无此段，本仓补）：`score = 0.5*priority + 0.3*可执行性 + 0.2*证据覆盖率` `[工程]`；
   可执行性 = prerequisites 全部已满足计 1.0/部分 0.5/无 0；证据覆盖率 = 有 parents 证据的反思占比。取最高分。
4. 落档：`working_state.update(session, state={..., "plans": [...existing, new_plan]})`；
   plan 结构 `{goal, actions[], priority, prerequisites[], from_step: 当前 step, status: "pending", created_at}`（`from_step` 对齐 P4）。
5. 槽：`plan_enabled` 默认 False；关时直接返回 disabled，不写 working_state。

RED 测试（`tests/test_plan_from_reflections.py`，3 夹具）：
- T-R2a 无反思 → no_reflections，working_state 无 plans 键。
- T-R2b 有反思 → plans 长度 1（select 后只落最优），含 goal/actions/from_step/status=pending。
- T-R2c 关槽 → disabled 且 working_state 未变（深拷贝比对）。

### R3 触发接线：provider `sync_turn` 尾巴（槽默认关）

落点：`integrations/hermes_memory_provider/__init__.py` sync_turn 内，效用回填（`_pending_utility` 消费）之后。
```python
# R3: 反思规划闭环尾巴（槽默认关；开时每回合检查累积触发，不定时轮询——P2）
if getattr(self, "_slot_config", {}).get("reflect_plan_loop"):
    try:
        core.reflect_network(q, session=session_id)   # 内部按 reflect_threshold 累积判断
        core.plan_from_reflections(session_id)        # 内部按 cooldown/预算判断
    except Exception: pass  # fail-open，provider 契约
```
- provider 初始化槽位透传列表加 `reflect_plan_loop`（与 F8 `recall_auto_context` 同模式：`_cfg` 读 `memory.ouroboros.reflect_plan_loop`，显式真值才透传）。
- 冷却：core 侧 `reflect_cooldown_s` 槽默认 3600，`_last_reflection_at` 记在 `working_state.state` 里；未到冷却只更新累积量不产出。
- 关槽路径逐字不变（`tests/test_hermes_provider_writes.py` 既有用例须全绿）。

RED 测试（`tests/test_provider_reflect_plan.py`，2 夹具）：
- T-R3a 关槽：sync_turn 后无 reflective 新条、working_state 无 plans。
- T-R3b 开槽 + 累积达阈：sync_turn 后 reflective 条 +1 且 working_state.state.plans 非空（或 cooldown 内第二次 sync_turn 不新增）。

### R4 真实执行落档：`core.execute_plan(session, *, plan_index=-1)`（api.py 新增）

```python
def execute_plan(self, session: str, *, plan_index: int = -1) -> dict:
    """执行落档（P7 Learning 写长时）：把选中计划的 actions 逐条写为 episodic 证据条
    （kind=episodic, network=experience 信号词“计划执行”），状态 pending→executing→done；
    重规划（P4）：已完成步不重写，from_step 后步骤按最新反思重生成剩余计划。"""
```
实现颗粒：
1. 读 `working_state.state.plans[plan_index]`；无计划 → `{"status": "no_plan"}`。
2. 状态机：pending→executing（改 working_state）→逐条写证据条（每条 action 一条，structured 带 `plan_goal/plan_index/step`）→done。
3. 重规划（P4）：执行中若有新反思（`state.reflect_version` 变化），剩余步按 R2 重生成并替换，`from_step` 游标推进；已落档步不重写。
4. 写入面风险（P8）：actions 只落 `kind="episodic"` 普通条，**绝不写 procedure kind**；不晋升、不自动改 taxonomy 落点。
5. 审计：每步 `store.log("plan_execute", plan_id, {"step": i, "item_id": ...})`。
6. 槽：`plan_execute_enabled` 默认 False（与 R2 的 `plan_enabled` 分开——生成≠执行，双闸）。

RED 测试（`tests/test_plan_execute.py`，3 夹具）：
- T-R4a 无计划 → no_plan。
- T-R4b 正常执行 → done，证据条数 == len(actions)，全为 episodic，且无 procedure kind 新条。
- T-R4c 重规划：执行中注入新反思 → 剩余步被替换，已执行步不重复写（条数断言）。

## 5. 与 goal_directed 的接线（闭环收益点，R2 后自然发生）

现状：`goal_directed` 需 `goal` 输入，无则 degraded（灰度 302/302）。
接线：provider prefetch 开槽路径（F8）已透传 `goal`（`_ws.get("goal")`）——R2 把计划 goal 写进 `working_state.goal` 后，
`prefetch(mode=None)` 自动路由的 `goal→goal_directed` 档（`api.py:2748-2749`）即有真实输入。
判据：开槽后灰度复跑，`goal_directed` 的 `grounded` 标记在 labeled 样本上为 True 的占比 >0（对照 R2 前恒 False/缺失）。

## 6. 风险与回滚

| 风险 | 控制 | 回滚 |
|---|---|---|
| 写放大（反思条污染召回） | `reflect_budget=5`/episode + `reflect_threshold=150` 既有双闸；证据条可经正常淘汰 | 关 `reflect_network_enabled` 槽；存量 reflective 条按 kind 可批量归档 |
| 计划质量低（模板上限） | select 评估分低于阈值（0.4 `[工程]`）不落档只留痕 | 关 `plan_enabled` |
| 双写竞态 | R3 在 sync_turn 单线程尾巴执行；`_reflecting` 防重入复用 | — |
| 模块体积 | api.py 已 >4000 行；R1/R2/R4 三方法以独立模块 `reflection_loop.py` 落地，api 只加三行委托 `[工程]` | 删模块即回滚 |

模块拆分（本 spec 的结构约束）：新文件 `src/ouroboros_mem/reflection_loop.py`，
`reflect_network(core, ...)` / `plan_from_reflections(core, ...)` / `execute_plan(core, ...)` 三个纯函数，
api 侧 `_slot` 检查 + 委托。测试文件一一对应。

## 7. 验收总门（R1–R4 全过才算闭环成立）

1. 全量 pytest 绿（基线 516 + 新增 ≥11 测）；CI 双矩阵 success。
2. 灰度复跑（同 gray2 口径）：开槽组 `goal_directed grounded=True` 占比 >0；关槽组与现行逐字一致（`by_actual_source` 分布不变）。
3. 生产库抽查：`reflective` 条有 `reflects_on` 边、`plan_execute` audit 行存在；`procedure` kind 无计划来源新条（P8 守卫）。
4. 计数面同步（README/hero 506→实际值），RESULTS 入档独立探针段（与预注册门物理分开）。

## 8. 明确不做（本期）

- LLM 版反思/规划（P9 的另一半）——另案，须先有规则版基线数据。
- `NETWORKS.experience` 更名 `working` 对齐 CoALA 判据 1——涉 taxonomy 全量迁移，单独 spec。
- SYNTHEX 的 `_reflections/_plans` 内存存储、模拟 execute、 `NETWORK_KEYWORDS` 英文分类器——形态不搬（见 §2）。
- 任何存储改写：复用 `items` + `working_state` 两表，不建新表；有量后再议。

## 附：与既有工作的关系

- F8 `recall_auto_context` 开槽是 R3/R5 的前置（透传 goal/session 才有闭环输入）。
- N2 network 写入面是 R1 跨网探针的数据质量前提（experience 系个位数时跨网统计无意义）。
- 本 spec 不触碰：schema 四 flags、ivf_nprobe、graph_rrf_fuse、预注册门阈值、16 策略默认路由。
