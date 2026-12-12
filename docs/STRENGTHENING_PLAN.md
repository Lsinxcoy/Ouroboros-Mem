# Ouroboros Mem 强化方案（逐项，代码级）

> 依据：2026-12-12 本机实测硬数 + 代码取证为**工程判断层**；论文依据层见每项「论文依据」行，
> 均有本地论文库卡片可查（`E:/paper/cards/`）。两层独立标注，禁止混报：
> 工程判断 ≠ 论文结论。本文件未提交（工作树 `??`）。
> 纪律：每项先定义成功标准再动手；新行为默认关、fail-open；不动预注册门阈值与 schema flags 默认值（除逐项明示）。

## 依据总表（先读这张，再读逐项）

| 项 | 论文依据（有源） | 工程判断（自创，需明示） | 冲突与修正 |
|---|---|---|---|
| 1 写入准入 | EVAF 2606.26806：`surprise×valence` 双因子门、**必须做 matched-random-gate 对照**（同写入次数、随机事件）、「执行标定错误时定向门比随机门更糟」；Mnemosyne 2607.00269：准入五条门控（deterministic-admission-gate、fail-closed、有效态投影、证据保全） | bigram Jaccard>0.9、短回执模式、novelty<0.15 均为本仓自创阈值，无论文标定 | **缺 valence 因子、缺随机门对照 → 方案无效部分**，须按 EVAF 补：① surprise×valence 双因子（valence 用任务相关度，禁止用与信号同源的指标自证）② 同写入次数的 matched random gate 对照臂，定向门必须跑赢随机门 5pp+ 才准开 ③ Mnemosyne 的「准入读有效态、不读原始历史」与「修复不得销毁证据」补进 audit 设计 |
| 2 经验闭环 | Trojan Hippo 2605.01970：capability-decomposed utility，**AM 高 + HM=0 = 结构性破坏签名**（判据 14/15） | utility file→recall_events 聚合、`utility_in_ranking` 乘子 0.3、24h≥20 行均为工程参数 | 乘子方案须加 HM 哨兵：按能力轴拆 helpful，任一轴 HM=0 即熔断 ranking 乘子，禁止用 AM 均值掩盖结构破裂 |
| 3 策略灰度 | 分类综述 2607.25380 判据 12：报性能曲线不报单点（可迁移为灰度多维度观测） | ≥50 次/条、70% 基线、逐条进自动路由均为工程纪律 | 依据弱，本质是本仓灰度纪律，明示为工程判断，不冒充论文结论 |
| 4 语义层点火 | —（无论文直接依据） | E3 判门、逐级开 flags 均为本仓预注册纪律 | 保持原方案；论文层不背书，禁止引用论文为开 flags 背书 |
| 5 库健康 | SkillSmith 2606.01314：`fitness=边际效用/边际token`、**退休判据是概率的**（判据 12）、过期只收否决权保留诊断权（判据 18）；综述 2607.25380 判据 10/11：淘汰不可逆 ⇒ 需可诊断可逆、「局部不重要 ≠ 以后不重要」 | access_count=0+30d 阈值、周报表为工程参数 | **access_count 判据与 SkillSmith 冲突**：应改为边际效用判据（helpful 边际增益/token 成本）+ 概率退休（Pr(f_i>0) 阈值），access_count 只作诊断量；「只降级不删」与综述可逆要求一致，保留 |
| 6 测试卫生 | —（无论文依据） | 注册表还原夹具、解释器口径、不变式纪律均为工程判断 | 保持原方案，明示工程判断 |
| 7 产品化/导出 | — | 不立项判断为工程判断 | 保持原方案 |

> 读取规则：标「论文依据」的行，判据编号以卡片原文为准，引用前须回卡片复核；
> 标「工程判断」的行，不得在汇报中说成“论文证明”。

## 0. 现状硬数（方案前提，不可回退）

| 事实 | 数字 | 来源 |
|---|---|---|
| 生产库 items | 365（episodic 331 / semantic 34） | 2026-12-12 审计 |
| recall_events | 182（by_query 168 / hybrid_v2 14，effect helpful=0） | 同上 |
| schema_links / belief_state / task_traces | 0 / 0 / 0 | 同上 |
| mechanism_effects | 1（异常） | 同上 |
| 测试 | 430 passed, 3 skipped，433 测函数/99 文件 | 本机全量 |
| slot 数 | 48 处 `_slot(...)` 调用 | grep api.py |
| E3 判门 | median 2.2053 / max 2.4419 → FAIL，flags 关停 | SCHEMA_MEM_RESULTS.md |

## 1. 写入准入（utility × surprise 门）— P0

**问题证据**：`sync_turn`（`integrations/hermes_memory_provider/__init__.py:442-460`）每回合无条件写 user+assistant 两条 episodic，不看内容、不看重复。库 331 episodic 里混着大量无检索价值的寒暄/工具回执。这污染检索实验、稀释 topp。

**方案**（不动 core.write 合同，门放在 provider 与 core 两侧）：
1. provider `sync_turn` 写入前做三项廉价过滤（纯本地、无网络）：
   - 空/纯标点/长度 < 阈值 → 跳过；
   - 与同 session 最近一条 user 内容 bigram Jaccard > 0.9 → 跳过（重复回声）；
   - assistant 内容命中“工具回执/状态行”模式（以 `[`、`{`、`EXIT=`、`ok ` 开头等短回执）且无 ≥1 句完整自然句 → 只记指标不入库。
2. core.write 入口加 slot `write_admission_enabled`（默认 **False**）：开时，用 bigram 相似度对同 slot/同 kind 的最近 K 条算 novelty，`novelty < 0.15` 且 `importance_rule < 0.5` → 降级为 `status="shadow"`（写库但不进默认检索集，retrieval 的 safe 门已过滤 shadow/quarantined）。
   - **论文修正（EVAF 2606.26806 判据 3/4/7，原文 §3/§6.2）**：单因子 novelty 不够。门须改为 `surprise × valence` 双因子：valence 用任务相关度（q 不相关 ⇒ valence=0），且**必须设 matched-random-gate 对照臂**（同写入次数、随机事件），定向门跑赢随机门 ≥5pp 才准开；标定错误时定向门比随机门更糟（EVAF 判据 7），无对照直接开 = 无效方案。
   - **深读完善（EVAF 笔记 §3.1/§6.1，原文核实）**：
     - ① **公式细节**：原文 `g_t = σ(k_s·(s_t−τ_s))·σ(k_v·(v_t−τ_v))`，乘法非加权和，任一分量为 0 则整门为 0；常数 `k_s=1、k_v=10、τ_v=0.5、τ_w=0.5`。→ 本仓实现照乘法写，`τ_s` 用**每用户中位数热身**（原文 "per-user median warmup"），禁止全局固定阈值；valence 来源正文未给全定义（笔记弱点条），复现前须读附录，不得自创 valence 口径冒充原文。
     - ② **写入率必须报**：EVAF 每 200 事件只写 2–3 次（~1%），「更好」部分来自「少做」。→ 成功标准追加：门开启后写入率单独成行（写入/事件），无写入率的「门有效」结论无效。
     - ③ **低于随机 = 主动破坏**：无差别写入在 7B 塌到 0.333（< 随机 0.500）。→ 判读档追加 `harmful`：门后指标低于随机基线记「主动有害」而非「未生效」，触发熔断关门（与第 2 项 HM 熔断同源，不同层）。
     - ④ **不对称反馈**：执行越弱 ⇒ 后续 surprise 越高 ⇒ 写入次数反增（内步 5/3/2/1 → 写入 3.8/4.9/6.0/9.4）。→ 影子期监控门通过率随时间漂移：通过率爬升优先怀疑强度过弱的反馈环，不得直接判定「事件变重要了」。
     - ⑤ **选择与强度可分离**：选哪些事件、写多强是两个维度；本仓对应为「准入判据」与「status 降级深度（shadow/archived）」须分开标定，禁止用一个阈值混调。原文强度结论：「固定 5 步在 7B 上是错的」「没有普适最优内步数」→ 本仓禁止全局固定阈值，须 per-scope 标定。
     - ⑥ **证据等级自限**：EVAF 主结论只在自家合成协议成立（Memora p=0.57 不显著，笔记判据 13）。→ 本仓门控结论同样只宣称合成夹具 + 影子数据内成立，禁止外推为生产普适。
   - **论文修正（Mnemosyne 2607.00269 判据 4/8）**：准入读**有效态投影**（当前 status/valid_to 集），不读原始历史；被拒/被降级不得销毁证据（原文 + 原因码永久留 audit，可复算）。
   - **深读完善（Mnemosyne 笔记 §一/§二，原文核实）**：
     - ⑦ **公理定位**：「提案不是真理，且没有提案能预见所有扰动」；准入层在 ACID 之前（管「该不该成为事务」）。→ 本仓写入门定位为准入层（`write()` 之前），不与 `write()` 内部的 trust/conflict 逻辑混层；规则写进 `write_admission` 的 docstring。
     - ⑧ **fail-closed 与代价**：无法判定真伪 ⇒ 拒绝或上报，不要准入（安全默认原则）；ATP 准入成本 5.2–6.6%（+6.59%/+5.24%/+6.45% 吞吐）。→ 本仓门默认关≠风险关闭：开门前先报准入开销（延迟/token 增量）占比，>10% 直接否决实现方案；门内无法判定 → shadow（fail-closed 到隔离区），禁止 fail-open 放行冒充通过。
     - ⑨ **经典护栏挡不住语义危害**：Temporal 护栏挡 4/4 经典危害但 0/6 语义危害。→ 本仓廉价过滤（回执模式/长度）只挡经典形态；语义层面的无用写入靠第 2 项效用回填数据闭环，不靠规则堆砌，禁止用规则命中率冒充有效性。
3. 所有跳过/降级写 `audit`（action=`write_skipped`/`write_shadow`，detail 含原因码），可回溯。
4. 指标日志加 `sync_turn` 的 `skipped` 计数，provider 已有 `_record` 通道，直接复用。

**成功标准**：
- 单测：重复回声、空回执、寒暄三夹具被拒；正常事实句通过。
- 影子模式开一周，`audit` 中 `write_shadow` 占比与被降级条目的后续 recall 命中率对比：被降级条目命中率应显著低于保留组（< 保留组 50%），否则门失效需回调。
- 库增长速率下降可测（items/日）。

**风险**：门过严误杀长尾事实。对策：shadow 不是删除，随时可 `promote`；门默认关，灰度后才开。

## 2. 经验闭环数据化（W4 之后的第一批真实数据）— P0

**问题证据**：`effect helpful=0`。`fc0162d` 修复后需 gateway 重启才生效；且 `record_utility` 写的是 JSON 侧车文件（`_load_utility/_save_utility`，`api.py:1225-1237`），生产读侧无人消费——utility 数据有写无读。

**方案**：
1. 先重启 gateway 取第一批真实 helpful 数据（操作项，非代码）。
2. utility 文件定期（每日 cron 或 provider 启动时）聚合进 `recall_events` 已有列（`later_effect`/`effect_status` 已在表上，`mark_effect` 已实现）——已有回填链，不新增表。
3. 消费侧：ranking 的 gravity/recency 因子（`api.py:2792` access_count 处、`:3514/:3524`）加 slot `utility_in_ranking`（默认 False）：开时 `score *= (1 + 0.3 * helpful_rate)`，helpful_rate 由 utility 侧车按 item 聚合（冷启动按 0）。只加乘子，不重排合同。
   - **论文修正（Trojan Hippo 2605.01970 判据 14/15）**：禁止只报 AM 均值。helpful 必须按能力轴拆分聚合，任一轴 HM=0 即熔断 ranking 乘子（结构性破坏签名）；`effect_status` 周报同时给 AM 与 HM 两条线。
   - **深读完善（Trojan Hippo 笔记判据 9/13，原文核实：`notes/2605.01970.md` 无 L2 笔记条目，本轮仅卡片级核查，如实标注）**：
     - ⑩ **概率防御与构造性防御分开报**（判据 9：充分压缩的载荷能塞进去）：helpful 回填是概率性观测，ranking 乘子是构造性注入——两者禁止互相背书。周报分两列：观测层（helpful 分布）与注入层（乘子开/关对照臂差值）。
     - ⑪ **双稳态会伪装成方差大**（判据 13：14/20 达 100%、其余低，报均值掩盖双峰）：helpful 率周报追加分布直方（分桶计数），只报均值视为未报。
4. `mechanism_effects` 的 A/B 面：每项机制（W1 路由、W2 两槽、schema 通道）开启前后，用 `record_effect(name, effect)` 写前后对比（已有 API，`api.py:3990`），禁止只写开启不写关闭。

**成功标准**：
- 重启后 24h 内 `effect_status='helpful'` ≥ 20 行（真实流量基线）。
- 开 `utility_in_ranking` 前后，bench 的 recall@5 不降（同口径对照臂，LoCoMo 子集或 fixture 集）。
- 每项新机制在 `mechanism_effects` 里有 ≥1 行可查的 effect 记录（非 exception 行）。

**风险**：helpful 口径是“投递即注入、回合正常结束”，不是深度有用性。方案内明确标注口径，禁止拿 helpful 冒充任务成功率。

## 3. 策略面灰度（12 条未跑过的策略）— P1

**问题证据**：注册表 16 canonical，生产只跑 2 条。`global` 本身也不走 `core.query`（走 store 直查，contracts 已证），其 consume 链与 by_query 不同——W4 透传只覆盖 by_query/causal/hela 三处直调点。

**方案**：
1. 先补 `global_recall` 的 consume 链：确认它是否写 consume 审计行；若不写，补 `event_id` 透传（与 by_query 同一修法，已验证可行）。
2. 灰度：对 12 条显式策略各选一个可观测维度（mode 分布、p95、helpful 率），用 provider 工具面（`handle_tool_call` 已透传 mode）低流量试跑，每条 ≥50 次真实调用后才准进自动路由候选。
3. 自动路由（W1）只许在灰度数据达标后逐条加入映射，禁止一把全开；每次加入写 spec §11 附录一行（策略名、样本量、判定）。

**成功标准**：
- 每条进自动路由的策略有 ≥50 条真实 recall_events 行且 helpful 率不低于 by_query 基线的 70%。
- `recall_events.mode` 分布能看到 ≥4 种模式（当前 2 种）。

**风险**：灰度流量小、结论噪声大。对策：灰度只决定“是否继续试”，不决定晋升；晋升走 bench 对照臂。

## 4. 语义层点火（schema_links 从 0 开始）— P1

**问题证据**：`schema_links=0`、`belief_state=0`。E3 判门 FAIL 的原因是环境（安静态只差 2–5ms），不是 schema 本体——但 flags 仍关停，符合纪律。点火不能靠“先开再说”，要靠安静窗重跑拿到合格的判门数据。

**方案**：
1. 安静窗/独立 embed 端点下按预注册口径重跑 E3 三轮（median ≤1.8、max ≤2.0）。通过才允许开 `schema_retrieval_enabled`；不通过维持关停，不追加轮次救场。
2. 点火顺序与现有 flags 对齐：`schema_units_enabled`（写入侧抽取单元）→ `schema_links_enabled`（链接准入）→ `schema_retrieval_enabled`（检索通道）。每级单独判门、单独回滚点。
3. `belief_state` 点火条件：schema 检索通道开且 `schema_links` 非零持续一周后，再立项 belief 聚合（在此之前不写任何 belief 代码）。

**成功标准**：
- E3 重跑判门二选一明确落盘（通过/不通过），不留“差不多”状态。
- 开通道后一周：`schema_links` 行数、schema 命中占比（breakdown）、p95 三项周报可查。

**风险**：环境干扰再现。对策：重跑前先测端点并发探针（1/3/6 线程基线），端点 p50 > 30ms 直接延期，不烧轮次。

## 5. 写入放大控制与库健康 — P1

**问题证据**：episodic 331 条持续增长；`access_count` 在 `track=True` 时由 query 侧累加（`api.py:2826` 注释口径），但 sync_turn 写入侧从不读 access_count 做淘汰。access_count 只能作诊断量，不能作退休判据（见下修正）。

**方案**：
1. 淘汰不删、只降级：周期作业（每日）扫 `access_count=0 且 age>30d 且 kind=episodic` → `status=archived`（已有 status 枚举语义，quarantined/shadow/archived 谱系），检索默认集不含 archived，可一键恢复。
   - **论文修正（SkillSmith 2606.01314 判据 8/12/18 + 综述 2607.25380 判据 10/11）**：access_count 不是退休判据，应改为**边际效用/边际 token**（fitness）+ **概率退休**（Pr(f_i>0) 过阈值才退，保留诊断数据）；「只降级不删」与综述可逆要求一致（保留），但「局部不重要≠以后不重要」意味着 archived 须可一键恢复且恢复要留审计。access_count 降格为诊断量，不作判据。
   - **深读完善（SkillSmith 笔记 §3.2/§3.5/弱点，原文核实）**：
     - ⑫ **fitness 必须可微且按边际分配**（笔记判据 8：`fitness = 边际效用/边际 token` ⇒ 按性价比分配，不是按总贡献；复制者动力学 `dU/dt = Σ y_i(f_i−f̄)² ≥ 0` 保证固定 μ 下单调改进）。→ 本仓 archived 判据照此写：`fitness_i = Δhelpful_i / tokens_i`，份额按 fitness 分配而非 access 次数；无 Δhelpful 数据时禁止退休（冷启动豁免）。
     - ⑬ **退休必须写 nogood**（笔记 §3.5：`Pr(f_i > 0 | data) < ε` 才淘汰，退休本身写一条 nogood；nogood 三元组 `(A, scope, r)`：最小失败集 A + 版本作用域 + 补救）。→ 本仓每次 archived 须同写一条 nogood 行（被退条目 id 集 + 作用域版本 + 恢复条件），无 nogood 的退休视为未执行。
     - ⑭ **过期只收否决权、保留诊断权**（笔记判据 18：作用域内任一版本变更即失效）。→ archived 条目恢复时先查 nogood 作用域：版本已变则否决权失效、诊断记录保留，禁止直接「复活」不查作用域。
     - ⑮ **交互项小样本先验收缩**（笔记判据 11：`τ_β < τ_μ`，小样本交互默认设为 0）。→ 边际效用的二阶交互（条目组合价值）在样本不足时一律按 0 计，禁止用噪声估值决定退休——与本仓「无数据不退休」同向。
     - ⑯ **消融的教训：没有分配就会囤积**（笔记 §九.2：−Ecosys 库超 80 组件、效果从 68% 掉到 <35%；「任何只增不减的能力库，最终都会被自己压垮。配额与淘汰不是优化，是存活条件」）。→ 库健康报表必须报峰值规模与最终规模两个量（笔记弱点 8 指原文混用两口径），禁止只报一个。
     - ⑰ **归因前验可复现**（笔记判据 20/§3.6：父代重放仍通过才做归因最小化，否则只留诊断）。→ 第 2 项 utility 归因到 item 前，先做 replay 复现校验（同 query_id 重取结果一致），复现失败只落诊断不落归因——与本仓 W4「投递即注入」口径互补：注入可观测，归因需复现。
     - ⑱ **组合价值 ≠ 个体价值之和**（笔记判据 4：β>0 互补、β<0 冲突）。→ 摘要合并（方案 2）前须检冲突：被合并条目间 β<0（语义冲突）禁止合并，合并后按组合评估而非逐条评估。
2. 摘要合并：同 session 连续 episodic 且总长 < 限额时，合并为一条 semantic（slot `episodic_consolidation_enabled` 默认 False，合并写 refs 溯源）。
3. 健康报表：items 按 kind/status/access 分桶的分布表，每周落盘到 `docs/`，与第 1 项的增长速率一起看。

**成功标准**：
- 默认检索集大小可控（archived 不计入），且 archived 条目被 recall 命中的次数 ≈ 0（证明降级无损）。
- 报表连续 4 周可查。

**风险**：误降级仍有检索价值的长尾。对策：archived 可恢复；access_count 阈值先取保守值（0 次 + 30 天）。

## 6. 测试卫生与回归防线 — P2

**问题证据**：本轮实测两个卫生问题：① 桩策略注册污染进程级注册表（已修三处）；② 全量绿依赖解释器环境（hg venv 才有 pytest），换解释器即假红。

**方案**：
1. 注册表加测试期还原夹具：conftest 加 autouse fixture，测试前后快照/还原 `STRATEGIES`（5 行代码，根治同类污染）。
2. README/CI 固定解释器口径：文档写明本机全量命令（含 venv 路径），CI 双矩阵已绿（3.11/3.12）不需要改。
3. 竞态探针纪律成文：任何并发类测试只断言不变式（不错数据），不断言时序/错误类——写进 `tests/README` 或 spec 附录。

**成功标准**：污染夹具使“先跑 contract 再跑 default”的顺序不再翻车（已验证修复形态后补夹具兜底）。

## 7. 产品化面（远期，不立项）

多租户 ACL、异步任务、导出/导入、管理 UI、REST/MCP 完整面——当前单机单用户形态下都不立项。唯一现在值得做的是**导出**（items+vectors+audit 的只读 dump），成本低、逃生价值高；slot 化、默认关、立项前先过本表 1–5 项。

## 执行序

1. 重启 gateway，取 W4 第一批真实数据（操作项，今天）。
2. 第 2 项 utility 消费侧（小步，带对照臂）。
3. 第 1 项写入门（先影子、后生效）。
4. 第 3 项 global consume 链核查 + 策略灰度。
5. 第 4 项安静窗 E3 重跑（判门通过才逐级开 flags）。
6. 第 5/6 项并行收尾。
7. 第 7 项只做导出逃生通道。

每项完成标准统一：改动项有对应测试、相关文件全量回归绿、结论落盘（spec 或 RESULTS），三者齐才算完成。
