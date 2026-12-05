# Ouroboros Mem

> P0–P3 强化已落地；taxonomy axes/16 召回与 MCP `memory_recall` 已落地（见 `legacy-core notes`）。

Ouroboros 的**独立记忆核心**：写入治理、冲突/去重、权威/污点、检索排序、巩固/遗忘/反思、审计。

零第三方依赖（Python 3.11 stdlib + sqlite3），可作为 MCP stdio server 被任意 agent 调用。

## 快速开始

```bash
cd "this repository"
PYTHONPATH=src python scripts/smoke.py
```

```python
from ouroboros_mem import MemoryCore

core = MemoryCore("data/memory.db")
core.write("semantic", "用户偏好 Python 类型注解",
           {"type": "interaction", "ref": "user:1", "trust": 0.9})
hits = core.query("Python 类型注解", k=3)
print(hits[0]["item"]["content"], hits[0]["breakdown"])
```

## MCP server

```bash
PYTHONPATH=src OURO_MEM_DB=data/memory.db \
  python -m ouroboros_mem.mcp_server
```

MiMo Desktop 接入（`~/.config/mimocode/mimocode.jsonc`，新会话生效）：

```jsonc
{
  "mcp": {
    "ouroboros-memory": {
      "type": "local",
      "command": ["$HERMES_HOME/hermes-agent/venv/Scripts/python.exe",
                  "-m", "ouroboros_mem.mcp_server"],
      "environment": {
        "PYTHONPATH": "this repository/src",
        "OURO_MEM_DB": "this repository/data/memory.db"
      },
      "enabled": true
    }
  }
}
```

工具：`memory_write` / `memory_query` / `memory_recall` / `memory_forget` / `memory_stats` / `memory_audit`。

## legacy core记忆对齐

四套类型轴（13 NodeType / 5 MemoryType / 4 Network / 8 MemoryTier）与 16 种召回模式已落在 `src/ouroboros_mem/taxonomy.py`、`src/ouroboros_mem/recall/`；
逐项状态、论文锚/0 卡清单与 A/B 数据见 [legacy-core notes](legacy-core notes)。

## Hermes provider（本机记忆底座）

Hermes 原生 `MemoryProvider` 插件在 `integrations/hermes_memory_provider/`；设计、实施计划与切换 runbook：

- [设计](docs/superpowers/specs/2026-12-03-hermes-memory-provider-design.md)
- [实施计划](docs/superpowers/plans/2026-12-03-hermes-memory-provider.md)
- [切换/回滚 runbook](docs/HERMES_MEMORY_PROVIDER_RUNBOOK.md)

Provider 每个 profile 使用独立 DB：`<hermes_home>/memories/ouroboros_mem.db`；工具名 `ouro_memory_*`。

## 召回测量（E0）

召回事件账与写放大分账，**默认开启、不改变排序**：

- `retrieval_stats()` — `n_retrievals / hit_rate / zero_rate / used_rate / by_mode`；分母为 0 返回 `None`，不填 0。
- `retrieval_events()` — 每条召回的 `query/mode/selected_ids/scores/used_ids/zero_result/dropped`。
- `write_stats()` — raw turn 与派生记忆分账、写入/合并数。
- `assemble_context()` 默认只对真正进入上下文的 id 记 access；`attribute_recall()` 幂等。
- 关闭开关：`MemoryCore(..., config={"recall_events": False})`。

测试：`tests/test_recall_events.py`、`tests/test_access_attribution.py`、
`tests/test_retrieval_stats.py`、`tests/test_write_amplification.py`（20 项）。

## 写入治理（E1）

- **通道信任**：`source_channel` 显式传入才生效；`user_message=0.80`、`tool_output=0.15`、`llm_self_report=0.35`，trust 取 `min(source.trust, channel_cap)`。
- **派生写入门**：`gate_score = I(U≥τ)×[U×(S+β)]`，自适应 `τ`；`write_gate_enabled=false`（默认）时只算 shadow，不拒绝；raw turn 永不门控。
- **技能质量**：`skill_kind=procedural/factual/chat`；`procedural` 默认不进 factual 召回；`skills_admission=false`（默认）时只标注，开启后要求 `steps≥3 + verification + failure_modes`。
- **成功路径**：`record_task_result(..., passed=True, evidence_ids=[...])` 才写方法，标 `m_source=llm_self_report`。
- **维护收据**：`maintain(dry_run=True)` 只出 `KEEP/ARCHIVE/MERGE/DELETE` 决策；DELETE 必须 `access=0 + effect=0 + 非唯一签名 + 非 SELF`；`maintenance_receipts()` 可查。

测试：`tests/test_channel_trust.py`、`tests/test_write_gate.py`、`tests/test_skill_kind.py`、
`tests/test_success_memory.py`、`tests/test_maintenance_receipts.py`（33 项）。

## 结构与生命周期（E2）

- **SELF 保护区**：`node_type=identity` + `protected=1`；只允许用户/维护者通道；只走 `revise_identity()` 版本链；`forget/consolidate/maintain` 全部跳过。
- **偏好/信念**：`observe_preference` 同立场 `support+1`，反立场 `revise_belief()` 关闭旧条、新条带 `supersedes`，`contradict+1`；证据必填。
- **4-tier 晋升 + gravity**：`promote()`（默认按 `working→episodic→semantic→procedural` 阈值，可 `promotion_thresholds` 覆盖）；`query(order="gravity")` 可选，默认排序不变。
- **Job pump**：`jobs` 表 + 幂等键 + lease + 指数退避；`jobs_pump()` 主驱，`jobs_enabled=false` 默认关。
- **Dream cycle**：`dream(dry_run=True)` 默认只出候选；写入只新建、原条目哈希不变，每条候选必须带 `evidence_ids`。
- **Pre-Retrieval**：`prefetch_decision=true` 时问候/闲聊跳过；跳过写 `prefetch.skip` 收据，不污染 hit rate。

测试：`tests/test_self_zone.py`、`tests/test_preference_belief.py`、`tests/test_tier_gravity.py`、
`tests/test_job_pump.py`、`tests/test_dream_cycle.py`、`tests/test_pre_retrieval.py`（28 项）。

## 语义生产线（E3，默认关闭）

- `intelligence/`：`contracts / fakes / vector_index / extractor / entities / pages / ingest`；核心无 LLM/网络调用。
- 注入：`MemoryCore(..., embedder=..., extractor=..., reranker=...)` 或 `bind_intelligence()`。
- 向量：`index_items()` + `SqliteBruteForceIndex`（float32 BLOB，<=20k，零依赖）；`model_id` 隔离，`content_hash` 失效跳过。
- 混合检索：`query_hybrid_v2()` = lexical + vector + structured + entity graph，RRF 权重可配；任一通道失败 fail-open 到词法。
- 抽取：`ingest_turn()` raw 先落库；候选必须 evidence 逐字可定位、confidence 达标、无 secret、authority=inferred、taint 继承；`ingest_runs` 幂等。
- 实体图：`entity_lookup()` / `graph_expand()`；`as_of` 过滤关系有效期，tainted item 不进图扩展。
- 页面：`rebuild_page()` 复用 `items`；证据必须 active；同证据/同内容幂等；证据失效 `page_is_stale()`。
- Provider：`extractor=` 时 `sync_turn` 走 raw-first + extract job；`use_hybrid_v2=True` 时 prefetch 走 v2。

测试：`tests/test_semantic_contracts.py`、`tests/test_vector_index.py`、`tests/test_extractor.py`、
`tests/test_entity_graph.py`、`tests/test_pages.py`、`tests/test_provider_ingest.py`（30 项）。

## 评测与默认裁决（E4）

- `intelligence/bench.py`：`load_cases()`（JSON/JSONL，兼容 LoCoMo/LongMemEval 字段）、`run()`、`compare()`、`report()`。
- 指标：top1 / recall@5 / MRR / abstention precision / context tokens / p50 / p95 / DB bytes；无标签一律 `None`，不填 0。
- 门禁：heldout 上 recall@5 的 95% bootstrap CI 不跨 0，且 p95 ≤ baseline×2；否则保持 opt-in。
- 实跑（local development corpus 40 条 heldout + `FakeEmbedder`）：baseline recall@5 `0.750`，hybrid `0.725`，delta `-0.025`，CI `[-0.125, 0.05]`，p95 ratio `1.158` → **eligible=false**。
- 裁决：**不切换默认**；报告见 `docs/BENCH_REPORT.md`。接真实 embedding 并跑标准 heldout 后才可重评。

测试：`tests/test_benchmark.py`、`tests/test_defaults_unchanged.py`（10 项）。

## 产品化（E5）

- **MCP**：新增 `memory_update / memory_delete / memory_list / memory_schema / memory_ingest / memory_graph / memory_export`；`memory_write` 支持 `redact`。
- **REST**：`src/ouroboros_mem/rest.py`，stdlib `http.server`；默认只绑 `127.0.0.1`，非 loopback 必须有 token。
  - `GET /healthz`、`GET /v1/search`、`POST /v1/ingest`、`POST /v1/write`
  - `GET/PATCH/DELETE /v1/items/{id}`、`GET /v1/jobs`、`GET /v1/schema`、`GET /v1/export`
- **导出**：`export_jsonl()` / `export_markdown()`；JSONL 每行一条，Markdown 按 scope 分组；可选 `redact=True`。
- **脱敏**：`redact.py` 扫描/替换邮箱、手机号、API key、AWS key、私钥块；`scan()` 只回掩码预览。
- **边界**：多租户/ACL、dashboard graph 视图未做；REST 只适合本机/受信网络。

测试：`tests/test_redact.py`、`tests/test_export.py`、`tests/test_mcp_crud.py`、`tests/test_rest_api.py`（19 项）。

## 测试

```bash
PYTHONPATH=src python -m pytest tests -q
```

## 设计与边界

见 [docs/DESIGN.md](docs/DESIGN.md)。本仓库只含记忆核心，不含进化/预言/赋能/创生四核。
