# 弱结构正文检索收口验收

## 冻结基线与诊断结论

复用原有 8 篇 QASPER PDF、27 道题、同一 MiniLM 向量、SQLite 与 PyMuPDF 解析路径。按原口径，QASPER 查询限定在标注所属文档，表单组用五篇文档共库检索。正文命中沿用指定原始 PDF 页上的十词锚点。逐题同时核对短锚点、章节和可对齐的 QASPER 原标支持段落。短锚点召回不能代替完整证据或答案正确性。 [冻结基线](WEAK_RETRIEVAL_RELEASE_ACCEPTANCE.md) · [QASPER 原始标注来源](https://huggingface.co/datasets/allenai/qasper)

| 证据所到阶段 | 混排题数 |
| --- | ---: |
| 对应原始 PDF 页及解析后页文本都有锚点 | 27/27 |
| 至少一个正文切片仍有完整锚点 | 24/27 |
| 实际融合池含锚点 | 18/27 |
| 现有候选预算 12 下，进入实际排序输入 | 9/27 |
| 实际前五含锚点 | 4/27 |
| 实际前五同时对应标注章节 | 3/27 |

23 道前五落榜题中，3 道的锚点横跨解析单元，6 道已有切片却没有进入实际融合池，9 道在候选预算处掉出，5 道进入排序输入但未进前五。召回可对照的集合级词法与稠密候选，每通道前 50 或前 100 的并集均只覆盖 17/27。该扩池探针在文档范围过滤前取集合排名，不包含应用的目录补召回及限定文档兜底，因此不能与实际融合池直接等同。

对照短锚点可定位损失阶段。QASPER 的完整段落还可能有脚注、公式、引用符号及 PDF 版面差异，本次整段精确字符串匹配只作为诊断记录，不能据此把短锚点命中视为完整段落保留，也不能据此将其余题全部归为解析缺失。原基准未提供逐题像素框真值，引用检查采用文档、页码和章节。

## 单一候选

试验只改变查询期定向重排。对现有融合列表使用最多 20 条候选，接入现有 accurate 重排分支，使用 ARM64 INT8 ONNX 的 `cross-encoder/ms-marco-MiniLM-L6-v2`，最终仍返回 5 条。该候选预算保持本轮基线的首轮召回深度，未更换切片、嵌入模型、词法通道或目录策略。候选仅进入隔离评测。 [模型权重](https://huggingface.co/cross-encoder/ms-marco-MiniLM-L6-v2/tree/main/onnx)

留出集从同一公开测试标注中按文档抽取。排除原 8 篇，按 `SHA-256("deltarag-weak-holdout-v1/" + arXivID)` 排序后，选头 12 篇可下载、无表单控件、有图像或足够绘图对象且至少有一道证据可对齐的问题的论文。冻结得到 36 道题。留出数据在候选验收前锁定，候选没有根据留出结果进行调整。 [冻结清单](../benchmarks/fixtures/qasper_weak_holdout.json)

## 正式验收与取舍

**保留稳定实现。** 扩大重排输入后，混排正文找回 6 题，但表单净丢 2 题，SS-4 第 12 行从第一跌出前五。短字段在冻结基线已经命中，改变排序后却被挤出，扩大排序预算无法保护精确字段。此次不再追加字段规则或试另一分支。普通查询继续默认单跳。

| 指标 | 同轮稳定基线 | 候选 | 补齐 / 丢失 | 原门槛 |
| --- | ---: | ---: | ---: | --- |
| 既有混排正文 Recall@5 | 4/27 | 10/27 | 6 / 0 | 超过 4/27，通过 |
| 既有表单正文 Recall@5 | 28/40 | 26/40 | 3 / 5 | 至少 28/40，未通过 |
| SS-4 第 12 行正文排名 | 1 | 前五外 | — | 第 1，未通过 |
| 12 篇留出论文正文 Recall@5 | 11/36 | 18/36 | 8 / 1 | 净收益为正 |

混排组基线与原冻结记录逐题一致。表单组总分和 SS-4 秩一致，四题的命中身份与上次记录不同。本表补齐、丢失按同一隔离索引上的配对结果计算。

混排补回第 3、16、18、20、22、25 题。表单丢失 4506-T 的纳税人识别号和当前通讯地址、W-9 街道地址、SS-4 的商号及会计年度结束月份，补回 W-9 的被忽略实体说明和伪证处罚声明、1040 的户主申报身份。

留出集新增命中分布于 7 篇论文，其中 1 篇同时丢失 1 题。带正确章节的正文命中从 8/36 升至 13/36。留出结果说明该候选能改善本批未见论文的正文排名，适用范围为已知文档内的短锚点召回。

单轮本机 P95（稳定基线 → 候选）分别为混排 192 → 879 ms、表单 173 → 476 ms、留出 258 → 695 ms。每题先跑基线再跑候选，数字仅用于本地成本观察。候选同时改变排序预算与排序模型，本轮未拆分两者的独立贡献。

## 逐题诊断

“扩池首名”是集合级单通道前 100 中被标注证据首次出现的位置。“候选截断”以实际预算和视觉候选保留规则后的输入列表为准，因此可能发生在融合总排名为 12 时。

| 题号 | 文档 · 页 | 问题 | 融合池首个证据排名 | 扩池向量 / 词法首名 | 首个失败阶段或命中 |
| ---: | --- | --- | ---: | --- | --- |
| 1 | 1604.02038 · 4 | What baselines did they compare with? | — | — / — | 未进融合池 |
| 2 | 1604.02038 · 2 | Which tasks are explored in this paper? | — | — / — | 未进融合池 |
| 3 | 1611.06322 · 6 | What previous methods do they compare against? | 12 | — / 29 | 前五排序 |
| 4 | 1611.06322 · 5 | What is their evaluation metric? | 1 | 14 / 32 | 正文与章节命中 |
| 5 | 1611.06322 · 1 | Are their methods fully supervised? | — | — / — | 未进融合池 |
| 6 | 1611.06322 · 5 | Do they build a dataset of rumors? | 23 | 12 / — | 候选截断 |
| 7 | 1611.06322 · 5 | What languages do they evaluate their methods on? | — | — / — | 切片边界 |
| 8 | 1611.06322 · 3 | How do they define rumors? | 41 | 31 / — | 候选截断 |
| 9 | 1805.11937 · 4 | What morphological typologies are considered? | 35 | 8 / — | 候选截断 |
| 10 | 1805.11937 · 4 | Does the model consider both derivational and inflectional morphology? | 19 | 43 / 21 | 候选截断 |
| 11 | 1805.11937 · 3 | What type of morphological features are used? | 1 | 4 / 3 | 正文与章节命中 |
| 12 | 1810.02229 · 1 | What are the contributions of this paper? | 3 | — / 3 | 正文与章节命中 |
| 13 | 1810.02229 · 4 | What are the baselines this paper uses? | — | — / — | 未进融合池 |
| 14 | 1904.09131 · 1 | What is the accuracy of this model compared to sota? | — | — / — | 未进融合池 |
| 15 | 1909.04387 · 3 | How do data-driven models usually respond to abuse? | 35 | — / — | 候选截断 |
| 16 | 1909.04387 · 2 | How much data did they gather from crowdsourcing? | 9 | 8 / — | 前五排序 |
| 17 | 1909.04387 · 5 | How many different strategies were evaluated? | 4 | 72 / 12 | 正文命中，章节未匹配 |
| 18 | 1909.09070 · 3 | What datasets are used in this paper? | 7 | 7 / — | 前五排序 |
| 19 | 1909.09070 · 3 | What language are the captions in? | — | — / — | 未进融合池 |
| 20 | 1909.09070 · 4 | What ad-hoc approaches are explored? | 14 | — / 20 | 候选截断 |
| 21 | 1909.09070 · 4 | What supervised baselines did they compare with? | — | — / — | 切片边界 |
| 22 | 1909.09070 · 3 | Is the data specific to a domain? | 8 | 44 / — | 前五排序 |
| 23 | 1909.09070 · 3 | Where do their figure and captions come from? | 17 | 65 / 8 | 候选截断 |
| 24 | 1911.10742 · 3 | How big is the ANTISCAM dataset? | 24 | 81 / 9 | 候选截断 |
| 25 | 1911.10742 · 3 | How is intent annotated? | 12 | 7 / 64 | 候选截断 |
| 26 | 1911.10742 · 5 | What are the baselines outperformed by this work? | — | — / — | 切片边界 |
| 27 | 1911.10742 · 6 | What are the evaluation metrics and criteria used to evaluate the model performance? | 7 | 52 / 3 | 前五排序 |

## 复现

用 [QASPER 评测入口](../benchmarks/run_qasper_mixed.py) 的 `fixture_from_gold` 从官方测试标注和原 8 篇 PDF 生成冻结清单。对该清单使用下列诊断入口。依赖为 DeltaRAG 的本地 Python 环境及 `onnxruntime`、`tokenizers`。表单组使用 [原表单清单](../benchmarks/fixtures/public_weak_layout.json)，留出组使用上文冻结清单。

```bash
uv run python benchmarks/run_weak_retrieval_closeout.py \
  --pdfs /path/to/qasper-pdfs --fixture /path/to/mixed.json \
  --gold /path/to/qasper-test-v0.3.json --known-document --diagnose \
  --model /path/to/minilm.onnx --tokenizer /path/to/minilm-tokenizer.json \
  --output /tmp/weak-diagnostic.json
```

正式对照将 `--diagnose` 替换为 `--reranker-model /path/to/model_qint8_arm64.onnx --reranker-tokenizer /path/to/reranker-tokenizer.json`。脚本对同一份隔离索引逐题先跑稳定基线，再跑候选。表单组省去 `--known-document`。输出包括 PDF 校验值、基线与候选逐题名次及耗时。候选权重 SHA-256 为 `3573b6b9593cb2f75987a31815d409ca3dd8808629118fd20451bb1a5d90cec7`，冻结留出清单 SHA-256 为 `b9375325d8bd93e87c885ad1935301c2931cfc4566371f6de15275983cc7f5c4`。
