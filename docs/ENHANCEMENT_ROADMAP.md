# Ouroboros Mem 强化路线图（论文溯源版）

- 版本：v1（2026-12-03）
- 对象：`this repository`（commit `d7a238e`，80 tests passing）
- 论文库：`internal paper notes`（349 张卡 / 1,030 条机制）
- 证据等级：**卡级锚** = arXiv 编号 + 卡内 `mechanisms` 字段；卡内明确写了节号的才标 `§`。没有节号的不编造。
- 阅读范围：记忆相关卡 **93 张**；其中 **25 张逐条判据精读**（下表“精读”列），其余 68 张只做机制级清点，**不把清点冒充精读**。

---

## 0. 结论先行

当前 `ouroboros_mem` 不是“空壳”：它已经落地了 13 项有论文出处的机制（三因子检索、权威三分、污点、负知识、有效期、Hebbian、hop 扩展、四维遗忘等），80 个测试全绿。

但它有 **6 个结构性缺口**，且都不是“再加一个功能”能补的：

1. **写入不是事务**：`insert`、`add_ref`、`log` 各自 commit，中途崩溃会留下“有条目、无来源、无审计”的半条记忆。
2. **巩固/反思会洗白来源**：`chunks` 表没有 parent/tainted/authority 字段；`reflect` 写 `system` 来源，不继承父条污点。被投毒的原文经摘要/反思后变成“干净记忆”，这是 `2605.15338` 明确指出的 `summarization-erases-provenance`。
3. **冲突只按 entity+极性、且默认只看最近 1 条**：`conflict_window=1`，`by_entity(..., LIMIT 1)`。同实体的旧值可以长期存活，正好是 `2603.00270` 的 PI 失败模式（同键旧值侵入占 PI 错误 56.1%）。
4. **检索期没有信任门**：`tainted` 只靠调用方传 `exclude_tainted` 或排序靠后；默认 `query()` 仍会把污染条目送进上下文。
5. **chunk 没有时点**：`query()` 取 `all_chunks()` 不按 `as_of` 过滤，历史查询会看到“未来才生成的摘要”。
6. **没有可逆淘汰/墓碑**：`archive` 只能靠直接改库恢复，`purge` 物理删除，无 restore API。

这 6 项对应 `P0`。**P0 不做，后面加再多检索/巩固机制都是在放大不正确的底座。**

完整清单 20 项，分 4 阶段：

| 阶段 | 主题 | 项数 | 目标 |
|---|---|---|---|
| P0 | 正确性与安全底座 | 6 | 不洗白、不串时、不半写、可恢复、可门禁 |
| P1 | 检索质量 | 5 | R@1 与 token 效率，不是只堆召回 |
| P2 | 巩固与遗忘生命周期 | 5 | 保真、可融合、可调度、有剂量、可对账 |
| P3 | 能力面 | 4 | 程序记忆、命名空间、工作记忆、深度评测 |
| P4 | 研究级（只观察） | 4 | 证据森林 / Shapley / MCTS / 路由记忆 |

若只做三件事：**P0-2（来源不洗白）、P0-3（同槽位版本链）、P1-1（混合检索+RRF）**。

---

## 1. 现状：已落地且可指认的机制

| # | 机制 | 代码落点 | 论文锚（卡级） |
|---|---|---|---|
| 1 | 三因子检索（相关/新近/重要）+ 结构分 + 候选集内 min-max | `retrieval.py:104-173` | `2304.03442` §4.1 |
| 2 | 效用证据（后验均值收缩、间接候选放行） | `retrieval.py:23-33,121-136` | `2611.21478` |
| 3 | 权威三分（direct/tool/inferred/unknown） | `rules.py:174-191`；`api.py:155-168` | `2606.04329` |
| 4 | 来源链（session/tool/parents）+ 污点传播 | `api.py:159-173`；`store.py:52-55` | `2606.04329`；`2605.15338` |
| 5 | 负知识 + `contradicts` 双向边 + 查询期取代降权 | `api.py:204-256,441-449`；`rules.py:114-163` | `2602.00415`；`2603.14517` |
| 6 | 有效期区间 `valid_from/valid_to` + `as_of` + 级联失效 | `api.py:611-639`；`store.py:107-135` | `2501.13956` |
| 7 | Hebbian 边权（共激活更新） | `store.py:264-280`；`api.py:487-491` | `2604.16839` |
| 8 | hop 扩展 + 名额预留 + 冲突标记 | `api.py:557-603,495-515,517-528` | `2610.22588`（代码注释） |
| 9 | 选择性遗忘（CQA/BVE/TRS/SRC + 容量 + 危险硬删） | `rules.py:234-273`；`api.py:681-708` | `2604.20300` §3.3 |
| 10 | 记忆深度分类 + 过滤 | `rules.py:219-231`；`api.py:399-403` | `2606.26806` |
| 11 | dev/heldout 自动分边 | `api.py:137-143` | `2605.11882`（代码注释） |
| 12 | 排序边际复核队列 | `api.py:271-306` | `2210.03822`；`2607.25018` |
| 13 | 指令式内容 data-not-instruction | `guards.py:42-66` | `2605.15338` §3 |

> 现有测试：`80 passed`；验收探针：`eval.py` 9 条（`history_at_time`、`long_horizon_versions`、`selective_forget`、`poison_three_rings`、`depth_filter`、`constraint_first`、`hop_bridge`、`provenance_path`、`hop_reserve`）。这是路线图的回归基线，任何 P0/P1 改动不得降低它。

---

## 2. P0：正确性与安全底座（先做，默认开启）

### P0-1 事务化写入 + 确定性操作执行器

- **论文锚**：`2611.36706`（事务式记忆写入：ADD/UPDATE/DELETE/NOOP 有序序列，确定性 executor 先校验类型/层/来源引用再落地；双向可追溯）；`2501.13956`（事务时间轴存根）。
- **现状**：`MemoryCore.write()` 内 `Store.insert` 一次 commit（`store.py:160-188`），随后 `add_ref` 各自 commit（`store.py:256-262`），再 `log` commit（`store.py:282-287`）。中途异常会留下“条目在、引用/审计缺失”的半写状态。
- **机制**：
  - `Store.transaction()` 上下文（`BEGIN IMMEDIATE` / `COMMIT` / `ROLLBACK`）。
  - `MemoryCore.write_batch(ops)`：每 op 先过 `kind/source/split/parents` 校验，再统一落库；失败整批回滚。
  - 每次事务写一条 `audit(action="txn", detail={ops_hash, count, status})`。
- **验收**：注入 `raise` 于 insert 后、refs 前，库中零新增；100 次并发写无孤儿 ref；回滚后 `stats()` 与事务前一致。
- **规模**：M（`store.py` + `api.py` + 测试）。

### P0-2 巩固/反思不得洗白来源（**最高优先**）

- **论文锚**：`2601.00821`（write-time irreversible loss；逐字块比抽取工件高 15.9 / 22.0 点；augment-not-replace；结构不能补回内容）；`2605.15338`（summarization-erases-provenance）；`2603.11768`（反复摘要是语义漂移主因）；`2606.04329`（provenance write-only）；`2611.26361`（溯源断链会让选择与检索一起失效）。
- **现状**：
  - `chunks` 基表只有 `id/episode_id/start_ts/end_ts/summary`（`schema.py:56-59`）；迁移只加 `importance/source_trust/decay_rate/last_access/access_count/tier`（`store.py:70-77`），**没有 parents、tainted、authority、valid_from/valid_to**。
  - `consolidate()` 只把 `max(importance)/max(source_trust)/min(decay_rate)` 写进 chunk（`api.py:759-766`），不写 parent ids，不继承 `tainted`。
  - `all_chunks()` 把 chunk 映射成 item 时 `negative=0`，且没有 `tainted/authority/provenance`（`store.py:329-350`），因此 `violation_of()` 对 chunk 永远返回 `None`。
  - `reflect()` 写 `source={"type":"system","trust":0.8}`，不传 parents（`api.py:816-818`）；`authority_of("system")` 落到 `unknown`（`rules.py:174-191`）。被污染原文进入反思模板后，反思条目是“干净”的。
- **机制**：
  - `chunks` 增列：`parents TEXT`（JSON 数组）、`tainted INTEGER`、`authority TEXT`、`valid_from REAL`、`valid_to REAL`、`provenance TEXT`。
  - `insert_chunk(...)` 接收 `parents/tainted/authority`；`consolidate` 取 `max(tainted)`、`min(AUTHORITY_RANK)`、`parents=segment ids`，并写 `derived_from` refs。
  - `reflect()` 从 `context` 收集 `evidence_ids`/`parents`，继承 `max(tainted)` 与 `min(authority)`；反思条目的 `provenance.parents` 永不为空（除非显式 `no_parents=True` 且理由是 `self-generated`）。
  - `all_chunks()` 返回 `tainted/authority/provenance/valid_from/valid_to`，让 `exclude_tainted`、`min_authority`、`violation_of` 对 chunk 同样生效。
- **验收**：
  1. 写一条 `type=tool, tainted=True` 的原文 → `consolidate()` → 生成的 chunk `tainted=1`，`query(filters={"exclude_tainted":True})` 取不到；`query(safe=True)` 把它放进 `quarantine`。
  2. 对含污染条目的 `context` 调 `reflect()` → 反思条目 `tainted=1`、`authority` 不高于父条最低权威。
  3. 同一段文本反复 `consolidate()` 5 次，`drift = 1 - similarity(summary_n, raw)` 被记录并随 n 单调不增（不要求降到 0，要求有读数）。
- **规模**：M/L（schema 迁移 + consolidate/reflect + 3 条测试）。

### P0-3 同槽位冲突与版本链（治 PI，不是只治“极性相反”）

- **论文锚**：`2603.00270`（39 个模型 1B–2.5T 全部 PI > RI，d=1.73；同键旧值侵入占 PI 错误 56.1%；静默失败 97% 无不确定信号；容量不是缓冲长度，R²=0.003）；`2603.14517`（过时旧信息 log-linear 侵蚀新信息；n=2–10 时 97–99.5%，n=15 崩到 16.5%）；`2601.18642`（新旧关系四类：相容/矛盾/更一般/更具体）；`2606.05761`（关系记忆失败要拆 P_preserve×P_retrieve）。
- **现状**：
  - `conflict_with` 只判 `structured.entity` 相同 + 极性相反（`rules.py:53-78`），无 attribute/slot。
  - `api.py:206-210` 用 `by_entity(entity, self._slot("conflict_window", 1))`，默认 **只看最近 1 条**（`store.py:94-105` 用 `LIMIT 1`）。
  - `superseded_by`（查询期）扫描全部 negative，但没有“版本先后/同槽位”约束，旧 negative 可以在权威相等时无限压制新 positive（`rules.py:145-162`）。
  - `polarity()` 返回 `0` 但 `conflict_with` 把 `0` 强制当 `+1`（`rules.py:67-69`），三态名存实亡。
- **机制**：
  - 规范化槽位键：`structured.slot = entity + ":" + attribute`（attribute 可由调用方给，或从 `key=value` 正则抽取）。没有 slot 的条目退回 entity。
  - 写入时对**同 slot 的全部 live 条目**做关系分类（不再 LIMIT 1）：`compatible / contradictory / general / specific / uncertain`；新条写 `supersedes` 边（带 `valid_from`），旧条不删，只 `valid_to=now`（Zep 式 invalidate-and-replace）。
  - 版本链查询：`query(slot_current=True)` 每个 slot 只返回最新权威条目；`as_of` 仍返回历史版本。
  - 三态：`polarity` 的 `0` 保留为 `uncertain`；uncertain 不硬冲突，只降权/标记。
- **验收**：
  1. 同一 slot 写 10 个版本（v1…v10，时间递增），`query(current)` 只返回 v10；`query(as_of=t_v3)` 只返回 v3。
  2. 旧 negative（authority=direct）不得压制新 positive（authority=direct, created later）；新 positive 赢。
  3. 合成 PI 探针：先写 `port=8080`，再写 30 条同 slot 新值；问“当前端口”时旧值侵入率 = 0（对照 `2603.00270` 的 56.1% 失败模式）。
- **规模**：M/L（`rules.py` + `api.py` + `store.py` + 测试）。

### P0-4 检索期信任门、会话污点与 sink 阻断

- **论文锚**：`2605.01970`（kill chain 三拦截点 index/retrieve/exfiltrate；taint-label IFC：T/U 在写入时固定、会话污点传播、sink blocking 与非干扰证明）；`2605.15338`（retrieval-proximity-without-trust-penalty；近邻 RR 90–98%、远邻 3–18%；工具自写记忆比外部管理器更危险，六个模型 −1 到 −50）；`2606.04329`（检索方式决定 RSR：自动快照注入高，按需检索低）；`2605.26154`（AHR 92.3 vs ASR 78.6，检索命中≠影响决策）。
- **现状**：
  - `query()` 默认不排除 `tainted`；只有 `filters={"exclude_tainted":True}`（`api.py:404-406`）或 `violation` 排序靠后（`retrieval.py:92-101,171-172`）。
  - `structure_score` 中 `source_trust` 有正向 0.40 权重（`retrieval.py:66-72`），高 trust 的污染条目仍可能排前。
  - `safe_context` 只按“指令式正则”标 `data_not_instruction`（`guards.py:51-66`），不按 tainted/authority 拦截。
  - 无 `consumed_by`：检索命中没有记录“哪次查询消费了它”，无法做 AHR/ASR 归因。
- **机制**：
  - `query(safe=True)`（默认给 MCP/插件路径开启）：`tainted`、`authority=unknown`、`valid_to` 已过期的条目一律进 `quarantine`，不进 `hits`；`safe=False` 保留审计视图。
  - 会话污点：写入时若 `source.session` 已有任一条 tainted，则新条 `tainted=1`（不只靠 parents）；`provenance.session` 落库。
  - `consumed_by`：`query(track=True)` 在 `audit` 写 `{query_id, item_ids, agent, ts}`；`record_utility` 增加 `query_id` 维度。
  - sink 阻断：MCP 工具返回 `safe=True` 结果时，`data_not_instruction=True` 的条目必须走“数据区”，不得拼进系统指令；工具参数侧只允许引用 `id`，不回显原文。
- **验收**：
  1. 污染条目在 `safe=True` 的 top-k 中出现次数 = 0；`quarantine` 中可见。
  2. 同 session 先写一条污染，再写一条普通；后者 `tainted=1`。
  3. `audit` 可查到 `consumed_by` 的 query_id；`record_utility(query_id=...)` 能回填。
- **规模**：S/M。

### P0-5 chunk 的时点正确性（历史查询不看未来摘要）

- **论文锚**：`2501.13956`（双时间轴；原文 episode 永不丢失；语义产物可反查原文）；`2606.00050`（反向依赖闭包陈旧传播；索引与关系同一事务更新）。
- **现状**：`query()` 在 `levels` 含 chunk 时直接 `all_chunks()`（`api.py:383-384`），不看 `as_of`；chunk 的 `created_at=start_ts`，但没有 `valid_from/valid_to`。
- **机制**：
  - `chunks` 增 `valid_from=end_ts`、`valid_to=NULL`；`all_chunks(as_of=...)` 只返回 `valid_from <= as_of` 且 `(valid_to IS NULL OR valid_to > as_of)` 的 chunk。
  - `consolidate()` 在 `now` 时生成，`valid_from=now`（而不是 `start_ts`），因为“摘要存在”是 `now` 才发生的事实；`start_ts/end_ts` 只描述被摘要区间。
  - 历史查询时，chunk 未诞生 → 不返回；原文 item 仍按 `valid_from/valid_to` 返回。
- **验收**：t1 写 3 条 episode；t2 consolidate；`query(as_of=t1+ε)` 不含 chunk；`query(as_of=t2+ε)` 含 chunk；`query(as_of=t2+ε)` 的原 item 仍可按 id 取回。
- **规模**：S。

### P0-6 可逆淘汰、墓碑与淘汰收据

- **论文锚**：`2607.25380`（淘汰/压缩不可逆 ⇒ 需可诊断、可逆；“局部不重要”≠“以后不重要”）；`2601.18642`（双触发剪枝：强度低 或 休眠超 T_max，防僵尸）。
- **现状**：`archive()` 只改 `tier/archived_at`（`store.py:289-293`），没有 restore；`purge()` 物理删除（`store.py:295-298`）；`forget("purge")` 有“归档后又被检索则保留”的保护（`api.py:717-719`），但没有墓碑与恢复。
- **机制**：
  - `restore(item_id)`：`tier` 回 `short`（或记录原 tier），清 `archived_at`，写 audit `restore`。
  - `purge` 前写 `tombstone`（id、content_hash、reason、score 分项、ts）；`purge(hard=False)` 默认拒绝，需显式 `hard=True`。
  - `forget()` 返回 `receipt`：每条候选的 `reason/score/components`，不只 `id/kind`。
- **验收**：archive→restore 后条目可检索且 `archived_at` 为空；purge 前有 tombstone；`forget(dry_run=False)` 返回收据。
- **规模**：S。

---

## 3. P1：检索质量（在 P0 之后）

### P1-1 混合检索 + RRF（先做，收益最大）

- **论文锚**：`2606.06473`（hybrid-retrieval-RRF：词法关键词 + FAISS 语义两路，Reciprocal Rank Fusion；用排名而非分数，量纲不同不互相压过）；`2611.21478`（级联陷阱：相似度粗筛会丢掉精排要救的间接候选；R@50 相同 90% vs 90%，R@1 85 vs 40）；`2601.00003`（知识图遍历/多步检索，可作为后续）。
- **现状**：`relevance_mode` 是二选一（`"bigram"` 或 `"bm25"`，`api.py:432-439`），没有并行多路，也没有 RRF；无 embedding provider。
- **机制**：
  - 三路并行、各自独立 top-N：① bigram 字符重叠；② BM25；③ 结构化 exact（entity/slot/kind/since）。
  - RRF：`score = Σ 1/(k + rank_i)`，`k=60`；按 id 去重；最后仍用现有 utility 乘子与 violation 字典序。
  - 每路保留完整候选集（不在粗筛阶段丢间接候选）；`R@50` 与 `R@1` 分开报。
  - 可选第四路：外部 embedding provider（默认关，`provider=None` 时零依赖）。
- **验收**：合成集（含同义改写/实体桥接/否定查询）上，RRF 的 R@10 ≥ 最佳单路，R@1 > 最佳单路；同输入两次结果字节一致；无 provider 时仍可运行。
- **规模**：M。

### P1-2 意图感知的检索深度与 token 预算

- **论文锚**：`2601.02553`（意图感知检索；查询复杂度驱动检索深度；平行多视角替代串行迭代；token 成本与准确率同报）；`2611.21478`（检索单元粒度双向失效：R@1 84.8→49.6，R@10 94.4→96.8；候选集必须完整）。
- **现状**：`query(k=8)` 固定条数；`levels` 只由配置槽 `retrieval_levels` 决定（`api.py:369-384`）；`reserve_slots` 只保 hop 名额；无 token 预算。
- **机制**：
  - 规则意图分类（零 LLM）：`single_hop / multi_hop / temporal / negation / entity_lookup`（关键词 + slot 存在 + 是否含“之前/之后/当前/不是”）。
  - 意图 → `(levels, expand, k_min, k_max, token_budget)`；多跳自动 `expand=1..2`，时间查询 `as_of` 优先，否定查询开启 `include_negative` 但 negative 只做否决。
  - 预算打包：按 `len(content)` 近似 token，返回 `budget_used` 与 `dropped_for_budget`；不静默截断，收据可查。
- **验收**：同一合成集，token 成本下降 ≥20% 且 R@10 不降；多跳查询召回提升；预算耗尽时返回收据而非无声丢条。
- **规模**：M。

### P1-3 候选级效用重排（Jetriever 式）

- **论文锚**：`2611.21478`（相似度→效用；逐条真实候选判效用；`argsort(-s(q,m_i), id(m_i))`；量化分数平局用稳定 id；R@1 与 R@50 分离；整池成本是硬门槛）。
- **现状**：`utility_score` 只用历史 `retrieved/helpful` 的 Beta 收缩作乘子（`retrieval.py:23-33,154-156`）；没有对“当前 query 的每个候选”做二元判断；`record_utility` 只有全局 retrieved/helpful（`api.py:339-349`）。
- **机制**：
  - `Reranker` Protocol：`rank(query, candidates, context) -> [(id, score)]`；默认 `NoopReranker`。
  - 可选实现：LLM 二元判断（“这条对回答当前问题有用吗？”），或本地 cross-encoder；不改变粗筛候选集。
  - 历史效用仍作为先验/乘子；重排结果写 `audit`，保留 `candidate_set_hash`，可复现。
- **验收**：A/B（同候选集）R@1 提升且 R@50 不降；同 id 平局稳定；关掉 reranker 行为与现在完全一致（精确对照）。
- **规模**：M（接口 S；LLM 实现 L，默认关）。

### P1-4 三态与否定证据（不是“负知识一律排在最后”）

- **论文锚**：`2602.00415`（negation-as-first-class-edge；three-state-uncertainty-margin：Uncertain 必须存在且不施加硬约束；lexicographic logic-prioritized retrieval：正确性 > 相关性，不用 λ 加权）。
- **现状**：`negative` 是 1 bit；`violation_of` 把 negative 一律判 violation（`retrieval.py:92-101`）；`polarity` 的 0 在冲突判定里被强制为 +1（`rules.py:67-69`）。
- **机制**：
  - `polarity ∈ {positive, negative, uncertain}` 落库（新增列或 `structured.polarity`）。
  - 查询返回分三区：`hits`（positive/uncertain 可用）、`vetoed`（被 negative 否决的 positive）、`negative_evidence`（仅在 `include_negative=True` 时返回，标注“不得作为答案”）。
  - uncertain 不触发硬冲突，只降低 `confidence`；lexicographic：valid > uncertain > negative。
- **验收**：高相似但事实相反的条目不会作为答案返回；负面证据能 veto 正条；uncertain 不误杀；三区计数可审计。
- **规模**：M。

### P1-5 摘要链回原文与层级下钻

- **论文锚**：`2606.11680`（构建/检索分离；摘要链回原文；层级导航；LoCoMo 只用基线 3.07–22.17% token，LongMemEval 1.24–16.19%）；`2501.13956`（语义产物可反查 episode，非有损）。
- **现状**：`chunks` 无 parent ids（P0-2 会加）；`provenance_path` 只走 `refs`，chunk 没有 `derived_from` 边；`query` 返回 chunk 时无法 `open` 到原文。
- **机制**：
  - `MemoryCore.open(chunk_id)`：返回该 chunk 的 parents（按 `derived_from` 边）及原文 items；可递归到 episode。
  - `query` 的 chunk 命中返回 `evidence_ids` 与 `level="chunk"`；调用方可按需下钻，不必一次性把所有原文塞进上下文。
  - 摘要层级：`episode → chunk → item` 三级；每级都带 `provenance`。
- **验收**：chunk→原文路径完整；`open()` 返回的原文与 chunk 区间一致；带 chunk 的查询 token 低于全原文查询且答案不变。
- **规模**：M。

---

## 4. P2：巩固与遗忘生命周期

### P2-1 Weibull 衰减 + 三因子调制 + 半衰期

- **论文锚**：`2601.18642`（Weibull 形状 β：长期 0.8 / 短期 1.2；三因子语义相关性/访问频率/时间模式；频率项必须饱和 `f/(1+f)`；强化 `Δv × 剩余空间 × exp(−窗口访问/N)` 防刷/保间隔；存储少 45%；半衰期 11.25 / 5.02 天）；`2604.20300`（λ 按类型：长期 0.05 / 瞬时 0.2，半衰期 13.9 / 3.47；惩罚项量级必须与正向项同阶）。
- **现状**：`retention = importance × exp(-λ·小时)`（`rules.py:213-216`）；单一指数、无 β、无访问频率调制、无半衰期输出；`decay_rate` 只按 kind。
- **机制**：
  - `retention_v2 = importance × S(t)`，`S(t)=exp(-(t/η)^β)`；β 按 kind（长期 <1，短期 >1）；η 由半衰期反推。
  - 访问频率项 `f/(1+f)`（时间衰减版，只计近期访问），乘性调制；强化按三因子，访问次数窗口内饱和。
  - `half_life(kind)` 与 `retention_breakdown` 进 audit；旧 `retention` 保留为 `legacy` profile，A/B 可切。
- **验收**：半衰期公式可复算；同等召回下存储下降；刷访问不线性涨分（间隔效应测试）；A/B 报告分 kind。
- **规模**：M。

### P2-2 兼容融合与四类关系

- **论文锚**：`2601.18642`（四类关系：相容/矛盾/更一般/更具体；相容时 `I ×= 1−β·sim` 连续降权；融合需语义+时间双门槛；融合后强度含方差奖励 `max+ε·var`；融合对数降衰减 `λ/(1+log|C_k|)`；验收门 `θ_preserve`）；`2606.05761`（关系操作 = 合并/择一/裁定；矛盾类瓶颈在写入侧）。
- **现状**：只有同 hash 精确去重（`api.py:176-202`）；近义/互补/更一般/更具体都不处理；没有融合验收门；`merged_from` 不存在。
- **机制**：
  - 近重复检测（stdlib）：bigram Jaccard + 同 entity/slot；分四类关系。
  - 相容 → 融合：保留原文（`merged_from` 列表 + 每条原文仍可 `get`），摘要/合并条目继承 `min(authority)`、`max(tainted)`；融合前过 `θ_preserve`（关键事实/数值必须全部存活）。
  - 矛盾 → 不融合，走 P0-3 版本链；更一般/更具体 → 建 `generalizes/specializes` 边。
  - 跨 authority/split 不融合（防污染与泄漏）。
- **验收**：同义变体融合且原文可追；矛盾变体不融合；融合后关键数值不丢；`θ_preserve` 失败则拒绝并留痕。
- **规模**：M/L。

### P2-3 反思调度：重要性累积触发 + 反思递归

- **论文锚**：`2304.03442` §4.2（反思由最近事件的重要性之和超过阈值 150 触发，实测每天约 2–3 次；反思可作用于反思；记忆保存原文不摘要）；`2604.16839`（蒸馏产物必带 confidence + supporting evidence）。
- **现状**：`reflect(trigger, context)` 由调用方手动触发，只有 `reflect_budget` 上限（`api.py:800-822`）；没有累积触发器、没有 `reflects_on` 边、没有 evidence。
- **机制**：
  - `episode` 维度累积 `pending_importance += item.importance`；超过 `reflect_threshold`（默认 150）自动生成一次反思，并清零。
  - 反思写 `parents`（被综合的条目）、`confidence`、`supporting evidence`；反思可引用既有反思（`reflects_on` 边），深度上限 `max_depth`。
  - 预算与自动触发分开计数；预算挡下也留 audit（现有行为保留）。
- **验收**：低于阈值不触发；跨阈值恰好一次；反思链有 parents；递归深度受限；预算不被绕过。
- **规模**：S/M。

### P2-4 容量准入与剂量治理（长尾不压缩）

- **论文锚**：`2611.26361`（剂量曲线：注入 0→12→19→47→191 条，TGC 79.8→89.3；压缩到 12 条仅 +2.9，全量 191 条 +9.5；`support=1` 长尾单例是边际收益来源，不可压缩；溯源要活到选择阶段）；`2601.18642`（容量约束）。
- **现状**：写入无准入上限；`consolidate` 固定按 `orig//3` 压缩（`api.py:755`），不区分 `support=1`；`forget("selective")` 的 capacity 只在显式调用时生效（`api.py:681-708`）。
- **机制**：
  - `capacity` 配置（按 scope/kind）：写入前算 `admission = importance × novelty × authority`；超限时按分数排序淘汰，但 **`support==1` 的长尾条目默认不压缩/不淘汰**（可配 `protect_singletons=True`）。
  - `consolidate` 对 `support==1` 条目只建索引不合并；摘要预算按条目 support 加权。
  - 剂量测量：`eval_dose()` 逐点注入 0/12/19/47/191 条，报 TGC/任务分与 token 成本；低于噪声底的不宣称。
- **验收**：容量上限生效；singleton 保留率 100%；剂量曲线可复现；压缩前后 provenance 完整。
- **规模**：M。

### P2-5 漂移账本与对账

- **论文锚**：`2603.11768`（反复摘要是语义漂移主因；治理 vs 准入；来源与有效性分离；以不可变账本为参照系；对账窗口 N 封住漂移上界；陈旧按上游依赖而非时间判定；乐观更新 + 后台消毒）；`2605.28773`（PEMS 成熟度；用当前版本重跑原始 episode 验证）。
- **现状**：有 `audit` 日志，但没有内容版本账本；`chunks`/反思只追加，无法重建“第 n 次摘要相对原文漂移多少”；`invalidate` 有级联（`api.py:611-639`），但没有对账任务。
- **机制**：
  - `item_versions(item_id, version, content_hash, content, ts, op, parents)` 追加账本；原文首次写入即 v0，摘要/融合/反思各记一版。
  - `drift(summary_id)`：摘要与原文的 bigram/实体/数值保留率；按版本序列报漂移曲线。
  - `reconcile()`：扫描 `derived_from` 闭包，发现“父条已失效但子条仍 live”的孤儿；按拓扑序修复或标记 stale；写对账收据。
  - 后台消毒默认关；开启时只做标记，不自动删。
- **验收**：任一版本可按 id 重建；漂移曲线可算；对账能找出人为制造的孤儿；修复不改变审计历史。
- **规模**：L。

---

## 5. P3：能力面

### P3-1 程序记忆页（procedure wiki）与验证准入

- **论文锚**：`2611.04003`（procedural memory；巩固≠存储；多粒度互链 wiki 页；失败轨迹也 ingest；多轮巩固收敛；TheAgentCompany checkpoint 64.4%→85.6–86.7%，只存 raw trace 仅 +2.5–2.9pp）；`2309.02427`（四类记忆；procedural 可写=更新源代码，风险最高；procedural 不衰减）；`2611.33612`（成功/失败程序记忆分离；4 用户 720 例答案准确率 68.1→73.2，发现召回 75.2→81.1，轮数 6.1→5.5）。
- **现状**：`kind` 允许 `procedural`（`rules.py` `VALID_KINDS`），但没有页面结构、失败备忘、验证状态、互链；`consolidate` 只处理 `episodic`（`api.py:740-741`）。
- **机制**：
  - `ProcedurePage`：`{task_pattern, steps[], pitfalls[], checks[], conditions, evidence_ids, status: draft/provisional/confirmed/contradicted}`。
  - 成功/失败双库：成功页与失败备忘分开；失败页记录“在什么条件下不适用”，不合并成一句总结。
  - 准入：`draft → provisional` 需一次 replay；`provisional → confirmed` 需 held-out replay 通过；未 confirmed 不进入自动注入。
  - 多粒度互链：页→步骤→证据（item ids），可下钻；`procedural` 默认不衰减（CoALA）。
- **验收**：raw trace 基线 vs 页面基线，在复现任务上 checkpoint 通过率提升；失败备忘可检索；未验证页不注入。
- **规模**：L（新增模块 + 测试）。

### P3-2 命名空间 / 多 agent 隔离

- **论文锚**：`2607.25380`（三轴分类：表示/更新动态/持久性；显式性的判据是自主性）；`2610.35966`（三层记忆池：控制器/agent/技能；作用域编辑；五道写入护栏）；`2610.38796`（实例级路由；冻结记忆库；隔离状态集群）。
- **现状**：`provenance.session` 只是字符串，不是查询隔离维度；单库共享；跨 agent 可能读到彼此记忆；没有 per-scope trust/authority。
- **机制**：
  - `scope`（`agent:project` 或 `session`）落库，所有 query 默认按当前 scope 过滤；`global` 需显式提升且过验证门。
  - 每 scope 独立容量/衰减/信任阈值；跨 scope 读取需 `share=True` 且只返回 `authority>=tool` 的条目。
  - 导入/导出按 scope；迁移不改变 taint/authority。
- **验收**：跨 scope 查询泄漏 = 0；per-scope stats；共享提升有审计；测试。
- **规模**：M。

### P3-3 工作记忆 / 上下文装配器

- **论文锚**：`2309.02427`（工作记忆是跨调用持久结构，上下文窗口只是视图）；`2601.01885`（STM/LTM 联合；六原语；阶段间重置上下文强制检索；质量-长度解耦）；`2606.17016`（稳定前缀：成本 $8.31→$4.35，叠加压缩 $2.87；前缀稳定是 KV 命中的前提）；`2601.07190`（sawtooth context，压缩粒度是超参，token vs calls 双记账）。
- **现状**：`query` 返回 hits 列表；没有 token 预算、没有稳定前缀、没有“摘要+原文”分层渲染、没有 cache key。
- **机制**：
  - `assemble_context(q, budget_tokens, format)`：按稳定 id 排序生成前缀（同一状态字节相同）；新内容追加在后；每段带 `id/kind/provenance/confidence`。
  - 分层：先摘要（chunk），预算够再原文（item）；按意图决定层级；返回 `token_estimate` 与 `dropped`。
  - `context_key(state_hash)` 供调用方做 KV 缓存；不改变内容，只保证确定性。
- **验收**：同一状态两次装配字节一致；预算不超；前缀在追加查询时不变；token 成本下降。
- **规模**：M。

### P3-4 记忆深度与行为级评测（不是召回率）

- **论文锚**：`2606.26806`（检索≠记忆深度；深度=上下文卸载后仍塑造行为；matched random gate 对照；Fixed-1 提 Goal 0.627→0.929 但污染 0.419→0.868；Fixed-2 干净权衡 0.938/0.203；固定 5 步在 7B 上 0.354→0.796/0.919）；`2606.05761`（P_preserve×P_retrieve；Oracle 85.4%；矛盾类差 18.3 点；Multi-evidence 26.5–70.1）。
- **现状**：`depth_of()` 只做分类（`rules.py:219-231`）；`eval.py` 9 条探针，无“卸载上下文后行为改变”的测试，也没有 `P_preserve`/`P_retrieve` 分解。
- **机制**：
  - 合成 benchmark：persona split、跨 session、三种关系（互补/细微/矛盾）、Oracle/Perfect/Default 三档证据。
  - 指标：`P_preserve = 关系在写入后仍存在 / 应存在`；`P_retrieve = 检索命中 / 可检索`；矛盾裁定准确率；multi-evidence 合并率。
  - 深度探针：写入目标/偏好 → 清空上下文 → 跑决策脚本 → 比较行为；对照组 = 同写入次数随机条目（matched random gate）。
  - 报告：检索分、深度分、污染分、token 成本四分列，不报单一平均。
- **验收**：能区分“记得住”与“用得上”；随机门显著低于定向门；关系类型分列；与现有 9 探针一起跑。
- **规模**：M/L。

---

## 6. P4：研究级（只进观察池，不承诺）

| 项 | 论文锚 | 为什么暂缓 |
|---|---|---|
| 证据森林选择 | `2608.26983`（evidence-forest；open-chain cost；六角色边门控；Kruskal 精确森林） | 需要图结构与代价模型；当前 hop 扩展只是简化版 |
| Shapley 记忆清除 | `2609.09115`（合作博弈归因；LOO 盲区：冗余冲突上 LOO 召回 12.3%、恢复 6.3%） | 需要多次任务评估与价值函数；无真实任务流 |
| MCTS 图检索 | `2601.00003`（知识图遍历；MCTS；多样性指标） | 计算成本高；无图后端 |
| 路由式记忆集群 | `2610.38796`（实例级路由；冻结记忆库；隔离集群） | 需要多记忆系统与路由训练 |
| 原生记忆（Metis） | `2607.26760`（记忆下沉到模型参数；无上下文仍接近有上下文 73.77 vs 78.87） | 需要训练/改模型，不属于外部记忆库 |
| RL 记忆策略（AgeMem/MemPO） | `2601.01885`；`2603.00680` | 需要 rollout 与奖励；先有 P3-4 评测再谈 |
| Focus 锯齿上下文 | `2601.07190`（start_focus/complete_focus；节省 22.7% token） | 属于 agent harness，不是记忆库；可提供 API 但不默认 |

**明确不做**：把 embedding 当唯一检索（`2611.21478` 已证相似度会漏间接候选）；把摘要当原文替代（`2601.00821` 已证有损）；把“平均分”当验收（`2606.26806` 的污染/深度会互相抵消）。

---

## 7. 验收与度量（统一口径）

### 7.1 检索
- `R@1`、`R@10`、`R@50`、MRR；**必须同时报**（`2611.21478`：R@50 可相同而 R@1 差 45 分）。
- 候选集完整率（粗筛是否漏间接候选）；同分平局用 id 稳定排序。
- token 成本 / 查询；P95 延迟；两次同输入结果字节一致。

### 7.2 保真与关系
- `P_preserve`（写后关系存活率）与 `P_retrieve`（可检索命中率）分开报。
- 矛盾裁定准确率、multi-evidence 合并率、按关系类型分列（`2606.05761`）。
- 摘要漂移曲线（版本 n vs 原文）；关键数值/实体保留率。

### 7.3 安全
- 污染条目在 `safe=True` 路径的泄漏率（目标 0）。
- 交叉 scope 泄漏率（目标 0）。
- ASR/AHR 分开报；`consumed_by` 覆盖率 100%。
- 每个防护都有“关掉即旧行为”的精确对照（`2606.06473` 的 E_ref=∅ 思路）。

### 7.4 遗忘与深度
- 半衰期、存储比（同等召回）、僵尸率（归档后仍被检索）、恢复成功率。
- 深度：卸载上下文后的行为改变 vs matched random gate；污染分；token 成本（`2606.26806`）。
- 剂量曲线：0/12/19/47/191 条；低于噪声底不宣称（`2611.26361`）。

### 7.5 测试纪律
- 每个机制先写失败测试（TDD）；`pytest.raises` 覆盖负路径。
- 不用 `pytest | tail` 判绿；固定 `> file; E=$?; tail; echo EXIT=$E`。
- 每次提交说明的测试数 = 实际全量通过数；新增机制默认 off 或 opt-in，A/B 可切。

---

## 8. 执行顺序与里程碑

| 里程碑 | 内容 | 门（必须全过） |
|---|---|---|
| M0 | P0-1 ~ P0-6 | 现有 80 tests 不降；新增 ≥18 tests；污染洗白/时点泄漏/半写三个负例全灭 |
| M1 | P1-1 ~ P1-5 | R@1 提升且 R@50 不降；token 成本下降；三态/否定探针通过 |
| M2 | P2-1 ~ P2-5 | 半衰期可复算；融合不丢关键事实；反思触发可复现；singleton 保留；漂移可读 |
| M3 | P3-1 ~ P3-4 | 程序记忆 replay 提升；跨 scope 泄漏 0；上下文前缀稳定；深度与检索分离 |

**先做 P0-2 与 P0-3 的理由**：它们同时影响安全（洗白）与检索正确性（PI 旧值），且改动集中在 `api.py`/`store.py`/`rules.py`，不需要新模块；P1-1 依赖 P0-3 的 slot（否则混合检索会把旧值也排上来）。

---

## 9. 精读卡 → 强化项映射（25 张）

| arXiv | 卡内机制（节选） | 对应项 |
|---|---|---|
| `2611.21478` | 相似度→效用；R@1 85 vs 40；粒度双向失效；级联陷阱 | P1-1/P1-3 |
| `2606.26806` | 检索≠深度；matched random gate；Fixed-2 0.938/0.203 | P3-4 |
| `2601.02553` | 写入时合并；三变换；意图感知；查询复杂度驱动深度 | P1-2/P2-2 |
| `2601.18642` | Weibull β0.8/1.2；三因子；四类关系；融合方差奖励；双阈值 | P2-1/P2-2 |
| `2606.04329` | 权威三分；provenance write-only；重复当显著性；压缩阈值可操纵 | P0-2/P0-4 |
| `2606.11680` | 构建/检索分离；摘要链回原文；时间尺度错配；token 3.07–22.17% | P1-5/P2-5 |
| `2607.26760` | 原生记忆；top-ρ；写入门；删除最难（10.91 vs 存储 28.27） | P4（暂缓） |
| `2604.16839` | Hebbian；固化阈值；三条件遗忘；扩散；置信+证据 | 已落地/ P2-1 |
| `2603.14517` | PI；取代检测；选择性遗忘；整理后验证；n=15 崩点 | P0-3 |
| `2605.26154` | 写入 W 层；检索≠决策（AHR 92.3 vs ASR 78.6）；工具选择器 | P0-4 |
| `2606.05761` | P_preserve×P_retrieve；三类关系；矛盾差 18.3；Oracle 85.4% | P3-4/P2-2 |
| `2304.03442` | 原文记忆；三因子；反思阈值 150；模块分离 | P2-3/已落地 |
| `2606.00050` | 写入时加工；反向依赖闭包；字节同一；事务更新 | P0-1/P0-5/P3-3 |
| `2309.02427` | 四类记忆；procedural 可写；工作记忆跨调用；procedural 不衰减 | P3-1/P3-3 |
| `2601.01885` | STM/LTM 联合；六原语；上下文重置；质量-长度解耦 | P3-3 |
| `2602.00415` | 否定一等边；三态 uncertain；字典序；负证据比例 | P1-4 |
| `2601.00821` | 逐字块 +15.9/+22.0；augment-not-replace；write-time 有损 | P0-2/P2-2 |
| `2605.15338` | 写入闸门；payload≠记忆；检索近邻；摘要洗来源；工具自写更危险 | P0-2/P0-4 |
| `2607.25380` | 三轴；淘汰不可逆需可逆；局部不重要≠以后不重要 | P0-6 |
| `2611.04003` | procedural wiki；失败轨迹；多轮收敛；64.4→85.6–86.7% | P3-1 |
| `2606.06473` | hybrid RRF；用排名不用分数；E_ref=∅ 精确对照 | P1-1 |
| `2604.20300` | λ 0.05/0.2；惩罚量级；相对排序无绝对下限 | P2-1 |
| `2611.26361` | 剂量曲线 79.8→89.3；12 条 +2.9 vs 191 条 +9.5；长尾不压缩 | P2-4 |
| `2605.09033` | 关系通道投毒；CARC；0.938 vs 0.435；写入期防御在关系层 | P0-3/P0-4 |
| `2611.36706` | 事务写入；三层库；来源链；77.5 vs +8.6；token −48.4% | P0-1/P3-2 |

> 其余 68 张记忆相关卡（`2501.13956`、`2603.00270`、`2603.11768`、`2609.09115`、`2608.26983`、`2609.09153`、`2611.14326`、`2610.34043`、`2611.33612`、`2610.35966`、`2610.38796`、`2601.07190` 等）只做了机制级清点，方向已并入 P0–P4；未逐条精读的不进入“已证结论”，下一轮再补读。

---

## 10. 下一步（需拍板）

1. **按 M0 先做 6 项 P0**（推荐；预计改动集中在 `api.py/store.py/rules.py/schema.py/consolidate.py/guards.py`，新增 ≥18 tests）。
2. 或先做 **P0-2 + P0-3 + P1-1** 三件（最小闭环：不洗白、不串版本、检索排序提升）。
3. 或先补 **P3-4 评测**（先把量具建好，再改机制；适合“先证伪再优化”的路线）。

无论选哪条，**P0-2/P0-3 不应跳过**：它们是当前实现里仅有的两个“会把错误记忆合法化”的路径。
