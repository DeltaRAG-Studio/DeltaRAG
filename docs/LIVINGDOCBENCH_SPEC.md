# LivingDocBench v1

LivingDocBench 评测文档入库、修订、发布、撤回与历史回放构成的完整过程。Tier 1 关注工程标准和硬件手册的局部改版、财报重述的可知时间。Tier 2 关注论文版本的章节迁移、法规和 SOP 的预约生效与历史适用范围。语料优先选择可获取原始版本且具有清晰修订谱系的来源。[产业场景调研](REAL_WORLD_SCENARIOS_2026-12-07.md)

BEIR 的跨域检索、ViDoRe 的视觉页级证据、MTEB 的多任务嵌入评测提供了静态质量对照。典型运行给定一个语料快照与对应的查询标签。即使增加新快照，也需要显式记录每次写入、两条时间轴和历史版本的预期可见性，才可以量化写入放大、过期内容仍被返回、预约版本提前出现、历史引文版本错误、修订类型漏检及索引长期退化。[BEIR](https://arxiv.org/abs/2104.08663) · [ViDoRe](https://arxiv.org/abs/2407.01449) · [MTEB](https://arxiv.org/abs/2210.07316)

## 事件与证据

记录不可变的 `doc_id`、版本 ID、来源 URL、内容哈希、有效区间 `[valid_from, valid_to)`、可知区间 `[known_from, known_to)` 和操作类型。时间精度须与原始证据相符，统一转换为带时区的 ISO 8601 时间。历史查询指定业务时点 `valid_at` 与观察时点 `known_at`，只有两个区间均命中时版本才可见。重述覆盖同一财政期间时，有效时间可回溯，可知时间仍从真实披露或记录时间计算。以 EDGAR 接收时刻代替对外可见时刻时，须记录代理及可能的传播滞后。[SEC 时间戳与传播说明](https://www.sec.gov/about/webmaster-frequently-asked-questions)

每条引文包含 `doc_id`、版本 ID、章节路径和物理页号，首页编号为 1。HTML/iXBRL 使用原始定位符、表 ID 或事实 ID，并在冻结渲染后记录对应物理页。表格事实额外标注行列、单位和覆盖期间。变更金标准包含类型以及前后两侧定位，新增缺前侧，删除缺后侧。版本时间、查询参数与金标准同一语料谱系，文档范围和反馈对所有实验臂固定。

## 六个评测维度

| 维度 | 统一定义与报告口径 |
| --- | --- |
| Write Amplification & Reuse | 在相同修订事件上比较各策略。相对嵌入写放大为实际嵌入条目总数除以全量重建对照条目总数，初始建库独立报告。实际嵌入条目按模态分列，另报解析页数、对象与向量实际写入量、更新延迟 P50/P95。精确复用率为无需重新嵌入的正文或图像候选单元数除以新版候选单元总数，须说明按哈希、出现位置或唯一单元计数。 |
| Zero-Ghost Staleness | 当前查询中，在前 K 个结果出现已删除、被替代或已撤回诱饵证据的查询数除以探针查询数。额外报告逐结果污染率及有效答案命中，防止全空结果掩盖问题。目标为 0，报告探针数、K 和泄漏样例。 |
| Future-Staged Isolation | 预约生效前查询中，出现仅在未来版本可见证据的查询数除以前瞻探针数。成对记录生效边界后的正确可见性和撤回后的不可见性。分别列出未生效和已生效时的分母。 |
| Bi-Temporal PIT Citation | 排名第一的引文同时命中可见版本、正确章节、物理页或登记的原文定位符时计 1，否则计 0，报告所有 PIT 查询均值。必须有回溯修订、有效边界之前和边界时刻、交易时间固定及撤回前快照。可辅报正确引文 Hit@K 与错误版本曝光率。 |
| Cross-Version Diff F1 | 对固定版本对进行一对一匹配，变更类型及所有应存在的前后定位必须满足金标准，每条记录最多匹配一次。每题 F1 为 `2 × TP / (预测数 + 金标准数)`。两者皆空时给 1，只有一方为空时给 0。报告按题宏平均、微平均及 `added`、`removed`、`moved`、`renamed` 分项的预测数、金标准数和 TP。正文改写但定位相同须标注为独立 `modified` 项，只有明确冻结的子任务才纳入该类。 |
| High-Churn Stability | 固定随机种子、变更序列、初始活跃规模、每轮请求和索引参数，在各采样轮次报告相对同一活动快照精确近邻的 Recall@K、检索 P50/P95/P99、少于 K 条的查询比例、索引体积相对首个采样点之比，以及后台重建停顿。报告更新、删除、定时发布量与各类泄漏率。 |

跨用例优先报告分层结果和配对区间。分母为零时标为不可计算，禁止以 0 代表缺测。逐查询的污染率和逐结果的污染率保留各自口径，禁止直接求同一均值。把召回、完整性、时延和成本作为并列指标；任何平均分都不得冲掉已发生的过期或未来泄漏。

## 四类语料与许可

| 文档域 | 采集要求 | 权利核对 |
| --- | --- | --- |
| 工程标准与手册 | 优先 NIST FIPS、SP、IETF RFC 或明确许可的硬件手册。草案、终稿、勘误、替代关系分别登记，跨 RFC 比对限定共同主题。 | NIST 美国联邦作品按相应声明署名，核对第三方素材。RFC 按 IETF Trust 条款保留原文及版权声明，单独检查派生限制。 |
| 财务报告与重述 | 用 EDGAR CIK、财政期间、原申报与各次 10-K/A 的 accession 串联。区分纯行政附件、局部修改与财务事实重述，保全原始 iXBRL、披露时间、币种及单位。 | SEC 对公开申报内容提供再利用说明，逐件检查附件及第三方权利，遵守抓取速率和访问政策。 |
| 学术论文演进 | 优先逐版明确 CC BY 或 CC0 的 arXiv 论文。冻结明确的版本 URL，登记作者、署名变化、正文章节、表格和图。 | 逐版记录许可。ColPali v1/v2 为 CC0。RAG Survey v1/v2 仅为 arXiv 非独占分发，导出登记信息、源链接和校验值，原件供本地验证。 |
| 法规、SOP 与可控演进 | 选 FDA 指南的草案、终稿或替代关系。合成对照使用固定种子生成 SOP，覆盖段落移位、数值替换、删除、延期发布、有限期更正、跨页表格和对照图。 | 按文件来源确认 FDA 联邦作品及 ICH、标准组织等第三方权利。合成生成器注明代码和产物许可，保持无个人信息和真实内部材料。 |

来源：[NIST 许可](https://www.nist.gov/open/license) · [IETF 版权条款](https://www.ietf.org/process/ipr/) · [SEC EDGAR 访问政策](https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data) · [FDA 网站政策](https://www.fda.gov/about-fda/about-website/website-policies) · [RAG Survey v1](https://arxiv.org/abs/2312.10997v1) · [RAG Survey v2](https://arxiv.org/abs/2312.10997v2) · [ColPali v1](https://arxiv.org/abs/2407.01449v1) · [ColPali v2](https://arxiv.org/abs/2407.01449v2)

## 冻结与标注门槛

1. 为每个版本记录原始来源、修订关系、内容类型、采集日期、字节 SHA-256、物理页数、时序证据、权利人、许可链接和可再分发范围。原始字节与提取后的文件分别校验。注册状态 `verified_local` 表示原始文件已经冻结并通过本地校验，`catalog_candidate` 表示已确认来源元数据，候选不记录 SHA-256 或本地路径。
2. 发布前按原件、缩略图、截取图、派生文本、标注五类分别核对第三方权利、署名、司法辖区、再分发与上传限制。仅公开可合法分享的对象，其他版本使用来源链接与校验值。无法确定的权利范围保留为待审核。PDF 可能包含事后追加的封面或撤回通知，按独立事件标注。首次发布时不可知的内容须从历史金标准排除。现有 NIST 草稿冻结件保留了后附撤回页，Exp 5 历史引文以正文为准。
3. 双人盲标时独立提交有效与可知区间、目标页、章节、前后变更定位及原因。按文档族切分调参与留出数据，版本兄弟不得跨分区。先锁定原始标注，再按领域和任务分别计算 IAA。可见性与单一变更类别采用 Cohen κ ≥ 0.80，并报告原始一致率。多条精确引文或变更集合采用逐例双向匹配的宏平均 F1 ≥ 0.85，分层样本量至少 20。类别单一导致 κ 无定义时增加有差异的样本，同时报告适用的原始一致率。未达门槛时修订手册、盲标重跑。分歧由第三人核对原件裁定，冻结双标、裁定、语料和查询哈希。五对本地 PDF 的字节校验与现有查询锚点校验已可执行，正式双盲 IAA 仍需要人工标注记录。
4. 冻结后须固定语料版本、查询组、K、硬件、解析/嵌入/重排版本、索引参数、时点规则、重复次数与随机种子。自动核对原始页标或锚点，记录失败样例，缺失或变更的版本使该次可比性核验失败。以每个文档族为重抽样单位计算区间，并保留各次重复、原始分母与错误类型。

## 本地运行与评分卡

```bash
uv run --no-sync python benchmarks/run_livingdocbench.py \
  --verify-local --output /tmp/livingdocbench-verify.json
uv run --no-sync python benchmarks/run_livingdocbench.py \
  --mode offline --output /tmp/livingdocbench-scorecard.json
```

[数据注册表](../benchmarks/fixtures/livingdocbench-v1-catalog.json) 默认从 `benchmarks/datasets/` 核对 5 对 PDF 的哈希与物理页数。可通过 `--catalog` 和 `--datasets` 指定本地路径。候选只列出 ID。文件缺失、哈希或页数异常时输出失败项并设置非零退出码。本地校验不会下载原件，原件源地址由注册表提供。

离线模式先完成原件校验，并校验 Exp 5 查询集与注册表的版本钉住字段一致。Stage-0 实跑控制组和三对 FIPS 的全量重建、全量解析加缓存、增量更新。默认各重复一次，可用 `--stage0-repeat` 提高重复次数。Exp 5 实跑 72 道金标准问题和最小规模烟测，使用本地模拟模型，计费请求必须为零。Exp 6 的真实数据库 Churn、引擎及视觉消融来自按 manifest 校验的既有证据，评分卡记录其哈希和生成时间。整个流程使用临时库和缓存。[Stage-0](../benchmarks/run_stage0.py) · [Exp 5](../benchmarks/run_exp5_tree_vs_pageindex.py) · [Exp 6 manifest](../benchmarks/evidence/exp6-ablation-churn-2026-12-06/manifest.json)

根字段 `schema_version` 为 `1`，`report` 为 `LivingDocBench v1 Scorecard`，`mode` 为 `verify_local` 或 `offline`。离线完成时 `evidence` 包含数据来源、模式、环境与分母，`dimensions` 有固定六个维度，`supplemental` 保留 Exp 6 视觉消融。Stage-0 时态数据使用断言通过数与总断言数，Exp 5 使用查询宏平均，Exp 6 的 `ghost_recall_rate` 和 `future_leak_rate` 使用返回结果作分母，位于 `high_churn_stability.exp6_frozen.series`。现有 Exp 5 变更比较遵循其冻结的类别与定位协议，离线数值取对应实验臂的实际输出。Stage-0 有失败时仍写评分卡，标记 `complete_with_failed_checks`，进程返回非零。
