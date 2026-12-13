# 全档投产方案（16 策略按层生效，代码级）

> 命题：16 种召回策略按五层语义全部投入生产——不是"16 路并发"，是每层在它该在的位置
> 真的被调用、真的有流量、真的有台账可观测。判定终态一律以 `actual_source` /
> `activation.transform_applied` / `degraded_reason` 为准（F1 三件套），不以改判据救场。
> 纪律不变：槽位默认关、关时逐字现行；schema flags 与预注册门正交不动；
> 灰度每步须有同库对照（开/关两臂）才允许进下一步。

## 0 现状硬数（2026-12-13 晚，生产库只读核）

| 项 | 值 |
|---|---|
| 注册策略 | 16（candidate 4 / view 2 / rerank 6 / annotate 3 / facade 1） |
| 生产台账 mode 分布 | `recall:by_query` 218、`hybrid_v2` 24（其余 14 档零流量） |
| helpful | 24（已过 ≥20 判读门） |
| `by_actual_source` 分布 | `by_query_lexical=20`，其余 223 行 hybrid_v2 路未解析 |
| `working_state` 行数 | **0**（state_grounded 前置条件恒假的根源） |
| refs 边行数 | 1861（causal/hela 可走边非零，缺的是路由不是边） |
| 四档未分流的自动路由触发条件 | 空 q→global、goal→goal_directed、session+ws→state_grounded、词数≥8→iterative、其余→by_query（`api.py:2747-2755`） |

## 1 逐档缺口（四档未投产的真因分层）

| 档 | 层 | 代码就绪？ | 生产缺什么 | 类型 |
|---|---|---|---|---|
| global | view | ✅（G3 空查询视图位 `:391`） | 真实空/空白 query 流量天然稀少 | 触发稀少（无需开发） |
| goal_directed | rerank | ✅（R4b 写 goal 落档 + authority 修复） | R 四槽关着 → `working_state.goal` 恒空 → 永走 `no_goal` | 开关 |
| state_grounded | rerank | ✅（session 过滤 + 1.3 boost 已实现） | `working_state` 表 0 行：provider 只读（`:456`）从不写（写入只在 R3 尾巴且槽关） | 数据路径缺失 |
| iterative | candidate | ✅（指纹缓存 F5 已修） | 触发门 `len(_q.split())>=8`（`api.py:2753`）对中文无空格查询恒不成立 | 口径错误 |

其余 12 档（causal/hela/adaptive/beam/decay/diverse/confident/evidence/generative/
memory_v2/four_network）不在自动路由五档内——按 F9/spec 纪律**不自动路由其余 12 策略**
（注释原文 `api.py:2746`）。它们投产的口径是"显式 mode 可达 + 台账可观测"，不是自动分流。
本方案的"全部"指：**五档自动路由全部分流 + 12 档显式可达且台账留痕**，不改该禁令。

## 2 代码级改动（四步，每步独立可回滚）

### S1 iterative 触发口径修正（`api.py:2753`，一处）

- 现：`elif len(_q.split()) >= 8: mode = "iterative"`
- 改：中英混排口径——英文词数 + 中文 2-gram 数 ≥ 8（与 R1 `_tokens` 同口径，模块内已存在，复用）
  ```python
  elif _long_query(_q):  # 英文词数≥8 或 中文字符数≥16（2-gram≥8 的等价门）
      mode = "iterative"
  ```
  `_long_query` 放 `api.py` 模块级小函数（纯函数、可测），阈值走槽位
  `iterative_long_min` 默认 16（字符）/8（词），槽关时逐字现行（`split()>=8`）。
- RED 夹具：中文长查询（"部署流程必须先停母巢再启动服务然后验证三项检查清单"）→ mode=iterative；
  短查询仍 by_query；槽关时现行行为逐字不变。

### S2 working_state 写入路径补齐（provider `sync_turn`，`integrations/hermes_memory_provider/__init__.py`）

真因：prefetch 读（`:449-462`）、R3 尾巴写冷却戳（`:547-559`），但**正常回合从不建行**。
补一条最小写入（与 R3 同段、回填之后）：
- 每回合 sync_turn 后、写入循环之前：`core.update_working_state(session, goal=<既有或空>, state={...追加 last_turn_at})`
  ——只建行/更新时间戳，不改 goal（goal 只由 R2 计划写，防污染）；新槽位 `ws_touch_on_turn`
  默认关，**本次投产即开此一个槽**（它是 state_grounded 的数据前置，关时 0 行问题复现）。
- RED 夹具：`sync_turn` 两回合后 `get_working_state(session)` 非空且 goal 未被改动；
  关槽时 working_state 逐字不变（空表仍空）。
- 注意：`update_working_state` 签名（`api.py:2729`，goal/stet 必填语义）——写入时 goal 传
  `ws.get("goal")` 保留现值，state 合并而非覆盖（R3 的重读合并教训在案）。

### S3 goal 链通电（开 R 四槽，config 一处 + 无代码）

- `hermes config set memory.ouroboros.reflect_plan_loop true`（透传键，`28a3ff5` 已有）
  + core 侧三槽 `reflect_network_enabled/plan_enabled/plan_execute_enabled` 同开
  ——已核（2026-12-13）：provider 透传列表（`__init__.py:141-142`）含
  `reflect_plan_loop`/`reflect_network_enabled`/`plan_enabled` 三键，
  **独缺 `plan_execute_enabled`**——S3 第一步先给透传列表补此键（RED 夹具断言四键齐全），
  再开槽；键名与 core 槽名同名透传，无展开逻辑（`_slot_config` 显式真值直传）。
- 通电后果：`sync_turn` 尾巴触发 reflect（预算 5/episode 封顶）+ plan 落 `state.plans`
  + goal 写 `working_state.goal` → 下一回合 prefetch 自动路由选中 goal_directed 档
  （`api.py:2748`），R4b 已保证 `matched≥1、transform_applied=True` 可达。
- 灰度门（§3）：先在临时库同库两臂跑通均匀本，再开生产；开后 48h 观察
  reflective 条增量速率、plans 落档率、goal_directed 的 matched 分布。

### S4 12 档显式可达性验收（零代码，只验不改）

- 逐档以显式 mode 调一次（临时库）：causal/hela（1861 边可走性已在库）、
  adaptive/beam/decay/diverse（重排类）、confident/evidence/generative（标注类）、
  memory_v2（facade）、four_network（view，只验 meta `view_only` 契约不验 recall）。
- 每档断言：`actual_source` 非空、`degraded_reason` 在已知枚举内、
  失败 fail-open 回退 query() 不抛。结果入档 RESULTS 为"显式可达性"段（非判门）。

## 3 灰度与回滚序

```
S1（口径）→ S2（数据路径）→ S3（开槽）→ S4（验收）
每步：RED→实现→定向回归→全量→提交→同库两臂对照
回滚：S1 关槽 / S2 关槽 / S3 四键删+重启 / S4 无代码无回滚
```

- S1/S2 新槽默认关，投产时逐个开、每个开后观察一轮台账再开下一个（不并发开三槽）。
- S3 开槽前同库两臂（槽关 vs 槽开）在 gray2 口径（840 items/302 labeled）上比：
  goal_directed 的 `matched>0` 占比、reflective 增量、p50 增量 ≤ 预注册 p95 口径外另报（不混判门）。
- 任一步对照红 → 停该步、入档、回滚该步，不带病进下一步。

## 4 验收总门（全档投产的终态判据）

| 档/层 | 可观察终态 | 取数口径 |
|---|---|---|
| global | 空查询 prefetch 命中行 `mode=global`、meta `view_only=True` | 台账 mode 分布出现 global 行 |
| goal_directed | `matched≥1`、`transform_applied=True`（非 `no_goal`） | 台账 route_stats |
| state_grounded | `state_present=True`、`state_hits≥1`（非 `no_working_state`） | 台账 route_stats |
| iterative | 中文长查询走 iterative 且 `actual_source=iterative_expand` | 台账 + 夹具 |
| 其余 12 档 | 显式调用留痕、degraded 原因在枚举内、fail-open 不抛 | S4 验收段 |
| 全局 | helpful 不降（≥20 维持）、reflective 增量速率在预算内、529+ 全量绿 | 台账累计 |

## 5 不做的事（明示边界）

- 不改预注册门阈值、不开 schema flags、不动 `ivf_nprobe`（与本方案正交）。
- 不自动路由其余 12 策略（spec §1.3 禁令 + `api.py:2746` 注释纪律不变）。
- 不动四个视图/图算法本体（global 五路、four_network 四路、causal/hela 图扩张）——
  只补触发、数据与开关，算法本体零改动由回归测试钉住（516 基线契约组全绿为据）。
- R 四槽开前不写任何生产条（开槽即 S3 的动作本身）。
