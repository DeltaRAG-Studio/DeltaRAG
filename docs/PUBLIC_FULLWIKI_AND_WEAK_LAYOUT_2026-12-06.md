# FullWiki、表单短字段召回和非表单混排复测

## 官方 FullWiki 开发集

在校验 MD5 `3f41d640a8ebbcad4f598140750c24f8` 的 BEIR Lucene 全量索引上实测，打开后核对为 5,233,329 个 Wikipedia 摘要。评估官方 FullWiki 开发集的 360 道题。先复测上一轮从前 300 道均匀抽出的同一批 120 道，再从偏移 1500、3200、4900 和 6500 各取 60 道独立题。两份官方验证配置的题号、问题和支持文档标注按题配对。distractor 配置仅用于按支持句下标恢复金标句子，不参与任何检索查询或候选构造。[FullWiki 官方语料说明](https://hotpotqa.github.io/wiki-readme.html) · [BEIR 索引说明](https://castorini.github.io/pyserini/2cr/beir.html) · [官方问题数据镜像](https://huggingface.co/datasets/hotpotqa/hotpot_qa)

各臂都用同一 Anserini BM25，每轮取 6 段，追查臂至多多检索一轮，最终最多保留 6 段。此次测的是全量语料下的稀疏检索，上一轮小规模 MiniLM 混合检索结果应单独看。

| 策略 | 原 120 题 | 新 240 题 | 合计完整证据链@6 | 补齐 / 丢失 | 检索调用 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 单跳 | 51/120 | 93/240 | 144/360 | — | 360 |
| 固定追查 | 48/120 | 103/240 | 151/360 | 15 / 8 | 720 |
| 按需追查 | 56/120 | 98/240 | 154/360 | 14 / 4 | 511 |
| 按需改写 | 56/120 | 102/240 | 158/360 | 18 / 4 | 511 |

按需改写相对单跳净增 14 题，增加 151 次调用，未校正的配对精确 McNemar 双侧 p = 0.00434。相对按需追查，改写补齐 7 题且丢失 3 题，差异仍小。另做一轮只扩大单跳候选池的诊断，前 20 段已含完整证据链的题从 144 道增加到 188 道。单跳前六失败的 216 道题中，44 道可以先尝试把已有候选排进前六，其余 172 道仍缺至少一条证据，值得单独比较追查和改写。生产默认仍为单跳。

复跑入口为 `benchmarks/run_hotpot_fullwiki.py`。传入 FullWiki Rows JSON 的路径列表（`--fullwiki`）、与题号配对的 distractor 金标 JSON（`--gold`）、解压后的索引目录（`--index`）、Anserini 0.25.0 fat jar（`--anserini`），并指定 `--samples` 和 `--output`。逐题结果、原始评分及弱结构数据保存在本地 `benchmarks/runs/public-fullwiki-2026-12-06/`。

## SS-4 的召回回退

针对原报告中询问会计年度结束时间的一题，复跑了同一批五份 PDF 和相同的 MiniLM。拆分后的行 12 仍是关键词通道第一，BM25 得分从 13.36 变为 14.27。失去同一印刷行的上下文后，余弦分数从 0.551 降至 0.472，RRF 排名由第 1 降至第 6。目标文本仍存在，也已有正确的字段定位。

在 RRF 中仅对具备页内行号、长度不超过 12 个词且领先下一条词法候选至少 25% 的首位短字段检查共享词组。匹配后增加原首位词法贡献的 25%，其余候选继续按原规则融合。此改动无需重建嵌入。行 12 回到第 1，40 题正文 Recall@5 从上轮修复前的 27/40 恢复到 28/40，Recall@1 从 17/40 恢复到 18/40。正确章节或行号定位维持 39/40，前五同时命中正文和位置由 26/40 提高到 27/40。SS‑4 的行 8b 仍误归到行 8a。[表单 PDF](https://www.irs.gov/pub/irs-pdf/fss4.pdf) · [固定人工标注](../benchmarks/fixtures/public_weak_layout.json)

## 无表单控件的混排 PDF

选用 QASPER 官方测试集对应的八份原始 arXiv PDF，共 71 页，其中 33 页含图像或多条矢量绘制指令。逐页确认没有 PDF 表单控件。28 道标注题中，27 道可以将至少一个有章节标签的人工证据段通过唯一十词锚点对齐至原 PDF，纳入同一批评估。各题使用 QASPER 提供的目标论文范围，使用同一 MiniLM、SQLite 与前五预算。两臂保留相同的版面提取策略，一臂在解析时关闭自动标题判断，另一臂沿用正常推断。章节对照忽略印刷编号。[QASPER 论文](https://aclanthology.org/2021.naacl-main.365/) · [官方测试数据说明](https://huggingface.co/datasets/allenai/qasper/blob/main/dataset_infos.json)

| 指标 | 关闭标题判断 | 正常推断 |
| --- | ---: | ---: |
| 索引中可找到正文证据片段 | 24/27 | 24/27 |
| 章节定位正确 | 0/27 | 18/27 |
| 正文证据 Recall@5 | 2/27 | 4/27 |
| 正文与正确章节同时进入前五 | 0/27 | 3/27 |

这批增益集中在章节定位。正常推断仍有证据段被归到作者姓名、arXiv 版记下的错误标题或前一小节。只评估能与原 PDF 对齐的文字锚点，表格单元格、图片答案和其他文档类型需要独立标注。

## 可用于 DeltaRAG 的非图谱方法

| 方法 | 值得复用的机制 | 对照方式 |
| --- | --- | --- |
| IRRR | 根据已找到的证据从问题和正文选出追查词。每轮重排，并用当前证据可回答性判断是否结束。 | 优先复用现有召回器和重排器，对照缺口追查与当前整句追加；使用相同结果预算。 |
| IRCoT | 每轮从已检索证据生成一个中间陈述，再用陈述继续检索。 | 将生成约束为一条附证据编号的候选陈述，检查是否真的补齐句级证据，并记录模型调用和尾延迟。 |
| BeamDR / Beam Retrieval | 每轮保留少数竞争证据链，减小首个桥接候选选错带来的影响。 | 对照束宽 1 和 2，固定新增召回次数与候选总量，重排问题与整条候选链。 |
| MDR / Baleen | 以问题加已有证据为下轮检索输入，使用训练过的多跳编码器或对旧证据做压缩。 | 用同一开发集先测候选召回上限，再衡量模型接入或重建索引的增益。 |

[IRRR 论文](https://aclanthology.org/2021.emnlp-main.292/) · [IRRR 实现](https://github.com/beerqa/IRRR) · [IRCoT 论文](https://aclanthology.org/2023.acl-long.557/) · [IRCoT 实现](https://github.com/StonyBrookNLP/ircot) · [BeamDR 论文](https://arxiv.org/abs/2104.05883) · [BeamDR 实现](https://github.com/henryzhao5852/BeamDR) · [Beam Retrieval 论文](https://aclanthology.org/2024.naacl-long.96/) · [MDR 论文](https://arxiv.org/abs/2009.12756) · [MDR 实现](https://github.com/facebookresearch/multihop_dense_retrieval) · [Baleen 论文](https://arxiv.org/abs/2101.00436) · [Baleen 实现](https://github.com/stanford-futuredata/baleen)

首选低成本实验是扩大首轮候选池、保留首跳已有证据，再做带停止条件的缺口追查与证据对重排。把失败按首轮候选池中有零条、一条或两条支持文档拆开。以完整证据链和被替换掉的正确证据为主要指标，分别记录桥接题与比较题的收益和调用量。完整链在池内而未进入最终前六时，优先调整选择和重排；池内缺少支持文档时，再比较 IRRR 式改写与证据条件编码器。普通查询继续默认单跳。

## 初始化权限

重查了上一轮失败的用例。此前按库授权在运行初始化门禁前把 `docs:write` 转成 `docs:read`，公开绑定且尚未创建管理员的实例因此没经过写入门禁。当前工作树只在已初始化时做权限映射，随后检查该知识库的读写授权。初始化权限和身份访问相关的 20 项回归已通过。[权限入口](../src/deltarag/interfaces/deps.py#L139) · [初始化回归](../tests/test_settings_security.py#L288)
