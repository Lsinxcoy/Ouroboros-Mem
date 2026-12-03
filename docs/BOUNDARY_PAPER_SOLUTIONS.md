# 边界解决方案（论文溯源）

> 对象：`this repository` 的 3 个明确边界。
> 口径：每条都写「论文证据 → 机制怎么落 → 代码入口 → 验收判据」；论文没给的部分标 `工程判断`，不冒充论文结论。
>
> **实施状态（2026-12-03）**：三个边界均已落地，全量 `132 passed`。
> ① `support` 语义 + singleton 默认保护 + dose；② probe-gated procedure commit + violation；
> ③ 3×3×2×2 depth suite + 真实 trace adapter + replay executor + 五视图。逐项见 `docs/P0_P3_LANDING.md`。

---

## 边界 1：P2-4 长尾保护只按 `structured.protected`，没有默认 protect `support==1`

### 论文证据

**`2611.26361`（How Much Should an Agent Remember?）**
- 全文核对：DeepSeek 的 290 条 raw lessons 巩固成 **191 条 guideline，其中 144 条 `support one`**。
- **Insight 2 原文标题就是 “Do not compress”**：压缩成 12 条只 +2.9，完整 191 条 +9.5（差 11 个任务）；被 summarizer 丢掉的 144 条单例经验才是边际收益来源。
- **支持度 ≠ 正确性**：高 support 的分页规则把真实默认页大小 5 假设成 20，仍被多轮复现——复现次数只证明“常见”，不证明“正确”。
- **溯源要活到选择阶段**：consolidation 重建条目会丢 source task/support，选择和检索同时失效。
- 剂量要逐点测：0/12/19/47/191；同配置重跑 56.0 vs 54.8，**delta < 2 个任务不可宣称**。

**`2611.04003`（WASP-Mem）** 补充：只存 raw trace 只值 +2.5~2.9pp；必须 consolidation + 多轮 R0→R4，但它的压缩对象是**重复成功/可诊断失败**，不是一次性 situational lesson。

### 机制（解决“全保护就锁死”的语义问题）

1. **拆开 `support` 语义**（当前 `api.py:192` 默认 `max(1, …)` 把所有条目都当 support=1，正是锁死根源）：
   - `support=0`：未评分/未复现，**可压缩**；
   - `support=1`：明确的一次性单例，**默认保护**；
   - `support>=2`：重复复现的核心，**可摘要、可参与容量淘汰**。
2. `consolidate` 按 support 分区：
   - `singleton` 条目**不进摘要、不归档**，原文保留并可检索；
   - `replicated` 条目生成摘要 chunk，chunk 的 `raw` 仍含全部原文（审计用），`parents` 保留；
   - 一段全是 singleton → 不生成摘要 chunk（0 压缩），只保留原 item。
3. `forget("retention"/"selective")` 和容量准入：`protect_singletons=True` 时，`support==1` 不归档、不淘汰；超容量先淘汰 `support!=1` 的最低分。
4. 调度/交付按论文：**高 support 核心 + 按需检索单例**，不把单例压成摘要；剂量作为配置，不写死。
5. `consolidate` 返回 `singleton_kept` / `singleton_retention`，测试必须是 100%。

### 代码入口

- `api.py:192` `support_val`
- `api.py:1503` `protected` 分区
- `api.py:1554` 归档跳过
- `api.py:1407` `forget`（retention/selective）
- `eval.py::run_dose_curve`（0/12/19/47/191，重复两次，报 noise floor=2 tasks）

### 验收

- 1 条 `support=1` + 20 条 `support>=2`：摘要不含单例、单例 item 仍 live、query 能取回、consolidate 两次仍在。
- `forget(dry_run=False)` 不归档任何 `support=1`。
- 剂量曲线：端点差 > 2 任务才允许写 “claimable”；`singleton_retention=1.0`。

---

## 边界 2：P3-1 held-out 准入靠调用方传 `heldout=True`，没有自动 replay

### 论文证据

**`2611.14326`（FGSE）**
- §4.2：每条经验先写成结构化假设 `{precondition, behavior change, expected effect, verifier}`，只在**临时状态**应用。
- 三组探针后决定 commit/refine/reject：**target-transfer gain、falsification failure rate、archived-regression damage**。
- §4.3：提交后运行时记录 `violation` 计数，超阈值停止检索/激活；检索条件是“前提匹配当前状态”且“违规低于阈值”。
- §6 结果：falsification failures **5.0%**、regression damage **1.3%**、harmful committed updates **3.6%**；四组诊断用例：source replay / near transfer / boundary contrast / archived success。

**`2611.39847`（Where Self-Evolving Memory Systems Lose Their Gains）**
- §3：同一版本必须**重复评估 ≥2 次**；单次失败清单不能直接喂诊断器（重评估翻转约 3%，judge 循环约 1/10）。
- §6：**paired acceptance**——只有“稳定修复数 > 稳定回归数”才保留修订，并扣除 no-edit flip 噪声基线；held-out 增益 SD 从 2.00pp 压到 0.29pp。

**`2611.11342`（Failure Traces）**
- 必须设 **matched search 对照臂**（同 writer、同 dev 预算，但不给 failure traces）；差值要预先登记门槛与区间。
- 决策级与整轮对话级分开报：决策级 +4.0 [2.3,5.7] 显著但低于预登记的 5 点门槛；对话级 -1.3 [-5.9,+3.3]。
- held-out/sealed split 不能进选择；单 split 的 gate 不产生 certification。

**`2611.04003`（WASP-Mem）**
- §4.4：R0→R4 多轮；§4.3：成功+失败轨迹都 ingest，失败才产生可学差异；checkpoint-binary + 人类诊断 75.8–77.1% > Self-Judge 64.4–64.9%。

### 机制（把 flag 改成 probe-gated commit）

`verify_procedure` 接受 `probes`，不再让调用方手填 `heldout=True`：

```
probes = {
  "source_replay":      {"passed": bool},
  "near_transfer":      {"gain": float, "n": int},
  "falsification":      {"failure_rate": float},
  "regression":         {"damage": float},
  "boundary_contrast":  {"passed": bool},
  "paired":             {"repairs": int, "regressions": int, "no_edit_flips": int},
  "repeat":             2,
  "sealed":             True,
  "matched_control":    True
}
```

状态机：
- `source_replay` 不过 → `rejected`；
- 只有 source replay → `provisional`（可保留页面，禁止自动注入）；
- `gain>0` 且 `falsification<=0.05` 且 `regression<=0.02` 且 `boundary_contrast` 过 且 `repairs > regressions + no_edit_flips` 且 `repeat>=2` 且 `sealed` 且 `matched_control` → `confirmed`；
- 任一硬门失败 → `contradicted`/`rejected`，留 audit。
- 运行时 `violation_count >= 3` → `apply_procedure` 直接拒绝。

阈值说明：`0.05/0.02` 是**工程判断**（论文报的是实测值 5.0%/1.3%，不是它规定的门）；`repeat>=2`/`sealed`/`matched_control` 是论文明确要求。

### 代码入口

- `api.py::write_procedure`（§596 附近）
- `api.py::verify_procedure`
- `api.py::apply_procedure`
- `api.py::get_procedure/list_procedures` 增加 `status/probes/violation_count`
- 新增 `ProcedureVerifier` adapter：调用方提供 replay 执行器；库本身不假装能 replay 任务。

### 验收

- 无 probes → `provisional`，`apply` 拒绝；
- 全 probes 通过 → `confirmed`，`apply` 放行；
- falsification 0.2 或 regression 0.1 → `contradicted`；
- 重复两次结果不一致的 `repairs` 不计入 paired；
- 审计行含 `sealed/matched_control/repeat/no_edit_flips`。

---

## 边界 3：P3-4 合成基准，不是真实任务流

### 论文证据

**`2606.05761`（SubtleMemory）**
- §3.3/§4：三类关系 = 三种认知操作：**合并（complementary）/ 择一（nuanced）/ 裁定（contradictory）**；事实必须**隐式、渐进**揭示，相关变体打散到不同 session，强制跨会话检索。
- 三档证据：`Oracle ⊃ Perfect ⊃ Default`；`P_preserve=|S_P|/|S_O|`、`P_retrieve=|S_D|/|S_P|` 必须成对报（MemoBase 39.1/75.6 vs OpenClaw 71.0/34.2，总分相近但病因相反）。
- 数字：361/352/377 组三类关系；Oracle 85.4%；Contradictory 与 Oracle 差 18.3 点；Multi-evidence 26.5–70.1 是最难档；人工验证 95.9%/94.5%。

**`2610.27406`（More Memory, Worse Agents）**
- §4.1/4.2：**3 benchmark × 3 backbone = 9 设置**，报 held-out 成功率 + LLM-call 成本；Anti-Persistence 均值 59.9% vs trajectory 53.5%，且成本最低。
- 结论不是“记忆无用”，是**不要把推断式 abstraction 持久化**；trajectory/outcome 可留，guidance 即用即弃。

**`2611.39847`**：重复评估 ≥2、paired acceptance、扣 no-edit flip、跨运行 held-out SD。
**`2611.11342`**：decision-level 与 conversation-level 分开；matched control；sealed/预登记。

### 机制（把合成基准升级为协议，而不是继续堆一个分数）

1. **基准生成器**：3 关系 × 3 证据档 × 2 split × 2 repeat。
   - complementary：两条事实都必需 → 报 `multi_evidence` 与 `any_one` 两列；
   - nuanced：按 temporal/contextual 条件择一；
   - contradictory：按 recency/authority 裁定，报 `contradiction_accuracy`。
   - 每条事实带 `session`/`turn`，跨 session 渐进揭示，禁止一句话给全。
2. **三档证据**：Oracle（全 gold）、Perfect（全存但无噪声）、Default（top-k 检索）；每档单独报 `P_preserve`、`P_retrieve`、`oracle_gap`。
3. **真实任务流适配器**：`run_depth_from_records(records)`，输入生产 trace：
   ```
   {session, turn, fact_id, content, query, gold, split, relation_type}
   ```
   合成集只做校准；真实集必须来自实际任务记录。论文给的是**协议**，不是数据。
4. **对照与噪声**：matched random gate + matched search control；repeat=2；扣 no-edit flip；delta 只有 > 2 个任务才写 “claimable”。
5. **两层报告**：decision-level（单步）与 episode-level（整轮）分开，不允许用一个平均分覆盖。
6. **人工验证**：`human_validated` 字段；未做就写 false，不冒充 95.9%。

### 代码入口

- `eval.py::run_depth_benchmark`（当前单设置）
- 新增 `eval.py::run_depth_suite`（3×3×2×2）
- 新增 `eval.py::run_depth_from_records`
- `tests/test_p_roadmap.py` 增加 relation bucket / P_preserve / P_retrieve / paired 断言

### 验收

- 每个关系桶都有独立指标，Oracle 上界单独报；
- `P_preserve`/`P_retrieve` 同时存在；
- 真实 records 输入能跑通，`synthetic=False`；
- repeat=2 的翻转率与 paired 修复/回归可复算；
- delta ≤2 任务时 `claimable=False`。

---

## 落地顺序（建议）

1. **① 边界 1（P2-4）**：先改 `support` 语义 + singleton 默认保护 + dose 复测。理由：它直接决定后续容量/遗忘/巩固是否会把长尾吃掉，是数据正确性问题。
2. **② 边界 2（P3-1）**：probe-gated procedure commit + 运行时 violation 降级。理由：没有验证门，程序记忆会变成“自动执行未经验证的代码”。
3. **③ 边界 3（P3-4）**：3×3×2×2 基准 + 真实 trace 适配器。理由：它依赖前两者稳定后再测，否则测的是噪声。

预计改动：①约 1 个 API/测试补丁；②新增验证器与状态机；③新增 benchmark 模块 + 测试，工作量最大。

## 论文库覆盖说明

- 三个边界都有直接论文依据；**没有**“论文替你提供真实任务数据/执行器”这种免费解法：FGSE 要你提供 replay/verifier，SubtleMemory 要你提供真实 session trace。
- P4 未动：论文库里的 P4 项仍是观察池，不在本轮。
