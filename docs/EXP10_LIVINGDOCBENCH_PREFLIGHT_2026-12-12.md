# Exp 10 启动：LivingDocBench 独立版本留出集

本阶段把 Exp 9 的研究问题转到独立版本家族上检验。第一步核对已有语料并划出开发边界。准入预检通过，独立盲标留出集尚无已准入家族。[预检逐对结果](../benchmarks/evidence/exp10-livingdocbench-preflight-2026-12-12/result.json)

| 已有语料 | 本次核验 | 用途 |
| --- | --- | --- |
| LivingDocBench v1 的五对 PDF | 10/10 份文件的字节和物理页数通过，共 441 页 | 评测基线与回归 |
| SEC 历史采集的 25 对申报 | 25/25 对原始字节、记录时钟字段及接受顺序通过 | 采集和标注流程开发 |
| 已准入 SEC 试点 | 5/5 对的重述文本和新旧数字锚点复核通过 | 双时态用例示例 |
| 未纳入试点但带重述标记的申报 | 8 对列入待复核清单 | 开发阶段的准入反例和边缘案例 |

已有 25 对 SEC 申报及其 8 个发行人均已进入开发观察。新留出数据按文档家族分区，财报按发行人分区，以避免同一发行人或同一修订家族横跨开发与评测。时间口径沿用已发表的原始证据，历史 SEC 预检只核对归档中的 EDGAR 接受时刻和顺序。预检没有重新抓取申报，也没有独立盲标事实。

下一批准入以可核验的原始字节、修订关系和时间证据为起点，分别记录原有效值、替代值、禁止提前出现的锚点和正确的历史引用。沿用 LivingDocBench 的双人独立标注、分歧裁定、文档族重采样及零过期、零未来泄漏门槛。按现行、历史、预约边界和撤回区分失败类型。先用冻结规则核验新来源，再评估实际检索和增量复用。[LivingDocBench 规范](LIVINGDOCBENCH_SPEC.md) · [SEC 开发试点](LIVINGDOCBENCH_V2_SEC_2026-12-09.md)

```bash
.venv/bin/python benchmarks/run_exp10_livingdocbench_preflight.py \
  --output /tmp/exp10-livingdocbench-preflight.json
```
