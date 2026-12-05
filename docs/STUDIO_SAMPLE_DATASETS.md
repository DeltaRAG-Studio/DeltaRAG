# Studio 公开示例数据与评测方法

## 调研结果

| 项目 | 官方评测方案 | DeltaRAG 对应能力 |
| --- | --- | --- |
| LlamaIndex | 提供 BEIR 和 HotpotQA 评估入口。BEIR 使用查询、语料与相关性标注，HotpotQA 提供跨文档问题、答案及支持事实。 [LlamaIndex 源码](https://github.com/run-llama/llama_index/blob/main/llama-index-core/llama_index/core/evaluation/benchmarks/__init__.py) · [HotpotQA 原始项目](https://hotpotqa.github.io/) | SciFact 和 NFCorpus 对照检索排名，HotpotQA 检查是否同时找齐两份证据。 |
| Haystack | 分别评估检索文档和生成答案，提供 Recall、MRR、nDCG 和 Faithfulness 等评估器。 [Haystack 官方文档](https://docs.haystack.deepset.ai/docs/evaluation) | 先核对来源，再核对参考答案。同一份结果中可以辨认漏召回和答错之间的区别。 |
| LightRAG | 提供基于真实 API 的 RAGAS 评估流程。 [LightRAG 官方评估说明](https://github.com/HKUDS/LightRAG/blob/main/lightrag/evaluation/README_EVALUASTION_RAGAS.md) · [Ragas 指标](https://docs.ragas.io/en/v0.4.4/concepts/metrics/available_metrics/) | 有模型和固定测试集时可进一步测忠实度与上下文精度。Studio 的参考问题可以先在人工复核中使用。 |
| ViDoRe | 用问题和真实财报页面验证视觉文档检索。 [TAT-DQA 数据集](https://huggingface.co/datasets/vidore/tatdqa_test) | 直接以图像入库，核对正确页和参考答案，无需 OCR。 |

## Studio 导入范围

- **SciFact、NFCorpus 与 FiQA-2018**各选三条官方查询，保留所有正例和分级标注，再从同一语料选取词法相似的候选。FiQA 来自金融问答论坛，用来补齐第六组权威样本。未标注候选可能仍有关联，适合演示排序。完整语料的正式指标使用 `benchmarks/run_benchmarks.py`。 [BEIR 数据说明](https://github.com/beir-cellar/beir/wiki/Datasets-available) · [FiQA](https://sites.google.com/view/fiqa/)
- **HotpotQA**保留 distractor 验证集的三条问题及其原始上下文。文档里只有上下文文本，标准答案和支持事实另存于示例清单。验收时同时核对全部支持来源和参考答案。 [HotpotQA 数据说明](https://hotpotqa.github.io/)
- **ViDoRe TAT-DQA**导入八张真实财报页图。视觉模型用于页级召回，对照命中页和数据集发布的参考答案。 [数据集](https://huggingface.co/datasets/vidore/tatdqa_test)
- **NIST FIPS 203**把官方草案和终稿作为同一文档的两个版本。用历史日期定位草案，再对照最新版本的页码和版本差异。这是 DeltaRAG 的时态回归样本。 [草案](https://csrc.nist.gov/pubs/fips/203/ipd) · [终稿](https://csrc.nist.gov/pubs/fips/203/final)

示例卡显示来源、参考问题、官方证据来源，以及数据集提供的参考答案。示例是小候选池，运行环境、模型、候选池和查询集合固定后，重复运行的指标才可比较。正式报告中建议同时报告召回与排名指标，双时态场景单独检查已失效版本和未来版本隔离。

在仓库根目录运行 `uv run python benchmarks/prepare_studio_samples.py`。脚本下载或复用公开上游数据，生成本地 `benchmarks/datasets/studio` 清单。数据和许可遵循各上游来源，样本资产不随代码提交。安装版可通过 `DELTARAG_SAMPLE_DATASETS_DIR` 指向准备好的数据目录。Studio 会在缺数据或视觉模型不适配时给出提示。合成业务数据和生成 PDF 仍可通过原有显式 ID 运行旧回归用例。
