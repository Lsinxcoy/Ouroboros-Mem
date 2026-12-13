<div align="center">
  <img src="assets/hero.svg" alt="Ouroboros Mem — 为需要记住的智能体提供受治理的记忆" width="100%">
</div>

<div align="center">

**为需要长期记住事情的智能体，提供受治理的记忆核心。**

[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-5EEAD4?style=flat-square&labelColor=0B1422)](https://www.python.org/)
[![零运行时依赖](https://img.shields.io/badge/runtime%20deps-0-A78BFA?style=flat-square&labelColor=0B1422)](#设计不变量)
[![测试](https://img.shields.io/badge/tests-506%20passing-34D399?style=flat-square&labelColor=0B1422)](#开发)
[![CI](https://github.com/Lsinxcoy/Ouroboros-Mem/actions/workflows/tests.yml/badge.svg)](https://github.com/Lsinxcoy/Ouroboros-Mem/actions/workflows/tests.yml)
[![许可证](https://img.shields.io/badge/license-MIT-34D399?style=flat-square&labelColor=0B1422)](LICENSE)
[![MCP](https://img.shields.io/badge/MCP-stdio-60A5FA?style=flat-square&labelColor=0B1422)](#mcp-server)
[![SQLite](https://img.shields.io/badge/storage-SQLite-FBBF24?style=flat-square&labelColor=0B1422)](#架构)

[English](README.md) · [中文](README.zh-CN.md) · [设计](docs/DESIGN.md) · [基准报告](docs/BENCH_REPORT.md)

</div>

---

## 记忆不是向量桶

大多数“智能体记忆”项目从 embedding 开始，也停在 embedding。Ouroboros Mem
先解决让记忆能长期使用的部分：

- **什么能写进来** — 通道信任、派生记忆写入门、隔离区。
- **什么可信** — authority、taint、冲突处理、版本链、provenance。
- **什么能被召回** — 确定性排序、上下文预算装配、可测量的召回。
- **什么能留下来** — 受保护的 SELF、偏好/信念状态、生命周期收据。

语义检索是上面的可选层，不是地基。

## 为什么是 Ouroboros Mem

|                     | 常见记忆层                          | Ouroboros Mem                                                   |
| ------------------- | ----------------------------------- | --------------------------------------------------------------- |
| 写入路径            | 全量追加                            | 写入门 + 通道信任 + 隔离                                         |
| 身份                | 再存一行                            | SELF 保护区，只走版本链                                          |
| 冲突                | 后写覆盖                            | authority / taint / 有效期 / supersedes 链                       |
| 检索                | 余弦 top-k                          | 词法 + 向量 + 结构化 + 实体图，RRF 融合                           |
| 测量                | 命中计数                            | 召回事件账、交付归因、heldout 基准门                              |
| 新能力              | 默认开启                            | opt-in、默认关闭、失败回退词法                                    |
| 依赖                | 向量库 + 框架 + 云 SDK              | Python 3.11 stdlib + SQLite                                       |

## 架构

<div align="center">
  <img src="assets/architecture.svg" alt="Ouroboros Mem 架构 — 宿主、核心、存储、接口" width="100%">
</div>

宿主负责理解（embedding、抽取、重排）；核心负责治理与确定性；SQLite 是唯一存储；
接口层通过 MCP、REST、宿主 provider 或只读 dashboard 暴露同一个受治理的库。

## 已实现能力

| 层 | 能力 |
| --- | --- |
| **写入治理** | 通道信任上限、派生写入门 `I(U≥τ)×[U×(S+β)]`、隔离收据、程序记忆准入、成功才写方法 |
| **结构与生命周期** | SELF 保护区、偏好/信念计数、层级晋升、gravity 排序、宿主驱动 job pump、dream 巩固、预检索跳过收据 |
| **语义层（opt-in）** | 宿主注入 embedder/extractor、float32 SQLite 向量、混合检索、raw-first 摄入、实体图、证据页 |
| **测量** | 召回事件账、交付/使用归因、检索/写入统计、带 heldout 门的基准适配器 |
| **产品接口** | MCP CRUD/schema/ingest/graph/export、loopback REST、JSONL/Markdown 导出、PII/secret 脱敏 |

每个能力都有消费者、测试、失败语义和回滚。新行为默认关闭，显式开启才生效。

**扩展检索（opt-in，借鉴自 SAG2）。** `query_expanded()` 取首轮命中、派生扩展词、召回新 id 且不改首轮顺序。三个借鉴机制，默认关闭或向后兼容：

- **扩展词加权**（`expand_terms(..., seed_scores=...)`）：SAG2 的 `(1+log tf)·idf·(1+context)·(0.5+0.5·seed/max)`；`seed_scores=None` 时保持旧的 `idf × seed_frequency` 排序。
- **逐词轮询 + 头部保护**：多个扩展词逐条交错取数（热词不能吞掉所有名额），首轮头部标记 `breakdown["protected"]`。
- **opt-in 重排**（`rerank_expanded=True` 或槽位 `expansion_rerank`）：合并池按融合分重排，protected 块钉住为前缀，DPP 多样性仅作用于前 10 名。无二次召回，p95 门口径不变。

纯词法路径（`query(..., relevance_mode="bm25")`，无需 embedder）作为这些通道的诊断对照臂：只测量，不设门。

**效率槽位（opt-in，默认关闭）。** 三个已实测方向：

- `expansion_stats_cache`：指纹失效的 `CorpusStats` 缓存（精确失效；281 条夹具实测 p50 −21%）。
- `expansion_gate`（`{"enabled": true, "top1_min": …, "gap_min": …}`）：仅当首轮头部置信时跳过扩展阶段（特征记入 `breakdown["gate"]` 并写 `expansion.gate` 审计）；基础查询恒执行；不附带拟合权重。
- `parallel_fetch`：预留空转。barrier 启动线程探针实测共享单连接在并发下抛 sqlite3 竞争错误，故在 Store 具备每线程连接前保持禁用（见 `test_parallel_fetch_matches_serial`）。

## 快速开始

```bash
git clone https://github.com/Lsinxcoy/Ouroboros-Mem.git
cd Ouroboros-Mem
python -m pip install -e .
python scripts/smoke.py
```

```python
from ouroboros_mem import MemoryCore

core = MemoryCore("data/memory.db")
core.write("semantic", "用户偏好 Python 类型注解",
           {"type": "interaction", "ref": "user:1", "trust": 0.9})

hits = core.query("Python 类型注解", k=3)
print(hits[0]["item"]["content"])
print(hits[0]["breakdown"])       # relevance / recency / importance / ...
```

### MCP server

```bash
OURO_MEM_DB=data/memory.db python -m ouroboros_mem.mcp_server
```

```jsonc
{
  "mcpServers": {
    "ouroboros-memory": {
      "command": "python",
      "args": ["-m", "ouroboros_mem.mcp_server"],
      "env": {"OURO_MEM_DB": "data/memory.db"}
    }
  }
}
```

工具：`memory_write`、`memory_query`、`memory_recall`、`memory_update`、
`memory_delete`、`memory_list`、`memory_schema`、`memory_ingest`、
`memory_graph`、`memory_export`、`memory_forget`、`memory_stats`，以及
provenance / 机制效果工具。

### REST API

```bash
OURO_MEM_DB=data/memory.db python -m ouroboros_mem.rest --port 8765
```

默认只绑 loopback；非 loopback 必须设置 `OURO_MEM_REST_TOKEN`。

```text
GET    /healthz
GET    /v1/search?q=...
POST   /v1/ingest
POST   /v1/write
GET    /v1/items/{id}
PATCH  /v1/items/{id}
DELETE /v1/items/{id}
GET    /v1/jobs
GET    /v1/schema
GET    /v1/export?format=jsonl|markdown
```

## 设计不变量

1. **零运行时依赖。** Python 3.11 stdlib + `sqlite3`；不依赖向量库、框架或云 SDK。
2. **核心永不调用 LLM 或网络。** embedding、抽取、重排全部由宿主注入；语义层失败一律回退词法。
3. **单写者 + 事务。** 所有写入必须经过 `MemoryCore.write()`；裸 `Store` 没有 writer token 无法写入。
4. **确定性排序。** tie-break 永远是 `score desc, item_id asc`。
5. **新能力默认关闭。** 写入门、job、抽取、向量、页面、融合都由开关控制。
6. **删除需要证据。** 不做年龄淘汰；SELF 永不淘汰；维护决策有收据。
7. **先测量，后能力。** 没有消费者、测试和效果收据的机制不算落地。

## 测量，而非声明

每次召回都会写一条收据：mode、命中、selected_ids、分数、预算丢弃、交付内容是否被使用。
`retrieval_stats()` 在分母为 0 时返回 `None`，不填伪造的 0。

基准适配器在 heldout 上比较 `query()` 与 `query_hybrid_v2()`，门禁是
recall@5 的 95% bootstrap CI 加 p95 延迟。一次使用确定性哈希 embedder 的内部
sanity run 结果：

| baseline recall@5 | hybrid v2 recall@5 | 门禁 |
| ---: | ---: | :--- |
| 0.750 | 0.725 | **不通过** |

因此 hybrid 检索保持 **opt-in**。要切换默认，需要真实 embedding 模型加标准
heldout 集重新评测。见[基准报告](docs/BENCH_REPORT.md)。

## 状态

| 里程碑 | 状态 |
| --- | --- |
| E0 测量 | 已实现 — 召回事件账 + 交付归因 |
| E1 写入治理 | 已实现 — 信任、写入门、隔离、准入、收据 |
| E2 结构与生命周期 | 已实现 — SELF、信念、晋升、job、dream、预检索 |
| E3 语义层 | 已实现 — opt-in 向量、抽取、实体、页面 |
| E4 基准门 | 已实现 — heldout 适配器；默认切换被拒绝 |
| E5 产品接口 | 已实现 — MCP CRUD、REST、导出、脱敏 |
| E6 真实 embedding 基准 | 已实现 — LoCoMo recall@5 +18.8，p95 门通过（1.97×）；10% 灰度中 |
| E6.2 Schema-Mem 机制借鉴 | 已实现 — 事实单元、可审计链接、可选检索通道、版本化更新、消融 harness；默认关闭 |

暂未包含：多租户 ACL、多模态、dashboard 图页面。

## 文档

- [设计](docs/DESIGN.md)
- [语义层架构](docs/MEMORY_INTELLIGENCE_ARCHITECTURE.md)
- [基准报告](docs/BENCH_REPORT.md)
- [E6 真实语义评测设计](docs/E6_REAL_EMBEDDING_BENCH.md)
- [E6 真实评测结果](docs/E6_RESULTS.md)
- [Hermes provider runbook](docs/HERMES_MEMORY_PROVIDER_RUNBOOK.md)
- [边界方案](docs/BOUNDARY_PAPER_SOLUTIONS.md)
- [强化路线图](docs/ENHANCEMENT_ROADMAP.md)

## 开发

```bash
PYTHONPATH="src;.;integrations" python -m pytest tests -q
```

Windows 下用 `;` 分隔（不是 `:`），并带上 `.` 与 `integrations`：
测试会导入 `integrations/` 下的宿主适配器，单独 `PYTHONPATH=src` 会在收集期报
`ModuleNotFoundError: integrations`。本地收集数与 CI（3.11/3.12）不一致时以 CI 为准。

并发探针只断言安全不变式（不错数据：完成结果是串行结果全长、无重复的子集，
顺序自由）——不断言错误是否出现、异常类白名单或严格顺序相等，因为时序与失败形态
随运行时负载与 CPython 版本变化。

```text
506 passed, 3 skipped
```

仓库结构：

```text
src/ouroboros_mem/
  api.py              MemoryCore — 唯一写入/查询入口
  store.py            SQLite 存储、writer token、事务
  schema.py           增量 DDL
  rules.py            authority、冲突、衰减、保留
  retrieval.py        确定性排序与 RRF
  measure.py          召回事件账
  writegate.py        通道信任、隔离、派生写入门
  lifecycle.py        gravity、SELF 保护、维护
  jobs.py             幂等 job 队列
  intelligence/       可选 embedder/extractor/vector/entity/page 层
  recall/             16 种召回模式
  mcp_server.py       MCP stdio server
  rest.py             loopback REST API
integrations/embeddings/  可选 OpenAI-compatible embedder（宿主侧）
scripts/bench_standard.py 标准 LoCoMo/LongMemEval 基准
tests/                506 项测试
assets/               hero、architecture、social preview
```

## 范围

本仓库只包含记忆核心，不包含任何宿主智能体的运行时、编排、连接器或 UI。
embedding、抽取、重排是宿主的职责；核心保持确定性、本地优先、可审计。

## 许可证

MIT，见 [LICENSE](LICENSE)。
