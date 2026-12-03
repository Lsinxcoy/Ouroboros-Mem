# 残余边界解决方案：从「协议」到「可执行集成」

> 前一轮已落地 3 个边界；本文件解决最后两条**残余边界**。
> 结论先说：它们不是算法缺口，而是**集成/数据缺口**——论文给机制与协议，不替你提供
> replay 执行器和生产轨迹。能落的是「接口 + 证据结构」，不能伪造的是「真实环境/数据」。
>
> **实施状态（2026-12-03）**：A 已落 `procedure_executor.py` + `verify_procedure_with_executor`；
> B 已落 `task_traces` + `record_trace/traces` + `run_depth_five_view`；全量 `132 passed`。
> 宿主仍需提供真实 executor 与生产 trace。

---

## 残余 A：P3-1 没有 replay 执行器

### 现状
`verify_procedure(probes=...)` 已能自动判态，但 `probes` 仍由调用方手工构造；
库本身不知道如何 snapshot / 执行 / 回滚一个任务。

### 论文解法：轨迹重建环境（`2609.04148` Terminal-Universe §3）

论文的核心不是“写一个 executor”，而是把**已有轨迹**变成可恢复环境：

1. **确定性重放**：按轨迹里的动作/命令顺序重放，固定初始工作区与依赖。
2. **agent 补全**：只补“让任务可解”的缺失状态，**不实现任务本身**；补全的界是“可解但不代做”。
3. **充分性过滤**：重建后必须满足
   - Oracle/参考解能通过；
   - **no-op 必须失败**（`2609.04128` 三验证器之一）；
   - 验收测试在 agent 行动**之前**写好；
   - solver 与 verifier/测试脚本隔离；
   - 充分率从 40.2% 过滤到 93.5% 才入评测。
4. 论文实测：同预算下“加环境”+2.8pp，远高于“加查询”+0.6 / “加解”+0.7；
   “模仿源轨迹” 36.7 < 基座 47.0，重解到 52.1 ⇒ **重解 > 模仿**。

### 落到代码

新增 `src/ouroboros_mem/procedure_executor.py`：

```python
class ProcedureExecutor(Protocol):
    def snapshot(self) -> str: ...
    def restore(self, token: str) -> None: ...
    def run(self, procedure: dict, case: dict, *,
            apply: bool = True) -> dict:
        """返回 {success, checkpoints, noop_success, oracle_success,
        tokens, trace_id, verifier_log}"""
```

`MemoryCore.verify_procedure_with_executor(name, executor, cases, ...)`：

- 按 case 类型分组：
  - `source_replay`：原轨迹动作；
  - `near_transfer`：同一失败面的近迁移；
  - `boundary_contrast`：表面相似但不触发；
  - `archived_regression`：此前已通过的任务；
  - `falsification`：专门反例。
- 每组先 `snapshot`，跑 candidate 与 parent（`2611.23651` 父版本对照），再 `restore`；
- 汇总成现有 `probes`，调用 `_procedure_verdict`；
- 任一组 `noop_success` 为真，直接 `environment_insufficient`，不进入 `confirmed`。

### 验证器本身也要可检查（`2610.11464` §3.1–3.3）

- 验证器必须是“算子池 + 逻辑组合”的表达式，禁止黑箱总分；
- 每个算子只认一个失败类别，不认识就 `ABSTAIN`，不得顺手给 PASS；
- 新算子过出生门控（来源簇命中≥50%），长期不触发退役；
- 选择锚定 + 留出集锁定；否则会锁到几乎不触发的检测器并 fail-open。

### 验收
- fake executor：source replay 通过、no-op 失败、regression 通过 → confirmed；
- no-op 成功 → `environment_insufficient`；
- parent 对照发现新回归 → contradicted；
- 所有 probe 有 `trace_id` 与 verifier 表达式。

---

## 残余 B：P3-4 合成基准没有真实任务流

### 现状
`run_depth_suite` 是 3×3×2×2 合成夹具；`run_depth_from_records` 已能接真实 records，
但没有**采集入口**、**快照/回放视图**、**毛修复/毛遗忘分解**，因此还不能证明真实效果。

### 论文解法：五视图评测（`2606.17546` SEAGym）

自演化系统只报最终分会结构性遮蔽四件事；至少五个视图：

| 视图 | 测什么 | 我们的落点 |
|---|---|---|
| update-validation | 固定验证集上的更新收益 | dev 查询准确率 |
| ID | 同分布泛化 | 同 session 新查询 |
| OOD | 跨分布/失败面迁移 | heldout scope / 新任务族 |
| replay | 更新后旧任务是否遗忘 | 旧 trace 重跑 |
| snapshot | 中间代是否回退 | 每代 memory snapshot |

配套判据：
- **毛修复 + 毛遗忘 + 净收益**分开报；遗忘只计负向 `max(0, before − after)`；
- 逐代增量与相对初代增量都报；
- `pass@k` 与 `pass^k` 双报（`2611.01736`），不混淆“能过一次”和“每次都过”；
- 成本按 rollout / update 阶段分开；
- 单源会收敛到基准局部最优，甚至最终崩到 0（SEAGym HLE −22.0）；
- 迁移成立的条件是**失败面相同**，不是任务/模型看起来相似；
- 真实任务流必须来自生产 trace，合成集只能做校准。

### 落到代码

1. `schema.py` 新增 `task_traces` 表：
```
trace_id, ts, session, generation, harness_version, snapshot_id,
query, retrieved_ids, answer, gold, outcome, tokens,
split, relation_type, source, parent_trace
```
2. `MemoryCore.record_trace(trace)` / `traces(split=None, generation=None)`；
   `query_ex` 可选 `trace=True` 自动落一条（默认关，避免污染生产）。
3. `eval.py::run_depth_five_view(records)`：
   - 按 split 算 ID/OOD；
   - 按 generation 算 update-validation / snapshot；
   - 旧 trace 重放算 replay/forgetting；
   - 输出 `gross_fix`、`gross_forget=max(0,...)`、`net`、`pass@k`、`pass^k`、`token_cost`。
4. `run_depth_from_records` 增加 `provenance_required=True`：缺 `trace_id/session/outcome`
   的 records 标 `unverified`，不冒充真实。

### 验收
- 用 2 代、dev/heldout、旧 trace 的合成 records 跑通五视图；
- `gross_forget` 不为负；`net = gross_fix - gross_forget`；
- 缺少真实 trace 时 `synthetic=True` / `human_validated=False`；
- 有生产 trace 时 `synthetic=False`，但只有人工标注后才允许 `human_validated=True`。

---

## 论文没给的部分（必须如实说）

- `2609.04148` 给你**轨迹→环境**的构造法，不提供你的生产环境；宿主要提供 snapshot/restore。
- `2606.17546` 给你**五视图协议**，不提供真实任务数据；真实 trace 只能由你的 agent 运行时采集。
- 因此残余边界的终点不是“再写一个算法”，而是：
  1. 一个 `ProcedureExecutor` 适配器（宿主实现 snapshot/restore/run）；
  2. 一条生产 trace 采集链（query/write/apply 处落 `task_traces`）。

## 落地顺序（建议）

1. **A（P3-1）**：先落 `ProcedureExecutor` 协议 + fake executor 验收 + no-op 门。
   这是安全边界：没有它，probe gate 仍可能被手工 probes 绕过。
2. **B（P3-4）**：落 `task_traces` + 五视图；这决定后续所有“真实效果”声明是否可审计。
3. 最后再接真实环境/生产 trace；没有真实数据之前，报告只能写 `synthetic=True`。

## 主要论文锚

- `2609.04148` §3（Environment Reconstruction / Re-querying / Verification and Filtering）
- `2606.17546`（SEAGym 五视图；update-validation/ID/OOD/replay/snapshot）
- `2610.11464` §3.1–3.3（可检查验证器、ABSTAIN、出生/退役、锚定护栏）
- `2611.23651`（父版本对照、回滚定位、准入验证）
- `2609.04128`（三验证器；no-op 必须失败；pass-rate 门控）
- `2611.01736`（pass@k / pass^k 双报；环境中心）
