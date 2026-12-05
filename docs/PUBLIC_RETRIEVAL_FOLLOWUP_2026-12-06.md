# 公开语料上的非图谱多跳和弱结构定位

## HotpotQA 共享语料检索

从官方 HotpotQA distractor 验证集读取前 300 条记录，均匀抽取其中 120 道题做评估。将 300 条验证记录和训练集前 1,000 条记录的上下文一起冻结，用标题和段落全文去重，得到 12,649 段、12,648 个不同标题。每一步都搜索这个固定的共享库，追查对象由首轮结果决定。完整的官方 FullWiki 还需要单独复测。[HotpotQA 数据](https://huggingface.co/datasets/hotpotqa/hotpot_qa) · [官方 FullWiki 语料说明](https://hotpotqa.github.io/wiki-readme.html)

使用同一量化 MiniLM-L6-v2 余弦检索、SQLite FTS5 BM25 与 RRF 的实验索引，由 DeltaRAG 的多跳编排器调用。每臂最终最多返回 6 段，追查臂最多增加一轮，每轮返回至多 6 段。固定追查以旧版桥接线索拼接原问题，按需两臂共用同一个触发器，只在首轮有可对齐到问题的文档锚点并发现新线索时追查。改写用规则提取问题中的关系词，聚焦新实体。这轮没有生成模型调用，完整证据链以同一问题的全部官方句级证据同进前六为准。

| 策略 | 完整证据链@6 | 相对单跳补齐 / 丢失 | 句级证据召回 | 检索调用 | 本地 P95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 单跳 | 83/120 | — | 85.49% | 120 | 49.79 ms |
| 固定追查 | 83/120 | 3 / 3 | 85.35% | 240 | 99.07 ms |
| 按需追查 | 85/120 | 4 / 2 | 86.18% | 166 | 96.98 ms |
| 按需改写 | 85/120 | 5 / 3 | 86.18% | 166 | 75.49 ms |

两种按需策略都触发了 46 次追查，净增 2 条完整证据链。相对单跳的精确 McNemar 双侧 p 分别为 0.688 与 0.727。改写与直接追加各比对方单独补齐一道题，整体持平。延迟仅供实验索引内比较。普通查询继续默认单跳；两种策略通过两跳入口及 `HopBudget.followup_mode` 显式选择。

## 无章节标题区域与混排 PDF

在隔离的 SQLite 知识库以相同 MiniLM、索引、融合和检索预算入库和查询两次。样本包括只有编号字段的 4506‑T 表单区、表单和双栏说明同页的 W‑9、混排的 1040、单独留作复核的 SS‑4，以及 ACL 双栏论文作为非表单对照。40 道人工查询各自标注原 PDF 页码、短证据片段和章节名或表单行号；五份完整 PDF 共用一个检索库。[人工标注](../benchmarks/fixtures/public_weak_layout.json) · [4506‑T](https://www.irs.gov/pub/irs-pdf/f4506t.pdf) · [W‑9](https://www.irs.gov/pub/irs-pdf/fw9.pdf) · [1040](https://www.irs.gov/pub/irs-prior/f1040--2025.pdf) · [SS‑4](https://www.irs.gov/pub/irs-pdf/fss4.pdf) · [ACL 论文](https://aclanthology.org/D18-1259/)

表单行号来自页面上实际印刷的编号，由表单控件、分隔线和左右字段位置限定范围。行号随页码和边框进入引用，并保留原来的语义章节路径；只对有明确编号和说明文字的并排字段分块。表单后半部分有独立双栏证据时，按栏阅读说明。章节定位统计索引中的正确证据是否带有正确小节或行号；带正确定位的证据命中还要求证据进入前五。

| 指标 | 原解析 | 修改后 |
| --- | ---: | ---: |
| 索引中可找到正文证据 | 40/40 | 40/40 |
| 章节或表单行定位正确 | 12/40 | 39/40 |
| 前五命中带正确定位的证据 | 7/40 | 26/40 |
| 正文证据 Recall@5 | 28/40 | 27/40 |
| 正文证据 Recall@1 | 18/40 | 17/40 |
| 全库切片数 | 1,045 | 1,047 |

SS‑4 的 8 道复核题中，行号定位从 0/8 升至 7/8。行 8b 的说明仍被归到行 8a，行 12 的会计年度结束月份从首位掉出前五，构成整体正文召回减少的一题。W‑9 的 12 道题中，章节或行号定位从 4/12 升至 12/12，正文 Recall@5 保持 6/12。本轮主要收益体现在证据定位，正文排序仍需继续验证。

## 复跑

准备本地 MiniLM-L6-v2 的 ONNX 权重和 JSON tokenizer，确保运行环境包含 `onnxruntime` 与 `tokenizers`。多跳脚本可直接接受官方 JSON 或数据集 Rows API 响应；本次输入由验证偏移 0、100、200 与训练偏移 0 至 900（步长 100）的分页组成。将上面的五份 PDF 保存为标注清单中的文件名。

```bash
uv run python benchmarks/run_hotpot_shared.py hotpot-validation-first300.json \
  --background hotpot-train-first1000.json --samples 120 \
  --model minilm.onnx --tokenizer tokenizer.json --output out/hotpot-shared.json

uv run python benchmarks/run_public_weak_layout.py public-pdfs \
  --model minilm.onnx --tokenizer tokenizer.json --output out/weak-layout.json
```

两份 JSON 分别输出共享语料哈希、逐题名次或证据链，以及弱结构每份 PDF 的 SHA-256。本次结果保存在本地 `benchmarks/runs/public-retrieval-followup-2026-12-06/`。当前数据边界为 PyMuPDF 原生文本和表单控件，两栏说明之外的交错图文、无栏线非表单材料、Docling SDK 和 MinerU 尚待独立对照。
