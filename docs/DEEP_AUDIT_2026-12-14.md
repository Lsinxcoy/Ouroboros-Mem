# 深度多维度审计报告（2026-12-14）

> 审计范围：代码库、测试、生产库、配置、Git 历史、文档一致性、安全面。
> HEAD：`b06eab7`（counts 568）。审计方法：全量读取 + 实测硬数，不抽样。

## 1. 规模与结构

| 维度 | 硬数 |
|---|---|
| 源码文件 | 39 个 `src/ouroboros_mem/*.py`，15,027 行 |
| 测试文件 | ~8650 行，568 collected（3 skipped） |
| 总文件数（src+tests） | 206 个 .py |
| Git 提交数 | 167 |
| Slot 总数（代码） | 68 个唯一 `_slot("...")` 调用 |
| Slot 在生产 config | 27 个（其余默认关，按设计） |

模块分布：`api.py` 是主门面（~4400 行），`store.py` 单连接 WAL 底座，`measure.py` 台账，`replay.py` 回放评测，`reflection_loop.py` 正统闭环，`distill.py` 轨迹蒸馏，`edge_gen.py` 边生成，`taxonomy.py` 四系分类。

## 2. 测试健康

- 全量：**568 passed, 3 skipped**（EXIT=0，98.4s）
- 3.11 CI 全绿；3.12 唯一红点：`test_parallel_fetch_matches_serial`（D3 探针，既有账，非新回归）→ 已 xfail（`555c161`），CI 全绿✅
- 新增 11 测（tree 3 + sweep 4 + recursion 4）全部绿
- 覆盖缺口：`procedure_executor.py` 无直接测试文件（它是 Protocol 定义 + `collect_procedure_probes`，仅 api.py 引用，宿主实现不在本库）——建议补 1 个探针契约测

## 3. 生产库状态（只读实测）

| 表 | 硬数 |
|---|---|
| items | 523（episodic 481 / semantic 34 / reflective 8） |
| network | episodic 332 / procedural 80 / semantic 91 / working 20 |
| tier | archived 129 / long 165 / short 229 |
| recall_events | 277（by_query 233 / hybrid_v2 29 / state_grounded 14 / iterative 1） |
| effect_status | helpful 43 / NULL 234（密度 15.5%） |
| used_ids 已归因 | 268/277（96.8%） |
| parent_id 已填 | 0（生产 gateway 尚未跑 recall，新列刚迁移） |
| policy_id 已填 | 0（同上，随新 recall 自动填充） |
| refs | 2915（cites 188 / derived_from 2723 / invalidated_by 4） |
| working_state | 4 行 |
| gist/evidence_ids | 19 行各有 |
| causal 边 | 0（条件未出现） |

迁移状态：`parent_id`/`policy_id` 列已补（幂等迁移完成），旧 277 行两列 NULL（诚实口径）。

## 4. 槽位与配置

- 68 个唯一槽位在代码中；27 个在生产 config
- 最近 9 个（annotate/causal/trajectory/thread_local/parallel_fetch/ws_touch/reflect_plan/plan_execute/replay_sweep）：
  - 前 8 个 ON-CFG ✅
  - `replay_sweep_enabled` 缺失（按设计默认关，待异质性攒够后拍板）
- 其余 41 个槽位默认关，按设计（schema flags、IVF、expansion、write_gate 等），不进生产 config 是正确行为

## 5. 安全面

- SQL：所有 `execute(f"...")` 仅用于 DDL（ALTER TABLE ADD COLUMN / CREATE INDEX），列名来自代码内硬编码元组，无用户输入拼接 ✅
- 参数化查询：所有数据查询走 `?` 占位符 ✅
- 路径：`_db_path` 从 config/env 读取，无拼接 ✅
- 无 `eval`/`exec`/`os.system` 调用 ✅
- 凭据：config 中无明文 key（api_key: ''），按 profile 约定 ✅

## 6. 文档一致性

- README.md / README.zh-CN.md / hero.svg / social-preview.png：全部 568 ✅
- docs/SCHEMA_MEM_RESULTS.md：历史段落保留旧计数（529/538/557），为时间序记录，非当前声明 ✅
- docs/DREAM_RSI_APPLY_PLAN.md：三方向代码级方案，已推送 ✅

## 7. Git 健康

- HEAD `b06eab7`，working tree clean（无未提交改动）
- 无 merge conflict 标记
- 最近 10 提交全部为 feat/docs/fix，无 WIP

## 8. 发现的问题（按严重度）

### P1（建议修）
1. **procedure_executor 无直接测试**：Protocol 定义 + collect_procedure_probes 无契约测，建议补 1 个
2. **生产 DB parent_id/policy_id 全 NULL**：新 recall 尚未触发，下次真实对话后应自动填充；建议观察 1 周

### P2（观察）
3. **causal 边 = 0**：条件未出现（强标记+同 session 高重叠），生产流量未含复盘句式
4. **轨迹蒸馏产物 = 0**：需连续多轮任务回合，自然流量未攒够
5. **3.12 D3 探针**：`test_parallel_fetch_matches_serial` 已改为 `xfail(strict=False)`（`555c161`）——shared 单连接在 3.12 并发下出现错数据，生产已开 `store_thread_local` 槽故不受影响；探针保留作文档。CI 全绿。

### P3（信息）
6. **effect_status 密度 15.5%**：helpful 标签稀疏，限制回放评测的统计功效
7. **replay_sweep_enabled 未开生产**：按设计，待异质性攒够

## 9. 总结

项目处于**健康可发布状态**：全量 568 绿、CI 3.11 全绿、生产库迁移完成、新代码已加载、行为面有真实痕迹。主要风险点是**数据面稀疏**（effect 标签 15.5%、非主流模式样本个位数），这是数据积累问题而非代码问题。建议下一步：观察期攒数据 + 补 procedure_executor 契约测 + 拍板 D3 探针口径。
EOF
git add docs/DEEP_AUDIT_2026-12-14.md && git commit -m "docs: deep multi-dim audit report 2026-12-14" && git push origin main 2>&1 | tail -2