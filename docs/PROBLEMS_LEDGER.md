# Ouroboros Mem 问题总账（2026-12-13 深夜审计）

> 一次性摊开，不含修复方案（方案等拍板后逐项做）。每条附硬数证据与影响面。
> 口径：生产库只读核 + 仓库静态核 + CI 记录。HEAD `edf80c0`。

## P0 — 正在生效、影响真实判读

### 1. goal_directed / iterative / global 三档仍无生产分流
- 证据：台账 `mode` 分布 `by_query 222 / hybrid_v2 25 / state_grounded 1`；
  goal_directed 0 行、iterative 0 行、global 0 行（route_stats 里 `actual_source`
  只有 `by_query_lexical=25`，其余 224 行 None）。
- 影响：S3b 五键已开、S1 口径已修，但真实分流要等：R2 计划首次落 goal（冷却
  3600s + reflect 链触发）、真实长查询、真实空查询——都是"流量未至"，同库对照已证机制全通。
- 风险点：长时间不分流会被误读为"没生效"——需要一次终验汇报把"机制通/流量未至"分清。

### 2. hybrid_v2 台账旧格式残留 25 行（新三件套未落到这条路）
- 证据：249 行有 route_stats，其中 hybrid_v2 的 25 行是 `weights/channels` 旧 JSON，
  无 `actual_source/degraded_*` 三件套（`by_actual_source` 统计里这 25 行全 None）。
- 影响：`by_actual_source` 分布的"None=224"里混着 25 行本应可解析的数据；
  任何按 actual_source 的判读（路线②分布门）长期偏低，须区分"未解析"与"未分流"两回事。

### 3. CI 3.12 D3 探针已从"偶发"变"持续单点红"
- 证据：最近 3 个 run 里 2 个 failure，红点恒 `test_parallel_fetch_matches_serial`
  （3.12 assert False；3.11 矩阵全绿）。已多轮空提交重跑未根治。
- 影响：CI 绿灯不可信（真红与探针红混在同一信号里）；且 `api.py:3484/3501/3571`
  显示 `parallel_fetch` 是"接受参数但不真正并行"的预留空转——探针测的正是这个未实现的路径。
- 性质：不是"救探针"问题，是 D3 解封条件（Store 每线程连接改造）未立项的账浮出水面。

## P1 — 数据层空缺（算法在、对象为空）

### 4. procedural 条 0（network 列 75 条，kind 层无）
- 证据：`kind` 分布 episodic 452 / semantic 34 / reflective 1，procedural=0；
  但 `network` 列 procedural=75（network 是写入时分类标签，kind 是条目类型，两套口径并存）。
- 影响：`memory_v2` 门面、`four_network` 的 procedural 路、`beam/decay` 的程序性权重
  在真实语料上没有程序性条目可作用——五层里 procedural 格是空的。

### 5. causal 预留六词零行（refs 只有三词）
- 证据：refs 1885 行 = `derived_from 1857 + cites 24 + invalidated_by 4`；
  causal 的六词（causes/caused_by/causal/leads_to/because/prevents）**零行**。
- 影响：`causal`/`hela` 在生产恒 `degraded(no_graph_edges)`（灰度 302/302 已测）——
  图扩展两路只能作"可观察终态"，边生成面无写入方，另案未立项。

### 6. experience 网络标签债（11→16 条，仍最低）
- 证据：`network` 分布 episodic 311 / semantic 85 / procedural 75 / experience 16。
- 影响：N2 强信号修好后新写入占比在涨，但存量不回填——四网视图的 experience 路长期低覆盖；
  且 `NETWORKS.experience` 本应按 CoALA 改名 `working`（spec 立项未做），名实两笔债叠在一起。

### 7. annotate 三档的字段供给缺位
- 证据：S4 验收里 evidence=`no_evidence_fields`、generative=`no_gist_fields` 恒降级；
  items 表 structured 非空 463/487，但 evidence/gist 字段无人写。
- 影响：confident/evidence/generative 三档生产恒 degraded——"标注层"实际只有 confident 在工作。

## P2 — 库存与未接线

### 8. 死槽库存 ~50 个
- 证据：代码 `_slot(` 读取槽位 50 个（`write_gate_*`×5、`schema_*`×7、`hybrid_*`×4、
  `expansion_*`×3、`jobs_enabled`、`skills_admission`、`trust_threshold` 等），
  生产 config 开的只有 8 个（S1/S2/recall_auto_context/ws_touch/R四槽中的透传键）；
  `dead_slots()` 只在单个进程内登记，跨重启不留痕、无清理判据。
- 影响：阅读与维护成本；"假配置"风险（改了 config 以为生效、实际没被读）靠 `slots_read` 才看得见。

### 9. slot_current 未实现 / parallel_fetch 预留空转
- 证据：`slot_current` 在 `src/` 零命中（P0-3 槽位版本链查询缺口仍在）；
  `parallel_fetch` 参数被接受后 `args.pop` 丢弃（api.py:3501），注释明说线程探针
  测的是"未真正并行"的路径（:3571-3574）。
- 影响：两个"接口在、实现不在"点是 P0-3 与 D3 探针红的同源账，都等立项。

### 10. schema 通道全关 + 判门通道待重选（历史账）
- 证据：`schema_retrieval_enabled` 等四 flags 全关；E3 原三轮 + e3pre1 + 全量 IVF12
  五轮全 FAIL（ratio/recall 双门），IVF 路线已关闭。
- 影响：schema 记忆的增益证据（delta +0.15~0.21 的多轮 CI 不跨 0）真实存在，
  但生产切换被延迟门锁死，判门通道（不走 IVF）尚未重选——这是项目最大的未完成项。

## P3 — 文档与口径小债

### 11. 徽标数字未跟（social-preview.png 仍为 408）
- 二进制图需重新生成；README/hero.svg 已同步 538。

### 12. 经验网络名实债 + 文档小项
- `experience→working` 改名未做（见 #6）；`MOTHER_MEMORY_PARITY.md` 不在发布树
  （仅历史提交 `454767b`）；架构对照表里四笔缺口（Profile/DAG/分布级评估/合并）仍登记未做。

### 13. 探针污染史（已清理，纪律账）
- S2/S3 探针期 `sess-s2c` 夹具行误写入生产库 working_state——已删并入档。
- 影响：暴露"探针临时库路径"的核查纪律缺口；后续探针须逐次核对落盘位置。

## 已查无问题（本轮确认）
- 公开文档无本机绝对路径泄漏（grep 零命中）；零第三方依赖（`dependencies=[]`）；
  TODO/FIXME 零命中；全量 538 passed（本地 3.11）；helpful 28 持续上涨。
