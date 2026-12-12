# 落地规划：强化方案全量落地（2026-12-12）

> 来源：`docs/STRENGTHENING_PLAN.md`（含 18 条深读完善）。基线 HEAD `fc0162d`（430 passed, 3 skipped）。
> 纪律：逐片 RED→实现→定向回归→提交；新行为默认关、fail-open；不动预注册门阈值与 schema flags 默认值。
> 解释器：`C:/Users/41228/AppData/Local/hermes/hermes-agent/venv/Scripts/python.exe`（pytest 9.1.1），
> 命令统一 `PYTHONPATH="src;.;integrations" python -m pytest tests -q`。

## 片序与范围

| 片 | 内容 | 落点 | 默认 |
|---|---|---|---|
| S1 | 写入门 + provider 三过滤 | `api.py`（slot/判据/audit）、`integrations/hermes_memory_provider/__init__.py`、`src/ouroboros_mem/provider.py` | 槽位默认关 |
| S2 | utility 聚合 + ranking 乘子 + HM 熔断 + 分布直方 | `api.py`（`utility_helpful_rate`、`_utility_melted`、周报函数） | 槽位默认关 |
| S3 | global consume 链核查 + 策略统计面 | `recall/global_recall.py`、`api.py`（`recall_mode_stats`） | 只读测量 |
| S4 | schema 预检探针 | `scripts/schema_preflight.py` | 不开 flags |
| S5 | 库健康：fitness 退休 + nogood + 作用域 + 合并冲突检 + 周报 | `api.py`（`retire_by_fitness`、`consolidate_episodic`）、`scripts/library_health.py` | 槽位默认关 |
| S6 | 测试卫生：STRATEGIES 还原夹具 + 口径文档 | `tests/conftest.py`、README | — |
| S7 | 导出逃生通道 | `api.py`（`export_dump` 只读） | 槽位默认关 |
| S8 | 全量回归 + 文档同步（README 双语 + RESULTS） | — | — |

## S1 写入门（EVAF 双因子 + matched-random）

- 纯函数 `admission_score(surprise, valence, *, k_s=1.0, k_v=10.0, tau_s, tau_v=0.5) -> float`：
  `σ(k_s(s−τ_s))·σ(k_v(v−τ_v))`；任一为 0 整门为 0（乘法）。
- `surprise` = 1 − max bigram Jaccard（对同 slot/kind 最近 K 条，读有效态投影集）。
- `valence` = 任务相关度代理：与同 session 最近一条 user 内容的 bigram 重叠率（0..1），
  无 session 上下文 → 0.5 中性先验（EVAF τ_v=0.5 同源；正文 valence 定义未全，记为工程代理并在 docstring 明示）。
- `tau_s` = 每 session surprise 历史中位数（热身）；历史 <5 条 → 0.5。
- 槽位：`write_admission_enabled`（False）。开时 `g < tau_w(0.5)` 且 novelty 低 → `status="shadow"` + audit `write_shadow`。
- provider 三过滤（空/标点、重复回声 Jaccard>0.9、短回执模式且无完整句）→ 跳过并 `_record` + 不写 audit consume 链（写 metric）。
- matched-random 对照：纯函数 `matched_random_gate(events, n_write, seed)` 同写入次数随机子集；
  判读档 `harmful`：影子期门后指标 < 随机基线 → 熔断关门（slot 自动关闭 + audit `write_gate_harmful`）。
- 证据保全：拒绝/降级条目的原文 + 原因码进 audit，永久可复算。

**测**（`tests/test_write_admission.py` 新）：
1. 双因子乘法：surprise=1,valence=0 → g≈0；双高 → g>0.5。
2. tau_s 中位数自适应：历史分布偏移后阈值跟随。
3. 开槽时低新颖条目进 shadow 且不进默认检索集；关槽时旧行为逐字不变。
4. provider 三过滤夹具（重复回声/空回执/寒暄拒、事实句过）。
5. matched-random：同写入次数下定向门子集 ≠ 纯随机子集（种子确定性），且写入率可测。
6. harmful 熔断：构造门后低于随机 → audit 有 harmful 行且槽位关。

## S2 utility 闭环

- `utility_helpful_rate(item_id) -> float`：utility 侧车按 item 聚合 helpful/(helpful+unhelpful)，
  无记录 → 0.0（冷启动）。
- ranking：slot `utility_in_ranking`（False）：开时 `score *= 1 + 0.3*rate`；`_utility_melted`：
  按 kind 轴拆 helpful，任一轴 HM 为 0（有样本且全 unhelpful）→ 熔断（本轮不加权）+ effect 记录。
- `utility_distribution()`：helpful 率分桶直方（0/.25/.5/.75/1）+ AM/HM 两线，供周报。

**测**（`tests/test_utility闭环.py` 新，文件名 `test_utility_loop.py`）：
1. record_utility 后 rate 可读；未记录 item 为 0。
2. 开槽排序：高 rate 条目分数提升；关槽逐字不变。
3. HM 熔断：某轴全 unhelpful → 乘子不生效且有记录。
4. 分布：AM/HM 与直方同出；空数据不抛错。

## S3 策略统计面

- 核 `global_recall` 是否写 consume 行（读码 + 探针）；不写则补 `event_id` 透传（与 by_query 同修法），
  写则只加断言测试锁死。
- `recall_mode_stats()`：按 mode 出 {n, helpful_rate, am, hm}，只读。

**测**：global 路径 consume 可查（或记录已写证据）；stats 分组计数正确。

## S4 schema 预检

- `scripts/schema_preflight.py`：①端点并发探针（1/3/6 线程 embed p50，>30ms 退出码 2）；②三臂分解（lexical/hybrid-off/hybrid-on，quiet 态）；③输出 JSON。不打开任何 schema flags。

## S5 库健康

- `retire_by_fitness(threshold)`：`fitness=Δhelpful/tokens`；`Pr(f>0|data)` 无数据 → 不退（冷启动豁免）；
  退档同写 nogood 行（`A`=被退 id 集、`scope`=kind+版本、`r`=恢复条件）进 `mechanism_effects`（effect=None，状态进 detail）或 audit；
  恢复查作用域：版本变 → 否决权失效、诊断保留。
- `consolidate_episodic()`：同 session 连续 episodic 合并前检 β<0（bigram 冲突标记）禁止合并；合并写 refs 溯源。
- `scripts/library_health.py`：kind/status/access 分桶 + 峰值/最终规模 + 增长速率，周报落 `docs/`。

**测**（`tests/test_library_health.py`）：无数据不退；有数据退休写 nogood；冲突条目禁合并；恢复查作用域。

## S6 测试卫生

- `tests/conftest.py` autouse fixture：快照/还原 `recall.registry.STRATEGIES`。
- README 注明本机全量命令；并发探针不变式纪律成文（`tests/` 说明或 spec 附录）。

**测**：污染顺序（contract→default）回归绿；全量绿。

## S7 导出

- `export_dump(path, *, include_audit=True)`：items+vectors+audit 只读 dump（JSONL），slot `export_enabled`（False）门控。

**测**：关槽拒绝；开槽导出行数与库一致且不改变库内容（hash 前后比）。

## S8 收尾

- 全量 430+N passed；README 双语计数同步；`SCHEMA_MEM_RESULTS.md` 追加本轮段；
  公开红线 grep（无本机绝对路径/邮箱/代号）；分片提交 + push + CI 双绿。
