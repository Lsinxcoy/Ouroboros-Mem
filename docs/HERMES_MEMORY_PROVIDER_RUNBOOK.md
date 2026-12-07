# Hermes × Ouroboros Mem 切换与回滚 Runbook

> 适用：把 Hermes 的 `memory.provider` 从旧 provider 切到本机 `ouroboros-mem`。

## 0. 前置条件

- Hermes gateway 已停止或确认可以重启。
- Ouroboros Mem 可被 Hermes 的 Python 导入；推荐在 Hermes venv 中 editable 安装：

```bash
$HERMES_HOME/hermes-agent/venv/Scripts/python.exe -m pip install -e "$REPO"
```

- 先备份 `config.yaml`、`MEMORY.md`、`USER.md`：

```bash
cp "$LOCALAPPDATA/hermes/config.yaml" "$LOCALAPPDATA/hermes/config.yaml.bak.$(date +%s)"
cp "$LOCALAPPDATA/hermes/memories/MEMORY.md" "$LOCALAPPDATA/hermes/memories/MEMORY.md.bak.$(date +%s)"
cp "$LOCALAPPDATA/hermes/memories/USER.md" "$LOCALAPPDATA/hermes/memories/USER.md.bak.$(date +%s)"
```

## 1. 安装插件副本

```bash
cd "$REPO"
python scripts/sync_hermes_provider.py \
  --dest "$LOCALAPPDATA/hermes/plugins/ouroboros-mem"
python scripts/sync_hermes_provider.py \
  --dest "$LOCALAPPDATA/hermes/plugins/ouroboros-mem" --check
```

`--check` 必须返回 `"clean": true`。插件目录只包含 provider 代码与 `plugin.yaml`。

## 2. 迁移旧记忆文件

先干跑，核对 `parsed`：

```bash
python scripts/migrate_hermes_memory.py \
  --hermes-home "$LOCALAPPDATA/hermes" --dry-run
```

确认后执行：

```bash
python scripts/migrate_hermes_memory.py \
  --hermes-home "$LOCALAPPDATA/hermes"
```

预期：
- `parsed` 等于 `MEMORY.md` + `USER.md` 的 entry 数；
- 第一次 `written` 等于 `parsed`；
- 第二次执行 `written: 0`，全部进入 `merged`；
- 原文件仍在，旁边出现 `.bak.<timestamp>`。

## 3. 切换 config.yaml

```yaml
memory:
  provider: ouroboros-mem
  memory_enabled: false
  user_profile_enabled: false
  write_approval: false
```

同时确认：

- `plugins.enabled` 中不再有旧 provider；
- 不添加 `ouroboros-mem` 的 MCP server；MCP 是外部工具面，不作为 provider 主链路。

## 4. 重启 gateway

```bash
hermes gateway restart
hermes gateway status
hermes memory status
```

> 在 Hermes 会话内执行时，`hermes gateway restart` 会被
> `_refuse_from_inside_gateway` 拒绝（防重启循环）。此时在聊天里发 `/restart`：
> 它是 drain-aware 的，等当前回合/后台工作结束后再重启，不会中断正在进行的对话。

`hermes memory status` 应显示 provider `ouroboros-mem` 为 active。

## 5. 验收

1. 发一条带唯一 token 的消息（例如 `记住：验收端口是 18080`）。
2. 下一轮问 `验收端口是多少？`，回复应包含 `18080`。
3. 重启 gateway 后再问一次，仍应命中。
4. 用 provider 工具写入一条 `ouro_memory_write`，再 `ouro_memory_recall` 能查到。
5. `ouro_memory_forget` 后当前召回不再出现该条。
6. 开第二个 profile（或临时 `HERMES_HOME`）验证互相召回不到。

## 6. 回滚

```yaml
memory:
  provider: ""
  memory_enabled: true
  user_profile_enabled: true
```

重启 gateway。`MEMORY.md` / `USER.md` 和 Ouroboros DB 都保留，不删除。

## 7. 故障处理

| 现象 | 处理 |
|---|---|
| provider 未激活 | 检查 `sync --check`、`HERMES_HOME/plugins/ouroboros-mem/__init__.py`、`hermes memory status` |
| `ModuleNotFoundError: ouroboros_mem` | 用 Hermes venv 执行 `pip install -e "$REPO"` |
| `database is locked` | 确认 MCP 没有同时打开可写 DB；provider 是唯一写者 |
| 召回为空 | 先 `ouro_memory_stats`；检查迁移 `parsed`/`written`；检查 query 是否 trivial |
| 记忆串 profile | 检查是否误用模块级 core；每个 profile 应使用 `<hermes_home>/memories/ouroboros_mem.db` |

## 8. 生产观测

provider 在 `<hermes_home>/memories/ouroboros_mem_metrics.jsonl` 追加不包含原文的 JSONL 事件
（`prefetch` / `sync_turn` / `memory_write`）。查询只记录长度与 SHA-256 指纹，不记录原用户
文本、助手文本或召回内容。可用 `OURO_MEM_METRICS` 覆盖路径。

```bash
$HERMES_HOME/hermes-agent/venv/Scripts/python.exe \
  scripts/provider_observability.py --days 7
```

报告字段：

- `prefetch`: 次数、命中/空/跳过/失败、fail-open、命中率、注入字符、p50/p95 延迟
- `sync_turn`: 写入条数、失败数、每轮写入字符；用于观察写放大
- `memory_write`: 工具写/删次数
- `db`: 主库、WAL、SHM 字节数与 `items` 行数

推荐观察窗口至少 7 天；同时记录 `db.rows` 和 `db.bytes` 的趋势，而不只看单次值。

## 9. 可选：hybrid 灰度

E6.1 在 LoCoMo 上通过门禁（recall@5 +18.8，p95 ~1.97×），但生产默认仍应是
lexical。启用前先在目标宿主配置真实 embedder，并从低比例开始：

```yaml
memory:
  ouroboros:
    use_hybrid_v2: true
    hybrid_sample_rate: 0.1   # 10% 查询走 hybrid，其余 lexical
    embed_base_url: http://127.0.0.1:11434/v1
    embed_model: all-minilm
    embed_dim: 384
```

也可用环境变量覆盖：`OURO_MEM_USE_HYBRID_V2`、`OURO_MEM_HYBRID_SAMPLE_RATE`、
`OURO_MEM_EMBED_BASE_URL`、`OURO_MEM_EMBED_MODEL`、`OURO_MEM_EMBED_DIM`、
`OURO_MEM_EMBED_API_KEY`。

- 插件启动时会把已有条目建入向量索引；后续 `sync_turn` / memory_write 只增量索引新条目。
- embedding 失败时 vector channel 被跳过，lexical 始终兜底。
- `provider_observability.py` 的 `prefetch.by_mode` 分别给出 `lexical` 与 `hybrid_v2`
  的命中率和 p95；至少跑 7 天再决定是否提高比例或切默认。
- 回滚：把 `use_hybrid_v2` 设为 `false`（或 `hybrid_sample_rate: 0`），重启 gateway；
  不需要删除 `item_vectors`。
