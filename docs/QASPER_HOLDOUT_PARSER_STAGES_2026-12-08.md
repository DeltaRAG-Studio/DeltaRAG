# QASPER 冻结留出集的解析与检索阶段诊断

在既有的 12 篇公开 arXiv PDF、36 道冻结题上，对照原生 Docling 2.156.0 与生产 PyMuPDF 回退路径。沿用题目、物理页码、短锚点和章节，不根据结果改题或调参。脚本检查题集和每份 PDF 的 SHA-256。[原留出题集](../benchmarks/fixtures/qasper_weak_holdout.json) · [PDF 校验值](../benchmarks/fixtures/qasper_weak_holdout_pdf_sha256.json) · [原检索收口报告](WEAK_RETRIEVAL_CLOSEOUT_2026-12-06.md)

## 方法

两组都使用相同的 SQLite 索引配置、384 维确定性 mock 嵌入、单文档范围、Fast 检索模式、Top-5，关闭 OCR 和精排。逐题记录源页锚点、解析后页文本、单个文本单元、入索引切片、融合候选、排序前候选和前五结果。同一题只归入第一个未通过的阶段，便于定位差异。Mock 嵌入用于隔离解析和索引行为，这组结果对应短锚点诊断和同配置组间比较。使用真实语义模型时还需要单独复测。

独立解析复核中，36 道题均在下载 PDF 的标注物理页找到锚点。两种解析路径的页文本和单个文本单元均保留了 36/36 个锚点。本机 Linux ARM64 容器顺序处理这批 PDF，PyMuPDF 累计约 7.7 秒，Docling 累计约 262.3 秒。Docling 使用 CPU 和预下载的版面模型，累计时间含进程内模型初始化。该耗时只反映本次运行。

## 配对检索结果

Grok Build 使用 `grok-4.7-high-fast` 接入原有检索评测，并完成 PyMuPDF 基线。随后在 Linux ARM64 Docling 镜像内以相同配置重跑两组，并用独立的解析复核对照页与文本单元结果。[逐题结果](../benchmarks/evidence/qasper-holdout-parser-stages-2026-12-08/run.json)

| 证据所到阶段 | PyMuPDF | Docling |
| --- | ---: | ---: |
| 源页、解析页、单个文本单元和入索引切片 | 36/36 | 36/36 |
| 融合候选池 | 23/36 | 24/36 |
| 排序前候选池 | 6/36 | 13/36 |
| 前五 | 3/36 | 9/36 |
| 第一位 | 1/36 | 0/36 |

Docling 前五净增加 6 题，保住了原先的 3 个前五命中。前五差值为 **+16.67 个百分点**，按 12 篇文档做 10,000 次配对 Bootstrap 的 95% 区间为 **[+5.71, +28.21]**。最早丢失阶段有 10 题推迟、2 题提前、24 题相同。两种解析器的证据保留率一致，主要差异出现在候选池进入排序预算的环节。这个对照可以缩小后续诊断范围，具体贡献仍需拆开分析切片边界、文本排序和目录结构。

先前收口评测采用 MiniLM，并得到 11/36 的稳定前五结果。本次使用 mock 嵌入定位流水线阶段，分数适用于这一配置。继续研究时应复用原 MiniLM 方案，并用新的未调参公开文档和表单保护门槛验证候选策略。[原 MiniLM 检索对照](WEAK_RETRIEVAL_CLOSEOUT_2026-12-06.md)

## 复现

将 12 份 PDF 放在 `benchmarks/datasets/qasper-weak-holdout/`。文件名使用 `<arXiv ID>.pdf`，下载地址为 `https://arxiv.org/pdf/<arXiv ID>`，以已提交的校验值核对内容。Docling 环境可在本机安装 `--extra docling`，或在 Full 部署中加入 `docling` sidecar。基准脚本仍调用本机已安装的 Docling。

```bash
uv run --no-sync python benchmarks/run_qasper_holdout_parser_stages.py \
  --output /tmp/qasper-holdout-parser-stages.json
```

仅运行默认解析器时追加 `--parser pymupdf`。脚本保留逐题结果、解析器信息、源文件哈希和配对阶段差异。
