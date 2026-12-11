# MMMem 借用方案 — 任务感知经验巩固（2611.30287）

- 版本：v2（2026-12-11，吸收 Search-RSI 四启发，见 §3.7）
- 对象：`E:/Ouroboros Mem`（`src/ouroboros_mem/`）
- 论文锚：arXiv:2611.30287《MMMem: Self-Improving Agents with Task-Aware Multimodal Experience Consolidation》（§3.3 经验巩固/留存门、§4.3 消融、§5 Limitations）；arXiv:2611.27780v2《Search-RSI》（§3.2 不可达负样本、§4.1 前沿诊断 Eq.4、§4.2 同步支撑注入、§4.3 策略引导准入）。数字均为论文自报，未独立复测；本方案只借机制，不借数字预期。
- 纪律：先固化（本文件）→ 再实现 → 再验证。新能力默认关闭、fail-open；schema 纯增量；核心零第三方依赖、不调 LLM/网络。

---

## 1. 借什么、不借什么

| MMMem 机制 | 处置 | 理由 |
|---|---|---|
| 经验蒸馏 `e=(τ任务, c结论, ℒ源链接, σ状态)`（§3.3） | **借** | 我们有 `reflect()` 手写版，但无结构化任务经验对象与留存状态机 |
| 再用门控留存：staging → ≥2 次被采用且引用源 → retained；32 任务无采用 → 过期（§3.3） | **借（核心）** | 比现有 `access_count` 晋升更准：晋升看“被用且有据”，不是“被返回过” |
| 经验独立槽位（不挤源证据预算，§3.3） | **借** | 对应我们 `_assemble` 的名额预留（`reserve_slots`），但需与 max_tokens 打包解耦 |
| Warm-up 预巩固（参数冻结，经验先进 staging 可检索，§3.2） | **部分借** | 核心侧只落 staged；问题生成/作答在宿主侧（核心不调模型）。LoCoMo 消融仅约 1 点，主要收益在问题稀少的单元（LooGLE −6.62），定位为冷启动覆盖，不承诺大增益 |
| 生成场景图/多模态视图（§3.1） | **不借** | 图像管线重、消融仅 −1.36；我们的 schema unit 已是“生成视图”层，保持源链接纪律即可 |
| LoRA 自训练（§3.2，消融 −11.61 最大） | **不借** | 与零依赖核心冲突；论文最大增益在此，不可移植，引入预期必须扣除 |
| Search-RSI 不可达负样本归因（§3.2） | **借（R1，见 §3.7）** | 评测失败分“证据不在库”与“排序未命中”两列，纯测量、不改排名 |
| Search-RSI 逐跳分歧定位（§4.1 Eq.4/§4.3 Eq.7） | **借（R2，见 §3.7）** | schema 链路逐跳命中率单独记，定位塌在哪一跳 |
| Search-RSI 同步支撑注入 stage-then-commit（§4.2） | **印证并借（R3，见 §3.7）** | 与本方案 staging 同构；借“只提交被保留候选的证据”约束防索引污染 |
| Search-RSI 前沿配额（§4.1） | **部分借（R4，见 §3.7）** | 只借方差打分式做巩固优先级，不引入任务合成与训练准入 |

## 2. 现状映射（已核代码，非印象）

| 能力 | 现有落点 | 与 MMMem 的差距 |
|---|---|---|
| 经验写入（验证后） | `record_task_result()` api.py:1340（仅 passed、有 evidence 才写 provisional 程序） | 无“未验证先 staged、再用后晋升”的中间态 |
| 反思写入 | `reflect()` api.py:3679（parents 继承污点/权威，evidence 可为空） | 无任务上下文强制、无留存状态；evidence 为空仍可写，与防洗白纪律有缝 |
| 晋升 | `promote()` api.py:1568 + `lifecycle.PROMOTION`（age/importance/access 阈值） | 晋升依据是“被返回次数”，不是“被采用且引用源” |
| 维护淘汰 | `maintain()` api.py:1368 + `decide_action` lifecycle.py:70（access/effect/unique/self 四事实） | effect_count 靠 `detail LIKE '%item%'` 子串匹配（lifecycle.py:89-101），误配风险；无任务序号钟、无法表达“32 任务无采用” |
| 采用信号 | `RecallLedger.attribute()` measure.py:81（used_ids ⊆ selected_ids 才计 touch）、`record_utility()` api.py:1239（consumed 校验 + mark_effect）、query 内 delivered touch api.py:2801 | 信号齐备但未与“经验晋升”相连；且 query() 对 delivered 无条件 touch 会虚增采用 |
| 消费账本 | `recall_events` schema.py:161（selected/used/scores/query_hash）；`consume` 日志 api.py:2834 | 有 query_hash 可做同题去重（MMMem 同题改写至多 2 次采用的近似） |
| 装配名额 | `_assemble(hits,k,reserve_slots)` api.py:3187；max_tokens 打包 api.py:2747-2758 | 无独立经验槽：经验与源证据共享同一预算 |
| 巩固继承 | `consolidate()` api.py:3573-3593（parents/tainted=max/authority=min 全继承） | 已达标，是经验写入的范式（§4） |
| 旁表模式 | `belief_state` schema.py:211（item_id 主键旁表） | 经验状态照此模式加旁表，不改 items 语义 |
| 事务 | `Store.transaction()` store.py:58（BEGIN IMMEDIATE 嵌套） | 经验写入+旁表须同一事务（见 §4） |

## 3. 目标设计

### 3.1 对象：经验 = 普通条目 + 旁表状态

经验本体仍走 `write()`（复用其信任闸门、去重、污点/权威继承、审计六件事），不新建写入通道：

- `kind="reflective"`（结论型）或 `kind="procedural"`（方法型，经 `write_procedure` 入口）二选一，由调用方声明；
- `structured["experience"] = {"task": τ, "evidence_ids": [...], "origin": "online"|"warmup"|"task_result"}`；
- 旁表 `experience_state`（新增，见 §5）只存留存状态机字段，不存正文。

写入硬门（flag 开启时）：`evidence_ids` 非空、全部存在且未归档、至少一条 `authority >= tool` 或显式 `allow_weak_evidence=True` 留痕；SELF/identity 条目禁止作经验、禁止被晋升（与 `decide_action` 的 self 豁免一致）。

### 3.2 状态机（σ）

```text
staged ──(distinct adoptions ≥ 2, sweep 时)──► retained ──(源全失效/被取代)──► expired(archived, 可恢复)
  │
  └──(任务窗口 ≥32 且 adoptions = 0)──► expired
```

- `staged`：可经经验槽召回（§3.4），**不进普通通道**（query 过滤，§3.4）；内容/来源不因状态变化而变（只翻 σ，正如论文“Promotion changes only σ”）。
- `retained`：与普通条目同权检索；晋升只改旁表 state + 一条 `lifecycle.promote` 审计（复用现有动作名）。
- `expired`：`archive()` + `maintenance_log` 收据（policy=`experience-retention`）；物理删除仍走现有 `purge` 双门，本方案不新增删除路径。

### 3.3 采用判据（adoption）——最关键，须精确

经验在一次召回中记 **1 次采用**，当且仅当同时满足（与论文“抵达读者且引用至少一条源记录”同构）：

1. 经验条目 ∈ 该次 recall 的 `selected_ids`（已交付，`consumed_ids` 可校验）；
2. 宿主归因中出现其至少一条 evidence_id：`attribute_recall(used_ids ∩ evidence ≠ ∅)`，**或** `record_utility(helpful=True)` 且 ids 通过 consumed 校验（api.py:1248）；
3. 该 (经验, `query_hash`) 未计过：同题重复/改写至多计 1 次（`experience_adoptions` 唯一键保证；此为文本哈希近似，语义改写不会被合并，见 §8）；
4. 源仍有效：evidence 条目未 archived、未被 `superseded`、不在 quarantine（tainted+safe 域不计）。

明确**不计**采用的情形：仅被返回（delivered touch，api.py:2804）、仅进经验槽未被引用、检索期 `track=False` 的评测查询、prefetch/skip 事件。宿主从不归因 ⇒ 经验永不晋升、窗口到期自动过期（fail-safe，宁可不晋升）。

### 3.4 检索集成

- 普通通道隔离：`experience_enabled=True` 时，`query()` 加载 rows 后剔除 `state='staged'` 条目（旁表 LEFT JOIN 按 item_id；`filters={"include_staged_experience": True}` 可显式恢复，供诊断）。
- 经验槽：装配后、max_tokens 打包之外，从 `staged ∪ retained` 经验中按 bigram 相关性（复用 `Store.encode_bigrams`/`content_bg`，零新增 embedding 调用，不动 p95 门口径）取 top-1，`id` 字典序决胜（确定性）；**占 k 内 1 位、不占 max_tokens 预算**（对应论文“独立槽位”）。预算外追加会让 recall@k 口径不可比，故占位在 k 内、预算外。
- safe 模式：staged 经验若 `tainted=1` 不进槽、进 quarantine（与现行信任门一致）。

### 3.5 任务序号钟

“32 个任务”以同 scope 内 `recall_events` 有效行数（`skipped=0`）为钟：写入时记 `created_task_seq`，sweep 时比较增量。停用事件开关（`recall_events` slot=False）时钟不存在 ⇒ sweep 直接 no-op 并留痕，绝不用墙钟冒充任务数。

### 3.6 Warm-up（宿主侧生成，核心只落 staged）

- 核心-job `experience_warmup`（`jobs_pump` 新 kind）：payload 为宿主预生成的经验列表 `{task, conclusion, evidence_ids, kind}`；核心逐条 `write_experience(origin="warmup")`，全部落 **staged**，绝不直晋 retained。
- 无宿主生成器时该 job 为 no-op 并回执 `{"skipped": true}`（fail-open，不报错整批）。
- 生成器协议放 `integrations/`（宿主侧，如现有 schema extractor 模式），核心不 import、不调模型。

### 3.7 Search-RSI 四启发（R1–R4，均纯测量/调度增量，不改排名与阈值）

**R1 不可达负样本归因（§3.2：`Ψ(x)⊆𝒦` 才可达；静态生长 Cons 0.98→0.85、不可达负样本占 41%）**

- 语义区分（防误判）：*unreachable*=证据在结构上不在库（未写入/被排除/已 purge），*miss*=在库但未进 top-k/slot。两者必须分列报告，禁止用一个 recall 数字合并叙事。
- 落点：`task_traces` 已有 schema.py:102（`retrieved_ids/outcome/failure_component`）。离线归因作业 `bench/classify_failures`（新，宿主/脚本侧）：对每个失败 case，用 gold evidence_ids 查库——缺失 ⇒ `unreachable`，在库未命中 ⇒ `ranking_miss`，命中但未归因 ⇒ `attribution_missing`；结果写 `mechanism_effects(name="bench.failure_class", ...)` 并输出三列计数。
- 纪律：纯测量，不进 `query()` 热路径、不改排序；归因作业失败 fail-open（记 exception，不阻断 bench）。

**R2 逐跳分歧定位（§4.1 Eq.4 `Q=V[mastery]+mean V[hop]`；§4.3 Eq.7 逐跳分歧准入）**

- 落点：bench 逐 case 记录 schema 链路四跳命中并集（remainder 已有分量，见 `profile_joint`／`SCHEMA_MEM_RESULTS` 延迟分解）：`extract_hit`（unit 存在）、`link_hit`（link 存在）、`expand_hit`（扩展命中 gold）、`final_hit`（top-k 命中）。每跳命中率与方差 `V[p]=p(1-p)` 一并输出。
- 用途：定位“哪一跳塌了”而非只看端点 recall；高方差跳优先进入 R4 优先级队列。
- 纪律：仅 bench 侧统计（`standard_bench` per-case detail 派生），不写回 ranking、不新增线上调用。

**R3 Stage-then-commit 印证与收紧（§4.2：候选在隔离副本判断、保留才 commit、其余回滚；注释“只提交被保留候选的支撑”）**

- 与本方案 §3.2 staging 同构（两篇独立论文收敛 ⇒ staging 已是可信原语）；借其强约束：**warm-up/候选经验的证据不得直接扩大普通索引**，只能在经验通道内使用；只有经验晋升 retained 后，其 evidence 才以既有 `derived_from` 正常参与普通检索。
- 落点：S4/S9 实现时在 `write_experience` 审计 detail 记 `{"staged_only": true}`；S7 隔离过滤即回滚语义的检索侧实现（未晋升经验的证据不进普通通道）。
- 明确不借：DS 式隔离索引副本与任务同步注入（无任务合成管线，且会破坏 dev/heldout 边界纪律）。

**R4 前沿配额（部分借；§4.1：`b_t(c)∝Q_t(c)`，`Q` 由 mastery 方差与逐跳方差相加；掌握在 [τℓ,τu] 且未下降的单元优先）**

- 只借打分式：对 R2 的四跳各算 `V[p]`，巩固/修复预算优先投给高方差跳（有时成有时不成）而非已饱和/全错区；`dream()`（api.py:1589）与边界队列（queue.py 待打标）的处理序可引用该优先级，默认关。
- 明确不借：任务合成、RL 准入、探针分流、外部教师（External Teacher 与自示范差仅 0.1 点的结论说明改进者在回路内即可，不需外部模型——与我们零依赖核心一致）。

## 4. 分片（顺序即依赖顺序）

- **S0 固化**：本文件 + 在 `docs/SCHEMA_MEM_RESULTS.md` 追加指针（不改既有结论与门槛）。
- **S1 测试先行（RED）**：按 §7 清单先写失败测试，锁住判据语义。
- **S2 Schema**：`schema.py` DDL 增两表 + 索引（纯增量）；`store._ensure_columns` 补老库升级；不触碰任何现有列语义。
- **S3 Store**：旁表 CRUD + `credit_adoption()`（事务内：查唯一键 → 插 adoption → adoptions+1 → 更新 last_adopted_task_seq）；`staged_items(scope, limit)`。
- **S4 API 写入**：`write_experience(task, conclusion, evidence_ids, source, *, kind, scope, origin)`——在 `store.transaction()` 内先校验 evidence、再 `write()`、再写旁表；任一失败整批回滚（无孤儿条目/旁表行）。
- **S5 采用信用**：在 `attribute_recall()` / `record_utility()` 成功路径后回调 `credit_adoptions_for_recall(recall_id)`（新内部方法；异常吞掉记 `record_effect("experience.credit", exception)`，fail-open 不影响归因主流程）。
- **S6 留存 sweep**：`experience_sweep(scope, *, dry_run=True)`——晋升（distinct ≥2）、过期（窗口 ≥32 且 0 采用）、容量（每 scope staged 上限默认 32，溢出先过期最老零采用者，确定性序）；接 `maintain()` 之后或由 `jobs_pump` 的 `experience_sweep` job 周期触发；每条决策写 `maintenance_log`。
- **S7 检索隔离**：`query()` 按 §3.4 剔除 staged（仅 flag 开时；关时与现行行为逐字节一致，回归测试锁死）。
- **S8 经验槽**：`_assemble` 之后插入 top-1 槽位逻辑（新参数 `experience_slot: bool | None`，None → slot `experience_slot_enabled` 默认 False）；槽位命中记入 `consume` 日志 detail（`experience_slot_id`），便于事后审计“是否被采用”是否属实。
- **S9 Warm-up job**：`jobs_pump` 增 `experience_warmup` 分支（payload 形态见 §3.6）；`integrations/experience_tasks.py` 只定义协议与一个确定性 fake 生成器（供测试），不内置 LLM 客户端。
- **S10 宿主接线审计**：核 `integrations/hermes_memory_provider` 是否调用 `attribute_recall/record_utility`；未接 ⇒ 在方案验收中明确标注“晋升路径在生产仅靠显式归因，默认不晋升”，不虚报已闭环。
- **S11 效果账本**：`record_effect("experience.promote"/"experience.expire", ...)` + `experience_stats()`（staged/retained/expired 计数、槽位命中、采用分布），供后续 A/B。
- **S12 文档**：`docs/SCHEMA_MEM_RESULTS.md` 追记实现与开关；README 补 slot 说明。
- **R1 失败归因作业**（独立于经验主线，可先交付）：`bench/classify_failures.py` 按 §3.7-R1 输出 `unreachable / ranking_miss / attribution_missing` 三列计数并写 `mechanism_effects`；纯离线、fail-open。
- **R2 逐跳统计**（依赖 R1 的 per-case 明细）：`standard_bench` detail 派生四跳命中与 `V[p]`，写入 bench report 附表；不进 ranking。
- **R3 收紧**（随 S4/S9 落地）：审计留痕 `staged_only=true`，未晋升经验证据不进普通通道（S7 过滤即实现）。
- **R4 配额优先级**（依赖 R2）：`dream()`/边界队列处理序引用 `V[p]` 打分，slot `frontier_priority_enabled` 默认关；关时现行序不变。

每片单独可回滚：关 flag 即回到现行行为（S7/S8 关时零差异）；旁表为新增表，关 flag 后闲置无害。

## 5. 数据模型（新增，纯增量）

```sql
CREATE TABLE IF NOT EXISTS experience_state (
  item_id            TEXT PRIMARY KEY,          -- -> items.id（旁表模式，同 belief_state）
  task_text          TEXT NOT NULL DEFAULT '',  -- τ（任务原文，截断 500）
  scope              TEXT NOT NULL DEFAULT 'default',
  state              TEXT NOT NULL DEFAULT 'staged',  -- staged|retained|expired
  adoptions          INTEGER NOT NULL DEFAULT 0,      -- distinct query_hash 计数
  created_task_seq   INTEGER NOT NULL DEFAULT 0,      -- 同 scope 有效 recall 行数（写入时）
  last_adopted_seq   INTEGER,
  origin             TEXT NOT NULL DEFAULT 'online',  -- online|warmup|task_result
  created_at         REAL NOT NULL,
  updated_at         REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_exp_state_scope ON experience_state(scope, state, created_at);

CREATE TABLE IF NOT EXISTS experience_adoptions (
  item_id    TEXT NOT NULL,
  query_hash TEXT NOT NULL,                 -- recall_events.query_hash
  recall_id  TEXT NOT NULL,
  ts         REAL NOT NULL,
  PRIMARY KEY (item_id, query_hash)          -- 同题去重唯一键
);
CREATE INDEX IF NOT EXISTS ix_exp_adopt_recall ON experience_adoptions(recall_id);
```

槽位配置（`_slot`，全默认关）：`experience_enabled=False`、`experience_slot_enabled=False`、`experience_staging_cap=32`、`experience_promote_min=2`、`experience_expire_tasks=32`。

## 6. 与既有机制的边界（不重复造轮）

- 与 `promote()`/`PROMOTION`：经验条目豁免 age/importance/access 晋升（旁表 state 优先），避免两套晋升打架；普通条目行为不变。
- 与 `maintain()/decide_action`：过期经验走 archive+收据，与 DELETE 四事实门正交；经验条目在 maintenance_plan 中标记 `experience=staged` 并跳过 DELETE 判定（只许经 sweep 过期），防误杀。
- 与 `consolidate()/reflect()`：不改其继承逻辑；`reflect()` 未来可将产物登记为经验（传 `task=` 时），属 opt-in 增量，不在本期强改。
- 与 schema 通道：经验槽用 bigram 排名、不新增 embedding 调用；schema flags 与本方案正交，门禁对比必须在 `experience_enabled=False` 下复跑基线。

## 7. 测试清单（S1，先 RED）

1. 原子性：evidence 不存在时 `write_experience` 抛 `InvalidPayload` 且库中零新增条目、零旁表行；正常写入条目+旁表同事务落盘。
2. 来源门：空 evidence / 全 archived evidence / identity evidence 一律拒写；`allow_weak_evidence` 留痕入审计。
3. 继承：tainted evidence ⇒ 经验 `tainted=1`，`safe=True` 时不进槽、进 quarantine；多源时 authority 取最低（与 `write()` 一致）。
4. 隔离：flag 开时 staged 不出现在普通 `query()`；`include_staged_experience=True` 可见；flag 关时结果与改前逐条一致（回归）。
5. 采用判据：`attribute_recall` 含 evidence ⇒ 恰 +1；同 query_hash 二次归因不重复计；归因 ids 不含 evidence ⇒ 0；未归因 ⇒ 0；`track=False` 查询不产生采用。
6. 晋升：2 个不同 query_hash 采用后 sweep ⇒ retained 且条目内容哈希不变、仅 state 变 + 审计留痕；1 次采用不晋升。
7. 过期：32 个有效任务后 0 采用 ⇒ expired（archived + maintenance_log）；31 个不误杀；过期不影响其 evidence 源条目。
8. 容量：staging 满 32 后再写，sweep 先过期最老零采用者（确定性序：created_at, id），新写不被拒、源记录不丢。
9. 槽位：top-1 确定性（相关性次之、id 决胜）；占 k 内、不占 max_tokens；关时零差异；槽位命中出现在 consume 日志。
10. Warm-up：`experience_warmup` job 在无生成器时 no-op 回执；有 payload 时全落 staged 且 adoptions=0（绝不直 retained）。
11. 老库升级：旧 DB 打开自动建表，旧查询结果不变；flag 全关时全量测试集通过（416 passed 基线不降）。
12. SELF 保护：identity 条目永不被 sweep 晋升/过期/归档写入经验路径。
13. R1 归因：gold evidence 缺失 ⇒ `unreachable`、在库未命中 ⇒ `ranking_miss`、命中未归因 ⇒ `attribution_missing` 三者互斥可复现；归因作业异常 fail-open 且结果写入 `mechanism_effects` 可查。
14. R2 逐跳：四跳命中与 `V[p]` 可从同一 per-case detail 复算、与端点 recall 自洽（final_hit ⊆ expand_hit ⊆ … 集合关系成立）；报告附表数字与原始 detail 一致。
15. R3 隔离：warm-up 经验未晋升前，其 evidence 不出现在普通通道结果中（S7 过滤）；晋升后可正常检索；审计 detail 含 `staged_only=true`。
16. R4 优先级：`frontier_priority_enabled=False` 时处理序与现行一致；开时高 `V[p]` 跳优先且确定性序可复现。

## 8. 风险与开放问题（须在实现前拍板）

1. **生产归因是否真实发生**：若 Hermes provider 不调 `attribute_recall/record_utility`，采用恒为 0、经验全过期——机制安全但无效。S10 必须先审计再谈接线优先级。
2. **同题去重的粒度**：query_hash 为文本精确哈希，语义改写会被当作新题（与论文 ≤2 次上限近似但不严格）；若需语义去重，须另立项（不得用 embedding 相似度偷偷改判据）。
3. **任务钟的 scope 粒度**：默认按 scope 计 recall 数；跨 scope 经验共用任务钟会失真——写入时冻结 scope、后续只跟本 scope 的钟走（与 §3.5 一致，须在 S6 测试覆盖）。
4. **槽位与基线可比性**：经验槽改动 recall@k 分子，任何带 flag 的评测数字不可与现行门禁混读；报告必须标 flag 状态。
5. **与 P0-3 `slot_current` 的关系**：两者独立（版本链 vs 经验留存），不得捆绑发版；先经验旁表（纯增量），slot_current 另行排期。
6. **R1/R2 的证据集合定义**：unreachable 的判定依赖 gold evidence_ids 全集；bench 未标注 evidence 的 case 一律标 `attribution_missing` 而非推断，不得把“无标注”算作“不可达”（否则会重蹈论文所批的误罚）。

## 9. 验收门

- §7 全部通过 + 全量测试不低于基线（416 passed, 3 skipped）；
- flag 全关时 conv-26 persisted 快速复测与现行数字一致（零行为变更证明）；
- flag 开启的 A/B（synthetic：staged-only vs retained）另册报告，**不改动**预注册门槛（p95 ≤2×、median ≤1.8、CI 下界 >0），schema 默认切换仍由 §SCHEMA_MEM_RESULTS 的延迟门决定，与本方案无关。

## 10. 不做清单（明确排除）

- 图像/页面生成视图、LoRA/任何参数训练、核心内 LLM 调用（生成器仅宿主侧）、RL/GRPO/任务合成/探针准入（Search-RSI 训练侧整套不借）；
- 用墙钟时间冒充任务钟；用 access_count 代替采用判据；
- 因经验过期而物理删除源记录；改动既有门禁阈值或 schema flags 默认值。
