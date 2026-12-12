# Exp 10B 独立 AI 双标试验 · 2026-12-12

本轮测试能否在标注前固定字段路径格式，并区分补录和改期。上一轮 96 题及其严格引文 F1 为 0 的记录保持不变。

## 材料与抽样

从 [endoflife.date](https://github.com/endoflife-date/endoflife.date) 以 add missing releases 和 correct eol dates 搜索历史提交。选取 Go、Python、Apache CouchDB、Perl、nginx、NetApp ONTAP、Zerto、Ubuntu、Azure Kubernetes Service 和 Java 共 10 个新产品文档家族。与旧批次按路径隔离，既有基准 fixtures 和 evidence 的 JSON 类记录未命中本批路径或原件 SHA-256。所有材料来自同一编辑来源，产品之间存在共享提交，不能视为 66 个独立家族。

[采集清单](../benchmarks/fixtures/exp10b.json) 记录每份 Markdown 原件的提交、Git 对象标识、字节数和 SHA-256。原件地址按 https://github.com/endoflife-date/endoflife.date/blob/{ref}/{path} 组装。采集时以新提交第一父节点的同路径对象核对旧快照。旧快照可能早于直接父节点。GitHub 返回的提交记录 created_at 只代理选定快照的可知时间，不能用于断定厂商首次公告时刻。原件及含派生文本的标注仅本地保存，再分发权待审核。

以 releaseDate 至 eol 的左闭右开日历区间为业务时间。仅取新增且日期明确的周期，以及发布日期不变而结束日期变化的周期。每个周期一题，固定种子 1012，在新版截止日或前一天、修订记录时刻或前一秒抽取组合。新增指文档补录，不能推导为当时刚发布。日期取自新版，有提示作用，本轮只验证标注流程，不用于推断检索难度。

## 双标与复核

[第二版手册](EXP10B_ANNOTATION.md) 在发题前冻结，要求周期按 JSON 字符串编码。两个同源模型代理使用独立上下文、不同题序，按指令隔离，共用文件系统，可编程读取原件。两份原标锁定后，第三个代理复核，两份原标的实质字段逐题比较，理由文本不要求逐字相同。

| 指标 | 原始双标结果 |
| --- | --- |
| 变更类别 | 42 条新增、24 条修改，66/66 一致，κ = 1.00 |
| 支持状态 | 19 条支持、28 条不支持、19 条当时缺记录，66/66 一致，三分类 κ = 1.00 |
| 严格引文集合宏平均 F1 | 1.00，未做事后格式转换 |
| 结构化字段分歧 | 0/66 |

两版的样本及任务均有变化，无法把分数差异全部归因于手册。无删除、撤回、迁移、重命名样本，不能据此判断这些任务表现。支持状态只表示给定周期的业务判断，不等同于检索系统的版本曝光率。

[冻结清单](../benchmarks/evidence/exp10b/freeze.json) · [题干](../benchmarks/evidence/exp10b/questions.json) · [逐题一致性](../benchmarks/evidence/exp10b/agreement.json) · [裁定核验摘要](../benchmarks/evidence/exp10b/result.json)

本地原件位于 benchmarks/datasets/exp10b，文件名为 Git 对象标识加 .md。locked 目录保留两份原标和裁定。复核命令如下。

```bash
.venv/bin/python -m benchmarks.exp10b
.venv/bin/python -m benchmarks.exp10b_review
.venv/bin/python -m pytest -q tests/test_exp10b.py tests/test_exp10_lifecycle.py
```

本试验独立归档，不计入人工正式评测。不得将答案用于开发调参或提供给后续人工标注员。

第三代理独立推导及程序回查均与双标一致，66/66 通过。首次程序回查误报 Python 2.4 缺失，原因是同一仓库提交包含多个产品文件，按提交号缓存会发生覆盖。核验器现按文件对象标识缓存，并保留原提交号作为时钟证据。已增加共享提交和缺失证据回归测试，未修改原标或裁定。
