# Ouroboros Mem 语义智能层架构方案

> 状态：**Proposed / 不改代码**
> 日期：2026-12-04
> 目标：在不破坏“零依赖默认、单写者、可审计治理”的前提下，为 Ouroboros Mem 增加可选的语义检索、记忆抽取、实体图、mental model、异步巩固与标准评测能力。

---

## 0. 目标与非目标

### 目标

1. 让检索从“词法匹配”升级为“词法 + 向量 + 结构化 + 实体图”的混合检索。
2. 让写入从“原文入库”升级为“原始 turn + 抽取候选”的双层写入。
3. 让记忆从“条目集合”长出“实体关系 + profile / mental model 页面”。
4. 让巩固/反思/索引重建从请求路径移到可调度的 job。
5. 用标准基准和 heldout 证明每一步改进，不用合成 case 自证。
6. 所有新增能力**默认关闭**；关闭时行为与当前版本逐字节一致。

### 非目标（本阶段不做）

- 不做云端托管、多租户 SaaS、100 个连接器。
- 不替换 SQLite；不引入必须安装的向量数据库。
- 不在 `MemoryCore` 内直接调用 LLM 或网络。
- 不做大规模 Web UI；现有三版只读 dashboard 保留。
- 不做全量本体/自定义 schema；先固定最小实体/关系词表。
- 不为了“像 mem0”接 20 个向量库。

---

## 1. 设计不变量（硬约束）

| ID | 不变量 | 验收方式 |
|---|---|---|
| I1 | `intelligence.enabled=False` 时，`write/query/recall/provider` 行为与当前版本一致 | 现有 193 tests 全绿；固定 DB 快照输出 diff 为空 |
| I2 | 核心不调用 LLM/网络；embedding/extractor/reranker 全部由宿主注入 | `src/` 中无 `requests/openai/http` 调用；fake provider 可跑 |
| I3 | 所有新写入必须经过 `MemoryCore.write()` 与事务；禁止旁路 `Store.insert` | 新增测试：伪造 extractor 直接写 Store 必须被 writer token 拒绝 |
| I4 | 抽取结果不得抬高 authority/trust；taint 必须继承 | 抽取候选的 `authority` 只能是 `inferred`；`trust <= min(source_trust, cap)` |
| I5 | 语义层任何失败都 fail-open 到词法结果；`prefetch` 不抛异常 | 注入 embedder timeout / 空向量 / 维度错误，查询仍返回词法结果 |
| I6 | 新增表只做 additive migration，不删除/重命名现有列 | 老 DB 打开、写入、查询、回滚测试 |
| I7 | 同一状态同一查询结果确定；排序 tie-break 固定为 `score desc, item_id asc` | 重复查询 100 次结果集合与顺序一致 |
| I8 | 不复制 AGPL/NOASSERTION 代码；只实现机制 | 依赖清单与许可证审计 |

---

## 2. 目标架构

```text
Hermes Host
  └─ MemoryProvider
       ├─ prefetch(query) ──> HybridRetriever v2
       │                       ├─ Lexical (FTS5/BM25/bigram)
       │                       ├─ Vector (optional)
       │                       ├─ Structured exact
       │                       └─ Entity graph expansion
       ├─ sync_turn(turn) ──> Ingestor
       │                       ├─ raw turn -> items(episodic, raw)
       │                       └─ extractor -> candidates -> MemoryCore.write
       └─ maintenance(budget_ms) -> JobPump
                                   ├─ extract_turn
                                   ├─ embed_item
                                   ├─ rebuild_page
                                   └─ consolidate/reflect

MemoryCore (governance, deterministic)
  └─ Store (SQLite WAL, writer token, transactions)
       ├─ items / chunks / refs / episodes
       ├─ item_vectors        (optional)
       ├─ entities / entity_mentions / entity_relations
       ├─ jobs / ingest_runs
       └─ audit / provenance / mechanism_effects
```

### 分层原则

- **Core 层**：只做校验、信任、冲突、版本、provenance、审计、确定性排序。
- **Intelligence 层**：只做“生成候选/向量/页面”，不直接写库，不决定信任。
- **Host 层**：提供 LLM、embedding、连接器、调度；可替换、可关闭。
- **Storage 层**：仍是唯一写入口；新表与旧表在同一 SQLite 文件。

---

## 3. 核心契约

### 3.1 Embedder

```python
class Embedder(Protocol):
    spec: "EmbeddingSpec"          # model_id, dim, normalize
    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...
```

- `model_id` 必须稳定（例如 `text-embedding-3-small` / 本地模型名 + 版本）。
- 维度必须与 `spec.dim` 一致；NaN/Inf/全零向量直接拒绝。
- 向量归一化由实现负责；核心只校验。
- 同一 DB 中可以存在多个模型向量，但**查询只比较同一 `model_id`**，不混合。

### 3.2 VectorIndex

```python
class VectorIndex(Protocol):
    def upsert(self, item_id: str, vector: list[float], *,
               model_id: str, content_hash: str, ts: float) -> None: ...
    def remove(self, item_id: str) -> None: ...
    def search(self, vector: list[float], *, k: int, model_id: str,
               allowed_item_ids: set[str] | None = None) -> list["VectorHit"]: ...
    def rebuild(self, items: Iterable[tuple[str, str, str]]) -> None: ...
```

实现三档，按配置选择：

| backend | 依赖 | 适用规模 | 说明 |
|---|---|---|---|
| `none` | 无 | 默认 | 完全关闭，不建向量 |
| `sqlite_bruteforce` | 纯 stdlib | <= 20k items | `item_vectors` 存 float32 BLOB，Python 余弦；实现最简单、可审计 |
| `sqlite_vec` | 可选 sqlite-vec 扩展 | 20k–500k | 扩展存在才启用；不存在自动降级 |
| `external` | 宿主提供 | 更大 | Qdrant/LanceDB/pgvector 等，由宿主注入 |

**推荐先做 `sqlite_bruteforce`，不要一上来接扩展。** 它保持零依赖，且能在 20k 内给出可信基线；超过阈值再考虑 `sqlite_vec`/external。

### 3.3 Extractor

```python
@dataclass(frozen=True)
class EntityCandidate:
    name: str
    entity_type: str = "unknown"
    aliases: tuple[str, ...] = ()
    span_start: int | None = None
    span_end: int | None = None

@dataclass(frozen=True)
class RelationCandidate:
    from_name: str
    to_name: str
    relation: str
    confidence: float = 0.5
    valid_from: float | None = None
    valid_to: float | None = None

@dataclass(frozen=True)
class MemoryCandidate:
    kind: str                       # semantic | procedural | reflective | metric
    content: str
    evidence: str                   # 原文逐字片段，必填
    confidence: float
    structured: dict | None = None
    entities: tuple[EntityCandidate, ...] = ()
    relations: tuple[RelationCandidate, ...] = ()
    valid_from: float | None = None
    valid_to: float | None = None
    source_span: tuple[int, int] | None = None

class Extractor(Protocol):
    model_id: str
    prompt_version: str
    def extract(self, turn: "IngestTurn") -> list[MemoryCandidate]: ...
```

**校验规则（核心侧，绝不信任 extractor）：**

- `evidence` 必须能在 raw turn 中逐字找到；找不到 → 拒绝。
- `confidence < extraction.min_confidence` → 拒绝。
- `kind` 不在 `VALID_KINDS`、taxonomy 非法 → 拒绝。
- `content` 长度不在 `[4, extraction.max_content_chars]` → 拒绝。
- 单 turn 候选数超过 `max_candidates_per_turn` → 截断并记录。
- 命中 secret/PII 规则 → 拒绝或 redact 后写入。
- 候选的 `authority` 固定 `inferred`；`source_trust = min(raw_trust, extraction.trust_cap)`。
- raw turn 若 `tainted=1`，所有候选 `tainted=1`。

### 3.4 Reranker

```python
class Reranker(Protocol):
    def rerank(self, query: str, hits: list[dict], *, k: int) -> list[dict]: ...
```

- 默认 `None`，不改变现有排序。
- 可选 cross-encoder；只在 hybrid v2 开启时使用。
- 超时/异常 → 返回原排序，不抛。

### 3.5 Job

```python
@dataclass(frozen=True)
class Job:
    id: str
    kind: str                  # extract_turn | embed_item | rebuild_page | consolidate | reflect
    payload: dict
    idempotency_key: str
    priority: int = 100
    run_at: float = 0.0
    max_attempts: int = 3
```

- **默认 in-process，host 驱动**：`provider.maintenance(budget_ms=50)` 每次处理少量到期 job；不新开写连接，保持单写者。
- 可选线程/进程 worker 是后续阶段；必须加 DB lock + lease，不得与请求写并发。
- 幂等：`UNIQUE(kind, idempotency_key)`；重复 enqueue 返回已有 job。
- 失败：`attempts += 1`，指数退避写 `run_at`；`last_error` 记录；不静默吞。

---

## 4. 数据模型（additive）

### 4.1 向量表

```sql
CREATE TABLE IF NOT EXISTS item_vectors (
  item_id      TEXT NOT NULL,
  model_id     TEXT NOT NULL,
  dim          INTEGER NOT NULL,
  vector       BLOB NOT NULL,          -- float32 little-endian
  content_hash TEXT NOT NULL,
  created_at   REAL NOT NULL,
  PRIMARY KEY (item_id, model_id)
);
CREATE INDEX IF NOT EXISTS ix_item_vectors_model ON item_vectors(model_id);
```

- `content_hash` 用于失效：item 内容变更后旧向量不再参与查询。
- 删除/失效 item 不物理删向量，查询 JOIN `items` 时过滤；后台 `embed_item` 周期性清理孤儿。
- 不把向量放 JSON；float32 BLOB 体积和速度都更可控。

### 4.2 实体图

```sql
CREATE TABLE IF NOT EXISTS entities (
  id             TEXT PRIMARY KEY,
  canonical_name TEXT NOT NULL,
  entity_type    TEXT NOT NULL DEFAULT 'unknown',
  aliases        TEXT NOT NULL DEFAULT '[]',
  created_at     REAL NOT NULL,
  updated_at     REAL NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_entities_name_type
  ON entities(canonical_name, entity_type);

CREATE TABLE IF NOT EXISTS entity_mentions (
  entity_id  TEXT NOT NULL,
  item_id    TEXT NOT NULL,
  surface    TEXT NOT NULL,
  span_start INTEGER,
  span_end   INTEGER,
  confidence REAL NOT NULL DEFAULT 0.5,
  created_at REAL NOT NULL,
  PRIMARY KEY (entity_id, item_id, surface, span_start)
);
CREATE INDEX IF NOT EXISTS ix_mentions_item ON entity_mentions(item_id);

CREATE TABLE IF NOT EXISTS entity_relations (
  id            TEXT PRIMARY KEY,
  from_entity   TEXT NOT NULL,
  to_entity     TEXT NOT NULL,
  relation      TEXT NOT NULL,
  valid_from    REAL,
  valid_to      REAL,
  asserted_at   REAL NOT NULL,        -- 双时间轴：事件时间 vs 记录时间
  confidence    REAL NOT NULL DEFAULT 0.5,
  source_item_id TEXT,
  provenance    TEXT,
  UNIQUE(from_entity, to_entity, relation, asserted_at)
);
CREATE INDEX IF NOT EXISTS ix_relations_from ON entity_relations(from_entity);
CREATE INDEX IF NOT EXISTS ix_relations_to ON entity_relations(to_entity);
```

- `valid_from/valid_to` = 事件时间；`asserted_at` = 该关系被写入/断言的时间。这样既能查“当时是什么”，也能查“当时我们以为是什么”。
- `refs` 保留为 item→item 的引用/证据边；**不改造 refs**，避免破坏现有图查询。
- 实体归一化先做：小写/去空白/别名表/同 `entity_type` 的 canonical name 合并；不做复杂 ontology。
- 关系词表先固定最小集：`works_at`, `lives_in`, `part_of`, `owns`, `uses`, `depends_on`, `causes`, `related_to`, `precedes`, `contradicts`。未知关系归 `related_to`，不任意发明。

### 4.3 Job 表

```sql
CREATE TABLE IF NOT EXISTS jobs (
  id             TEXT PRIMARY KEY,
  kind           TEXT NOT NULL,
  payload        TEXT NOT NULL DEFAULT '{}',
  status         TEXT NOT NULL DEFAULT 'pending',  -- pending|running|done|failed
  priority       INTEGER NOT NULL DEFAULT 100,
  run_at         REAL NOT NULL,
  attempts       INTEGER NOT NULL DEFAULT 0,
  max_attempts   INTEGER NOT NULL DEFAULT 3,
  lease_until    REAL,
  idempotency_key TEXT,
  last_error     TEXT,
  created_at     REAL NOT NULL,
  updated_at     REAL NOT NULL,
  UNIQUE(kind, idempotency_key)
);
CREATE INDEX IF NOT EXISTS ix_jobs_due ON jobs(status, run_at, priority);
```

### 4.4 摄入运行记录

```sql
CREATE TABLE IF NOT EXISTS ingest_runs (
  id             TEXT PRIMARY KEY,
  turn_hash      TEXT NOT NULL,
  extractor      TEXT NOT NULL,
  model_id       TEXT NOT NULL,
  prompt_version TEXT NOT NULL,
  status         TEXT NOT NULL,        -- ok|partial|failed
  candidates     INTEGER NOT NULL DEFAULT 0,
  written        INTEGER NOT NULL DEFAULT 0,
  merged         INTEGER NOT NULL DEFAULT 0,
  rejected       INTEGER NOT NULL DEFAULT 0,
  detail         TEXT,
  created_at     REAL NOT NULL,
  UNIQUE(turn_hash, extractor, model_id, prompt_version)
);
```

- 用途：幂等、审计、评测“抽取拒绝率”；**不是新的事实来源**。
- 拒绝原因写 `detail`，不静默丢弃。

### 4.5 mental model / profile 页

不新建表，复用 `items`：

```text
kind        = semantic
node_type   = concept
memory_type = core
slot        = page:<page_type>:<topic>
structured  = {
  "page_type": "mental_model" | "profile" | "topic_summary",
  "topic": "...",
  "evidence_ids": ["..."],
  "model_id": "...",
  "prompt_version": "..."
}
```

理由：复用现有版本链、provenance、refs、检索、taint、审计；避免第二套内容存储。
- 生成：host LLM 只负责写 content；core 校验 `evidence_ids` 全部存在且 active。
- 写入时旧页 `invalidate(reason="page_rebuild")`，新页 `valid_from=now`；历史页仍可查。
- 页面 `source_trust = min(evidence source_trust)`；`authority=inferred`；任一 evidence tainted → page tainted。
- 页面是“缓存/视图”，不是真相；证据失效后 job 重建，不能当永久事实。

---

## 5. 关键流程

### 5.1 写入 / 抽取

```text
sync_turn(user, assistant)
  1. raw user/assistant -> write(kind=episodic, memory_tier=raw, authority=direct)
  2. if extractor is None: return（与当前完全一致）
  3. enqueue extract_turn(turn_hash, raw_ids, extractor model/prompt)
  4. job 执行:
       candidates = extractor.extract(turn)
       validate -> reject/redact
       for c in candidates:
          write(kind=c.kind, content=c.content, source={type:"extraction",
                trust:min(raw_trust, cap), authority:"inferred", provenance...})
       record ingest_run
```

关键点：

- **raw 永远先落库**，抽取失败不会丢对话。
- 抽取是“派生记忆”，不是“替代原文”；原文仍可审计。
- 重复 turn 用 `turn_hash + extractor + prompt_version` 幂等；`write` 的 exact hash 再兜底。
- 抽取不在 `prefetch` 路径；可选 inline 只用于测试，不用于生产。

### 5.2 检索 / hybrid v2

```text
query_hybrid_v2(q)
  1. query_vec = embedder.embed([normalize(q)])   # 失败 -> lexical only
  2. lexical  = query(q, k=lexical_k)
  3. vector   = vector_index.search(query_vec, k=vector_k)
  4. structured = 现有 structured exact 通道
  5. graph    = entity_lookup(q) / top hits mentions -> graph_expand(hops<=1)
  6. filter: safe/tainted/scope/as_of/invalidated
  7. RRF fuse(weights = lexical .40 / vector .40 / structured .10 / graph .10)
  8. optional reranker top 32
  9. fill_quota + review_budget + deterministic tie-break
```

- **`query()` 默认路径完全不动**；`query_hybrid_v2` 是新方法。
- `query_hybrid` 保留为“无向量”兼容入口；可以内部调用 v2 但默认禁用。
- 图扩展返回的 item 必须带 `via_entity` / `hop` 证据；不能只给一个分数。
- 向量候选必须 JOIN `items` 后重新做 safe/scope/valid 过滤；不能直接信任向量索引里的过期条目。
- 失败回退：`vector`/`graph`/`rerank` 任一异常 → 记录 `mechanism_effects`，继续用剩余通道。

### 5.3 巩固 / 反思 / 页面

- `consolidate` 仍可同步调用；新增 `job kind=consolidate` 供后台调度。
- `reflect` 生成 mental model 候选时，**必须带 evidence_ids**；没有证据的“洞察”拒绝写入。
- profile 页按 `scope` 生成；跨 scope 不合并，除非显式 `share`。
- 页面重建是幂等 job：同一 `(page_type, topic, evidence_set, model)` 只产生一个 active page。

### 5.4 索引重建

- 启动时若 `intelligence.enabled` 且 `vector_index` 非空：检查 `item_vectors` 缺失/过期，enqueue `embed_item`，不阻塞启动。
- item 内容变更/失效：`content_hash` 不匹配 → 查询跳过；job 重嵌入或清理。
- 全量 rebuild 是显式 CLI/方法，不在每轮请求里做。

---

## 6. API 设计

### 6.1 `MemoryCore` 新增方法（旧方法不变）

```python
def query_hybrid_v2(self, q: str, k: int = 8, *, as_of=None, scope=None,
                    safe: bool = True, weights: dict | None = None,
                    rerank: bool = False) -> list[dict]: ...

def ingest_turn(self, user_text: str | None, assistant_text: str | None, *,
                extractor=None, source=None, session_id=None,
                inline: bool = False) -> dict: ...

def index_items(self, item_ids: list[str] | None = None, *,
                model_id: str | None = None) -> dict: ...

def entity_lookup(self, name: str, *, entity_type: str | None = None,
                  as_of: float | None = None) -> list[dict]: ...

def graph_expand(self, item_ids: list[str], *, hops: int = 1,
                 as_of: float | None = None) -> list[dict]: ...

def rebuild_page(self, page_type: str, topic: str, *,
                 evidence_ids: list[str] | None = None) -> dict: ...
```

### 6.2 Provider

```python
class MemoryProvider:
    def __init__(self, core, *, k=5, session_id=None,
                 extractor=None, use_hybrid_v2=False): ...
    def prefetch(...):  # use_hybrid_v2 ? core.query_hybrid_v2 : core.query
    def sync_turn(...): # extractor ? core.ingest_turn : 现有逻辑
    def maintenance(self, budget_ms=50): # 跑到期 jobs
```

- `use_hybrid_v2=False` 默认；打开后若 embedder 缺失自动退回 `core.query`。
- `sync_turn` 的返回结构保持 `{written, merged, count}`；新增字段只追加，不改变旧键。

### 6.3 MCP / REST

- MCP 增加：`memory_update`、`memory_delete`、`memory_list`、`memory_schema`、`memory_ingest`、`memory_graph`。
- REST 作为可选模块，不在 core；复用 stdlib `http.server` 或宿主框架。
- 最小端点：`POST /v1/ingest`、`GET /v1/search`、`GET /v1/items/{id}`、`PATCH /v1/items/{id}`、`DELETE /v1/items/{id}`、`GET /v1/jobs`、`GET /healthz`。
- 认证/租户是 P2；本地默认只绑 `127.0.0.1`，无 token 不允许公网。

---

## 7. 评测与门禁

### 7.1 数据集

- 先接：LoCoMo、LongMemEval；可选 PersonaMem、BEAM。
- 内部集：现有 `dev/val/heldout` 划分继续用；同一来源分组不得跨 split（现有 `_auto_split` 语义保留）。
- 每个 case：`query`、`gold_answer`、`gold_evidence_ids`、`as_of`、`scope`、`session`。

### 7.2 指标

| 类别 | 指标 |
|---|---|
| 检索 | top1 evidence、recall@5、MRR、abstention precision |
| 抽取 | fact precision/recall/F1、实体 precision/recall、拒绝率 |
| 效率 | context tokens、p50/p95 latency、write amplification、DB bytes |
| 稳定性 | fallback rate、job failure rate、duplicate rate |

### 7.3 门禁

1. `intelligence.enabled=False` 的 193 tests 必须全绿，固定快照 diff 为空。
2. hybrid v2 只有在 heldout 上相对 baseline 有**统计显著改进**才允许进默认；否则保持 opt-in。
3. `p95` 不得超过 baseline 的 2 倍；超出则只保留离线/后台模式。
4. 每次实验写 `mechanism_effects`，记录 `effect`、`pair_id`、`execution_mode`；缺测填 `NULL`，不填 0。
5. 抽取质量未达标前，不自动把 raw turn 替换为抽取结果；raw 始终保留。

---

## 8. 安全 / 隐私

- **Prompt injection**：extractor 的输入永远放在分隔块中；候选 content 不得改变 `authority/trust`；有“忽略以上指令”类内容的候选降级或拒绝。
- **PII/secret**：写入前做保守扫描（API key、私钥、邮箱/手机号可选）；命中即拒绝或 redact，并写 audit。
- **LLM 数据最小化**：默认只把当前 turn + 必要上下文发给宿主 LLM；不把整库、全量历史发给模型。
- **权限**：本地默认 loopback；REST 若开放，必须有 token；租户/ACL 属 P2。
- **可删除**：`forget(policy="purge")` 必须同时清 `item_vectors`、`entity_mentions`、`entity_relations`（按 source_item 级联或标记）；导出/删除要有回执。
- **许可证**：AGPL（Honcho、Basic Memory）与 NOASSERTION（TencentDB、Memori、memU）只借机制，不抄代码；新增依赖需许可证审计。

---

## 9. 分阶段落地

### Phase 0：契约与安全网（不改行为）

- 新增 `intelligence/contracts.py`（Protocol/dataclasses），无 I/O。
- 新增 fake embedder/extractor/vector index 测试。
- 加 I1–I8 的回归测试；现有 193 tests 不动。
- 只建空表与 feature flag，不接任何默认路径。

### Phase 1：向量检索 + 标准评测

- `sqlite_bruteforce` 向量表与 indexer。
- `query_hybrid_v2`（vector + lexical + structured），默认 opt-in。
- benchmark adapter（先 LoCoMo 子集 + 内部 heldout）。
- 产出第一份 baseline 报告；不切默认。

### Phase 2：抽取 + 实体图

- `Extractor` 校验、幂等、ingest_runs。
- `entities/mentions/relations` 表与 entity_lookup/graph_expand。
- 抽取 job + provider 接入；raw 保留。
- 评测：抽取 precision/recall + 幻觉率；不达标不启用。

### Phase 3：页面 + 异步巩固

- mental model/profile 页复用 items；evidence 校验、重建 job。
- host 驱动 `maintenance()`；先不做独立 worker 进程。
- 巩固/反思/索引重建 job 化；幂等与失败重试。

### Phase 4：产品化

- MCP CRUD/schema/ingest/graph 工具。
- REST + OpenAPI + Python/TS SDK。
- JSONL/Markdown 导出、只读模式、PII redaction。
- dashboard 增加只读 graph/page 视图。

### Phase 5：规模与多租户（按产品决定）

- `sqlite_vec`/external vector backend。
- tenant/workspace/peer/ACL；严格 scope 隔离。
- 多模态 artifacts/connectors。
- 压测 10k/100k items + 并发读。

---

## 10. 验收标准

### 不改变默认行为

- `pytest` 193+ passed。
- 关闭 intelligence 时，固定 DB 的 `write/query/prefetch` 输出 hash 与当前一致。
- 老 DB 打开、写入、重启、回滚均无 schema 错误。

### 语义检索

- 同义改写/跨语言 paraphrase case 的 recall@5 高于纯词法 baseline。
- embedder 超时/空向量/维度错误/索引缺失时，查询仍返回词法结果且不抛。
- 同一查询重复 100 次，结果顺序稳定。

### 抽取

- 100% 候选有可定位 evidence；无 evidence 全部拒绝。
- 抽取候选 authority 不高于 `inferred`，taint 继承率 100%。
- 重复 turn 不产生重复 item；`ingest_runs` 幂等。
- 抽取失败时 raw 仍在，`sync_turn` 不抛。

### 图 / 页面

- 实体别名能归一到同一 entity；`as_of` 能过滤未生效/已失效关系。
- 页面只能在 evidence 全部 active 时生成；证据失效后页面标记 stale 并可重建。
- graph_expand 不返回 tainted/quarantined item。

### 评测

- benchmark 报告含 top1/recall@5/MRR/token/p95；可复现。
- 未达 heldout 门槛的机制不得进默认；`mechanism_effects` 有记录。

---

## 11. 风险与开放决策

| 风险 | 缓解 |
|---|---|
| LLM 抽取幻觉 | evidence 必填 + trust cap + 人工确认入口 + heldout 评测 |
| 向量模型漂移 | `model_id` 固定；不同模型不混查；重建 job |
| 索引过期 | `content_hash` 校验；查询 JOIN items；后台清理 |
| 后台任务与请求并发写 | 先 host 驱动单线程；后续 worker 加锁/lease |
| 权重过拟合 | 权重配置化；heldout 只做最终报告 |
| 页面变成“二手真相” | 页面是视图；evidence_ids 可追溯；证据失效即 stale |
| 多租户越权 | P2 再做；先单用户；ACL 未完成不开放 REST |
| 许可证污染 | 只借机制；新增依赖逐个审计 |

### 需要你拍板的 4 件事

1. **定位**：继续 personal/local-first，还是准备做团队产品？这决定 G8（多租户/ACL）是 P1 还是 P3。
2. **Embedding provider**：用哪个模型/维度？建议宿主注入、固定 `model_id`；默认不绑定云厂商。
3. **向量后端**：先 `sqlite_bruteforce`（零依赖、20k 内）还是直接允许 `sqlite-vec` 扩展？
4. **抽取时机**：默认 enqueue（不阻塞回合）还是每轮 inline？建议默认 enqueue，inline 只给测试。

---

## 12. ADR 摘要

- **ADR-1**：Core 保持零依赖；语义能力全部走可选注入。
- **ADR-2**：LLM 只生产候选，不直接写库；写库必须过 `MemoryCore.write`。
- **ADR-3**：`refs` 保留，实体图新增表；不把两种边混成一种。
- **ADR-4**：mental model/profile 复用 `items`，不建第二套内容存储。
- **ADR-5**：后台任务先 host 驱动，不先开独立写进程。
- **ADR-6**：hybrid v2 默认 opt-in；没有 heldout 证据不切默认。
- **ADR-7**：向量先做本地 brute-force，规模证明后再上扩展/外部库。

---

## 13. 一句话

**这不是“给 Ouroboros Mem 加一个向量库”，而是给它加一条可关闭、可审计、可评测的“语义生产线”：宿主负责理解，Core 负责治理，评测负责裁决。**

---

## 14. Schema-Mem borrowing (opt-in)

Schema-Mem (`arXiv:2612.03541`) 的可借机制已作为 E3 语义层的默认关闭扩展落地：

- **事实单元**：普通 `items` + `schema_unit=1`；`structured.schema` 保存
  proposition/keywords/tags；不新增第二套内容存储。
- **事实链接**：独立 `schema_links` 表，带 confidence、reason、evidence、
  model_id、prompt_version、scope、valid_from/valid_to 和 provenance。
- **检索**：`query_hybrid_v2` 可增加第五个 `schema` RRF 通道；默认关闭，
  `schema_retrieval_enabled=False` 时 channel/排序不变。
- **批处理**：`schema_link_turn` / `schema_update_turn` 走现有 job queue；
  宿主通过 `SchemaLinker` / `SchemaUpdater` 协议注入 LLM，core 不 import 网络。
- **更新治理**：绝不 `UPDATE items SET content=...`；新事实写成 successor，
  旧 unit 关闭 `valid_to`，并写 `supersedes` / `updates` 边。Schema-Mem 的
  `update_neighbor` 原地改写被明确拒绝。
- **评测**：schema unit 通过 `structured.source_item_ids` 映射回 raw gold；
  benchmark 用 raw-only baseline DB 与 schema DB 对照，避免 schema unit 命中
  被误算成 false negative。

默认值全部为 false；真实 benchmark 结果未产出前，不切换默认，也不宣称
production benefit。
