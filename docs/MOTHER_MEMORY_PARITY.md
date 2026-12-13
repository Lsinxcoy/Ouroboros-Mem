# 母巢记忆对齐（Ouroboros Mem）

> 状态：16 种召回模式、四套类型轴已落地；旧 `query()` 仍是默认语义。
> 本文件只记录**实际实现**与**可复核数据**，不把“有代码”写成“有效果”。
> ⚠️ 历史快照：本文取自提交 `454767b`（2026-12-04），为发布树补入；四系值域自 W7 起
> 为 working/semantic/procedural/episodic（experience 已改名，见 taxonomy）。

## 1. 四套类型轴

| 轴 | 值 | 落地位置 |
|---|---|---|
| NodeType | 13：fact / rule / goal / episode / concept / entity / relation / procedure / paper / project / pattern / hypothesis / punishment | `items.node_type`、`chunks.node_type`、`src/ouroboros_mem/taxonomy.py` |
| MemoryType | 5：procedural / critical / core / normal / background | 同上 |
| Network | 4：experience / semantic / procedural / episodic | 同上 |
| MemoryTier | 8：raw / working / short_term / long_term / semantic / episodic / procedural / archive | 同上 |

`KIND_MAP` 只做默认落点，不扩 `kind`（旧 5 kind 仍是主键语义）：

```
episodic   -> episode,   normal,     episodic,   episodic
semantic   -> fact,      core,       semantic,   semantic
procedural -> procedure, procedural, procedural, procedural
reflective -> concept,   core,       semantic,   semantic
metric     -> fact,      normal,     semantic,   long_term
```

`reflective` / `metric` 不在 13 NodeType 白名单，分别退化为 `concept` / `fact`；原始区分仍由 `kind` 保存。`memory_tier`(8) 与旧 `items.tier`(3) 分离；旧 `tier` 继续负责归档。

## 2. 写入/迁移

- `MemoryCore.write(..., node_type=, memory_type=, network=, memory_tier=)` 追加四个**仅关键字**参数；显式值优先，否则 `resolve_taxonomy()` 用确定性规则分类。
- 老库迁移在 `Store._ensure_columns()` 中 `ALTER TABLE ADD COLUMN`，不丢行、不重建表；索引在加列之后创建。
- `query(filters={...})` 支持四轴单值或列表匹配，与旧 `kind` / `tier` / `source_type` 过滤并存。

## 3. 召回契约与模式

`MemoryCore.recall(q="", k=8, mode=None, **kwargs) -> RecallResult`：

- 有 `q` 默认 `by_query`，无 `q` 默认 `global`；
- 未注册/未知 mode 抛 `InvalidPayload`（调用方编程错误）；
- 策略内部异常一律 **fail-open** 回旧 `core.query()`，`meta["degraded"]=True` 并带 `error`；
- `RecallResult(hits, meta, text)`；`meta["routes"]` 记录每路 `candidates/selected/unique/top1_in_final`。

| mode | 实现 | 行为 |
|---|---|---|
| `global` | `recall/global_recall.py` | 5 路（active/long_term/short_term/concept/recent）RRF，默认权重 `3/1/1/1/1` |
| `by_query` | `recall/by_query.py` | FTS5 + bigram 两路 RRF；FTS5 不可用降 BM25；无词法命中回 `global` |
| `memory_v2` | `recall/memory_v2.py` | facade 风格包装：有 q 走 by_query，无 q 走 global |
| `hela` | `recall/hela.py` | 只读沿 `refs` 图 hop 扩展，不写边 |
| `decay` | `recall/decay.py` | 按 5 类型 Weibull 权重重排 |
| `adaptive` | `recall/adaptive.py` | QueryIntent（procedural/temporal/causal/factual）重排 |
| `diverse` | `recall/diverse.py` | DPP 组内重排；先放宽候选池，不提前截 k |
| `causal` | `recall/causal.py` | 只沿 `causes/caused_by/leads_to/...` 关系链扩展 |
| `confident` | `recall/confident.py` | 0.9/0.7/0.4 四级标签；低于 0.4 为 `abstain` |
| `beam` | `recall/beam.py` | 0.5 词法 + 0.3 FTS + 0.2 importance；`meta["proxy"]=True`（无 embedding） |
| `state_grounded` | `recall/state_grounded.py` | session working_state 过滤/加权 |
| `generative` | `recall/generative.py` | 只拼已有 `structured.gist`，`llm_calls=0` |
| `evidence` | `recall/evidence.py` | 只追加 `evidence_ids` / `negative_evidence` |
| `goal_directed` | `recall/goal_directed.py` | 按 `structured.goal` 过滤/加权 |
| `iterative` | `recall/iterative.py` | 首轮种子 → 确定性 term expansion；`budget` 封顶 |
| `four_network` | `recall/four_network.py` | experience/semantic/procedural/episodic 四网分层 RRF |

`recall/__init__.py` 导入即注册全部 16 个策略，避免 MCP 路径因未注册而静默 fail-open 到旧 query。

## 4. 论文锚与 0 卡清单

### 有卡/可指认

- `2606.06473`：`Hybrid retrieval. Records are retrieved via a combination of lexical keyword matching and FAISS [35]- based semantic search, fused through Reciprocal Rank Fusion (RRF)` → `by_query` 的 FTS+bigram RRF（本仓无 FAISS，用 bigram/BM25 代理）。
- `2304.03442`：`we normalize the recency, relevance, and importance scores to the range of[0, 1] using minmax scaling`；`A plan includes a location, a starting time, and a duration` → `global` 三分数归一 + `goal`/`state` 字段。
- `2601.18642`：`We model memory decay using differential exponential functions ... consistent with Ebbinghaus’s forgetting curve`；`dual-layer architecture` → `decay` 的 5 类型 Weibull。
- `2604.16839`：`Conversation turns are stored as nodes in a weighted graph`；`sleepbased consolidation ... Hebbian Distillation` → `hela` 只读图 hop；消融数字 `34.74% → 29.87%`、`36.04% → 30.17%` 只作背景，不冒充本仓实测。
- `2606.11680`：`memory construction and memory retrieval operate at fundamentally different temporal and functional scales`；结构信号 directory/temporal/provenance → 四轴列与视图。
- `2602.00415`：`Memories that violate the query constraints are assigned slog = −1 and are ranked below logically compatible memories regardless of semantic similarity` → 旧 query 的约束优先排序（既有实现）。
- `2611.21478`：`Jetriever is a complete-reranking design: it makes N independent Jev decisions for N candidates` → `diverse`/`beam` 先放宽候选，不提前截 k。
- `2608.24876`：`the current working state guides skill invocation, while execution evidence controls the next state update` → `state_grounded` + `working_state`。
- `2606.20475`：`ground user-perceived "optimization suggestions" into addressable atomic operations (ops) with invariant identity across batches` → evidence/ops 的稳定 id 思路。
- `2606.26806`：`the model computes a surprise score st from token negative log-likelihood and a valence score vt from embedding similarity` → 仅作为未来 surprise 机制来源；本波未实现。
- `2603.11768`：`consolidation and forgetting, analogous to biological processes` → 衰减/巩固边界说明。
- DPP：`E:/paper/fulltext/2601.00003.txt` 第 29 行 `To select a diverse subset of logical inferences R⊂R_c, we utilize the Determinantal Point Process algorithm [29]`；kernel 对角=relevance、非对角=冗余（**fulltext**，非 evidence card）。

### 0 卡 / 工程判断

- 13 NodeType 精确清单：来自母巢 `foundation/schema.py`，本仓直接固化；无 paper card。
- 4-network split / `four_network` 分层：工程判断（母巢生产结构），无 paper card。
- `adaptive` 的 QueryIntent 正则与权重：工程判断，无 paper card。
- `causal` 的 causal relation 白名单：工程判断，无 paper card。
- `beam` 的 0.5/0.3/0.2 权重：工程判断；`2601.00290` 是协议 Beam Search，不是记忆召回。
- `confident` 的 0.9/0.7/0.4 阈值：工程判断，无 paper card。
- `generative` 的 `structured.gist`：0 卡（本轮未找到 gist-memory card）。
- query expansion 二跳/多跳：0 卡；`2611.21478` 反而警告“no finite list of query expansions”，所以 `iterative` 用确定性 IDF 规则且封顶 budget。

## 5. A/B 与默认裁决

`src/ouroboros_mem/eval.py::run_recall_ab` 在同一批 case 上比较旧 `query` 与各 mode；**只出数据，不改默认**。

20 条合成 case（每条查询唯一标记，`query` 基线 top1=0.95）实测：

| mode | top1 | delta | median latency ms |
|---|---:|---:|---:|
| by_query | 0.95 | 0.00 | 9.7 |
| beam | 0.95 | 0.00 | 9.9 |
| state_grounded | 0.95 | 0.00 | 9.4 |
| global | 0.05 | -0.90 | 0.7 |
| four_network | 0.05 | -0.90 | 1.9 |

`global`/`four_network` 是无 query 语义的分层视图，不应拿“唯一标记 top1”评判；这张表说明的是**默认不切换**：`changed_default=false`、`decision=keep-default`。任何 mode 要改默认，必须先有真实业务 case 的 A/B 数据和人工裁决。

## 6. 边界

- 零第三方依赖：stdlib + sqlite3；无 numpy/faiss/jieba/rank_bm25。
- 旧 `query()` 默认参数、排序、返回类型不变；新参数只追加。
- 不把 13 NodeType 扩成 13 `kind`；不搬母巢 63 模块；不调用 LLM。
- `memory_tier` 不参与 `items.tier` 归档逻辑。
- 所有新 mode 只在显式 `recall(mode=...)` 时启用；默认 `query` 不动。
