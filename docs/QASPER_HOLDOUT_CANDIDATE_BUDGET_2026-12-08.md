# QASPER 留出集融合候选预算配对诊断（2026-12-08）

产品默认候选预算保持 **8**。

同一条融合排序上，短锚点进入排序输入窗口的题数从 6/36 增到 20/36，净增 14 题、丢失 0 题。题级 95% 区间为 [0.2222, 0.5556]，按文档聚类的 95% 区间为 [0.2286, 0.5667]（均值均为 14/36 = 0.3889；10,000 次 Bootstrap，种子 20261206）。无重排时实际前五仍是 3/36。这个结果只确认候选窗口的理论覆盖上限，采纳门槛还需要真实重排效果和独立语料复核。

## 预先冻结

只改一件事：排序输入窗口从产品默认 `rerank_candidates = 8` 放到 20。PyMuPDF（`pymupdf-xycut-fallback`）、`mock-hash-384`、RRF、目录加权、已知文档范围、`top_k = 5`、`latency_mode = fast`、重排器 `none` 都保持不动。20 是已知文档范围内不改变召回深度的最宽预算：两臂 `recall_k` 都是 80。再加到 21 就会把召回深度一起改掉，所以没有把 21 放进本轮。

主指标是生产环境视觉保留函数之后，短锚点是否落在该窗口里。这是后续重排器 Recall@5 的上界：锚点在窗口内，理想重排器才可能把它放进前五；锚点不在窗口内，重排器看不到它。实际前五是无重排器时融合顺序的前 5 条。

机制上界同时要求：36/36 源锚点可核对、两臂融合排序一致、前五不变、窗口没有丢失、题级和文档聚类区间下界都严格大于 0、净增至少 5 题。采纳还要再加上真实重排器和独立语料。门槛保存在 [冻结协议](../benchmarks/qasper_candidate_budget_metrics.py)。

## 实测

12 篇公开 PDF、36 道冻结题全部通过源页锚点核对，36/36 锚点留在某个正文切片里。解析器是 `pymupdf-xycut-fallback`，PyMuPDF 2.2（MuPDF 1.28.6），入库 3,654 个切片。同一题先以预算 8 检索，再以预算 20 检索。36 题的融合排序摘要全部一致，引擎返回的前五与窗口截断的前五一致，名次和窗口成员没有因视觉保留而分叉。

| 阶段 | 题数 |
| --- | ---: |
| 原始页与索引切片都有锚点 | 36/36 |
| 进入融合列表 | 23/36 |
| 融合名次 1–5，且实际前五命中 | 3/36 |
| 融合名次 6–8，已在默认窗口内 | 3/36 |
| 融合名次 9–20，加宽窗口后新进入 | 14/36 |
| 融合名次 21 及以后 | 3/36 |
| 已索引但未进融合列表 | 13/36 |

默认窗口命中 6/36，预算 20 的窗口命中 20/36。多出来的 14 题就是名次 9–20 的那 14 题。名次 6–8 的 3 题已经在默认窗口里，加宽预算不会把它们送进前五。13 道已索引却未进融合列表的题，以及 3 道名次在 21 之后的题，也不在这次加宽的覆盖范围内。

无重排器的前五两臂都是 3/36。预算从 8 改到 20 没有改变实际返回。

## 按文档的配对区间

区间是文档内部按题重抽样。题量只有 2–5，区间会塌成一个点（该文档每题差值相同）或碰到 0。预先冻结的判断用的是上面那条 12 篇文档聚类区间，不是下表里单独一篇论文的区间。

| 文档 | 题数 | 窗口 8 | 窗口 20 | 前五 | 配对差 | 95% 区间 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| 1612.05202 | 3 | 1 | 3 | 1 | 0.667 | [0.000, 1.000] |
| 1703.05320 | 2 | 0 | 2 | 0 | 1.000 | [1.000, 1.000] |
| 1802.02614 | 4 | 3 | 3 | 1 | 0.000 | [0.000, 0.000] |
| 1907.00937 | 2 | 1 | 1 | 0 | 0.000 | [0.000, 0.000] |
| 1909.02855 | 2 | 0 | 2 | 0 | 1.000 | [1.000, 1.000] |
| 1910.03355 | 5 | 0 | 2 | 0 | 0.400 | [0.000, 0.800] |
| 1910.10762 | 4 | 0 | 2 | 0 | 0.500 | [0.000, 1.000] |
| 1912.03010 | 2 | 0 | 0 | 0 | 0.000 | [0.000, 0.000] |
| 1912.07076 | 3 | 0 | 1 | 0 | 0.333 | [0.000, 1.000] |
| 2001.05540 | 2 | 1 | 1 | 1 | 0.000 | [0.000, 0.000] |
| 2003.08437 | 3 | 0 | 2 | 0 | 0.667 | [0.000, 1.000] |
| 2004.02214 | 4 | 0 | 1 | 0 | 0.250 | [0.000, 0.750] |

## 逐题

融合名次是预算 8 那次检索的名次；两臂排序一致，预算 20 的名次相同。`—` 表示锚点不在融合列表里。窗口列是截断上界，前五列是无重排器的实际命中。

| 题 | 文档 · 页 | 融合名次 | 池大小 | 窗口 8 | 窗口 20 | 前五 | 问题 |
| ---: | --- | ---: | ---: | --- | --- | --- | --- |
| 1 | 1907.00937 · 7 | — | 28 | 否 | 否 | 否 | What were the baseline methods? |
| 2 | 1907.00937 · 5 | 8 | 23 | 是 | 是 | 否 | What dataset is used for training? |
| 3 | 2001.05540 · 3 | 1 | 16 | 是 | 是 | 是 | Is this model trained in unsuperized manner? |
| 4 | 2001.05540 · 3 | — | 22 | 否 | 否 | 否 | How much is BELU score difference between proposed approach and insertion-only method? |
| 5 | 1802.02614 · 9 | 7 | 25 | 是 | 是 | 否 | how does end of utterance and token tags affect the performance |
| 6 | 1802.02614 · 1 | — | 14 | 否 | 否 | 否 | what are the baselines? |
| 7 | 1802.02614 · 5 | 4 | 28 | 是 | 是 | 是 | what kind of conversations are in the douban conversation corpus? |
| 8 | 1802.02614 · 6 | 6 | 38 | 是 | 是 | 否 | what pretrained word embeddings are used? |
| 9 | 2004.02214 · 6 | 61 | 68 | 否 | 否 | 否 | Is there a metric that also rewards good stylistic response? |
| 10 | 2004.02214 · 5 | — | 49 | 否 | 否 | 否 | What are existing baseline models on these benchmark datasets? |
| 11 | 2004.02214 · 4 | — | 41 | 否 | 否 | 否 | On what two languages is experimented on? |
| 12 | 2004.02214 · 4 | 9 | 53 | 否 | 是 | 否 | What three benchmark datasets are used? |
| 13 | 1910.10762 · 1 | — | 10 | 否 | 否 | 否 | What sizes were their datasets? |
| 14 | 1910.10762 · 2 | 10 | 16 | 否 | 是 | 否 | How many layers does their model have? |
| 15 | 1910.10762 · 1 | 24 | 33 | 否 | 否 | 否 | What is their model's architecture? |
| 16 | 1910.10762 · 2 | 11 | 19 | 否 | 是 | 否 | What languages did they use? |
| 17 | 1909.02855 · 2 | 9 | 21 | 否 | 是 | 否 | What are the three SOTA models evaluated? |
| 18 | 1909.02855 · 8 | 10 | 57 | 否 | 是 | 否 | What is the morphological constraint added? |
| 19 | 2003.08437 · 3 | 15 | 28 | 否 | 是 | 否 | What inter-annotator agreement did they obtain? |
| 20 | 2003.08437 · 3 | 9 | 34 | 否 | 是 | 否 | How did they annotate the corpus? |
| 21 | 2003.08437 · 4 | — | 33 | 否 | 否 | 否 | What is the size of the corpus? |
| 22 | 1912.03010 · 1 | — | 13 | 否 | 否 | 否 | How do they define their tokens (words, word-piece)? |
| 23 | 1912.03010 · 4 | — | 22 | 否 | 否 | 否 | By how much do they outperform existing state-of-the-art model on end-to-end Speech recognition?s |
| 24 | 1912.07076 · 5 | 33 | 37 | 否 | 否 | 否 | By how much did the new model outperform multilingual BERT? |
| 25 | 1912.07076 · 2 | 16 | 20 | 否 | 是 | 否 | What previous proposed methods did they explore? |
| 26 | 1912.07076 · 2 | — | 28 | 否 | 否 | 否 | What was the new Finnish model trained on? |
| 27 | 1910.03355 · 6 | 12 | 22 | 否 | 是 | 否 | What previous approaches are presented for comparison? |
| 28 | 1910.03355 · 5 | — | 11 | 否 | 否 | 否 | What kind of data is used to train the model? |
| 29 | 1910.03355 · 4 | — | 20 | 否 | 否 | 否 | Does proposed approach use neural networks? |
| 30 | 1910.03355 · 4 | — | 11 | 否 | 否 | 否 | What machine learning techniques are used in the model architecture? |
| 31 | 1910.03355 · 5 | 10 | 11 | 否 | 是 | 否 | What language(s) is the model tested on? |
| 32 | 1612.05202 · 4 | 20 | 26 | 否 | 是 | 否 | Do they compare against manually-created lexicons? |
| 33 | 1612.05202 · 3 | 3 | 19 | 是 | 是 | 是 | Do they compare to non-lexicon methods? |
| 34 | 1612.05202 · 1 | 16 | 16 | 否 | 是 | 否 | What language pairs are considered? |
| 35 | 1703.05320 · 8 | 15 | 19 | 否 | 是 | 否 | what is the baseline model |
| 36 | 1703.05320 · 4 | 15 | 84 | 否 | 是 | 否 | What contribute to improve the accuracy on legal question answering task? |

## 限制

这是截断上界。重排器没有运行，mock 重排器也没有运行。`mock-hash-384` 是仓库内的确定性哈希嵌入，不是原先的 MiniLM。查询限定在标注所属文档，文档范围不是本轮因素。短锚点命中不能代替完整证据或答案正确性。这 12 篇、36 题就是既有冻结留出集，本轮没有新增公开文档。单篇文档的区间多数碰到 0，不能单独当成显著改进。

因此实际返回的前五没有变化。把默认预算改成 20，在当前这条无重排路径上不会提高这 36 题的前五命中。

## 复现

冻结清单与 PDF 校验值不一致时脚本会直接退出。单元测试锁定预算、召回深度公式和“上界成立仍保留默认”的判断，不读取 PDF。

```bash
.venv/bin/python -m pytest -q tests/test_qasper_holdout_candidate_budget.py
.venv/bin/python -u benchmarks/run_qasper_holdout_candidate_budget.py
```

逐题归档在 [result.json](../benchmarks/evidence/qasper-holdout-candidate-budget-2026-12-08/result.json)。

## 真实 MiniLM 重排补测

对同一 12 篇 PDF 和 36 题做两次 CPU ONNX 运行。两次使用 PyMuPDF、all-MiniLM-L6-v2 嵌入、已知文档范围和 ms-marco-MiniLM-L6-v2 重排器，仅调整重排候选数。两次运行各自的无重排基准前五都命中 11/36，并且逐题名次一致。

| 重排候选数 | 首位短锚点命中 | 前五短锚点命中 | 前五命中且章节定位正确 | 本地查询 P50 |
| --- | ---: | ---: | ---: | ---: |
| 8 | 5/36 | 12/36 | 8/36 | 370.4 ms |
| 20 | 8/36 | 18/36 | 13/36 | 578.3 ms |

前五净增 6 题，丢失 0 题，按文档聚类的配对 95% 区间为 **+5.13 至 +31.43 个百分点**（10,000 次 Bootstrap，种子 20261206）。首位净增 3 题，区间为 0 至 +18.42 个百分点。P50 来自两次本地运行，受并发负载影响。实验重复使用同一留出集、限定已知文档范围，未覆盖开放语料搜索或既有表单与多模态保护集。预算 8 保留为产品默认，本轮不加入 Lab。

[预算 8 逐题证据](../benchmarks/evidence/qasper-holdout-candidate-budget-2026-12-08/minilm-crossencoder-8.json) · [预算 20 逐题证据](../benchmarks/evidence/qasper-holdout-candidate-budget-2026-12-08/minilm-crossencoder-20.json)

安装 `onnxruntime` 和 `tokenizers`，用同一组本地权重替换下面的路径，分别以 8 和 20 运行。

```bash
for budget in 8 20; do
  .venv/bin/python benchmarks/run_weak_retrieval_closeout.py \
    --model /path/to/embedding.onnx --tokenizer /path/to/embedding-tokenizer.json \
    --reranker-model /path/to/reranker.onnx --reranker-tokenizer /path/to/reranker-tokenizer.json \
    --fixture benchmarks/fixtures/qasper_weak_holdout.json \
    --pdfs benchmarks/datasets/qasper-weak-holdout --known-document \
    --rerank-candidates "$budget" --output "minilm-crossencoder-$budget.json"
done
```

| 本地文件 | SHA-256 |
| --- | --- |
| 嵌入模型 | `b941bf19f1f1283680f449fa6a7336bb5600bdcd5f84d10ddc5cd72218a0fd21` |
| 嵌入 tokenizer | `be50c3628f2bf5bb5e3a7f17b1f74611b2561a3a27eeab05e5aa30f411572037` |
| 重排模型 | `3573b6b9593cb2f75987a31815d409ca3dd8808629118fd20451bb1a5d90cec7` |
| 重排 tokenizer | `d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66` |
