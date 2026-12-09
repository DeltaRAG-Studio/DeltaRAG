# LivingDocBench v2：五对 10-K / 10-K/A 财务重述（2026-12-09）

五对申报通过了字节校验，并且修正案里有一个原 10-K 正文中没有的数字。这五对还不是正式金标准：`formal_truth` 为 false，没有双人盲标。v1 目录 `livingdocbench-v1-catalog.json` 没有改。

时钟用的是 `data.sec.gov` 公布的 `acceptanceDateTime`（UTC，字段名 `acceptance_utc`）和 EDGAR 的申报日 `filing_date`。这不是对外可见时刻，也不是 PDF 的 ModDate。同一对里这两个日历日可以相差一天，因为一个是申报日、一个是 UTC 接受时刻，没有把它们折算成纽约时间。

原件在 `benchmarks/datasets/livingdocbench-v2/sec/`（不进 git）。准入清单在 `benchmarks/fixtures/livingdocbench-v2-sec-admitted-2026-12-09.json`。同一次下载的观察记录在 `benchmarks/evidence/livingdocbench-v2-sec-2026-12-09/observation.json`。

## 怎么选

2026-12-09 用 EDGAR 全文检索 2024-01-01 至 2026-12-09 的 10-K/A，短语是 “should no longer be relied upon”，命中 120 条。从中钉了 8 个 CIK，下载每个报告期最早的 10-K 和其后最后一份 10-K/A 的主文档，共 25 对。

修正案要出现 “no longer be relied upon”“restatement of previously issued”“have been restated” 或 “restated to correct” 才记为重述文本。只写 “as restated” 或 “amends and restates certain items” 不算。25 对里有 13 对过了这道文本门槛。

准入再要求一个带数字的字符串：它在修正案可见文本里，不在原 10-K 可见文本里，而对应的旧数字在原 10-K 里。按这个标准留下 5 对。ADTRAN 2024 年的修正案有重述语句，但修正表里的 “previously reported” 商誉数字没有出现在原 10-K 的可见文本中，所以没有准入。

## 准入的五对

| 文档 | 报告期 | 10-K 申报日 | 10-K/A 申报日 | 原数字 | 修正案中的新数字 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| JOINT Corp | 2024-12-31 | 2025-03-14 | 2025-08-12 | 1,729,079 | $ 1,787,994 |
| AZEK | 2023-09-30 | 2023-11-29 | 2024-06-14 | $932.7 million | $940.0 million |
| Allurion | 2024-12-31 | 2025-03-27 | 2025-08-19 | $26.1 million | $7.2 million (as restated) |
| urban-gro | 2023-12-31 | 2024-03-28 | 2025-02-18 | $ 12,675,645 | $ 12,720,873 |
| Maui Land & Pineapple | 2023-12-31 | 2024-03-28 | 2025-02-20 | Operating revenues $ 10,915 | 10,915 ( 1,626 ) 9,289 |

JOINT 的数字是 2024-12-31 预付费用。AZEK 的数字是截至 2023-09-30 年度的销售成本。Allurion 的数字是 2024 年度净亏损。urban-gro 的数字是 2023 年度设备系统收入。Maui 的数字是 2023 年度经营收入（千美元）：原表 10,915，修正表减去 1,626 后为 9,289。EDGAR 在 2026-12-09 把 urban-gro 的现用名显示为 Flash Sports & Media Holdings, Inc.；2023 年申报正文仍是 urban-gro, Inc.。

## 双时态重述探针（同一天，draft_only）

五对都写进了本地 mock 嵌入的 DeltaRAG。有效时间是财报日的 UTC 零点，只精确到日历日。事务时间是该份申报的 `acceptance_utc`：入库时把 diff engine 和 SQLite 的 `datetime.now` 冻在这个时刻，因为存储层会把早于当前时钟的提交抬到现在。五对的 `committed_at` 都等于对应的接受时刻。这不是投资者看到文件的时间。没有调用 LLM，`llm_tokens` 为 0。`formal_truth` 仍是 false。

HTML 先按段落切开，表格行保持在同一行。探针读的是带真实 `tx_from` / `tx_to` 的双时态行，不是版本快照。版本快照不记录过期边界。

| 文档 | 回溯时看见原数字 | 回溯时看见新数字 | 修正案接受后看见新数字 | 修正案接受后看见原数字字符串 | 已失效 v1 块仍可见 | v2 复用率 | 写放大 |
| :--- | :--- | :--- | :--- | :--- | ---: | ---: | ---: |
| JOINT | 是 | 否 | 是 | 是 | 0 | 41.07% | 58.93% |
| AZEK | 是 | 否 | 是 | 否 | 0 | 31.66% | 68.53% |
| Allurion | 是 | 否 | 是 | 否 | 0 | 46.93% | 53.07% |
| urban-gro | 是 | 否 | 是 | 是 | 0 | 15.86% | 89.32% |
| Maui | 是 | 否 | 是 | 否 | 0 | 39.57% | 60.43% |

回溯 5/5 命中原数字，5/5 没有提前出现修正数字。修正案接受之后 5/5 命中新数字，已不在 v2 快照里的 v1 块可见数是 0。JOINT 和 urban-gro 的现行文本里仍有原数字字符串，因为修正案自己重述了旧数；这不是失效块被召回。页级跳过是 0：这条路径是 HTML 正文，不是 PDF 页指纹。

`rebuild`、`parse_cache`、`incremental` 的 v2 块签名在 5 对上两两相同，10 次对照都是 0 缺失、0 多余。证据在 `benchmarks/evidence/livingdocbench-v2-sec-2026-12-09/restatement.json`。

```bash
.venv/bin/python benchmarks/run_livingdocbench_sec_restatement.py
```

## 可以写进论文的句子

- 有五对 10-K 与 10-K/A，修正案文本标明财务重述，并且各有一个原 10-K 中不存在的数字。时钟来自 EDGAR 接受时刻，不是 PDF ModDate。
- 这批申报的主文档是 HTML，校验的是原始字节和去标签后的可见文本。
- 在 mock 嵌入、0 LLM token 的入库上，把财报日当作有效时间、把 EDGAR 接受时刻当作事务时间：接受时刻之前的查询 5/5 看见原数字且 0/5 看见修正数字；接受时刻上的现行查询 5/5 看见修正数字，且已不在新快照中的旧块可见数为 0。三臂 v2 块签名一致。

## 不要写进论文的句子

- 不要把这五对写成已经完成双人标注的正式查询集。`formal_truth` 是 false。
- 不要把 13/25 的文本命中写成 13 对都改了财务报表。准入的是钉住了新数字的 5 对。
- 不要把 `acceptance_utc` 写成投资者看到文件的时间。
- 不要把 v1 的 Nuburu 候选和这五对混成同一次冻结。v1 目录没有改。
- 不要写修正后的现行视图 0% 含有旧数字。JOINT 和 urban-gro 的修正案正文仍写出旧数字。0 指的是失效 v1 块没有留在现行可见集里。
- 不要把 HTML 复用率写成 PDF 页跳过。`pages_skipped` 是 0。写放大在 53% 到 89% 之间。
- 不要把 mock 嵌入的字符串探针写成向量检索命中率。
