# Ouroboros Mem · 设计

## 1. 目标

把 Ouroboros 的**记忆核心**从进化实验仓库中独立出来，做成一个零依赖、可单进程托管、可被任意 agent 通过 MCP 调用的记忆服务。

目标使用者：任意支持 MCP 的 agent。
接入方式：MCP stdio server。

## 2. 边界（硬约束）

- **只包含** `core_memory`：写入治理、冲突/去重、权威三分、污点传播、检索排序、巩固/遗忘/反思、审计。
- **不包含** `core_evolution` / `core_oracle` / `core_empowerment` / `core_genesis`，也不依赖 `substrate`。
- **零第三方依赖**：仅 Python 3.11 标准库 + `sqlite3`。
- The core behavior is preserved from the original prototype; the only changes are the package name and merged error classes (`errors.py`).

来源：an earlier internal prototype；本仓库只保留独立后的记忆核心。

## 3. 目录

```
Ouroboros-Mem/
├── src/ouroboros_mem/
│   ├── api.py          # MemoryCore（唯一对外入口）
│   ├── store.py        # SQLite 存储 + 强制托管写入闸门
│   ├── schema.py       # DDL（items/refs/episodes/chunks/audit）
│   ├── errors.py       # OuroError/Unauthorized/InvalidPayload/UnknownKind
│   ├── guards.py       # 写入分类、信任闸门、安全上下文
│   ├── rules.py        # kind 白名单、冲突、权威、衰减、保留度、遗忘分
│   ├── retrieval.py    # 排序（relevance/recency/importance/结构/冲突）
│   ├── bm25.py         # 词法检索
│   ├── consolidate.py  # 巩固：摘要、窗口、关键句
│   ├── queue.py        # 重要度边界样本队列
│   ├── tools.py        # MemoryTools（agent 侧工具封装）
│   ├── eval.py         # 记忆探针 / Clock
│   └── events.py       # 事件类型常量（可选事件槽）
├── src/ouroboros_mem/mcp_server.py   # MCP stdio server
├── tests/                            # 从源仓库移植的 17 个测试 + MCP 协议测试
├── docs/DESIGN.md                    # 本文件
├── data/                             # 默认数据库目录（gitignore）
└── scripts/smoke.py                  # 端到端冒烟
```

## 4. 数据模型

单个 SQLite 文件，`PRAGMA journal_mode=WAL`：

| 表 | 用途 |
|---|---|
| `items` | 记忆条目：kind/content/structured/source_type/authority/provenance/tainted/trust/tier/importance/confidence/decay/hash/split/有效期/depth |
| `refs` | 条目间关系（derive/cite/supersede…），带权重与有效期 |
| `episodes` / `chunks` | 巩固产生的会话段与摘要块 |
| `audit` | 所有写/归档/清除动作的审计流水 |

关键不变量：

- `ux_items_hash` 唯一：同内容写入合并（不累积重复）。
- `Store.insert` 需要 `writer_token`：裸 `Store(db)` 无法写入，**所有写必须经 `MemoryCore.write()`**（信任闸门、冲突检测、去重、importance、审计都在那里）。
- `split` 在写入时按内容/来源散列自动分到 `dev`/`val`/`heldout`，显式传值优先。

## 5. 对外 API（MemoryCore）

```python
core = MemoryCore(db_path, *, clock=None, event_sink=None,
                  trust_threshold=0.5, config=None)

core.write(kind, content, source, refs=None, importance=None,
           structured=None, compiled_at=None, split=None) -> dict
core.query(q, k=8, filters=None, levels=None, review_budget=3,
           track=True, as_of=None, include_invalid=False,
           expand=0, reserve_slots=None) -> list[dict]
core.forget(policy="retention", dry_run=True) -> dict
core.consolidate(episode_id, window=20, overlap=4) -> dict
core.reflect(trigger, context=None, episode=None) -> dict
core.stats() -> dict
core.audit(since_ts=0.0) -> list[dict]
core.provenance_path(from_id, to_id) -> list[dict]
core.invalidate(item_id) -> dict
```

`source` 必填 `type`/`trust`：`{"type": "interaction|document|tool|inference|...", "trust": 0.0~1.0, "ref": "...", "session": "...", "tool": "...", "parents": [...], "tainted": bool}`。

## 6. MCP 接口

传输：stdio，逐行 JSON-RPC 2.0（MCP 规范）。

工具：

| tool | 参数 | 对应 |
|---|---|---|
| `memory_write` | `kind`, `content`, `source{type,trust,...}`, `importance?`, `structured?`, `split?` | `core.write` |
| `memory_query` | `q`, `k?`, `filters?`, `levels?`, `track?`, `as_of?`, `expand?` | `core.query` |
| `memory_forget` | `policy?`, `dry_run?`（默认 true） | `core.forget` |
| `memory_stats` | — | `core.stats` |
| `memory_audit` | `since_ts?` | `core.audit` |

环境变量：

- `OURO_MEM_DB`：数据库路径，默认 `<repo>/data/memory.db`
- `OURO_TRUST_THRESHOLD`：默认 0.5
- `OURO_MEM_CONFIG`：JSON 字符串，覆盖配置槽位（如 `{"retrieval_levels":"item","purge_after_days":90}`）

## 7. 已知非目标（本版不做）

1. **多租户命名空间**：当前单库单用户；若要多 agent 共用，需要 `agent_id` 维度（DB 分库或 items.namespace 列）。
2. **宿主原生记忆迁移**：宿主自有记忆文件的导入放在接入阶段，不在本仓库内做。
3. **HTTP/常驻服务**：MCP stdio 足够；不提供 daemon。
4. **自动捕获**：本层只提供工具；"每条消息自动落盘"需要宿主插件钩子，属于下一阶段。

## 8. 验收

- 移植测试全绿（源仓库同名测试的等价集合）。
- MCP 协议测试：`initialize` → `tools/list` → `memory_write` → `memory_query` → `memory_stats` 全链路。
- 冒烟：写入 → 查询命中 → 重复写入合并 → 遗忘 dry-run 不删数据。

## 9. Schema-Mem 扩展（默认关闭）

Schema-Mem（`arXiv:2612.03541`）只借机制，不借它的破坏性更新：

- `items.schema_unit=1` 是事实单元标记；内容仍是普通 item，复用 valid time、
  provenance、版本账本和检索。
- `schema_links` 是独立可审计边表；`from_item_id` → `to_item_id` 的链接由宿主
  LLM 提议，core 做 confidence/scope/cap/active 校验。
- `schema_retrieval_enabled=False` 时 `query_hybrid_v2` 不增加 `schema` channel；
  开启后才参与 RRF。
- `schema_update_enabled` 只允许 versioned successor：旧条 `content` 不变，
  `valid_to` 关闭，新条写 `supersedes` / `updates`；禁止原地 `UPDATE content`。
- 所有 schema flag 默认 false；没有 heldout gate 不改变默认。
