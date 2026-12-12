# Exp 1–10 工程接入与验收

## 默认行为

未指定融合策略时，普通搜索、聊天、工具查询、MCP（模型上下文协议）及路由检索继承平台的 `default_fusion_mode`。新配置默认使用 PoTAS（按模态校准分数）。显式传入 `rrf` 或 `potas` 优先。基准脚本可继续锁定算法。

新配置默认开启 `search_model_cache`，保留已保存的显式关闭值。每个检索引擎最多缓存 256 项，生存期 120 秒。键区分租户、知识库集合、模型配置、操作和有序输入。查询和重排共享容量。每次查询仍执行授权与可见性检查。关闭该项会更换本进程的缓存。评测重复调用、吞吐或服务故障时应明确记录开关，冷启动对照应关闭它。

其余新增功能在设置的 Lab（实验室）中按平台启用。建议先在隔离实例验证。开关变更不触发全量重建，已生成的历史回执不会被反向修改。

## 检索与聊天

| 功能 | 用法和限制 |
| --- | --- |
| Exp 5、9 查询意图分路 | 启用 `intent_routing_default`。限定文档后，根据可见目录区分章节、正文、混合问题。混合题按文档、版本、页、章节去重，使用 RRF（倒数排名融合）。结构题可直接返回章节片段。 |
| Exp 8B 目录终排 | 启用 `adaptive_outline_rerank`。准确模式下有结构提示或判断为混合问题时，可向已配置的生成模型发送问题、目录标题和页码跨度。一次检索最多一次目录选择。精确命中、纯章节直取及快速模式不自动调用。手动指定 `outline_rerank=true` 仍可主动请求。 |
| Exp 10 单文档检索 | [八项配置与限制](EXP10_RUNTIME.md)。聊天和联邦查询仅在文档范围唯一时进入单库精确策略。跨库同名时按通常方式召回，不按局部唯一跳过重排。 |
| 多库检索 | 按模型分组共享查询向量，每组做一次全局重排。无指定范围时，仅允许占返回条数过半的文档调整自己的槽位。其他文档保留原位置。单库限文档直查与多库融合各自有独立测试。 |
| 定义证据 | `term_dependencies` 为每条命中最多附加三条同一文档、同一双时间快照的明确定义，返回来源块、页码、章节及来源版本。时间线差分不做定义展开。 |

目录终排最多考虑两个文档、192 个候选节点、20,000 字节输入和五条引用。超出输入预算时先按命中块与路径词重合筛选，超过 4,096 个有证据的节点则回退。模型只能选择实际发送的节点编号。页码来自索引。模型失败、返回未知编号或预算不足时保留基础结果。调用词元按 `outline_rerank` 计量。

搜索页面支持选择文档、取一条结果和显式意图分路。普通 JSON 搜索可传 `lineage_ids`。路由接口 `POST /api/v1/collections/{name}/retrieve` 中 `merge_evidence=true` 将章节引文并入 `search.hits`。缺省时保留分开的检索结果和目录分支。下例假设当前知识库已有文档 `guide.md`。

```json
{
  "query": "How often does Section 2 require key rotation?",
  "external_id": "guide.md",
  "intent_routing": true,
  "merge_evidence": true,
  "outline_rerank": false,
  "top_k": 4
}
```

## 入库与维护

**Exp 7 成本选择**。开启 `cost_aware_ingest` 后，同步和后台 PDF 更新都在页面指纹匹配、跨页表格完整性检查之后选择解析路径。回执的 `summary.page_plan` 记录预计耗时、匹配页、移位页和选择。比较式如下。

- 全量解析耗时等于总页数乘以单页解析耗时。
- 增量耗时等于未匹配页的解析耗时、全部页面的查找耗时与移位页的重定位耗时之和。
- 增量估计更低才选增量。两条路径共享内容嵌入缓存和版本提交逻辑。

`DELTARAG_PDF_PARSE_MS`、`DELTARAG_PDF_LOOKUP_MS`、`DELTARAG_PDF_MOVE_MS` 初始值分别为 20、0.5、2 毫秒。这些是可调整的工程估值，部署时应按解析器和真实语料校准。该选择器不预测模型账单，也不会跳过正文向量化。

**Exp 9 术语依赖**。已实现英文明示定义、中文“是指”等句式、定义章节中的冒号声明及首字母一致的大写缩写。定义存在歧义时不自动关联。提交时将可能受影响的复用块编号写进 `summary.term_refresh`，不修改原文或为这些块追加向量化。缩写刷新要求新旧版本都明示。查询直接按快照重新核对定义。写入最多分析每版 4,096 块、256 个术语，最多记录 32 个变化术语、每项 128 个块。查询最多分析五份文档，每份上限 512 个可见块。未覆盖隐式同义词、跨文档引用和语义等价的编辑性改写，刷新记录仅供复核。

**Exp 6 共享索引维护**。仅 PostgreSQL（关系型数据库）内置向量索引适用。演示模式不启动维护任务。启用 `auto_index_maintenance` 后每分钟检查一次。默认至少累计 100 次删除，且删除计数除以删除计数与估算活跃块数之和达到 25%，冷却时间 3,600 秒。可通过 `DELTARAG_CHURN_REINDEX_THRESHOLD` 和 `DELTARAG_REINDEX_COOLDOWN_SECONDS` 调整。索引字节数和变更率是观测指标，不能直接当作空间浪费率。

平台管理员可在实验室查看最近 20 条记录，或读取 `GET /api/v1/system/index-maintenance`。原有 `POST /api/v1/collections/{name}/compact` 在 PostgreSQL 上要求平台管理员，因为两个索引跨库共享。手动请求忽略阈值与冷却时间，仍须获取同一数据库会话锁。两次并发重建均成功后才扣除启动时读到的删除计数，保留期间新增删除。失败保留计数和冷却时间。关闭自动维护可阻止后续调度。正式启用前需用目标数据库验证角色权限、索引大小、重建期间查询延迟及磁盘余量。

## 验证记录

使用 Exp 10 的冻结模型向量，从聊天调用的 `search_multi` 入口回放，限定单库和单文档。两家模型、两种返回数量的逐题文件均与原单库对应文件逐字节一致。每组历史查询首位命中 143/143，另 19 题没有错误命中缺失周期，引用版本错误 0/162。输入计数包括历史和当前各 162 次查询，不代表实际付费请求数。此处未运行完整聊天生成，也未增加新的人工标注。

| 返回数 | 百炼 | Jina | 每家文档 / 查询嵌入输入 |
| --- | --- | --- | ---: |
| 五条 | [逐题文件](../benchmarks/evidence/exp10-runtime/federated-expanded-dashscope-b5183407b1.json) | [逐题文件](../benchmarks/evidence/exp10-runtime/federated-expanded-jina-d9fd35c074.json) | 427 / 70 |
| 一条 | [逐题文件](../benchmarks/evidence/exp10-runtime/federated-compact-dashscope-d399d2d2c8.json) | [逐题文件](../benchmarks/evidence/exp10-runtime/federated-compact-jina-32e4217f11.json) | 427 / 16 |

```bash
.venv/bin/python -m pytest -q tests/test_runtime_transfer.py tests/test_exp10_runtime.py
PYTHONPATH=src:. .venv/bin/python benchmarks/run_exp10_runtime.py --federated
PYTHONPATH=src:. .venv/bin/python benchmarks/run_exp10_runtime.py --federated --compact
```

回放需本地 E/F 原始向量缓存。自动维护的互斥、失败恢复、冷却和并发计数使用模拟连接测试。该结果不替代真实 PostgreSQL 运维验收。
