# Dream-RSI 深度运用方案（三方向代码级）

> 依据：arXiv 2609.14858（DeepMind/UMD/UVA，2026-09-14）原文 + 第三方复现数字互证；
> 本地论文库无卡。数字口径：162×/50× 指发现调用数，非墙钟；同质世界回放收益 +0.02%（复现方实测）。
> 全程纪律：新槽默认关、关时逐字现行、fail-open、零新表不变式放宽为"纯增量加列"、核心零 LLM 调用。

## 0. 现状硬数（生产库只读实测，2026-12-14）

- `recall_events` 267 行，`used_ids` 已归因 260 行（97%）；`effect_status` 非空 39 行（helpful，密度 15%）；
- mode 分布：`recall:by_query` 229、`hybrid_v2` 26、`recall:state_grounded` 11、`recall:iterative` 1；
- route_stats 含新三件套（actual_source）42 行；`items` 507 条，network 已全量 working 口径（18 条迁移后）。

## 1. 方向一：台账成树（地基包 TREE）

**要解决什么**：回放需要知道"这次尝试从哪个决策长出来、当时生效的策略是什么"。现有台账无此两列。

### 1.1 schema 增量（两列，纯加列）

`src/ouroboros_mem/schema.py` `recall_events` DDL（161 行起）末尾加：

```sql
parent_id TEXT,   -- 触发本条的计划/尝试 recall_id；无上游为 NULL
policy_id TEXT,   -- 本条生效策略快照串（模式+关键槽位），可回放比对的键
```

存量库迁移走 `store.py:236` 既有先例模式（`PRAGMA table_info` 查列、缺则 `ALTER TABLE ADD COLUMN`），幂等。

### 1.2 写入面（单点）

- `measure.py` `RecallLedger.record()`（:53 签名）加关键字参数 `parent_id: str | None = None, policy_id: str | None = None`；INSERT 列清单与 VALUES 同步加两列（:63-67 语句与 :68-76 参数元组各加一位，尾插不乱序）。
- `api.py` `_record_event`（:3347）是 recall 主路唯一台账入口，加同名两参并透传；`query_hybrid_v2`（:2756 调用点）、`prefetch.skip`（:1682）等其余调用点默认 None 不动。

### 1.3 parent/policy 的取值面（只写不猜）

- `policy_id`：由 api 在 `_record_event` 时刻组装确定性串：
  `mode + "|iter=" + slot(iterative_long_min) + "|auto=" + slot(recall_auto_context)`。
  槽值读现有 `_slot()`，组装为纯函数 `_policy_snapshot(mode)`（置于 api.py `_record_event` 上方），不读环境、不调 LLM。
- `parent_id`：仅两处写入面能诚实给出——(a) `execute_plan` 逐步写入的证据条额外写一条台账？**否**，见下禁止项；
  (b) 方向三落地后，plan 执行期间的 recall 按 `_current_plan_id` 上下文变量（`contextvars`，同 `measure.py:17` 的 `_EVENTS_ON` 已有先例）打标。
  方向一阶段 `parent_id` 恒 NULL，如实报告覆盖率，不伪造血缘。

### 1.4 验收（RED 先行）

`tests/test_recall_tree.py` 三夹具：
1. 新库：`record(..., parent_id="P1", policy_id="by_query|iter=8|auto=1")` 后行值可查回；
2. 旧库：对无新列的存量 schema 打开 core，自动迁移补列且旧行两列 NULL、零错误；
3. 关面：`_record_event` 不传两参时与现行行逐列等值（回归既有 `test_recall_provenance`）。

## 2. 方向二：离线回放评测面（DREAMING 包）

**要解决什么**：在历史台账上对候选策略跑反事实打分——"这次查询若走另一模式，selected/effect 会怎样"，零在线调用。

### 2.1 奖励信号定义（用已有列，不新造标签）

每行台账的回放收益定义为（与 `measure.py` 现有口径对齐，只读计算，不写回）：
`reward = 1.0 if effect_status=='helpful' else 0.0`（effect 缺失行权重 0、不计入分母）；
另报 `used_ratio = |used_ids ∩ selected_ids| / max(k,1)` 作稠密代理（97% 归因行可用）。
两信号并列报告，禁止合并成单一分数叙事（R1 纪律）。

### 2.2 回放引擎（纯函数，零写）

新文件 `src/ouroboros_mem/replay.py`：

```python
def policy_sweep(store, *, since=None, limit=5000) -> dict:
    """读 _recall_ledger 历史行，按 mode 分组聚合 reward/used_ratio，
    返回 {mode: {n, reward_mean, used_ratio_mean, labeled}} + top 策略。"""
```

- 只读 `recall_events`（经 `measure.py` 已有的参数化查询面或直查 store._conn 的 SELECT，照 `api.py:1492` 分组查询口径）；
- 按 `mode`（真实请求模式）与 `policy_id`（方向一新增）双维分组；样本 <20 的组标 `thin=True` 不参与"最优"判定；
- 返回结构含 `by_actual_source` 三件套分布（从 route_stats JSON 解析，解析失败行计入 `unparsed` 单独披露，不静默丢）。

### 2.3 入口与槽控

- 槽 `replay_sweep_enabled` 默认关，关时 `policy_sweep` 直接返回 `{"status": "slot_off"}`（同 `distill.py:71` 先例）；
- api 委托方法 `MemoryCore.replay_sweep()` 同名转发；脚本面 `scripts/replay_report.py` 只读周报（照 `library_health.py` 形态），输出到 stdout，不写库。

### 2.4 验收

`tests/test_replay_sweep.py` 三夹具：
1. 构造台账行：两模式各 20 行（helpful 10/2），top 判定选前者；
2. thin 组（<20 行）不被误判为最优，且 `thin=True` 显式标记；
3. 关槽返回 `slot_off` 且零台账写入（查行数不变）。

## 3. 方向三：闭环上树（RECURSION 包）

**要解决什么**：reflect→plan→execute 的线性链改造成"执行记节点、反思在树上回放、计划即下轮策略"的递归环。

### 3.1 节点化（parent_id 真正写入，只在计划执行面）

- `reflection_loop.py` `execute_plan`（:348）执行期间用 `contextvars` 置 `_current_plan_id = plan 的确定性 id`（`session+plan_index+_reflect_version` 组合，纯函数算出）；
- `measure.py` 的 `record()` 读该上下文变量写入 `parent_id`（与 `_EVENTS_ON` 同 file 同先例，:17 上方加定义）；
- 方向一的恒 NULL 期结束于本包；非计划期 recall 的 parent 仍 NULL（诚实口径，不把"同 session 前一行"冒充父节点）。

### 3.2 反思上树（reflect 消费回放结果）

- `reflect_network`（`reflection_loop.py:113`）在现有四探针后加**第五探针（策略面）**：调方向二的 `policy_sweep` 聚合（样本达标才产条），产出文本形如"近 N 条中 iterative 档 helpful 率 X 优于 by_query 的 Y（样本 n=…）"；
- 第五探针受同一槽 `reflect_network_enabled` 管控（不新增独立开关面），且关时探针 1–4 行为逐字现行；
- 探针写入的 reflective 条在 `structured` 带 `sweep_n` 与两模式样本数（可审计，不靠文本猜数）。

### 3.3 计划即策略（plan 消费回放赢家）

- `plan_from_reflections`（:270）现评估权重 0.5/0.3/0.2 不动；新增一条**候选通道**：当 sweep 判定某模式显著占优（样本≥20 且 reward 差 ≥0.15。这是工程阈值、非论文判据，须在 structured 里标 `threshold_source: "engineering"`），计划 steps 首步追加"切换默认模式至 X（依据 sweep n=…）"的建议条；
- 该建议只写 plan 文本，**不自动改 config/槽位**（部署策略仍走人审+生产 config，与全档投产纪律一致）；`plan_execute_enabled` 关时仅落计划不执行，行为与现行一致。

### 3.4 验收

`tests/test_reflect_sweep_probe.py` 三夹具：
1. 槽开+台账样本达标 → reflective 条含策略面探针且 `structured.sweep_n` 与构造数相等；
2. 槽开+样本不足（thin）→ 不产策略探针、其余四探针照常；
3. 计划通道：sweep 占优时 plan steps 含模式切换建议条且带 `threshold_source` 标记；不占优时 plan 与现行版逐项等值。

## 4. 落地序与总验收

1. **TREE**（schema 两列+迁移+写入面）→ `test_recall_tree` → 全量回归；
2. **DREAMING**（`replay.py`+`replay_sweep`+周报脚本）→ `test_replay_sweep`；
3. **RECURSION**（上下文 parent + 第五探针 + 计划通道）→ `test_reflect_sweep_probe`；
4. 每包独立提交；全量绿后计数同步 + RESULTS 入档 + CI 双矩阵确认（3.12 D3 探针红为既有账，另行拍板）。

## 5. 明确不做（防过度生长）

- 不做策略自动上线（改 config/槽位须人审）；不做新表；不把 used_ratio 冒充 effect 标签；
- `parent_id` 只在计划执行上下文写入，不做 session 级伪血缘；
- 论文的 162× 不进任何验收门：本包验收门是夹具级（top 选对、thin 不误判、关时逐字现行），不承诺真实流量收益——异质性攒够前收益预期按论文同质值（≈0）写明。
