# 全面修复方案（问题总账 13 条 → 7 个修复包，代码级）

> 输入：`docs/PROBLEMS_LEDGER.md`（2026-12-13 深夜审计，13 条 P0–P3）。
> 论文判据层（逐条标出处节号）与工程判断层（标 `[工程]`）分开标注，不混报。
> 纪律不变：槽位默认关、关时逐字现行；不动预注册门阈值与 schema flags 默认值；
> 每包 RED→实现→定向回归→全量→同库对照，任一包红即停不带病进下包。

## 修复包总览

| 包 | 对总账 | 改动面 | 风险 |
|---|---|---|---|
| W1 | #3 CI 探针/D3 空转 | Store 每线程连接 + parallel_fetch 真并行 | 中（触 Store 核心，需全量回归兜底） |
| W2 | #2 hybrid_v2 台账新格式 | `query_hybrid_v2` route_stats 补三件套 | 低 |
| W3 | #5 causal 边生成面 | 写入面六词证据边生成（确定性规则） | 低（新槽默认关） |
| W4 | #4 procedural 数据层 | 轨迹蒸馏落 procedural 条（确定性切分） | 中（写放大，预算封顶） |
| W5 | #7 annotate 字段供给 | structured 证据字段写入面（evidence/gist） | 低 |
| W6 | #8 死槽库存 + #9 slot_current | dead_slots 跨进程留痕 + slot_current 实现 | 低 |
| W7 | #6/#11/#12 名称与文档债 | experience→working 改名 + 徽标重生成 + PARITY 入库 | 低（改名触 taxonomy 全链） |

#1（三档无分流）、#10（schema 判门通道）、#13（探针纪律）不在本方案修复范围：
#1 等流量自现 + 终验（另案汇报）；#10 判门通道重选须先定方案再立项；#13 已靠纪律入档收口。

---

## W1 — Store 每线程连接 + D3 真并行（总账 #3）

**问题锚点**：`store.py:20` 单连接 `check_same_thread=False` 共享；探针在 3.12 屏障下
出 contention 类错误（`test_mother_transfer_p0p1.py:190-235` 已注"时序依赖、两种都观察到"，
断言的是"不静默错数据"安全不变式）。`api.py:3571` 注释自认 parallel_fetch 只是预留空转。

**论文/工程判据**：
- [工程] SQLite 并发正统解 = 每线程一连接 + WAL + busy_timeout（官方 sqlite3 文档与
  CPython 3.12 文档一致；共享单连接必加应用层锁串行化）。`check_same_thread=False` 只是关掉守卫。
- 2606.12191 判据 20："可学习性是环境的可测属性"——并行取数属环境侧改动，须以"结果集不变式"
  作验收（探针不变式原文照用，不放松）。

**改动**：
1. `store.py` 连接获取改为 `threading.local` 每线程连接（同一 db_path、WAL、busy_timeout=5000）；
   `_commit()` 在无连接的线程上 no-op 而非报错；单写者语义靠 WAL+busy_timeout 兜底，
   写路径保持调用方事务边界不变。
2. `api.py:3571` 段 `parallel_fetch` 槽开时用 ThreadPoolExecutor 并行取 per_term 结果，
   关/未设时逐字现行串行；参数从 `args.pop` 恢复为真实读槽（保留 `parallel_fetch` 入口签名）。
3. RED 夹具：探针断言不变（本包后同一探针在 3.11/3.12 双矩阵全绿即判据）；
   新增 `test_parallel_fetch_real`：8 线程×25 次结果集等于串行、零 contention 错误。

**回滚**：槽关 = 逐字现行串行 + 单连接路径保留为回退分支（`store_conn_mode` 槽切换）。

## W2 — hybrid_v2 台账补新三件套（总账 #2）

**问题锚点**：hybrid_v2 的 route_stats 是 `{weights, channels}` 旧格式（25 行），
无 `actual_source/degraded_*`——F1 三件套只落在了 recall 路径。

**判据**：[工程] 2607.25380 判据 12"评估要报曲线不报单点"的前提是数据可解析；
三件套缺字段 = 分布判读长期缺列。

**改动**：
1. `api.py query_hybrid_v2` 的 meta/route_stats 写入点补
   `actual_source="hybrid_v2"`、`degraded=False`、`degraded_reason=""`（与 recall 路同构三键）；
   旧 weights/channels 键保留（不删，兼容历史解析）。
2. RED 夹具：hybrid_v2 一次调用后 route_stats 含三件套且 actual_source 非空；
   历史 25 行旧格式解析器容忍（统计脚本侧 None 不崩，已在探针里验证）。

**回滚**：删补键代码即回旧格式（无数据迁移）。

## W3 — causal 边生成面（总账 #5）

**问题锚点**：refs 1885 行三词（derived_from/cites/invalidated_by）；causal 六词零行。
写入面现状：边由 `add_ref` 在写时按结构生成（`api.py:660` 一带），无内容语义边生成。

**判据**（本地卡）：
- 2604.16839 判据 6："蒸馏产物必带 confidence + supporting evidence"——边须带证据与置信度，
  不是猜测直写。
- 2606.04329 判据 1/2：写入权威三分 + provenance 只写不读的防御口径——新边类型须在
  权威映射里有位置（推断类），否则又落 unknown 被 safe 过滤（R4b 同型教训）。

**改动**：
1. 新增确定性边生成器（纯函数，`taxonomy.py` 或独立 `edge_gen.py`）：内容含果因标记词
   （"因为/所以/导致/引发/源于"及英文 because/leads_to 等，词表与 `causal.py` 预留六词双向对齐）
   → 生成 `causes` 边（A→B），`derived_from` 既有边不动；置信度按标记词强度分档，
   source type=`edge_inference`（须先入 `_INFERRED_TYPES`，rules.py）。
2. 槽 `causal_edge_gen` 默认关；关时 refs 写入面逐字现行三词。
3. RED 夹具：含标记词的两条 → refs 多一条 causes 边且权威 inferred（过 safe 过滤）；
   无标记词 → 零新边；槽关 → 零新边。

**回滚**：关槽零新边生成（历史边按 relation=causes 可批量删）。

## W4 — procedural 数据层：轨迹蒸馏落条（总账 #4）

**问题锚点**：kind=procedural 条 0；network 列 procedural 75 只是分类标签。
进程内虽有 `classify_skill_kind`（skills.py），但无"轨迹→程序条"的写入路径。

**判据**（本地卡，已核节号）：
- 2609.21423《DENSE》判据 1/2/4：切分单位="服务于同一目标的连续前缀"；压缩保留三类证据
  （失败路径/可行路径/局部终局）；未决捷径保留"未满足需求+相关观察"不只留失败标签。
- 2609.09153《Procedural Graphs》判据 8：对比高分与低分轨迹提取知识（失败里的重复错误环、
  成功里的多步捷径）；判据 12：拒绝记忆作负证据入库（被拒候选连同编辑/轨迹/验证结果入库存档）。
- 2609.21423 判据 6：评测用配对重跑（固定 agent/任务/预算，同一 τ₀ 只比成功率变化）——
  本包的验收口径同此（同库两臂）。

**改动**：
1. 新增蒸馏器（纯函数 `distill.py`）：输入 = worker 轨迹条序列（episodic 条按 session+时间序），
   按"同一目标连续前缀"切分（规则：同 session 且话题词重叠，前缀增长到证据充分即截）；
   每段产物三路证据齐全才写——成功路径→procedural 条（kind=procedural，
   structured 带 steps/checks/evidence_ids）；失败路径→负证据条（kind=procedural，
   structured.negative 路径标记，进检索时只作避坑提示）；未决→保留"未满足需求+观察"条。
2. 槽 `trajectory_distill` 默认关，预算：每 session 每日上限 N 条（`distill_daily_cap` 默认 20）；
   写路径走 `core.write`，authority 由 source type `distiller` 决定（入 inferred 集）。
3. RED 夹具：同 session 三段轨迹（成功/失败/未决）→ 三类条各 ≥1 且 structured.evidence_ids 非空；
   槽关零写入；超 cap 拒绝并留痕。

**回滚**：关槽零新写；存量按 kind=procedural + source_type=distiller 可批量归档。

## W5 — annotate 字段供给（总账 #7）

**问题锚点**：evidence 恒 `no_evidence_fields`、generative 恒 `no_gist_fields`——
策略在找的字段（items.structured 的 evidence/gist 键）无人写。

**判据**：
- 2605.00073 判据 6/7/8：证据七元组（agent/task/regime/outcome/strength/timestamp/integrity），
  其中 regime 与 strength 是最常缺的两字段（**本地卡原文**）——我们缺的正是这两类供给字段。
- 2607.25380 判据 5："难点不是怎么存，是决定什么值得存"——字段供给须挂在写入面，
  不是在召回时临时拼。

**改动**：
1. 写入面补字段（`api.py write` 路径）：每条新写条的 structured 自动带
   `evidence={task, regime, strength, timestamp}` 四元组子集（strength 序数档 0-3，
   按 authority 映射：direct=3/tool=2/inferred=1/unknown=0——判据 8"strength 是序数，
   只能排序/设阈值不能加权平均"，实现只存不用均值）；`gist` 由内容首句截取（确定性规则 ≤120 字）。
2. 槽 `annotate_fields` 默认关；开时 evidence/generative 两档 degraded 转 None（S4 验收口径转正）。
3. RED 夹具：开槽写一条 → structured.evidence 四键齐 + gist 非空；evidence 档 recall 不再降级；
   槽关逐字现行。

**回滚**：关槽停写新字段（存量字段无害保留）。

## W6 — 死槽留痕 + slot_current（总账 #8/#9）

**问题锚点**：`_slot` 登记只在进程内存（`slots_read`），跨重启即失；50 槽中大半生产从未读真值。
`slot_current`（同槽位版本链查询）在 src 零命中（P0-3 缺口）。

**判据**：
- 2607.25380 判据 10："淘汰/压缩不可逆 ⇒ 需可诊断、可逆"——槽位登记须可诊断落盘；
  [工程] 判据 1"显式的判据是自主性"同理：登记须独立于当前进程生命周期。

**改动**：
1. `dead_slots()` 改为落盘留痕：进程退出/定期把 `slots_read` 并入 `slot_reads.json`
   （纯文件追加，零 schema 变更）；周报（library_health）加 `dead_slots` 段 =
   50 槽全集 − 已读并集，长期从未读的槽进清理候选清单（只登记不自动删）。
2. `slot_current` 实现：`items.slot` 列已存在——查询同 slot 的最新版本（version 最大且未归档），
   `query(slot_current=True)` 时候选按槽位去重只留当前版；槽 `slot_current_enabled` 默认关。
3. RED 夹具：slot_current 开 → 同槽两版本只回最新；关 → 两版都可回（现行）；
   dead_slots 落盘文件存在且含并集增长。

**回滚**：关槽即回现行；留痕文件可删。

## W7 — 名称与文档债（总账 #6/#11/#12）

**问题锚点**：`NETWORKS.experience` 应为 CoALA 的 `working`；social 徽标 408；
PARITY 文档不在发布树。

**判据**：
- 2309.02427 §4.1 四模块原名 working/episodic/semantic/procedural（本地卡已核）——
  改名以论文原名为准，`experience` 是迁移期误名。

**改动**：
1. `taxonomy.py` NETWORKS 四值 `experience→working` + `classify_network` 强信号输出值同步；
   存量数据迁移脚本（`scripts/migrate_network_name.py`，幂等：network='experience'→'working'，
   跑前备份、跑后 `four_network_counts` 对照）；检索过滤层双名兼容一版（读时 experience 也命中 working）。
2. social-preview.png 按 538 重新生成（计数标注与 README 同步）。
3. `MOTHER_MEMORY_PARITY.md` 以历史版为准入库 `docs/`（标注"历史快照，非当前发布口径"）。
4. RED 夹具：改名后新写含强信号词 → network=working；旧值库内条目过滤仍可达（兼容层）；
   counts 对照迁移前后总数不变。

**回滚**：迁移脚本幂等可逆（working→experience 反向脚本同仓）；徽标/PARITY 纯文档无回滚需求。

---

## 执行序与依赖

```
W2（低风险先行）→ W5 → W3 → W6 → W4 → W1 → W7
```
- W2/W5/W3/W6 互不依赖，可任意序；W1 触 Store 核心放后（全量回归兜底 + 灰度两臂）；
  W4 写放大需预算观察，放 W1 前完成观察期；W7 改名触 taxonomy 全链，放最后。
- 每包完成判据：RED 转绿 + 定向回归绿 + 全量绿 + RESULTS 入档段。

## 明确不做（边界）

- 不开 schema flags、不改预注册门阈值、不重选判门通道（#10 另行立项）。
- 不自动路由其余 12 策略（spec §1.3 禁令不变）；W3/W4/W5 新槽默认关。
- 不引入第三方依赖（`dependencies=[]` 保持）；核心不调 LLM/网络（W3/W4 纯规则）。

## 论文依据索引

| 判据 | 出处（本地卡） | 用在 |
|---|---|---|
| 蒸馏产物必带 confidence+evidence | 2604.16839 判据 6 | W3/W4 |
| 写入权威三分 + provenance 只写 | 2606.04329 判据 1/2 | W3 |
| 切分单位/三类证据/配对重跑 | 2609.21423 判据 1/2/6 | W4 |
| 对比轨迹提炼/拒绝记忆负证据 | 2609.09153 判据 8/12/14 | W4 |
| 证据七元组、regime/strength 最常缺、strength 序数 | 2605.00073 判据 6/7/8 | W5 |
| 淘汰不可逆需可诊断可逆 | 2607.25380 判据 10 | W6 |
| working 原名（§4.1） | 2309.02427 | W7 |
| 每线程连接+WAL+busy_timeout | CPython/sqlite3 官方文档（网络源） | W1 |
