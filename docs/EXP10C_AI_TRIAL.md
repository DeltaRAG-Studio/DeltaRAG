# Exp 10C · Python 增强提案结构变更与撤回试标

2026-12-12。此批仅用于 AI 标注流程试验。未运行 DeltaRAG 检索或增量更新评测。

从 [Python 增强提案仓库](https://github.com/python/peps) 的撤回、章节移动、删除和改名提交中定向选取 21 个不同编号。每个家族固定一对版本，给出旧版目标行，要求定位新版并解释变更。因此本轮不能衡量自动发现变更的召回率。已在既有基准 fixtures、evidence 的 JSON 类文件中排查同路径及同 SHA-256，未发现匹配。编组按提案编号，不因目录或文件扩展名变动而拆分。

[采集清单](../benchmarks/fixtures/exp10c.json) 中 ref 与 path 对应 https://github.com/python/peps/blob/{ref}/{path} 。采集时比对新版本第一父提交同路径文件和旧快照的 Git 对象标识。旧快照并非必然是直接父提交。42 份原件逐份核对字节数、Git 对象标识和 SHA-256。原件、原标和裁定保存在本地 benchmarks/datasets/exp10c，未核清逐件再分发权限前不外发。

## 原始双标

两名同源 AI 代理在不同上下文中按指令隔离、分别读取不同题序，共享文件系统。锁定两份原标后交第三代理核验。比较结构化字段，不要求理由逐字相同。引文集合由前后侧、版本、行号和行文构成。删除项仅含前侧。

| 变更 | 题数 | 原件复核要点 |
| --- | ---: | --- |
| 改名 | 10 | 7 个文档标题，3 个章节标题 |
| 删除 | 3 | PEP 743 删除第 113 行标题所在小节，第 57 行同名标题仍保留 |
| 迁移 | 3 | PEP 374、418 相对次序改变，675 的 Runtime Behavior 移至 Specification 下 |
| 撤回 | 5 | 提案状态转为 Withdrawn，历史文件仍可引用 |

变更类别 21/21 一致，Cohen’s κ（科恩一致性系数）为 1.00。原始严格引文宏平均 F1 为 1.00。各小类均低于 20，不据此推断分项稳定性。没有未变对照，不能估计误报率。

## 撤回时间证据

| 提案 | 决议链接日期 | 正文明示生效日 | 新快照记录时间（UTC） |
| --- | --- | --- | --- |
| 755 | 2026-10-02 | 未注明 | 2026-10-08 23:28:44 |
| 774 | 2026-10-20 | 未注明 | 2026-10-20 16:16:37 |
| 836 | 2026-10-19 | 未注明 | 2026-10-20 05:40:53 |
| 763 | 2025-09-21 | 2025-09-22 | 2025-09-29 13:35:57 |
| 756 | 2024-10-29 | 未注明 | 2024-10-29 17:09:35 |

[PEP 763 冻结版本](https://github.com/python/peps/blob/877c46d119815bca7efa9f953c462df393070bbf/peps/pep-0763.rst#L15-L21) 第 15 行标注决议日期，第 21 行明示撤回生效日。保留日精度。GitHub 提交 recorded 仅代表选定仓库记录时钟，不能证明公众此前不可知。其他四项只可用于状态变更，不计入有明确生效日的双时间轴分母。此处撤回的是提案，没有证据表明应删除原文。

[手册](EXP10C_ANNOTATION.md) · [题干](../benchmarks/evidence/exp10c/questions.json) · [逐题双标差异](../benchmarks/evidence/exp10c/agreement.json) · [裁定摘要](../benchmarks/evidence/exp10c/result.json)

本地复核使用以下命令，需保留原件、原标和裁定。

```bash
.venv/bin/python -m benchmarks.exp10c
.venv/bin/python -m benchmarks.exp10c_review
.venv/bin/python -m pytest -q tests/test_exp10c.py
```
