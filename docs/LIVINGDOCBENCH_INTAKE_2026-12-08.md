# LivingDocBench 多版本 PDF 采集与评测准备 · 2026-12-08

已采集 **4 对官方版本、8 份 PDF、2,551 个物理页**。本地原件保存在 `benchmarks/datasets/livingdocbench-intake/`，仓库记录官方链接、许可出处、物理页数和 SHA-256。此次采集结果不参与 v1 正式评分。

| 版本对 | 物理页（旧 / 新） | 采集价值 |
| --- | ---: | --- |
| NIST SP 800-63-3 → SP 800-63-4 | 76 / 96 | 撤回通知与生效日分离，涵盖事后加入的封面 |
| NIST SP 800-53 Rev. 4 → Rev. 5 | 463 / 492 | 大规模章节和控制项重排 |
| RISC-V Unprivileged ISA 20240411 → 20260120 | 670 / 696 | 带稳定发行标签的长标准，包含表格和结构变动 |
| ICH Q9(R1) 2023-01-26 勘误 → 2025-01-15 勘误 | 29 / 29 | 指南仍标注 2023 年通过，2025 年只记录勘误，可检验微小修订 |

[数据清单与许可出处](../benchmarks/fixtures/livingdocbench-acquired-batch-2026-12-08.json) · [原有 v1 离线评分卡](../benchmarks/evidence/livingdocbench-intake-2026-12-08/baseline-scorecard.json)

### 批量页差结果

| 版本对 | 规范化文本相同的页 | 旧版未配对页 | 新版未配对页 |
| --- | ---: | ---: | ---: |
| NIST SP 800-63 | 0 | 76 | 96 |
| NIST SP 800-53 | 0 | 463 | 492 |
| RISC-V Unprivileged ISA | 1 | 669 | 695 |
| ICH Q9(R1) 勘误 | 20 | 9 | 9 |

ICH 的 2025 年版本在物理第 2 页增加一条勘误记录，并在说明中指向印刷第 19 页。物理第 23–29 页的整页哈希都改变。移除重复页眉和印刷页码后，两版这七页依序拼接得到同样的 1,644 个空白分隔词元。后续章节对齐应把这段重排当作回归用例，避免将逐页文本重排计成多条实际内容修改。[批量页差逐页结果](../benchmarks/evidence/livingdocbench-intake-2026-12-08/acquired-diff-first.json) · [ICH 修订记录](https://database.ich.org/sites/default/files/ICH_Q9%28R1%29_Guideline_Step4_2025_0115_0.pdf#page=2)

### ICH 勘误的增量入库与双时态检索

固定同一对 PDF，用 PyMuPDF、SQLite 和 mock 嵌入执行三组对照。全量重建关闭跨版本复用与持久化嵌入缓存。全量解析加缓存复用嵌入，增量组再开启页跳过。表中为单次更新到 2025 年版的结果。

| 策略 | 嵌入项 | 跳过页数 | 本机单次更新耗时 |
| --- | ---: | ---: | ---: |
| 全量重建 | 343 | 0 / 29 | 954.33 ms |
| 全量解析 + 嵌入缓存 | 13 | 0 / 29 | 840.92 ms |
| 增量入库 | 13 | 0 / 29 | 862.46 ms |

三组索引按页码、模态、章节和内容哈希逐片段相同。按历史有效时间、历史事务时间和更新后视图共做 9 次快照校验、18 次检索。正文证据在两个历史视图均位于物理第 23 页，更新后移到第 24 页。2025 年勘误只在更新后命中物理第 2 页。没有召回快照外片段。场景以 UTC 午夜构造两个有效时间，事务时间取两次实际提交，用于测试系统语义。ICH 原文只提供日期精度。 [逐次运行结果](../benchmarks/evidence/livingdocbench-intake-2026-12-08/ich-q9-corrigendum.json)

规范化纯文本仍有 20 页配对。引擎的页指纹还包含布局、字形、图片与绘图等输入，两版严格匹配为 0 页。本轮嵌入项减少 96.2%，全量解析加缓存已达到同样的节省。单对 PDF、单次本机耗时与 mock 嵌入无法支持真实模型时延或整体检索质量结论。样本继续保留在候选集，页指纹保护继续启用。

```bash
uv run --no-sync python benchmarks/run_ich_q9_corrigendum.py \
  --output benchmarks/runs/ich-q9-corrigendum.json
```

### v1 离线基线

原有 **5 对、10 份 PDF、441 页**全部通过字节与页数核验。Stage 0 通过 **306/306** 项断言。Exp 5 离线模拟核验 72 条查询锚点、10 条禁入锚点和 11 条变化位置，生成 391 条结果。Exp 6 检查了既有产物的哈希，本次未重跑 PostgreSQL/Qdrant 高 Churn。

### 从采集到冻结

1. 按清单保存原 PDF，先核验字节、物理页数和授权出处。跨来源镜像必须分别核验，财政年度、披露、标准通过、勘误和文件创建时间按来源分别记录。
2. 按规范化页文本哈希找变化。页哈希未匹配只代表变化候选。大修订需要按章节标题、控制项编号或表格行键回查，视觉变化还需核对原页截图。
3. 在候选的旧版和新版记录物理页、章节、必要的边界框或单元格、时间出处及原精度。按现行召回、旧证据防串入、预约隔离、双时态查询、跨版本变化五类起草。缺少独立时间点时保留未知，不从文件元数据补齐。
4. 勘误页、宽表、弱结构文档均保留。候选经原 PDF 核验、独立抽样双审和裁决后才进入冻结集。按文档家族切分开发与留出集，冻结后用同一证据和预算跑原有全量重建、版本隔离及原生检索基线，报告按题、按版本链的配对指标。
5. 财务重述与可重分发学术论文仍待采集真实版本。公开披露索引可作为来源线索，光有索引或企业原始披露并不足以计为同一数据项的正式改列样本。

## 双时态来源预检 · NIST 数字身份指南

该版本对另有独立的候选目录、文档内锚点和时间证据。其离线报告为 `draft_only`。

## 登记范围

| 项目 | SP 800-63-3 | SP 800-63-4 |
| --- | --- | --- |
| 文档内来源 | https://doi.org/10.6028/NIST.SP.800-63-3 | https://doi.org/10.6028/NIST.SP.800-63-4 |
| 本地文件 | `benchmarks/datasets/livingdocbench-intake/nist-sp800-63-3.pdf` | `benchmarks/datasets/livingdocbench-intake/nist-sp800-63-4.pdf` |
| SHA-256 | `915bb812cb705918461e642e84141c6ca2adc2ca0106e1d88f3884c61f07110a` | `2f5b107de218a0fc3fe7f7e91b2ece5babb001eda5745b7c568a3cc876002f2d` |
| 物理页数 | 76 | 96 |
| 许可 | 美国联邦作品。PDF 正文写明在美国不受版权保护，署名仍受欢迎。第三方素材、标识和地域范围仍须另核。fixture 只存元数据与哈希。 | 同左 |

DOI 印在 PDF 里，采集清单登记本轮拉取的官方原件。单独的时间预检只读取本地字节，报告不做联网检查。

800-63-4 第 4 页还印有 https://csrc.nist.gov/pubs/sp/800/63/4/final 。这是相关页面，不是已核对的 PDF 字节地址。

正式 catalog 里的 `nist-sp800-63` 不存在。`verify_local` 对这份 intake catalog 的 `checked_files` 为 0，`catalog_candidates` 只有 `nist-sp800-63`。候选模型拒绝 SHA-256 和本地路径。

## 同一来源上的时间

这些时间都来自本地 PDF 的原文或文档信息字典。月精度没有被补成某日。没有任何一条写入 registry 的 `valid_from` / `known_from`。

| 来源 | 角色 | 精度 | 陈述 | 说明 |
| --- | --- | --- | --- | --- |
| 800-63-3 物理第 1 页 | 有效：Withdrawal Date | 日 | 2025-08-01 | 封面没有钟点和时区 |
| 800-63-3 同一页 | 通知更新：Date updated | 日 | 2025-07-24 | 与上一条同页、同文件，保持分开；不记成 `known_from` |
| 800-63-3 物理第 3 页 | 公布语句 | 月 | 2017-06 | 本地文件不是 2017 年 6 月的快照 |
| 800-63-3 同一页 | 内容截至 | 日 | 2020-03-02 | 该页字形是 `03-02-2020`。按 800-63-4 第 4 页 “March 2, 2020” 读成 2020-03-02 |
| 800-63-4 物理第 2 页 | 公布语句 | 月 | 2025-07 | 标题页没有日 |
| 800-63-4 物理第 4 页 | 编辑委员会批准 | 日 | 2025-04-28 | 同一 PDF，不是公布日 |

800-63-3 正文权威页写 “75 pages (June 2017)”。文件物理页数是 76。多出的一页是事后追加的撤回封面。

文档信息字典里的时间是文件元数据，不是公布日：

| 文件 | Info 角色 | 时刻 |
| --- | --- | --- |
| 800-63-3 | CreationDate | 2020-02-28T16:09:16-05:00 |
| 800-63-3 | ModDate | 2025-08-01T13:28:54-04:00 |
| 800-63-4 | CreationDate | 2025-07-15T21:27:57Z |
| 800-63-4 | ModDate | 2025-08-14T08:15:16-04:00 |

ModDate 的公历日与撤回日都是 2025-08-01。报告把它们记成一次碰撞，`equated` 为 false。CreationDate `2020-02-28` 也不是内容截至日 `2020-03-02`。800-63-4 的创建时刻落在 2025 年 7 月，仍不把公布语句提升为 2025-07-15。

## 草拟候选

Diff-First 只做规范化页文本的 SHA-256。相同哈希按出现次数配对。对不上的页记为 `removed` 或 `added`，`label_status` 为 `draft_candidate`，`gold` 为 false。`modified`、`moved`、`renamed` 不产出。

这次试验：

- 未改页：0
- 草拟删除：76（800-63-3 每一物理页）
- 草拟新增：96（800-63-4 每一物理页）
- 页内重复哈希：两侧都是 0

两份文件没有一页规范化文本相同。这只说明整页文本对不上，不能当成章节、表格或 bbox 对齐，也不能进入金标准。

## 人工审查

`human_review.admitted` 固定为 false，`qualification` 固定为 `insufficient_for_blind_review`。模型拒绝把这两项改成通过。原因是：没有第二名标注人；800-63-3 字节把事后撤回封面和已更新正文混在一起；公布语句只有月精度；页哈希差分没有章节、bbox 或已裁定的变更类型。

报告里 `formal_truth_admission`、`blind_review_admission` 都是 false，`admitted_doc_ids` 和 `gold_records` 都是空数组。试验前后正式 catalog 与 Exp 5 fixture 的 SHA-256 不变。

## 复现

本地 PDF 已在 gitignore 的 `benchmarks/datasets/` 时：

```bash
uv run --no-sync python benchmarks/run_livingdocbench_intake.py \
  --mode offline \
  --output benchmarks/runs/livingdocbench-intake-2026-12-08.json
```

退出码 0 表示 `draft_only`。字节缺失时退出码 2，标准错误打印下面的拉取命令，并且 `diff_first` 为 null。哈希、页数、锚点或正式 ID 冲突时退出码 1。

[已保存的来源预检与草拟候选结果](../benchmarks/evidence/livingdocbench-intake-2026-12-08/identity-guidelines.json)

## 重跑批量页级差分

按[数据清单](../benchmarks/fixtures/livingdocbench-acquired-batch-2026-12-08.json)的 `source_url` 和 `path` 保存原件后运行。清单或官方文件发生变化时应新建一批观测记录，保留先前哈希。

```bash
uv run --no-sync python benchmarks/run_livingdocbench_acquired.py \
  --output benchmarks/runs/livingdocbench-acquired-2026-12-08.json
```
