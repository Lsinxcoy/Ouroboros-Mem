# Ouroboros Mem 基准报告（E4）

> 日期：2026-12-05
> 数据集：本地开发语料（85 条记录）；本报告只保留聚合指标，不包含记忆原文
> 用例：40 条 heldout（每条取 item 内容前 20 字符为 query，gold = 原 item id）
> 嵌入：`FakeEmbedder(dim=64)`（确定性哈希，用于管线验收，不代表真实语义模型）
> 运行：`core.query()` baseline vs `core.query_hybrid_v2()` experiment，k=5

## 指标

| 指标 | baseline (`query`) | experiment (`query_hybrid_v2`) |
|---|---:|---:|
| top1 | 0.725 | 0.125 |
| recall@5 | 0.750 | 0.725 |
| MRR | 0.7375 | 0.3158 |
| abstention precision | NULL（无用例） | NULL（无用例） |
| context tokens | 275,341 | 107,789 |
| p50 | 78.7 ms | 87.7 ms |
| p95 | 84.9 ms | 98.4 ms |
| DB bytes | 2,617,344 | 2,617,344 |

## 门禁

- `delta recall@5 = -0.025`
- 95% bootstrap CI：`[-0.125, 0.05]`（跨 0）
- `p95 ratio = 1.158`（≤ 2，通过）
- **eligible = false**
- 原因：recall@5 的置信区间跨 0；top1 明显下降

## 裁决

**保持 opt-in，不切换默认。**

理由不是“机制没用”，而是这次实验用的 `FakeEmbedder` 是哈希向量，不具备语义相似性；向量通道在 RRF 中稀释了词法 top1。
在接入真实 embedding（固定 `model_id` + 宿主注入）并用 LoCoMo/LongMemEval 的 heldout 重跑之前，不能把 `query_hybrid_v2` 设成默认。

## 复现

```bash
cd /path/to/Ouroboros-Mem
PYTHONPATH=src python - <<'PY'
# 见 README 与 intelligence/bench.py 的 run/compare/report
PY
```

报告由 `intelligence.bench.run()` / `compare()` / `report()` 生成；`mechanism_effects` 已写入本地测试库，`effect=-0.025`，`execution_mode=benchmark`。
