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

## 测试

```bash
PYTHONPATH=src python -m pytest tests -q
```

## 设计与边界

见 [docs/DESIGN.md](docs/DESIGN.md)。本仓库只含记忆核心，不含进化/预言/赋能/创生四核。
