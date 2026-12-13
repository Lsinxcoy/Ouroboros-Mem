# Ouroboros Mem 召回策略代码级修复方案（最细颗粒度）

> 状态：**方案（待拍板，未写实现代码）**
> 基线：`main@6bb23e9`，工作树干净。
> 生产只读实测（方案编写时）：`recall_events` 214 行（`recall:by_query=196`、`hybrid_v2=18`，`effect_status` 中 `helpful=6`、其余 NULL）；`refs` 1861 行全部为 `derived_from=1857`、`invalidated_by=4`，causal 关系 0；`items.network` 分布 `episodic=272, semantic=76, procedural=58, experience=11`；`working_state` 表不存在（首次调用 `_ensure` 才建表）。
> 灰度实测（2 个 LoCoMo 样本、302 labeled cases、临时库 840 items、无 schema_links）：`beam=0.3140`，`by_query=0.2729`，`confident/decay/evidence/generative/goal_directed/memory_v2/state_grounded=0.2729`，`adaptive=0.2597`，`diverse=0.2685`，`iterative=0.2205`，`causal/hela=0.1228`，`global=0.0047`，`four_network=0.0000`。该数字只作探针，不作判门。
> 硬约束：零第三方依赖（stdlib + sqlite3）；核心不调用 LLM/网络；单写者 + 事务；确定性排序；新行为默认关、fail-open；schema 纯增量；预注册门阈值（delta recall@5 CI 下界 >0 且 hybrid p95 ≤2× baseline）不因本方案改判；公开文档禁本机绝对路径/个人邮箱/内部代号/生产库名；benchmark 数据文件永不入库。

---

## 0. 一句话结论

问题不在“某个 mode 的权重没调好”，而在五层错位：**mode 命名 ≠ 实际候选来源、自动路由只覆盖 5/16、生产入口绕过自动路由、台账只记请求 mode 不记实际来源、16 个单测锁定标签而非独立性契约**。修复顺序必须是 **先记账（实际来源）→ 再分层（候选生成/重排/标注/视图）→ 再接生产灰度数据面 → 最后逐 mode 激活**，不能直接改默认路由或调权重。

---

## 1. 现状证据（全部来自当前代码与只读查询，非记忆）

### 1.1 16 个 mode 的真实谱系（逐文件核）

| # | mode | 文件 | 真实机制 | 候选来源 | 激活条件 | 无激活时行为 |
|---|---|---|---|---|---|---|
| 1 | `by_query` | `by_query.py:13-64` | bigram(`core.query`)+FTS/BM25 两路 RRF 权重 `[3.0,1.0]` | 词法 | `q` 非空 | 无词法命中时回 `GlobalRecall` 并标 `degraded/no-lexical-hit`（正确范例） |
| 2 | `global` | `global_recall.py:14-80` | 无 query 的五路视图 RRF（active/long_term/short_term/concept/recent，权重 `(3,1,1,1,1)`） | 全库视图 | 无 | 本身即视图，`q` 被忽略 |
| 3 | `memory_v2` | `memory_v2.py:11-22` | 纯门面 | `by_query` 或 `global` | `q` 非空走 FTS 包装 | 空 q 标 `facade-global/degraded`；有 q 只改 `meta.strategy=facade-fts`，零变换 |
| 4 | `adaptive` | `adaptive.py:34-60` | 先 `ByQuery/Global`，按 `detect_intent` 的 `node_type` boost（1.1/1.2/1.5）重排 | base | 无（恒可跑） | 恒等变换以外只有 boost，文件头自认“只重排，不改候选集合” |
| 5 | `beam` | `beam.py:14-41` | `ByQuery(k=max(k,32))` 宽召回后按 `0.5*relevance+0.3*fts+0.2*importance` 重排，`proxy=True` | base(宽) | 无 | 不是真 beam search，无状态扩展；灰度中唯一高于基线（0.3140 vs 0.2729），说明宽池重排在本样本上有局部效果，但权重未经校准 |
| 6 | `confident` | `confident.py:22-45` | base 后按 `effective_importance` 贴 `high/medium/low/abstain` 四档 | base | 无 | 只加标签，不改变候选与顺序；`abstain` 只是标签名，不触发弃权 |
| 7 | `decay` | `decay.py:10-39` | base 后乘 `taxonomy.decay_weight(memory_type, age)` 并重排 | base | 无 | `procedural` 恒 1.0（`_TYPE_PARAMS` shape=0），其余 Weibull 近似 |
| 8 | `diverse` | `diverse.py:13-29` | `ByQuery/Global(k=max(k,32))` 后 `diversity.dpp_order` | base(宽) | 无 | 候选池 ≥3 才 `diversity_applied=True`，否则恒等 |
| 9 | `evidence` | `evidence.py:29-51` | base 后收集各 hit 的 `structured.evidence_ids/negative_evidence/evidence_refs` 塞进 meta/`breakdown.evidence` | base | 无 | 无 evidence 字段时纯恒等（meta 里空列表） |
| 10 | `generative` | `generative.py:22-39` | base 后拼接已有 `structured.gist` 成 `RecallResult.text`，`llm_calls=0` | base | 无 | 无 gist 时 `text=""`，hits 原样透传 |
| 11 | `goal_directed` | `goal_directed.py:22-50` | goal 来自 `req.goal` 或 `working_state.get(session).goal`；按 `structured.goal==goal` 过滤 base | base | 有 goal 且有命中 | 无 goal 时标 `degraded` 返回 base；有 goal 无命中时 `hits=base.hits`（救不回 base 外候选） |
| 12 | `state_grounded` | `state_grounded.py:27-64` | 无 session/working_state 时返回 base；有 state 时按 state 的 goal/step/state 加权/过滤 | base | 有 session 或 working_state | 无 state 时只标 `degraded`（见下 §1.3 的三个变体差异） |
| 13 | `causal` | `causal.py:15-72` | 词法种子（bigram+FTS，上限 `max(3k,24)`）→沿 `CAUSAL_RELATIONS={causes,caused_by,causal,leads_to,because,prevents}` 的 `refs` BFS（默认 deep=3，`0.7**depth` 衰减） | 词法+图 | causal 边存在 | 无种子时用 Global 种子；无 causal 边时只剩种子重排——生产 causal 边 = 0，恒退化为种子排序 |
| 14 | `hela` | `hela.py:12-66` | 同 causal，但沿全部 `refs` 关系扩展（默认 hop=2，`0.6**depth`） | 词法+图 | 任意 refs 边 | 生产 refs 全是 `derived_from`，灰度临时库无 refs 时恒等种子（与 causal 同为 0.1228 即此原因） |
| 15 | `iterative` | `iterative.py:14-68` | base → `CorpusStats(全库)` → `expand_terms` → FTS/BM25 补单 term 命中（每轮重建全库统计、`budget=32`、轮询 interleave 缺失） | base+词项扩展 | 无 | 每轮全表重建 CorpusStats，p50 164.9ms 为 16 策略最慢之一 |
| 16 | `four_network` | `four_network.py:13-47` | 对 `NETWORKS=(experience,semantic,procedural,episodic)` 各跑一次 `GlobalRecall` 再 RRF | 全库视图×4 | 无 | `req.q` 完全不参与；与 §1.2 的 CoALA 四模块命名错位（见 §2.5） |

注册面：`registry.py:25-29` `CANONICAL` 16 名 + `ALIASES` 16 条 legacy 别名；`register()` 只校验 `.name` 非空，不校验候选来源契约。

### 1.2 路由与入口错位（三处代码同时成立）

1. **自动路由只覆盖 5/16**：`api.py:2729-2740`，`mode=None` 时依次判空 q→`global`、有 `goal`→`goal_directed`、有 `session+working_state`→`state_grounded`、词数 ≥8→`iterative`、其余→`by_query`。注释自认“无真实分布证据前不自动路由其余 12 策略”。其余 11 个（adaptive/beam/causal/confident/decay/diverse/evidence/four_network/generative/hela/memory_v2）永远不会被自动选中。
2. **生产入口硬编码绕过**：`integrations/hermes_memory_provider/__init__.py:407` 普通路径 `core.recall(q, k=5, mode="by_query")`；混合路径 `:402` 走 `core.query_hybrid_v2(q, k=5, safe=True, return_meta=True)`（不在 16 mode 体系内，台账 mode=`hybrid_v2`）。`_should_hybrid`（`:358-369`）按 `hybrid_sample_rate` 对 query 文本做 sha256 确定性采样。工具入口 `ouro_memory_recall`（`:310-315`）默认 `mode=by_query`，且不传 `goal/session/working_state`——所以 `goal_directed/state_grounded` 的自动路由在生产物理上触发不了。
3. **初始化只透传显式开的槽**：provider `:138-145` 的 `_slot_config` 只收集 `write_admission_enabled/utility_in_ranking` 为真项；`use_hybrid_v2` 走独立变量。新增任何槽位若不在此列表、或不在 `config.yaml` 写真值，core 永远读到默认值——这是已发生过的真断点（`5f95890` 修过一次），本方案任何新槽必须同时改 provider 透传面，否则“开了 config 等于没开”。

### 1.3 台账只记“请求 mode”，不记“实际来源”（核心记账缺陷）

- `api.py:2804-2811` 写台账时 `mode=f"recall:{canonical}"`（请求名），`route_stats` 只塞 `{"degraded": bool(res.meta.get("degraded"))}` 一个布尔。
- `measure.py:51-79` `RecallLedger.record` 的 `route_stats` 是 JSON 列，容量足够，但上游只写布尔。
- `api.py:1410-1426` `recall_mode_stats()` 按 `mode` 列分组算 helpful 率——分母是“请求过该 mode 的次数”，不是“该 mode 真正生效的次数”。`memory_v2` 有 q 时的 100% 本质都是 `by_query` 的功劳会被记在 `memory_v2` 名下。
- 三个 wrapper 的 identity fallback 口径不一致，必须统一（逐个核）：

| mode | 无激活输入时 | 标 degraded? | 来源 |
|---|---|---|---|
| `memory_v2` 空 q | 回 global | 是（`facade-global`） | `memory_v2.py:16-19` |
| `goal_directed` 无 goal | 回 base（hits 原样） | 是，`meta` 标 degraded 后整包返回 base 的 meta（mode 被覆盖回 `goal_directed`） | `goal_directed.py:37-40` |
| `state_grounded` 无 state | 回 base | 是（`:40`） | `state_grounded.py:34-41` |
| `by_query` 无词法命中 | 回 global hits | 是，带 `reason=no-lexical-hit` | `by_query.py:31-36`（正面范例） |
| `evidence/generative` 无字段 | 回 base hits、meta 加空 evidence/gists | **否**（无任何 degraded 标记） | `evidence.py:46-51`、`generative.py:36-39` |
| `confident` | 恒加标签 | **否**（无“标签≠置信概率”的声明） | `confident.py:41-45` |
| `four_network` | 恒跑四路 global | **否**（meta 不含 degraded、无 query 相关性声明） | `four_network.py:44-47` |

结论：`evidence/generative/confident/four_network` 的恒等回退是**静默**的——台账和统计面都无法区分“策略生效”与“策略空转”。这是本方案 P0 要修的记账问题，与召回质量无关，先修无风险。

### 1.4 图扩展没有可走的边（数据面缺失，非代码 bug）

- `causal` 只认 6 个关系名（`causal.py:11-13`）；全仓写入面 grep `add_ref(..., "causes"|...)` **0 命中**；`intelligence/contracts.py:11-13` 的 `RELATIONS` 虽含 `causes`，但那是 entity_relations 的关系集，不是 item refs。
- 生产 `refs` 1861 行 = `derived_from` 1857 + `invalidated_by` 4。说明 `hela` 在生产上其实有边可走（derived_from 链），但从来没被调用过（台账 0）；`causal` 在生产上无边可走，恒等种子排序。
- `hybrid_v2` 的 graph 通道（`api.py:2627-2646`）走的是另一套图：`intelligence/entities.py` 的 `EntityGraph.expand`（entity→entity 边 + mentions），与 `refs` 无关。两套图的边语义、置信度、有效期各不相同，方案中必须分开命名，禁止再用一个“graph”词混指。

### 1.5 测试锁定的是标签，不是独立性

`tests/test_recall_*.py` 共 21 文件 722 行。逐文件断言形态（已核）：

- `test_recall_diverse` 直接断言 `{ids} == {base ids}`（集合恒等）——把“空转”写成了期望行为。
- `test_recall_ab` 只断言 `by_query/global in modes`、`decision in {keep-default, consider-switch}`、默认不变——不测 16 路的任何一条。
- `test_recall_beam` 断言 `proxy is True`、权重三元组、top1 是 fixture a——锁死手写权重，无任何“宽池是否真带来 base 外候选”的断言。
- `test_recall_confident` 只断言四档 label 落点——`abstain` 永不触发真正的空返回或降级。
- `test_recall_generative/evidence` 只断言 fixture 里有 gist/evidence 时 meta 有值——无字段时的恒等行为无测试守护。
- 16 个 mode 无一有测试断言“产生了 base 之外的候选”或“无激活时 degraded=True 且 actual_source 正确”（因字段不存在）。

另：`tests/conftest.py` 的 autouse 夹具 `_restore_recall_registry` 已根治桩污染（快照/还原 `STRATEGIES`），本方案新测必须沿用，不得再写裸 `register` 桩。

### 1.6 `by_query` 自身的浪费（与 mode 问题独立、但放大成本）

`by_query.py:26` 无论词法命中与否，先无条件跑 `GlobalRecall().run(core, req)`，再决定是否用得上。词法命中时这趟 global（五路排序 + RRF + `_assemble`）纯浪费；`global` p50 本身约 29ms（灰度实测），叠加后 `by_query` p50 106.9ms。`allowed = rows_for(...)` 全表读一遍再做集合过滤，也是线性成本。修法见 §4 F6。

---

## 2. 论文依据层（回卡片/笔记原文核判据编号；无编号者标卡片级）

> 纪律（强化方案两层标注，本方案沿用）：论文依据层只引论文真实给出的机制与判据；本地权重、阈值、采样率一律是工程判断，禁止写“论文证明 α=0.5 最优”之类的话。下表第 3 列是“论文说了什么”，第 4 列是“我们本地怎么落（工程判断）”，混报即违规。

| # | 论文 | 判据（笔记编号/章节） | 原文要点 | 本地落点（工程判断） |
|---|---|---|---|---|
| P1 | Fidelity Before Structure 2601.00821 | 笔记判据 1、4、9、12；§3.1/§4.4/附录 M | 固定管线（粗排 top-30 → rerank → top-15）下，图扩展把关键词召回从 25.8% 拉到 71.8% 但最终准确率对 chunks 是 null（43.1 vs 43.9）；“召回 ≠ 答案质量”；且必须区分“存丢了（lossy）”与“取漏了（ranking_miss/unreachable）” | 本地：①任何 mode 的 A/B 必须固定候选池与 k，只换被测变换（§5 评测纪律）；②`causal/hela` 的收益验收必须报“图扩展带来的 base 外候选数”与最终 recall@5 双指标，禁止只报覆盖（§4 F4）；③失败归因沿用 R1 三列（`ok/unreachable/ranking_miss`，`bench.py` 已接线），不新造口径 |
| P2 | MLEvolve 2606.06473 | 笔记判据 14；§3.3 式(11) | lexical 与 vector 用 RRF 按排名融合（不用原始分），量纲不同的检索器互不压过 | 本地：`hybrid_v2` 已用 RRF（`api.py:2647`），本方案只要求：图扩展/词项扩展的候选必须以**独立排名列表**进 RRF，禁止把图分/词项分加权进 base 分数（§4 F4/F5） |
| P3 | Jetriever 2611.21478 | 笔记判据 1、2、4、7、14；§2/§3/§6.3 | 检索判断应为“对答案的效用”而非相似度；用 oracle 上界定位瓶颈（84.0 vs 14.4）；候选集有限时应遍历真实候选判效用而非猜关键词；必须分报“能找到（大 k recall）”与“能排对（R@1）”；便宜粗筛可能恰好丢掉间接有用的记忆，粗筛验收指标必须高召回 | 本地：①评测脚本对每 mode 分报 recall@5 与候选池 recall@32（§5）；②`beam` 的宽池（k=32）方向与判据 4/17 一致，但其 `0.5/0.3/0.2` 权重无论文依据，须在等候选集上重测后再定（§4 F7）；③不引入决策模型（核心禁调 LLM），效用面继续用 helpful 台账口径 |
| P4 | CoALA 2309.02427 | 笔记判据 1、4、5；§4.1/§4.3-4.5 | 四记忆模块：working（跨调用持久结构）/episodic（历史决策周期经验）/semantic（世界知识）/procedural（隐式权重+显式代码）；retrieval=读长时、learning=写长时、reasoning=写短时 | 本地：`four_network` 现名与 CoALA 错位——它的四值是 `NETWORKS` 分类轴（`taxonomy.py:18`），不是 CoALA 的 working/episodic/semantic/procedural。修复：`four_network` 更名语义钉死为“网络分类视图”，或真正拆出 working 视图（读 `working_state`，见 §4 F8）；禁止在文档里把 `NETWORKS` 称作 CoALA 四模块 |
| P5 | Reasoner/DPP 2601.00003 | 笔记判据 5；§III-B | DPP 核矩阵：对角=相关性、非对角=冗余，一个矩阵同时管两件事 | 本地：`diverse` 的 DPP 方向有据，但“多样性只重排不扩候选”决定它永远救不回 base 外的 gold。落点：`diverse` 降级为 rerank 参数（与 `query(diversity=...)` 已有路径二选一，见 §4 F3），不再独立计数 |
| P6 | Weibull 衰减 2601.18642 | 笔记判据 6、8；§2.1-2.2 式(3)(4)(6) | 双阈值 0.7 上移/0.3 下移防抖动；Weibull 型 `exp(-λ·t^β)`，β=0.8 亚线性（长时）/1.2 超线性（短时） | 本地：`taxonomy.decay_weight` 已是 Weibull 近似（shape 五档），`decay` mode 可保留为 rerank 参数；阈值 0.7/0.3 不直接移植，只借“迟滞防抖”思想给后续 working_state 晋升用（§4 F8） |
| P7 | Generative Agents 2304.03442 | 笔记判据 2；§4.1 | 检索三因子 recency/relevance/importance 各归一化后加权 | 本地：`global` 的五路 RRF 不是三因子加权，属不同设计（视图融合）。不改公式，只在文档标注区别，禁止拿 P7 为 `global` 权重背书 |
| P8 | Hebbian 记忆 2604.16839 | 笔记判据 2、5、6、12；§3.2/§3.4 式(1)(4)(5) | 共激活边强化 `w←(1-λ)w+η·I`；扩散 `S(vj)=Sbase(vj)+β·ΣSbase(vi)·wij` 单跳；第二路只补位不重复；蒸馏产物必带 confidence + supporting evidence | 本地：`store.reinforce_refs` 已实现 Hebbian 更新（η/λ 常数在 store 层）；缺的是“调用点”——投递共活时是否强化，见 §4 F4 的可选步（默认关）。第二路补位原则直接约束 `hela/causal/iterative` 的融合方式：扩展候选不得覆盖 base 排名，只能以独立排名进 RRF 或追加到尾部并标记（本地现行 `0.6**depth/0.7**depth` 乘性降权是工程近似，非论文公式） |

**卡片级（无 L2 笔记，只有卡片证据，引用时必须标“卡片级，不作强判据”）**：EVAF（写入门双因子，强化方案 S1 已用，本方案不重复引用）、Trojan Hippo（AM/HM 熔断，S2 已用）。本方案不新增卡片级判据。

**明确不引用的（防混报）**：① SAG2 的具体中文过滤规则与 `candidate_k=100` 数值——那是两阶段取数结构，其“候选生成→重排”分层思想已由 P1/P3 覆盖，数值不移植；② 任何 reranker 的具体权重（如 `beam` 的 0.5/0.3/0.2）——无标注数据拟合前一律是手写常量，文档写“手写代理，待校准”；③ MLEvolve 的渐进探索调度 `w(t)`（判据 2/3/5）属搜索调度，与召回 mode 无关，不套用。

---

## 3. 目标分层（16 mode 重新归类，不删名、不改默认路由、不动预注册门）

```
候选生成层（产生 base 之外的候选，必须以独立排名列表进融合）
  ├─ lexical        ← by_query 的 bigram+FTS 双路（保留为 by_query 本体）
  ├─ graph_refs     ← hela（全部 refs）/ causal（仅 causal 关系子集）
  ├─ term_expand    ← iterative 的扩词补单 term 命中
  └─ hybrid/schema  ← query_hybrid_v2 的 vector/structured/graph/schema 四通道（760 不动，仅台账对齐）

视图层（无 query 语义，禁止用 recall@5 评价，禁止自动路由给有问题查询）
  ├─ global         ← 保留原名
  └─ four_network   ← 改名语义：NETWORKS 分类视图（原名作别名保留兼容）

重排/标注层（只在既有候选集上变换；无输入证据时标记 degraded，不得冒充独立策略计数）
  ├─ adaptive       ← intent boost（重排参数）
  ├─ beam           ← 宽池线性重排（重排参数；权重待校准）
  ├─ decay          ← Weibull 乘子（重排参数）
  ├─ diverse        ← DPP（与 query(diversity) 二选一，见 F3）
  ├─ goal_directed  ← goal 过滤/加权（有 goal 才激活）
  ├─ state_grounded ← working_state 加权（有 state 才激活）
  ├─ confident      ← 标签标注器（不改变候选与顺序）
  ├─ evidence       ← 证据收集标注器（不改变候选与顺序）
  └─ generative     ← gist 拼接标注器（hits 恒等，text 字段是唯一产出）
```

兼容红线：`registry.CANONICAL` 16 名 + `ALIASES` 16 条别名全部保留（`recall(mode=...)` 旧调用逐字可达）；`api.recall` 的 fail-open 回退旧 `query()` 契约不变；自动路由 5 档触发条件不变（本方案不扩自动路由，直到各 mode 有真实分布证据）；所有新 meta 字段纯增量，老消费者忽略新键。

---

## 4. 逐项修复（F1–F8；每项失败即停，不连带改下一项）

> 执行纪律（沿用强化方案）：逐项 RED→实现→相关回归→提交；新行为默认关或纯增量 meta；开销异常熔断；无对照不设阈值。每项给出精确文件:行锚点、改法、测试名、验收数字。行锚点为编写时实测位置，改前须以 `grep -n` 复核漂移。

### F1（P0）RecallResult.meta 增实际来源三件套，台账与统计按实际来源归因

**问题**：§1.3。`recall_mode_stats`（`api.py:1410`）按请求 mode 分组，功劳错记。

**改法（纯增量，零行为变化）**：
1. `src/ouroboros_mem/recall/contracts.py` `RecallRequest` 不动；`RecallResult` 不动（meta 是 dict，增键即可）。
2. `src/ouroboros_mem/api.py:2804-2811` 写台账处，`route_stats` 从 `{"degraded": bool}` 扩为结构化对象（键名钉死）：
   ```python
   route_stats = {
       "degraded": bool(res.meta.get("degraded")),
       "degraded_reason": str(res.meta.get("reason") or res.meta.get("degraded_reason") or ""),
       "requested_mode": canonical,
       "actual_source": str(res.meta.get("actual_source") or canonical),
       "activation": res.meta.get("activation") or {},   # 见下各 mode 约定
       "candidates_n": int(res.meta.get("candidates") or 0),
   }
   ```
   注意 `res.meta` 可能被策略替换，读不到时用 `canonical` 兜底并在 `degraded_reason` 记 `meta_source_missing`（显式，不静默）。
3. 各策略文件补 `actual_source/activation`（逐文件，最小改动）：
   - `by_query.py`：正常 → `"by_query_lexical"`，`activation={"bigram_n": len(bigram), "fts_n": len(lexical)}`；无词法命中回 global → `actual_source="global_fallback"`（已有 `reason=no-lexical-hit`，统一改键名 `degraded_reason` 并保留 `reason` 别名一版）。
   - `global_recall.py`、`four_network.py`：`actual_source` = 本名；`four_network` 另记 `activation={"query_ignored": True, "networks": per_net}`。
   - `memory_v2.py`：两分支分别记 `actual_source="global_fallback"/"by_query"`，`activation={"facade": True}`。
   - 包装类（adaptive/beam/confident/decay/diverse/evidence/generative）统一：`actual_source` 取 base 的真实来源（递归透传 base.meta 的 `actual_source`），`activation` 记本层是否实际变换：`{"transform_applied": bool, "base_mode": ...}`。恒等时 `transform_applied=False` 且 `degraded=True, degraded_reason="identity_transform"`。
   - `goal_directed.py`：无 goal → `actual_source=<base 真实来源>, degraded=True, degraded_reason="no_goal"`；有 goal 无命中 → `degraded_reason="goal_no_match"`（现行为 `hits=base.hits` 不变，只补标记）。
   - `state_grounded.py`：无 state → `degraded_reason="no_working_state"`；有 state 无样本命中也须记 `activation={"state_hits": n}`。
   - `causal.py/hela.py`：`activation={"seeds_n", "edges_seen", "expanded_n", "seed_source": "lexical"|"global_fallback"}`；无边扩展（expanded_n=0）时 `degraded=True, degraded_reason="no_graph_edges"`（注意：causal 在生产恒为此态，这是事实陈述不是错误）。
   - `iterative.py`：`activation={"rounds_used", "terms", "added_n"}`。
   - `confident.py`：`activation={"label_counts": counts}`，并新增 `meta["confidence_semantics"]="importance_label_not_probability"`（钉死 §1.3 标注，明示不是校准概率）。
4. `api.py:1410-1426` `recall_mode_stats()` 改为**双口径同出**：保留现有按 `mode` 列分组（键 `by_mode`），新增按 `route_stats.actual_source` 分组（键 `by_actual_source`，用 `json_extract(route_stats,'$.actual_source')`，SQL 在现有 SELECT 上并行一条）；两口径都出 `{n, helpful_rate}`。`am/hm` 占位字段保留但注明单维（不改语义，防下游断裂）。
5. `measure.py` 的 `stats()`（`:131-166`）`by_mode` 字段不改结构（已有消费者 `library_health.py:32`），只在返回体增 `by_actual_source` 同构列表。
6. `api.py:2772-2794` 异常回退路径：`res` 的 meta 已含 `error/detail`，补 `actual_source="query_fallback", degraded_reason="exception:<TypeName>"`。

**测试（先 RED）**：
- `tests/test_recall_provenance.py`（新建）：`test_recall_ledger_records_actual_source`（by_query 正常命中时台账 `route_stats.actual_source=="by_query_lexical"`）；`test_wrapper_identity_is_marked_degraded`（evidence 无字段时 `degraded is True` 且 `actual_source` 等于 base 来源）；`test_goal_no_goal_marks_reason`；`test_stats_split_by_actual_source`（造两行同 requested 不同 actual，断言两口径计数分离）。
- 既有 `tests/test_recall_events.py`、`tests/test_global_consume.py` 回归须全绿（存量断言 `ev[0]["route_stats"]` 若深比较需放宽为子集断言——改测试时只放宽多键，禁止删原断言）。
- 变异验齿：把 F1 的 `actual_source` 写入改为常量 `"by_query"`，新测应红。

**验收**：全量测试绿（基线 459 passed/3 skipped，新增 ≥4 测）；生产重启后抽查台账新增行 `route_stats` 三件套齐全；旧行（无 actual_source）统计显示为 `null` 组不崩。

**风险与回退**：若某策略 meta 结构与假设不符（如 hits 为非 dict），写入走 `try/except` 包裹并记 `degraded_reason="route_stats_write_failed"`——台账写失败不得阻断召回（现有 fail-open 在 `api.py:2812-2819` 已包，沿用）。

### F2（P0）统一 degraded 语义：恒等回退必须显式，不得静默

**问题**：§1.3 表中 `evidence/generative/confident/four_network` 静默恒等。

**改法**：只改各 wrapper 的 meta 出口，不改 hits：
1. `evidence.py:46-51`：当 `ids` 与 `neg` 均空 → `meta.update({"degraded": True, "degraded_reason": "no_evidence_fields", "actual_source": <base>, "activation": {"evidence_n": 0}})`；有字段才 `transform_applied=True`。
2. `generative.py:36-39`：`gists` 空 → 同式，`degraded_reason="no_gist_fields"`；另把 `text=""` 的空文本语义写进 meta：`activation={"gist_n": 0}`。
3. `confident.py:41-45`：恒 `transform_applied=True`（标签确实贴了），但加 `confidence_semantics` 声明（见 F1）；另：当全部 hits 落 `abstain` 档时记 `degraded_reason="all_abstain_labels"` 并 `degraded=True`（注意：只标记，不清空 hits——弃权属上层 prompt 策略，见 F7 的边界决定）。
4. `four_network.py:44-47`：恒记 `actual_source="four_network_view", activation={"query_ignored": True}`，且 meta 增 `"view_only": True`；`api.py` 台账侧对 `view_only` 的行在 `recall_mode_stats` 中单列（F1 的双口径已含，不另开列）。
5. `api.py:2772` 异常路径与 `by_query` 已有标记对齐键名：统一 `degraded_reason`（保留 `reason` 读兼容一版，写只写新键）。

**测试**：`tests/test_recall_provenance.py` 追加 `test_identity_fallbacks_are_degraded`（参数化四 mode 无输入恒等场景）；`tests/test_recall_evidence.py`/`test_recall_generative.py` 既有断言不变、新断言只增。

**验收**：16 mode 在“无激活输入”夹具下全部有可观测 `actual_source + degraded/degraded_reason`；grep 全仓 wrapper 的 `return` 出口无裸回 base 不补标记者（人工清单复核）。

### F3（P1）分层归类落地：重排/标注层降级为参数语义，保留旧名兼容

**问题**：§3 分层若只写文档不落代码，`recall_mode_stats` 仍按旧名计数。落法选最小兼容路径：

1. `registry.py` 新增 `LAYER` 映射（纯数据，不拦截）：
   ```python
   MODE_LAYER = {
       "by_query": "candidate", "causal": "candidate", "hela": "candidate", "iterative": "candidate",
       "global": "view", "four_network": "view",
       "adaptive": "rerank", "beam": "rerank", "decay": "rerank", "diverse": "rerank",
       "goal_directed": "rerank", "state_grounded": "rerank",
       "confident": "annotate", "evidence": "annotate", "generative": "annotate",
       "memory_v2": "facade",
   }
   ```
   并在 `canonical_mode` 旁加 `mode_layer(mode)` 只读函数。
2. `api.py:1410` `recall_mode_stats()` 返回体增 `layer_of_mode`（直接用上映射拼 dict），`scripts/library_health.py:32` 周报增一节按 layer 汇总（只读展示，不改口径）。
3. `diverse` 与 `query(diversity=...)` 二选一：核 `api.py` 现有 diversity 路径（`_query_needs_structured` 与 DPP 段）确认语义等价后，`diverse` mode 的实现改为内部转调同一函数（禁止两套 DPP 并存）；若不等价则在方案执行时停下另立子项，不强并。执行前置检查命令写进任务清单（见 §6 T3）。
4. `memory_v2` 保留但文档与 meta 钉死 facade 语义（F1 已补 actual_source）；本方案不删名。

**测试**：`tests/test_recall_registry_layers.py`（新建）：断言 16 名全有 layer 映射、别名解析后 layer 一致、未知 mode 仍抛 `InvalidPayload`。

**验收**：`library_health` 输出含 layer 汇总；旧调用 `recall(mode="recall_beam")` 等别名行为逐字不变（`tests/test_recall_contract.py` 别名测回归）。

### F4（P1）图扩展治本：边语义对齐 + 来源可观察 + 第二路只补位

**问题**：§1.4。`causal` 认的 6 个关系在生产出现 0 次；`hela` 认全部关系但生产 refs 只有 derived_from；两者在无图数据时与种子排序同分却无任何标记。论文侧 P1（图补召回不补答案）+ P8（第二路只补位）。

**改法（两步，先可观察，后语义）**：
1. **可观察（本方案内必做）**：`causal.py/hela.py` 的 meta 按 F1 补 `seed_source/edges_seen/expanded_n`，无扩展时 `degraded_reason="no_graph_edges"`。另统一传播公式注释：现行 `0.7**depth`（causal）/`0.6**depth`（hela）是本地手写衰减，在 docstring 明示“工程近似，非论文式(4)；论文 β=0.1 单跳见 P8，本仓用深度衰减替代”。
2. **边语义对齐（本方案内只定契约，不写边生成器）**：在 `docs/specs/` 增补 §12（见 §7 文档清单）钉死关系词表：
   - `refs` 允许关系 = 现行写入面全集（cites/contradicts/supersedes/superseded_by/derived_from/derived/summarized_from/reflects_on/fused_from/fused_into/invalidated_by）+ 预留 causal 六词（`causes/caused_by/causal/leads_to/because/prevents`，标“待写入面”）。
   - `causal` mode 的可走集 = 预留六词 ∩ 实际存在边；`hela` 可走集 = 上表全部现行关系。
   - 边生成器（谁写 causal 边：schema_links 投影？entity graph 投影？人工 add_ref？）**不在本方案内立项**——无边时 causal 恒 degraded 是可接受终态，先把“无边”从静默变显式。生成器另案（需先定 relation 词表与置信度门，引用 P8 蒸馏必带 confidence+evidence）。
3. **第二路只补位（P8 判据 13 的本地化）**：`causal/hela` 的扩展候选排序改造：base 种子进主排名，扩展候选以独立的 `return RecallResult` 内部排名标记 `breakdown["graph_rank"]`，最终融合走 `rrf_fuse([seed_ranking, graph_ranking])` 而非乘性降权混排；`expanded` 候选的 `breakdown` 必含 `via/relation/hops/edge_weight`（现行已有，保留）。此项动排序语义，须在 F1/F2 的标记就绪后单独 A/B（§5），默认关：以槽位 `graph_rrf_fuse`（默认 False）门控，关时逐字现行行为。
4. `store.refs_of`（`store.py:513`）双向取边保持不变（语义已核：含 valid_from/valid_to 过滤）；本方案只增一个只读计数面 `Store.ref_relation_counts()` 供 `library_health` 展示边分布（纯 SELECT，无写）。

**测试**：`tests/test_recall_graph_provenance.py`（新建）：无边库 `causal/hela` 均 `degraded_reason=="no_graph_edges"`；有 `derived_from` 边时 hela `expanded_n>=1` 且 `actual_source` 含图来源；有手工 `add_ref(..., "causes")` 边时 causal 可达（夹具写边合法，生产无此边是数据事实不是代码缺陷）；`graph_rrf_fuse` 关时结果与改造前逐条一致（golden 对照测）。

**验收**：`library_health` 显示 refs 关系分布；causal 在生产库直调返回 degraded 标记而非静默同分（手工冒烟命令写进任务清单，用只读连接）。

### F5（P1）`iterative` 成本与正确性：CorpusStats 缓存 + 轮询语义对齐

**问题**：`iterative.py:27-43` 每轮 `all_items` 全表 + `CorpusStats([...])` 全量重建；多 term 命中顺序按 term 串行追加（无 round-robin interleave），与 SAG2 规格 §3.8 的取数纪律不一致；灰度 p50 164.9ms/p95 200.0ms 为 16 路最慢，recall@5 0.2205 低于基线（扩词在该样本上有害无据）。

**改法**：
1. `CorpusStats` 构建结果按 `(db 指纹, item_count, max(updated_at))` 缓存进实例（参照 W2 指纹缓存模式：store 层探针 SQL 计数+时间戳，机制见 `expansion_stats_cache` 既有实现，本方案只复用其探针口径，不新造签名）。探针失败时退化为每轮重建（行为不变，只慢）。
2. 多 term 命中改为 round-robin interleave（复用 `expansion.py` 的 `retrieve_expansion` 取数序，见 SAG2 规格 :142-144），`seen` 去重，累计达 `candidate_k = max(4k, budget)` 停；单 term 内序不变。
3. 每轮后 `activation` 刷新（F1 已定义）。
4. 不改默认 rounds=2/budget=32；不以此项改自动路由触发（词数 ≥8 维持）。

**测试**：`tests/test_recall_iterative2.py`（新建）：同库连调两次第二次不重建（用计数探针断言 SQL 次数或直接断言缓存对象复用）；多 term interleave 后结果集与旧串行集合同、分序不同并钉死新序；预算帽生效。

**验收**：灰度脚本（§5）复测 iterative p50 降幅单独报数；recall@5 若仍低于基线，文档登记“扩词在本样本有害”，不据此下线（样本太小），只决定“不扩自动路由”。

### F6（P1）`by_query` 去掉无条件 Global 空跑

**问题**：§1.6。`by_query.py:26` 先跑 Global 再判词法命中。

**改法（严格等序）**：把 `GlobalRecall().run` 推迟到确认 `bigram/lexical` 皆空之后才执行；命中分支的 hits/scores/breakdown 逐字不变（golden 测钉死）。`allowed` 集合过滤：保留（语义正确：filters/scope/safe 收窄），但改为在融合前对候选 id 做集合过滤（现行已是此序，勿动）。

**测试**：`tests/test_recall_by_query.py` 追加 `test_by_query_lexical_hit_skips_global`：以 monkeypatch 计数 `GlobalRecall.run` 调用，词法命中时计数 0、无命中时计数 1（只读桩，conftest 夹具会还原 registry，但 GlobalRecall 是类引用，用 unittest.mock.patch 作用域内替换并 finally 还原）。

**验收**：灰度复测 by_query p50 下降单独报数；全量测试绿。

### F7（P2）`beam/adaptive/decay` 重排参数校准面（不改默认，攒数据）

**问题**：`beam` 权重 `(0.5,0.3,0.2)` 与 `adaptive` 的 boost 表（1.1/1.2/1.5）均为手写常量，无校准数据；灰度单点（beam +0.0411、adaptive −0.0132）样本量 302、2 conv，不可据此定权重（P1 判据 1：固定管线只换一个变量）。

**改法**：
1. 三个 wrapper 的权重/boost 改为可注入：`req.extras["beam_weights"]` / `_BOOST` 表外提为模块常量并允许 `extras["intent_boosts"]` 覆盖（未传走现值，逐字不变）。禁止改默认值。
2. `confident` 的 `confidence_semantics` 声明（F1）+ 阈值 `(0.9,0.7,0.4)` 外提为模块常量 `THRESHOLDS`（现行已是常量，只补注释“重要性分档，非概率校准”）；`abstain` 语义钉死：mode 层只标注不弃权，真正的空返回由调用方按 `degraded_reason=="all_abstain_labels"` 决定（provider 不自动清空，见 §边界）。
3. 校准实验设计写进 §5 评测脚本参数面（网格只跑离线灰度，不进生产自动路由）。

**测试**：既有 `test_recall_beam/adaptive/confident` 回归 + 新增 `test_weights_injectable_defaults_unchanged`（不传 extras 时与现行逐字一致；传参时生效）。

**验收**：无默认行为变化（golden 对照）；灰度 §5 跑出 beam 权重三档对照表后，是否改默认权重另行拍板（不在本方案内）。

### F8（P1）`state_grounded/goal_directed` 激活数据面：provider 补传上下文（仅显式开关时）

**问题**：§1.2-2/3。生产入口不传 goal/session/working_state，两 mode 的自动路由永不触发；`working_state` 表在生产不存在。

**改法（默认关、显式开才传）**：
1. provider `initialize`（`:138-145`）透传面增 `recall_auto_context` 槽（沿用 `_slot_config` 模式：config `memory.ouroboros.recall_auto_context=true` 才传）；core 侧槽位 `recall_auto_context` 默认 False，无此槽时 `api.recall` 逐字现行（自动路由条件不变）。
2. provider `prefetch`（`:400-415`）：开槽时从 `working_state.get(core, session_id)` 读当前 state，把 `goal/session/working_state` 三键传入 `core.recall(..., mode=None)`（不再硬编码 `mode="by_query"`）；关槽时保持现行 `mode="by_query"` 硬编码逐字不变。工具入口 `ouro_memory_recall` 同步：args 含 `goal/session` 时透传、mode 缺省改 `None` 走自动路由（仅开槽时），关槽保持 `by_query` 默认。
3. `update_working_state` 的写入面不在本方案新增（provider 的 `sync_turn` 是否写 goal/step 见待定问题 §8-Q3）；本项只做“读侧接通”，无写入时 state 为空 → F2 的 degraded 标记兜底，不冒充激活。

**测试**：`tests/test_provider_auto_context.py`（新建，integrations 测）：关槽时 prefetch 的 mode 与现行一致（mock core.recall 断言 kwargs）；开槽且无 working_state 时 meta 含 `no_working_state` 标记；开槽且有 state 时请求含三键。

**验收**：生产不开槽时零行为变化（回归 + 配置 grep 双证）；开槽冒烟留待 F1 标记就绪后再做（顺序依赖）。

### F9（P2）`four_network` 与 `global` 的视图语义钉死

**改法**：不改实现（四路 Global + RRF），只改契约面：docstring 与 meta 增 `view_only/query_ignored`（F1/F2）；`docs/MOTHER_MEMORY_PARITY.md` 的四值表述与 `NETWORKS` 对齐（§7 文档清单）；灰度评测中两 mode 排除在 recall 竞速外、单列视图冒烟（§5）。`NETWORKS` 的 `experience` 是否更名 `working`（CoALA 对齐）不在本方案内——改名涉 taxonomy 写入面与存量数据迁移，另案。

**测试**：`tests/test_recall_four_network.py` 追加视图标记断言；既有“四网各有命中”断言不变。

---

## 5. 评测与验收纪律（本方案的判门方式，不烧预注册轮次）

1. **固定管线、只换一个变量**（P1 判据 1 的本地化）：以仓外灰度脚本（scratch `gray_strategies.py` 已有，口径：临时库 materialize 前 2 conv + `index_items` + 独立端点 11435）为基座，给它补三项再用：①分报 `recall@5`、`recall@32`（候选池）、`base_outside_gain`（相对 by_query 新增进 top5 的 gold 数）；②每 mode 输出 `actual_source/degraded` 分布（读 `res.meta`，不读台账——避免 F1 未落地时测不到）；③`four_network/global` 只报命中分布不进名次表。
2. **样本升级**：探针用前 2 conv（302 labeled）只许“机制冒烟”；任何“改默认/改权重”的结论必须升到全量 10 conv、1982 labeled 的标准 bench 离线臂（不开 schema flags、不烧判门轮），且走预注册口径外旁路（结果只入档 `SCHEMA_MEM_RESULTS.md` 探针段，不碰 `eligible`）。
3. **延迟分口径报**：p50/p95 分 mode 报，注明端点（独立 11435）与库规模（840 items）；F5/F6 的收益同口径对照（改前改后各跑一遍），禁止跨口径比。
4. **门**：本方案验收门 = ①全量测试绿（基线 459+新增）；②灰度复测表入档（RESULTS 探针段）；③生产台账抽查三件套出现；④变异验齿（每项至少一例）。schema 四 flags 维持关停；`ivf_nprobe` 槽位维持默认 0；预注册门阈值不改（delta CI / p95 2× 双线原样）。

---

## 6. 任务清单（执行序，逐项独立提交）

| # | 任务 | 文件面 | 前置 | 验收 |
|---|---|---|---|---|
| T1 | F1 记账三件套 + 双口径统计 | `contracts.py`（不动结构，只约键）、`api.py:1410,2804`、`measure.py:131`、16 策略 meta 出口 | 无 | §4-F1 测试 + 变异验齿 |
| T2 | F2 identity degraded 统一 | `evidence/generative/confident/four_network/goal/state/by_query` meta 出口 | T1 | §4-F2 测试 |
| T3 | F3 分层映射 + library_health layer 节 | `registry.py`、`scripts/library_health.py`；前置核 `query(diversity)` 与 `diverse` 语义等价 | T1 | §4-F3 测试 |
| T4 | F4 图可观察 + 边词表契约（文档 §12）+ `graph_rrf_fuse` 默认关实现 | `causal.py`、`hela.py`、`store.py`（增 `ref_relation_counts` 只读）、`docs/specs/` | T1/T2 | §4-F4 测试 |
| T5 | F5 iterative 缓存+interleave | `iterative.py`、`bm25.py`/`expansion.py`（只读复用） | 无 | §4-F5 测试 |
| T6 | F6 by_query 去空跑 | `by_query.py` | 无 | golden 对照 + 计数测 |
| T7 | F7 权重可注入（默认不变） | `beam.py`、`adaptive.py`、`confident.py` | 无 | golden 对照 |
| T8 | F8 provider 上下文透传（默认关） | `integrations/hermes_memory_provider/__init__.py`、`api.py` 槽位读取 | T1/T2 | §4-F8 测试 |
| T9 | F9 视图语义文档对齐 | `four_network.py` docstring、`docs/MOTHER_MEMORY_PARITY.md` | T1 | 视图标记测 |
| T10 | §5 灰度脚本补三指标 + 复测入档 | 仓外 scratch（不入库）→ 结果摘要入 `docs/SCHEMA_MEM_RESULTS.md` 探针段 | T1–T9 | 复测表 |

提交口径沿用既有：每片 `feat(recall): …` 小步提交并 push；计数面（README 徽标 455、hero.svg）若测试数变化同步（当前徽标口径为 455，新增测后按实测数全量更新，`social-preview.png` 二进制徽标仍为遗留待办不阻塞）。

---

## 7. 文档清单（与代码同片提交）

1. `docs/specs/MMMEM_BORROWING_SPEC.md` 增 §12「召回分层与边契约」：四层定义（§3）、refs 词表与 causal 预留六词、第二路只补位原则、图融合默认关槽位。
2. `docs/MOTHER_MEMORY_PARITY.md`：四值表述改为 `NETWORKS` 分类轴，删 CoALA 四模块暗示；`global/four_network` 视图语义与灰度排除注记。
3. `docs/SCHEMA_MEM_RESULTS.md`：增探针段（灰度复测表 + F1 生产台账抽查），与预注册判门段物理分开，禁止混排改判。
4. `docs/STRENGTHENING_PLAN.md` §3（策略面灰度）回填本方案落地状态（一行链接即可，不重写）。

---

## 8. 边界与不做清单（越界即停）

- **不做**：删任何 mode 名/别名；改 `recall()` 自动路由触发条件；开 schema flags；改预注册门阈值；以灰度小样本数字改生产默认；写 causal 边生成器（F4 只定契约）；改 `NETWORKS` 取值或存量数据；引入第三方依赖或让核心调 LLM/网络；把 `confident` 标签升级成概率/弃权门；动 `query_hybrid_v2` 通道权重（其台账对齐限于 route_stats 增键，通道公式不在本方案）。
- **待拍板问题（不阻塞 T1–T3、T5–T7）**：
  - Q1：`diverse` 与 `query(diversity)` 若不等价，是保留双实现还是另立合并子项？（T3 前置核查回答）
  - Q2：`graph_rrf_fuse` 的 A/B 是否值得在无 causal 边时先行？建议否——先以 hela 的 derived_from 边做离线臂，causal 待边生成器另案。
  - Q3：`working_state` 的写入面由谁写（provider sync_turn 写 goal/step，还是 core 自动写）？F8 只接读侧，写入面需另案定契约（CoALA 判据 4/5：reasoning 写短时、learning 写长时，本地对应 `update_working_state` 调用点须明示）。

---

## 9. 一句话执行口径

**先记账（T1/T2）→ 再分层（T3）→ 补图与迭代的边（T4/T5）→ 砍空跑（T6）→ 参数面就绪（T7）→ 接生产上下文（T8）；schema flags 与 IVF 维持关停，预注册门不碰。**
